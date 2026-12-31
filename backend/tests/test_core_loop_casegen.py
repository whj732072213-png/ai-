"""功能用例再生成：质量状态、版本证据和人工资产保护保持一致。"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.casegen import functional
from app.core.db import Base, get_db
from app.models import BusinessRule, Requirement, TestCase, TestCaseVersion, TestPoint


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed(db):
    requirement = Requirement(document_id=1, title="员工入职审批", fingerprint="core-loop-req")
    db.add(requirement)
    db.flush()
    rule = BusinessRule(
        requirement_id=requirement.id,
        name="审批通过后创建账号",
        description="主管审批通过后创建员工账号",
        fingerprint="core-loop-rule",
    )
    db.add(rule)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id,
        title="正常入职并创建账号",
        source="requirement",
        reasoning_type="explicit",
        review_status="draft",
        rule_refs=[{"rule_id": rule.id, "name": rule.name}],
        fingerprint="core-loop-point",
    )
    db.add(point)
    db.commit()
    return point, rule


def _output(rule, **overrides):
    values = {
        "title": "正常入职并创建账号",
        "steps": ["提交入职申请", "主管审批通过"],
        "expected_result": "审批通过后账号创建成功",
        "covered_rules": [rule.name],
    }
    values.update(overrides)
    return functional.FunctionalCaseResult(cases=[functional.FunctionalCase(**values)]), False


@pytest.mark.parametrize(
    ("changes", "review_reason", "issue"),
    [
        ({"expected_result": "成功"}, "quality_issues", "预期结果不可验证"),
        ({"steps": []}, "incomplete", "测试步骤为空"),
        ({"covered_rules": []}, "coverage_insufficient", "规则未覆盖"),
    ],
)
def test_regeneration_quality_regression_requires_review_and_version_evidence(
    db, monkeypatch, changes, review_reason, issue
):
    point, rule = _seed(db)
    monkeypatch.setattr(functional, "call_structured", lambda *a, **kw: _output(rule))
    assert functional.generate_cases_for_points(db, [point.id])["inserted"] == 1
    case = db.query(TestCase).one()
    assert case.status == "draft"
    assert case.quality_issues == []

    monkeypatch.setattr(functional, "call_structured", lambda *a, **kw: _output(rule, **changes))
    stats = functional.generate_cases_for_points(db, [point.id])
    db.expire_all()
    case = db.query(TestCase).one()
    assert stats["updated"] == 1
    assert case.status == "needs_review"
    assert case.review_reason == review_reason
    assert any(issue in item for item in case.quality_issues)
    assert case.version == 2
    versions = db.query(TestCaseVersion).order_by(TestCaseVersion.version).all()
    assert [version.version for version in versions] == [1, 2]
    assert versions[0].snapshot["status"] == "draft"
    assert versions[1].snapshot["status"] == "needs_review"
    assert versions[1].snapshot["review_reason"] == review_reason
    assert versions[1].snapshot["quality_issues"] == case.quality_issues


@pytest.mark.parametrize(
    ("status", "locked", "manual_edited", "stat"),
    [
        ("approved", False, False, "skipped_protected"),
        ("rejected", False, False, "skipped_protected"),
        ("draft", True, False, "skipped_protected"),
        ("draft", False, True, "skipped_protected"),
        ("needs_review", False, False, "deferred"),
    ],
)
def test_regeneration_preserves_protected_and_deferred_assets(
    db, monkeypatch, status, locked, manual_edited, stat
):
    point, rule = _seed(db)
    monkeypatch.setattr(functional, "call_structured", lambda *a, **kw: _output(rule))
    functional.generate_cases_for_points(db, [point.id])
    case = db.query(TestCase).one()
    case.status = status
    case.locked = locked
    case.manual_edited = manual_edited
    case.review_reason = "人工复核记录"
    db.commit()

    monkeypatch.setattr(
        functional, "call_structured", lambda *a, **kw: _output(rule, expected_result="成功")
    )
    stats = functional.generate_cases_for_points(db, [point.id])
    db.expire_all()
    case = db.query(TestCase).one()
    assert stats[stat] == 1
    assert stats["updated"] == 0
    assert case.expected_result == "审批通过后账号创建成功"
    assert case.status == status
    assert case.review_reason == "人工复核记录"
    assert case.quality_issues == []
    assert case.version == 1
    assert db.query(TestCaseVersion).count() == 1


def test_generated_functional_version_restores_original_module(db, monkeypatch):
    """真实生成的首版快照也必须支持编辑后的模块回滚，不能只测手工快照。"""
    from app.api.routes import router

    point, rule = _seed(db)
    point.module_name = "原始模块 A"
    db.commit()
    monkeypatch.setattr(functional, "call_structured", lambda *a, **kw: _output(rule))
    assert functional.generate_cases_for_points(db, [point.id])["inserted"] == 1
    case = db.query(TestCase).one()
    assert case.module_name == "原始模块 A"
    case_id = case.id
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False, autoflush=False)

    def override():
        with factory() as session:
            yield session

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = override
    client = TestClient(app)
    base = f"/api/testcases/{case_id}"
    edited = client.patch(base, json={"module_name": "修改模块 B"})
    assert edited.status_code == 200
    assert client.get(base).json()["module_name"] == "修改模块 B"
    rolled_back = client.post(base + "/rollback", json={"version": 1})
    assert rolled_back.status_code == 200
    restored = client.get(base).json()
    assert restored["module_name"] == "原始模块 A"
    assert restored["version"] == 3
    versions = client.get(base + "/versions").json()
    assert versions[0]["snapshot"]["module_name"] == "原始模块 A"
    assert versions[-1]["snapshot"]["module_name"] == "原始模块 A"
