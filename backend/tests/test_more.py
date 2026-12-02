from types import SimpleNamespace

import pytest

from app.casegen.generator import generate_for_point
from app.core.config import settings
from app.core.llm_client import LLMUnavailableError, call_structured
from app.schemas import LLMPointList


def test_llm_unavailable_without_key(monkeypatch):
    import app.core.llm_client as llm_client

    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(
        llm_client,
        "_resolve_config",
        lambda: {
            "api_key": "",
            "base_url": settings.llm_base_url,
            "model": settings.llm_model,
            "temperature": settings.llm_temperature,
        },
    )
    with pytest.raises(LLMUnavailableError):
        llm_client.call_structured("system", "user", LLMPointList, spec_hash="no-key-hash", operation_id="no-key-op")


def test_needs_review_point_short_circuits():
    point = SimpleNamespace(
        id=1,
        title="t",
        priority="P2",
        category="business",
        review_status="needs_review",
        review_reason="insufficient_info",
        source="llm",
        prompt_version="v1",
        extra={},
        project_id=None,
        requirement_id=None,
        module_name="",
    )
    rows = generate_for_point(point, SimpleNamespace(), use_llm=True)
    assert rows[0]["status"] == "needs_review"
    assert rows[0]["review_reason"] == "insufficient_info"


def test_invalid_structured_request_becomes_needs_review():
    point = SimpleNamespace(
        id=2,
        title="t",
        priority="P1",
        category="positive",
        review_status="draft",
        review_reason=None,
        source="rule",
        prompt_version="",
        extra={"request": {"method": "GET"}, "assertions": []},
        project_id=None,
        requirement_id=None,
        module_name="",
    )
    rows = generate_for_point(point, SimpleNamespace(), use_llm=True)
    assert rows[0]["status"] == "needs_review"
    assert rows[0]["review_reason"] == "schema_invalid"


def test_structured_case_inherits_ownership():
    point = SimpleNamespace(
        id=3,
        title="t",
        priority="P1",
        category="positive",
        review_status="draft",
        review_reason=None,
        source="rule",
        prompt_version="",
        extra={
            "request": {"method": "GET", "path": "/x"},
            "assertions": [{"type": "status_code", "expect": 200}],
        },
        project_id=7,
        requirement_id=9,
        module_name="员工管理",
    )
    rows = generate_for_point(point, SimpleNamespace(), use_llm=True)
    assert rows[0]["project_id"] == 7
    assert rows[0]["requirement_id"] == 9
    assert rows[0]["module_name"] == "员工管理"
