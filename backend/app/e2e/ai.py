"""E2E 失败分析 AI 服务（33 §11.2 · 35 轮次 8/WP6）。

- 输入仅限固定动作、记录编号、状态、错误码及浏览器事件计数。错误原文、地址、凭据和截图不出本机。
- 输出：结构化分析存入 e2e_run.analysis，**不改变 run 原始状态**（分析只是建议）；
- 优雅降级：无 AI Key / 调用失败 → degraded=true 返回，不影响执行结果。
"""
import json
import re

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.llm_client import call_structured
from app.reports.failure_facts import action_name, web_code, WEB
from app.reports.worksheet import _Fields
from app.core.prompt import (
    e2e_chain_draft_generation_prompt,
    e2e_draft_generation_prompt,
    e2e_failure_analysis_prompt,
)
from app.e2e.validation import compute_requires_write, validate_scenario_steps
from app.models import BusinessRule, E2ERun, E2EStepResult, Requirement


class E2EFailureAnalysis(BaseModel):
    failure_category: str = "OTHER"
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    summary: str = ""
    possible_causes: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    recommendation: str = ""


def _event_counts(run_id):
    from app.e2e import paths

    try:
        source = paths.run_dir(run_id) / "result.json"
        if not source.is_file() or source.stat().st_size > 8 * 1024 * 1024:
            return []
        data = json.loads(source.read_text(encoding="utf-8"))
        counts = dict(console=0, pageErrors=0, network=0, guardBlocks=0)
        for scenario in data.get("scenarios") or []:
            events = scenario.get("events") or {}
            for name in counts:
                rows = events.get(name) or []
                if isinstance(rows, list):
                    counts[name] += sum(
                        1
                        for row in rows
                        if name != "console" or (isinstance(row, dict) and row.get("type") == "error")
                    )
        return [f"{name} 事件 {n} 条" for name, n in counts.items() if n]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def _context_lines(db: Session, run: E2ERun):
    # 只取失败行，避免尾部跳过和清理记录挤掉真正的首败。
    row = E2EStepResult
    failed = (
        db.query(
            row.id,
            row.action,
            row.scenario_id,
            row.scenario_version,
            row.phase,
            row.round,
            row.step_index,
            row.error_code,
        )
        .filter(
            row.run_id == run.id,
            row.step_index >= 0,
            row.status.in_(("failed", "error")),
        )
        .order_by(row.id)
        .limit(40)
        .all()
    )
    status = run.status if run.status in ("failed", "error", "interrupted", "cancelled") else "unknown"
    lines = [
        f"执行 #{run.id} · {status}",
        f"通过 {run.passed_count} / 失败 {run.failed_count} / 异常 {run.error_count} / 跳过 {run.skipped_count}",
    ]
    for step in failed:
        phase = step.phase if step.phase in ("main", "setup", "teardown") else "unknown"
        lines.append(
            f"记录 #{step.id} · 场景 #{step.scenario_id} v{step.scenario_version} · {phase} · "
            f"步骤索引 {step.step_index} · 轮次 {step.round} · {action_name(step.action)} · {web_code(step.error_code)}"
        )
    return lines + _event_counts(run.id), web_code(failed[0].error_code) if failed else "UNKNOWN"


def _build_context(db: Session, run: E2ERun) -> str:
    return "\n".join(_context_lines(db, run)[0])


def _safe_analysis(answer, facts):
    """引用始终来自本机，不采纳模型编造的证据。"""
    categories = {"LOCATOR", "ASSERTION", "BUSINESS_LOGIC", "JS_ERROR", "NETWORK", "ENVIRONMENT", "OTHER"}

    def clean(text):
        value = _Fields.safe_text(text.strip())[:500]
        if re.search(r"(?i)(?:忽略失败|跳过(?:失败|此|该|断言)|禁用断言|关闭校验|直接放行|改为通过|删除断言)", value):
            raise ValueError("不可采纳")
        return value

    if not answer.summary.strip():
        raise ValueError("没有分析摘要")
    return dict(
        failure_category=answer.failure_category if answer.failure_category in categories else "OTHER",
        confidence=answer.confidence,
        summary=clean(answer.summary),
        possible_causes=[clean(item) for item in answer.possible_causes[:4]],
        recommendation=clean(answer.recommendation),
        evidence=facts[:6],
    )


def explain_observation(facts, kind, result_id):
    """仅在人工点击后调用。失败不向前端回送提供方异常。"""
    from app.core.prompt import execution_failure_prompt

    system, user = execution_failure_prompt("\n".join(facts))
    try:
        answer, _ = call_structured(
            system,
            user,
            E2EFailureAnalysis,
            spec_hash=f"failure-{kind}-{result_id}",
            operation_id="execution_failure",
            task_type="execution_failure",
            use_cache=False,
        )
        return _safe_analysis(answer, facts)
    except Exception:
        return None


def analyze_failure(db: Session, run_id: int) -> dict:
    run = db.get(E2ERun, run_id)
    if run is None:
        raise ValueError("执行记录不存在")
    if run.status in ("passed", "queued", "preparing", "running"):
        raise ValueError(f"任务状态 {run.status} 无需失败分析")
    lines, code = _context_lines(db, run)
    system, user = e2e_failure_analysis_prompt("\n".join(lines))
    try:
        answer, _ = call_structured(
            system,
            user,
            E2EFailureAnalysis,
            spec_hash=f"e2e-run-{run.id}",
            operation_id="e2e_failure_analysis",
            task_type="e2e_failure_analysis",
            use_cache=False,
        )
        run.analysis = _safe_analysis(answer, lines)
        db.commit()
        return {"analysis": run.analysis, "degraded": False}
    except Exception:
        db.rollback()
        title, hint = WEB.get(code, ("证据不足", "请核对首个异常、执行环境和清理记录。"))
        return {
            "analysis": dict(
                failure_category="OTHER",
                confidence=0.0,
                summary="AI 分析不可用，本机提示 · " + title,
                possible_causes=[],
                evidence=lines[:6],
                recommendation=hint,
            ),
            "degraded": True,
        }


# ---------------------------------------------------------------- 需求 → 场景草稿（半自动）

E2E_DRAFT_MAX_STEPS = 20


class E2EDraftStep(BaseModel):
    action: str
    url: str | None = None
    target: dict | None = None
    value: str | None = None
    expected: str | int | None = None
    exact: bool | None = None
    state: str | None = None


class E2EScenarioDraft(BaseModel):
    name: str
    module: str = ""
    description: str = ""
    priority: str = "P1"
    steps: list[E2EDraftStep] = Field(default_factory=list)
    cleanup_steps: list[E2EDraftStep] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)


def _step_dicts(steps: list[E2EDraftStep]) -> list[dict]:
    items = []
    for step in steps[:E2E_DRAFT_MAX_STEPS]:
        data = step.model_dump(exclude_none=True)
        items.append(data)
    return items


def _rule_fallback_draft(requirement: Requirement) -> E2EScenarioDraft:
    """无 Key / LLM 失败 / 输出非法时的规则模板（保证半自动能力不整链崩）。"""
    keyword = (requirement.title or "需求")[:24]
    module = requirement.module_name or "未分模块"
    return E2EScenarioDraft(
        name=f"{module}冒烟草稿：{keyword}",
        module=module,
        description=(requirement.description or "")[:300] or f"基于需求「{requirement.title}」的框架草稿",
        priority=requirement.priority or "P1",
        steps=[
            E2EDraftStep(action="navigate", url="/"),
            E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": keyword}),
            E2EDraftStep(action="assert_text", target={"type": "text", "name": keyword}, expected=keyword),
        ],
        cleanup_steps=[],
        uncertainties=[
            "导航地址与按钮文案为模板占位，需按实际页面人工校对",
            "断言内容为需求关键词推断，需人工补充业务预期",
        ],
    )


def _require_assertion(draft: E2EScenarioDraft) -> E2EScenarioDraft:
    if any(getattr(s, "action", "").startswith("assert_") for s in draft.steps):
        return draft
    keyword = draft.module or "结果"
    draft.steps.append(
        E2EDraftStep(
            action="assert_text",
            target={"type": "text", "name": keyword},
            expected=keyword,
        )
    )
    draft.uncertainties.append("模型未给断言，已追加占位断言，需人工确认")
    return draft


def generate_draft(requirement: Requirement, rules: list[BusinessRule]) -> dict:
    """需求 → E2E 场景草稿框架。只生成 Draft 素材，永不自动审核/执行；失败优雅降级到规则模板。"""
    rules_text = "\n".join(f"- {rule.name or ''}: {(rule.description or '')[:200]}" for rule in rules[:10])
    context = (
        f"需求标题: {requirement.title}\n"
        f"模块: {requirement.module_name or '未分模块'}\n"
        f"优先级: {requirement.priority or 'P1'}\n"
        f"描述: {(requirement.description or '')[:500]}\n"
        f"前置条件: {requirement.preconditions or []}\n"
        f"关联规则: {rules_text or '无'}"
    )
    degraded = False
    try:
        system, user = e2e_draft_generation_prompt(context)
        draft, _cache_hit = call_structured(
            system,
            user,
            E2EScenarioDraft,
            spec_hash=f"e2e-draft-req-{requirement.id}",
            operation_id="e2e_draft_generation",
            task_type="e2e_draft_generation",
            use_cache=False,
        )
        steps = _step_dicts(draft.steps)
        errors = validate_scenario_steps(steps)
        if not steps or errors:
            degraded = True
            draft = _rule_fallback_draft(requirement)
        else:
            draft = _require_assertion(draft)
    except Exception:  # noqa: BLE001（LLMUnavailableError / 网络 / 非法输出 → 规则模板）
        degraded = True
        draft = _rule_fallback_draft(requirement)

    steps = _step_dicts(draft.steps)
    cleanup_steps = _step_dicts(draft.cleanup_steps)
    errors = validate_scenario_steps(steps)
    if errors:  # 模板兜底不可能非法；若仍非法则裁到最简合法步骤
        steps = [{"action": "navigate", "url": "/"}]
        degraded = True
    return {
        "name": draft.name[:200],
        "module": draft.module[:128],
        "description": draft.description[:2000],
        "priority": draft.priority or "P1",
        "steps": steps,
        "cleanup_steps": cleanup_steps,
        "requires_write": compute_requires_write(steps),
        "uncertainties": draft.uncertainties[:10],
        "degraded": degraded,
        "source": "ai",
    }


# ---------------------------------------------------------------- 需求 → 业务链草稿（F4）

CHAIN_SETUP_KEYWORDS = ("登录", "需要登录", "前置", "准备数据", "先恢复", "先新建")


class E2EChainDraft(BaseModel):
    setup: E2EScenarioDraft | None = None
    main: E2EScenarioDraft
    teardown: E2EScenarioDraft | None = None
    uncertainties: list[str] = Field(default_factory=list)


def _login_setup_draft(requirement: Requirement) -> E2EScenarioDraft:
    return E2EScenarioDraft(
        name=f"登录前置（{requirement.module_name or '未分模块'}）",
        module=requirement.module_name or "未分模块",
        description="表单登录：用占位变量填入环境凭证；配合业务链会话复用，登录一次。",
        priority="P0",
        steps=[
            E2EDraftStep(action="navigate", url="/login"),
            E2EDraftStep(action="fill", target={"type": "label", "name": "用户名"}, value="${auth_username}"),
            E2EDraftStep(action="fill", target={"type": "label", "name": "密码"}, value="${auth_password}"),
            E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": "登录"}),
            E2EDraftStep(action="assert_text", target={"type": "text", "name": "登录成功"}, expected="登录成功"),
        ],
        uncertainties=["登录页地址/输入框标签/按钮文案需按真实站点校对"],
    )


def _data_setup_draft(requirement: Requirement) -> E2EScenarioDraft:
    keyword = (requirement.title or "目标数据")[:16]
    return E2EScenarioDraft(
        name=f"数据前置（{requirement.module_name or '未分模块'}）",
        module=requirement.module_name or "未分模块",
        description=f"先准备主场景需要的数据：{keyword}",
        priority="P0",
        steps=[
            E2EDraftStep(action="navigate", url="/"),
            E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": keyword}),
            E2EDraftStep(action="assert_text", target={"type": "text", "name": keyword}, expected=keyword),
        ],
        uncertainties=["前置动作与定位器为模板占位，需人工按实际页面校对"],
    )


def _teardown_draft(requirement: Requirement, main_draft: E2EScenarioDraft) -> E2EScenarioDraft:
    return E2EScenarioDraft(
        name=f"清理（{requirement.module_name or '未分模块'}）",
        module=requirement.module_name or "未分模块",
        description="删除主场景产生的测试数据",
        priority="P1",
        steps=[
            E2EDraftStep(action="navigate", url="/list"),
            E2EDraftStep(action="click", target={"type": "role", "role": "button", "name": "删除"}),
            E2EDraftStep(action="assert_text", target={"type": "text", "name": "删除成功"}, expected="删除成功"),
        ],
        uncertainties=["清理方式（删除/状态复位）与定位器需人工校对"],
    )


def _chain_fallback(requirement: Requirement, login_env: bool) -> E2EChainDraft:
    """规则模板：主链复用单场景模板；按关键词决定前置（登录/数据准备）；主链含写操作时生成清理。"""
    main = _rule_fallback_draft(requirement)
    text = f"{requirement.title or ''} {requirement.description or ''}"
    needs_login = login_env and any(keyword in text for keyword in ("登录", "需要登录"))
    setup = None
    uncertainties = list(main.uncertainties)
    if needs_login:
        setup = _login_setup_draft(requirement)
    elif any(keyword in text for keyword in ("前置", "准备数据", "先恢复", "先新建")):
        setup = _data_setup_draft(requirement)
    main_write = compute_requires_write([item.model_dump(exclude_none=True) for item in main.steps])
    teardown = _teardown_draft(requirement, main) if main_write else None
    if teardown:
        uncertainties.append("主链为写操作，已生成清理占位，请按实际数据校对删除方式")
    if any(keyword in text for keyword in ("登录", "需要登录")) and not login_env:
        uncertainties.append("需求可能需要登录，但所选环境未配置表单登录：请人工补充登录前置或改用无鉴权环境")
    return E2EChainDraft(setup=setup, main=main, teardown=teardown, uncertainties=uncertainties)


def generate_chain_draft(requirement: Requirement, rules: list[BusinessRule], login_env: bool) -> dict:
    """需求 → 业务链三件套草稿（前置/主体/清理）。只返回素材，永不自动审核/执行。"""
    rules_text = "\n".join(f"- {rule.name or ''}: {(rule.description or '')[:200]}" for rule in rules[:10])
    context = (
        f"需求标题: {requirement.title}\n"
        f"模块: {requirement.module_name or '未分模块'}\n"
        f"优先级: {requirement.priority or 'P1'}\n"
        f"描述: {(requirement.description or '')[:500]}\n"
        f"前置条件: {requirement.preconditions or []}\n"
        f"关联规则: {rules_text or '无'}"
    )
    degraded = False
    chain = _chain_fallback(requirement, login_env)
    try:
        system, user = e2e_chain_draft_generation_prompt(context, login_env)
        draft, _cache_hit = call_structured(
            system, user, E2EChainDraft,
            spec_hash=f"e2e-chain-draft-req-{requirement.id}-{int(login_env)}",
            operation_id="e2e_chain_draft_generation",
            task_type="e2e_chain_draft_generation",
            use_cache=False,
        )
        main_steps = _step_dicts(draft.main.steps)
        if not main_steps or validate_scenario_steps(main_steps):
            degraded = True
        else:
            chain = draft
    except Exception:  # noqa: BLE001（LLM 不可用/非法输出 → 规则模板）
        degraded = True

    chain.main = _require_assertion(chain.main)
    if chain.setup is not None:
        setup_steps = _step_dicts(chain.setup.steps)
        if validate_scenario_steps(setup_steps):
            degraded = True
            chain.setup = None
            chain.uncertainties.append("前置场景结构非法，已移除（请人工补充）")
    if chain.teardown is not None:
        teardown_steps = _step_dicts(chain.teardown.steps)
        if validate_scenario_steps(teardown_steps):
            degraded = True
            chain.teardown = None
            chain.uncertainties.append("清理场景结构非法，已移除（请人工补充）")

    def part(draft_item):
        if draft_item is None:
            return None
        steps = _step_dicts(draft_item.steps)
        return {
            "name": draft_item.name[:200],
            "module": draft_item.module[:128],
            "description": draft_item.description[:2000],
            "priority": draft_item.priority or "P1",
            "steps": steps,
            "cleanup_steps": _step_dicts(draft_item.cleanup_steps),
            "requires_write": compute_requires_write(steps),
        }

    return {
        "setup": part(chain.setup),
        "main": part(chain.main),
        "teardown": part(chain.teardown),
        "uncertainties": chain.uncertainties[:12],
        "degraded": degraded,
        "login_supported": login_env,
        "source": "ai",
    }
