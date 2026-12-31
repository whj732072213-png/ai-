"""docs/plans/52：评测结果可信度整改测试——范围透明、结论区分、金标身份关联、异常路径、不变量。

对应验收门槛：
1. 20 条人工复核但无人机对照不得声称已校准（见 test_evaluation_low_cost.py::test_judge_calibration_gate）
2. 同一测试点多条用例金标不串配；关联不唯一明确报错
3. 超过上限必须暴露实际评测范围（scope_total / scope_truncated）
4. 报告结论区分执行状态/样本构成/空/全跳过
5. 无 Key / LLM 超时或坏 JSON 降级后规则评测仍完成且 degraded 明确
6. 评测与人工复核不改写正式资产；软删除不进入新任务
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.core.llm_client import LLMGenerationError
from app.main import app
from app.models import EvaluationRun, EvaluationSampleResult, Project, Requirement, TestCase, TestPoint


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


def _seed(session_factory, name="可信度项目"):
    with session_factory() as db:
        project = Project(name=f"{name}-{id(session_factory)}")
        db.add(project)
        db.flush()
        requirement = Requirement(
            project_id=project.id, document_id=1, title="员工入职审批",
            description="审批通过后创建账号。", reasoning_type="explicit", review_status="draft",
            priority="P1", fingerprint=f"fp-{id(session_factory)}",
        )
        db.add(requirement)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=requirement.id, title="审批通过后创建账号",
            source="requirement", review_status="draft", priority="P1",
            expected_behavior="创建成功", fingerprint=f"tp-{id(session_factory)}",
        )
        db.add(point)
        db.commit()
        return project.id, requirement.id, point.id


def _make_case(session_factory, pid, rid, tp, name="用例", expected="预期结果明确", **kw):
    kw.setdefault("status", "approved")
    with session_factory() as db:
        case = TestCase(
            project_id=pid, requirement_id=rid, test_point_id=tp, name=name,
            steps=["打开页面", "提交表单"], expected_result=expected, case_type="functional", **kw,
        )
        db.add(case)
        db.flush()
        case_id = case.id
        db.commit()
        return case_id


def _make_dataset(client, pid, case_ids, name="金标集"):
    created = client.post(
        "/api/evaluations/datasets",
        json={"project_id": pid, "name": name, "target_type": "functional_testcase", "case_ids": case_ids},
    )
    assert created.status_code == 200, created.text
    return created.json()


def _run(client, body):
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    return run_id, client.get(f"/api/evaluations/runs/{run_id}").json()


# ---------------------------------------------------------------- D3：范围透明（截断必须暴露）

def test_truncation_exposed_over_default_200(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    with session_factory() as db:
        for i in range(201):
            db.add(TestCase(
                project_id=pid, requirement_id=rid, test_point_id=tp, name=f"批量用例{i}",
                steps=["步骤"], expected_result="预期", case_type="functional",
            ))
        db.commit()
    run = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    }).json()
    assert run["total_samples"] == 200, "默认上限 200，超出必须截断"
    assert run["scope_total"] == 201, "必须暴露截断前匹配候选数"
    assert run["scope_truncated"] is True
    # docs/plans/53：evaluated 取实际落库样本数——执行完成时等于 total_samples
    executed = client.post(f"/api/evaluations/runs/{run['id']}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    report = client.get(f"/api/evaluations/runs/{run['id']}/report").json()
    assert report["scope"] == {"matched": 201, "evaluated": 200, "truncated": True, "limit": 200}


def test_truncation_exposed_with_custom_limit(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_ids = [_make_case(session_factory, pid, rid, tp, name=f"手选用例{i}") for i in range(6)]
    run = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "manual_selection", "case_ids": case_ids, "sample_limit": 5,
    }).json()
    assert run["total_samples"] == 5
    assert run["scope_total"] == 6
    assert run["scope_truncated"] is True
    executed = client.post(f"/api/evaluations/runs/{run['id']}/execute", params={"wait": "true"})
    assert executed.status_code == 200
    report = client.get(f"/api/evaluations/runs/{run['id']}/report").json()
    assert report["scope"]["matched"] == 6
    assert report["scope"]["evaluated"] == 5


def test_report_scope_evaluated_uses_actual_sample_results(env):
    """docs/plans/53 修复 1：部分失败/中断时 evaluated=实际落库样本数，不是计划数。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    with session_factory() as db:
        run = EvaluationRun(
            project_id=pid, name="部分失败任务", target_type="functional_testcase",
            source_type="manual_selection", source_ref="", status="failed",
            error_message="执行到第 3 条后崩溃", total_samples=10, completed_samples=3,
            scope_total=10, scope_truncated=False,
            config_snapshot={"metrics": {"structure_completeness": True}, "judge": {"enabled": False}, "sample_limit": 200},
            target_snapshot=[],
        )
        db.add(run)
        db.flush()
        for i in range(3):
            db.add(EvaluationSampleResult(
                run_id=run.id, target_ref=f"case:{i}", target_snapshot={},
                rule_results={}, overall_status="passed", issue_codes=[],
            ))
        db.commit()
        run_id = run.id
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["scope"]["evaluated"] == 3, "evaluated 必须是实际落库样本数（3），不是计划数（10）"
    assert report["scope"]["matched"] == 10
    assert report["quality_conclusion"]["code"] == "execution_failed", "质量结论语义不得改变"


def test_report_scope_evaluated_zero_when_no_results(env):
    """pending/running 且尚无结果时 evaluated 必须为 0。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    with session_factory() as db:
        run = EvaluationRun(
            project_id=pid, name="尚未执行", target_type="functional_testcase",
            source_type="manual_selection", status="pending", total_samples=5,
            scope_total=5, scope_truncated=False,
            config_snapshot={"metrics": {}, "judge": {"enabled": False}, "sample_limit": 200},
            target_snapshot=[],
        )
        db.add(run)
        db.commit()
        run_id = run.id
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["scope"]["evaluated"] == 0
    assert report["quality_conclusion"]["code"] == "pending"


def test_truncation_absent_when_within_limit(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_ids = [_make_case(session_factory, pid, rid, tp, name=f"小样本{i}") for i in range(3)]
    run = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "manual_selection", "case_ids": case_ids, "sample_limit": 200,
    }).json()
    assert run["total_samples"] == 3
    assert run["scope_total"] == 3
    assert run["scope_truncated"] is False


# ---------------------------------------------------------------- D4：报告结论区分状态

def test_report_conclusion_no_issues(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    _make_case(session_factory, pid, rid, tp)
    run_id, _ = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    })
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["quality_conclusion"]["code"] == "no_issues"
    assert report["sample_counts"] == {"passed": 1, "failed": 0, "needs_review": 0, "skipped": 0}
    assert report["degraded"] is False


def test_report_conclusion_issues_found(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    _make_case(session_factory, pid, rid, tp, name="坏用例", expected="")
    run_id, _ = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    })
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["quality_conclusion"]["code"] == "issues_found"
    assert report["sample_counts"]["failed"] >= 1


def test_report_conclusion_execution_failed(env, monkeypatch):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    _make_case(session_factory, pid, rid, tp)
    created = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    }).json()
    import app.evaluation.metrics as metrics

    def boom(*args, **kwargs):
        raise RuntimeError("模拟执行崩溃")

    monkeypatch.setattr(metrics, "metric_structure", boom)
    executed = client.post(f"/api/evaluations/runs/{created['id']}/execute", params={"wait": "true"})
    assert executed.status_code == 500, "执行失败必须显式返回失败"
    report = client.get(f"/api/evaluations/runs/{created['id']}/report").json()
    assert report["quality_conclusion"]["code"] == "execution_failed"
    assert report["quality_conclusion"]["severity"] == "error"
    assert "不等于质量良好" in report["quality_conclusion"]["text"]


def test_quality_conclusion_no_samples_and_all_skipped():
    from types import SimpleNamespace

    from app.evaluation.service import _quality_conclusion

    run = SimpleNamespace(status="completed", error_message="")
    assert _quality_conclusion(run, {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0})["code"] == "no_samples"
    assert _quality_conclusion(run, {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 3})["code"] == "all_skipped"
    pending = SimpleNamespace(status="pending", error_message="")
    assert _quality_conclusion(pending, {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0})["code"] == "pending"
    failed = SimpleNamespace(status="failed", error_message="超时")
    assert _quality_conclusion(failed, {"passed": 3, "failed": 0, "needs_review": 0, "skipped": 0})["code"] == "execution_failed"


# ---------------------------------------------------------------- D2：金标按用例身份关联

def test_dataset_same_point_cases_not_cross_matched(env):
    """同一测试点多条用例、内容不同：金标必须按用例身份对照，不能拿其中一条比对多个目标。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_a = _make_case(session_factory, pid, rid, tp, name="用例A", expected="预期A")
    case_b = _make_case(session_factory, pid, rid, tp, name="用例B", expected="预期B")
    dataset = _make_dataset(client, pid, [case_a, case_b])

    # 只漂移 A 的预期（换成完全无关的内容，避免相似度阈值误判为部分覆盖）：A 对照 A 的金标应失败，B 对照 B 的金标应通过
    with session_factory() as db:
        db.get(TestCase, case_a).expected_result = "申请发票并完成支付后再发货"
        db.commit()

    run_id, detail = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "dataset", "source_ref": f"dataset:{dataset['id']}",
        "metrics": {"reference_match": True},
    })
    assert detail["total_samples"] == 2, "同测试点两条用例都必须进入评测，不得静默只取一条"
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"]
    by_ref = {item["target_ref"]: item for item in samples}
    ref_a = by_ref[f"case:{case_a}"]["rule_results"]["reference_match"]
    ref_b = by_ref[f"case:{case_b}"]["rule_results"]["reference_match"]
    assert ref_a["status"] == "failed", "A 的预期漂移必须被 A 自己的金标检出"
    assert ref_b["status"] == "passed", "B 不得被 A 的金标串配而误报"


def test_dataset_ambiguous_mapping_rejected(env):
    """原用例已不存在且同测试点有多条有效用例：关联不唯一必须明确报错，不能静默挑一条。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_a = _make_case(session_factory, pid, rid, tp, name="原始A")
    dataset = _make_dataset(client, pid, [case_a])
    from datetime import datetime

    with session_factory() as db:
        db.get(TestCase, case_a).deleted_at = datetime.utcnow()
        db.commit()
    _make_case(session_factory, pid, rid, tp, name="新B")
    _make_case(session_factory, pid, rid, tp, name="新C")
    created = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "dataset", "source_ref": f"dataset:{dataset['id']}",
        "metrics": {"reference_match": True},
    })
    assert created.status_code == 400, created.text
    assert "关联不唯一" in created.json()["detail"]


def test_dataset_all_targets_gone_rejected(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_a = _make_case(session_factory, pid, rid, tp, name="将删除A")
    dataset = _make_dataset(client, pid, [case_a])
    from datetime import datetime

    with session_factory() as db:
        db.get(TestCase, case_a).deleted_at = datetime.utcnow()
        db.commit()
    created = client.post("/api/evaluations/runs", json={
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "dataset", "source_ref": f"dataset:{dataset['id']}",
        "metrics": {"reference_match": True},
    })
    assert created.status_code == 400
    assert "没有可对照的有效用例" in created.json()["detail"]


# ---------------------------------------------------------------- 异常路径：无 Key / LLM 超时或坏 JSON

_sampling_seed_seq = [0]


def _seed_sampling_assets(session_factory):
    _sampling_seed_seq[0] += 1
    with session_factory() as db:
        project = Project(name=f"抽样降级项目-{_sampling_seed_seq[0]}")
        db.add(project)
        db.flush()
        req = Requirement(
            document_id=1, project_id=project.id, title="员工入职审批", description="审批后创建账号",
            reasoning_type="explicit", review_status="draft", priority="P1", fingerprint=f"fp-{id(session_factory)}",
        )
        db.add(req)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=req.id, title="审批通过后创建账号",
            source="requirement", review_status="draft", priority="P1",
            expected_behavior="创建成功", fingerprint=f"tp-{id(session_factory)}",
        )
        db.add(point)
        db.commit()
        return project.id


def test_sampling_run_no_key_degrades_but_rules_complete(env, monkeypatch):
    """无 AI Key：LLM 评审降级为 unavailable，确定性规则评测必须完成且 degraded 明确。"""
    client, session_factory = env
    pid = _seed_sampling_assets(session_factory)
    import app.evaluation.service as evaluation_service

    def no_key(*args, **kwargs):
        from app.core.llm_client import LLMUnavailableError

        raise LLMUnavailableError("LLM API key not configured")

    monkeypatch.setattr(evaluation_service, "call_structured", no_key)
    run = client.post("/api/evaluations/sampling", json={"project_id": pid}).json()
    assert run["status"] == "completed", "LLM 不可用不得阻断规则评测"
    samples = client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 50}).json()["items"]
    assert samples, "抽样任务必须有规则结果样本"
    assert all((item["judge_results"] or {}).get("status") == "unavailable" for item in samples)
    report = client.get(f"/api/evaluations/runs/{run['id']}/report").json()
    assert report["degraded"] is True
    assert "规则检查" in report["degraded_message"]
    assert report["metric_summary"], "规则评测结果必须保留"


def test_sampling_run_llm_timeout_or_bad_json_degrades(env, monkeypatch):
    """LLM 超时/坏 JSON（LLMGenerationError）同样必须降级并完成规则评测。"""
    client, session_factory = env
    pid = _seed_sampling_assets(session_factory)
    import app.evaluation.service as evaluation_service

    def boom(*args, **kwargs):
        raise LLMGenerationError("timeout or invalid json")

    monkeypatch.setattr(evaluation_service, "call_structured", boom)
    run = client.post("/api/evaluations/sampling", json={"project_id": pid}).json()
    assert run["status"] == "completed"
    samples = client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 50}).json()["items"]
    assert all((item["judge_results"] or {}).get("status") == "unavailable" for item in samples)
    report = client.get(f"/api/evaluations/runs/{run['id']}/report").json()
    assert report["degraded"] is True
    assert report["metric_summary"]


# ---------------------------------------------------------------- 不变量：评测与复核不改资产；软删除不进入任务

def test_evaluation_and_review_do_not_mutate_assets(env, monkeypatch):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_id = _make_case(session_factory, pid, rid, tp)
    dataset = _make_dataset(client, pid, [case_id])

    import app.evaluation.service as evaluation_service

    def fake_call(system, user, schema, **kwargs):
        from app.schemas import EvaluationJudgeFinding, EvaluationJudgeResult

        return EvaluationJudgeResult(
            findings=[EvaluationJudgeFinding(issue="建议人工复核", severity="low", quote="打开页面")]
        ), False

    monkeypatch.setattr(evaluation_service, "call_structured", fake_call)

    def snapshot():
        with session_factory() as db:
            case = db.get(TestCase, case_id)
            req = db.get(Requirement, rid)
            point = db.get(TestPoint, tp)
            return {
                "case": (case.name, case.status, case.expected_result, list(case.steps or []), case.version, case.deleted_at),
                "req": (req.title, req.review_status),
                "point": (point.title, point.review_status),
            }

    before = snapshot()
    run_id, _ = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "dataset", "source_ref": f"dataset:{dataset['id']}",
        "metrics": {"reference_match": True}, "judge": {"enabled": True},
    })
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"]
    reviewed = client.patch(
        f"/api/evaluations/runs/{run_id}/samples/{samples[0]['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "可复现问题，建议回灌"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["human_review_status"] == "confirmed_issue"
    assert snapshot() == before, "评测与人工复核不得改写正式需求/测试点/用例（含审核状态与版本）"


def test_soft_deleted_case_excluded_from_new_run(env):
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    _make_case(session_factory, pid, rid, tp, name="存活用例")
    gone = _make_case(session_factory, pid, rid, tp, name="已删除用例")
    from datetime import datetime

    with session_factory() as db:
        db.get(TestCase, gone).deleted_at = datetime.utcnow()
        db.commit()
    run_id, detail = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    })
    assert detail["total_samples"] == 1, "软删除用例不得进入新评测任务"
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"page": 1, "size": 20}).json()["items"]
    assert len(samples) == 1
    assert samples[0]["target_snapshot"]["name"] == "存活用例"


def test_sampling_run_project_isolation(env, monkeypatch):
    """docs/plans/53 修复 2：抽样任务幂等键必须含 project_id，跨项目不得复用。"""
    client, session_factory = env
    pid_a = _seed_sampling_assets(session_factory)
    pid_b = _seed_sampling_assets(session_factory)
    import app.evaluation.service as evaluation_service

    def no_key(*args, **kwargs):
        from app.core.llm_client import LLMUnavailableError

        raise LLMUnavailableError("LLM API key not configured")

    monkeypatch.setattr(evaluation_service, "call_structured", no_key)
    run_a = client.post("/api/evaluations/sampling", json={"project_id": pid_a}).json()
    run_b = client.post("/api/evaluations/sampling", json={"project_id": pid_b}).json()
    assert run_a["id"] != run_b["id"], "不同项目同一周必须各自创建抽样任务"
    assert run_a["project_id"] == pid_a
    assert run_b["project_id"] == pid_b
    assert run_a["source_ref"] == f"sampling:{pid_a}:{run_a['source_ref'].split(':')[-1]}"

    again_a = client.post("/api/evaluations/sampling", json={"project_id": pid_a}).json()
    assert again_a["id"] == run_a["id"], "同项目同周必须幂等复用"
    again_b = client.post("/api/evaluations/sampling", json={"project_id": pid_b}).json()
    assert again_b["id"] == run_b["id"]

    # 历史 source_ref 兼容：B 的标记改回旧格式（无 project_id），同项目仍复用、跨项目不复用
    with session_factory() as db:
        row = db.get(EvaluationRun, run_b["id"])
        week = row.source_ref.split(":")[-1]
        row.source_ref = f"sampling:{week}"
        db.commit()
    again_b2 = client.post("/api/evaluations/sampling", json={"project_id": pid_b}).json()
    assert again_b2["id"] == run_b["id"], "历史标记（无 project_id）同项目仍幂等复用"
    again_a2 = client.post("/api/evaluations/sampling", json={"project_id": pid_a}).json()
    assert again_a2["id"] == run_a["id"], "历史标记不得跨项目复用"


def test_samples_issue_filter_applied_before_pagination(env):
    """docs/plans/53 自查修复：issue 过滤必须在分页前生效（旧实现 total 虚高、翻页漏样本）。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    with session_factory() as db:
        run = EvaluationRun(
            project_id=pid, name="问题过滤任务", target_type="functional_testcase",
            source_type="manual_selection", status="completed", total_samples=3,
            scope_total=3, scope_truncated=False,
            config_snapshot={"metrics": {}, "judge": {"enabled": False}, "sample_limit": 200},
            target_snapshot=[],
        )
        db.add(run)
        db.flush()
        for i, codes in enumerate((["empty_expected"], [], ["empty_expected"])):
            db.add(EvaluationSampleResult(
                run_id=run.id, target_ref=f"case:{i}", target_snapshot={},
                rule_results={}, overall_status="failed", issue_codes=codes,
            ))
        db.commit()
        run_id = run.id
    page1 = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"issue": "empty_expected", "page": 1, "size": 1}).json()
    assert page1["total"] == 2, "total 必须按 issue 过滤（2 条命中，不是 3）"
    assert len(page1["items"]) == 1
    page2 = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"issue": "empty_expected", "page": 2, "size": 1}).json()
    assert len(page2["items"]) == 1, "第 2 页必须能取到第二条命中样本（旧实现分页后过滤会漏样本）"


def test_prior_review_reused_across_runs(env):
    """同一资产在后续任务中复用既有人工结论（prior_review），不重复追问。"""
    client, session_factory = env
    pid, rid, tp = _seed(session_factory)
    case_id = _make_case(session_factory, pid, rid, tp)
    run_id_1, _ = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    })
    samples_1 = client.get(f"/api/evaluations/runs/{run_id_1}/samples", params={"page": 1, "size": 20}).json()["items"]
    assert samples_1[0]["prior_review"] is None
    client.patch(
        f"/api/evaluations/runs/{run_id_1}/samples/{samples_1[0]['id']}/review",
        json={"human_review_status": "misreport", "note": "此规则误报"},
    )
    run_id_2, _ = _run(client, {
        "project_id": pid, "target_type": "functional_testcase",
        "source_type": "requirement", "source_ref": f"requirement:{rid}",
    })
    samples_2 = client.get(f"/api/evaluations/runs/{run_id_2}/samples", params={"page": 1, "size": 20}).json()["items"]
    target = next(item for item in samples_2 if item["target_ref"] == f"case:{case_id}")
    assert target["prior_review"] == {"run_id": run_id_1, "status": "misreport", "note": "此规则误报"}
    assert target["human_review_status"] is None, "prior_review 只是复用展示，不得改写新任务样本结论"

    report_1 = client.get(f"/api/evaluations/runs/{run_id_1}/report").json()
    assert report_1["review_counts"].get("misreport") == 1

    # docs/plans/53 修复 4：改判后任务 B 独立更新，不得修改任务 A 的结论
    changed = client.patch(
        f"/api/evaluations/runs/{run_id_2}/samples/{target['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "改判：确认问题"},
    )
    assert changed.status_code == 200
    samples_1_after = client.get(f"/api/evaluations/runs/{run_id_1}/samples", params={"page": 1, "size": 20}).json()["items"]
    row_a = next(item for item in samples_1_after if item["target_ref"] == f"case:{case_id}")
    assert row_a["human_review_status"] == "misreport", "任务 A 的结论不得被任务 B 的改判覆盖"
    assert row_a["human_review_note"] == "此规则误报"
    samples_2_after = client.get(f"/api/evaluations/runs/{run_id_2}/samples", params={"page": 1, "size": 20}).json()["items"]
    row_b = next(item for item in samples_2_after if item["target_ref"] == f"case:{case_id}")
    assert row_b["human_review_status"] == "confirmed_issue"
    assert row_b["prior_review"] == {"run_id": run_id_1, "status": "misreport", "note": "此规则误报"}, "改判后 prior_review 仍指向历史结论"
