import httpx

from app.runner.executor import _check, _extract, _prepare_headers
from app.schemas import TestCaseModel


def test_extract():
    assert _extract({"a": {"b": [{"c": 1}]}}, "$.a.b[0].c") == 1
    assert _extract({"a": 1}, "a") == 1
    assert _extract({"a": 1}, "$.x") is None


def test_check_status():
    response = httpx.Response(200, json={"code": 0})
    assert _check({"type": "status_code", "expect": [200, 201]}, response)[0]
    assert not _check({"type": "status_code", "expect": 400}, response)[0]


def test_check_status_not_in():
    response = httpx.Response(422, json={})
    assert _check({"type": "status_not_in", "expect": [500, 502]}, response)[0]
    assert not _check({"type": "status_not_in", "expect": [422]}, response)[0]


def test_check_jsonpath():
    response = httpx.Response(200, json={"code": 0})
    assert _check({"type": "jsonpath", "path": "$.code", "expect": 0}, response)[0]
    assert not _check({"type": "jsonpath", "path": "$.code", "expect": 1}, response)[0]


def test_prepare_headers_token():
    assert _prepare_headers({"Authorization": "Bearer {{token}}"}, "abc")["Authorization"] == "Bearer abc"
    assert _prepare_headers({}, "abc")["Authorization"] == "Bearer abc"
    assert "Authorization" not in _prepare_headers({}, "")


def test_prepare_headers_empty_token_template_dropped():
    # V1.0.0 收尾修复：token 未配置时 "Bearer {{token}}" 替换后不得产生非法头值 "Bearer "
    assert "Authorization" not in _prepare_headers({"Authorization": "Bearer {{token}}"}, "")
    assert "Authorization" not in _prepare_headers({"authorization": "Bearer {{token}}"}, "")
    assert _prepare_headers({"X-Trace": "t1", "Authorization": "Bearer {{token}}"}, "") == {"X-Trace": "t1"}
    assert _prepare_headers({"Authorization": "Bearer {{token}}"}, "tok2")["Authorization"] == "Bearer tok2"


def test_case_model_validation():
    model = TestCaseModel.model_validate(
        {
            "name": "x",
            "level": "P1",
            "type": "positive",
            "request": {"method": "GET", "path": "/x"},
            "assertions": [{"type": "status_code", "expect": 200}],
        }
    )
    assert model.request.path == "/x"
    assert model.assertions[0].type == "status_code"


def test_check_status_not_in_bad_expect_raises_config_error():
    import pytest

    from app.runner.executor import AssertionConfigError

    response = httpx.Response(200, json={})
    with pytest.raises(AssertionConfigError):
        _check({"type": "status_not_in", "expect": 500}, response)


def test_check_jsonpath_missing_path_is_failure_not_null_pass():
    response = httpx.Response(200, json={"a": 1})
    ok, message = _check({"type": "jsonpath", "path": "$.missing", "expect": None}, response)
    assert not ok
    assert "未命中" in message


def test_check_jsonpath_null_value_equals_null_expect():
    response = httpx.Response(200, json={"a": None})
    ok, _ = _check({"type": "jsonpath", "path": "$.a", "expect": None}, response)
    assert ok
