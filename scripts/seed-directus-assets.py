#!/usr/bin/env python3
"""把「Directus 合同全生命周期」外部验证长链落到平台（生产 8000）作为可见资产。

幂等：按 code 存在则复用（场景/环境/套件），项目按名称复用。
产物：项目「外部验证·Directus 合同链路」+ 环境 + 3 场景（建单位 / 合同全生命周期约 130 步 / 倒序清理）+ 1 套件。
业务用例设计见 docs/test-reports/e2e/20261210-directus-contract/functional-cases.md。
依赖 Directus 运行在 127.0.0.1:8055（.tmp/validation-apps/directus），且已执行 scripts/seed-directus-schema.py。
"""
import json
import sys

import httpx

PLATFORM = "http://127.0.0.1:8000"
DIRECTUS = "http://127.0.0.1:8055"
DIRECTUS_EMAIL = "admin@example.com"
DIRECTUS_PASSWORD = "TestPass@2026"

LOGIN_STEPS = [
    {"action": "navigate", "url": "/admin/login"},
    {"action": "fill", "target": {"type": "css", "name": 'input[type="email"]'}, "value": "${auth_username}", "match": "first"},
    {"action": "fill", "target": {"type": "css", "name": 'input[type="password"]'}, "value": "${auth_password}", "match": "first"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "Sign In"}},
    {"action": "wait_for", "target": {"type": "css", "name": "aside"}},
    {"action": "assert_visible", "target": {"type": "css", "name": "aside"}},
]


def nav(coll: str) -> list:
    return [
        {"action": "navigate", "url": f"/admin/content/{coll}"},
        {"action": "reload"},
        {"action": "click", "target": {"type": "role", "role": "button", "name": "Auto Refresh"}, "match": "first"},
    ]


def fill(label: str, value: str) -> dict:
    return {"action": "fill", "target": {"type": "css", "name": f'.field:has-text("{label}") input'}, "value": value, "match": "first"}


def fill_text(label: str, value: str) -> dict:
    return {"action": "fill", "target": {"type": "css", "name": f'.field:has-text("{label}") textarea'}, "value": value, "match": "first"}


def select_nth(index: int, value: str) -> dict:
    return {"action": "select_option", "target": {"type": "css", "name": ".v-select input"}, "match": "nth", "index": index, "value": value}


def day_pick(field: str, day: str) -> list:
    return [
        {"action": "click", "target": {"type": "css", "name": f'.field:has-text("{field}") input'}},
        {"action": "wait_for", "target": {"type": "css", "name": ".flatpickr-day"}},
        {"action": "click", "target": {"type": "css", "name": f'.flatpickr-day:not(.prevMonthDay):not(.nextMonthDay):text-is("{day}")'}},
        {"action": "click", "target": {"type": "css", "name": f'.field:has-text("{field}") .field-name'}},
    ]


def save() -> dict:
    return {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="check"])'}, "match": "first"}


def assert_text(text: str) -> dict:
    return {"action": "assert_text", "target": {"type": "text", "name": text, "exact": True}, "expected": text}


def assert_value(label: str, expected: str) -> dict:
    """断言输入框/下拉当前值（Directus v-select 的选中值以 input.value 呈现）。"""
    return {
        "action": "assert_value",
        "target": {"type": "css", "name": f'.field:has-text("{label}") .v-select input'},
        "expected": expected,
        "exact": True,
    }


def assert_hidden(text: str) -> dict:
    return {"action": "assert_hidden", "target": {"type": "text", "name": text, "exact": True}}


def open_row(name: str) -> dict:
    return {"action": "click", "target": {"type": "text", "name": name, "exact": True}}


def delete_row() -> list:
    return [
        {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="delete"])'}},
        {"action": "click", "target": {"type": "text", "name": "Delete", "exact": True}},
    ]


CONTRACT_NAME = "合同-${chain_timestamp}"
CONTRACT_CODE = "C-${chain_timestamp}"
CHANGE_NAME = "变更单-${chain_timestamp}"
CHANGE_CODE = "CC-${chain_timestamp}"
SETTLE_NAME = "结算单-${chain_timestamp}"
SETTLE_CODE = "S-${chain_timestamp}"

UNIT_STEPS = LOGIN_STEPS + nav("unit") + [
    {"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}},
    fill("Name", "单位-${chain_timestamp}"),
    fill("Code", "U-${chain_timestamp}"),
    fill("Credit Code", "9111${chain_timestamp}"),
    select_nth(0, "广东省"),
    select_nth(1, "深圳市"),
    select_nth(2, "南山区"),
    select_nth(3, "派遣单位"),
    fill_text("Note", "外部验证自建单位"),
    save(),
    assert_text("单位-${chain_timestamp}"),
]

# 合同全生命周期（约 130 步）：增 → 查 → 改（状态流转）→ 变更单 → 结算单 → 续签 → 终止 → 删 → 反向断言
CONTRACT_STEPS = (
    LOGIN_STEPS
    # TC-02 建合同（多字段：4 下拉 + 双日期弹层 + 长文本）
    + nav("contract")
    + [{"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}}]
    + [fill("Name", CONTRACT_NAME), fill("Code", CONTRACT_CODE), fill("Headcount", "25"), fill("Amount", "120000")]
    + [select_nth(0, "劳务派遣")]
    + day_pick("Start Date", "1")
    + day_pick("End Date", "28")
    + [select_nth(1, "1月"), select_nth(2, "养老保险"), select_nth(3, "草稿")]
    + [fill_text("Note", "外部验证合同")]
    + [save()]
    + [assert_text(CONTRACT_NAME), assert_text(CONTRACT_CODE), assert_text("120000")]
    # TC-03/04 提交审核 → 审核通过（每次保存后抽屉关闭，需重开行）
    + [open_row(CONTRACT_NAME), select_nth(3, "待审核"), save()]
    + [open_row(CONTRACT_NAME), assert_value("Status", "待审核"), select_nth(3, "已生效"), save()]
    + [open_row(CONTRACT_NAME), assert_value("Status", "已生效")]
    + nav("contract")
    + [assert_text(CONTRACT_NAME)]
    # TC-05/06 变更申请（人数 25→30）→ 审批通过
    + nav("contract_change")
    + [{"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}}]
    + [fill("Name", CHANGE_NAME), fill("Code", CHANGE_CODE), fill("Contract Code", CONTRACT_CODE)]
    + [select_nth(0, "人数调整")]
    + day_pick("Change Date", "15")
    + [fill("Old Value", "25"), fill("New Value", "30")]
    + [fill_text("Reason", "人数调整：25→30")]
    + [select_nth(1, "待审批"), save()]
    + [assert_text(CHANGE_NAME), assert_text(CHANGE_CODE)]
    + [open_row(CHANGE_NAME), assert_value("Status", "待审批"), select_nth(1, "已生效"), save()]
    + [open_row(CHANGE_NAME), assert_value("Status", "已生效")]
    + nav("contract_change")
    + [assert_text(CHANGE_NAME)]
    # TC-07/08 结算单（人数 30 / 金额 360000）→ 确认
    + nav("settlement")
    + [{"action": "click", "target": {"type": "text", "name": "Create Item", "exact": True}}]
    + [fill("Name", SETTLE_NAME), fill("Code", SETTLE_CODE), fill("Contract Code", CONTRACT_CODE)]
    + [fill("Headcount", "30"), fill("Amount", "360000")]
    + day_pick("Period Start", "1")
    + day_pick("Period End", "28")
    + [select_nth(0, "待确认"), save()]
    + [assert_text(SETTLE_NAME), assert_text(SETTLE_CODE)]
    + [open_row(SETTLE_NAME), assert_value("Status", "待确认"), select_nth(0, "已确认"), save()]
    + [open_row(SETTLE_NAME), assert_value("Status", "已确认")]
    # TC-09 删除结算单（上一步断言已打开抽屉，直接删除）
    + delete_row()
    + [assert_hidden(SETTLE_NAME)]
    # TC-10 删除变更单
    + nav("contract_change")
    + [open_row(CHANGE_NAME)]
    + delete_row()
    + [assert_hidden(CHANGE_NAME)]
    # TC-11 续签：结束日期延后
    + nav("contract")
    + [open_row(CONTRACT_NAME)]
    + day_pick("End Date", "15")
    + [save()]
    + nav("contract")
    + [assert_text(CONTRACT_NAME)]
    # TC-12 终止 + 删除
    + [open_row(CONTRACT_NAME), select_nth(3, "已终止"), save()]
    + [open_row(CONTRACT_NAME), assert_value("Status", "已终止")]
    + nav("contract")
    + [assert_text(CONTRACT_NAME)]
    + [open_row(CONTRACT_NAME)]
    + delete_row()
    + [assert_hidden(CONTRACT_NAME), assert_hidden(CONTRACT_CODE)]
)

CLEANUP_STEPS = LOGIN_STEPS + nav("unit") + [
    assert_text("单位-${chain_timestamp}"),
    open_row("单位-${chain_timestamp}"),
    {"action": "click", "target": {"type": "css", "name": 'button:has(i[data-icon="delete"])'}},
    {"action": "click", "target": {"type": "text", "name": "Delete", "exact": True}},
    assert_hidden("单位-${chain_timestamp}"),
]


def api(method: str, path: str, **kwargs):
    resp = httpx.request(method, PLATFORM + path, timeout=60, trust_env=False, **kwargs)
    if resp.status_code >= 400:
        raise RuntimeError(f"{method} {path} → {resp.status_code}: {resp.text[:400]}")
    return resp.json()


def main() -> int:
    project_name = "外部验证·Directus 合同链路"
    projects = api("GET", "/api/projects", params={"keyword": "Directus", "size": 50})["items"]
    project = next((p for p in projects if p["name"] == project_name), None)
    if project is None:
        project = api("POST", "/api/projects", json={"name": project_name, "description": "外部开源系统 Directus 的合同全生命周期同构长链（验证引擎通用性）"})
    project_id = project["id"]

    envs = api("GET", "/api/e2e/environments", params={"project_id": project_id, "size": 50})["items"]
    env = next((e for e in envs if e["code"] == "directus-contract"), None)
    if env is None:
        env = api("POST", "/api/e2e/environments", json={
            "name": "Directus 验证环境", "code": "directus-contract", "project_id": project_id,
            "base_url": DIRECTUS, "allow_origins": [DIRECTUS], "isolated": True,
            "auth_mode": "form", "auth_username": DIRECTUS_EMAIL, "auth_password": DIRECTUS_PASSWORD,
            "login_url": "/admin/login", "success_locator": {"type": "text", "name": "Content"},
        })
    env_id = env["id"]

    def scenario(code, name, steps, requires_write=False):
        existing = api("GET", "/api/e2e/scenarios", params={"project_id": project_id, "size": 200})["items"]
        found = next((s for s in existing if s["code"] == code), None)
        cleanup = [{"action": "navigate", "url": "/admin/content/unit"}]
        if found:
            if found["steps"] != steps or found["name"] != name:
                api("PUT", f"/api/e2e/scenarios/{found['id']}", json={"name": name, "code": code, "steps": steps, "cleanup_steps": cleanup})
            return found["id"], found["review_status"]
        item = api("POST", "/api/e2e/scenarios", json={
            "name": name, "code": code, "module": "外部验证-Directus", "project_id": project_id,
            "steps": steps, "cleanup_steps": cleanup,
            "source": "manual", "requires_write": requires_write,
        })
        return item["id"], item["review_status"]

    unit_id, _ = scenario("directus-unit", "外验·建前置单位（级联三下拉）", UNIT_STEPS, requires_write=True)
    contract_id, _ = scenario("directus-contract", "外验·合同全生命周期（130步：增删查改+状态流转+变更+结算）", CONTRACT_STEPS, requires_write=True)
    cleanup_id, _ = scenario("directus-cleanup", "外验·倒序清理单位", CLEANUP_STEPS, requires_write=True)

    # 批量审核
    api("POST", "/api/e2e/scenarios/bulk-review", json={"ids": [unit_id, contract_id, cleanup_id], "action": "approve", "reason": "外部验证长链"})

    suites = api("GET", "/api/e2e/suites", params={"project_id": project_id, "size": 50})["items"]
    suite = next((s for s in suites if s["name"] == "Directus 合同全生命周期"), None)
    if suite is None:
        suite = api("POST", "/api/e2e/suites", json={
            "name": "Directus 合同全生命周期", "project_id": project_id,
            "setup_refs": [],
            "scenario_refs": [{"scenario_id": unit_id}, {"scenario_id": contract_id}],
            "teardown_refs": [{"scenario_id": cleanup_id}],
            "config": {},
        })
    suite_id = suite["id"]

    print(json.dumps({
        "project_id": project_id, "env_id": env_id, "suite_id": suite_id,
        "scenarios": {"unit": unit_id, "contract": contract_id, "cleanup": cleanup_id},
        "steps": {"unit": len(UNIT_STEPS), "contract": len(CONTRACT_STEPS), "cleanup": len(CLEANUP_STEPS)},
        "hint": "到 8000 的「测试场景」页把项目筛选切到「外部验证·Directus 合同链路」即可看到；套件页可见「Directus 合同全生命周期」",
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
