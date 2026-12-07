"""执行取消竞态回归（2026-12-07 验收发现 P1）。

复现路径：慢任务运行中点「取消」→ 取消端点与 worker 终态收敛竞争。
历史缺陷：worker 在 communicate 返回后先查状态（仍 running），随后提交
failed/subprocess_failed/-15，覆盖已提交的 cancelled（间歇性）。
修复：终态一律 `_finalize_if_running` 条件 UPDATE（WHERE status='running'），
且取消端点先提交 cancelled 再 killpg。
"""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import Execution
from app.runner import service as runner_service


@pytest.fixture()
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield factory
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_PROCESSES.clear()
        runner_service._EXECUTION_THREADS.clear()


def _seed_running(factory) -> int:
    db = factory()
    execution = Execution(status="running", total=1, case_ids=[1])
    db.add(execution)
    db.commit()
    execution_id = execution.id
    db.close()
    return execution_id


def test_finalize_does_not_override_cancelled(session_factory):
    execution_id = _seed_running(session_factory)
    db = session_factory()
    assert runner_service.cancel_execution(db, execution_id)["cancelled"] is True

    changed = runner_service._finalize_if_running(
        db, execution_id, status="failed", error_code="subprocess_failed", return_code=-15
    )
    assert changed is False, "已取消的执行不得被 worker 终态覆盖"
    db.expire_all()
    fresh = db.get(Execution, execution_id)
    assert fresh.status == "cancelled"
    assert fresh.error_code == "cancelled"
    db.close()


def test_cancel_tolerates_killpg_failure(session_factory, monkeypatch):
    execution_id = _seed_running(session_factory)
    db = session_factory()

    class FakeProcess:
        pid = 4242

        def poll(self):
            return None

        def wait(self, timeout=None):
            return -15

    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_PROCESSES[execution_id] = FakeProcess()
    monkeypatch.setattr(runner_service.os, "killpg", lambda *a, **k: (_ for _ in ()).throw(OSError("denied")))
    try:
        assert runner_service.cancel_execution(db, execution_id)["cancelled"] is True
        db.expire_all()
        assert db.get(Execution, execution_id).status == "cancelled", "kill 失败也必须先落 cancelled"
    finally:
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_PROCESSES.pop(execution_id, None)
    db.close()


def test_worker_converge_keeps_cancelled_when_cancel_lands_mid_flight(session_factory, monkeypatch):
    """完整竞态复现：worker communicate 期间取消提交，终态必须保持 cancelled。"""
    execution_id = _seed_running(session_factory)
    cancel_session = session_factory()

    class RaceProcess:
        pid = 4242
        returncode = -15

        def poll(self):
            return -15

        def communicate(self, timeout=None):
            # 子进程已被 SIGTERM 终止；取消在 worker 收敛前提交
            result = runner_service.cancel_execution(cancel_session, execution_id)
            assert result["cancelled"] is True
            return "", ""

        def wait(self, timeout=None):
            return -15

    monkeypatch.setattr(runner_service.subprocess, "Popen", lambda *a, **k: RaceProcess())
    monkeypatch.setattr(runner_service.os, "killpg", lambda *a, **k: None)

    db = session_factory()
    execution = db.get(Execution, execution_id)
    runner_service._run_subprocess_and_finalize(db, execution)
    db.expire_all()
    fresh = db.get(Execution, execution_id)
    assert fresh.status == "cancelled", f"取消后终态被覆盖为 {fresh.status}/{fresh.error_code}"
    assert fresh.error_code == "cancelled"
    db.close()
    cancel_session.close()


def test_cancel_before_kill_then_worker_completes_stays_cancelled(session_factory, monkeypatch):
    """取消先落库、kill 前 worker 恰好完成：completed 也不得覆盖 cancelled。"""
    execution_id = _seed_running(session_factory)
    db = session_factory()
    assert runner_service.cancel_execution(db, execution_id)["cancelled"] is True
    changed = runner_service._finalize_if_running(db, execution_id, status="completed", passed=1, failed=0)
    assert changed is False
    db.expire_all()
    assert db.get(Execution, execution_id).status == "cancelled"
    db.close()
