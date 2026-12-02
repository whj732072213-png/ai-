import pathlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.exporter import export_pytest
from app.core import url_guard
from app.core.db import Base
from app.models import Environment, TestCase
from app.runner.executor import execute_case
from app.runner.service import _subprocess_env


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_url_guard_rejects_unknown_host():
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_target("https://evil.example/x", base_host="api.demo.test", allow_hosts=[])


def test_url_guard_rejects_private_without_whitelist():
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_target("http://127.0.0.1:8000/x", base_host=None, allow_hosts=[], allow_private=False)


def test_url_guard_allows_explicit_private_host():
    url_guard.validate_target("http://127.0.0.1:8000/x", base_host=None, allow_hosts=["127.0.0.1"], allow_private=False)


def test_url_guard_rejects_metadata_even_whitelisted():
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_target(
            "http://169.254.169.254/latest/meta-data",
            base_host=None,
            allow_hosts=["169.254.169.254"],
            allow_private=True,
        )


def test_url_guard_rejects_bad_scheme():
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_target("file:///etc/passwd", base_host=None, allow_hosts=[], allow_private=True)


def test_executor_rejects_absolute_url_path():
    result = execute_case(
        {"method": "GET", "path": "http://169.254.169.254/x"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=[],
    )
    assert result["status"] == "error"
    assert "安全校验" in result["error_message"]


def test_executor_rejects_unauthorized_host():
    result = execute_case(
        {"method": "GET", "path": "/x"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=[],
    )
    assert result["status"] == "error"


def _approved_case(db):
    case = TestCase(
        test_point_id=1,
        name="case",
        request={"method": "GET", "path": "/ping"},
        assertions=[{"type": "status_code", "expect": [200], "path": None}],
        level="P1",
        status="approved",
    )
    db.add(case)
    db.commit()
    return case


def test_export_path_restricted(tmp_path):
    db = _session()
    _approved_case(db)
    with pytest.raises(ValueError):
        export_pytest(db, output=str(tmp_path / "evil.py"))


def test_export_omits_token():
    db = _session()
    environment = Environment(name="e", base_url="https://api.demo.test", static_token="SECRET-TOKEN")
    db.add(environment)
    db.commit()
    _approved_case(db)
    result = export_pytest(db, output="storage/exports_token_test.py", environment_id=environment.id)
    content = pathlib.Path(result["output"]).read_text(encoding="utf-8")
    assert "SECRET-TOKEN" not in content
    pathlib.Path(result["output"]).unlink(missing_ok=True)


def test_subprocess_env_whitelist(monkeypatch):
    monkeypatch.setenv("ATP_LLM_API_KEY", "secret")
    env = _subprocess_env(1)
    assert "ATP_LLM_API_KEY" not in env
    assert env["ATP_RUN_EXECUTION_ID"] == "1"
