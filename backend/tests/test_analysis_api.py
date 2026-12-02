from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import AiJob, AnalysisChunkCheckpoint, DocumentVersion

PRD = "# 支付\n\n支付下单需要校验余额，余额不足不得下单。\n"


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = ingest_document(db, "prd.md", PRD)
    document_id = document.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, document_id


def test_analyze_status_reports_checkpoints_and_stall():
    client, session_factory, document_id = _setup()
    db = session_factory()
    job = AiJob(
        type="requirement_analysis",
        status="running",
        params={"document_id": document_id, "version": 1},
        updated_at=datetime.utcnow() - timedelta(minutes=10),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    db.add(AnalysisChunkCheckpoint(job_id=job.id, document_id=document_id, chunk_index=0, status="succeeded", result={"requirements": []}))
    db.add(AnalysisChunkCheckpoint(job_id=job.id, document_id=document_id, chunk_index=1, status="failed", error="boom"))
    db.commit()
    job_id = job.id
    db.close()

    response = client.get(f"/api/documents/{document_id}/analyze/status")
    assert response.status_code == 200
    body = response.json()
    assert body["job"]["id"] == job_id
    assert body["is_stalled"] is True
    assert body["checkpoints"] == {"total": 2, "succeeded": 1, "failed": 1}
    app.dependency_overrides.clear()


def test_recover_endpoint_clears_stalled_job():
    client, session_factory, document_id = _setup()
    db = session_factory()
    job = AiJob(
        type="requirement_analysis",
        status="running",
        params={"document_id": document_id, "version": 1},
        updated_at=datetime.utcnow() - timedelta(minutes=10),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    job_id = job.id
    db.close()

    response = client.post(f"/api/jobs/recover?document_id={document_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["recovered"] == 1
    assert job_id in body["job_ids"]

    db = session_factory()
    assert db.get(AiJob, job_id).status == "failed"
    db.close()
    app.dependency_overrides.clear()


def test_analyze_status_unknown_document_404():
    client, session_factory, document_id = _setup()
    response = client.get("/api/documents/99999/analyze/status")
    assert response.status_code == 404
    app.dependency_overrides.clear()


def test_resume_rejects_when_document_version_changed():
    client, session_factory, document_id = _setup()
    db = session_factory()
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    old_version_id = version.id
    db.add(
        DocumentVersion(
            document_id=document_id,
            version=version.version + 1,
            content_hash="newhash-verify",
            raw="",
            parsed={"text": "新版本内容"},
        )
    )
    db.commit()

    job = AiJob(
        type="requirement_analysis",
        status="running",
        params={"document_id": document_id, "version": version.version},
        updated_at=datetime.utcnow() - timedelta(minutes=10),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    db.add(
        AnalysisChunkCheckpoint(
            job_id=job.id,
            document_id=document_id,
            document_version_id=old_version_id,
            chunk_index=0,
            status="succeeded",
            result={"requirements": []},
        )
    )
    db.commit()
    job_id = job.id
    db.close()

    response = client.post(f"/api/documents/{document_id}/analyze", json={"resume": True})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "document_changed"
    assert body["job_id"] is None

    db = session_factory()
    assert db.get(AiJob, job_id).status == "failed"
    db.close()
    app.dependency_overrides.clear()
