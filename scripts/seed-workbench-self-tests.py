# -*- coding: utf-8 -*-
"""把「工作台 UI 自测」写成平台自己的 Web UI 自动化场景（落库、可看、可运行）。Signal Desk 精修版断言。

用户要求：全量对工作台做 UI 自动化并留在数据库中，能看见且能运行。
本脚本（幂等）：
  1. 创建项目「平台自测（工作台 UI 自检）」；
  2. 创建环境「平台自测（工作台）」base_url=http://127.0.0.1:8000（非 isolated，只读场景）；
  3. 创建 7 条只读场景（全部由 navigate / wait / assert / 安全 role 点击构成，不触发写判定）；
  4. 批量通过审核，创建套件「工作台 UI 自测套件」；
  5. 跑一遍套件并轮询结果，把摘要写到 docs/test-reports/review/20261215-dashboard-round2/self-test-summary.json。

只读保证：写操作词（上传/执行/审核/通过/恢复…）只出现在 navigate/断言里，不用于 click 定位；
css click 一律避免，全部用 role=button 且名称不含写词；因此所有场景 requires_write=false。
"""
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

# 方案 63：可用环境变量覆盖（便于副本实例校准）；默认生产 8000 / 本轮证据目录
BASE = os.environ.get("ATP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
OUT = Path(
    os.environ.get(
        "ATP_SELF_TEST_OUT",
        str(Path(__file__).resolve().parents[1] / "docs" / "test-reports" / "review" / "20261215-dashboard-signal-desk"),
    )
)
OUT.mkdir(parents=True, exist_ok=True)


def req(method: str, path: str, payload=None, timeout=30):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = resp.read()
            return resp.status, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"detail": body[:400]}
        return error.code, parsed


def get_list(path: str):
    status, data = req("GET", path)
    items = data.get("items", []) if isinstance(data, dict) else []
    return status, items


def find_by(items, key, value):
    return next((x for x in items if x.get(key) == value), None)


# ---------- 步骤构造 ----------
def CSS(name):
    return {"type": "css", "name": name}


def TEXT(name):
    return {"type": "text", "name": name}


def ROLE(name, exact=None):
    target = {"type": "role", "role": "button", "name": name}
    if exact is not None:
        target["exact"] = exact
    return target


def TAB(name):
    return {"type": "role", "role": "tab", "name": name, "exact": True}


def nav(url):
    return {"action": "navigate", "url": url}


def wait(target, state="visible"):
    return {"action": "wait_for", "target": target, "state": state}


def atext(target, expected, exact=True):
    return {"action": "assert_text", "target": target, "expected": expected, "exact": exact}


def acount(target, expected):
    return {"action": "assert_count", "target": target, "expected": expected}


def avis(target):
    return {"action": "assert_visible", "target": target}


def ahidden(target):
    return {"action": "assert_hidden", "target": target}


def aurl(expected):
    return {"action": "assert_url", "expected": expected}


def click(target, match=None, index=None):
    step = {"action": "click", "target": target}
    if match:
        step["match"] = match
    if index is not None:
        step["index"] = index
    return step


def wait_title(page_text):
    return wait(TEXT(page_text))


H1 = CSS("h1.title")

SCENARIOS = [
    {
        "code": "wb-self-01",
        "name": "工作台-首屏结构、NOW 与快捷入口跳转",
        "description": "只读自检（Signal Desk）：淡蓝 NOW、待处理失败、最近 8 次信号条、5 个快捷入口、待处理队列与 5 个分类 Tab；逐个快捷入口跳转并核对目标页标题。",
        "steps": [
            nav("/"), wait(CSS(".focus")),
            wait(CSS(".sig-bar")), wait(CSS(".focus-badge")),
            atext(CSS(".focus"), "NOW · 现在最该处理", False),
            atext(CSS(".focus h2"), "个场景未通过", False),
            atext(CSS(".focus-badge"), "失败待处理", False),
            avis(CSS(".focus-signal")),
            acount(CSS(".sig-bar"), 8),
            acount(CSS(".quick"), 5),
            atext(CSS(".focus-foot"), "快捷启动", False),
            wait(CSS(".q-row")),
            acount(CSS(".qtab"), 5),
            nav("/documents?upload=1"), wait(TEXT("文档名称")), wait(ROLE("上传文档")), atext(H1, "文档中心", True),
            nav("/"), wait(CSS(".focus")),
            click(ROLE("AI 需求分析", exact=True)), wait(TEXT("复核状态")), atext(H1, "AI 需求分析", True),
            nav("/"), wait(CSS(".focus")),
            click(ROLE("Web 自动化", exact=True)), wait(ROLE("新建业务链")), atext(H1, "测试套件", True),
            nav("/"), wait(CSS(".focus")),
            click(ROLE("需求覆盖报告", exact=True)), wait(TEXT("需求总数")), atext(H1, "需求覆盖报告", True),
            nav("/"), wait(CSS(".focus")),
            click(ROLE("AI 评测中心", exact=True)), wait(TEXT("评测概览")), atext(H1, "AI 评测中心", True),
        ],
    },
    {
        "code": "wb-self-02",
        "name": "工作台-资产链路、状态矩阵与跳转",
        "description": "只读自检：五节点独立统计（无流转箭头）、积压高亮与说明、状态 chip 精确筛选、全部状态矩阵展开/收起、节点总量跳转。",
        "steps": [
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            acount(CSS(".station"), 5),
            acount(CSS(".st-icon"), 5),
            atext(CSS(".pipeline-card"), "按资产类型独立统计", False),
            atext(CSS(".pipeline-card"), "需求待复核 112", False),
            atext(CSS(".pipeline-card"), "用例待复核 124", False),
            atext(CSS(".pipeline-card"), "不代表上下游数量相等或一一对应", False),
            click(ROLE("待复核 112", exact=True)), wait(CSS(".el-table__row")), aurl("/requirements?review_status=needs_review&stale=0&project_id=0"),
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            click(ROLE("已失效 28", exact=True)), wait(CSS(".el-table__row")), aurl("/requirements?review_status=all&stale=1&project_id=0"),
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            click(ROLE("待复核 1", exact=True)), wait(CSS(".el-table__row")), aurl("/testpoints?review_status=needs_review&stale=0&project_id=0"),
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            click(ROLE("待复核 124", exact=True)), wait(CSS(".el-table__row")), aurl("/testcases?status=needs_review&stale=0&project_id=0"),
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            click(ROLE("草稿 36", exact=True)), wait(CSS(".el-table__row")), aurl("/testcases?status=draft&stale=0&project_id=0"),
            nav("/"), wait(CSS(".pipeline-card")), wait(CSS(".st-chip")),
            click(ROLE("展开全部状态", exact=True)), wait(CSS(".asset-matrix")),
            acount(CSS(".asset-matrix tbody tr"), 5),
            atext(CSS(".asset-matrix"), "已驳回", False),
            click(ROLE("收起全部状态", exact=True)), ahidden(CSS(".asset-matrix")),
            click(ROLE("需求 3549 条，查看全部需求", exact=True)), wait(CSS(".el-table__row")), aurl("/requirements?review_status=all&project_id=0"),
        ],
    },
    {
        "code": "wb-self-03",
        "name": "工作台-运行脉搏口径与失败定位",
        "description": "只读自检：运行级/项级/分域与排除状态说明；最近失败按最新失败记录显示（已覆盖/当前）与最近成功；口径弹层含 Signal Desk 语义；失败记录直达报告；执行记录页可达。",
        "steps": [
            nav("/"), wait(CSS(".pulse")), wait(CSS(".pstat")), wait(CSS(".focus-signal")),
            acount(CSS(".pstat"), 3),
            avis(CSS(".ring-wrap")),
            atext(CSS(".ring-center"), "运行通过率", False),
            atext(CSS(".pulse"), "项级", False),
            atext(CSS(".pulse"), "Web UI", False),
            atext(CSS(".pulse"), "接口", False),
            atext(CSS(".pulse"), "取消 0、中断 0 计入", False),
            atext(CSS(".pulse"), "最近失败", False),
            avis(CSS(".pulse .rpill.red")),
            atext(CSS(".pulse"), "最近成功", False),
            click(ROLE("查看运行统计口径", exact=True)), wait(CSS(".stat-info")),
            atext(CSS(".stat-info"), "运行级", False),
            atext(CSS(".stat-info"), "项级", False),
            atext(CSS(".stat-info"), "分域", False),
            atext(CSS(".stat-info"), "Signal Desk 语义", False),
            click(ROLE("查看运行统计口径", exact=True)),
            wait(CSS(".stat-info"), state="hidden"),
            ahidden(CSS(".stat-info")),
            click(ROLE("查看待处理失败记录", exact=True)),
            wait(TEXT("执行报告")), wait(CSS(".el-drawer")),
            atext(CSS(".el-drawer"), "执行报告", False),
            atext(CSS(".el-drawer"), "#", False),
            nav("/e2e/runs?project_id=0"), wait(TEXT("套件执行历史")), atext(H1, "执行记录", True),
            nav("/executions?project_id=0"), wait(TEXT("接口（API）自动化")), atext(H1, "执行中心", True),
        ],
    },
    {
        "code": "wb-self-04",
        "name": "工作台-待处理队列、质疑点合并展开与语义",
        "description": "只读自检：待办 12 项（执行失败仅待处理失败 1 项）、开放质疑点 5 类合并一行、展开后三口径（开放质疑点/涉及需求/当前可处理）、可处理入口、全部待办展开/收起、复核跳转。",
        "steps": [
            nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")),
            atext(CSS(".queue .card-title"), "待处理队列", False),
            acount(CSS(".qtab"), 5),
            atext(CSS(".q-row"), "执行失败", False),
            atext(CSS(".q-row"), "待处理", False),
            atext(CSS(".q-row"), "只算待处理失败", False),
            atext(CSS(".governance-row"), "总量 2,938 条（≠ 待办数）", False),
            atext(CSS(".governance-row"), "当前可处理 206", False),
            click(ROLE("展开质疑点明细", exact=True)), wait(CSS(".gov-sub")),
            acount(CSS(".gov-sub"), 5),
            atext(CSS("#gov-detail"), "开放质疑点 227", False),
            atext(CSS("#gov-detail"), "涉及 151 条需求", False),
            atext(CSS("#gov-detail"), "当前可处理 178", False),
            atext(CSS("#gov-detail"), "开放质疑点 2236", False),
            atext(CSS("#gov-detail"), "涉及 1256 条需求", False),
            atext(CSS("#gov-detail"), "当前可处理 22", False),
            atext(CSS("#gov-detail"), "当前可处理 6", False),
            atext(CSS("#gov-detail"), "开放质疑点 = 需求上待澄清问题的条数", False),
            click(ROLE("去处理信息不足 112 条需求", exact=True)), wait(CSS(".el-table__row")),
            aurl("/requirements?review_status=needs_review&stale=0&clarification_kind=general&project_id=0"),
            nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")),
            click(ROLE("展开质疑点明细", exact=True)), wait(CSS(".gov-sub")),
            click(ROLE("去处理不完整质疑点 4 条需求", exact=True)), wait(CSS(".el-table__row")),
            aurl("/requirements?review_status=needs_review&stale=0&clarification_kind=incomplete&project_id=0"),
            nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")),
            click(ROLE("展开质疑点明细", exact=True)), wait(CSS(".gov-sub")),
            click(ROLE("查看不一致质疑点涉及的需求 178 条", exact=True)), wait(CSS(".el-table__row")),
            aurl("/requirements?review_status=all&clarification_kind=inconsistency&project_id=0"),
            nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")),
            click(ROLE("查看全部待办", exact=True)), wait(CSS(".q-row[data-kind='recover']")),
            avis(CSS(".q-row[data-kind='recover']")),
            atext(CSS(".q-foot"), "已显示全部", False),
            click(ROLE("收起其余待办", exact=True)), ahidden(CSS(".q-row[data-kind='recover']")),
            click(ROLE("去复核待复核需求 112 条", exact=True)), wait(CSS(".el-table__row")),
            aurl("/requirements?review_status=needs_review&stale=0&project_id=0"),
            nav("/"), wait(CSS(".queue")), wait(CSS(".q-row")),
            click(ROLE("去复核待复核用例 124 条", exact=True)), wait(CSS(".el-table__row")),
            aurl("/testcases?status=needs_review&stale=0&project_id=0"),
        ],
    },
    {
        "code": "wb-self-05",
        "name": "工作台-最近处理、失败优先与旧失败语义",
        "description": "只读自检：最近处理（真实审核/编辑记录、非浏览历史、继续处理跳转）；最近执行失败优先（待处理失败 #2 置顶、旧失败标后来已通过/后来没通过、排序说明可见）；刷新；最近操作与全部记录抽屉。",
        "steps": [
            nav("/"), wait(CSS(".resume")),
            atext(CSS(".resume"), "最近处理", False),
            atext(CSS(".resume"), "最近审核/编辑记录", False),
            atext(CSS(".resume"), "非浏览历史", False),
            atext(CSS(".resume"), "编辑测试套件「工作台 UI 自测套件」", False),
            click(ROLE("继续最近处理：编辑测试套件「工作台 UI 自测套件」", exact=True)), wait(ROLE("新建业务链")), wait(TEXT("编辑业务链")), atext(H1, "测试套件", True),
            nav("/"), wait(CSS(".recent")),
            atext(CSS(".recent"), "失败优先", False),
            atext(CSS(".recent-foot"), "待处理置顶；其余按时间倒序；旧失败：后来已通过/后来没通过", False),
            wait(CSS(".exec-row")),
            atext(CSS(".exec-row"), "执行失败", False),
            atext(CSS(".exec-row"), "待处理", False),
            atext(CSS(".focus-signal"), "后来已通过", False),
            click(ROLE("刷新最近动态", exact=True)), wait(CSS(".exec-row")),
            click(TAB("最近操作")), wait(CSS(".op-row")),
            atext(CSS(".recent"), "按时间倒序", False),
            atext(CSS(".op-row"), "编辑测试套件", False),
            click(ROLE("打开全部操作记录", exact=True)), wait(CSS(".record-row")), wait(TEXT("操作记录")),
            atext(CSS(".record-drawer"), "按时间倒序", False),
            atext(CSS(".record-drawer"), "操作记录来自", False),
        ],
    },
    {
        "code": "wb-self-06",
        "name": "工作台-项目动态、未归属与全部项目",
        "description": "只读自检：项目动态默认 5 行、另有项目说明、未归属 Web 记录入口、全部项目跳转。",
        "steps": [
            nav("/"), wait(CSS(".projects")),
            wait(CSS(".proj-row")),
            acount(CSS(".proj-row"), 5),
            atext(CSS(".projects"), "项目动态", False),
            atext(CSS(".projects"), "平台自测（工作台 UI 自检）", False),
            atext(CSS(".projects"), "另有 1 个项目未显示", False),
            atext(CSS(".projects"), "未归属项目的 Web 记录", False),
            click(ROLE("查看全部项目", exact=True)), wait(TEXT("新建项目")), atext(H1, "项目管理", True),
            nav("/"), wait(CSS(".projects")),
            click(ROLE("查看未归属记录", exact=True)), wait(TEXT("套件执行历史")), atext(H1, "执行记录", True),
            avis(CSS(".el-table__row")),
        ],
    },
    {
        "code": "wb-self-07",
        "name": "工作台-状态带、运行中任务抽屉与 AI 检测",
        "description": "只读自检：状态带本地服务/AI/延迟/运行中任务/数据更新；运行中任务详情抽屉（空闲态、刷新）；最近执行刷新；AI 真实检测可用。",
        "steps": [
            nav("/"), wait(TEXT("本地服务")), wait(CSS(".chip-ai")),
            avis(CSS(".chip-ai")),
            atext(CSS(".chip-ai"), "AI", False),
            avis(CSS(".chip-latency")),
            atext(CSS(".chip-latency"), "延迟", False),
            atext(CSS(".chip.updated"), "数据更新于", False),
            click(ROLE("查看运行中任务详情", exact=True)), wait(CSS(".jobs-drawer-body")),
            atext(CSS(".jobs-drawer-body"), "当前没有运行中的 AI 任务", False),
            click(ROLE("刷新任务状态", exact=True)), wait(ROLE("刷新任务状态", exact=True)),
            nav("/"), wait(TEXT("本地服务")), wait(CSS(".exec-row")),
            click(ROLE("刷新最近动态", exact=True)), wait(CSS(".exec-row")),
            wait(ROLE("检测 AI 连接", exact=True)),
            click(ROLE("检测 AI 连接", exact=True)), wait(TEXT("检测连接")),
        ],
    },
]

def main():
    status, projects = get_list("/api/projects")
    project = find_by(projects, "name", "平台自测（工作台 UI 自检）")
    if not project:
        status, project = req("POST", "/api/projects", {"name": "平台自测（工作台 UI 自检）", "description": "存放工作台首页 UI 自测场景（只读，可在 Web UI 自动化中运行）", "status": "active"})
        print("create project", status, project)
    project_id = project["id"]
    print("project_id", project_id)

    status, envs = get_list(f"/api/e2e/environments?project_id={project_id}")
    env = find_by(envs, "code", "workbench-self")
    if not env:
        status, env = req(
            "POST",
            "/api/e2e/environments",
            {
                "name": "平台自测（工作台）",
                "code": "workbench-self",
                "base_url": "http://127.0.0.1:8000",
                "project_id": project_id,
                "auth_mode": "none",
                "allow_origins": ["http://127.0.0.1:8000"],
                "isolated": False,
                "enabled": True,
            },
        )
        print("create env", status, env)
    env_id = env["id"]
    print("env_id", env_id)

    status, scenarios = get_list(f"/api/e2e/scenarios?project_id={project_id}&size=500")
    by_code = {x.get("code"): x for x in scenarios}
    ids = []
    for spec in SCENARIOS:
        existing = by_code.get(spec["code"])
        payload = {
            "name": spec["name"],
            "code": spec["code"],
            "module": "工作台",
            "project_id": project_id,
            "description": spec["description"],
            "priority": "P1",
            "preconditions": [],
            "steps": spec["steps"],
            "cleanup_steps": [],
            "source": "manual",
            "requires_write": False,
            "enabled": True,
            "schema_version": "1.0",
            "suggested_mode": "smoke",
        }
        if existing:
            status, created = req("PUT", f"/api/e2e/scenarios/{existing['id']}", payload)
        else:
            status, created = req("POST", "/api/e2e/scenarios", payload)
        if status >= 300:
            print("scenario FAILED", spec["code"], status, created)
            raise SystemExit(1)
        print(("update" if existing else "create") + " scenario", spec["code"], created.get("id"), "requires_write=", created.get("requires_write"))
        ids.append(created["id"])

    # 旧轮次误标 requires_write=True 且已入库的行（写判定只升不降，无法 PUT 降级）→ 重建。
    status, suites = get_list(f"/api/e2e/suites?project_id={project_id}")
    suite = find_by(suites, "name", "工作台 UI 自测套件")
    for idx, sid in enumerate(list(ids)):
        scenario = next((x for x in scenarios if x["id"] == sid), None)
        if scenario and scenario.get("requires_write"):
            print("repair write-flagged scenario", scenario.get("code"), sid)
            if suite:
                keep = [{"scenario_id": x, "version": 1} for x in ids if x != sid]
                req("PUT", f"/api/e2e/suites/{suite['id']}", {
                    "name": suite["name"], "description": suite.get("description", ""),
                    "project_id": project_id, "scenario_refs": keep, "setup_refs": [], "teardown_refs": [], "config": {}, "enabled": True,
                })
            req("DELETE", f"/api/e2e/scenarios/{sid}")
            spec = next(sp for sp in SCENARIOS if sp["code"] == scenario["code"])
            payload = {
                "name": spec["name"], "code": spec["code"], "module": "工作台", "project_id": project_id,
                "description": spec["description"], "priority": "P1", "preconditions": [],
                "steps": spec["steps"], "cleanup_steps": [], "source": "manual",
                "requires_write": False, "enabled": True, "schema_version": "1.0", "suggested_mode": "smoke",
            }
            status, created = req("POST", "/api/e2e/scenarios", payload)
            if status >= 300:
                print("repair create FAILED", spec["code"], status, created)
                raise SystemExit(1)
            print("repair recreate", spec["code"], created["id"], "requires_write=", created.get("requires_write"))
            ids[idx] = created["id"]
            scenarios = get_list(f"/api/e2e/scenarios?project_id={project_id}&size=500")[1]

    status, reviewed = req(
        "POST",
        "/api/e2e/scenarios/bulk-review",
        {"ids": ids, "action": "approve", "reason": "工作台 UI 自测（只读）", "reviewer": "ui"},
    )
    print("bulk review", status, reviewed)
    if reviewed.get("affected"):
        print("approved", reviewed["affected"])

    if suite:
        status, suite = req("PUT", f"/api/e2e/suites/{suite['id']}", {
            "name": suite["name"], "description": suite.get("description", ""),
            "project_id": project_id,
            "scenario_refs": [{"scenario_id": sid, "version": 1} for sid in ids],
            "setup_refs": [], "teardown_refs": [], "config": {}, "enabled": True,
        })
        print("update suite", status, suite)
    else:
        status, suite = req(
            "POST",
            "/api/e2e/suites",
            {
                "name": "工作台 UI 自测套件",
                "description": "工作台首页 Signal Desk 7 条只读自检场景一键执行（NOW/队列/质疑点/资产/执行语义/最近工作/状态带）",
                "project_id": project_id,
                "scenario_refs": [{"scenario_id": sid, "version": 1} for sid in ids],
                "setup_refs": [],
                "teardown_refs": [],
                "config": {},
                "enabled": True,
            },
        )
        print("create suite", status, suite)
    suite_id = suite["id"]
    print("suite_id", suite_id)

    status, run = req(
        "POST",
        "/api/e2e/runs",
        {
            "suite_id": suite_id,
            "environment_id": env_id,
            "execution_mode": "smoke",
            "config": {"timeout_ms": 60000, "navigation_timeout_ms": 45000, "headless": True},
        },
    )
    if status >= 300:
        print("create run FAILED", status, run)
        raise SystemExit(1)
    run_id = run["run_id"]
    print("run_id", run_id)

    terminal = {"passed", "failed", "error", "cancelled", "interrupted"}
    last = None
    for _ in range(300):
        status, last = req("GET", f"/api/e2e/runs/{run_id}")
        if status < 300 and last.get("status") in terminal:
            break
        time.sleep(3)
    print("run final", last.get("status"), "progress", last.get("progress"), "passed/failed/error", last.get("passed_count"), last.get("failed_count"), last.get("error_count"))
    OUT.joinpath("self-test-summary.json").write_text(json.dumps({
        "project_id": project_id,
        "environment_id": env_id,
        "scenario_ids": ids,
        "suite_id": suite_id,
        "run_id": run_id,
        "run": last,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("summary ->", OUT / "self-test-summary.json")


if __name__ == "__main__":
    main()
