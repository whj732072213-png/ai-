"""Project boundaries must hold for live content and historical versions."""
import json
from datetime import datetime

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import Document, Project


@pytest.fixture
def database():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add_all([Project(id=1, name="active"), Project(id=2, name="archived", status="archived")])
        db.commit()
        yield db
    engine.dispose()


@pytest.mark.parametrize("name,content,hint", [
    ("prd.txt", "Sample requirements", None),
    ("api.json", json.dumps({"openapi":"3.0.0", "info":{"title":"audit", "version":"1"}, "paths":{}}), None),
    ("api.md", "| 方法 | 路径 | 说明 |\n|---|---|---|\n| GET | /ping | ping |", "api"),
])
def test_unassigned_content_does_not_reuse_project_document(database, name, content, hint):
    first, _ = ingest_document(database, name, content, project_id=1, doc_type_hint=hint)
    second, hit = ingest_document(database, name, content, project_id=None, doc_type_hint=hint)
    assert not hit and second.id != first.id and second.project_id is None
    again, hit = ingest_document(database, name, content, project_id=None, doc_type_hint=hint)
    assert hit and again.id == second.id


def test_unassigned_content_does_not_reuse_project_history(database):
    first, _ = ingest_document(database, "prd.txt", "old content", project_id=1)
    ingest_document(database, "prd.txt", "new content", project_id=1)
    second, hit = ingest_document(database, "other.txt", "old content")
    assert not hit and second.id != first.id and second.project_id is None


@pytest.mark.parametrize("endpoint", ["/api/documents", "/api/documents/raw", "/api/documents/upload"])
@pytest.mark.parametrize("project_id", [0, -1, 999999, 2])
def test_document_http_writes_reject_invalid_project(database, endpoint, project_id):
    def override():
        yield database
    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        if endpoint.endswith("upload"):
            response = client.post(endpoint, files={"file":("test.txt", b"synthetic content")},
                                   data={"project_id":str(project_id)})
        else:
            response = client.post(endpoint, json={"name":"test.txt", "raw":"synthetic content", "project_id":project_id})
        assert response.status_code == 400
        assert database.query(Document).count() == 0
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.parametrize("scope,expected", [
    (None, {"assigned.txt", "unassigned.txt"}),
    (0, {"assigned.txt", "unassigned.txt"}),
    (-1, {"unassigned.txt"}),
    (1, {"assigned.txt"}),
    (999999, set()),
])
def test_document_list_project_scopes_exclude_deleted(database, scope, expected):
    ingest_document(database, "assigned.txt", "assigned", project_id=1)
    ingest_document(database, "unassigned.txt", "unassigned")
    deleted, _ = ingest_document(database, "deleted.txt", "deleted")
    deleted.deleted_at = datetime.utcnow()
    database.commit()
    def override():
        yield database
    app.dependency_overrides[get_db] = override
    try:
        response = TestClient(app).get("/api/documents", params={} if scope is None else {"project_id": scope})
        assert response.status_code == 200
        assert {item["name"] for item in response.json()} == expected
    finally:
        app.dependency_overrides.pop(get_db, None)
