"""v1.2 阶段 1（后台任务治理）测试：状态映射、幂等创建、取消/重试、心跳恢复、并发闸、执行兜底。

覆盖 docs/plans/21 §9 T1-1/T1-3/T1-4/T1-5/T1-6 与 T1-5 的执行域详情兜底。
"""
import threading
import time
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import jobs as job_governance
from app.core.db import Base, get_db
from app.main import app
from app.models import AiJob, Document, Execution, Requirement
from app.requirement import service as requirement_service
from app.testpoint import service as testpoint_service


def _session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def _client(session_factory) -> TestClient:
    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


# ---------------------------------------------------------------------------
# T1-1 状态映射
# ---------------------------------------------------------------------------


def test_normalize_status_mapping():
    assert job_governance.normalize_status("queued") == "pending"
    assert job_governance.normalize_status("succeeded") == "completed"
    assert job_governance.normalize_status("partial_succeeded") == "partial_success"
    assert job_governance.normalize_status("running") == "running"
    assert job_governance.normalize_status("failed") == "failed"
    assert job_governance.normalize_status("cancelled") == "cancelled"
    assert job_governance.normalize_status("completed") == "completed"  # 执行域原值直接通过
    assert job_governance.normalize_status(None) == "unknown"
    assert job_governance.normalize_status("custom_new_value") == "custom_new_value"  # 未知值不掩盖


def test_job_brief_exposes_status_norm(monkeypatch):
    session_factory = _session_factory()
    db = session_factory()
    job = AiJob(type="point_gen", status="succeeded", params={"document_id": 1})
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda *a, **k: None)
    client = _client(session_factory)
    try:
        brief = client.get(f"/api/jobs/{job_id}").json()
        assert brief["status"] == "succeeded"  # 旧值原样
        assert brief["status_norm"] == "completed"  # 规范值并存
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# T1-3 幂等创建（DB 唯一约束兜底）
# ---------------------------------------------------------------------------


def test_create_job_idempotent_dedups_active_duplicate():
    session_factory = _session_factory()
    db = session_factory()
    job, created = job_governance.create_job(
        db,
        job_type="point_gen",
        params={"document_id": 1},
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-1",
    )
    assert created is True
    dup, created2 = job_governance.create_job(
        db,
        job_type="point_gen",
        params={"document_id": 1},
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-1",
    )
    assert created2 is False
    assert dup.id == job.id
    db.close()


def test_create_job_terminal_does_not_block_rerun():
    """终态任务离开部分唯一索引：同指纹任务完成后可再次创建（不永久锁死）。"""
    session_factory = _session_factory()
    db = session_factory()
    job, _ = job_governance.create_job(
        db,
        job_type="ambiguity_review",
        params={"document_id": 6},
        resource_type="document",
        resource_id=6,
        input_fingerprint="hash-6",
    )
    job.status = "succeeded"
    job.finished_at = datetime.utcnow()
    db.commit()
    again, created = job_governance.create_job(
        db,
        job_type="ambiguity_review",
        params={"document_id": 6},
        resource_type="document",
        resource_id=6,
        input_fingerprint="hash-6",
    )
    assert created is True
    assert again.id != job.id
    db.close()


def test_create_job_retry_increments_attempt_key():
    session_factory = _session_factory()
    db = session_factory()
    parent, _ = job_governance.create_job(
        db, job_type="case_gen", params={"document_id": 1}, resource_type="document", resource_id=1, input_fingerprint="fp-c"
    )
    parent.status = "failed"
    parent.finished_at = datetime.utcnow()
    db.commit()
    child, created = job_governance.create_job(
        db,
        job_type="case_gen",
        params=parent.params,
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-c",
        retry_of=parent.id,
    )
    assert created is True
    assert child.retry_count == 1
    db.close()


# ---------------------------------------------------------------------------
# T1-4 取消 / 重试端点
# ---------------------------------------------------------------------------


def test_cancel_endpoint_sets_flag_and_conflicts_on_terminal(monkeypatch):
    session_factory = _session_factory()
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda *a, **k: None)
    client = _client(session_factory)
    try:
        response = client.post(
            "/api/testpoints/generate",
            json={"document_id": 1, "use_schemathesis": False, "use_llm": False, "wait": False},
        )
        # document_id=1 不存在会 404——直接造 job 再取消
        assert response.status_code in (200, 404)
    finally:
        app.dependency_overrides.clear()

    db = session_factory()
    job = AiJob(type="point_gen", status="running", params={"document_id": 1}, heartbeat_at=datetime.utcnow())
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    client = _client(session_factory)
    try:
        resp = client.post(f"/api/jobs/{job_id}/cancel")
        assert resp.status_code == 200
        assert resp.json()["cancel_requested_at"] is not None

        db = session_factory()
        running_job = db.get(AiJob, job_id)
        assert running_job.cancel_requested_at is not None
        running_job.status = "failed"
        db.commit()
        db.close()

        conflict = client.post(f"/api/jobs/{job_id}/cancel")
        assert conflict.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_retry_endpoint_creates_new_job_and_guards(monkeypatch):
    session_factory = _session_factory()
    started: list = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.id, target))

    monkeypatch.setattr("app.core.jobs.start_background_thread", fake_start)
    db = session_factory()
    job = AiJob(
        type="point_gen",
        status="failed",
        params={"document_id": 1, "use_schemathesis": False, "use_llm": False},
        resource_type="document",
        resource_id=1,
        input_fingerprint="fp-r",
        retry_count=0,
        error="boom",
        finished_at=datetime.utcnow(),
    )
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    client = _client(session_factory)
    try:
        resp = client.post(f"/api/jobs/{job_id}/retry")
        assert resp.status_code == 200
        body = resp.json()
        assert body["retry_of"] == job_id
        assert body["job_id"] != job_id
        assert len(started) == 1 and started[0][0] == body["job_id"]

        db = session_factory()
        new_job = db.get(AiJob, body["job_id"])
        assert new_job.retry_count == 1
        assert new_job.status == "running"
        db.close()

        # 重复重试同一终态任务：活跃重试已存在 → 幂等复用（不重复起线程、不重复计费）
        again = client.post(f"/api/jobs/{job_id}/retry")
        assert again.status_code == 200
        assert again.json()["job_id"] == body["job_id"]
        assert again.json()["reused"] is True
        assert len(started) == 1

        # 重试链：对重试出来的任务（失败后）再重试 → attempt=2
        db = session_factory()
        first_retry = db.get(AiJob, body["job_id"])
        first_retry.status = "failed"
        first_retry.finished_at = datetime.utcnow()
        db.commit()
        db.close()
        third = client.post(f"/api/jobs/{body['job_id']}/retry")
        assert third.status_code == 200
        db = session_factory()
        assert db.get(AiJob, third.json()["job_id"]).retry_count == 2
        db.close()

        # 达到 job_max_retries=2 上限 → 409
        db = session_factory()
        attempt2 = db.get(AiJob, third.json()["job_id"])
        attempt2.status = "failed"
        attempt2.finished_at = datetime.utcnow()
        db.commit()
        db.close()
        over = client.post(f"/api/jobs/{third.json()['job_id']}/retry")
        assert over.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_retry_on_stalled_running_job_marks_failed_first(monkeypatch):
    session_factory = _session_factory()
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda *a, **k: None)
    db = session_factory()
    job = AiJob(
        type="ambiguity_review",
        status="running",
        params={"document_id": 6},
        resource_type="document",
        resource_id=6,
        input_fingerprint="hash-6",
        heartbeat_at=datetime.utcnow() - timedelta(minutes=30),
    )
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    client = _client(session_factory)
    try:
        resp = client.post(f"/api/jobs/{job_id}/retry")
        assert resp.status_code == 200
        db = session_factory()
        old = db.get(AiJob, job_id)
        assert old.status == "failed" and old.error_code == "stalled"
        db.close()
    finally:
        app.dependency_overrides.clear()


def test_is_cancelled_sees_latest_commit_despite_identity_map():
    """P0-01：runner 已加载过 AiJob 后，取消端点提交的标志必须立即可见。"""
    session_factory = _session_factory()
    runner_db = session_factory()
    canceller_db = session_factory()
    job = AiJob(type="point_gen", status="running", params={"document_id": 1})
    runner_db.add(job)
    runner_db.commit()
    # 模拟 runner 启动时加载同一行（expire_on_commit=False 会把它留在 identity map）
    assert runner_db.get(AiJob, job.id).cancel_requested_at is None

    other = canceller_db.get(AiJob, job.id)
    other.cancel_requested_at = datetime.utcnow()
    canceller_db.commit()

    assert job_governance.is_cancelled(runner_db, job.id) is True
    runner_db.close()
    canceller_db.close()


def test_runner_honors_cancel_cooperatively(monkeypatch):
    """runner 在条目边界响应取消：已提交的取消请求 → 任务落 cancelled（协作式语义）。"""
    from app.parsers.openapi import parse_document

    session_factory = _session_factory()
    db = session_factory()
    document, _ = parse_document(db, "sample", open("tests/fixtures/sample_openapi.yaml", encoding="utf-8").read())
    job = AiJob(
        type="point_gen",
        status="running",
        params={"document_id": document.id},
        cancel_requested_at=datetime.utcnow(),
        heartbeat_at=datetime.utcnow(),
    )
    db.add(job)
    db.commit()
    job_id, document_id = job.id, document.id
    db.close()

    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    testpoint_service.run_generation_job(job_id, document_id, use_schemathesis=False, use_llm=False)

    db = session_factory()
    finished = db.get(AiJob, job_id)
    assert finished.status == "cancelled"
    assert finished.finished_at is not None
    db.close()


# ---------------------------------------------------------------------------
# T1-5 心跳与全类型僵尸恢复
# ---------------------------------------------------------------------------


def test_recover_stalled_jobs_covers_all_types():
    session_factory = _session_factory()
    db = session_factory()
    zombie = AiJob(
        type="point_gen",
        status="running",
        params={"document_id": 1},
        heartbeat_at=datetime.utcnow() - timedelta(minutes=30),
    )
    fresh = AiJob(
        type="case_gen",
        status="running",
        params={"document_id": 2},
        heartbeat_at=datetime.utcnow(),
    )
    db.add_all([zombie, fresh])
    db.commit()
    ids = (zombie.id, fresh.id)

    result = requirement_service.recover_stalled_jobs(db)
    assert result["recovered"] == 1
    assert result["job_ids"] == [zombie.id]
    db.expire_all()
    assert db.get(AiJob, ids[0]).status == "failed"
    assert db.get(AiJob, ids[0]).error_code == "stalled"
    assert db.get(AiJob, ids[1]).status == "running"
    db.close()


def test_recover_skips_alive_thread():
    session_factory = _session_factory()
    db = session_factory()
    job = AiJob(type="point_gen", status="running", params={}, heartbeat_at=datetime.utcnow() - timedelta(minutes=30))
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    class AliveThread:
        def is_alive(self):
            return True

    job_governance.register_thread(job_id, AliveThread())
    try:
        db = session_factory()
        result = requirement_service.recover_stalled_jobs(db)
        assert result["recovered"] == 0
        db.expire_all()
        assert db.get(AiJob, job_id).status == "running"
        db.close()
    finally:
        job_governance.unregister_thread(job_id)


# ---------------------------------------------------------------------------
# T1-6 并发闸
# ---------------------------------------------------------------------------


def test_background_job_capacity_limit(monkeypatch):
    from app.core.config import settings

    session_factory = _session_factory()
    monkeypatch.setattr(settings, "background_job_max_concurrency", 0)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda *a, **k: None)

    db = session_factory()
    document = Document(name="o.yaml", fmt="openapi", doc_type="openapi", content_hash="h", raw="x", project_id=1)
    db.add(document)
    db.commit()
    document_id = document.id
    db.close()

    client = _client(session_factory)
    try:
        resp = client.post(
            "/api/testpoints/generate",
            json={"document_id": document_id, "use_schemathesis": False, "use_llm": False, "wait": False},
        )
        assert resp.status_code == 429
        assert "并发已达上限" in resp.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_llm_slot_limits_global_concurrency(monkeypatch):
    monkeypatch.setattr(job_governance, "_LLM_SLOT", threading.Semaphore(2))
    state = {"active": 0, "max_active": 0}
    lock = threading.Lock()

    def worker():
        with job_governance.llm_slot():
            with lock:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            time.sleep(0.08)
            with lock:
                state["active"] -= 1

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert state["max_active"] <= 2
    assert state["max_active"] >= 1


# ---------------------------------------------------------------------------
# T1-5 执行域：详情路径僵尸兜底
# ---------------------------------------------------------------------------


def test_execution_detail_fixes_stale_running():
    session_factory = _session_factory()
    db = session_factory()
    execution = Execution(
        environment_id=None,
        status="running",
        total=1,
        passed=0,
        failed=0,
        case_ids=[],
        started_at=datetime.utcnow() - timedelta(minutes=20),
    )
    db.add(execution)
    db.commit()
    execution_id = execution.id
    db.close()

    client = _client(session_factory)
    try:
        resp = client.get(f"/api/executions/{execution_id}")
        assert resp.status_code == 200
        assert resp.json()["execution"]["status"] == "failed"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 加固批次：需求 AI 评审异步任务 + 执行详情分页
# ---------------------------------------------------------------------------


def test_requirement_review_endpoint_defaults_async(monkeypatch):
    session_factory = _session_factory()
    db = session_factory()
    requirement = Requirement(
        id=1, project_id=1, document_id=1, module_name="m", title="审批流程",
        description="提交后待确认审批人", review_status="draft", reasoning_type="explicit", fingerprint="fp-1",
    )
    db.add(requirement)
    db.commit()
    db.close()

    started = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.type, args))

    monkeypatch.setattr("app.core.jobs.start_background_thread", fake_start)
    client = _client(session_factory)
    try:
        resp = client.post("/api/requirements/1/review")
        assert resp.status_code == 200
        body = resp.json()
        assert body["type"] == "requirement_review"
        assert isinstance(body["job_id"], int)
        assert started and started[0][0] == "requirement_review"
        assert started[0][1] == (body["job_id"], 1)

        job = client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["status"] == "running"
    finally:
        app.dependency_overrides.clear()


def test_run_review_job_succeeds_with_local_fallback(monkeypatch):
    """模型不可用 → 本地规则兜底，任务仍 succeeded 且 degraded=True（点击不悬挂）。"""
    from app.core.llm_client import LLMUnavailableError
    from app.requirement import service as requirement_service

    session_factory = _session_factory()
    db = session_factory()
    requirement = Requirement(
        id=1, project_id=1, document_id=1, module_name="m", title="审批流程",
        description="提交后待确认审批人", review_status="draft", reasoning_type="explicit", fingerprint="fp-1",
    )
    job = AiJob(type="requirement_review", status="running", params={"requirement_id": 1})
    db.add_all([requirement, job])
    db.commit()
    job_id, requirement_id = job.id, 1
    db.close()

    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    monkeypatch.setattr(
        "app.core.llm_client.call_structured",
        lambda *args, **kwargs: (_ for _ in ()).throw(LLMUnavailableError("no key")),
    )
    requirement_service.run_review_job(job_id, requirement_id)

    db = session_factory()
    finished = db.get(AiJob, job_id)
    assert finished.status == "succeeded"
    assert finished.result["degraded"] is True
    assert "模型不可用" in finished.result["degraded_message"]
    db.close()


def test_execution_detail_pagination_and_filter():
    from app.models import Execution, ExecutionResult

    session_factory = _session_factory()
    db = session_factory()
    execution = Execution(environment_id=None, status="completed", total=5, passed=3, failed=2, case_ids=[])
    db.add(execution)
    db.flush()
    for i in range(5):
        db.add(
            ExecutionResult(
                execution_id=execution.id,
                case_id=i,
                status="passed" if i < 3 else "failed",
                request_snapshot={},
                response_snapshot={},
            )
        )
    db.commit()
    execution_id = execution.id
    db.close()

    client = _client(session_factory)
    try:
        all_data = client.get(f"/api/executions/{execution_id}").json()
        assert all_data["total_results"] == 5
        assert len(all_data["results"]) == 5  # size=0 兼容旧行为

        page1 = client.get(f"/api/executions/{execution_id}", params={"page": 1, "size": 2}).json()
        assert len(page1["results"]) == 2
        assert page1["total_results"] == 5
        page3 = client.get(f"/api/executions/{execution_id}", params={"page": 3, "size": 2}).json()
        assert len(page3["results"]) == 1

        failed = client.get(f"/api/executions/{execution_id}", params={"status": "failed"}).json()
        assert failed["total_results"] == 2
        assert all(row["status"] == "failed" for row in failed["results"])

        bad = client.get(f"/api/executions/{execution_id}", params={"status": "nope"})
        assert bad.status_code == 400
    finally:
        app.dependency_overrides.clear()
