"""docs/plans/16 P3：call_structured 显式 max_tokens（默认 0 = provider 默认，行为不变）。"""
from types import SimpleNamespace

from pydantic import BaseModel

from app.core import llm_client
from app.core.cache import build_llm_cache_key
from app.core.config import settings


class _Schema(BaseModel):
    x: int = 0


def _fake_openai(target):
    def create(**kwargs):
        target.update(kwargs)
        resp = SimpleNamespace()
        resp.choices = [SimpleNamespace(message=SimpleNamespace(content='{"x": 1}'))]
        resp.usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5)
        return resp

    client = SimpleNamespace()
    client.chat = SimpleNamespace(completions=SimpleNamespace(create=create))
    return client


def test_max_tokens_passed_when_configured(monkeypatch):
    captured = {}
    monkeypatch.setattr(settings, "llm_max_output_tokens", 1000)
    monkeypatch.setattr(llm_client, "_client", lambda config: _fake_openai(captured))
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, content: None)
    # 测试不得写入真实库的 llm_call_log：_log 默认用全局 SessionLocal
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)
    llm_client.call_structured("sys", "user", _Schema, operation_id="op-mt")
    assert captured["max_tokens"] == 1000


def test_default_zero_does_not_pass_max_tokens(monkeypatch):
    captured = {}
    monkeypatch.setattr(settings, "llm_max_output_tokens", 0)
    monkeypatch.setattr(llm_client, "_client", lambda config: _fake_openai(captured))
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, content: None)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)
    llm_client.call_structured("sys", "user", _Schema, operation_id="op-none")
    assert "max_tokens" not in captured


def test_cache_key_includes_max_tokens():
    base = dict(spec_hash="s", operation_id="o", prompt_version="v", model="m", temperature=0.0)
    assert build_llm_cache_key(**base, max_tokens=0) != build_llm_cache_key(**base, max_tokens=1000)
    assert build_llm_cache_key(**base) == build_llm_cache_key(**base, max_tokens=0)
