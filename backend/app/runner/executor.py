import re
import time
from urllib.parse import quote, urlparse

import httpx
import jsonschema

from app.core import url_guard
from app.core.config import settings

SENSITIVE_HEADERS = {
    "authorization",
    "proxy-authorization",
    "cookie",
    "set-cookie",
    "token",
    "x-auth-token",
    "x-access-token",
    "auth-token",
    "access-token",
    "x-api-key",
    "api-key",
    "apikey",
    "x-secret",
    "secret",
}

# 出现在 query / path 参数名里的敏感词
SENSITIVE_PARAM_PARTS = {
    "token",
    "secret",
    "password",
    "passwd",
    "pwd",
    "apikey",
    "key",
    "accesskey",
    "auth",
    "authorization",
    "credential",
    "credentials",
    "signature",
    "session",
    "sessionid",
    "cookie",
}

# 组合词（user_token / api_key / xsecret）按子串命中
SENSITIVE_PARAM_HINTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "apikey",
    "api_key",
    "accesskey",
    "access_key",
    "signature",
    "credential",
    "sessionid",
    "private_key",
)

_PARAM_NAME_SPLIT = re.compile(r"[^a-z0-9]+")


class UnknownAssertionError(Exception):
    pass


class AssertionConfigError(Exception):
    pass


def _is_sensitive_param(name: str) -> bool:
    """按参数名分词判定敏感项。

    分词而非整串包含，避免把 author / keyword 这类正常参数误伤；
    "key" 单独成词时按敏感处理（?key= 常用于 API Key），宁可多打码也不漏凭据。
    """
    lowered = (name or "").lower()
    if not lowered:
        return False
    for part in _PARAM_NAME_SPLIT.split(lowered):
        if part in SENSITIVE_PARAM_PARTS:
            return True
    return any(hint in lowered for hint in SENSITIVE_PARAM_HINTS)


def _mask_headers(headers: dict, token: str = "") -> dict:
    """按名称脱敏；任何包含真实 token 的值也必须脱敏，避免非标准头名泄漏凭据。"""
    masked = {}
    for key, value in (headers or {}).items():
        if key.lower() in SENSITIVE_HEADERS:
            masked[key] = "***"
            continue
        if token and isinstance(value, str) and token in value:
            masked[key] = value.replace(token, "***")
            continue
        masked[key] = value
    return masked


def _mask_params(params: dict) -> dict:
    """query / path 参数按参数名脱敏（token、secret、password 等）。"""
    masked = {}
    for key, value in (params or {}).items():
        if _is_sensitive_param(str(key)):
            masked[key] = "***"
        else:
            masked[key] = value
    return masked


def _prepare_headers(raw_headers: dict, token: str) -> dict:
    headers = {
        key: (value.replace("{{token}}", token) if isinstance(value, str) else value)
        for key, value in (raw_headers or {}).items()
    }
    # V1.0.0 收尾修复（真实文档验收发现）：token 未配置时，模板 "Bearer {{token}}" 替换后
    # 会变成 "Bearer "（非法请求头值），导致整批执行报 Illegal header value。
    # 未配置 token 的鉴权头应整体丢弃，由目标接口按未鉴权处理并如实记录结果。
    headers = {
        key: value
        for key, value in headers.items()
        if value is not None
        and not (isinstance(value, str) and (not value.strip() or value.strip() == "Bearer"))
    }
    if token and not any(key.lower() == "authorization" for key in headers):
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _build_url(base_url: str, path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        raise url_guard.SecurityError("禁止通过 path 传入绝对 URL")
    return base_url.rstrip("/") + "/" + path.lstrip("/")


def _render_path(request: dict) -> str:
    template = request.get("path_template")
    if not template:
        return request.get("path") or "/"
    path = template
    params = request.get("path_params") or {}
    for name, meta in params.items():
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            value = ""
        # 必须按段编码：含 / ? # 的值会打穿目标接口（路径穿越/查询污染）
        path = path.replace("{" + name + "}", quote(str(value), safe=""))
    return re.sub(r"\{[^}]+\}", "", path)


def _extract(payload, path: str):
    if not path:
        return payload
    path = path.strip()
    if path.startswith("$"):
        path = path[1:]
    if path.startswith("."):
        path = path[1:]
    current = payload
    for part in path.split("."):
        name, _, index = part.partition("[")
        if name:
            if not isinstance(current, dict):
                return None
            current = current.get(name)
        if index:
            try:
                current = current[int(index.rstrip("]"))]
            except (ValueError, IndexError, TypeError):
                return None
    return current


def _extract_found(payload, path: str) -> tuple[object, bool]:
    """按 `a.b[0].c`（可带 `$` 前缀）提取，返回 (值, 是否命中)；与 _extract 同语义但区分「未命中」与「值为 None」。"""
    if not path:
        return payload, True
    path = path.strip()
    if path.startswith("$"):
        path = path[1:]
    if path.startswith("."):
        path = path[1:]
    current = payload
    for part in path.split("."):
        name, _, index = part.partition("[")
        if name:
            if not isinstance(current, dict) or name not in current:
                return None, False
            current = current[name]
        if index:
            try:
                current = current[int(index.rstrip("]"))]
            except (ValueError, IndexError, TypeError):
                return None, False
    return current, True


def _check(assertion: dict, response: httpx.Response) -> tuple[bool, str]:
    kind = assertion.get("type")
    expect = assertion.get("expect")
    if kind == "status_code":
        if isinstance(expect, list):
            return response.status_code in expect, f"状态码 {response.status_code} 不在 {expect}"
        return response.status_code == expect, f"状态码 {response.status_code} != {expect}"
    if kind == "status_not_in":
        if not isinstance(expect, list):
            raise AssertionConfigError(f"status_not_in 断言 expect 必须是列表，实际为 {type(expect).__name__}")
        return response.status_code not in expect, f"状态码 {response.status_code} 命中禁止集合 {expect}"
    if kind == "jsonpath":
        try:
            payload = response.json()
        except Exception:
            return False, "响应不是合法 JSON"
        actual, found = _extract_found(payload, assertion.get("path") or "")
        if not found:
            return False, f"jsonpath {assertion.get('path')} 未命中响应结构"
        return actual == expect, f"jsonpath {assertion.get('path')} 实际 {actual!r} != {expect!r}"
    if kind == "contains":
        return str(expect) in response.text, f"响应文本未包含 {expect!r}"
    if kind in ("json_schema", "schema"):
        if response.status_code == 204 or not response.content:
            return True, ""
        try:
            payload = response.json()
        except Exception:
            return False, "响应不是合法 JSON"
        if not isinstance(expect, dict) or not expect:
            return True, ""
        try:
            jsonschema.validate(payload, expect)
        except jsonschema.ValidationError as exc:
            return False, f"JSON Schema 校验失败: {exc.message}"
        except jsonschema.SchemaError as exc:
            raise AssertionConfigError(f"非法 JSON Schema: {exc.message}") from exc
        return True, ""
    raise UnknownAssertionError(f"未知断言类型: {kind}")


def _safe_body(response: httpx.Response, secrets: list[str] | None = None):
    try:
        return _mask_body(response.json(), secrets or [])
    except Exception:
        return _redact(response.text[:2000], secrets or [])


def _mask_body(value, secrets: list[str]):
    """请求/响应体脱敏：dict 按敏感 key 名打码，str/bytes 按秘密值替换，递归处理嵌套。"""
    clean = [s for s in secrets if s]
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            masked[key] = "***" if _is_sensitive_param(str(key)) else _mask_body(item, clean)
        return masked
    if isinstance(value, list):
        return [_mask_body(item, clean) for item in value]
    if isinstance(value, bytes):
        return _redact(value.decode("utf-8", errors="replace"), clean)
    if isinstance(value, str):
        return _redact(value, clean)
    return value


def _sensitive_path_values(path_params: dict) -> list[str]:
    values = []
    for key, meta in (path_params or {}).items():
        if not _is_sensitive_param(str(key)):
            continue
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            continue
        text = str(value)
        if text:
            values.append(text)
    return values


def _redact(text: str, secrets: list[str]) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return text


def _request_with_limit(
    method: str, url: str, *, limit: int, **kwargs
) -> tuple[int, httpx.Headers, bytes, bool]:
    """流式读取响应体：超过 limit 立即中断，避免把超大响应整体读进内存。"""
    chunks: list[bytes] = []
    total = 0
    oversized = False
    with httpx.stream(method, url, **kwargs) as response:
        status_code = response.status_code
        response_headers = response.headers
        for chunk in response.iter_bytes():
            total += len(chunk)
            if total > limit:
                oversized = True
                break
            chunks.append(chunk)
        content = b"".join(chunks)
    return status_code, response_headers, content, oversized


def execute_case(
    request: dict,
    assertions: list,
    *,
    base_url: str,
    token: str,
    allow_hosts: list[str] | None = None,
    timeout: float | None = None,
    max_response_bytes: int | None = None,
) -> dict:
    request = request or {}
    assertions = assertions or []
    path_params = request.get("path_params") or {}
    query = request.get("query") or {}
    secrets = [token] if token else []
    if not assertions:
        return {
            "status": "error",
            "duration_ms": 0,
            "error_message": "用例无断言，需人工补充后可执行",
            "request_snapshot": {
                "method": (request.get("method") or "GET").upper(),
                "url": "",
                "path_template": request.get("path_template"),
                "path_params": _mask_params(path_params),
                "query": _mask_params(query),
                "headers": {},
                "body": _mask_body(request.get("body"), secrets),
                "mutation": request.get("mutation"),
            },
            "response_snapshot": {},
        }
    headers = _prepare_headers(request.get("headers") or {}, token)
    method = (request.get("method") or "GET").upper()
    body = request.get("body")
    snapshot = {
        "method": method,
        "url": "",
        "path_template": request.get("path_template"),
        "path_params": _mask_params(path_params),
        "query": _mask_params(query),
        "headers": _mask_headers(headers, token),
        "body": _mask_body(body, secrets),
        "mutation": request.get("mutation"),
    }

    try:
        url = _build_url(base_url, _render_path(request))
        url_guard.validate_target(
            url,
            base_host=urlparse(base_url).hostname,
            allow_hosts=allow_hosts,
        )
    except url_guard.SecurityError as exc:
        return {
            "status": "error",
            "duration_ms": 0,
            "error_message": f"安全校验失败: {exc}",
            "request_snapshot": snapshot,
            "response_snapshot": {},
        }
    snapshot["url"] = _redact(url, _sensitive_path_values(path_params) + ([token] if token else []))

    started = time.time()
    kwargs: dict = {
        "params": query,
        "headers": headers,
        "timeout": timeout or settings.request_timeout,
        "follow_redirects": False,
    }
    if isinstance(body, (bytes, bytearray, str)):
        kwargs["content"] = body
    elif body is not None:
        kwargs["json"] = body
    try:
        status_code, response_headers, content, oversized = _request_with_limit(
            method, url, limit=max_response_bytes or 2_000_000, **kwargs
        )
    except Exception as exc:
        return {
            "status": "error",
            "duration_ms": int((time.time() - started) * 1000),
            "error_message": f"请求异常: {exc}",
            "request_snapshot": snapshot,
            "response_snapshot": {},
        }

    duration = int((time.time() - started) * 1000)
    limit = max_response_bytes or 2_000_000
    if oversized:
        return {
            "status": "error",
            "duration_ms": duration,
            "error_message": f"响应体超过限制 {limit} 字节",
            "request_snapshot": snapshot,
            "response_snapshot": {"status_code": status_code, "body": "<truncated>"},
        }

    response = httpx.Response(status_code=status_code, headers=response_headers, content=content)

    failures = []
    for assertion in assertions:
        try:
            ok, message = _check(assertion, response)
        except (UnknownAssertionError, AssertionConfigError) as exc:
            return {
                "status": "error",
                "duration_ms": duration,
                "error_message": str(exc),
                "request_snapshot": snapshot,
                "response_snapshot": {"status_code": response.status_code, "body": _safe_body(response, secrets)},
            }
        if not ok:
            failures.append(message)

    return {
        "status": "passed" if not failures else "failed",
        "duration_ms": duration,
        "error_message": "; ".join(failures),
        "request_snapshot": snapshot,
        "response_snapshot": {"status_code": response.status_code, "body": _safe_body(response, secrets)},
    }
