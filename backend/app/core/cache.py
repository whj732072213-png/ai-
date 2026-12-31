import hashlib
import json
import logging

from sqlalchemy import select

from app.core.db import SessionLocal
from app.models import LlmCache

logger = logging.getLogger(__name__)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def build_llm_cache_key(
    *,
    spec_hash: str,
    operation_id: str,
    prompt_version: str,
    model: str,
    temperature: float,
    system_fp: str = "",
    max_tokens: int = 0,
) -> str:
    raw = json.dumps(
        {
            "spec_hash": spec_hash,
            "operation_id": operation_id,
            "prompt_version": prompt_version,
            "model": model,
            "temperature": temperature,
            "system": system_fp,
            "max_tokens": max_tokens,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return sha256(raw)


def get_cached(key: str) -> str | None:
    try:
        with SessionLocal() as db:
            row = db.execute(select(LlmCache).where(LlmCache.request_hash == key)).scalar_one_or_none()
            return row.response if row else None
    except Exception:  # noqa: BLE001
        # 缓存表不存在/不可用（如全新检出未迁移）时按未命中处理，不影响主链路
        return None


def set_cached(key: str, response: str) -> None:
    try:
        with SessionLocal() as db:
            existing = db.execute(select(LlmCache).where(LlmCache.request_hash == key)).scalar_one_or_none()
            if existing is None:
                db.add(LlmCache(request_hash=key, response=response))
            else:
                # upsert：允许用新响应修复坏缓存
                existing.response = response
            db.commit()
    except Exception:  # noqa: BLE001
        logger.warning("模型缓存未写入，相同请求可能再次调用模型")


def invalidate_cached(key: str) -> None:
    """删除缓存行（命中但校验失败时主动作废，避免反复命中坏缓存重复计费）。"""
    try:
        with SessionLocal() as db:
            row = db.execute(select(LlmCache).where(LlmCache.request_hash == key)).scalar_one_or_none()
            if row is not None:
                db.delete(row)
                db.commit()
    except Exception:  # noqa: BLE001
        pass
