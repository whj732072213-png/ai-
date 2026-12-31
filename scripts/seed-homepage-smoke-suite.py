#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「工作台首页 2.0 冒烟套件」幂等种子 + 动态期望生成 + 真实 Runner 执行 + 证据归档。

任务来源：docs/plans/71（T3 首页冒烟测试集）、docs/test-reports/review/20261215-homepage-audit/smoke-scenarios.md。

做什么（幂等，可重复执行）：
  1. 找到/创建项目「平台自测（工作台 UI 自检）」与只读环境（默认生产 8000 / 项目 6 / 环境 4；支持 ATP_BASE_URL 指向沙箱 8100）；
  2. 在**执行写入之前**抓取 API 快照（summary / runs feed / executions feed / review-records / jobs / AI），
     按「方案 71 服务端 anomalies 契约」推断本次 run 期间的期望值（当前未解决异常、已覆盖/历史未覆盖、治理三口径、
     待办队列、最近处理/最近操作/全部记录、资产矩阵、项目动态、状态带等），并预测本次 run 的 run_id（max+1）；
  3. 生成 13 条只读（requires_write=false）场景并入库、批量审核通过；最后写入套件（编辑）——
     因此「最近处理 / 最近操作首行 / 全部记录首行」稳定落在 `编辑测试套件「工作台首页 2.0 冒烟套件」`；
  4. 不写业务数据、不改旧套件「工作台 UI 自测套件」与 wb-self-* 场景；不改产品代码/数据库；
  5. 创建并轮询一次真实 Runner run（smoke 模式），把 run 摘要、逐场景结果、失败步骤/截图/trace/console/network 证据
     归档到 `docs/test-reports/review/20261215-homepage-audit/smoke/`（可用 ATP_SMOKE_OUT 覆盖）。

只读保证：
  - 所有 click 目标为 role=button/tab 或 text 定位器，且可访问名/文本**不含**服务端写词
    （保存/提交/新增/创建/删除/恢复/确认/通过/驳回/生成/审核/执行/上传/…；见 backend/app/e2e/validation.py WRITE_KEYWORDS）；
  - 因此场景可由服务端判定 `requires_write=false`；种子脚本会回读每个场景的 `requires_write`，若非 False 直接失败并指出 code；
  - 产品中不可避免含写词的入口（上传文档 / 待审核 Web 场景 / 去确认待回溯 / 去恢复失效 / 信号条·最近执行·项目最近执行点击）
    不在平台场景内点击：平台场景只断言结构/文案/语义，真实落点由只读辅助脚本 `e2e-runner/scripts/homepage-smoke-*.mjs` 验证。

依赖后端方案 71 契约（部署后才有）：
  - `GET /api/dashboard/summary` 的 `executions.anomalies`（web/api：unresolved / covered_failed_ids / latest_failed{covered} / latest_passed）
  - `clarifications.by_scope_requirements`（已通过待回溯落点需求数）
  - `projects[].latest_web_run` 带 passed_count/failed_count/error_count
若后端未部署该契约，脚本在生成期望前会明确失败（不猜、不硬编码 112/124/2938/#2/#34 等仅生产值）。

环境变量：
  ATP_BASE_URL            默认 http://127.0.0.1:8000（沙箱试跑：http://127.0.0.1:8100）
  ATP_SMOKE_OUT           证据输出目录（默认 docs/test-reports/review/20261215-homepage-audit/smoke）
  ATP_SMOKE_RUN_LABEL     本次 run 摘要文件名前缀（默认 run）
  ATP_SMOKE_SKIP_RUN=1    只建/更新场景与套件、不创建 run（用于预检）
  ATP_SMOKE_DRY_RUN=1     只读预演：抓快照并打印/落盘将生成的场景与期望，不写任何数据
  ATP_SMOKE_E2E_RUNS_ROOT 覆盖 Runner 证据根（默认按端口：8000→backend/storage/e2e/runs；8100→backend/storage/e2e-sandbox/e2e-runs）
  ATP_SMOKE_WAIT_TIMEOUT  等待 run 终态的最长秒数（默认 1200）
  ATP_SMOKE_RUN_CONFIG    JSON 覆盖 run config（默认 timeout_ms=60000, navigation_timeout_ms=45000, overall_timeout_ms=1200000）
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("ATP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
OUT = Path(
    os.environ.get(
        "ATP_SMOKE_OUT",
        str(ROOT / "docs" / "test-reports" / "review" / "20261215-homepage-audit" / "smoke"),
    )
)
RUN_LABEL = os.environ.get("ATP_SMOKE_RUN_LABEL", "run")
DRY_RUN = os.environ.get("ATP_SMOKE_DRY_RUN") == "1"
SKIP_RUN = os.environ.get("ATP_SMOKE_SKIP_RUN") == "1"
WAIT_TIMEOUT = int(os.environ.get("ATP_SMOKE_WAIT_TIMEOUT", "1200"))

PROJECT_NAME = "平台自测（工作台 UI 自检）"
PROJECT_DESC = "存放工作台首页 UI 自测 / 冒烟场景（只读，可在 Web UI 自动化中运行）"
SUITE_NAME = "工作台首页 2.0 冒烟套件"
SUITE_DESC = (
    "工作台首页 2.0（Signal Desk）只读冒烟：NOW/运行脉搏/信号条/待处理队列与治理/最近处理·执行·操作/资产链路与矩阵/"
    "项目动态/状态带与任务抽屉/AI 检测；13 条场景，按 API 实时取数生成期望"
)
ENV_NAME = "平台自测（工作台）"
ENV_CODE = "workbench-self"


def _default_runs_root() -> Path:
    explicit = os.environ.get("ATP_SMOKE_E2E_RUNS_ROOT", "").strip()
    if explicit:
        return Path(explicit)
    if ":8100" in BASE or BASE.endswith("8100"):
        return ROOT / "backend" / "storage" / "e2e-sandbox" / "e2e-runs"
    return ROOT / "backend" / "storage" / "e2e" / "runs"


E2E_RUNS_ROOT = _default_runs_root()

OUT.mkdir(parents=True, exist_ok=True)


# ============================================================================
# 0. HTTP / 时间 / 文本工具
# ============================================================================
def req(method: str, path: str, payload=None, timeout: int = 90):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, (json.loads(body) if body else None)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"detail": body[:500]}
        return error.code, parsed


def get_json(path: str, timeout: int = 60):
    status, data = req("GET", path, timeout=timeout)
    if status >= 300:
        raise RuntimeError(f"GET {path} -> HTTP {status}: {str(data)[:300]}")
    return data


def get_items(path: str, key: str = "items"):
    data = get_json(path)
    return data.get(key, []) if isinstance(data, dict) else data


def parse_time(value):
    if not value:
        return 0.0
    text = str(value).strip()
    normalized = re.sub(r"Z$", "+00:00", text)
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def fmt_ratio(rate) -> str:
    if rate is None:
        return "—"
    try:
        value = float(rate)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(value):
        return "—"
    return f"{math.floor(value * 1000 + 0.5) / 10:g}%"


def fmt_int(value) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)


def distinct(seq):
    out = []
    for item in seq:
        if item and item not in out:
            out.append(item)
    return out


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


# ============================================================================
# 1. Runner DSL 构造器（与 e2e-runner/src/schema.mjs 对齐；只使用白名单动作/定位器）
# ============================================================================
def CSS(name: str):
    return {"type": "css", "name": name}


def TEXT(name: str, exact=None):
    target = {"type": "text", "name": name}
    if exact is not None:
        target["exact"] = exact
    return target


def ROLE(name: str, role: str = "button", exact=None):
    target = {"type": "role", "role": role, "name": name}
    if exact is not None:
        target["exact"] = exact
    return target


def TAB(name: str):
    return {"type": "role", "role": "tab", "name": name, "exact": True}


def LABEL(name: str):
    return {"type": "label", "name": name}


def nav(url: str):
    return {"action": "navigate", "url": url}


def wait(target, state: str = "visible"):
    return {"action": "wait_for", "target": target, "state": state}


def atext(target, expected: str, exact: bool = True):
    return {"action": "assert_text", "target": target, "expected": expected, "exact": exact}


def acount(target, expected: int):
    return {"action": "assert_count", "target": target, "expected": expected}


def avis(target):
    return {"action": "assert_visible", "target": target}


def ahidden(target):
    return {"action": "assert_hidden", "target": target}


def aurl(expected: str):
    return {"action": "assert_url", "expected": expected}


def avalue(target, expected: str):
    return {"action": "assert_value", "target": target, "expected": expected}


def click(target, match=None, index=None, scope=None):
    step = {"action": "click", "target": target}
    if match:
        step["match"] = match
    if index is not None:
        step["index"] = index
    if scope:
        step["scope"] = scope
    return step


def scope_container(css: str):
    return {"type": "container", "locator": CSS(css)}


H1 = CSS("h1.title")
ROW = CSS(".el-table__row")
DRAWER = CSS(".el-drawer")

# 服务端写词（与 backend/app/e2e/validation.py WRITE_KEYWORDS 同步；种子生成后自检 click 目标不使用写词）
WRITE_KEYWORDS = (
    "保存", "提交", "新增", "创建", "删除", "禁用", "启用", "恢复", "确认",
    "通过", "驳回", "拆分", "合并", "重新生成", "生成", "审核", "发布", "审批",
    "锁定", "执行", "导入", "上传", "重置", "清空", "撤销",
    "save", "submit", "create", "add", "delete", "remove", "update", "disable",
    "enable", "restore", "confirm", "approve", "reject", "split", "merge",
    "generate", "review", "publish", "lock", "run", "execute", "import",
    "upload", "reset", "clear",
)
NAV_KEYWORDS = ("菜单", "列表", "详情", "返回", "首页", "导航", "查看", "刷新", "取消", "关闭")


def _has_keyword(text: str, keywords) -> bool:
    lowered = text.lower()
    for keyword in keywords:
        if keyword.isascii():
            if re.search(rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])", lowered):
                return True
        elif keyword in text:
            return True
    return False


def _target_text(target: dict) -> str:
    return " ".join(
        str(target.get(key)).strip()
        for key in ("name", "value", "role")
        if isinstance(target.get(key), str) and str(target.get(key)).strip()
    )


def click_write_risk(step: dict) -> str | None:
    """静态预估 click 是否会被服务端写判定命中（仅用于种子自检；最终以服务端 requires_write 为准）。"""
    if step.get("action") != "click":
        return None
    target = step.get("target") or {}
    text = _target_text(target)
    if text and _has_keyword(text, WRITE_KEYWORDS):
        return f"目标文案命中写词: {text}"
    if target.get("type") in ("css", "test_id") and not _has_keyword(text, NAV_KEYWORDS):
        return f"CSS/test_id 点击无法证明只读: {text}"
    return None


# ============================================================================
# 2. 快照与期望模型（按方案 71 契约；所有数字来自 API 动态取数）
# ============================================================================
TERMINAL_WEB = ("passed", "failed", "error", "cancelled", "interrupted")
TERMINAL_API = ("completed", "failed", "cancelled")
GOV_KINDS = [
    ("general", "信息不足/待确认", "信息不足"),
    ("duplicate", "疑似重复质疑点", "疑似重复质疑点"),
    ("incomplete", "不完整质疑点", "不完整质疑点"),
    ("inconsistency", "不一致质疑点", "不一致质疑点"),
    ("ambiguity", "歧义质疑点", "歧义质疑点"),
    ("infeasible", "不可行质疑点", "不可行质疑点"),
]
# 工作台源码（DashboardView.vue）常量镜像
PROJECT_MAX_ROWS = 5
RECENT_VISIBLE_ROWS = 5
RECENT_FETCH_LIMIT = 20  # DashboardView.fetchRecent: listReviewRecords(20, {lite:true})（方案 71 由 10 调整）
RECENT_DRAWER_PAGE_SIZE = 200
RECENT_MERGE_WINDOW_MS = 30 * 60 * 1000
EDIT_LIKE_ACTIONS = ("edit", "update")
HANDLING_ACTIONS = {
    "approve", "reject", "review", "edit", "update", "merge", "rollback", "resplit",
    "resplit_reopen", "revive_blocked", "conflict_acked", "conflict_cleared", "reconfirm_source",
}
ACTION_LABELS = {
    "create": "新建", "edit": "编辑", "update": "编辑", "delete": "删除", "approve": "通过",
    "reject": "驳回", "merge": "合并", "rollback": "回滚", "review": "评审", "clone": "复制",
    "stale": "标记失效", "resplit": "拆分", "resplit_reopen": "重新开放并拆分", "revive_blocked": "阻止自动复活",
    "soft_delete": "删除", "ownership_assign": "批量归属", "restore": "恢复", "batch_restore": "批量恢复",
    "conflict_acked": "确认冲突", "conflict_cleared": "冲突已清除", "reconfirm_source": "重新确认来源",
}
TARGET_TYPE_LABELS = {
    "requirement": "需求", "test_point": "测试点", "testpoint": "测试点", "test_case": "用例",
    "document": "文档", "project": "项目", "environment": "接口环境", "evaluation_result": "评测结果",
    "e2e_environment": "Web 环境", "e2e_scenario": "测试场景", "e2e_suite": "测试套件",
    "e2e_source_config": "源码扫描配置", "business_rule": "业务规则", "mixed": "评测任务",
}


def web_brief_view(run: dict) -> dict:
    failed = (run.get("failed_count") or 0) + (run.get("error_count") or 0)
    return {
        "kind": "web",
        "kind_label": "Web 执行",
        "id": int(run["id"]),
        "name": "Web 执行",
        "status": run.get("status") or "",
        "passed": run.get("passed_count") or 0,
        "failed": failed,
        "failed_count": run.get("failed_count") or 0,
        "error_count": run.get("error_count") or 0,
        "skipped": (run.get("blocked_count") or 0) + (run.get("skipped_count") or 0),
        "context": " · ".join(distinct([run.get("project_name"), run.get("suite_name")])),
        "projectName": run.get("project_name") or "",
        "suiteName": run.get("suite_name") or "",
        "environmentName": "",
        "route": f"/e2e/runs?id={run['id']}",
        "time": parse_time(run.get("started_at")),
        "detail": run.get("error_summary") or "",
        "covered": bool(run.get("covered")),
    }


def api_brief_view(row: dict) -> dict:
    skipped = (row.get("skipped_stale") or 0) + (row.get("skipped_conflict") or 0)
    return {
        "kind": "api",
        "kind_label": "接口执行",
        "id": int(row["id"]),
        "name": "接口执行",
        "status": row.get("status") or "",
        "passed": row.get("passed") or 0,
        "failed": row.get("failed") or 0,
        "failed_count": row.get("failed") or 0,
        "error_count": 0,
        "skipped": skipped,
        "context": " · ".join(distinct([row.get("project_name"), row.get("environment_name")])),
        "projectName": row.get("project_name") or "",
        "suiteName": "",
        "environmentName": row.get("environment_name") or "",
        "route": f"/executions?id={row['id']}",
        "time": parse_time(row.get("started_at")),
        "detail": row.get("error_summary") or "",
        "covered": bool(row.get("covered")),
    }


def web_status_text(status: str) -> str:
    return {
        "passed": "全部通过", "failed": "执行失败", "error": "执行异常", "cancelled": "已取消",
        "interrupted": "已中断", "running": "执行中", "queued": "排队中", "preparing": "准备中",
    }.get(status, status or "未知状态")


def api_status_text(row: dict) -> str:
    status = row.get("status") or ""
    failed = row.get("failed") or 0
    if status == "completed":
        return "用例有失败" if failed > 0 else "全部通过"
    if status == "failed":
        return "执行失败" if failed > 0 else "执行异常"
    return {"running": "执行中", "pending": "等待中", "cancelled": "已取消"}.get(status, status or "未知状态")


def web_failed_label(run: dict) -> str:
    failed = run.get("failed_count") or 0
    errors = run.get("error_count") or 0
    if failed and errors:
        return "执行失败"
    if errors:
        return "执行异常"
    return "执行失败" if failed else "执行失败"


def project_latest_target(project: dict) -> dict | None:
    web = project.get("latest_web_run")
    api = project.get("latest_api_execution")
    cands = []
    if web:
        cands.append({"kind": "web", "run": web})
    if api:
        cands.append({"kind": "api", "run": api})
    if not cands:
        return None
    cands.sort(key=lambda c: (parse_time(c["run"].get("started_at")), c["run"].get("id") or 0), reverse=True)
    picked = cands[0]
    status = picked["run"].get("status") or ""
    label = "未完成"
    if picked["kind"] == "web":
        label = {
            "passed": "全部通过", "failed": "执行失败", "error": "执行异常", "cancelled": "已取消",
            "interrupted": "已中断", "running": "执行中", "queued": "排队中", "preparing": "准备中",
        }.get(status, "未完成")
    else:
        failed = picked["run"].get("failed") or 0
        if status == "completed":
            label = "用例有失败" if failed > 0 else "全部通过"
        elif status == "failed":
            label = "执行失败" if failed > 0 else "执行异常"
        elif status == "cancelled":
            label = "已取消"
        elif status == "running":
            label = "执行中"
        elif status == "pending":
            label = "等待中"
    return {
        "kind": picked["kind"],
        "id": int(picked["run"]["id"]),
        "label": label,
        "route": f"/e2e/runs?id={picked['run']['id']}" if picked["kind"] == "web" else f"/executions?id={picked['run']['id']}",
        "aria": f"查看项目「{project['name']}」最近一次执行 #{picked['run']['id']}",
    }


def project_stat_parts(p: dict) -> list[str]:
    parts: list[str] = []
    has_any = any(
        (p.get(k) or 0) > 0
        for k in ("documents", "requirements", "testpoints", "testcases", "e2e_scenarios", "e2e_suites", "e2e_runs", "executions")
    )
    if not has_any:
        return ["暂无资产"]
    if (p.get("documents") or 0) > 0:
        parts.append(f"文档 {p['documents']}")
        if (p.get("requirements") or 0) == 0:
            parts.append("需求未分析")
    if (p.get("requirements") or 0) > 0:
        parts.append(f"需求 {p['requirements']}")
        if (p.get("requirements_needs_review") or 0) > 0:
            parts.append(f"需求待复核 {p['requirements_needs_review']}")
        if (p.get("requirements_stale") or 0) > 0:
            parts.append(f"需求已失效 {p['requirements_stale']}")
    if (p.get("testpoints") or 0) > 0:
        parts.append(f"测试点 {p['testpoints']}")
        if (p.get("testpoints_needs_review") or 0) > 0:
            parts.append(f"测试点待复核 {p['testpoints_needs_review']}")
    if (p.get("testcases") or 0) > 0:
        parts.append(f"用例 {p['testcases']}")
        if (p.get("testcases_needs_review") or 0) > 0:
            parts.append(f"用例待复核 {p['testcases_needs_review']}")
    if (p.get("e2e_scenarios") or 0) > 0:
        parts.append(f"Web 场景 {p['e2e_scenarios']}")
        if (p.get("e2e_scenarios_draft") or 0) > 0:
            parts.append(f"场景待审 {p['e2e_scenarios_draft']}")
    if (p.get("e2e_suites") or 0) > 0:
        parts.append(f"套件 {p['e2e_suites']}")
    if (p.get("e2e_runs") or 0) > 0:
        parts.append(f"执行 {p['e2e_runs']}")
    if (p.get("executions") or 0) > 0:
        parts.append(f"接口执行 {p['executions']}")
    return parts


def project_main_route(p: dict) -> str:
    if (p.get("documents") or 0) > 0:
        return f"/documents?project_id={p['id']}"
    if any((p.get(k) or 0) > 0 for k in ("e2e_scenarios", "e2e_suites", "e2e_runs", "executions")):
        return f"/e2e/scenarios?project_id={p['id']}"
    return "/projects"


def project_aria(p: dict) -> str:
    if (p.get("documents") or 0) > 0:
        target = "文档中心"
    elif any((p.get(k) or 0) > 0 for k in ("e2e_scenarios", "e2e_suites", "e2e_runs", "executions")):
        target = "Web 场景"
    else:
        target = "项目管理"
    extras = []
    if (p.get("requirements") or 0) > 0:
        extras.append("需求覆盖可在「执行与质量 → 需求覆盖报告」按项目查看")
    return f"项目「{p['name']}」：点击打开{target}" + (f"；{extras[0]}" if extras else "")


def action_route_for(target_type: str, target_id: int) -> str:
    has_id = isinstance(target_id, int) and target_id > 0
    mapping = {
        "e2e_scenario": (f"/e2e/scenarios?scenario_id={target_id}" if has_id else "/e2e/scenarios"),
        "e2e_environment": (f"/e2e/environments?project_id=0&environment_id={target_id}" if has_id else "/e2e/environments"),
        "e2e_suite": (f"/e2e/suites?project_id=0&suite_id={target_id}" if has_id else "/e2e/suites"),
        "e2e_source_config": "/e2e/source",
        "environment": (f"/environments?project_id=0&environment_id={target_id}" if has_id else "/environments"),
        "evaluation_result": "/evaluations",
        "mixed": "/evaluations",
        "project": (f"/projects?project_id={target_id}" if has_id else "/projects"),
        "document": (f"/documents?project_id=0&document_id={target_id}" if has_id else "/documents?project_id=0"),
        "requirement": (
            f"/requirements?review_status=all&project_id=0&requirement_id={target_id}" if has_id
            else "/requirements?review_status=all&project_id=0"
        ),
        "business_rule": "/requirements?review_status=all&project_id=0",
        "test_point": (f"/testpoints?review_status=all&project_id=0&testpoint_id={target_id}" if has_id else "/testpoints?review_status=all&project_id=0"),
        "testpoint": (f"/testpoints?review_status=all&project_id=0&testpoint_id={target_id}" if has_id else "/testpoints?review_status=all&project_id=0"),
        "test_case": (f"/testcases?status=all&project_id=0&case_id={target_id}" if has_id else "/testcases?status=all&project_id=0"),
    }
    return mapping.get(target_type, "/")


def group_work_items(snap: dict, ctx: dict) -> dict:
    """按 DashboardView.allWorkItems/queueRows 的最新契约复算待办模型（输入均为 API 动态数据）。"""
    summary = snap["summary"]
    assets = summary["assets"]
    clar = summary["clarifications"]
    e2e = summary["e2e"]
    projects = ctx["projects"]
    anomalies = ctx["anomalies"]
    unresolved = ctx["unresolved"]
    gov = ctx["governance"]
    items: list[dict] = []

    def make(key, title, count, count_unit, count_text, impact, priority, kind, wide_only, action_label, action_aria, action_route, extra=None):
        item = {
            "key": key, "title": title, "count": count, "count_unit": count_unit, "count_text": count_text,
            "impact": impact, "priority": priority, "kind": kind, "wide_only": wide_only,
            "action_label": action_label, "action_aria": action_aria, "action_route": action_route,
        }
        if extra:
            item.update(extra)
        return item

    # 空库引导（当前数据不会触发；保留以精确复算）
    onboarding = False
    if (assets["projects"]["total"] or 0) == 0:
        onboarding = True
        items.append(make("next-create-project", "创建第一个项目", 0, "个项目", "当前 0 个项目",
                          "还没有项目；项目是文档、需求、测试点与执行资产的归属容器", 1200, "next", False,
                          "去创建", "去创建第一个项目", "/projects"))
    elif (assets["documents"]["total"] or 0) == 0:
        onboarding = True
        items.append(make("next-upload-doc", "上传第一份需求/接口文档", 0, "份文档", "当前 0 份文档",
                          "还没有文档；上传后才能进行 AI 需求分析或接口测试设计", 1200, "next", False,
                          "去上传", "去上传第一份文档", "/documents?upload=1"))
    elif (assets["requirements"]["total"] or 0) == 0:
        onboarding = True
        doc_proj = next((p for p in projects if (p.get("documents") or 0) > 0), None)
        items.append(make("next-analyze-doc", "对需求文档进行 AI 需求分析", 0, "条需求", "当前 0 条需求",
                          f"已有 {assets['documents']['total']} 份文档，尚未分析出需求", 1200, "next", False,
                          "去分析", "去对需求文档进行 AI 需求分析",
                          f"/requirements?project_id={doc_proj['id']}" if doc_proj else "/documents?project_id=0"))

    # 执行失败：仅当前未解决异常进入待办；计数=当前未解决数
    if unresolved:
        top = unresolved[0]
        count = len(unresolved)
        api_unres = sum(1 for a in unresolved if a["kind"] == "api")
        web_unres = sum(1 for a in unresolved if a["kind"] == "web")
        label_name = "Web 执行记录" if top["kind"] == "web" else "接口执行记录"
        meta = f"{label_name} #{top['id']}" + (f"「{top['context']}」" if top["context"] else "")
        if top["kind"] == "api":
            if web_unres:
                meta += f" · Web {web_unres} 项"
        elif api_unres:
            meta += f" · 接口 {api_unres} 项"
        meta += " · 只算待处理失败"
        if top["kind"] == "api":
            action_label, action_aria = "查看详情", f"查看失败接口执行 #{top['id']} 的详情"
        else:
            action_label, action_aria = "查看报告", f"查看失败 Web 执行 #{top['id']} 的报告"
        items.append(make(
            "exec-failed", "执行失败", count, "项", f"待处理 {count} 项",
            f"待处理失败：{top['kind_label']} #{top['id']}；需要先看失败报告找原因",
            1000 + min(count, 99), "exec", False,
            action_label, action_aria, top["route"],
            {"meta": meta, "count_tone": "danger"},
        ))

    # 待复核 / 待审核（同源码顺序与优先级）
    if (assets["requirements"]["needs_review"] or 0) > 0:
        n = assets["requirements"]["needs_review"]
        items.append(make("review-requirements", "待复核需求", n, "条", f"{n} 条",
                          "未复核通过将阻断下游测试设计，通过后锁定基线", 900 + min(n, 99), "review", False,
                          "去复核", f"去复核待复核需求 {n} 条",
                          "/requirements?review_status=needs_review&stale=0&project_id=0"))
    if (assets["testcases"]["needs_review"] or 0) > 0:
        n = assets["testcases"]["needs_review"]
        items.append(make("review-testcases", "待复核用例", n, "条", f"{n} 条",
                          "未复核用例不参与执行与导出，影响验证闭环", 800 + min(n, 99), "review", False,
                          "去复核", f"去复核待复核用例 {n} 条",
                          "/testcases?status=needs_review&stale=0&project_id=0"))
    if (assets["testpoints"]["needs_review"] or 0) > 0:
        n = assets["testpoints"]["needs_review"]
        items.append(make("review-testpoints", "待复核测试点", n, "条", f"{n} 条",
                          "未确认测试点不会生成功能用例，影响测试设计覆盖", 700 + min(n, 99), "review", False,
                          "去复核", f"去复核待复核测试点 {n} 条",
                          "/testpoints?review_status=needs_review&stale=0&project_id=0"))
    if (e2e.get("pending_review") or 0) > 0:
        n = e2e["pending_review"]
        items.append(make("review-e2e-scenarios", "待审核 Web 场景", n, "个", f"{n} 个",
                          "未审核场景不能加入套件执行，影响 Web 回归覆盖", 600 + min(n, 99), "review", False,
                          "去审核", f"去审核待审核 Web 场景 {n} 个",
                          "/e2e/scenarios?review_status=draft&project_id=0"))

    # 治理（5 类，可处理=0 也给入口；actionReq 优先）
    for row in gov["rows"]:
        actionable = row["actionable"]
        action_req = row["action_req"]
        kind = row["kind"]
        aria_kind = "信息不足" if kind == "general" else row["label"]
        if actionable <= 0:
            req_count = row["req_count"]
            action_label = f"查看 {req_count} 条需求" if req_count else "查看相关需求"
            # 文案最终版（index-BtU9fLOl.js）：ariaKind 已含「质疑点」，不再重复拼接
            view_kind = "信息不足/待确认" if kind == "general" else aria_kind
            action_aria = (
                f"查看{view_kind}涉及的需求 {req_count} 条" if req_count else f"查看{view_kind}涉及的需求"
            )
            route = f"/requirements?review_status=all&clarification_kind={kind}&project_id=0"
        else:
            if isinstance(action_req, int) and action_req > 0:
                action_label = f"去处理 {action_req} 条需求"
                action_aria = f"去处理{aria_kind} {action_req} 条需求"
            else:
                action_label = f"去处理 {actionable} 条"
                action_aria = f"去处理{aria_kind} {actionable} 条"
            route = f"/requirements?review_status=needs_review&stale=0&clarification_kind={kind}&project_id=0"
        impact = (
            row["impact"] if actionable > 0
            else f"{row['impact']}；当前无可直接处理项（位于草稿 {row['scope']['on_draft']} / 已通过 {row['scope']['on_approved']} / 已失效 {row['scope']['on_stale']}）"
        )
        items.append(make(
            f"gov-{kind}", row["label"], row["open"], "条", f"问题总量 {row['open']} 条", impact,
            500 + min(actionable, 99) if actionable > 0 else 200 + min(row["open"], 99),
            "gov", False, action_label, action_aria, route,
            {"meta": f"涉及 {row['req_text']} 条需求；当前可处理 {actionable} 条", "gov": True},
        ))

    # 已失效资产待恢复（按数量最多类型跳转）
    stale_parts = []
    stale_entries = []
    for key, label in (("requirements", "需求"), ("testpoints", "测试点"), ("testcases", "用例")):
        n = assets[key].get("stale_total") or 0
        if n > 0:
            stale_entries.append({"key": key, "label": label, "count": n})
    stale_entries.sort(key=lambda e: (-e["count"], ["requirements", "testpoints", "testcases"].index(e["key"])))
    stale_total = sum(e["count"] for e in stale_entries)
    if stale_total > 0:
        route_by = {
            "requirements": "/requirements?review_status=all&stale=1&project_id=0",
            "testpoints": "/testpoints?review_status=all&stale=1&project_id=0",
            "testcases": "/testcases?status=all&stale=1&project_id=0",
        }
        primary = stale_entries[0]
        parts = [f"{e['label']} {e['count']}" for e in stale_entries]
        items.append(make(
            "asset-stale", "已失效资产待恢复", stale_total, "条", f"{stale_total} 条",
            "失效资产不参与生成/执行/导出，需先恢复再复核", 450 + min(stale_total, 99), "recover", True,
            "去恢复", f"去恢复已失效资产 {stale_total} 条（默认打开{primary['label']} {primary['count']} 条）",
            route_by[primary["key"]],
            {"meta": " · ".join(parts), "stale_primary": primary, "stale_entries": stale_entries},
        ))

    # 已通过需求待回溯（按 with-open 需求数精确落点）
    by_scope_req = clar.get("by_scope_requirements") or {}
    backtrack_reqs = by_scope_req.get("on_approved")
    backtrack = (clar.get("by_scope", {}).get("on_approved") or 0) + (clar.get("general_by_scope", {}).get("on_approved") or 0)
    if backtrack > 0:
        approved_req = assets["requirements"].get("approved")
        has_req_count = isinstance(backtrack_reqs, int) and backtrack_reqs > 0
        route = (
            "/requirements?review_status=approved&stale=0&clarification_status=open&project_id=0"
            if has_req_count else "/requirements?review_status=approved&stale=0&project_id=0"
        )
        meta_bits = []
        if isinstance(backtrack_reqs, int):
            meta_bits.append(f"涉及 {backtrack_reqs} 条已通过需求")
        if isinstance(approved_req, int):
            meta_bits.append(f"已通过需求 {approved_req} 条")
        impact = (
            f"开放质疑点位于 {backtrack_reqs} 条已通过需求上，需逐条确认是否回溯，避免基线漂移"
            if has_req_count else "已通过需求上的开放质疑点需确认是否回溯，避免基线漂移"
        )
        items.append(make(
            "asset-backtrack", "已通过需求待回溯", backtrack, "条", f"开放质疑点 {backtrack} 条", impact,
            400 + min(backtrack, 99), "recover", True,
            f"去核实 {backtrack_reqs} 条需求" if has_req_count else "去核实",
            f"去核实已通过需求待回溯 {backtrack_reqs} 条需求" if has_req_count else f"去核实已通过需求待回溯 {backtrack} 条",
            route,
            {"meta": " · ".join(meta_bits), "backtrack_reqs": backtrack_reqs, "has_req_count": has_req_count,
             "approved_req": approved_req},
        ))

    # 生成/执行引导
    if not onboarding:
        if (assets["requirements"]["total"] or 0) > 0 and (assets["testpoints"]["total"] or 0) == 0:
            items.append(make("next-gen-testpoints", "为需求生成测试点", 0, "条测试点", "当前 0 条测试点",
                              f"已有 {assets['requirements']['total']} 条需求，尚无测试点；测试设计链路未开始", 150, "next", False,
                              "去生成", "去为需求生成测试点", "/requirements"))
        if (assets["testpoints"]["total"] or 0) > 0 and (assets["testcases"]["total"] or 0) == 0:
            items.append(make("next-gen-cases", "由测试点生成功能用例", 0, "条用例", "当前 0 条用例",
                              f"已有 {assets['testpoints']['total']} 条测试点，尚无用例；用例审核与执行链路未开始", 140, "next", False,
                              "去生成", "去由测试点生成功能用例", "/testpoints?project_id=0"))
        approved_api = assets["testcases"].get("approved_api") or 0
        api_runs = ctx["exec_pred"]["api"]["runs"]
        web_runs = ctx["exec_pred"]["web"]["runs"]
        if approved_api > 0 and api_runs == 0 and (web_runs == 0):
            items.append(make("next-run-api", "执行已通过的接口用例", approved_api, "条", f"可执行 {approved_api} 条",
                              "已有已通过接口用例，尚未执行；执行后可查看结果与失败快照", 130, "next", False,
                              "去执行", "去执行已通过的接口用例", "/executions"))

    items = [it for _, it in sorted(enumerate(items), key=lambda pair: (-pair[1]["priority"], pair[0]))]

    # queueRows（治理 5 类合并为 1 行；DOM 顺序 = items 顺序）
    rows = []
    gov_added = False
    for it in items:
        if it["key"].startswith("gov-"):
            if gov_added:
                continue
            gov_added = True
            rows.append({
                "kind": "gov", "key": "gov-merged", "title": "开放质疑点",
                "count_text": f"{len(gov['rows'])} 类",
                "meta": f"总量 {fmt_int(gov['total_open'])} 条（≠ 待办数）· 当前可处理 {gov['total_actionable']} 条",
                "action_label": "", "action_aria": "", "action_route": "", "wide_only": False,
            })
            continue
        kind = "recover" if it["key"].startswith("asset-") else ("next" if it["key"].startswith("next-") else it["kind"])
        rows.append({
            "kind": kind, "key": it["key"], "title": it["title"], "count_text": it["count_text"],
            "meta": it.get("meta", it["impact"]), "action_label": it["action_label"],
            "action_aria": it["action_aria"], "action_route": it["action_route"],
            "wide_only": kind == "recover",
        })
    counts = {"all": len(items), "exec": 0, "review": 0, "gov": 0, "recover": 0, "next": 0}
    for it in items:
        if it["key"] == "exec-failed":
            counts["exec"] += 1
        elif it["key"].startswith("gov-"):
            counts["gov"] += 1
        elif it["key"].startswith("asset-"):
            counts["recover"] += 1
        elif it["key"].startswith("next-"):
            counts["next"] += 1
        else:
            counts["review"] += 1
    tabs = [("all", "全部", counts["all"]), ("exec", "执行", counts["exec"]), ("review", "复核/审核", counts["review"]),
            ("gov", "质疑点", counts["gov"]), ("recover", "恢复/回溯", counts["recover"])]
    if counts["next"] > 0:
        tabs.append(("next", "引导", counts["next"]))
    hidden_text = " · ".join(f"{it['title']} {it['count_text']}" for it in items if it["key"].startswith("asset-")) or "无"
    return {
        "items": items,
        "rows": rows,
        "counts": counts,
        "tabs": tabs,
        "work_total": len(items),
        "dom_rows": len(rows),
        "visible_default": sum(1 for r in rows if not r["wide_only"]),
        "hidden_text": hidden_text,
    }


# ============================================================================
# 3. 快照抓取与期望上下文（ctx）构建
# ============================================================================
SCENARIO_META = [
    ("hp-smoke-01", "首页-NOW 主状态（当前未解决异常/回退/完成）、首屏结构与信号条", "P0",
     "只读冒烟：NOW 当前主状态、8 条信号条结构与图例、5 个快捷入口存在、顶部状态带；按 API 当前状态自适应（未解决异常→回退最高优先待办→全部完成），不硬编码 run id。"),
    ("hp-smoke-02", "首页-快捷启动 5 项与目标页", "P0",
     "只读冒烟：快捷启动 5 项（上传文档/需求分析/Web 自动化/覆盖报告/评测中心）逐项落点；上传文档因写门禁以直达 URL 覆盖。"),
    ("hp-smoke-03", "首页-运行脉搏、口径弹层与最近失败/成功", "P0",
     "只读冒烟：30 天运行级/项级/分域口径、环形通过率、最近失败（当前/已覆盖/历史）与最近成功胶囊、口径弹层、失败格落点。"),
    ("hp-smoke-04", "首页-最近 8 次信号条语义（当前/已覆盖/历史）、图例与点击报告", "P0",
     "只读冒烟：信号条 8 条、ok/fail/hist/old/neutral 类计数、图例、aria 语义；点击由只读辅助脚本补充验证（写门禁）。"),
    ("hp-smoke-05", "首页-待处理队列：项数、分类 Tab、展开收起与复核/失败入口", "P0",
     "只读冒烟：待办项数与 DOM 行数、分类 Tab 计数/筛选、展开与收起、治理合并行、执行失败行与复核 CTA 落点。"),
    ("hp-smoke-06", "首页-治理事项：5 类展开三口径与可处理入口", "P0",
     "只读冒烟：治理合并行（问题总量≠待办数/当前可处理）、展开 5 类三口径、可处理/涉及需求 CTA 落点、收起。"),
    ("hp-smoke-07", "首页-最近处理与继续处理（审核/编辑记录、对象级深链）", "P1",
     "只读冒烟：最近处理仅取审核/编辑记录；继续处理进入业务链编辑弹窗（套件名称=冒烟套件，不保存）。"),
    ("hp-smoke-08", "首页-最近执行：异常优先、当前/已覆盖/历史标签与刷新", "P0",
     "只读冒烟：异常优先排序、当前/已覆盖/历史标签计数、首行当前未解决异常、运行中行与刷新。"),
    ("hp-smoke-09", "首页-最近操作与全部记录抽屉（对象级深链）", "P1",
     "只读冒烟：最近操作 5 行（时间倒序/同对象合并/通过场景）、全部记录抽屉 200 条+加载更早+刷新、记录行打开业务链编辑弹窗。"),
    ("hp-smoke-10", "首页-资产链路：五节点、积压与状态 chip、全部状态矩阵", "P0",
     "只读冒烟：资产五节点独立统计、积压标注与说明、状态 chip 与总量落点、全部状态矩阵 5 行×状态值、收起。"),
    ("hp-smoke-11", "首页-项目动态、未归属记录与全部项目", "P1",
     "只读冒烟：项目动态 5 行与统计、隐藏项目说明、未归属记录入口（?project_id=-1）、查看全部项目、项目名落点。"),
    ("hp-smoke-12", "首页-状态带、运行中任务抽屉与刷新", "P1",
     "只读冒烟：本地服务/AI/延迟/运行中任务/数据更新于、运行中任务抽屉（空闲/运行/待恢复自适应）与刷新。"),
    ("hp-smoke-13", "首页-AI 连接真实检测与正常态无错误条", "P2",
     "只读冒烟：点击检测连接触发一次真实模型调用（不写业务数据）并等待终态；正常态无持久错误条。"),
]
SCENARIO_CODES = [m[0] for m in SCENARIO_META]


def fetch_snapshot() -> dict:
    summary = get_json("/api/dashboard/summary")
    if "anomalies" not in ((summary.get("executions") or {})):
        raise RuntimeError(
            "后端未部署方案 71 契约：GET /api/dashboard/summary 缺少 executions.anomalies。"
            "请先部署修复（Lead 会通知「最终版已部署」）后再生成期望值，脚本不硬编码生产数字。"
        )
    newest_runs = get_items("/api/e2e/runs?page=1&size=1")
    snap = {
        "summary": summary,
        "runs_feed": get_items("/api/e2e/runs?page=1&size=50"),
        "exec_feed": get_items("/api/executions?page=1&size=50"),
        "review_feed": get_items("/api/review-records?limit=10&lite=1"),
        "review_drawer": get_items("/api/review-records?limit=200&lite=1"),
        "jobs": get_items("/api/jobs?limit=200"),
        "ai_config": get_json("/api/ai/config"),
        "call_logs": (get_json("/api/ai/call-logs?page=1&size=5") or {}).get("items") or [],
        "max_run_id": (newest_runs[0].get("id", 0) if newest_runs else 0),
    }
    return snap


def compute_governance(clar: dict) -> dict:
    rows = []
    for kind, label, aria_kind in GOV_KINDS:
        is_general = kind == "general"
        open_count = (clar.get("general_open") or 0) if is_general else ((clar.get("by_kind") or {}).get(kind) or 0)
        if open_count <= 0:
            continue
        req_raw = clar.get("general_requirements") if is_general else (clar.get("by_kind_requirements") or {}).get(kind)
        action_req_raw = (
            clar.get("general_requirements_actionable") if is_general
            else (clar.get("by_kind_requirements_actionable") or {}).get(kind)
        )
        scope = (clar.get("general_by_scope") if is_general else (clar.get("by_kind_scope") or {}).get(kind)) or {
            "on_needs_review": 0, "on_draft": 0, "on_approved": 0, "on_stale": 0,
        }
        actionable = scope.get("on_needs_review") or 0
        req_text = str(req_raw) if isinstance(req_raw, int) else "—"
        action_req_text = str(action_req_raw) if isinstance(action_req_raw, int) else "—"
        req_count = req_raw if isinstance(req_raw, int) and req_raw > 0 else None
        if actionable <= 0:
            # 方案 71 文案专项：无当前可处理项 → 「查看 N 条需求」；aria = 查看{ariaKind}质疑点涉及的需求 N 条
            action_label = f"查看 {req_count} 条需求" if req_count else "查看相关需求"
            # 文案最终版（index-BtU9fLOl.js）：ariaKind 已含「质疑点」，不再重复拼接
            view_kind = "信息不足/待确认" if kind == "general" else aria_kind
            action_aria = (
                f"查看{view_kind}涉及的需求 {req_count} 条" if req_count else f"查看{view_kind}涉及的需求"
            )
            route = f"/requirements?review_status=all&clarification_kind={kind}&project_id=0"
        else:
            if isinstance(action_req_raw, int) and action_req_raw > 0:
                action_label = f"去处理 {action_req_raw} 条需求"
                action_aria = f"去处理{aria_kind} {action_req_raw} 条需求"
            else:
                action_label = f"去处理 {actionable} 条"
                action_aria = f"去处理{aria_kind} {actionable} 条"
            route = f"/requirements?review_status=needs_review&stale=0&clarification_kind={kind}&project_id=0"
        rows.append({
            "kind": kind, "label": label, "aria_kind": aria_kind, "open": open_count,
            "req_count": req_raw if isinstance(req_raw, int) and req_raw > 0 else None,
            "req_text": req_text, "actionable": actionable, "action_req": action_req_raw,
            "action_req_text": action_req_text, "scope": scope,
            "impact": {
                "general": "需求信息不足或需业务确认，未澄清前不宜继续细化用例",
                "duplicate": "仅疑似、不自动去重；需人工确认是否合并，避免重复测试设计",
                "incomplete": "信息缺失导致测试点/用例覆盖不完整，需补充确认",
                "inconsistency": "与原文或规则冲突，属高风险项，需确认后修正",
                "ambiguity": "表述存在多种解释，影响测试设计与预期判定",
                "infeasible": "被判定为不可行，需确认是否调整范围",
            }[kind],
            "action_label": action_label, "action_aria": action_aria, "route": route,
        })
    total_open = sum(r["open"] for r in rows)
    total_actionable = sum(r["actionable"] for r in rows)
    return {"rows": rows, "total_open": total_open, "total_actionable": total_actionable,
            "note": "开放质疑点 = 需求上待澄清问题的条数（不是待办任务数）；涉及需求 = 需求页按类型筛选后的需求数；当前可处理 = 位于待复核（非失效）需求上的开放质疑点条数；「去处理 / 查看」按钮按对应需求数跳转（按钮数字=目标页需求条数）；信息不足/待确认单列。三口径与统计口径不变。"}


def compact_asset_states(counts: dict) -> list[tuple[str, int, str]]:
    """返回首屏 compact chips：[(state_key, count, text)]，顺序=待复核→已失效→已通过→草稿→已驳回，最多 2 个且不展示 0。"""
    defs = [
        ("needs_review", "待复核", counts.get("needs_review") or 0),
        ("stale", "已失效", counts.get("stale_total") or 0),
        ("approved", "已通过", counts.get("approved") or 0),
        ("draft", "草稿", counts.get("draft") or 0),
        ("rejected", "已驳回", counts.get("rejected") or 0),
    ]
    return [(key, n, f"{label} {n}") for key, label, n in defs if n > 0][:2]


def build_context(snap: dict, project: dict, env: dict, scenarios_plan: list[dict], suite_new: bool,
                  existing_suite: dict | None, run_id: int) -> dict:
    summary = snap["summary"]
    assets_summary = summary["assets"]
    clar = summary["clarifications"]
    e2e_summary = summary["e2e"]
    anomalies = summary["executions"]["anomalies"]
    web_unres_raw = anomalies["web"]["unresolved"] or []
    api_unres_raw = anomalies["api"]["unresolved"] or []
    current_web = {int(r["id"]) for r in web_unres_raw}
    current_api = {int(r["id"]) for r in api_unres_raw}
    covered_web = {int(x) for x in (anomalies["web"].get("covered_failed_ids") or [])}
    covered_api = {int(x) for x in (anomalies["api"].get("covered_failed_ids") or [])}

    unresolved = [web_brief_view(r) for r in web_unres_raw] + [api_brief_view(r) for r in api_unres_raw]
    unresolved.sort(key=lambda v: (v["time"], v["id"]), reverse=True)

    # 最近失败 / 最近成功（全量，方案 71 口径）
    failed_candidates = []
    for kind, raw in (("web", anomalies["web"].get("latest_failed")), ("api", anomalies["api"].get("latest_failed"))):
        if not raw:
            continue
        view = web_brief_view(raw) if kind == "web" else api_brief_view(raw)
        view["current"] = view["id"] in (current_web if kind == "web" else current_api)
        if view["current"]:
            view["pill_label"] = "待处理"
        elif view["covered"]:
            view["pill_label"] = "后来已通过"
        else:
            view["pill_label"] = "后来没通过"
        failed_candidates.append(view)
    failed_candidates.sort(key=lambda v: (v["time"], v["id"]), reverse=True)
    latest_failed = failed_candidates[0] if failed_candidates else None

    passed_candidates = []
    for kind, raw in (("web", anomalies["web"].get("latest_passed")), ("api", anomalies["api"].get("latest_passed"))):
        if not raw:
            continue
        view = web_brief_view(raw) if kind == "web" else api_brief_view(raw)
        passed_candidates.append(view)
    passed_candidates.sort(key=lambda v: (v["time"], v["id"]), reverse=True)
    latest_passed = passed_candidates[0] if passed_candidates else None

    # 本次 run 的预测（运行中：runs+1、terminal/passed/failed 等不变）
    exec_pred = copy.deepcopy(summary["executions"])
    exec_pred["web"]["runs"] = (exec_pred["web"].get("runs") or 0) + 1
    exec_pred["run_level"]["runs"] = (exec_pred["run_level"].get("runs") or 0) + 1
    exec_pred["_running"] = max(0, (exec_pred["run_level"].get("runs") or 0) - (exec_pred["run_level"].get("terminal") or 0))
    exec_pred["_item_denominator"] = (exec_pred["item_level"].get("passed") or 0) + (exec_pred["item_level"].get("failed") or 0)
    exec_pred["_skipped_items"] = (exec_pred["api"].get("skipped") or 0) + (exec_pred["web"].get("skipped") or 0)
    exec_pred["_api"] = {k: (exec_pred["api"].get(k) or 0) for k in ("runs", "completed_runs", "failed_runs", "cancelled_runs")}
    exec_pred["_web"] = {k: (exec_pred["web"].get(k) or 0) for k in ("runs", "passed_runs", "failed_runs", "error_runs", "cancelled_runs", "interrupted_runs")}

    our_run_brief = {
        "id": run_id, "project_id": project["id"], "suite_id": None, "status": "running",
        "started_at": now_iso(), "passed_count": 0, "failed_count": 0, "error_count": 0,
        "blocked_count": 0, "skipped_count": 0, "total_count": len(scenarios_plan),
        "completed": 0, "error_summary": "", "project_name": project["name"], "suite_name": SUITE_NAME,
    }
    pred_feed = [our_run_brief] + snap["runs_feed"][:49]

    # 信号条：pred feed 中终态按 (started_at,id) 升序取最后 8
    terminal_runs = [r for r in pred_feed if r.get("status") in TERMINAL_WEB]
    terminal_runs.sort(key=lambda r: (parse_time(r.get("started_at")), r.get("id") or 0))
    last8 = terminal_runs[-8:]
    signals = []
    for run in last8:
        rid = int(run["id"])
        current = rid in current_web
        failed = run.get("status") in ("failed", "error")
        covered = failed and not current and rid in covered_web
        cls = "ok" if run.get("status") == "passed" else ("fail" if current else ("hist" if covered else ("old" if failed else "neutral")))
        label = {
            "passed": "全部通过", "failed": "执行失败", "error": "执行异常", "cancelled": "已取消", "interrupted": "已中断",
        }.get(run.get("status"), run.get("status") or "")
        suffix = "，待处理" if current else ("，后来已通过" if covered else ("，后来没通过" if failed else ""))
        signals.append({
            "id": rid, "cls": cls, "current": current, "covered": covered, "failed": failed,
            "status": run.get("status"), "label": label,
            "aria": f"Web 执行 #{rid} {label}{suffix}",
        })
    sig_counts = {"ok": 0, "fail": 0, "hist": 0, "old": 0, "neutral": 0}
    for s in signals:
        sig_counts[s["cls"]] += 1
    legend_parts = []
    if sig_counts["fail"]:
        legend_parts.append(f"{sig_counts['fail']} 次待处理失败")
    if sig_counts["hist"]:
        legend_parts.append(f"{sig_counts['hist']} 次失败（后来已通过）")
    if sig_counts["old"]:
        legend_parts.append(f"{sig_counts['old']} 次失败（后来没通过）")
    if sig_counts["neutral"]:
        legend_parts.append(f"{sig_counts['neutral']} 次取消/中断")
    if sig_counts["ok"]:
        legend_parts.append(f"{sig_counts['ok']} 次通过")
    signal_legend = " · ".join(legend_parts)
    # 信号条底部说明（方案 71 文案 2）：当前未解决异常按全量判定，可能不在最近 8 次内
    bar_ids = {int(s["id"]) for s in signals}
    outside = [u for u in unresolved if not (u.get("kind") == "web" and int(u["id"]) in bar_ids)]
    if not signals:
        signal_note = ""
    elif not outside:
        signal_note = "真实执行 · 点击看报告"
    elif len(unresolved) == 1 and len(outside) == 1:
        u = unresolved[0]
        signal_note = f"当前失败 {'Web' if u['kind'] == 'web' else '接口'} #{u['id']} 不在最近 8 次里"
    elif len(outside) == len(unresolved):
        signal_note = f"当前 {len(unresolved)} 项失败都不在最近 8 次里"
    else:
        signal_note = f"另有 {len(outside)} 项待处理失败不在最近 8 次里"

    # 最近执行行（与 DashboardView.recentExecRows 对齐：当前置顶→时间倒序；补充不在 feed 的未解决异常）
    exec_rows = []
    seen_web = set()
    for run in pred_feed:
        rid = int(run["id"])
        seen_web.add(rid)
        current = rid in current_web
        failed = run.get("status") in ("failed", "error")
        historical = failed and not current
        covered = historical and rid in covered_web
        running = run.get("status") in ("running", "queued", "preparing")
        if rid == run_id:
            status_text = "执行中"
            metrics = "running"
        else:
            status_text = web_status_text(run.get("status") or "")
            failed_total = (run.get("failed_count") or 0) + (run.get("error_count") or 0)
            skipped = (run.get("blocked_count") or 0) + (run.get("skipped_count") or 0)
            metrics = f"通过 {run.get('passed_count') or 0} · 失败 {failed_total}" + (f" · 跳过 {skipped}" if skipped else "")
        if current:
            suffix = "，待处理"
        elif historical:
            suffix = "，后来已通过" if covered else "，后来没通过"
        else:
            suffix = ""
        exec_rows.append({
            "kind": "web", "kind_label": "Web", "id": rid, "current": current, "historical": historical,
            "covered": covered, "status_text": status_text, "metrics": metrics,
            "aria": f"Web 执行 #{rid}，{status_text}{suffix}，打开记录",
            "time": parse_time(run.get("started_at")), "ours": rid == run_id,
        })
    for row in snap["exec_feed"]:
        rid = int(row["id"])
        current = rid in current_api
        failed = row.get("status") == "failed"
        historical = failed and not current
        covered = historical and rid in covered_api
        status_text = api_status_text(row)
        failed_n = row.get("failed") or 0
        infra = failed and failed_n == 0
        skipped = (row.get("skipped_stale") or 0) + (row.get("skipped_conflict") or 0)
        metrics = (
            f"未产生用例结果{(f' · 跳过 {skipped}') if skipped else ''}" if infra
            else f"通过 {row.get('passed') or 0} · 失败 {failed_n}{(f' · 跳过 {skipped}') if skipped else ''}"
        )
        suffix = "，待处理" if current else (("，后来已通过" if covered else "，后来没通过") if historical else "")
        exec_rows.append({
            "kind": "api", "kind_label": "接口", "id": rid, "current": current, "historical": historical,
            "covered": covered, "status_text": status_text, "metrics": metrics,
            "aria": f"接口执行 #{rid}，{status_text}{suffix}，打开记录",
            "time": parse_time(row.get("started_at")), "ours": False,
        })
    for raw in web_unres_raw:
        rid = int(raw["id"])
        if rid in seen_web:
            continue
        view = web_brief_view(raw)
        exec_rows.append({
            "kind": "web", "kind_label": "Web", "id": rid, "current": True, "historical": False,
            "covered": False, "status_text": "执行异常" if raw.get("status") == "error" else "执行失败",
            "metrics": f"通过 {view['passed']} · 失败 {view['failed']}" + (f" · 跳过 {view['skipped']}" if view["skipped"] else ""),
            "aria": f"Web 执行 #{rid}，{'执行异常' if raw.get('status') == 'error' else '执行失败'}，待处理，打开记录",
            "time": view["time"], "ours": False,
        })
    exec_rows.sort(key=lambda r: (0 if r["current"] else 1, -r["time"], -r["id"]))
    exec_rows = exec_rows[:6]
    for idx, row in enumerate(exec_rows):
        row["wide_only"] = idx >= 4
        row["pos"] = idx + 1

    # 项目动态预测（本项目：新增场景数、新建套件才 +1、运行中 run +1、latest_web_run=本次 run）
    new_scenarios = sum(1 for p in scenarios_plan if (not p.get("existing_id")) or p.get("repair"))
    projects = []
    for p in summary["projects"]:
        if p["id"] == project["id"]:
            np = copy.deepcopy(p)
            np["e2e_scenarios"] = (np.get("e2e_scenarios") or 0) + new_scenarios
            np["e2e_suites"] = (np.get("e2e_suites") or 0) + (1 if suite_new else 0)
            np["e2e_scenarios_draft"] = np.get("e2e_scenarios_draft") or 0
            np["e2e_runs"] = (np.get("e2e_runs") or 0) + 1
            np["latest_web_run"] = {
                "id": run_id, "status": "running", "started_at": our_run_brief["started_at"],
                "passed_count": 0, "failed_count": 0, "error_count": 0,
            }
            projects.append(np)
        else:
            projects.append(copy.deepcopy(p))
    our_project = next(p for p in projects if p["id"] == project["id"])
    if not any(p["id"] == project["id"] for p in summary["projects"]):
        projects.insert(0, our_project)

    # 治理 / 待办 / 资产
    governance = compute_governance(clar)
    ctx = {
        "run_id": run_id,
        "project_id": project["id"],
        "project_name": project["name"],
        "env_id": env["id"],
        "suite_new": suite_new,
        "existing_suite": existing_suite,
        "scenarios_plan": scenarios_plan,
        "summary": summary,
        "assets": assets_summary,
        "clar": clar,
        "e2e_summary": e2e_summary,
        "anomalies": anomalies,
        "current_web": current_web,
        "current_api": current_api,
        "covered_web": covered_web,
        "covered_api": covered_api,
        "unresolved": unresolved,
        "latest_failed": latest_failed,
        "latest_passed": latest_passed,
        "exec_pred": exec_pred,
        "pred_feed": pred_feed,
        "signals": signals,
        "sig_counts": sig_counts,
        "signal_legend": signal_legend,
        "signal_note": signal_note,
        "exec_rows": exec_rows,
        "projects": projects,
        "our_project": our_project,
        "governance": governance,
        "jobs": snap["jobs"],
        "ai_config": snap["ai_config"],
        "call_logs": snap["call_logs"],
        "review_drawer_pre": snap["review_drawer"],
        "review_feed_pre": snap["review_feed"],
        "scenario_names": [p["name"] for p in scenarios_plan],
    }
    ctx["work"] = group_work_items(snap, ctx)
    ctx["now"] = compute_now(ctx)
    ctx["assets_view"] = compute_assets_view(ctx)
    ctx["projects_view"] = compute_projects_view(ctx)
    ctx["jobs_view"] = compute_jobs_view(ctx)
    ctx["ai_view"] = compute_ai_view(ctx)
    ctx["ops_view"] = compute_ops_view(ctx)
    return ctx


def compute_now(ctx: dict) -> dict:
    unresolved = ctx["unresolved"]
    if unresolved:
        top = unresolved[0]
        # 最终文案（index-DH9eOctX.js）：标题=对象+事实（N 个场景/用例未通过）；副行=记录编号/通过失败/项目或环境/时间/错误摘要
        if top["kind"] == "web":
            if top.get("suiteName"):
                subject = f"「{top['suiteName']}」"
            elif top.get("projectName"):
                subject = f"「{top['projectName']}」的 Web 自动化"
            else:
                subject = f"Web 自动化执行 #{top['id']}"
            h2 = f"{subject}有 {top['failed']} 个场景未通过"
            sub_parts = [f"Web 自动化执行记录 #{top['id']}", f"通过 {top['passed']} · 失败 {top['failed']}"]
            if top.get("projectName") and top.get("suiteName"):
                sub_parts.append(f"项目：{top['projectName']}")
        else:
            if top.get("projectName"):
                subject = f"「{top['projectName']}」"
            elif top.get("environmentName"):
                subject = f"「{top['environmentName']}」"
            else:
                subject = f"接口执行 #{top['id']}"
            h2 = (
                f"{subject}有 {top['failed']} 个接口用例未通过" if top["failed"] > 0
                else f"{subject}接口执行异常"
            )
            sub_parts = [f"接口执行记录 #{top['id']}", (f"通过 {top['passed']} · 失败 {top['failed']}" if top["failed"] > 0 else "未产生用例结果")]
            if top.get("environmentName") and top.get("projectName"):
                sub_parts.append(f"环境：{top['environmentName']}")
        return {
            "state": "anomaly", "top": top,
            "badge": f"当前有 {len(unresolved)} 项失败待处理",
            "eyebrow": "NOW · 现在最该处理",
            "h2": h2,
            "sub_parts": sub_parts,
            "sub": " / ".join(sub_parts),
            "context": top["context"],
            "impact": "先看失败报告找原因；处理前，这次回归不算通过。",
            "extra": f"共 {len(unresolved)} 项失败待处理",
            "primary_aria": "查看待处理失败记录",
            "primary_text": "查看失败报告" if top["kind"] == "web" else "查看失败详情",
            "secondary_text": "Web 执行记录" if top["kind"] == "web" else "接口执行记录",
            "primary_route": top["route"],
            "primary_report": (f"执行报告 #{top['id']}" if top["kind"] == "web" else None),
            "history_kind": "anomaly",
        }
    items = ctx["work"]["items"]
    if items:
        top = items[0]
        if top["count"] > 0:
            h2 = f"{top['title']} {top['count']} {top['count_unit']}待处理"
        else:
            h2 = top["title"]
        hist = ctx["latest_failed"]
        if hist:
            impact = (
                f"最近失败 #{hist['id']} 后来已通过，作为历史记录保留，不占待办。"
                if hist["covered"] else
                f"最近失败 #{hist['id']} 之后还没有通过（仅作历史记录，不占待办）。"
            )
        else:
            impact = "当前没有待处理的失败。"
        rest = [f"{it['title']} {it['count_text']}" for it in items[1:3]]
        return {
            "state": "work", "top": top, "badge": "最高优先级", "eyebrow": "NOW · 现在最该处理",
            "h2": h2, "sub": f"{top['impact']} / 当前没有待处理的失败", "impact": impact,
            "extra": f"另：{' · '.join(rest)}" if rest else "",
            "primary_aria": top["action_aria"], "primary_text": top["action_label"],
            "primary_route": top["action_route"], "primary_report": None,
        }
    return {
        "state": "clear", "badge": "全部完成", "eyebrow": "NOW · 当前状态",
        "h2": "当前没有需要处理的异常或待办", "sub": "待办已清空", "impact": "",
        "extra": "", "primary_aria": None, "primary_text": "查看 Web 执行记录", "secondary_text": "全部项目", "primary_route": "/e2e/runs?project_id=0",
        "primary_report": None,
    }


def compute_assets_view(ctx: dict) -> dict:
    a = ctx["assets"]
    req, tp, tc = a["requirements"], a["testpoints"], a["testcases"]
    review_total = (req.get("needs_review") or 0) + (tp.get("needs_review") or 0) + (tc.get("needs_review") or 0)
    stations = []
    proj_total_all = a["projects"]["total"]
    proj_active = a["projects"]["active"]
    proj_archived = max(0, (proj_total_all or 0) - (proj_active or 0))
    for key, label, total in (
        ("projects", "项目", proj_active),
        ("documents", "文档", a["documents"]["total"]),
        ("requirements", "需求", req["total"]),
        ("testpoints", "测试点", tp["total"]),
        ("testcases", "用例", tc["total"]),
    ):
        counts = a.get(key) if key in ("requirements", "testpoints", "testcases") else {}
        chips = compact_asset_states(counts) if counts else []
        stations.append({
            "key": key, "label": label, "total": total,
            "hot": key in ("requirements", "testcases") and (counts.get("needs_review") or 0) > 0,
            "chips": chips,
            "aria": {
                "projects": f"项目 {total} 个，查看全部项目" + (f"（另有归档 {proj_archived} 个）" if proj_archived else ""),
                "documents": f"文档 {total} 份，查看全部项目文档",
                "requirements": f"需求 {total} 条，查看全部需求",
                "testpoints": f"测试点 {total} 条，查看全部测试点",
                "testcases": f"用例 {total} 条，查看全部用例",
            }[key],
            "route": {
                "projects": "/projects",
                "documents": "/documents?project_id=0",
                "requirements": "/requirements?review_status=all&project_id=0",
                "testpoints": "/testpoints?review_status=all&project_id=0",
                "testcases": "/testcases?status=all&project_id=0",
            }[key],
        })
    # 状态 chip 可点击候选（仅非写词；目标页有行）
    chip_routes = []
    if (req.get("needs_review") or 0) > 0:
        chip_routes.append({"text": f"待复核 {req['needs_review']}", "url": "/requirements?review_status=needs_review&stale=0&project_id=0", "h1": "AI 需求分析"})
    if (req.get("stale_total") or 0) > 0:
        chip_routes.append({"text": f"已失效 {req['stale_total']}", "url": "/requirements?review_status=all&stale=1&project_id=0", "h1": "AI 需求分析"})
    if (req.get("draft") or 0) > 0:
        chip_routes.append({"text": f"草稿 {req['draft']}", "url": "/requirements?review_status=draft&stale=0&project_id=0", "h1": "AI 需求分析"})
    if (tp.get("needs_review") or 0) > 0:
        chip_routes.append({"text": f"待复核 {tp['needs_review']}", "url": "/testpoints?review_status=needs_review&stale=0&project_id=0", "h1": "测试点管理"})
    if (tp.get("draft") or 0) > 0:
        chip_routes.append({"text": f"草稿 {tp['draft']}", "url": "/testpoints?review_status=draft&stale=0&project_id=0", "h1": "测试点管理"})
    if (tc.get("needs_review") or 0) > 0:
        chip_routes.append({"text": f"待复核 {tc['needs_review']}", "url": "/testcases?status=needs_review&stale=0&project_id=0", "h1": "测试用例管理"})
    if (tc.get("draft") or 0) > 0:
        chip_routes.append({"text": f"草稿 {tc['draft']}", "url": "/testcases?status=draft&stale=0&project_id=0", "h1": "测试用例管理"})
    # 只保留真实渲染（属于某节点 compact chips）且文本唯一的 chip
    rendered_texts = [c[2] for s in stations for c in s["chips"]]
    unique_chips = []
    seen = set()
    for cand in chip_routes:
        if rendered_texts.count(cand["text"]) == 1 and cand["text"] not in seen:
            unique_chips.append(cand)
            seen.add(cand["text"])
    # 选 2 个：优先需求待复核 + 用例待复核（或其它）
    chosen = []
    for text in (f"待复核 {req['needs_review']}" if (req.get('needs_review') or 0) > 0 else None,
                 f"待复核 {tc['needs_review']}" if (tc.get('needs_review') or 0) > 0 else None):
        for cand in unique_chips:
            if cand["text"] == text and cand not in chosen:
                chosen.append(cand)
    for cand in unique_chips:
        if len(chosen) >= 2:
            break
        if cand not in chosen:
            chosen.append(cand)
    matrix = {}
    for key, counts in (("requirements", req), ("testpoints", tp), ("testcases", tc)):
        matrix[key] = {
            "total": counts["total"],
            "needs_review": counts["needs_review"],
            "draft": counts["draft"],
            "approved": counts["approved"],
            "stale": counts["stale_total"],
            "rejected": counts["rejected"],
        }
    return {
        "stations": stations,
        "review_total": review_total,
        "stale_requirements": req["stale_total"],
        "draft_testcases": tc["draft"],
        "pipe_note": (
            f"积压集中在 需求待复核 {req['needs_review']} 与 用例待复核 {tc['needs_review']}；"
            f"已失效需求 {req['stale_total']} 需先恢复再复核。各节点独立统计，不代表上下游数量相等或一一对应；点击数字/状态进入对应筛选。"
        ),
        "pipe_sum": f"待复核资产 {review_total} 已失效需求 {req['stale_total']} 草稿用例 {tc['draft']} 全部状态",
        "chips_to_click": chosen,
        "matrix": matrix,
        "matrix_notes": [
            "状态含义：待复核=需人工确认（未失效）；草稿=尚未进入复核（含历史 generated；未失效）；已通过=已确认并锁定（已排除失效）；已失效=依据变更或需求合并（含全部原状态，不重复计入其它列）；已驳回=人工驳回（未失效）。",
            "合计口径：待复核 + 草稿 + 已通过 + 已驳回 + 已失效 = 总量；总量与各状态均直接取汇总接口，不在前端相加替代；已失效项需先恢复再复核。",
        ],
    }


def compute_projects_view(ctx: dict) -> dict:
    projects = ctx["projects"]
    visible = projects[:PROJECT_MAX_ROWS]
    hidden = max(0, len(projects) - PROJECT_MAX_ROWS)
    rows = []
    for p in visible:
        latest = project_latest_target(p)
        ours = p["id"] == ctx["project_id"]
        rows.append({
            "id": p["id"], "name": p["name"], "ours": ours,
            "parts": project_stat_parts(p), "latest": latest,
            "aria": project_aria(p), "main_route": project_main_route(p),
            "is_ours": ours,
        })
    return {
        "rows": rows,
        "hidden": hidden,
        "unassigned": ctx["e2e_summary"].get("unassigned_runs") or 0,
        "active_projects": ctx["assets"]["projects"].get("active") or 0,
        "total_projects": ctx["assets"]["projects"].get("total") or 0,
    }


def compute_jobs_view(ctx: dict) -> dict:
    def norm(job):
        return str(job.get("status_norm") or "").strip()

    def stalled(job):
        n = norm(job)
        return n == "stalled" or (n in ("pending", "running", "retrying") and bool(job.get("is_stalled")))

    active = [j for j in ctx["jobs"] if norm(j) in ("pending", "running", "retrying") or norm(j) == "stalled"]
    stalled_jobs = [j for j in active if stalled(j)]
    running_jobs = [j for j in active if not stalled(j)]
    if running_jobs and stalled_jobs:
        chip = f"运行中 {len(running_jobs)} · 待恢复 {len(stalled_jobs)} 个任务"
    elif running_jobs:
        chip = f"运行中任务 {len(running_jobs)}"
    elif stalled_jobs:
        chip = f"待恢复任务 {len(stalled_jobs)}"
    else:
        chip = "运行中任务 0"
    return {"running": running_jobs, "stalled": stalled_jobs, "idle": not active, "chip": chip,
            "count": len(running_jobs) + len(stalled_jobs)}


def compute_ai_view(ctx: dict) -> dict:
    cfg = ctx["ai_config"] or {}
    configured = bool(cfg.get("has_key"))
    logs = ctx["call_logs"] or []
    if not configured:
        return {"configured": False, "prefix": "AI 模型未配置", "latency": False}
    if not logs:
        return {"configured": True, "prefix": "AI 已配置 · 尚未验证连接", "latency": True}
    status = str(logs[0].get("status") or "")
    prefix = {
        "ok": "AI 连接正常", "cache_hit": "AI 缓存命中", "empty": "AI 调用异常", "schema_invalid": "AI 调用异常",
    }.get(status, "AI 连接异常")
    return {"configured": True, "prefix": prefix, "latency": True, "latest_status": status}


def aggregate_recent_records(records: list[dict]) -> list[dict]:
    """镜像 DashboardView.recentAggregation：按 id/时间倒序、同对象 30 分钟合并、每对象最多 2 簇、按锚点倒序。"""
    ordered = sorted(records, key=lambda r: (r["_time"], r["_id"]), reverse=True)
    clusters = []
    for rec in ordered:
        key = (rec["target_type"], rec["target_id"])
        anchor = None
        for c in clusters:
            if c["key"] == key and c["anchor_time"] > 0 and rec["_time"] > 0 and c["anchor_time"] - rec["_time"] <= RECENT_MERGE_WINDOW_MS:
                anchor = c
                break
        if anchor is not None:
            anchor["items"].append(rec)
        else:
            clusters.append({"key": key, "target_type": rec["target_type"], "target_id": rec["target_id"],
                             "anchor_time": rec["_time"], "items": [rec]})
    by_obj: dict = {}
    for c in clusters:
        by_obj.setdefault(c["key"], []).append(c)
    kept, folded = [], []
    for key, lst in by_obj.items():
        s = sorted(lst, key=lambda c: c["anchor_time"], reverse=True)
        kept.extend(s[:2])
        hidden = s[2:]
        if hidden:
            folded.append({"count": sum(len(c["items"]) for c in hidden)})
    kept.sort(key=lambda c: c["anchor_time"], reverse=True)
    rows = []
    for c in kept:
        items = c["items"]
        head = next((it for it in items if it["action"] not in EDIT_LIKE_ACTIONS), items[0])
        name = head.get("name") or next((it.get("name") for it in items if it.get("name")), "")
        type_label = TARGET_TYPE_LABELS.get(c["target_type"], "对象")
        verb = ACTION_LABELS.get(head["action"], head["action"] or "操作")
        if name:
            text = f"{verb}{type_label}「{name}」"
        elif c["target_id"] > 0:
            text = f"{verb}{type_label} #{c['target_id']}"
        else:
            text = f"{verb}{type_label}"
        count = len(items)
        rows.append({
            "text": text, "display": text + (f" · {count} 次操作" if count > 1 else ""),
            "count": count, "target_type": c["target_type"], "target_id": c["target_id"],
            "route": action_route_for(c["target_type"], c["target_id"]),
            "image": head["action"], "anchor_time": c["anchor_time"],
        })
    return rows


def compute_ops_view(ctx: dict) -> dict:
    """预测本次种子写入后的「最近处理 / 最近操作 / 全部记录」——写入顺序固定，可精确推演。"""
    plan = ctx["scenarios_plan"]
    base_id = max([r.get("id") or 0 for r in (ctx["review_feed_pre"] or [])] + [0])
    base_time = time.time() * 1000
    writes = []
    seq = 0

    def add(target_type, target_id, action, name):
        nonlocal seq
        seq += 1
        writes.append({
            "target_type": target_type, "target_id": target_id, "action": action, "name": name,
            "_id": base_id + seq, "_time": base_time + seq,
        })

    for i, sc in enumerate(plan):
        tid = sc["existing_id"] if sc["existing_id"] else 900000 + i
        if sc.get("repair"):
            add("e2e_scenario", tid, "delete", sc["name"])
        add("e2e_scenario", tid, sc.get("_action", "edit" if sc["existing_id"] else "create"), sc["name"])
    for i, sc in enumerate(plan):
        tid = sc["existing_id"] if sc["existing_id"] else 900000 + i
        add("e2e_scenario", tid, "approve", sc["name"])
    suite_tid = ctx["existing_suite"]["id"] if ctx["existing_suite"] else 999999
    if ctx["suite_new"]:
        add("e2e_suite", suite_tid, "create", SUITE_NAME)
    add("e2e_suite", suite_tid, "edit", SUITE_NAME)

    recent_feed = sorted(writes, key=lambda r: (r["_time"], r["_id"]), reverse=True)[:RECENT_FETCH_LIMIT]
    rows = aggregate_recent_records(recent_feed)
    op_visible = rows[:RECENT_VISIBLE_ROWS]

    # 最近处理：最近一条「审核/编辑类动作」且对象路由有效
    newest_first = sorted(writes, key=lambda r: (r["_time"], r["_id"]), reverse=True)
    handling_item = next(
        (r for r in newest_first if r["action"] in HANDLING_ACTIONS and action_route_for(r["target_type"], r["target_id"]) != "/"),
        None,
    )
    resume_text = None
    resume_btn_text = "继续处理"
    if handling_item:
        label = TARGET_TYPE_LABELS.get(handling_item["target_type"], "对象")
        verb = ACTION_LABELS.get(handling_item["action"], handling_item["action"])
        resume_text = f"{verb}{label}「{handling_item['name']}」" if handling_item["name"] else f"{verb}{label} #{handling_item['target_id']}"
        resume_btn_text = "继续编辑" if handling_item["action"] in EDIT_LIKE_ACTIONS else "继续处理"
    newest_raw = newest_first[0]
    newest_label = TARGET_TYPE_LABELS.get(newest_raw["target_type"], "对象")
    newest_verb = ACTION_LABELS.get(newest_raw["action"], newest_raw["action"])
    drawer_first_text = (
        f"{newest_verb}{newest_label}「{newest_raw['name']}」" if newest_raw["name"]
        else f"{newest_verb}{newest_label} #{newest_raw['target_id']}"
    )

    pre_drawer_len = len(ctx["review_drawer_pre"] or [])
    if pre_drawer_len >= RECENT_DRAWER_PAGE_SIZE:
        drawer_count = RECENT_DRAWER_PAGE_SIZE
        drawer_has_more = True
    else:
        total_after = pre_drawer_len + len(writes)
        drawer_count = min(RECENT_DRAWER_PAGE_SIZE, total_after)
        drawer_has_more = total_after >= RECENT_DRAWER_PAGE_SIZE
    drawer_summary = (
        f"按时间倒序 · 已加载 {drawer_count} 条，可继续加载更早记录（接口单次最多 200 条）" if drawer_has_more
        else f"按时间倒序 · 已显示全部 {drawer_count} 条记录"
    )
    return {
        "op_rows": op_visible,
        "op_visible": len(op_visible),
        "op_foot": f"最近操作 {len(op_visible)} 条 · 按时间倒序",
        "resume_text": resume_text,
        "resume_aria": f"继续最近处理：{resume_text}" if resume_text else None,
        "resume_btn_text": resume_btn_text,
        "drawer_first_text": drawer_first_text,
        "drawer_count": drawer_count,
        "drawer_has_more": drawer_has_more,
        "drawer_summary": drawer_summary,
        "new_writes": len(writes),
    }


# ============================================================================
# 4. 场景步骤生成（13 条；全部只读；期望值全部来自 ctx 动态取数）
# ============================================================================
def h1(title: str):
    return atext(H1, title, True)


def _safe_click_aria(aria: str) -> bool:
    return bool(aria) and not _has_keyword(aria, WRITE_KEYWORDS)


def build_s01(ctx: dict) -> list[dict]:
    """NOW 主状态（当前未解决异常/回退最高优先待办/全部完成自适应）+ 首屏结构 + 信号条 + 快捷入口存在。"""
    now = ctx["now"]
    sig = ctx["signals"]
    work = ctx["work"]
    steps = [nav("/"), wait(CSS(".focus")), wait(CSS(".focus-badge")), wait(CSS(".grid")), wait(CSS(".topbar"))]
    steps.append(wait(CSS(".q-row")) if work["work_total"] > 0 else wait(CSS(".q-empty")))
    if sig:
        steps.append(wait(CSS(".focus-signal")))
    steps += [
        atext(CSS(".focus"), now["eyebrow"], False),
        atext(CSS(".focus-badge"), now["badge"], False),
    ]
    if now["state"] == "anomaly":
        top = now["top"]
        h2_tail = f"有 {top['failed']} 个场景未通过" if top["kind"] == "web" else (
            f"有 {top['failed']} 个接口用例未通过" if top["failed"] > 0 else "接口执行异常"
        )
        steps += [
            atext(CSS(".focus h2"), h2_tail, False),
            atext(CSS(".focus h2"), now["h2"].split("有 ")[0], False),
            atext(CSS(".focus-impact"), now["impact"], False),
            atext(CSS(".focus-actions"), now["extra"], False),
            avis(ROLE("查看待处理失败记录", exact=True)),
            atext(CSS(".focus-actions"), now["primary_text"], False),
            atext(CSS(".focus-actions"), "Web 执行记录" if top["kind"] == "web" else "接口执行记录", False),
        ]
        for part in now["sub_parts"]:
            steps.append(atext(CSS(".focus-sub"), part, False))
        if _safe_click_aria("查看待处理失败记录") and now["primary_report"]:
            steps += [
                click(ROLE("查看待处理失败记录", exact=True)),
                wait(TEXT(now["primary_report"])),
                wait(DRAWER),
                atext(DRAWER, now["primary_report"], False),
            ]
            # 返回首页：NOW 稳定仍为当前未解决异常（刷新保持）
            steps += [nav("/"), wait(CSS(".focus-badge")), atext(CSS(".focus-badge"), now["badge"], False)]
    elif now["state"] == "work":
        top = now["top"]
        if top["count"] > 0:
            steps += [atext(CSS(".focus h2"), f"{top['count']} {top['count_unit']}待处理", False)]
        steps += [
            atext(CSS(".focus h2"), top["title"], False),
            atext(CSS(".focus-sub"), "当前没有待处理的失败", False),
            atext(CSS(".focus-impact"), now["impact"], False),
        ]
        if now["extra"]:
            steps.append(atext(CSS(".focus-actions"), now["extra"], False))
        if _safe_click_aria(top["action_aria"]):
            target_h1 = {
                "/requirements": "AI 需求分析",
                "/testcases": "测试用例管理",
                "/testpoints": "测试点管理",
                "/e2e/scenarios": "测试场景",
                "/e2e/runs": "执行记录",
                "/executions": "执行中心",
                "/projects": "项目管理",
            }
            page = next((v for k, v in target_h1.items() if top["action_route"].startswith(k)), None)
            steps += [click(ROLE(top["action_aria"], exact=True), scope=scope_container(".focus")), wait(ROW)]
            if page:
                steps.append(h1(page))
            steps += [nav("/"), wait(CSS(".focus-badge")), atext(CSS(".focus-badge"), now["badge"], False)]
        else:
            steps.append(avis(ROLE(top["action_aria"], exact=True)))
    else:
        steps += [
            atext(CSS(".focus h2"), "当前没有需要处理的异常或待办", False),
            atext(CSS(".focus-sub"), "待办已清空", False),
            avis(ROLE("查看 Web 执行记录", exact=True)),
            avis(ROLE("全部项目", exact=True)),
        ]
    # 快捷启动 5 项存在 + 文案（点击落点见 hp-smoke-02）
    qlabels = ["上传文档", "AI 需求分析", "Web 自动化", "需求覆盖报告", "AI 评测中心"]
    steps += [
        acount(CSS(".quick"), 5),
        avis(ROLE("快捷启动", role="group", exact=True)),
        avis(ROLE("粘贴需求", exact=True)),
    ]
    for label in qlabels:
        steps.append(atext(CSS(".focus-foot"), label, False))
    # 信号条结构（语义与点击见 hp-smoke-04；点击由只读辅助脚本覆盖写门禁）
    if sig:
        steps += [
            acount(CSS(".sig-bar"), len(sig)),
            atext(CSS(".sig-legend"), ctx["signal_legend"], True),
            atext(CSS(".sig-note"), ctx["signal_note"], True),
        ]
    return steps


def build_s02(ctx: dict) -> list[dict]:
    """快捷启动 5 项：上传文档（直达，写门禁不点击）/AI 需求分析/Web 自动化/需求覆盖报告/AI 评测中心。"""
    home = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".quick"))]
    steps = [*home, acount(CSS(".quick"), 5)]
    # 上传文档：按钮名含写词「上传」，只读场景不点击；以同路由直达覆盖（与 wb-self-01 同法）
    steps += [avis(ROLE("上传文档", exact=True)), nav("/documents?upload=1"), wait(TEXT("文档名称")), wait(ROLE("上传文档", exact=True)), h1("文档中心")]
    steps += [*home, click(ROLE("AI 需求分析", exact=True)), wait(ROLE("复核状态", role="combobox", exact=True)), wait(ROW), h1("AI 需求分析")]
    steps += [*home, click(ROLE("Web 自动化", exact=True)), wait(ROLE("新建业务链", exact=True)), h1("测试套件")]
    steps += [*home, click(ROLE("需求覆盖报告", exact=True)), wait(TEXT("需求总数")), h1("需求覆盖报告")]
    steps += [*home, click(ROLE("AI 评测中心", exact=True)), wait(TEXT("开始与概览")), h1("AI 评测中心")]
    return steps


def build_s03(ctx: dict) -> list[dict]:
    """运行脉搏：30 天运行级/项级/分域、最近失败/成功胶囊、失败格、口径弹层。"""
    ex = ctx["exec_pred"]
    rl = ex["run_level"]
    il = ex["item_level"]
    rate_txt = fmt_ratio(rl.get("rate"))
    item_rate_txt = fmt_ratio(il.get("rate"))
    skipped_items = ex["_skipped_items"]
    item_denom = ex["_item_denominator"]
    running = ex["_running"]
    win = ctx["summary"].get("window_days") or 30
    lf = ctx["latest_failed"]
    lp = ctx["latest_passed"]
    steps = [nav("/"), wait(CSS(".pulse")), wait(CSS(".pstat")), wait(CSS(".ring-wrap")), wait(CSS(".focus-signal"))]
    steps += [
        acount(CSS(".pstat"), 3),
        avis(CSS(".ring-wrap")),
        atext(CSS(".ring-center"), "运行通过率", False),
        atext(CSS(".ring-center"), rate_txt, False),
        avis(ROLE(f"运行级通过率 {rate_txt}，{rl['passed']}/{rl['terminal']} 次终态，近 {win} 天", role="img", exact=True)),
        atext(CSS(".pstat .k"), "执行", False),
        atext(CSS(".pstat.pass .k"), "通过", False),
        atext(CSS(".pstat.fail .k"), "失败", False),
        atext(CSS(".pstat"), f"{rl['runs']}次", False),
        atext(CSS(".pstat.pass"), f"{rl['passed']}次", False),
        atext(CSS(".pstat.fail"), f"{rl['failed']}次", False),
        atext(CSS(".pulse-sub"), f"{rl['passed']}/{rl['terminal']} 次终态", False),
        atext(CSS(".pulse-sub"), f"取消 {rl['cancelled']}、中断 {rl['interrupted']} 计入", False),
        atext(CSS(".pulse-sub"), f"执行中 {running} 不计入", False),
        atext(CSS(".pulse-split"), f"项级 {il['passed']} 通过 · {il['failed']} 失败 · {skipped_items} 跳过 · {item_rate_txt}", False),
        atext(CSS(".pulse-split"), f"Web UI {ex['_web']['runs']} 次 · 接口 {ex['_api']['runs']} 次", False),
    ]
    # 最近失败胶囊：全量最新失败（当前/已覆盖/历史）；点击 → 最近失败记录
    if lf:
        lf_short = "Web" if lf["kind"] == "web" else "接口"
        lf_exec = "Web 执行" if lf["kind"] == "web" else "接口执行"
        steps += [
            atext(CSS(".pulse-recent"), f"最近失败 {lf_short} #{lf['id']}", False),
            atext(CSS(".pulse-recent"), lf["pill_label"], False),
            avis(ROLE(f"最近失败 {lf_exec} #{lf['id']}", exact=True)),
        ]
        if lf["kind"] == "web":
            steps += [
                click(TEXT(f"最近失败 {lf_short} #{lf['id']}")),
                wait(TEXT(f"执行报告 #{lf['id']}")),
                wait(DRAWER),
                atext(DRAWER, f"执行报告 #{lf['id']}", False),
                nav("/"),
                wait(CSS(".pulse")),
            ]
    # 最近成功胶囊：全量最新通过
    if lp:
        lp_short = "Web" if lp["kind"] == "web" else "接口"
        lp_exec = "Web 执行" if lp["kind"] == "web" else "接口执行"
        steps += [
            atext(CSS(".pulse-recent"), f"最近成功 {lp_short} #{lp['id']}", False),
            avis(ROLE(f"最近成功 {lp_exec} #{lp['id']}", exact=True)),
        ]
        if lp["kind"] == "web":
            steps += [
                click(TEXT(f"最近成功 {lp_short} #{lp['id']}")),
                wait(TEXT(f"执行报告 #{lp['id']}")),
                wait(DRAWER),
                atext(DRAWER, f"执行报告 #{lp['id']}", False),
                nav("/"),
                wait(CSS(".pulse")),
            ]
    steps.append(atext(CSS(".pulse-recent"), "点击直达记录", False))
    # 注：运行脉搏「失败 N 次」格 aria 含写词「执行」（role 点击会被判写），可见文案跨 span（TEXT 无法命中），
    # 平台只读场景不点击；其落点（最近失败记录）由只读辅助脚本 homepage-smoke-aux-routes.mjs 用真实浏览器验证。
    # 口径弹层
    steps += [click(ROLE("查看运行统计口径", exact=True)), wait(CSS(".stat-info"))]
    stat = CSS(".stat-info")
    steps += [
        atext(stat, "统计周期", False),
        atext(stat, f"近 {win} 天", False),
        atext(stat, f"运行级：{rl['runs']} 次执行、{rl['terminal']} 次终态，{rl['passed']} 次通过、{rl['failed']} 次失败；通过率 {rate_txt}（{rl['passed']}/{rl['terminal']} 次终态）", False),
        atext(stat, f"取消 {rl['cancelled']}、中断 {rl['interrupted']} 计入分母；执行中 {running} 不计入", False),
        atext(stat, f"项级：通过项 {il['passed']}、失败项 {il['failed']}、跳过项 {skipped_items}；项级通过率 {item_rate_txt}（分母 {item_denom} 项 = 通过项+失败项；跳过项不计入）", False),
        atext(stat, f"分域：接口 {ex['_api']['runs']} 次（通过 {ex['_api']['completed_runs']}、失败 {ex['_api']['failed_runs']}）；Web UI {ex['_web']['runs']} 次（通过 {ex['_web']['passed_runs']}、失败 {ex['_web']['failed_runs']}，其中异常 {ex['_web']['error_runs']}）", False),
        atext(stat, "接口执行 completed 但存在失败用例时，计入项级失败并显示「用例有失败」", False),
        atext(stat, "Signal Desk 语义", False),
        atext(stat, "之后同组跑通了标「后来已通过」", False),
        atext(stat, "两种旧失败都不占待办，只留在运行脉搏、信号条和最近执行里", False),
        atext(stat, "看全部历史，不限 30 天、也不受列表 50 条限制", False),
        atext(stat, "分母为 0 时通过率显示「—」", False),
        atext(stat, "失败定位", False),
    ]
    steps += [
        click(ROLE("查看运行统计口径", exact=True)),
        wait(CSS(".stat-info"), state="hidden"),
        ahidden(CSS(".stat-info")),
    ]
    return steps


def build_s04(ctx: dict) -> list[dict]:
    """最近 8 次信号条：条数/类计数/顺序/图例/aria 语义；点击由只读辅助脚本覆盖（写门禁）。"""
    sig = ctx["signals"]
    sc = ctx["sig_counts"]
    # 先等 summary 就绪（focus-badge 仅在 summary/e2eFeed/apiFeed 非 loading 时出现）：
    # 否则信号条可能先按 feed 回退渲染（非当前失败一律 hist），与 anomalies 全量判定不一致。
    steps = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".focus-signal")), wait(CSS(".sig-bar"))]
    steps += [
        acount(CSS(".sig-bar"), len(sig)),
        acount(CSS(".sig-bar.ok"), sc["ok"]),
        acount(CSS(".sig-bar.fail"), sc["fail"]),
        acount(CSS(".sig-bar.hist"), sc["hist"]),
        acount(CSS(".sig-bar.old"), sc["old"]),
        acount(CSS(".sig-bar.neutral"), sc["neutral"]),
        atext(CSS(".sig-legend"), ctx["signal_legend"], True),
        atext(CSS(".sig-note"), ctx["signal_note"], True),
        atext(CSS(".focus-signal"), "最近 8 次 · 旧→新", False),
    ]
    for idx, bar in enumerate(sig, start=1):
        steps.append(acount(CSS(f".sig-bars .sig-bar:nth-child({idx}).{bar['cls']}"), 1))
        steps.append(avis(ROLE(bar["aria"], exact=True)))
    return steps


def build_s05(ctx: dict) -> list[dict]:
    """待处理队列：项数、分类 Tab、展开收起、执行失败行/治理合并行、复核与失败 CTA 落点。"""
    work = ctx["work"]
    gov = ctx["governance"]
    items = work["items"]
    rows = work["rows"]
    tabs = work["tabs"]
    steps = [nav("/"), wait(CSS(".queue")), wait(CSS(".q-row"))]
    if work["work_total"] == 0:
        steps += [wait(CSS(".q-empty")), atext(CSS(".q-empty"), "待办已清空", False), atext(CSS(".queue"), "当前没有待处理的失败或待办事项", False)]
        return steps
    steps += [
        atext(CSS(".queue .card-hint"), f"{work['work_total']} 项 · 按风险排序", False),
        acount(CSS(".qtab"), len(tabs)),
    ]
    for idx, (key, label, count) in enumerate(tabs, start=1):
        steps.append(atext(CSS(f".qtabs .qtab:nth-child({idx})"), label, False))
        steps.append(atext(CSS(f".qtabs .qtab:nth-child({idx}) b"), str(count), True))
    steps += [acount(CSS(".q-row"), work["dom_rows"]), acount(CSS(".q-row:visible"), work["visible_default"])]
    # 首行（执行失败）与默认可见行内容（recover 行在 1440 折叠，展开后再断言）
    for it in items:
        if it["key"].startswith("gov-") or it["key"].startswith("asset-"):
            continue
        steps.append(atext(CSS(".q-list"), it["title"], False))
        steps.append(atext(CSS(".q-list"), it["count_text"], False))
    if items and items[0]["key"] == "exec-failed":
        top = ctx["unresolved"][0]
        top_ctx = next((a["context"] for a in ctx["unresolved"] if a["id"] == top["id"] and a["kind"] == top["kind"]), "")
        steps += [
            atext(CSS(".q-row"), "执行失败", False),
            atext(CSS(".q-row"), items[0]["count_text"], False),
            atext(CSS(".q-row"), f"{'Web 执行记录' if top['kind'] == 'web' else '接口执行记录'} #{top['id']}" + (f"「{top_ctx}」" if top_ctx else ""), False),
            atext(CSS(".q-row"), "只算待处理失败", False),
        ]
    gov_row = CSS(".q-row[data-kind='gov']")
    steps += [
        wait(gov_row),
        atext(gov_row, "开放质疑点", False),
        atext(gov_row, f"{len(gov['rows'])} 类", False),
        atext(gov_row, f"总量 {fmt_int(gov['total_open'])} 条（≠ 待办数）· 当前可处理 {gov['total_actionable']} 条", False),
        atext(gov_row, f"展开 {len(gov['rows'])} 类", False),
    ]
    # 可见复核/待审核 CTA 存在（写词 CTA 只断言存在）
    for it in items:
        if it["kind"] != "review":
            continue
        if it["key"] == "review-e2e-scenarios":
            steps.append(avis(ROLE(it["action_aria"], exact=True)))
        else:
            steps.append(avis(ROLE(it["action_aria"], exact=True)))
    # 分类 Tab 筛选：执行/恢复 Tab 名含写词（执行/恢复）→ 平台只读场景不点击（由只读辅助脚本验证）；
    # 复核/治理 Tab 名不含写词，可在平台场景内点击验证筛选与行数。
    # 新文案 Tab：执行 1 / 复核/审核 4 / 质疑点 5 / 恢复/回溯 2
    # 平台只读场景仅可点击「质疑点」Tab（其余 Tab 名含写词：执行/审核/恢复/回溯）；
    # 执行/复核/恢复 Tab 筛选由只读辅助脚本 homepage-smoke-aux-routes.mjs 真实点击验证。
    for key, label, count in tabs:
        if key == "all":
            continue
        if key != "gov":
            steps.append(avis(TAB(f"{label} {count}")))
            continue
        exp_visible = 1 if work["counts"]["gov"] else 0
        foot_filter = f"当前筛选：质疑点 · {len(gov['rows'])} 类合并 1 行"
        steps += [click(TAB(f"{label} {count}")), wait(TEXT(foot_filter))]
        if exp_visible > 0:
            steps += [acount(CSS(".q-row:visible"), exp_visible), atext(CSS(".q-row"), "开放质疑点", False)]
        else:
            steps.append(atext(CSS(".queue"), "当前筛选下没有待办事项。", False))
        steps += [click(TAB(f"全部 {work['counts']['all']}")), wait(TEXT("当前筛选"), state="hidden")]
    # 展开其余待办 / 收起
    has_recover = work["counts"]["recover"] > 0
    steps += [avis(ROLE("查看全部待办", exact=True))]
    if has_recover:
        steps += [click(ROLE("查看全部待办", exact=True)), wait(CSS(".q-row[data-kind='recover']"))]
    else:
        steps += [click(ROLE("查看全部待办", exact=True))]
    steps += [wait(TEXT("已显示全部")),
        acount(CSS(".q-row:visible"), work["dom_rows"]),
        atext(CSS(".q-foot"), "已显示全部", False),
        atext(CSS(".q-foot"), f"{work['dom_rows']} 行", False),
        atext(CSS(".q-foot"), f"{work['work_total']} 项", False),
    ]
    # 展开后 recover 行可见：断言其标题/数量/口径文案与 CTA 存在
    # 「去核实」已不含写词（新文案），可在平台场景验证落点；「去恢复」仍含写词 → 仅断言存在，落点由辅助脚本验证。
    backtrack_item = None
    for it in items:
        if not it["key"].startswith("asset-"):
            continue
        steps.append(atext(CSS(".q-list"), it["title"], False))
        steps.append(atext(CSS(".q-list"), it["count_text"], False))
        steps.append(atext(CSS(".q-list"), it["impact"], False))
        steps.append(avis(ROLE(it["action_aria"], exact=True)))
        if it["key"] == "asset-backtrack":
            backtrack_item = it
    if backtrack_item and _safe_click_aria(backtrack_item["action_aria"]):
        steps += [
            click(ROLE(backtrack_item["action_aria"], exact=True)),
            wait(ROW),
            aurl(backtrack_item["action_route"]),
            h1("AI 需求分析"),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".q-row")),
            click(ROLE("查看全部待办", exact=True)),
            wait(TEXT("已显示全部")),
        ]
    steps += [
        avis(ROLE("收起其余待办", exact=True)),
        click(ROLE("收起其余待办", exact=True)),
        wait(TEXT("已显示全部"), state="hidden"),
    ]
    if has_recover:
        steps += [wait(CSS(".q-row[data-kind='recover']"), state="hidden")]
    steps += [
        acount(CSS(".q-row:visible"), work["visible_default"]),
        atext(CSS(".q-foot"), f"{work['work_total']} 项", False),
    ]
    # CTA 落点：执行失败行（可见文案「查看 #id」不含写词；aria 含「执行」不点击）
    if items and items[0]["key"] == "exec-failed":
        top = ctx["unresolved"][0]
        # 新文案：Web → 「查看报告」；接口 → 「查看详情」；均不含写词，可见文案 TEXT 点击（aria 含「执行」不可用 role）
        cta_text = "查看报告" if top["kind"] == "web" else "查看详情"
        steps += [click(TEXT(cta_text)), wait(ROW)]
        if top["kind"] == "web":
            steps += [wait(TEXT(f"执行报告 #{top['id']}")), wait(DRAWER), atext(DRAWER, f"执行报告 #{top['id']}", False)]
        else:
            steps += [h1("执行中心")]
        steps += [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".queue")), wait(CSS(".q-row"))]
    # 复核 CTA 落点（role 名不含写词；目标页 URL 精确断言）
    review_targets = [
        ("review-requirements", "AI 需求分析"),
        ("review-testcases", "测试用例管理"),
        ("review-testpoints", "测试点管理"),
    ]
    for key, page_h1 in review_targets:
        it = next((x for x in items if x["key"] == key), None)
        if not it:
            continue
        steps += [
            click(ROLE(it["action_aria"], exact=True), scope=scope_container("#queue")),
            wait(ROW),
            aurl(it["action_route"]),
            h1(page_h1),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".queue")),
            wait(CSS(".q-row")),
        ]
    return steps


def build_s06(ctx: dict) -> list[dict]:
    """治理事项：合并行、展开 5 类三口径、可处理/涉及需求入口、收起。"""
    gov = ctx["governance"]
    rows = gov["rows"]
    work_total = ctx["work"]["work_total"]
    steps = [nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")), wait(CSS(".q-row[data-kind='gov']"))]
    steps += [
        atext(CSS(".queue .card-hint"), f"{work_total} 项", False),
        atext(CSS(".q-row[data-kind='gov']"), "开放质疑点", False),
        atext(CSS(".q-row[data-kind='gov']"), f"总量 {fmt_int(gov['total_open'])} 条（≠ 待办数）", False),
        atext(CSS(".q-row[data-kind='gov']"), f"当前可处理 {gov['total_actionable']} 条", False),
        avis(ROLE("展开质疑点明细", exact=True)),
        click(ROLE("展开质疑点明细", exact=True)),
        wait(CSS(".gov-sub")),
        acount(CSS(".gov-sub"), len(rows)),
    ]
    for row in rows:
        metrics = (
            f"开放质疑点 {row['open']}·涉及 {row['req_text']} 条需求·当前可处理 {row['actionable']}（{row['action_req_text']} 条需求）"
        )
        steps += [
            atext(CSS("#gov-detail"), row["label"], False),
            atext(CSS("#gov-detail"), metrics, False),
            avis(ROLE(row["action_aria"], exact=True)),
        ]
        if row["action_label"]:
            steps.append(atext(CSS("#gov-detail"), row["action_label"], False))
    steps += [
        atext(CSS("#gov-detail"), "开放质疑点 = 需求上待澄清问题的条数（不是待办任务数）", False),
        atext(CSS("#gov-detail"), "三口径与统计口径不变", False),
    ]
    # 可处理入口（aria 不含写词）与无当前可处理入口（涉及需求）
    actionable = next((r for r in rows if r["actionable"] > 0 and _safe_click_aria(r["action_aria"])), None)
    non_actionable = next((r for r in rows if r["actionable"] == 0 and _safe_click_aria(r["action_aria"])), None)
    if actionable:
        steps += [
            click(ROLE(actionable["action_aria"], exact=True)),
            wait(ROW),
            aurl(actionable["route"]),
            h1("AI 需求分析"),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".queue")),
            wait(CSS(".q-row")),
            click(ROLE("展开质疑点明细", exact=True)),
            wait(CSS(".gov-sub")),
        ]
    if non_actionable:
        steps += [
            click(ROLE(non_actionable["action_aria"], exact=True)),
            wait(ROW),
            aurl(non_actionable["route"]),
            h1("AI 需求分析"),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".queue")),
            wait(CSS(".q-row")),
            click(ROLE("展开质疑点明细", exact=True)),
            wait(CSS(".gov-sub")),
        ]
    # 收起
    steps += [
        click(ROLE("收起质疑点明细", exact=True)),
        wait(CSS(".gov-sub"), state="hidden"),
        ahidden(CSS("#gov-detail")),
        atext(CSS(".q-row[data-kind='gov']"), f"总量 {fmt_int(gov['total_open'])} 条（≠ 待办数）", False),
    ]
    return steps


def build_s07(ctx: dict) -> list[dict]:
    """最近处理：仅审核/编辑记录；继续处理 → 业务链编辑弹窗（套件名称=冒烟套件，不保存）。"""
    ops = ctx["ops_view"]
    steps = [nav("/"), wait(CSS(".recent")), wait(CSS(".focus-badge"))]
    if not ops["resume_text"]:
        steps += [ahidden(CSS(".resume"))]
        return steps
    steps += [
        wait(CSS(".resume")),
        atext(CSS(".resume"), "最近处理", False),
        atext(CSS(".resume"), "最近审核/编辑记录", False),
        atext(CSS(".resume"), "非浏览历史", False),
        atext(CSS(".resume"), ops["resume_text"], False),
        atext(CSS(".resume-sub"), "最近审核/编辑记录，非浏览历史", False),
        atext(CSS(".resume"), ops["resume_btn_text"], False),
        avis(ROLE(ops["resume_aria"], exact=True)),
        click(ROLE(ops["resume_aria"], exact=True)),
        wait(TEXT("编辑业务链")),
        wait(CSS(".el-dialog")),
        h1("测试套件"),
        wait(ROW),
        avalue(LABEL("套件名称"), SUITE_NAME),
    ]
    return steps


def build_s08(ctx: dict) -> list[dict]:
    """最近执行：异常优先、当前/已覆盖/历史标签计数与顺序、首行语义、运行中行、刷新。"""
    rows = ctx["exec_rows"]
    if not rows:
        return [nav("/"), wait(CSS(".recent")), atext(CSS(".recent"), "暂无执行记录", False)]
    first = rows[0]
    current_n = sum(1 for r in rows if r["current"])
    uncovered_n = sum(1 for r in rows if r["historical"] and not r["covered"])
    covered_n = sum(1 for r in rows if r["historical"] and r["covered"])
    visible = min(4, len(rows))
    steps = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".recent")), wait(CSS(".exec-row"))]
    steps += [
        atext(CSS(".recent .prio-pill"), "失败优先", False),
        atext(CSS(".recent-foot"), "待处理置顶；其余按时间倒序", False),
        atext(CSS(".recent-foot"), "旧失败：后来已通过/没通过", False),
        acount(CSS(".exec-row"), len(rows)),
        acount(CSS(".exec-row:visible"), visible),
    ]
    # 首行：当前未解决异常（或最近执行）
    steps += [atext(CSS(".exec-row"), f"#{first['id']}", False), atext(CSS(".exec-row"), first["status_text"], False)]
    if first["current"]:
        steps.append(atext(CSS(".exec-row"), "待处理", False))
    if first["kind"] == "web" and first["metrics"] != "running":
        steps.append(atext(CSS(".exec-row"), first["metrics"], False))
    # 当前置顶顺序：前 current_n 行均带「当前」标签
    for i in range(1, current_n + 1):
        steps.append(acount(CSS(f".exec-list .exec-row:nth-child({i}) .hist-tag.current"), 1))
    # 标签计数：当前 / 已覆盖 / 历史（未覆盖）
    steps += [
        acount(CSS(".exec-row .hist-tag.current"), current_n),
        acount(CSS(".exec-row .hist-tag.uncovered"), uncovered_n),
        acount(CSS(".exec-row .hist-tag:not(.current):not(.uncovered)"), covered_n),
    ]
    # 本次运行中的 run 行（若在可见/前 6 行内）
    our = next((r for r in rows if r["ours"]), None)
    if our and our["pos"] <= visible:
        steps += [
            wait(CSS(".exec-row:has-text('执行中')")),
            atext(CSS(f".exec-list .exec-row:nth-child({our['pos']})"), f"#{our['id']}", False),
            atext(CSS(f".exec-list .exec-row:nth-child({our['pos']})"), "执行中", False),
        ]
    elif our:
        steps.append(acount(CSS(f".exec-list .exec-row:has-text('#{our['id']}')"), 1))
    # 刷新最近动态（不依赖固定 sleep；刷新后首行语义保持）
    steps += [
        click(ROLE("刷新最近动态", exact=True)),
        wait(CSS(".exec-row")),
        atext(CSS(".exec-row"), f"#{first['id']}", False),
        atext(CSS(".exec-row"), first["status_text"], False),
        ahidden(CSS(".error-banner")),
    ]
    return steps


def build_s09(ctx: dict) -> list[dict]:
    """最近操作 5 行（时间倒序/同对象合并/通过场景）+ 全部记录抽屉（200 条/刷新/加载更早）+ 对象级深链。"""
    ops = ctx["ops_view"]
    steps = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".recent")), click(TAB("最近操作")), wait(CSS(".op-row"))]
    steps += [
        atext(CSS(".recent .prio-pill"), "时间倒序", False),
        atext(CSS(".recent-foot"), ops["op_foot"], False),
        acount(CSS(".op-row"), ops["op_visible"]),
    ]
    for row in ops["op_rows"]:
        steps.append(atext(CSS(".ops-list"), row["display"], False))
    first_row = ops["op_rows"][0]
    # 最近操作首行 → 套件对象深链（编辑弹窗，不保存）
    steps += [
        click(TEXT(first_row["text"]), scope=scope_container(".recent"), match="first"),
        wait(TEXT("编辑业务链")),
        wait(CSS(".el-dialog")),
        h1("测试套件"),
        avalue(LABEL("套件名称"), SUITE_NAME),
    ]
    # 全部记录抽屉
    steps += [
        nav("/"),
        wait(CSS(".focus-badge")),
        wait(CSS(".recent")),
        click(TAB("最近操作")),
        wait(CSS(".op-row")),
        avis(ROLE("打开全部操作记录", exact=True)),
        click(ROLE("打开全部操作记录", exact=True)),
        wait(CSS(".record-drawer")),
        wait(CSS(".record-row")),
        atext(CSS(".record-summary"), ops["drawer_summary"], True),
        acount(CSS(".record-row"), ops["drawer_count"]),
        atext(CSS(".record-row"), ops["drawer_first_text"], False),
        atext(CSS(".record-note"), "操作记录来自审核/编辑等审计（ReviewRecord），按时间倒序；点行打开对应对象", False),
    ]
    if ops["drawer_has_more"]:
        steps += [avis(ROLE("加载更早操作记录", exact=True)), atext(CSS(".record-more"), "加载更早记录", False)]
    else:
        steps += [ahidden(CSS(".record-more"))]
    # 刷新操作记录
    steps += [
        click(ROLE("刷新操作记录", exact=True)),
        wait(CSS(".record-row")),
        atext(CSS(".record-summary"), ops["drawer_summary"], True),
        acount(CSS(".record-row"), ops["drawer_count"]),
    ]
    # 全部记录首行 → 套件对象深链（编辑弹窗，套件名称=冒烟套件，不保存）
    steps += [
        click(TEXT(ops["drawer_first_text"]), scope=scope_container(".record-drawer"), match="first"),
        wait(TEXT("编辑业务链")),
        wait(CSS(".el-dialog")),
        h1("测试套件"),
        avalue(LABEL("套件名称"), SUITE_NAME),
    ]
    return steps


def build_s10(ctx: dict) -> list[dict]:
    """资产链路：五节点独立统计、积压与说明、状态 chip/总量落点、全部状态矩阵与收起。"""
    av = ctx["assets_view"]
    steps = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".pipeline-card")), wait(CSS(".st-chip"))]
    steps += [
        acount(CSS(".station"), 5),
        acount(CSS(".st-icon"), 5),
        atext(CSS(".pipeline-card"), "按资产类型独立统计 · 一眼看积压", False),
        atext(CSS(".pipeline-card"), "不代表上下游数量相等或一一对应", False),
        atext(CSS(".pipe-note"), av["pipe_note"], False),
        atext(CSS(".pipe-sum"), f"待复核资产 {av['review_total']}", False),
        atext(CSS(".pipe-sum"), f"已失效需求 {av['stale_requirements']}", False),
        atext(CSS(".pipe-sum"), f"草稿用例 {av['draft_testcases']}", False),
    ]
    for st in av["stations"]:
        sel = CSS(f".station[data-asset-key='{st['key']}']")
        steps += [atext(sel, st["label"], False), atext(sel, str(st["total"]), False)]
        if st["hot"]:
            steps.append(atext(sel, "积压", False))
        for _, _, chip_text in st["chips"]:
            steps.append(atext(sel, chip_text, False))
    # 状态 chip 落点（仅非写词 chip；已通过/已驳回因含写词不点击）
    for cand in av["chips_to_click"]:
        steps += [
            click(ROLE(cand["text"], exact=True)),
            wait(ROW),
            aurl(cand["url"]),
            h1(cand["h1"]),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".pipeline-card")),
            wait(CSS(".st-chip")),
        ]
    # 节点总量落点（需求 / 用例）
    for st in av["stations"]:
        if st["key"] not in ("requirements", "testcases"):
            continue
        steps += [
            click(ROLE(st["aria"], exact=True)),
            wait(ROW),
            aurl(st["route"]),
            h1("AI 需求分析" if st["key"] == "requirements" else "测试用例管理"),
            nav("/"),
            wait(CSS(".focus-badge")),
            wait(CSS(".pipeline-card")),
            wait(CSS(".st-chip")),
        ]
    # 全部状态矩阵
    steps += [
        avis(ROLE("展开全部状态", exact=True)),
        click(ROLE("展开全部状态", exact=True)),
        wait(CSS(".asset-matrix tbody tr")),
        acount(CSS(".asset-matrix tbody tr"), 5),
        atext(CSS(".asset-matrix"), "已驳回", False),
        atext(CSS(".asset-ledger"), "状态含义：", False),
        atext(CSS(".asset-ledger"), "合计口径：", False),
        atext(CSS(".asset-ledger"), "已失效项需先恢复再复核", False),
        avis(ROLE("收起全部状态", exact=True)),
    ]
    for rowkey in ("requirements", "testpoints", "testcases"):
        cells = av["matrix"][rowkey]
        base = f".asset-matrix tr[data-asset-row='{rowkey}']"
        steps.append(atext(CSS(f"{base} .matrix-num.total"), str(cells["total"]), True))
        for state in ("needs_review", "draft", "approved", "stale", "rejected"):
            steps.append(atext(CSS(f"{base} [data-state-key='{state}']"), str(cells[state]), True))
    steps += [
        click(ROLE("收起全部状态", exact=True)),
        wait(CSS(".asset-matrix"), state="hidden"),
        ahidden(CSS(".asset-matrix")),
    ]
    return steps


def build_s11(ctx: dict) -> list[dict]:
    """项目动态：5 行统计、隐藏说明、未归属入口（?project_id=-1）、全部项目、项目名落点。"""
    pv = ctx["projects_view"]
    rows = pv["rows"]
    our = rows[0]
    steps = [nav("/"), wait(CSS(".focus-badge")), wait(CSS(".projects")), wait(CSS(".proj-row"))]
    steps += [
        atext(CSS(".projects"), "项目动态", False),
        atext(CSS(".projects"), "资产与最近执行", False),
        acount(CSS(".proj-row"), len(rows)),
        atext(CSS(".projects .card-head"), f"全部项目{pv['active_projects']}", False),
    ]
    # 首行=本项目（seed 刚更新：场景+N/套件+1/运行中 run）
    sel = CSS(".proj-row:nth-child(1)")
    steps += [atext(sel, our["name"], False)]
    for part in our["parts"]:
        steps.append(atext(sel, part, False))
    steps += [
        atext(sel, f"#{ctx['run_id']}", False),
        avis(ROLE(f"查看项目「{our['name']}」最近一次执行 #{ctx['run_id']}", exact=True)),
    ]
    # 其余可见行：项目名 + 最近执行（终态标签）/未执行
    for idx, row in enumerate(rows[1:], start=2):
        sel = CSS(f".proj-row:nth-child({idx})")
        steps.append(atext(sel, row["name"], False))
        latest = row["latest"]
        if latest is None:
            steps.append(atext(sel, "未执行", False))
        elif latest["label"] != "未完成":
            steps.append(atext(sel, f"#{latest['id']} {latest['label']}", False))
    if pv["hidden"] > 0:
        steps += [atext(CSS(".proj-foot"), f"另有 {pv['hidden']} 个项目未显示", False), atext(CSS(".proj-foot"), "查看全部 →", False)]
    # 未归属
    if pv["unassigned"] > 0:
        steps += [
            atext(CSS(".proj-note"), f"另有 {pv['unassigned']} 次未归属项目的 Web 记录", False),
            avis(ROLE("查看未归属记录", exact=True)),
        ]
    # 项目名 → 场景页（按项目筛选）
    steps += [
        wait(CSS(".focus-badge")),
        click(ROLE(our["aria"], exact=True)),
        wait(ROW),
        atext(H1, "测试场景", True),
        aurl(our["main_route"]),
        nav("/"),
        wait(CSS(".projects")),
    ]
    # 查看全部项目
    steps += [
        click(ROLE("查看全部项目", exact=True)),
        wait(TEXT("新建项目")),
        atext(H1, "项目管理", True),
        aurl("/projects"),
    ]
    # 未归属记录 → 执行记录（?project_id=-1）
    if pv["unassigned"] > 0:
        steps += [
            nav("/"),
            wait(CSS(".projects")),
            click(ROLE("查看未归属记录", exact=True)),
            wait(TEXT("套件执行历史")),
            atext(H1, "执行记录", True),
            wait(ROW),
            aurl("/e2e/runs?project_id=-1"),
        ]
    return steps


def build_s12(ctx: dict) -> list[dict]:
    """状态带、运行中任务抽屉（空闲/运行/待恢复自适应）与刷新；正常态无持久错误条。"""
    ai = ctx["ai_view"]
    jobs = ctx["jobs_view"]
    steps = [
        nav("/"),
        wait(CSS(".topbar")),
        wait(CSS(".focus-badge")),
        wait(TEXT("本地服务正常")),
        wait(TEXT(ai["prefix"])),
        wait(TEXT(jobs["chip"])),
        wait(TEXT("数据更新于")),
    ]
    steps += [
        atext(CSS(".topbar"), "本地服务正常", False),
        atext(CSS(".greet-main"), "欢迎回来", False),
        atext(CSS(".date"), "周", False),
        atext(CSS(".chip-ai"), ai["prefix"], False),
        atext(CSS(".topbar"), jobs["chip"], False),
        atext(CSS(".chip.updated"), "数据更新于", False),
    ]
    if ai["latency"]:
        steps += [avis(CSS(".chip-latency")), atext(CSS(".chip-latency"), "延迟", False)]
    else:
        steps.append(ahidden(CSS(".chip-latency")))
    steps += [
        ahidden(CSS(".error-banner")),
        avis(ROLE("查看运行中任务详情", exact=True)),
        click(ROLE("查看运行中任务详情", exact=True)),
        wait(CSS(".jobs-drawer-body")),
        atext(CSS(".jobs-drawer-body"), "更新于", False),
        avis(ROLE("刷新任务状态", exact=True)),
    ]
    if jobs["idle"]:
        steps += [wait(TEXT("当前没有运行中的 AI 任务")), atext(CSS(".jobs-drawer-body"), "当前没有运行中的 AI 任务", False)]
    else:
        if jobs["running"]:
            steps.append(atext(CSS(".jobs-drawer-body"), "查看进度", False))
        if jobs["stalled"]:
            steps.append(atext(CSS(".jobs-drawer-body"), "待恢复", False))
    steps += [
        click(ROLE("刷新任务状态", exact=True)),
        wait(CSS(".jobs-drawer-head")),
        atext(CSS(".jobs-drawer-body"), "更新于", False),
        nav("/"),
        wait(CSS(".focus-badge")),
        ahidden(CSS(".error-banner")),
    ]
    return steps


def build_s13(ctx: dict) -> list[dict]:
    """AI 连接真实检测（一次真实模型调用；结果成功/失败均验证终态）与正常态无错误条。"""
    ai = ctx["ai_view"]
    steps = [nav("/"), wait(CSS(".topbar")), wait(CSS(".focus-badge")), wait(TEXT(ai["prefix"])), ahidden(CSS(".error-banner"))]
    if ai["configured"]:
        steps += [
            avis(ROLE("检测 AI 连接", exact=True)),
            atext(CSS(".chip-ai"), ai["prefix"], False),
            click(ROLE("检测 AI 连接", exact=True)),
            # 终态类：实测通过(ai-verified) 或 检测未通过(ai-test_failed)；不依赖固定 sleep
            wait(CSS(".chip-ai.ai-verified, .chip-ai.ai-test_failed")),
            atext(CSS(".chip-ai"), "AI 连接", False),
            atext(CSS(".chip-latency"), "延迟", False),
            avis(ROLE("检测 AI 连接", exact=True)),
            ahidden(CSS(".error-banner")),
            atext(CSS(".chip.updated"), "数据更新于", False),
        ]
    else:
        steps += [
            wait(TEXT("AI 模型未配置")),
            atext(CSS(".chip-ai"), "AI 模型未配置", False),
            avis(CSS(".ai-alert")),
            atext(CSS(".ai-alert"), "尚未配置 AI 模型", False),
            ahidden(CSS(".error-banner")),
        ]
    return steps


BUILDERS = {
    "hp-smoke-01": build_s01,
    "hp-smoke-02": build_s02,
    "hp-smoke-03": build_s03,
    "hp-smoke-04": build_s04,
    "hp-smoke-05": build_s05,
    "hp-smoke-06": build_s06,
    "hp-smoke-07": build_s07,
    "hp-smoke-08": build_s08,
    "hp-smoke-09": build_s09,
    "hp-smoke-10": build_s10,
    "hp-smoke-11": build_s11,
    "hp-smoke-12": build_s12,
    "hp-smoke-13": build_s13,
}


def build_scenarios(ctx: dict) -> list[dict]:
    scenarios = []
    for code, name, priority, description in SCENARIO_META:
        steps = BUILDERS[code](ctx)
        scenarios.append({
            "code": code,
            "name": name,
            "priority": priority,
            "description": description,
            "module": "工作台",
            "steps": steps,
            "cleanup_steps": [],
        })
    return scenarios


def self_check_scenarios(scenarios: list[dict]) -> None:
    issues = []
    for sc in scenarios:
        for idx, step in enumerate(sc["steps"]):
            risk = click_write_risk(step)
            if risk:
                issues.append(f"{sc['code']} 第 {idx + 1} 步 {risk}")
    if issues:
        raise RuntimeError("场景存在只读风险（会被服务端判为 requires_write 或点击不稳定）：\n" + "\n".join(issues))


def validate_scenarios_api(scenarios: list[dict]) -> None:
    for sc in scenarios:
        status, res = req("POST", "/api/e2e/scenarios/validate", {"steps": sc["steps"], "cleanup_steps": []})
        if status >= 300:
            raise RuntimeError(f"场景结构预检失败 {sc['code']}: HTTP {status} {str(res)[:400]}")
        if not res.get("valid") or res.get("requires_write"):
            raise RuntimeError(f"场景预检未通过 {sc['code']}: valid={res.get('valid')} requires_write={res.get('requires_write')} errors={res.get('errors')}")


# ============================================================================
# 5. 项目 / 环境 / 场景 / 套件 写入（幂等）
# ============================================================================
def find_by(items, key, value):
    return next((x for x in items if x.get(key) == value), None)


def ensure_project_env() -> tuple[dict, dict]:
    projects = get_items("/api/projects?size=500")
    project = find_by(projects, "name", PROJECT_NAME)
    if not project:
        status, project = req("POST", "/api/projects", {"name": PROJECT_NAME, "description": PROJECT_DESC, "status": "active"})
        if status >= 300:
            raise RuntimeError(f"创建项目失败: HTTP {status} {project}")
        print(f"[seed] 创建项目 #{project['id']} {PROJECT_NAME}")
    pid = project["id"]
    envs = get_items(f"/api/e2e/environments?project_id={pid}&size=500")
    env = next((e for e in envs if e.get("code") == ENV_CODE and (e.get("base_url") or "").rstrip("/") == BASE), None)
    if env is None:
        port = BASE.rsplit(":", 1)[-1] if ":" in BASE else "80"
        alt_code = ENV_CODE if not any(e.get("code") == ENV_CODE for e in envs) else f"{ENV_CODE}-{port}"
        status, env = req("POST", "/api/e2e/environments", {
            "name": ENV_NAME,
            "code": alt_code,
            "base_url": BASE,
            "project_id": pid,
            "auth_mode": "none",
            "allow_origins": [BASE],
            "isolated": False,
            "enabled": True,
        })
        if status >= 300:
            raise RuntimeError(f"创建环境失败: HTTP {status} {env}")
        print(f"[seed] 创建环境 #{env['id']} {alt_code} base_url={BASE}")
    print(f"[seed] project #{pid}「{project['name']}」 env #{env['id']}「{env['name']}」({env.get('code')}) base={env.get('base_url')}")
    return project, env


def scenario_payload(pid: int, sc: dict) -> dict:
    return {
        "name": sc["name"],
        "code": sc["code"],
        "module": sc["module"],
        "project_id": pid,
        "description": sc["description"],
        "priority": sc["priority"],
        "preconditions": [],
        "steps": sc["steps"],
        "cleanup_steps": [],
        "source": "manual",
        "requires_write": False,
        "enabled": True,
        "schema_version": "1.0",
        "suggested_mode": "smoke",
    }


def upsert_scenarios(pid: int, scenarios: list[dict], existing_by_code: dict, suite: dict | None) -> tuple[list[int], list[str], dict]:
    """写入/更新场景并批量审核。返回 (ids, codes, info)。repair 场景先移出套件再删除重建。"""
    repair_codes = [c for c, ex in existing_by_code.items() if ex.get("requires_write") and c in SCENARIO_CODES]
    if repair_codes and suite:
        repaired_ids = {existing_by_code[c]["id"] for c in repair_codes}
        keep = [r for r in (suite.get("scenario_refs") or []) if r.get("scenario_id") not in repaired_ids]
        status, res = req("PUT", f"/api/e2e/suites/{suite['id']}", {
            "name": suite["name"], "description": suite.get("description", ""), "project_id": pid,
            "scenario_refs": keep, "setup_refs": [], "teardown_refs": [], "config": suite.get("config", {}), "enabled": True,
        })
        if status >= 300:
            raise RuntimeError(f"repair: 更新套件移除待修复场景失败: HTTP {status} {res}")
    for code in repair_codes:
        status, res = req("DELETE", f"/api/e2e/scenarios/{existing_by_code[code]['id']}")
        if status >= 300:
            raise RuntimeError(f"repair: 删除 requires_write=true 场景 {code} 失败: HTTP {status} {res}")
        print(f"[seed] repair: 删除旧写场景 {code} #{existing_by_code[code]['id']}")

    ids: list[int] = []
    code_to_id: dict[str, int] = {}
    for sc in scenarios:
        code = sc["code"]
        ex = existing_by_code.get(code)
        payload = scenario_payload(pid, sc)
        if ex and code not in repair_codes:
            status, created = req("PUT", f"/api/e2e/scenarios/{ex['id']}", payload)
            action = "update"
        else:
            status, created = req("POST", "/api/e2e/scenarios", payload)
            action = "create"
        if status >= 300:
            raise RuntimeError(f"写入场景失败 {code}: HTTP {status} {str(created)[:500]}")
        if created.get("requires_write") is not False:
            raise RuntimeError(f"场景 {code} 被服务端判定 requires_write={created.get('requires_write')}（非只读），拒绝继续；请检查 click 目标文案/定位器")
        print(f"[seed] {action} 场景 {code} #{created['id']} requires_write={created.get('requires_write')} steps={len(sc['steps'])}")
        ids.append(created["id"])
        code_to_id[code] = created["id"]

    # 批量审核通过（无 assert 缺失；只有只读场景 → 应全部 affected）
    status, res = req("POST", "/api/e2e/scenarios/bulk-review", {
        "ids": ids, "action": "approve", "reason": "工作台首页 2.0 冒烟套件（只读）", "reviewer": "ui",
    })
    if status >= 300:
        raise RuntimeError(f"批量审核失败: HTTP {status} {res}")
    skipped = res.get("skipped") or []
    affected = res.get("affected") or []
    if skipped or set(affected) != set(ids):
        raise RuntimeError(f"批量审核未全部通过: affected={affected} skipped={skipped}")
    print(f"[seed] 批量审核通过 {len(affected)}/{len(ids)} 条")
    return ids, [s["code"] for s in scenarios], code_to_id


def upsert_suite(pid: int, ids: list[int], existing_suite: dict | None) -> tuple[dict, bool]:
    refs = [{"scenario_id": sid, "version": 1} for sid in ids]
    payload = {
        "name": SUITE_NAME,
        "description": SUITE_DESC,
        "project_id": pid,
        "scenario_refs": refs,
        "setup_refs": [],
        "teardown_refs": [],
        "config": {},
        "enabled": True,
    }
    created_new = existing_suite is None
    if existing_suite:
        status, suite = req("PUT", f"/api/e2e/suites/{existing_suite['id']}", payload)
        if status >= 300:
            raise RuntimeError(f"更新套件失败: HTTP {status} {suite}")
    else:
        status, suite = req("POST", "/api/e2e/suites", payload)
        if status >= 300:
            raise RuntimeError(f"创建套件失败: HTTP {status} {suite}")
        # 末次写入固定为「编辑」：保证最近处理/最近操作首行/全部记录首行稳定 = 编辑测试套件「冒烟套件」
        status, suite = req("PUT", f"/api/e2e/suites/{suite['id']}", payload)
        if status >= 300:
            raise RuntimeError(f"二次更新套件失败: HTTP {status} {suite}")
    got = get_json(f"/api/e2e/suites/{suite['id']}")
    if len(got.get("scenario_refs") or []) != len(ids):
        raise RuntimeError(f"套件引用数不符: expected={len(ids)} got={len(got.get('scenario_refs') or [])}")
    print(f"[seed] {'create' if created_new else 'update'} 套件 #{suite['id']}「{SUITE_NAME}」refs={len(ids)}")
    return got, created_new


# ============================================================================
# 6. 执行与证据归档
# ============================================================================
TERMINAL_RUN = {"passed", "failed", "error", "cancelled", "interrupted"}


def expected_state_export(ctx: dict) -> dict:
    """把期望快照落盘（便于审计/校准；不含任何密钥）。"""
    return {
        "generated_at": now_iso(),
        "base": BASE,
        "run_id_predicted": ctx["run_id"],
        "project": {"id": ctx["project_id"], "name": ctx["project_name"]},
        "env": {"id": ctx["env_id"]},
        "suite_new": ctx["suite_new"],
        "new_scenarios": sum(1 for p in ctx["scenarios_plan"] if (not p.get("existing_id")) or p.get("repair")),
        "scenarios": [{"code": p["code"], "name": p["name"], "priority": p["priority"], "existing_id": p["existing_id"]} for p in ctx["scenarios_plan"]],
        "anomalies": ctx["anomalies"],
        "derived": {
            "unresolved": [{k: v for k, v in a.items() if k != "detail"} for a in ctx["unresolved"]],
            "latest_failed": ctx["latest_failed"],
            "latest_passed": ctx["latest_passed"],
            "current_web": sorted(ctx["current_web"]),
            "covered_web": sorted(ctx["covered_web"]),
            "signals": ctx["signals"],
            "signal_legend": ctx["signal_legend"],
            "exec_rows": ctx["exec_rows"],
            "exec_pred": {k: v for k, v in ctx["exec_pred"].items() if not k.startswith("_")} | {
                "_running": ctx["exec_pred"]["_running"], "_skipped_items": ctx["exec_pred"]["_skipped_items"],
                "_item_denominator": ctx["exec_pred"]["_item_denominator"],
            },
            "now": {k: v for k, v in ctx["now"].items() if k != "top"},
            "governance": ctx["governance"],
            "work": {"work_total": ctx["work"]["work_total"], "dom_rows": ctx["work"]["dom_rows"],
                     "visible_default": ctx["work"]["visible_default"], "counts": ctx["work"]["counts"],
                     "tabs": ctx["work"]["tabs"], "hidden_text": ctx["work"]["hidden_text"]},
            "assets_view": ctx["assets_view"],
            "projects_view": ctx["projects_view"],
            "jobs_view": {k: v for k, v in ctx["jobs_view"].items() if k not in ("running", "stalled")} | {"running_count": len(ctx["jobs_view"]["running"]), "stalled_count": len(ctx["jobs_view"]["stalled"])},
            "ai_view": ctx["ai_view"],
            "ops_view": ctx["ops_view"],
        },
    }


def copy_failure_artifacts(run_id: int, result: dict, scenarios: list[dict]) -> list[dict]:
    src_root = E2E_RUNS_ROOT / f"run-{run_id}"
    copied = []
    for idx, item in enumerate(result.get("scenarios") or []):
        if str(item.get("status") or "").upper() in ("PASSED", "SKIPPED"):
            continue
        phase = str(item.get("phase") or "main")
        code = scenarios[idx]["code"] if idx < len(scenarios) else f"scenario-{idx + 1}"
        src_dir = src_root / phase / f"scenario-{idx + 1}"
        dst_dir = OUT / "failures" / f"run-{run_id}" / code
        if src_dir.is_dir():
            dst_dir.mkdir(parents=True, exist_ok=True)
            for f in src_dir.iterdir():
                if f.is_file():
                    shutil.copy2(f, dst_dir / f.name)
                    copied.append({"code": code, "file": str((dst_dir / f.name).relative_to(OUT)), "size": f.stat().st_size})
        else:
            copied.append({"code": code, "file": None, "note": f"未找到 {src_dir}"})
    return copied


def run_summary_payload(ctx: dict, scenarios: list[dict], suite: dict, run_id: int, run: dict, result: dict,
                        api_steps: list, predicted_run_id: int) -> dict:
    scenario_results = []
    result_scenarios = result.get("scenarios") or []
    by_index = {idx: item for idx, item in enumerate(result_scenarios)}
    for idx, sc in enumerate(scenarios):
        item = by_index.get(idx)
        entry = {
            "index": idx + 1,
            "code": sc["code"],
            "name": sc["name"],
            "priority": sc["priority"],
            "step_count": len(sc["steps"]),
            "status": (str(item.get("status") or "").upper() if item else "UNKNOWN"),
            "duration_ms": item.get("durationMs") if item else None,
            "error": item.get("error") if item else None,
            "failed_steps": [],
            "events": None,
        }
        if item:
            for step in item.get("steps") or []:
                st = str(step.get("status") or "").upper()
                if st in ("FAILED", "ERROR"):
                    entry["failed_steps"].append({
                        "index": step.get("index"), "action": step.get("action"),
                        "error_code": step.get("errorCode"), "error_message": step.get("errorMessage"),
                    })
            ev = item.get("events") or {}
            console_err = [c for c in (ev.get("console") or []) if c.get("type") == "error"]
            entry["events"] = {
                "console_errors": console_err[:10],
                "page_errors": (ev.get("pageErrors") or [])[:5],
                "network_http_errors": [n for n in (ev.get("network") or []) if n.get("kind") == "http_error"][:10],
                "network_request_failed": [n for n in (ev.get("network") or []) if n.get("kind") == "request_failed"][:10],
                "guard_blocks": (ev.get("guardBlocks") or [])[:10],
            }
        scenario_results.append(entry)
    counts = result.get("counts") or {}
    return {
        "label": RUN_LABEL,
        "generated_at": now_iso(),
        "base": BASE,
        "run_id": run_id,
        "predicted_run_id": predicted_run_id,
        "run_id_matched_prediction": run_id == predicted_run_id,
        "project": {"id": ctx["project_id"], "name": ctx["project_name"]},
        "environment": {"id": ctx["env_id"]},
        "suite": {"id": suite["id"], "name": suite["name"], "scenario_count": len(scenarios)},
        "run": {
            "status": run.get("status"),
            "execution_mode": run.get("execution_mode"),
            "started_at": run.get("started_at"),
            "finished_at": run.get("finished_at"),
            "duration_ms": run.get("duration_ms"),
            "total_count": run.get("total_count"),
            "passed_count": run.get("passed_count"),
            "failed_count": run.get("failed_count"),
            "error_count": run.get("error_count"),
            "skipped_count": run.get("skipped_count"),
            "error_summary": run.get("error_summary"),
        },
        "result_counts": counts,
        "scenarios": scenario_results,
        "evidence": {
            "e2e_runs_root": str(E2E_RUNS_ROOT),
            "run_dir": str(E2E_RUNS_ROOT / f"run-{run_id}"),
            "result_json_source": str(E2E_RUNS_ROOT / f"run-{run_id}" / "result.json"),
            "result_json_copy": None,
            "failure_artifacts": [],
            "expected_state": str(OUT / "expected-state.json"),
            "run_api_steps_count": len(api_steps),
        },
    }


def main() -> int:
    print("=" * 78)
    print(f"工作台首页 2.0 冒烟套件 种子+执行  base={BASE}  out={OUT}  dry_run={DRY_RUN}  skip_run={SKIP_RUN}  label={RUN_LABEL}")
    print("=" * 78)
    project, env = ensure_project_env()
    pid = project["id"]

    snap = fetch_snapshot()
    max_run_id = snap["max_run_id"]
    run_id = int(max_run_id) + 1
    print(f"[seed] 快照：runs_max_id={max_run_id} → 预测本次 run_id={run_id}；runs_feed={len(snap['runs_feed'])}；review_drawer={len(snap['review_drawer'])}；jobs={len(snap['jobs'])}")

    all_scenarios = get_items(f"/api/e2e/scenarios?project_id={pid}&size=500")
    existing_by_code = {s["code"]: s for s in all_scenarios if s.get("code") in SCENARIO_CODES}
    suites = get_items(f"/api/e2e/suites?project_id={pid}&size=500")
    existing_suite = find_by(suites, "name", SUITE_NAME)

    plans = []
    for code, name, priority, desc in SCENARIO_META:
        ex = existing_by_code.get(code)
        plans.append({
            "code": code, "name": name, "priority": priority, "description": desc,
            "existing_id": ex["id"] if ex else None,
            "repair": bool(ex and ex.get("requires_write")),
            "_action": "edit" if ex else "create",
        })

    ctx = build_context(snap, project, env, plans, existing_suite is None, existing_suite, run_id)
    scenarios = build_scenarios(ctx)
    self_check_scenarios(scenarios)
    validate_scenarios_api(scenarios)
    print(f"[seed] 场景生成+预检通过：{len(scenarios)} 条；期望 NOW={ctx['now']['state']}；未解决={len(ctx['unresolved'])}；latest_failed=#{ctx['latest_failed']['id'] if ctx['latest_failed'] else '—'}；latest_passed=#{ctx['latest_passed']['id'] if ctx['latest_passed'] else '—'}；信号={ctx['signal_legend']}")
    print(f"[seed] 待办：{ctx['work']['work_total']} 项 / {ctx['work']['dom_rows']} 行 / 默认可见 {ctx['work']['visible_default']}；治理：{ctx['governance']['total_open']} 条 / 可处理 {ctx['governance']['total_actionable']}；资产待复核 {ctx['assets_view']['review_total']}；项目行 {len(ctx['projects_view']['rows'])} + 隐藏 {ctx['projects_view']['hidden']}；未归属 {ctx['projects_view']['unassigned']}")

    expected = expected_state_export(ctx)
    (OUT / "expected-state.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2), encoding="utf-8")
    preview = {
        "generated_at": now_iso(),
        "base": BASE,
        "note": "场景 draft 预览（未写库）；正式落库见 run 摘要",
        "scenarios": [{"code": s["code"], "name": s["name"], "priority": s["priority"], "steps": s["steps"]} for s in scenarios],
    }
    (OUT / ("dry-run-scenarios.json" if DRY_RUN else "generated-scenarios.json")).write_text(
        json.dumps(preview, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if DRY_RUN:
        print(f"[seed] DRY RUN：未写入任何数据；预览 → {OUT / 'dry-run-scenarios.json'}")
        return 0

    # ---- 写入：场景 → 审核 → 套件（末次 edit） ----
    ids, codes, code_to_id = upsert_scenarios(pid, scenarios, existing_by_code, existing_suite)
    suite, suite_new = upsert_suite(pid, ids, existing_suite)

    # 校验回读：全部 approved + requires_write=false
    fresh = get_items(f"/api/e2e/scenarios?project_id={pid}&size=500")
    fresh_by_id = {s["id"]: s for s in fresh}
    for sid in ids:
        row = fresh_by_id.get(sid) or {}
        if row.get("review_status") != "approved" or row.get("requires_write"):
            raise RuntimeError(f"场景 #{sid} 回读校验失败: review_status={row.get('review_status')} requires_write={row.get('requires_write')}")
    top_records = get_items("/api/review-records?limit=5&lite=1")
    top_brief = [f"{r.get('target_type')}:{r.get('action')}:{r.get('name')}" for r in top_records[:3]]
    print(f"[seed] 写入后最近记录：{top_brief}")
    expected_top = ("e2e_suite", "edit", SUITE_NAME)
    got_top = (top_records[0].get("target_type"), top_records[0].get("action"), top_records[0].get("name")) if top_records else None
    if got_top != expected_top:
        print(f"[seed] WARN: 最近记录首条={got_top}，期望={expected_top}；最近处理/最近操作/全部记录首行期望可能失配，建议重跑种子。")

    if SKIP_RUN:
        print("[seed] ATP_SMOKE_SKIP_RUN=1：不创建 run。")
        return 0

    # ---- 创建 run（若 runs 在种子期间变化则中止，提示重跑幂等） ----
    now_max = (get_items("/api/e2e/runs?page=1&size=1") or [{}])[0].get("id", 0)
    if int(now_max) != int(max_run_id):
        raise RuntimeError(f"runs 在种子期间发生变化（快照 max={max_run_id}，当前 max={now_max}）；为保证期望与 run 对应，请重跑本脚本（幂等）")
    run_cfg = {"headless": True, "continue_on_failure": True, "timeout_ms": 60000, "navigation_timeout_ms": 45000, "overall_timeout_ms": 1200000}
    try:
        run_cfg.update(json.loads(os.environ.get("ATP_SMOKE_RUN_CONFIG", "{}")))
    except Exception:
        pass
    run_payload = {"suite_id": suite["id"], "environment_id": env["id"], "execution_mode": "smoke", "config": run_cfg}
    run = None
    deadline = time.time() + 240
    while True:
        status, body = req("POST", "/api/e2e/runs", run_payload)
        if status < 300:
            run = body
            break
        if status == 429 and time.time() < deadline:
            print(f"[seed] 执行并发闸占用（429），10s 后重试：{str(body)[:160]}")
            time.sleep(10)
            continue
        raise RuntimeError(f"创建 run 失败: HTTP {status} {str(body)[:500]}")
    actual_run_id = int(run.get("run_id") or run.get("id"))
    print(f"[seed] 已创建 run #{actual_run_id}（predicted={run_id}）status={run.get('status')}")
    if actual_run_id != run_id:
        print(f"[seed] WARN: 实际 run_id={actual_run_id} 与预测 {run_id} 不一致，部分期望可能失配；建议重跑种子。")

    # ---- 轮询至终态 ----
    started = time.time()
    last = None
    last_print = 0.0
    while time.time() - started < WAIT_TIMEOUT:
        status, last = req("GET", f"/api/e2e/runs/{actual_run_id}")
        if status >= 300:
            print(f"[seed] 轮询失败 HTTP {status}: {str(last)[:200]}")
        elif last.get("status") in TERMINAL_RUN:
            break
        if time.time() - last_print > 20:
            last_print = time.time()
            p = last.get("completed") if isinstance(last, dict) else None
            print(f"[seed] run #{actual_run_id} 进行中… status={last.get('status') if isinstance(last, dict) else '?'} completed={p}/{last.get('total_count') if isinstance(last, dict) else '?'} elapsed={int(time.time() - started)}s")
        time.sleep(3)
    run_detail = get_json(f"/api/e2e/runs/{actual_run_id}")
    api_status = get_json(f"/api/e2e/runs/{actual_run_id}/status")
    api_steps = (get_json(f"/api/e2e/runs/{actual_run_id}/steps") or {}).get("items") or []
    run_artifacts = (get_json(f"/api/e2e/runs/{actual_run_id}/artifacts") or {}).get("items") or []
    print(f"[seed] run #{actual_run_id} 终态：{run_detail.get('status')} passed={run_detail.get('passed_count')} failed={run_detail.get('failed_count')} error={run_detail.get('error_count')} skipped={run_detail.get('skipped_count')} duration={run_detail.get('duration_ms')}ms")

    # ---- 证据归档 ----
    run_dir = E2E_RUNS_ROOT / f"run-{actual_run_id}"
    result_path = run_dir / "result.json"
    result = {}
    if result_path.is_file():
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[seed] 读取 result.json 失败: {exc}")
    summary_payload = run_summary_payload(ctx, scenarios, suite, actual_run_id, run_detail, result or {}, api_steps, run_id)
    summary_payload["api_status"] = api_status
    summary_payload["run_artifacts"] = run_artifacts
    summary_payload["evidence"]["failure_artifacts"] = copy_failure_artifacts(actual_run_id, result or {}, scenarios)
    if result_path.is_file():
        dst = OUT / f"run-{actual_run_id}-result.json"
        shutil.copy2(result_path, dst)
        summary_payload["evidence"]["result_json_copy"] = str(dst.relative_to(OUT))
    # 写入摘要
    summary_file = OUT / f"{RUN_LABEL}-run-summary.json"
    summary_file.write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "latest-run-summary.json").write_text(json.dumps(summary_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 打印逐场景结果 ----
    print("\n" + "=" * 78)
    print(f"run #{actual_run_id} 逐场景结果（{RUN_LABEL}）：")
    ok = True
    for item in summary_payload["scenarios"]:
        mark = "PASS" if item["status"] == "PASSED" else ("FAIL" if item["status"] in ("FAILED", "ERROR") else item["status"])
        if item["status"] != "PASSED":
            ok = False
        extra = ""
        if item["failed_steps"]:
            fs = item["failed_steps"][0]
            extra = f"  ← step#{fs['index']} {fs['action']} {fs['error_code']}: {str(fs['error_message'])[:180]}"
        elif item["error"]:
            extra = f"  ← {item['error'].get('code')}: {str(item['error'].get('message'))[:180]}"
        print(f"  [{mark:4}] {item['code']} {item['name']} ({item['duration_ms']}ms){extra}")
    print("=" * 78)
    print(f"摘要 → {summary_file}")
    print(f"期望 → {OUT / 'expected-state.json'}")
    if summary_payload["evidence"]["failure_artifacts"]:
        print(f"失败证据 → {OUT / 'failures' / f'run-{actual_run_id}'}")
    return 0 if (run_detail.get("status") == "passed" and ok) else 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"\n[seed] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
