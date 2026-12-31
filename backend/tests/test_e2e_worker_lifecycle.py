"""R1 P1-03 / ADD-P1-03-A：Worker 生命周期、初始化取消与终态保护回归。"""
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base
from app.e2e import paths, service
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2ESuite

STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]


def _setup(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path}/life.db", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(service, "_session_factory", factory)
    monkeypatch.setattr(settings, "e2e_runs_root", str(tmp_path / "runs"))
    return factory


def _seed(factory):
    db = factory()
    env = E2EEnvironment(name="e", code="e", base_url="http://127.0.0.1:9", isolated=True, enabled=True)
    scenario = E2EScenario(name="s", code="s", steps=STEPS, review_status="approved", enabled=True)
    db.add_all([env, scenario])
    db.flush()
    suite = E2ESuite(name="suite", scenario_refs=[{"scenario_id": scenario.id, "version": 1}], enabled=True)
    db.add(suite)
    db.commit()
    ids = (env.id, suite.id)
    db.close()
    return ids


def _wait_status(factory, run_id, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        db = factory()
        run = db.get(E2ERun, run_id)
        status = run.status if run else None
        db.close()
        if status in ("passed", "failed", "error", "cancelled", "interrupted"):
            return status
        time.sleep(0.02)
    return status


def _create(factory, env_id, suite_id):
    db = factory()
    run = service.create_run(db, suite_id, env_id)
    db.close()
    return run.id


def test_init_failure_marks_error_and_releases_gate(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)

    def boom(run_id):
        raise OSError("模拟磁盘写满")

    monkeypatch.setattr(paths, "ensure_run_dir", boom)
    run_id = _create(factory, env_id, suite_id)
    service.join_workers(5.0)

    db = factory()
    run = db.get(E2ERun, run_id)
    assert run.status == "error"
    assert "OSError" in run.error_summary and "磁盘写满" in run.error_summary
    assert db.query(E2ERun).filter(E2ERun.status.in_(("queued", "preparing", "running"))).count() == 0
    db.close()


def test_task_file_failure_marks_error(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)
    monkeypatch.setattr(service, "build_task_file", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("task 写失败")))
    run_id = _create(factory, env_id, suite_id)
    service.join_workers(5.0)

    db = factory()
    run = db.get(E2ERun, run_id)
    assert run.status == "error"
    assert "task 写失败" in run.error_summary
    db.close()


def test_result_parse_failure_marks_error(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)

    def bad_result(task_file, result_file, cancel_file, on_event, run_id, **kwargs):
        Path(result_file).write_text("{not-json", encoding="utf-8")
        return 0

    monkeypatch.setattr(service, "launch_runner", bad_result)
    run_id = _create(factory, env_id, suite_id)
    service.join_workers(5.0)
    db = factory()
    assert db.get(E2ERun, run_id).status == "error"
    db.close()


def test_worker_start_failure_marks_error_and_gate_reusable(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)
    monkeypatch.setattr(service, "_start_worker", lambda run_id: (_ for _ in ()).throw(RuntimeError("线程启动失败")))

    with pytest.raises(HTTPException) as exc:
        db = factory()
        try:
            service.create_run(db, suite_id, env_id)
        finally:
            db.close()
    assert exc.value.status_code == 500

    db = factory()
    assert db.query(E2ERun).filter(E2ERun.status.in_(("queued", "preparing", "running"))).count() == 0
    failed = db.query(E2ERun).order_by(E2ERun.id.desc()).first()
    assert failed.status == "error" and "Worker 启动失败" in failed.error_summary
    db.close()


def test_cancel_during_init_does_not_launch_runner(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)
    entered = threading.Event()
    release = threading.Event()
    launched = []

    def blocking_task_file(run_id, task, run_directory):
        entered.set()
        release.wait(timeout=5)
        return Path(run_directory) / "task.json"

    monkeypatch.setattr(service, "build_task_file", blocking_task_file)
    monkeypatch.setattr(service, "_schedule_force_kill", lambda run_id, grace_seconds=20: None)
    monkeypatch.setattr(service, "launch_runner", lambda *a, **k: launched.append(1) or 0)

    run_id = _create(factory, env_id, suite_id)
    assert entered.wait(3)

    db = factory()
    service.cancel_run(db, run_id)
    db.close()
    release.set()
    service.join_workers(5.0)

    assert launched == []
    db = factory()
    run = db.get(E2ERun, run_id)
    assert run.status == "cancelled"
    assert "初始化阶段" in run.error_summary
    db.close()


def test_watchdog_without_process_marks_cancelled(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    db = factory()
    run = E2ERun(status="preparing", cancel_requested_at=datetime.now(timezone.utc))
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()

    service._schedule_force_kill(run_id, grace_seconds=0.05)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        db = factory()
        status = db.get(E2ERun, run_id).status
        db.close()
        if status == "cancelled":
            break
        time.sleep(0.02)
    assert status == "cancelled"


def test_init_timeout_marks_error(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    env_id, suite_id = _seed(factory)
    monkeypatch.setattr(service, "INIT_TIMEOUT_SECONDS", 0.0)
    run_id = _create(factory, env_id, suite_id)
    service.join_workers(5.0)
    db = factory()
    run = db.get(E2ERun, run_id)
    assert run.status == "error"
    assert "初始化超时" in run.error_summary
    db.close()


def test_persist_result_does_not_overwrite_terminal(tmp_path, monkeypatch):
    factory = _setup(tmp_path, monkeypatch)
    db = factory()
    run = E2ERun(status="cancelled", scenario_snapshot=[], finished_at=datetime.now(timezone.utc))
    db.add(run)
    db.commit()
    service._persist_result(db, run, {"status": "PASSED", "counts": {"passed": 1}, "scenarios": []})
    db.refresh(run)
    assert run.status == "cancelled"
    db.close()


@pytest.mark.parametrize("fault", ["empty", "wrong_phase", "failed_main", "count", "no_id", "wrong_id",
                                   "truncated", "no_steps", "duplicate", "failed_step", "unexpected_skip"])
def test_contradictory_runner_success_is_rejected(tmp_path, monkeypatch, fault):
    factory = _setup(tmp_path, monkeypatch)
    with factory() as db:
        run = E2ERun(status="running", total_count=1,
                     scenario_snapshot=[{"scenario_id": 1, "version": 1, "phase": "main", "steps": STEPS}])
        db.add(run)
        db.commit()
        scene = {"status": "PASSED", "phase": "main", "steps": [
            {"index": i, "action": step["action"], "status": "PASSED"} for i, step in enumerate(STEPS)]}
        result = {"status": "PASSED", "runId": run.id, "counts": {"total": 1, "passed": 1}, "scenarios": [scene]}
        if fault == "empty":
            result["scenarios"] = []
        elif fault == "wrong_phase":
            scene["phase"] = "teardown"
        elif fault == "failed_main":
            scene["status"] = "FAILED"
            result["counts"] = {"total": 1, "passed": 0, "failed": 1}
        elif fault == "count":
            result["counts"]["passed"] = True
        elif fault == "truncated":
            scene["steps"].pop()
        elif fault == "no_steps":
            scene["steps"] = []
        elif fault == "duplicate":
            scene["steps"][1] = scene["steps"][0]
        elif fault in ("failed_step", "unexpected_skip"):
            scene["steps"][1]["status"] = "FAILED" if fault == "failed_step" else "SKIPPED"
        elif fault == "wrong_id":
            result["runId"] += 1
        else:
            result.pop("runId")
        with pytest.raises(ValueError, match="Runner"):
            service._persist_result(db, run, result)
        db.rollback()
        assert db.get(E2ERun, run.id).status == "running"


@pytest.mark.parametrize("fault", ["none", "swapped", "wrong_round", "skip_only", "wrong_scene"])
def test_runner_repeat_success_requires_child_positions_and_real_assertion(fault):
    from app.e2e.evidence import validate_success
    plan = [{"name": "核对数量", "steps": [{"action": "repeat", "times": 2, "steps": [
        {"action": "assert_count", "expected": 1}, {"action": "assert_count", "expected": 1}]}]}]
    rows = []
    for number in (1, 2):
        for index in (0, 1):
            rows.append({"action": "assert_count", "index": 0, "subIndex": index, "round": number,
                         "status": "PASSED", "actual": {"expected": 1, "observed": 1, "operator": "equals"}})
        rows.append({"action": "repeat:round", "index": 0, "round": number, "status": "PASSED"})
    rows.append({"action": "repeat", "index": 0, "round": 0, "status": "PASSED"})
    scene = {"name": "核对数量", "phase": "main", "steps": rows, "status": "PASSED"}
    result = {"scenarios": [scene], "counts": {"total": 1, "passed": 1}}
    if fault == "none":
        validate_success(plan, result, "regression")
        return
    if fault == "swapped":
        rows[0], rows[1] = rows[1], rows[0]
    elif fault == "wrong_round":
        rows[0]["round"] = 2
    elif fault == "wrong_scene":
        scene["name"] = "其他记录"
    elif fault == "skip_only":
        scene["steps"] = [{"index": 0, "action": "repeat", "status": "SKIPPED"}]
    with pytest.raises(ValueError, match="Runner"):
        validate_success(plan, result, "smoke" if fault == "skip_only" else "regression")


@pytest.mark.parametrize("observed", [0, False, 2, None])
def test_count_success_requires_real_numeric_observation(observed):
    from app.e2e.evidence import validate_success
    plan = [{"name": "数量", "steps": [{"action": "assert_count", "expected": 0}]}]
    step = {"action": "assert_count", "index": 0, "status": "PASSED",
            "actual": {"operator": "equals", "expected": 0, "observed": observed}}
    result = {"scenarios": [{"name": "数量", "steps": [step], "status": "PASSED"}],
              "counts": {"total": 1, "passed": 1}}
    if type(observed) is int and observed == 0:
        validate_success(plan, result, "regression")
    else:
        with pytest.raises(ValueError, match="Runner"):
            validate_success(plan, result, "regression")
