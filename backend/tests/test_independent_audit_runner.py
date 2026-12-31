"""Independent audit: assertion truth and credential-safe diagnostics."""
import json

import httpx
import pytest

from app.runner import executor


def _execute(monkeypatch, body, assertions, request=None, token=""):
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **kw: None)
    monkeypatch.setattr(executor, "_request_with_limit", lambda *a, **kw: (
        200, httpx.Headers({"content-type": "application/json"}), body, False,
    ))
    return executor.execute_case(request or {"method": "GET", "path": "/"}, assertions,
                                 base_url="https://audit.invalid", token=token)


@pytest.mark.parametrize("kind", ["schema", "json_schema"])
def test_empty_200_is_not_a_valid_json_object(monkeypatch, kind):
    result = _execute(monkeypatch, b"", [{"type": kind, "expect": {"type": "object", "required": ["id"]}}])
    assert result["status"] == "failed"
    assert "JSON" in result["error_message"]


@pytest.mark.parametrize("assertion", [
    {"type": "jsonpath", "path": "$.token", "expect": "other"},
    {"type": "jsonpath", "path": "$", "expect": {}},
    {"type": "json_schema", "expect": {"properties": {"token": {"type": "integer"}}}},
])
def test_assertion_diagnostics_do_not_leak_response_credentials(monkeypatch, assertion):
    secret = "SYNTHETIC_SECRET_'quoted'\nvalue"
    result = _execute(monkeypatch, json.dumps({"token": secret}).encode(), [assertion])
    assert result["status"] == "failed"
    assert result["response_snapshot"]["body"]["token"] == "***"
    assert "SYNTHETIC_SECRET" not in json.dumps(result)


def test_request_exception_and_echo_do_not_leak_request_credentials(monkeypatch):
    secret = "SYNTHETIC_QUERY_SECRET"
    request = {"path": "/", "query": {"api_key": secret}}
    result = _execute(monkeypatch, json.dumps({"echo": secret}).encode(),
                      [{"type": "status_code", "expect": 200}], request=request)
    assert secret not in json.dumps(result)

    def fail(*args, **kwargs):
        raise httpx.RequestError("failed https://audit.invalid/?api_key=" + secret)

    monkeypatch.setattr(executor, "_request_with_limit", fail)
    result = executor.execute_case(request, [{"type": "status_code", "expect": 200}],
                                   base_url="https://audit.invalid", token="")
    assert result["status"] == "error"
    assert secret not in json.dumps(result)


def test_nonsecret_assertion_failure_keeps_path(monkeypatch):
    result = _execute(monkeypatch, b'{"id":2}', [{"type":"jsonpath", "path":"$.id", "expect":1}])
    assert result["status"] == "failed"
    assert "$.id" in result["error_message"]
