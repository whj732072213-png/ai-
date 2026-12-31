import json
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import Execution, ExecutionResult, TestCase, TestPoint
from app.runner import service as runner_service


@pytest.fixture()
def client(monkeypatch):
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

    # docs/plans/24 C1：执行路径改为 Popen+进程组（取消/僵尸判定），fake 按 Popen 语义提供
    class FakeProcess:
        def __init__(self, execution_id):
            with session_factory() as db:
                execution = db.get(Execution, execution_id)
                case_ids = execution.case_ids or []
                cases = db.query(TestCase).filter(TestCase.id.in_(case_ids)).all()
                for case in cases:
                    db.add(
                        ExecutionResult(
                            execution_id=execution_id,
                            case_id=case.id,
                            status="passed",
                            duration_ms=12,
                            error_message="",
                            request_snapshot={"method": "POST", "url": f"http://127.0.0.1/login-{case.id}"},
                            response_snapshot={"status_code": 200, "body": {"code": 0}},
                            level=case.level,
                            source=case.source_ref,
                        )
                    )
                db.commit()
            self.returncode = 0
            self.pid = 4242

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return "pytest ok", ""

        def wait(self, timeout=None):
            return self.returncode

    def fake_popen(command, cwd, env, stdout, stderr, text, start_new_session):
        execution_id = int(env["ATP_RUN_EXECUTION_ID"])
        return FakeProcess(execution_id)

    monkeypatch.setattr(runner_service.subprocess, "Popen", fake_popen)
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.pop(get_db, None)


def _insert_approved_case(session_factory, level="P1"):
    with session_factory() as db:
        point = TestPoint(title="登录接口正向", source="rule", review_status="approved", locked=True)
        db.add(point)
        db.flush()
        case = TestCase(
            test_point_id=point.id,
            name="POST /login 成功",
            request={"method": "POST", "path": "/login"},
            assertions=[{"type": "status_code", "expect": 200}],
            level=level,
            status="approved",
            locked=True,
            case_type="api",
        )
        db.add(case)
        db.commit()
        return case.id


def test_execution_list_and_detail(client):
    test_client, _ = client
    created = test_client.post(
        "/api/environments",
        json={"name": "本地mock", "base_url": "http://127.0.0.1:9009", "allow_hosts": ["127.0.0.1"]},
    )
    assert created.status_code == 200
    environment_id = created.json()["id"]

    response = test_client.post("/api/executions", json={"environment_id": environment_id, "statuses": ["approved"]})
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 0

    listed = test_client.get("/api/executions", params={"page": 1, "size": 10}).json()
    assert listed["total"] >= 1
    item = next(row for row in listed["items"] if row["id"] == body["execution_id"])
    assert item["status"] == "completed"
    assert item["environment_name"] == "本地mock"

    detail = test_client.get(f"/api/executions/{body['execution_id']}")
    assert detail.status_code == 200
    assert detail.json()["execution"]["status"] == "completed"


def test_execution_list_desc_order(client):
    test_client, _ = client
    first = test_client.post("/api/executions", json={"environment_id": None, "statuses": ["approved"]})
    second = test_client.post("/api/executions", json={"environment_id": None, "statuses": ["approved"]})
    assert first.json()["execution_id"] < second.json()["execution_id"]

    listed = test_client.get("/api/executions", params={"page": 1, "size": 1}).json()
    assert listed["items"][0]["id"] == second.json()["execution_id"]
    page_two = test_client.get("/api/executions", params={"page": 2, "size": 1}).json()
    assert page_two["items"][0]["id"] == first.json()["execution_id"]


def test_environment_create_update_no_token_echo(client):
    test_client, _ = client
    created = test_client.post(
        "/api/environments",
        json={
            "name": "dev",
            "base_url": "https://api.demo.test",
            "token": "secret-token",
            "allow_hosts": ["api.demo.test"],
            "timeout": 10,
            "max_response_bytes": 10000,
        },
    )
    assert created.status_code == 200
    assert "secret-token" not in json.dumps(created.json())
    environment_id = created.json()["id"]

    listed = test_client.get("/api/environments").json()
    item = next(row for row in listed if row["id"] == environment_id)
    assert "token" not in item
    assert item["base_url"] == "https://api.demo.test"

    updated = test_client.post(
        "/api/environments",
        json={"name": "dev", "base_url": "https://api2.demo.test", "allow_hosts": ["api2.demo.test"], "timeout": 5},
    )
    assert updated.status_code == 200
    assert updated.json()["id"] == environment_id
    assert updated.json()["base_url"] == "https://api2.demo.test"
    assert updated.json()["timeout"] == 5


def test_execution_with_approved_cases(client):
    test_client, session_factory = client
    response = test_client.post(
        "/api/environments",
        json={"name": "e2e-mock", "allow_writes": True, "base_url": "http://127.0.0.1:9010", "allow_hosts": ["127.0.0.1"]},
    )
    environment_id = response.json()["id"]

    _insert_approved_case(session_factory)
    _insert_approved_case(session_factory, level="P2")

    executed = test_client.post(
        "/api/executions", json={"environment_id": environment_id, "levels": ["P1"], "statuses": ["approved"]}
    )
    assert executed.status_code == 200
    body = executed.json()
    assert body["total"] == 1
    assert body["passed"] == 1
    assert body["failed"] == 0

    listed = test_client.get("/api/executions", params={"page": 1, "size": 10}).json()
    item = next(row for row in listed["items"] if row["id"] == body["execution_id"])
    assert item["total"] == 1
    assert item["passed"] == 1
    assert item["status"] == "completed"

    detail = test_client.get(f"/api/executions/{body['execution_id']}").json()
    assert len(detail["results"]) == 1
    assert detail["results"][0]["status"] == "passed"
    assert detail["results"][0]["duration_ms"] == 12


def test_execution_detail_returns_snapshots(client):
    test_client, session_factory = client
    response = test_client.post(
        "/api/environments",
        json={"name": "snapshot-mock", "allow_writes": True, "base_url": "http://127.0.0.1:9011", "allow_hosts": ["127.0.0.1"]},
    )
    environment_id = response.json()["id"]

    _insert_approved_case(session_factory)

    executed = test_client.post(
        "/api/executions", json={"environment_id": environment_id, "statuses": ["approved"]}
    )
    assert executed.status_code == 200
    execution_id = executed.json()["execution_id"]

    detail = test_client.get(f"/api/executions/{execution_id}").json()
    assert len(detail["results"]) == 1
    row = detail["results"][0]
    assert row["request_snapshot"]["method"] == "POST"
    assert row["response_snapshot"]["status_code"] == 200


def _isolated_target(client):
    response = client.post("/api/environments", json={
        "name": "isolated-mock", "base_url": "http://127.0.0.1:9101", "allow_writes": True,
    })
    assert response.status_code == 200
    return response.json()["id"]


def test_execution_sync_subprocess_crash_marks_failed(client, monkeypatch):
    """同步路径下子进程启动异常（非超时）也必须收敛 failed，不能 500 悬挂。"""
    test_client, session_factory = client
    _insert_approved_case(session_factory)

    def crash_popen(command, cwd, env, stdout, stderr, text, start_new_session):
        raise OSError("pytest binary missing")

    monkeypatch.setattr(runner_service.subprocess, "Popen", crash_popen)
    response = test_client.post("/api/executions", json={"environment_id": _isolated_target(test_client), "statuses": ["approved"]})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "failed"

    with session_factory() as db:
        execution = db.get(Execution, body["execution_id"])
        assert execution.status == "failed"
        assert execution.error_code == "start_failed"
        assert execution.finished_at is not None


def test_list_executions_marks_stale_running_as_failed(client):
    """后台线程丢失的僵尸 running 执行在列表读取时兜底标记 failed。"""
    from datetime import timedelta

    test_client, session_factory = client
    with session_factory() as db:
        db.add(
            Execution(
                status="running",
                total=3,
                case_ids=[1, 2, 3],
                started_at=datetime.utcnow() - timedelta(minutes=30),
            )
        )
        db.commit()
        stale_id = db.query(Execution).first().id

    listed = test_client.get("/api/executions", params={"page": 1, "size": 10}).json()
    item = next(row for row in listed["items"] if row["id"] == stale_id)
    assert item["status"] == "failed"


def test_execution_async_returns_running(client, monkeypatch):
    test_client, session_factory = client
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args

        def start(self):
            pass

    monkeypatch.setattr(runner_service.threading, "Thread", DummyThread)
    response = test_client.post(
        "/api/executions", json={"environment_id": None, "statuses": ["approved"], "wait": False}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert isinstance(body["execution_id"], int)

    with session_factory() as db:
        execution = db.get(Execution, body["execution_id"])
        assert execution.status == "running"
    assert captured["target"] is runner_service.run_execution_background
    # docs/plans/24 C1：线程参数带单用例超时（无环境时 None，动态超时回退全局 request_timeout）
    assert captured["args"] == (body["execution_id"], None, None)


def test_run_execution_background_completes(client, monkeypatch):
    """后台 runner：子进程产出结果后 Execution 收敛 completed，计数正确。"""
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    _insert_approved_case(session_factory, level="P2")

    with session_factory() as db:
        execution, _skipped, _conflict = runner_service._prepare_execution(db, environment_id=_isolated_target(test_client))
        execution_id = execution.id

    class FakeProcess:
        def __init__(self):
            with session_factory() as db:
                case_ids = db.get(Execution, execution_id).case_ids or []
                cases = db.query(TestCase).filter(TestCase.id.in_(case_ids)).all()
                for index, case in enumerate(cases):
                    db.add(
                        ExecutionResult(
                            execution_id=execution_id,
                            case_id=case.id,
                            status="passed" if index == 0 else "failed",
                            duration_ms=7,
                            error_message="",
                            request_snapshot={"method": "GET", "url": f"http://x/{case.id}"},
                            response_snapshot={"status_code": 200, "body": {}},
                            level=case.level,
                            source=case.source_ref,
                        )
                    )
                db.commit()
            self.returncode = 1  # pytest reports one persisted failing assertion
            self.pid = 4242

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return "pytest ok", ""

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(runner_service.subprocess, "Popen", lambda *a, **k: FakeProcess())
    runner_service.run_execution_background(execution_id, session_factory=session_factory)

    with session_factory() as db:
        execution = db.get(Execution, execution_id)
        assert execution.status == "completed"
        assert execution.passed == 1
        assert execution.failed == 1
        assert execution.finished_at is not None
        assert execution.allure_dir.endswith(f"exec-{execution_id}")


def test_run_execution_background_timeout_marks_failed(client, monkeypatch):
    test_client, session_factory = client
    _insert_approved_case(session_factory)

    with session_factory() as db:
        execution, _skipped, _conflict = runner_service._prepare_execution(db, environment_id=_isolated_target(test_client))
        execution_id = execution.id

    class TimeoutProcess:
        def __init__(self):
            self.returncode = None
            self.pid = 4243

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            raise runner_service.subprocess.TimeoutExpired(["pytest"], timeout)

        def wait(self, timeout=None):
            return -9

    monkeypatch.setattr(runner_service.subprocess, "Popen", lambda *a, **k: TimeoutProcess())
    monkeypatch.setattr(runner_service.os, "killpg", lambda *a, **k: None)
    runner_service.run_execution_background(execution_id, session_factory=session_factory)

    with session_factory() as db:
        execution = db.get(Execution, execution_id)
        assert execution.status == "failed"
        assert execution.error_code == "timeout"
        assert execution.finished_at is not None


def test_export_rejects_path_outside_storage(client):
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    response = test_client.post("/api/exports", json={"output": "pytest", "statuses": ["approved"]})
    assert response.status_code == 400
    assert "storage" in response.json()["detail"]


def test_export_ok_with_storage_path(client):
    import pathlib

    test_client, session_factory = client
    _insert_approved_case(session_factory)
    response = test_client.post(
        "/api/exports", json={"output": "storage/exports/api_export_test.py", "statuses": ["approved"]}
    )
    assert response.status_code == 200
    assert response.json()["cases"] == 1
    pathlib.Path(response.json()["output"]).unlink(missing_ok=True)


def test_run_execution_background_nonzero_returncode_marks_failed(client, monkeypatch):
    """pytest 收集失败（非 0 退出且无结果行）必须标 failed，不能显示 completed 0/0。"""
    test_client, session_factory = client
    _insert_approved_case(session_factory)

    with session_factory() as db:
        execution, _skipped, _conflict = runner_service._prepare_execution(db, environment_id=_isolated_target(test_client))
        execution_id = execution.id

    class NonzeroProcess:
        def __init__(self):
            self.returncode = 4
            self.pid = 4244

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return "", "collect error"

        def wait(self, timeout=None):
            return self.returncode

    monkeypatch.setattr(runner_service.subprocess, "Popen", lambda *a, **k: NonzeroProcess())
    runner_service.run_execution_background(execution_id, session_factory=session_factory)

    with session_factory() as db:
        execution = db.get(Execution, execution_id)
        assert execution.status == "failed"
        assert execution.error_code == "subprocess_failed"
        assert execution.return_code == 4
        assert "collect error" in execution.error_summary
        assert execution.finished_at is not None


def test_execution_timeout_scales_with_case_count(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "request_timeout", 30)
    from app.runner import service as runner_service

    # 少量用例保底 600s；数量越多超时线性放大；2 小时封顶
    assert runner_service._execution_timeout(5) == 600
    assert runner_service._execution_timeout(50) == 50 * 35 + 120
    assert runner_service._execution_timeout(400) == 7200


def test_legacy_ticket_ids_hidden_on_default_filtered_and_summary_reads(client):
    http, factory = client
    marker = "LEGACY-TICKET-X830"
    with factory() as db:
        now = datetime.utcnow()
        run = Execution(name="历史票据", case_ids=[9], total=1, failed=1, passed=0, status="completed",
                        started_at=now, finished_at=now, return_code=1)
        db.add(run)
        db.flush()
        item = {"assertion":1,"kind":"jsonpath","reason":"VALUE_MISMATCH","field":"编号",
                "path":"$.tickets[0].id","expected":{"state":"visible","value":marker},
                "actual":{"state":"visible","value":3},"delta":99}
        response = {"status_code":200,"body":{"tickets":[{"id":marker,"verified":False}],"copy":marker},
                    "assertion_diagnostics_v1":{"version":1,"step":1,"failed_total":1,"items":[item]}}
        req = {"method":"GET","url":"https://example.invalid/"+marker,"case_version":1}
        db.add(ExecutionResult(execution_id=run.id, case_id=9, status="failed", duration_ms=10,
                               error_message="不一致 "+marker, request_snapshot=req, response_snapshot=response))
        db.commit()
        eid = run.id
    for params in ({}, {"include_diagnostics":True}, {"include_diagnostics":True,"status":"passed","size":1}):
        reply = http.get(f"/api/executions/{eid}", params=params)
        assert reply.status_code == 200
        assert marker not in reply.text
        data = reply.json()
        if params:
            summary = data["first_failure"]["diagnostics"]
            assert summary["step"] == 1 and "delta" not in summary["items"][0]
            assert summary["items"][0]["expected"]["state"] == "hidden"
        if not params.get("status"):
            result = data["results"][0]
            assert result["response_snapshot"]["body"]["tickets"] == [{"id":"***","verified":False}]
            assert result["request_snapshot"]["case_version"] == 1
    with factory() as db:
        assert db.query(ExecutionResult).filter_by(execution_id=eid).one().response_snapshot == response
