"""任务治理修复批次（方案81）：重试启动失败、孤儿 running 与并发额度收敛。

全部测试使用内存 SQLite + FastAPI TestClient；涉及后台线程的路径均 monkeypatch
`start_background_thread` 或替换 `threading.Thread` 为失败占位，不启动真实线程，
不访问生产 `SessionLocal`。重试分析成功的用例在捕获 target 后同步调用目标函数
（`SessionLocal` 指向测试库），验证新任务确实可执行、可收敛。
"""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api import routes as routes_mod
from app.core import jobs as job_governance
from app.core.config import settings
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import AiJob
from app.requirement import service as requirement_service
from app.requirement.extractor import ExtractedRequirement, RequirementExtractionResult

PRD = "# 支付\n\n支付下单需要校验余额，余额不足不得下单。\n"


class FailingThread:
    """模拟操作系统线程资源不足：构造/注册可完成，但 start 抛错。"""

    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        raise RuntimeError("can't start new thread")

    def is_alive(self):
        return False


@pytest.fixture
def env():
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
    client = TestClient(app, raise_server_exceptions=False)
    try:
        yield client, session_factory
    finally:
        app.dependency_overrides.clear()
        # 清理任何残留线程注册，避免影响其他测试（本文件不启动真实线程）。
        db = session_factory()
        try:
            for (job_id,) in db.query(AiJob.id).all():
                job_governance.unregister_thread(job_id)
        finally:
            db.close()


def _document(session_factory) -> int:
    db = session_factory()
    try:
        document, _ = ingest_document(db, "prd.md", PRD)
        return document.id
    finally:
        db.close()


def _add_job(session_factory, **overrides) -> int:
    base = {
        "type": "point_gen",
        "status": "failed",
        "params": {"document_id": 1},
        "result": {},
        "prompt_version": "repair-prompt-v1",
        "error": "boom",
        "error_code": None,
        "progress": 0,
        "retry_count": 0,
        "resource_type": "document",
        "resource_id": 1,
        "input_fingerprint": "fp-repair",
        "finished_at": datetime(2025, 1, 2, 3, 4, 5),
    }
    base.update(overrides)
    db = session_factory()
    try:
        job = AiJob(**base)
        db.add(job)
        db.commit()
        return job.id
    finally:
        db.close()


def _analysis_parent(session_factory, document_id: int, **overrides) -> int:
    params = {"document_id": document_id, "retry_chunk_indexes": None, "skip_cache": False}
    params.update(overrides.pop("params", {}))
    base = {
        "type": "requirement_analysis",
        "status": "failed",
        "params": params,
        "result": {},
        "prompt_version": "analysis-v-test",
        "error": "boom",
        "retry_count": 0,
        "resource_type": None,
        "resource_id": None,
        "input_fingerprint": None,
        "finished_at": datetime(2025, 1, 2, 3, 4, 5),
    }
    base.update(overrides)
    return _add_job(session_factory, **base)


def _jobs(session_factory) -> list[AiJob]:
    db = session_factory()
    try:
        return db.query(AiJob).order_by(AiJob.id.asc()).all()
    finally:
        db.close()


def _canned(chunk_index: int) -> RequirementExtractionResult:
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="支付",
                title=f"需求{chunk_index}",
                description=f"第{chunk_index}块的支付业务需求描述。",
                priority="P2",
                confidence=0.6,
                reasoning_type="inferred",
            )
        ]
    )


def _assert_json_error(response, status: int, contains: str) -> dict:
    assert response.status_code == status, f"status={response.status_code} body={response.text[:300]}"
    assert response.headers.get("content-type", "").startswith("application/json"), response.text[:200]
    body = response.json()
    assert isinstance(body.get("detail"), str), body
    assert contains in body["detail"], body
    return body


# ---------------------------------------------------------------------------
# 1. 先红：requirement_analysis 重试 500/孤儿；修复后返回可执行新任务
# ---------------------------------------------------------------------------


def test_retry_requirement_analysis_starts_executable_job(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    parent_id = _analysis_parent(
        session_factory,
        doc_id,
        params={"retry_chunk_indexes": [0], "skip_cache": True},
    )
    started: list[tuple] = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.id, target, tuple(args), dict(kwargs or {})))

    monkeypatch.setattr(job_governance, "start_background_thread", fake_start)
    response = client.post(f"/api/jobs/{parent_id}/retry")

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"job_id", "status", "retry_of"}
    assert body["status"] == "running"
    assert body["retry_of"] == parent_id
    child_id = body["job_id"]
    assert child_id != parent_id

    assert len(started) == 1
    started_job_id, target, args, kwargs = started[0]
    assert started_job_id == child_id
    assert target is requirement_service.run_analysis_job
    # 父任务参数固化口径透传：只重试指定块、跳过缓存 -> use_cache=False。
    assert args == (child_id, doc_id, [0], False)
    assert kwargs == {}

    # 新任务确实可执行：把捕获的 target 同步跑在测试库上（无真实线程）。
    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, **kwargs: _canned(chunk.index))
    target(*args, **kwargs)

    db = session_factory()
    try:
        child = db.get(AiJob, child_id)
        parent = db.get(AiJob, parent_id)
        assert child is not None
        assert child.status == "succeeded", f"child status={child.status} error={child.error}"
        assert child.finished_at is not None
        assert child.retry_count == 1
        assert child.params.get("document_id") == doc_id
        assert parent.status == "failed"  # 历史父任务不被重写
        assert parent.error == "boom"
        assert parent.retry_count == 0
    finally:
        db.close()


def test_retry_requirement_analysis_reuses_active_retry(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    # 旧式分析父任务：只有 document_id，没有 retry_chunk_indexes/skip_cache。
    parent_id = _analysis_parent(session_factory, doc_id, params={"document_id": doc_id})
    started: list[tuple] = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.id, target, tuple(args)))

    monkeypatch.setattr(job_governance, "start_background_thread", fake_start)

    first = client.post(f"/api/jobs/{parent_id}/retry")
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert set(first_body) == {"job_id", "status", "retry_of"}
    assert first_body["retry_of"] == parent_id
    # 缺省参数保持默认语义：全量分析、默认使用缓存。
    assert started[0][1] is requirement_service.run_analysis_job
    assert started[0][2] == (first_body["job_id"], doc_id, None, True)

    again = client.post(f"/api/jobs/{parent_id}/retry")
    assert again.status_code == 200, again.text
    again_body = again.json()
    assert again_body == {
        "job_id": first_body["job_id"],
        "status": "running",
        "retry_of": parent_id,
        "reused": True,
    }
    assert len(started) == 1, "活跃重试存在时不得重复启动分析线程"
    children = [j for j in _jobs(session_factory) if j.id != parent_id]
    assert len(children) == 1 and children[0].retry_count == 1


def test_retry_stalled_requirement_analysis_converges_old_and_starts_child(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    stale = datetime.utcnow() - timedelta(minutes=30)
    parent_id = _analysis_parent(
        session_factory,
        doc_id,
        status="running",
        heartbeat_at=stale,
        updated_at=stale,
        finished_at=None,
        error="",
    )
    started: list[tuple] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append((job.id, target, args)),
    )

    response = client.post(f"/api/jobs/{parent_id}/retry")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["retry_of"] == parent_id and body["job_id"] != parent_id

    db = session_factory()
    try:
        old = db.get(AiJob, parent_id)
        assert old.status == "failed"
        assert old.error_code == "stalled"
        assert old.finished_at is not None
        child = db.get(AiJob, body["job_id"])
        assert child.status == "running" and child.retry_count == 1
        assert job_governance.running_job_count(db) == 1
    finally:
        db.close()
    assert len(started) == 1
    assert started[0][1] is requirement_service.run_analysis_job
    assert started[0][2] == (body["job_id"], doc_id, None, True)


def test_retry_analysis_start_failure_then_retry_succeeds(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    parent_id = _analysis_parent(session_factory, doc_id)
    calls = {"n": 0}
    started: list[int] = []

    def flaky_start(job, target, args=(), kwargs=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("can't start new thread")
        started.append(job.id)

    monkeypatch.setattr(job_governance, "start_background_thread", flaky_start)

    first = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(first, 500, "后台任务启动失败")
    db = session_factory()
    try:
        children = db.query(AiJob).filter(AiJob.id != parent_id).all()
        assert len(children) == 1
        assert children[0].status == "failed" and children[0].error_code == "start_failed"
        first_child_id = children[0].id
        assert job_governance.running_job_count(db) == 0
    finally:
        db.close()

    second = client.post(f"/api/jobs/{parent_id}/retry")
    assert second.status_code == 200, second.text
    body = second.json()
    assert set(body) == {"job_id", "status", "retry_of"}
    assert body["job_id"] != first_child_id
    assert body["retry_of"] == parent_id
    assert started == [body["job_id"]]

    db = session_factory()
    try:
        children = db.query(AiJob).filter(AiJob.id != parent_id).all()
        assert len(children) == 2
        assert sorted(child.retry_count for child in children) == [1, 1]
        assert job_governance.running_job_count(db) == 1
    finally:
        db.close()


def test_retry_openapi_declares_start_failure_error():
    spec = app.openapi()
    responses = spec["paths"]["/api/jobs/{job_id}/retry"]["post"]["responses"]
    assert responses["500"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/JobError"
    }


def test_retry_non_dict_params_returns_conflict_without_child(env):
    client, session_factory = env
    parent_id = _add_job(
        session_factory,
        type="point_gen",
        params=["not", "a", "dict"],
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-bad-params",
    )
    before = len(_jobs(session_factory))
    response = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(response, 409, "参数")
    assert len(_jobs(session_factory)) == before
    assert "get" not in response.json()["detail"], "不得把内部 AttributeError 细节透给调用方"


def test_retry_analysis_child_chain_increments_attempt_and_reuses(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    parent_id = _analysis_parent(session_factory, doc_id)
    started: list[int] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append(job.id),
    )

    first = client.post(f"/api/jobs/{parent_id}/retry")
    assert first.status_code == 200, first.text
    child1_id = first.json()["job_id"]
    assert started == [child1_id]

    # 模拟第一次重试执行失败，再对失败子任务继续重试 -> attempt=2。
    db = session_factory()
    try:
        child1 = db.get(AiJob, child1_id)
        child1.status = "failed"
        child1.error = "simulated analysis failure"
        child1.finished_at = datetime.utcnow()
        db.commit()
    finally:
        db.close()

    second = client.post(f"/api/jobs/{child1_id}/retry")
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert second_body["retry_of"] == child1_id
    assert second_body["job_id"] != child1_id
    child2_id = second_body["job_id"]
    assert started == [child1_id, child2_id]

    db = session_factory()
    try:
        child2 = db.get(AiJob, child2_id)
        assert child2.retry_count == 2
        assert child2.status == "running"
        assert child2.resource_type == "document" and child2.resource_id == doc_id
        assert child2.input_fingerprint
        parent = db.get(AiJob, parent_id)
        assert parent.retry_count == 0 and parent.status == "failed"
    finally:
        db.close()

    # 对同一失败子任务再次重试：命中 attempt=2 的活跃重试 -> 复用，不重复启动。
    again = client.post(f"/api/jobs/{child1_id}/retry")
    assert again.status_code == 200, again.text
    assert again.json() == {
        "job_id": child2_id,
        "status": "running",
        "retry_of": child1_id,
        "reused": True,
    }
    assert started == [child1_id, child2_id]


def test_concurrent_retry_with_start_failure_returns_json_errors(env, monkeypatch):
    """P1 回归：并发重试 + 线程启动失败时不得返回裸 500 文本或留下 running 孤儿。"""
    _client, session_factory = env
    doc_id = _document(session_factory)
    parent_id = _analysis_parent(session_factory, doc_id)

    def fail_start(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(job_governance, "start_background_thread", fail_start)
    barrier = threading.Barrier(2)

    def fire():
        client = TestClient(app, raise_server_exceptions=False)
        barrier.wait(timeout=10)
        response = client.post(f"/api/jobs/{parent_id}/retry")
        return response.status_code, response.headers.get("content-type", ""), response.text

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: fire(), range(2)))

    for status, content_type, text in results:
        assert status == 500, f"status={status} text={text[:200]}"
        assert content_type.startswith("application/json"), f"裸文本错误：{text[:200]}"
        body = json.loads(text)
        assert "后台任务启动失败" in body.get("detail", "")

    db = session_factory()
    try:
        parent = db.get(AiJob, parent_id)
        assert parent.status == "failed" and parent.retry_count == 0
        children = db.query(AiJob).filter(AiJob.id != parent_id).all()
        assert 1 <= len(children) <= 2
        for child in children:
            assert child.status == "failed"
            assert child.error_code == "start_failed"
            assert child.retry_count == 1
            assert child.finished_at is not None
        assert job_governance.running_job_count(db) == 0
    finally:
        db.close()


def test_create_job_retries_when_conflicting_row_terminalizes_before_query(env, monkeypatch):
    """并发竞态：冲突行在插入失败与活跃查询之间已落终态时，有界重试创建而非抛裸 IntegrityError。"""
    _client, session_factory = env
    db = session_factory()
    active = AiJob(
        type="point_gen",
        status="running",
        params={"document_id": 7},
        result={},
        prompt_version="",
        error="",
        retry_count=0,
        resource_type="document",
        resource_id=7,
        input_fingerprint="fp-terminal-race",
    )
    db.add(active)
    db.commit()
    active_id = active.id
    db.close()

    victim = session_factory()
    original_rollback = victim.rollback
    calls = {"n": 0}

    def rollback_and_terminalize():
        original_rollback()
        if calls["n"] == 0:
            other = session_factory()
            try:
                row = other.get(AiJob, active_id)
                row.status = "failed"
                row.error_code = "start_failed"
                row.finished_at = datetime.utcnow()
                other.commit()
            finally:
                other.close()
        calls["n"] += 1

    monkeypatch.setattr(victim, "rollback", rollback_and_terminalize)
    try:
        created_job, created = job_governance.create_job(
            victim,
            job_type="point_gen",
            params={"document_id": 7},
            resource_type="document",
            resource_id=7,
            input_fingerprint="fp-terminal-race",
        )
    finally:
        victim.close()

    assert created is True
    assert created_job.id != active_id
    assert created_job.status == "running"
    assert created_job.retry_count == 0
    check = session_factory()
    try:
        assert check.get(AiJob, active_id).status == "failed"
        assert check.get(AiJob, created_job.id).status == "running"
    finally:
        check.close()


def test_retry_analysis_missing_document_id_returns_conflict_without_child(env):
    client, session_factory = env
    parent_id = _add_job(
        session_factory,
        type="requirement_analysis",
        params={},
        resource_type=None,
        resource_id=None,
        input_fingerprint=None,
    )
    before = len(_jobs(session_factory))
    response = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(response, 409, "document_id")
    assert len(_jobs(session_factory)) == before, "参数不合法时不得创建子任务"
    db = session_factory()
    try:
        parent = db.get(AiJob, parent_id)
        assert parent.status == "failed" and parent.retry_count == 0
    finally:
        db.close()


def test_retry_unknown_job_type_returns_conflict_without_child(env):
    client, session_factory = env
    parent_id = _add_job(
        session_factory,
        type="legacy_unknown",
        params={},
        resource_type=None,
        resource_id=None,
        input_fingerprint=None,
    )
    before = len(_jobs(session_factory))
    response = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(response, 409, "legacy_unknown")
    assert len(_jobs(session_factory)) == before, "不支持的类型不得先创建 running 孤儿"
    db = session_factory()
    try:
        parent = db.get(AiJob, parent_id)
        assert parent.status == "failed" and parent.retry_count == 0
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 2. 线程启动失败 / 任务创建后异常：显式错误 + 收敛 failed + 释放并发
# ---------------------------------------------------------------------------


def test_retry_start_failure_converges_child_and_releases_capacity(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    parent_id = _add_job(
        session_factory,
        type="point_gen",
        status="failed",
        params={"document_id": doc_id, "use_llm": False},
        resource_type="document",
        resource_id=doc_id,
        input_fingerprint="fp-capacity",
    )
    monkeypatch.setattr(settings, "background_job_max_concurrency", 1)

    def fail_start(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(job_governance, "start_background_thread", fail_start)
    response = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(response, 500, "后台任务启动失败")

    db = session_factory()
    try:
        children = db.query(AiJob).filter(AiJob.id != parent_id).all()
        assert len(children) == 1
        child = children[0]
        assert child.status == "failed", "启动失败后不得留下 running 子任务"
        assert child.error_code == "start_failed"
        assert "can't start new thread" in child.error
        assert child.finished_at is not None
        assert child.retry_count == 1
        assert job_governance.running_job_count(db) == 0, "失败子任务必须释放并发额度"
    finally:
        db.close()

    # 修复前孤儿 running 会占满 max=1，导致后续异步创建 429；修复后应正常创建。
    monkeypatch.setattr(job_governance, "start_background_thread", lambda *a, **k: None)
    created = client.post(
        "/api/testpoints/generate",
        json={"document_id": doc_id, "use_llm": False, "use_schemathesis": False, "wait": False},
    )
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "running"


def test_retry_after_start_failure_can_retry_again_without_losing_counts(env, monkeypatch):
    client, session_factory = env
    parent_id = _add_job(
        session_factory,
        type="point_gen",
        status="failed",
        params={"document_id": 1},
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-repeat",
    )
    started: list[int] = []
    calls = {"n": 0}

    def flaky_start(job, target, args=(), kwargs=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("can't start new thread")
        started.append(job.id)

    monkeypatch.setattr(job_governance, "start_background_thread", flaky_start)

    first = client.post(f"/api/jobs/{parent_id}/retry")
    _assert_json_error(first, 500, "后台任务启动失败")
    first_children = [j for j in _jobs(session_factory) if j.id != parent_id]
    assert len(first_children) == 1
    assert first_children[0].status == "failed"
    assert first_children[0].error_code == "start_failed"
    assert first_children[0].retry_count == 1

    second = client.post(f"/api/jobs/{parent_id}/retry")
    assert second.status_code == 200, second.text
    body = second.json()
    assert set(body) == {"job_id", "status", "retry_of"}
    assert body["retry_of"] == parent_id
    assert body["job_id"] != first_children[0].id
    assert started == [body["job_id"]]

    db = session_factory()
    try:
        parent = db.get(AiJob, parent_id)
        assert parent.retry_count == 0 and parent.status == "failed"
        children = db.query(AiJob).filter(AiJob.id != parent_id).all()
        assert len(children) == 2
        assert sorted(child.retry_count for child in children) == [1, 1]
        assert job_governance.running_job_count(db) == 1
    finally:
        db.close()


def test_start_background_thread_unregisters_on_start_failure(env, monkeypatch):
    _client, session_factory = env
    job_id = _add_job(session_factory)
    db = session_factory()
    try:
        job = db.get(AiJob, job_id)
        monkeypatch.setattr(job_governance.threading, "Thread", FailingThread)
        with pytest.raises(RuntimeError, match="can't start new thread"):
            job_governance.start_background_thread(job, lambda: None)
        assert job_id not in job_governance._ACTIVE_THREADS, "启动失败必须清理线程注册"
        assert job_governance.thread_alive(job_id) is False
    finally:
        db.close()


def test_async_creation_start_failure_marks_job_failed(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)

    def fail_start(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(job_governance, "start_background_thread", fail_start)
    response = client.post(
        "/api/testpoints/generate",
        json={"document_id": doc_id, "use_llm": False, "use_schemathesis": False, "wait": False},
    )
    _assert_json_error(response, 500, "后台任务启动失败")

    db = session_factory()
    try:
        jobs = db.query(AiJob).all()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.type == "point_gen"
        assert job.status == "failed"
        assert job.error_code == "start_failed"
        assert "can't start new thread" in job.error
        assert job.finished_at is not None
        assert job_governance.running_job_count(db) == 0
    finally:
        db.close()


def test_analyze_new_job_thread_start_failure_converges_failed(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    monkeypatch.setattr(routes_mod.threading, "Thread", FailingThread)
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("can't start new thread")),
    )

    response = client.post(f"/api/documents/{doc_id}/analyze", json={})
    _assert_json_error(response, 500, "后台任务启动失败")

    db = session_factory()
    try:
        jobs = db.query(AiJob).all()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.type == "requirement_analysis"
        assert job.status == "failed"
        assert job.error_code == "start_failed"
        assert job.finished_at is not None
        assert job_governance.running_job_count(db) == 0
        assert job.id not in job_governance._ACTIVE_THREADS
    finally:
        db.close()


def test_analyze_resume_clears_stale_error_code(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    stale_id = _analysis_parent(
        session_factory,
        doc_id,
        error="后台任务启动失败：can't start new thread",
        error_code="start_failed",
    )
    started: list[int] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append(job.id),
    )

    response = client.post(f"/api/documents/{doc_id}/analyze", json={"resume": True})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "resumed"
    assert started == [stale_id]

    db = session_factory()
    try:
        job = db.get(AiJob, stale_id)
        assert job.status == "running"
        assert job.error == ""
        assert job.error_code is None, "续跑必须清除上一次失败/启动失败留下的陈旧 error_code"
        assert job.finished_at is None
    finally:
        db.close()


def test_analyze_resume_thread_start_failure_converges_failed(env, monkeypatch):
    client, session_factory = env
    doc_id = _document(session_factory)
    stale_id = _analysis_parent(session_factory, doc_id)
    monkeypatch.setattr(routes_mod.threading, "Thread", FailingThread)
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("can't start new thread")),
    )

    response = client.post(f"/api/documents/{doc_id}/analyze", json={"resume": True})
    _assert_json_error(response, 500, "后台任务启动失败")

    db = session_factory()
    try:
        job = db.get(AiJob, stale_id)
        assert job.status == "failed", "resume 启动失败不得留下 running 孤儿"
        assert job.error_code == "start_failed"
        assert job.finished_at is not None
        assert job_governance.running_job_count(db) == 0
        assert job.id not in job_governance._ACTIVE_THREADS
    finally:
        db.close()
