"""代码审查风险修复的回归测试。

覆盖点：
- LLM 调用异常必须收敛为 LLMGenerationError（优雅降级到规则路径，不能整链崩）
- 软删除过滤（列表 / 统计 / 审核 / 重新生成）
- 请求快照脱敏（token、敏感 query/path 参数）
- 状态与等级枚举校验、分页与体积上限
- SQLite WAL/busy_timeout、LLM Base URL SSRF 防护、环境按 id 更新
"""

import ipaddress
import json
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api import routes as api_routes
from app.core import llm_client, url_guard
from app.core.db import Base, configure_sqlite_engine, get_db
from app.main import app
from app.models import ApiSpec, Clarification, Document, Project, Requirement, TestCase, TestPoint
from app.runner import executor


class _DummySchema(BaseModel):
    value: str = ""


def _client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory


# --------------------------------------------------------------------------
# F1 LLM 调用异常优雅降级
# --------------------------------------------------------------------------


def test_llm_network_error_becomes_generation_error(monkeypatch):
    """网络异常必须收敛为 LLMGenerationError，否则调用方无法降级到规则路径。"""

    class Boom:
        def __init__(self):
            self.calls = 0

        def create(self, **kwargs):
            self.calls += 1
            raise httpx.ConnectError("connection refused")

    class FakeChat:
        def __init__(self, boom):
            self.completions = boom

    class FakeClient:
        def __init__(self, boom):
            self.chat = FakeChat(boom)

    boom = Boom()
    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config=None: FakeClient(boom))
    monkeypatch.setattr(llm_client.settings, "llm_max_retries", 0)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)

    with pytest.raises(llm_client.LLMGenerationError):
        llm_client.call_structured("sys", "user", _DummySchema, operation_id="op")
    assert boom.calls == 1


def test_llm_error_does_not_contain_api_key(monkeypatch):
    """错误信息与日志不得包含 API Key 明文。"""

    class Boom:
        @staticmethod
        def create(**kwargs):
            raise RuntimeError("failed with key sk-super-secret-value")

    class FakeChat:
        completions = Boom()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"api_key": "sk-super-secret-value", "base_url": "https://x/v1", "model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config=None: FakeClient())
    monkeypatch.setattr(llm_client.settings, "llm_max_retries", 0)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)

    with pytest.raises(llm_client.LLMGenerationError) as info:
        llm_client.call_structured("sys", "user", _DummySchema, operation_id="op")
    assert "sk-super-secret-value" not in str(info.value)


def test_llm_semantic_degrades_on_network_error(monkeypatch):
    """语义测试点生成遇到网络异常时应返回 unavailable/error，而不是抛异常打断规则路径。"""
    from app.testpoint import llm_semantic

    class Boom:
        @staticmethod
        def create(**kwargs):
            raise httpx.ConnectError("boom")

    class FakeChat:
        completions = Boom()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config=None: FakeClient())
    monkeypatch.setattr(llm_client.settings, "llm_max_retries", 0)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)

    class FakeApi:
        id = 1
        method = "GET"
        path = "/x"
        summary = ""
        params_schema: dict = {}
        request_body_schema: dict = {}
        response_schema: dict = {}
        auth_required = False
        spec_hash = "h"
        operation_id = "op"

    points, status = llm_semantic.generate_points(FakeApi(), [])
    assert points == []
    assert status["status"] in ("unavailable", "error")


# --------------------------------------------------------------------------
# F2 软删除过滤
# --------------------------------------------------------------------------


def test_document_list_excludes_soft_deleted():
    client, _ = _client()
    created = client.post("/api/documents/raw", json={"name": "prd.md", "raw": "# 员工管理\n- 新增员工\n"}).json()
    document_id = created["document_id"]

    before = client.get("/api/documents").json()
    assert any(item["id"] == document_id for item in before)

    assert client.delete(f"/api/documents/{document_id}?confirm=true").json()["deleted"] is True

    after = client.get("/api/documents").json()
    assert not any(item["id"] == document_id for item in after)


OPENAPI_SPEC = json.dumps(
    {
        "openapi": "3.0.0",
        "info": {"title": "demo", "version": "1.0.0"},
        "paths": {"/x": {"get": {"responses": {"200": {"description": "ok"}}}}},
    }
)


def test_document_stats_exclude_soft_deleted_assets():
    client, session_factory = _client()
    created = client.post("/api/documents/raw", json={"name": "api.json", "raw": OPENAPI_SPEC}).json()
    document_id = created["document_id"]

    db = session_factory()
    spec_id = db.query(ApiSpec).filter(ApiSpec.document_id == document_id).first().id
    point = TestPoint(api_spec_id=spec_id, title="点1", description="d")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="用例1", request={}, assertions=[], status="draft")
    db.add(case)
    db.commit()
    point_id, case_id = point.id, case.id
    db.close()

    stats = client.get(f"/api/documents/{document_id}/stats").json()
    assert stats["points_total"] == 1
    assert stats["cases_total"] == 1

    db = session_factory()
    db.get(TestPoint, point_id).deleted_at = datetime.utcnow()
    db.get(TestCase, case_id).deleted_at = datetime.utcnow()
    db.commit()
    db.close()

    stats = client.get(f"/api/documents/{document_id}/stats").json()
    assert stats["points_total"] == 0
    assert stats["cases_total"] == 0


def test_approve_skips_soft_deleted_assets():
    client, session_factory = _client()
    created = client.post("/api/documents/raw", json={"name": "api.json", "raw": OPENAPI_SPEC}).json()
    document_id = created["document_id"]

    db = session_factory()
    spec_id = db.query(ApiSpec).filter(ApiSpec.document_id == document_id).first().id
    point = TestPoint(api_spec_id=spec_id, title="点1", description="d")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="用例1", request={}, assertions=[], status="draft")
    db.add(case)
    db.commit()
    point_id, case_id = point.id, case.id
    db.close()

    client.post(f"/api/documents/{document_id}/approve", json={"what": "both", "status": "approved"})

    db = session_factory()
    assert db.get(TestPoint, point_id).review_status == "approved"
    assert db.get(TestCase, case_id).status == "approved"
    db.close()

    # 软删除后，审核不应再改动已删除资产
    db = session_factory()
    db.get(TestPoint, point_id).deleted_at = datetime.utcnow()
    db.get(TestCase, case_id).deleted_at = datetime.utcnow()
    db.commit()
    db.close()

    client.post(f"/api/documents/{document_id}/approve", json={"what": "both", "status": "rejected"})

    db = session_factory()
    assert db.get(TestPoint, point_id).review_status == "approved"
    assert db.get(TestCase, case_id).status == "approved"
    db.close()


def test_regenerate_recreates_soft_deleted_case():
    """已软删除的用例重新生成时必须新建，而不是把已删除记录悄悄改写。"""
    from app.casegen import service as casegen_service

    client, session_factory = _client()
    created = client.post("/api/documents/raw", json={"name": "api.json", "raw": OPENAPI_SPEC}).json()
    document_id = created["document_id"]

    db = session_factory()
    document = db.get(Document, document_id)
    spec_id = db.query(ApiSpec).filter(ApiSpec.document_id == document_id).first().id
    point = TestPoint(
        api_spec_id=spec_id,
        title="点1",
        description="d",
        stale=False,
        extra={"request": {"method": "GET", "path": "/x"}, "assertions": [{"type": "status_code", "expect": 200}]},
    )
    db.add(point)
    db.commit()
    point_id = point.id
    db.close()

    # 第一次生成：用例会落库
    db = session_factory()
    document = db.get(Document, document_id)
    first_stats = casegen_service.generate_cases_and_store(db, document, use_llm=False, point_ids=[point_id])
    db.close()
    assert first_stats["to_insert"] == 1

    db = session_factory()
    case = db.query(TestCase).filter(TestCase.test_point_id == point_id).first()
    case_id = case.id
    case.deleted_at = datetime.utcnow()
    db.commit()
    db.close()

    # 第二次生成：必须新建一条，而不是复活已删除记录
    db = session_factory()
    document = db.get(Document, document_id)
    second_stats = casegen_service.generate_cases_and_store(db, document, use_llm=False, point_ids=[point_id])
    db.close()
    assert second_stats["to_insert"] == 1

    db = session_factory()
    rows = db.query(TestCase).filter(TestCase.test_point_id == point_id).all()
    live = [row for row in rows if row.deleted_at is None]
    assert len(live) == 1
    assert live[0].id != case_id
    db.close()


def test_regenerate_recreates_soft_deleted_point():
    """已软删除的测试点重新生成时必须新建，而不是复活已删除记录。"""
    from app.testpoint import service as testpoint_service

    client, session_factory = _client()
    created = client.post("/api/documents/raw", json={"name": "api.json", "raw": OPENAPI_SPEC}).json()
    document_id = created["document_id"]

    db = session_factory()
    document = db.get(Document, document_id)
    first = testpoint_service.generate_and_store(
        db, document, use_schemathesis=False, use_llm=False
    )
    db.close()
    assert first["to_insert"] >= 1

    db = session_factory()
    point = db.query(TestPoint).filter(TestPoint.api_spec_id.isnot(None)).first()
    point_id = point.id
    point.deleted_at = datetime.utcnow()
    db.commit()
    db.close()

    db = session_factory()
    document = db.get(Document, document_id)
    second = testpoint_service.generate_and_store(
        db, document, use_schemathesis=False, use_llm=False
    )
    db.close()
    assert second["to_insert"] >= 1

    db = session_factory()
    rows = db.query(TestPoint).filter(TestPoint.api_spec_id.isnot(None)).all()
    live = [row for row in rows if row.deleted_at is None]
    assert len(live) >= 1
    assert all(row.id != point_id for row in live)
    db.close()


# --------------------------------------------------------------------------
# F3 请求快照脱敏
# --------------------------------------------------------------------------

def test_snapshot_masks_token_in_nonstandard_header(monkeypatch):
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            yield b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())

    result = executor.execute_case(
        {
            "method": "GET",
            "path": "/x",
            "headers": {"X-Corp-Auth": "Bearer {{token}}"},
        },
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="super-secret-token",
        allow_hosts=["api.demo.test"],
    )
    snapshot = result["request_snapshot"]
    assert "super-secret-token" not in str(snapshot)


def test_snapshot_masks_sensitive_query_and_path_params(monkeypatch):
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            yield b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())

    result = executor.execute_case(
        {
            "method": "GET",
            "path_template": "/u/{access_token}",
            "path_params": {"access_token": "path-secret"},
            "query": {"api_key": "query-secret", "page": "1"},
        },
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=["api.demo.test"],
    )
    snapshot = result["request_snapshot"]
    assert snapshot["query"]["api_key"] == "***"
    assert snapshot["query"]["page"] == "1"
    assert snapshot["path_params"]["access_token"] == "***"
    assert "path-secret" not in str(snapshot)


def test_response_body_limit_stops_reading_early(monkeypatch):
    """响应体超限时必须提前中断读取，而不是把整个响应读进内存。"""
    consumed = []

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            for _ in range(100):
                consumed.append(1)
                yield b"x" * 100

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    result = executor.execute_case(
        {"method": "GET", "path": "/x"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="",
        allow_hosts=["api.demo.test"],
        max_response_bytes=250,
    )
    assert result["status"] == "error"
    assert "超过限制" in result["error_message"]
    assert len(consumed) < 100


def test_snapshot_masks_sensitive_body_keys_and_values(monkeypatch):
    """请求体快照必须按 key 名与 token 值脱敏。"""
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            yield b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())

    result = executor.execute_case(
        {
            "method": "POST",
            "path": "/login",
            "body": {
                "username": "admin",
                "role": "operator",
                "password": "plain-password",
                "profile": {"access_token": "nested-token"},
                "note": "token=super-secret-token",
            },
        },
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="super-secret-token",
        allow_hosts=["api.demo.test"],
    )
    snapshot = result["request_snapshot"]
    assert snapshot["body"]["username"] == "***"
    assert "admin" not in str(snapshot)
    assert snapshot["body"]["role"] == "operator"
    assert snapshot["body"]["password"] == "***"
    assert snapshot["body"]["profile"]["access_token"] == "***"
    assert "plain-password" not in str(snapshot)
    assert "super-secret-token" not in str(snapshot)


def test_snapshot_masks_string_body_token(monkeypatch):
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            yield b"{}"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())

    result = executor.execute_case(
        {"method": "POST", "path": "/login", "body": "raw=super-secret-token"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="super-secret-token",
        allow_hosts=["api.demo.test"],
    )
    assert "super-secret-token" not in str(result["request_snapshot"])


def test_response_body_masks_token_value(monkeypatch):
    monkeypatch.setattr(executor.url_guard, "validate_target", lambda *a, **k: None)

    class FakeStream:
        status_code = 200
        headers: dict = {}

        def iter_bytes(self):
            yield b'{"refresh_token": "super-secret-token", "ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(httpx, "stream", lambda *a, **k: FakeStream())

    result = executor.execute_case(
        {"method": "GET", "path": "/x"},
        [{"type": "status_code", "expect": 200}],
        base_url="https://api.demo.test",
        token="super-secret-token",
        allow_hosts=["api.demo.test"],
    )
    body = result["response_snapshot"]["body"]
    assert body["refresh_token"] == "***"
    assert "super-secret-token" not in str(result["response_snapshot"])


# --------------------------------------------------------------------------
# F4 枚举校验
# --------------------------------------------------------------------------def test_invalid_review_status_rejected():
    client, session_factory = _client()
    db = session_factory()
    point = TestPoint(api_spec_id=None, title="点1", description="d")
    db.add(point)
    db.commit()
    point_id = point.id
    db.close()

    response = client.patch(f"/api/testpoints/{point_id}", json={"review_status": "Approved"})
    assert response.status_code == 400
    assert "review_status" in response.json()["detail"]


def test_invalid_case_status_and_level_rejected():
    client, session_factory = _client()
    db = session_factory()
    point = TestPoint(api_spec_id=None, title="点1", description="d")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="用例1", request={}, assertions=[], status="draft")
    db.add(case)
    db.commit()
    case_id = case.id
    db.close()

    assert client.patch(f"/api/testcases/{case_id}", json={"status": "APPROVED"}).status_code == 400
    assert client.patch(f"/api/testcases/{case_id}", json={"level": "P9"}).status_code == 400
    assert client.patch(f"/api/testcases/{case_id}", json={"level": "P0"}).status_code == 200


def test_invalid_requirement_priority_rejected():
    client, session_factory = _client()
    db = session_factory()
    project = Project(name="枚举校验项目")
    db.add(project)
    db.flush()
    requirement = Requirement(project_id=project.id, document_id=1, title="需求A", fingerprint="fp-a")
    db.add(requirement)
    db.commit()
    requirement_id = requirement.id
    db.close()

    assert client.patch(f"/api/requirements/{requirement_id}", json={"priority": "P9"}).status_code == 400
    assert client.patch(f"/api/requirements/{requirement_id}", json={"priority": "P0"}).status_code == 200


def test_clarification_summary_excludes_deleted_requirement():
    """删除需求后，其待处理澄清不得继续出现在工作台待办（幽灵待办）。"""
    client, session_factory = _client()
    db = session_factory()
    project = Project(name="澄清汇总项目")
    db.add(project)
    db.flush()
    requirement = Requirement(project_id=project.id, document_id=1, title="将被删除的需求", fingerprint="fp-c1")
    db.add(requirement)
    db.flush()
    db.add(Clarification(requirement_id=requirement.id, question="待澄清问题", kind="ambiguity", status="open"))
    db.commit()
    requirement_id = requirement.id
    db.close()

    assert client.get("/api/clarifications/summary").json()["pending"] == 1

    deleted = client.delete(f"/api/requirements/{requirement_id}", params={"confirm": True})
    assert deleted.status_code == 200

    assert client.get("/api/clarifications/summary").json()["pending"] == 0
    # 项目维度同样不再计入
    with session_factory() as session:
        project_id = session.get(Project, project.id).id
    assert client.get("/api/clarifications/summary", params={"project_id": project_id}).json()["pending"] == 0


# --------------------------------------------------------------------------
# F5 分页上限
# --------------------------------------------------------------------------


def test_page_size_is_capped():
    client, session_factory = _client()
    db = session_factory()
    for index in range(12):
        db.add(TestPoint(api_spec_id=None, title=f"点{index}", description="d"))
    db.commit()
    db.close()

    payload = client.get("/api/testpoints?page=1&size=999999").json()
    assert payload["size"] == api_routes.MAX_PAGE_SIZE
    assert len(payload["items"]) <= api_routes.MAX_PAGE_SIZE


def test_page_is_at_least_one():
    client, _ = _client()
    payload = client.get("/api/testpoints?page=-5&size=20").json()
    assert payload["page"] == 1


# --------------------------------------------------------------------------
# F6 上传体积上限
# --------------------------------------------------------------------------


def test_upload_size_limit(monkeypatch):
    client, _ = _client()
    monkeypatch.setattr(api_routes, "MAX_UPLOAD_BYTES", 10)
    response = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", b"x" * 50, "text/markdown")},
    )
    assert response.status_code == 413


# --------------------------------------------------------------------------
# F8 SQLite WAL / busy_timeout
# --------------------------------------------------------------------------


def test_sqlite_engine_uses_wal_and_busy_timeout(tmp_path):
    db_path = tmp_path / "probe.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 30})
    configure_sqlite_engine(engine)
    with engine.connect() as connection:
        journal = connection.exec_driver_sql("PRAGMA journal_mode").scalar()
        busy = connection.exec_driver_sql("PRAGMA busy_timeout").scalar()
    assert str(journal).lower() == "wal"
    assert int(busy) == 30000


# --------------------------------------------------------------------------
# F9 / F10 SSRF 与内网地址
# --------------------------------------------------------------------------


def test_llm_base_url_rejects_metadata_and_bad_scheme():
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://169.254.169.254/latest/meta-data")
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://100.100.100.200/latest/meta-data")
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("file:///etc/passwd")
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://metadata.google.internal/")
    # 本地模型是合法用法，不得误伤
    url_guard.validate_llm_base_url("http://127.0.0.1:11434/v1")


def test_llm_base_url_rejects_hex_decimal_ip_and_metadata_alias(monkeypatch):
    """十进制/十六进制 IP 与 DNS 别名（nip.io）不得绕过云元数据拦截。"""
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://0xa9fea9fe/v1")
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://2852039166/v1")

    real_getaddrinfo = url_guard.socket.getaddrinfo

    def fake_getaddrinfo(host, port, *args, **kwargs):
        if host == "169.254.169.254.nip.io":
            return [(2, 1, 6, "", ("169.254.169.254", 0))]
        return real_getaddrinfo(host, port, *args, **kwargs)

    monkeypatch.setattr(url_guard.socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(url_guard.SecurityError):
        url_guard.validate_llm_base_url("http://169.254.169.254.nip.io/v1")
    # 正常域名仍可用（能解析且非元数据地址）
    url_guard.validate_llm_base_url("https://api.deepseek.com/v1")


def test_save_model_config_rejects_metadata_base_url():
    from app.ai import config_service as ai_config

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    with pytest.raises(RuntimeError):
        ai_config.save_model_config(db, {"base_url": "http://169.254.169.254/v1", "model": "m"})
    db.close()


def test_ipv4_mapped_ipv6_is_blocked():
    """::ffff:127.0.0.1 不得绕过内网封禁。"""
    assert url_guard._normalize_ip(ipaddress.ip_address("::ffff:127.0.0.1")) == ipaddress.ip_address("127.0.0.1")
    assert url_guard._is_blocked_ip(url_guard._normalize_ip(ipaddress.ip_address("::ffff:127.0.0.1")))


# --------------------------------------------------------------------------
# S1 环境按 id 更新（编辑改名不得产生重复记录）
# --------------------------------------------------------------------------


def test_environment_update_by_id_keeps_single_record():
    client, session_factory = _client()
    created = client.post(
        "/api/environments",
        json={"name": "测试环境", "base_url": "https://api.demo.test", "allow_hosts": [], "timeout": 30, "max_response_bytes": 2000},
    ).json()
    env_id = created["id"]

    renamed = client.post(
        "/api/environments",
        json={
            "id": env_id,
            "name": "测试环境2",
            "base_url": "https://api2.demo.test",
            "allow_hosts": ["api2.demo.test"],
            "timeout": 60,
            "max_response_bytes": 3000,
        },
    ).json()
    assert renamed["id"] == env_id

    listing = client.get("/api/environments").json()
    assert len(listing) == 1
    assert listing[0]["name"] == "测试环境2"


def test_environment_rejects_duplicate_name():
    client, _ = _client()
    payload = {"name": "重复环境", "base_url": "https://a.test", "allow_hosts": [], "timeout": 30, "max_response_bytes": 2000}
    first = client.post("/api/environments", json=payload).json()
    second = client.post("/api/environments", json={**payload, "id": first["id"]}).json()
    assert second["id"] == first["id"]
    assert len(client.get("/api/environments").json()) == 1


def test_environment_base_url_scheme_validated():
    client, _ = _client()
    response = client.post(
        "/api/environments",
        json={"name": "非法环境", "base_url": "file:///etc/passwd", "allow_hosts": [], "timeout": 30, "max_response_bytes": 2000},
    )
    assert response.status_code == 400


def test_call_structured_empty_content_is_failure_and_not_cached(monkeypatch):
    """P0-02：空 content 不得退化为 "{}"（会通过空列表 schema 校验并被缓存）。"""
    from types import SimpleNamespace

    cached: list[tuple[str, str]] = []

    class EmptyContentCompletions:
        @staticmethod
        def create(**kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=""))],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=0),
            )

    class FakeChat:
        completions = EmptyContentCompletions()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config=None: FakeClient())
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, response: cached.append((key, response)))
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)
    monkeypatch.setattr(llm_client.settings, "llm_max_retries", 0)

    with pytest.raises(llm_client.LLMGenerationError):
        llm_client.call_structured("sys", "user", _DummySchema, operation_id="op-empty-content")
    assert cached == [], "空输出不得写入 LLM 缓存"


def test_call_structured_empty_choices_becomes_generation_error(monkeypatch):
    """服务商返回 200 + 空 choices 时必须收敛为 LLMGenerationError，不能 IndexError 逃逸。"""

    class EmptyCompletions:
        @staticmethod
        def create(**kwargs):
            return SimpleNamespace(choices=[], usage=SimpleNamespace(prompt_tokens=1, completion_tokens=0))

    class FakeChat:
        completions = EmptyCompletions()

    class FakeClient:
        chat = FakeChat()

    monkeypatch.setattr(llm_client, "_resolve_config", lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m", "temperature": 0})
    monkeypatch.setattr(llm_client, "_client", lambda config=None: FakeClient())
    monkeypatch.setattr(llm_client, "get_cached", lambda key: None)
    monkeypatch.setattr(llm_client, "set_cached", lambda key, response: None)
    monkeypatch.setattr(llm_client, "_log", lambda **kwargs: None)
    monkeypatch.setattr(llm_client.settings, "llm_max_retries", 0)

    with pytest.raises(llm_client.LLMGenerationError):
        llm_client.call_structured("sys", "user", _DummySchema, operation_id="op-empty")
