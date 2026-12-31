"""docs/plans/29 阶段 2/3/4：自动评测、每周抽样、评审校准门禁、缺陷回灌回归测试。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.evaluation import service as evaluation_service
from app.main import app
from app.models import (
    Document,
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    RegressionConstraint,
    Requirement,
    TestPoint,
)


@pytest.fixture()
def client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    # run_analysis_job / 后台任务使用 SessionLocal → 改指测试库
    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)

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
        app.dependency_overrides.pop(get_db, None)


def _seed(client, session_factory):
    project_id = client.post("/api/projects", json={"name": "低成本评测项目"}).json()["id"]
    db = session_factory()
    from app.ingest.service import ingest_document

    document, _ = ingest_document(
        db, "prd.md", "# 员工管理\n\n员工入职需主管审批。审批通过后才能创建员工账号。", project_id=project_id
    )
    db.flush()
    req = Requirement(
        document_id=document.id, project_id=project_id, document_version_id=None,
        title="员工入职审批", description="审批通过后创建账号。",
        reasoning_type="explicit", review_status="draft", priority="P1", fingerprint="fp-a",
    )
    db.add(req)
    db.flush()
    point = TestPoint(
        project_id=project_id, requirement_id=req.id, title="审批通过后创建账号",
        source="requirement", review_status="draft", priority="P1",
        expected_behavior="创建成功", fingerprint="tp-a",
    )
    db.add(point)
    db.commit()
    ids = {"project": project_id, "document": document.id, "requirement": req.id, "testpoint": point.id}
    db.close()
    return ids


def test_auto_requirement_chain_idempotent(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)
    db = session_factory()

    first = evaluation_service.auto_evaluate_requirement_chain(
        db, project_id=ids["project"], document_id=ids["document"], job_id=101
    )
    assert first is not None and first.status == "completed"
    assert first.source_type == "auto"
    assert first.metric_summary["structure"]["denominator"] == 1

    second = evaluation_service.auto_evaluate_requirement_chain(
        db, project_id=ids["project"], document_id=ids["document"], job_id=101
    )
    assert second.id == first.id, "同 job 必须幂等复用自动评测任务"
    assert db.query(EvaluationRun).filter(EvaluationRun.source_type == "auto").count() == 1
    db.close()


def test_auto_testpoint_chain(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)
    db = session_factory()
    run = evaluation_service.auto_evaluate_testpoint_chain(
        db, project_id=ids["project"], requirement_id=ids["requirement"], job_id=202
    )
    assert run is not None and run.status == "completed"
    assert run.metric_summary["expected_verifiable"]["numerator"] == 1
    db.close()


def test_sampling_plan_and_run(client, monkeypatch):
    """抽样计划与任务物化（docs/plans/52 起 LLM 评审始终运行，测试环境固定降级为无 Key 保持密闭）。"""
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)

    def no_key(*args, **kwargs):
        from app.core.llm_client import LLMUnavailableError

        raise LLMUnavailableError("LLM API key not configured")

    monkeypatch.setattr(evaluation_service, "call_structured", no_key)
    plan = test_client.get("/api/evaluations/sampling-plan", params={"project_id": ids["project"]}).json()
    assert plan["week"]
    assert len(plan["items"]) >= 1
    assert all(item.get("chain") in ("requirement", "testpoint") for item in plan["items"])
    assert plan["counts"]["testcase"] == 0

    run = test_client.post("/api/evaluations/sampling", json={"project_id": ids["project"]}).json()
    assert run["status"] == "completed"
    assert run["total_samples"] == len(plan["items"])

    samples = test_client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 20}).json()
    assert len(samples["items"]) == run["total_samples"]
    sample = samples["items"][0]
    reviewed = test_client.patch(
        f"/api/evaluations/runs/{run['id']}/samples/{sample['id']}/review",
        json={"human_review_status": "approved", "note": "可直接采用", "duration_minutes": 3},
    ).json()
    assert reviewed["human_review_status"] == "approved"
    assert reviewed["human_review_minutes"] == 3, "抽检耗时必须回显，否则页面无法继续编辑/核对已填耗时"
    listed = test_client.get(
        f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 20}
    ).json()["items"]
    listed_sample = next(item for item in listed if item["id"] == sample["id"])
    assert listed_sample["human_review_minutes"] == 3
    # 重复创建同一周抽样任务 → 幂等复用
    again = test_client.post("/api/evaluations/sampling", json={"project_id": ids["project"]}).json()
    assert again["id"] == run["id"]


def test_judge_calibration_gate(client):
    """docs/plans/52 D1：校准=真实人机对照。只有人工复核数、没有 LLM 对照不得声称已校准。"""
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)
    db = session_factory()
    status = evaluation_service.judge_calibration_status(db)
    assert status["calibrated"] is False
    assert "筛查线索" in status["note"]

    run = EvaluationRun(
        project_id=ids["project"], name="校准样本任务", target_type="mixed", source_type="sampling",
        source_ref="sampling:test", status="completed", total_samples=20,
    )
    db.add(run)
    db.flush()
    for _ in range(20):
        db.add(
            EvaluationSampleResult(
                run_id=run.id, target_ref="requirement:1", target_snapshot={},
                rule_results={}, overall_status="passed", issue_codes=[],
                human_review_status="approved",
            )
        )
    db.commit()
    status = evaluation_service.judge_calibration_status(db)
    assert status["reviewed"] == 20
    assert status["comparable"] == 0, "没有 LLM 评审结论可对照时不得计入对照"
    assert status["calibrated"] is False, "20 条人工复核但无人机对照不得声称「评审器已校准」"
    assert "尚未达到校准验证条件" in status["note"]

    # 补齐 LLM 实际运行且与人一致（clean + approved）→ 满足校准门槛
    for row in db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all():
        row.judge_results = {"status": "ok", "findings": [], "calibrated": False, "signature": {"model": "calibration-fixture", "prompt_version": "v1"}}
    db.commit()
    status = evaluation_service.judge_calibration_status(db)
    assert status["comparable"] == 20
    assert status["agreement_rate"] == 100.0
    assert status["calibrated"] is True

    # 制造 5 条人机不一致（LLM flagged + 人 approved）→ 一致率 75% → 不得校准
    rows = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all()
    for row in rows[:5]:
        row.judge_results = {"status": "ok", "findings": [{"issue": "疑似问题", "severity": "medium", "quote": "原文"}], "calibrated": False, "signature": {"model": "calibration-fixture", "prompt_version": "v1"}}
    db.commit()
    status = evaluation_service.judge_calibration_status(db)
    assert status["calibrated"] is False
    assert status["agreement_rate"] == 75.0
    assert "未达 90% 校准门槛" in status["note"]
    assert "已校准" not in status["note"]
    db.close()


def test_regression_constraint_flow(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)

    created = test_client.post("/api/evaluations/regressions", json={
        "project_id": ids["project"],
        "chain": "requirement",
        "kind": "must_include",
        "note": "审批通过后创建账号",
        "evidence_quote": "审批通过后创建账号",
    })
    assert created.status_code == 200
    constraint_id = created.json()["id"]

    confirmed = test_client.patch(
        f"/api/evaluations/regressions/{constraint_id}", json={"status": "confirmed"}
    ).json()
    assert confirmed["status"] == "confirmed"

    checked = test_client.post("/api/evaluations/regressions/check", params={"project_id": ids["project"]}).json()
    assert checked["checked"] == 1
    assert checked["passed"] == 1

    must_not = test_client.post("/api/evaluations/regressions", json={
        "project_id": ids["project"],
        "chain": "requirement",
        "kind": "must_not",
        "note": "不得把未提及的支付方式当需求",
    }).json()
    test_client.patch(f"/api/evaluations/regressions/{must_not['id']}", json={"status": "confirmed"})
    checked2 = test_client.post("/api/evaluations/regressions/check", params={"project_id": ids["project"]}).json()
    assert checked2["passed"] == 2, "must_not 未命中应判通过"


def test_analysis_job_triggers_auto_evaluation(client, monkeypatch):
    """端到端：分析任务完成后自动产生需求链评测（hook 生效）。"""
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)

    from app.requirement.extractor import (
        ExtractedEvidence,
        ExtractedRequirement,
        RequirementExtractionResult,
    )

    def fake_extract(chunk, *args, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="员工管理",
                    title="员工入职审批",
                    description="审批通过后创建账号。",
                    reasoning_type="explicit",
                    evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号", section="员工管理")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake_extract)
    response = test_client.post(f"/api/documents/{ids['document']}/analyze", json={"wait": True})
    assert response.status_code == 200
    db = session_factory()
    auto_runs = db.query(EvaluationRun).filter(EvaluationRun.source_type == "auto").all()
    assert auto_runs, "分析完成后应自动创建需求链评测"
    assert auto_runs[0].status == "completed"
    db.close()
