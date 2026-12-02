import re
from copy import deepcopy

from app.core.fingerprint import rule_key
from app.models import ApiSpec

AUTH_PREFERRED = [401, 403]
NEGATIVE_PREFERRED = [400, 409, 422]


def _sample(schema: dict):
    schema = schema or {}
    enum = schema.get("enum")
    if enum:
        return enum[0]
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
        return {name: _sample(prop) for name, prop in (schema.get("properties") or {}).items()}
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


def _negative_assertions(api: ApiSpec, category: str):
    declared = _error_codes(api)
    if not declared:
        return [], "needs_review", "insufficient_info"
    preferred = AUTH_PREFERRED if category == "auth" else NEGATIVE_PREFERRED
    expect = sorted(set(preferred) & set(declared)) or declared
    assertions = [{"type": "status_code", "expect": expect, "path": None}]
    if len(expect) == 1:
        schema = _schema_for(api, expect[0])
        if schema:
            assertions.append({"type": "json_schema", "expect": schema, "path": None})
    return assertions, "draft", None


def _collect_body_fields(schema: dict, prefix: str = "", depth: int = 0) -> list[dict]:
    fields: list[dict] = []
    if depth > 3 or not isinstance(schema, dict) or not schema:
        return fields
    required = set(schema.get("required") or [])
    for name, prop in (schema.get("properties") or {}).items():
        prop = prop or {}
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
        elif location == "query":
            query[name] = value
        elif location == "header":
            headers[name] = str(value)

    body_schema = (api.request_body_schema or {}).get("schema") or {}
    body = None
    if body_schema:
        required = set(body_schema.get("required") or [])
        properties = body_schema.get("properties") or {}
        body = {name: _sample(prop) for name, prop in properties.items() if name in required}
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

    if api.auth_required:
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
        schema = field["schema"] or {}
        name = f"{field['loc']}.{field['name']}"
        original = _get_field(base, field)

        if field["loc"] == "path":
            if field["required"]:
                request = deepcopy(base)
                _remove_field(request, field)
                assertions, status, reason = _negative_assertions(api, "missing")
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
            assertions, status, reason = _negative_assertions(api, "missing")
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
            assertions, status, reason = _negative_assertions(api, "type")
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
            assertions, status, reason = _negative_assertions(api, "enum")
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
            assertions, status, reason = _negative_assertions(api, "boundary")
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

    return points
