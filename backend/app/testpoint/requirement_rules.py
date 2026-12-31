import json
import re
import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core.db import reserve_write
from app.testpoint import design_scope
from app.core import jobs as job_governance
from app.core.cache import sha256
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import get_prompt_version, requirement_testpoint_prompt
from app.models import Document, DocumentVersion, AiJob, BusinessRule, Evidence, Requirement, RequirementTestPoint, TestPoint
from app.core.protection import is_protected_obj
from app.core.conflict import obj_has_unresolved
from app.core.review import apply_restore
from app.schemas import RequirementPointList
from app.requirement import preparation_rules
from app.requirement.ambiguity import changed_limit
from app.requirement.permissions import opposite_expected
from app.requirement.source_scope import restricted_ranges
from app.requirement.semantic_review import (
    POLICY_VERSION, assess_expectation, audited_clauses, classify_clauses, digest, evidence_index,
    evidence_kind, execution_blocker, input_digest, linked_context, needs_clarification, quote_preserves_scope, semantic_rule_eligible,
)
from app.testpoint import coverage_plan
from app.testpoint.refund_review import review_refund_points

RULE_CATEGORY_HINTS = [
    ("permission", ("权限", "角色", "越权")),
    ("state", ("审批", "状态", "流转", "驳回")),
    ("idempotent", ("重复", "幂等")),
    ("boundary", ("边界", "最大", "最小", "长度", "金额", "范围", "不得超过", "必须大于")),
]

REQUIRED_FIELD_HINTS = ("必填", "必须填写", "不能为空", "缺一不可")


def _link(db: Session, requirement_id: int, test_point_id: int) -> None:
    exists = (
        db.query(RequirementTestPoint)
        .filter(
            RequirementTestPoint.requirement_id == requirement_id,
            RequirementTestPoint.test_point_id == test_point_id,
        )
        .first()
    )
    if exists is None:
        db.add(RequirementTestPoint(requirement_id=requirement_id, test_point_id=test_point_id))


def _rule_matches(rule: BusinessRule, keywords: tuple[str, ...]) -> bool:
    text = f"{rule.name or ''} {rule.description or ''}"
    return any(key in text for key in keywords)


def _build(
    requirement: Requirement,
    *,
    title: str,
    category: str,
    priority: str,
    expected: str,
    description: str = "",
    rule_refs: list[dict] | None = None,
    evidence: list[dict] | None = None,
    reasoning_type: str = "explicit",
    review_status: str | None = None,
    review_reason: str | None = None,
    source: str = "requirement",
    sources: list[str] | None = None,
) -> dict:
    owner = f"requirement:{requirement.id}"
    if review_status is None:
        review_status = "needs_review" if reasoning_type != "explicit" else "draft"
        if review_reason is None and reasoning_type == "inferred":
            review_reason = "AI 推断场景，需人工确认"
    return {
        "api_spec_id": None,
        "project_id": requirement.project_id,
        "requirement_id": requirement.id,
        "module_name": requirement.module_name or "",
        "title": title,
        "description": description or f"基于需求：{requirement.title}",
        "source": source,
        "sources": sources or [source],
        "priority": priority,
        "category": category,
        "review_status": review_status,
        "review_reason": review_reason,
        "prompt_version": get_prompt_version(),
        "extra": {},
        "evidence": evidence or [],
        "rule_refs": rule_refs or [],
        "reasoning_type": reasoning_type,
        "expected_behavior": expected,
        "fingerprint": fingerprint.rule_key(
            owner=owner,
            category=category,
            field_loc="",
            field_name="",
            mutation=fingerprint.normalize_title(title),
        ),
    }


def _all_rule_refs(rules: list[BusinessRule]) -> list[dict]:
    return [
        {"rule_id": rule.id, "name": rule.name, "explicit": bool(rule.is_explicit) and not rule.needs_confirmation}
        for rule in rules
        if rule.name
    ]


def _template_points(db: Session, requirement: Requirement, rules: list[BusinessRule], *, fallback=False) -> tuple[list[dict], list[str]]:
    points: list[dict] = []
    clarifications: list[str] = []

    scoped = _scoped_evidence(db, requirement, rules)
    has_explicit_rule = any(rule.is_explicit and not rule.needs_confirmation for rule in rules)
    requirement_evidence_rows = (
        db.query(Evidence)
        .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement.id,
                Evidence.document_id == requirement.document_id, Evidence.project_id == requirement.project_id,
                Evidence.document_version_id == requirement.document_version_id)
        .all()
    )
    has_requirement_evidence = bool(requirement_evidence_rows)
    pasted = preparation_rules.is_pasted(requirement)
    if not pasted and requirement.description and (has_explicit_rule or has_requirement_evidence):
        # docs/plans/17 阶段一：泛化主流程点只承载需求级证据，不声明覆盖任何具体规则
        # （rule_refs=[] 防止"一个主流程点让全部规则显示已覆盖"的虚假覆盖）。
        requirement_evidence = [
            {
                "quote": item.quote,
                "section": item.section or "",
                "page": item.page,
                "paragraph": item.paragraph,
            }
            for item in requirement_evidence_rows
        ]
        points.append(
            _build(
                requirement,
                title=requirement.title,
                category="positive",
                priority="P1",
                expected=requirement.description,
                description=f"正常业务主流程：{requirement.title}",
                reasoning_type="explicit" if has_requirement_evidence else "inferred",
                rule_refs=[],
                evidence=requirement_evidence,
            )
        )
        if (needs_clarification(requirement.description)
                or any(evidence_kind(requirement, e) != "target" and e.quote == requirement.description
                       for e in requirement_evidence_rows if (requirement.meta or {}).get("semantic_review"))
                or any(e["kind"] != "target" and e["quote"] == requirement.description
                       for rows in scoped.values() for e in rows)):
            row = points[-1]
            row["review_status"] = "needs_review"
            row["review_reason"] = "现状或推断不可直接作为目标预期"
            row["reasoning_type"] = "inferred"
            row["expected_behavior"] = "待业务确认：现状风险不代表目标要求"
            row["extra"] = {"semantic_review":{"policy_version":POLICY_VERSION,
                              "expected_digest":digest(row["expected_behavior"]),"checks":[]}}
        elif (requirement.meta or {}).get("semantic_review") and rules:
            # A high-level flow is a review aid, not a substitute for a verified rule.
            row = points[-1]
            row["review_status"] = "needs_review"
            row["review_reason"] = "主流程尚未关联具体目标规则，请核对原文"
            row["extra"] = {"semantic_review": {"policy_version": POLICY_VERSION,
                            "expected_digest": digest(row["expected_behavior"]), "checks": []}}
    elif not pasted:
        clarifications.append(
            f"需求「{requirement.title}」缺少明确的业务动作/可观察结果或已确认规则，暂不生成正向主流程测试点，请补充后重新生成"
        )

    accepted = set(preparation_rules.saved_quotes(requirement)) if pasted else set()
    for rule in rules:
        text = f"{rule.name or ''} {rule.description or ''}"
        evidence = scoped.get(rule.id, [])
        refs = [{"rule_id": rule.id, "name": rule.name, "explicit": bool(rule.is_explicit) and not rule.needs_confirmation}]
        reasoning = "explicit" if rule.is_explicit and not rule.needs_confirmation else "inferred"
        review_status = "needs_review" if rule.needs_confirmation else "draft"
        review_reason = f"规则「{rule.name}」尚未人工确认" if rule.needs_confirmation else None

        if pasted and (rule.description not in accepted or len(evidence) != 1 or evidence[0]["kind"] != "target"
                       or evidence[0]["quote"] != rule.description):
            clarifications.append("该条规则缺少一致的原文证据，请核对规则与原文后再生成。")
            continue
        if not pasted and any(hint in text for hint in REQUIRED_FIELD_HINTS):
            points.append(
                _build(
                    requirement,
                    title=f"缺少必填信息：{rule.name}",
                    category="negative",
                    priority="P1",
                    expected=f"缺少 {rule.name} 相关必填信息时给出明确校验提示",
                    description=f"必填约束依据业务规则「{rule.name}」：{rule.description}",
                    rule_refs=refs,
                    evidence=evidence,
                    reasoning_type=reasoning,
                    review_status=review_status,
                    review_reason=review_reason,
                )
            )
            continue

        matched_category = None
        for category, keywords in RULE_CATEGORY_HINTS:
            if _rule_matches(rule, keywords):
                matched_category = category
                break
        if (matched_category is None and fallback and (requirement.meta or {}).get("semantic_review")
                and len(evidence) == 1 and evidence[0]["kind"] == "target"):
            matched_category = "positive"
        if matched_category is not None:
            points.append(
                _build(
                    requirement,
                    # Keep the generic main flow and the evidence-backed fallback distinct.
                    title=f'核对规则：{rule.name}' if matched_category == 'positive' else rule.name,
                    category=matched_category,
                    priority="P1" if matched_category in ("permission", "state") else "P2",
                    # Prefer the actual, unique target over qualifiers added by a paraphrase.
                    expected=(evidence[0]["quote"] if len(evidence) == 1 and evidence[0]["kind"] == "target"
                              and (requirement.meta or {}).get("semantic_review") else rule.description or rule.name),
                    description=("预期逐字取自下方评审原文。生成用例后，请核对操作、样本与实际结果。"
                                 if pasted else f"业务规则场景测试点，依据规则「{rule.name}」"),
                    rule_refs=refs,
                    evidence=evidence,
                    reasoning_type=reasoning,
                    review_status=review_status,
                    review_reason=review_reason,
                )
            )

    for category, keywords in RULE_CATEGORY_HINTS:
        if any(key in (requirement.description or "") for key in keywords) and not any(
            _rule_matches(rule, keywords) for rule in rules
        ):
            clarifications.append(f"需求提及「{keywords[0]}」相关场景，但未定义具体规则，请补充后重新生成")

    by_id = {rule.id: rule for rule in rules}
    for point in points:
        refs = point.get("rule_refs") or []
        if len(refs) != 1:
            continue
        rule = by_id.get(refs[0].get("rule_id"))
        if rule is None:
            continue
        rows = scoped.get(rule.id, [])
        checks = []
        if len(rows) == 1:
            row = rows[0]
            verdict = assess_expectation(rule.description, row["quote"], point["expected_behavior"],
                                         linked_context(row))
            verdict.update(rule_id=rule.id, analysis_revision=rule.analysis_revision,
                           evidence_id=row["evidence_id"], source_digest=digest(rule.description),
                           document_version_id=requirement.document_version_id)
            checks.append(verdict)
        # Historical documents without a semantic analysis keep their own
        # coverage contract. Never silently downgrade a failed modern check.
        modern = "semantic_review" in (requirement.meta or {})
        unsafe = needs_clarification(rule.description) or any(e["kind"] != "target" for e in rows)
        if (unsafe or modern or len(rows) > 1
                or (checks and checks[0]["verdict"] != "uncertain")
                or (checks and checks[0]["findings"][0]["code"] == "RULE_SOURCE_CONFLICT")):
            if unsafe or not checks or not checks[0]["eligible"]:
                point["review_status"], point["reasoning_type"] = "needs_review", "inferred"
                point["review_reason"] = "请核对规则、原文与目标预期"
                if unsafe or (checks and checks[0]["verdict"] == "conflict"):
                    point["expected_behavior"] = "待业务确认目标要求"
                    checks = []
            point["extra"] = {"semantic_review": {"policy_version": POLICY_VERSION,
                              "expected_digest": digest(point["expected_behavior"]), "checks": checks}}
    return points, clarifications


def _eligible_rule(requirement, rule):
    return (getattr(rule, "requirement_id", None) == requirement.id
            and getattr(rule, "project_id", None) == requirement.project_id
            and not getattr(rule, "stale", False)
            and getattr(rule, "superseded_by", None) is None
            and getattr(rule, "review_status", None) not in ("needs_review", "rejected")
            and rule.is_explicit and not rule.needs_confirmation)


def document_changed(db, requirement):
    """An upload can advance the document before the next extraction starts."""
    if not requirement.document_version_id:
        return False
    doc = db.get(Document, requirement.document_id, populate_existing=True)
    if doc is None:
        return True
    version = db.get(DocumentVersion, requirement.document_version_id, populate_existing=True)
    return (doc.deleted_at is not None or doc.project_id != requirement.project_id
            or version is None or version.document_id != doc.id or version.version != doc.version
            or not version.raw or version.raw != doc.raw)


def _scoped_evidence(db, requirement, rules, *, read_quotes=None):
    ids = {rule.id for rule in rules if _eligible_rule(requirement, rule)}
    if not ids or document_changed(db, requirement):
        return {}
    if preparation_rules.is_pasted(requirement):
        if not preparation_rules.verified_original(db, requirement):
            return {}
        # 历史准备单可能已保存两条互相矛盾的规则。复核时按当前原文重新排除，不改旧审批。
        # 同一批中仅复用相同正文的纯文本分析结果。版本、审核、引文和人工分类每次重读。
        quotes = read_quotes(requirement.description) if read_quotes else None
        accepted = preparation_rules.saved_quotes(requirement, supported=quotes)
        ids = [r.id for r in rules if r.id in ids and r.description in accepted]
        if not ids:
            return {}
    records = db.query(Evidence).filter(
        Evidence.target_type == "business_rule", Evidence.target_id.in_(ids),
        Evidence.document_id == requirement.document_id,
        Evidence.document_version_id == requirement.document_version_id,
        Evidence.project_id == requirement.project_id,
    ).order_by(Evidence.id).populate_existing().all()
    version = db.get(DocumentVersion, requirement.document_version_id) if requirement.document_version_id else None
    scope = digest(json.dumps([
        requirement.id, requirement.document_id, requirement.document_version_id, requirement.project_id,
        requirement.description, requirement.preconditions or [], requirement.postconditions or [],
        digest(version.raw) if version else None,
    ], ensure_ascii=False, sort_keys=True))
    # The same passage may be attached to both requirement and rule. A human
    # restriction on the original passage must reach both representations.
    semantic = (requirement.meta or {}).get("semantic_review") or {}
    restrictions = {}
    if semantic.get("manual_classifications"):
        for parent in db.query(Evidence).filter_by(
            target_type="requirement", target_id=requirement.id, project_id=requirement.project_id,
            document_id=requirement.document_id, document_version_id=requirement.document_version_id,
        ).populate_existing():
            for clause, kind in audited_clauses(requirement, parent):
                if kind and kind != "target":
                    restrictions[clause["quote"]] = kind
    result = {}
    restricted = restricted_ranges(version.raw) if version else []
    for row in records:
        if row.quote and row.quote.strip() and (
            not version or quote_preserves_scope(version.raw, row.quote, restricted=restricted)
        ):
            result.setdefault(row.target_id, []).append({
                "scope_digest": scope,
                "kind": next((kind for text, kind in restrictions.items() if text in row.quote or row.quote in text),
                             evidence_kind(requirement, row)),
                "evidence_id": row.id, "quote": row.quote, "section": row.section or "",
                "page": row.page, "paragraph": row.paragraph,
            })
    return result


class ApprovalSources(design_scope.ReviewSources):
    """One read/decision only. Group the proof by requirement without sharing any approval verdict."""

    def __init__(self, db: Session, items):
        super().__init__(db, items)
        keys = {ref["rule_id"] for row in [*items, *self.points.values()]
                if isinstance(row.rule_refs, list) for ref in row.rule_refs
                if isinstance(ref, dict) and type(ref.get("rule_id")) is int}
        self.rules = self.load(BusinessRule, keys)
        self.by_requirement = {}
        for rule in self.rules.values():
            self.by_requirement.setdefault(rule.requirement_id, []).append(rule)
        self.evidence = {}
        self._reviews = {}

    def review_source(self, raw):
        # 覆盖统计和证据检查在同一次读取内共享纯文本分析，不复用版本核对和审批结论。
        if raw not in self._reviews:
            self._reviews[raw] = preparation_rules.review_source(raw)
        return self._reviews[raw]

    def index(self, req, rule):
        if req.id not in self.evidence:
            records = _scoped_evidence(self.db, req, self.by_requirement.get(req.id, []),
                                       read_quotes=lambda text: tuple(self.review_source(text).eligible))
            self.evidence[req.id] = {key: evidence_index(rows) for key, rows in records.items()}
        return self.evidence[req.id].get(rule.id, {})


def _single_rule_id(refs):
    if isinstance(refs, list) and len(refs) == 1 and isinstance(refs[0], dict):
        value = refs[0].get("rule_id")
        if type(value) is int:
            return value
    return None


def semantic_approval_blocked(db: Session, obj, *, sources=None) -> bool:
    return semantic_approval_issue(db, obj, sources=sources) is not None


def semantic_approval_issue(db: Session, obj, *, sources=None) -> dict[str, str] | None:
    """Lineage applies even to interface and historical cases without semantic annotations."""
    meta = getattr(obj, "extra", None) or getattr(obj, "meta", None) or {}

    def issue(reason, code="SOURCE_UNVERIFIED"):
        return {"code": code, "reason": reason}

    if obj.stale or obj.deleted_at or obj_has_unresolved(obj):
        return issue("请先核对当前条目的有效状态和未解决的冲突。")
    sources = sources or ApprovalSources(db, [obj])
    is_case = hasattr(obj, "test_point_id")
    point = sources.points.get(obj.test_point_id) if is_case else obj
    # 旧版独立录入可有一个无归属、无契约的占位点。真实生成链及有归属的来源必须严格对应。
    standalone = not (obj.batch_id or getattr(obj, "source_ref", None) or "semantic_review" in meta
                      or (point and (point.api_spec_id or point.batch_id or point.project_id is not None)))
    origin = obj.requirement_id
    if is_case:
        if standalone and point and not origin:
            origin = point.requirement_id  # 老接口用例仅通过测试点关联需求，仍需核对这条需求。
        if (point is None and not standalone) or (point is not None and (
                point.deleted_at or (not standalone and point.project_id != obj.project_id)
                or point.requirement_id != origin)):
            return issue("来源测试点不可用。请先核对所属项目和关联需求。")
        if point is not None:
            if point.stale:
                return issue("来源测试点已失效。请先核对失效原因和适用版本。")
            if point.review_status == "rejected":
                return issue("来源测试点已驳回。请先核对驳回原因。")
            if obj_has_unresolved(point):
                return issue("来源测试点仍有冲突。请先核对当前契约和测试条件。")
    if point is not None and point.api_spec_id and point.id not in sources.contracts:
        return issue("来源接口文档不可用。请核对所属项目和原始资料。")
    req = sources.requirements.get(origin)
    if "semantic_review" not in meta and (not origin or (standalone and not req)):
        return None
    if not req or req.deleted_at or req.project_id != obj.project_id:
        return issue("来源需求不可用。请核对所属项目和原始资料。")
    if req.stale:
        return issue("来源需求已失效。请先核对失效原因和适用版本。")
    if req.review_status == "rejected":
        return issue("来源需求已驳回。请先核对驳回原因和本次适用范围。")
    if obj_has_unresolved(req):
        return issue("来源需求仍有冲突。请先核对冲突的规则。")
    doc = sources.documents.get(req.id)
    if ((doc and (doc.deleted_at or doc.project_id != req.project_id)) or
            (req.document_version_id and (not doc or doc.linked != doc.version))):
        return issue("原文已删除、换版或所属项目已变化。请先核对需求来源。")
    if "semantic_review" not in meta:
        return None
    if req.review_status == "needs_review":
        return issue("来源需求待复核。请先核对需求原文和业务规则。", "UPSTREAM_REVIEW")
    rule_id = _single_rule_id(obj.rule_refs)
    if rule_id is None:
        return issue("未关联唯一的目标规则。请在测试点详情核对原文和规则。")
    rule = sources.rules.get(rule_id)
    if not rule or not _eligible_rule(req, rule):
        return issue("当前业务规则尚无法作为依据。请核对原文、规则状态和适用范围。")
    index = sources.index(req, rule)
    if is_case:
        if point.review_status == "needs_review":
            return issue("来源测试点待复核。请先核对测试点的条件和预期。", "UPSTREAM_REVIEW")
        if (obj_has_unresolved(point) or "semantic_review" not in (point.extra or {})
                or _single_rule_id(point.rule_refs) != rule.id
                or not semantic_rule_eligible(point, rule.id, current_rule=rule, current_evidence=index)):
            return issue("请先核对来源测试点的业务规则、原文和预期。")
        if missing := execution_blocker(obj):
            return issue(missing, "INCOMPLETE_CASE")
    if not semantic_rule_eligible(obj, rule.id, current_rule=rule, current_evidence=index, approving=True):
        return issue("请核对业务规则、原文和最终预期。尚未核验一致，暂不能批准。")
    return None


def _assess_rule_links(requirement, item, alias_map, evidence_by_rule, expected):
    keys = getattr(item, "rule_keys", None) or []
    quotes = getattr(item, "rule_quotes", None) or {}
    explicit = bool(keys or quotes)
    checks, refs, sources = [], [], []
    def invalid(code, alias=None):
        return {"policy_version": POLICY_VERSION, "kind": "clarify", "link": "unverified",
                "verdict": "uncertain", "eligible": False,
                "findings": [{"code": code, "reason": "规则或证据无法唯一核实"}],
                "alias": alias}
    if explicit and (not isinstance(keys, list) or not isinstance(quotes, dict)
                     or any(type(key) is not str for key in keys)
                     or len(set(keys)) != len(keys) or set(keys) != set(quotes)):
        return [], [], [invalid("INVALID_RULE_REFERENCE")]
    # Multiple rules require explicit per-rule expected clauses, not a single
    # generic expectation. First implementation fails closed for this case.
    if explicit and len(keys) != 1:
        return [], [], [invalid("MULTI_RULE_NEEDS_SPLIT")]
    candidates = keys if explicit else list(alias_map)
    for alias in candidates:
        rule = alias_map.get(alias)
        if rule is None or not _eligible_rule(requirement, rule):
            if explicit:
                checks.append(invalid("RULE_OUT_OF_SCOPE", alias))
            continue
        rows = evidence_by_rule.get(rule.id, [])
        matching = [row for row in rows
                    if row["quote"] == quotes.get(alias)] if explicit else rows
        if len(matching) != 1:
            if explicit:
                checks.append(invalid("SOURCE_UNVERIFIED", alias))
            continue
        row = matching[0]
        assessment = assess_expectation(rule.description, row["quote"], expected,
                                        {**linked_context(row), "description": getattr(item, "description", "")})
        assessment.update(rule_id=rule.id, analysis_revision=rule.analysis_revision,
                          evidence_id=row["evidence_id"], alias=alias, source_digest=digest(rule.description),
                          project_id=requirement.project_id, document_version_id=requirement.document_version_id)
        if not explicit and len(candidates) == 1 and not assessment["eligible"]:
            assessment["link"] = "unverified"
            return [], [], [assessment]
        if explicit or assessment["eligible"]:
            checks.append(assessment)
            if assessment["link"] == "verified":
                refs.append({"rule_id": rule.id, "name": rule.name, "explicit": True})
                sources.append(row)
    if not explicit and len(checks) != 1:
        return [], [], [invalid("NO_UNIQUE_SOURCE")]
    return refs, sources, checks


def _llm_points(requirement: Requirement, rules: list[BusinessRule], coverage_hint: str = "", *,
                verified_evidence: dict[int, list[dict]] | None = None) -> tuple[list[dict], dict]:
    requirement_text = f"{requirement.title}\n{requirement.description or ''}"
    alias_map = {f"R{index:02d}": rule for index, rule in enumerate(rules, 1)}
    verified_evidence = verified_evidence or {}
    prompt_lines = [f"版本: semantic-review-v{POLICY_VERSION}"]
    for alias, rule in alias_map.items():
        quotes = [item["quote"] for item in verified_evidence.get(rule.id, []) if item.get("kind", "target") == "target"]
        prompt_lines.append(f"- {alias} {rule.name}: {rule.description}｜原文证据：{'；'.join(quotes) or '暂无可核验证据'}")
    rules_text = "\n".join(prompt_lines)
    system, user = requirement_testpoint_prompt(requirement_text, rules_text, coverage_hint=coverage_hint)
    # 缓存键必须含 prompt 内容指纹：需求/规则内容更新（同 id）后不得命中旧缓存
    content_fp = sha256(user)[:12]
    try:
        result, _ = call_structured(
            system,
            user,
            RequirementPointList,
            spec_hash=requirement.fingerprint or str(requirement.id),
            operation_id=f"requirement_testpoint:{content_fp}:{requirement.id}",
            task_type="requirement_testpoint",
        )
    except LLMUnavailableError as exc:
        return [], {"status": "unavailable", "error": str(exc)[:200]}
    except LLMGenerationError as exc:
        return [], {"status": "error", "error": str(exc)[:200]}

    owner = f"requirement:{requirement.id}"
    points: list[dict] = []
    for item in result.points:
        title = (item.title or "").strip()
        if not title:
            continue
        priority = item.priority if item.priority in {"P0", "P1", "P2", "P3"} else "P2"
        category = item.category or "business"
        reasoning = item.reasoning_type if item.reasoning_type in ("explicit", "inferred", "unknown") else "inferred"
        expected = (item.expected_behavior or "").strip()
        review_status = "draft" if reasoning == "explicit" else "needs_review"
        review_reason = (
            "AI 依据未知（模型未能说明推导依据）"
            if reasoning == "unknown"
            else "AI 推断场景，需人工确认"
            if reasoning == "inferred"
            else None
        )
        if not expected:
            # R8（复核报告）：预期结果缺失/不可判定的测试点必须待复核，不得当可直接使用资产
            review_status = "needs_review"
            review_reason = review_reason or "预期结果缺失，需人工补充"
        # Plan 102: server-local alias + current evidence, never the title.
        refs, evidence, checks = _assess_rule_links(
            requirement, item, alias_map, verified_evidence, expected
        )
        if reasoning == "explicit" and (
            not checks or not all(check["eligible"] for check in checks)
        ):
            review_reason = review_reason or "规则或预期未通过语义核验"
        if review_reason:
            review_status = "needs_review"
            if reasoning == "explicit":
                reasoning = "inferred"
        if reasoning != "explicit":
            for check in checks:
                if check["eligible"]:
                    check["findings"] = [{"code":"SOURCE_KIND_UNCLEAR","reason":"模型将场景标为推断或未知，请人工核对前提与原文"}]
                check["eligible"] = False
        semantic = {"policy_version": POLICY_VERSION, "expected_digest": digest(expected), "checks": checks}
        # docs/plans/17 阶段一：LLM 未精确命中任何规则时保持空关联，不得兜底全关联
        # （否则一个不相关的 LLM 点会虚报覆盖全部规则）。
        points.append(
            {
                "api_spec_id": None,
                "project_id": requirement.project_id,
                "requirement_id": requirement.id,
                "module_name": requirement.module_name or "",
                "title": title,
                "description": item.description or f"基于需求：{requirement.title}",
                "source": "llm",
                "sources": ["llm"],
                "priority": priority,
                "category": category,
                "review_status": review_status,
                "review_reason": review_reason,
                "prompt_version": get_prompt_version(),
                "extra": {"semantic_review": semantic},
                "evidence": evidence,
                "rule_refs": refs,
                "reasoning_type": reasoning,
                "expected_behavior": expected,
                "fingerprint": fingerprint.llm_key(owner=owner, category=category, title=title),
            }
        )
    return points, {"status": "ok", "error": ""}


def generate_for_requirement(requirement: Requirement, rules: list[BusinessRule]) -> list[dict]:
    return []


def _apply_conflict_boundary(candidates: list[dict], rules: list[BusinessRule]) -> None:
    """按“复核/拒绝边界”处理不可修改字段：负向可保留但待复核；期望成功则拒绝。

    只有标题明确表达“改字段值”（修改组织编码/将组织编码改为/更换编码等）才处理；
    “保持原编码不变、修改其他信息”是合法场景，不能误伤。
    """
    change_phrases = (
        "修改组织编码",
        "将组织编码改为",
        "更换组织编码",
        "组织编码变更",
        "修改员工编号",
        "将员工编号改为",
        "修改证件号",
        "将证件号改为",
        "idCardNo",
        "employeeNo",
    )
    for candidate in candidates:
        title = candidate.get("title") or ""
        expected = candidate.get("expected_behavior") or ""
        if not any(phrase in title for phrase in change_phrases):
            continue
        # “不允许”“未通过”均为负向结果。去除明确否定后再判断剩余正向描述。
        positive = re.sub(r"(?:不|未|不得|不能|不会|无法|禁止)(?:成功|允许|通过)", "", expected)
        if any(word in positive for word in ("成功", "允许", "通过")):
            candidate["review_status"] = "rejected"
            candidate["review_reason"] = "与不可修改字段规则冲突：不允许修改成功"
        elif candidate.get("review_status") == "draft":
            candidate["review_status"] = "needs_review"
            candidate["review_reason"] = "需确认系统是否存在修改入口及拒绝方式"


class GenerationSourceChanged(ValueError):
    """模型返回时来源已变，本批结果不能再写回。"""


def _active_rules(db, requirement_id):
    return (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement_id, BusinessRule.stale.is_(False),
                BusinessRule.review_status != "rejected", BusinessRule.superseded_by.is_(None))
        .order_by(BusinessRule.id).populate_existing().all()
    )


def _source_snapshot(requirement, rules, evidence_by_rule=None):
    return (
        requirement.document_version_id, requirement.project_id, requirement.review_status,
        requirement.module_name, requirement.title, requirement.description,
        tuple((rid, tuple((item["evidence_id"], item["quote"], item["kind"], item["scope_digest"], item["section"], item["page"], item["paragraph"])
                         for item in items)) for rid, items in sorted((evidence_by_rule or {}).items())),
        tuple(requirement.preconditions or []), tuple(requirement.postconditions or []),
        tuple((r.id, r.name, r.description, r.needs_confirmation, r.is_explicit, r.review_status,
               r.analysis_revision, r.superseded_by, r.project_id) for r in rules),
    )


def _active_points(db, requirement_id):
    return (
        db.query(TestPoint)
        .filter(
            TestPoint.requirement_id == requirement_id,
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
            TestPoint.review_status != "rejected",
        )
        .populate_existing().all()
    )


def _recheck_source(db, requirement_id, before, dry_run):
    # 模型返回后才进入短写事务。先占有写锁再重新读，避免用等待前缓存的锁定状态覆盖人工决定。
    db.flush()
    if not dry_run:
        reserve_write(db)
    current = db.get(Requirement, requirement_id, populate_existing=True)
    rules = _active_rules(db, requirement_id)
    if (not current or current.deleted_at or current.stale or obj_has_unresolved(current) or document_changed(db, current)
            or before != _source_snapshot(current, rules, _scoped_evidence(db, current, rules))):
        db.rollback()
        raise GenerationSourceChanged("生成期间需求或规则已变化，未保存旧结果，请核对后重新生成")
    return current, rules


def regenerate_for_requirement(
    db: Session, requirement_id: int, *, use_llm: bool = True, dry_run: bool = False
) -> dict:
    stats = {
        "inserted": 0,
        "updated": 0,
        "skipped_protected": 0,
        "deferred": 0,
        "clarifications": [],
        "llm": {"called": False, "status": "skipped", "error": ""},
        "rules_total": 0,
        "rules_covered": 0,
        "rules_uncovered": 0,
        "dry_run": dry_run,
    }
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None or requirement.stale:
        return stats
    if document_changed(db, requirement):
        stats["clarifications"].append("文档已更新或不可用，请先重新分析当前版本并复核变更")
        return stats
    if obj_has_unresolved(requirement):
        stats["clarifications"].append("需求变更待核对，请先确认冲突再生成测试点")
        return stats
    if requirement.review_status in ("needs_review", "rejected"):
        stats["clarifications"].append("需求待复核或已驳回，不能生成测试点")
        return stats
    db.flush()
    pasted = preparation_rules.is_pasted(requirement)
    problem = ""
    if pasted:
        use_llm = False
        stats["origin"] = preparation_rules.LOCAL_VERSION
        problem = preparation_rules.prepare_generation(db, requirement, stats)
    rules = [] if problem else _active_rules(db, requirement.id)
    if pasted and not rules:
        stats["clarifications"].append(problem or preparation_rules.UNVERIFIED)
        db.rollback()  # 释放核对旧单时申请的短写锁。
        return stats
    evidence_by_rule = _scoped_evidence(db, requirement, rules)
    current_evidence_by_rule = {rid:evidence_index(rows) for rid,rows in evidence_by_rule.items()}
    before = _source_snapshot(requirement, rules, evidence_by_rule)
    stats["rules_total"] = len(rules)

    # B2 生成前覆盖规划：以当前有效测试点为基线计算「规则×维度」缺口，
    # 注入 LLM 生成提示，生成后同算法回算对照（不落新表、不阻断生成）。
    # docs/plans/17 阶段一：覆盖三态——已验证（关联+规则级证据）/ 未验证关联 / 未覆盖。
    valid_rules = [rule for rule in rules if not rule.needs_confirmation]
    existing_points = _active_points(db, requirement.id)
    evidence_rule_ids: set[int] = set()
    if valid_rules:
        evidence_rule_ids = {
            row.target_id
            for row in db.query(Evidence)
            .filter(
                Evidence.target_type == "business_rule",
                Evidence.target_id.in_([rule.id for rule in valid_rules]),
            )
            .all()
        }
    plan = coverage_plan.build_coverage_plan(
        requirement, valid_rules, existing_points, evidence_rule_ids=evidence_rule_ids,
        current_evidence_by_rule=current_evidence_by_rule
    )
    stats["coverage_plan"] = {
        "gap_count": plan["gap_count"],
        "rules_total": plan["rules_total"],
        "unverified_count": plan["unverified_count"],
    }

    llm_points = []
    llm_status = {"called": False, "status": "skipped", "error": ""}
    if use_llm:
        coverage_hint = coverage_plan.coverage_hint_text(plan)
        llm_points, llm_status = _llm_points(requirement, rules, coverage_hint=coverage_hint,
                                             verified_evidence=evidence_by_rule)
        llm_status["called"] = True
    templates, clarifications = _template_points(db, requirement, rules, fallback=llm_status["status"] != "ok")
    candidates = templates + llm_points
    stats["clarifications"] = clarifications
    for point in candidates:
        if pasted:
            point["prompt_version"] = preparation_rules.LOCAL_VERSION
        semantic = (point.get("extra") or {}).get("semantic_review")
        if semantic is not None:
            semantic["input_digest"] = input_digest(point)
    stats["llm"] = llm_status
    requirement, rules = _recheck_source(db, requirement_id, before, dry_run)

    seen: set[str] = set()
    unique: list[dict] = []
    for candidate in candidates:
        key = fingerprint.normalize_title(candidate["title"])
        if key in seen:
            for existing in unique:
                if fingerprint.normalize_title(existing["title"]) == key:
                    first = (existing.get("expected_behavior") or "").strip()
                    second = (candidate.get("expected_behavior") or "").strip()
                    if first and second and first != second:
                        # 同标题不保证相同预期，合并时保留差异供人复核。
                        existing["review_status"] = "needs_review"
                        existing["review_reason"] = ("同名测试点另有预期：" + second)[:32]
                        stats["clarifications"].append(f"「{candidate['title']}」存在不同预期：{first} / {second}")
                    a = (existing.get("extra") or {}).get("semantic_review")
                    b = (candidate.get("extra") or {}).get("semantic_review")
                    if a is not None or b is not None:
                        if (a and b and a != b) or first != second or existing.get("rule_refs") != candidate.get("rule_refs"):
                            existing["review_status"] = "needs_review"
                            existing["review_reason"] = existing.get("review_reason") or "同名测试点规则依据不同"
                            existing["extra"] = {**(existing.get("extra") or {}), "semantic_review":{
                                "policy_version":POLICY_VERSION,"expected_digest":digest(first),"checks":[]}}
                    for source in candidate.get("sources", []):
                        if source not in existing["sources"]:
                            existing["sources"].append(source)
                    for ref in candidate.get("rule_refs") or []:
                        if ref not in (existing.get("rule_refs") or []):
                            existing["rule_refs"] = (existing.get("rule_refs") or []) + [ref]
                    for item in candidate.get("evidence") or []:
                        if item not in (existing.get("evidence") or []):
                            existing["evidence"] = (existing.get("evidence") or []) + [item]
                    break
            continue
        seen.add(key)
        unique.append(candidate)
    candidates = unique
    _apply_conflict_boundary(candidates, rules)

    # 投影本批成功更新后的有效点，预演也保留未被覆盖的历史维度。
    retained = {p.id: p for p in _active_points(db, requirement_id)}
    written = []
    for candidate in candidates:
        existing = (
            db.query(TestPoint)
            .filter(
                TestPoint.requirement_id == requirement.id,
                TestPoint.fingerprint == candidate["fingerprint"],
                TestPoint.deleted_at.is_(None),
            )
            .populate_existing().first()
        )
        if existing is None:
            stats["inserted"] += 1
            written.append(candidate)
            if not dry_run:
                row = TestPoint(**candidate)
                db.add(row)
                db.flush()
                _link(db, requirement.id, row.id)
            continue
        if is_protected_obj(existing):
            stats["skipped_protected"] += 1
            continue
        if existing.review_status == "needs_review":
            stats["deferred"] += 1
            if existing.stale and all(
                getattr(existing, key) == candidate.get(key)
                for key in ("expected_behavior", "description", "rule_refs", "evidence")
            ):
                retained[existing.id] = existing
                if not dry_run:
                    apply_restore(existing)
            continue
        retained.pop(existing.id, None)
        written.append(candidate)
        stats["updated"] += 1
        if not dry_run:
            existing.title = candidate["title"]
            existing.description = candidate["description"]
            existing.module_name = candidate["module_name"]
            if pasted:
                existing.prompt_version = preparation_rules.LOCAL_VERSION
            existing.expected_behavior = candidate["expected_behavior"]
            existing.priority = candidate["priority"]
            existing.category = candidate["category"]
            existing.evidence = candidate["evidence"]
            existing.rule_refs = candidate["rule_refs"]
            if "semantic_review" in (candidate.get("extra") or {}):
                existing.extra = {**(existing.extra or {}), "semantic_review": candidate["extra"]["semantic_review"]}
            existing.reasoning_type = candidate["reasoning_type"]
            existing.review_status = candidate["review_status"]
            existing.review_reason = candidate["review_reason"]
            merged_sources = list(existing.sources or [])
            for item in candidate.get("sources", []):
                if item not in merged_sources:
                    merged_sources.append(item)
            existing.sources = merged_sources
            existing.version = (existing.version or 1) + 1
            apply_restore(existing)
            _link(db, requirement.id, existing.id)

    effective = [item for item in retained.values() if item.review_status not in ("needs_review", "rejected")]
    effective.extend(row for row in written if row["review_status"] not in ("needs_review", "rejected"))
    unresolved = coverage_plan.unresolved_after_generation(
        plan, valid_rules, effective, evidence_rule_ids=evidence_rule_ids,
        current_evidence_by_rule=current_evidence_by_rule
    )
    stats["coverage_plan"].update(
        resolved_count=max(0, plan["gap_count"] - len(unresolved)),
        unresolved_count=len(unresolved),
        unresolved=unresolved,
    )
    covered_rule_ids = set()
    for item in effective:
        refs = item.get("rule_refs") if isinstance(item, dict) else item.rule_refs
        covered_rule_ids.update(
            ref["rule_id"] for ref in refs or [] if isinstance(ref, dict) and type(ref.get("rule_id")) is int
            and semantic_rule_eligible(item, ref["rule_id"], current_rule=next((r for r in rules if r.id==ref["rule_id"]), None),
            current_evidence=current_evidence_by_rule.get(ref["rule_id"], {}))
        )
    stats["rules_covered"] = len(covered_rule_ids & {r.id for r in rules})
    stats["rules_uncovered"] = len(rules) - stats["rules_covered"]
    # Add a strict semantic view; historical callers keep existing counts.
    by_kind = {"target":0,"current":0,"inferred":0,"clarify":0}
    verified_ids = set()
    historical_ids = set()
    for rule in rules:
        kinds = {clause["kind"] for clause in classify_clauses(rule.description)}
        kind = next(iter(kinds)) if len(kinds) == 1 else "clarify"
        if rows := evidence_by_rule.get(rule.id):
            row_kinds = {row["kind"] for row in rows}
            if row_kinds != {"target"} or not needs_clarification(rule.description):
                kind = next(iter(row_kinds)) if len(row_kinds) == 1 else "clarify"
        by_kind[kind] += 1
        if kind != "target" or rule.needs_confirmation:
            continue
        for item in effective:
            refs = item.get("rule_refs") if isinstance(item, dict) else item.rule_refs
            if not any(isinstance(ref, dict) and type(ref.get("rule_id")) is int and ref["rule_id"]==rule.id for ref in refs or []):
                continue
            meta = (item.get("extra") if isinstance(item, dict) else item.extra) or {}
            if "semantic_review" not in meta:
                historical_ids.add(rule.id)
            elif semantic_rule_eligible(item, rule.id, current_rule=rule,
                                           current_evidence=current_evidence_by_rule.get(rule.id, {})):
                verified_ids.add(rule.id)
    stats["semantic_coverage"] = {"policy_version":POLICY_VERSION, "rule_kinds":by_kind,
        "target_total":by_kind["target"], "verified_design":len(verified_ids),
        "historical_unverified":len(historical_ids-verified_ids),
        "unverified_targets":by_kind["target"]-len(verified_ids)}


    if dry_run:
        db.rollback()
    else:
        db.flush()
        stats["clarifications"].extend(review_refund_points(db, requirement))
        db.commit()
    return stats


def finalize_requirement_testpoint_job(job: AiJob, stats: dict) -> None:
    """R1（复核报告）：需求测试点任务降级语义——LLM 失败且无产出→failed；
    有模板产出但 LLM 失败→partial_succeeded（可见降级）；全成功→succeeded。"""
    produced = int(stats.get("inserted") or 0) + int(stats.get("updated") or 0)
    llm = stats.get("llm") or {}
    status = llm.get("status") or "skipped"
    if status in ("unavailable", "error"):
        if produced == 0:
            job.status = "failed"
            job.error = f"LLM 不可用且无模板测试点产出：{llm.get('error') or '未知错误'}"
        else:
            job.status = "partial_succeeded"
            job.error = f"LLM 不可用/生成失败（{llm.get('error') or ''}），仅产出模板测试点，请人工复核"
    else:
        job.status = "succeeded"
    job.progress = 100
    job.result = stats
    job.finished_at = datetime.utcnow()


def run_requirement_testpoint_job(job_id: int, requirement_id: int) -> None:
    """后台线程执行单需求测试点生成（1 次 LLM 调用），进度/结果写 AiJob 供前端轮询。"""
    from app.core.db import SessionLocal

    db = SessionLocal()
    started = time.monotonic()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        if job_governance.is_cancelled(db, job_id):
            job_governance.mark_cancelled(db, job_id)
            return
        job.progress = 5
        job.heartbeat_at = datetime.utcnow()
        job.result = {"stage": "generating", "done": 0, "total": 1, "elapsed_ms": 0, "eta_ms": None}
        db.commit()
        stats = regenerate_for_requirement(db, requirement_id)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        result = dict(stats)
        result.update({"stage": "done", "done": 1, "total": 1, "elapsed_ms": elapsed_ms, "eta_ms": 0})
        stats = result
        finalize_requirement_testpoint_job(job, stats)
        db.commit()
        # docs/plans/29 阶段 2：自动评测（测试点链硬检查），失败不影响主任务
        try:
            from app.evaluation import service as evaluation_service

            requirement = db.get(Requirement, requirement_id)
            evaluation_service.auto_evaluate_testpoint_chain(
                db,
                project_id=requirement.project_id if requirement is not None else None,
                requirement_id=requirement_id,
                job_id=job_id,
            )
        except Exception:  # noqa: BLE001
            db.rollback()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if job is not None:
            job = db.get(AiJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = str(exc)[:500]
                job.finished_at = datetime.utcnow()
                db.commit()
    finally:
        job_governance.unregister_thread(job_id)
        db.close()
