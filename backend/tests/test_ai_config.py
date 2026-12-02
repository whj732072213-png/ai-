import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.ai import config_service as ai_config
from app.core import crypto
from app.core.config import settings
from app.core.db import Base
from app.models import LlmCallLog


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_key_encrypted_and_not_returned(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "test-secret")
    db = _session()
    config = ai_config.save_model_config(
        db,
        {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "api_key": "sk-secret",
            "temperature": 0.2,
        },
    )
    assert config.api_key_ciphertext != "sk-secret"
    assert crypto.decrypt(config.api_key_ciphertext) == "sk-secret"

    brief = ai_config.config_brief(ai_config.get_model_config(db))
    assert brief["has_key"] is True
    assert "api_key" not in brief

    ai_config.save_model_config(db, {"model": "deepseek-reasoner"})
    db.expire_all()
    updated = ai_config.get_model_config(db)
    assert updated.model == "deepseek-reasoner"
    assert crypto.decrypt(updated.api_key_ciphertext) == "sk-secret"


def test_encrypt_requires_secret(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "")
    with pytest.raises(RuntimeError):
        crypto.encrypt("x")


def test_prompt_crud():
    db = _session()
    row = ai_config.save_prompt(
        db,
        {"name": "requirement", "task_type": "requirement_extraction", "version": "v1", "content": "system"},
    )
    assert row.id
    assert len(ai_config.list_prompts(db, task_type="requirement_extraction")) == 1
    updated = ai_config.save_prompt(db, {"content": "updated"}, prompt_id=row.id)
    assert updated.content == "updated"


def test_call_logs_filter():
    db = _session()
    db.add(LlmCallLog(model="m", task_type="requirement_extraction", status="ok", prompt_version="v1"))
    db.add(LlmCallLog(model="m", task_type="functional_case", status="failed", prompt_version="v1"))
    db.commit()
    items, total = ai_config.list_call_logs(db, task_type="requirement_extraction")
    assert total == 1
    assert items[0].task_type == "requirement_extraction"


def test_connection_with_mock(monkeypatch):
    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    return object()

    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "k", "base_url": "http://localhost:11434/v1", "model": "m", "temperature": 0},
    )
    monkeypatch.setattr(ai_config.llm_client, "_client", lambda config=None: FakeClient())
    result = ai_config.test_connection()
    assert result["ok"] is True


def test_connection_uses_form_overrides(monkeypatch):
    captured = {}

    class FakeClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    captured.update(kwargs)
                    return object()

    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "", "base_url": "", "model": "", "temperature": 0},
    )
    monkeypatch.setattr(ai_config.llm_client, "_client", lambda config=None: FakeClient())
    result = ai_config.test_connection(
        {"base_url": "https://example.com/v1", "model": "deepseek-chat", "api_key": "sk-form"}
    )
    assert result["ok"] is True
    assert captured["model"] == "deepseek-chat"


def test_connection_reports_missing_fields(monkeypatch):
    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "", "base_url": "", "model": "", "temperature": 0},
    )
    result = ai_config.test_connection()
    assert result["ok"] is False
    assert "Base URL" in result["error"]
    assert "模型名" in result["error"]
    assert "API Key" in result["error"]


class _FakeStatusError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def test_connection_friendly_model_error(monkeypatch):
    message = (
        "Error code: 400 - The supported API model names are deepseek-flash, "
        "deepseek-v4-pro, but you passed deepseekv4.1. (request_id: abc)"
    )
    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "k", "base_url": "http://localhost:11434/v1", "model": "deepseekv4.1", "temperature": 0},
    )
    monkeypatch.setattr(
        ai_config.llm_client,
        "_client",
        lambda config=None: (_ for _ in ()).throw(_FakeStatusError(message, 400)),
    )
    result = ai_config.test_connection()
    assert result["ok"] is False
    assert "deepseek-flash" in result["error"]
    assert "deepseek-v4-pro" in result["error"]
    assert "deepseekv4.1" not in result["error"]


def test_connection_friendly_auth_error(monkeypatch):
    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "k", "base_url": "http://localhost:11434/v1", "model": "m", "temperature": 0},
    )
    monkeypatch.setattr(
        ai_config.llm_client,
        "_client",
        lambda config=None: (_ for _ in ()).throw(_FakeStatusError("Error code: 401", 401)),
    )
    result = ai_config.test_connection()
    assert result["ok"] is False
    assert "API Key" in result["error"]
    assert "无效" in result["error"]


def test_embedding_model_saved_and_returned(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "test-secret")
    db = _session()
    ai_config.save_model_config(
        db,
        {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-chat",
            "embedding_model": "text-embedding-3-small",
        },
    )
    brief = ai_config.config_brief(ai_config.get_model_config(db))
    assert brief["embedding_model"] == "text-embedding-3-small"


def test_put_ai_config_accepts_embedding_model(monkeypatch):
    """前端配置页的 embedding_model 字段必须被后端 schema 接收并落库（此前被 pydantic 静默丢弃）。"""
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(settings, "secret_key", "test-secret")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    from app.core.db import get_db

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        response = client.put(
            "/api/ai/config",
            json={
                "base_url": "https://api.deepseek.com/v1",
                "model": "deepseek-chat",
                "api_key": "sk-x",
                "embedding_model": "text-embedding-3-small",
            },
        )
        assert response.status_code == 200
        assert response.json()["embedding_model"] == "text-embedding-3-small"
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_connection_unknown_error_scrubs_key(monkeypatch):
    class Boom(Exception):
        pass

    monkeypatch.setattr(
        ai_config.llm_client,
        "_resolve_config",
        lambda: {"api_key": "sk-super-secret", "base_url": "http://localhost:11434/v1", "model": "m", "temperature": 0},
    )
    monkeypatch.setattr(
        ai_config.llm_client,
        "_client",
        lambda config=None: (_ for _ in ()).throw(Boom("server echoed: sk-super-secret in body")),
    )
    result = ai_config.test_connection()
    assert result["ok"] is False
    assert "sk-super-secret" not in result["error"]


def test_api_test_connection_accepts_body(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    captured = {}

    def fake(overrides=None):
        captured.update(overrides or {})
        return {"ok": True, "latency_ms": 1}

    monkeypatch.setattr("app.api.routes.ai_config.test_connection", fake)
    client = TestClient(app)
    response = client.post(
        "/api/ai/test-connection",
        json={"base_url": "https://example.com/v1", "model": "deepseek-chat", "api_key": "sk-x"},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert captured["api_key"] == "sk-x"
    assert captured["base_url"] == "https://example.com/v1"
