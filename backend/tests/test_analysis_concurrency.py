import threading
import time

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, configure_sqlite_engine
from app.core.llm_client import LLMGenerationError
from app.ingest.service import ingest_document
from app.models import AiJob, Requirement
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult
from app.requirement.service import analyze_document

PRD_MULTI = (
    "# 模块A\n\n" + "模块A的业务描述。" * 60
    + "\n\n# 模块B\n\n" + "模块B的业务描述。" * 60
    + "\n\n# 模块C\n\n" + "模块C的业务描述。" * 60
)


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _canned(chunk):
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="模块",
                title=f"需求{chunk.index}",
                description=f"第{chunk.index}块的业务需求描述。",
                priority="P2",
                confidence=0.6,
                reasoning_type="explicit",
                evidence=[ExtractedEvidence(quote=chunk.text[:10], section="")],
            )
        ]
    )


def _slow_extract(monkeypatch, sleep=0.05):
    calls = []
    lock = threading.Lock()
    active = {"n": 0, "peak": 0}

    def fake(chunk, *, title="", spec_hash="", **kwargs):
        with lock:
            calls.append(chunk.index)
            active["n"] += 1
            active["peak"] = max(active["peak"], active["n"])
        try:
            time.sleep(sleep)
            return _canned(chunk)
        finally:
            with lock:
                active["n"] -= 1

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    return calls, active


def test_concurrency_1_and_2_consistent(monkeypatch):
    def run(concurrency):
        monkeypatch.setattr(settings, "analyze_concurrency", concurrency)
        db = _session()
        document, _ = ingest_document(db, "prd.md", PRD_MULTI)
        _slow_extract(monkeypatch)
        stats = analyze_document(db, document)
        titles = sorted(item.title for item in db.query(Requirement).all())
        return stats, titles

    stats1, titles1 = run(1)
    stats2, titles2 = run(2)
    assert stats1["chunks_succeeded"] == 3
    assert stats2["chunks_succeeded"] == 3
    assert stats1["chunks_failed"] == 0
    assert stats2["chunks_failed"] == 0
    assert stats1["requirements_inserted"] == 3
    assert stats2["requirements_inserted"] == 3
    assert titles1 == titles2 == ["需求0", "需求1", "需求2"]


def test_single_chunk_failure_does_not_affect_others(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)

    def fake(chunk, *, title="", spec_hash="", **kwargs):
        time.sleep(0.05)
        if chunk.index == 1:
            raise LLMGenerationError("boom")
        return _canned(chunk)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    stats = analyze_document(db, document)
    assert stats["chunks_succeeded"] == 2
    assert stats["chunks_failed"] == 1
    assert [item["index"] for item in stats["failed_chunks"]] == [1]
    assert db.query(Requirement).count() == 2
    job = db.query(AiJob).filter(AiJob.type == "requirement_analysis").first()
    assert job.status == "partial_succeeded"


def test_resume_retries_failed_after_concurrent_failure(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)

    def failing(chunk, *, title="", spec_hash="", **kwargs):
        time.sleep(0.02)
        if chunk.index == 2:
            raise LLMGenerationError("boom")
        return _canned(chunk)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", failing)
    stats = analyze_document(db, document)
    assert stats["chunks_failed"] == 1
    job = db.query(AiJob).filter(AiJob.type == "requirement_analysis").first()

    retry_calls = []

    def ok_extract(chunk, *, title="", spec_hash="", **kwargs):
        retry_calls.append(chunk.index)
        return _canned(chunk)

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", ok_extract)
    stats2 = analyze_document(db, document, job_id=job.id, retry_chunk_indexes=[2])
    assert sorted(retry_calls) == [2]
    assert stats2["chunks_failed"] == 0
    db.expire_all()
    assert db.get(AiJob, job.id).status == "succeeded"
    assert db.query(Requirement).count() == 3


def test_concurrency_peak_bounded(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD_MULTI)
    calls, active = _slow_extract(monkeypatch, sleep=0.05)
    analyze_document(db, document)
    assert len(calls) == 3
    assert active["peak"] <= 2


def test_sqlite_file_multiconnection_writes(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'conc.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    configure_sqlite_engine(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE kv (key TEXT PRIMARY KEY, value TEXT)"))

    def writer(worker: int):
        with engine.connect() as conn:
            for j in range(25):
                conn.execute(
                    text("INSERT INTO kv (key, value) VALUES (:k, :v)"),
                    {"k": f"{worker}-{j}", "v": "x" * 400},
                )
                conn.commit()

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM kv")).scalar_one()
    assert count == 200
