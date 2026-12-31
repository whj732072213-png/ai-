"""普通粘贴的原文规则。编辑器中的标题、回答和测试设计不参与取证。"""
from __future__ import annotations

import re
from typing import NamedTuple

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core.audit import record
from app.core.conflict import obj_has_unresolved
from app.core.project_assets import validate_project_ref
from app.models import BusinessRule, Document, DocumentVersion, Evidence, Requirement
from app.requirement.analysis_reuse import analysis_pass
from app.requirement.contract_intent import BLOCK_REFERENCE
from app.requirement.document_material import matches_source
from app.requirement.document_sections import section_text
from app.requirement.explicit_contracts import wording_contract
from app.requirement.independent_clauses import independent_parts
from app.requirement.payment_terms import PAYMENT
from app.requirement.preparation import _mask, _scoped_sentences, analyze
from app.requirement.semantic_review import assess_expectation, quote_preserves_scope
from app.requirement.source_scope import compact, restricted_ranges

LOCAL_VERSION = "preparation-v1"
UNVERIFIED = "没有可唯一核对的完整目标原句，请核对背景、冲突、限制和待确认项，补齐原文后重新生成。"
OUTDATED = "准备单原文、项目或关联版本已变化，请回需求确认当前版本和原文依据。"


def is_pasted(req: Requirement | None) -> bool:
    # 编码助手送审另有抽取规则与证据，继续沿用原有交付链。
    info = (req.meta or {}).get("preparation") if req else None
    return isinstance(info, dict) and not info.get("source_section")


def verified_original(db: Session, req: Requirement) -> bool:
    """与准备单读回使用同一个上游版本令牌，另核对需求级证据和文档摘要。"""
    from app.requirement.preparation_store import _source
    info = req.meta["preparation"]
    if (not req.project_id or not req.document_version_id or req.deleted_at or req.stale
            or info.get("version_id") != req.document_version_id or not req.description):
        return False
    try:
        validate_project_ref(db, req.project_id)
        parent = _source(db, req.project_id, info.get("source_id"))
    except HTTPException:
        return False
    if ((parent and parent["review_status"] == "rejected")
            or (parent["token"] if parent else None) != info.get("source_token")):
        return False
    doc = db.get(Document, req.document_id)
    version = db.get(DocumentVersion, req.document_version_id)
    if (not doc or not version or doc.deleted_at
            or doc.project_id != req.project_id or version.document_id != doc.id or version.version != doc.version
            or doc.raw != version.raw or section_text(doc.raw, info) != req.description
            or not matches_source(doc, version, info)):
        return False
    evidence = db.query(Evidence).filter_by(
        target_type="requirement", target_id=req.id, project_id=req.project_id,
        document_id=doc.id, document_version_id=version.id,
    ).populate_existing().all()
    return len(evidence) == 1 and evidence[0].quote == req.description


class SourceReview(NamedTuple):
    eligible: list[str]
    pending: list[str]
    conflicts: list[str]


@analysis_pass()
def review_source(raw: str) -> SourceReview:
    """起草和覆盖统计共用同一组原句。背景、明确排除的范围不进入分母。"""
    groups, conflicts = analyze(raw)
    return review_candidates(raw, groups, conflicts)


def _hold_reason(raw: str, text: str, restricted: list[tuple[int, int]]) -> str | None:
    if len(text) > 1000 or (len(text) < 6 and not PAYMENT.fullmatch(text)):
        return "length"
    if not quote_preserves_scope(raw, text, restricted=restricted):
        return "scope"
    if (re.search("文案|按钮名|列名|字段名|仅改名", _mask(text))
            and not BLOCK_REFERENCE.fullmatch(compact(text)) and not wording_contract(text)):
        return "wording"
    if not assess_expectation(text, text, text)["eligible"]:
        return "target"
    return None


def review_candidates(raw: str, groups: dict, conflicts: list[str], *,
                      held_rules: dict[int, str] | None = None) -> SourceReview:
    """只接受服务端对同一原文的分类，供只读预览复用，避免重复识别。"""
    candidates = []
    pending = list(groups["unclear"])
    rules = groups["rules"]
    restricted = restricted_ranges(raw)
    for index, text in enumerate(rules):
        if reason := _hold_reason(raw, text, restricted):
            pending.append(text)
            if held_rules is not None:
                held_rules[index] = reason
        else:
            candidates.append(text)
    return SourceReview(candidates, pending, conflicts)


def supported_quotes(raw: str) -> list[str]:
    """保留完整限定语。只以已消歧、逐字唯一且通过现有语义核验的目标句起草。"""
    return review_source(raw).eligible


def saved_quotes(req: Requirement, *, reviewed: SourceReview | None = None,
                 supported: tuple[str, ...] | None = None) -> list[str]:
    """旧准备单保留已存整句，但必须逐项通过当前范围、去重和冲突复核。"""
    raw = req.description
    eligible = list(supported) if supported is not None else (
        reviewed.eligible if reviewed is not None else supported_quotes(raw)
    )
    if len(eligible) < 2 or not re.search("[；;，,]", raw):
        return eligible
    info = (req.meta or {}).get("preparation") or {}
    analysis = info.get("analysis")
    saved = analysis.get("rules") if isinstance(analysis, dict) else None
    if not isinstance(saved, list):
        return eligible
    previous = {q for q in saved if isinstance(q, str) and re.search("[；;，,]", q)}
    if not previous.difference(eligible):
        return eligible
    # 只从服务器重读的完整原文取值。快照不能补授权、扩张范围或拼接任意片段。
    admitted = set(eligible)
    groups = {}
    for kind, sentence in _scoped_sentences(raw):
        if kind not in (None, "rules") or sentence not in previous:
            continue
        parts = [p.quote for p in independent_parts(sentence)]
        if not parts or not admitted.issuperset(parts):
            continue
        if review_candidates(raw, {"rules": [sentence], "unclear": []}, []).eligible:
            groups[parts[0]] = sentence
            groups.update({part: "" for part in parts[1:]})
    return [text for q in eligible if (text := groups.get(q, q))]


def _rule_name(raw: str, quote: str, ordinal: int) -> str:
    """缩写长句时按保存的原文定位。同一行的相同开头也要能区分。"""
    if len(quote) <= 64:
        return quote
    start = raw.find(quote)
    if start < 0 or raw.find(quote, start + 1) >= 0:
        location = f"规则序号 {ordinal}"
    else:
        line = raw.count("\n", 0, start) + 1
        column = start - raw.rfind("\n", 0, start)
        location = f"原文第 {line} 行"
        if column > 1:
            location += f"第 {column} 字起"
    return f"{location} · {quote[:56]}…"


def attach_rules(db: Session, req: Requirement, version: DocumentVersion, quotes: list[str], *, legacy=False):
    """限新建时或旧版全无规则时调用，事务由调用方持有。不更新或复活已有规则。"""
    for n, quote in enumerate(quotes, 1):
        name = _rule_name(req.description, quote, n)
        rule = BusinessRule(
            project_id=req.project_id, requirement_id=req.id, name=name, description=quote,
            reasoning_type="explicit", is_explicit=True, needs_confirmation=False, review_status="draft",
            fingerprint=fingerprint.build({"kind": "rule", "requirement": req.fingerprint,
                                           "name": fingerprint.normalize_title(name)}),
            analysis_revision=version.version,
        )
        db.add(rule)
        db.flush()
        db.add(Evidence(project_id=req.project_id, document_id=req.document_id, document_version_id=version.id,
                        target_type="business_rule", target_id=rule.id, section="评审原文", quote=quote))
        if legacy:
            record(db, target_type="business_rule", target_id=rule.id, action="create",
                   reason="生成测试点时补齐旧准备单的原文依据",
                   after={"requirement_id": req.id, "document_version_id": version.id, "review_status": "draft"})
    db.flush()


def prepare_generation(db: Session, req: Requirement, stats: dict) -> str:
    """生成前在同一短事务内核对旧单。预演仅报告待补数量，驳回、失效的规则不复活。"""
    from app.requirement.preparation_store import _begin
    if not stats["dry_run"]:
        _begin(db)
        req = db.get(Requirement, req.id, populate_existing=True)
    if (not req or req.review_status != "approved" or obj_has_unresolved(req)
            or not is_pasted(req) or not verified_original(db, req)):
        return OUTDATED
    if db.query(BusinessRule.id).filter_by(requirement_id=req.id).first():
        return ""
    quotes = saved_quotes(req)
    if not quotes:
        return UNVERIFIED
    if stats["dry_run"]:
        stats["pending_rules"] = len(quotes)
        return "旧准备单尚无规则，确认生成时将按原文补齐。"
    attach_rules(db, req, db.get(DocumentVersion, req.document_version_id), quotes, legacy=True)
    return ""
