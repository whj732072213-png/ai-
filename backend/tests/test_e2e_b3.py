"""B3（P2-01/P2-02/P2-04/P2-05/P2-08）回归：配置传递、停用套件、字段完整性、项目一致性、场景级统计。"""
import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, get_db
from app.e2e import service
from app.main import app
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, E2ESuite, Project

STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]


def _setup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/b3.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(service, "_session_factory", factory)
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "runs"))

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), factory


def _finish():
    service.join_workers(8.0)
    app.dependency_overrides.clear()


def _seed(factory, *, project_id=None, suite_enabled=True, extra_draft=False):
    db = factory()
    env = E2EEnvironment(name="e", code="e", base_url="http://127.0.0.1:9", isolated=True, enabled=True, project_id=project_id)
    scenario = E2EScenario(name="s", code="s", steps=STEPS, review_status="approved", enabled=True, project_id=project_id)
    db.add_all([env, scenario])
    db.flush()
    refs = [{"scenario_id": scenario.id, "version": 1}]
    if extra_draft:
        draft = E2EScenario(name="draft", code="draft", steps=STEPS, review_status="draft", enabled=True, project_id=project_id)
        db.add(draft)
        db.flush()
        refs.append({"scenario_id": draft.id, "version": 1})
        db.commit()
        suite = E2ESuite(name="suite", scenario_refs=refs, enabled=suite_enabled, project_id=project_id)
    else:
        db.commit()
        suite = E2ESuite(name="suite", scenario_refs=refs, enabled=suite_enabled, project_id=project_id)
    db.add(suite)
    db.commit()
    ids = (env.id, scenario.id, suite.id)
    db.close()
    return ids


def _result(run_id, status="PASSED", counts=None, scenarios=None):
    return {
        "runId": run_id,
        "status": status,
        "durationMs": 10,
        "counts": counts or {"total": 1, "passed": 1, "failed": 0, "error": 0, "cancelled": 0, "skipped": 0},
        "scenarios": scenarios or [{"name": "s", "status": "PASSED", "steps": [
            {"index": i, "action": step["action"], "status": "PASSED"} for i, step in enumerate(STEPS)
        ], "artifacts": {}}],
    }


def _wait(client, run_id, statuses=("passed", "failed", "error", "cancelled"), timeout=8.0):
    import time

    deadline = time.monotonic() + timeout
    data = {}
    while time.monotonic() < deadline:
        data = client.get(f"/api/e2e/runs/{run_id}/status").json()
        if data["status"] in statuses:
            return data
        time.sleep(0.03)
    return data


def test_continue_on_failure_reaches_runner(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    captured = []

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        captured.append(json.loads(Path(task_file).read_text(encoding="utf-8")))
        Path(result_file).write_text(json.dumps(_result(run_id)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    env_id, _, suite_id = _seed(factory)
    run_id = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "config": {"continue_on_failure": False}}
    ).json()["run_id"]
    _wait(client, run_id)
    assert captured[0]["config"]["continue_on_failure"] is False

    # 历史缺键 → True
    run = E2ERun(id=999, config_snapshot={}, scenario_snapshot=[])
    assert service.build_runner_task(run, None, Path(tmp_path))["config"]["continue_on_failure"] is True
    _finish()


def test_disabled_suite_rejected(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "_start_worker", lambda run_id: None)
    env_id, _, suite_id = _seed(factory, suite_enabled=False)
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    assert "停用" in response.json()["detail"]
    _finish()


def test_skip_breakdown_suite_and_progress_terminal(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        Path(result_file).write_text(json.dumps(_result(run_id)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    env_id, _, suite_id = _seed(factory, extra_draft=True)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["summary"]["suite_skipped"] == 1
    assert status["summary"]["run_skipped"] == 0
    assert status["summary"]["skipped"] == 1
    assert status["progress"]["completed"] == status["progress"]["total"]
    _finish()


def test_failure_skip_recorded_separately(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    scenarios = [
        {"name": "s1", "status": "FAILED", "steps": [], "artifacts": {}, "error": {"code": "E2E_006", "message": "断言失败"}},
        {"name": "s2", "status": "SKIPPED", "steps": [], "error": {"code": "E2E_014", "message": "前序场景失败，跳过"}},
        {"name": "s3", "status": "SKIPPED", "steps": [], "error": {"code": "E2E_014", "message": "前序场景失败，跳过"}},
    ]

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        result = _result(
            run_id,
            status="FAILED",
            counts={"total": 3, "passed": 0, "failed": 1, "error": 0, "cancelled": 0, "skipped": 2},
            scenarios=scenarios,
        )
        Path(result_file).write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    db = factory()
    env = E2EEnvironment(name="e", code="e", base_url="http://127.0.0.1:9", isolated=True, enabled=True)
    items = [E2EScenario(name=f"s{i}", code=f"s{i}", steps=STEPS, review_status="approved", enabled=True) for i in range(3)]
    db.add_all([env, *items])
    db.flush()
    suite = E2ESuite(name="suite", scenario_refs=[{"scenario_id": item.id, "version": 1} for item in items], enabled=True)
    db.add(suite)
    db.commit()
    env_id, suite_id = env.id, suite.id
    db.close()

    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "config": {"continue_on_failure": False}}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["status"] == "failed"
    assert status["summary"]["run_skipped"] == 2
    assert status["summary"]["skipped"] == 2
    assert status["progress"]["completed"] == status["progress"]["total"] == 3
    # 场景级跳过行改由 /status 的 run_skipped 派生（/steps 只展示 step_index>=0 的真实步骤）
    db = factory()
    from app.models import E2EStepResult
    skip_rows = db.query(E2EStepResult).filter(E2EStepResult.run_id == run_id, E2EStepResult.action == "scenario:skipped").all()
    assert len(skip_rows) == 2 and all(row.error_code == "run" for row in skip_rows)
    db.close()
    _finish()


def test_cancelled_summary_and_progress(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        result = _result(
            run_id,
            status="CANCELLED",
            counts={"total": 1, "passed": 0, "failed": 0, "error": 0, "cancelled": 1, "skipped": 0},
            scenarios=[{"name": "s", "status": "CANCELLED", "steps": [], "artifacts": {}}],
        )
        Path(result_file).write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    env_id, _, suite_id = _seed(factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["status"] == "cancelled"
    assert status["summary"]["cancelled"] == 1
    assert status["progress"]["completed"] == status["progress"]["total"]
    _finish()


def test_environment_partial_update_preserves_fields(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    # 43 号 P2.4：project_id 必须指向存在的项目
    db = factory()
    project = Project(name="项目5")
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    created = client.post(
        "/api/e2e/environments",
        json={
            "name": "env", "code": "env", "base_url": "http://127.0.0.1:9", "project_id": pid,
            "browser_config": {"viewport": {"width": 1}}, "timeout_config": {"timeout_ms": 1},
            "enabled": False,
        },
    ).json()
    updated = client.put(
        f"/api/e2e/environments/{created['id']}",
        json={"name": "env2", "code": "env", "base_url": "http://127.0.0.1:9"},
    ).json()
    assert updated["project_id"] == pid
    assert updated["browser_config"] == {"viewport": {"width": 1}}
    assert updated["timeout_config"] == {"timeout_ms": 1}
    assert updated["enabled"] is False

    cleared = client.put(
        f"/api/e2e/environments/{created['id']}",
        json={"name": "env2", "code": "env", "base_url": "http://127.0.0.1:9", "project_id": None},
    ).json()
    assert cleared["project_id"] is None
    _finish()


def test_scenario_partial_update_preserves_fields_and_version(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    db = factory()
    project = Project(name="项目7")
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    created = client.post(
        "/api/e2e/scenarios",
        json={
            "name": "s", "code": "s", "steps": STEPS, "project_id": pid,
            "preconditions": [{"key": "v"}], "enabled": False,
        },
    ).json()
    assert created["enabled"] is False
    updated = client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": "s2", "code": "s"},
    ).json()
    assert updated["project_id"] == pid
    assert updated["preconditions"] == [{"key": "v"}]
    assert updated["enabled"] is False
    assert updated["steps"] == STEPS

    # 已审核场景只改名称：新版本快照保留未修改字段
    client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": ""})
    edited = client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": "s3", "code": "s"},
    ).json()
    assert edited["current_version"] == 2
    history = client.get(f"/api/e2e/scenarios/{created['id']}/history").json()["items"]
    latest = [item for item in history if item["version"] == 2][0]["snapshot"]
    assert latest["project_id"] == pid
    assert latest["preconditions"] == [{"key": "v"}]
    assert latest["enabled"] is False
    _finish()


def test_suite_partial_update_preserves_project_and_config(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    db = factory()
    project = Project(name="项目9")
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    created = client.post(
        "/api/e2e/suites",
        json={"name": "suite", "project_id": pid, "config": {"continue_on_failure": False}},
    ).json()
    client.put(f"/api/e2e/suites/{created['id']}", json={"name": "suite2"})
    updated = client.get(f"/api/e2e/suites/{created['id']}").json()
    assert updated["project_id"] == pid
    assert updated["config"] == {"continue_on_failure": False}
    _finish()


def test_cross_project_combinations(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "_start_worker", lambda run_id: None)

    # 不匹配：套件项目 1 / 环境项目 2
    db = factory()
    env = E2EEnvironment(name="e2", code="e2", base_url="http://127.0.0.1:9", isolated=True, project_id=2)
    scenario = E2EScenario(name="s", code="s", steps=STEPS, review_status="approved", project_id=1)
    db.add_all([env, scenario])
    db.flush()
    suite = E2ESuite(name="suite", scenario_refs=[{"scenario_id": scenario.id, "version": 1}], project_id=1)
    db.add(suite)
    db.commit()
    mismatch = client.post("/api/e2e/runs", json={"suite_id": suite.id, "environment_id": env.id})
    assert mismatch.status_code == 400
    assert "项目归属不一致" in mismatch.json()["detail"]

    # 全 NULL 允许
    env2 = E2EEnvironment(name="e3", code="e3", base_url="http://127.0.0.1:9", isolated=True, project_id=None)
    scenario2 = E2EScenario(name="s2", code="s2", steps=STEPS, review_status="approved", project_id=None)
    db.add_all([env2, scenario2])
    db.flush()
    suite2 = E2ESuite(name="suite2", scenario_refs=[{"scenario_id": scenario2.id, "version": 1}], project_id=None)
    db.add(suite2)
    db.commit()
    ok = client.post("/api/e2e/runs", json={"suite_id": suite2.id, "environment_id": env2.id})
    assert ok.status_code == 200
    run = client.get(f"/api/e2e/runs/{ok.json()['run_id']}").json()
    assert run["project_id"] is None
    db.query(E2ERun).filter(E2ERun.status.in_(("queued", "preparing", "running"))).update({"status": "passed"})
    db.commit()

    # 只有一个非空项目（其余 NULL）→ 允许，run 取该值
    env3 = E2EEnvironment(name="e4", code="e4", base_url="http://127.0.0.1:9", isolated=True, project_id=3)
    scenario3 = E2EScenario(name="s3", code="s3", steps=STEPS, review_status="approved", project_id=None)
    db.add_all([env3, scenario3])
    db.flush()
    suite3 = E2ESuite(name="suite3", scenario_refs=[{"scenario_id": scenario3.id, "version": 1}], project_id=None)
    db.add(suite3)
    db.commit()
    ok3 = client.post("/api/e2e/runs", json={"suite_id": suite3.id, "environment_id": env3.id})
    assert ok3.status_code == 200
    assert client.get(f"/api/e2e/runs/{ok3.json()['run_id']}").json()["project_id"] == 3
    db.close()
    _finish()
