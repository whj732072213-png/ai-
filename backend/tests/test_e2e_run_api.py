"""E2E 执行编排（WP2b）：任务创建/隔离门槛/并发闸/取消/恢复/重试/证据落库与下载（34 §9.6）。

通过 monkeypatch service.launch_runner 模拟 Runner（不依赖 node 环境）；
worker 线程使用被替换的 _session_factory（内存引擎），不触碰生产 storage。
"""
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, get_db
from app.e2e import paths, service
from app.main import app
from app.models import E2EArtifact, E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, E2ESuite, Project

STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]

WRITE_STEPS = [
    {"action": "navigate", "url": "/form"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
    {"action": "assert_text", "target": {"type": "text", "name": "保存成功"}, "expected": "保存成功"},
]


def _setup(tmp_path, monkeypatch):
    # 文件库：worker 线程与 API 请求会话各持独立连接（StaticPool 单连接会在多线程下事务交错）
    engine = create_engine(f"sqlite:///{tmp_path}/e2e-test.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr(service, "_session_factory", session_factory)
    monkeypatch.setattr(settings, "e2e_runs_root", str(Path(tmp_path) / "runs"))
    return TestClient(app), session_factory


def _finish():
    service.join_workers(8.0)
    app.dependency_overrides.clear()


def _seed(session_factory, *, isolated=True, requires_write=False, approved=True):
    # 包含登录点击的编排夹具必须在隔离环境执行；拒绝路径仍显式传 isolated=False。
    db = session_factory()
    suffix = uuid.uuid4().hex[:6]
    env = E2EEnvironment(
        name="沙箱环境",
        code=f"sb-{suffix}",
        base_url="http://127.0.0.1:8100",
        isolated=isolated,
        allow_origins=["http://127.0.0.1:8100"],
    )
    db.add(env)
    db.flush()
    scenario = E2EScenario(
        name="恢复冒烟",
        code=f"s1-{suffix}",
        steps=WRITE_STEPS if requires_write else STEPS,
        cleanup_steps=[{"action": "navigate", "url": "/list"}] if requires_write else [],
        requires_write=requires_write,
        review_status="approved" if approved else "draft",
    )
    db.add(scenario)
    db.flush()
    suite = E2ESuite(name="冒烟套件", scenario_refs=[{"scenario_id": scenario.id, "version": 1}])
    db.add(suite)
    db.commit()
    ids = (env.id, scenario.id, suite.id)
    db.close()
    return ids


def _happy_runner(monkeypatch, captured=None):
    def fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        if captured is not None:
            captured.append(json.loads(Path(task_file).read_text(encoding="utf-8")))
        if kwargs.get("on_start"):
            kwargs["on_start"](4321)  # P2-09：模拟真实 Popen.pid 落库
        on_event({"type": "scenario_started", "browserPid": 4242})
        for step in STEPS:
            on_event({"type": "step_done", "index": STEPS.index(step), "action": step["action"], "status": "PASSED"})
        artifact_dir = task_file.parent / "scenario-1"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        screenshot = artifact_dir / "failure.png"
        screenshot.write_bytes(b"png-bytes")
        result = {
            "runId": run_id,
            "status": "PASSED",
            "durationMs": 1234,
            "counts": {"total": 1, "passed": 1, "failed": 0, "error": 0, "cancelled": 0, "skipped": 0},
            "scenarios": [
                {
                    "name": "恢复冒烟",
                    "status": "PASSED",
                    "steps": [
                        {"index": 0, "action": "navigate", "status": "PASSED", "durationMs": 10, "errorCode": "", "errorMessage": ""},
                        {"index": 1, "action": "click", "status": "PASSED", "durationMs": 20, "errorCode": "", "errorMessage": ""},
                        {"index": 2, "action": "assert_text", "status": "PASSED", "durationMs": 30, "errorCode": "", "errorMessage": ""},
                    ],
                    "artifacts": {"screenshotPath": str(screenshot), "tracePath": None},
                    "error": None,
                }
            ],
        }
        on_event({"type": "scenario_done", "scenarioIndex": 0, "status": "PASSED"})
        result_file.write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", fake)
    return fake


def _wait(client, run_id, statuses, timeout=8.0):
    deadline = time.monotonic() + timeout
    data = {}
    while time.monotonic() < deadline:
        data = client.get(f"/api/e2e/runs/{run_id}/status").json()
        if data["status"] in statuses:
            return data
        time.sleep(0.05)
    raise AssertionError(f"等待状态 {statuses} 超时，当前 {data.get('status')}")


# ---------------------------------------------------------------- 主链路


def test_live_progress_counts_distinct_scenarios_without_publishing_results(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env_id, scenario_id, suite_id = _seed(factory)
    with factory() as db:
        suite = db.get(E2ESuite, suite_id)
        suite.setup_refs = [{"scenario_id": scenario_id, "version": 1}]
        db.commit()
    ready, finish = threading.Event(), threading.Event()

    def paused_runner(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        for sender, index in [(run_id + 1, 1), (run_id, True), (run_id, 2), (run_id, 0), (run_id, 0)]:
            on_event({"type": "scenario_done", "runId": sender, "scenarioIndex": index, "status": "PASSED"})
        ready.set()
        finish.wait(10)
        return 3  # Even a reported success is not evidence when the runner then crashes.

    monkeypatch.setattr(service, "launch_runner", paused_runner)
    try:
        rid = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
        assert ready.wait(5)
        path = f"/api/e2e/runs/{rid}"
        live = client.get(path + "/status").json()
        assert live["status"] == "running"
        assert live["progress"] == {"completed": 1, "total": 2}
        assert live["summary"]["passed"] == 0
        assert client.get(path).json()["completed"] == 1
        assert not client.get(path + "/steps").json()["items"]
        finish.set()
        done = _wait(client, rid, ("error",))
        assert done["summary"]["passed"] == 0 and done["progress"]["completed"] == 2
        service.join_workers()
        assert service.live_completed(rid) == 0
    finally:
        finish.set()
        _finish()


def test_run_happy_path_persists_everything(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory)
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 200
    run_id = response.json()["run_id"]

    status = _wait(client, run_id, ("passed", "error"))
    assert status["status"] == "passed"
    assert status["summary"]["passed"] == 1

    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["chromium_pid"] == 4242
    assert detail["runner_pid"] == 4321
    assert detail["total_count"] == 1
    assert len(detail["scenario_snapshot"]) == 1

    steps = client.get(f"/api/e2e/runs/{run_id}/steps").json()["items"]
    assert len(steps) == 3
    assert steps[0]["action"] == "navigate"
    assert steps[0]["status"] == "passed"

    artifacts = client.get(f"/api/e2e/runs/{run_id}/artifacts").json()["items"]
    assert len(artifacts) == 1
    assert artifacts[0]["artifact_type"] == "SCREENSHOT"

    download = client.get(f"/api/e2e/runs/{run_id}/artifacts/{artifacts[0]['id']}/download")
    assert download.status_code == 200
    assert download.content == b"png-bytes"
    _finish()


def test_run_isolation_gate(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    # 写操作场景 + 非 isolated 环境 → 400（隔离门槛硬性拦截）
    env_id, _, suite_id = _seed(session_factory, requires_write=True, isolated=False)
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    assert "隔离" in response.json()["detail"]

    # 写操作场景 + isolated 环境 → 放行
    env_id2, _, suite_id2 = _seed(session_factory, requires_write=True, isolated=True)
    assert client.post("/api/e2e/runs", json={"suite_id": suite_id2, "environment_id": env_id2}).status_code == 200
    _finish()


def test_run_skips_draft_scenarios(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory)
    db = session_factory()
    draft = E2EScenario(name="草稿场景", code="s2", steps=STEPS, review_status="draft")
    db.add(draft)
    db.flush()
    suite = db.get(E2ESuite, suite_id)
    suite.scenario_refs = suite.scenario_refs + [{"scenario_id": draft.id, "version": 1}]
    db.commit()
    db.close()

    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    run_id = response.json()["run_id"]
    status = _wait(client, run_id, ("passed", "error"))
    assert status["status"] == "passed"
    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["total_count"] == 1
    assert detail["skipped_count"] == 1
    _finish()


def test_run_all_draft_400(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory, approved=False)
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    _finish()


def test_run_concurrency_gate_429(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    release = threading.Event()

    def blocking_fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        on_event({"type": "scenario_started", "browserPid": 1})
        release.wait(timeout=10)
        result = {
            "runId": run_id, "status": "PASSED", "durationMs": 10,
            "counts": {"total": 1, "passed": 1, "failed": 0, "error": 0, "cancelled": 0, "skipped": 0},
            "scenarios": [{"name": "恢复冒烟", "status": "PASSED", "steps": [
                {"index": i, "action": step["action"], "status": "PASSED"} for i, step in enumerate(STEPS)
            ], "artifacts": {}}],
        }
        result_file.write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", blocking_fake)
    env_id, _, suite_id = _seed(session_factory)
    first = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert first.status_code == 200
    _wait(client, first.json()["run_id"], ("preparing", "running"))

    second = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert second.status_code == 429

    release.set()
    _wait(client, first.json()["run_id"], ("passed", "error"))
    _finish()


def test_concurrent_create_only_one_active_run(tmp_path, monkeypatch):
    """P1-04：两个请求同时越过“活跃检查”窗口时，锁必须保证只有一个成功。"""
    client, session_factory = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "_start_worker", lambda run_id: None)  # 不启动真实 worker，只验证闸门
    env_id, _, suite_id = _seed(session_factory)
    barrier = threading.Barrier(2)
    results: list[tuple[str, int]] = []

    def create_once():
        db = session_factory()
        try:
            barrier.wait(timeout=5)
            run = service.create_run(db, suite_id, env_id)
            results.append(("ok", run.id))
        except HTTPException as error:
            results.append(("err", error.status_code))
        finally:
            db.close()

    threads = [threading.Thread(target=create_once) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert sum(1 for kind, _ in results if kind == "ok") == 1
    assert [code for kind, code in results if kind == "err"] == [429]
    db = session_factory()
    assert db.query(E2ERun).filter(E2ERun.status.in_(("queued", "preparing", "running"))).count() == 1
    active = db.query(E2ERun).filter(E2ERun.status.in_(("queued", "preparing", "running"))).first()
    active.status = "passed"
    db.commit()
    db.close()

    # 前一任务结束后可正常创建下一次
    db = session_factory()
    try:
        run = service.create_run(db, suite_id, env_id)
        assert run.status == "queued"
    finally:
        db.close()


def test_run_cancel_marks_cancelled(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "_schedule_force_kill", lambda run_id: None)  # 测试不等待 20s watchdog
    release = threading.Event()

    def cancel_reacting_fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        on_event({"type": "scenario_started", "browserPid": 1})
        release.wait(timeout=10)
        result = {
            "runId": run_id, "status": "CANCELLED", "durationMs": 10,
            "counts": {"total": 1, "passed": 0, "failed": 0, "error": 0, "cancelled": 1, "skipped": 0},
            "scenarios": [{"name": "x", "status": "CANCELLED", "steps": [], "artifacts": {}, "error": {"code": "E2E_014", "message": "取消"}}],
        }
        result_file.write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", cancel_reacting_fake)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id, ("preparing", "running"))

    cancel = client.post(f"/api/e2e/runs/{run_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["cancel_requested"] is True
    release.set()
    status = _wait(client, run_id, ("cancelled",))
    assert status["status"] == "cancelled"

    db = session_factory()
    run = db.get(E2ERun, run_id)
    assert run.cancel_requested_at is not None
    db.close()
    # 取消后不得删除证据文件（cancel.flag 与任务目录保留）
    assert (paths.run_dir(run_id) / "cancel.flag").exists()
    _finish()


def test_cancelled_cleanup_not_executed_is_persisted(tmp_path, monkeypatch):
    """R1 P1-05：取消场景的清理状态落 E2EStepResult；不得伪装成功、不得覆盖 cancelled。"""
    client, session_factory = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(service, "_schedule_force_kill", lambda run_id: None)

    def cancel_cleanup_fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        on_event({"type": "scenario_started", "browserPid": 1})
        result = {
            "runId": run_id, "status": "CANCELLED", "durationMs": 10,
            "counts": {"total": 1, "passed": 0, "failed": 0, "error": 0, "cancelled": 1, "skipped": 0},
            "scenarios": [{
                "name": "x", "status": "CANCELLED", "steps": [], "artifacts": {},
                "cleanup": {"executed": False, "status": "NOT_EXECUTED", "reason": "cancelled_browser_closed", "steps": []},
            }],
        }
        result_file.write_text(json.dumps(result), encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", cancel_cleanup_fake)
    env_id, _, suite_id = _seed(session_factory, isolated=True, requires_write=True)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id, ("cancelled",))

    steps = client.get(f"/api/e2e/runs/{run_id}/steps").json()["items"]
    cleanup_rows = [step for step in steps if step["action"] == "cleanup:result"]
    assert len(cleanup_rows) == 1
    assert cleanup_rows[0]["status"] == "not_executed"
    assert "cancelled_browser_closed" in cleanup_rows[0]["error_message"]
    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["status"] == "cancelled"
    _finish()


def test_run_runner_exception_marks_error(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)

    def crash_fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        on_event({"type": "scenario_started", "browserPid": 1})
        raise RuntimeError("模拟 Runner 崩溃")

    monkeypatch.setattr(service, "launch_runner", crash_fake)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id, ("error",))
    assert "模拟 Runner 崩溃" in client.get(f"/api/e2e/runs/{run_id}").json()["error_summary"]
    _finish()


def test_run_runner_nonzero_exit_marks_error(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)

    def exit3_fake(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        on_event({"type": "scenario_started", "browserPid": 1})
        return 3

    monkeypatch.setattr(service, "launch_runner", exit3_fake)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    status = _wait(client, run_id, ("error",))
    assert "退出码 3" in client.get(f"/api/e2e/runs/{run_id}").json()["error_summary"]
    _finish()


def test_recover_interrupted_runs(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    db = session_factory()
    run = E2ERun(status="running", runner_pid=999999, chromium_pid=999998)
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()

    service.recover_interrupted_runs()
    db = session_factory()
    recovered = db.get(E2ERun, run_id)
    assert recovered.status == "interrupted"
    assert "重启中断" in recovered.error_summary
    db.close()
    _finish()


def test_run_retry_creates_new_run(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    retry = client.post(f"/api/e2e/runs/{run_id}/retry")
    assert retry.status_code == 200
    assert retry.json()["run_id"] != run_id
    _wait(client, retry.json()["run_id"], ("passed", "error"))
    db = session_factory()
    assert db.query(E2ERun).count() == 2  # 原结果保留 + 新任务
    db.close()
    _finish()


def test_retry_lineage_is_server_owned_and_persisted_before_worker(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, _, suite = _seed(factory)
    snapshots = {}

    def capture(run_id):
        with factory() as db:
            run = db.get(E2ERun, run_id)
            snapshots[run_id] = run.config_snapshot
            task = service.build_runner_task(run, db.get(E2EEnvironment, env), tmp_path)
            assert "retry_of_run_id" not in task["config"] and "retry_root_run_id" not in task["config"]
            run.status = "failed" if len(snapshots) == 1 else "passed"
            db.commit()

    monkeypatch.setattr(service, "_start_worker", capture)
    try:
        forged = {"retry_of_run_id": 51, "retry_root_run_id": 50}
        root = client.post("/api/e2e/runs", json={
            "suite_id": suite, "environment_id": env, "config": {"headless": False, **forged},
        }).json()["run_id"]
        assert snapshots[root].keys().isdisjoint(forged)
        first = client.post(f"/api/e2e/runs/{root}/retry", json=forged).json()["run_id"]
        second = client.post(f"/api/e2e/runs/{first}/retry").json()["run_id"]
        for current, previous in ((first, root), (second, first)):
            assert snapshots[current] == {**snapshots[root], "retry_of_run_id": previous, "retry_root_run_id": root}
            detail = client.get(f"/api/e2e/runs/{current}").json()
            assert detail["trigger_type"] == "retry"
            assert detail["config_snapshot"] == snapshots[current]
        rows = {row["id"]: row for row in client.get("/api/e2e/runs").json()["items"]}
        assert rows[root]["status"] == "failed"
        assert {key: row["config_snapshot"] for key, row in rows.items()} == snapshots
    finally:
        _finish()


def test_retry_lineage_stops_at_legacy_scenario_and_rejects_project_move(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, scenario, _ = _seed(factory)
    _happy_runner(monkeypatch)
    try:
        with factory() as db:
            # 旧记录仅知道重跑过，同环境、同场景、相邻编号不能证明来源。
            fields = {"environment_id": env, "scenario_snapshot": [{"scenario_id": scenario}], "status": "failed"}
            legacy = E2ERun(**fields, trigger_type="retry")
            db.add_all([E2ERun(**fields), legacy])
            db.commit()
        response = client.post(f"/api/e2e/runs/{legacy.id}/retry")
        new_id = response.json()["run_id"]
        _wait(client, new_id, service.TERMINAL_RUN_STATUSES)
        config = client.get(f"/api/e2e/runs/{new_id}").json()["config_snapshot"]
        assert config["retry_of_run_id"] == config["retry_root_run_id"] == legacy.id
        with factory() as db:
            project = Project(name="移入项目")
            db.add(project)
            db.flush()
            db.get(E2EScenario, scenario).project_id = project.id
            db.commit()
        assert client.post(f"/api/e2e/runs/{new_id}/retry").status_code == 400
        assert client.get("/api/e2e/runs").json()["total"] == 3
    finally:
        _finish()


def test_run_missing_env_or_suite_404(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    assert client.post("/api/e2e/runs", json={"suite_id": 999, "environment_id": 1}).status_code == 404
    env_id, _, _ = _seed(session_factory)
    assert client.post("/api/e2e/runs", json={"suite_id": 999, "environment_id": env_id}).status_code == 404
    _finish()


def test_artifact_download_rejects_path_traversal(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    db = session_factory()
    evil = E2EArtifact(run_id=run_id, artifact_type="LOG", relative_path="../../outside.txt", file_size=1)
    db.add(evil)
    db.commit()
    evil_id = evil.id
    db.close()
    assert client.get(f"/api/e2e/runs/{run_id}/artifacts/{evil_id}/download").status_code == 404
    assert client.get(f"/api/e2e/runs/{run_id}/artifacts/99999/download").status_code == 404
    _finish()


def test_artifact_retention_cleanup(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, _, suite_id = _seed(session_factory)
    run_id = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    db = session_factory()
    run = db.get(E2ERun, run_id)
    run.finished_at = datetime.now(timezone.utc) - timedelta(days=40)
    db.add(E2EArtifact(run_id=run_id, artifact_type="SCREENSHOT", relative_path="scenario-1/failure.png", file_size=9))
    db.commit()
    # 再放一个 active run，其目录不得被清理
    active = E2ERun(status="running")
    db.add(active)
    db.commit()
    active_id = active.id
    paths.ensure_run_dir(active_id)
    (paths.run_dir(active_id) / "keep.txt").write_text("keep", encoding="utf-8")
    db.close()

    service._cleanup_old_artifacts()

    db = session_factory()
    assert db.query(E2EArtifact).filter(E2EArtifact.run_id == run_id).count() == 0
    assert not paths.run_dir(run_id).exists()
    assert (paths.run_dir(active_id) / "keep.txt").exists()  # active 不受清理影响
    db.close()
    _finish()


# ---------------------------------------------------------------- 浏览器运行模式（headless 开关）


def test_run_default_headless_true(tmp_path, monkeypatch):
    """不传 headless → 落库 True，Runner 任务参数真实为 True（默认无头）。"""
    client, session_factory = _setup(tmp_path, monkeypatch)
    captured = []
    _happy_runner(monkeypatch, captured)
    env_id, _, suite_id = _seed(session_factory)
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 200
    run_id = response.json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["config_snapshot"]["headless"] is True
    assert captured and captured[0]["config"]["headless"] is True
    _finish()


def test_run_headless_false_persists_and_passed_to_runner(tmp_path, monkeypatch):
    """有头调试：config.headless=False → 落库 False，Runner 任务参数为 False。"""
    client, session_factory = _setup(tmp_path, monkeypatch)
    captured = []
    _happy_runner(monkeypatch, captured)
    env_id, _, suite_id = _seed(session_factory)
    response = client.post(
        "/api/e2e/runs",
        json={"suite_id": suite_id, "environment_id": env_id, "config": {"headless": False}},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["config_snapshot"]["headless"] is False
    assert captured and captured[0]["config"]["headless"] is False
    # 第二次执行不传 headless → 恢复默认无头（单次开关不改变系统默认）
    assert client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id}).status_code in (200, 429)
    _finish()


def test_build_runner_task_history_and_isolation(tmp_path):
    """历史记录无 headless 键 → 按 True（旧版固定无头）；两次不同配置的参数互不串用。"""
    run_old = E2ERun(id=1, status="queued", config_snapshot={"continue_on_failure": True}, scenario_snapshot=[])
    task_old = service.build_runner_task(run_old, None, Path(tmp_path))
    assert task_old["config"]["headless"] is True

    run_headed = E2ERun(id=2, status="queued", config_snapshot={"headless": False}, scenario_snapshot=[])
    run_headless = E2ERun(id=3, status="queued", config_snapshot={"headless": True}, scenario_snapshot=[])
    assert service.build_runner_task(run_headed, None, Path(tmp_path))["config"]["headless"] is False
    assert service.build_runner_task(run_headless, None, Path(tmp_path))["config"]["headless"] is True


def test_build_runner_task_auto_includes_base_url_origin(tmp_path):
    """易用性（外部验证发现）：环境只填 base_url 时，base_url 的 origin 自动纳入 allowOrigins，
    避免执行 fail-closed「缺少网络 allowlist」；已配置的 allow_origins 不丢失、不重复。"""
    run = E2ERun(id=9, status="queued", config_snapshot={}, scenario_snapshot=[])

    env_only_base = E2EEnvironment(name="e1", code="e1", base_url="http://127.0.0.1:8055", allow_origins=[])
    task = service.build_runner_task(run, env_only_base, Path(tmp_path))
    assert task["allowOrigins"] == ["http://127.0.0.1:8055"]

    env_with_extra = E2EEnvironment(
        name="e2", code="e2", base_url="http://127.0.0.1:8055",
        allow_origins=["https://cdn.example.com"],
    )
    task = service.build_runner_task(run, env_with_extra, Path(tmp_path))
    assert task["allowOrigins"] == ["http://127.0.0.1:8055", "https://cdn.example.com"]

    env_base_already_in = E2EEnvironment(
        name="e3", code="e3", base_url="http://127.0.0.1:8055",
        allow_origins=["http://127.0.0.1:8055"],
    )
    task = service.build_runner_task(run, env_base_already_in, Path(tmp_path))
    assert task["allowOrigins"] == ["http://127.0.0.1:8055"]

    assert service.build_runner_task(run, None, Path(tmp_path))["allowOrigins"] == []


def test_run_single_scenario(tmp_path, monkeypatch):
    """单场景试运行：suite_id 为空、快照 1 条、默认无头。"""
    client, session_factory = _setup(tmp_path, monkeypatch)
    captured = []
    _happy_runner(monkeypatch, captured)
    env_id, scenario_id, _ = _seed(session_factory)
    response = client.post(
        "/api/e2e/runs",
        json={"scenario_ids": [scenario_id], "environment_id": env_id, "config": {"headless": False}},
    )
    assert response.status_code == 200
    run_id = response.json()["run_id"]
    _wait(client, run_id, ("passed", "error"))

    detail = client.get(f"/api/e2e/runs/{run_id}").json()
    assert detail["suite_id"] is None
    assert detail["total_count"] == 1
    assert len(detail["scenario_snapshot"]) == 1
    assert detail["config_snapshot"]["headless"] is False
    assert captured and captured[0]["config"]["headless"] is False
    _finish()


def test_run_single_scenario_draft_rejected(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, scenario_id, _ = _seed(session_factory, approved=False)
    response = client.post("/api/e2e/runs", json={"scenario_ids": [scenario_id], "environment_id": env_id})
    assert response.status_code == 400
    assert "未通过审核" in response.json()["detail"]
    _finish()


def test_run_single_scenario_write_requires_isolated(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, scenario_id, _ = _seed(session_factory, isolated=False, requires_write=True)
    response = client.post("/api/e2e/runs", json={"scenario_ids": [scenario_id], "environment_id": env_id})
    assert response.status_code == 400
    assert "隔离" in response.json()["detail"]
    _finish()


def test_run_requires_exactly_one_target(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, scenario_id, suite_id = _seed(session_factory)
    neither = client.post("/api/e2e/runs", json={"environment_id": env_id})
    assert neither.status_code == 400
    both = client.post(
        "/api/e2e/runs",
        json={"suite_id": suite_id, "scenario_ids": [scenario_id], "environment_id": env_id},
    )
    assert both.status_code == 400
    _finish()


# ---------------------------------------------------------------- 0035 双模式（49 号 1b T2.3）

def test_run_execution_mode_defaults_to_smoke(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, scenario_id, suite_id = _seed(session_factory)
    created = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "config": {"headless": True}}
    )
    assert created.status_code == 200
    detail = client.get(f"/api/e2e/runs/{created.json()['run_id']}").json()
    assert detail["execution_mode"] == "smoke"
    _finish()


def test_run_execution_mode_whitelist_and_regression(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    _happy_runner(monkeypatch)
    env_id, scenario_id, suite_id = _seed(session_factory)
    bad = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "execution_mode": "full"}
    )
    assert bad.status_code == 400
    assert "execution_mode 不支持" in bad.json()["detail"]
    created = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "execution_mode": "regression"}
    )
    assert created.status_code == 200
    _wait(client, created.json()["run_id"], {"passed", "failed", "error", "cancelled"})
    detail = client.get(f"/api/e2e/runs/{created.json()['run_id']}").json()
    assert detail["execution_mode"] == "regression"
    _finish()


def test_run_retry_inherits_execution_mode(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    captured = []
    _happy_runner(monkeypatch, captured)
    env_id, scenario_id, suite_id = _seed(session_factory)
    created = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "execution_mode": "regression"}
    )
    assert created.status_code == 200
    _wait(client, created.json()["run_id"], {"passed", "failed", "error", "cancelled"})
    retried = client.post(f"/api/e2e/runs/{created.json()['run_id']}/retry")
    assert retried.status_code == 200
    _wait(client, retried.json()["run_id"], {"passed", "failed", "error", "cancelled"})
    detail = client.get(f"/api/e2e/runs/{retried.json()['run_id']}").json()
    assert detail["execution_mode"] == "regression"
    _finish()


def test_runner_task_carries_execution_mode(tmp_path, monkeypatch):
    client, session_factory = _setup(tmp_path, monkeypatch)
    captured = []
    _happy_runner(monkeypatch, captured)
    env_id, scenario_id, suite_id = _seed(session_factory)
    created = client.post(
        "/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id, "execution_mode": "regression"}
    )
    assert created.status_code == 200
    _wait(client, created.json()["run_id"], {"passed", "failed", "error", "cancelled"})
    assert captured, "Runner task 未被捕获"
    assert captured[0]["config"]["executionMode"] == "regression"
    _finish()


def test_late_progress_never_resurrects_terminal_run(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, _, suite = _seed(factory)
    happy = _happy_runner(monkeypatch)
    def late(task_file, result_file, cancel_file, on_event, run_id, **kw):
        with factory() as db:
            run = db.get(E2ERun, run_id)
            run.status = "interrupted"
            run.finished_at = datetime.now(timezone.utc)
            db.commit()
        return happy(task_file, result_file, cancel_file, on_event, run_id, **kw)
    monkeypatch.setattr(service, "launch_runner", late)
    try:
        rid = client.post("/api/e2e/runs", json={"suite_id": suite, "environment_id": env}).json()["run_id"]
        service.join_workers()
        with factory() as db:
            assert db.get(E2ERun, rid).status == "interrupted"
            assert not db.query(E2EStepResult).filter_by(run_id=rid).count()
    finally:
        _finish()


def test_missing_cleanup_rows_never_confirm_cleanup(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, _, suite = _seed(factory, requires_write=True)
    happy = _happy_runner(monkeypatch)
    def truncated(task_file, result_file, *args, **kw):
        happy(task_file, result_file, *args, **kw)
        result = json.loads(result_file.read_text())
        result["scenarios"][0]["cleanup"] = {"executed": True, "status":"PASSED", "steps":[]}
        result_file.write_text(json.dumps(result))
        return 0
    monkeypatch.setattr(service, "launch_runner", truncated)
    try:
        rid = client.post("/api/e2e/runs", json={"suite_id":suite,"environment_id":env}).json()["run_id"]
        data = _wait(client, rid, ("passed","error"))
        assert data["summary"]["residue"] is True
        assert client.get(f"/api/e2e/runs/{rid}").json()["residue"] is True
        steps = client.get(f"/api/e2e/runs/{rid}/steps").json()["items"]
        assert next(s for s in steps if s["action"] == "cleanup:result")["status"] != "passed"
    finally:
        _finish()


def test_history_list_and_detail_agree_on_skipped_and_mismatched_steps(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, _, suite = _seed(factory)
    _happy_runner(monkeypatch)
    try:
        ids = []
        for _ in range(2):
            rid = client.post("/api/e2e/runs", json={"suite_id": suite, "environment_id": env}).json()["run_id"]
            assert _wait(client, rid, ("passed", "error"))["status"] == "passed"
            ids.append(rid)
        for fault in ("skipped", "wrong_owner", "missing", "valid"):
            with factory() as db:
                step = db.query(E2EStepResult).filter_by(run_id=ids[0], action="click").one()
                original = step.scenario_id
                if fault == "skipped":
                    step.status = "skipped"
                if fault == "wrong_owner":
                    step.scenario_id = original + 50
                if fault == "missing":
                    step.step_index = 0
                db.commit()
                legacy = client.get("/api/e2e/runs").json()["items"]
                assert all("evidence_warning" not in r for r in legacy)
                items = client.get("/api/e2e/runs?include_evidence=true").json()["items"]
                rows = {r["id"]: r for r in items}
                assert rows[ids[1]]["evidence_warning"] == ""
                detail = client.get(f"/api/e2e/runs/{ids[0]}").json()
                assert detail["status"] == rows[ids[0]]["status"] == "passed"
                assert detail["residue"] is False
                polled = client.get(f"/api/e2e/runs/{ids[0]}/status").json()["summary"]
                assert detail["evidence_warning"] == rows[ids[0]]["evidence_warning"] == polled["evidence_warning"]
                assert bool(detail["evidence_warning"]) == (fault != "valid")
                if fault == "skipped":
                    assert "跳过" in detail["evidence_warning"]
                step.status, step.scenario_id, step.step_index = "passed", original, 1
                db.commit()
    finally:
        _finish()


def test_suite_preflight_each_phase_is_read_only_and_hides_secrets(tmp_path, monkeypatch):
    client, sessions = _setup(tmp_path, monkeypatch)
    try:
        env_id, scenario_id, suite_id = _seed(sessions)
        with sessions() as db:
            db.get(E2EEnvironment, env_id).auth_config = {"password_encrypted": "NEVER-RETURN"}
            draft = E2EScenario(name="先审核", code="draft", steps=STEPS, review_status="draft")
            db.add(draft)
            db.flush()
            suite = db.get(E2ESuite, suite_id)
            suite.setup_refs = [{"scenario_id": draft.id}]
            suite.scenario_refs = [{"scenario_id": draft.id}, {"scenario_id": scenario_id, "version": 4}]
            suite.teardown_refs = [{"scenario_id": scenario_id}]
            db.commit()
        params = {"environment_id": env_id, "suite_id": suite_id}
        response = client.get("/api/e2e/runs/preflight", params=params)
        assert response.status_code == 200, response.text
        assert "NEVER-RETURN" not in response.text and "登录成功" not in response.text
        data = response.json()
        assert not data["can_run"] and not data["preflight_key"]
        assert [(r["phase"], r["status"]) for r in data["items"]] == [
            ("setup", "blocked"), ("main", "skipped"), ("main", "ready"), ("teardown", "ready")]
        assert "审核" in data["items"][0]["reason"]
        assert data["items"][2]["ref_version"] == 4 and data["items"][2]["version"] == 1
        assert data["items"][2]["requires_isolation"] is True
        assert client.post("/api/e2e/runs", json=params).status_code == 400
        with sessions() as db:
            assert db.query(E2ERun).count() == 0
            assert db.get(E2EScenario, draft.id).review_status == "draft"
    finally:
        _finish()


def test_suite_preflight_rechecks_before_launch(tmp_path, monkeypatch):
    client, sessions = _setup(tmp_path, monkeypatch)
    launched = []
    monkeypatch.setattr(service, "_start_worker", launched.append)
    try:
        env_id, scenario_id, suite_id = _seed(sessions)
        params = {"environment_id": env_id, "suite_id": suite_id}
        with sessions() as db:
            draft = E2EScenario(name="稍后", code="another", steps=STEPS, review_status="draft")
            db.add(draft)
            db.flush()
            suite = db.get(E2ESuite, suite_id)
            suite.scenario_refs = [*suite.scenario_refs, {"scenario_id": draft.id}]
            db.commit()
        def preview():
            return client.get("/api/e2e/runs/preflight", params=params).json()
        first = preview()
        assert first["can_run"] and first["preflight_key"]
        assert first["items"][1]["status"] == "skipped"
        monkeypatch.setattr(service.case_draft_service, "_now_iso", lambda: "2026-12-30T11:25:32")
        assert first["preflight_key"] == preview()["preflight_key"]
        with sessions() as db:
            db.get(E2EScenario, scenario_id).current_version = 2
            db.commit()
        stale = client.post("/api/e2e/runs", json={**params, "preflight_key": first["preflight_key"]})
        assert stale.status_code == 409 and "重新检查" in stale.text
        second = preview()
        with sessions() as db:
            db.get(E2EEnvironment, env_id).base_url = "http://127.0.0.1:8102"
            db.commit()
        stale = client.post("/api/e2e/runs", json={**params, "preflight_key": second["preflight_key"]})
        assert stale.status_code == 409
        assert not launched
        fresh = preview()
        response = client.post("/api/e2e/runs", json={**params, "preflight_key": fresh["preflight_key"]})
        assert response.status_code == 200
        assert launched == [response.json()["run_id"]]
        with sessions() as db:
            run = db.get(E2ERun, launched[0])
            assert run.skipped_count == 1 and run.scenario_snapshot[0]["version"] == 2
        assert preview()["active_run_id"] == launched[0] and not preview()["can_run"]
    finally:
        _finish()


def test_suite_preflight_isolation_empty_project_and_deleted(tmp_path, monkeypatch):
    client, sessions = _setup(tmp_path, monkeypatch)
    try:
        env_id, scenario_id, suite_id = _seed(sessions, isolated=False)
        def preview():
            return client.get("/api/e2e/runs/preflight", params={"environment_id": env_id, "suite_id": suite_id}).json()
        data = preview()
        assert not data["can_run"] and "隔离" in data["items"][0]["reason"]
        with sessions() as db:
            db.get(E2EScenario, scenario_id).enabled = False
            db.commit()
        data = preview()
        assert not data["can_run"] and "停用" in data["items"][0]["reason"]
        assert "没有可执行" in data["errors"][0]
        with sessions() as db:
            db.get(E2ESuite, suite_id).project_id = 3
            db.get(E2EEnvironment, env_id).project_id = 4
            db.commit()
        assert "跨项目" in str(preview()["errors"])
        with sessions() as db:
            db.get(E2ESuite, suite_id).project_id = None
            db.get(E2EScenario, scenario_id).deleted_at = datetime.now(timezone.utc)
            db.commit()
        data = preview()
        assert not data["can_run"] and "不存在" in data["items"][0]["reason"]
        assert "恢复冒烟" not in str(data)
    finally:
        _finish()


def test_review_and_edit_reject_another_scenario_version(tmp_path, monkeypatch):
    client, sessions = _setup(tmp_path, monkeypatch)
    try:
        _, scenario_id, _ = _seed(sessions, approved=False)
        path = f"/api/e2e/scenarios/{scenario_id}"
        assert client.post(path + "/approve", json={"expected_version": 2}).status_code == 409
        assert client.put(path, json={"name": "意外覆盖", "code": "oops", "expected_version": 2}).status_code == 409
        assert client.get(path).json()["name"] == "恢复冒烟"
        row = client.get(path).json()
        guard = {"expected_version": 1, "expected_updated_at": row["updated_at"]}
        updated = client.put(path, json={**guard, "name": "新步骤", "code": row["code"]}).json()
        assert updated["current_version"] == 1
        assert client.post(path + "/approve", json=guard).status_code == 409
        assert client.post(path + "/approve", json={**guard, "expected_updated_at": updated["updated_at"]}).status_code == 200
    finally:
        _finish()

def test_suite_preflight_catches_incomplete_environment_without_contact(tmp_path, monkeypatch):
    client, sessions = _setup(tmp_path, monkeypatch)
    try:
        env_id, scenario_id, suite_id = _seed(sessions)
        with sessions() as db:
            env = db.get(E2EEnvironment, env_id)
            env.base_url = " "
            env.auth_config = {"mode": "form", "username": "do-not-leak"}
            db.get(E2EScenario, scenario_id).steps = [
                STEPS[0], {"action": "fill", "target": {"type": "label", "name": "口令"}, "value": "${auth_password}"},
                STEPS[-1],
            ]
            db.commit()
        params = {"environment_id": env_id, "suite_id": suite_id}
        preview = client.get("/api/e2e/runs/preflight", params=params).json()
        assert "地址" in str(preview["errors"]) and not preview["can_run"]
        assert "密码" in preview["items"][0]["reason"] and "do-not-leak" not in str(preview)
        with sessions() as db:
            env = db.get(E2EEnvironment, env_id)
            env.base_url = "http://127.0.0.1:1"
            env.auth_config = {**env.auth_config, "password_encrypted": "demo-synthetic"}
            db.commit()
        assert client.get("/api/e2e/runs/preflight", params=params).json()["can_run"]
    finally:
        _finish()


def _retry_fixture(tmp_path, monkeypatch, *, use_suite=True):
    client, factory = _setup(tmp_path, monkeypatch)
    env, scenario, suite = _seed(factory)
    starts = []

    def capture(run_id):
        starts.append(run_id)
        with factory() as db:
            db.get(E2ERun, run_id).status = "failed"
            db.commit()

    monkeypatch.setattr(service, "_start_worker", capture)
    args = {"suite_id": suite} if use_suite else {"scenario_ids": [scenario]}
    run_id = client.post("/api/e2e/runs", json={
        **args, "environment_id": env, "config": {"headless": False}, "execution_mode": "regression",
    }).json()["run_id"]
    return client, factory, starts, env, scenario, suite, run_id


def test_retry_preview_uses_current_scenario_but_keeps_original_lineage(tmp_path, monkeypatch):
    client, factory, starts, env, scenario, _, source = _retry_fixture(tmp_path, monkeypatch, use_suite=False)
    path = f"/api/e2e/runs/{source}"
    try:
        with factory() as db:
            current = db.get(E2EScenario, scenario)
            current.current_version += 1
            current.steps = [{"action": "navigate", "url": "/changed"}, *STEPS[1:]]
            target = db.get(E2EEnvironment, env)
            target.base_url = "https://someone:secret@demo.local:8100/app?access=private#hash"
            target.auth_config = {"password": "private", "username": "someone"}
            db.commit()
        response = client.get(path + "/retry-preflight")
        assert response.status_code == 200, response.text
        check = response.json()
        assert check["run_id"] == source and check["suite_id"] is None
        assert check["environment_name"] == "沙箱环境" and check["environment_id"] == env
        assert check["target"] == "https://demo.local:8100/app"
        assert not any(k in response.text for k in ("/changed", "private", "someone", "secret", "hash", "auth_config"))
        assert check["execution_mode"] == "regression" and check["headless"] is False
        assert check["items"][0]["version"] == 2 and check["original_count"] == 1
        assert len(check["changes"]) == 1 and "v1 → v2" in check["changes"][0]
        assert check["can_run"] and len(check["preflight_key"]) == 64 and not check["residue"]
        assert starts == [source] and client.get("/api/e2e/runs").json()["total"] == 1
        res = client.post(path + "/retry", json={"preflight_key": check["preflight_key"]})
        assert res.status_code == 200, res.text
        child = res.json()["run_id"]
        assert starts == [source, child]
        with factory() as db:
            assert db.get(E2ERun, source).scenario_snapshot[0]["version"] == 1
            replay = db.get(E2ERun, child)
            assert replay.scenario_snapshot[0]["version"] == 2
            assert replay.config_snapshot["retry_of_run_id"] == replay.config_snapshot["retry_root_run_id"] == source
            assert replay.execution_mode == "regression" and not replay.config_snapshot["headless"]
    finally:
        _finish()


def test_retry_confirmation_is_bound_to_origin_suite_environment_and_steps(tmp_path, monkeypatch):
    client, factory, starts, env, scenario, suite, source = _retry_fixture(tmp_path, monkeypatch)
    path = f"/api/e2e/runs/{source}"
    try:
        second = client.post("/api/e2e/runs", json={
            "suite_id": suite, "environment_id": env, "config": {"headless": False}, "execution_mode": "regression",
        }).json()["run_id"]
        first = client.get(path + "/retry-preflight")
        assert first.status_code == 200, first.text
        assert first.json()["changes"] == []
        key = first.json()["preflight_key"]
        assert client.post(f"/api/e2e/runs/{second}/retry", json={"preflight_key": key}).status_code == 409
        for bad in [None, "", "a" * 63, "x" * 65]:
            assert client.post(path + "/retry", json={"preflight_key": bad}).status_code == 422
        _, added, _ = _seed(factory)
        for field in ("add", "move", "remove", "environment", "steps", "mode"):
            with factory() as db:
                group = db.get(E2ESuite, suite)
                if field == "add":
                    group.scenario_refs = [*group.scenario_refs, {"scenario_id": added}]
                elif field == "move":
                    group.scenario_refs = list(reversed(group.scenario_refs))
                elif field == "remove":
                    group.scenario_refs = [{"scenario_id": scenario}]
                elif field == "environment":
                    db.get(E2EEnvironment, env).base_url = "http://127.0.0.1:8901"
                elif field == "steps":
                    db.get(E2EScenario, scenario).steps = [{"action": "navigate", "url": "/changed"}, *STEPS[1:]]
                else:
                    db.get(E2ERun, source).execution_mode = "smoke"
                db.commit()
            rejected = client.post(path + "/retry", json={"preflight_key": key})
            assert rejected.status_code == 409 and "重新" in rejected.text, (field, rejected.text)
            assert starts == [source, second] and client.get("/api/e2e/runs").json()["total"] == 2
            fresh = client.get(path + "/retry-preflight").json()
            if field in ("add", "move"):
                assert any("新增" in reason and f"#{added}" in reason for reason in fresh["changes"])
            if field == "steps":
                assert any("步骤" in reason for reason in fresh["changes"])
            assert fresh["can_run"] and fresh["preflight_key"] != key
            key = fresh["preflight_key"]
    finally:
        _finish()


def test_retry_preview_preserves_duplicates_phases_and_rejects_unverified_inputs(tmp_path, monkeypatch):
    client, factory, starts, env, scenario, suite, source = _retry_fixture(tmp_path, monkeypatch)
    path = f"/api/e2e/runs/{source}/retry-preflight"
    try:
        with factory() as db:
            group = db.get(E2ESuite, suite)
            group.setup_refs = [{"scenario_id": scenario}]
            group.scenario_refs = [{"scenario_id": scenario}, {"scenario_id": scenario}]
            group.teardown_refs = [{"scenario_id": scenario}]
            db.commit()
        response = client.get(path)
        assert response.status_code == 200, response.text
        plan = response.json()
        assert [(r["phase"], r["scenario_id"]) for r in plan["items"]] == [
            ("setup", scenario), ("main", scenario), ("main", scenario), ("teardown", scenario),
        ]
        assert len([msg for msg in plan["changes"] if "新增" in msg]) == 3
        with factory() as db:
            db.get(E2EScenario, scenario).review_status = "draft"
            db.commit()
        check = client.get(path).json()
        assert not check["can_run"] and check["preflight_key"] is None
        assert [r["status"] for r in check["items"]] == ["blocked", "skipped", "skipped", "blocked"]
        assert any("移除" in reason for reason in check["changes"])
        with factory() as db:
            db.get(E2ERun, source).status = "running"
            db.commit()
        assert client.get(path).status_code == 409
        assert starts == [source] and client.get("/api/e2e/runs").json()["total"] == 1
    finally:
        _finish()


def test_confirmed_web_run_stops_before_runner_if_target_changes_after_enqueue(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, scenario, _ = _seed(factory)
    queued, launched = [], []
    monkeypatch.setattr(service, "_start_worker", queued.append)
    _happy_runner(monkeypatch, launched)
    try:
        key = client.get(f"/api/e2e/scenarios/{scenario}/preflight?environment_id={env}").json()["preflight_key"]
        response = client.post("/api/e2e/runs", json={
            "scenario_ids": [scenario], "environment_id": env, "preflight_key": key,
        })
        assert response.status_code == 200, response.text
        run_id = response.json()["run_id"]
        assert queued == [run_id] and not launched
        with factory() as db:
            db.get(E2EEnvironment, env).base_url = "http://127.0.0.1:8100/other"
            db.commit()
        service._run_worker_body(run_id)
        assert not launched
        detail = client.get(f"/api/e2e/runs/{run_id}").json()
        assert detail["status"] == "error" and "环境已变化" in detail["error_summary"]
        fresh = client.get(f"/api/e2e/runs/{run_id}/retry-preflight").json()
        assert fresh["target"].endswith("/other") and any("环境" in msg for msg in fresh["changes"])
        retry = client.post(f"/api/e2e/runs/{run_id}/retry", json={"preflight_key": fresh["preflight_key"]})
        child = retry.json()["run_id"]
        service._run_worker_body(child)
        assert len(launched) == 1 and launched[0]["baseUrl"] == fresh["target"]
        assert client.get(f"/api/e2e/runs/{child}").json()["status"] == "passed"
    finally:
        _finish()


def test_retry_changes_use_visible_positions_including_skips_and_record_reordering(tmp_path, monkeypatch):
    client, factory, starts, env, first, suite, source = _retry_fixture(tmp_path, monkeypatch)
    try:
        _, draft, _ = _seed(factory, approved=False)
        _, added, _ = _seed(factory)
        with factory() as db:
            group = db.get(E2ESuite, suite)
            group.scenario_refs = [{"scenario_id": sid} for sid in (draft, first, added)]
            db.commit()
        plan = client.get(f"/api/e2e/runs/{source}/retry-preflight").json()
        assert [row["status"] for row in plan["items"]] == ["skipped", "ready", "ready"]
        assert len(plan["changes"]) == 1 and "本次第 3 项" in plan["changes"][0]
        created = client.post(f"/api/e2e/runs/{source}/retry", json={"preflight_key": plan["preflight_key"]})
        second = created.json()["run_id"]
        with factory() as db:
            group = db.get(E2ESuite, suite)
            group.scenario_refs = [{"scenario_id": sid} for sid in (draft, added, first)]
            db.commit()
        reordered = client.get(f"/api/e2e/runs/{second}/retry-preflight").json()
        assert len(reordered["changes"]) == 1 and "顺序已变化" in reordered["changes"][0]
        assert starts == [source, second]
    finally:
        _finish()


def test_retry_policy_matches_saved_snapshot_and_runner_with_per_field_fallbacks(tmp_path, monkeypatch):
    client, factory, starts, env, scene, suite, source = _retry_fixture(tmp_path, monkeypatch)
    path = f"/api/e2e/runs/{source}"
    current = {"continue_on_failure": False, "reuse_session": False, "flow_overall_timeout_ms": 80000}
    old = {"continue_on_failure": True, "reuse_session": True, "flow_overall_timeout_ms": 140000}
    timeout = {"timeout_ms": 3456, "navigation_timeout_ms": 9876, "overall_timeout_ms": 52000}
    runner_fields = {"continue_on_failure": "continue_on_failure", "reuse_session": "reuseSession",
                     "flow_overall_timeout_ms": "flowOverallTimeoutMs", "overall_timeout_ms": "overallTimeoutMs",
                     "timeout_ms": "timeoutMs", "navigation_timeout_ms": "navigationTimeoutMs", "headless": "headless"}
    try:
        for historical, suite_flow, expected, from_suite in [
            ({**old, **timeout, "headless": False}, current, old, set()),
            ({"reuse_session": True}, current, {**current, "reuse_session": True}, {"continue_on_failure", "flow_overall_timeout_ms"}),
            ({"flow_overall_timeout_ms": None}, current, current, set(current)),
            ({"flow_overall_timeout_ms": 0, "continue_on_failure": False}, old,
             {"flow_overall_timeout_ms": 0, "continue_on_failure": False, "reuse_session": True}, {"reuse_session"}),
            ({}, {}, service.FLOW_DEFAULTS, set()),
        ]:
            with factory() as db:
                parent = db.get(E2ERun, source)
                parent.config_snapshot = historical
                group = db.get(E2ESuite, suite)
                group.config = {"flow": suite_flow}
                group.setup_refs = [{"scenario_id": scene}]
                group.scenario_refs = [{"scenario_id": scene}] * 2
                db.commit()
            preview = client.get(path + "/retry-preflight")
            assert preview.status_code == 200, preview.text
            data = preview.json()
            plan = data["policy"]
            assert {k: plan[k] for k in expected} == expected
            effective = {**expected, **{k: historical.get(k) for k in timeout}, "headless": historical.get("headless", True)}
            sources = {k: "suite" if k in from_suite else "original" if historical.get(k) is not None else "default"
                       for k in runner_fields}
            assert plan["sources"] == sources
            assert data["headless"] == effective["headless"]
            assert {k: v for k, v in plan.items() if k != "sources"} == {k: v for k, v in effective.items() if k != "headless"}
            response = client.post(path + "/retry", json={"preflight_key": data["preflight_key"], "config": current})
            assert response.status_code == 200
            with factory() as db:
                run = db.get(E2ERun, response.json()["run_id"])
                task = service.build_runner_task(run, db.get(E2EEnvironment, env), tmp_path)
                assert all(run.config_snapshot[k] == effective[k] == task["config"][key] for k, key in runner_fields.items())
                assert bool(task["config"]["sessionStateFile"]) == effective["reuse_session"]
                assert db.get(E2ERun, source).config_snapshot == historical
        assert len(starts) == 6
    finally:
        _finish()


def test_retry_preview_blocks_unreadable_saved_timeout(tmp_path, monkeypatch):
    client, factory, starts, _, _, _, source = _retry_fixture(tmp_path, monkeypatch)
    try:
        for value in ("3000", True, -1):
            with factory() as db:
                db.get(E2ERun, source).config_snapshot = {"flow_overall_timeout_ms": value}
                db.commit()
            response = client.get(f"/api/e2e/runs/{source}/retry-preflight")
            assert response.status_code == 400 and "超时" in response.text
        assert starts == [source]
    finally:
        _finish()


def test_retry_inherited_session_needs_a_current_setup_before_any_main_or_teardown(tmp_path, monkeypatch):
    client, factory, starts, _, scene, suite, source = _retry_fixture(tmp_path, monkeypatch)
    path = f"/api/e2e/runs/{source}/retry-preflight"
    try:
        with factory() as db:
            db.get(E2ERun, source).config_snapshot = {"reuse_session": True}
            db.get(E2ESuite, suite).config = {"flow": {"reuse_session": False}}
            db.commit()
        blocked = client.get(path).json()
        assert not blocked["can_run"] and blocked["preflight_key"] is None
        assert any("复用" in reason and "前置" in reason for reason in blocked["errors"])
        with factory() as db:
            db.get(E2ESuite, suite).setup_refs = [{"scenario_id": scene}]
            db.commit()
        ready = client.get(path).json()
        assert ready["can_run"] and ready["preflight_key"]
        assert starts == [source]
    finally:
        _finish()


def test_historical_bad_counts_block_execution_and_preserve_raw_values(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, scenario, suite = _seed(factory)
    started = []
    monkeypatch.setattr(service, "_start_worker", started.append)
    click = {"action": "click", "target": {"type": "text", "name": "查看"}}
    try:
        for steps, cleanup, cause in [
            ([{"action": "repeat", "times": True, "steps": [click]}], [], "第 1 步"),
            ([{"action": "repeat", "times": 1, "steps": [{**click, "when": {"condition": "count_gt", "count": False}}]}], [], "子步骤 1"),
            (STEPS, [{**click, "match": "nth", "index": False}], "清理第 1 步"),
        ]:
            with factory() as db:
                old = db.get(E2EScenario, scenario)
                old.steps, old.cleanup_steps = steps, cleanup
                db.commit()
            check = client.get(f"/api/e2e/runs/preflight?suite_id={suite}&environment_id={env}").json()
            assert not check["can_run"] and check["preflight_key"] is None
            assert cause in check["items"][0]["reason"]
            response = client.post("/api/e2e/runs", json={"scenario_ids": [scenario], "environment_id": env})
            assert response.status_code == 400 and cause in response.text
            loaded = client.get(f"/api/e2e/scenarios/{scenario}").json()
            assert json.dumps([loaded["steps"], loaded["cleanup_steps"]]) == json.dumps([steps, cleanup])
        assert not started and client.get("/api/e2e/runs").json()["total"] == 0
    finally:
        _finish()


def test_unsupported_cleanup_loop_stops_before_main_and_preserves_legacy_steps(tmp_path, monkeypatch):
    client, factory = _setup(tmp_path, monkeypatch)
    env, scenario, suite = _seed(factory)
    started = []
    monkeypatch.setattr(service, "_start_worker", started.append)
    cleanup = [{"action": "repeat", "times": 1, "steps": [{"action": "navigate", "url": "/remove"}]}]
    try:
        payload = {"name": "待核对清理", "code": "unsafe", "steps": WRITE_STEPS, "cleanup_steps": cleanup}
        invalid = client.post("/api/e2e/scenarios/validate", json=payload).json()
        assert not invalid["valid"] and any("清理第 1 步" in msg and "循环" in msg for msg in invalid["errors"])
        assert client.post("/api/e2e/scenarios", json=payload).status_code == 400
        with factory() as db:
            db.get(E2EScenario, scenario).cleanup_steps = cleanup
            db.commit()
        preflight = client.get(f"/api/e2e/runs/preflight?suite_id={suite}&environment_id={env}").json()
        assert not preflight["can_run"] and "清理第 1 步" in preflight["items"][0]["reason"]
        for mode in ("smoke", "regression"):
            req = client.post("/api/e2e/runs", json={
                "suite_id": suite, "environment_id": env, "execution_mode": mode,
            })
            assert req.status_code == 400 and "清理第 1 步" in req.text
        assert not started and client.get("/api/e2e/runs").json()["total"] == 0
        assert client.get(f"/api/e2e/scenarios/{scenario}").json()["cleanup_steps"] == cleanup
    finally:
        _finish()
