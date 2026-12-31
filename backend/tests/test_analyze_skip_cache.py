"""增量：分析「跳过缓存重抽」——skip_cache 从 API 贯通到 LLM 抽取层（use_cache=False）。

背景：同一文档版本 + 同 prompt 的重复分析会逐字命中 LLM 缓存，导致「已失效」条目
永远无法被重新判断。本组测试锁定三点：
1. call_structured(use_cache=False) 不读缓存、仍真实调用并回写最新结果；
2. extract_from_chunk 把 use_cache 继续下传；
3. analyze_document / POST /documents/{id}/analyze 正确透传 skip_cache。
"""
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import llm_client
from app.core.config import settings
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.requirement import service as requirement_service
from app.requirement.chunker import Chunk
from app.requirement.extractor import RequirementExtractionResult, extract_from_chunk

PRD = "# 员工管理\n\n员工入职需要提交申请，并由主管审批。审批通过后才能创建员工账号。\n"


class _Schema(BaseModel):
    x: int = 0


def _fake_openai(captured: dict):
    def create(**kwargs):
        captured.update(kwargs)
        resp = SimpleNamespace()
        resp.choices = [SimpleNamespace(message=SimpleNamespace(content='{"x": 2}'))]
        resp.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        return resp

    client = SimpleNamespace()
    client.chat = SimpleNamespace(completions=SimpleNamespace(create=create))
    return client


def _patch_llm_backend(monkeypatch, captured: dict):
    monkeypatch.setattr(settings, "llm_max_output_tokens", 0)
    monkeypatch.setattr(llm_client, "_client", lambda config: _fake_openai(captured))
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)


def test_use_cache_false_skips_cache_read_and_writes_fresh_result(monkeypatch):
    captured: dict = {}
    writes: list[tuple[str, str]] = []
    _patch_llm_backend(monkeypatch, captured)

    def _must_not_read(key):  # pragma: no cover - 被调用即失败
        raise AssertionError("use_cache=False 不得读取缓存")

    monkeypatch.setattr(llm_client, "get_cached", _must_not_read)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, content: writes.append((key, content)))

    data, cache_hit = llm_client.call_structured(
        "sys", "user", _Schema, operation_id="op-skip", use_cache=False
    )

    assert data.x == 2
    assert cache_hit is False
    assert captured["model"]  # 真实调用发生了
    assert len(writes) == 1  # 最新结果仍回写缓存
    assert writes[0][1] == '{"x": 2}'


def test_use_cache_true_still_hits_cache(monkeypatch):
    captured: dict = {}
    _patch_llm_backend(monkeypatch, captured)
    monkeypatch.setattr(llm_client, "get_cached", lambda key: '{"x": 9}')
    monkeypatch.setattr(llm_client, "set_cached", lambda key, content: None)

    data, cache_hit = llm_client.call_structured("sys", "user", _Schema, operation_id="op-hit")

    assert data.x == 9
    assert cache_hit is True
    assert captured == {}  # 未触发模型调用


def test_extract_from_chunk_forwards_use_cache(monkeypatch):
    seen: dict = {}

    def _fake_call(system, user, schema, **kwargs):
        seen.update(kwargs)
        return RequirementExtractionResult(requirements=[]), False

    monkeypatch.setattr("app.requirement.extractor.call_structured", _fake_call)
    chunk = Chunk(index=0, section="员工管理", page=None, paragraph_start=None, paragraph_end=None, text="审批通过后创建账号。")

    extract_from_chunk(chunk, title="prd.md", spec_hash="hash", use_cache=False)
    assert seen["use_cache"] is False

    extract_from_chunk(chunk, title="prd.md", spec_hash="hash")
    assert seen["use_cache"] is True


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_analyze_document_forwards_use_cache_to_extractor(monkeypatch):
    seen: list[bool] = []

    def _fake_extract(*args, **kwargs):
        seen.append(kwargs.get("use_cache"))
        return RequirementExtractionResult(requirements=[])

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", _fake_extract)
    db = _session()
    document, _ = ingest_document(db, "prd.md", PRD)

    requirement_service.analyze_document(db, document, use_cache=False)

    assert seen and all(value is False for value in seen)


def test_analyze_api_skip_cache_flag_reaches_service(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = ingest_document(db, "prd.md", PRD)
    document_id = document.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    captured: dict = {}

    def _fake_analyze(db, document, **kwargs):
        captured.update(kwargs)
        return {"job_id": None, "chunks": 1, "chunks_succeeded": 1, "chunks_failed": 0}

    app.dependency_overrides[get_db] = override
    monkeypatch.setattr(requirement_service, "analyze_document", _fake_analyze)
    try:
        client = TestClient(app)
        response = client.post(
            f"/api/documents/{document_id}/analyze",
            json={"wait": True, "skip_cache": True},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "done"
        assert captured["use_cache"] is False

        response = client.post(f"/api/documents/{document_id}/analyze", json={"wait": True})
        assert response.status_code == 200
        assert captured["use_cache"] is True
    finally:
        app.dependency_overrides.pop(get_db, None)
