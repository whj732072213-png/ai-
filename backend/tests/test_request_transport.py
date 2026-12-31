"""从真实本机 HTTP 接收端核对平台执行和独立脚本发送的同一份请求。"""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import runpy
import threading

import httpx
import pytest

from app.casegen import exporter
from app.core import fingerprint
from app.models import Environment
from app.runner import executor
from tests.test_p0_evidence import add_case, db


@pytest.fixture(scope="module")
def receiver():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            received.append((self.path, self.headers.get("Content-Type"), body,
                             self.headers.get("X-Check"), self.headers.get("Authorization")))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"used":true}')

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received
        finally:
            server.shutdown()
            worker.join(timeout=3)


@pytest.fixture
def compare_requests(db, receiver, monkeypatch, tmp_path):
    url, received = receiver
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("ATP_EXPORT_BASE_URL", url)
    monkeypatch.setenv("ATP_EXPORT_TOKEN", "")
    monkeypatch.setenv("ATP_EXPORT_ALLOW_WRITES", "1")
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    env = db.get(Environment, 1)
    env.base_url, env.isolation_tag = url, "isolated"

    def compare(request, expected):
        row = add_case(db, request=request)
        out = exporter.export_pytest(db, output=str(tmp_path / "test_ticket.py"), environment_id=1)
        generated = runpy.run_path(out["output"])
        start = len(received)
        result = executor.execute_case(row.request, row.assertions, base_url=url, token="", allow_hosts=["127.0.0.1"])
        assert result["status"] == "passed"
        generated["_run"](generated["CASES"][0])
        assert received[start:] == [expected, expected]
        return result

    return compare


@pytest.mark.parametrize("fields, content_type, payload", [
    ({"body": " 票据 001\n"}, None, " 票据 001\n".encode()),
    ({"body": '{"used": false}'}, None, b'{"used": false}'),
    ({"body": '{"meta":{"used": false}}'}, None, b'{"meta":{"used": false}}'),
    ({"body": "false"}, None, b"false"),
    ({"body": ""}, None, b""),
    ({"body": "false", "body_format": "json"}, "application/json", b'"false"'),
    ({"body": "", "body_format": "json"}, "application/json", b'""'),
    ({"body": 'a"b\n', "body_format": "json"}, "application/json", rb'"a\"b\n"'),
    ({"body": {"used": False}}, "application/json", b'{"used":false}'),
    ({"body": [False, 0, None]}, "application/json", b'[false,0,null]'),
    ({"body": False}, "application/json", b"false"),
    ({"body": 0}, "application/json", b"0"),
    ({"body": None}, None, b""),
    ({}, None, b""),
], ids=["plain", "json-looking", "nested-text", "text-false", "empty-text", "json-string", "empty-string",
        "escaped-string", "object", "array", "boolean", "zero", "null", "absent"])
def test_request_bytes_match_in_native_and_export(compare_requests, fields, content_type, payload):
    request = {
        "method": "POST", "path_template": "/tickets/{category}", "path_params": {"category": {"value": "A/B"}},
        "headers": {"X-Check": "001"}, "query": {"code": "001"}, **fields,
    }
    expected = ("/tickets/A%2FB?code=001", content_type, payload, "001", None)
    result = compare_requests(request, expected)
    if fields.get("body_format") == "json":
        assert result["request_snapshot"]["body_format"] == "json"


def test_body_format_preserves_legacy_identity_and_distinguishes_json_strings():
    old = {"method": "POST", "path": "/save", "body": "false"}
    normalized = fingerprint.normalize_request(old)
    assert normalized == {**old, "query": {}, "path_params": {}, "assertions": []}
    assert fingerprint.normalize_request({**old, "body_format": "json"}) != normalized
    assert fingerprint.normalize_request({**old, "body": False, "body_format": "json"}) == (
        fingerprint.normalize_request({**old, "body": False}))



@pytest.mark.parametrize("headers, want_type", [
    ({"Content-Type": "text/plain; charset=utf-8"}, "text/plain; charset=utf-8"),
    ({"Authorization": "Bearer {{token}}"}, None),
])
def test_preserve_headers_and_omit_unconfigured_token(compare_requests, headers, want_type):
    request = {"method": "POST", "path": "/save", "headers": headers, "body": "ok"}
    compare_requests(request, ("/save", want_type, b"ok", None, None))


@pytest.mark.parametrize("raw", [
    '{"password":"LAB_OPAQUE_1"}',
    '{"meta":{"password":"LAB_OPAQUE_1"}}',
    '{"token":"LAB_OPAQUE_1","token":"LAB_OPAQUE_2"}',
    r'{"user":[{"api_key":"LAB_OPAQUE_1\"escaped"}]}',
])
def test_no_saved_or_exported_secret_from_text_json(db, tmp_path, monkeypatch, raw):
    row = add_case(db, request={"method": "GET", "path": "/check", "body": raw})
    sent = []
    def respond(*_, **kwargs):
        sent.append(kwargs["content"])
        return (200, httpx.Headers(), json.dumps({"used": True, "copy": raw}).encode(), False)
    monkeypatch.setattr(executor, "_request_with_limit", respond)
    result = executor.execute_case(row.request, row.assertions, base_url="http://127.0.0.1", token="",
                                   allow_hosts=["127.0.0.1"])
    assert sent == [raw]
    assert result["status"] == "passed"
    assert "LAB_OPAQUE" not in json.dumps(result)
    prior = executor.stored_result_view({"body": raw}, {"status_code": 200, "body": {"copy": raw}}, "")
    assert "LAB_OPAQUE" not in json.dumps(prior)
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    dest = tmp_path / "private.py"
    with pytest.raises(ValueError, match="敏感字段"):
        exporter.export_pytest(db, output=str(dest), environment_id=1)
    assert not dest.exists()


def test_nested_text_templates_still_validate_and_resolve():
    from app.runner.sequence import SequenceContext, VariableError, referenced_names

    template = '{"nested":{"value":"{{item}}"}}'
    assert referenced_names(template) == {"item"}
    c = SequenceContext()
    c.values["item"] = "demo"
    assert c.render(template) == '{"nested":{"value":"demo"}}'
    for malformed in ('{{bad.name}}', '{"nested":{"value":"{{bad.name}}"}}',
                      '{"nested":{"value":"word}}"}}', 'not json }}', '{"value":"{{item"}'):
        with pytest.raises(VariableError, match="变量引用格式无效"):
            referenced_names(malformed)
