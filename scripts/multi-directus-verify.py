#!/usr/bin/env python3
"""规划第 3 轮 · 外部真实业务验证（Directus 合同全生命周期同构长链）

用平台自己的 Web E2E 能力在沙箱（8100）上驱动外部开源系统 Directus（8055）：
- 登录（表单登录 + 会话复用）→ 建前置单位（级联下拉×3+类型+长文本）→ 建合同（多字段+类型/险种/月份
  三下拉+双日期弹层点选）→ 查询删除合同 → 倒序清理单位 → 删除后反向断言。
- 冒烟 / 回归双模式各跑一遍；数据自建自清（时间戳唯一命名），执行后经 Directus API 复核数据闭环。
"""
import json
import os
import sys
import time

import httpx

# 方案 72：允许指向生产/沙箱（默认保持原沙箱 8100 行为）；可把新资产归入指定项目
PLATFORM = os.environ.get("ATP_PLATFORM_URL", "http://127.0.0.1:8100").rstrip("/")
DIRECTUS = os.environ.get("ATP_DIRECTUS_URL", "http://127.0.0.1:8055").rstrip("/")
DIRECTUS_EMAIL = os.environ.get("ATP_DIRECTUS_EMAIL", "admin@example.com")
DIRECTUS_PASSWORD = os.environ.get("ATP_DIRECTUS_PASSWORD", "TestPass@2026")
DIRECTUS_PROJECT_NAME = os.environ.get("ATP_DIRECTUS_PROJECT_NAME", "外部验证·Directus 合同链路")

LOGIN_STEPS = [
    {"action": "navigate", "url": "/admin/login"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": 'input[type="email"]'}, "value": "${auth_username}"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": 'input[type="password"]'}, "value": "${auth_password}"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "Sign In"}},
    {"action": "wait_for", "target": {"type": "css", "name": "aside"}},
    {"action": "assert_visible", "target": {"type": "css", "name": "aside"}},
    {"action": "navigate", "url": "/admin/content"},
    {"action": "reload"},
]

UNIT_STEPS = LOGIN_STEPS + [
    {"action": "navigate", "url": "/admin/content/unit"},
    {"action": "reload"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "Auto Refresh"}, "match": "first"},
    {"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Name") input'}, "value": "单位-${chain_timestamp}"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Code") input'}, "value": "U-${chain_timestamp}"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Credit Code") input'}, "value": "9111${chain_timestamp}"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 0, "value": "广东省"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 1, "value": "深圳市"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 2, "value": "南山区"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 3, "value": "派遣单位"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Note") textarea'}, "value": "外部验证自建单位"},
    {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="check"])'}, "match": "first"},
    {"action": "assert_text", "target": {"type": "text", "name": "单位-${chain_timestamp}", "exact": True}, "expected": "单位-${chain_timestamp}"},
]

CONTRACT_STEPS = LOGIN_STEPS + [
    {"action": "navigate", "url": "/admin/content/contract"},
    {"action": "reload"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "Auto Refresh"}, "match": "first"},
    {"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Name") input'}, "value": "合同-${chain_timestamp}"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Code") input'}, "value": "C-${chain_timestamp}"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Headcount") input'}, "value": "25"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Amount") input'}, "value": "125000.00"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 0, "value": "劳务派遣"},
    {"action": "click", "target": {"type": "css", "name": '.field:has-text("Start Date") input'}},
    {"action": "wait_for", "target": {"type": "css", "name": ".flatpickr-day"}},
    {"action": "click", "target": {"type": "css", "name": '.flatpickr-day:not(.prevMonthDay):not(.nextMonthDay):text-is("1")'}},
    {"action": "click", "target": {"type": "css", "name": '.field:has-text("Start Date") .field-name'}},
    {"action": "click", "target": {"type": "css", "name": '.field:has-text("End Date") input'}},
    {"action": "wait_for", "target": {"type": "css", "name": ".flatpickr-day"}},
    {"action": "click", "target": {"type": "css", "name": '.flatpickr-day:not(.prevMonthDay):not(.nextMonthDay):text-is("28")'}},
    {"action": "click", "target": {"type": "css", "name": '.field:has-text("End Date") .field-name'}},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 1, "value": "1月"},
    {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": 2, "value": "养老保险"},
    {"action": "fill", "match": "first", "target": {"type": "css", "name": '.field:has-text("Note") textarea'}, "value": "外部验证合同"},
    {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="check"])'}, "match": "first"},
    {"action": "assert_text", "target": {"type": "text", "name": "合同-${chain_timestamp}", "exact": True}, "expected": "合同-${chain_timestamp}"},
    {"action": "click", "target": {"type": "text", "name": "合同-${chain_timestamp}", "exact": True}},
    {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="delete"])'}},
    {"action": "click", "target": {"type": "text", "name": "Delete", "exact": True}},
    {"action": "assert_hidden", "target": {"type": "text", "name": "合同-${chain_timestamp}", "exact": True}},
]

UNIT_CLEANUP_STEPS = LOGIN_STEPS + [
    {"action": "navigate", "url": "/admin/content/unit"},
    {"action": "reload"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "Auto Refresh"}, "match": "first"},
    {"action": "assert_text", "target": {"type": "text", "name": "单位-${chain_timestamp}", "exact": True}, "expected": "单位-${chain_timestamp}"},
    {"action": "click", "target": {"type": "text", "name": "单位-${chain_timestamp}", "exact": True}},
    {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="delete"])'}},
    {"action": "click", "target": {"type": "text", "name": "Delete", "exact": True}},
    {"action": "assert_hidden", "target": {"type": "text", "name": "单位-${chain_timestamp}", "exact": True}},
]


def api(method: str, path: str, **kwargs):
    resp = httpx.request(method, PLATFORM + path, timeout=60, trust_env=False, **kwargs)
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} → {resp.status_code}: {resp.text[:400]}")
    return resp.json()


def directus_api(method: str, path: str, token: str, **kwargs):
    resp = httpx.request(method, DIRECTUS + path, headers={"Authorization": f"Bearer {token}"}, timeout=60, trust_env=False, **kwargs)
    if resp.status_code >= 300:
        raise RuntimeError(f"directus {method} {path} → {resp.status_code}: {resp.text[:300]}")
    return resp.json() if resp.content else None


def resolve_project_id() -> int | None:
    """按名称解析归属项目；找不到时保持未归属，行为与历史脚本一致。"""
    explicit = os.environ.get("ATP_DIRECTUS_PROJECT_ID", "").strip()
    if explicit:
        return int(explicit)
    projects = api("GET", "/api/projects", params={"page": 1, "size": 500}).get("items", [])
    for project in projects:
        if project.get("name") == DIRECTUS_PROJECT_NAME:
            return int(project["id"])
    return None


def main() -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    project_id = resolve_project_id()
    print(f"归属项目：{DIRECTUS_PROJECT_NAME} -> {project_id}")

    # 0. 清场（自建自清前置：保证空态 Create Item 链接稳定）
    token = httpx.post(
        DIRECTUS + "/auth/login",
        json={"email": DIRECTUS_EMAIL, "password": DIRECTUS_PASSWORD}, timeout=60, trust_env=False,
    ).json()["data"]["access_token"]
    for coll in ("contract", "unit"):
        items = directus_api("GET", f"/items/{coll}?limit=200", token)["data"]
        for it in items:
            directus_api("DELETE", f"/items/{coll}/{it['id']}", token)
    print("已清场 Directus unit/contract")

    # 1. 环境（表单登录 + 会话复用；isolated=true 写场景沙箱）
    env = api("POST", "/api/e2e/environments", json={
        "name": f"directus-验证-{stamp}", "code": f"directus-{stamp}",
        "base_url": DIRECTUS, "allow_origins": [DIRECTUS], "isolated": True,
        "project_id": project_id,
        "auth_mode": "form", "auth_username": DIRECTUS_EMAIL, "auth_password": DIRECTUS_PASSWORD,
        "login_url": "/admin/login", "success_locator": {"type": "text", "name": "Content"},
    })
    env_id = env["id"]

    # 2. 四个场景
    def create_scenario(name, code, steps, cleanup=None, requires_write=False):
        return api("POST", "/api/e2e/scenarios", json={
            "name": name, "code": code, "module": "外部验证-Directus",
            "project_id": project_id,
            "steps": steps, "cleanup_steps": cleanup or [], "source": "manual",
        })["id"]

    noop_cleanup_unit = [{"action": "navigate", "url": "/admin/content/unit"}]
    noop_cleanup_contract = [{"action": "navigate", "url": "/admin/content/contract"}]
    unit_id = create_scenario(f"建前置单位-{stamp}", f"unit-{stamp}", UNIT_STEPS, cleanup=noop_cleanup_unit, requires_write=True)
    contract_id = create_scenario(f"建合同查删-{stamp}", f"contract-{stamp}", CONTRACT_STEPS, cleanup=noop_cleanup_contract, requires_write=True)
    cleanup_id = create_scenario(f"倒序清理单位-{stamp}", f"cleanup-{stamp}", UNIT_CLEANUP_STEPS, cleanup=noop_cleanup_unit, requires_write=True)

    # 3. 批量审核（T2 dogfood）
    bulk = api("POST", "/api/e2e/scenarios/bulk-review", json={
        "ids": [unit_id, contract_id, cleanup_id], "action": "approve", "reason": "外部验证",
    })
    if bulk["skipped"]:
        raise RuntimeError(f"批量审核有跳过: {json.dumps(bulk, ensure_ascii=False)}")

    # 4. 套件（业务链三阶段 + 会话复用）
    suite = api("POST", "/api/e2e/suites", json={
        "name": f"Directus合同全生命周期-{stamp}",
        "project_id": project_id,
        "setup_refs": [],
        "scenario_refs": [{"scenario_id": unit_id}, {"scenario_id": contract_id}],
        "teardown_refs": [{"scenario_id": cleanup_id}],
        "config": {},
    })
    suite_id = suite["id"]

    # 5. 冒烟 + 回归双模式
    results = {}
    for mode in ("smoke", "regression"):
        run = api("POST", "/api/e2e/runs", json={
            "suite_id": suite_id, "environment_id": env_id,
            "config": {"headless": True}, "execution_mode": mode,
        })
        run_id = run["run_id"]
        for _ in range(240):
            status = api("GET", f"/api/e2e/runs/{run_id}/status")
            if status.get("completed") == status.get("total") and status.get("status") in ("passed", "failed", "error", "cancelled"):
                break
            time.sleep(2)
        steps = api("GET", f"/api/e2e/runs/{run_id}/steps")
        detail = api("GET", f"/api/e2e/runs/{run_id}")
        trend = api("GET", f"/api/e2e/suites/{suite_id}/trend", params={"limit": 10})
        results[mode] = {
            "run_id": run_id, "status": status.get("status"),
            "passed": status.get("passed"), "failed": status.get("failed"),
            "error": status.get("error"), "skipped": status.get("skipped"),
            "duration_ms": detail.get("duration_ms"), "trend": trend,
        }
        # 失败步骤明细（报告用）
        failed_steps = [
            {"scenario": s.get("scenario_name"), "step": s.get("step_index"), "action": s.get("action"),
             "code": s.get("error_code"), "message": (s.get("error_message") or "")[:160]}
            for s in (steps.get("items") or []) if s.get("status") == "failed"
        ]
        results[mode]["failed_steps"] = failed_steps

    # 6. 数据闭环复核（执行后 Directus 应回到空态）
    leftover_contracts = directus_api("GET", "/items/contract?limit=200", token)["data"]
    leftover_units = directus_api("GET", "/items/unit?limit=200", token)["data"]
    results["data_closed_loop"] = {
        "contracts_left": len(leftover_contracts),
        "units_left": len(leftover_units),
    }

    print(json.dumps({"env_id": env_id, "suite_id": suite_id, "results": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
