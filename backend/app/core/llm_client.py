import logging
import time
from typing import Type, TypeVar

from openai import OpenAI
from pydantic import BaseModel, ValidationError

from app.core import jobs as job_governance
from app.core.cache import build_llm_cache_key, get_cached, invalidate_cached, set_cached, sha256
from app.core.config import settings
from app.core.db import SessionLocal
from app.models import AIModelConfig, LlmCallLog

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

RETRY_BACKOFF_SECONDS = 1.0


class LLMUnavailableError(RuntimeError):
    pass


class LLMGenerationError(RuntimeError):
    def __init__(self, message: str, last_error: Exception | None = None):
        super().__init__(message)
        self.last_error = last_error


def _scrub(text: str, secret: str) -> str:
    """任何对外/入日志的文本都不得包含 API Key 明文。"""
    if not secret:
        return text
    return text.replace(secret, "***")


def _is_retryable(exc: Exception) -> bool:
    """4xx（鉴权/参数错误）重试无意义；429 与 5xx 及网络异常可重试。"""
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status == 429 or status >= 500
    return True


def _resolve_config() -> dict:
    try:
        with SessionLocal() as db:
            config = (
                db.query(AIModelConfig)
                .filter(AIModelConfig.is_active.is_(True))
                .order_by(AIModelConfig.id.desc())
                .first()
            )
            if config is not None:
                api_key = ""
                if config.api_key_ciphertext:
                    from app.core.crypto import decrypt

                    try:
                        api_key = decrypt(config.api_key_ciphertext)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "AI 配置中的 API Key 解密失败（ATP_SECRET_KEY 是否已变更？）：%s", exc
                        )
                        api_key = ""
                return {
                    "api_key": api_key,
                    "base_url": config.base_url,
                    "model": config.model,
                    "temperature": config.temperature,
                    "embedding_model": (config.params or {}).get("embedding_model") or "",
                }
    except Exception as exc:  # noqa: BLE001
        logger.warning("读取 AI 模型配置失败，回退到环境变量配置：%s", exc)
    return {
        "api_key": settings.llm_api_key,
        "base_url": settings.llm_base_url,
        "model": settings.llm_model,
        "temperature": settings.llm_temperature,
        "embedding_model": settings.llm_embedding_model,
    }


def _client(config: dict | None = None) -> OpenAI:
    config = config or _resolve_config()
    if not config["api_key"]:
        raise LLMUnavailableError("LLM API key not configured")
    return OpenAI(
        api_key=config["api_key"],
        base_url=config["base_url"],
        timeout=config.get("timeout") or settings.llm_timeout,
        max_retries=0,
    )


def embed_texts(texts: list[str], model: str | None = None) -> list[list[float]]:
    """调用 OpenAI 兼容 embeddings 接口；未配置 embedding 模型时抛 LLMUnavailableError。"""
    config = _resolve_config()
    embedding_model = model or config.get("embedding_model") or ""
    if not embedding_model:
        raise LLMUnavailableError("Embedding 模型未配置")
    client = _client(config)
    try:
        # v1.2 T1-6：全局 LLM 调用闸（跨任务信号量）
        with job_governance.llm_slot():
            response = client.embeddings.create(model=embedding_model, input=texts)
    except Exception as exc:  # noqa: BLE001
        if _is_retryable(exc):
            raise LLMGenerationError(f"Embedding 调用失败：{_scrub(str(exc), config['api_key'])}") from exc
        raise LLMUnavailableError(f"Embedding 调用失败：{_scrub(str(exc), config['api_key'])}") from exc
    vectors = [item.embedding for item in response.data]
    if len(vectors) != len(texts):
        raise LLMGenerationError("Embedding 返回数量与输入不一致")
    return vectors


def _log(
    *,
    cache_hit: bool,
    status: str,
    operation_id: str,
    spec_hash: str,
    request_hash: str,
    model: str,
    task_type: str = "",
    tokens_in: int = 0,
    tokens_out: int = 0,
    latency_ms: int = 0,
) -> None:
    cost = round(tokens_in / 1000 * 0.001 + tokens_out / 1000 * 0.002, 6)
    try:
        with SessionLocal() as db:
            db.add(
                LlmCallLog(
                    cache_hit=cache_hit,
                    model=model,
                    prompt_version=settings.prompt_version,
                    task_type=task_type,
                    operation_id=operation_id,
                    spec_hash=spec_hash,
                    request_hash=request_hash,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost=cost,
                    latency_ms=latency_ms,
                    status=status,
                )
            )
            db.commit()
    except Exception:  # noqa: BLE001
        # 不打印异常或参数，避免 SQL、请求内容或密钥进入日志。
        logger.warning("模型调用记录未写入，本次用量可能未计入统计")


def llm_signature() -> dict:
    """docs/plans/55：评审器分组签名（model + prompt_version），用于校准池分组统计。

    不抛异常：无 Key 时返回空签名，校准统计按空组聚合。
    """
    try:
        config = _resolve_config()
    except Exception:  # noqa: BLE001
        config = {}
    return {
        "model": config.get("model") or "",
        "prompt_version": settings.prompt_version or "",
    }


def call_structured(
    system: str,
    user: str,
    schema: Type[T],
    *,
    spec_hash: str = "",
    operation_id: str = "",
    task_type: str = "",
    use_cache: bool = True,
) -> tuple[T, bool]:
    config = _resolve_config()
    model = config["model"]
    temperature = config["temperature"]
    # docs/plans/16 P3：显式输出上限（0=provider 默认）；参与缓存键，改配置不命中旧缓存
    max_tokens = settings.llm_max_output_tokens
    key = build_llm_cache_key(
        spec_hash=spec_hash,
        operation_id=operation_id,
        prompt_version=settings.prompt_version,
        model=model,
        temperature=temperature,
        system_fp=sha256(system)[:12],
        max_tokens=max_tokens,
    )

    # use_cache=False：强制重新调用模型（跳过读缓存，成功后仍回写最新结果），
    # 供「跳过缓存重新抽取」显式请求使用；否则同输入永远重放旧产出，失效条目无法被重新判断。
    if use_cache:
        cached = get_cached(key)
        if cached is not None:
            try:
                data = schema.model_validate_json(cached)
                _log(
                    cache_hit=True,
                    status="cache_hit",
                    operation_id=operation_id,
                    spec_hash=spec_hash,
                    request_hash=key,
                    model=model,
                    task_type=task_type,
                )
                return data, True
            except ValidationError:
                # 坏缓存必须作废：否则每次命中→校验失败→重新计费
                invalidate_cached(key)

    client = _client(config)
    last_error: Exception | None = None
    attempts = max(1, settings.llm_max_retries + 1)

    create_kwargs = dict(
        model=model,
        temperature=temperature,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    if max_tokens > 0:
        create_kwargs["max_tokens"] = max_tokens

    for attempt in range(attempts):
        started = time.time()
        try:
            with job_governance.llm_slot():
                resp = client.chat.completions.create(**create_kwargs)
        except Exception as exc:  # noqa: BLE001
            # 网络/鉴权/限流等异常必须收敛为 LLMGenerationError，
            # 否则调用方（非 LLMUnavailable/Generation 之外的异常）无法优雅降级到规则路径。
            last_error = exc
            latency = int((time.time() - started) * 1000)
            _log(
                cache_hit=False,
                status="error",
                operation_id=operation_id,
                spec_hash=spec_hash,
                request_hash=key,
                model=model,
                task_type=task_type,
                latency_ms=latency,
            )
            logger.warning(
                "LLM 调用失败（第 %s/%s 次）：%s",
                attempt + 1,
                attempts,
                _scrub(str(exc), config.get("api_key") or ""),
            )
            if attempt + 1 < attempts and _is_retryable(exc):
                time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
                continue
            raise LLMGenerationError(
                f"LLM 调用失败：{type(exc).__name__}",
                exc,
            ) from exc
        latency = int((time.time() - started) * 1000)
        choices = getattr(resp, "choices", None) or []
        if not choices:
            raise LLMGenerationError("LLM 返回为空（无 choices）")
        content = (choices[0].message.content or "").strip()
        if not content:
            # P0-02：空 content 不是「合法空结果」。若退化为 "{}"，会通过所有结果
            # schema 的空列表默认值校验，被计为 succeeded 并写入缓存；需求分析随后
            # 会把本轮未出现的旧需求当成「缺席」批量置 stale。必须按调用失败重试。
            last_error = LLMGenerationError("LLM 返回空内容")
            _log(
                cache_hit=False,
                status="empty",
                operation_id=operation_id,
                spec_hash=spec_hash,
                request_hash=key,
                model=model,
                task_type=task_type,
            )
            continue
        usage = resp.usage
        tokens_in = usage.prompt_tokens if usage else 0
        tokens_out = usage.completion_tokens if usage else 0

        try:
            data = schema.model_validate_json(content)
        except ValidationError as exc:
            last_error = exc
            _log(
                cache_hit=False,
                status="schema_invalid",
                operation_id=operation_id,
                spec_hash=spec_hash,
                request_hash=key,
                model=model,
                task_type=task_type,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=latency,
            )
            continue

        _log(
            cache_hit=False,
            status="ok",
            operation_id=operation_id,
            spec_hash=spec_hash,
            request_hash=key,
            model=model,
            task_type=task_type,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency,
        )
        set_cached(key, content)
        return data, False

    raise LLMGenerationError("LLM 输出为空或 JSON 未通过结构校验（已重试）", last_error)


def call_vision(prompt: str, image_bytes: bytes, mime: str = "image/png", *, max_tokens: int = 3000) -> str:
    import base64

    config = _resolve_config()
    client = _client(config)
    data_uri = f"data:{mime};base64," + base64.b64encode(image_bytes).decode("ascii")
    try:
        with job_governance.llm_slot():
            resp = client.chat.completions.create(
                model=config["model"],
                temperature=0,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": data_uri}},
                        ],
                    }
                ],
                max_tokens=max_tokens,
            )
    except Exception as exc:  # noqa: BLE001
        raise LLMGenerationError(
            f"视觉模型调用失败：{type(exc).__name__}",
            exc,
        ) from exc
    choices = getattr(resp, "choices", None) or []
    if not choices:
        raise LLMGenerationError("视觉模型返回为空（无 choices）")
    return (choices[0].message.content or "").strip()


def preview_choice(system: str, text: str, schema: Type[T]) -> T:
    """一次只读辅助选择。复用模型配置与并发门禁，不把短需求写入缓存或日志。"""
    config = {**_resolve_config(), "timeout": 8}
    with _client(config) as client, job_governance.llm_slot():
        response = client.chat.completions.create(
            model=config["model"], temperature=config["temperature"], max_tokens=512,
            response_format={"type": "json_object"},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": text}],
        )
    return schema.model_validate_json(response.choices[0].message.content)
