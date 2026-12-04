"""接口断言字段白名单（docs/plans/11 方案 C1 · DEF-009 残留）。

LLM 生成的接口用例断言可能指向文档未声明的字段（幻觉，如 totalCount/$.status）。
本守卫在用例落库前校验 jsonpath 断言：字段必须来自文档声明——
① 响应 schema 属性（含嵌套与数组元素）；② 文档声明的业务码字段约定
（`security.business_code_field`，Word 接口文档有错误码表/公共错误码时约定为 `code`）。

处理策略：未声明字段**不静默丢弃**，用例标记 needs_review + quality_issues，
由人工确认（白名单误杀合法字段的风险由人工放行兜底，不做硬拒绝）。
"""
from __future__ import annotations

import re

INDEX_RE = re.compile(r"\[\d+\]|\[\*\]")


def business_code_field(api) -> str | None:
    security = getattr(api, "security", None) or {}
    if security.get("business_code_field"):
        return str(security["business_code_field"]).strip()
    # 文档声明了业务错误码/公共错误码（如 Word 接口文档的 SYS_1001/PAY_xxxx），
    # 说明响应存在业务码字段，平台约定为 code（与 rules._business_assertions 的 $.code 模板一致）
    if security.get("business_error_codes") or security.get("common_error_code") or security.get("error_codes"):
        return "code"
    return None


def _flatten(schema: dict, prefix: str = "") -> set[str]:
    fields: set[str] = set()
    if not isinstance(schema, dict) or not schema:
        return fields
    if schema.get("type") == "array":
        items = schema.get("items")
        if isinstance(items, dict):
            fields |= _flatten(items, prefix)
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop or {}
        full = f"{prefix}{name}"
        fields.add(full)
        if isinstance(prop, dict):
            if prop.get("properties"):
                fields |= _flatten(prop, f"{full}.")
            items = prop.get("items")
            if isinstance(items, dict) and items.get("properties"):
                # 数组元素字段按同前缀展开（rows[0].name → rows.name 口径）
                fields |= _flatten(items, f"{full}.")
    return fields


def declared_fields(api) -> set[str]:
    """文档声明的可断言响应字段集合（响应 schema 全码 + 业务码字段约定）。"""
    fields: set[str] = set()
    responses = getattr(api, "responses", None) or {}
    for payload in responses.values():
        schema = (payload or {}).get("schema") or {}
        fields |= _flatten(schema)
    fields |= _flatten(getattr(api, "response_schema", None) or {})
    code_field = business_code_field(api)
    if code_field:
        fields.add(code_field)
    return fields


def normalize_jsonpath(path: str | None) -> str:
    """$.rows[0].name → rows.name（数组下标/通配符按容器口径折叠）。"""
    if not path:
        return ""
    raw = str(path).strip()
    if raw.startswith("$"):
        raw = raw[1:]
    raw = INDEX_RE.sub("", raw)
    parts = [part.strip() for part in raw.split(".") if part.strip() and part.strip() != "$"]
    return ".".join(parts)


def validate_assertions(api, assertions: list | None) -> list[str]:
    """返回未声明断言字段的提示列表；空列表 = 全部合规。"""
    allowed = declared_fields(api)
    issues: list[str] = []
    for assertion in assertions or []:
        if not isinstance(assertion, dict) or assertion.get("type") != "jsonpath":
            continue
        path = normalize_jsonpath(assertion.get("path"))
        if not path:
            continue
        if path in allowed or any(path.startswith(f"{field}.") for field in allowed):
            continue
        issues.append(f"断言字段「{assertion.get('path')}」未在文档声明（响应 schema/业务码字段）中，需人工确认")
    return issues
