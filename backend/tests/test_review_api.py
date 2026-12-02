import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.routes import router  # noqa: F401
from app.casegen.service import generate_cases_and_store
from app.core.db import Base, get_db
from app.main import app
from app.models import ReviewRecord, TestCase, TestCaseVersion, TestPoint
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
    point = db.query(TestPoint).first()
    case = db.query(TestCase).first()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, point.id, case.id


def test_patch_point_approves_and_audits():
    client, session_factory, point_id, _ = _setup()
    response = client.patch(f"/api/testpoints/{point_id}", json={"review_status": "approved", "reviewer": "alice", "reason": "looks good"})
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"
    assert response.json()["locked"] is True

    db = session_factory()
    assert db.get(TestPoint, point_id).review_status == "approved"
    assert db.query(ReviewRecord).filter(ReviewRecord.target_type == "test_point").count() == 1
    db.close()
    app.dependency_overrides.clear()


def test_patch_case_edit_creates_version_and_audit():
    client, session_factory, _, case_id = _setup()
    db = session_factory()
    before_versions = db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id).count()
    db.close()

    response = client.patch(f"/api/testcases/{case_id}", json={"name": "MANUAL-EDIT", "level": "P0", "reviewer": "bob"})
    assert response.status_code == 200
    assert response.json()["manual_edited"] is True

    db = session_factory()
    case = db.get(TestCase, case_id)
    assert case.name == "MANUAL-EDIT"
    assert case.version == 2
    assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id).count() == before_versions + 1
    assert db.query(ReviewRecord).filter(ReviewRecord.target_type == "test_case", ReviewRecord.target_id == case_id).count() == 1
    db.close()
    app.dependency_overrides.clear()


def test_bulk_review_dry_run_vs_real():
    client, session_factory, _, case_id = _setup()
    db = session_factory()
    case = db.get(TestCase, case_id)
    assert case.status == "draft"
    db.close()

    dry = client.post("/api/testcases/bulk-review", json={"ids": [case_id], "action": "approve", "dry_run": True})
    assert dry.json()["affected"] == 1 and dry.json()["dry_run"] is True
    db = session_factory()
    assert db.get(TestCase, case_id).status == "draft"
    db.close()

    real = client.post("/api/testcases/bulk-review", json={"ids": [case_id], "action": "approve", "reviewer": "carol"})
    assert real.json()["affected"] == 1
    db = session_factory()
    assert db.get(TestCase, case_id).status == "approved"
    assert db.get(TestCase, case_id).locked is True
    db.close()

    records = client.get(f"/api/review-records?target_type=test_case&target_id={case_id}")
    assert records.status_code == 200 and len(records.json()) >= 1
    app.dependency_overrides.clear()


def test_review_records_global_list():
    from app.models import ReviewRecord

    client, session_factory, point_id, case_id = _setup()
    with session_factory() as db:
        for index in range(3):
            db.add(
                ReviewRecord(
                    target_type="requirement", target_id=10 + index, action="approve",
                    before={}, after={}, reviewer="ui", reason="批量通过",
                )
            )
        db.commit()

    rows = client.get("/api/review-records", params={"limit": 10}).json()
    assert len(rows) == 3
    assert rows[0]["target_type"] == "requirement"
    # 单对象过滤仍可用
    single = client.get("/api/review-records", params={"target_type": "requirement", "target_id": 11}).json()
    assert len(single) == 1
    app.dependency_overrides.clear()
