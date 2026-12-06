import json

from pydantic import ValidationError

from app.casegen import assertion_guard, contract_guard
from app.core import fingerprint
from app.core.cache import sha256
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import case_prompt, get_prompt_version
from app.models import ApiSpec, TestPoint
from app.schemas import LLMCaseList, TestCaseModel


def _spec_payload(api: ApiSpec) -> dict:
    return {
        "method": api.method,
        "path": api.path,
        "summary": api.summary,
        "parameters": api.params_schema,
        "request_body": api.request_body_schema,
        "responses": api.response_schema,
        "auth_required": api.auth_required,
    }


def _to_row(point: TestPoint, model: TestCaseModel, status: str) -> dict:
    name = model.name or point.title
    return {
        "test_point_id": point.id,
        "name": name,
        "request": model.request.model_dump(),
        "assertions": [assertion.model_dump() for assertion in model.assertions],
        "level": model.level,
        "status": status,
        "review_reason": None,
        "prompt_version": point.prompt_version or get_prompt_version(),
        "source_ref": point.source,
        "project_id": point.project_id,
        "requirement_id": point.requirement_id,
        "module_name": point.module_name or "",
        "fingerprint": fingerprint.build(
            {"kind": "case", "point": point.id, "name": fingerprint.normalize_title(name), "level": model.level}
        ),
    }


def _needs_review_case(point: TestPoint, reason: str = "schema_invalid") -> dict:
    """非接口/历史调用保留的占位行；接口点不再生成 0 请求 0 断言空壳。"""
    return {
        "test_point_id": point.id,
        "name": point.title,
        "request": {},
        "assertions": [],
        "level": point.priority,
        "status": "needs_review",
        "review_reason": reason,
        "prompt_version": point.prompt_version or get_prompt_version(),
        "source_ref": point.source,
        "project_id": point.project_id,
        "requirement_id": point.requirement_id,
        "module_name": point.module_name or "",
        "fingerprint": fingerprint.build(
            {"kind": "case", "point": point.id, "name": fingerprint.normalize_title(point.title), "level": point.priority}
        ),
    }


def _from_structured_point(point: TestPoint) -> list[dict]:
    extra = point.extra or {}
    payload = {
        "name": point.title,
        "level": point.priority,
        "type": point.category,
        "request": extra.get("request"),
        "assertions": extra.get("assertions") or [],
        "preconditions": [],
    }
    try:
        model = TestCaseModel.model_validate(payload)
    except ValidationError:
        return [] if getattr(point, "api_spec_id", None) else [_needs_review_case(point)]
    return [_to_row(point, model, "draft")]


def _from_llm_point(point: TestPoint, api: ApiSpec, status_out: dict | None = None) -> list[dict]:
    system, user = case_prompt(
        json.dumps(_spec_payload(api), ensure_ascii=False),
        f"{point.title}\n{point.description}",
    )
    # 缓存键必须含 prompt 内容指纹：同 id 测试点内容更新后不得命中旧缓存
    content_fp = sha256(user)[:12]
    try:
        result, _ = call_structured(
            system,
            user,
            LLMCaseList,
            spec_hash=api.spec_hash,
            operation_id=f"{api.operation_id}:case:{content_fp}:{point.id}",
        )
    except LLMUnavailableError as exc:
        if status_out is not None:
            status_out.update({"called": True, "status": "unavailable", "error": str(exc)[:200]})
        return []
    except LLMGenerationError as exc:
        if status_out is not None:
            status_out.update({"called": True, "status": "error", "error": str(exc)[:200]})
        return [] if getattr(point, "api_spec_id", None) else [_needs_review_case(point)]
    if status_out is not None:
        status_out.update({"called": True, "status": "ok", "error": ""})

    rows: list[dict] = []
    for case in result.cases:
        try:
            model = TestCaseModel.model_validate(case.model_dump())
        except ValidationError:
            continue
        row = _to_row(point, model, "draft")
        # C1 断言字段白名单：未声明字段 → needs_review + 质量问题（不静默丢弃）
        field_issues = assertion_guard.validate_assertions(api, row.get("assertions"))
        # docs/plans/17 阶段二：接口契约校验（方法/路径/路径参数/必填字段/状态码/空断言）
        contract_issues = contract_guard.validate_case(api, row.get("request"), row.get("assertions"))
        issues = list(dict.fromkeys(contract_issues + field_issues))
        if issues:
            row["status"] = "needs_review"
            row["review_reason"] = (
                "contract_unverified" if contract_issues else "assertion_field_unverified"
            )
            row["quality_issues"] = issues
        rows.append(row)
    if rows:
        return rows
    return [] if getattr(point, "api_spec_id", None) else [_needs_review_case(point)]


def generate_for_point(
    point: TestPoint, api: ApiSpec, *, use_llm: bool = True, status_out: dict | None = None
) -> list[dict]:
    if status_out is not None:
        status_out.update({"called": False, "status": "skipped", "error": ""})
    if point.review_status == "rejected":
        return []
    if point.review_status == "needs_review":
        # 接口点信息不足时不生成 0 请求/0 断言的空壳用例；由任务统计 skipped 提示先补点。
        if getattr(point, "api_spec_id", None):
            return []
        return [_needs_review_case(point, point.review_reason or "insufficient_info")]
    if (point.extra or {}).get("request") is not None:
        return _from_structured_point(point)
    if not use_llm:
        return []
    return _from_llm_point(point, api, status_out=status_out)
