import re
from copy import deepcopy

from app.core.fingerprint import rule_key
from app.models import ApiSpec

AUTH_PREFERRED = [401, 403]
NEGATIVE_PREFERRED = [400, 409, 422]
# C1：单接口业务错误码断言点上限（防错误码表过长导致点数爆炸）
MAX_BUSINESS_CODE_POINTS = 10


def _sample(schema: dict):
    schema = schema or {}
    for key in ("example", "default"):
        if key in schema:
            return deepcopy(schema[key])
    enum = schema.get("enum")
    if enum:
        return enum[0]
    fmt = schema.get("format")
    if fmt == "date":
        return "2026-01-15"
    if fmt == "date-time":
        return "2026-01-15 09:00:00"
    if fmt == "year-month":
        return "2026-01"
    schema_type = schema.get("type")
    if schema_type == "integer":
        return schema.get("minimum", 1)
    if schema_type == "number":
        return schema.get("minimum", 1.0)
    if schema_type == "boolean":
        return True
    if schema_type == "array":
        return [_sample(schema.get("items") or {})]
    if schema_type == "object":
        return {name: _sample(prop) for name, prop in (schema.get("properties") or {}).items()
                if name in (schema.get("required") or []) and not prop.get("readOnly")}
    length = schema.get("minLength") or 3
    return "a" * max(int(length), 3)


def _wrong_type_value(schema: dict):
    schema_type = schema.get("type")
    if schema_type in ("integer", "number"):
        return "not_a_number"
    if schema_type == "boolean":
        return "not_a_bool"
    if schema_type == "array":
        return "not_an_array"
    if schema_type == "object":
        return "not_an_object"
    return 123456


def _boundary_values(schema: dict):
    values = []
    schema_type = schema.get("type")
    if schema_type == "string":
        minimum = schema.get("minLength")
        maximum = schema.get("maxLength")
        if isinstance(minimum, int) and minimum > 0:
            values.append((f"长度小于最小值 {minimum}", "a" * (minimum - 1)))
        if isinstance(maximum, int):
            values.append((f"长度超过最大值 {maximum}", "a" * (maximum + 1)))
    elif schema_type in ("integer", "number"):
        if "minimum" in schema:
            values.append((f"小于最小值 {schema['minimum']}", schema["minimum"] - 1))
        if "maximum" in schema:
            values.append((f"大于最大值 {schema['maximum']}", schema["maximum"] + 1))
    return values


def _render_path(template: str | None, path_params: dict) -> str:
    path = template or "/"
    for name, meta in (path_params or {}).items():
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            value = ""
        path = path.replace("{" + name + "}", str(value))
    return re.sub(r"\{[^}]+\}", "", path)


def _declared_codes(api: ApiSpec) -> set[str]:
    return {str(code) for code in (api.responses or {}).keys()}


def _success_codes(api: ApiSpec) -> list[int]:
    return sorted(int(code) for code in _declared_codes(api) if code.isdigit() and code.startswith("2"))


def _error_codes(api: ApiSpec) -> list[int]:
    return sorted(int(code) for code in _declared_codes(api) if code.isdigit() and code.startswith("4"))


def _schema_for(api: ApiSpec, code: int) -> dict:
    return ((api.responses or {}).get(str(code)) or {}).get("schema") or {}


def _success_assertions(api: ApiSpec):
    codes = _success_codes(api)
    if not codes:
        return [], "needs_review", "insufficient_info"
    assertions = [{"type": "status_code", "expect": codes, "path": None}]
    if len(codes) == 1 and codes[0] != 204:
        schema = _schema_for(api, codes[0])
        if schema:
            assertions.append({"type": "json_schema", "expect": schema, "path": None})
    return assertions, "draft", None


def _common_business_code(api: ApiSpec) -> str:
    security = api.security or {}
    return str(security.get("common_error_code") or "").strip()


def _negative_assertions(api: ApiSpec, category: str):
    declared = _error_codes(api)
    if declared:
        preferred = AUTH_PREFERRED if category == "auth" else NEGATIVE_PREFERRED
        expect = sorted(set(preferred) & set(declared)) or declared
        assertions = [{"type": "status_code", "expect": expect, "path": None}]
        if len(expect) == 1:
            schema = _schema_for(api, expect[0])
            if schema:
                assertions.append({"type": "json_schema", "expect": schema, "path": None})
        return assertions, "draft", None
    # 文档约定 HTTP 固定 200、业务错误由 code 表达（常见于 Word/自建 API 文档）：
    # 参数校验类负向用例断言 HTTP 200 + 业务校验码，避免生成空断言。
    common = _common_business_code(api)
    if category != "auth" and common:
        assertions = [
            {"type": "status_code", "expect": [200], "path": None},
            {"type": "jsonpath", "expect": common, "path": "$.code"},
        ]
        return assertions, "draft", None
    return [], "needs_review", "insufficient_info"


def _business_assertions(api: ApiSpec, code: str) -> list[dict]:
    return [
        {"type": "status_code", "expect": [200], "path": None},
        {"type": "jsonpath", "expect": code, "path": "$.code"},
    ]


def _negative_for_field(api: ApiSpec, category: str, field: dict):
    security = api.security or {}
    if (
        field.get("loc") == "header"
        and security.get("mode") == "channel_signature"
        and security.get("auth_error_code")
    ):
        return _business_assertions(api, str(security["auth_error_code"])), "draft", None
    return _negative_assertions(api, category)


def _expected_behavior(assertions: list[dict], fallback: str = "") -> str:
    parts: list[str] = []
    for assertion in assertions or []:
        kind = assertion.get("type")
        expect = assertion.get("expect")
        if kind == "status_code":
            codes = expect if isinstance(expect, list) else [expect]
            parts.append("HTTP " + "/".join(str(code) for code in codes))
        elif kind == "jsonpath":
            parts.append(f"{assertion.get('path') or '响应字段'} = {expect}")
        elif kind == "json_schema":
            parts.append("响应结构符合文档 schema")
    return "；".join(parts) if parts else (fallback or "需补充响应/错误码定义后再执行")


def _collect_body_fields(schema: dict, prefix: str = "", depth: int = 0) -> list[dict]:
    fields: list[dict] = []
    if depth > 3 or not isinstance(schema, dict) or not schema:
        return fields
    required = set(schema.get("required") or [])
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop or {}
        if prop.get("readOnly"):
            continue
        full = f"{prefix}.{name}" if prefix else name
        fields.append({"loc": "body", "name": full, "schema": prop, "required": name in required})
        if prop.get("properties"):
            fields += _collect_body_fields(prop, full, depth + 1)
        items = prop.get("items")
        if isinstance(items, dict) and items.get("properties"):
            fields += _collect_body_fields(items, f"{full}.0", depth + 1)
    return fields


def _collect_fields(api: ApiSpec) -> list[dict]:
    fields: list[dict] = []
    for key, meta in (api.params_schema or {}).items():
        location, _, name = key.partition(".")
        fields.append(
            {
                "loc": location,
                "name": name,
                "schema": meta.get("schema") or {},
                "required": bool(meta.get("required")),
            }
        )
    body_schema = (api.request_body_schema or {}).get("schema") or {}
    fields += _collect_body_fields(body_schema)
    return fields


def build_base_request(api: ApiSpec) -> dict:
    path_template = api.path
    path_params: dict = {}
    query: dict = {}
    headers: dict = {}
    styles = api.param_styles or {}
    for key, meta in (api.params_schema or {}).items():
        location, _, name = key.partition(".")
        value = _sample(meta.get("schema") or {})
        if location == "path":
            path_params[name] = {
                "value": value,
                "schema": meta.get("schema") or {},
                "style": (styles.get(key) or {}).get("style"),
            }
        elif location == "query" and (meta.get("required") or any(
            key in (meta.get("schema") or {}) for key in ("example", "default", "enum", "format")
        )):
            query[name] = value
        elif location == "header" and meta.get("required"):
            headers[name] = str(value)

    body_schema = (api.request_body_schema or {}).get("schema") or {}
    body = None
    if body_schema:
        required = set(body_schema.get("required") or [])
        properties = body_schema.get("properties") or {}
        body = {name: _sample(prop) for name, prop in properties.items() if name in required and not prop.get("readOnly")}
        content_type = (api.request_body_schema or {}).get("content_type") or "application/json"
        headers.setdefault("Content-Type", content_type)

    if api.auth_required:
        headers["Authorization"] = "Bearer {{token}}"

    return {
        "method": api.method.upper(),
        "path_template": path_template,
        "path_params": path_params,
        "path": _render_path(path_template, path_params),
        "headers": headers,
        "query": query,
        "body": body,
    }


def _dig(root, dotted: str):
    current = root
    for part in dotted.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return None
    return current


def _assign(root, dotted: str, value) -> None:
    parts = dotted.split(".")
    current = root
    for part in parts[:-1]:
        if isinstance(current, dict):
            current = current.setdefault(part, {})
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            while len(current) <= index:
                current.append({})
            current = current[index]
        else:
            return
    last = parts[-1]
    if isinstance(current, dict):
        current[last] = value
    elif isinstance(current, list) and last.isdigit():
        index = int(last)
        while len(current) <= index:
            current.append(None)
        current[index] = value


def _delete(root, dotted: str) -> None:
    parts = dotted.split(".")
    current = root
    for part in parts[:-1]:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return
    last = parts[-1]
    if isinstance(current, dict):
        current.pop(last, None)
    elif isinstance(current, list) and last.isdigit() and int(last) < len(current):
        current.pop(int(last))


def _get_field(request: dict, field: dict):
    location, name = field["loc"], field["name"]
    if location == "path":
        meta = (request.get("path_params") or {}).get(name)
        return meta.get("value") if isinstance(meta, dict) else meta
    if location == "query":
        return (request.get("query") or {}).get(name)
    if location == "header":
        return (request.get("headers") or {}).get(name)
    return _dig(request.get("body"), name)


def _set_field(request: dict, field: dict, value) -> None:
    location, name = field["loc"], field["name"]
    if location == "path":
        request.setdefault("path_params", {})[name] = {
            "value": value,
            "schema": field["schema"],
            "style": None,
        }
        request["path"] = _render_path(request.get("path_template"), request["path_params"])
    elif location == "query":
        request.setdefault("query", {})[name] = value
    elif location == "header":
        request.setdefault("headers", {})[name] = str(value)
    elif location == "body":
        if request.get("body") is None:
            request["body"] = {}
        _assign(request["body"], name, value)


def _remove_field(request: dict, field: dict) -> None:
    location, name = field["loc"], field["name"]
    if location == "path":
        (request.get("path_params") or {}).pop(name, None)
        request["path"] = _render_path(request.get("path_template"), request.get("path_params"))
    elif location == "query":
        (request.get("query") or {}).pop(name, None)
    elif location == "header":
        (request.get("headers") or {}).pop(name, None)
    elif location == "body":
        _delete(request.get("body"), name)


def _point(api, title, description, category, request, assertions, fingerprint_value, review_status, review_reason, mutation=None):
    extra = {"request": request, "assertions": assertions}
    if mutation is not None:
        extra["mutation"] = mutation
    return {
        "api_spec_id": api.id,
        "title": title,
        "description": description,
        "source": "rule",
        "sources": ["rule"],
        "priority": "P1",
        "category": category,
        "expected_behavior": _expected_behavior(assertions),
        "review_status": review_status,
        "review_reason": review_reason,
        "prompt_version": "",
        "extra": extra,
        "fingerprint": fingerprint_value,
    }


def generate_points(api: ApiSpec) -> list[dict]:
    points: list[dict] = []
    base = build_base_request(api)
    label = f"{api.method.upper()} {api.path}"
    owner = f"api_spec:{api.id}"

    success_assertions, success_status, success_reason = _success_assertions(api)
    if not _success_codes(api):
        # 没有任何参数/请求体时，生成 2 条固定空模板没有意义；有参数时仍保留原行为（needs_review）。
        has_contract = bool(api.params_schema or ((api.request_body_schema or {}).get("schema") or {}))
        if not has_contract:
            return []
    points.append(
        _point(
            api,
            f"{label} 正向主流程调用",
            "使用合法必填参数调用，期望返回文档声明的 2xx。",
            "positive",
            deepcopy(base),
            success_assertions,
            rule_key(owner=owner, category="positive", field_loc="", field_name="", mutation="none"),
            success_status,
            success_reason,
        )
    )

    security = api.security or {}
    if security.get("mode") == "channel_signature" and security.get("auth_error_code"):
        request = deepcopy(base)
        signature_key = next((key for key in request.get("headers", {}) if "signature" in key.lower()), None)
        if signature_key:
            request["headers"].pop(signature_key, None)
        else:
            request["headers"]["X-Sign"] = ""
        assertions = _business_assertions(api, str(security["auth_error_code"]))
        points.append(
            _point(
                api,
                f"{label} 渠道签名缺失或校验失败",
                "回调缺少签名，期望 HTTP 200 + 业务验签失败码（文档定义）。",
                "auth",
                request,
                assertions,
                rule_key(owner=owner, category="auth", field_loc="header", field_name="signature", mutation="auth"),
                "draft",
                None,
                {"target": "header.signature", "type": "auth_missing", "original": "signature", "mutated": "", "removed": True},
            )
        )

    if api.auth_required and _error_codes(api):
        request = deepcopy(base)
        request["headers"]["Authorization"] = ""
        assertions, status, reason = _negative_assertions(api, "auth")
        points.append(
            _point(
                api,
                f"{label} 鉴权凭证缺失或为空",
                "Authorization 为空，期望文档声明的 401/403。",
                "auth",
                request,
                assertions,
                rule_key(owner=owner, category="auth", field_loc="", field_name="", mutation="auth"),
                status,
                reason,
                {"target": "header.Authorization", "type": "auth_missing", "original": "Bearer {{token}}", "mutated": "", "removed": False},
            )
        )

    for field in _collect_fields(api):
        # 路径参数缺失/类型错误通常由路由层 404 处理，文档未声明 4xx 时不臆造业务码断言
        if field["loc"] == "path" and not _error_codes(api):
            continue
        schema = field["schema"] or {}
        name = f"{field['loc']}.{field['name']}"
        original = _get_field(base, field)

        if field["loc"] == "path":
            if field["required"]:
                request = deepcopy(base)
                _remove_field(request, field)
                assertions, status, reason = _negative_for_field(api, "missing", field)
                points.append(
                    _point(
                        api,
                        f"{label} 缺少路径参数 {name}",
                        "移除路径参数，验证路由行为。",
                        "missing",
                        request,
                        assertions,
                        rule_key(owner=owner, category="missing", field_loc=field["loc"], field_name=field["name"], mutation="missing_path"),
                        status,
                        reason,
                        {"target": name, "type": "missing_path", "original": original, "mutated": None, "removed": True},
                    )
                )
            continue

        if field["required"] and field["loc"] in {"body", "query", "header"}:
            request = deepcopy(base)
            _remove_field(request, field)
            assertions, status, reason = _negative_for_field(api, "missing", field)
            points.append(
                _point(
                    api,
                    f"{label} 缺少必填字段 {name}",
                    "移除必填字段，期望文档声明的 4xx。",
                    "missing",
                    request,
                    assertions,
                    rule_key(owner=owner, category="missing", field_loc=field["loc"], field_name=field["name"], mutation="missing"),
                    status,
                    reason,
                    {"target": name, "type": "missing", "original": original, "mutated": None, "removed": True},
                )
            )

        if field["required"] and schema.get("type"):
            request = deepcopy(base)
            wrong = _wrong_type_value(schema)
            _set_field(request, field, wrong)
            assertions, status, reason = _negative_for_field(api, "type", field)
            points.append(
                _point(
                    api,
                    f"{label} 字段 {name} 类型错误",
                    "传入错误类型，期望文档声明的 4xx。",
                    "type",
                    request,
                    assertions,
                    rule_key(owner=owner, category="type", field_loc=field["loc"], field_name=field["name"], mutation="type"),
                    status,
                    reason,
                    {"target": name, "type": "type", "original": original, "mutated": wrong, "removed": False},
                )
            )

        if schema.get("enum"):
            request = deepcopy(base)
            _set_field(request, field, "__invalid_enum__")
            assertions, status, reason = _negative_for_field(api, "enum", field)
            points.append(
                _point(
                    api,
                    f"{label} 字段 {name} 枚举越界",
                    "传入枚举外的值，期望文档声明的 4xx。",
                    "enum",
                    request,
                    assertions,
                    rule_key(owner=owner, category="enum", field_loc=field["loc"], field_name=field["name"], mutation="enum"),
                    status,
                    reason,
                    {"target": name, "type": "enum", "original": original, "mutated": "__invalid_enum__", "removed": False},
                )
            )

        for desc, value in _boundary_values(schema):
            request = deepcopy(base)
            _set_field(request, field, value)
            assertions, status, reason = _negative_for_field(api, "boundary", field)
            points.append(
                _point(
                    api,
                    f"{label} 字段 {name} {desc}",
                    "边界值校验，期望文档声明的 4xx。",
                    "boundary",
                    request,
                    assertions,
                    rule_key(owner=owner, category="boundary", field_loc=field["loc"], field_name=field["name"], mutation=f"boundary:{desc}"),
                    status,
                    reason,
                    {"target": name, "type": "boundary", "original": original, "mutated": value, "removed": False},
                )
            )

    # C1：文档声明的业务错误码 → 每条一个「HTTP 200 + $.code=业务码」断言点（JSON 承载，无需迁移）
    business_codes = (api.security or {}).get("business_error_codes") or []
    for item in business_codes[:MAX_BUSINESS_CODE_POINTS]:
        code = str(item.get("code") or "").strip() if isinstance(item, dict) else str(item or "").strip()
        if not code:
            continue
        message = item.get("message") or "" if isinstance(item, dict) else ""
        assertions = _business_assertions(api, code)
        points.append(
            _point(
                api,
                f"{label} 业务错误码 {code}",
                f"触发文档声明的业务错误码 {code}"
                f"{'（' + message + '）' if message else ''}并断言业务码一致；触发该码的请求参数组合需在执行前确认。",
                "business_error",
                deepcopy(base),
                assertions,
                rule_key(owner=owner, category="business_error", field_loc="", field_name="", mutation=f"code:{code}"),
                "draft",
                None,
            )
        )

    # Word 接口文档：没有可断言错误码的负向点不落库，避免生成空断言/空壳用例
    if (api.security or {}).get("source") == "docx_interface":
        points = [point for point in points if ((point.get("extra") or {}).get("assertions") or [])]
    return points
