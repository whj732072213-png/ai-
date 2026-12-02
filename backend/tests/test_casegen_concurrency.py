import time

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.functional import FunctionalCase, FunctionalCaseResult, generate_cases_for_points
from app.core.config import settings
from app.core.db import Base
from app.core.llm_client import LLMGenerationError
from app.models import BusinessRule, Requirement, TestCase, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed_points(db, count=3, needs_confirmation=False):
    ids = []
    for i in range(1, count + 1):
        requirement = Requirement(document_id=1, module_name="模块", title=f"需求{i}", fingerprint=f"req-c-{i}")
        db.add(requirement)
        db.flush()
        db.add(
            BusinessRule(
                requirement_id=requirement.id,
                name=f"规则{i}",
                description="规则描述",
                needs_confirmation=needs_confirmation,
                is_explicit=True,
                fingerprint=f"rule-c-{i}",
            )
        )
        point = TestPoint(
            requirement_id=requirement.id,
            module_name="模块",
            title=f"测试点{i}",
            description="描述",
            source="requirement",
            category="positive",
            priority="P1",
            expected_behavior="行为",
            review_status="draft",
            fingerprint=f"pt-c-{i}",
        )
        db.add(point)
        db.flush()
        ids.append(point.id)
    db.commit()
    return ids


def _full_cover_mock(*args, **kwargs):
    time.sleep(0.05)
    operation_id = kwargs.get("operation_id", "")
    point_id = int(operation_id.rsplit(":", 1)[-1])
    return (
        FunctionalCaseResult(
            cases=[
                FunctionalCase(
                    title="正常流程用例",
                    steps=["步骤一", "步骤二"],
                    expected_result="结果符合预期",
                    priority="P1",
                    covered_rules=[f"规则{point_id}"],
                )
            ]
        ),
        False,
    )


def test_concurrency_1_and_2_consistent(monkeypatch):
    def run(concurrency):
        monkeypatch.setattr(settings, "analyze_concurrency", concurrency)
        monkeypatch.setattr("app.casegen.functional.call_structured", _full_cover_mock)
        db = _session()
        ids = _seed_points(db)
        stats = generate_cases_for_points(db, ids)
        names = sorted(item.name for item in db.query(TestCase).all())
        return stats, names

    stats1, names1 = run(1)
    stats2, names2 = run(2)
    assert stats1["inserted"] == 3
    assert stats2["inserted"] == 3
    assert stats1["failed"] == 0
    assert stats2["failed"] == 0
    assert stats1["rules_covered"] == 3 and stats1["rules_total"] == 3
    assert stats2["rules_covered"] == 3 and stats2["rules_total"] == 3
    assert stats1["uncovered_rules"] == [] and stats2["uncovered_rules"] == []
    assert names1 == names2


def test_single_point_failure_isolation(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)

    def flaky(*args, **kwargs):
        time.sleep(0.05)
        operation_id = kwargs.get("operation_id", "")
        point_id = int(operation_id.rsplit(":", 1)[-1])
        if point_id % 2 == 0:
            raise LLMGenerationError("bad output")
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常流程用例",
                        steps=["步骤一"],
                        expected_result="结果符合预期",
                        covered_rules=[f"规则{point_id}"],
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", flaky)
    db = _session()
    ids = _seed_points(db)
    stats = generate_cases_for_points(db, ids)
    assert stats["failed"] >= 1
    assert stats["inserted"] == 3 - stats["failed"]
    assert db.query(TestCase).count() == stats["inserted"]


def test_uncovered_rules_marked_needs_review(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)

    def no_cover(*args, **kwargs):
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常流程用例",
                        steps=["提交测试申请步骤"],
                        expected_result="结果符合预期",
                        covered_rules=[],
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", no_cover)
    db = _session()
    ids = _seed_points(db)
    stats = generate_cases_for_points(db, ids)
    assert stats["uncovered_rules"], "未覆盖规则应被统计"
    assert stats["rules_covered"] == 0
    case = db.query(TestCase).first()
    assert case.status == "needs_review"
    assert case.review_reason == "coverage_insufficient"
    assert any("规则未覆盖" in item for item in (case.quality_issues or []))


def test_invalid_covered_rules_filtered(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)

    def lying(*args, **kwargs):
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常流程用例",
                        steps=["步骤一"],
                        expected_result="结果符合预期",
                        covered_rules=["不存在的规则"],
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", lying)
    db = _session()
    ids = _seed_points(db)
    stats = generate_cases_for_points(db, ids)
    assert stats["rules_covered"] == 0
    assert stats["uncovered_rules"]


def test_unconfirmed_rule_exempt_from_coverage(monkeypatch):
    monkeypatch.setattr(settings, "analyze_concurrency", 2)

    def no_cover(*args, **kwargs):
        return (
            FunctionalCaseResult(
                cases=[
                    FunctionalCase(
                        title="正常流程用例",
                        steps=["步骤一"],
                        expected_result="结果符合预期",
                        covered_rules=[],
                    )
                ]
            ),
            False,
        )

    monkeypatch.setattr("app.casegen.functional.call_structured", no_cover)
    db = _session()
    ids = _seed_points(db, needs_confirmation=True)
    stats = generate_cases_for_points(db, ids)
    assert stats["rules_total"] == 0
    assert stats["uncovered_rules"] == []
    case = db.query(TestCase).first()
    assert case.status != "needs_review" or case.review_reason != "coverage_insufficient"
