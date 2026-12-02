import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import Requirement, TestCase, TestPoint


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = ingest_document(db, "prd.md", "# 支付\n\n支付下单需要校验余额。")
    document_id = document.id

    def _req(title, status, priority="P2", reason="inferred"):
        return Requirement(
            document_id=document_id,
            project_id=1,
            title=title,
            priority=priority,
            reasoning_type=reason,
            review_status=status,
            fingerprint=f"fp-{title}",
        )

    db.add_all(
        [
            _req("待复核需求", "needs_review", "P2"),
            _req("草稿需求", "draft", "P1"),
            _req("已通过需求", "approved", "P0"),
            _req("草稿-推断", "draft", "P3", "inferred"),
            _req("草稿-明确", "draft", "P2", "explicit"),
        ]
    )
    db.add_all(
        [
            TestPoint(title="待复核测试点", project_id=1, review_status="needs_review", priority="P2"),
            TestPoint(title="已通过测试点", project_id=1, review_status="approved", priority="P0"),
        ]
    )
    db.add_all(
        [
            TestCase(test_point_id=1, name="待复核用例", case_type="functional", status="needs_review", level="P2"),
            TestCase(test_point_id=1, name="已通过用例", case_type="functional", status="approved", level="P0"),
        ]
    )
    db.commit()
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


def test_requirements_unreviewed_first():
    client = _setup()
    body = client.get("/api/requirements", params={"size": 20}).json()
    statuses = [item["review_status"] for item in body["items"]]
    assert statuses[0] == "needs_review"
    assert statuses.index("needs_review") < statuses.index("approved")
    assert statuses.index("draft") < statuses.index("approved")
    app.dependency_overrides.clear()


def test_requirements_ids_filter_supports_deep_links():
    """深链兜底：按 ids 批量取需求，避免项目需求超过 500 条时选项里没有目标需求。"""
    client = _setup()
    all_items = client.get("/api/requirements", params={"size": 20}).json()["items"]
    wanted = [all_items[0]["id"], all_items[3]["id"]]
    body = client.get("/api/requirements", params={"ids": ",".join(str(i) for i in wanted), "size": 20}).json()
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == set(wanted)
    assert client.get("/api/requirements", params={"ids": "1,x"}).status_code == 400
    app.dependency_overrides.clear()


def test_inferred_before_explicit_within_draft():
    client = _setup()
    items = client.get("/api/requirements", params={"size": 50}).json()["items"]
    idx_inferred = next(i for i, item in enumerate(items) if item["title"] == "草稿-推断")
    idx_explicit = next(i for i, item in enumerate(items) if item["title"] == "草稿-明确")
    assert idx_inferred < idx_explicit
    app.dependency_overrides.clear()


def test_testpoints_unreviewed_first():
    client = _setup()
    body = client.get("/api/testpoints", params={"size": 20}).json()
    statuses = [item["review_status"] for item in body["items"]]
    assert statuses[0] == "needs_review"
    app.dependency_overrides.clear()


def test_testcases_unreviewed_first():
    client = _setup()
    body = client.get("/api/testcases", params={"size": 20}).json()
    statuses = [item["status"] for item in body["items"]]
    assert statuses[0] == "needs_review"
    app.dependency_overrides.clear()


def test_sample_reviews_only_approved():
    client = _setup()
    body = client.get("/api/sample-reviews", params={"target_type": "requirement", "count": 5}).json()
    assert body["items"]
    assert all(item["review_status"] == "approved" for item in body["items"])
    app.dependency_overrides.clear()


def test_sample_reviews_validation_and_cap():
    client = _setup()
    assert client.get("/api/sample-reviews", params={"target_type": "bad"}).status_code == 400
    body = client.get("/api/sample-reviews", params={"target_type": "requirement", "count": 100}).json()
    assert body["count"] <= 20
    app.dependency_overrides.clear()
