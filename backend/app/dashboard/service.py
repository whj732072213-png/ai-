"""工作台首页只读聚合（方案 60 §5.1 · F1a）。

设计要点（口径写死，避免首页 / 目标页 / 各端点各说一套）：
- 纯只读、零副作用、零迁移；
- 每个数据源（assets / clarifications / e2e / executions / projects）独立 try/except：
  失败源输出 null 并写入 `errors[{source, message}]`，其余源照常返回（失败不伪装成 0 / 空数组）；
- E2E 执行统计复用 `app.e2e.service.compute_e2e_run_stats`（与 `/api/e2e/runs/stats` 同源同实现）；
- 项目资产总数复用 `app.core.project_assets` 注册的 count provider（与 `/projects` 同源）；
- 状态账闭合：`approved` 一律排除 stale（另有 `approved_stale`）；
  `pending = Σby_kind`（5 kind，不含 general）、`general_open` 单列、`by_kind_scope` / `by_scope` 按需求状态互斥分域；
- run 级分母＝窗口内已终态 run（E2E：passed/failed/error/cancelled/interrupted；接口：completed/failed/cancelled），
  cancelled/interrupted 计入分母并单列，不并入「存在失败」；项级分母＝passed+failed（不含 skipped）；分母 0 → rate=null。
"""
from __future__ import annotations

import logging
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core import project_assets
from app.e2e.service import RUN_STATS_WINDOW_DAYS, compute_e2e_run_stats
from app.models import (
    Clarification,
    Document,
    E2EEnvironment,
    E2ERun,
    E2EScenario,
    E2ESuite,
    Environment,
    Execution,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

logger = logging.getLogger(__name__)

# E2E 与接口执行共用同一 30 天窗口（UTC，按 started_at 过滤）；E2E 统计的唯一口径在 compute_e2e_run_stats
WINDOW_DAYS = RUN_STATS_WINDOW_DAYS

# 质疑点 5 kind（与 /api/clarifications/summary 同序、同口径；general 单列，不进 by_kind）
CLARIFICATION_KINDS = ("inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible")
GENERAL_KIND = "general"
# 需求状态分域（互斥；优先级：stale → needs_review → approved → 其余草稿）
CLARIFICATION_SCOPES = ("on_needs_review", "on_draft", "on_approved", "on_stale")
SCOPE_ON_NEEDS_REVIEW = "on_needs_review"

# 执行终态集合（与 /api/e2e/runs/stats、runner service 的终态定义一致）
API_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
WEB_TERMINAL_STATUSES = ("passed", "failed", "error", "cancelled", "interrupted")
MIN_ORDER_TIME = datetime.min
# 项目资产总数 provider 必须提供的键（缺失=注册表异常，按 projects 源失败处理，不静默输出 0）
PROJECT_REQUIRED_COUNT_KEYS = (
    "documents",
    "requirements",
    "testpoints",
    "testcases",
    "e2e_scenarios",
    "e2e_suites",
    "e2e_runs",
    "executions",
)


def _non_stale(model):
    """非失效：stale=False 或 NULL（历史 testpoint/testcase 行 stale 可空，按未失效处理）。"""
    return or_(model.stale.is_(False), model.stale.is_(None))


def _iso_utc(value: datetime | None) -> str | None:
    """统一输出 UTC 带偏移 ISO（库里是朴素 UTC，输出时显式标 +00:00，前端可无歧义解析）。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc).isoformat()
    return value.astimezone(timezone.utc).isoformat()


def _error_message(exc: Exception) -> str:
    text = str(exc).strip()
    return text or type(exc).__name__


# ---------------------------------------------------------------- assets


def _status_asset_counts(db: Session, model, status_column) -> dict:
    """资产全状态计数（非软删）：draft/needs_review/approved/rejected × stale，另给 stale_total/total。

    - `approved` 一律排除 stale（另有 `approved_stale`），防止 resplit 产生的 approved+stale 被算进「已通过」；
    - 历史 `generated` 状态归入 draft 桶（与 EDITABLE_STATUSES / 列表排序的草稿语义一致），保证 total 闭合；
    - `stale_total` 统计全部状态的失效行（含 4 个状态桶之外的遗留状态，与口径「含全部状态」一致）。
    """
    rows = (
        db.query(status_column, model.stale, func.count())
        .filter(model.deleted_at.is_(None))
        .group_by(status_column, model.stale)
        .all()
    )
    buckets = {
        "draft": 0,
        "draft_stale": 0,
        "needs_review": 0,
        "needs_review_stale": 0,
        "approved": 0,
        "approved_stale": 0,
        "rejected": 0,
        "rejected_stale": 0,
    }
    stale_total = 0
    total = 0
    for status, stale, count in rows:
        is_stale = bool(stale)
        normalized = "draft" if status == "generated" else status
        total += count
        if is_stale:
            stale_total += count
        key = f"{normalized}_stale" if is_stale else normalized
        if key in buckets:
            buckets[key] += count
    return {
        "total": total,
        "draft": buckets["draft"],
        "draft_stale": buckets["draft_stale"],
        "needs_review": buckets["needs_review"],
        "needs_review_stale": buckets["needs_review_stale"],
        "approved": buckets["approved"],
        "approved_stale": buckets["approved_stale"],
        "rejected": buckets["rejected"],
        "rejected_stale": buckets["rejected_stale"],
        "stale_total": stale_total,
    }


def build_assets(db: Session) -> dict:
    """资产卡：项目/文档/需求/测试点/用例全状态计数（排除软删）。"""
    project_total = db.query(func.count(Project.id)).scalar() or 0
    project_active = db.query(func.count(Project.id)).filter(Project.status != "archived").scalar() or 0
    documents_total = db.query(func.count(Document.id)).filter(Document.deleted_at.is_(None)).scalar() or 0
    requirements = _status_asset_counts(db, Requirement, Requirement.review_status)
    testpoints = _status_asset_counts(db, TestPoint, TestPoint.review_status)
    testcases = _status_asset_counts(db, TestCase, TestCase.status)
    testcases["approved_api"] = (
        db.query(func.count(TestCase.id))
        .filter(
            TestCase.deleted_at.is_(None),
            TestCase.status == "approved",
            TestCase.case_type == "api",
            _non_stale(TestCase),
        )
        .scalar()
        or 0
    )
    return {
        "projects": {"total": project_total, "active": project_active},
        "documents": {"total": documents_total},
        "requirements": requirements,
        "testpoints": testpoints,
        "testcases": testcases,
    }


# ---------------------------------------------------------------- clarifications


def _clarification_scope(review_status: str | None, stale: bool | None) -> str:
    """质疑点所属需求状态分域（互斥）：stale 优先 → needs_review → approved → 其余（草稿/已驳回/未知）→ on_draft。"""
    if stale:
        return "on_stale"
    if review_status == "needs_review":
        return "on_needs_review"
    if review_status == "approved":
        return "on_approved"
    return "on_draft"


def _requirement_clarification_counts(db: Session) -> dict:
    """按「涉及需求数」统计质疑点（与 `GET /api/requirements?clarification_kind=<kind>` 的 total 同口径）。

    首页质疑点行同时展示两种口径：`by_kind` = 开放质疑点条数；`by_kind_requirements` = 涉及需求数
    （同一需求可含多条质疑点，故需求数 ≤ 条数）。筛选口径与 `requirement/service.py::list_requirements`
    的 clarification_kind 过滤逐项对齐：
    - 仅非删除需求（Requirement.deleted_at IS NULL）；不限 review_status/stale；
    - open = Clarification.status IS NULL 或非 resolved/closed；
    - 5 kind 按 kind 精确匹配；general 匹配 `kind='general' OR kind IS NULL`（历史行 kind 为空按 general 展示）；
    - actionable = 同口径且需求 `review_status='needs_review'` 且未失效（等价端点 `stale=false`）。
    实现：`coalesce(kind,'general')` 合并历史 NULL，再按 (kind, review_status, stale) 分组做 distinct 需求计数——
    （review_status, stale）划分互斥，组间求和不会重复；同一需求多条同 kind 质疑点只计 1 条。
    """
    effective_kind = func.coalesce(Clarification.kind, GENERAL_KIND)
    rows = (
        db.query(
            effective_kind,
            Requirement.review_status,
            Requirement.stale,
            func.count(func.distinct(Requirement.id)),
        )
        .join(Requirement, Requirement.id == Clarification.requirement_id)
        .filter(
            Requirement.deleted_at.is_(None),
            or_(Clarification.status.is_(None), ~Clarification.status.in_(["resolved", "closed"])),
        )
        .group_by(effective_kind, Requirement.review_status, Requirement.stale)
        .all()
    )
    by_kind_requirements = {kind: 0 for kind in CLARIFICATION_KINDS}
    by_kind_requirements_actionable = {kind: 0 for kind in CLARIFICATION_KINDS}
    general_requirements = 0
    general_requirements_actionable = 0
    for kind, review_status, stale, count in rows:
        actionable = review_status == "needs_review" and not stale
        if kind == GENERAL_KIND:
            general_requirements += count
            if actionable:
                general_requirements_actionable += count
        elif kind in by_kind_requirements:
            by_kind_requirements[kind] += count
            if actionable:
                by_kind_requirements_actionable[kind] += count
    # 各状态分域下「存在任一开放质疑点」的需求数（去重；与 by_scope 质疑点条数并列，供「已通过需求待回溯」等落点用）
    scope_req_rows = (
        db.query(Requirement.review_status, Requirement.stale, func.count(func.distinct(Requirement.id)))
        .join(Clarification, Clarification.requirement_id == Requirement.id)
        .filter(
            Requirement.deleted_at.is_(None),
            or_(Clarification.status.is_(None), ~Clarification.status.in_(["resolved", "closed"])),
        )
        .group_by(Requirement.review_status, Requirement.stale)
        .all()
    )
    by_scope_requirements = {scope: 0 for scope in CLARIFICATION_SCOPES}
    for review_status, stale, count in scope_req_rows:
        by_scope_requirements[_clarification_scope(review_status, stale)] += count
    return {
        "by_kind_requirements": by_kind_requirements,
        "by_kind_requirements_actionable": by_kind_requirements_actionable,
        "general_requirements": general_requirements,
        "general_requirements_actionable": general_requirements_actionable,
        "by_scope_requirements": by_scope_requirements,
    }


def build_clarifications(db: Session) -> dict:
    """质疑点/澄清汇总（open = status is null 或非 resolved/closed；排除已删需求）。

    - `pending` / `by_kind`：5 kind（与 `/api/clarifications/summary` 同口径，保持 `pending = Σby_kind`）；
    - `by_kind_requirements` / `by_kind_requirements_actionable`：涉及需求数（与需求页
      `clarification_kind` 筛选 total 同口径；actionable 再加 `needs_review` 且未失效），与条数口径并列展示；
    - `general_open`：general 单列（不进 by_kind），另给 `general_by_scope`；
    - `general_requirements` / `general_requirements_actionable`：存在 open general（含历史 kind NULL）的需求数；
    - `by_kind_scope`：每 kind × 4 个互斥需求状态分域，合计 = pending；
    - `by_scope`：5 kind 聚合分域；`actionable = Σ on_needs_review`（仅 5 kind，不含 general，按条数）。
    """
    rows = (
        db.query(Clarification.kind, Requirement.review_status, Requirement.stale)
        .outerjoin(Requirement, Requirement.id == Clarification.requirement_id)
        .filter(
            or_(Clarification.status.is_(None), ~Clarification.status.in_(["resolved", "closed"])),
            # 已删除需求的澄清不再计入（与现有 summary 同口径；无需求引用的遗留行保留）
            or_(Clarification.requirement_id.is_(None), Requirement.deleted_at.is_(None)),
        )
        .all()
    )
    by_kind = {kind: 0 for kind in CLARIFICATION_KINDS}
    by_kind_scope = {kind: {scope: 0 for scope in CLARIFICATION_SCOPES} for kind in CLARIFICATION_KINDS}
    general_by_scope = {scope: 0 for scope in CLARIFICATION_SCOPES}
    by_scope = {scope: 0 for scope in CLARIFICATION_SCOPES}
    for kind, review_status, stale in rows:
        scope = _clarification_scope(review_status, stale)
        if kind == GENERAL_KIND:
            general_by_scope[scope] += 1
        elif kind in by_kind:
            by_kind[kind] += 1
            by_kind_scope[kind][scope] += 1
            by_scope[scope] += 1
    requirement_counts = _requirement_clarification_counts(db)
    return {
        "pending": sum(by_kind.values()),
        "by_kind": by_kind,
        "by_kind_scope": by_kind_scope,
        "general_open": sum(general_by_scope.values()),
        "general_by_scope": general_by_scope,
        "actionable": sum(by_kind_scope[kind][SCOPE_ON_NEEDS_REVIEW] for kind in CLARIFICATION_KINDS),
        "by_scope": by_scope,
        # 需求数口径（与需求页 clarification_kind 筛选 total 对齐；与上面「质疑点条数」口径并列，不混用）
        "by_kind_requirements": requirement_counts["by_kind_requirements"],
        "by_kind_requirements_actionable": requirement_counts["by_kind_requirements_actionable"],
        "general_requirements": requirement_counts["general_requirements"],
        "general_requirements_actionable": requirement_counts["general_requirements_actionable"],
        # 各状态分域下「存在任一开放质疑点」的需求数（去重；与 by_scope 质疑点条数并列）
        "by_scope_requirements": requirement_counts["by_scope_requirements"],
    }


# ---------------------------------------------------------------- e2e / executions


def build_e2e(db: Session) -> dict:
    """E2E 资产与待审：pending_review 复用 E2E 统计实现；scenarios_active = 非软删场景（含 draft，当前 8）。"""
    stats = compute_e2e_run_stats(db, project_id=0, window_days=WINDOW_DAYS)
    return {
        "pending_review": stats["pending_review"],
        "scenarios_active": db.query(func.count(E2EScenario.id)).filter(E2EScenario.deleted_at.is_(None)).scalar() or 0,
        "suites": db.query(func.count(E2ESuite.id)).filter(E2ESuite.deleted_at.is_(None)).scalar() or 0,
        "environments": db.query(func.count(E2EEnvironment.id)).filter(E2EEnvironment.deleted_at.is_(None)).scalar() or 0,
        # 全量未归属 run（当前 13）：项目动态脚注「另有 N 次未归属项目的 Web 执行」，不按 30 天窗口隐藏历史归属债
        "unassigned_runs": db.query(func.count(E2ERun.id)).filter(E2ERun.project_id.is_(None)).scalar() or 0,
    }


def _order_key(started_at: datetime | None, row_id: int | None) -> tuple[datetime, int]:
    """全量终态排序键：started_at 为空视为最旧；同时间按 id。"""
    return (started_at or MIN_ORDER_TIME, row_id or 0)


def _web_group_key(run: E2ERun) -> str:
    """未解决异常分组：套件优先；无套件单场景执行按 scenario_snapshot 内唯一 scenario_id；其余按 run 自身。"""
    if run.suite_id is not None:
        return f"suite:{run.suite_id}"
    snapshot = run.scenario_snapshot or []
    scenario_ids: set[int] = set()
    if isinstance(snapshot, list):
        for item in snapshot:
            if isinstance(item, dict):
                sid = item.get("scenario_id")
                if isinstance(sid, int) and sid > 0:
                    scenario_ids.add(sid)
    if len(scenario_ids) == 1:
        return f"scenario:{next(iter(scenario_ids))}"
    return f"run:{run.id}"


def _api_group_key(row: Execution) -> str:
    if row.project_id is not None:
        return f"project:{row.project_id}"
    if row.environment_id is not None:
        return f"env:{row.environment_id}"
    return f"exec:{row.id}"


def _web_is_failed(run: E2ERun) -> bool:
    return run.status in ("failed", "error")


def _web_is_passed(run: E2ERun) -> bool:
    return run.status == "passed"


def _api_is_failed(row: Execution) -> bool:
    return row.status == "failed"


def _api_is_passed(row: Execution) -> bool:
    """接口「通过」= completed 且无失败用例；completed 但有用例失败不覆盖历史失败，也不算最近成功。"""
    return row.status == "completed" and (row.failed or 0) == 0


def _group_terminal(rows, group_fn, failed_fn, passed_fn):
    """按分组判定：当前未解决（组内最近终态失败）、历史已覆盖（失败之后同组有通过）、最新失败/通过。"""
    groups: dict[str, list] = defaultdict(list)
    for row in rows:
        groups[group_fn(row)].append(row)
    covered_ids: set[int] = set()
    unresolved: list = []
    failed_rows: list = []
    passed_rows: list = []
    for items in groups.values():
        items.sort(key=lambda r: _order_key(r.started_at, r.id))
        latest = items[-1]
        if failed_fn(latest):
            unresolved.append(latest)
        seen_pass = False
        for row in reversed(items):
            if passed_fn(row):
                seen_pass = True
            elif failed_fn(row):
                failed_rows.append(row)
                if seen_pass:
                    covered_ids.add(row.id)
    order = lambda r: _order_key(r.started_at, r.id)  # noqa: E731
    unresolved.sort(key=order, reverse=True)
    failed_rows.sort(key=order, reverse=True)
    passed_rows = sorted((row for row in rows if passed_fn(row)), key=order, reverse=True)
    return unresolved, covered_ids, (failed_rows[0] if failed_rows else None), (passed_rows[0] if passed_rows else None)


def _web_anomaly_brief(run: E2ERun, projects: dict[int, str], suites: dict[int, str]) -> dict:
    return {
        "id": run.id,
        "status": run.status,
        "started_at": _iso_utc(run.started_at),
        "passed_count": run.passed_count or 0,
        "failed_count": run.failed_count or 0,
        "error_count": run.error_count or 0,
        "blocked_count": run.blocked_count or 0,
        "skipped_count": run.skipped_count or 0,
        "error_summary": run.error_summary or "",
        "project_id": run.project_id,
        "project_name": projects.get(run.project_id) if run.project_id is not None else None,
        "suite_id": run.suite_id,
        "suite_name": suites.get(run.suite_id) if run.suite_id is not None else None,
    }


def _api_anomaly_brief(row: Execution, projects: dict[int, str], environments: dict[int, str]) -> dict:
    return {
        "id": row.id,
        "name": row.name or "",
        "status": row.status,
        "started_at": _iso_utc(row.started_at),
        "passed": row.passed or 0,
        "failed": row.failed or 0,
        "skipped_stale": row.skipped_stale or 0,
        "skipped_conflict": row.skipped_conflict or 0,
        "error_summary": row.error_summary or "",
        "project_id": row.project_id,
        "project_name": projects.get(row.project_id) if row.project_id is not None else None,
        "environment_id": row.environment_id,
        "environment_name": environments.get(row.environment_id) if row.environment_id is not None else None,
    }


def build_execution_anomalies(db: Session) -> dict:
    """全量执行中的「当前未解决异常 / 历史已覆盖 / 历史未覆盖 / 最新失败·通过」（方案 71）。

    与 30 天运行脉搏口径分开计算、互不改写：
    - 分组：Web 按套件（无套件单场景按 scenario_snapshot 唯一场景；其余按 run 自身）；接口按项目，其次环境，其次执行自身；
    - 当前未解决异常：组内最近一次终态为 failed/error（接口为 failed）；
    - 历史已覆盖：failed/error 且同组之后存在终态通过（Web passed / 接口 completed）；
    - 历史未覆盖：failed/error 但不是当前未解决，且之后没有通过（被更晚失败/取消/中断取代），不得标「已覆盖」；
    - 最新失败/通过按全量终态 (started_at, id) 取；不受列表 50 条与 30 天窗口限制。
    """
    web_runs = db.query(E2ERun).filter(E2ERun.status.in_(list(WEB_TERMINAL_STATUSES))).all()
    web_unresolved, web_covered, web_latest_failed, web_latest_passed = _group_terminal(
        web_runs, _web_group_key, _web_is_failed, _web_is_passed
    )
    web_project_ids = {r.project_id for r in [*web_unresolved, web_latest_failed, web_latest_passed] if r is not None and r.project_id is not None}
    web_suite_ids = {r.suite_id for r in [*web_unresolved, web_latest_failed, web_latest_passed] if r is not None and r.suite_id is not None}
    web_projects = (
        {p.id: p.name for p in db.query(Project).filter(Project.id.in_(web_project_ids)).all()} if web_project_ids else {}
    )
    web_suites = (
        {s.id: s.name for s in db.query(E2ESuite).filter(E2ESuite.id.in_(web_suite_ids)).all()} if web_suite_ids else {}
    )
    web_latest_failed_brief = None
    if web_latest_failed is not None:
        web_latest_failed_brief = _web_anomaly_brief(web_latest_failed, web_projects, web_suites)
        web_latest_failed_brief["covered"] = web_latest_failed.id in web_covered

    api_rows = db.query(Execution).filter(Execution.status.in_(list(API_TERMINAL_STATUSES))).all()
    api_unresolved, api_covered, api_latest_failed, api_latest_passed = _group_terminal(
        api_rows, _api_group_key, _api_is_failed, _api_is_passed
    )
    api_project_ids = {r.project_id for r in [*api_unresolved, api_latest_failed, api_latest_passed] if r is not None and r.project_id is not None}
    api_env_ids = {r.environment_id for r in [*api_unresolved, api_latest_failed, api_latest_passed] if r is not None and r.environment_id is not None}
    api_projects = (
        {p.id: p.name for p in db.query(Project).filter(Project.id.in_(api_project_ids)).all()} if api_project_ids else {}
    )
    api_environments = (
        {e.id: e.name for e in db.query(Environment).filter(Environment.id.in_(api_env_ids)).all()} if api_env_ids else {}
    )
    api_latest_failed_brief = None
    if api_latest_failed is not None:
        api_latest_failed_brief = _api_anomaly_brief(api_latest_failed, api_projects, api_environments)
        api_latest_failed_brief["covered"] = api_latest_failed.id in api_covered

    return {
        "web": {
            "unresolved": [_web_anomaly_brief(run, web_projects, web_suites) for run in web_unresolved],
            "covered_failed_ids": sorted(web_covered),
            "latest_failed": web_latest_failed_brief,
            "latest_passed": _web_anomaly_brief(web_latest_passed, web_projects, web_suites) if web_latest_passed is not None else None,
        },
        "api": {
            "unresolved": [_api_anomaly_brief(row, api_projects, api_environments) for row in api_unresolved],
            "covered_failed_ids": sorted(api_covered),
            "latest_failed": api_latest_failed_brief,
            "latest_passed": _api_anomaly_brief(api_latest_passed, api_projects, api_environments) if api_latest_passed is not None else None,
        },
    }


def build_executions(db: Session) -> dict:
    """执行概况（近 30 天，两域统一口径）：接口执行 + E2E 执行 + run 级/项级合并。

    - 窗口：`started_at >= utcnow - 30d`（UTC）；`started_at` 为空排除并计入 `excluded_no_started_at`（两域合计）；
    - run 级分母 = 终态 run 数（E2E：passed/failed/error/cancelled/interrupted；接口：completed/failed/cancelled）；
      分子 = 通过（E2E passed / 接口 completed）；cancelled/interrupted 入分母并单列、不并入 failed；
    - 项级分母 = passed + failed（不含 skipped）；E2E failed = failed_count+error_count，skipped = blocked+skipped；
      接口 skipped = skipped_stale + skipped_conflict；
    - 分母 0 → rate=null；rate 保留 4 位小数。
    """
    since = datetime.utcnow() - timedelta(days=WINDOW_DAYS)
    e2e = compute_e2e_run_stats(db, project_id=0, window_days=WINDOW_DAYS)

    api_rows = db.query(Execution).filter(Execution.started_at >= since).all()
    api_no_started = db.query(func.count(Execution.id)).filter(Execution.started_at.is_(None)).scalar() or 0
    api_status = Counter(item.status for item in api_rows)
    api_completed = api_status["completed"]
    api_failed = api_status["failed"]
    api_cancelled = api_status["cancelled"]
    api_terminal = sum(api_status[status] for status in API_TERMINAL_STATUSES)
    api = {
        "runs": len(api_rows),
        "terminal_runs": api_terminal,
        "completed_runs": api_completed,
        "failed_runs": api_failed,
        "cancelled_runs": api_cancelled,
        "items_passed": sum(item.passed or 0 for item in api_rows),
        "items_failed": sum(item.failed or 0 for item in api_rows),
        "skipped": sum((item.skipped_stale or 0) + (item.skipped_conflict or 0) for item in api_rows),
    }

    # E2E：failed_runs = failed + error（「存在失败」口径）；error_runs 单列其中 error
    web_failed = e2e["failed"] + e2e["error"]
    web = {
        "runs": e2e["runs"],
        "terminal_runs": e2e["terminal"],
        "passed_runs": e2e["passed"],
        "failed_runs": web_failed,
        "error_runs": e2e["error"],
        "cancelled_runs": e2e["cancelled"],
        "interrupted_runs": e2e["interrupted"],
        "items_passed": e2e["items_passed"],
        "items_failed": e2e["items_failed"],
        "skipped": e2e["items_skipped"],
    }

    run_passed = web["passed_runs"] + api["completed_runs"]
    run_failed = web["failed_runs"] + api["failed_runs"]
    run_cancelled = web["cancelled_runs"] + api["cancelled_runs"]
    run_interrupted = web["interrupted_runs"]
    run_terminal = web["terminal_runs"] + api["terminal_runs"]
    run_level = {
        "runs": web["runs"] + api["runs"],
        "terminal": run_terminal,
        "passed": run_passed,
        "failed": run_failed,
        "cancelled": run_cancelled,
        "interrupted": run_interrupted,
        "rate": round(run_passed / run_terminal, 4) if run_terminal else None,
        "denominator": "terminal_runs",
    }

    item_passed = web["items_passed"] + api["items_passed"]
    item_failed = web["items_failed"] + api["items_failed"]
    item_denominator = item_passed + item_failed
    item_level = {
        "passed": item_passed,
        "failed": item_failed,
        "rate": round(item_passed / item_denominator, 4) if item_denominator else None,
        "denominator": "passed+failed",
    }

    return {
        "api": api,
        "web": web,
        "run_level": run_level,
        "item_level": item_level,
        "excluded_no_started_at": api_no_started + e2e["excluded_no_started_at"],
        # 全量异常判定（不受 30 天窗口 / 列表 50 条限制）；运行脉搏 30 天统计口径保持不变
        "anomalies": build_execution_anomalies(db),
    }


# ---------------------------------------------------------------- projects


def _run_brief(run: E2ERun | None) -> dict | None:
    if run is None:
        return None
    # 方案 71：补计数，供项目动态准确区分「全部通过 / 用例有失败 / 执行失败 / 执行异常」
    return {
        "id": run.id,
        "status": run.status,
        "started_at": _iso_utc(run.started_at),
        "passed_count": run.passed_count or 0,
        "failed_count": run.failed_count or 0,
        "error_count": run.error_count or 0,
    }


def _execution_brief(execution: Execution | None) -> dict | None:
    if execution is None:
        return None
    return {
        "id": execution.id,
        "status": execution.status,
        "started_at": _iso_utc(execution.started_at),
        "passed": execution.passed or 0,
        "failed": execution.failed or 0,
    }


def build_projects(db: Session) -> list[dict]:
    """项目动态数组：非归档项目（id desc），资产总数复用 count provider（与 `/projects` 同源）。

    补充口径：
    - `*_needs_review` = 非失效待复核（与资产卡待复核 / `review_status=needs_review&stale=false` 落点一致）；
    - `requirements_stale` = 非软删 stale 需求（含任意状态）；
    - `e2e_runs` / `executions` = 该项目全部历史（E2E run 无软删；执行记录不可变历史不删）；
    - `latest_web_run` / `latest_api_execution` = 该项目最新一条（id desc），无则 null。
    """
    projects = db.query(Project).filter(Project.status != "archived").order_by(Project.id.desc()).all()
    rows: list[dict] = []
    for project in projects:
        counts = project_assets.project_asset_counts(db, project.id)
        missing = [key for key in PROJECT_REQUIRED_COUNT_KEYS if key not in counts]
        if missing:
            raise RuntimeError(f"项目资产计数 provider 缺失: {', '.join(missing)}")
        requirement_base = db.query(Requirement).filter(
            Requirement.project_id == project.id, Requirement.deleted_at.is_(None)
        )
        testpoint_base = db.query(TestPoint).filter(
            TestPoint.project_id == project.id, TestPoint.deleted_at.is_(None)
        )
        testcase_base = db.query(TestCase).filter(
            TestCase.project_id == project.id, TestCase.deleted_at.is_(None)
        )
        scenario_base = db.query(E2EScenario).filter(
            E2EScenario.project_id == project.id, E2EScenario.deleted_at.is_(None)
        )
        latest_web_run = (
            db.query(E2ERun).filter(E2ERun.project_id == project.id).order_by(E2ERun.id.desc()).first()
        )
        latest_api_execution = (
            db.query(Execution).filter(Execution.project_id == project.id).order_by(Execution.id.desc()).first()
        )
        rows.append(
            {
                "id": project.id,
                "name": project.name,
                "status": project.status,
                "documents": counts["documents"],
                "requirements": counts["requirements"],
                "requirements_needs_review": requirement_base.filter(
                    Requirement.review_status == "needs_review", _non_stale(Requirement)
                ).count(),
                "requirements_stale": requirement_base.filter(Requirement.stale.is_(True)).count(),
                "testpoints": counts["testpoints"],
                "testpoints_needs_review": testpoint_base.filter(
                    TestPoint.review_status == "needs_review", _non_stale(TestPoint)
                ).count(),
                "testcases": counts["testcases"],
                "testcases_needs_review": testcase_base.filter(
                    TestCase.status == "needs_review", _non_stale(TestCase)
                ).count(),
                "e2e_scenarios": counts["e2e_scenarios"],
                "e2e_scenarios_draft": scenario_base.filter(E2EScenario.review_status == "draft").count(),
                "e2e_suites": counts["e2e_suites"],
                "e2e_runs": counts["e2e_runs"],
                "executions": counts["executions"],
                "latest_web_run": _run_brief(latest_web_run),
                "latest_api_execution": _execution_brief(latest_api_execution),
            }
        )
    return rows


# ---------------------------------------------------------------- 聚合入口

def get_dashboard_summary(db: Session) -> dict:
    """工作台首页只读聚合（唯一入口）：纯读，无副作用；失败按 source 独立降级。

    source 顺序固定：assets → clarifications → e2e → executions → projects；每个 source 独立 try/except：
    失败源置 null 并写 errors[{source,message}]，其余源照常返回（本函数不因单源失败抛 500）。
    注：builder 在函数内按模块全局名解析，便于测试 monkeypatch 单个 source。
    """
    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    payload: dict = {"generated_at": generated_at, "window_days": WINDOW_DAYS}
    errors: list[dict] = []
    source_builders = (
        ("assets", build_assets),
        ("clarifications", build_clarifications),
        ("e2e", build_e2e),
        ("executions", build_executions),
        ("projects", build_projects),
    )
    for source, builder in source_builders:
        try:
            payload[source] = builder(db)
        except Exception as exc:  # noqa: BLE001 — 单源失败不拖垮整个端点（失败显式暴露，不伪装 0）
            logger.exception("dashboard summary source failed: source=%s", source)
            # 源可能因 SQL 异常留下坏事务：回滚后其余源仍可正常查询（本端点纯只读，回滚无副作用）
            try:
                db.rollback()
            except Exception:  # noqa: BLE001
                pass
            payload[source] = None
            errors.append({"source": source, "message": _error_message(exc)})
    payload["errors"] = errors
    return payload
