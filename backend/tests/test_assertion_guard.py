"""C1 接口断言字段白名单 + 业务错误码断言点 · 单测与生成钩子回归。"""
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen import generator
from app.casegen.assertion_guard import business_code_field, declared_fields, normalize_jsonpath, validate_assertions
from app.core.db import Base
from app.models import ApiSpec, TestPoint
from app.schemas import Assertion, LLMCaseList, RequestSpec, TestCaseModel
from app.testpoint import rules


def _api(responses=None, response_schema=None, security=None):
    return SimpleNamespace(
        responses=responses or {}, response_schema=response_schema or {}, security=security or {}
    )


def test_normalize_jsonpath_folds_indexes():
    assert normalize_jsonpath("$.code") == "code"
    assert normalize_jsonpath("$.rows[0].name") == "rows.name"
    assert normalize_jsonpath("$[*].data.name") == "data.name"
    assert normalize_jsonpath(None) == ""


def test_declared_fields_from_response_schema():
    api = _api(
        responses={
            "200": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "total": {"type": "integer"},
                        "rows": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {"name": {"type": "string"}},
                            },
                        },
                        "data": {"type": "object", "properties": {"status": {"type": "string"}}},
                    },
                }
            }
        }
    )
    fields = declared_fields(api)
    assert {"total", "rows", "rows.name", "data", "data.status"} <= fields


def test_business_code_field_convention():
    assert business_code_field(_api(security={"common_error_code": "SYS_1001"})) == "code"
    assert business_code_field(_api(security={"business_error_codes": [{"code": "PAY_2002"}]})) == "code"
    assert business_code_field(_api(security={"business_code_field": "errCode"})) == "errCode"
    assert business_code_field(_api()) is None


def test_validate_declared_and_undeclared_fields():
    api = _api(
        responses={"200": {"schema": {"properties": {"total": {"type": "integer"}}}}},
        security={"common_error_code": "SYS_1001"},
    )
    ok = validate_assertions(
        api,
        [
            {"type": "jsonpath", "expect": 10, "path": "$.total"},
            {"type": "jsonpath", "expect": "SYS_1001", "path": "$.code"},
            {"type": "status_code", "expect": [200], "path": None},
        ],
    )
    assert ok == []
    issues = validate_assertions(api, [{"type": "jsonpath", "expect": 1, "path": "$.totalCount"}])
    assert len(issues) == 1 and "totalCount" in issues[0]


def test_rules_generate_business_error_points():
    api = SimpleNamespace(
        id=1,
        method="post",
        path="/v1/pay",
        param_styles={},
        params_schema={},
        request_body_schema={},
        auth_required=False,
        responses={"200": {"schema": {}}},
        security={
            "business_error_codes": [
                {"code": "PAY_1001", "message": "余额不足"},
                {"code": "PAY_1002", "message": "重复提交"},
            ]
        },
    )
    points = rules.generate_points(api)
    business = [point for point in points if point["category"] == "business_error"]
    assert len(business) == 2
    for point in business:
        assertions = point["extra"]["assertions"]
        assert assertions[0]["type"] == "status_code" and assertions[0]["expect"] == [200]
        assert assertions[1]["type"] == "jsonpath" and assertions[1]["path"] == "$.code"
        assert point["review_status"] == "draft"
    codes = {
        assertion["expect"]
        for point in business
        for assertion in point["extra"]["assertions"]
        if assertion["type"] == "jsonpath"
    }
    assert codes == {"PAY_1001", "PAY_1002"}


def _casegen_env(monkeypatch, path, expect):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    api = ApiSpec(
        method="get",
        path="/v1/list",
        operation_id="list",
        spec_hash="s1",
        document_id=1,
        responses={"200": {"schema": {"type": "object", "properties": {"total": {"type": "integer"}}}}},
    )
    point = TestPoint(api_spec_id=1, title="查询列表", description="查询", source="llm", review_status="draft")
    db.add(api)
    db.add(point)
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        case = TestCaseModel(
            name="查询列表",
            request=RequestSpec(method="GET", path="/v1/list"),
            assertions=[Assertion(type="jsonpath", expect=expect, path=path)],
        )
        return LLMCaseList(cases=[case]), None

    monkeypatch.setattr(generator, "call_structured", fake_call)
    return point, api


def test_generator_marks_undeclared_assertion_field(monkeypatch):
    point, api = _casegen_env(monkeypatch, "$.totalCount", 10)
    rows = generator.generate_for_point(point, api)
    assert rows[0]["status"] == "needs_review"
    assert rows[0]["review_reason"] == "assertion_field_unverified"
    assert any("totalCount" in issue for issue in rows[0]["quality_issues"])


def test_generator_accepts_declared_assertion_field(monkeypatch):
    point, api = _casegen_env(monkeypatch, "$.total", 10)
    rows = generator.generate_for_point(point, api)
    assert rows[0]["status"] == "draft"
