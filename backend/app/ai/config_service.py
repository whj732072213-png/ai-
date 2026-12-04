import re
import time

from sqlalchemy.orm import Session

from app.core import llm_client
from app.core import url_guard
from app.core.crypto import encrypt
from app.models import AIModelConfig, LlmCallLog, PromptTemplate


def _validate_base_url(base_url: str) -> None:
    """拦截把 LLM 请求指向云元数据端点的配置（SSRF）。"""
    if not (base_url or "").strip():
        return
    try:
        url_guard.validate_llm_base_url(base_url)
    except url_guard.SecurityError as exc:
        raise RuntimeError(f"LLM Base URL 不安全：{exc}") from exc


def save_model_config(db: Session, payload: dict) -> AIModelConfig:
    config = db.query(AIModelConfig).order_by(AIModelConfig.id.desc()).first()
    if config is None:
        config = AIModelConfig(provider="deepseek", base_url="", model="")
        db.add(config)
    for field in ("provider", "base_url", "model"):
        if payload.get(field):
            if field == "base_url":
                _validate_base_url(payload[field])
            setattr(config, field, payload[field])
    if payload.get("temperature") is not None:
        config.temperature = payload["temperature"]
    if payload.get("api_key"):
        config.api_key_ciphertext = encrypt(payload["api_key"])
    if "embedding_model" in payload:
        params = dict(config.params or {})
        params["embedding_model"] = payload["embedding_model"] or ""
        config.params = params
    config.is_active = True
    db.commit()
    db.refresh(config)
    return config


def get_model_config(db: Session) -> AIModelConfig | None:
    return (
        db.query(AIModelConfig)
        .filter(AIModelConfig.is_active.is_(True))
        .order_by(AIModelConfig.id.desc())
        .first()
    )


def config_brief(config: AIModelConfig | None) -> dict:
    if config is None:
        return {
            "provider": "",
            "base_url": "",
            "model": "",
            "temperature": 0.0,
            "has_key": False,
            "is_active": False,
        }
    return {
        "provider": config.provider,
        "base_url": config.base_url,
        "model": config.model,
        "temperature": config.temperature,
        "embedding_model": (config.params or {}).get("embedding_model", ""),
        "has_key": bool(config.api_key_ciphertext),
        "is_active": bool(config.is_active),
    }


def _friendly_error(exc: Exception, secrets: list[str] | None = None) -> str:
    status = getattr(exc, "status_code", None)
    text = str(exc)

    def _scrub(value: str) -> str:
        # 只替换长度 >=4 的秘密值，避免单字符测试密钥把正常文案打花
        for secret in secrets or []:
            if secret and len(secret) >= 4:
                value = value.replace(secret, "***")
        return value

    text = _scrub(text)
    low = text.lower()
    if status == 400 and "model" in low and any(word in low for word in ("supported", "not exist", "invalid", "unknown")):
        match = re.search(r"supported api model names are (.+?)(?:,?\s+but\b|\.|$)", text, re.IGNORECASE)
        if match:
            return f"模型名不受支持，请改用：{_scrub(match.group(1).strip())}"
        return "模型名不受支持，请检查模型名是否正确"
    if status == 401:
        return "API Key 无效或无权限，请检查 Key 是否正确、是否过期"
    if status == 403:
        return "API Key 无访问权限，请检查账户权限"
    if status == 402:
        return "账户余额不足，请充值后重试"
    if status == 404:
        return "接口地址或模型不存在，请检查 Base URL 与模型名"
    if status == 429:
        return "请求过于频繁或额度受限，请稍后重试"
    return text


def test_connection(overrides: dict | None = None) -> dict:
    started = time.time()
    overrides = overrides or {}
    try:
        config = dict(llm_client._resolve_config())
        for field in ("base_url", "model", "api_key"):
            value = overrides.get(field)
            if value is not None and str(value).strip():
                config[field] = value
        missing = []
        if not str(config.get("base_url") or "").strip():
            missing.append("Base URL")
        if not str(config.get("model") or "").strip():
            missing.append("模型名")
        if not str(config.get("api_key") or "").strip():
            missing.append("API Key")
        if missing:
            return {
                "ok": False,
                "latency_ms": int((time.time() - started) * 1000),
                "error": f"请先填写：{'、'.join(missing)}",
            }
        _validate_base_url(str(config.get("base_url") or ""))
        # 连通性测试用较短超时，避免「测试连接」长时间挂起
        config["timeout"] = 15.0
        client = llm_client._client(config)
        client.chat.completions.create(
            model=config["model"],
            temperature=0,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=1,
        )
        return {"ok": True, "latency_ms": int((time.time() - started) * 1000)}
    except Exception as exc:  # noqa: BLE001
        secrets = [str(config.get("api_key") or ""), str(overrides.get("api_key") or "")]
        return {
            "ok": False,
            "latency_ms": int((time.time() - started) * 1000),
            "error": _friendly_error(exc, secrets=secrets),
        }


def test_embedding(overrides: dict | None = None) -> dict:
    """测试 Embedding 模型连通性：复用已保存的 Base URL / API Key，允许表单值覆盖。"""
    started = time.time()
    overrides = overrides or {}
    config: dict = {}
    try:
        config = dict(llm_client._resolve_config())
        for field in ("base_url", "api_key"):
            value = overrides.get(field)
            if value is not None and str(value).strip():
                config[field] = value
        embedding_model = str(overrides.get("embedding_model") or config.get("embedding_model") or "").strip()
        missing = []
        if not str(config.get("base_url") or "").strip():
            missing.append("Base URL")
        if not embedding_model:
            missing.append("Embedding 模型")
        if not str(config.get("api_key") or "").strip():
            missing.append("API Key")
        if missing:
            return {
                "ok": False,
                "latency_ms": int((time.time() - started) * 1000),
                "error": f"请先填写：{'、'.join(missing)}",
            }
        _validate_base_url(str(config.get("base_url") or ""))
        # 连通性测试用较短超时，避免「测试 Embedding」长时间挂起
        config["timeout"] = 15.0
        client = llm_client._client(config)
        response = client.embeddings.create(model=embedding_model, input=["ping"])
        data = getattr(response, "data", None) or []
        dimension = len(getattr(data[0], "embedding", []) or []) if data else 0
        if not dimension:
            return {
                "ok": False,
                "latency_ms": int((time.time() - started) * 1000),
                "error": "Embedding 接口返回为空，请确认该模型支持 OpenAI 兼容的 /embeddings 接口",
            }
        return {
            "ok": True,
            "latency_ms": int((time.time() - started) * 1000),
            "model": embedding_model,
            "dimension": dimension,
        }
    except Exception as exc:  # noqa: BLE001
        secrets = [str(config.get("api_key") or ""), str(overrides.get("api_key") or "")]
        return {
            "ok": False,
            "latency_ms": int((time.time() - started) * 1000),
            "error": _friendly_error(exc, secrets=secrets),
        }


def list_prompts(db: Session, task_type: str | None = None) -> list[PromptTemplate]:
    query = db.query(PromptTemplate)
    if task_type:
        query = query.filter(PromptTemplate.task_type == task_type)
    return query.order_by(PromptTemplate.id.desc()).all()


def save_prompt(db: Session, payload: dict, prompt_id: int | None = None) -> PromptTemplate | None:
    if prompt_id is not None:
        row = db.get(PromptTemplate, prompt_id)
        if row is None:
            return None
        for field in ("name", "version", "content", "task_type", "is_active"):
            if field in payload and payload[field] is not None:
                setattr(row, field, payload[field])
    else:
        row = PromptTemplate(
            name=payload.get("name", ""),
            version=payload.get("version", "v1"),
            content=payload.get("content", ""),
            task_type=payload.get("task_type", ""),
            is_active=payload.get("is_active", True),
        )
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_call_logs(
    db: Session,
    *,
    task_type: str | None = None,
    status: str | None = None,
    page: int = 1,
    size: int = 20,
) -> tuple[list[LlmCallLog], int]:
    query = db.query(LlmCallLog)
    if task_type:
        query = query.filter(LlmCallLog.task_type == task_type)
    if status:
        query = query.filter(LlmCallLog.status == status)
    total = query.count()
    items = query.order_by(LlmCallLog.id.desc()).offset((page - 1) * size).limit(size).all()
    return items, total
