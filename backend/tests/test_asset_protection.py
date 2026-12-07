import pathlib

from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import TestPoint
from app.parsers.openapi import parse_document
from app.testpoint.service import generate_and_store

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_incremental_upsert_and_protection():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)

    first = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    count = first["rule"]
    assert count >= 1
    assert first["to_insert"] == first["total"]
    assert db.query(TestPoint).filter(TestPoint.source == "rule").count() == count

    protected = db.query(TestPoint).filter(TestPoint.source == "rule").first()
    protected_id = protected.id
    protected.title = "MANUAL-TITLE"
    protected.review_status = "approved"
    protected.locked = True
    db.commit()

    second = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    assert second["to_insert"] == 0
    assert second["to_skip_protected"] >= 1

    duplicates = (
        db.query(TestPoint.fingerprint, func.count(TestPoint.id))
        .group_by(TestPoint.fingerprint)
        .having(func.count(TestPoint.id) > 1)
        .all()
    )
    assert duplicates == []

    db.expire_all()
    still = db.get(TestPoint, protected_id)
    assert still is not None
    assert still.title == "MANUAL-TITLE"
    assert db.query(TestPoint).filter(TestPoint.source == "rule").count() == count


def test_stale_when_field_removed():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)

    login = [spec for spec in document.specs if spec.path == "/login"][0]
    affected = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id == login.id, TestPoint.title.like("%username%"))
        .all()
    )
    ids = [point.id for point in affected]
    assert ids

    body = dict(login.request_body_schema or {})
    inner = dict(body.get("schema") or {})
    properties = dict(inner.get("properties") or {})
    properties.pop("username", None)
    inner["properties"] = properties
    inner["required"] = [item for item in (inner.get("required") or []) if item != "username"]
    body["schema"] = inner
    login.request_body_schema = body
    db.commit()

    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    db.expire_all()
    for point_id in ids:
        point = db.get(TestPoint, point_id)
        assert point is not None and point.stale is True


def test_protected_point_writes_conflict_when_not_regenerated():
    """T1/D3：契约变化后受保护接口点不失效、写 not_regenerated 冲突。"""
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)

    login = [spec for spec in document.specs if spec.path == "/login"][0]
    affected = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id == login.id, TestPoint.title.like("%username%"))
        .all()
    )
    assert affected
    protected = affected[0]
    protected.review_status = "approved"
    protected.locked = True
    db.commit()

    body = dict(login.request_body_schema or {})
    inner = dict(body.get("schema") or {})
    properties = dict(inner.get("properties") or {})
    properties.pop("username", None)
    inner["properties"] = properties
    inner["required"] = [item for item in (inner.get("required") or []) if item != "username"]
    body["schema"] = inner
    login.request_body_schema = body
    db.commit()

    stats = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    db.expire_all()
    fresh = db.get(TestPoint, protected.id)
    assert fresh.stale is not True, "受保护接口点不得失效"
    conflicts = (fresh.extra or {}).get("conflicts") or []
    assert any(c.get("source_type") == "not_regenerated" and not c.get("acked") for c in conflicts), "受保护接口点必须写未确认冲突"
    assert stats["to_conflict"] >= 1


def test_dry_run_matches_real_and_does_not_write():
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    before = db.query(TestPoint).count()

    login = [spec for spec in document.specs if spec.path == "/login"][0]
    body = dict(login.request_body_schema or {})
    inner = dict(body.get("schema") or {})
    properties = dict(inner.get("properties") or {})
    properties.pop("role", None)
    inner["properties"] = properties
    body["schema"] = inner
    login.request_body_schema = body
    db.commit()

    preview = generate_and_store(db, document, use_schemathesis=False, use_llm=False, dry_run=True)
    assert preview["dry_run"] is True
    assert db.query(TestPoint).count() == before

    real = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    for key in ("to_insert", "to_update", "to_stale", "to_skip_protected", "to_skip_same", "to_deferred"):
        assert preview[key] == real[key], key
