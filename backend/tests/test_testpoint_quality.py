from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import BusinessRule, Evidence, Requirement, TestPoint
from app.testpoint import requirement_rules


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _requirement(db, title, description, rules=None):
    requirement = Requirement(
        document_id=1,
        module_name="模块",
        title=title,
        description=description,
        priority="P1",
        reasoning_type="explicit",
        fingerprint=f"fp-{title}",
    )
    db.add(requirement)
    db.flush()
    for rule in rules or []:
        db.add(
            BusinessRule(
                requirement_id=requirement.id,
                name=rule["name"],
                description=rule.get("description", ""),
                rule_type=rule.get("rule_type", "business"),
                is_explicit=rule.get("is_explicit", True),
                fingerprint=f"rule-{rule['name']}",
            )
        )
    db.commit()
    return requirement


def test_sample_a_explicit_approval_flow(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "员工入职申请",
        "员工提交入职申请。主管审批通过后创建员工账号。主管驳回后流程结束，不创建账号。",
        rules=[
            {"name": "审批通过后创建员工账号", "description": "审批通过后创建账号", "rule_type": "state"},
            {"name": "审批驳回不创建账号", "description": "驳回后流程结束", "rule_type": "state"},
        ],
    )
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    titles = {item.title for item in points}
    assert "员工入职申请" in titles
    assert "审批通过后创建员工账号" in titles
    assert "审批驳回不创建账号" in titles
    for item in points:
        if item.title in ("审批通过后创建员工账号", "审批驳回不创建账号"):
            assert item.rule_refs, f"测试点 {item.title} 缺少规则关联"
            assert item.reasoning_type == "explicit"
    assert stats["rules_covered"] == 2
    assert stats["rules_uncovered"] == 0


def test_sample_b_approval_without_permission_rule(monkeypatch):
    db = _session()
    requirement = _requirement(db, "审批功能", "系统提供审批功能。")
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    assert all(item.category != "permission" for item in points), "无权限规则不得生成越权测试点"
    assert any("审批" in item for item in stats["clarifications"])


def test_sample_c_no_required_fields_no_negative_point(monkeypatch):
    db = _session()
    requirement = _requirement(db, "自动创建账号", "审批通过后，系统自动创建员工账号。")
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    assert all("缺少必填" not in item.title for item in points)


def test_required_field_rule_generates_point(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "员工入职申请",
        "员工提交入职申请。",
        rules=[{"name": "姓名与工号必填", "description": "姓名、工号为必填字段", "rule_type": "data"}],
    )
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    negative = [item for item in points if "缺少必填" in item.title]
    assert len(negative) == 1
    assert negative[0].rule_refs[0]["name"] == "姓名与工号必填"


def test_rule_evidence_backfilled(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "请假审批",
        "员工请假申请需要主管审批。",
        rules=[{"name": "请假超过三天需二次审批", "description": "超过三天需要 HR 二次审批", "rule_type": "state"}],
    )
    rule = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).first()
    db.add(
        Evidence(
            document_id=1,
            target_type="business_rule",
            target_id=rule.id,
            quote="请假超过三天需二次审批",
            section="请假管理",
        )
    )
    db.commit()
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    # 正向主流程点现在也会关联需求规则；这里按规则点标题定位，验证规则证据回填
    state_point = next(item for item in points if item.title.startswith("请假超过三天"))
    assert state_point.evidence
    assert state_point.evidence[0]["quote"] == "请假超过三天需二次审批"


def test_llm_unavailable_status_transparent(monkeypatch):
    db = _session()
    requirement = _requirement(db, "员工入职申请", "员工提交入职申请。")
    monkeypatch.setattr(
        requirement_rules,
        "call_structured",
        lambda *a, **k: (_ for _ in ()).throw(requirement_rules.LLMUnavailableError("no key")),
    )
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["llm"]["called"] is True
    assert stats["llm"]["status"] == "unavailable"
    assert "no key" in stats["llm"]["error"]


def test_llm_generation_error_status_transparent(monkeypatch):
    db = _session()
    requirement = _requirement(db, "员工入职申请", "员工提交入职申请。")
    monkeypatch.setattr(
        requirement_rules,
        "call_structured",
        lambda *a, **k: (_ for _ in ()).throw(requirement_rules.LLMGenerationError("bad json")),
    )
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["llm"]["status"] == "error"


def test_semantic_dedup_merges_sources(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "员工入职申请",
        "员工提交入职申请。",
        rules=[{"name": "审批通过后创建员工账号", "description": "审批通过后创建账号", "rule_type": "state"}],
    )
    monkeypatch.setattr(
        requirement_rules,
        "_llm_points",
        lambda *a, **k: (
            [
                {
                    "api_spec_id": None,
                    "project_id": requirement.project_id,
                    "requirement_id": requirement.id,
                    "module_name": "",
                    "title": "员工入职申请",
                    "description": "d",
                    "source": "llm",
                    "sources": ["llm"],
                    "priority": "P1",
                    "category": "positive",
                    "review_status": "draft",
                    "review_reason": None,
                    "prompt_version": "",
                    "extra": {},
                    "evidence": [],
                    "rule_refs": [],
                    "reasoning_type": "inferred",
                    "expected_behavior": "e",
                    "fingerprint": "fp-llm-1",
                }
            ],
            {"status": "ok", "error": ""},
        ),
    )
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    normal = [item for item in points if item.title == "员工入职申请"]
    assert len(normal) == 1, "语义相同的模板点与 LLM 点应合并"
    assert set(normal[0].sources) == {"requirement", "llm"}


def test_approve_and_reject_not_merged(monkeypatch):
    db = _session()
    requirement = _requirement(db, "员工入职申请", "员工提交入职申请。")
    monkeypatch.setattr(
        requirement_rules,
        "_llm_points",
        lambda *a, **k: (
            [
                {
                    "api_spec_id": None,
                    "project_id": requirement.project_id,
                    "requirement_id": requirement.id,
                    "module_name": "",
                    "title": "审批通过创建账号",
                    "description": "d",
                    "source": "llm",
                    "sources": ["llm"],
                    "priority": "P1",
                    "category": "state",
                    "review_status": "draft",
                    "review_reason": None,
                    "prompt_version": "",
                    "extra": {},
                    "evidence": [],
                    "rule_refs": [],
                    "reasoning_type": "inferred",
                    "expected_behavior": "e",
                    "fingerprint": "fp-a",
                },
                {
                    "api_spec_id": None,
                    "project_id": requirement.project_id,
                    "requirement_id": requirement.id,
                    "module_name": "",
                    "title": "审批驳回不创建账号",
                    "description": "d",
                    "source": "llm",
                    "sources": ["llm"],
                    "priority": "P1",
                    "category": "state",
                    "review_status": "draft",
                    "review_reason": None,
                    "prompt_version": "",
                    "extra": {},
                    "evidence": [],
                    "rule_refs": [],
                    "reasoning_type": "inferred",
                    "expected_behavior": "e",
                    "fingerprint": "fp-b",
                },
            ],
            {"status": "ok", "error": ""},
        ),
    )
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    titles = [item.title for item in db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()]
    assert "审批通过创建账号" in titles
    assert "审批驳回不创建账号" in titles


def test_rules_coverage_stats(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "请假审批",
        "员工请假申请需要主管审批。",
        rules=[
            {"name": "请假超过三天需二次审批", "description": "超过三天需要 HR 二次审批", "rule_type": "state"},
            {"name": "请假必须提前一天", "description": "提前一天提交", "rule_type": "business"},
        ],
    )
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["rules_total"] == 2
    assert stats["rules_covered"] >= 1
    assert stats["rules_covered"] + stats["rules_uncovered"] == 2


def test_no_basis_no_positive_point(monkeypatch):
    db = _session()
    requirement = _requirement(db, "员工请假申请", "员工请假申请功能。")
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    assert all(point.title != "员工请假申请" for point in points)
    assert any("正向主流程" in item for item in stats["clarifications"])


def test_data_rule_without_required_not_negative(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "身份证校验",
        "用户填写身份证。",
        rules=[{"name": "身份证格式18位", "description": "身份证需符合 18 位格式规则", "rule_type": "data"}],
    )
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all()
    assert all("缺少必填" not in point.title for point in points), "data 格式规则不得等同于必填规则"


def test_unconfirmed_rule_marks_point_needs_review(monkeypatch):
    db = _session()
    requirement = _requirement(
        db,
        "审批功能",
        "系统提供审批功能。",
        rules=[{"name": "审批通过创建账号", "description": "需要确认审批规则", "rule_type": "state", "is_explicit": False}],
    )
    rule = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).first()
    rule.needs_confirmation = True
    db.commit()
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    rule_points = [point for point in db.query(TestPoint).filter(TestPoint.requirement_id == requirement.id).all() if point.rule_refs]
    assert rule_points
    assert all(point.review_status == "needs_review" for point in rule_points)
    assert all(point.reasoning_type == "inferred" for point in rule_points)
