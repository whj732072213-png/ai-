import pathlib

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.ingest.service import ingest_document
from app.models import BusinessRule, Requirement
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, ExtractedRule, RequirementExtractionResult
from app.requirement.service import analyze_document

SAMPLE = pathlib.Path(__file__).resolve().parents[1] / "samples" / "sample_prd.md"

KEY_FACTS = [
    "员工提交入职申请",
    "提交后由主管审批",
    "审批通过后才能创建员工账号",
    "审批驳回则流程结束，不创建账号",
    "每人只能提交一次有效申请",
    "提前一天提交申请",
    "请假超过三天的，需要 HR 二次审批",
    "未经二次审批通过的请假申请不生效",
    "最小请假单位为半天",
]


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _baseline_result():
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name="员工入职管理",
                title="员工提交入职申请",
                description="员工提交入职申请，填写姓名、工号、入职日期，提交后由主管审批；审批通过后创建账号；驳回不创建；每人只能提交一次。",
                priority="P1",
                confidence=0.95,
                reasoning_type="explicit",
                rules=[
                    ExtractedRule(
                        name="审批通过后才能创建员工账号",
                        description="审批通过后创建员工账号，驳回则不创建",
                        rule_type="state",
                        is_explicit=True,
                        reasoning_type="explicit",
                    ),
                    ExtractedRule(
                        name="每人只能提交一次有效申请",
                        description="重复提交会被拒绝",
                        rule_type="business",
                        is_explicit=True,
                        reasoning_type="explicit",
                    ),
                ],
                evidence=[
                    ExtractedEvidence(quote="员工提交入职申请", section="需求说明"),
                    ExtractedEvidence(quote="审批通过后才能创建员工账号", section="需求说明"),
                    ExtractedEvidence(quote="审批驳回则流程结束，不创建账号", section="需求说明"),
                    ExtractedEvidence(quote="每人只能提交一次有效申请", section="需求说明"),
                ],
            ),
            ExtractedRequirement(
                module_name="请假管理",
                title="员工请假审批",
                description="请假需提前一天提交；超过三天需 HR 二次审批；未经二次审批不生效；自然日计算，最小单位半天。",
                priority="P1",
                confidence=0.95,
                reasoning_type="explicit",
                rules=[
                    ExtractedRule(
                        name="请假超过三天需二次审批",
                        description="超过三天需要 HR 二次审批，未经二次审批不生效",
                        rule_type="state",
                        is_explicit=True,
                        reasoning_type="explicit",
                    )
                ],
                evidence=[
                    ExtractedEvidence(quote="提前一天提交申请", section="需求说明"),
                    ExtractedEvidence(quote="请假超过三天的，需要 HR 二次审批", section="需求说明"),
                    ExtractedEvidence(quote="未经二次审批通过的请假申请不生效", section="需求说明"),
                    ExtractedEvidence(quote="最小请假单位为半天", section="需求说明"),
                ],
            ),
        ]
    )


def test_sample_prd_key_facts_all_covered(monkeypatch):
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda *a, **k: _baseline_result())
    db = _session()
    raw = SAMPLE.read_text(encoding="utf-8")
    document, _ = ingest_document(db, "sample_prd.md", raw)
    stats = analyze_document(db, document)

    assert stats["requirements_inserted"] >= 2
    assert stats["chunks_failed"] == 0
    # R3（复核报告拍板）：explicit→inferred 降级现在保留旧内容并写 quality_warnings（此前静默 return）；
    # 本测试的常量 fake 让同一需求在多个块重复出现，后续块证据不匹配即触发该告警——属预期新语义。
    assert all(
        warning.get("kind") == "explicit_degraded" for warning in stats["quality_warnings"]
    ), "除降级可见性告警外不得出现其他质量告警"

    requirements = db.query(Requirement).all()
    assert {item.module_name for item in requirements} == {"员工入职管理", "请假管理"}
    assert len(requirements) >= 2, "不允许把整份文档合并成一条笼统需求"

    corpus = " ".join(
        [item.description or "" for item in requirements]
        + [rule.description or "" for rule in db.query(BusinessRule).all()]
        + [quote.quote for quote in []]
    )
    evidence_quotes = {
        evidence.quote
        for evidence in db.query(__import__("app.models", fromlist=["Evidence"]).Evidence).all()
    }
    for fact in KEY_FACTS:
        assert any(fact in (item.description or "") for item in requirements) or any(
            fact in (rule.description or "") for rule in db.query(BusinessRule).all()
        ) or any(fact == quote for quote in evidence_quotes), f"关键事实未被识别: {fact}"


def test_quality_warning_too_coarse(monkeypatch):
    def fake(chunk, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="模块",
                    title="笼统需求",
                    description="仅一句话。",
                    reasoning_type="explicit",
                    evidence=[ExtractedEvidence(quote=chunk.text[:20], section="")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    long_text = "# 长文档\n\n" + "员工入职申请流程。" * 100
    assert len(long_text) > 800
    document, _ = ingest_document(db, "long.md", long_text)
    stats = analyze_document(db, document)
    assert any(item["kind"] == "too_coarse" for item in stats["quality_warnings"])


def test_quality_warning_too_fine(monkeypatch):
    def fake(chunk, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="模块",
                    title=f"细分需求{i}",
                    description=f"细分描述{i}",
                    reasoning_type="explicit",
                    evidence=[ExtractedEvidence(quote="短文本", section="")],
                )
                for i in range(9)
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "short.md", "# 短文档\n\n短文本。")
    stats = analyze_document(db, document)
    assert any(item["kind"] == "too_fine" for item in stats["quality_warnings"])
