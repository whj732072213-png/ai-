#!/usr/bin/env python3
"""规划第 3 轮 · 多业务真实长链验证（平台内可自主部分）

用平台自己的 Web E2E 能力在沙箱（8100）+ mock 基准站点（4173）上构造三种不同业务
类型的长链，各跑 冒烟/回归 双模式，验证阶段一引擎的通用性（48 蓝图 §11 阶段一验收
标准：不需要针对单一业务系统增加专用执行逻辑）。

业务 A「员工入职」：表单业务（fill/select_option/click/assert_text + 链变量）
业务 B「员工表格行内操作」：表格业务（check_table_row/hover/click_table_row/assert_count/assert_hidden）
业务 C「条件弹窗」：弹窗业务（assert_visible/when 条件跳过/assert_hidden 反向断言）
"""
import json
import os
import sys
import time

import httpx

# 方案 72：允许指向生产/沙箱（默认保持原沙箱 8100 行为）
BASE = os.environ.get("ATP_PLATFORM_URL", "http://127.0.0.1:8100").rstrip("/")
MOCK = os.environ.get("ATP_MOCK_URL", "http://127.0.0.1:4173").rstrip("/")

SCENARIOS = {
    "A-员工入职表单": {
        "steps": [
            {"action": "navigate", "url": "/form"},
            {"action": "fill", "target": {"type": "label", "name": "员工姓名"}, "value": "${chain_timestamp}"},
            {"action": "select_option", "target": {"type": "label", "name": "部门"}, "value": "研发部"},
            {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
            {"action": "assert_text", "target": {"type": "text", "name": "保存成功"}, "expected": "保存成功"},
        ],
        "cleanup_steps": [
            {"action": "navigate", "url": "/form"},
            {"action": "assert_visible", "target": {"type": "label", "name": "员工姓名"}},
        ],
    },
    "B-员工表格行内操作": {
        "steps": [
            {"action": "navigate", "url": "/table"},
            {"action": "assert_count", "target": {"type": "css", "name": ".row-check"}, "expected": 5},
            {"action": "check_table_row", "row": {"type": "text", "name": "张三"}},
            {"action": "hover", "target": {"type": "css", "name": ".row-del"}, "scope": {"type": "row", "locator": {"type": "text", "name": "张三"}}},
            {"action": "click_table_row", "row": {"type": "text", "name": "张三"}, "target": {"type": "css", "name": ".row-del"}},
            {"action": "assert_count", "target": {"type": "css", "name": ".row-check"}, "expected": 4},
            # exact 精确匹配：操作日志里「删除行 张三」含子串，不能用包含语义的反向断言
            {"action": "assert_hidden", "target": {"type": "text", "name": "张三", "exact": True}},
        ],
        "cleanup_steps": [
            {"action": "navigate", "url": "/table"},
            {"action": "assert_count", "target": {"type": "css", "name": ".row-check"}, "expected": 5},
        ],
    },
    "C-条件弹窗": {
        "steps": [
            {"action": "navigate", "url": "/conditional-dialog?show=1"},
            {"action": "assert_visible", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
            {"action": "click", "target": {"type": "role", "role": "button", "name": "取消"}},
            {"action": "assert_hidden", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
            {"action": "click", "target": {"type": "role", "role": "button", "name": "确认"}, "when": {"condition": "visible"}},
            {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
            {"action": "assert_text", "target": {"type": "text", "name": "已保存"}, "expected": "已保存"},
        ],
        "cleanup_steps": [
            {"action": "navigate", "url": "/conditional-dialog"},
            {"action": "assert_hidden", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
        ],
    },
}


def api(method: str, path: str, **kwargs):
    resp = httpx.request(method, BASE + path, timeout=60, trust_env=False, **kwargs)
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} → {resp.status_code}: {resp.text[:400]}")
    return resp.json()


def main() -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    # 1. 环境（隔离=true：业务 B/C 含写操作）
    env = api("POST", "/api/e2e/environments", json={
        "name": f"mock-多业务-{stamp}", "code": f"mock-multi-{stamp}",
        "base_url": MOCK, "allow_origins": [MOCK], "isolated": True, "auth_mode": "none",
    })
    env_id = env["id"]

    # 2. 三个业务场景
    scenario_ids = []
    for name, spec in SCENARIOS.items():
        code = f"multi-{name[0].lower()}-{stamp[-6:]}"
        scenario = api("POST", "/api/e2e/scenarios", json={
            "name": f"多业务·{name}", "code": code, "module": "多业务验证",
            "steps": spec["steps"], "cleanup_steps": spec["cleanup_steps"], "source": "manual",
        })
        scenario_ids.append(scenario["id"])

    # 3. 用新 T2 批量审核一键通过（dogfood：门禁通过才 affected）
    bulk = api("POST", "/api/e2e/scenarios/bulk-review", json={"ids": scenario_ids, "action": "approve", "reason": "多业务验证", "dry_run": True})
    if bulk["affected"] != scenario_ids:
        raise RuntimeError(f"批量审核预演异常: {json.dumps(bulk, ensure_ascii=False)}")
    bulk = api("POST", "/api/e2e/scenarios/bulk-review", json={"ids": scenario_ids, "action": "approve", "reason": "多业务验证"})
    if bulk["skipped"]:
        raise RuntimeError(f"批量审核存在跳过: {json.dumps(bulk, ensure_ascii=False)}")

    # 4. 套件（三业务链）
    suite = api("POST", "/api/e2e/suites", json={
        "name": f"多业务长链-{stamp}", "scenario_refs": [{"scenario_id": sid} for sid in scenario_ids],
    })
    suite_id = suite["id"]

    # 5. 双模式执行
    results = {}
    for mode in ("smoke", "regression"):
        run = api("POST", "/api/e2e/runs", json={
            "suite_id": suite_id, "environment_id": env_id,
            "config": {"headless": True}, "execution_mode": mode,
        })
        run_id = run["run_id"]
        for _ in range(120):
            status = api("GET", f"/api/e2e/runs/{run_id}/status")
            if status.get("completed") == status.get("total") and status.get("status") in ("passed", "failed", "error", "cancelled"):
                break
            time.sleep(2)
        detail = api("GET", f"/api/e2e/runs/{run_id}")
        trend = api("GET", f"/api/e2e/suites/{suite_id}/trend", params={"limit": 10})
        results[mode] = {
            "run_id": run_id,
            "status": status.get("status"),
            "passed": status.get("passed"),
            "failed": status.get("failed"),
            "error": status.get("error"),
            "skipped": status.get("skipped"),
            "duration_ms": detail.get("duration_ms"),
            "trend": trend,
        }

    print(json.dumps({
        "env_id": env_id,
        "suite_id": suite_id,
        "scenario_ids": scenario_ids,
        "results": results,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
