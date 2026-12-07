import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core import jobs as job_governance
from app.core.cache import sha256
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import get_prompt_version, requirement_testpoint_prompt
from app.models import AiJob, BusinessRule, Evidence, Requirement, RequirementTestPoint, TestPoint
from app.schemas import RequirementPointList
from app.testpoint import coverage_plan

PROTECTED_STATUSES = {"approved", "rejected"}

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


def _rule_evidence(db: Session, rule: BusinessRule) -> list[dict]:
    rows = (
        db.query(Evidence)
        .filter(Evidence.target_type == "business_rule", Evidence.target_id == rule.id)
        .all()
    )
    return [
        {
            "quote": item.quote,
            "section": item.section or "",
            "page": item.page,
            "paragraph": item.paragraph,
        }
        for item in rows
    ]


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


def _template_points(db: Session, requirement: Requirement, rules: list[BusinessRule]) -> tuple[list[dict], list[str]]:
    points: list[dict] = []
    clarifications: list[str] = []

    has_explicit_rule = any(rule.is_explicit and not rule.needs_confirmation for rule in rules)
    requirement_evidence_rows = (
        db.query(Evidence)
        .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement.id)
        .all()
    )
    has_requirement_evidence = bool(requirement_evidence_rows)
    if requirement.description and (has_explicit_rule or has_requirement_evidence):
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
    else:
        clarifications.append(
            f"需求「{requirement.title}」缺少明确的业务动作/可观察结果或已确认规则，暂不生成正向主流程测试点，请补充后重新生成"
        )

    for rule in rules:
        text = f"{rule.name or ''} {rule.description or ''}"
        evidence = _rule_evidence(db, rule)
        refs = [{"rule_id": rule.id, "name": rule.name, "explicit": bool(rule.is_explicit) and not rule.needs_confirmation}]
        reasoning = "explicit" if rule.is_explicit and not rule.needs_confirmation else "inferred"
        review_status = "needs_review" if rule.needs_confirmation else "draft"
        review_reason = f"规则「{rule.name}」尚未人工确认" if rule.needs_confirmation else None

        if any(hint in text for hint in REQUIRED_FIELD_HINTS):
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
        if matched_category is not None:
            points.append(
                _build(
                    requirement,
                    title=rule.name,
                    category=matched_category,
                    priority="P1" if matched_category in ("permission", "state") else "P2",
                    expected=rule.description or rule.name,
                    description=f"业务规则场景测试点，依据规则「{rule.name}」",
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

    return points, clarifications


def _llm_points(requirement: Requirement, rules: list[BusinessRule], coverage_hint: str = "") -> tuple[list[dict], dict]:
    requirement_text = f"{requirement.title}\n{requirement.description or ''}"
    rules_text = "\n".join(f"- {rule.name}: {rule.description}" for rule in rules) or "无"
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
        # R5（复核报告）：规则关联精确化——只允许「完整规则名（≥4 字）恰好出现在标题」且
        # 唯一命中才挂接；短名/子串/多规则同名一律空关联（未验证），禁止首命中错挂。
        exact_matches = [
            rule for rule in rules
            if rule.name and len(rule.name.strip()) >= 4 and rule.name.strip() in title
        ]
        refs: list[dict] = []
        if len(exact_matches) == 1:
            rule = exact_matches[0]
            refs.append(
                {"rule_id": rule.id, "name": rule.name, "explicit": bool(rule.is_explicit) and not rule.needs_confirmation}
            )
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
                "extra": {},
                "evidence": [],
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
        if any(word in expected for word in ("成功", "允许", "通过")):
            candidate["review_status"] = "rejected"
            candidate["review_reason"] = "与不可修改字段规则冲突：不允许修改成功"
        elif candidate.get("review_status") == "draft":
            candidate["review_status"] = "needs_review"
            candidate["review_reason"] = "需确认系统是否存在修改入口及拒绝方式"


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
    rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement.id, BusinessRule.stale.is_(False))
        .all()
    )
    stats["rules_total"] = len(rules)

    # B2 生成前覆盖规划：以当前有效测试点为基线计算「规则×维度」缺口，
    # 注入 LLM 生成提示，生成后同算法回算对照（不落新表、不阻断生成）。
    # docs/plans/17 阶段一：覆盖三态——已验证（关联+规则级证据）/ 未验证关联 / 未覆盖。
    valid_rules = [rule for rule in rules if not rule.needs_confirmation]
    existing_points = (
        db.query(TestPoint)
        .filter(
            TestPoint.requirement_id == requirement.id,
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
        )
        .all()
    )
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
        requirement, valid_rules, existing_points, evidence_rule_ids=evidence_rule_ids
    )
    stats["coverage_plan"] = {
        "gap_count": plan["gap_count"],
        "rules_total": plan["rules_total"],
        "unverified_count": plan["unverified_count"],
    }

    candidates, clarifications = _template_points(db, requirement, rules)
    stats["clarifications"] = clarifications

    llm_status = {"called": False, "status": "skipped", "error": ""}
    if use_llm:
        coverage_hint = coverage_plan.coverage_hint_text(plan)
        llm_points, llm_status = _llm_points(requirement, rules, coverage_hint=coverage_hint)
        llm_status["called"] = True
        candidates = candidates + llm_points
    stats["llm"] = llm_status

    seen: set[str] = set()
    unique: list[dict] = []
    for candidate in candidates:
        key = fingerprint.normalize_title(candidate["title"])
        if key in seen:
            for existing in unique:
                if fingerprint.normalize_title(existing["title"]) == key:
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

    # B2 生成后对照：缺口在候选点中的解决情况（同算法、同口径）
    unresolved = coverage_plan.unresolved_after_generation(
        plan, valid_rules, candidates, evidence_rule_ids=evidence_rule_ids
    )
    stats["coverage_plan"].update(
        {
            "resolved_count": max(0, plan["gap_count"] - len(unresolved)),
            "unresolved_count": len(unresolved),
            "unresolved": unresolved,
        }
    )

    for candidate in candidates:
        existing = (
            db.query(TestPoint)
            .filter(
                TestPoint.requirement_id == requirement.id,
                TestPoint.fingerprint == candidate["fingerprint"],
                TestPoint.deleted_at.is_(None),
            )
            .first()
        )
        if existing is None:
            stats["inserted"] += 1
            if not dry_run:
                row = TestPoint(**candidate)
                db.add(row)
                db.flush()
                _link(db, requirement.id, row.id)
            continue
        if bool(existing.locked) or bool(existing.manual_edited) or existing.review_status in PROTECTED_STATUSES:
            stats["skipped_protected"] += 1
            continue
        if existing.review_status == "needs_review":
            stats["deferred"] += 1
            if not dry_run and existing.stale:
                # 待复核资产：内容不覆盖，但解除失效标记（本轮重新推导出它）
                existing.stale = False
            continue
        stats["updated"] += 1
        if not dry_run:
            existing.title = candidate["title"]
            existing.description = candidate["description"]
            existing.module_name = candidate["module_name"]
            existing.expected_behavior = candidate["expected_behavior"]
            existing.priority = candidate["priority"]
            existing.category = candidate["category"]
            existing.evidence = candidate["evidence"]
            existing.rule_refs = candidate["rule_refs"]
            existing.reasoning_type = candidate["reasoning_type"]
            existing.review_status = candidate["review_status"]
            existing.review_reason = candidate["review_reason"]
            merged_sources = list(existing.sources or [])
            for item in candidate.get("sources", []):
                if item not in merged_sources:
                    merged_sources.append(item)
            existing.sources = merged_sources
            existing.version = (existing.version or 1) + 1
            existing.stale = False  # 重新生成复活失效资产
            _link(db, requirement.id, existing.id)

    covered_rule_ids: set[int] = set()
    for candidate in candidates:
        for ref in candidate.get("rule_refs") or []:
            rule_id = ref.get("rule_id")
            if isinstance(rule_id, int):
                covered_rule_ids.add(rule_id)
    stats["rules_covered"] = len(covered_rule_ids)
    stats["rules_uncovered"] = max(0, len(rules) - len(covered_rule_ids))

    if dry_run:
        db.rollback()
    else:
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
