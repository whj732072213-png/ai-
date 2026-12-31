"""方案 58 迭代 2A：页面探测/定位器验证 API 与 verification 更新。"""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e import probe as probe_service
from app.main import app
from app.models import Document, E2EEnvironment, E2ELocatorCheck, E2EScenario, Project, Requirement, TestCase, TestPoint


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


def _seed(factory, *, source_meta=None, source="manual"):
    db = factory()
    project = Project(name="Probe")
    db.add(project)
    db.flush()
    document = Document(name="PRD", fmt="markdown", content_hash="probe-h", raw="#", project_id=project.id)
    db.add(document)
    db.flush()
    requirement = Requirement(project_id=project.id, document_id=document.id, title="列表", review_status="approved")
    db.add(requirement)
    db.flush()
    point = TestPoint(project_id=project.id, requirement_id=requirement.id, title="点", review_status="approved")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="用例", case_type="functional", status="approved", steps=["打开 /list"], expected_result="列表", project_id=project.id, requirement_id=requirement.id)
    db.add(case)
    db.flush()
    scenario = E2EScenario(
        project_id=project.id,
        name="探测场景",
        code="probe-1",
        steps=[
            {"action": "navigate", "url": "/list"},
            {"action": "assert_text", "target": {"type": "text", "name": "员工列表"}, "expected": "员工列表"},
        ],
        cleanup_steps=[],
        source=source,
        source_type="testcase_ai" if source == "ai" else None,
        source_test_case_id=case.id if source == "ai" else None,
        source_test_point_id=point.id if source == "ai" else None,
        source_case_version=1 if source == "ai" else None,
        source_case_hash="h" if source == "ai" else None,
        source_meta=source_meta,
        review_status="draft",
        requires_write=False,
        requirement_id=requirement.id,
    )
    db.add(scenario)
    db.flush()
    env = E2EEnvironment(name="env", code="probe-env", base_url="http://127.0.0.1:4173", project_id=project.id, allow_origins=["http://127.0.0.1:4173"])
    db.add(env)
    db.commit()
    ids = {"project": project.id, "scenario": scenario.id, "env": env.id, "case": case.id}
    db.close()
    return ids


def _fake_result(status="PASSED", check_status="verified"):
    return {
        "status": status,
        "page": {"url": "http://127.0.0.1:4173/list", "title": "员工列表", "element_count": 2, "elements": [{"tag": "h1", "text": "员工列表"}]},
        "checks": [{"phase": "main", "index": 1, "action": "assert_text", "locator": {"type": "text", "name": "员工列表"}, "status": check_status, "match_count": 1 if check_status == "verified" else 0, "visible": check_status == "verified"}],
        "screenshot_path": "",
        "dom_excerpt": "员工列表",
        "error": None,
    }


def test_probe_persists_checks_and_sets_locator_verified(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, source="ai", source_meta={"meta_version": 2, "verification": {}})
    monkeypatch.setattr(probe_service, "run_probe", lambda scenario, env, url=None: _fake_result())
    response = client.post(f"/api/e2e/scenarios/{ids['scenario']}/probe", json={"environment_id": ids["env"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["summary"]["verified"] == 1
    assert data["page"]["element_count"] == 2
    db = factory()
    assert db.query(E2ELocatorCheck).count() == 1
    scenario = db.get(E2EScenario, ids["scenario"])
    assert scenario.source_meta["verification"]["locator"]["state"] == "verified"
    assert scenario.source_meta["verification"]["assertion"].get("state") != "verified"
    db.close()
    history = client.get(f"/api/e2e/scenarios/{ids['scenario']}/locator-checks").json()
    assert len(history["items"]) == 1
    app.dependency_overrides.clear()


def test_probe_multiple_keeps_locator_unverified(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, source="ai", source_meta={"meta_version": 2, "verification": {}})
    monkeypatch.setattr(probe_service, "run_probe", lambda scenario, env, url=None: _fake_result("FAILED", "multiple"))
    response = client.post(f"/api/e2e/scenarios/{ids['scenario']}/probe", json={"environment_id": ids["env"]})
    assert response.status_code == 200
    db = factory()
    scenario = db.get(E2EScenario, ids["scenario"])
    assert scenario.source_meta["verification"]["locator"]["state"] == "unverified"
    assert scenario.source_meta["verification"]["locator"]["ack_required"] is True
    db.close()
    app.dependency_overrides.clear()


def test_probe_failure_downgrades_approved_ai_scenario(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, source="ai", source_meta={"meta_version": 2, "verification": {}})
    db = factory()
    scenario = db.get(E2EScenario, ids["scenario"])
    scenario.review_status = "approved"
    db.commit()
    db.close()
    monkeypatch.setattr(probe_service, "run_probe", lambda scenario, env, url=None: _fake_result("FAILED", "not_found"))
    response = client.post(f"/api/e2e/scenarios/{ids['scenario']}/probe", json={"environment_id": ids["env"]})
    assert response.status_code == 200
    db = factory()
    scenario = db.get(E2EScenario, ids["scenario"])
    assert scenario.review_status == "draft"
    db.close()
    app.dependency_overrides.clear()


def test_probe_rejects_cross_project_env():
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    other = Project(name="Other")
    db.add(other)
    db.flush()
    env = E2EEnvironment(name="other", code="other-env", base_url="http://127.0.0.1:4173", project_id=other.id)
    db.add(env)
    db.commit()
    other_env = env.id
    db.close()
    response = client.post(f"/api/e2e/scenarios/{ids['scenario']}/probe", json={"environment_id": other_env})
    assert response.status_code == 400
    app.dependency_overrides.clear()


def test_manual_scenario_probe_does_not_fabricate_verification(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    monkeypatch.setattr(probe_service, "run_probe", lambda scenario, env, url=None: _fake_result())
    response = client.post(f"/api/e2e/scenarios/{ids['scenario']}/probe", json={"environment_id": ids["env"]})
    assert response.status_code == 200
    db = factory()
    scenario = db.get(E2EScenario, ids["scenario"])
    assert not scenario.source_meta
    db.close()
    app.dependency_overrides.clear()
