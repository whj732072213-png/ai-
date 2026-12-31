from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.casegen.scenario import local_outcome
from app.casegen.functional_audit import VAGUE_EXPECTED, audit_batch
from app.requirement import execution_review, preparation_rules, related_checks
from app.requirement.access_claims import access
from app.requirement.source_scope import mask_status
from app.requirement.text_contracts import text_claim
from app.requirement.ambiguity import changed_limit
from app.requirement.semantic_review import POLICY_VERSION, assess_expectation, digest, semantic_rule_eligible, evidence_index, input_digest
from app.requirement.permissions import lacks_permission_outcome, opposite_expected
from app.core import fingerprint
from app.core import jobs as job_governance
from app.core.cache import sha256
from app.core.config import settings
from app.core.conflict import obj_has_unresolved
from app.core.eta import estimate_eta
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.protection import is_protected_obj
from app.core.review import apply_restore
from app.core.prompt import functional_case_prompt, get_prompt_version
from app.models import AiJob, BusinessRule, Evidence, GenerationBatch, Project, Requirement, TestCase, TestCaseVersion, TestPoint

SCENARIO_TYPES = {
    "positive", "negative", "boundary", "state_transition",
    "permission", "idempotency", "recovery",
}

GENERIC_TITLE_PATTERNS = ("测试", "用例", "功能测试", "验证功能")
GENERIC_EXPECTED_PATTERNS = ("成功", "正常", "完成", "通过")

# C2：条件式预期标记（DEF-013）——“若A则X若B则Y”类预期不可作为唯一可观察结果
CONDITIONAL_EXPECTED_MARKERS = ("若", "如果", "或", "可能", "待确认", "需确认", "视情况", "视具体", "取决于", "二者", "二选一", "择一", "反之")

HR_DOMAIN_TERMS = ("人资", "人力资源", "员工", "组织", "考勤", "请假", "加班", "年假", "薪酬", "薪资", "社保", "公积金", "个税", "编制")
PAY_DOMAIN_TERMS = ("支付", "收银台", "退款", "订单", "渠道", "对账", "商户", "优惠", "交易", "结算")
DOMAIN_FORBIDDEN = {
    "hr": ("订单", "商品", "商户", "优惠券", "库存", "物流", "会员", "SKU", "支付单"),
    "pay": ("员工档案", "组织架构", "考勤", "请假", "年假", "薪资核算", "社保", "公积金", "个税"),
}


def _detect_domain(*parts: str) -> str:
    text = " ".join(part for part in parts if part)
    hr_hits = sum(1 for term in HR_DOMAIN_TERMS if term in text)
    pay_hits = sum(1 for term in PAY_DOMAIN_TERMS if term in text)
    if "人资" in text or "人力资源" in text or (hr_hits >= 3 and hr_hits > pay_hits):
        return "hr"
    if "支付" in text or (pay_hits >= 3 and pay_hits > hr_hits):
        return "pay"
    return ""


def _domain_issues(case: FunctionalCase, domain: str, *, verified_quote: str = "") -> list[str]:
    """P2-02：领域守卫仍保留关键词规则，但无来源业务对象只标记为待复核建议，
    不直接认定为领域污染（HR 系统可能存在福利商品、员工订单等合法业务对象，
    单个通用关键词不足以定性；误报由人工复核兜底）。"""
    if domain not in DOMAIN_FORBIDDEN:
        return []
    text = " ".join(
        [
            case.title,
            " ".join(case.steps or []),
            " ".join(case.preconditions or []),
            str(case.test_data or {}),
            case.expected_result or "",
        ]
    )
    hits = [term for term in DOMAIN_FORBIDDEN[domain] if term in text and term not in verified_quote]
    return [f"疑似领域污染，请人工复核：出现来源需求未提及的对象「{term}」" for term in hits]


class FunctionalCase(BaseModel):
    title: str
    scenario_type: str = "positive"
    preconditions: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    test_data: dict = Field(default_factory=dict)
    expected_result: str = ""
    priority: str = "P1"
    needs_confirmation: bool = False
    confirmation_notes: list[str] = Field(default_factory=list)
    # 本用例覆盖的业务规则名（必须是输入「关联业务规则」中的名称，不得编造；未覆盖任何规则写空列表）
    covered_rules: list[str] = Field(default_factory=list)


class FunctionalCaseResult(BaseModel):
    cases: list[FunctionalCase] = Field(default_factory=list)


def _snapshot(case: TestCase) -> dict:
    return {
        "name": case.name,
        "case_type": case.case_type,
        "scenario_type": case.scenario_type,
        "module_name": case.module_name,
        "preconditions": case.preconditions,
        "steps": case.steps,
        "test_data": case.test_data,
        "expected_result": case.expected_result,
        "rule_refs": case.rule_refs,
        "reasoning_type": case.reasoning_type,
        "quality_issues": case.quality_issues,
        "level": case.level,
        "status": case.status,
        "review_reason": case.review_reason,
        "version": case.version,
    }


def _validate_case(case: FunctionalCase, *, verified_quote: str = "") -> list[str]:
    issues: list[str] = []
    title = (case.title or "").strip()
    if not title:
        issues.append("缺少用例标题")
    elif len(title) < 6:
        issues.append("标题过于笼统，缺少具体业务对象与动作")
    elif title.startswith(GENERIC_TITLE_PATTERNS):
        issues.append("标题为泛化测试描述，需包含具体业务动作")
    issues.extend(execution_review.input_warnings(case))
    if execution_review.MISSING_ACTION not in issues and any(len((step or "").strip()) < 4 for step in case.steps):
        issues.append("存在步骤过于空泛，缺少明确操作对象")
    expected = (case.expected_result or "").strip()
    if not expected:
        issues.append("缺少预期结果")
    elif len(expected) <= 3:
        issues.append("预期结果不可验证，需包含具体状态或提示")
    elif re.fullmatch(
        r"(?:系统|操作|执行|处理|返回|测试)*(?:结果|行为)?"
        r"(?:符合预期|与预期一致|一切正常|满足要求|按预期处理|正常响应|正确|[与和](?:需求|原文)(?:描述)?一致)[。.!！]?",
        expected,
    ):
        issues.append(VAGUE_EXPECTED)
    elif expected in GENERIC_EXPECTED_PATTERNS or (
        len(expected) <= 4 and any(word in expected for word in GENERIC_EXPECTED_PATTERNS)
    ):
        issues.append("预期结果仅「成功/正常」类描述，需可观察的具体结果")
    if case.scenario_type not in SCENARIO_TYPES:
        issues.append(f"未知场景类型：{case.scenario_type}")
    # C2：条件式预期门禁——预期含条件分支必须待复核（DEF-013）
    # 「不存在遗漏或重复的情况」是单一否定断言，不能与「成功或失败」混同。
    # 本地设计以整句存证。只有程序从已核对原句生成的单项判定可单独检查分支。
    decision = local_outcome(case.steps) if verified_quote and case.expected_result == verified_quote else ""
    if decision and (claim := access(verified_quote)) and claim.condition:
        # 只去掉已固定、且与单一授权原文相符的前提。后续分支和外部输入仍检查。
        decision = decision.removeprefix(claim.condition + "，")
    assertion = re.sub(r"不存在[^，。；\n]*?或[^，。；\n]*?的情况", lambda m: m[0].replace("或", ""), mask_status(decision or expected))
    if (not decision and case.needs_confirmation and verified_quote and case.expected_result == verified_quote
            and (rule := text_claim(verified_quote)) and rule.kind == "enum"):
        # 两值互斥是一条约束。缺省与空值的关系仍然需确认，不能给外部候选同样的豁免。
        assertion = assertion.replace("二者互斥", "两项互斥").replace("选择一种", "选中一种")
    conditional_marker = next(
        (marker for marker in CONDITIONAL_EXPECTED_MARKERS if marker in assertion),
        None,
    )
    if conditional_marker:
        issues.append(f"预期结果含条件分支（命中「{conditional_marker}」），需改写为唯一可观察的结果")
    if case.needs_confirmation:
        issues.append("用例存在待确认内容，需人工复核")
    return issues


def _generation_context(
    db: Session, point: TestPoint, requirement: Requirement | None, *,
    parsed_quotes: dict[str, tuple[str, ...]] | None = None,
) -> tuple[str, str, str, str, list[dict], list[BusinessRule]]:
    rules = []
    refs = point.rule_refs or []
    if point.requirement_id:
        query = db.query(BusinessRule).filter(
            BusinessRule.requirement_id == point.requirement_id, BusinessRule.stale.is_(False),
            BusinessRule.review_status != "rejected",
        )
        if refs:
            # 有引用却已失效时，不得悄悄扩大到整条需求。历史名称只在没有 ID 时使用。
            ids = {r["rule_id"] for r in refs if isinstance(r, dict) and type(r.get("rule_id")) is int}
            names = {r["name"].strip() for r in refs if isinstance(r, dict)
                     and not r.get("rule_id") and isinstance(r.get("name"), str) and r["name"].strip()}
            query = query.filter(BusinessRule.id.in_(ids) | BusinessRule.name.in_(names))
        rules = query.order_by(BusinessRule.id).all()
    linked_explicit = bool(refs and rules)

    requirement_text = ""
    clarifications_text = ""
    project_name = ""
    if point.project_id:
        project_name = db.query(Project.name).filter(Project.id == point.project_id).scalar() or ""
    if requirement is not None:
        requirement_parts = []
        if project_name:
            requirement_parts.append(f"项目：{project_name}")
        requirement_parts.extend([f"标题：{requirement.title}", f"描述：{requirement.description or ''}"])
        if requirement.preconditions:
            requirement_parts.append("前置条件：" + "；".join(requirement.preconditions))
        if requirement.postconditions:
            requirement_parts.append("后置结果：" + "；".join(requirement.postconditions))
        if requirement.reasoning_type:
            requirement_parts.append(f"依据类型：{requirement.reasoning_type}")
        requirement_text = "\n".join(requirement_parts)
        clarifications = requirement.clarifications or []
        if clarifications:
            clarifications_text = "；".join(str(item) for item in clarifications)
        elif requirement.review_status == "needs_review":
            clarifications_text = "该需求处于待复核状态，存在未确认信息"

    point_parts = [f"标题：{point.title}", f"预期行为：{point.expected_behavior or ''}"]
    if point.description:
        point_parts.append(f"描述：{point.description}")
    if point.preconditions:
        point_parts.append("前置条件：" + "；".join(point.preconditions))
    if point.reasoning_type:
        point_parts.append(f"依据类型：{point.reasoning_type}")
    if not linked_explicit and rules:
        point_parts.append("注意：以下业务规则与该测试点的精确关联待确认，生成时须避免引入无关规则")
    point_text = "\n".join(point_parts)

    rules_text = "\n".join(
        f"- {rule.name}：{rule.description or ''}" + ("（待确认）" if rule.needs_confirmation else "")
        for rule in rules
    ) or "无"

    evidence: list[dict] = []
    if requirement is not None and "semantic_review" in (point.extra or {}):
        from app.testpoint.requirement_rules import _scoped_evidence
        def read_quotes(text):
            if parsed_quotes is None:
                return None
            if text not in parsed_quotes:
                parsed_quotes[text] = tuple(preparation_rules.supported_quotes(text))
            return parsed_quotes[text]

        scoped = _scoped_evidence(db, requirement, rules, read_quotes=read_quotes)
        evidence = [dict(row, rule_id=rid) for rid, rows in scoped.items() for row in rows]
        return requirement_text, rules_text, point_text, clarifications_text, evidence, rules
    for rule in rules:
        rows = (
            db.query(Evidence)
            .filter(Evidence.target_type == "business_rule", Evidence.target_id == rule.id,
                    Evidence.document_id == requirement.document_id if requirement is not None else True,
                    Evidence.document_version_id == requirement.document_version_id if requirement is not None else True,
                    Evidence.project_id == point.project_id)
            .all()
        )
        for item in rows:
            evidence.append({"rule_id": rule.id, "quote": item.quote, "section": item.section or "", "evidence_id": item.id})

    return requirement_text, rules_text, point_text, clarifications_text, evidence, rules


def _case_check(point, rule, evidence, expected):
    quotes = [e for e in evidence if e.get("rule_id") == rule.id]
    linked = ((point.extra or {}).get("semantic_review") or {}).get("checks") or []
    ids = {item.get("evidence_id") for item in linked if isinstance(item, dict) and item.get("rule_id") == rule.id}
    matches = [row for row in quotes if row["evidence_id"] in ids]
    quote = matches[0] if len(matches) == 1 else {}
    verified = semantic_rule_eligible(point, rule.id, current_rule=rule, current_evidence=evidence_index(quotes))
    check = assess_expectation(rule.description, quote.get("quote", ""), expected, {
        "link_valid": verified, "evidence_verified": bool(quote), "evidence_kind": quote.get("kind"),
        "scope_digest": quote.get("scope_digest"), "description": point.description,
    })
    check.update(rule_id=rule.id, analysis_revision=rule.analysis_revision, source_digest=digest(rule.description),
                 evidence_id=quote.get("evidence_id"))
    return check


def recheck_manual_expectation(db, case):
    """An explicit correction may fix a verdict, but must never rebind its source."""
    meta = (case.meta or {}).get("semantic_review")
    if not isinstance(meta, dict) or meta.get("policy_version") != POLICY_VERSION:
        return
    checks = meta.get("checks") or []
    if len(checks) != 1 or not isinstance(checks[0], dict):
        return
    point = db.get(TestPoint, case.test_point_id)
    req = db.get(Requirement, case.requirement_id) if case.requirement_id else None
    if not point or not req or point.requirement_id != req.id or _point_skip_info(point, req):
        return
    context = _generation_context(db, point, req)
    if not _context_verified(point, context):
        return
    rule = context[5][0]
    check = _case_check(point, rule, context[4], case.expected_result)
    if any(check.get(k) != checks[0].get(k) for k in (
        "rule_id", "analysis_revision", "source_digest", "evidence_id", "evidence_digest", "scope_digest",
    )):
        return
    case.meta = {**case.meta, "semantic_review": {**meta, "expected_digest": digest(case.expected_result),
                                                "input_digest": input_digest(case), "checks": [check]}}
    issue = f"规则「{rule.name}」最终预期未通过语义核验"
    issues = [msg for msg in case.quality_issues or [] if msg not in (issue, *execution_review.RECHECK_MESSAGES)]
    issues.extend(execution_review.input_warnings(case))
    issues.extend(execution_review.source_warnings(case, rule.description))
    case.quality_issues = issues if check["eligible"] else [*issues, issue]


def _case_row(
    point: TestPoint,
    case: FunctionalCase,
    rules: list[BusinessRule],
    evidence: list[dict],
    *,
    batch_id: int = 0,
    requirement_text: str = "",
    covered_rule_ids: set[int] | None = None,
    verified_quote: str = "",
) -> dict:
    # A2：rule_refs 与 covered_rules 同源——用例覆盖了哪些规则就写哪些 rule_id；
    # docs/plans/17 阶段一：LLM 未给出 covered_rules（空）时保持空关联，不得兜底全关联（虚假覆盖）。
    if covered_rule_ids:
        refs = [
            {"rule_id": rule.id, "name": rule.name, "explicit": bool(rule.is_explicit) and not rule.needs_confirmation}
            for rule in rules
            if rule.id in covered_rule_ids
        ]
    else:
        refs = []
    reasoning = "explicit" if refs and not case.needs_confirmation else "inferred" if not case.needs_confirmation else "unknown"
    quality_issues = _validate_case(case, verified_quote=verified_quote)
    domain = _detect_domain(requirement_text, point.title, point.module_name or "")
    quality_issues.extend(_domain_issues(case, domain, verified_quote=verified_quote))
    if any(not ref["explicit"] for ref in refs):
        reasoning = "inferred" if reasoning == "explicit" else reasoning
        quality_issues.append("关联了推断或待确认规则，请先确认来源")
    for rule in rules:
        if rule.id not in (covered_rule_ids or ()):
            continue
        if len(covered_rule_ids) == 1:
            quality_issues.extend(execution_review.source_warnings(case, rule.description))
        if changed_limit(case.expected_result, rule.description):
            quality_issues.append(f"预期与规则「{rule.name}」的阈值、单位或是否含等号不一致，请核对原文")
            reasoning = "inferred" if reasoning == "explicit" else reasoning
        if opposite_expected(case.expected_result, rule.description):
            quality_issues.append(f"预期与规则「{rule.name}」的允许/禁止方向相反，请核对场景条件")
        elif not quality_issues and lacks_permission_outcome(case.expected_result, rule.description):
            quality_issues.append(f"预期未体现规则「{rule.name}」的动作或权限结果，请确认关联")
    semantic = None
    point_meta = (getattr(point, "extra", None) or {}).get("semantic_review")
    if point_meta is not None:
        checks = []
        for rule in rules:
            if rule.id not in (covered_rule_ids or ()):
                continue
            check = _case_check(point, rule, evidence, case.expected_result)
            checks.append(check)
            if not check["eligible"]:
                quality_issues.append(f"规则「{rule.name}」最终预期未通过语义核验")
        if not checks:
            quality_issues.append("最终用例缺少可核验规则关联")
        semantic={"policy_version":POLICY_VERSION, "input_digest": input_digest(case),
                  "expected_digest":digest(case.expected_result), "checks":checks}
        if verified_quote and case.expected_result == verified_quote and local_outcome(case.steps):
            semantic["local_input_digest"] = semantic["input_digest"]
    if case.needs_confirmation:
        quality_issues.extend(case.confirmation_notes or ["存在待确认内容"])
    scenario_type = case.scenario_type if case.scenario_type in SCENARIO_TYPES else "positive"
    data_keys = sorted(case.test_data.keys())
    scenario_key = fingerprint.build(
        {
            "kind": "case_functional",
            "point": point.id,
            "scenario_type": scenario_type,
            "title": fingerprint.normalize_title(case.title),
            "data_keys": data_keys,
        }
    )
    return {
        "test_point_id": point.id,
        "name": case.title.strip(),
        "request": {},
        "assertions": [],
        "level": case.priority if case.priority in {"P0", "P1", "P2", "P3"} else "P1",
        "status": "needs_review" if quality_issues else "draft",
        "review_reason": "quality_issues" if quality_issues else None,
        "prompt_version": get_prompt_version() or "",
        "source_ref": "functional",
        "case_type": "functional",
        "project_id": point.project_id,
        "requirement_id": point.requirement_id,
        "module_name": point.module_name or "",
        "preconditions": case.preconditions,
        "steps": case.steps,
        "test_data": case.test_data,
        "expected_result": case.expected_result,
        "rule_refs": refs,
        "scenario_type": scenario_type,
        "quality_issues": quality_issues,
        **({"meta":{"semantic_review":semantic}} if semantic is not None else {}),
        "reasoning_type": reasoning,
        "evidence": [
            {"quote": item["quote"], "section": item["section"]} for item in evidence
            if item.get("rule_id") in (covered_rule_ids or set())
        ],
        "fingerprint": scenario_key,
        "batch_id": batch_id,
    }


def _point_skip_info(point: TestPoint, requirement: Requirement | None = None) -> dict | None:
    if requirement is not None and requirement.review_status in ("needs_review", "rejected"):
        return {"status": "skipped", "error_code": "requirement_unreviewed",
                "safe_message": "关联需求待复核或已驳回，请先处理需求", "retryable": False}
    if obj_has_unresolved(point) or (
        requirement is not None
        and (requirement.stale or requirement.deleted_at is not None or obj_has_unresolved(requirement))
    ):
        return {"status": "skipped", "error_code": "upstream_invalid",
                "safe_message": "测试点或关联需求已失效或存在未解决冲突，请先复核", "retryable": False}
    if point.review_status == "rejected":
        return {"status": "skipped", "error_code": "point_rejected", "safe_message": "测试点已驳回，不允许生成用例", "retryable": False}
    if point.stale:
        return {"status": "skipped", "error_code": "point_stale", "safe_message": "测试点已过期，请先重新分析", "retryable": False}
    if preparation_rules.is_pasted(requirement) and (
        requirement.review_status != "approved" or "semantic_review" not in (point.extra or {})
        or point.project_id != requirement.project_id
    ):
        return {"status": "skipped", "error_code": "point_semantic_unverified",
                "safe_message": "请先核对准备单原文、审核需求并按当前规则生成测试点。", "retryable": False}
    if point.reasoning_type == "unknown":
        return {
            "status": "skipped",
            "error_code": "point_unknown",
            "safe_message": "测试点依据信息不足（unknown），请补充确认后再生成用例",
            "retryable": False,
        }
    if "semantic_review" in (getattr(point, "extra", None) or {}):
        ids = [r.get("rule_id") for r in point.rule_refs or [] if isinstance(r,dict) and type(r.get("rule_id")) is int]
        if len(ids) != 1 or len(point.rule_refs) != 1 or not semantic_rule_eligible(point, ids[0]):
            return {"status":"skipped","error_code":"point_semantic_unverified",
                    "safe_message":"测试点的业务预期或证据未通过语义核验","retryable":False}
    if point.review_status == "needs_review":
        return {"status": "skipped", "error_code": "point_needs_review", "safe_message": "测试点待复核，不允许正式生成", "retryable": False}
    return None


def _llm_generate_for_point(
    context: tuple,
    point: TestPoint,
    *,
    batch_id: int = 0,
) -> tuple[list[dict], dict]:
    """worker 纯函数：不持有数据库 Session（上下文已由主线程预取）。"""
    requirement_text, rules_text, point_text, clarifications_text, evidence, rules = context
    system, user = functional_case_prompt(requirement_text, rules_text, point_text, clarifications_text)
    # 缓存键必须含 prompt 内容指纹：需求/规则/测试点内容更新（同 id）后不得命中旧缓存
    content_fp = sha256(user)[:12]
    try:
        result, _ = call_structured(
            system, user, FunctionalCaseResult, operation_id=f"functional_case_v3:{content_fp}:{point.id}", task_type="functional_case"
        )
    except LLMUnavailableError:
        return [], {
            "status": "unavailable",
            "error_code": "llm_unavailable",
            "safe_message": "模型未配置或不可用，请检查 AI 配置",
            "retryable": False,
        }
    except LLMGenerationError:
        return [], {
            "status": "error",
            "error_code": "llm_invalid_output",
            "safe_message": "模型输出结构校验失败，可重试",
            "retryable": True,
        }

    return _checked_cases(context, point, result, batch_id=batch_id)


def _checked_cases(
    context: tuple, point: TestPoint, result: FunctionalCaseResult, *, batch_id: int = 0,
    assistant: bool = False, verified_quote: str = "",
) -> tuple[list[dict], dict]:
    # Both entry points resolve names and run the same evidence and quality checks.
    requirement_text, _, _, _, evidence, rules = context
    rows: list[dict] = []
    scenarios: dict[str, dict] = {}
    by_name: dict[str, list[int]] = {}
    for rule in rules:
        if rule.name.strip():
            by_name.setdefault(rule.name.strip(), []).append(rule.id)
    current_ids = {rule.id for rule in rules}
    unconfirmed = {rule.id for rule in rules if rule.needs_confirmation}

    def resolved(ref):
        if not isinstance(ref, dict):
            return False
        rid = ref.get("rule_id")
        if rid is not None:
            return type(rid) is int and rid in current_ids
        name = ref.get("name")
        return isinstance(name, str) and len(by_name.get(name.strip(), [])) == 1

    missing_refs = any(not resolved(ref) for ref in point.rule_refs or [])
    for case in result.cases:
        # covered_rules（LLM 名称列表）→ rule_id 集合（A2：与 rule_refs 同源，精确名称匹配）
        names = {name.strip() for name in case.covered_rules if name.strip()}
        covered_ids = {by_name[name][0] for name in names if len(by_name.get(name, [])) == 1}
        row = _case_row(
            point,
            case,
            rules,
            evidence,
            batch_id=batch_id,
            requirement_text=requirement_text,
            covered_rule_ids=covered_ids,
            verified_quote=verified_quote,
        )
        if any(len(by_name.get(name, [])) != 1 for name in names) or missing_refs:
            row["status"] = "needs_review"
            row["review_reason"] = row["review_reason"] or "quality_issues"
            row["quality_issues"].append("规则名称不存在、重名或关联已失效，请确认对应规则")
        if not case.steps or not (case.expected_result or "").strip():
            row["status"] = "needs_review"
            row["review_reason"] = "incomplete"
        # 未指明关联时保守复核。明确只关联有效规则时，不受上下文中其他未知规则影响。
        if unconfirmed and (not covered_ids or unconfirmed & covered_ids):
            if row.get("reasoning_type") == "explicit":
                row["reasoning_type"] = "inferred"
            if row.get("status") != "needs_review":
                row["status"] = "needs_review"
                row["review_reason"] = row.get("review_reason") or "unconfirmed_rule"
        if assistant:
            row["status"] = "needs_review"
            row["review_reason"] = row["review_reason"] or "assistant_delivery"
            checks = (row.get("meta") or {}).get("semantic_review", {}).get("checks", [])
            # A verified quote does not imply the same for a proposed consequence.
            if case.needs_confirmation:
                row["review_reason"] = "assistant_question"
                row.setdefault("meta", {})["assistant_question"] = "\n".join(case.confirmation_notes)
            elif row["quality_issues"] or not checks or not all(c["eligible"] for c in checks):
                if row["reasoning_type"] == "explicit":
                    row["reasoning_type"] = "inferred"
                if (checks and all(c["verdict"] == "uncertain" for c in checks)
                        and all("最终预期未通过语义核验" in q for q in row["quality_issues"])):
                    row["review_reason"] = "assistant_scope"
            row["prompt_version"] = "assistant-v1"
        # 同点同指纹无法保存为两条。完全重复仅取一次，内容相互覆盖则整点退回复核。
        previous = scenarios.get(row["fingerprint"])
        if previous is not None:
            if previous != row:
                return [], {
                    "status": "error", "error_code": "scenario_collision",
                    "safe_message": "同一场景生成了不同内容，已停止写入该测试点，请区分场景条件或核对预期",
                    "retryable": False,
                }
            continue
        scenarios[row["fingerprint"]] = row
        rows.append(row)
    return rows, {"status": "ok", "error_code": "", "safe_message": "", "retryable": True}


def _context_verified(point, context):
    if "semantic_review" not in (point.extra or {}):
        return True
    # _point_skip_info already validates the single rule reference.
    rule_id = point.rule_refs[0]["rule_id"]
    rules = context[5]
    return (len(rules) == 1 and rules[0].id == rule_id and semantic_rule_eligible(
        point, rule_id, current_rule=rules[0], current_evidence=evidence_index(context[4])))


def _local_for_point(context: tuple, point: TestPoint, *, source: str, batch_id: int = 0, joint=None):
    """仅在原文、唯一规则、有效证据与点的预期均一致时生成。仍走统一质量检查。"""
    from app.casegen.preparation_cases import designs, display_title

    evidence, rules = context[4:6]
    if (len(rules) != 1 or len(evidence) != 1 or evidence[0].get("kind") != "target"
            or not (rules[0].description == evidence[0]["quote"] == point.expected_behavior)):
        return [], {"status": "skipped", "error_code": "point_semantic_unverified",
                    "safe_message": "本地起草需要一致的规则原文，当前预期已调整，请先核对依据。", "retryable": False}
    quote = evidence[0]["quote"]
    # 沿用原场景身份，避免标题改进导致已有已审用例在重跑时多出一份草稿。
    options = {"joint": joint} if joint is not None else {}
    result = FunctionalCaseResult(cases=designs(quote, rules[0].name, source=source, **options))
    # 只对当前核对过的原句去重，不能拿项目名或生成内容给新对象背书。
    rows, info = _checked_cases(context, point, result, batch_id=batch_id, verified_quote=evidence[0]["quote"])
    for row in rows:
        row["name"] = display_title(row["name"], quote)
        row["prompt_version"] = preparation_rules.LOCAL_VERSION
        row["review_reason"] = row["review_reason"] or "preparation_local"
        row["status"] = "needs_review"
    return rows, info


def generate_for_point(db: Session, point: TestPoint, *, batch_id: int = 0) -> tuple[list[dict], dict]:
    """单点同步生成（兼容既有调用方与测试）：拦截 → 预取上下文 → LLM 生成。"""
    requirement = db.get(Requirement, point.requirement_id) if point.requirement_id else None
    skip = _point_skip_info(point, requirement)
    if skip is not None:
        return [], skip
    context = _generation_context(db, point, requirement)
    if not _context_verified(point, context):
        return [], {"status":"skipped", "error_code":"point_semantic_unverified",
                    "safe_message":"规则修订或来源证据已发生变化，请先核对", "retryable":False}
    if preparation_rules.is_pasted(requirement):
        return _local_for_point(context, point, source=requirement.description, batch_id=batch_id)
    return _llm_generate_for_point(context, point, batch_id=batch_id)


def _source_snapshot(point: TestPoint, requirement: Requirement | None, context: tuple) -> tuple:
    # 只保留值，不能持有会随 Session 刷新的规则实例。
    return (
        point.version, point.project_id, point.requirement_id, point.rule_refs, (point.extra or {}).get("semantic_review"),
        requirement.review_status if requirement else None,
        requirement.document_version_id if requirement else None,
        *context[:5], tuple((rule.id, rule.is_explicit, rule.needs_confirmation, rule.analysis_revision, rule.superseded_by, rule.project_id) for rule in context[5]),
    )


class LocalGroupChanged(ValueError):
    """整组初次起草缺少来源、生成失败或与预演不一致。"""


def generate_cases_for_points(
    db: Session,
    point_ids: list[int],
    *,
    dry_run: bool = False,
    progress_cb: Callable[[int, int], None] | None = None,
    job_id: int | None = None,
    assistant_results: dict[int, FunctionalCaseResult] | None = None,
    local_group: dict[int, int] | None = None,
) -> dict:
    # Local structured delivery is create-only, without a network fallback.
    if assistant_results is not None:
        if (not point_ids or len(point_ids) != len(assistant_results) or set(point_ids) != set(assistant_results)
                or any(not isinstance(v, FunctionalCaseResult) or not v.cases for v in assistant_results.values())
                or db.query(TestCase.id).filter(TestCase.test_point_id.in_(point_ids)).first()):
            raise ValueError("编码助手仅可为本次新测试点整组提交用例草稿")
    stats = {
        "inserted": 0,
        "updated": 0,
        "skipped_protected": 0,
        "deferred": 0,
        "skipped_by_status": 0,
        "failed": 0,
        "errors": [],
        "rules_total": 0,
        "rules_covered": 0,
        "uncovered_rules": [],
        "dry_run": dry_run,
    }
    points = (
        db.query(TestPoint)
        .filter(TestPoint.id.in_(point_ids), TestPoint.deleted_at.is_(None))
        .order_by(TestPoint.id)
        .all()
    )
    if assistant_results is not None and len(points) != len(assistant_results):
        raise ValueError("存在不可用的测试点")
    total = len(points)
    if progress_cb is not None:
        progress_cb(0, total)

    # 第一遍（主线程）：状态拦截 + 预取上下文（DB 读在 worker 之外，worker 不共享 Session）
    pending: list[tuple[TestPoint, tuple]] = []
    inputs = {}
    local_sources: dict[int, tuple[int, str]] = {}
    comparisons = {}
    parsed_quotes: dict[str, tuple[str, ...]] = {}
    for point in points:
        requirement = db.get(Requirement, point.requirement_id) if point.requirement_id else None
        skip = _point_skip_info(point, requirement)
        if skip is not None:
            stats["failed" if skip.get("status") in ("unavailable", "error") else "skipped_by_status"] += 1
            stats["errors"].append(
                {
                    "point_id": point.id,
                    "status": skip.get("status"),
                    "error_code": skip.get("error_code"),
                    "message": skip.get("safe_message"),
                    "retryable": skip.get("retryable"),
                }
            )
            continue
        context = _generation_context(db, point, requirement, parsed_quotes=parsed_quotes)
        if not _context_verified(point, context):
            stats["skipped_by_status"] += 1
            stats["errors"].append({"point_id":point.id, "status":"skipped", "error_code":"point_semantic_unverified",
                                    "message":"规则修订或来源证据已发生变化，请先核对", "retryable":False})
            continue
        if preparation_rules.is_pasted(requirement):
            source = requirement.description
            key = (requirement.id, source)
            local_sources[point.id] = key
            if key not in comparisons:
                # 同一原文可能在旧版按整句审核。解析可以复用，已保存的分组归属于各自的需求。
                verified = preparation_rules.saved_quotes(requirement, supported=parsed_quotes.get(source))
                comparisons[key] = related_checks.for_source(source, verified=verified)
        pending.append((point, context))
        inputs[point.id] = _source_snapshot(point, requirement, context)

    if local_group is not None and (
        not local_group or set(local_group) != set(point_ids) or set(local_sources) != set(local_group)
        or len(pending) != len(local_group) or assistant_results is not None or dry_run
        or db.query(TestCase.id).filter(TestCase.test_point_id.in_(point_ids)).first()
    ):
        raise LocalGroupChanged()
    if local_sources:
        stats["local_points"] = len(local_sources)
    # 生成工作线程共享队列，本机模板与已配置的模型分别派发。
    workers = max(1, min(int(settings.analyze_concurrency or 1), 8))
    window = workers * 2
    results_by_point: dict[int, list[dict]] = {}
    done = 0
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        pending_iter = iter(pending)
        futures: dict = {}

        def submit(point: TestPoint, context: tuple):
            if assistant_results is not None:
                return executor.submit(_checked_cases, context, point, assistant_results[point.id], assistant=True)
            if point.id in local_sources:
                key = local_sources[point.id]
                return executor.submit(_local_for_point, context, point, source=key[1], joint=comparisons[key])
            return executor.submit(_llm_generate_for_point, context, point, batch_id=0)

        for point, context in pending_iter:
            futures[submit(point, context)] = point
            if len(futures) >= window:
                break
        while futures:
            for future in as_completed(tuple(futures)):
                point = futures.pop(future)
                try:
                    rows, info = future.result()
                except Exception as exc:  # noqa: BLE001
                    rows, info = [], {
                        "status": "error",
                        "error_code": "unexpected",
                        "safe_message": str(exc)[:200],
                        "retryable": True,
                    }
                done += 1
                if progress_cb is not None:
                    progress_cb(done, total)
                if info.get("status") != "ok":
                    stats["failed" if info.get("status") in ("unavailable", "error", "unexpected") else "skipped_by_status"] += 1
                    stats["errors"].append(
                        {
                            "point_id": point.id,
                            "status": info.get("status"),
                            "error_code": info.get("error_code"),
                            "message": info.get("safe_message"),
                            "retryable": info.get("retryable"),
                        }
                    )
                elif not rows:
                    stats["failed"] += 1
                    stats["errors"].append(
                        {"point_id": point.id, "status": "error", "error_code": "no_cases", "message": "模型未返回有效用例", "retryable": True}
                    )
                else:
                    results_by_point[point.id] = rows
                # 无论成功还是失败，都必须补充提交下一个待处理测试点，
                # 否则窗口内失败会导致后续任务提交减少、测试点被静默遗漏
                try:
                    next_point, next_context = next(pending_iter)
                except StopIteration:
                    continue
                futures[submit(next_point, next_context)] = next_point
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    if local_group is not None and {pid: len(rows) for pid, rows in results_by_point.items()} != local_group:
        raise LocalGroupChanged()

    # SQLite 同时只允许一个写事务。等所有模型线程写完日志、缓存，再分配批次。
    # 批次与用例放在同一事务中，取消或失败时不会遗留 running 批次。
    batch = None
    if not dry_run:
        batch = GenerationBatch(job_id=job_id, source="functional_case", status="running")
        db.add(batch)
        db.flush()

        # 等待期间可能发生编辑、失效、软删或冲突。取得写锁后重读，再决定能否落库。
        db.expire_all()

    # 先确定可写范围，再审计草稿。失败测试点的有效规则也要保留在分母中。
    scopes = {}
    plans = []
    for point, context in pending:
        rows = results_by_point.get(point.id, [])
        scopes[point.id] = {r.id: r.name for r in context[5] if not r.needs_confirmation}
        if not rows:
            continue
        if not dry_run:
            current = db.get(Requirement, point.requirement_id) if point.requirement_id else None
            invalid = (
                point.deleted_at is not None
                or _point_skip_info(point, current) is not None
                or (point.requirement_id is not None and current is None)
            )
            if not invalid:
                context = _generation_context(db, point, current, parsed_quotes=parsed_quotes)
            if invalid or inputs[point.id] != _source_snapshot(point, current, context):
                stats["failed"] += 1
                stats["errors"].append({
                    "point_id": point.id, "status": "error", "error_code": "source_changed",
                    "message": "生成期间需求或测试点已变化，未保存旧结果，请核实后重新生成", "retryable": False,
                })
                continue
        for row in rows:
            if batch is not None:
                row["batch_id"] = batch.id
            existing = (
                db.query(TestCase)
                .filter(
                    TestCase.test_point_id == point.id,
                    TestCase.fingerprint == row["fingerprint"],
                    TestCase.deleted_at.is_(None),
                )
                .first()
            )
            if existing is not None and is_protected_obj(existing):
                stats["skipped_protected"] += 1
                continue
            if existing is not None and existing.status == "needs_review":
                stats["deferred"] += 1
                # 同指纹仅表示同一场景，不能用新稿的命中给旧断言解除失效。
                if not dry_run and existing.stale and all(
                    getattr(existing, key) == row[key] for key in
                    ("preconditions", "steps", "test_data", "expected_result", "rule_refs", "evidence")
                ):
                    apply_restore(existing)
                continue
            plans.append((row, existing))

    stats.update(audit_batch(scopes, [row for row, _ in plans]))
    for row, existing in plans:
        local = row["test_point_id"] in local_sources
        if existing is None:
            stats["inserted"] += 1
            if not dry_run:
                case = TestCase(**row)
                case.version = 1
                db.add(case)
                db.flush()
                db.add(
                    TestCaseVersion(
                        case_id=case.id,
                        version=1,
                        snapshot=_snapshot(case),
                        change_source="local" if local else "ai",
                        reason=("preparation_local" if local else
                                "functional_generated" if assistant_results is None else "assistant_delivery"),
                    )
                )
            continue
        stats["updated"] += 1
        if not dry_run:
            existing.batch_id = row["batch_id"]
            if local:
                existing.prompt_version = row["prompt_version"]
            existing.name = row["name"]
            existing.preconditions = row["preconditions"]
            existing.steps = row["steps"]
            existing.test_data = row["test_data"]
            existing.expected_result = row["expected_result"]
            existing.level = row["level"]
            # 再生成也经过质量/覆盖门禁；内容更新时同步保存本轮复核状态。
            existing.status = row["status"]
            existing.review_reason = row["review_reason"]
            existing.requirement_id = row["requirement_id"]
            existing.module_name = row["module_name"]
            existing.rule_refs = row["rule_refs"]
            existing.scenario_type = row["scenario_type"]
            if "semantic_review" in (row.get("meta") or {}):
                existing.meta = {**(existing.meta or {}), "semantic_review":row["meta"]["semantic_review"]}
            existing.quality_issues = row["quality_issues"]
            existing.reasoning_type = row["reasoning_type"]
            existing.evidence = row["evidence"]
            existing.version = (existing.version or 1) + 1
            apply_restore(existing)
            db.flush()
            db.add(
                TestCaseVersion(
                    case_id=existing.id,
                    version=existing.version,
                    snapshot=_snapshot(existing),
                    change_source="local" if local else "ai",
                    reason="preparation_local" if local else "functional_regenerated",
                )
            )

    if local_group is not None and (
        stats["errors"] or stats["updated"] or stats["inserted"] != sum(local_group.values())
    ):
        raise LocalGroupChanged()
    if dry_run:
        db.rollback()
    else:
        if batch is not None:
            batch.status = "completed"
            batch.finished_at = datetime.utcnow()
        db.commit()
    return stats


def finalize_generation_job(job: AiJob, stats: dict) -> None:
    produced = int(stats.get("inserted") or 0) + int(stats.get("updated") or 0)
    failed = int(stats.get("failed") or 0)
    if failed > 0 and produced == 0:
        job.status = "failed"
        job.error = "; ".join(
            item.get("message") or item.get("error_code") or "生成失败"
            for item in (stats.get("errors") or [])[:3]
        ) or "全部生成失败"
    elif failed > 0:
        job.status = "partial_succeeded"
    else:
        job.status = "succeeded"
    job.progress = 100
    job.result = stats
    job.finished_at = datetime.utcnow()


def run_generation_job(job_id: int, point_ids: list[int]) -> None:
    from app.core.db import SessionLocal

    db = SessionLocal()
    started = time.monotonic()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        total = (
            db.query(TestPoint)
            .filter(TestPoint.id.in_(point_ids), TestPoint.deleted_at.is_(None))
        .order_by(TestPoint.id)
            .count()
        )

        def progress(done: int, phase_total: int) -> None:
            # v1.2 T1-4/T1-5：协作式取消（条目边界检查）+ 独立心跳
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            elapsed_ms = int((time.monotonic() - started) * 1000)
            job.heartbeat_at = datetime.utcnow()
            job.progress = max(0, min(99, int(done * 99 / max(1, phase_total))))
            job.result = {
                "stage": "generating",
                "done": done,
                "total": phase_total,
                "elapsed_ms": elapsed_ms,
                "avg_chunk_ms": int(elapsed_ms / done) if done > 0 else None,
                "eta_ms": estimate_eta(elapsed_ms, done, phase_total, "generating"),
            }
            db.commit()

        stats = generate_cases_for_points(db, point_ids, progress_cb=progress, job_id=job_id)
        finalize_generation_job(job, stats)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        result = dict(stats)
        result["stage"] = "done"
        result["done"] = total
        result["total"] = total
        result["elapsed_ms"] = elapsed_ms
        result["eta_ms"] = 0
        job.result = result
        db.commit()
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
