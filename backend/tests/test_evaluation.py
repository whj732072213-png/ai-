"""AI 评测中心 P0 测试（PRD 第 13 节）。

覆盖：任务创建校验（项目/跨项目/类型/软删/空样本/快照）、规则指标（M01–M05）、
执行幂等、报告与人工复核、历史结果不受源用例修改影响。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import EvaluationRun, EvaluationSampleResult, GenerationBatch, Project, Requirement, TestCase, TestPoint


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


def _seed_project(session_factory, name="评测项目"):
    with session_factory() as db:
        project = Project(name=f"{name}-{id(session_factory)}")
        db.add(project)
        db.flush()
        requirement = Requirement(
            project_id=project.id, document_id=1, title="员工请假", description="员工请假申请。", fingerprint=f"fp-{id(session_factory)}"
        )
        db.add(requirement)
        db.flush()
        point = TestPoint(project_id=project.id, requirement_id=requirement.id, title="请假测试点", source="requirement", fingerprint=f"tp-{id(session_factory)}")
        db.add(point)
        db.flush()
        db.commit()
        return project.id, requirement.id, point.id


def _make_case(session_factory, project_id, requirement_id, point_id, name="用例", steps=None, expected="预期结果明确：状态变为已提交", batch_id=0, case_type="functional", deleted=False, stale=False, extra=None):
    with session_factory() as db:
        case = TestCase(
            project_id=project_id,
            requirement_id=requirement_id,
            test_point_id=point_id,
            name=name,
            steps=steps if steps is not None else ["打开页面", "填写信息", "提交"],
            expected_result=expected,
            case_type=case_type,
            batch_id=batch_id,
            stale=stale,
        )
        db.add(case)
        db.flush()
        case_id = case.id
        if deleted:
            from datetime import datetime

            case.deleted_at = datetime.utcnow()
        db.commit()
        return case_id


def _create_and_execute(client, body):
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    run_id = created.json()["id"]
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200, executed.text
    detail = client.get(f"/api/evaluations/runs/{run_id}").json()
    assert detail["status"] == "completed", detail
    return run_id, detail


def test_create_manual_selection_and_report(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)

    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]}
    )
    assert detail["total_samples"] == 1
    assert detail["metric_summary"]["structure_completeness"]["value"] == 100.0
    assert detail["metric_summary"]["traceability"]["value"] == 100.0

    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert report["metric_summary"]["duplicate_detection"]["count"] == 0
    assert "issue_distribution" in report


def test_create_requires_valid_project(env):
    client, _ = env
    created = client.post("/api/evaluations/runs", json={"project_id": 999999, "source_type": "manual_selection", "case_ids": [1]})
    assert created.status_code == 400
    assert "项目不存在" in created.json()["detail"]


def test_cross_project_cases_rejected(env):
    client, session_factory = env
    pid1, rid1, tp1 = _seed_project(session_factory, "A")
    pid2, rid2, tp2 = _seed_project(session_factory, "B")
    other_case = _make_case(session_factory, pid2, rid2, tp2)
    created = client.post(
        "/api/evaluations/runs", json={"project_id": pid1, "source_type": "manual_selection", "case_ids": [other_case]}
    )
    assert created.status_code == 400
    assert "不属于该项目" in created.json()["detail"]


def test_api_cases_excluded_from_functional_eval(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    _make_case(session_factory, pid, rid, tp, case_type="api")
    created = client.post(
        "/api/evaluations/runs", json={"project_id": pid, "source_type": "requirement", "source_ref": f"requirement:{rid}"}
    )
    assert created.status_code == 400
    assert "没有匹配到" in created.json()["detail"]


def test_deleted_and_stale_cases_excluded(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    _make_case(session_factory, pid, rid, tp, name="已删除", deleted=True)
    _make_case(session_factory, pid, rid, tp, name="已失效", stale=True)
    created = client.post(
        "/api/evaluations/runs", json={"project_id": pid, "source_type": "requirement", "source_ref": f"requirement:{rid}"}
    )
    assert created.status_code == 400
    assert "没有匹配到" in created.json()["detail"]


def test_structure_metric_flags_issues(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    bad = _make_case(session_factory, pid, rid, tp, name="", steps=[], expected="")
    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [bad]}
    )
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"]
    assert samples[0]["overall_status"] == "failed"
    issues = set(samples[0]["issue_codes"])
    assert {"empty_title", "empty_steps", "empty_expected"} <= issues
    assert detail["metric_summary"]["structure_completeness"]["value"] == 0.0


def test_vague_expected_is_needs_review_not_failed(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp, expected="成功")
    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]}
    )
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"]
    assert samples[0]["overall_status"] == "needs_review"
    summary = detail["metric_summary"]["expected_verifiability"]
    assert summary["vague_count"] == 1 and summary["failed_count"] == 0


def test_duplicate_detection(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    c1 = _make_case(session_factory, pid, rid, tp, name="提交请假申请", steps=["填表", "提交"], expected="状态为待审批")
    c2 = _make_case(session_factory, pid, rid, tp, name="提交请假申请", steps=["填表", "提交"], expected="状态为待审批")
    c3 = _make_case(session_factory, pid, rid, tp, name="提交请假申请", steps=["填表", "提交"], expected="状态为已驳回")
    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [c1, c2, c3]}
    )
    summary = detail["metric_summary"]["duplicate_detection"]
    assert summary["count"] == 1
    assert summary["denominator"] == 3


def test_similar_names_not_duplicates(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    c1 = _make_case(session_factory, pid, rid, tp, name="提交请假申请", steps=["步骤A"], expected="状态为待审批")
    c2 = _make_case(session_factory, pid, rid, tp, name="提交请假申请", steps=["步骤B不同"], expected="状态为待审批")
    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [c1, c2]}
    )
    assert detail["metric_summary"]["duplicate_detection"]["count"] == 0


def test_traceability_uses_point_to_requirement(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    with session_factory() as db:
        case = db.get(TestCase, cid)
        case.requirement_id = None  # 仅靠测试点追溯
        db.commit()
    _, detail = _create_and_execute(client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]})
    assert detail["metric_summary"]["traceability"]["value"] == 100.0


def test_execute_idempotent(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    run_id, _ = _create_and_execute(client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]})
    again = client.post(f"/api/evaluations/runs/{run_id}/execute")
    assert again.status_code == 409
    assert "重跑请新建任务" in again.json()["detail"]


def test_review_persists_and_does_not_touch_case(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    run_id, _ = _create_and_execute(client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]})
    sample = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"][0]
    reviewed = client.patch(
        f"/api/evaluations/runs/{run_id}/samples/{sample['id']}/review",
        json={"human_review_status": "misreport", "note": "误报"},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["human_review_status"] == "misreport"
    with session_factory() as db:
        case = db.get(TestCase, cid)
        assert case.name == "用例"
        assert case.status == "draft"


def test_history_uses_snapshot(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    run_id, _ = _create_and_execute(client, {"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]})
    with session_factory() as db:
        case = db.get(TestCase, cid)
        case.name = "被修改后的名称"
        db.commit()
    sample = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"][0]
    assert sample["target_snapshot"]["name"] == "用例"


def test_generation_batch_source(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    with session_factory() as db:
        batch = GenerationBatch(source="functional_case", status="completed")
        db.add(batch)
        db.flush()
        batch_id = batch.id
        db.commit()
    _make_case(session_factory, pid, rid, tp, batch_id=batch_id)
    run_id, detail = _create_and_execute(
        client, {"project_id": pid, "source_type": "generation_batch", "source_ref": f"generation_batch:{batch_id}"}
    )
    assert detail["total_samples"] == 1


def test_concurrent_execute_no_duplicate_samples(monkeypatch, tmp_path):
    import threading
    import time as time_module

    from app.evaluation import service as eval_service

    engine = create_engine(f"sqlite:///{tmp_path / 'eval_concurrent.db'}", connect_args={"check_same_thread": False, "timeout": 30})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    with session_factory() as db:
        project = Project(name="并发评测项目")
        db.add(project)
        db.flush()
        requirement = Requirement(project_id=project.id, document_id=1, title="并发需求", fingerprint="fp-conc")
        db.add(requirement)
        db.flush()
        point = TestPoint(project_id=project.id, requirement_id=requirement.id, title="并发测试点", source="requirement", fingerprint="tp-conc")
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
            name="并发用例", steps=["步骤一"], expected_result="状态为已提交", case_type="functional",
        )
        db.add(case)
        db.flush()
        run = EvaluationRun(
            project_id=project.id, name="并发评测", status="pending", target_type="functional_testcase",
            source_type="manual_selection", config_snapshot={"metrics": {}},
            target_snapshot=[{"case_id": case.id, "name": "并发用例", "steps": ["步骤一"], "expected_result": "状态为已提交", "requirement_id": requirement.id, "test_point_id": point.id}],
            total_samples=1,
        )
        db.add(run)
        db.commit()
        run_id = run.id

    original = eval_service._execute_samples

    def slow_execute(db, run):
        time_module.sleep(0.3)
        return original(db, run)

    monkeypatch.setattr(eval_service, "_execute_samples", slow_execute)
    barrier = threading.Barrier(4)
    outcomes: list[tuple[bool, int]] = []

    def worker():
        barrier.wait()
        with session_factory() as session:
            result, code = eval_service.execute_run(session, run_id, wait=True)
            outcomes.append((result.get("ok", False), code))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sum(1 for ok, _ in outcomes if ok) == 1
    assert sum(1 for _, code in outcomes if code == 409) == 3
    with session_factory() as session:
        count = session.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id).count()
        assert count == 1


def test_rerun_after_failure_clears_old_results(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    run_id = client.post(
        "/api/evaluations/runs", json={"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]}
    ).json()["id"]
    with session_factory() as db:
        run = db.get(EvaluationRun, run_id)
        run.status = "failed"
        run.failed_samples = 2
        db.add(EvaluationSampleResult(run_id=run_id, target_ref="old:1", target_snapshot={}, overall_status="failed", rule_results={}))
        db.add(EvaluationSampleResult(run_id=run_id, target_ref="old:2", target_snapshot={}, overall_status="failed", rule_results={}))
        db.commit()

    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 200
    detail = client.get(f"/api/evaluations/runs/{run_id}").json()
    assert detail["status"] == "completed"
    assert detail["failed_samples"] == 0
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"]
    assert len(samples) == 1
    assert detail["metric_summary"]["structure_completeness"]["denominator"] == 1


def test_wait_execution_exception_marks_failed(monkeypatch, env):
    from app.evaluation import service as eval_service

    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    cid = _make_case(session_factory, pid, rid, tp)
    run_id = client.post(
        "/api/evaluations/runs", json={"project_id": pid, "source_type": "manual_selection", "case_ids": [cid]}
    ).json()["id"]

    def boom(db, run):
        raise RuntimeError("模拟执行异常")

    monkeypatch.setattr(eval_service, "_execute_samples", boom)
    executed = client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true"})
    assert executed.status_code == 500
    detail = client.get(f"/api/evaluations/runs/{run_id}").json()
    assert detail["status"] == "failed"
    assert "模拟执行异常" in (detail["error_message"] or "")
    assert detail["finished_at"] is not None


def test_overview_scoped_by_project(env):
    client, session_factory = env
    pid1, rid1, tp1 = _seed_project(session_factory, "A")
    pid2, _, _ = _seed_project(session_factory, "B")
    cid = _make_case(session_factory, pid1, rid1, tp1)
    _create_and_execute(client, {"project_id": pid1, "source_type": "manual_selection", "case_ids": [cid]})
    overview_a = client.get("/api/evaluations/overview", params={"project_id": pid1}).json()
    overview_b = client.get("/api/evaluations/overview", params={"project_id": pid2}).json()
    assert overview_a["total_runs"] == 1
    assert overview_b["total_runs"] == 0
    assert overview_b["total_samples"] == 0


def test_batches_api_lists_functional_batches(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    with session_factory() as db:
        batch = GenerationBatch(source="functional_case", status="completed")
        db.add(batch)
        db.flush()
        batch_id = batch.id
        db.commit()
    _make_case(session_factory, pid, rid, tp, batch_id=batch_id)
    batches = client.get("/api/evaluations/batches", params={"project_id": pid}).json()
    assert len(batches) == 1
    assert batches[0]["id"] == batch_id
    assert batches[0]["sample_count"] == 1


def test_create_run_rejects_all_metrics_off(env):
    client, session_factory = env
    pid, rid, tp = _seed_project(session_factory)
    _make_case(session_factory, pid, rid, tp)
    body = {
        "project_id": pid,
        "source_type": "manual_selection",
        "case_ids": [1],
        "metrics": {
            "structure_completeness": False,
            "association": False,
            "expected_verifiability": False,
            "duplicate_detection": False,
            "traceability": False,
        },
    }
    response = client.post("/api/evaluations/runs", json=body)
    assert response.status_code == 400
    assert "指标" in response.json()["detail"]
