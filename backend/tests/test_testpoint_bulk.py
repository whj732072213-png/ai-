from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import Requirement, TestPoint


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = ingest_document(db, "prd.md", "# 支付\n\n支付下单需要校验余额。")
    document_id = document.id
    r1 = Requirement(
        document_id=document_id, project_id=1, title="需求甲", priority="P1",
        reasoning_type="explicit", review_status="approved", fingerprint="fp-r1",
    )
    r2 = Requirement(
        document_id=document_id, project_id=1, title="需求乙（失效）", priority="P2",
        reasoning_type="inferred", review_status="approved", fingerprint="fp-r2", stale=True,
    )
    r3 = Requirement(
        document_id=document_id, project_id=1, title="需求丙（待复核）", priority="P2",
        reasoning_type="unknown", review_status="needs_review", fingerprint="fp-r3",
    )
    db.add_all([r1, r2, r3])
    db.commit()
    db.refresh(r1)
    db.refresh(r2)
    db.refresh(r3)
    db.add_all(
        [
            TestPoint(title="测试点甲", requirement_id=r1.id, project_id=1, review_status="approved", priority="P1", reasoning_type="explicit"),
            TestPoint(title="测试点乙", requirement_id=r2.id, project_id=1, review_status="approved", priority="P2", reasoning_type="inferred"),
        ]
    )
    db.commit()
    ids = (r1.id, r2.id, r3.id)
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), ids


def test_list_testpoints_by_requirement_ids():
    client, (r1, r2, _r3) = _setup()
    both = client.get("/api/testpoints", params={"requirement_ids": f"{r1},{r2}", "size": 50}).json()
    assert both["total"] == 2
    only_first = client.get("/api/testpoints", params={"requirement_ids": str(r1), "size": 50}).json()
    assert only_first["total"] == 1
    app.dependency_overrides.clear()


def test_list_testpoints_by_single_requirement_id():
    """需求页「下游：测试点」跳转使用 requirement_id 单值参数。"""
    client, (r1, _r2, _r3) = _setup()
    body = client.get("/api/testpoints", params={"requirement_id": r1, "size": 50}).json()
    assert body["total"] == 1
    assert body["items"][0]["requirement_id"] == r1
    app.dependency_overrides.clear()


def test_bulk_generate_requires_selection_and_limit():
    client, _ids = _setup()
    assert client.post("/api/requirements/testpoints/generate-bulk", json={"requirement_ids": []}).status_code == 400
    too_many = client.post(
        "/api/requirements/testpoints/generate-bulk",
        json={"requirement_ids": [1, 2, 3, 4, 5, 6]},
    )
    assert too_many.status_code == 400
    app.dependency_overrides.clear()


def test_bulk_generate_succeeds_and_skips_stale(monkeypatch):
    client, (r1, r2, _r3) = _setup()
    monkeypatch.setattr(
        "app.api.routes.requirement_rules.regenerate_for_requirement",
        lambda db, rid, **kwargs: {"inserted": 1, "updated": 0},
    )
    response = client.post(
        "/api/requirements/testpoints/generate-bulk",
        json={"requirement_ids": [r1, r2]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["succeeded"] == 1
    assert body["skipped"] == 1
    assert body["job_id"] is not None
    statuses = {item["requirement_id"]: item["status"] for item in body["results"]}
    assert statuses[r1] == "ok"
    assert statuses[r2] == "stale"
    app.dependency_overrides.clear()


def test_bulk_generate_skips_needs_review(monkeypatch):
    client, (r1, _r2, r3) = _setup()
    monkeypatch.setattr(
        "app.api.routes.requirement_rules.regenerate_for_requirement",
        lambda db, rid, **kwargs: {"inserted": 1, "updated": 0},
    )
    body = client.post(
        "/api/requirements/testpoints/generate-bulk",
        json={"requirement_ids": [r1, r3]},
    ).json()
    assert body["succeeded"] == 1
    assert body["skipped"] == 1
    statuses = {item["requirement_id"]: item["status"] for item in body["results"]}
    assert statuses[r3] == "needs_review"
    app.dependency_overrides.clear()


def test_bulk_generate_async_returns_running_job(monkeypatch):
    client, (r1, _r2, _r3) = _setup()
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.update(target=target, args=args))
    response = client.post(
        "/api/requirements/testpoints/generate-bulk",
        json={"requirement_ids": [r1], "wait": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert isinstance(body["job_id"], int)

    job = client.get(f"/api/jobs/{body['job_id']}").json()
    assert job["status"] == "running"
    assert job["type"] == "requirement_testpoint_bulk"
    assert captured["args"] == (body["job_id"], [r1])
    app.dependency_overrides.clear()


def test_generate_single_async_returns_running_job(monkeypatch):
    from app.testpoint import requirement_rules

    client, (r1, _r2, _r3) = _setup()
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.update(target=target, args=args))
    response = client.post(f"/api/requirements/{r1}/testpoints/generate", json={"wait": False})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert isinstance(body["job_id"], int)

    job = client.get(f"/api/jobs/{body['job_id']}").json()
    assert job["status"] == "running"
    assert job["type"] == "requirement_testpoint"
    assert captured["target"] is requirement_rules.run_requirement_testpoint_job
    assert captured["args"] == (body["job_id"], r1)
    app.dependency_overrides.clear()


def test_generate_single_rejects_needs_review():
    client, (_r1, _r2, r3) = _setup()
    response = client.post(f"/api/requirements/{r3}/testpoints/generate", json={})
    assert response.status_code == 400
    app.dependency_overrides.clear()
