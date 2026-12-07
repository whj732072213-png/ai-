from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import BusinessRule, Clarification, Requirement, RequirementEmbedding, TestCase, TestPoint
from app.requirement import service as requirement_service
from app.testpoint import requirement_rules


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed_chain(db, revision=1):
    requirement = Requirement(
        document_id=1, document_version_id=1, project_id=1, title="员工请假审批",
        description="员工请假需提前一天提交，超过三天需 HR 二次审批。", fingerprint="req-iter",
    )
    db.add(requirement)
    db.flush()
    rule = BusinessRule(
        requirement_id=requirement.id, name="超过三天HR二次审批",
        description="超过三天需要 HR 二次审批", rule_type="state",
        is_explicit=True, needs_confirmation=False, fingerprint="rule-iter",
        analysis_revision=revision, stale=False,
    )
    db.add(rule)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id, project_id=1, title="审批点", source="requirement",
        rule_refs=[{"rule_id": rule.id, "name": rule.name, "explicit": True}], fingerprint="tp-iter",
    )
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id, requirement_id=requirement.id, project_id=1,
        name="审批用例", case_type="functional", fingerprint="tc-iter",
    )
    db.add(case)
    db.commit()
    return requirement, rule, point, case


def test_expire_stale_rules_marks_rule_and_downstream():
    db = _session()
    requirement, rule, point, case = _seed_chain(db, revision=1)
    requirement_service._expire_stale_rules(db, requirement.id, revision=2)
    db.commit()

    db.refresh(rule)
    assert rule.stale is True
    db.refresh(point)
    assert point.stale is True
    db.refresh(case)
    assert case.stale is True


def test_regenerate_ignores_stale_rules(monkeypatch):
    db = _session()
    requirement, rule, point, case = _seed_chain(db, revision=1)
    rule.stale = True
    db.commit()
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **k: ([], {"status": "unavailable", "error": "x"}))
    stats = requirement_rules.regenerate_for_requirement(db, requirement.id, use_llm=True)
    assert stats["rules_total"] == 0
    assert stats["inserted"] == 0


def test_merge_requirement_stales_source_and_downstream():
    db = _session()
    requirement, rule, point, case = _seed_chain(db)
    target = Requirement(document_id=1, project_id=1, title="保留需求", description="x", fingerprint="req-target")
    db.add(target)
    db.commit()

    result = requirement_service.merge_requirement(db, requirement.id, target.id)
    assert result["merged"] is True
    db.refresh(requirement)
    assert requirement.stale is True
    assert requirement.meta.get("superseded_by") == target.id
    db.refresh(rule)
    assert rule.stale is True
    db.refresh(point)
    assert point.stale is True
    db.refresh(case)
    assert case.stale is True


def test_merge_rejects_protected_source_and_conflicts_protected_downstream():
    """D3/B3：受保护源需求拒绝合并；受保护下游点写冲突不失效（v3.2 B3）。"""
    db = _session()
    requirement, rule, point, case = _seed_chain(db)
    target = Requirement(document_id=1, project_id=1, title="保留需求", description="x", fingerprint="req-target")
    db.add(target)
    db.commit()

    # 受保护源需求 → 拒绝
    requirement.review_status = "approved"
    requirement.locked = True
    db.commit()
    result = requirement_service.merge_requirement(db, requirement.id, target.id)
    assert result["merged"] is False
    assert "受保护" in result["error"]

    # 源需求恢复 draft，下游点受保护 → 点写冲突不失效
    requirement.review_status = "draft"
    requirement.locked = False
    point.review_status = "approved"
    point.locked = True
    db.commit()
    result = requirement_service.merge_requirement(db, requirement.id, target.id)
    assert result["merged"] is True
    db.refresh(point)
    assert not point.stale, "受保护下游点不失效"
    conflicts = (point.extra or {}).get("conflicts", [])
    assert conflicts and conflicts[0]["source_type"] == "requirement_merged"
    assert result["conflict_points"] == 1


def test_detect_duplicates_with_embedding(monkeypatch):
    db = _session()
    requirement_a = Requirement(document_id=1, project_id=1, title="请假提前一天提交", description="员工请假需提前一天提交。", fingerprint="req-a")
    requirement_b = Requirement(document_id=1, project_id=1, title="请假需提前一天提交", description="员工请假需提前一天提交。", fingerprint="req-b")
    db.add_all([requirement_a, requirement_b])
    db.commit()

    monkeypatch.setattr(
        requirement_service.llm_client,
        "_resolve_config",
        lambda: {"api_key": "k", "base_url": "http://x", "model": "m", "temperature": 0, "embedding_model": "test-emb"},
    )
    monkeypatch.setattr(
        requirement_service.llm_client,
        "embed_texts",
        lambda texts, model=None: [[0.9, 0.1, 0.2] if "提前一天" in t else [0.9, 0.1, 0.25] for t in texts],
    )

    requirement_service._detect_duplicates(db, {requirement_a.id, requirement_b.id})

    rows = db.query(Clarification).filter(Clarification.kind == "duplicate").all()
    assert len(rows) >= 1
    assert any("重复" in row.question for row in rows)
    assert db.query(RequirementEmbedding).count() == 2


def test_detect_duplicates_embedding_scoped_to_project_and_alive(monkeypatch):
    """embedding 去重只比较同项目且未删除的需求：跨项目/已删除需求不得产生疑似重复澄清。"""
    from datetime import datetime

    db = _session()
    requirement_a = Requirement(document_id=1, project_id=1, title="请假提前一天提交", description="员工请假需提前一天提交。", fingerprint="req-a3")
    requirement_b = Requirement(document_id=1, project_id=2, title="请假需提前一天提交", description="员工请假需提前一天提交。", fingerprint="req-b3")
    requirement_c = Requirement(
        document_id=1, project_id=1, title="请假需提前一天提交", description="员工请假需提前一天提交。", fingerprint="req-c3", deleted_at=datetime.utcnow()
    )
    db.add_all([requirement_a, requirement_b, requirement_c])
    db.commit()

    monkeypatch.setattr(
        requirement_service.llm_client,
        "_resolve_config",
        lambda: {"api_key": "k", "base_url": "http://x", "model": "m", "temperature": 0, "embedding_model": "test-emb"},
    )
    monkeypatch.setattr(
        requirement_service.llm_client,
        "embed_texts",
        lambda texts, model=None: [[0.9, 0.1, 0.2]] * len(texts),
    )

    requirement_service._detect_duplicates(db, {requirement_a.id, requirement_b.id})

    rows = db.query(Clarification).filter(Clarification.kind == "duplicate", Clarification.requirement_id == requirement_a.id).all()
    assert rows == []


def test_detect_duplicates_fallback_literal(monkeypatch):
    db = _session()
    requirement_a = Requirement(document_id=1, project_id=1, title="员工请假申请", description="员工提交请假申请。", fingerprint="req-a2")
    requirement_b = Requirement(document_id=1, project_id=1, title="员工请假申请", description="员工提交请假申请。", fingerprint="req-b2")
    db.add_all([requirement_a, requirement_b])
    db.commit()

    def no_emb():
        raise requirement_service.llm_client.LLMUnavailableError("no embedding")

    monkeypatch.setattr(requirement_service.llm_client, "_resolve_config", lambda: {"api_key": "", "base_url": "", "model": "", "temperature": 0, "embedding_model": ""})

    requirement_service._detect_duplicates(db, {requirement_a.id, requirement_b.id})

    rows = db.query(Clarification).filter(Clarification.kind == "duplicate").all()
    assert len(rows) >= 1


def test_review_requirement_writes_findings(monkeypatch):
    from app.schemas import RequirementReviewFinding, RequirementReviewResult

    db = _session()
    requirement = Requirement(document_id=1, project_id=1, title="员工请假", description="员工请假。", fingerprint="req-rv")
    db.add(requirement)
    db.commit()

    fake_result = RequirementReviewResult(
        findings=[
            RequirementReviewFinding(kind="incomplete", question="需求缺少可验证内容", reason="描述过短", severity="high"),
            RequirementReviewFinding(kind="ambiguity", question="审批角色不明确", reason="未说明由谁审批", severity="medium"),
        ]
    )
    monkeypatch.setattr("app.core.llm_client.call_structured", lambda *a, **k: (fake_result, False))
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"api_key": "k", "base_url": "x", "model": "m", "temperature": 0})

    result = requirement_service.review_requirement(db, requirement.id)
    assert result["ok"] is True
    assert result["inserted"] == 2
    rows = db.query(Clarification).filter(Clarification.requirement_id == requirement.id).all()
    kinds = {row.kind for row in rows}
    assert kinds == {"incomplete", "ambiguity"}


def test_review_requirement_local_fallback(monkeypatch):
    db = _session()
    requirement = Requirement(document_id=1, project_id=1, title="员工请假", description="", fingerprint="req-rv2")
    db.add(requirement)
    db.commit()
    monkeypatch.setattr(
        "app.core.llm_client.call_structured",
        lambda *a, **k: (_ for _ in ()).throw(requirement_service.llm_client.LLMUnavailableError("no key")),
    )
    result = requirement_service.review_requirement(db, requirement.id)
    assert result["ok"] is True
    assert result["llm"]["status"] == "unavailable"
    rows = db.query(Clarification).filter(Clarification.requirement_id == requirement.id).all()
    assert any(row.kind == "incomplete" for row in rows)


def test_merge_writes_review_record_and_counts():
    from app.models import ReviewRecord

    db = _session()
    requirement, rule, point, case = _seed_chain(db)
    target = Requirement(document_id=1, project_id=1, title="保留需求", description="x", fingerprint="req-target-2")
    db.add(target)
    db.commit()

    result = requirement_service.merge_requirement(db, requirement.id, target.id)
    assert result["merged"] is True
    assert result["staled_cases"] >= 1
    assert result["staled_rules"] >= 1

    records = (
        db.query(ReviewRecord)
        .filter(ReviewRecord.target_id == requirement.id, ReviewRecord.action == "merge")
        .all()
    )
    assert len(records) == 1
