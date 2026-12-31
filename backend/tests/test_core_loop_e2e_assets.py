"""业务链三阶段的引用保护与执行项目校验，全部使用合成内存数据库。"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.e2e import service
from app.main import app
from app.models import E2ERun, E2EScenario, E2ESuite, Project, ReviewRecord


PHASE_REFS = ("setup_refs", "scenario_refs", "teardown_refs")
STEPS = [{"action": "navigate", "url": "/"}, {"action": "assert_url", "expected": "/"}]


@pytest.fixture
def sandbox(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        with factory() as db:
            yield db

    previous = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = override
    launched = []
    monkeypatch.setattr(service, "_start_worker", launched.append)
    with factory() as db:
        projects = [Project(name="合成项目 A"), Project(name="合成项目 B")]
        db.add_all(projects)
        db.commit()
        project_ids = [project.id for project in projects]
    yield TestClient(app), factory, project_ids, launched
    app.dependency_overrides.clear()
    app.dependency_overrides.update(previous)
    engine.dispose()


def make_scenario(client, code, project_id):
    response = client.post("/api/e2e/scenarios", json={
        "name": code, "code": code, "project_id": project_id, "steps": STEPS,
    })
    assert response.status_code == 200, response.text
    scenario = response.json()
    approved = client.post(f"/api/e2e/scenarios/{scenario['id']}/approve", json={})
    assert approved.status_code == 200, approved.text
    return scenario["id"]


def make_suite(client, name, project_id, refs, **extra):
    response = client.post("/api/e2e/suites", json={
        "name": name, "project_id": project_id, **refs, **extra,
    })
    assert response.status_code == 200, response.text
    return response.json()["id"]


def make_environment(client, project_id):
    response = client.post("/api/e2e/environments", json={
        "name": "合成环境", "code": "synthetic", "project_id": project_id,
        "base_url": "http://127.0.0.1:19999", "isolated": True,
    })
    assert response.status_code == 200, response.text
    return response.json()["id"]


@pytest.mark.parametrize("phase", PHASE_REFS)
@pytest.mark.parametrize("enabled", [True, False])
def test_scenario_delete_blocks_references_in_every_suite_phase(sandbox, phase, enabled):
    client, factory, (project_id, _), _ = sandbox
    scenario_id = make_scenario(client, "被引用场景", project_id)
    make_suite(client, "保留业务链", project_id, {phase: [{"scenario_id": scenario_id, "version": 1}]}, enabled=enabled)

    response = client.delete(f"/api/e2e/scenarios/{scenario_id}")

    assert response.status_code == 409, response.text
    assert "保留业务链" in str(response.json())
    with factory() as db:
        assert db.get(E2EScenario, scenario_id).deleted_at is None
        assert db.query(ReviewRecord).filter_by(target_type="e2e_scenario", target_id=scenario_id, action="delete").count() == 0


@pytest.mark.parametrize("deleted_suite", [False, True])
def test_scenario_delete_allows_no_live_suite_reference(sandbox, deleted_suite):
    client, factory, (project_id, _), _ = sandbox
    scenario_id = make_scenario(client, "可删除场景", project_id)
    if deleted_suite:
        suite_id = make_suite(client, "已删除业务链", project_id, {
            "setup_refs": [{"scenario_id": scenario_id, "version": 1}],
            "teardown_refs": [{"scenario_id": scenario_id, "version": 1}],
        })
        with factory() as db:
            db.get(E2ESuite, suite_id).deleted_at = datetime.now(timezone.utc)
            db.commit()

    response = client.delete(f"/api/e2e/scenarios/{scenario_id}")

    assert response.status_code == 200, response.text
    with factory() as db:
        assert db.get(E2EScenario, scenario_id).deleted_at is not None
        assert db.query(ReviewRecord).filter_by(target_type="e2e_scenario", target_id=scenario_id, action="delete").count() == 1


@pytest.mark.parametrize("phase", PHASE_REFS)
def test_run_rechecks_project_of_every_phase_after_asset_moves(sandbox, phase):
    client, factory, (project_a, project_b), launched = sandbox
    main_id = make_scenario(client, "主体", project_a)
    moved_id = make_scenario(client, "待改归属场景", project_a)
    refs = {"scenario_refs": [{"scenario_id": main_id, "version": 1}]}
    refs[phase] = [{"scenario_id": moved_id, "version": 1}]
    suite_id = make_suite(client, "项目 A 业务链", project_a, refs)
    environment_id = make_environment(client, project_a)
    response = client.put(f"/api/e2e/scenarios/{moved_id}", json={
        "name": "已移到项目 B", "code": "待改归属场景", "project_id": project_b,
    })
    assert response.status_code == 200, response.text
    assert client.post(f"/api/e2e/scenarios/{moved_id}/approve", json={}).status_code == 200

    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": environment_id})

    assert response.status_code == 400, response.text
    assert "不能跨项目组合执行" in str(response.json())
    assert "合成项目 B" in str(response.json())
    assert "已移到项目 B" in str(response.json())
    assert launched == []
    with factory() as db:
        assert db.query(E2ERun).count() == 0


@pytest.mark.parametrize("projected_phase", [None, *PHASE_REFS])
def test_unassigned_suite_preserves_single_nonnull_project_compatibility(sandbox, projected_phase):
    client, factory, (project_a, _), launched = sandbox
    refs = {}
    for phase in PHASE_REFS:
        scenario_id = make_scenario(client, phase, project_a if phase == projected_phase else None)
        refs[phase] = [{"scenario_id": scenario_id, "version": 1}]
    suite_id = make_suite(client, "未归属业务链", None, refs)
    environment_id = make_environment(client, None)

    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": environment_id})

    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    assert launched == [run_id]
    with factory() as db:
        run = db.get(E2ERun, run_id)
        assert run.project_id == (project_a if projected_phase else None)
        assert [item["phase"] for item in run.scenario_snapshot] == ["setup", "main", "teardown"]


def test_run_all_three_phases_in_same_project_remains_executable(sandbox):
    client, factory, (project_id, _), launched = sandbox
    refs = {phase: [{"scenario_id": make_scenario(client, phase, project_id), "version": 1}] for phase in PHASE_REFS}
    suite_id = make_suite(client, "同项目完整业务链", project_id, refs)
    environment_id = make_environment(client, project_id)

    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": environment_id})

    assert response.status_code == 200, response.text
    assert launched == [response.json()["run_id"]]
    with factory() as db:
        run = db.get(E2ERun, response.json()["run_id"])
        assert run.project_id == project_id
        assert run.total_count == 3
