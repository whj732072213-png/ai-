import pathlib
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai import config_service
from app.casegen.exporter import _func_name, _safe_output
from app.core import crypto, fingerprint, llm_client
from app.core.db import Base
from app.core.url_guard import SecurityError, validate_target
from app.ingest import detect
from app.ingest.service import _to_bytes, _to_text
from app.models import ApiSpec, PromptTemplate, TestPoint
from app.parsers.openapi import normalize_schema, resolve_refs
from app.requirement import service as requirement_service
from app.runner import executor
from app.schemas import LLMCaseList
from app.testpoint import mutation
from app.testpoint.schemathesis_gen import _sanitize


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


# ---------------------------------------------------------------- executor


def test_mask_headers_covers_known_sensitive():
    masked = executor._mask_headers(
        {"Authorization": "Bearer abc", "Cookie": "sid=1", "X-Request-Id": "rid"}
    )
    assert masked["Authorization"] == "***"
    assert masked["Cookie"] == "***"
    assert masked["X-Request-Id"] == "rid"


def test_mask_headers_should_mask_api_key_style_headers():
    masked = executor._mask_headers(
        {"x-api-key": "sk-live-secret", "api-key": "another-secret", "x-auth-token": "tok"}
    )
    assert masked["x-api-key"] == "***"
    assert masked["api-key"] == "***"
    assert masked["x-auth-token"] == "***"


def test_build_url_join_and_absolute_reject():
    assert executor._build_url("https://api.demo.test", "/x") == "https://api.demo.test/x"
    assert executor._build_url("https://api.demo.test/", "") == "https://api.demo.test/"
    for evil in ("http://169.254.169.254/x", "https://evil.test"):
        with pytest.raises(SecurityError):
            executor._build_url("https://api.demo.test", evil)
    from urllib.parse import urlparse

    joined = executor._build_url("https://api.demo.test/", "//evil.test")
    assert urlparse(joined).hostname == "api.demo.test"
    uppercase = executor._build_url("https://api.demo.test/", "HTTP://evil.test/x")
    assert urlparse(uppercase).hostname == "api.demo.test"


def test_render_path_renders_params_and_drops_leftovers():
    request = {
        "path_template": "/users/{uid}/posts/{pid}",
        "path_params": {"uid": {"value": 7}},
    }
    assert executor._render_path(request) == "/users/7/posts/"
    request["path"] = None
    assert executor._render_path({"path": "/plain"}) == "/plain"
    assert executor._render_path({}) == "/"


def test_extract_jsonpath_variants():
    payload = {"a": {"b": [{"c": 1}, {"c": 2}]}}
    assert executor._extract(payload, "$.a.b[1].c") == 2
    assert executor._extract(payload, "a.b[0].c") == 1
    assert executor._extract(payload, "a.b[9].c") is None
    assert executor._extract(payload, "a.x[0]") is None
    assert executor._extract(payload, "") is payload


def test_check_json_schema_invalid_config_raises():
    response = httpx.Response(200, json={"ok": True})
    with pytest.raises(executor.AssertionConfigError):
        executor._check({"type": "json_schema", "expect": {"type": "not_a_type"}}, response)


def test_check_json_schema_empty_body_204():
    response = httpx.Response(204, content=b"")
    assert executor._check({"type": "json_schema", "expect": {"type": "object"}}, response)[0]


class _FakeStream:
    """最小 httpx.stream 替身：只提供 execute_case 用到的接口。"""

    def __init__(self, status_code, headers, chunks):
        self.status_code = status_code
        self.headers = headers
        self._chunks = chunks

    def iter_bytes(self):
        for chunk in self._chunks:
            yield chunk

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_execute_case_response_size_limit(monkeypatch):
    # 改为流式读取后，超限响应会被提前中断，不会整包读进内存
    monkeypatch.setattr(
        httpx,
        "stream",
        lambda *a, **k: _FakeStream(200, {}, [b"x" * 10000]),
    )
    monkeypatch.setattr(
        executor.url_guard, "validate_target", lambda *a, **k: None
    )
    result = executor.execute_case(
        {"method": "GET", "path": "/x"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=["api.demo.test"],
        max_response_bytes=100,
    )
    assert result["status"] == "error"
    assert "超过限制" in result["error_message"]


def test_execute_case_no_assertions_does_not_send_request(monkeypatch):
    sent = []

    def fake_request(*args, **kwargs):
        sent.append(args)
        return httpx.Response(200, content=b"{}", request=httpx.Request("GET", args[1]))

    monkeypatch.setattr(httpx, "request", fake_request)
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)
    result = executor.execute_case(
        {"method": "GET", "path": "/x"},
        [],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=["api.demo.test"],
    )
    assert result["status"] == "error"
    assert "无断言" in result["error_message"]
    assert not sent, "无断言的用例不应发起真实请求"


# ---------------------------------------------------------------- url_guard


def test_url_guard_rejects_unresolvable_host():
    with pytest.raises(SecurityError):
        validate_target(
            "https://nonexistent-host-xyz-123.invalid/x",
            base_host=None,
            allow_hosts=["nonexistent-host-xyz-123.invalid"],
            allow_private=False,
        )


def test_url_guard_rejects_missing_host():
    with pytest.raises(SecurityError):
        validate_target("http://", base_host=None, allow_hosts=[], allow_private=True)


# ---------------------------------------------------------------- crypto


def test_crypto_roundtrip(monkeypatch):
    monkeypatch.setattr(crypto.settings, "secret_key", "unit-test-key")
    token = crypto.encrypt("sk-123456")
    assert token != "sk-123456"
    assert crypto.decrypt(token) == "sk-123456"
    assert crypto.decrypt("") == ""


def test_crypto_tampered_token_raises(monkeypatch):
    monkeypatch.setattr(crypto.settings, "secret_key", "unit-test-key")
    token = crypto.encrypt("secret")
    from cryptography.fernet import InvalidToken

    with pytest.raises(InvalidToken):
        crypto.decrypt(token[:-2] + "AA")


def test_crypto_missing_secret_key_raises(monkeypatch):
    monkeypatch.setattr(crypto.settings, "secret_key", "")
    with pytest.raises(RuntimeError):
        crypto.encrypt("x")


# ---------------------------------------------------------------- fingerprint


def test_fingerprint_stable_and_sorted():
    a = fingerprint.build({"b": 2, "a": [1, 2]})
    b = fingerprint.build({"a": [1, 2], "b": 2})
    assert a == b
    assert fingerprint.build({"a": [1, 2]}) != fingerprint.build({"a": [2, 1]})


def test_fingerprint_normalize_title():
    assert fingerprint.normalize_title("  Hello   World\n") == "hello world"
    assert fingerprint.normalize_title("") == ""
    assert fingerprint.normalize_title(None) == ""


def test_fingerprint_rule_key_deterministic():
    k1 = fingerprint.rule_key(owner="o", category="c", field_loc="body", field_name="name", mutation="missing")
    k2 = fingerprint.rule_key(owner="o", category="c", field_loc="body", field_name="name", mutation="missing")
    assert k1 == k2
    assert k1 != fingerprint.rule_key(owner="o", category="c", field_loc="body", field_name="name", mutation="type")


# ---------------------------------------------------------------- detect / ingest


def test_detect_doc_type_by_extension():
    assert detect.detect_doc_type("a.yml", "openapi: 3.0.0") == "openapi"
    assert detect.detect_doc_type("a.yaml", "not: [yaml, spec") == "text"
    assert detect.detect_doc_type("schema.sql", "CREATE TABLE t (id INT);") == "db_schema"
    assert detect.detect_doc_type("notes.MD", "# hi") == "markdown"
    assert detect.detect_doc_type("a.pdf", "") == "pdf"
    assert detect.detect_doc_type("a.docx", "") == "docx"
    assert detect.detect_doc_type("a.xlsx", "") == "spreadsheet"
    assert detect.detect_doc_type("a.txt", "") == "text"
    assert detect.detect_doc_type("a.unknown", "") == "text"


def test_detect_xls_falls_back_to_text():
    assert detect.detect_doc_type("legacy.xls", b"\xd0\xcf\x11\xe0".decode("latin-1")) == "text"


def test_detect_json_openapi_sniff():
    assert detect.detect_doc_type("spec.json", '{"openapi": "3.0.0", "paths": {}}') == "openapi"
    assert detect.detect_doc_type("spec.json", '{"foo": "bar"}') == "text"


def test_binary_ingest_preserves_size_and_hash():
    from app.ingest.service import ingest_document

    import docx as docx_module
    import io as io_module

    buffer = io_module.BytesIO()
    document = docx_module.Document()
    document.add_paragraph("需求：用户登录后可以看到订单列表。")
    document.save(buffer)
    raw = buffer.getvalue()

    db = _session()
    doc, hit = ingest_document(db, "requirements.docx", raw)
    assert hit is False
    assert doc.size_bytes == len(raw)
    assert doc.doc_type == "docx"

    doc2, hit2 = ingest_document(db, "requirements-again.docx", raw)
    assert hit2 is True
    assert doc2.id == doc.id


# ---------------------------------------------------------------- settings / db helpers


def test_settings_store_helpers(monkeypatch):
    from app.core import settings_store

    monkeypatch.setattr(settings_store, "get_setting", lambda key, default=None: None)
    assert settings_store.get_bool_setting("k", False) is False
    assert settings_store.get_int_setting("k", 7) == 7
    monkeypatch.setattr(settings_store, "get_setting", lambda key, default=None: "12")
    assert settings_store.get_int_setting("k", 7) == 12
    monkeypatch.setattr(settings_store, "get_setting", lambda key, default=None: "not-an-int")
    assert settings_store.get_int_setting("k", 7) == 7
    for raw in ("1", "true", "YES", "on"):
        monkeypatch.setattr(settings_store, "get_setting", lambda key, default=None, raw=raw: raw)
        assert settings_store.get_bool_setting("k", False) is True
    monkeypatch.setattr(settings_store, "get_setting", lambda key, default=None: "0")
    assert settings_store.get_bool_setting("k", True) is False


# ---------------------------------------------------------------- openapi parser


def test_resolve_refs_local_and_external():
    spec = {"components": {"schemas": {"User": {"type": "object"}}}}
    node = {"$ref": "#/components/schemas/User"}
    assert resolve_refs(spec, node) == {"type": "object"}
    issues: list = []
    result = resolve_refs(spec, {"$ref": "https://elsewhere/x"}, issues)
    assert result == {}
    assert any("外部 $ref" in item for item in issues)


def test_resolve_refs_recursion_guard():
    spec = {"components": {"schemas": {"A": {"$ref": "#/components/schemas/A"}}}}
    issues: list = []
    result = resolve_refs(spec, {"$ref": "#/components/schemas/A"}, issues)
    assert result == {}
    assert any("递归过深" in item for item in issues)


def test_normalize_schema_allof_merge():
    spec = {}
    schema = {
        "allOf": [
            {"properties": {"a": {"type": "string"}}, "required": ["a"]},
            {"properties": {"b": {"type": "integer"}}, "required": ["b"]},
        ]
    }
    merged = normalize_schema(spec, schema)
    assert set(merged["properties"]) == {"a", "b"}
    assert merged["required"] == ["a", "b"]


def test_normalize_schema_oneof_recursive():
    spec = {}
    schema = {"oneOf": [{"type": "string"}, {"allOf": [{"properties": {"x": {"type": "integer"}}}]}]}
    result = normalize_schema(spec, schema)
    assert result["oneOf"][1]["properties"] == {"x": {"type": "integer"}}


# ---------------------------------------------------------------- mutation classifier


def _api(**kwargs):
    return ApiSpec(
        method="POST",
        path="/users",
        operation_id="op",
        request_body_schema=kwargs.get("request_body_schema") or {},
        params_schema=kwargs.get("params_schema") or {},
    )


def test_classify_request_missing_and_type():
    api = _api(
        request_body_schema={
            "schema": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}}
        }
    )
    assert "missing" in mutation.classify_request(api, {"body": {}}).split(",")
    assert "type" in mutation.classify_request(api, {"body": {"name": 123}}).split(",")
    assert mutation.classify_request(api, {"body": {"name": "ok"}}) == "valid"


def test_classify_request_enum_range_length_extra():
    api = _api(
        request_body_schema={
            "schema": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["on", "off"]},
                    "age": {"type": "integer", "minimum": 0, "maximum": 150},
                    "code": {"type": "string", "minLength": 3, "maxLength": 5},
                },
            }
        }
    )
    assert "enum" in mutation.classify_request(api, {"body": {"status": "maybe"}})
    assert "range" in mutation.classify_request(api, {"body": {"age": -1}})
    assert "length" in mutation.classify_request(api, {"body": {"code": "abcdefgh"}})
    assert "extra" in mutation.classify_request(api, {"body": {"unexpected": 1}})


def test_classify_request_query_and_required_header():
    api = _api(
        params_schema={
            "query.page": {"required": True, "schema": {"type": "integer"}},
            "header.X-Trace": {"required": True, "schema": {"type": "string"}},
        }
    )
    assert "missing" in mutation.classify_request(api, {"query": {}, "headers": {}})
    assert "type" in mutation.classify_request(api, {"query": {"page": "abc"}, "headers": {"X-Trace": "t"}})
    assert mutation.classify_request(api, {"query": {"page": 1}, "headers": {"X-Trace": "t"}}) == "valid"


# ---------------------------------------------------------------- backfill fingerprints


def test_backfill_rule_fingerprint_parses_titles():
    from app.core import backfill

    def point(title, category="missing"):
        return TestPoint(api_spec_id=3, title=title, category=category)

    assert backfill._rule_fingerprint(point("POST /x 正向主流程调用")) == fingerprint.rule_key(
        owner="api_spec:3", category="missing", field_loc="", field_name="", mutation="none"
    )
    missing = backfill._rule_fingerprint(point("POST /x 缺少必填字段 body.name"))
    assert missing == fingerprint.rule_key(
        owner="api_spec:3", category="missing", field_loc="body", field_name="name", mutation="missing"
    )
    typed = backfill._rule_fingerprint(point("POST /x 字段 query.page 类型错误", "type"))
    assert typed == fingerprint.rule_key(
        owner="api_spec:3", category="type", field_loc="query", field_name="page", mutation="type"
    )
    boundary = backfill._rule_fingerprint(point("POST /x 字段 body.age 大于最大值 150", "boundary"))
    assert boundary == fingerprint.rule_key(
        owner="api_spec:3",
        category="boundary",
        field_loc="body",
        field_name="age",
        mutation="boundary:大于最大值 150",
    )
    fallback = backfill._rule_fingerprint(point("自定义标题 XYZ", "business"))
    assert len(fallback) == 64
    assert fallback != fingerprint.rule_key(
        owner="api_spec:3", category="business", field_loc="", field_name="", mutation="none"
    )


# ---------------------------------------------------------------- ai config service


def test_save_prompt_missing_id_returns_none():
    db = _session()
    result = config_service.save_prompt(db, {"name": "x", "content": "y"}, prompt_id=999999)
    assert result is None
    assert db.query(PromptTemplate).count() == 0


def test_save_prompt_create_and_update():
    db = _session()
    row = config_service.save_prompt(db, {"name": "a", "version": "v1", "content": "c1"})
    assert row.id is not None
    updated = config_service.save_prompt(db, {"content": "c2"}, prompt_id=row.id)
    assert updated.content == "c2"
    assert db.query(PromptTemplate).count() == 1


# ---------------------------------------------------------------- llm client retry


def test_call_structured_retries_on_schema_error(monkeypatch):
    calls = []

    def fake_create(**kwargs):
        calls.append(kwargs)
        content = '{"cases": [42]}' if len(calls) == 1 else '{"cases": []}'
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config: client)
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, response: None)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)

    data, cache_hit = llm_client.call_structured("s", "u", LLMCaseList)
    assert data.cases == []
    assert cache_hit is False
    assert len(calls) == 2


def test_call_structured_raises_after_exhausted_retries(monkeypatch):
    def fake_create(**kwargs):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"cases": [42]}'))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config: client)
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, response: None)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)

    with pytest.raises(llm_client.LLMGenerationError):
        llm_client.call_structured("s", "u", LLMCaseList)


# ---------------------------------------------------------------- requirement helpers


def test_requirement_normalize_and_quote_ok():
    assert requirement_service._normalize("  a\n\tb  c ") == "a b c"
    assert requirement_service._quote_ok("hello world", "say hello world now")
    assert not requirement_service._quote_ok("", "x")
    assert not requirement_service._quote_ok("rewritten", "original text")


def test_requirement_fingerprint_normalized():
    fp1 = requirement_service._requirement_fp(1, "Module A", "  Title\nX ")
    fp2 = requirement_service._requirement_fp(1, "Module A", "title x")
    assert fp1 == fp2


# ---------------------------------------------------------------- exporter helpers


def test_func_name_sanitized():
    from app.models import TestCase

    case = TestCase(id=7, name='用户/登录 "special" ?')
    name = _func_name(case)
    assert name.startswith("7_")
    assert all(ch.isalnum() or ch == "_" for ch in name)


def test_safe_output_traversal_rejected(tmp_path, monkeypatch):
    import app.casegen.exporter as exporter_module

    monkeypatch.setattr(exporter_module, "STORAGE_ROOT", tmp_path / "storage")
    outside = tmp_path / "outside.py"
    with pytest.raises(ValueError):
        exporter_module._safe_output(str(outside))
    with pytest.raises(ValueError):
        exporter_module._safe_output("../../etc/passwd")
    inside = exporter_module._safe_output(str(tmp_path / "storage" / "exports" / "a.py"))
    assert inside == (tmp_path / "storage" / "exports" / "a.py").resolve()


# ---------------------------------------------------------------- schemathesis sanitize


def test_sanitize_nan_and_bytes():
    assert _sanitize(float("nan")) == "nan"
    assert _sanitize(float("inf")) == "inf"
    assert _sanitize(b"\xff\xfe") == "\ufffd\ufffd"
    assert _sanitize({"k": [1, {"n": float("nan")}]}) == {"k": [1, {"n": "nan"}]}
    assert _sanitize("plain") == "plain"
    assert _sanitize(1.5) == 1.5


def test_schemathesis_request_path_consistent_with_rule():
    from app.testpoint.schemathesis_gen import _build_schema, _case_to_request, _find_operation

    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "servers": [{"url": "https://api.example.com/v1"}],
        "paths": {
            "/users/{uid}": {
                "get": {
                    "parameters": [
                        {"name": "uid", "in": "path", "required": True, "schema": {"type": "integer"}}
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
    schema = _build_schema(spec)
    operation = _find_operation(schema, "get", "/users/{uid}")
    assert operation is not None
    from hypothesis import given, settings

    @settings(max_examples=12, derandomize=True, deadline=None)
    @given(operation.as_strategy())
    def check_path(case):
        api = ApiSpec(method="GET", path="/users/{uid}", operation_id="op")
        request = _case_to_request(case, api)
        assert request is not None
        assert request["path_template"] == "/users/{uid}"
        assert not request["path"].startswith("/v1"), "fuzz 用例路径不应包含 server 前缀"
        assert "uid" in request["path_params"]
        rendered = executor._render_path(request)
        assert rendered.startswith("/users/")
        assert not rendered.startswith("/v1/")
        assert "{" not in rendered

    check_path()


# ---------------------------------------------------------------- chunker


def test_chunker_markdown_and_split():
    from app.requirement.chunker import _split_blocks, chunk_document

    blocks = _split_blocks("short\n\n" + "word " * 300, max_chars=100)
    assert len(blocks) >= 2
    parsed = {"sections": [{"title": "H", "content": ["a", "b"]}, {"title": "", "content": [""]}]}
    chunks = chunk_document(parsed, "markdown")
    assert len(chunks) == 1
    assert chunks[0].section == "H"
    assert chunks[0].text == "H\na\nb"
    assert chunk_document({"sections": []}, "markdown") == []


def test_chunker_pdf_pages():
    from app.requirement.chunker import chunk_document

    parsed = {"pages": [{"page": 1, "text": "one"}, {"page": 2, "text": ""}]}
    chunks = chunk_document(parsed, "pdf")
    assert len(chunks) == 1
    assert chunks[0].page == 1


# ---------------------------------------------------------------- sql extractor


def test_extract_sql_basic_and_errors():
    from app.ingest.extractors import extract_sql

    sql = "CREATE TABLE IF NOT EXISTS `users` (\n  id INT NOT NULL PRIMARY KEY,\n  name VARCHAR(64) DEFAULT 'x' COMMENT '用户名',\n  age INT\n) COMMENT='user table';"
    parsed = extract_sql(sql)
    assert parsed["table_count"] == 1
    columns = {col["name"]: col for col in parsed["tables"][0]["columns"]}
    assert columns["id"]["primary_key"] is True
    assert columns["name"]["default"] == "'x'"
    assert columns["name"]["comment"] == "用户名"
    assert columns["age"]["nullable"] is True
    assert parsed["errors"] == []

    broken = extract_sql("CREATE TABLE")
    assert broken["table_count"] == 0
    assert broken["errors"]


# ---------------------------------------------------------------- U2 缓存键内容指纹（2026-12-02 审计确认）


def test_casegen_llm_cache_key_tracks_point_content(monkeypatch):
    """测试点内容变化（同 id）必须导致新的缓存键，否则命中旧内容的用例缓存。"""
    from app.casegen import generator
    from app.models import TestPoint as TP

    captured: list[str] = []

    def fake_call(system, user, schema, *, spec_hash, operation_id, **kwargs):
        captured.append(operation_id)
        return LLMCaseList(cases=[]), None

    monkeypatch.setattr(generator, "call_structured", fake_call)
    db = _session()
    api = ApiSpec(method="GET", path="/x", operation_id="getX", spec_hash="spec-1", document_id=1)
    point = TP(api_spec_id=None, title="点A", description="描述A", source="llm", review_status="draft")
    db.add(api)
    db.add(point)
    db.commit()

    generator.generate_for_point(point, api)
    point.description = "描述B（需求依据已更新）"
    db.commit()
    generator.generate_for_point(point, api)

    assert len(captured) == 2
    assert captured[0] != captured[1]
    # 内容不变时键稳定
    generator.generate_for_point(point, api)
    assert captured[2] == captured[1]


def test_llm_semantic_cache_key_tracks_prompt_content(monkeypatch):
    """规则/fuzz 点集合变化时必须导致新的缓存键。"""
    from app.testpoint import llm_semantic

    captured: list[str] = []

    def fake_call(system, user, schema, *, spec_hash, operation_id, **kwargs):
        captured.append(operation_id)
        return llm_semantic.LLMPointList(points=[]), None

    monkeypatch.setattr(llm_semantic, "call_structured", fake_call)
    api = ApiSpec(method="GET", path="/x", operation_id="getX", spec_hash="spec-1")

    llm_semantic.generate_points(api, [{"title": "规则点1"}])
    llm_semantic.generate_points(api, [{"title": "规则点2（另一条）"}])

    assert len(captured) == 2
    assert captured[0] != captured[1]


def test_requirement_testpoint_cache_key_tracks_content(monkeypatch):
    """需求/规则内容更新（同 id）必须导致新的需求测试点缓存键。"""
    from app.models import Requirement
    from app.schemas import RequirementPointList
    from app.testpoint import requirement_rules

    captured: list[str] = []

    def fake_call(system, user, schema, *, spec_hash, operation_id, **kwargs):
        captured.append(operation_id)
        return RequirementPointList(points=[]), None

    monkeypatch.setattr(requirement_rules, "call_structured", fake_call)
    db = _session()
    requirement = Requirement(document_id=1, title="需求A", description="描述A", fingerprint="fp-rtp")
    db.add(requirement)
    db.commit()

    requirement_rules._llm_points(requirement, [])
    requirement.description = "描述B（依据已更新）"
    db.commit()
    requirement_rules._llm_points(requirement, [])

    assert len(captured) == 2
    assert captured[0] != captured[1]
    assert captured[1].endswith(f":{requirement.id}")


def test_requirement_review_cache_key_tracks_content(monkeypatch):
    """需求内容更新（同 id）必须导致新的 AI 评审缓存键。"""
    from app.models import Requirement
    from app.requirement import service as requirement_service
    from app.schemas import RequirementReviewResult

    captured: list[str] = []

    def fake_call(system, user, schema, *, spec_hash, operation_id, **kwargs):
        captured.append(operation_id)
        return RequirementReviewResult(findings=[]), None

    monkeypatch.setattr(requirement_service.llm_client, "call_structured", fake_call)
    db = _session()
    requirement = Requirement(document_id=1, title="需求A", description="描述A", fingerprint="fp-rv")
    db.add(requirement)
    db.commit()

    requirement_service.review_requirement(db, requirement.id)
    requirement.description = "描述B（依据已更新）"
    db.commit()
    requirement_service.review_requirement(db, requirement.id)

    assert len(captured) == 2
    assert captured[0] != captured[1]
    assert captured[1].endswith(f":{requirement.id}")


def test_extract_sql_mysqldump_style():
    from app.ingest.extractors import extract_sql

    sql = """
CREATE TABLE `user_account` (
  `id` INT NOT NULL PRIMARY KEY,
  `name` VARCHAR(64) DEFAULT 'x' COMMENT 'display,name',
  `age` INT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
CREATE TABLE `t2` (
  `a` INT,
  `b` VARCHAR(10)
) ENGINE=InnoDB;
"""
    parsed = extract_sql(sql)
    assert parsed["table_count"] == 2
    assert [t["name"] for t in parsed["tables"]] == ["user_account", "t2"]

    t1 = parsed["tables"][0]
    assert len(t1["columns"]) == 3
    # 引号内的逗号不应当成列分隔：comment 完整保留
    assert t1["columns"][1]["comment"] == "display,name"
    assert t1["constraints"] == []

    t2 = parsed["tables"][1]
    assert len(t2["columns"]) == 2
