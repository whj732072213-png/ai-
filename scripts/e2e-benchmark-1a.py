"""阶段 1a 平台级基准验证（docs/plans/49 T1.0–T1.3 门禁）：

在沙箱实例（8100）上走完整平台链路（API → 校验 → 审核 → Runner 子进程 → 落库），
针对 mock 基准站点验证：表格动作（check_table_row/click_table_row）、
作用域（scope=modal）、动态列表等待（wait_for）与参数化数据（模板）。
安全边界：只写沙箱实例的测试环境/场景/执行记录，不触碰生产 8000。
"""
import json
import sys
import time
from datetime import datetime

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8100"
TERMINAL = {"passed", "failed", "error", "cancelled", "interrupted"}
client = httpx.Client(base_url=BASE, timeout=60.0, trust_env=False)
MOCK_BASE = "http://127.0.0.1:4173"


def api(method, path, **kwargs):
    resp = client.request(method, path, **kwargs)
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {resp.status_code}: {resp.text[:500]}")
    return resp.json()


def ensure_environment():
    items = api("GET", "/api/e2e/environments", params={"page": 1, "size": 100})["items"]
    for item in items:
        if item["code"] == "mock-bench":
            return item["id"]
    env = api(
        "POST",
        "/api/e2e/environments",
        json={
            "name": "mock 基准站点（49 号 1a 验收）",
            "code": "mock-bench",
            "base_url": MOCK_BASE,
            "allow_origins": [MOCK_BASE],
            "isolated": True,  # 表格动作为写操作 → 必须隔离沙箱环境
        },
    )
    return env["id"]


def create_and_approve(payload):
    scenario = api("POST", "/api/e2e/scenarios", json=payload)
    api("POST", f"/api/e2e/scenarios/{scenario['id']}/approve", json={"reason": "1a 基准验证"})
    return scenario["id"]


def run_scenario(scenario_id, environment_id, execution_mode="smoke"):
    run = api(
        "POST",
        "/api/e2e/runs",
        json={
            "scenario_ids": [scenario_id],
            "environment_id": environment_id,
            "config": {"headless": True},
            "execution_mode": execution_mode,
        },
    )
    run_id = run["run_id"]
    for _ in range(60):
        detail = api("GET", f"/api/e2e/runs/{run_id}")
        if detail["status"] in TERMINAL:
            steps = api("GET", f"/api/e2e/runs/{run_id}/steps")
            return detail, steps["items"]
        time.sleep(2)
    raise RuntimeError(f"run #{run_id} 超时未收敛")


def main():
    environment_id = ensure_environment()
    # 每次运行用时间戳后缀的 code，避免沙箱历史数据造成唯一标识冲突
    suffix = datetime.now().strftime("%m%d%H%M%S")

    scenarios = [
        (
            "表格动作（check_table_row/click_table_row）",
            {
                "name": "基准-表格勾选与行内删除",
                "code": f"bench-table-{suffix}",
                "steps": [
                    {"action": "navigate", "url": "/table"},
                    {"action": "check_table_row", "row": {"type": "text", "name": "张三"}},
                    {"action": "assert_text", "target": {"type": "css", "name": "#checked-info"}, "expected": "已勾选：张三"},
                    {
                        "action": "click_table_row",
                        "target": {"type": "role", "role": "button", "name": "删除"},
                        "row": {"type": "text", "name": "李四"},
                    },
                    {"action": "assert_text", "target": {"type": "text", "name": "删除行 李四"}, "expected": "删除行 李四"},
                ],
                "cleanup_steps": [{"action": "click", "target": {"type": "role", "role": "checkbox", "name": "全选"}}],
            },
        ),
        (
            "双弹窗作用域（scope=modal × select_modal_row）",
            {
                "name": "基准-双弹窗选行确认",
                "code": f"bench-dialogs-{suffix}",
                "steps": [
                    {"action": "navigate", "url": "/dialogs"},
                    {"action": "click", "target": {"type": "role", "role": "button", "name": "选择政策包"}},
                    {"action": "select_modal_row", "target": {"type": "text", "name": "政策包 B"}, "modal": {"type": "text", "name": "选择政策包"}},
                    {"action": "assert_text", "target": {"type": "text", "name": "已选择 政策包 B"}, "expected": "已选择 政策包 B"},
                    {
                        "action": "click",
                        "target": {"type": "role", "role": "button", "name": "确认"},
                        "scope": {"type": "modal", "locator": {"type": "text", "name": "选择政策包"}},
                    },
                    {
                        "action": "click",
                        "target": {"type": "role", "role": "button", "name": "确认"},
                        "scope": {"type": "modal", "locator": {"type": "text", "name": "确认信息"}},
                    },
                    {"action": "assert_text", "target": {"type": "text", "name": "流程完成"}, "expected": "流程完成"},
                ],
                "cleanup_steps": [{"action": "click", "target": {"type": "role", "role": "button", "name": "关闭弹窗"}}],
            },
        ),
        (
            "动态列表等待 + 参数化模板（wait_for/${uuid}/${date:today}）",
            {
                "name": "基准-动态列表与模板",
                "code": f"bench-dynamic-{suffix}",
                "steps": [
                    {"action": "navigate", "url": "/dynamic-list"},
                    # 动态列表 600ms 后才渲染：显式等待列表项出现（异步数据加载的确定性等待）
                    {"action": "wait_for", "target": {"type": "css", "name": "#items li"}, "state": "visible"},
                    {"action": "assert_count", "target": {"type": "css", "name": "#items li"}, "expected": 3},
                    {"action": "navigate", "url": "/form"},
                    {
                        "action": "fill",
                        "target": {"type": "label", "name": "员工姓名"},
                        "value": "模板_${uuid}_${date:today}",
                    },
                    {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
                    {"action": "navigate", "url": "/list"},
                    {
                        "action": "assert_text",
                        "target": {"type": "text", "name": "模板_${uuid}_${date:today}"},
                        "expected": "模板_${uuid}_${date:today}",
                    },
                ],
                # 同值模板闭环清理：删除刚创建的员工行（click_table_row + row 标志同 ${uuid} 表达式）
                "cleanup_steps": [
                    {
                        "action": "click_table_row",
                        "target": {"type": "role", "role": "button", "name": "删除"},
                        "row": {"type": "text", "name": "模板_${uuid}_${date:today}"},
                    }
                ],
            },
        ),
        (
            "1b 条件执行（when visible：弹窗出现才确认，未出现 skipped）",
            {
                "name": "基准-条件弹窗",
                "code": f"bench-when-{suffix}",
                "steps": [
                    {"action": "navigate", "url": "/conditional-dialog"},
                    {
                        "action": "click",
                        "target": {"type": "role", "role": "button", "name": "确认"},
                        "when": {"condition": "visible", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
                    },
                    {"action": "assert_visible", "target": {"type": "role", "role": "button", "name": "保存"}},
                    {"action": "navigate", "url": "/conditional-dialog?show=1"},
                    {
                        "action": "click",
                        "target": {"type": "role", "role": "button", "name": "确认"},
                        "when": {"condition": "visible", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
                    },
                    {"action": "assert_text", "target": {"type": "text", "name": "可选弹窗已确认"}, "expected": "可选弹窗已确认"},
                ],
                "cleanup_steps": [{"action": "click", "target": {"type": "role", "role": "button", "name": "关闭弹窗"}}],
            },
        ),
        (
            "1b 固定次数循环（regression 模式 repeat × 幂等操作，round 落库）",
            {
                "name": "基准-循环幂等操作",
                "code": f"bench-repeat-{suffix}",
                "steps": [
                    {"action": "navigate", "url": "/conditional-dialog"},
                    {
                        "action": "repeat",
                        "times": 3,
                        "steps": [
                            {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
                        ],
                    },
                    {"action": "assert_text", "target": {"type": "text", "name": "已保存"}, "expected": "已保存"},
                ],
                "cleanup_steps": [{"action": "navigate", "url": "/conditional-dialog"}],
                "suggested_mode": "regression",
            },
        ),
    ]

    summary = []
    for name, payload in scenarios:
        scenario_id = create_and_approve(payload)
        # 0035：资产建议模式仅作预填，执行模式是 Run 级事实
        mode = payload.get("suggested_mode") or "smoke"
        detail, steps = run_scenario(scenario_id, environment_id, execution_mode=mode)
        # 1b 循环轮次落库验证：repeat 场景应包含 round≥1 的子步骤行与轮摘要行
        round_rows = [s for s in steps if s.get("round", 0) >= 1]
        round_summary = [s for s in steps if s.get("action") in ("repeat", "repeat:round")]
        summary.append((name, detail["status"], detail.get("error_summary", "")))
        print(
            f"[{detail['status'].upper()}] {name}（scenario #{scenario_id}，mode={mode}"
            f"，round 行 {len(round_rows)}，循环摘要行 {len(round_summary)}）{detail.get('error_summary') or ''}"
        )

    failed = [item for item in summary if item[1] != "passed"]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = f"docs/test-reports/e2e/49-1a-benchmark-{stamp}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "failed": len(failed)}, f, ensure_ascii=False, indent=2)
    print(f"报告：{out}")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
