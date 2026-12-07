import pathlib

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.service import generate_cases_and_store
from app.core.db import Base
from app.models import TestCase, TestCaseVersion, TestPoint
from app.parsers.openapi import parse_document
from app.testpoint.service import generate_and_store

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_case_incremental_protects_manual_and_versions():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)

    first = generate_cases_and_store(db, document, use_llm=False)
    first_total = db.query(TestCase).count()
    assert first_total == first["to_insert"]
    assert db.query(TestCaseVersion).count() == first_total

    protected = db.query(TestCase).first()
    protected_id = protected.id
    protected.name = "MANUAL-CASE"
    protected.status = "approved"
    protected.locked = True
    db.commit()

    second = generate_cases_and_store(db, document, use_llm=False)
    assert second["to_skip_protected"] >= 1

    db.expire_all()
    still = db.get(TestCase, protected_id)
    assert still is not None
    assert still.name == "MANUAL-CASE"
    assert db.query(TestCase).count() == first_total
    assert second["to_insert"] == 0


def test_case_dry_run_does_not_write():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    generate_cases_and_store(db, document, use_llm=False)
    before = db.query(TestCase).count()

    preview = generate_cases_and_store(db, document, use_llm=False, dry_run=True)
    assert preview["dry_run"] is True
    assert db.query(TestCase).count() == before
    assert preview["to_insert"] == 0


def test_protected_case_writes_conflict_when_not_regenerated():
    """C1/D3：本轮未再生成的受保护用例不失效、写 not_regenerated 冲突。"""
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    generate_cases_and_store(db, document, use_llm=False)

    point = db.query(TestPoint).first()
    orphan = TestCase(
        test_point_id=point.id,
        name="手工遗留用例（不会再生成）",
        status="approved",
        locked=True,
        fingerprint="legacy-manual-fp",
    )
    db.add(orphan)
    db.commit()

    stats = generate_cases_and_store(db, document, use_llm=False)
    db.expire_all()
    fresh = db.get(TestCase, orphan.id)
    assert fresh.stale is not True, "受保护用例不得失效"
    conflicts = (fresh.meta or {}).get("conflicts") or []
    assert any(c.get("source_type") == "not_regenerated" and not c.get("acked") for c in conflicts), "受保护用例必须写未确认冲突"
    assert stats["to_conflict"] >= 1


def test_rejected_testpoint_skipped_in_api_casegen():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)

    target = db.query(TestPoint).first()
    target.review_status = "rejected"
    db.commit()

    stats = generate_cases_and_store(db, document, use_llm=False)
    assert stats["skipped_rejected"] >= 1
    assert any(item["error_code"] == "point_rejected" and item["point_id"] == target.id for item in stats["errors"])
    assert db.query(TestCase).filter(TestCase.test_point_id == target.id).count() == 0


def test_generated_api_testpoints_use_draft_status():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)

    statuses = {point.review_status for point in db.query(TestPoint).all()}
    assert "generated" not in statuses
    assert statuses <= {"draft", "needs_review"}
