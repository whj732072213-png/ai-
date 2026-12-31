#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方案 72：从零重建平台自测 Web 自动化数据（平台 UI 只读按钮巡检 + 全模块长链）。

用户 2026-12-15 确认：清空生产/沙箱 E2E 模块并重建验收数据。
本脚本只创建/更新「平台自测（工作台 UI 自检）」项目下的 E2E 资产，不触碰其他数据：
  1. 环境「平台自测（<base>）」target=当前平台实例（read-only，非 isolated）；
  2. 4 条平台全模块长链场景（前置 / 主体A 8 页 / 主体B 8 页 / 清理）；
  3. 4 条只读按钮巡检场景（工作台 / 测试设计链 / Web 自动化与配置 / 执行评测与质量）；
  4. 两套套件：平台全模块长链（17 页只读）、平台 UI 只读按钮巡检；
  5. 可选 --run 真实执行（先长链，后按钮巡检；冒烟模式），并输出证据 JSON。

读只读边界：所有 click 目标均不含后端写操作关键词；脚本创建后会回查每个场景的
requires_write，若为 True 直接失败。平台长链只做导航 + 可见断言；按钮巡检仅点开弹层/抽屉
并取消，不保存、不提交、不执行、不上传、不审核、不删除。

用法：
  backend/.venv/bin/python scripts/seed-platform-ui-acceptance.py --create-only
  backend/.venv/bin/python scripts/seed-platform-ui-acceptance.py --run
环境变量：
  ATP_BASE_URL       默认 http://127.0.0.1:8000；沙箱用 http://127.0.0.1:8100
  ATP_ACCEPTANCE_OUT 证据目录（默认本轮证据目录）
  ATP_ACCEPTANCE_RUN_TIMEOUT 等待单次执行终态秒数（默认 900）
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = os.environ.get("ATP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
ROOT = Path(__file__).resolve().parents[1]
OUT = Path(
    os.environ.get(
        "ATP_ACCEPTANCE_OUT",
        str(ROOT / "docs" / "test-reports" / "review" / "20261215-workbench-impact-web-e2e-rebuild" / "web-e2e"),
    )
)
OUT.mkdir(parents=True, exist_ok=True)
PROJECT_NAME = "平台自测（工作台 UI 自检）"
WAIT_TIMEOUT = int(os.environ.get("ATP_ACCEPTANCE_RUN_TIMEOUT", "900"))
TERMINAL = {"passed", "failed", "error", "cancelled", "interrupted"}
PORT = urllib.parse.urlparse(BASE).port or (443 if BASE.startswith("https") else 80)
ENV_NAME = f"平台自测（生产 {PORT}）" if PORT == 8000 else f"平台自测（实例 {PORT}）"
ENV_CODE = "platform-self"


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
            parsed = {"detail": body[:400]}
        return error.code, parsed


def get_json(path: str):
    status, data = req("GET", path)
    if status >= 300:
        raise RuntimeError(f"GET {path} -> {status}: {str(data)[:300]}")
    return data


def items(path: str):
    data = get_json(path)
    return data.get("items", []) if isinstance(data, dict) else data


# ---------------- E2E DSL helpers ----------------
def CSS(name):
    return {"type": "css", "name": name}


def TEXT(name, exact=None):
    target = {"type": "text", "name": name}
    if exact is not None:
        target["exact"] = exact
    return target


def ROLE(name, role="button", exact=True):
    return {"type": "role", "role": role, "name": name, "exact": exact}


def TAB(name):
    return {"type": "role", "role": "tab", "name": name, "exact": True}


def nav(url):
    return {"action": "navigate", "url": url}


def wait(target, state="visible"):
    return {"action": "wait_for", "target": target, "state": state}


def atext(target, expected, exact=True):
    return {"action": "assert_text", "target": target, "expected": expected, "exact": exact}


def avis(target):
    return {"action": "assert_visible", "target": target}


def ahidden(target):
    return {"action": "assert_hidden", "target": target}


def click(target, match=None):
    step = {"action": "click", "target": target}
    if match:
        step["match"] = match
    return step


def page_long_chain_pages():
    return [
        ("/projects", ROLE("新建项目")),
        ("/documents", ROLE("上传文档")),
        ("/requirements", ROLE("刷新")),
        ("/testpoints", ROLE("刷新")),
        ("/testcases", ROLE("刷新")),
        ("/evaluations", TAB("评测记录")),
        ("/e2e/environments", ROLE("新建测试环境")),
        ("/e2e/scenarios", ROLE("新建测试场景")),
        ("/e2e/source", ROLE("刷新候选")),
        ("/e2e/suites", ROLE("新建业务链")),
        ("/e2e/runs", ROLE("执行套件")),
        ("/executions", ROLE("开始执行")),
        ("/reports", ROLE("刷新")),
        ("/quality", ROLE("执行质量检查")),
        ("/environments", ROLE("新建环境")),
        ("/ai-config", ROLE("保存配置")),
    ]


def long_steps(pages):
    steps = []
    for url, marker in pages:
        steps += [nav(url), wait(marker), avis(marker)]
    return steps


def home_steps():
    return [nav("/"), wait(ROLE("查看运行统计口径")), avis(ROLE("查看运行统计口径"))]


PAGES = page_long_chain_pages()
LONG_SETUP = home_steps()
LONG_A = long_steps(PAGES[:8])
LONG_B = long_steps(PAGES[8:])
LONG_TEARDOWN = home_steps()

HOME_BUTTONS = [
    # 统计口径弹层
    nav("/"),
    wait(ROLE("查看运行统计口径")),
    click(ROLE("查看运行统计口径")),
    wait(CSS(".el-popover:visible")),
    avis(CSS(".el-popover:visible")),
    atext(CSS(".el-popover:visible"), "运行级", False),
    # 运行中任务抽屉
    nav("/"),
    wait(ROLE("查看运行中任务详情")),
    click(ROLE("查看运行中任务详情")),
    wait(CSS(".jobs-drawer-body")),
    avis(CSS(".jobs-drawer-body")),
    # 开放质疑点展开
    nav("/"),
    wait(ROLE("展开质疑点明细")),
    click(ROLE("展开质疑点明细")),
    wait(CSS("#gov-detail")),
    avis(CSS("#gov-detail")),
    # 资产全部状态
    nav("/"),
    wait(ROLE("展开全部状态")),
    click(ROLE("展开全部状态")),
    wait(CSS(".asset-matrix")),
    avis(CSS(".asset-matrix")),
    # 最近操作 Tab
    nav("/"),
    wait(TAB("最近操作")),
    click(TAB("最近操作")),
    wait(CSS(".recent-foot")),
    atext(CSS(".recent-foot"), "按时间倒序", False),
    # 快捷入口：AI 评测中心
    nav("/"),
    wait(ROLE("AI 评测中心")),
    click(ROLE("AI 评测中心")),
    wait(TAB("评测记录")),
    avis(TAB("评测记录")),
    # 快捷入口：需求覆盖报告
    nav("/"),
    wait(ROLE("需求覆盖报告")),
    click(ROLE("需求覆盖报告")),
    wait(ROLE("刷新")),
    avis(ROLE("刷新")),
]

DESIGN_BUTTONS = [
    # 新建/编辑项目弹窗：打开 → 取消
    nav("/projects"),
    wait(ROLE("新建项目")),
    click(ROLE("新建项目")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "新建项目"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/projects"),
    wait(ROLE("编辑")),
    click(ROLE("编辑"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "编辑项目"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    # 文档版本抽屉
    nav("/documents?project_id=0"),
    wait(ROLE("更多")),
    click(ROLE("更多"), match="first"),
    wait(ROLE("版本历史", role="menuitem")),
    click(ROLE("版本历史", role="menuitem")),
    wait(CSS(".el-drawer:visible")),
    atext(CSS(".el-drawer:visible"), "版本历史", False),
    # 需求：抽样复核弹窗 + 详情抽屉
    nav("/requirements"),
    wait(ROLE("文档分析与更多筛选")),
    click(ROLE("文档分析与更多筛选")),
    wait(ROLE("抽样复核")),
    click(ROLE("抽样复核")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "抽样复核"),
    click(ROLE("关闭"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/requirements"),
    wait(ROLE("详情")),
    click(ROLE("详情"), match="first"),
    wait(CSS(".el-drawer:visible")),
    {**click(ROLE("更多")), "scope": {"type": "container", "locator": CSS(".el-drawer:visible")}},
    wait(ROLE("AI 评审需求", role="menuitem")),
    avis(ROLE("AI 评审需求", role="menuitem")),
    # 测试点：抽样复核弹窗 + 详情抽屉
    nav("/testpoints"),
    wait(ROLE("更多筛选与抽样")),
    click(ROLE("更多筛选与抽样")),
    wait(ROLE("抽样复核")),
    click(ROLE("抽样复核")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "抽样复核"),
    click(ROLE("关闭"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/testpoints"),
    wait(ROLE("详情")),
    click(ROLE("详情"), match="first"),
    wait(CSS(".el-drawer:visible")),
    avis(ROLE("通过并锁定")),
    # 用例：抽样复核弹窗 + 详情抽屉
    nav("/testcases"),
    wait(ROLE("更多筛选与抽样")),
    click(ROLE("更多筛选与抽样")),
    wait(ROLE("抽样复核")),
    click(ROLE("抽样复核")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "抽样复核"),
    click(ROLE("关闭"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/testcases"),
    wait(ROLE("详情")),
    click(ROLE("详情"), match="first"),
    wait(CSS(".el-drawer:visible")),
    avis(ROLE("回滚")),
]

E2E_BUTTONS = [
    # Web 环境：新建/编辑弹窗
    nav("/e2e/environments?project_id=0"),
    wait(ROLE("新建测试环境")),
    click(ROLE("新建测试环境"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "新建测试环境"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/e2e/environments?project_id=0"),
    wait(ROLE("编辑")),
    click(ROLE("编辑"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "编辑测试环境"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    # 场景：新建抽屉 + 版本历史
    nav("/e2e/scenarios?project_id=0"),
    wait(ROLE("新建测试场景")),
    click(ROLE("新建测试场景")),
    wait(CSS(".el-drawer:visible")),
    avis(ROLE("保存场景")),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-drawer:visible"), "hidden"),
    nav("/e2e/scenarios?project_id=0"),
    wait(ROLE("版本")),
    click(ROLE("版本"), match="first"),
    wait(CSS(".el-drawer:visible")),
    atext(CSS(".el-drawer:visible"), "版本历史", False),
    # 套件：新建/编辑弹窗 + 趋势抽屉
    nav("/e2e/suites?project_id=0"),
    wait(ROLE("新建业务链")),
    click(ROLE("新建业务链"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "新建业务链"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/e2e/suites?project_id=0"),
    wait(ROLE("趋势")),
    click(ROLE("趋势"), match="first"),
    wait(CSS(".el-drawer:visible")),
    atext(CSS(".el-drawer:visible"), "执行趋势", False),
    nav("/e2e/suites?project_id=0"),
    wait(ROLE("编辑")),
    click(ROLE("编辑"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "编辑业务链"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    # 执行记录：定时回归弹窗 + 报告抽屉
    nav("/e2e/runs?project_id=0"),
    wait(ROLE("定时回归")),
    click(ROLE("定时回归")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "定时回归（生成 cron 命令）"),
    click(ROLE("关闭"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/e2e/runs?project_id=0"),
    wait(ROLE("查看报告")),
    click(ROLE("查看报告"), match="first"),
    wait(CSS(".el-drawer:visible")),
    atext(CSS(".el-drawer:visible"), "执行报告", False),
    # 智能发现：配置源码弹窗 + 手工创建跳转
    nav("/e2e/source?project_id={project_id}"),
    wait(ROLE("刷新候选")),
    click(ROLE("配置源码位置"), match="first"),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "配置源码位置（智能发现）"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    nav("/e2e/source?project_id={project_id}"),
    wait(ROLE("手工创建场景")),
    avis(ROLE("手工创建场景")),
    # 接口环境：新建弹窗
    nav("/environments?project_id=0"),
    wait(ROLE("新建环境")),
    click(ROLE("新建环境")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "新建环境"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
    # AI 配置：新建 Prompt 弹窗
    nav("/ai-config"),
    wait(ROLE("新建 Prompt")),
    click(ROLE("新建 Prompt")),
    wait(CSS(".el-dialog:visible")),
    atext(CSS(".el-dialog:visible .el-dialog__title"), "新建 Prompt"),
    click(ROLE("取消"), match="first"),
    wait(CSS(".el-dialog:visible"), "hidden"),
]

EVAL_BUTTONS = [
    # 定位直达问题对应的需求详情，保留回原报告入口。
    nav("/quality"),
    wait(ROLE("定位")),
    click(ROLE("定位"), match="first"),
    wait(CSS(".el-drawer:visible")),
    wait(ROLE("需求证据", role="heading")),
    atext(CSS(".el-drawer:visible"), "需求证据", False),
    avis(ROLE("返回质量报告", role="link", exact=False)),
    # 评测中心：页签切换
    nav("/evaluations"),
    wait(TAB("评测记录")),
    click(TAB("评测记录")),
    wait(ROLE("搜索任务", role="textbox")),
    # 复选框由组件绘制，原生 input 不占可见面积。核对可见标签和启动按钮。
    avis(TEXT("只看待处理", exact=True)),
    avis(ROLE("开始一次评测")),
    nav("/evaluations"),
    wait(TAB("参考基准")),
    click(TAB("参考基准")),
    wait(ROLE("创建金标数据集")),
    avis(ROLE("创建金标数据集")),
    # 需求覆盖报告：页签切换
    nav("/reports"),
    wait(ROLE("刷新")),
    click(ROLE("无用例", role="tab", exact=False)),
    atext(CSS('.status-tabs [aria-selected="true"]'), "无用例", False),
    wait(ROLE("追溯", exact=False)),
    avis(ROLE("追溯", exact=False)),
]

SCENARIOS = [
    {
        "code": "platform-chain-setup",
        "name": "平台长链-前置（进入工作台）",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：只读长链前置，进入工作台并确认首页统计口径入口。",
        "steps": LONG_SETUP,
        "cleanup_steps": [],
    },
    {
        "code": "platform-chain-a",
        "name": "平台长链-主体A（设计链到 Web 自动化）",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：只读导航 8 页（项目/文档/需求/测试点/用例/评测/Web 环境/Web 场景）。",
        "steps": LONG_A,
        "cleanup_steps": [],
    },
    {
        "code": "platform-chain-b",
        "name": "平台长链-主体B（报告、配置与执行）",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：只读导航 8 页（智能发现/套件/执行记录/执行中心/覆盖报告/质量/接口环境/AI 配置）。",
        "steps": LONG_B,
        "cleanup_steps": [],
    },
    {
        "code": "platform-chain-teardown",
        "name": "平台长链-清理（回到工作台）",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：只读长链清理，回到工作台。",
        "steps": LONG_TEARDOWN,
        "cleanup_steps": [],
    },
    {
        "code": "platform-btn-home",
        "name": "按钮巡检-工作台只读入口与弹层",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：统计口径/任务抽屉/质疑点展开/资产矩阵/最近操作/快捷入口，全只读。",
        "steps": HOME_BUTTONS,
        "cleanup_steps": [],
    },
    {
        "code": "platform-btn-design",
        "name": "按钮巡检-测试设计链（弹窗与抽屉）",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：项目新建/编辑、文档版本、需求/测试点/用例详情与抽样复核，打开后取消。",
        "steps": DESIGN_BUTTONS,
        "cleanup_steps": [],
    },
    {
        "code": "platform-btn-e2e",
        "name": "按钮巡检-Web 自动化与配置",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：环境/场景/套件/执行记录/智能发现/接口环境/AI 配置，只打开弹层并取消。",
        "steps": E2E_BUTTONS,
        "cleanup_steps": [],
    },
    {
        "code": "platform-btn-eval",
        "name": "按钮巡检-质量、评测与覆盖报告",
        "module": "平台自测",
        "description": "2026-12-15 方案72 重建：质量检查定位、评测中心页签、需求覆盖报告页签，全只读。",
        "steps": EVAL_BUTTONS,
        "cleanup_steps": [],
    },
]

SUITES = [
    {
        "name": "平台全模块长链（17页只读）",
        "description": "2026-12-15 方案72 重建：前置 + 16 页只读导航 + 清理；全部页面可达、关键入口可见。",
        "setup_codes": ["platform-chain-setup"],
        "main_codes": ["platform-chain-a", "platform-chain-b"],
        "teardown_codes": ["platform-chain-teardown"],
        "mode": "smoke",
    },
    {
        "name": "平台 UI 只读按钮巡检",
        "description": "2026-12-15 方案72 重建：在工作台/设计链/Web 自动化/评测与质量四类页面打开弹层与抽屉并取消；不触发写操作。",
        "setup_codes": [],
        "main_codes": ["platform-btn-home", "platform-btn-design", "platform-btn-e2e", "platform-btn-eval"],
        "teardown_codes": [],
        "mode": "smoke",
    },
]


def find_by_name(rows, name):
    return next((x for x in rows if x.get("name") == name), None)


def ensure_project():
    projects = items("/api/projects?page=1&size=500")
    project = find_by_name(projects, PROJECT_NAME)
    if not project:
        status, project = req(
            "POST",
            "/api/projects",
            {"name": PROJECT_NAME, "description": "平台自测 Web 自动化（只读，可运行）", "status": "active"},
        )
        if status >= 300:
            raise RuntimeError(f"create project failed: {status} {project}")
    return int(project["id"])


def ensure_environment(project_id: int):
    rows = items(f"/api/e2e/environments?project_id={project_id}&page=1&size=500")
    env = next((x for x in rows if x.get("code") == ENV_CODE), None)
    payload = {
        "name": ENV_NAME,
        "code": ENV_CODE,
        "base_url": BASE,
        "project_id": project_id,
        "allow_origins": [BASE],
        "auth_mode": "none",
        "isolated": False,
        "enabled": True,
    }
    if env:
        status, data = req("PUT", f"/api/e2e/environments/{env['id']}", payload)
    else:
        status, data = req("POST", "/api/e2e/environments", payload)
    if status >= 300:
        raise RuntimeError(f"save env failed: {status} {data}")
    return int(data["id"])


def upsert_scenarios(project_id: int):
    rows = items(f"/api/e2e/scenarios?project_id={project_id}&page=1&size=500")
    existing = {x.get("code"): x for x in rows}
    ids = {}
    for spec in SCENARIOS:
        steps = spec["steps"]
        if spec["code"] == "platform-btn-e2e":
            steps = [
                {**step, "target": {**step["target"], "name": step["target"]["name"].replace("{project_id}", str(project_id))}}
                if step.get("target") else step
                for step in steps
            ]
            steps = [
                {**step, "url": step["url"].replace("{project_id}", str(project_id))}
                if step.get("url") else step
                for step in steps
            ]
        payload = {
            "name": spec["name"],
            "code": spec["code"],
            "module": spec["module"],
            "project_id": project_id,
            "description": spec["description"],
            "priority": "P1",
            "preconditions": [],
            "steps": steps,
            "cleanup_steps": spec["cleanup_steps"],
            "source": "manual",
            "requires_write": False,
            "enabled": True,
            "schema_version": "1.0",
            "suggested_mode": "smoke",
        }
        old = existing.get(spec["code"])
        if old:
            status, data = req("PUT", f"/api/e2e/scenarios/{old['id']}", payload)
        else:
            status, data = req("POST", "/api/e2e/scenarios", payload)
        if status >= 300:
            raise RuntimeError(f"save scenario {spec['code']} failed: {status} {data}")
        if data.get("requires_write"):
            raise RuntimeError(f"场景被判定为写操作（拒绝）：{spec['code']} id={data.get('id')}")
        ids[spec["code"]] = int(data["id"])
    return ids


def approve_scenarios(ids):
    status, data = req(
        "POST",
        "/api/e2e/scenarios/bulk-review",
        {"ids": list(ids), "action": "approve", "reason": "2026-12-15 方案72 重建：只读自测", "reviewer": "ui"},
    )
    if status >= 300:
        raise RuntimeError(f"approve failed: {status} {data}")
    return data


def upsert_suites(project_id: int, ids):
    rows = items(f"/api/e2e/suites?project_id={project_id}&page=1&size=500")
    output = {}
    for spec in SUITES:
        old = find_by_name(rows, spec["name"])
        payload = {
            "name": spec["name"],
            "description": spec["description"],
            "project_id": project_id,
            "setup_refs": [{"scenario_id": ids[c]} for c in spec["setup_codes"]],
            "scenario_refs": [{"scenario_id": ids[c]} for c in spec["main_codes"]],
            "teardown_refs": [{"scenario_id": ids[c]} for c in spec["teardown_codes"]],
            "config": {},
            "enabled": True,
        }
        if old:
            status, data = req("PUT", f"/api/e2e/suites/{old['id']}", payload)
        else:
            status, data = req("POST", "/api/e2e/suites", payload)
        if status >= 300:
            raise RuntimeError(f"save suite {spec['name']} failed: {status} {data}")
        output[spec["name"]] = int(data["id"])
    return output


def run_suite(suite_id: int, env_id: int, mode: str):
    status, data = req(
        "POST",
        "/api/e2e/runs",
        {"suite_id": suite_id, "environment_id": env_id, "config": {"headless": True}, "execution_mode": mode},
    )
    if status >= 300:
        raise RuntimeError(f"create run failed: {status} {data}")
    run_id = int(data["run_id"])
    started = time.time()
    while time.time() - started < WAIT_TIMEOUT:
        detail = get_json(f"/api/e2e/runs/{run_id}")
        if detail.get("status") in TERMINAL:
            steps = get_json(f"/api/e2e/runs/{run_id}/steps")
            failed = [
                {
                    "scenario": s.get("scenario_name"),
                    "step": s.get("step_index"),
                    "action": s.get("action"),
                    "code": s.get("error_code"),
                    "message": (s.get("error_message") or "")[:200],
                }
                for s in steps.get("items", [])
                if s.get("status") in ("failed", "error")
            ]
            return {
                "run_id": run_id,
                "status": detail.get("status"),
                "passed": detail.get("passed_count"),
                "failed": detail.get("failed_count"),
                "error": detail.get("error_count"),
                "skipped": detail.get("skipped_count"),
                "duration_ms": detail.get("duration_ms"),
                "failed_steps": failed,
            }
        time.sleep(2)
    raise TimeoutError(f"run #{run_id} 未在 {WAIT_TIMEOUT}s 内终态")


def main(argv):
    run = "--run" in argv
    project_id = ensure_project()
    env_id = ensure_environment(project_id)
    ids = upsert_scenarios(project_id)
    review = approve_scenarios(list(ids.values()))
    suites = upsert_suites(project_id, ids)
    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base": BASE,
        "project_id": project_id,
        "environment_id": env_id,
        "scenario_ids": ids,
        "suite_ids": suites,
        "review": review,
        "runs": {},
    }
    print(json.dumps({k: summary[k] for k in ("base", "project_id", "environment_id")}, ensure_ascii=False))
    print("scenarios:", json.dumps(ids, ensure_ascii=False))
    print("suites:", json.dumps(suites, ensure_ascii=False))
    if run:
        # 先长链（产生执行记录，供后续按钮巡检查看报告），再按钮巡检
        for suite_name in ["平台全模块长链（17页只读）", "平台 UI 只读按钮巡检"]:
            mode = next(s["mode"] for s in SUITES if s["name"] == suite_name)
            result = run_suite(suites[suite_name], env_id, mode)
            summary["runs"][suite_name] = result
            print(suite_name, json.dumps(result, ensure_ascii=False))
    path = OUT / f"platform-ui-{'run' if run else 'assets'}-{datetime.now().strftime('%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("evidence:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
