"""非隔离环境拒绝主动交互；所有业务数据均为独立内存库合成夹具。"""
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.e2e import service, validation
from app.main import app
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2ESuite


OBSERVE = [{"action": "navigate", "url": "/"}, {"action": "assert_url", "expected": "/"}]
PROCEED = {"action": "click", "target": {"type": "role", "role": "button", "name": "Proceed"}}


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
    try:
        yield TestClient(app), factory, launched
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)
        engine.dispose()


def seed(factory, *, isolated=False, phase="single", placement="steps", interactive=True):
    with factory() as db:
        env = E2EEnvironment(name="合成环境", code="synthetic", base_url="http://127.0.0.1:19999", isolated=isolated)
        steps, cleanup = deepcopy(OBSERVE), []
        if interactive:
            if placement == "cleanup":
                cleanup = [deepcopy(PROCEED)]
            elif placement == "repeat":
                steps.insert(1, {"action": "repeat", "times": 1, "steps": [deepcopy(PROCEED)]})
            else:
                steps.insert(1, deepcopy(PROCEED))
        scenario = E2EScenario(name="合成交互场景", code="synthetic", steps=steps, cleanup_steps=cleanup,
                               requires_write=False, review_status="approved", enabled=True)
        db.add_all([env, scenario])
        db.flush()
        payload = {"environment_id": env.id, "scenario_ids": [scenario.id]}
        if phase != "single":
            refs = {phase: [{"scenario_id": scenario.id, "version": 1}]}
            suite = E2ESuite(name="合成业务链", **refs)
            db.add(suite)
            db.flush()
            payload = {"environment_id": env.id, "suite_id": suite.id}
        db.commit()
        return payload, scenario.id


@pytest.mark.parametrize("action", [
    "click", "fill", "select_option", "hover", "check", "uncheck", "check_table_row",
    "click_table_row", "select_modal_row", "check_all_visible", "future_action", None,
])
def test_interactions_and_unknown_actions_require_isolation(action):
    # 动作的风险不依赖目标文案、定位器类型、运行时条件或动态变量。
    assert validation.compute_requires_isolation([{"action": action}]) is True


@pytest.mark.parametrize("action", [
    "navigate", "reload", "wait_for", "assert_visible", "assert_hidden", "assert_text",
    "assert_count", "assert_url", "assert_value",
])
def test_observation_actions_do_not_require_isolation(action):
    assert validation.compute_requires_isolation([{"action": action}]) is False


@pytest.mark.parametrize("steps", [
    [None], {"action": "click"},
    [{"action": "repeat", "times": 1, "steps": [PROCEED]}],
    [{"action": "repeat", "times": 1, "steps": [{"action": "repeat", "steps": [PROCEED]}]}],
    [{**PROCEED, "when": {"condition": "count_eq", "target": {"type": "text", "name": "absent"}, "count": 0}}],
])
def test_nested_conditional_and_malformed_steps_cannot_hide_interaction(steps):
    assert validation.compute_requires_isolation(steps) is True


def test_observation_repeat_and_empty_cleanup_remain_compatible():
    assert validation.compute_requires_isolation([{"action": "repeat", "times": 1, "steps": OBSERVE}]) is False
    assert validation.compute_requires_isolation([]) is False


@pytest.mark.parametrize("phase", ["single", "setup_refs", "scenario_refs", "teardown_refs"])
@pytest.mark.parametrize("placement", ["steps", "cleanup", "repeat"])
def test_nonisolated_gate_checks_every_entry_phase_and_nested_location(sandbox, phase, placement):
    client, factory, launched = sandbox
    payload, scenario_id = seed(factory, phase=phase, placement=placement)

    response = client.post("/api/e2e/runs", json=payload)

    assert response.status_code == 400, response.text
    assert "主动交互" in response.json()["detail"]
    assert "isolated" in response.json()["detail"]
    assert launched == []
    with factory() as db:
        assert db.query(E2ERun).count() == 0
        scenario = db.get(E2EScenario, scenario_id)
        assert scenario.requires_write is False
        assert scenario.review_status == "approved"


@pytest.mark.parametrize("isolated,interactive", [(True, True), (False, False)])
def test_isolated_interaction_and_nonisolated_observation_controls(sandbox, isolated, interactive):
    client, factory, launched = sandbox
    payload, scenario_id = seed(factory, isolated=isolated, interactive=interactive)

    response = client.post("/api/e2e/runs", json=payload)

    assert response.status_code == 200, response.text
    assert launched == [response.json()["run_id"]]
    with factory() as db:
        run = db.get(E2ERun, response.json()["run_id"])
        assert run.scenario_snapshot[0]["requires_isolation"] is interactive
        assert run.scenario_snapshot[0]["requires_write"] is False
        assert db.get(E2EScenario, scenario_id).cleanup_steps == []


@pytest.mark.parametrize("phase", ["single", "scenario_refs"])
def test_retry_rechecks_environment_without_changing_original_run(sandbox, phase):
    client, factory, launched = sandbox
    payload, _ = seed(factory, isolated=True, phase=phase)
    created = client.post("/api/e2e/runs", json=payload)
    assert created.status_code == 200, created.text
    run_id = created.json()["run_id"]
    with factory() as db:
        run = db.get(E2ERun, run_id)
        run.status = "failed"
        snapshot = deepcopy(run.scenario_snapshot)
        db.get(E2EEnvironment, payload["environment_id"]).isolated = False
        db.commit()
    launched.clear()

    rejected = client.post(f"/api/e2e/runs/{run_id}/retry")

    assert rejected.status_code == 400, rejected.text
    assert "主动交互" in rejected.json()["detail"]
    assert launched == []
    with factory() as db:
        assert db.query(E2ERun).count() == 1
        assert db.get(E2ERun, run_id).scenario_snapshot == snapshot


def test_public_boundary_is_derived_without_changing_write_or_approval_contract(sandbox):
    client, _, _ = sandbox
    steps = [OBSERVE[0], PROCEED, OBSERVE[1]]
    validated = client.post("/api/e2e/scenarios/validate", json={"steps": steps})
    assert validated.status_code == 200, validated.text
    assert validated.json() == {"valid": True, "errors": [], "requires_write": False, "requires_isolation": True}
    created = client.post("/api/e2e/scenarios", json={"name": "Proceed", "code": "proceed", "steps": steps})
    assert created.status_code == 200, created.text
    assert created.json()["requires_isolation"] is True
    assert created.json()["requires_write"] is False
    scenario_id = created.json()["id"]
    approved = client.post(f"/api/e2e/scenarios/{scenario_id}/approve", json={})
    assert approved.status_code == 200, approved.text
    detail = client.get(f"/api/e2e/scenarios/{scenario_id}").json()
    assert detail["requires_isolation"] is True
    assert detail["review_status"] == "approved"
    assert detail["cleanup_steps"] == []


def test_explicit_write_still_requires_isolation_for_observation_only_steps(sandbox):
    client, _, _ = sandbox
    result = client.post("/api/e2e/scenarios/validate", json={
        "steps": OBSERVE, "requires_write": True, "cleanup_steps": [{"action": "reload"}],
    })
    assert result.status_code == 200, result.text
    assert result.json()["requires_write"] is True
    assert result.json()["requires_isolation"] is True
