import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.ingest.service import ingest_document
from app.models import AiJob, BusinessRule, Clarification, Evidence, Requirement
from app.requirement.extractor import (
    ExtractedEvidence,
    ExtractedRequirement,
    ExtractedRule,
    RequirementExtractionResult,
)
from app.requirement.service import (
    _estimate_eta,
    analyze_document,
    delete_requirement,
    get_requirement,
    list_requirements,
    preview_document,
    update_requirement,
)

PRD = """# 员工管理

员工入职需要提交申请，并由主管审批。审批通过后才能创建员工账号。

# 部门管理

支持新增部门与调整部门负责人。
"""


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _canned():
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="员工管理",
                title="员工入职审批后创建账号",
                description="员工入职需审批，审批通过后创建账号。",
                priority="P1",
                confidence=0.9,
                reasoning_type="explicit",
                rules=[
                    ExtractedRule(
                        name="审批通过后才能创建账号",
                        description="未审批通过不得创建账号",
                        rule_type="state",
                        is_explicit=True,
                        needs_confirmation=False,
                        reasoning_type="explicit",
                        evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号", section="员工管理")],
                    )
                ],
                evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号", section="员工管理")],
            ),
            ExtractedRequirement(
                module_name="员工管理",
                title="账号创建时机",
                description="账号创建时机尚不明确。",
                priority="P2",
                confidence=0.3,
                reasoning_type="unknown",
                clarifications=["账号应在审批通过后立即自动创建，还是人工触发？"],
            ),
        ]
    )


def _patch(monkeypatch):
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda *a, **k: _canned())


def test_analyze_creates_requirements_rules_evidence(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)

    stats = analyze_document(db, document)
    assert stats["requirements_inserted"] == 2
    assert stats["evidence"] >= 1
    assert stats["rules"] >= 1
    assert stats["needs_review"] >= 1
    assert stats["clarifications"] >= 1

    requirements = db.query(Requirement).all()
    assert len(requirements) == 2
    explicit = [item for item in requirements if item.reasoning_type == "explicit"][0]
    assert explicit.review_status == "draft"
    assert db.query(Evidence).filter(Evidence.target_id == explicit.id).count() >= 1
    assert db.query(BusinessRule).filter(BusinessRule.requirement_id == explicit.id).count() == 1

    unknown = [item for item in requirements if item.reasoning_type == "unknown"][0]
    assert unknown.review_status == "needs_review"
    clarifications = db.query(Clarification).filter(Clarification.requirement_id == unknown.id).all()
    assert clarifications
    assert "reasoning_type" not in (clarifications[0].reason or "")
    assert clarifications[0].reason


def test_clarification_reason_text_is_user_facing():
    from app.requirement.service import clarification_reason_text

    assert "reasoning_type" not in clarification_reason_text("reasoning_type=unknown 或缺少需求证据")
    assert "原文未给出明确依据" in clarification_reason_text("reasoning_type=unknown 或缺少需求证据")
    assert clarification_reason_text("duplicate_of=12") == "与需求 #12 内容可能重复，可确认后合并"
    assert clarification_reason_text("") == "需要人工确认"


def test_invalid_evidence_downgrades(monkeypatch):
    def fake(*args, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="员工管理",
                    title="无证据需求",
                    reasoning_type="explicit",
                    confidence=0.9,
                    evidence=[ExtractedEvidence(quote="这句话不在原文中")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)
    requirement = db.query(Requirement).first()
    assert requirement.reasoning_type == "inferred"
    assert requirement.review_status == "needs_review"


# ---------------------------------------------------------------- docs/plans/17 阶段一：规则证据链

def test_rule_evidence_persisted_as_business_rule(monkeypatch):
    """规则携带合法引文 → 写入 target_type='business_rule' 证据，规则保持 explicit。"""
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)

    rule = db.query(BusinessRule).first()
    assert rule is not None
    assert rule.is_explicit is True
    assert rule.needs_confirmation is False
    assert rule.reasoning_type == "explicit"
    rows = (
        db.query(Evidence)
        .filter(Evidence.target_type == "business_rule", Evidence.target_id == rule.id)
        .all()
    )
    assert len(rows) == 1
    assert rows[0].quote == "审批通过后才能创建员工账号"
    assert rows[0].document_id == document.id


def test_rule_invalid_quote_downgraded_and_not_persisted(monkeypatch):
    """规则引文不在原文 → 证据丢弃、is_explicit=False、needs_confirmation=True、reasoning 降级。"""
    def fake(*args, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="员工管理",
                    title="审批创建账号",
                    reasoning_type="explicit",
                    confidence=0.9,
                    rules=[
                        ExtractedRule(
                            name="审批通过后才能创建账号",
                            description="未审批通过不得创建账号",
                            rule_type="state",
                            is_explicit=True,
                            needs_confirmation=False,
                            reasoning_type="explicit",
                            evidence=[ExtractedEvidence(quote="这句不在原文里")],
                        )
                    ],
                    evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)

    rule = db.query(BusinessRule).first()
    assert rule.is_explicit is False
    assert rule.needs_confirmation is True
    assert rule.reasoning_type == "inferred"
    assert (
        db.query(Evidence).filter(Evidence.target_type == "business_rule", Evidence.target_id == rule.id).count()
        == 0
    )


def test_legacy_rule_without_evidence_field_conservative(monkeypatch):
    """旧模型输出规则不带 evidence 字段 → 保守降级为待确认，不得假装有证据。"""
    def fake(*args, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="员工管理",
                    title="审批创建账号",
                    reasoning_type="explicit",
                    confidence=0.9,
                    rules=[
                        ExtractedRule(
                            name="审批通过后才能创建账号",
                            description="未审批通过不得创建账号",
                            rule_type="state",
                            is_explicit=True,
                            needs_confirmation=False,
                            reasoning_type="explicit",
                        )
                    ],
                    evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)

    rule = db.query(BusinessRule).first()
    assert rule.is_explicit is False
    assert rule.needs_confirmation is True
    assert rule.reasoning_type == "inferred"


def test_protected_requirement_not_overwritten(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)

    protected = db.query(Requirement).first()
    protected.title = "人工确认标题"
    protected.review_status = "approved"
    protected.locked = True
    db.commit()

    stats = analyze_document(db, document)
    assert stats["skipped_protected"] >= 1
    db.expire_all()
    still = db.get(Requirement, protected.id)
    assert still.title == "人工确认标题"


def test_dry_run_and_delete(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)

    preview = analyze_document(db, document, dry_run=True)
    assert preview["requirements_inserted"] == 2
    assert db.query(Requirement).count() == 0

    analyze_document(db, document)
    requirement = db.query(Requirement).first()

    dry_delete = delete_requirement(db, requirement.id, confirm=False)
    assert dry_delete["requires_confirm"] is True

    result = delete_requirement(db, requirement.id, confirm=True)
    assert result["deleted"] is True
    db.expire_all()
    assert db.get(Requirement, requirement.id).deleted_at is not None


def test_progress_callback_reports_chunks(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    calls = []
    stats = analyze_document(
        db, document, progress_cb=lambda stage, done, total, current: calls.append((stage, done, total))
    )
    assert stats["chunks"] >= 1
    assert any(stage == "extracting" for stage, _, _ in calls)
    assert calls[-1][0] == "persisting"
    job = db.query(AiJob).order_by(AiJob.id.desc()).first()
    assert job.status == "succeeded"
    assert job.progress == 100


def test_all_chunks_failed_marks_job_failed(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("auth failed")

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", boom)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    stats = analyze_document(db, document)
    assert stats["requirements_inserted"] == 0
    assert stats["errors"]
    job = db.query(AiJob).order_by(AiJob.id.desc()).first()
    assert job.status == "failed"
    assert "auth failed" in job.error


def test_preview_document_marks_large(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    preview = preview_document(db, document)
    assert preview["supported"] is True
    assert preview["chunks"] >= 1
    assert preview["large"] is False


def test_update_requirement_marks_manual(monkeypatch):
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)
    requirement = db.query(Requirement).first()

    updated = update_requirement(db, requirement.id, {"title": "人工修订标题", "review_status": "approved"}, reviewer="tester")
    assert updated.title == "人工修订标题"
    assert updated.manual_edited is True
    assert updated.locked is True


def test_partial_failure_marks_partial_succeeded(monkeypatch):
    calls = {"count": 0}

    def fake(chunk, **kwargs):
        calls["count"] += 1
        if chunk.index == 1:
            raise RuntimeError("模拟分块失败")
        return _canned()

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    stats = analyze_document(db, document)
    assert stats["chunks_failed"] == 1
    assert stats["chunks_succeeded"] == stats["chunks"] - 1
    assert len(stats["failed_chunks"]) == 1
    assert stats["failed_chunks"][0]["index"] == 1

    job = db.query(AiJob).order_by(AiJob.id.desc()).first()
    assert job.status == "partial_succeeded"
    assert job.result["failed_chunks"][0]["index"] == 1
    assert job.result["errors_count"] == 1


def test_retry_failed_chunks_only(monkeypatch):
    call_log = []

    def fake(chunk, **kwargs):
        call_log.append(chunk.index)
        if chunk.index == 1:
            raise RuntimeError("模拟分块失败")
        return _canned()

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    first = analyze_document(db, document)
    failed_indexes = [item["index"] for item in first["failed_chunks"]]
    assert failed_indexes == [1]

    inserted_before = db.query(Requirement).count()

    def fake_success(chunk, **kwargs):
        call_log.append(chunk.index)
        return _canned()

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake_success)
    retry = analyze_document(db, document, retry_chunk_indexes=failed_indexes)
    assert set(call_log[-1:]) == {1}
    assert retry["chunks"] == 1
    assert retry["chunks_failed"] == 0
    assert db.query(Requirement).count() == inserted_before


def test_estimate_eta_basics():
    assert _estimate_eta(0, 0, 5, "extracting") is None
    assert _estimate_eta(1000, 0, 5, "extracting") is None
    assert _estimate_eta(1000, 1, 0, "extracting") is None
    assert _estimate_eta(0, 5, 5, "extracting") == 0


def test_estimate_eta_linear_extrapolation():
    assert _estimate_eta(4000, 2, 6, "extracting") == 8000
    assert _estimate_eta(3000, 3, 6, "extracting") == 3000


def test_estimate_eta_small_sample_returns_none():
    assert _estimate_eta(2000, 1, 8, "extracting") is None
    assert _estimate_eta(2000, 1, 3, "extracting") == 4000
    assert _estimate_eta(5000, 2, 4, "extracting") == 5000


def test_estimate_eta_non_extracting_stage_is_zero():
    assert _estimate_eta(5000, 2, 8, "persisting") == 0
    assert _estimate_eta(5000, 2, 8, "done") == 0


def test_estimate_eta_generating_stage_is_linear():
    assert _estimate_eta(4000, 2, 6, "generating") == 8000
    assert _estimate_eta(2000, 1, 8, "generating") is None


# ---------------------------------------------------------------- docs/plans/17 体验优化 C：详情携带规则级证据

def test_get_requirement_includes_rule_evidence(monkeypatch):
    """需求详情必须携带规则级证据映射（前端业务规则表证据列的数据来源）。"""
    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)
    requirement = db.query(Requirement).filter(Requirement.title == "员工入职审批后创建账号").first()
    assert requirement is not None

    data = get_requirement(db, requirement.id)
    assert data["rule_evidence"], "详情必须携带规则级证据映射"
    rule = data["rules"][0]
    rows = data["rule_evidence"].get(rule.id) or []
    assert rows, "该规则应有 business_rule 证据"
    assert rows[0].quote == "审批通过后才能创建员工账号"


def test_requirement_detail_api_rules_include_evidence(monkeypatch):
    """详情端点 rules[].evidence 下发规则引文（C 证据列端到端）。"""
    from fastapi.testclient import TestClient

    from app.core.db import get_db
    from app.main import app

    _patch(monkeypatch)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)
    analyze_document(db, document)
    requirement = db.query(Requirement).first()

    def override():
        yield db

    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        response = client.get(f"/api/requirements/{requirement.id}")
        assert response.status_code == 200
        rules = response.json()["rules"]
        assert rules
        assert rules[0]["evidence"], "规则 brief 必须携带证据列表"
        assert rules[0]["evidence"][0]["quote"] == "审批通过后才能创建员工账号"
    finally:
        app.dependency_overrides.pop(get_db, None)
