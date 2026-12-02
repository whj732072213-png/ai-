import json

from app.core.cache import sha256
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.fingerprint import llm_key
from app.core.prompt import get_prompt_version, semantic_prompt
from app.models import ApiSpec
from app.schemas import LLMPointList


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


def _summarize(base_points: list[dict]) -> str:
    titles = [point.get("title", "") for point in base_points if point.get("title")]
    return "\n".join(f"- {title}" for title in titles[:80]) or "无"


def _needs_review_point(api: ApiSpec) -> dict:
    title = f"{api.method.upper()} {api.path} LLM 输出校验失败"
    return {
        "api_spec_id": api.id,
        "title": title,
        "description": "LLM 返回内容未通过结构校验，需人工复核业务测试点。",
        "source": "llm",
        "sources": ["llm"],
        "priority": "P2",
        "category": "business",
        "review_status": "needs_review",
        "review_reason": "schema_invalid",
        "prompt_version": get_prompt_version(),
        "extra": {"request": None, "assertions": []},
        "fingerprint": llm_key(owner=f"api_spec:{api.id}", category="business", title=title),
    }


def generate_points(api: ApiSpec, base_points: list[dict]) -> tuple[list[dict], dict]:
    system, user = semantic_prompt(
        json.dumps(_spec_payload(api), ensure_ascii=False),
        _summarize(base_points),
    )
    # 缓存键必须含 prompt 内容指纹：规则/fuzz 基础点集合变化后不得命中旧缓存
    content_fp = sha256(user)[:12]
    try:
        result, _ = call_structured(
            system,
            user,
            LLMPointList,
            spec_hash=api.spec_hash,
            operation_id=f"{api.operation_id}:{content_fp}",
        )
    except LLMUnavailableError as exc:
        return [], {"status": "unavailable", "error": str(exc)[:200]}
    except LLMGenerationError as exc:
        return [], {"status": "error", "error": str(exc)[:200]}

    label = f"{api.method.upper()} {api.path}"
    owner = f"api_spec:{api.id}"
    points = []
    for item in result.points:
        priority = item.priority if item.priority in {"P0", "P2"} else "P2"
        title = f"{label} {item.title}"
        points.append(
            {
                "api_spec_id": api.id,
                "title": title,
                "description": item.description,
                "source": "llm",
                "sources": ["llm"],
                "priority": priority,
                "category": item.category or "business",
                "review_status": "draft",
                "review_reason": None,
                "prompt_version": get_prompt_version(),
                "extra": {"request": None, "assertions": []},
                "fingerprint": llm_key(owner=owner, category=item.category or "business", title=title),
            }
        )
    return points, {"status": "ok", "error": ""}
