"""docs/plans/17 阶段三：人工金标评测闭环 · 数据集 + API 用例评测 + LLM 评审（带可验证原文依据）。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.core.llm_client import LLMUnavailableError
from app.main import app
from app.models import ApiSpec, EvaluationDatasetSample, Project, Requirement, TestCase, TestPoint
from app.schemas import EvaluationJudgeFinding, EvaluationJudgeResult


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


def _seed_project(session_factory, name="金标项目"):
    with session_factory() as db:
        project = Project(name=f"{name}-{id(session_factory)}")
        db.add(project)
        db.flush()
        requirement = Requirement(
            project_id=project.id, document_id=1, title="员工请假",
            description="员工请假申请，提交后进入审批。", fingerprint=f"fp-{id(session_factory)}",
        )
        db.add(requirement)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=requirement.id, title="请假提交",
            source="requirement", fingerprint=f"tp-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        db.commit()
        return project.id, requirement.id, point.id


def _make_functional(session_factory, pid, rid, name="正常请假提交", expected="预期结果明确：状态变为已提交", **kw):
    kw.setdefault("status", "approved")  # P1-02 起金标准入要求 approved
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, title=f"功能点-{name}", source="requirement",
            fingerprint=f"tp-fn-{name}-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name=name,
            steps=["打开请假页面", "填写表单", "提交"],
            expected_result=expected, case_type="functional",
            rule_refs=[{"rule_id": 1, "name": "请假需提前一天", "explicit": True}],
            evidence=[{"quote": "请假必须提前一天提交", "section": "请假管理"}],
            **kw,
        )
        db.add(case)
        db.flush()
        case_id = case.id
        db.commit()
        return case_id


def _make_api(session_factory, pid, rid, tp, api_spec, path="/v1/leave", assertions=None, **kw):
    kw.setdefault("status", "approved")
    with session_factory() as db:
        point = TestPoint(
            project_id=pid, requirement_id=rid, api_spec_id=api_spec.id, title=f"接口点-{path}",
            source="rule", fingerprint=f"api-tp-{path}-{id(session_factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name=f"接口用例-{path}",
            case_type="api",
            request={"method": "GET", "path": path, "query": {}, "headers": {}, "body": None},
            assertions=assertions if assertions is not None else [{"type": "status_code", "expect": 200, "path": None}],
            **kw,
        )
        db.add(case)
        db.flush()
        case_id = case.id
        db.commit()
        return case_id


def _make_spec(session_factory, method="get", path="/v1/leave"):
    with session_factory() as db:
        spec = ApiSpec(
            document_id=1, method=method, path=path, operation_id=f"op-{path}-{id(session_factory)}",
            spec_hash=f"spec-{path}-{id(session_factory)}",
            responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
        )
        db.add(spec)
        db.flush()
        spec_id = spec.id
        db.commit()
        return spec_id


def _create_dataset(client, pid, case_ids, target_type="functional_testcase"):
    created = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "name": "金标集", "target_type": target_type, "case_ids": case_ids},
    )
    assert created.status_code == 200, created.text
    return created.json()


def _create_and_execute(client, body):
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    detail = client.get(f"/api/evaluations/runs/{run_id}").json()
    assert detail["status"] == "completed", detail
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 500}).json()
    return run_id, detail, samples["items"]


# ---------------------------------------------------------------- 数据集（金标）创建

def test_create_dataset_functional_snapshot_preserves_evidence_and_refs(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid, tp)

    dataset = _create_dataset(client, pid, [cid])
    detail = client.get(f"/api/evaluations/datasets/{dataset['id']}").json()
    assert detail["target_type"] == "functional_testcase"
    assert len(detail["samples"]) == 1
    snapshot = detail["samples"][0]["reference_case_snapshot"]
    assert snapshot["rule_refs"], "金标快照必须保留规则关联"
    assert snapshot["evidence"], "金标快照必须保留证据"
    with session_factory() as db:
        sample = db.query(EvaluationDatasetSample).first()
        assert sample.is_verified is True
        assert sample.source_type == "manual"


def test_create_dataset_api_snapshot_preserves_request_assertions(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    spec_id = _make_spec(session_factory)
    with session_factory() as db:
        spec = db.get(ApiSpec, spec_id)
    cid = _make_api(session_factory, pid, rid, tp, spec)

    dataset = _create_dataset(client, pid, [cid], target_type="api_testcase")
    detail = client.get(f"/api/evaluations/datasets/{dataset['id']}").json()
    snapshot = detail["samples"][0]["reference_case_snapshot"]
    assert snapshot["case_type"] == "api"
    assert snapshot["request"]["path"] == "/v1/leave", "金标快照必须保留请求"
    assert snapshot["assertions"], "金标快照必须保留断言"


def test_create_dataset_rejects_missing_cases(env):
    client, _ = env
    created = client.post(
        "/api/evaluations/datasets",
        json={"project_id": 999999, "name": "x", "target_type": "functional_testcase", "case_ids": [1]},
    )
    assert created.status_code == 400


# ---------------------------------------------------------------- P1-02：金标准入只允许已审核通过用例


def test_create_dataset_rejects_non_approved_cases(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    draft = _make_functional(session_factory, pid, rid, name="draft用例", status="draft")
    needs_review = _make_functional(session_factory, pid, rid, name="待复核用例", status="needs_review")
    rejected = _make_functional(session_factory, pid, rid, name="已驳回用例", status="rejected")
    for cid in (draft, needs_review, rejected):
        created = client.post(
            "/api/evaluations/datasets",
            json={"project_id": pid, "name": "x", "target_type": "functional_testcase", "case_ids": [cid]},
        )
        assert created.status_code == 400, created.text
        assert "已审核通过" in created.json()["detail"] or "不可作为金标" in created.json()["detail"]


def test_create_dataset_rejects_deleted_and_stale_cases(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    deleted = _make_functional(session_factory, pid, rid, name="已删除用例")
    stale = _make_functional(session_factory, pid, rid, name="已失效用例")
    with session_factory() as db:
        from datetime import datetime

        db.get(TestCase, deleted).deleted_at = datetime.utcnow()
        db.get(TestCase, stale).stale = True
        db.commit()
    for cid in (deleted, stale):
        created = client.post(
            "/api/evaluations/datasets",
            json={"project_id": pid, "name": "x", "target_type": "functional_testcase", "case_ids": [cid]},
        )
        assert created.status_code == 400, created.text


def test_create_dataset_snapshot_records_origin_metadata(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid)
    dataset = _create_dataset(client, pid, [cid])
    detail = client.get(f"/api/evaluations/datasets/{dataset['id']}").json()
    snapshot = detail["samples"][0]["reference_case_snapshot"]
    assert snapshot["case_id"] == cid
    assert snapshot["project_id"] == pid
    assert snapshot["version"] == 1
    assert snapshot["case_type"] == "functional"
    assert snapshot["review_status"] == "approved", "金标快照必须记录来源用例审核状态"


def test_create_dataset_rejects_mixed_approved_and_draft(env):
    # 混入一条未审核用例 → 整批拒绝，不静默丢弃后创建
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    approved = _make_functional(session_factory, pid, rid, name="通过用例")
    draft = _make_functional(session_factory, pid, rid, name="draft用例", status="draft")
    created = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "name": "x", "target_type": "functional_testcase", "case_ids": [approved, draft]},
    )
    assert created.status_code == 400, created.text


# ---------------------------------------------------------------- P1-03：数据集跨项目/跨类型引用校验


def test_dataset_run_cross_project_rejected(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid)
    dataset = _create_dataset(client, pid, [cid])
    other_pid, _, _ = _seed_project(session_factory, name="另一项目")
    created = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": other_pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
        },
    )
    assert created.status_code == 400, created.text
    assert "跨项目" in created.json()["detail"] or "不属于" in created.json()["detail"]


def test_dataset_run_type_mismatch_rejected(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid)
    dataset = _create_dataset(client, pid, [cid])  # functional_testcase 数据集
    created = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": pid,
            "target_type": "api_testcase",
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
        },
    )
    assert created.status_code == 400, created.text
    assert "类型" in created.json()["detail"]


def test_dataset_run_missing_dataset_rejected(env):
    client, session_factory = env
    pid, _, _ = _seed_project(session_factory)
    created = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": "dataset:999999",
            "metrics": {"reference_match": True},
        },
    )
    assert created.status_code == 400
    assert "数据集不存在" in created.json()["detail"]


def test_dataset_run_rejects_mixed_project_samples(env):
    # 数据集中混入其他项目的测试点样本（历史数据/绕过创建接口）→ 运行时明确拒绝
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid)
    dataset = _create_dataset(client, pid, [cid])
    other_pid, other_rid, other_tp = _seed_project(session_factory, name="另一项目")
    with session_factory() as db:
        from app.models import EvaluationDatasetSample

        db.add(
            EvaluationDatasetSample(
                dataset_id=dataset["id"],
                sample_key="case:foreign",
                requirement_id=other_rid,
                test_point_id=other_tp,
                reference_case_snapshot={"case_id": 0, "name": "外部样本"},
                source_type="manual",
                is_verified=True,
            )
        )
        db.commit()
    created = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
        },
    )
    assert created.status_code == 400, created.text
    assert "测试点" in created.json()["detail"]


# ---------------------------------------------------------------- 金标对照评测

def test_dataset_run_reference_comparison(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    changed = _make_functional(session_factory, pid, rid, name="变更用例")
    unchanged = _make_functional(session_factory, pid, rid, name="未变更用例")
    dataset = _create_dataset(client, pid, [changed, unchanged])

    # 人工修改 changed 用例的预期（模拟重新生成/人工编辑后的漂移）
    with session_factory() as db:
        case = db.get(TestCase, changed)
        case.expected_result = "改过的预期结果"
        db.commit()

    _, detail, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
        },
    )
    assert detail["dataset_id"] == dataset["id"]
    assert detail["total_samples"] == 2
    by_ref = {sample["target_ref"]: sample for sample in samples}
    changed_result = by_ref[f"case:{changed}"]
    unchanged_result = by_ref[f"case:{unchanged}"]
    assert changed_result["rule_results"]["reference_match"]["status"] == "failed"
    assert any("expected" in code for code in changed_result["rule_results"]["reference_match"]["issues"])
    assert unchanged_result["rule_results"]["reference_match"]["status"] == "passed"
    assert "reference_match" in detail["metric_summary"]


def test_dataset_run_api_assertion_regression_detected(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    spec_id = _make_spec(session_factory)
    with session_factory() as db:
        spec = db.get(ApiSpec, spec_id)
    cid = _make_api(session_factory, pid, rid, tp, spec)
    dataset = _create_dataset(client, pid, [cid], target_type="api_testcase")

    # 断言退化：status_code 被改成契约外状态码
    with session_factory() as db:
        case = db.get(TestCase, cid)
        case.assertions = [{"type": "status_code", "expect": 500, "path": None}]
        db.commit()

    _, _, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "target_type": "api_testcase",
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
        },
    )
    result = samples[0]["rule_results"]["reference_match"]
    assert result["status"] == "failed"
    assert any("assertions" in issue for issue in result["issues"])


# ---------------------------------------------------------------- API 用例评测

def test_api_testcase_run_contract_metrics(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    spec_id = _make_spec(session_factory)
    with session_factory() as db:
        spec = db.get(ApiSpec, spec_id)
    good = _make_api(session_factory, pid, rid, tp, spec, path="/v1/leave")
    bad = _make_api(session_factory, pid, rid, tp, spec, path="/v2/other")

    _, detail, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "target_type": "api_testcase",
            "source_type": "manual_selection",
            "case_ids": [good, bad],
            "metrics": {"contract_conformance": True, "request_completeness": True},
        },
    )
    assert detail["target_type"] == "api_testcase"
    by_ref = {sample["target_ref"]: sample for sample in samples}
    good_result = by_ref[f"case:{good}"]["rule_results"]["contract_conformance"]
    bad_result = by_ref[f"case:{bad}"]["rule_results"]["contract_conformance"]
    assert good_result["status"] == "passed"
    assert bad_result["status"] == "failed"
    assert any("路径" in issue for issue in bad_result["issues"])
    assert "contract_conformance" in detail["metric_summary"]


def test_api_run_skips_when_spec_missing(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    # 接口用例但测试点没有 api_spec（契约缺失）→ 契约指标 skipped，不伪造结论
    with session_factory() as db:
        point = TestPoint(project_id=pid, requirement_id=rid, title="无契约接口点", source="rule", fingerprint=f"nospec-tp-{id(session_factory)}")
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=point.id, name="无契约接口用例",
            case_type="api", request={"method": "GET", "path": "/x"},
            assertions=[{"type": "status_code", "expect": 200, "path": None}],
        )
        db.add(case)
        db.flush()
        case_id = case.id
        db.commit()

    _, _, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "target_type": "api_testcase",
            "source_type": "manual_selection",
            "case_ids": [case_id],
            "metrics": {"contract_conformance": True},
        },
    )
    result = samples[0]["rule_results"]["contract_conformance"]
    assert result["status"] == "skipped"
    assert result["issues"] == ["spec_missing"]


def test_api_run_requires_api_metrics(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid, tp)
    created = client.post(
        "/api/evaluations/runs",
        json={
            "project_id": pid,
            "target_type": "api_testcase",
            "source_type": "manual_selection",
            "case_ids": [cid],
            "metrics": {"structure_completeness": True},
        },
    )
    assert created.status_code == 400
    assert "至少开启一项" in created.json()["detail"]


# ---------------------------------------------------------------- LLM 评审（可验证原文依据）

def test_llm_judge_findings_require_verifiable_quotes(monkeypatch, env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid, tp)
    dataset = _create_dataset(client, pid, [cid])

    import app.evaluation.service as evaluation_service

    def fake_call(system, user, schema, **kwargs):
        return EvaluationJudgeResult(
            findings=[
                EvaluationJudgeFinding(issue="预期结果与金标不一致", severity="high", quote="预期结果明确：状态变为已提交"),
                EvaluationJudgeFinding(issue="幻觉依据", severity="medium", quote="这句话不在任何快照里"),
            ]
        ), False

    monkeypatch.setattr(evaluation_service, "call_structured", fake_call)
    _, _, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
            "judge": {"enabled": True},
        },
    )
    judge = samples[0]["judge_results"]
    assert judge["status"] == "ok"
    quotes = [finding["quote"] for finding in judge["findings"]]
    assert "预期结果明确：状态变为已提交" in quotes, "合法引文必须保留"
    assert "这句话不在任何快照里" not in quotes, "无法验证的引文必须丢弃"


def test_llm_judge_suggestion_does_not_approve_or_mutate(monkeypatch, env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid, tp)
    dataset = _create_dataset(client, pid, [cid])

    import app.evaluation.service as evaluation_service

    def fake_call(system, user, schema, **kwargs):
        return EvaluationJudgeResult(
            findings=[EvaluationJudgeFinding(issue="建议人工复核", severity="low", quote="打开请假页面")]
        ), False

    monkeypatch.setattr(evaluation_service, "call_structured", fake_call)
    _, _, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
            "judge": {"enabled": True},
        },
    )
    sample = samples[0]
    assert sample["judge_results"]["findings"], "复核建议必须展示"
    assert sample["human_review_status"] is None, "LLM 评审不得自动批准"
    with session_factory() as db:
        case = db.get(TestCase, cid)
        assert case.status == "approved", "评测不得改动资产审核状态"


def test_llm_judge_unavailable_degrades_gracefully(monkeypatch, env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_functional(session_factory, pid, rid, tp)
    dataset = _create_dataset(client, pid, [cid])

    import app.evaluation.service as evaluation_service

    def boom(*args, **kwargs):
        raise LLMUnavailableError("no key")

    monkeypatch.setattr(evaluation_service, "call_structured", boom)
    _, detail, samples = _create_and_execute(
        client,
        {
            "project_id": pid,
            "source_type": "dataset",
            "source_ref": f"dataset:{dataset['id']}",
            "metrics": {"reference_match": True},
            "judge": {"enabled": True},
        },
    )
    assert detail["status"] == "completed", "LLM 不可用不得阻断评测"
    assert samples[0]["judge_results"]["status"] == "unavailable"
