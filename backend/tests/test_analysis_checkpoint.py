from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.ingest.service import ingest_document
from app.models import AiJob, AnalysisChunkCheckpoint, DocumentVersion, Requirement
from app.requirement.chunker import chunk_document, chunk_fingerprint
from app.requirement.extractor import ExtractedRequirement, RequirementExtractionResult
from app.requirement.service import analyze_document, recover_stalled_jobs

PRD_MULTI = (
    "# 模块A\n\n" + "模块A的业务描述。" * 60
    + "\n\n# 模块B\n\n" + "模块B的业务描述。" * 60
    + "\n\n# 模块C\n\n" + "模块C的业务描述。" * 60
)


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _canned(chunk_index: int) -> RequirementExtractionResult:
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="模块",
                title=f"需求{chunk_index}",
                description=f"第{chunk_index}块的业务需求描述。",
                priority="P2",
                confidence=0.6,
                reasoning_type="inferred",
            )
        ]
    )


def _chunks(db, document):
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    return chunk_document(version.parsed or {}, document.doc_type or "")


def _make_job(db, document, status="running", updated_at=None):
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    job = AiJob(
        type="requirement_analysis",
        status=status,
        params={"document_id": document.id, "version": version.version},
        updated_at=updated_at or datetime.utcnow(),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _add_checkpoint(db, job, document, chunk_index, status, result=None):
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    chunks = chunk_document(version.parsed or {}, document.doc_type or "")
    db.add(
        AnalysisChunkCheckpoint(
            job_id=job.id,
            document_id=document.id,
            document_version_id=version.id,
            chunk_index=chunk_index,
            chunk_fp=chunk_fingerprint(chunks[chunk_index].text),
            status=status,
            result=result.model_dump() if result is not None else None,
            updated_at=datetime.utcnow(),
        )
    )
    db.commit()


def test_multichunk_fixture_has_three_chunks():
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    assert len(_chunks(db, document)) == 3


def test_resume_skips_succeeded_and_retries_failed(monkeypatch):
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    _add_checkpoint(db, job, document, 0, "succeeded", _canned(0))
    _add_checkpoint(db, job, document, 1, "failed")

    calls = []

    def fake(chunk, **kwargs):
        calls.append(chunk.index)
        return _canned(chunk.index)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    stats = analyze_document(db, document, job_id=job.id)

    assert 0 not in calls
    # 并发抽取后调用顺序不确定，只断言集合（无顺序语义）
    assert sorted(calls) == [1, 2]
    assert stats["chunks_failed"] == 0
    assert db.query(Requirement).count() == 3

    db.expire_all()
    finished = db.get(AiJob, job.id)
    assert finished.status == "succeeded"
    assert finished.progress == 100


def test_resume_completed_job_is_idempotent(monkeypatch):
    calls = []

    def fake(chunk, **kwargs):
        calls.append(chunk.index)
        return _canned(chunk.index)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    analyze_document(db, document, job_id=job.id)
    assert db.query(Requirement).count() == 3
    first_calls = len(calls)

    again = analyze_document(db, document, job_id=job.id)
    assert len(calls) == first_calls
    assert db.query(Requirement).count() == 3
    assert again["chunks_succeeded"] == 3


def test_checkpoint_written_after_each_chunk(monkeypatch):
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, **k: _canned(chunk.index))
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    analyze_document(db, document, job_id=job.id)

    rows = db.query(AnalysisChunkCheckpoint).filter(AnalysisChunkCheckpoint.job_id == job.id).all()
    assert len(rows) == 3
    assert all(row.status == "succeeded" for row in rows)
    assert all(row.result for row in rows)


def test_dry_run_writes_no_checkpoint(monkeypatch):
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, **k: _canned(chunk.index))
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    analyze_document(db, document, dry_run=True)
    assert db.query(AnalysisChunkCheckpoint).count() == 0
    assert db.query(Requirement).count() == 0


def test_heartbeat_updated_before_first_extract(monkeypatch):
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    job.updated_at = datetime.utcnow() - timedelta(hours=1)
    db.commit()
    old = job.updated_at

    seen = {}

    def fake(chunk, **kwargs):
        seen["heartbeat"] = db.get(AiJob, job.id).updated_at
        return _canned(chunk.index)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    analyze_document(db, document, job_id=job.id)
    assert seen["heartbeat"] is not None
    assert seen["heartbeat"] > old


def test_recover_stalled_jobs_marks_interrupted():
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    stalled = _make_job(db, document, updated_at=datetime.utcnow() - timedelta(minutes=10))
    fresh = _make_job(db, document, updated_at=datetime.utcnow())

    result = recover_stalled_jobs(db, document_id=document.id)
    assert result["recovered"] == 1
    assert result["job_ids"] == [stalled.id]

    db.expire_all()
    assert db.get(AiJob, stalled.id).status == "failed"
    assert "中断" in db.get(AiJob, stalled.id).error
    assert db.get(AiJob, fresh.id).status == "running"


def test_stalled_ignores_alive_thread():
    import threading

    from app.api import routes as routes_mod
    from app.requirement import service as svc

    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document, updated_at=datetime.utcnow() - timedelta(minutes=10))

    event = threading.Event()
    thread = threading.Thread(target=lambda: event.wait(5), daemon=True)
    svc.register_analysis_thread(job.id, thread)
    thread.start()
    try:
        db.expire_all()
        assert routes_mod._job_is_stalled(db.get(AiJob, job.id)) is False
    finally:
        event.set()
        thread.join(timeout=5)
        svc.unregister_analysis_thread(job.id)

    db.expire_all()
    assert routes_mod._job_is_stalled(db.get(AiJob, job.id)) is True


def test_resume_does_not_reuse_mismatched_chunk_fingerprint(monkeypatch):
    """docs/plans/16 第 2 步：检查点复用前校验块内容指纹，指纹不匹配不得复用。"""
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    _add_checkpoint(db, job, document, 0, "succeeded", _canned(0))
    row = db.query(AnalysisChunkCheckpoint).filter_by(job_id=job.id, chunk_index=0).first()
    row.chunk_fp = "deadbeef0000"
    db.commit()

    calls = []

    def fake(chunk, **kwargs):
        calls.append(chunk.index)
        return _canned(chunk.index)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    analyze_document(db, document, job_id=job.id)
    assert 0 in calls


def test_resume_does_not_reuse_other_version_checkpoint(monkeypatch):
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    _add_checkpoint(db, job, document, 0, "succeeded", _canned(0))
    row = db.query(AnalysisChunkCheckpoint).filter_by(job_id=job.id, chunk_index=0).first()
    row.document_version_id = 999999
    db.commit()

    calls = []

    def fake(chunk, **kwargs):
        calls.append(chunk.index)
        return _canned(chunk.index)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    analyze_document(db, document, job_id=job.id)
    assert 0 in calls

    db.expire_all()
    row = db.query(AnalysisChunkCheckpoint).filter_by(job_id=job.id, chunk_index=0).first()
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    assert row.document_version_id == version.id


def test_resume_elapsed_accumulates_from_previous_snapshot(monkeypatch):
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    job = _make_job(db, document)
    job.result = {"elapsed_ms": 50000, "stage": "extracting"}
    db.commit()
    _add_checkpoint(db, job, document, 0, "succeeded", _canned(0))

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, **k: _canned(chunk.index))
    analyze_document(db, document, job_id=job.id)

    db.expire_all()
    finished = db.get(AiJob, job.id)
    assert finished.status == "succeeded"
    assert finished.result["elapsed_ms"] >= 50000
