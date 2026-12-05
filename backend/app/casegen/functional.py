from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core import jobs as job_governance
from app.core.cache import sha256
from app.core.config import settings
from app.core.eta import estimate_eta
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import functional_case_prompt, get_prompt_version
from app.models import AiJob, BusinessRule, Evidence, GenerationBatch, Project, Requirement, TestCase, TestCaseVersion, TestPoint

PROTECTED_STATUSES = {"approved", "rejected"}

SCENARIO_TYPES = {
    "positive", "negative", "boundary", "state_transition",
    "permission", "idempotency", "recovery",
}

GENERIC_TITLE_PATTERNS = ("测试", "用例", "功能测试", "验证功能")
GENERIC_EXPECTED_PATTERNS = ("成功", "正常", "完成", "通过")

# C2：条件式预期标记（DEF-013）——“若A则X若B则Y”类预期不可作为唯一可观察结果
CONDITIONAL_EXPECTED_MARKERS = ("若", "如果", "或", "可能", "待确认", "需确认", "视", "取决于", "二者", "二选一", "择一", "反之")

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


def _domain_issues(case: FunctionalCase, domain: str) -> list[str]:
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
    hits = [term for term in DOMAIN_FORBIDDEN[domain] if term in text]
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
        "preconditions": case.preconditions,
        "steps": case.steps,
        "test_data": case.test_data,
        "expected_result": case.expected_result,
        "rule_refs": case.rule_refs,
        "reasoning_type": case.reasoning_type,
        "quality_issues": case.quality_issues,
        "level": case.level,
        "status": case.status,
        "version": case.version,
    }


def _validate_case(case: FunctionalCase) -> list[str]:
    issues: list[str] = []
    title = (case.title or "").strip()
    if not title:
        issues.append("缺少用例标题")
    elif len(title) < 6:
        issues.append("标题过于笼统，缺少具体业务对象与动作")
    elif title.startswith(GENERIC_TITLE_PATTERNS):
        issues.append("标题为泛化测试描述，需包含具体业务动作")
    if not case.steps or not any((step or "").strip() for step in case.steps):
        issues.append("测试步骤为空")
    elif any(len((step or "").strip()) < 4 for step in case.steps):
        issues.append("存在步骤过于空泛，缺少明确操作对象")
    expected = (case.expected_result or "").strip()
    if not expected:
        issues.append("缺少预期结果")
    elif len(expected) <= 3:
        issues.append("预期结果不可验证，需包含具体状态或提示")
    elif expected in GENERIC_EXPECTED_PATTERNS or (
        len(expected) <= 4 and any(word in expected for word in GENERIC_EXPECTED_PATTERNS)
    ):
        issues.append("预期结果仅「成功/正常」类描述，需可观察的具体结果")
    if case.scenario_type not in SCENARIO_TYPES:
        issues.append(f"未知场景类型：{case.scenario_type}")
    # C2：条件式预期门禁——预期含条件分支必须待复核（DEF-013）
    conditional_marker = next(
        (marker for marker in CONDITIONAL_EXPECTED_MARKERS if marker in expected),
        None,
    )
    if conditional_marker:
        issues.append(f"预期结果含条件分支（命中「{conditional_marker}」），需改写为唯一可观察的结果")
    if case.needs_confirmation:
        issues.append("用例存在待确认内容，需人工复核")
    return issues


def _generation_context(
    db: Session, point: TestPoint, requirement: Requirement | None
) -> tuple[str, str, str, str, list[dict], list[BusinessRule]]:
    rules: list[BusinessRule] = []
    refs = point.rule_refs or []
    rule_ids = [ref.get("rule_id") for ref in refs if isinstance(ref.get("rule_id"), int)]
    if rule_ids:
        rules = db.query(BusinessRule).filter(BusinessRule.id.in_(rule_ids), BusinessRule.stale.is_(False)).all()
        linked_explicit = bool(rules)
    else:
        linked_explicit = False
    if not rules and point.requirement_id:
        rules = (
            db.query(BusinessRule)
            .filter(BusinessRule.requirement_id == point.requirement_id, BusinessRule.stale.is_(False))
            .all()
        )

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
    for rule in rules:
        rows = (
            db.query(Evidence)
            .filter(Evidence.target_type == "business_rule", Evidence.target_id == rule.id)
            .all()
        )
        for item in rows:
            evidence.append({"quote": item.quote, "section": item.section or ""})

    return requirement_text, rules_text, point_text, clarifications_text, evidence, rules


def _case_row(
    point: TestPoint,
    case: FunctionalCase,
    rules: list[BusinessRule],
    evidence: list[dict],
    *,
    batch_id: int = 0,
    requirement_text: str = "",
    covered_rule_ids: set[int] | None = None,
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
    quality_issues = _validate_case(case)
    domain = _detect_domain(requirement_text, point.title, point.module_name or "")
    quality_issues.extend(_domain_issues(case, domain))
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
        "reasoning_type": reasoning,
        "evidence": evidence,
        "fingerprint": scenario_key,
        "batch_id": batch_id,
    }


def _point_skip_info(point: TestPoint) -> dict | None:
    if point.review_status == "rejected":
        return {"status": "skipped", "error_code": "point_rejected", "safe_message": "测试点已驳回，不允许生成用例", "retryable": False}
    if point.stale:
        return {"status": "skipped", "error_code": "point_stale", "safe_message": "测试点已过期，请先重新分析", "retryable": False}
    if point.reasoning_type == "unknown":
        return {
            "status": "skipped",
            "error_code": "point_unknown",
            "safe_message": "测试点依据信息不足（unknown），请补充确认后再生成用例",
            "retryable": False,
        }
    if point.review_status == "needs_review":
        return {"status": "skipped", "error_code": "point_needs_review", "safe_message": "测试点待复核，不允许正式生成", "retryable": False}
    return None


def _llm_generate_for_point(
    context: tuple,
    point: TestPoint,
    *,
    batch_id: int = 0,
) -> tuple[list[dict], list[str], dict]:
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
        return [], [], {
            "status": "unavailable",
            "error_code": "llm_unavailable",
            "safe_message": "模型未配置或不可用，请检查 AI 配置",
            "retryable": False,
        }
    except LLMGenerationError:
        return [], [], {
            "status": "error",
            "error_code": "llm_invalid_output",
            "safe_message": "模型输出结构校验失败，可重试",
            "retryable": True,
        }

    rows: list[dict] = []
    covered_all: list[str] = []
    has_unconfirmed_rule = any(rule.needs_confirmation for rule in rules)
    for case in result.cases:
        # covered_rules（LLM 名称列表）→ rule_id 集合（A2：与 rule_refs 同源，精确名称匹配）
        covered_ids: set[int] = set()
        for name in case.covered_rules or []:
            normalized = (name or "").strip()
            for rule in rules:
                if (rule.name or "").strip() == normalized:
                    covered_ids.add(rule.id)
        row = _case_row(
            point,
            case,
            rules,
            evidence,
            batch_id=batch_id,
            requirement_text=requirement_text,
            covered_rule_ids=covered_ids,
        )
        if not case.steps or not (case.expected_result or "").strip():
            row["status"] = "needs_review"
            row["review_reason"] = "incomplete"
        if has_unconfirmed_rule:
            if row.get("reasoning_type") == "explicit":
                row["reasoning_type"] = "inferred"
            if row.get("status") != "needs_review":
                row["status"] = "needs_review"
                row["review_reason"] = row.get("review_reason") or "unconfirmed_rule"
        rows.append(row)
        covered_all.extend(case.covered_rules or [])
    return rows, covered_all, {"status": "ok", "error_code": "", "safe_message": "", "retryable": True}


def generate_for_point(db: Session, point: TestPoint, *, batch_id: int = 0) -> tuple[list[dict], dict]:
    """单点同步生成（兼容既有调用方与测试）：拦截 → 预取上下文 → LLM 生成。"""
    skip = _point_skip_info(point)
    if skip is not None:
        return [], skip
    requirement = db.get(Requirement, point.requirement_id) if point.requirement_id else None
    context = _generation_context(db, point, requirement)
    rows, _, info = _llm_generate_for_point(context, point, batch_id=batch_id)
    return rows, info


def generate_cases_for_points(
    db: Session,
    point_ids: list[int],
    *,
    dry_run: bool = False,
    progress_cb: Callable[[int, int], None] | None = None,
    job_id: int | None = None,
) -> dict:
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
    batch_id = 0
    batch: GenerationBatch | None = None
    if not dry_run:
        batch = GenerationBatch(job_id=job_id, source="functional_case", status="running")
        db.add(batch)
        db.flush()
        batch_id = batch.id
    points = (
        db.query(TestPoint)
        .filter(TestPoint.id.in_(point_ids), TestPoint.deleted_at.is_(None))
        .all()
    )
    total = len(points)
    if progress_cb is not None:
        progress_cb(0, total)

    # 第一遍（主线程）：状态拦截 + 预取上下文（DB 读在 worker 之外，worker 不共享 Session）
    pending: list[tuple[TestPoint, tuple]] = []
    for point in points:
        skip = _point_skip_info(point)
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
        requirement = db.get(Requirement, point.requirement_id) if point.requirement_id else None
        context = _generation_context(db, point, requirement)
        pending.append((point, context))

    # 并发 LLM 生成（复用需求分析的并发配置；worker 纯函数，主线程负责统计与进度）
    workers = max(1, min(int(settings.analyze_concurrency or 1), 8))
    window = workers * 2
    results_by_point: dict[int, tuple[list[dict], list[str]]] = {}
    done = 0
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        pending_iter = iter(pending)
        futures: dict = {}

        def submit(point: TestPoint, context: tuple):
            return executor.submit(_llm_generate_for_point, context, point, batch_id=batch_id)

        for point, context in pending_iter:
            futures[submit(point, context)] = point
            if len(futures) >= window:
                break
        while futures:
            for future in as_completed(tuple(futures)):
                point = futures.pop(future)
                try:
                    rows, covered, info = future.result()
                except Exception as exc:  # noqa: BLE001
                    rows, covered, info = [], [], {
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
                    results_by_point[point.id] = (rows, covered)
                # 无论成功还是失败，都必须补充提交下一个待处理测试点，
                # 否则窗口内失败会导致后续任务提交减少、测试点被静默遗漏
                try:
                    next_point, next_context = next(pending_iter)
                except StopIteration:
                    continue
                futures[submit(next_point, next_context)] = next_point
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    # 覆盖检测 + 按 points 原始顺序组装（主线程）
    plans = []
    for point, context in pending:
        entry = results_by_point.get(point.id)
        if entry is None:
            continue
        rows, covered = entry
        rules: list[BusinessRule] = context[5]
        valid_rules = [rule for rule in rules if not rule.needs_confirmation]
        # A2：覆盖口径统一为 rule_id（covered_rules 名称→id 解析），未覆盖清单同时带 id 与名称
        covered_names = {(name or "").strip() for name in covered}
        covered_ids = {rule.id for rule in rules if (rule.name or "").strip() in covered_names}
        valid_ids = {rule.id for rule in valid_rules}
        uncovered_ids = valid_ids - covered_ids
        uncovered_names = sorted({rule.name for rule in valid_rules if rule.id in uncovered_ids})
        stats["rules_total"] += len(valid_ids)
        stats["rules_covered"] += len(covered_ids & valid_ids)
        if uncovered_ids:
            stats["uncovered_rules"].append(
                {"point_id": point.id, "rules": uncovered_names, "rule_ids": sorted(uncovered_ids)}
            )
            issue_text = "规则未覆盖：" + "、".join(uncovered_names)
            for row in rows:
                row["status"] = "needs_review"
                # 具体质量问题（quality_issues 等）优先展示；覆盖不足仅在无其他原因时标注，
                # 明细通过 quality_issues 列表与 stats.uncovered_rules 呈现
                if row.get("review_reason") is None:
                    row["review_reason"] = "coverage_insufficient"
                issues = row.setdefault("quality_issues", [])
                if issue_text not in issues:
                    issues.append(issue_text)
        plans.append((point, rows))

    for point, rows in plans:
        for row in rows:
            existing = (
                db.query(TestCase)
                .filter(
                    TestCase.test_point_id == point.id,
                    TestCase.fingerprint == row["fingerprint"],
                    TestCase.deleted_at.is_(None),
                )
                .first()
            )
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
                            change_source="ai",
                            reason="functional_generated",
                        )
                    )
                continue
            if bool(existing.locked) or bool(existing.manual_edited) or existing.status in PROTECTED_STATUSES:
                stats["skipped_protected"] += 1
                continue
            if existing.status == "needs_review":
                stats["deferred"] += 1
                if not dry_run and existing.stale:
                    # 待复核资产：内容不覆盖，但解除失效标记（本轮重新推导出它）
                    existing.stale = False
                continue
            stats["updated"] += 1
            if not dry_run:
                existing.name = row["name"]
                existing.preconditions = row["preconditions"]
                existing.steps = row["steps"]
                existing.test_data = row["test_data"]
                existing.expected_result = row["expected_result"]
                existing.level = row["level"]
                existing.requirement_id = row["requirement_id"]
                existing.module_name = row["module_name"]
                existing.rule_refs = row["rule_refs"]
                existing.scenario_type = row["scenario_type"]
                existing.quality_issues = row["quality_issues"]
                existing.reasoning_type = row["reasoning_type"]
                existing.evidence = row["evidence"]
                existing.version = (existing.version or 1) + 1
                existing.stale = False  # 重新生成复活失效资产
                db.flush()
                db.add(
                    TestCaseVersion(
                        case_id=existing.id,
                        version=existing.version,
                        snapshot=_snapshot(existing),
                        change_source="ai",
                        reason="functional_regenerated",
                    )
                )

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
