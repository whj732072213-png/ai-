"""债务清零轮回归（39 号自测报告缺陷）：

- DEF-022：接口语义测试点 / 接口用例的 LLM 调用必须携带 task_type（point_gen/case_gen），
  否则调用日志 task_type 为空、成本/筛选口径失真。
- DEF-023：规则路径合成的路径参数占位值（如整数默认 1）无真实样本，直接审核执行会
  稳定 404 假失败——含 path_params 的用例标 needs_review（path_param_placeholder）。
"""
from types import SimpleNamespace

import app.models  # noqa: F401
from app.casegen import generator
from app.schemas import LLMCaseList
from app.testpoint import llm_semantic


def _api():
    return SimpleNamespace(
        id=1,
        method="get",
        path="/api/documents/{id}",
        summary="文档详情",
        params_schema={"path.id": {"required": True, "schema": {"type": "integer"}}},
        request_body_schema={},
        responses={"200": {"schema": {}}},
        response_schema={},
        security={},
        auth_required=False,
        spec_hash="h",
        operation_id="get:doc",
    )


def _point(**overrides):
    fields = dict(
        id=99,
        title="GET /api/documents/{id} 详情",
        description="查询文档详情",
        priority="P1",
        category="business",
        source="rule",
        sources=["rule"],
        review_status="draft",
        api_spec_id=1,
        project_id=None,
        requirement_id=None,
        module_name="",
        prompt_version=None,
        extra={
            "request": {
                "method": "GET",
                "path": "/api/documents/1",
                "path_params": {"id": {"value": 1}},
                "headers": {},
                "query": {},
                "body": None,
            },
            "assertions": [{"type": "status_code", "expect": [200], "path": None}],
        },
    )
    fields.update(overrides)
    return SimpleNamespace(**fields)


# ---------------------------------------------------------------- DEF-022


def test_semantic_points_call_carries_task_type(monkeypatch):
    captured = {}

    def fake(system, user, schema, **kwargs):
        captured["task_type"] = kwargs.get("task_type")
        return (SimpleNamespace(points=[]), False)

    monkeypatch.setattr(llm_semantic, "call_structured", fake)
    points, status = llm_semantic.generate_points(_api(), [])
    assert points == [] and status["status"] == "ok"
    assert captured["task_type"] == "point_gen"


def test_llm_case_call_carries_task_type(monkeypatch):
    captured = {}

    def fake(system, user, schema, **kwargs):
        captured["task_type"] = kwargs.get("task_type")
        return (LLMCaseList(cases=[]), False)

    monkeypatch.setattr(generator, "call_structured", fake)
    point = _point(extra={"request": None, "assertions": []}, source="llm")
    rows = generator.generate_for_point(point, _api(), use_llm=True)
    assert rows == []
    assert captured["task_type"] == "case_gen"


# ---------------------------------------------------------------- DEF-023


def test_structured_point_with_path_params_marks_needs_review():
    rows = generator.generate_for_point(_point(), _api(), use_llm=False)
    assert rows and rows[0]["status"] == "needs_review"
    assert rows[0]["review_reason"] == "path_param_placeholder"


def test_structured_point_without_path_params_stays_draft():
    point = _point(
        extra={
            "request": {
                "method": "GET",
                "path": "/api/documents",
                "path_params": {},
                "headers": {},
                "query": {},
                "body": None,
            },
            "assertions": [{"type": "status_code", "expect": [200], "path": None}],
        }
    )
    rows = generator.generate_for_point(point, _api(), use_llm=False)
    assert rows and rows[0]["status"] == "draft"
    assert rows[0]["review_reason"] is None
