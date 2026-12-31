"""Suite reference IDs have one identity across input, history and deletion checks."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.e2e import e2e_router
from app.core.db import Base, get_db
from app.models import E2EScenario, E2ESuite, Project, ReviewRecord


PHASES = ("setup_refs", "scenario_refs", "teardown_refs")


@pytest.fixture
def sandbox():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        project = Project(name="合成引用项目")
        db.add(project)
        db.flush()
        scenario = E2EScenario(name="合成场景", code="synthetic-ref", project_id=project.id)
        db.add(scenario)
        db.flush()
        suite = E2ESuite(name="原始业务链", project_id=project.id)
        db.add(suite)
        db.commit()
        ids = {"project": project.id, "scenario": scenario.id, "suite": suite.id}

    def override():
        with factory() as db:
            yield db

    app = FastAPI()
    app.include_router(e2e_router)
    app.dependency_overrides[get_db] = override
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, factory, ids
    engine.dispose()


@pytest.mark.parametrize("phase", PHASES)
@pytest.mark.parametrize("assigned", [False, True])
def test_numeric_string_refs_are_normalized_and_protect_scenario(sandbox, phase, assigned):
    client, factory, ids = sandbox
    response = client.post("/api/e2e/suites", json={
        "name": "数字字符串兼容", "project_id": ids["project"] if assigned else None,
        phase: [{"scenario_id": str(ids["scenario"]), "version": 1}],
    })
    assert response.status_code == 200, response.text
    stored = client.get(f"/api/e2e/suites/{response.json()['id']}").json()
    assert stored[phase] == [{"scenario_id": ids["scenario"], "version": 1}]
    assert client.delete(f"/api/e2e/scenarios/{ids['scenario']}").status_code == 409
    with factory() as db:
        assert db.get(E2EScenario, ids["scenario"]).deleted_at is None


@pytest.mark.parametrize("phase", PHASES)
def test_historical_numeric_string_reference_blocks_deletion(sandbox, phase):
    client, factory, ids = sandbox
    with factory() as db:
        suite = db.get(E2ESuite, ids["suite"])
        setattr(suite, phase, [{"scenario_id": str(ids["scenario"]), "version": 1}])
        db.commit()
    response = client.delete(f"/api/e2e/scenarios/{ids['scenario']}")
    assert response.status_code == 409, response.text
    with factory() as db:
        assert db.get(E2EScenario, ids["scenario"]).deleted_at is None
        assert db.query(ReviewRecord).filter_by(target_type="e2e_scenario", action="delete").count() == 0


@pytest.mark.parametrize("phase", PHASES)
def test_historical_numeric_string_refs_allow_metadata_only_update(sandbox, phase):
    client, factory, ids = sandbox
    with factory() as db:
        setattr(db.get(E2ESuite, ids["suite"]), phase, [{"scenario_id": str(ids["scenario"]), "version": 1}])
        db.commit()
    response = client.put(f"/api/e2e/suites/{ids['suite']}", json={"name": "重命名业务链"})
    assert response.status_code == 200, response.text
    assert client.delete(f"/api/e2e/scenarios/{ids['scenario']}").status_code == 409


@pytest.mark.parametrize("method", ["post", "put"])
@pytest.mark.parametrize("invalid_id", [None, True, 1.5, "invalid", "1.5", "1_0", 0, -1, [], {}, 2**63])
def test_invalid_reference_id_is_rejected_before_any_write(sandbox, method, invalid_id):
    client, factory, ids = sandbox
    path = "/api/e2e/suites" if method == "post" else f"/api/e2e/suites/{ids['suite']}"
    response = getattr(client, method)(path, json={
        "name": "不应保存", "scenario_refs": [{"scenario_id": invalid_id, "version": 1}],
    })
    assert response.status_code in (400, 422), response.text
    with factory() as db:
        assert db.query(E2ESuite).count() == 1
        assert db.get(E2ESuite, ids["suite"]).name == "原始业务链"
        assert db.get(E2ESuite, ids["suite"]).scenario_refs == []
        assert db.query(ReviewRecord).count() == 0


def test_numeric_string_cannot_hide_duplicate_reference(sandbox):
    client, factory, ids = sandbox
    response = client.post("/api/e2e/suites", json={
        "name": "重复引用", "scenario_refs": [
            {"scenario_id": ids["scenario"]}, {"scenario_id": str(ids["scenario"])},
        ],
    })
    assert response.status_code == 400, response.text
    assert "重复引用" in response.text
    with factory() as db:
        assert db.query(E2ESuite).count() == 1
