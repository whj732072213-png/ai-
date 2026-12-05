"""docs/plans/24 C1 执行治理测试：

- 动态超时公式（含环境 timeout 优先）
- 失败摘要脱敏与截断（先脱敏再截断，≤2000）
- 取消端点：运行中终止进程组并置 cancelled；已结束 409
- 僵尸判定：线程/进程不存活 → 标记 failed(stalled)；存活 → 保持 running
- 详情返回 error_code/return_code/error_summary
"""

import threading
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, get_db
from app.main import app
from app.models import Environment, Execution
from app.runner import service as runner_service


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_PROCESSES.clear()
            runner_service._EXECUTION_THREADS.clear()


def _seed_running(session_factory, *, minutes_old: int = 30) -> int:
    with session_factory() as db:
        execution = Execution(status="running", total=3, case_ids=[1, 2, 3], started_at=datetime.utcnow() - timedelta(minutes=minutes_old))
        db.add(execution)
        db.commit()
        return execution.id


# ---------------------------------------------------------------- 动态超时公式

def test_execution_timeout_formula_with_environment_case_timeout():
    # 无环境超时 → 回退全局 request_timeout=30：5 条=600、50 条=1870、400 条=7200
    assert runner_service._execution_timeout(5) == 600
    assert runner_service._execution_timeout(50) == 50 * 35 + 120
    assert runner_service._execution_timeout(400) == 7200
    # 环境超时 60s：5 条 = 5×65+120=445 → max(600,445)=600；10 条 = 770
    assert runner_service._execution_timeout(5, case_timeout=60) == 600
    assert runner_service._execution_timeout(10, case_timeout=60) == 10 * 65 + 120
    # 超大环境超时仍封顶 7200
    assert runner_service._execution_timeout(500, case_timeout=999) == 7200


# ---------------------------------------------------------------- 失败摘要脱敏

def test_scrub_execution_output_masks_secrets_and_truncates(env, monkeypatch):
    client, session_factory = env
    with session_factory() as db:
        environment = Environment(name="有token环境", static_token="env-secret-abc123", timeout=30)
        db.add(environment)
        db.flush()
        execution = Execution(status="running", environment_id=environment.id)
        db.add(execution)
        db.commit()
        execution_id = execution.id

    # 秘密值放在文本尾部（截断后仍在摘要内），验证先脱敏再截断
    text = (
        "x" * 5000
        + "\nERROR Authorization: Bearer tok-123456789\nx-api-key: key-abcdef\n"
        + f"env-secret-abc123 tail\n"
    )
    summary = runner_service.scrub_execution_output(session_factory(), text, execution_id=execution_id)
    assert len(summary) <= runner_service.ERROR_SUMMARY_MAX_CHARS, "摘要必须截断到上限"
    assert "tok-123456789" not in summary
    assert "key-abcdef" not in summary
    assert "env-secret-abc123" not in summary
    assert "***" in summary, "敏感值应被替换为掩码"


def test_scrub_then_truncate_keeps_tail(env):
    client, session_factory = env
    with session_factory() as db:
        execution = Execution(status="running")
        db.add(execution)
        db.commit()
        execution_id = execution.id
    # 秘密值出现在头部：若"先截断再脱敏"则头部秘密丢失也不会泄露；这里验证尾部普通内容保留
    tail = "tail-marker-" + "y" * 100
    text = "Authorization: Bearer early-secret\n" + tail
    summary = runner_service.scrub_execution_output(session_factory(), text, execution_id=execution_id)
    assert "early-secret" not in summary
    assert "tail-marker" in summary


# ---------------------------------------------------------------- 取消端点

def test_cancel_marks_cancelled_and_kills_process_group(env, monkeypatch):
    import os

    client, session_factory = env
    execution_id = _seed_running(session_factory)

    class FakeProcess:
        pid = os.getpid()  # 使用本进程组 id，保证 os.getpgid 成功、只拦截 killpg

        def poll(self):
            return None  # 仍在运行

        def wait(self, timeout=None):
            return 0

    killed = {"pid": None}
    monkeypatch.setattr(runner_service.os, "killpg", lambda pgid, sig: killed.update(pid=pgid))
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_PROCESSES[execution_id] = FakeProcess()

    response = client.post(f"/api/executions/{execution_id}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["cancelled"] is True
    assert killed["pid"] == os.getpgid(os.getpid()), "必须对 pytest 进程组发送终止信号"
    with session_factory() as db:
        execution = db.get(Execution, execution_id)
        assert execution.status == "cancelled"
        assert execution.error_code == "cancelled"
        assert execution.finished_at is not None


def test_cancel_finished_execution_returns_409(env):
    client, session_factory = env
    with session_factory() as db:
        execution = Execution(status="completed", total=1, case_ids=[1])
        db.add(execution)
        db.commit()
        execution_id = execution.id
    response = client.post(f"/api/executions/{execution_id}/cancel")
    assert response.status_code == 409


# ---------------------------------------------------------------- 僵尸判定

def test_list_marks_orphan_running_as_failed_stalled(env):
    """线程/进程均不存活（平台重启或异常退出）→ 读取时兜底 failed(stalled)。"""
    client, session_factory = env
    execution_id = _seed_running(session_factory, minutes_old=1)  # 远小于旧 15 分钟阈值也判死（不再依赖时长）
    listed = client.get("/api/executions", params={"page": 1, "size": 10}).json()
    item = next(row for row in listed["items"] if row["id"] == execution_id)
    assert item["status"] == "failed"
    assert item["error_code"] == "stalled"
    assert "中断" in item["error_summary"]


def test_list_keeps_running_when_thread_alive(env):
    """线程存活（哪怕暂时无新结果）→ 不误判失败。"""
    client, session_factory = env
    execution_id = _seed_running(session_factory, minutes_old=90)

    stop = threading.Event()
    thread = threading.Thread(target=lambda: stop.wait(30), daemon=True)
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_THREADS[execution_id] = thread
    thread.start()
    try:
        listed = client.get("/api/executions", params={"page": 1, "size": 10}).json()
        item = next(row for row in listed["items"] if row["id"] == execution_id)
        assert item["status"] == "running", "线程存活时不得按固定时长误判失败"
    finally:
        stop.set()
        thread.join(timeout=5)
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_THREADS.pop(execution_id, None)


# ---------------------------------------------------------------- 详情错误字段

def test_detail_returns_error_fields(env):
    client, session_factory = env
    with session_factory() as db:
        execution = Execution(
            status="failed", total=1, case_ids=[1], error_code="subprocess_failed",
            return_code=4, error_summary="collect error ***",
        )
        db.add(execution)
        db.commit()
        execution_id = execution.id
    detail = client.get(f"/api/executions/{execution_id}").json()["execution"]
    assert detail["error_code"] == "subprocess_failed"
    assert detail["return_code"] == 4
    assert detail["error_summary"] == "collect error ***"
