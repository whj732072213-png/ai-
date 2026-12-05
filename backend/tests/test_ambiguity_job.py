import threading
import time

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import AiJob, Clarification, Document, Requirement
from app.requirement import ambiguity


def _session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def _mk_document(db, name="prd.docx"):
    document = Document(name=name, fmt="docx", doc_type="docx", content_hash=f"hash-{name}", raw="内容", project_id=1)
    db.add(document)
    db.flush()
    return document


def _mk_requirement(db, document, title, description):
    requirement = Requirement(
        project_id=1,
        document_id=document.id,
        module_name="模块",
        title=title,
        description=description,
        review_status="draft",
        reasoning_type="explicit",
        fingerprint=f"fp-{document.id}-{title}",
    )
    db.add(requirement)
    db.flush()
    return requirement


def test_llm_review_runs_chunks_concurrently_with_progress(monkeypatch):
    """分块评审并发执行（不再是 N 块 × 单块耗时的串行累加），并逐块回报进度。"""
    from app.requirement.ambiguity import DocumentAmbiguityFinding, DocumentAmbiguityResult

    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    requirements = [_mk_requirement(db, document, f"需求{i}", f"需求{i}的描述") for i in range(130)]
    db.commit()

    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "calls": 0}

    def fake_call(system, user, schema, **kwargs):
        with lock:
            state["active"] += 1
            state["calls"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.08)
        with lock:
            state["active"] -= 1
        return (
            DocumentAmbiguityResult(
                findings=[
                    DocumentAmbiguityFinding(
                        kind="ambiguity",
                        question="金额舍入口径不一致",
                        reason="同文档出现多种舍入方式",
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.requirement.ambiguity.call_structured", fake_call)
    progresses: list[tuple[int, int, int]] = []
    findings, llm_status = ambiguity._llm_review(
        db,
        document,
        requirements,
        {},
        progress_cb=lambda done, total, failed: progresses.append((done, total, failed)),
        concurrency=3,
    )

    assert state["calls"] == 3, "130 条需求按 60 条/块应为 3 块"
    assert state["max_active"] >= 2, "分块必须并发执行"
    assert llm_status["concurrency"] == 3
    assert llm_status["status"] == "ok"
    assert progresses == [(1, 3, 0), (2, 3, 0), (3, 3, 0)]
    # 3 块返回相同 finding，跨块去重后只保留 1 条
    assert len(findings) == 1
    db.close()


def test_run_ambiguity_review_job_persists_and_finishes(monkeypatch):
    """后台任务：跑完落 Clarification，job 进度 100、结果不含 findings 明细（避免 job.result 膨胀）。"""
    from app.core.llm_client import LLMUnavailableError

    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    _mk_requirement(db, document, "审批流程", "提交后待确认审批人")
    job = AiJob(type="ambiguity_review", status="running", params={"document_id": document.id})
    db.add(job)
    db.commit()
    job_id, document_id = job.id, document.id
    db.close()

    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    monkeypatch.setattr(
        "app.requirement.ambiguity.call_structured",
        lambda *args, **kwargs: (_ for _ in ()).throw(LLMUnavailableError("no key")),
    )

    ambiguity.run_ambiguity_review_job(job_id, document_id)

    db = session_factory()
    finished = db.get(AiJob, job_id)
    assert finished is not None
    assert finished.status == "succeeded"
    assert finished.progress == 100
    assert finished.result["inserted"] >= 1
    assert finished.result["degraded"] is True
    assert finished.result["stage"] == "done"
    assert "findings" not in finished.result
    assert db.query(Clarification).count() >= 1
    db.close()


def test_run_ambiguity_review_job_marks_failed(monkeypatch):
    """后台任务异常必须落到 job.status=failed + error，供前端展示与重试。"""
    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    job = AiJob(type="ambiguity_review", status="running", params={"document_id": document.id})
    db.add(job)
    db.commit()
    job_id, document_id = job.id, document.id
    db.close()

    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)

    def boom(*args, **kwargs):
        raise RuntimeError("provider exploded")

    monkeypatch.setattr(ambiguity, "review_document_ambiguities", boom)

    ambiguity.run_ambiguity_review_job(job_id, document_id)

    db = session_factory()
    failed = db.get(AiJob, job_id)
    assert failed.status == "failed"
    assert "provider exploded" in failed.error
    assert failed.finished_at is not None
    db.close()


def _client(session_factory) -> TestClient:
    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


def _seed_document(session_factory) -> int:
    db = session_factory()
    document = _mk_document(db)
    db.commit()
    document_id = document.id
    db.close()
    return document_id


class _DummyThread:
    def __init__(self, target, args, daemon=False, kwargs=None):
        self.target = target
        self.args = args
        self.daemon = daemon
        self.kwargs = kwargs or {}
        self.started = False

    def start(self):
        self.started = True

    def is_alive(self):
        return False


def test_ambiguity_review_endpoint_defaults_to_async_job(monkeypatch):
    """默认异步：立即返回 job_id（不再同步等 6 分钟导致前端 120s 超时）；重复点击复用运行中任务。"""
    session_factory = _session_factory()
    client = _client(session_factory)
    document_id = _seed_document(session_factory)
    captured: list[_DummyThread] = []

    def fake_thread(target, args, daemon=False, kwargs=None):
        thread = _DummyThread(target, args, daemon=daemon, kwargs=kwargs)
        captured.append(thread)
        return thread

    started: list[tuple] = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.id, target, args))

    monkeypatch.setattr("app.core.jobs.start_background_thread", fake_start)
    try:
        response = client.post(f"/api/documents/{document_id}/ambiguity-review")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "running"
        assert body["type"] == "ambiguity_review"
        assert isinstance(body["job_id"], int)
        assert len(started) == 1
        assert started[0][0] == body["job_id"]
        assert started[0][1] is ambiguity.run_ambiguity_review_job
        assert started[0][2] == (body["job_id"], document_id)

        job = client.get(f"/api/jobs/{body['job_id']}").json()
        assert job["type"] == "ambiguity_review"
        assert job["status"] == "running"

        again = client.post(f"/api/documents/{document_id}/ambiguity-review").json()
        assert again["job_id"] == body["job_id"]
        assert again["reused"] is True
        assert len(started) == 1, "已有运行中任务时不得重复起线程/重复计费"
    finally:
        app.dependency_overrides.clear()


def test_ambiguity_review_endpoint_wait_true_keeps_sync(monkeypatch):
    """wait=true 保留原同步契约（脚本/测试兼容）。"""
    session_factory = _session_factory()
    client = _client(session_factory)
    document_id = _seed_document(session_factory)
    called = {}

    def fake_review(db, document):
        called["document_id"] = document.id
        return {"ok": True, "findings": [], "inserted": 0, "total": 0}

    monkeypatch.setattr("app.api.routes.ambiguity_detector.review_document_ambiguities", fake_review)
    try:
        response = client.post(f"/api/documents/{document_id}/ambiguity-review", params={"wait": "true"})
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert called["document_id"] == document_id

        db = session_factory()
        assert db.query(AiJob).count() == 0
        db.close()
    finally:
        app.dependency_overrides.clear()
