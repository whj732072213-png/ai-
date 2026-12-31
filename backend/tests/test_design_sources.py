"""文档在提交、任务交接或规划期间换版，不能让旧内容变成新版本的设计。"""
from datetime import datetime

import pytest

from app.models import AiJob, Document, GenerationBatch, Requirement, TestPoint
from app.requirement import service as requirements
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult
from app.testpoint import service as points
from tests.test_design_api_drafts import first_upload
from tests.test_preparation import api


def change_document(sessions, did, change):
    with sessions() as db:
        doc = db.get(Document, did)
        if change == "delete":
            doc.deleted_at = datetime.utcnow()
        elif change == "move":
            doc.project_id = 12
        elif change == "contract":
            for spec in doc.specs:
                spec.spec_hash = "reparsed-" + str(spec.id)
        else:
            doc.version += 1
            doc.content_hash = "updated"
        db.commit()


@pytest.mark.parametrize("change", ["delete", "move", "version", "contract"])
def test_points_reject_old_plan_even_when_legacy_caller_omits_version(first_upload, monkeypatch, change):
    client, sessions, did = first_upload
    collect = points.collect_points
    invoked = []

    def interrupt(*args, **kwargs):
        items = collect(*args, **kwargs)
        if not invoked:
            invoked.append(True)
            change_document(sessions, did, change)
        return items

    monkeypatch.setattr(points, "collect_points", interrupt)
    res = client.post(f"/api/documents/{did}/points",
                      json={"wait": True, "use_llm": False, "use_schemathesis": False})
    assert invoked and res.status_code == 409, res.text
    with sessions() as db:
        assert not db.query(TestPoint).count()
        assert not db.query(GenerationBatch).filter_by(status="running").count()


def upload(client):
    response = client.post("/api/documents/raw", json={
        "name": "审批.md", "raw": "超过100元的报销申请须由主管审批。", "project_id": 11,
    })
    assert response.status_code == 200
    return response.json()["document_id"]


def extract(chunk, **kwargs):
    return RequirementExtractionResult(requirements=[ExtractedRequirement(
        title="报销审批", description=chunk.text, reasoning_type="explicit", confidence=0.9,
        evidence=[ExtractedEvidence(quote=chunk.text, section="")],
    )])


@pytest.mark.parametrize("change", ["delete", "move", "version"])
def test_prd_changes_during_analysis_stop_before_saving(api, monkeypatch, change):
    client, sessions = api
    did = upload(client)

    def interrupt(chunk, **kwargs):
        change_document(sessions, did, change)
        return extract(chunk)

    monkeypatch.setattr(requirements, "extract_from_chunk", interrupt)
    res = client.post(f"/api/documents/{did}/analyze", json={"wait": True, "expected_version": 1})
    assert res.status_code == 409, res.text
    with sessions() as db:
        assert db.query(AiJob).filter_by(type="requirement_analysis").one().status == "failed"
        assert not db.query(Requirement).count()


@pytest.mark.parametrize("body", [{"expected_version": 2}, {"expected_project_id": 12}])
def test_analysis_confirmation_refuses_different_project_or_version(api, monkeypatch, body):
    client, sessions = api
    did = upload(client)
    monkeypatch.setattr(requirements, "extract_from_chunk", extract)
    res = client.post(f"/api/documents/{did}/analyze", json={"wait": True, **body})
    assert res.status_code == 409, res.text
    with sessions() as db:
        assert not db.query(AiJob).count()
        assert not db.query(Requirement).count()


def test_analysis_handoff_rechecks_the_actual_version_before_extraction(api, monkeypatch):
    from app.api import routes
    from app.core import db as core_db
    client, sessions = api
    did = upload(client)
    calls = []
    monkeypatch.setattr(core_db, "SessionLocal", sessions)
    monkeypatch.setattr(routes, "_start_analysis_thread", lambda *args, **kw: None)
    monkeypatch.setattr(requirements, "extract_from_chunk", lambda *a, **kw: calls.append(1))
    res = client.post(f"/api/documents/{did}/analyze", json={"expected_version": 1, "expected_project_id": 11})
    job_id = res.json()["job_id"]
    change_document(sessions, did, "version")
    requirements.run_analysis_job(job_id, did)
    assert not calls
    with sessions() as db:
        job = db.get(AiJob, job_id)
        assert job.status == "failed" and "版本" in job.error
        assert not db.query(Requirement).count()
