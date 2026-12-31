"""方案 59 迭代 3：需求覆盖与统一只读报告。"""
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.e2e.case_draft import case_content_hash
from app.models import (
    Document,
    E2EArtifact,
    E2EEnvironment,
    E2EStepResult,
    E2ERun,
    E2EScenario,
    Execution,
    ExecutionResult,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), factory


def _seed(factory):
    db = factory()
    project = Project(name="Report")
    db.add(project)
    db.flush()
    document = Document(name="PRD", fmt="markdown", content_hash="report-h", raw="#", project_id=project.id)
    db.add(document)
    db.flush()
    req = Requirement(project_id=project.id, document_id=document.id, module_name="员工", title="查看列表", description="列表", review_status="approved", priority="P1")
    db.add(req)
    db.flush()
    point = TestPoint(project_id=project.id, requirement_id=req.id, module_name="员工", title="可查看", review_status="approved")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="查看列表用例", case_type="functional", status="approved", steps=["打开 /list", "验证列表"], expected_result="列表", project_id=project.id, requirement_id=req.id, module_name="员工", version=1)
    db.add(case)
    db.flush()
    scenario = E2EScenario(project_id=project.id, name="列表场景", code="report-scene", module="员工", steps=[{"action": "assert_visible"}], cleanup_steps=[], source="ai", source_type="testcase_ai", source_test_case_id=case.id, source_test_point_id=point.id, source_case_version=1, source_case_hash=case_content_hash(case), review_status="approved", requires_write=False, requirement_id=req.id)
    db.add(scenario)
    db.flush()
    env = E2EEnvironment(project_id=project.id, name="Web", code="web")
    db.add(env)
    db.flush()
    run = E2ERun(project_id=project.id, environment_id=env.id, status="passed", total_count=1, passed_count=1, scenario_snapshot=[{"scenario_id": scenario.id, "version": 1, "name": "列表场景"}])
    db.add(run)
    db.flush()
    for action in ("scenario:result", "assert_visible"):
        db.add(E2EStepResult(run_id=run.id, scenario_id=scenario.id, scenario_version=1, action=action, status="passed"))
    db.add(E2EArtifact(run_id=run.id, artifact_type="SCREENSHOT", relative_path="x.png", file_size=10))
    execution = Execution(name="API", status="completed", total=1, passed=1, case_ids=[case.id], project_id=project.id)
    db.add(execution)
    db.flush()
    db.add(ExecutionResult(execution_id=execution.id, case_id=case.id, status="passed"))
    db.commit()
    ids = {"project": project.id, "req": req.id, "case": case.id, "scenario": scenario.id, "run": run.id, "execution": execution.id, "document": document.id}
    db.close()
    return ids


def test_coverage_counts_and_state():
    client, factory = _setup()
    ids = _seed(factory)
    response = client.get(f"/api/reports/coverage?project_id={ids['project']}")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["summary"]["requirements"] == 1
    assert data["summary"]["with_testpoint"] == 1
    assert data["summary"]["with_case"] == 1
    assert data["summary"]["with_approved_case"] == 1
    assert data["summary"]["with_scenario"] == 1
    assert data["summary"]["with_approved_scenario"] == 1
    assert data["summary"]["executed"] == 1
    assert data["summary"]["passed"] == 1
    item = data["items"][0]
    assert item["coverage_state"] == "passed"
    assert item["counts"]["cases"] == 1
    assert item["last_execution"] is not None
    app.dependency_overrides.clear()


def test_report_separates_requirements_with_cases_from_unreviewed_design_work():
    client, factory = _setup()
    try:
        ids = _seed(factory)
        with factory() as db:
            point = db.query(TestPoint).one()
            for state, stale, removed in (("draft", False, False), ("needs_review", False, False),
                                          ("generated", False, False), ("draft", True, False),
                                          ("needs_review", False, True), ("rejected", False, False)):
                scope = dict(project_id=ids["project"], requirement_id=ids["req"], stale=stale,
                             deleted_at=datetime.now(timezone.utc) if removed else None)
                db.add(TestPoint(**scope, title="其他分支", review_status=state))
                db.add(TestCase(**scope, test_point_id=point.id, case_type="functional", name="其他分支", status=state))
            db.add(TestPoint(project_id=None, requirement_id=ids["req"], title="不同归属", review_status="draft"))
            db.commit()
        data = client.get("/api/reports/coverage", params={"project_id": ids["project"]}).json()
        assert data["summary"]["with_approved_case"] == 1
        assert data["summary"]["executed"] == 1
        for counts in (data["summary"], data["items"][0]["counts"]):
            assert counts["unreviewed_points"] == counts["unreviewed_cases"] == 3
        filtered = client.get("/api/reports/coverage", params={"module": "其他模块"}).json()
        assert filtered["summary"]["unreviewed_points"] == filtered["summary"]["unreviewed_cases"] == 0
    finally:
        app.dependency_overrides.clear()


def test_coverage_uncovered_states_and_filters():
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    project = db.get(Project, ids["project"])
    document = db.get(Document, ids["document"])
    no_point = Requirement(project_id=project.id, document_id=document.id, title="无测试点", review_status="approved")
    db.add(no_point)
    db.flush()
    point = TestPoint(project_id=project.id, requirement_id=no_point.id, title="点", review_status="approved")
    db.add(point)
    db.commit()
    no_point_id = no_point.id
    db.close()
    data = client.get(f"/api/reports/coverage?project_id={ids['project']}").json()
    states = {item["requirement"]["id"]: item["coverage_state"] for item in data["items"]}
    assert states[no_point_id] == "no_case"
    assert data["uncovered"]
    filtered = client.get(f"/api/reports/coverage?project_id={ids['project']}&module=不存在的模块").json()
    assert filtered["summary"]["requirements"] == 0
    app.dependency_overrides.clear()


def test_requirement_trace_contains_chain_and_artifacts():
    client, factory = _setup()
    ids = _seed(factory)
    response = client.get(f"/api/reports/requirements/{ids['req']}/trace")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["requirement"]["id"] == ids["req"]
    assert len(data["testpoints"]) == 1
    assert len(data["cases"]) == 1
    assert data["cases"][0]["last_execution"]["execution_id"] == ids["execution"]
    assert len(data["scenarios"]) == 1
    assert data["scenarios"][0]["last_run"]["id"] == ids["run"]
    assert data["e2e_runs"][0]["id"] == ids["run"]
    assert data["e2e_runs"][0]["artifacts"][0]["download_url"].startswith("/api/e2e/runs/")
    assert data["api_executions"][0]["execution_id"] == ids["execution"]
    app.dependency_overrides.clear()


def test_trace_404_and_project_isolation():
    client, factory = _setup()
    ids = _seed(factory)
    assert client.get("/api/reports/requirements/999999/trace").status_code == 404
    data = client.get("/api/reports/coverage?project_id=-1").json()
    assert data["summary"]["requirements"] == 0
    app.dependency_overrides.clear()
