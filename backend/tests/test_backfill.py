from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.backfill import backfill
from app.core.db import Base
from app.core.fingerprint import build, llm_key, rule_key
from app.models import TestCase, TestCaseVersion, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_backfill_restores_fingerprints_and_is_idempotent():
    db = _session()
    rule_point = TestPoint(
        api_spec_id=1,
        title="GET /x 缺少必填字段 body.username",
        category="missing",
        source="rule",
        priority="P1",
    )
    llm_point = TestPoint(
        api_spec_id=1,
        title="GET /x 业务场景A",
        category="business",
        source="llm",
        priority="P2",
    )
    db.add_all([rule_point, llm_point])
    db.commit()

    case = TestCase(test_point_id=rule_point.id, name="用例A", level="P1", status="draft")
    db.add(case)
    db.commit()

    stats = backfill(db)
    assert stats["points"] == 2
    assert stats["cases"] == 1
    assert stats["versions"] == 1

    db.expire_all()
    expected_rule = rule_key(
        owner="api_spec:1", category="missing", field_loc="body", field_name="username", mutation="missing"
    )
    expected_llm = llm_key(owner="api_spec:1", category="business", title="GET /x 业务场景A")
    expected_case = build({"kind": "case", "point": case.id, "name": "用例a", "level": "P1"})

    assert db.get(TestPoint, rule_point.id).fingerprint == expected_rule
    assert db.get(TestPoint, llm_point.id).fingerprint == expected_llm
    assert db.get(TestCase, case.id).fingerprint == expected_case
    assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case.id).count() == 1

    again = backfill(db)
    assert again["points"] == 0
    assert again["cases"] == 0
    assert again["versions"] == 0
