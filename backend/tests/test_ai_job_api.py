import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import TestCase, TestPoint
from app.parsers.openapi import parse_document

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = parse_document(db, "sample", RAW)
    document_id = document.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, document_id


def test_point_generation_job_and_visibility():
    client, session_factory, document_id = _setup()

    response = client.post(
        "/api/testpoints/generate",
        json={"document_id": document_id, "use_schemathesis": False, "use_llm": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["job_id"] is not None
    assert body["stats"]["to_insert"] > 0

    job = client.get(f"/api/jobs/{body['job_id']}")
    assert job.status_code == 200
    assert job.json()["status"] == "succeeded"
    assert job.json()["progress"] == 100

    db = session_factory()
    assert db.query(TestPoint).count() == body["stats"]["to_insert"]
    db.close()
    app.dependency_overrides.clear()


def test_dry_run_creates_no_assets_and_no_job():
    client, session_factory, document_id = _setup()

    response = client.post(
        "/api/testpoints/generate",
        json={"document_id": document_id, "use_schemathesis": False, "use_llm": False, "dry_run": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["job_id"] is None and body["dry_run"] is True

    db = session_factory()
    assert db.query(TestPoint).count() == 0
    db.close()
    app.dependency_overrides.clear()


def test_case_generation_job():
    client, session_factory, document_id = _setup()
    client.post(
        "/api/testpoints/generate",
        json={"document_id": document_id, "use_schemathesis": False, "use_llm": False},
    )
    response = client.post(
        "/api/testcases/generate",
        json={"document_id": document_id, "use_llm": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["job_id"] is not None
    assert body["stats"]["to_insert"] > 0

    db = session_factory()
    assert db.query(TestCase).count() == body["stats"]["to_insert"]
    db.close()
    app.dependency_overrides.clear()


def test_point_generation_async_returns_running_job(monkeypatch):
    from app.testpoint import service as testpoint_service

    client, session_factory, document_id = _setup()
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args
            captured["kwargs"] = kwargs or {}

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.update(target=target, args=args, kwargs=kwargs or {}))
    response = client.post(
        "/api/testpoints/generate",
        json={"document_id": document_id, "use_schemathesis": False, "use_llm": False, "wait": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert isinstance(body["job_id"], int)

    job = client.get(f"/api/jobs/{body['job_id']}").json()
    assert job["status"] == "running"
    assert job["type"] == "point_gen"
    assert captured["target"] is testpoint_service.run_generation_job
    assert captured["args"] == (body["job_id"], document_id)
    app.dependency_overrides.clear()


def test_case_generation_async_returns_running_job(monkeypatch):
    from app.casegen import service as casegen_service

    client, session_factory, document_id = _setup()
    client.post(
        "/api/testpoints/generate",
        json={"document_id": document_id, "use_schemathesis": False, "use_llm": False},
    )
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args
            captured["kwargs"] = kwargs or {}

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.update(target=target, args=args, kwargs=kwargs or {}))
    response = client.post(
        "/api/testcases/generate",
        json={"document_id": document_id, "use_llm": False, "wait": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert isinstance(body["job_id"], int)

    job = client.get(f"/api/jobs/{body['job_id']}").json()
    assert job["status"] == "running"
    assert job["type"] == "case_gen"
    assert captured["target"] is casegen_service.run_generation_job
    assert captured["args"] == (body["job_id"], document_id)
    app.dependency_overrides.clear()


def test_document_points_and_cases_async(monkeypatch):
    from app.casegen import service as casegen_service
    from app.testpoint import service as testpoint_service

    client, session_factory, document_id = _setup()
    # P2-2：同文档生成任务后端互斥——case_gen 入口需要另一份文档验证 spawn 逻辑
    # （内容必须不同，否则 parse_document 按 content_hash 去重返回同一文档）
    db = session_factory()
    second_document, _ = parse_document(db, "sample2", RAW.replace("version: 1.0.0", "version: 1.0.1"))
    second_document_id = second_document.id
    db.close()
    captured = []

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured.append((target, args, kwargs or {}))

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.append((target, args, kwargs or {})))
    points = client.post(
        f"/api/documents/{document_id}/points",
        json={"use_schemathesis": False, "use_llm": False, "wait": False},
    )
    assert points.status_code == 200
    assert points.json()["status"] == "running"
    point_job = points.json()["job_id"]

    # P2-2：同一文档上 point_gen 运行期间发起 case_gen → 409 明确提示，不创建任务
    blocked = client.post(
        f"/api/documents/{document_id}/cases",
        json={"use_llm": False, "wait": False},
    )
    assert blocked.status_code == 409
    assert "互斥" in blocked.json()["detail"]
    assert len(captured) == 1, "被拦截的请求不得启动任何后台线程"

    cases = client.post(
        f"/api/documents/{second_document_id}/cases",
        json={"use_llm": False, "wait": False},
    )
    assert cases.status_code == 200
    assert cases.json()["status"] == "running"
    case_job = cases.json()["job_id"]

    assert captured[0][0] is testpoint_service.run_generation_job
    assert captured[0][1] == (point_job, document_id)
    assert captured[1][0] is casegen_service.run_generation_job
    assert captured[1][1] == (case_job, second_document_id)
    app.dependency_overrides.clear()
