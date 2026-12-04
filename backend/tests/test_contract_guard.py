"""docs/plans/17 阶段二：API 用例生成前的接口契约校验 · 纯函数与生成钩子回归。"""
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen import generator
from app.casegen.contract_guard import validate_case
from app.core.db import Base
from app.models import ApiSpec, TestPoint
from app.schemas import Assertion, LLMCaseList, RequestSpec, TestCaseModel


def _api(**overrides):
    api = SimpleNamespace(
        method="post",
        path="/v1/users/{id}",
        params_schema={
            "path.id": {"required": True, "schema": {"type": "string"}},
            "query.page": {"required": True, "schema": {"type": "integer"}},
        },
        request_body_schema={
            "required": True,
            "schema": {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string"}},
            },
        },
        responses={
            "200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}},
            "400": {"schema": {}},
        },
        response_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
        security={},
    )
    for key, value in overrides.items():
        setattr(api, key, value)
    return api


def _req(**overrides):
    request = {
        "method": "POST",
        "path": "/v1/users/{id}",
        "path_params": {"id": {"value": "u1"}},
        "headers": {},
        "query": {"page": 1},
        "body": {"name": "张三"},
    }
    request.update(overrides)
    return request


def test_conforming_case_passes():
    assert validate_case(_api(), _req(), [{"type": "status_code", "expect": 200}]) == []


def test_method_mismatch_flagged():
    issues = validate_case(_api(), _req(method="PUT"), [{"type": "status_code", "expect": 200}])
    assert any("PUT" in issue and "POST" in issue for issue in issues)


def test_wrong_path_flagged():
    issues = validate_case(_api(), _req(path="/v2/users/1"), [{"type": "status_code", "expect": 200}])
    assert any("路径" in issue for issue in issues)


def test_rendered_path_with_params_accepted():
    assert validate_case(_api(), _req(path="/v1/users/u1"), [{"type": "status_code", "expect": 200}]) == []


def test_missing_path_param_flagged():
    issues = validate_case(_api(), _req(path_params={}), [{"type": "status_code", "expect": 200}])
    assert any("路径参数" in issue and "id" in issue for issue in issues)


def test_required_query_missing_flagged_on_positive():
    issues = validate_case(_api(), _req(query={}), [{"type": "status_code", "expect": 200}])
    assert any("page" in issue for issue in issues)


def test_required_query_omission_allowed_on_negative():
    # 负向用例（断言 4xx）有意省略必填字段以验证校验，不误报
    assert validate_case(_api(), _req(query={}), [{"type": "status_code", "expect": 400}]) == []


def test_required_body_field_missing_flagged_on_positive():
    issues = validate_case(_api(), _req(body={}), [{"type": "status_code", "expect": 200}])
    assert any("name" in issue for issue in issues)


def test_empty_assertions_flagged():
    issues = validate_case(_api(), _req(), [])
    assert any("断言" in issue for issue in issues)


def test_status_code_outside_contract_flagged():
    issues = validate_case(_api(), _req(), [{"type": "status_code", "expect": 500}])
    assert any("500" in issue for issue in issues)


def test_declared_status_codes_accepted():
    assert validate_case(_api(), _req(), [{"type": "status_code", "expect": [200, 400]}]) == []


def test_business_convention_200_accepted():
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}]})
    issues = validate_case(
        api,
        _req(),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "PAY_1001"},
        ],
    )
    assert issues == []


def test_business_code_negative_exempts_required_fields():
    # 业务码负向（HTTP 200 + $.code）：有意省略必填字段触发业务校验，不误报必填缺失
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}]})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "PAY_1001"},
        ],
    )
    assert issues == []


def test_status_not_in_is_valid_assertion():
    assert validate_case(_api(), _req(), [{"type": "status_not_in", "expect": 500}]) == []


# ---------------------------------------------------------------- P1-01：业务码负向判定边界


def test_business_success_code_does_not_exempt_required_fields():
    # 正向用例断言 $.code == "0"（成功业务码）但缺少必填字段 → 必须报告契约不合规
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}], "business_code_field": "code"})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "0"},
        ],
    )
    assert any("name" in issue for issue in issues)


def test_undocumented_business_code_gets_no_exemption():
    # 断言未在接口文档定义的错误码 → 不得自动获得负向豁免
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}]})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "PAY_9999"},
        ],
    )
    assert any("name" in issue for issue in issues)


def test_documented_business_error_code_exempts_required_fields():
    # 负向用例断言文档定义的业务错误码 → 有意省略必填字段，不误报
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}]})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "PAY_1001"},
        ],
    )
    assert issues == []


def test_documented_common_error_code_exempts_required_fields():
    api = _api(security={"common_error_code": "SYS_1001"})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.code", "expect": "SYS_1001"},
        ],
    )
    assert issues == []


def test_jsonpath_on_other_field_never_marks_negative():
    # 非业务码字段的 jsonpath 断言（如 $.ok）不得触发负向豁免
    api = _api(security={"business_error_codes": [{"code": "PAY_1001"}]})
    issues = validate_case(
        api,
        _req(body={}),
        [
            {"type": "status_code", "expect": 200},
            {"type": "jsonpath", "path": "$.ok", "expect": True},
        ],
    )
    assert any("name" in issue for issue in issues)


# ---------------------------------------------------------------- 生成钩子集成


def test_generator_marks_contract_violations_needs_review(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    api = ApiSpec(
        method="post",
        path="/v1/users/{id}",
        operation_id="createUser",
        spec_hash="s2",
        document_id=1,
        params_schema={"path.id": {"required": True, "schema": {"type": "string"}}},
        request_body_schema={
            "required": True,
            "schema": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
        },
        responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
    )
    point = TestPoint(api_spec_id=1, title="创建用户", description="创建", source="llm", review_status="draft")
    db.add(api)
    db.add(point)
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        case = TestCaseModel(
            name="创建用户（幻觉：方法/路径/必填全错）",
            request=RequestSpec(method="PUT", path="/v1/users"),
            assertions=[Assertion(type="status_code", expect=200)],
        )
        return LLMCaseList(cases=[case]), None

    monkeypatch.setattr(generator, "call_structured", fake_call)
    rows = generator.generate_for_point(point, api)
    assert rows[0]["status"] == "needs_review"
    assert rows[0]["review_reason"] == "contract_unverified"
    issues = rows[0]["quality_issues"]
    assert any("PUT" in issue for issue in issues)
    assert any("路径" in issue for issue in issues)
    assert any("id" in issue for issue in issues)
    assert any("name" in issue for issue in issues)


def test_generator_accepts_contract_conforming_llm_case(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    api = ApiSpec(
        method="post",
        path="/v1/users/{id}",
        operation_id="createUser",
        spec_hash="s3",
        document_id=1,
        params_schema={"path.id": {"required": True, "schema": {"type": "string"}}},
        request_body_schema={
            "required": True,
            "schema": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}}},
        },
        responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
    )
    point = TestPoint(api_spec_id=1, title="创建用户", description="创建", source="llm", review_status="draft")
    db.add(api)
    db.add(point)
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        case = TestCaseModel(
            name="创建用户成功",
            request=RequestSpec(
                method="POST",
                path="/v1/users/{id}",
                path_params={"id": {"value": "u1"}},
                body={"name": "张三"},
            ),
            assertions=[Assertion(type="status_code", expect=200)],
        )
        return LLMCaseList(cases=[case]), None

    monkeypatch.setattr(generator, "call_structured", fake_call)
    rows = generator.generate_for_point(point, api)
    assert rows[0]["status"] == "draft"
