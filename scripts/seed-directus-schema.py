#!/usr/bin/env python3
"""Directus 业务模型扩展（复杂业务验证用，幂等）。

在既有 unit/contract 之上补齐"合同全生命周期"所需模型：
- contract.status（草稿/待审核/已生效/已终止）——合同状态流转
- contract_change（合同变更单）：change_type/change_date/old_value/new_value/reason/status
- settlement（结算单）：period_start/period_end/headcount/amount/status

用法：先启动 Directus（8055）→ ./backend/.venv/bin/python ../scripts/seed-directus-schema.py
"""
import sys

import httpx

BASE = "http://127.0.0.1:8055"
EMAIL, PASSWORD = "admin@example.com", "TestPass@2026"


def authed() -> httpx.Client:
    token = httpx.post(
        BASE + "/auth/login", json={"email": EMAIL, "password": PASSWORD}, timeout=60, trust_env=False
    ).json()["data"]["access_token"]
    return httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {token}"}, timeout=60, trust_env=False)


def ensure_collection(client: httpx.Client, name: str, note: str) -> None:
    existing = {c["collection"] for c in client.get("/collections").json()["data"]}
    if name in existing:
        print(f"集合已存在: {name}")
        return
    resp = client.post("/collections", json={"collection": name, "meta": {"note": note}, "schema": {}})
    resp.raise_for_status()
    print(f"建集合: {name}")


def ensure_field(client: httpx.Client, collection: str, payload: dict) -> None:
    field = payload["field"]
    existing = {f["field"] for f in client.get(f"/fields/{collection}").json()["data"]}
    if field in existing:
        print(f"字段已存在: {collection}.{field}")
        return
    resp = client.post(f"/fields/{collection}", json=payload)
    resp.raise_for_status()
    print(f"建字段: {collection}.{field}")


def string_field(name: str, interface: str = "input", choices=None, required: bool = False) -> dict:
    options = {"choices": choices} if choices else {}
    return {"field": name, "type": "string", "meta": {"interface": interface, "options": options, "required": required}, "schema": {}}


def int_field(name: str) -> dict:
    return {"field": name, "type": "integer", "meta": {"interface": "input"}, "schema": {}}


def money_field(name: str) -> dict:
    return {"field": name, "type": "decimal", "meta": {"interface": "input"}, "schema": {"numeric_precision": 12, "numeric_scale": 2}}


def date_field(name: str) -> dict:
    return {"field": name, "type": "dateTime", "meta": {"interface": "datetime"}, "schema": {}}


def text_field(name: str, interface: str = "textarea") -> dict:
    return {"field": name, "type": "text", "meta": {"interface": interface}, "schema": {}}


def main() -> int:
    client = authed()
    print("login ok")

    # 1) 合同状态（状态流转）
    ensure_field(
        client,
        "contract",
        string_field(
            "status",
            "select-dropdown",
            choices=[{"text": "草稿", "value": "草稿"}, {"text": "待审核", "value": "待审核"},
                     {"text": "已生效", "value": "已生效"}, {"text": "已终止", "value": "已终止"}],
        ),
    )

    # 2) 合同变更单
    ensure_collection(client, "contract_change", "合同变更单（复杂业务验证）")
    change_fields = [
        string_field("name", required=True),
        string_field("code"),
        string_field("contract_code"),
        string_field("change_type", "select-dropdown", choices=[{"text": "人数调整", "value": "人数调整"},
                                                                {"text": "保费调整", "value": "保费调整"},
                                                                {"text": "期限调整", "value": "期限调整"}]),
        date_field("change_date"),
        string_field("old_value"),
        string_field("new_value"),
        text_field("reason"),
        string_field("status", "select-dropdown", choices=[{"text": "待审批", "value": "待审批"},
                                                           {"text": "已生效", "value": "已生效"},
                                                           {"text": "已驳回", "value": "已驳回"}]),
    ]
    for field in change_fields:
        ensure_field(client, "contract_change", field)

    # 3) 结算单
    ensure_collection(client, "settlement", "结算单（复杂业务验证）")
    settlement_fields = [
        string_field("name", required=True),
        string_field("code"),
        string_field("contract_code"),
        date_field("period_start"),
        date_field("period_end"),
        int_field("headcount"),
        money_field("amount"),
        string_field("status", "select-dropdown", choices=[{"text": "待确认", "value": "待确认"},
                                                           {"text": "已确认", "value": "已确认"},
                                                           {"text": "已开票", "value": "已开票"}]),
        text_field("note"),
    ]
    for field in settlement_fields:
        ensure_field(client, "settlement", field)

    print("完成：contract.status + contract_change + settlement")
    return 0


if __name__ == "__main__":
    sys.exit(main())
