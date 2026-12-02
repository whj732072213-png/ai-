import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import Document, Project, Requirement, TestCase, TestPoint


@pytest.fixture()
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
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def _make_requirement_chain(session_factory, count):
    with session_factory() as db:
        project = Project(name=f"批量测试项目-{id(session_factory)}")
        db.add(project)
        db.flush()
        document = Document(project_id=project.id, name="prd.md", doc_type="markdown", content_hash=f"h-{id(session_factory)}", raw="")
        db.add(document)
        db.flush()
        rows = []
        for i in range(count):
            requirement = Requirement(project_id=project.id, document_id=document.id, title=f"需求{i + 1}")
            db.add(requirement)
            db.flush()
            point = TestPoint(project_id=project.id, requirement_id=requirement.id, title=f"测试点{i + 1}", source="requirement")
            db.add(point)
            db.flush()
            case = TestCase(
                project_id=project.id,
                requirement_id=requirement.id,
                test_point_id=point.id,
                name=f"用例{i + 1}",
                case_type="functional",
            )
            db.add(case)
            db.flush()
            rows.append({"requirement_id": requirement.id, "point_id": point.id, "case_id": case.id})
        db.commit()
        return project.id, rows


def test_requirement_bulk_delete_dry_run_and_confirm(env):
    client, session_factory = env
    pid, rows = _make_requirement_chain(session_factory, 2)
    ids = [row["requirement_id"] for row in rows]

    dry = client.post("/api/requirements/bulk-delete", json={"ids": ids})
    assert dry.status_code == 200
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"] == {"requirements_removed": 2, "testpoints_removed": 2, "cases_removed": 2}

    with session_factory() as db:
        assert db.get(Requirement, ids[0]).deleted_at is None

    removed = client.post("/api/requirements/bulk-delete", json={"ids": ids, "confirm": True})
    assert removed.json()["deleted"] is True
    assert removed.json()["affected"]["requirements_removed"] == 2

    with session_factory() as db:
        for row in rows:
            assert db.get(Requirement, row["requirement_id"]).deleted_at is not None
            assert db.get(TestPoint, row["point_id"]).deleted_at is not None
            assert db.get(TestCase, row["case_id"]).deleted_at is not None

    assert client.get("/api/requirements", params={"project_id": pid, "page": 1, "size": 500}).json()["total"] == 0
    assert client.get("/api/testpoints", params={"project_id": pid, "page": 1, "size": 500}).json()["total"] == 0
    assert client.get("/api/testcases", params={"project_id": pid, "page": 1, "size": 500}).json()["total"] == 0


def test_requirement_bulk_delete_skips_missing(env):
    client, session_factory = env
    _, rows = _make_requirement_chain(session_factory, 2)

    removed = client.post(
        "/api/requirements/bulk-delete", json={"ids": [rows[0]["requirement_id"], 999999], "confirm": True}
    )
    assert removed.json()["deleted"] is True
    assert removed.json()["affected"]["requirements_removed"] == 1

    dry = client.post("/api/requirements/bulk-delete", json={"ids": [999999]})
    assert dry.json()["affected"]["requirements_removed"] == 0


def test_requirement_bulk_review_multiple(env):
    client, session_factory = env
    _, rows = _make_requirement_chain(session_factory, 2)
    ids = [row["requirement_id"] for row in rows]

    approved = client.post("/api/requirements/bulk-review", json={"ids": ids, "action": "approve", "reviewer": "ui"})
    assert approved.json()["affected"] == 2

    with session_factory() as db:
        for rid in ids:
            requirement = db.get(Requirement, rid)
            assert requirement.review_status == "approved"
            assert requirement.locked is True

    rejected = client.post("/api/requirements/bulk-review", json={"ids": [ids[0]], "action": "reject", "reviewer": "ui"})
    assert rejected.json()["affected"] == 1
    with session_factory() as db:
        assert db.get(Requirement, ids[0]).review_status == "rejected"

    records = client.get(f"/api/review-records?target_type=requirement&target_id={ids[0]}")
    assert len(records.json()) >= 2


def test_testpoint_bulk_delete(env):
    client, session_factory = env
    pid, rows = _make_requirement_chain(session_factory, 2)
    point_ids = [row["point_id"] for row in rows]

    dry = client.post("/api/testpoints/bulk-delete", json={"ids": point_ids})
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"] == {"testpoints_removed": 2, "cases_removed": 2}

    removed = client.post("/api/testpoints/bulk-delete", json={"ids": point_ids + [999999], "confirm": True})
    assert removed.json()["deleted"] is True
    assert removed.json()["affected"]["testpoints_removed"] == 2

    with session_factory() as db:
        for row in rows:
            assert db.get(TestPoint, row["point_id"]).deleted_at is not None
            assert db.get(TestCase, row["case_id"]).deleted_at is not None
            assert db.get(Requirement, row["requirement_id"]).deleted_at is None

    assert client.get("/api/testpoints", params={"project_id": pid, "page": 1, "size": 500}).json()["total"] == 0


def test_testcase_bulk_delete(env):
    client, session_factory = env
    pid, rows = _make_requirement_chain(session_factory, 2)
    case_ids = [row["case_id"] for row in rows]

    dry = client.post("/api/testcases/bulk-delete", json={"ids": case_ids})
    assert dry.json()["requires_confirm"] is True
    assert dry.json()["affected"] == {"cases_removed": 2}

    removed = client.post("/api/testcases/bulk-delete", json={"ids": case_ids, "confirm": True})
    assert removed.json()["deleted"] is True
    assert removed.json()["affected"]["cases_removed"] == 2

    with session_factory() as db:
        for row in rows:
            assert db.get(TestCase, row["case_id"]).deleted_at is not None
            assert db.get(TestPoint, row["point_id"]).deleted_at is None

    assert client.get("/api/testcases", params={"project_id": pid, "page": 1, "size": 500}).json()["total"] == 0


def test_list_testcases_requirement_id_filter(env):
    client, session_factory = env
    pid, rows = _make_requirement_chain(session_factory, 2)
    target = rows[0]["requirement_id"]

    filtered = client.get("/api/testcases", params={"project_id": pid, "requirement_id": target, "page": 1, "size": 500})
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == rows[0]["case_id"]

    other = client.get(
        "/api/testcases", params={"project_id": pid, "requirement_id": rows[1]["requirement_id"], "page": 1, "size": 500}
    )
    assert other.json()["total"] == 1
    assert other.json()["items"][0]["id"] == rows[1]["case_id"]


def test_finalize_generation_job_three_states():
    from app.casegen.functional import finalize_generation_job
    from app.models import AiJob

    job = AiJob(type="functional_case", status="running", params={})
    finalize_generation_job(job, {"inserted": 1, "updated": 0, "failed": 0, "errors": []})
    assert job.status == "succeeded" and job.progress == 100 and job.finished_at is not None

    job = AiJob(type="functional_case", status="running", params={})
    finalize_generation_job(job, {"inserted": 0, "updated": 0, "failed": 2, "errors": [{"error_code": "llm_unavailable", "message": "no key"}]})
    assert job.status == "failed" and "no key" in job.error

    job = AiJob(type="functional_case", status="running", params={})
    finalize_generation_job(job, {"inserted": 3, "updated": 0, "failed": 1, "errors": [{"error_code": "llm_invalid_output", "message": "bad"}]})
    assert job.status == "partial_succeeded"


def test_clarification_summary_excludes_general(env):
    from app.models import Clarification

    client, session_factory = env
    pid, rows = _make_requirement_chain(session_factory, 1)
    requirement_id = rows[0]["requirement_id"]
    with session_factory() as db:
        db.add(Clarification(requirement_id=requirement_id, kind="general", question="普通澄清"))
        db.add(Clarification(requirement_id=requirement_id, kind="incomplete", question="不完整质疑"))
        db.add(Clarification(requirement_id=requirement_id, kind="duplicate", question="疑似重复质疑"))
        db.commit()

    summary = client.get("/api/clarifications/summary", params={"project_id": pid}).json()
    assert summary["pending"] == 2
    assert summary["by_kind"].get("general", 0) == 0
    assert summary["by_kind"].get("incomplete") == 1
    assert summary["by_kind"].get("duplicate") == 1


def test_clarification_api_returns_user_facing_reason(env):
    from app.models import Clarification

    client, session_factory = env
    _, rows = _make_requirement_chain(session_factory, 1)
    requirement_id = rows[0]["requirement_id"]
    with session_factory() as db:
        db.add(
            Clarification(
                requirement_id=requirement_id,
                kind="general",
                question="规则未明确",
                reason="reasoning_type=unknown 或缺少需求证据",
            )
        )
        db.commit()

    body = client.get(f"/api/requirements/{requirement_id}/clarifications").json()
    assert body
    assert "reasoning_type" not in body[0]["reason_text"]
    assert body[0]["reason_text"] == "原文未给出明确依据，需人工补充确认"
    assert body[0]["reason"] == "reasoning_type=unknown 或缺少需求证据"  # 机器可读字段保留
