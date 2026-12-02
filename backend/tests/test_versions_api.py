import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.service import generate_cases_and_store
from app.core.db import Base, get_db
from app.main import app
from app.models import TestCase, TestCaseVersion
from app.parsers.openapi import parse_document
from app.testpoint.service import generate_and_store

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    generate_cases_and_store(db, document, use_llm=False)
    case = db.query(TestCase).first()
    original_name = case.name
    case_id = case.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, case_id, original_name


def test_versions_diff_and_rollback():
    client, session_factory, case_id, original_name = _setup()

    assert client.patch(f"/api/testcases/{case_id}", json={"name": "EDIT-A", "level": "P0"}).status_code == 200
    assert client.patch(f"/api/testcases/{case_id}", json={"name": "EDIT-B"}).status_code == 200

    versions = client.get(f"/api/testcases/{case_id}/versions")
    assert versions.status_code == 200
    numbers = [item["version"] for item in versions.json()]
    assert numbers == [1, 2, 3]

    diff = client.get(f"/api/testcases/{case_id}/versions/diff?from_version=1&to_version=3")
    assert diff.status_code == 200
    assert diff.json()["changes"]["name"] == {"from": original_name, "to": "EDIT-B"}

    rollback = client.post(f"/api/testcases/{case_id}/rollback", json={"version": 1, "reviewer": "dave"})
    assert rollback.status_code == 200
    assert rollback.json()["version"] == 4

    db = session_factory()
    case = db.get(TestCase, case_id)
    assert case.name == original_name
    assert case.manual_edited is True
    assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id).count() == 4
    db.close()

    records = client.get(f"/api/review-records?target_type=test_case&target_id={case_id}")
    assert any(item["action"] == "rollback" for item in records.json())
    app.dependency_overrides.clear()
