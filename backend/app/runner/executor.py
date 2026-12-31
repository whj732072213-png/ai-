import json
import re
import time
from urllib.parse import parse_qsl, quote, quote_plus, urlparse

import httpx
import jsonschema

from app.core import url_guard
from app.core.config import settings
from app.runner.assertions import _extract_found, json_equal, validate_assertions
from app.runner import assertion_diagnostics as diag
from app.runner.request_parts import _prepare_headers, _render_path, body_arguments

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


def has_inline_secret(request: dict) -> bool:
    for field in ("path", "path_template"):
        query = str(request.get(field) or "").partition("?")[2].partition("#")[0]
        if any((_is_sensitive_param(k) or diag.sensitive_field(k)) and v for k, v in parse_qsl(query)):
            return True
    return False


def _mask_headers(headers: dict, token: str = "") -> dict:
    """按名称脱敏；任何包含真实 token 的值也必须脱敏，避免非标准头名泄漏凭据。"""
    masked = {}
    for key, value in (headers or {}).items():
        if key.lower() in SENSITIVE_HEADERS or _is_sensitive_param(key):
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


def _build_url(base_url: str, path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        raise url_guard.SecurityError("禁止通过 path 传入绝对 URL")
    return base_url.rstrip("/") + "/" + path.lstrip("/")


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


def _compare(assertion: dict, response: httpx.Response):
    kind = assertion.get("type")
    expect = assertion.get("expect")
    comparison = {"kind":kind,"expected":expect,"found":False}
    if kind == "status_code":
        comparison.update(actual=response.status_code,found=True,reason="STATUS_MISMATCH",
                          operator="in" if isinstance(expect,list) else "equals")
        if isinstance(expect, list):
            return response.status_code in expect, f"状态码 {response.status_code} 不在 {expect}", comparison
        return response.status_code == expect, f"状态码 {response.status_code} != {expect}",comparison
    if kind == "status_not_in":
        if not isinstance(expect, list):
            raise AssertionConfigError(f"status_not_in 断言 expect 必须是列表，实际为 {type(expect).__name__}")
        comparison.update(actual=response.status_code,found=True,reason="STATUS_MISMATCH",operator="not_in")
        return response.status_code not in expect, f"状态码 {response.status_code} 命中禁止集合 {expect}",comparison
    if kind == "jsonpath":
        comparison["path"]=assertion.get("path") or ""
        # A path may itself embed identifiers. Only fixed structural names are safe here.
        display = comparison["path"] if comparison["path"] in ("$.id", "$.code", "$.status", "$.count") else "响应字段"
        try:
            payload = response.json()
        except Exception:
            comparison["reason"]="NON_JSON"
            return False, "响应不是合法 JSON",comparison
        actual, found = _extract_found(payload, comparison["path"])
        comparison.update(actual=actual,found=found)
        if not found:
            comparison["reason"]="PATH_MISSING"
            return False, f"JSON 路径 {display} 未命中响应结构",comparison
        # Use the exact same comparison and original response before redaction.
        comparison["reason"]="TYPE_MISMATCH" if diag.value_type(actual)!=diag.value_type(expect) else "VALUE_MISMATCH"
        return json_equal(actual, expect), f"JSON {display} 实际值与预期不一致",comparison
    if kind == "contains":
        comparison.update(reason="CONTAINS_MISSING",operator="contains")
        return str(expect) in response.text, "响应未包含预期文本",comparison
    if kind in ("json_schema", "schema"):
        comparison.update(reason="SCHEMA_MISMATCH",operator="schema")
        if response.status_code == 204:
            return True, "",comparison
        try:
            payload = response.json()
        except Exception:
            comparison["reason"]="NON_JSON"
            return False, "响应不是合法 JSON",comparison
        if not isinstance(expect, dict) or not expect:
            raise AssertionConfigError("JSON Schema 断言不能为空")
        try:
            jsonschema.validate(payload, expect)
        except jsonschema.ValidationError as exc:
            return False, f"JSON Schema 校验失败（规则：{exc.validator}）",comparison
        except jsonschema.SchemaError as exc:
            raise AssertionConfigError("非法 JSON Schema") from exc
        return True, "",comparison
    raise UnknownAssertionError(f"未知断言类型: {kind}")


def _check(assertion: dict, response: httpx.Response) -> tuple[bool, str]:
    ok,message,_ = _compare(assertion,response)
    return ok,message


def _safe_body(response: httpx.Response, secrets: list[str] | None = None):
    try:
        return _mask_body(response.json(), secrets or [])
    except Exception:
        return _redact(response.text[:2000], secrets or [])


def _private_field(key):
    return _is_sensitive_param(str(key)) or diag.sensitive_field(key) or diag.identifier_field(key)


def _text_json_secrets(value: str) -> list[str]:
    """只为脱敏解析 JSON 文本，保留同名字段的每一次出现。"""
    if not value.lstrip().startswith(("{", "[")):
        return []

    def keep_all(pairs):
        fields = {}
        for name, item in pairs:
            fields.setdefault(name, []).append(item)
        return {k: items[0] if len(items) == 1 else items for k, items in fields.items()}

    try:
        decoded = json.loads(value, object_pairs_hook=keep_all, parse_int=str, parse_float=str)
        return _sensitive_values(decoded)
    except (ValueError, RecursionError):
        return []


def _mask_body(value, secrets: list[str]):
    """请求/响应体脱敏：dict 按敏感 key 名打码，str/bytes 按秘密值替换，递归处理嵌套。"""
    clean = [s for s in secrets if s]
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            masked[key] = "***" if _private_field(key) else _mask_body(item, clean)
        return masked
    if isinstance(value, list):
        return [_mask_body(item, clean) for item in value]
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        # 换行、引号和 Unicode 转义会让原文与解码后的值不同，直接隐藏含敏感字段的文本。
        return "***" if _text_json_secrets(value) else _redact(value, clean)
    return value


def _sensitive_path_values(path_params: dict) -> list[str]:
    values = []
    for key, meta in (path_params or {}).items():
        if not _private_field(key):
            continue
        value = meta.get("value") if isinstance(meta, dict) else meta
        if value is None:
            continue
        text = str(value)
        if text:
            values.append(text)
    return values


def _redact(text: str, secrets: list[str]) -> str:
    variants = {v for s in secrets if s for v in (s, quote(s, safe=""), quote_plus(s, safe=""))}
    for secret in sorted(variants, key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def _sensitive_values(value) -> list[str]:
    """收集请求中的敏感字段值，防异常 URL、响应回显绕过按字段名脱敏。"""
    def strings(item):
        if type(item) in (str, int, float):
            return [str(item)] if str(item) else []
        if isinstance(item, dict):
            return [text for child in item.values() for text in strings(child)]
        if isinstance(item, list):
            return [text for child in item for text in strings(child)]
        return []

    if isinstance(value, dict):
        result = []
        for key, item in value.items():
            if _private_field(key):
                result.extend(strings(item))
                # In keyed old -> new mappings even field *names* are original IDs.
                if str(key).casefold() in ("mapping", "mappings") and isinstance(item, dict):
                    result.extend(str(k) for k in item if k)
            else:
                result.extend(_sensitive_values(item))
        return result
    if isinstance(value, list):
        return [text for item in value for text in _sensitive_values(item)]
    if isinstance(value, str):
        return _text_json_secrets(value)
    return []


def _excess_secrets(values):
    return len(values) > 128 or sum(map(len, values)) > 16384


def stored_result_view(request, response, error):
    """Apply current snapshot protections to older rows without updating the DB."""
    from app.runner.outcomes import safe_request_snapshot

    request = safe_request_snapshot(request)
    response = response if isinstance(response, dict) else {}
    # Keep dispatch metadata and HTTP facts separate from business payloads.
    parts = ("headers", "query", "path_params", "body", "url", "path_template")
    sent = {key:request[key] for key in parts if key in request}
    received = {key:value for key, value in response.items() if key not in ("status_code", diag.KEY)}
    secrets = set(_sensitive_values([sent, received])) - {"***"}
    if _excess_secrets(secrets):
        return {"request_snapshot":{"redacted":True},
                "response_snapshot":{"status_code":response.get("status_code"), "body":"***"},
                "error_message":"内容已隐藏，请核对执行结果" if error else ""}
    def clean(payload):
        return diag.redact_known_values(_mask_body(payload, list(secrets)), secrets)
    public_response = {**response, **clean(received)}
    if diag.KEY in response:
        public_response[diag.KEY] = diag.stored_diagnostics(response[diag.KEY], secrets)
    return {"request_snapshot":{**request, **clean(sent)}, "response_snapshot":public_response,
            "error_message":_redact(error or "", list(secrets))}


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


def _execute_case_http(
    request: dict,
    assertions: list,
    *,
    base_url: str,
    token: str,
    allow_hosts: list[str] | None = None,
    timeout: float | None = None,
    max_response_bytes: int | None = None,
    context=None,
    extraction_request=None,
    diagnostic_dynamic=False,
) -> dict:
    request = request or {}
    assertions = assertions or []
    path_params = request.get("path_params") or {}
    query = request.get("query") or {}
    secrets = ([token] if token else []) + _sensitive_values(request)
    try:
        if has_inline_secret(request):
            raise ValueError("敏感查询参数不能写在路径中，请用独立查询参数")
        validate_assertions(assertions)
    except ValueError as exc:
        return {"status": "error", "duration_ms": 0, "error_message": str(exc) + "，未发送请求",
                "request_snapshot": {}, "response_snapshot": {}}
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

    if isinstance(body, str) and request.get("body_format") == "json":
        snapshot["body_format"] = "json"
    snapshot = _mask_body(snapshot, secrets)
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
            "error_message": _redact(f"安全校验失败: {exc}", secrets),
            "request_snapshot": snapshot,
            "response_snapshot": {},
        }
    snapshot["url"] = _redact(url, _sensitive_path_values(path_params) + secrets)

    started = time.time()
    kwargs: dict = {
        "params": query,
        "headers": headers,
        "timeout": timeout or settings.request_timeout,
        "follow_redirects": False,
    }
    kwargs.update(body_arguments(request))
    try:
        status_code, response_headers, content, oversized = _request_with_limit(
            method, url, limit=max_response_bytes or 2_000_000, **kwargs
        )
    except Exception as exc:
        return {
            "status": "error",
            "duration_ms": int((time.time() - started) * 1000),
            "error_message": f"请求异常（{type(exc).__name__}）",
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
    extracted = {}
    extraction_error = ""
    if context is not None:
        from app.runner.sequence import VariableError
        try:
            extracted = context.extract(extraction_request or {}, response)
        except VariableError as exc:
            extraction_error = str(exc)
        secrets.extend(context.secrets)

    failures = []
    diagnostic_items = []
    # Discover aliases before any assertion, including successful reads.
    # Bound the cost of replacing embedded echoes on large response lists.
    try:
        diagnostic_secrets = set(_sensitive_values(response.json()))
    except (ValueError, RecursionError):
        diagnostic_secrets = set()
    for assertion in assertions:
        if assertion.get("type") == "jsonpath" and diag.sensitive_path(assertion.get("path")):
            value = assertion.get("expect")
            if type(value) in (str, int, float, bool) and str(value):
                diagnostic_secrets.add(str(value))
    suppress = _excess_secrets(diagnostic_secrets)
    if suppress:
        snapshot = {"redacted": True}
        diagnostic_secrets.clear()
    else:
        secrets.extend(diagnostic_secrets)
        snapshot = diag.redact_known_values(snapshot, diagnostic_secrets)

    def safe_response_body():
        if suppress:
            return "***"
        return diag.redact_known_values(_safe_body(response, secrets), diagnostic_secrets)

    for index, assertion in enumerate(assertions,1):
        try:
            ok, message, comparison = _compare(assertion, response)
        except (UnknownAssertionError, AssertionConfigError) as exc:
            return {
                "status": "error",
                "duration_ms": duration,
                "error_message": _redact(str(exc), secrets),
                "request_snapshot": snapshot,
                "response_snapshot": {"status_code": response.status_code, "body": safe_response_body()},
            }
        if not ok:
            failures.append(message)
            if comparison.get("kind")=="jsonpath" and diag.sensitive_path(comparison.get("path")):
                for value in (comparison.get("expected"),comparison.get("actual")):
                    if type(value) in (str,int,float,bool):
                        diagnostic_secrets.add(str(value))
            if len(diagnostic_items)<diag.MAX_ITEMS:
                try:
                    diagnostic_items.append(diag.safe_item(index,comparison,request=request,base_url=base_url,
                        policy=[] if suppress else settings.assertion_diagnostics_safe_fields,secrets=secrets,dynamic=diagnostic_dynamic))
                except Exception:
                    diagnostic_items.append({"assertion":index,"kind":"unknown","operator":"unknown",
                        "field":"响应校验","reason":"DETAIL_UNAVAILABLE",
                        "expected":{"state":"hidden"},"actual":{"state":"hidden"}})

    if diagnostic_secrets:
        for item in diagnostic_items:
            for side in ("expected","actual"):
                value=item[side].get("value")
                if item[side].get("state")=="visible" and diag.redact_known_values(value,diagnostic_secrets)!=value:
                    item["expected"]={"state":"hidden"}
                    item["actual"]={"state":"hidden"}
                    item.pop("delta",None)
                    break
        snapshot=diag.redact_known_values(snapshot,diagnostic_secrets)
        secrets.extend(str(v) for v in diagnostic_secrets if str(v))
    if context is not None and not failures and not extraction_error:
        context.values.update(extracted)
    return {
        "status": "failed" if failures else "error" if extraction_error else "passed",
        "duration_ms": duration,
        "error_message": _redact("; ".join(failures) or extraction_error, secrets),
        "request_snapshot": snapshot,
        "response_snapshot": {"status_code": response.status_code, "body": safe_response_body(),
                              **({diag.KEY:{**diag.envelope(diagnostic_items,len(failures)), "http_status":response.status_code}} if failures else {})},
    }


def execute_case(request, assertions, *, base_url, token, allow_hosts=None, timeout=None,
                 max_response_bytes=None, context=None):
    """保留独立请求接口；顺序执行传入同一次运行的变量上下文。"""
    from app.runner.sequence import SequenceContext, VariableError, referenced_names
    request = request or {}
    original = request
    original_assertions=assertions or []
    try:
        if context is None and (request.get("variables") or request.get("extract") or
                                (referenced_names(request) | referenced_names(assertions)) - {"token"}):
            context = SequenceContext(token)
        if context is not None:
            request, assertions = context.prepare(request, assertions or [])
            token = str(context.values.get("token", token) or "")
        result = _execute_case_http(
            request, assertions, base_url=base_url, token=token, allow_hosts=allow_hosts,
            timeout=timeout, max_response_bytes=max_response_bytes,
            context=context, extraction_request=original,
            diagnostic_dynamic=bool(referenced_names(original_assertions) or referenced_names(original) or original.get("extract") or original.get("variables")),
        )
    except VariableError as exc:
        result = {"status": "error", "duration_ms": 0, "error_message": str(exc),
                  "request_snapshot": {}, "response_snapshot": {}}
    if context is not None:
        result["error_message"] = context.sanitize(result["error_message"])
        result["request_snapshot"] = context.sanitize(result["request_snapshot"])
        if "body" in result["response_snapshot"]:
            result["response_snapshot"]["body"] = context.sanitize(result["response_snapshot"]["body"])
    return result
