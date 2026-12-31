"""B4（P2-11）环境连通性检测回归；P2-06/07/09/10 的代码/脚本回归见其他测试。"""
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api import e2e as e2e_api
from app.core.db import Base, get_db
from app.main import app
from app.models import E2EEnvironment


class _Resp:
    def __init__(self, status_code: int):
        self.status_code = status_code


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), factory


def _env(factory, base_url="http://127.0.0.1:8000"):
    db = factory()
    env = E2EEnvironment(name="env", code="env", base_url=base_url)
    db.add(env)
    db.commit()
    env_id = env.id
    db.close()
    return env_id


def _finish():
    app.dependency_overrides.clear()


def test_connection_ok_and_http_error(monkeypatch):
    client, factory = _setup()
    env_id = _env(factory)
    monkeypatch.setattr(e2e_api.httpx, "get", lambda *a, **k: _Resp(200))
    ok = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert ok["ok"] is True and ok["category"] == "ok" and ok["status_code"] == 200

    monkeypatch.setattr(e2e_api.httpx, "get", lambda *a, **k: _Resp(503))
    bad = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert bad["ok"] is False and bad["category"] == "http_error" and bad["status_code"] == 503
    _finish()


def test_connection_timeout_and_unreachable(monkeypatch):
    client, factory = _setup()
    env_id = _env(factory)

    def timeout(*args, **kwargs):
        raise httpx.TimeoutException("timeout")

    monkeypatch.setattr(e2e_api.httpx, "get", timeout)
    result = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert result["category"] == "timeout" and result["ok"] is False

    def connect_error(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(e2e_api.httpx, "get", connect_error)
    result = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert result["category"] == "unreachable" and result["ok"] is False
    _finish()


def test_connection_redirect_not_followed(monkeypatch):
    client, factory = _setup()
    env_id = _env(factory)
    monkeypatch.setattr(e2e_api.httpx, "get", lambda *a, **k: _Resp(302))
    result = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert result["category"] == "redirect" and result["status_code"] == 302
    _finish()


def test_connection_security_rejected_without_request(monkeypatch):
    client, factory = _setup()
    env_id = _env(factory, "http://169.254.169.254/latest/meta-data")
    called = []
    monkeypatch.setattr(e2e_api.httpx, "get", lambda *a, **k: called.append(1) or _Resp(200))
    result = client.post(f"/api/e2e/environments/{env_id}/test-connection").json()
    assert result["category"] == "security_rejected"
    assert called == []

    db = factory()
    assert db.get(E2EEnvironment, env_id).base_url == "http://169.254.169.254/latest/meta-data"  # 不落库/不改配置
    db.close()
    _finish()


def test_connection_missing_env_404():
    client, _ = _setup()
    assert client.post("/api/e2e/environments/9999/test-connection").status_code == 404
    _finish()


def test_stop_scripts_do_not_use_global_pkill():
    root = Path(__file__).resolve().parents[2]
    stop = (root / "停止平台.command").read_text(encoding="utf-8")
    sandbox = (root / "scripts" / "start-e2e-sandbox.sh").read_text(encoding="utf-8")
    for text in (stop, sandbox):
        assert "pkill -f" not in text
        assert "ps -p" in text and "lsof" in text
    assert "is_platform_pid" in stop
    assert "is_sandbox_pid" in sandbox
