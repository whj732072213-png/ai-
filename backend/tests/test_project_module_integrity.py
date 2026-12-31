"""M1–M6 归属、归档、快照和事务边界。只使用内存库。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import e2e
from app.core import project_assets
from app.core.db import Base, get_db
from app.main import app
from app.models import E2ERun, E2EScenario, E2EScenarioVersion, E2ESourceScan, Project, ReviewRecord
from tests.test_e2e_project_isolation import CANDIDATE, VALID_STEPS


@pytest.fixture
def platform(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def dependency():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, dependency)
    with sessions() as db:
        db.add_all([Project(id=1, name="甲"), Project(id=2, name="乙")])
        db.flush()
        db.add(E2ESourceScan(id=3, project_id=1, candidates=[dict(CANDIDATE)]))
        db.add(E2ERun(id=4, project_id=1, status="passed"))
        db.commit()
    client = TestClient(app)
    try:
        yield client, sessions
    finally:
        client.close()
        engine.dispose()


IMPORT_PATH = "/api/e2e/source/candidates/import"
BODY = {"scan_id": 3, "candidate_index": 0}


def test_candidates_do_not_ignore_selected_project(platform):
    client, _ = platform
    path = "/api/e2e/source/candidates?scan_id=3&project_id="
    assert client.get(path + "1").status_code == 200
    assert client.get(path + "2").status_code == 404


def test_archive_rejects_late_import_and_keeps_run(platform):
    client, sessions = platform
    assert client.delete("/api/projects/1?confirm=true").status_code == 200
    assert client.post(IMPORT_PATH, json=BODY).status_code == 400
    with sessions() as db:
        assert db.query(E2EScenario).count() == 0
        assert db.get(E2ERun, 4).project_id == 1
        assert db.get(E2ESourceScan, 3).candidates[0]["imported_scenario_id"] is None


def test_candidate_import_creates_one_version_and_one_audit(platform):
    client, sessions = platform
    response = client.post(IMPORT_PATH, json=BODY)
    assert response.status_code == 200, response.text
    sid = response.json()["id"]
    assert client.post(IMPORT_PATH, json=BODY).status_code == 409
    with sessions() as db:
        assert db.get(E2ESourceScan, 3).candidates[0]["imported_scenario_id"] == sid
        assert db.query(E2EScenarioVersion).filter_by(scenario_id=sid).one().version == 1
        assert db.query(ReviewRecord).filter_by(target_id=sid, target_type="e2e_scenario").count() == 1


@pytest.mark.parametrize("candidate", [True, False])
def test_web_audit_error_cannot_leave_partial_asset(platform, monkeypatch, candidate):
    client, sessions = platform

    def fail_record(*args, **kwargs):
        raise RuntimeError("模拟审计失败")

    monkeypatch.setattr(e2e, "audit_record", fail_record)
    with pytest.raises(RuntimeError, match="模拟审计失败"):
        if candidate:
            client.post(IMPORT_PATH, json=BODY)
        else:
            client.post("/api/e2e/scenarios", json={
                "name": "新场景", "code": "T-1", "steps": VALID_STEPS, "project_id": 1,
            })
    with sessions() as db:
        assert db.query(E2EScenario).count() == 0
        assert db.query(E2EScenarioVersion).count() == 0
        assert db.get(E2ESourceScan, 3).candidates[0]["imported_scenario_id"] is None


def test_archive_requires_preview_flow_and_records_impact(platform):
    client, sessions = platform
    path = "/api/projects/1"
    assert client.patch(path, json={"name": "甲", "status": "archived"}).status_code == 400
    assert client.post(IMPORT_PATH, json=BODY).status_code == 200
    preview = client.delete(path).json()["affected"]
    assert preview["e2e_scenarios"] == 1
    with sessions() as db:
        assert not db.query(ReviewRecord).filter_by(target_type="project", action="archive").count()
    saved = client.delete(path + "?confirm=true").json()
    assert saved["affected"] == preview
    assert client.patch(path, json={"name": "甲", "status": "active"}).status_code == 200
    with sessions() as db:
        assert db.query(E2EScenario).one().deleted_at is not None
        assert db.query(ReviewRecord).filter_by(target_type="project", action="archive").one().after["affected"] == preview
        assert db.get(E2ERun, 4).status == "passed"
        assert db.query(ReviewRecord).filter_by(target_type="project", action="restore").count() == 1


def test_project_stats_includes_registered_extensions(platform, monkeypatch):
    client, _ = platform
    monkeypatch.setitem(project_assets._COUNT_PROVIDERS, "extension", lambda db, pid: {"new_metric": pid})
    assert client.get("/api/projects/1/stats").json()["new_metric"] == 1
