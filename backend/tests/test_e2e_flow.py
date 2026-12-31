"""38 号 F2 业务链（setup/main/teardown）后端回归：三阶段快照/严格前置/链策略合并/阶段统计/residue。"""
import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.config import settings
from app.core.crypto import encrypt
from app.core.db import Base, get_db
from app.e2e import service
from app.main import app
from app.models import E2EEnvironment, E2EScenario, E2ESuite

STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]


def _setup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/flow.db", connect_args={"check_same_thread": False})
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


def _scenario(factory, code, approved=True):
    db = factory()
    sc = E2EScenario(name=code, code=code, steps=STEPS, review_status="approved" if approved else "draft", enabled=True)
    db.add(sc)
    db.commit()
    sc_id = sc.id
    db.close()
    return sc_id


def _suite(factory, setup_ids, main_ids, teardown_ids, config=None):
    db = factory()
    env = E2EEnvironment(name="e", code="e", base_url="http://127.0.0.1:9", isolated=True, enabled=True)
    db.add(env)
    db.flush()
    suite = E2ESuite(
        name="链",
        scenario_refs=[{"scenario_id": sid, "version": 1} for sid in main_ids],
        setup_refs=[{"scenario_id": sid, "version": 1} for sid in setup_ids],
        teardown_refs=[{"scenario_id": sid, "version": 1} for sid in teardown_ids],
        config=config or {},
        enabled=True,
    )
    db.add(suite)
    db.commit()
    ids = (env.id, suite.id)
    db.close()
    return ids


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


def _chain_result(run_id, setup="PASSED", main="PASSED", teardown="PASSED"):
    def entry(name, status, error=None):
        item = {"name": name + "-s", "phase": name, "status": status, "steps": [], "artifacts": {}, "cleanup": {}}
        if status == "PASSED":
            item["steps"] = [{"index": i, "action": step["action"], "status": "PASSED"}
                             for i, step in enumerate(STEPS)]
        if error:
            item["error"] = error
        return item

    scenarios = []
    counts = {"total": 0, "passed": 0, "failed": 0, "error": 0, "cancelled": 0, "skipped": 0}
    for name, status in (("setup", setup), ("main", main), ("teardown", teardown)):
        if status is None:
            continue
        scenarios.append(entry(name, status, {"code": "E2E_006", "message": "失败"} if status in ("FAILED", "ERROR") else None))
        counts["total"] += 1
        if status == "PASSED":
            counts["passed"] += 1
        elif status == "FAILED":
            counts["failed"] += 1
        elif status == "ERROR":
            counts["error"] += 1
        elif status == "CANCELLED":
            counts["cancelled"] += 1
        elif status == "SKIPPED":
            counts["skipped"] += 1
    decisive = [status for status in (setup, main) if status]  # teardown 不参与整链状态（residue 单独表达）
    overall = "PASSED" if decisive and all(status == "PASSED" for status in decisive) else ("ERROR" if "ERROR" in decisive else "FAILED")
    return {
        "runId": run_id,
        "status": overall,
        "durationMs": 10,
        "counts": counts,
        "scenarios": scenarios,
    }


def test_chain_task_contains_phases_vars_and_order(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    setup_id = _scenario(factory, "setup-s")
    main_id = _scenario(factory, "main-s")
    teardown_id = _scenario(factory, "teardown-s")
    env_id, suite_id = _suite(factory, [setup_id], [main_id], [teardown_id])
    captured = []

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        captured.append(json.loads(Path(task_file).read_text(encoding="utf-8")))
        Path(result_file).write_text(json.dumps(_chain_result(run_id)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id)
    task = captured[0]
    assert [sc["phase"] for sc in task["scenarios"]] == ["setup", "main", "teardown"]
    assert task["config"]["chainVars"]["chain_timestamp"]
    assert task["config"]["chainVars"]["chain_random_string"]
    assert task["config"]["flowOverallTimeoutMs"] == 1_800_000
    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["phase_breakdown"]["setup"]["passed"] == 1
    assert detail["phase_breakdown"]["main"]["passed"] == 1
    assert detail["phase_breakdown"]["teardown"]["passed"] == 1
    assert detail["residue"] is False
    # /steps 只含真实步骤（step_index>=0）
    steps = client.get(f"/api/e2e/runs/{run_id}/steps").json()["items"]
    assert all(step["step_index"] >= 0 for step in steps)
    _finish()


def test_chain_setup_unready_rejected(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    setup_id = _scenario(factory, "setup-draft", approved=False)
    main_id = _scenario(factory, "main-s")
    env_id, suite_id = _suite(factory, [setup_id], [main_id], [])
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    assert "未通过审核" in response.json()["detail"]
    _finish()


def test_chain_teardown_unready_rejected(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    main_id = _scenario(factory, "main-s")
    teardown_id = _scenario(factory, "teardown-draft", approved=False)
    env_id, suite_id = _suite(factory, [], [main_id], [teardown_id])
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    _finish()


def test_chain_config_merge_and_request_override(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    main_id = _scenario(factory, "main-s")
    env_id, suite_id = _suite(factory, [], [main_id], [], config={"flow": {"continue_on_failure": False, "reuse_session": True}})
    captured = []

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        captured.append(json.loads(Path(task_file).read_text(encoding="utf-8")))
        Path(result_file).write_text(json.dumps(_chain_result(run_id, setup=None, teardown=None)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "config": {"continue_on_failure": True}}
    ).json()["run_id"]
    _wait(client, run_id)
    task = captured[0]
    assert task["config"]["continue_on_failure"] is True  # 请求覆盖链策略
    assert task["config"]["reuseSession"] is True
    assert task["config"]["sessionStateFile"].endswith("session-state.json")
    snapshot = client.get(f"/api/e2e/runs/{run_id}").json()["config_snapshot"]
    assert snapshot["continue_on_failure"] is True and snapshot["reuse_session"] is True
    _finish()


def test_chain_residue_when_teardown_fails(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    setup_id = _scenario(factory, "setup-s")
    main_id = _scenario(factory, "main-s")
    teardown_id = _scenario(factory, "teardown-s")
    env_id, suite_id = _suite(factory, [setup_id], [main_id], [teardown_id])

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        Path(result_file).write_text(
            json.dumps(_chain_result(run_id, setup="PASSED", main="PASSED", teardown="FAILED")), encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["status"] == "passed"  # teardown 失败不覆盖主体结果
    assert status["summary"]["residue"] is True
    assert status["summary"]["phase_breakdown"]["teardown"]["failed"] == 1
    _finish()


def test_chain_setup_failure_skips_main_and_runs_teardown(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    setup_id = _scenario(factory, "setup-s")
    main_id = _scenario(factory, "main-s")
    teardown_id = _scenario(factory, "teardown-s")
    env_id, suite_id = _suite(factory, [setup_id], [main_id], [teardown_id])

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        Path(result_file).write_text(
            json.dumps(_chain_result(run_id, setup="FAILED", main="SKIPPED", teardown="PASSED")), encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["status"] == "failed"
    assert status["summary"]["phase_breakdown"]["main"]["skipped"] == 1
    assert status["summary"]["run_skipped"] == 1
    assert status["progress"]["completed"] == status["progress"]["total"] == 3
    _finish()


def test_legacy_suite_stays_main_phase(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    main_id = _scenario(factory, "main-s")
    env_id, suite_id = _suite(factory, [], [main_id], [])

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        Path(result_file).write_text(json.dumps(_chain_result(run_id, setup=None, teardown=None)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id)
    assert status["status"] == "passed"
    assert status["summary"]["phase_breakdown"]["main"]["passed"] == 1
    _finish()


def test_form_auth_task_and_env_injection(tmp_path, monkeypatch):
    """F3：表单凭证经子进程环境变量注入；task.json 只含非敏感元信息；解密失败优雅降级。"""
    monkeypatch.setattr(settings, "secret_key", "f3-test-secret")
    db_factory = _setup(tmp_path, monkeypatch)[1]
    db = db_factory()
    env = E2EEnvironment(
        name="form", code="form-env", base_url="http://127.0.0.1:9",
        auth_config={"mode": "form", "username": "tester", "password_encrypted": encrypt("s3cret"),
                     "login_url": "/login", "success_locator": {"type": "text", "name": "欢迎"}},
        isolated=True, enabled=True,
    )
    db.add(env)
    db.commit()
    run = __import__("app.models", fromlist=["E2ERun"]).E2ERun(
        status="queued", environment_id=env.id, config_snapshot={"reuse_session": True}, scenario_snapshot=[]
    )
    db.add(run)
    db.commit()
    task = service.build_runner_task(run, env, Path(tmp_path))
    assert task["config"]["auth"]["loginUrl"] == "/login"
    assert task["config"]["auth"]["successLocator"] == {"type": "text", "name": "欢迎"}
    assert "s3cret" not in str(task)
    auth_env = service._auth_env(env)
    assert auth_env["ATP_E2E_AUTH_USERNAME"] == "tester"
    assert auth_env["ATP_E2E_AUTH_PASSWORD"] == "s3cret"
    # 解密失败（坏 token）→ 不注入密码（场景占位变量将 E2E_019），不抛异常
    env.auth_config = {"mode": "form", "username": "t", "password_encrypted": "bad-token"}
    db.commit()
    assert "ATP_E2E_AUTH_PASSWORD" not in service._auth_env(env)
    db.close()


def test_form_auth_env_reaches_runner(tmp_path, monkeypatch):
    """F3：worker 把凭证环境变量传给 launch_runner。"""
    monkeypatch.setattr(settings, "secret_key", "f3-test-secret")
    client, factory = _setup(tmp_path, monkeypatch)
    setup_id = _scenario(factory, "setup-login")
    env_id, suite_id = _suite(factory, [setup_id], [], [])
    db = factory()
    env = db.get(E2EEnvironment, env_id)
    env.auth_config = {"mode": "form", "username": "tester", "password_encrypted": encrypt("s3cret"), "login_url": "/login"}
    db.commit()
    db.close()
    captured = {}

    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        captured["extra_env"] = kwargs.get("extra_env")
        Path(result_file).write_text(json.dumps(_chain_result(run_id, setup="PASSED", main=None, teardown=None)), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id)
    assert captured["extra_env"] == {"ATP_E2E_AUTH_USERNAME": "tester", "ATP_E2E_AUTH_PASSWORD": "s3cret"}
    _finish()
