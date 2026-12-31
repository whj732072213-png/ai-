"""按文档原文和已有规则关联追踪变更，保留人工资产与稳定指纹。"""
import re
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.conflict import add_conflict, get_conflicts, set_conflicts
from app.core.protection import is_protected_obj
from app.core.stale import STALE_REASON_RULE_ABSENT, STALE_REASON_UPSTREAM
from app.models import BusinessRule, DocumentVersion, Evidence, TestCase, TestPoint
from app.testpoint.rule_refs import name_to_ids_by_requirement, rule_ids_from_refs


def changed_evidence(db: Session, kind: str, ident: int, evidence: list, version) -> bool:
    """只比较跨版本的已验证引文。忽略排版差异、同版重抽与未改变原文的摘录范围调整。"""
    if not evidence:
        return False
    previous = (
        db.query(Evidence.quote, Evidence.document_version_id)
        .filter(
            Evidence.target_type == kind,
            Evidence.target_id == ident,
            Evidence.document_version_id != version.id,
        )
        .all()
    )

    def normalize(text):
        return re.sub(r"\s+", "", text or "").strip("。")

    old = {normalize(text) for text, _ in previous if text}
    new = {normalize(item.quote) for item in evidence}
    if not old or not new:
        return False
    source = normalize(version.raw)
    previous_ids = {vid for _, vid in previous}
    old_sources = [
        raw
        for (raw,) in db.query(DocumentVersion.raw).filter(
            DocumentVersion.id.in_(previous_ids), DocumentVersion.document_id == version.document_id
        )
    ]
    # 原文相同，仅模型切换摘录范围。不要因重抽、换行或空格调整而重置资产。
    if any(normalize(raw) == source for raw in old_sources):
        return False
    if any(text not in source for text in old):
        return True
    if any(not any(text in normalize(raw) for raw in old_sources) for text in new):
        return True

    # 两份原文可能同时含有短引文，但主体、否定词、数字已经改变。只核对原来承载
    # 证据的完整语句，新增的无关语句（即使也含相同短语）不影响原资产。
    def clauses(raw):
        return {normalize(s) for s in re.split(r"[。；;！？\n]", raw or "") if s.strip()}

    now = clauses(version.raw)
    return any(
        any(text and text in clause for text in old)
        for raw in old_sources
        for clause in clauses(raw) - now
    )


def flag_conflict(obj, kind: str, source: str, source_id: int, reason: str) -> bool:
    before = get_conflicts(obj) or []
    after = add_conflict(
        before, asset_type=kind, asset_id=obj.id, source_type=source, source_id=source_id, reason=reason
    )
    if before == after:
        return False
    set_conflicts(obj, after)
    return True


def mark_rule_impact(
    db: Session, requirement_id: int, rules: list[BusinessRule], *, version_id: int | None = None
):
    """缺席规则、同名规则变更共用关联遍历。变更冲突按文档版本隔离确认。"""
    now = datetime.utcnow()
    changed = version_id is not None
    source = STALE_REASON_UPSTREAM if changed else STALE_REASON_RULE_ABSENT
    reason = "关联规则的原文已变化，请复核原预期" if changed else "关联规则版本收尾失效"
    ids = {rule.id for rule in rules}
    active = [
        rule for rule in db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement_id)
        if not rule.stale and not rule.needs_confirmation and rule.review_status != "rejected"
    ]
    names = name_to_ids_by_requirement([*rules, *active])
    reusable = {rule.id for rule in active} - ids
    points = (
        db.query(TestPoint)
        .filter(TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None))
        .all()
    )
    point_ids = {p.id for p in points}
    cases = (
        db.query(TestCase)
        .filter(
            or_(TestCase.requirement_id == requirement_id, TestCase.test_point_id.in_(point_ids)),
            TestCase.deleted_at.is_(None),
        )
        .all()
    )

    def refs(obj):
        return rule_ids_from_refs(obj.rule_refs, requirement_id=requirement_id, name_to_ids=names)

    point_rules = {p.id: refs(p) for p in points}
    point_projects = {p.id: p.project_id for p in points}
    affected = {pid for pid, linked in point_rules.items() if linked & ids}

    def independently_bound(case):
        # 只有同一需求、同一父点下的有效 ID 可以证明该用例只依赖未变更的规则。
        # 缺失、部分损坏、仅名称或跨范围引用均保留原先的保守复核。
        if (case.case_type != "functional" or case.requirement_id != requirement_id
                or case.project_id != point_projects.get(case.test_point_id) or not case.rule_refs):
            return False
        allowed = point_rules.get(case.test_point_id, set()) & reusable
        return all(
            isinstance(ref, dict) and type(ref.get("rule_id")) is int and ref["rule_id"] in allowed
            for ref in case.rule_refs
        )

    # 有些生成点未能对应完整规则名，但其用例有直接关联。仅在全部子用例都明确受影响时向上提示。
    children = {}
    direct = set()
    for case in cases:
        linked = bool(refs(case) & ids)
        if linked:
            direct.add(case.id)
        children.setdefault(case.test_point_id, []).append(linked)
    affected.update(p.id for p in points if not p.rule_refs and children.get(p.id) and all(children[p.id]))
    stale = {"rules": [] if changed else sorted(ids), "points": [], "cases": []}
    conflicts = {"points": [], "cases": []}

    def mark(obj, key, kind):
        if is_protected_obj(obj):
            if flag_conflict(obj, kind, source, version_id or obj.id, reason):
                conflicts[key].append(obj.id)
        elif not obj.stale:
            obj.stale = True
            obj.stale_reason = source
            obj.stale_at = now
            stale[key].append(obj.id)

    for point in points:
        if point.id in affected:
            mark(point, "points", "test_point")
    retained = []
    for case in cases:
        if case.id not in direct and case.test_point_id not in affected:
            continue
        if case.id not in direct and independently_bound(case):
            retained.append(case.id)
            continue
        mark(case, "cases", "test_case")

    record(
        db,
        target_type="requirement",
        target_id=requirement_id,
        action="stale",
        before={},
        after={
            "reason": source,
            "changed_rule_ids": sorted(ids) if changed else [],
            "document_version_id": version_id,
            "stale_assets": stale,
            "conflict_assets": conflicts,
            "independently_bound_case_ids": retained,
        },
        reviewer="system",
        reason="rule_evidence_changed" if changed else "rule_version_stale",
    )
