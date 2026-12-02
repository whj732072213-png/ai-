"""解析层硬化回归：结构非法 OpenAPI 降级、深嵌套不截断、allOf 属性合并。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.parsers.openapi import extract_api_specs, normalize_schema, parse_document, resolve_refs


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_extract_specs_survives_invalid_param_structures():
    spec = {
        "openapi": "3.0.0",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/bad": {
                "get": {
                    "operationId": "badGet",
                    # 参数里混入非对象元素（list / 无 name 的 dict），此前会 AttributeError
                    "parameters": [
                        {"name": "a", "in": "query", "schema": {"type": "string"}},
                        ["not", "a", "dict"],
                        {"x": "y"},
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/good": {
                "get": {"operationId": "goodGet", "responses": {"200": {"description": "ok"}}},
            },
        },
    }
    results = extract_api_specs(spec)
    assert len(results) == 2
    bad = next(r for r in results if r["path"] == "/bad")
    assert "query.a" in bad["params_schema"]
    assert len(bad["params_schema"]) == 1


def test_parse_document_survives_broken_param_structure():
    raw = """openapi: 3.0.0
info: {title: t, version: '1'}
paths:
  /x:
    get:
      operationId: xGet
      parameters: {bad: structure}
      responses:
        '200': {description: ok}
"""
    from app.models import ApiSpec

    db = _session()
    document, created = parse_document(db, "broken.yaml", raw, project_id=1)
    assert created is False  # False = 新建成功
    assert document.diagnosis_report is not None
    # 参数结构非法 → 参数被跳过、接口仍保留（降级不 500）
    specs = db.query(ApiSpec).filter(ApiSpec.document_id == document.id).all()
    assert len(specs) == 1
    assert specs[0].params_schema == {}


def test_parse_document_catches_extract_crash(monkeypatch):
    from app.parsers import openapi as openapi_mod

    monkeypatch.setattr(
        openapi_mod,
        "extract_api_specs",
        lambda spec: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    raw = "openapi: 3.0.0\ninfo: {title: t, version: '1'}\npaths: {}\n"
    db = _session()
    document, created = parse_document(db, "crash.yaml", raw, project_id=1)
    assert created is False
    warnings = document.diagnosis_report.get("warnings") or []
    assert any("接口解析失败" in item for item in warnings)


def test_resolve_refs_deep_nesting_not_truncated():
    spec = {"components": {"schemas": {}}}
    node = {"type": "string"}
    for _ in range(20):
        node = {"properties": {"nested": node}}
    issues: list[str] = []
    resolved = resolve_refs(spec, node, issues)
    cursor = resolved
    for _ in range(20):
        assert isinstance(cursor, dict)
        cursor = cursor["properties"]["nested"]
    assert cursor == {"type": "string"}
    assert issues == []


def test_resolve_refs_circular_ref_still_guarded():
    spec = {
        "components": {
            "schemas": {
                "A": {"$ref": "#/components/schemas/B"},
                "B": {"$ref": "#/components/schemas/A"},
            }
        }
    }
    issues: list[str] = []
    out = resolve_refs(spec, {"$ref": "#/components/schemas/A"}, issues)
    assert out == {}
    assert any("递归过深" in item for item in issues)


def test_normalize_schema_allof_merges_own_properties():
    spec: dict = {}
    schema = {
        "allOf": [
            {"type": "object", "properties": {"a": {"type": "string"}}},
            {"properties": {"b": {"type": "string"}}, "required": ["b"]},
        ],
        "properties": {"c": {"type": "string"}},
    }
    out = normalize_schema(spec, schema)
    assert set(out["properties"]) == {"a", "b", "c"}
    assert out["required"] == ["b"]
    assert out["type"] == "object"
