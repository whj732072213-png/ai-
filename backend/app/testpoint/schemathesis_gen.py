import json
import math

import schemathesis as st

from app.core.config import settings
from app.core.settings_store import get_bool_setting, get_int_setting
from app.models import ApiSpec
from app.parsers.openapi import load_spec

NOISE_HEADERS = {
    "user-agent",
    "accept-encoding",
    "accept",
    "connection",
    "x-schemathesis-testcaseid",
    "authorization",
}
FUZZ_ASSERTIONS = [{"type": "status_not_in", "expect": [500, 502, 503, 504], "path": None}]


def _build_schema(spec: dict):
    return st.openapi.from_dict(spec)


def _find_operation(schema, method: str, path: str):
    for result in schema.get_all_operations():
        operation = result.ok()
        if operation.method.lower() == method.lower() and operation.path == path:
            return operation
    return None


def _sanitize(value):
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return value
    if isinstance(value, dict):
        return {_sanitize(str(key)): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, (bytes, bytearray)):
        return _sanitize(bytes(value).decode("utf-8", "replace"))
    return value


def _case_to_request(case, api: ApiSpec) -> dict | None:
    try:
        transport = case.as_transport_kwargs()
    except Exception:
        return None
    headers = {
        _sanitize(str(key)): _sanitize(value)
        for key, value in (transport.get("headers") or {}).items()
        if str(key).lower() not in NOISE_HEADERS
    }
    body = transport.get("json")
    if body is None and "data" in transport:
        body = transport.get("data")
    path_params = {}
    try:
        raw_params = case.path_parameters or {}
    except Exception:
        raw_params = {}
    for name, value in (raw_params or {}).items():
        path_params[str(name)] = {"value": _sanitize(value)}
    return {
        "method": (transport.get("method") or api.method).upper(),
        "path_template": api.path,
        "path_params": path_params,
        "path": api.path,
        "headers": headers,
        "query": _sanitize(transport.get("params") or {}),
        "body": _sanitize(body),
    }


def generate_points(
    api: ApiSpec,
    *,
    spec_dict: dict | None = None,
    max_examples: int | None = None,
    enabled: bool | None = None,
) -> list[dict]:
    if enabled is None:
        enabled = get_bool_setting("schemathesis_enabled", True)
    if not enabled:
        return []

    limit = max_examples if max_examples is not None else get_int_setting(
        "schemathesis_max_examples", settings.schemathesis_max_examples
    )
    if limit <= 0:
        return []

    if spec_dict is None:
        spec_dict = load_spec(api.document.raw)

    try:
        schema = _build_schema(spec_dict)
        operation = _find_operation(schema, api.method, api.path)
    except Exception:
        return []
    if operation is None:
        return []

    try:
        strategy = operation.as_strategy()
    except Exception:
        return []

    p1_quota = max(1, limit // 3)
    points: list[dict] = []
    seen: set[str] = set()
    attempts = 0
    max_attempts = limit * 3

    while len(points) < limit and attempts < max_attempts:
        attempts += 1
        try:
            case = strategy.example()
        except Exception:
            break
        request = _case_to_request(case, api)
        if request is None:
            continue
        signature = json.dumps(request, sort_keys=True, default=str)
        if signature in seen:
            continue
        seen.add(signature)

        priority = "P1" if len(points) < p1_quota else "P3"
        category = "schema" if priority == "P1" else "fuzz"
        label = f"{api.method.upper()} {api.path}"
        points.append(
            {
                "api_spec_id": api.id,
                "title": f"{label} Schemathesis 自动用例 #{len(points) + 1}",
                "description": "Schemathesis 依据 schema 自动生成的用例，期望响应不出现 5xx。",
                "source": "schemathesis",
                "sources": ["schemathesis"],
                "priority": priority,
                "category": category,
                "review_status": "draft",
                "review_reason": None,
                "prompt_version": "",
                "extra": {"request": request, "assertions": [dict(FUZZ_ASSERTIONS[0])]},
            }
        )

    return points
