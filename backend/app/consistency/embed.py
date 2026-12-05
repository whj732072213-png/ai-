"""v1.2 T2-0：需求向量刷新（增量 + 分批 + 元数据 + 降级）。

供语义去重（requirement/service._detect_duplicates）与候选召回（consistency.candidates）共用。
原则（决策 5）：无可用 embedding 模型时返回 degraded，调用方走规则/术语降级，不阻断主流程。
"""
from __future__ import annotations

from app.core import llm_client
from app.core.cache import sha256
from app.core.config import settings
from app.models import Requirement, RequirementEmbedding


def requirement_text(requirement: Requirement) -> str:
    return f"{requirement.title}\n{requirement.description or ''}"


def refresh_embeddings(db, requirements: list[Requirement], *, force: bool = False) -> dict:
    """增量刷新需求向量。返回状态字典（不 commit，由调用方统一提交）：

    {status: ok|unavailable, model, dimension, version, embedded, skipped, error}
    - text_hash+model 未变且向量非空 → 跳过（增量，不重复计费）；
    - 按 settings.embedding_batch_size 分批调用 embed_texts；
    - 记录 dimension/embedding_version（同模型+同版本空间才参与比较）。
    """
    status: dict = {
        "status": "unavailable",
        "model": "",
        "dimension": None,
        "version": settings.embedding_version,
        "embedded": 0,
        "skipped": 0,
        "error": "",
    }
    if not requirements:
        return status
    config = llm_client._resolve_config()
    model = config.get("embedding_model") or ""
    if not model:
        status["error"] = "embedding model not configured"
        return status

    pending: list[tuple[Requirement, str]] = []
    for requirement in requirements:
        text_hash = sha256(requirement_text(requirement))
        existing = (
            db.query(RequirementEmbedding)
            .filter(RequirementEmbedding.requirement_id == requirement.id)
            .first()
        )
        if (
            not force
            and existing is not None
            and existing.model == model
            and bool(existing.vector)
            and existing.text_hash == text_hash
        ):
            status["skipped"] += 1
            continue
        pending.append((requirement, text_hash))

    if not pending:
        status.update(status="ok", model=model, embedded=0, skipped=status["skipped"])
        return status

    vectors_by_id: dict[int, list | None] = {}
    dimension = None
    try:
        ids = [requirement.id for requirement, _ in pending]
        texts = [requirement_text(requirement) for requirement, _ in pending]
        batch_size = max(1, settings.embedding_batch_size)
        for offset in range(0, len(texts), batch_size):
            chunk_ids = ids[offset : offset + batch_size]
            chunk_texts = texts[offset : offset + batch_size]
            vectors = llm_client.embed_texts(chunk_texts, model=model)
            if vectors and vectors[0]:
                dimension = len(vectors[0])
            for index, requirement_id in enumerate(chunk_ids):
                vectors_by_id[requirement_id] = vectors[index]
    except Exception as exc:  # noqa: BLE001 - 不可用降级：向量不更新，比较方走规则/字面路径
        status["error"] = str(exc)[:200]
        return status

    for requirement, text_hash in pending:
        vector = vectors_by_id.get(requirement.id)
        existing = (
            db.query(RequirementEmbedding)
            .filter(RequirementEmbedding.requirement_id == requirement.id)
            .first()
        )
        if existing is None:
            db.add(
                RequirementEmbedding(
                    requirement_id=requirement.id,
                    model=model,
                    text_hash=text_hash,
                    vector=vector,
                    dimension=dimension,
                    embedding_version=settings.embedding_version,
                )
            )
        else:
            existing.model = model
            existing.text_hash = text_hash
            existing.vector = vector
            existing.dimension = dimension
            existing.embedding_version = settings.embedding_version
    db.flush()
    status.update(
        status="ok",
        model=model,
        dimension=dimension,
        embedded=len(pending),
        skipped=status["skipped"],
    )
    return status


def vectors_for(db, requirement_ids: list[int], *, model: str) -> dict[int, list]:
    """取同模型+同版本的向量（仅真实向量），供比较方使用。"""
    if not model or not requirement_ids:
        return {}
    rows = (
        db.query(RequirementEmbedding)
        .filter(
            RequirementEmbedding.requirement_id.in_(requirement_ids),
            RequirementEmbedding.model == model,
            RequirementEmbedding.embedding_version == settings.embedding_version,
            RequirementEmbedding.vector.isnot(None),
        )
        .all()
    )
    return {row.requirement_id: row.vector or [] for row in rows}
