"""接口用例契约校验（docs/plans/17 阶段二）。

LLM 生成的接口用例可能偏离接口契约（方法/路径幻觉、漏路径参数、漏必填字段、
断言状态码不在文档声明的 responses 中、空断言空壳）。本守卫在用例落库前对
LLM 用例行做契约一致性检查：

1. 请求方法与路径：必须与 ApiSpec 契约一致（路径允许按 path_params 渲染后的具体路径）；
2. 路径参数：契约路径中的 `{占位符}` 必须在 path_params 中给出非空值；
3. 必填请求字段：params_schema 必填的 query/header 参数与 requestBody 必填字段
   必须出现——负向用例（断言 4xx/5xx/status_not_in/业务码）有意省略时不误报；
4. 响应字段：复用 assertion_guard.validate_assertions（C1 白名单）；
5. 断言有效性：无任何断言 → 不可直接执行；status_code 断言的期望码必须在契约
   responses 中声明（Word/自建文档「HTTP 固定 200 + 业务码」约定按 rules 同款豁免）。

处理策略：与 C1 一致——**不静默丢弃**，标记 needs_review + quality_issues，
由人工确认放行（白名单误杀风险由人工兜底，不做硬拒绝）。
"""
from __future__ import annotations

import re

from app.casegen.assertion_guard import business_code_field, normalize_jsonpath

PLACEHOLDER_RE = re.compile(r"\{([^{}]+)\}")
ERROR_STATUS_PREFIXES = ("4", "5")


def path_placeholders(path: str | None) -> list[str]:
    return PLACEHOLDER_RE.findall(path or "")


def _normalized_method(method) -> str:
    return str(method or "").strip().upper()


def _declared_codes(api) -> set[str]:
    return {str(code) for code in (getattr(api, "responses", None) or {}).keys()}


def _has_business_code_convention(api) -> bool:
    security = getattr(api, "security", None) or {}
    return bool(
        security.get("business_error_codes")
        or security.get("common_error_code")
        or security.get("business_code_field")
    )


def _expect_codes(assertion: dict) -> list:
    expect = assertion.get("expect")
    return list(expect) if isinstance(expect, list) else ([expect] if expect is not None else [])


def _documented_business_error_codes(api) -> set[str]:
    """文档声明的业务错误码集合：business_error_codes 列表 + common/auth 公共错误码。"""
    security = getattr(api, "security", None) or {}
    codes: set[str] = set()
    for item in security.get("business_error_codes") or []:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
        else:
            code = str(item or "").strip()
        if code:
            codes.add(code)
    for key in ("common_error_code", "auth_error_code"):
        value = security.get(key)
        if value:
            codes.add(str(value).strip())
    return codes


def _is_negative(api, assertions: list) -> bool:
    """负向用例判定（P1-01 修正）：

    - status_not_in / 4xx/5xx status_code → 负向（有意构造非法请求）；
    - jsonpath 命中业务码字段 → **仅当断言期望值 ∈ 文档声明的业务错误码集合**才算负向；
    - 断言成功业务码（如 ``$.code == "0"``）、未在文档定义的错误码或其他字段 → 一律按正向
      处理，必填字段照常校验（对无法判断的情况保守处理，不默认豁免）。
    """
    code_field = business_code_field(api)
    declared_error_codes = _documented_business_error_codes(api)
    for assertion in assertions or []:
        if not isinstance(assertion, dict):
            continue
        kind = assertion.get("type")
        if kind == "status_not_in":
            return True
        if kind == "status_code":
            if any(str(code).startswith(ERROR_STATUS_PREFIXES) for code in _expect_codes(assertion)):
                return True
        if (
            kind == "jsonpath"
            and code_field
            and declared_error_codes
            and normalize_jsonpath(assertion.get("path")) == code_field
            and any(str(value).strip() in declared_error_codes for value in _expect_codes(assertion))
        ):
            return True
    return False


def _render_path(path: str, path_params: dict) -> str:
    result = path or ""
    for name, meta in (path_params or {}).items():
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            value = ""
        result = result.replace("{" + name + "}", str(value))
    return result


def _path_value(path_params: dict, name: str):
    meta = (path_params or {}).get(name)
    if isinstance(meta, dict):
        return meta.get("value")
    return meta


def _method_path_issues(api, request: dict) -> list[str]:
    issues: list[str] = []
    method = _normalized_method(request.get("method"))
    api_method = _normalized_method(getattr(api, "method", "") or "")
    if not method:
        issues.append("请求缺少 method")
    elif api_method and method != api_method:
        issues.append(f"请求方法 {method} 与接口契约 {api_method} 不一致")

    path = str(request.get("path") or "").strip()
    api_path = str(getattr(api, "path", "") or "")
    if not path:
        issues.append("请求缺少 path")
    elif api_path and path != api_path and path != _render_path(api_path, request.get("path_params") or {}):
        issues.append(f"请求路径 {path} 与接口契约 {api_path} 不一致")

    for name in path_placeholders(api_path):
        value = _path_value(request.get("path_params") or {}, name)
        if value is None or (isinstance(value, str) and not value.strip()):
            issues.append(f"路径参数 {{{name}}} 未提供")
    return issues


def _required_field_issues(api, request: dict, negative: bool) -> list[str]:
    issues: list[str] = []
    if negative:
        return issues
    for key, meta in (getattr(api, "params_schema", None) or {}).items():
        if not isinstance(meta, dict) or not meta.get("required"):
            continue
        location, _, name = key.partition(".")
        if location == "path":
            continue  # 占位符检查已覆盖
        if location == "query" and (request.get("query") or {}).get(name) is None:
            issues.append(f"缺少必填查询参数 {name}")
        elif location == "header" and not (request.get("headers") or {}).get(name):
            issues.append(f"缺少必填请求头 {name}")
    body_schema = (getattr(api, "request_body_schema", None) or {}).get("schema") or {}
    required_body = sorted(set(body_schema.get("required") or []))
    if not required_body:
        return issues
    body = request.get("body")
    if not isinstance(body, dict):
        issues.append("缺少请求体（必填字段：" + "、".join(required_body) + "）")
        return issues
    for name in required_body:
        if body.get(name) is None:
            issues.append(f"缺少必填请求体字段 {name}")
    return issues


def _assertion_contract_issues(api, assertions: list) -> list[str]:
    issues: list[str] = []
    if not assertions:
        return ["用例没有任何断言，不可直接执行"]
    declared = _declared_codes(api)
    for assertion in assertions:
        if not isinstance(assertion, dict) or assertion.get("type") != "status_code":
            continue
        codes = _expect_codes(assertion)
        if not codes:
            issues.append("status_code 断言缺少期望状态码")
            continue
        for code in codes:
            text = str(code)
            if text in declared:
                continue
            # Word/自建文档约定：HTTP 固定 200，业务错误由 $.code 表达（rules 同款约定）
            if text == "200" and _has_business_code_convention(api):
                continue
            issues.append(f"期望状态码 {text} 未在接口契约 responses 中声明")
    return issues


def validate_case(api, request: dict, assertions: list | None) -> list[str]:
    """接口契约校验：返回问题清单（空 = 合规）；不静默丢弃，由调用方标记 needs_review。"""
    request = request or {}
    assertions = list(assertions or [])
    issues: list[str] = []
    issues += _method_path_issues(api, request)
    negative = _is_negative(api, assertions)
    issues += _required_field_issues(api, request, negative)
    issues += _assertion_contract_issues(api, assertions)
    return issues
