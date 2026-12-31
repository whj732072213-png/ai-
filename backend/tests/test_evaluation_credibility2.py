"""docs/plans/55：评测中心可信度修复批次 2 测试——接口来源分层评测、用例链回归约束、
校准池、报告可信度、任务与 SQLite、接口生成幂等。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import (
    ApiSpec,
    Document,
    EvaluationDataset,
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    RegressionConstraint,
    Requirement,
    TestCase,
    TestPoint,
)


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def _seed(session_factory, name="可信度2项目"):
    with session_factory() as db:
        project = Project(name=f"{name}-{id(session_factory)}")
        db.add(project)
        db.flush()
        document = Document(
            name="spec-doc.yaml", project_id=project.id, doc_type="openapi",
            raw='openapi: "3.0.0"\ninfo: {title: t, version: "1"}\npaths:\n  /v1/leave:\n    get:\n      responses:\n        "200":\n          description: ok\n',
            content_hash=f"doc-{id(session_factory)}", version=1,
        )
        db.add(document)
        db.flush()
        spec = ApiSpec(
            document_id=document.id, method="get", path="/v1/leave", operation_id=f"op-{id(session_factory)}",
            spec_hash=f"spec-{id(session_factory)}",
            responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
        )
        db.add(spec)
        db.flush()
        requirement = Requirement(
            document_id=document.id, project_id=project.id, title="请假需求",
            description="请假申请", reasoning_type="explicit", review_status="approved",
            priority="P1", fingerprint=f"fp-{id(session_factory)}", document_version_id=1,
        )
        db.add(requirement)
        db.commit()
        return project.id, document.id, spec.id, requirement.id


def _make_api_case(session_factory, pid, spec_id, *, with_spec=True, source="rule", name="接口用例", requirement_id=None):
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, api_spec_id=spec_id if with_spec else None,
            requirement_id=requirement_id, title=f"接口点-{name}", source=source,
            fingerprint=f"tp-{name}-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, test_point_id=point.id, name=name, case_type="api",
            request={"method": "GET", "path": "/v1/leave", "path_params": {}, "query": {}, "headers": {}, "body": None},
            assertions=[{"type": "status_code", "expect": 200, "path": None}],
            status="approved",
        )
        db.add(case)
        db.commit()
        return case.id, point.id


def _run(client, body):
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    return run_id, client.get(f"/api/evaluations/runs/{run_id}").json()


def _api_run_body(pid, case_ids, **extra):
    body = {
        "project_id": pid,
        "target_type": "api_testcase",
        "source_type": "manual_selection",
        "case_ids": case_ids,
        "metrics": {"contract_conformance": True, "request_completeness": True, "association": True, "traceability": True},
    }
    body.update(extra)
    return body


# ---------------------------------------------------------------- W1：接口来源分层评测

def test_api_contract_cases_not_failed_by_business_trace(env):
    """契约用例无业务需求关联 → business_association=not_applicable，不再整批判失败。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id, source="rule")
    run_id, detail = _run(client, _api_run_body(pid, [case_id]))
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"]
    assert len(samples) == 1
    rules = samples[0]["rule_results"]
    assert "traceability" not in rules, "接口评测不得再使用旧「需求追溯」单一指标"
    assert rules["contract_source"]["status"] == "passed"
    assert rules["document_source"]["status"] == "passed"
    assert rules["business_association"]["status"] == "not_applicable"
    assert samples[0]["overall_status"] == "passed", "契约用例不得因业务需求关联缺失被判失败"
    summary = detail["metric_summary"]
    assert summary["business_association"]["not_applicable"] == 1
    assert summary["business_association"]["denominator"] == 0


def test_api_case_without_spec_still_fails(env):
    """真正没有 api_spec_id 的接口用例必须失败或跳过，不能误判通过。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id, with_spec=False, source="rule")
    run_id, detail = _run(client, _api_run_body(pid, [case_id]))
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"]
    rules = samples[0]["rule_results"]
    assert rules["contract_source"]["status"] == "failed"
    assert "spec_missing" in samples[0]["issue_codes"]
    assert samples[0]["overall_status"] == "failed"


def test_api_snapshot_has_source_fields(env):
    """评测快照必须带 test_point_source/api_document_id/operation_id。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id, source="schemathesis")
    run_id, _ = _run(client, _api_run_body(pid, [case_id]))
    sample = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"][0]
    snapshot = sample["target_snapshot"]
    assert snapshot["test_point_source"] == "schemathesis"
    assert snapshot["api_document_id"] == doc_id
    assert snapshot["operation_id"]


# ---------------------------------------------------------------- W2：用例链回归约束

def _confirm(client, constraint_id):
    confirmed = client.patch(f"/api/evaluations/regressions/{constraint_id}", json={"status": "confirmed"})
    assert confirmed.status_code == 200
    return confirmed.json()


def test_regression_testcase_expected_result_hit(env):
    """用例链约束必须检查 expected_result 并返回违规 target_ref。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, title="功能点", source="requirement",
            fingerprint=f"fp-tp-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name="正常请假用例",
            steps=["打开页面", "提交"], expected_result="申请发票并支付后再发货", case_type="functional",
        )
        db.add(case)
        db.commit()
        case_id = case.id

    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "functional",
        "kind": "must_not", "note": "申请发票并支付",
    })
    assert created.status_code == 200, created.text
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["failed"] == 1, "用例预期含违规内容必须失败"
    refs = [v for item in checked["violations"] for v in item["violations"]]
    assert f"case:{case_id}" in refs


def test_regression_must_be_traceable_all_assets(env):
    """1 条合格 + 1 条不合格 → must_be_traceable 必须 failed（全量检查，不再 count>0 即通过）。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    with session_factory() as db:
        ok = Requirement(
            document_id=doc_id, project_id=pid, title="可追溯需求", description="d",
            reasoning_type="explicit", review_status="draft", priority="P1",
            fingerprint=f"fp-ok-{id(session_factory)}", document_version_id=1,
        )
        bad = Requirement(
            document_id=doc_id, project_id=pid, title="不可追溯需求", description="d",
            reasoning_type="explicit", review_status="draft", priority="P1",
            fingerprint=f"fp-bad-{id(session_factory)}", document_version_id=None,
        )
        db.add_all([ok, bad])
        db.commit()
        bad_id = bad.id
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "requirement", "kind": "must_be_traceable",
        "note": "需求必须可追溯到文档版本",
    })
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["failed"] == 1, "存在一条不可追溯需求必须失败"
    refs = [v for item in checked["violations"] for v in item["violations"]]
    assert f"requirement:{bad_id}" in refs
    with session_factory() as db:
        db.get(Requirement, bad_id).document_version_id = 1
        db.commit()
    checked2 = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked2["passed"] == 1


def test_regression_must_be_testable_all_assets(env):
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    with session_factory() as db:
        good = TestPoint(
            project_id=pid, requirement_id=rid, title="有预期", source="requirement",
            expected_behavior="创建成功", fingerprint=f"tp-g-{id(session_factory)}",
        )
        bad = TestPoint(
            project_id=pid, requirement_id=rid, title="无预期", source="requirement",
            expected_behavior="", fingerprint=f"tp-b-{id(session_factory)}",
        )
        db.add_all([good, bad])
        db.commit()
        bad_id = bad.id
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testpoint", "kind": "must_be_testable",
        "note": "测试点必须有可判定预期",
    })
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["failed"] == 1
    refs = [v for item in checked["violations"] for v in item["violations"]]
    assert f"testpoint:{bad_id}" in refs


def test_regression_document_scope_and_project_validation(env):
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    pid_b, doc_b, spec_b, rid_b = _seed(session_factory, name="另一项目")
    # 跨项目文档 → 400
    bad = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "document_id": doc_b, "chain": "requirement",
        "kind": "must_include", "note": "任意内容",
    })
    assert bad.status_code == 400
    assert "不属于当前项目" in bad.json()["detail"]
    # 文档范围过滤：note 只出现在本项目另一需求，限定 doc_b 的约束在项目 B 之外不可见
    with session_factory() as db:
        other = Requirement(
            document_id=doc_id, project_id=pid, title="范围外需求", description="只在范围外的独特内容XYZ",
            reasoning_type="explicit", review_status="draft", priority="P1",
            fingerprint=f"fp-other-{id(session_factory)}",
        )
        db.add(other)
        db.commit()
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "requirement", "kind": "must_include",
        "note": "只在范围外的独特内容XYZ",
    })
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["passed"] == 1, "同项目内即应命中"


def test_regression_match_golden_kind(env):
    """match_golden 复用 reference_match：金标漂移必须被检出。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, title="金标点", source="requirement",
            fingerprint=f"tp-gold-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name="金标用例",
            steps=["打开页面", "提交"], expected_result="预期结果明确", case_type="functional",
            status="approved",
        )
        db.add(case)
        db.commit()
        case_id = case.id
    dataset = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "金标集", "target_type": "functional_testcase", "case_ids": [case_id],
    }).json()
    with session_factory() as db:
        db.get(TestCase, case_id).expected_result = "申请发票并支付后再发货"
        db.commit()
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "functional",
        "kind": "match_golden", "note": "", "dataset_id": dataset["id"],
    })
    assert created.status_code == 200, created.text
    assert created.json()["dataset_id"] == dataset["id"]
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["failed"] == 1, "金标漂移必须被 match_golden 检出"
    refs = [v for item in checked["violations"] for v in item["violations"]]
    assert f"case:{case_id}" in refs
    with session_factory() as db:
        db.get(TestCase, case_id).expected_result = "预期结果明确"
        db.commit()
    checked2 = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked2["passed"] == 1


def test_regression_testcase_defaults_and_api_text(env):
    """接口用例链检查 request/assertions 文本。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id, name="契约用例")
    with session_factory() as db:
        db.get(TestCase, case_id).request = {"method": "GET", "path": "/v1/leave", "query": {"x": "特有参数ABC"}}
        db.commit()
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "api",
        "kind": "must_include", "note": "特有参数ABC",
    })
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["passed"] == 1, "接口用例 request 文本必须可被约束命中"


# ---------------------------------------------------------------- W3：校准池

def _seed_sampling(session_factory, name="校准池项目"):
    with session_factory() as db:
        project = Project(name=f"{name}-{id(session_factory)}")
        db.add(project)
        db.flush()
        req = Requirement(
            document_id=1, project_id=project.id, title="抽样需求", description="抽样描述",
            reasoning_type="explicit", review_status="draft", priority="P1",
            fingerprint=f"fp-{id(session_factory)}",
        )
        db.add(req)
        db.commit()
        return project.id


def test_calibration_pool_project_isolation_and_groups(env, monkeypatch):
    client, session_factory = env
    import app.evaluation.service as evaluation_service
    from app.schemas import EvaluationJudgeResult

    pid_a = _seed_sampling(session_factory)
    pid_b = _seed_sampling(session_factory, name="校准池项目B")

    def fake_judge(*args, **kwargs):
        return EvaluationJudgeResult(findings=[]), False

    monkeypatch.setattr(evaluation_service, "call_structured", fake_judge)
    with session_factory() as db:
        run_a = evaluation_service.create_sampling_run(db, pid_a)[0]
        assert run_a is not None and run_a.calibration_eligible is True, "抽样任务默认进入校准池"
        rows = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_a.id).all()
        for row in rows:
            row.human_review_status = "approved"
        db.commit()
        run_a_id = run_a.id

    status_a = client.get("/api/evaluations/judge-calibration", params={"project_id": pid_a}).json()
    assert status_a["reviewed"] >= 1
    assert status_a["eligible"] == status_a["reviewed"]
    assert status_a["comparable"] >= 1, "LLM ok + approved 必须进入对照"
    assert status_a["agree"] == status_a["comparable"]
    assert status_a["excluded"] == 0
    assert any(group["project_id"] == pid_a for group in status_a["groups"])

    # 项目 B 报告/校准端点不得看到项目 A 的数据
    status_b = client.get("/api/evaluations/judge-calibration", params={"project_id": pid_b}).json()
    assert status_b["reviewed"] == 0
    assert status_b["comparable"] == 0
    report_b = client.get(f"/api/evaluations/runs/{run_a_id}/report").json()
    assert report_b["judge_calibration"]["reviewed"] >= 1, "同一项目的报告可见自己的校准数据"


def test_calibration_pool_excludes_normal_runs_and_unavailable(env, monkeypatch):
    client, session_factory = env
    import app.evaluation.service as evaluation_service

    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id)
    # 普通评测默认不进入校准池；judge 不可用 → unavailable 计数
    def boom(*args, **kwargs):
        from app.core.llm_client import LLMUnavailableError

        raise LLMUnavailableError("no key")

    monkeypatch.setattr(evaluation_service, "call_structured", boom)
    run_id, _ = _run(client, _api_run_body(pid, [case_id], judge={"enabled": True}))
    sample = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"][0]
    reviewed = client.patch(
        f"/api/evaluations/runs/{run_id}/samples/{sample['id']}/review",
        json={"human_review_status": "approved", "note": ""},
    )
    assert reviewed.status_code == 200
    status = client.get("/api/evaluations/judge-calibration", params={"project_id": pid}).json()
    assert status["reviewed"] == 1
    assert status["eligible"] == 0, "普通评测默认不进入校准池"
    assert status["excluded"] == 1
    assert status["comparable"] == 0


# ---------------------------------------------------------------- W4：报告可信度

def test_rerun_failure_clears_old_metric_summary(env, monkeypatch):
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id)
    run_id, detail = _run(client, _api_run_body(pid, [case_id]))
    assert detail["metric_summary"], "成功评测必须有指标汇总"
    import app.evaluation.metrics as metrics

    def boom(*args, **kwargs):
        raise RuntimeError("模拟重跑失败")

    monkeypatch.setattr(metrics, "metric_request", boom)
    # 模拟「成功后置回失败以重跑」：B1 只允许 pending/failed 抢占
    with session_factory() as db:
        run = db.get(EvaluationRun, run_id)
        run.status = "failed"
        run.error_message = ""
        db.commit()
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 500
    detail2 = client.get(f"/api/evaluations/runs/{run_id}").json()
    assert detail2["status"] == "failed"
    assert detail2["metric_summary"] in ({}, None), "重跑失败不得残留旧 metric_summary"


def test_report_top_issues_asset_status_no_issues_text(env):
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, point_id = _make_api_case(session_factory, pid, spec_id, name="缺预期用例")
    with session_factory() as db:
        case = db.get(TestCase, case_id)
        case.status = "draft"
        # 制造真实契约失败：方法与契约不一致
        case.request = {"method": "POST", "path": "/v1/leave", "path_params": {}, "query": {}, "headers": {}, "body": None}
        db.commit()
    run_id, _ = _run(client, _api_run_body(pid, [case_id]))
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["quality_conclusion"]["code"] == "issues_found"
    assert "主要失败原因" in report["quality_conclusion"]["text"]
    assert report["top_failed_issues"], "TOP 失败问题码必须返回"
    assert report["asset_status"].get("draft") == 1

    good_id, _ = _make_api_case(session_factory, pid, spec_id, name="合格用例")
    run2, _ = _run(client, _api_run_body(pid, [good_id]))
    report2 = client.get(f"/api/evaluations/runs/{run2}/report").json()
    assert report2["quality_conclusion"]["code"] == "no_issues"
    assert "不代表业务正确性已验证" in report2["quality_conclusion"]["text"]


# ---------------------------------------------------------------- W5/W7：SQLite 与接口生成幂等

def test_commit_with_retry_locked_once(env):
    from app.core.db import commit_with_retry

    class FakeDb:
        def __init__(self):
            self.commits = 0
            self.rollbacks = 0

        def commit(self):
            self.commits += 1
            if self.commits == 1:
                from sqlalchemy.exc import OperationalError

                raise OperationalError("stmt", {}, Exception("database is locked"))
            return None

        def rollback(self):
            self.rollbacks += 1

    fake = FakeDb()
    commit_with_retry(fake, attempts=3, delay=0.01)
    assert fake.commits == 2
    assert fake.rollbacks == 1


def test_interface_regeneration_no_active_growth(env, monkeypatch):
    """同一输入重复生成接口测试点：活跃资产数量不增加（fuzz 稳定身份复用）。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)

    def fake_fuzz(api, **kwargs):
        return [
            {
                "api_spec_id": api.id, "title": f"{api.method.upper()} {api.path} 模糊 #1",
                "description": "d", "source": "schemathesis", "sources": ["schemathesis"],
                "priority": "P1", "category": "schema", "review_status": "draft", "review_reason": None,
                "extra": {"request": {"method": "GET", "path": "/v1/leave", "query": {"q": "样本1"}}, "assertions": []},
            },
            {
                "api_spec_id": api.id, "title": f"{api.method.upper()} {api.path} 模糊 #2",
                "description": "d", "source": "schemathesis", "sources": ["schemathesis"],
                "priority": "P3", "category": "fuzz", "review_status": "draft", "review_reason": None,
                "extra": {"request": {"method": "GET", "path": "/v1/leave", "query": {"q": "样本2"}}, "assertions": []},
            },
        ]

    import app.testpoint.service as tp_service

    monkeypatch.setattr(tp_service.schemathesis_gen, "generate_points", fake_fuzz)
    monkeypatch.setattr(tp_service.llm_semantic, "generate_points", lambda *a, **k: ([], {"called": False, "status": "skipped", "error": ""}))

    payload = {"document_id": doc_id, "use_schemathesis": True, "use_llm": False, "wait": True}
    first = client.post("/api/testpoints/generate", json=payload)
    assert first.status_code == 200, first.text
    with session_factory() as db:
        active_points = db.query(TestPoint).filter(
            TestPoint.project_id == pid, TestPoint.source == "schemathesis",
            TestPoint.deleted_at.is_(None), TestPoint.stale.is_(False),
        ).count()
    assert active_points == 2
    # 第二轮：同输入（但采样请求不同，模拟 fuzz 随机性）→ 不得新增活跃资产
    def fake_fuzz2(api, **kwargs):
        points = fake_fuzz(api)
        points[0]["extra"]["request"] = {"method": "GET", "path": "/v1/leave", "query": {"q": "换一个随机样本1"}}
        points[1]["extra"]["request"] = {"method": "GET", "path": "/v1/leave", "query": {"q": "换一个随机样本2"}}
        return points

    monkeypatch.setattr(tp_service.schemathesis_gen, "generate_points", fake_fuzz2)
    second = client.post("/api/testpoints/generate", json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["stats"]["to_insert"] == 0, "同输入重复生成不得插入新测试点"
    with session_factory() as db:
        active_again = db.query(TestPoint).filter(
            TestPoint.project_id == pid, TestPoint.source == "schemathesis",
            TestPoint.deleted_at.is_(None), TestPoint.stale.is_(False),
        ).count()
    assert active_again == 2, "活跃资产数量不得增加"


# ---------------------------------------------------------------- P0：commit_with_retry 真实持久化（docs/plans/56）

import threading
import time as _time
from datetime import datetime

from app.core.db import commit_with_retry
from app.models import AiJob
import app.evaluation.service as evaluation_service


def _locked_engine(tmp_path):
    """文件型 SQLite 引擎（真实锁语义；内存库无法模拟锁竞争）。"""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'locked.db'}",
        connect_args={"check_same_thread": False, "timeout": 1},
    )
    Base.metadata.create_all(engine)
    return engine


def _hold_lock_then_release(engine, release_after: float = 0.5):
    """另一连接 BEGIN EXCLUSIVE 持写锁，延迟后释放（模拟长生成线程持锁）。"""
    blocker = engine.raw_connection()
    blocker.execute("BEGIN EXCLUSIVE")

    def _release():
        _time.sleep(release_after)
        try:
            blocker.execute("ROLLBACK")
        finally:
            blocker.close()

    threading.Thread(target=_release, daemon=True).start()


def test_commit_with_retry_reapply_persists_under_real_lock(tmp_path):
    """第一次 commit database is locked；重试后 reapply 的修改必须真正落库（新 Session 验证）。"""
    engine = _locked_engine(tmp_path)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with session_factory() as db:
        run = EvaluationRun(
            project_id=None, name="锁竞争", target_type="requirement",
            source_type="manual_selection", status="running",
        )
        db.add(run)
        db.commit()
        run_id = run.id

    _hold_lock_then_release(engine)

    def _reapply(session):
        target = session.get(EvaluationRun, run_id)
        assert target is not None, "reapply 必须重新查询到对象"
        target.status = "failed"
        target.error_message = "锁竞争下的兜底写入"
        target.finished_at = datetime.utcnow()

    with session_factory() as db:
        run = db.get(EvaluationRun, run_id)
        run.status = "failed"
        run.error_message = "锁竞争下的兜底写入"
        run.finished_at = datetime.utcnow()
        commit_with_retry(db, attempts=6, delay=0.3, reapply=_reapply)

    # 全新 Session 断言：字段真实写入数据库（不是会话内存里的假象）
    with session_factory() as db:
        saved = db.get(EvaluationRun, run_id)
        assert saved.status == "failed"
        assert saved.error_message == "锁竞争下的兜底写入"
        assert saved.finished_at is not None


def test_cancel_job_write_survives_locked_commit(tmp_path, monkeypatch):
    """任务取消：锁竞争下 cancel_requested_at 必须最终落库（reapply 重放）。"""
    engine = _locked_engine(tmp_path)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with session_factory() as db:
        job = AiJob(type="requirement_analysis", status="running")
        db.add(job)
        db.commit()
        job_id = job.id

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        _hold_lock_then_release(engine)
        client = TestClient(app)
        resp = client.post(f"/api/jobs/{job_id}/cancel")
        assert resp.status_code == 200, resp.text
    finally:
        app.dependency_overrides.clear()

    with session_factory() as db:
        saved = db.get(AiJob, job_id)
        assert saved.cancel_requested_at is not None, "取消标记必须真正写入数据库"


def test_guarded_execute_failure_fallback_persists_failed(tmp_path, monkeypatch):
    """评测异常兜底：执行抛异常 + 锁竞争下，failed 状态必须真正落库。"""
    engine = _locked_engine(tmp_path)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with session_factory() as db:
        run = EvaluationRun(
            project_id=None, name="兜底测试", target_type="requirement",
            source_type="manual_selection", status="running",
        )
        db.add(run)
        db.commit()
        run_id = run.id

    def _boom(db, run):
        raise RuntimeError("模拟执行中断")

    monkeypatch.setattr(evaluation_service, "_execute_samples", _boom)
    _hold_lock_then_release(engine)
    with session_factory() as db:
        evaluation_service._guarded_execute(db, run_id)

    with session_factory() as db:
        saved = db.get(EvaluationRun, run_id)
        assert saved.status == "failed"
        assert "模拟执行中断" in (saved.error_message or "")
        assert saved.finished_at is not None


def test_wait_true_returns_error_when_not_completed(env, monkeypatch):
    """wait=true：任务最终不是 completed 时必须返回错误，不得返回成功。"""
    client, session_factory = env
    with session_factory() as db:
        project = Project(name=f"wait-{id(session_factory)}")
        db.add(project)
        db.flush()
        run = EvaluationRun(
            project_id=project.id, name="wait 语义", target_type="requirement",
            source_type="manual_selection", status="pending",
        )
        db.add(run)
        db.commit()
        run_id = run.id

    # 执行静默失败（兜底不可用/状态未收敛）：任务停在 running
    monkeypatch.setattr(evaluation_service, "_guarded_execute", lambda db, run_id: None)
    resp = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert resp.status_code == 500, resp.text
    assert "未完成" in resp.json()["detail"]
    with session_factory() as db:
        assert db.get(EvaluationRun, run_id).status == "running"


# ---------------------------------------------------------------- P1-1：三维追溯指标配置（docs/plans/56）

def test_api_metric_dims_enabled_independently(env):
    """只启用 contract_source / document_source / business_association 各自独立生效。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, _ = _make_api_case(session_factory, pid, spec_id, source="rule")
    for only in ("contract_source", "document_source", "business_association"):
        body = {
            "project_id": pid, "target_type": "api_testcase", "source_type": "manual_selection",
            "case_ids": [case_id],
            "metrics": {
                "contract_conformance": False, "request_completeness": False, "association": False,
                "contract_source": False, "document_source": False, "business_association": False,
            },
        }
        body["metrics"][only] = True
        created = client.post("/api/evaluations/runs", json=body)
        assert created.status_code == 200, f"只启用 {only} 必须可创建: {created.text}"
        run_id = created.json()["id"]
        executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
        assert executed.status_code == 200, executed.text
        sample = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"][0]
        rules = sample["rule_results"]
        assert only in rules, f"{only} 必须出现在规则结果"
        for other in ("contract_source", "document_source", "business_association"):
            if other != only:
                assert other not in rules, f"只启用 {only} 时不得执行 {other}"
        # rule 来源无需求关联：business_association=not_applicable；其余维度 passed
        # 仅 business_association 时全样本不适用 → 整体 skipped（不适用视同跳过）
        expected_overall = "skipped" if only == "business_association" else "passed"
        assert sample["overall_status"] == expected_overall


def test_api_metric_legacy_traceability_compat(env):
    """旧请求 traceability=true → 三维全启用；traceability=false 全关 → 400 至少开启一项。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, _ = _make_api_case(session_factory, pid, spec_id, source="rule")
    base = {
        "project_id": pid, "target_type": "api_testcase", "source_type": "manual_selection",
        "case_ids": [case_id],
    }
    legacy_on = dict(base)
    legacy_on["metrics"] = {
        "contract_conformance": False, "request_completeness": False, "association": False,
        "traceability": True,
    }
    created = client.post("/api/evaluations/runs", json=legacy_on)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    rules = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"][0]["rule_results"]
    assert {"contract_source", "document_source", "business_association"} <= set(rules), "旧 traceability=true 必须转换为三维全启用"

    legacy_off = dict(base)
    legacy_off["metrics"] = {
        "contract_conformance": False, "request_completeness": False, "association": False,
        "traceability": False,
    }
    denied = client.post("/api/evaluations/runs", json=legacy_off)
    assert denied.status_code == 400
    assert "至少开启一项" in denied.json()["detail"]


def test_api_new_metrics_not_judged_as_none_enabled(env):
    """只启用 business_association（无 traceability 键）不得被判定为『没有启用指标』。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, _ = _make_api_case(session_factory, pid, spec_id, source="rule")
    body = {
        "project_id": pid, "target_type": "api_testcase", "source_type": "manual_selection",
        "case_ids": [case_id],
        "metrics": {"contract_conformance": False, "request_completeness": False,
                    "association": False, "business_association": True},
    }
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert "business_association" in report["metric_summary"]
    assert report["metric_summary"]["business_association"]["not_applicable"] == 1


# ---------------------------------------------------------------- P1-2：not_applicable 不污染问题分布（docs/plans/56）

def test_not_applicable_not_in_issue_distribution(env):
    """契约用例无需求关联：样本 passed、business_association=not_applicable；
    不进分母/问题分布/TOP 失败/issue 筛选，指标明细仍可见不适用数量与原因。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id, _ = _make_api_case(session_factory, pid, spec_id, source="rule")
    run_id, detail = _run(client, _api_run_body(pid, [case_id]))
    sample = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"][0]
    assert sample["overall_status"] == "passed"
    assert sample["rule_results"]["business_association"]["status"] == "not_applicable"
    assert "no_requirement_by_source" not in sample["issue_codes"], "not_applicable 原因不得进入样本问题码"
    assert sample["issue_codes"] == []

    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert "no_requirement_by_source" not in report["issue_distribution"], "问题分布不得出现不适用原因"
    assert report["not_applicable_reasons"]["business_association"]["no_requirement_by_source"] == 1, "不适用原因独立统计"
    assert report["metric_summary"]["business_association"]["not_applicable"] == 1
    assert report["metric_summary"]["business_association"]["denominator"] == 0, "not_applicable 不进分母"
    assert all(item["code"] != "no_requirement_by_source" for item in report.get("top_failed_issues", []))

    filtered = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"issue": "no_requirement_by_source"}).json()
    assert filtered["total"] == 0, "issue 筛选不得把 not_applicable 原因当缺陷"


def test_legacy_run_na_code_filtered_in_report(env):
    """旧 run（run 68 口径）已存 issue_codes 含 not_applicable 原因：展示层按可执行口径过滤，不改历史数据。"""
    client, session_factory = env
    with session_factory() as db:
        project = Project(name=f"legacy-na-{id(session_factory)}")
        db.add(project)
        db.flush()
        run = EvaluationRun(
            project_id=project.id, name="旧口径评测", target_type="api_testcase",
            source_type="manual_selection", status="completed",
            total_samples=1, config_snapshot={}, metric_summary={},
        )
        db.add(run)
        db.flush()
        db.add(EvaluationSampleResult(
            run_id=run.id, target_ref="case:1", overall_status="passed",
            rule_results={
                "business_association": {"code": "business_association", "status": "not_applicable", "issues": ["no_requirement_by_source"]},
                "contract_source": {"code": "contract_source", "status": "passed", "issues": []},
            },
            issue_codes=["no_requirement_by_source"], target_snapshot={},
        ))
        db.commit()
        run_id = run.id

    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert "no_requirement_by_source" not in report["issue_distribution"]
    assert report["not_applicable_reasons"]["business_association"]["no_requirement_by_source"] == 1
    filtered = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"issue": "no_requirement_by_source"}).json()
    assert filtered["total"] == 0


# ---------------------------------------------------------------- P1-3：match_golden 绑定 dataset_id（docs/plans/56）

def _make_functional_case(session_factory, pid, rid, name, expected):
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, title=f"点-{name}", source="requirement",
            fingerprint=f"fp-{name}-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name=name,
            steps=["打开页面", "提交"], expected_result=expected, case_type="functional",
            status="approved",
        )
        db.add(case)
        db.commit()
        return case.id


def test_match_golden_violations_only_drifted_cases(env):
    """2 条用例（1 漂移 1 正常）：checked.failed==1，violations 只含漂移用例。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    good_id = _make_functional_case(session_factory, pid, rid, "正常用例", "预期结果明确")
    bad_id = _make_functional_case(session_factory, pid, rid, "漂移用例", "预期结果明确")
    dataset = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "双用例金标", "target_type": "functional_testcase",
        "case_ids": [good_id, bad_id],
    }).json()
    # 漂移：bad 用例预期被改成与金标无关的内容
    with session_factory() as db:
        db.get(TestCase, bad_id).expected_result = "申请发票并支付后再发货"
        db.commit()
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "functional",
        "kind": "match_golden", "note": "", "dataset_id": dataset["id"],
    })
    assert created.status_code == 200, created.text
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["failed"] == 1, checked
    refs = [v for item in checked["violations"] for v in item["violations"]]
    assert refs == [f"case:{bad_id}"], "violations 只能包含实际漂移用例"
    entry = checked["violations"][0]
    assert entry["missing_golden"]["count"] == 0


def test_match_golden_uses_specified_dataset(env):
    """两个金标集包含同一用例（不同参考快照）：约束只用指定 dataset_id 的金标。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id = _make_functional_case(session_factory, pid, rid, "同用例", "预期A版本")
    dataset_a = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "金标A", "target_type": "functional_testcase", "case_ids": [case_id],
    }).json()
    # 改用例后再建金标 B：A 的参考=「预期A版本」，B 的参考=「预期B版本」
    with session_factory() as db:
        db.get(TestCase, case_id).expected_result = "预期B版本"
        db.commit()
    dataset_b = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "金标B", "target_type": "functional_testcase", "case_ids": [case_id],
    }).json()
    # 当前用例内容=「预期B版本」→ 对照 A 漂移、对照 B 一致
    def _check(dataset_id):
        created = client.post("/api/evaluations/regressions", json={
            "project_id": pid, "chain": "testcase", "case_type": "functional",
            "kind": "match_golden", "note": "", "dataset_id": dataset_id,
        })
        assert created.status_code == 200, created.text
        _confirm(client, created.json()["id"])
        return client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()

    check_a = _check(dataset_a["id"])
    assert check_a["failed"] == 1, "对照金标 A 必须检出漂移"
    check_b = _check(dataset_b["id"])
    assert check_b["passed"] == 1, "对照金标 B 必须通过（只用指定数据集的金标）"


def test_match_golden_missing_golden_not_passed(env):
    """作用域内存在缺失金标的用例：不得返回 passed，应 incomplete + 缺失数量 + target_ref。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    covered_id = _make_functional_case(session_factory, pid, rid, "有金标用例", "预期结果明确")
    _make_functional_case(session_factory, pid, rid, "无金标用例", "预期结果明确")
    dataset = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "部分金标", "target_type": "functional_testcase",
        "case_ids": [covered_id],
    }).json()
    created = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "functional",
        "kind": "match_golden", "note": "", "dataset_id": dataset["id"],
    })
    assert created.status_code == 200, created.text
    _confirm(client, created.json()["id"])
    checked = client.post("/api/evaluations/regressions/check", params={"project_id": pid}).json()
    assert checked["passed"] == 0, "缺失金标不得判 passed"
    assert checked["incomplete"] == 1, checked
    entry = checked["violations"][0]
    assert entry["missing_golden"]["count"] == 1
    assert any(ref.startswith("case:") and ref != f"case:{covered_id}" for ref in entry["missing_golden"]["target_refs"])


def test_match_golden_requires_valid_dataset(env):
    """match_golden 必须选择明确金标数据集：缺失/跨项目/类型不符 → 400。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    case_id = _make_functional_case(session_factory, pid, rid, "校验用例", "预期结果明确")
    dataset = client.post("/api/evaluations/datasets", json={
        "project_id": pid, "name": "校验金标", "target_type": "functional_testcase", "case_ids": [case_id],
    }).json()
    other_pid, _, _, _ = _seed(session_factory, name="另一项目")

    missing = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "functional",
        "kind": "match_golden", "note": "",
    })
    assert missing.status_code == 400 and "数据集" in missing.json()["detail"]

    foreign = client.post("/api/evaluations/regressions", json={
        "project_id": other_pid, "chain": "testcase", "case_type": "functional",
        "kind": "match_golden", "note": "", "dataset_id": dataset["id"],
    })
    assert foreign.status_code == 400 and "项目" in foreign.json()["detail"]

    wrong_type = client.post("/api/evaluations/regressions", json={
        "project_id": pid, "chain": "testcase", "case_type": "api",
        "kind": "match_golden", "note": "", "dataset_id": dataset["id"],
    })
    assert wrong_type.status_code == 400 and "类型" in wrong_type.json()["detail"]


# ---------------------------------------------------------------- P1-4：有效关联统一过滤 stale（docs/plans/56）

def test_valid_assets_uniformly_exclude_stale(env):
    """需求/测试点失效后，不得再作为评测的「有效关联」——association/traceability 必须失败。"""
    client, session_factory = env
    pid, doc_id, spec_id, rid = _seed(session_factory)
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, title="关联点", source="requirement",
            fingerprint=f"fp-stale-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name="关联用例",
            steps=["打开页面"], expected_result="预期明确", case_type="functional", status="approved",
        )
        db.add(case)
        db.commit()
        case_id, point_id = case.id, point.id

    body = {
        "project_id": pid, "target_type": "functional_testcase", "source_type": "manual_selection",
        "case_ids": [case_id],
    }
    run_id, _ = _run(client, body)
    rules = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"][0]["rule_results"]
    assert rules["association"]["status"] == "passed"
    assert rules["traceability"]["status"] == "passed"

    # 需求失效 → 追溯失败（需求从有效需求集合排除；测试点仍有效，关联保持通过）
    with session_factory() as db:
        db.get(Requirement, rid).stale = True
        db.commit()
    run_id2, _ = _run(client, body)
    rules2 = client.get(f"/api/evaluations/runs/{run_id2}/samples").json()["items"][0]["rule_results"]
    assert rules2["traceability"]["status"] == "failed"
    assert "not_traceable" in rules2["traceability"]["issues"]

    # 需求恢复、测试点失效 → 关联与追溯均失败（测试点从有效资产集合排除；去掉直接需求链接以隔离测试点口径）
    with session_factory() as db:
        db.get(Requirement, rid).stale = False
        db.get(TestPoint, point_id).stale = True
        db.get(TestCase, case_id).requirement_id = None
        db.commit()
    run_id3, _ = _run(client, body)
    rules3 = client.get(f"/api/evaluations/runs/{run_id3}/samples").json()["items"][0]["rule_results"]
    assert rules3["association"]["status"] == "failed"
    assert "invalid_association" in rules3["association"]["issues"]
    assert rules3["traceability"]["status"] == "failed"
