"""Synthetic API-run scope and dispatch contracts; never uses a production database."""
import importlib
import json
import os
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.db import Base, configure_sqlite_engine
from app.models import Environment, Execution, ExecutionResult, Project, TestCase
from app.runner import service


@pytest.fixture()
def factory(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'contract.db'}")
    configure_sqlite_engine(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(service.settings, "allure_results_dir", str(tmp_path / "allure"))
    monkeypatch.setattr(service.settings, "database_url", f"sqlite:///{tmp_path / 'contract.db'}")
    monkeypatch.setattr("app.core.db.SessionLocal", factory)
    monkeypatch.delenv("ATP_RUN_EXECUTION_ID", raising=False)
    yield factory
    engine.dispose()


def seed(factory, *, project_id=None, status="approved", level="P1", **values):
    with factory() as db:
        case = TestCase(test_point_id=1, name="Synthetic approved request", project_id=project_id,
                        status=status, level=level, case_type="api", version=1,
                        request={"method": "GET", "path": "/before"},
                        assertions=[{"type": "status_code", "expect": 200}], **values)
        db.add(case)
        db.commit()
        return case.id


def environment(factory, project_id=None):
    with factory() as db:
        if project_id is not None and db.get(Project, project_id) is None:
            db.add(Project(id=project_id, name=f"Synthetic project {project_id}"))
        row = Environment(name="Synthetic environment", project_id=project_id,
                          base_url="http://127.0.0.1:8129", static_token="synthetic-private-token",
                          allow_hosts=["127.0.0.1"], timeout=2)
        db.add(row)
        db.commit()
        return row.id


def prepared(factory, environment_id=None):
    with factory() as db:
        execution, *_ = service._prepare_execution(db, environment_id=environment_id)
        return execution.id


def load(factory, monkeypatch, execution_id):
    engine = importlib.import_module("app.runner.test_engine")
    monkeypatch.setattr(engine, "SessionLocal", factory)
    for name, value in service._subprocess_env(execution_id).items():
        if name.startswith("ATP_RUN_"):
            monkeypatch.setenv(name, value)
    return engine, engine._load()


def test_environment_scope_and_all_skip_counts_share_levels(factory):
    selected = seed(factory, project_id=1)
    seed(factory, project_id=2)
    seed(factory)
    seed(factory, project_id=1, stale=True)
    seed(factory, project_id=2, stale=True)
    seed(factory, project_id=1, stale=True, level="P2")
    seed(factory, project_id=1, meta={"conflicts": [{"acked": False}]})
    seed(factory, project_id=2, meta={"conflicts": [{"acked": False}]})
    env_id = environment(factory, 1)
    with factory() as db:
        run, stale, conflict = service._prepare_execution(db, environment_id=env_id, levels=["P1"])
        assert run.case_ids == [selected]
        assert run.project_id == 1
        assert (stale, conflict) == (1, 1)


@pytest.mark.parametrize("with_environment", [False, True])
def test_unassigned_scope_never_means_all_projects(factory, with_environment):
    selected = seed(factory)
    seed(factory, project_id=1)
    env_id = environment(factory) if with_environment else None
    with factory() as db:
        run, *_ = service._prepare_execution(db, environment_id=env_id, project_id=999)
        assert run.case_ids == [selected]
        assert run.project_id is None


@pytest.mark.parametrize("statuses", [("draft",), ("approved", "draft"), ("rejected",), ()])
def test_review_policy_cannot_be_overridden(factory, statuses):
    seed(factory, status="draft")
    with factory() as db:
        with pytest.raises(ValueError, match="approved|已通过"):
            service._prepare_execution(db, statuses=statuses)
        assert db.query(Execution).count() == 0


def test_preview_is_read_only_and_changed_selection_refuses_creation(factory):
    seed(factory)
    with factory() as db:
        preview = service.preview_execution(db)
        assert preview["total"] == 1
        assert len(preview["selection_digest"]) == 64
        assert db.query(Execution).count() == 0
    seed(factory)
    with factory() as db:
        with pytest.raises(service.ExecutionSelectionChangedError):
            service._prepare_execution(db, expected_selection_digest=preview["selection_digest"])
        assert db.query(Execution).count() == 0


def test_manifest_keeps_only_identifiers_and_keyed_digests(factory, monkeypatch):
    # 只固定这一份合成清单的随机输入。随机摘要偶然含端口数字 8129 时，
    # 原文泄露检查会误报。保留原断言，另核对实际落盘字段白名单。
    from types import SimpleNamespace
    from app.runner import input_contract
    monkeypatch.setattr(input_contract, "secrets", SimpleNamespace(token_hex=lambda n: "a7" * n))
    seed(factory)
    execution_id = prepared(factory, environment(factory))
    fields = service._subprocess_env(execution_id)
    path = fields["ATP_RUN_INPUT_MANIFEST"]
    assert os.stat(path).st_mode & 0o777 == 0o600
    raw = open(path, encoding="utf-8").read()
    assert "synthetic-private-token" not in raw
    assert "/before" not in raw and "8129" not in raw
    assert fields["ATP_RUN_INPUT_KEY"] not in raw
    assert len(json.loads(raw)["cases"]) == 1
    manifest = json.loads(raw)
    assert set(manifest) == {"schema_version", "execution_id", "execution_mode", "environment_id",
                             "project_id", "environment_digest", "cases", "signature"}
    assert set(manifest["cases"][0]) == {"id", "version", "digest"}
    assert sum(len(k) + len(v) for k, v in fields.items() if k.startswith("ATP_RUN_")) < 2048


@pytest.mark.parametrize("field,value", [
    ("request", {"method": "POST", "path": "/changed"}),
    ("assertions", []), ("version", 2), ("status", "draft"),
    ("stale", True), ("deleted_at", datetime(2026, 12, 16)),
    ("project_id", 2), ("meta", {"conflicts": [{"acked": False}]}),
])
def test_case_change_before_load_never_dispatches(factory, monkeypatch, field, value):
    case_id = seed(factory)
    execution_id = prepared(factory, environment(factory))
    with factory() as db:
        setattr(db.get(TestCase, case_id), field, value)
        db.commit()
    engine, data = load(factory, monkeypatch, execution_id)
    monkeypatch.setattr(engine, "execute_case", lambda *a, **k: pytest.fail("changed case was dispatched"))
    result = engine._execute_prepared_case(data, data.cases[0])
    assert result["status"] == "error"
    assert "未发送请求" in result["error_message"]


@pytest.mark.parametrize("field,value", [
    ("base_url", "http://127.0.0.1:8130"), ("static_token", "synthetic-replacement-token"),
    ("allow_hosts", []), ("timeout", 9), ("max_response_bytes", 2048),
    ("project_id", 2), ("deleted_at", datetime(2026, 12, 16)),
])
def test_environment_change_after_load_never_dispatches(factory, monkeypatch, field, value):
    seed(factory)
    env_id = environment(factory)
    execution_id = prepared(factory, env_id)
    engine, data = load(factory, monkeypatch, execution_id)
    with factory() as db:
        setattr(db.get(Environment, env_id), field, value)
        db.commit()
    monkeypatch.setattr(engine, "execute_case", lambda *a, **k: pytest.fail("changed environment was dispatched"))
    result = engine._execute_prepared_case(data, data.cases[0])
    assert result["status"] == "error"
    assert "未发送请求" in result["error_message"]


def test_second_case_revoked_after_first_dispatch_is_blocked(factory, monkeypatch):
    first = seed(factory)
    second = seed(factory)
    execution_id = prepared(factory, environment(factory))
    engine, data = load(factory, monkeypatch, execution_id)
    sent = []
    def execute(request, assertions, **kwargs):
        sent.append(request)
        with factory() as db:
            db.get(TestCase, second).status = "rejected"
            db.commit()
        return {"status": "passed", "duration_ms": 1, "error_message": "", "request_snapshot": {}, "response_snapshot": {}}
    monkeypatch.setattr(engine, "execute_case", execute)
    assert [case.id for case in data.cases] == [first, second]
    assert engine._execute_prepared_case(data, data.cases[0])["status"] == "passed"
    assert engine._execute_prepared_case(data, data.cases[1])["status"] == "error"
    assert len(sent) == 1


def test_cancel_checkpoint_never_dispatches(factory, monkeypatch):
    seed(factory)
    execution_id = prepared(factory)
    engine, data = load(factory, monkeypatch, execution_id)
    with factory() as db:
        db.get(Execution, execution_id).status = "cancelled"
        db.commit()
    monkeypatch.setattr(engine, "execute_case", lambda *a, **k: pytest.fail("cancelled run was dispatched"))
    assert engine._execute_prepared_case(data, data.cases[0])["status"] == "error"


def test_archived_project_after_load_never_dispatches(factory, monkeypatch):
    seed(factory, project_id=1)
    execution_id = prepared(factory, environment(factory, 1))
    engine, data = load(factory, monkeypatch, execution_id)
    with factory() as db:
        db.get(Project, 1).status = "archived"
        db.commit()
    monkeypatch.setattr(engine, "execute_case", lambda *a, **k: pytest.fail("archived project was dispatched"))
    result = engine._execute_prepared_case(data, data.cases[0])
    assert result["status"] == "error" and "已归档" in result["error_message"]


@pytest.mark.parametrize("action", ["missing", "tampered"])
def test_missing_or_tampered_manifest_fails_closed(factory, monkeypatch, action):
    seed(factory)
    execution_id = prepared(factory)
    path = service._subprocess_env(execution_id)["ATP_RUN_INPUT_MANIFEST"]
    if action == "missing":
        os.rename(path, path + ".retained")
    else:
        with open(path, "w", encoding="utf-8") as stream:
            stream.write('{"execution_id":999}')
    with pytest.raises(RuntimeError, match="执行输入"):
        load(factory, monkeypatch, execution_id)


def test_zero_exit_with_missing_result_is_not_completed(factory, monkeypatch):
    seed(factory)
    execution_id = prepared(factory)
    class EmptyProcess:
        pid = 999999
        returncode = 0
        def communicate(self, timeout=None):
            return "no tests collected", ""
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: EmptyProcess())
    with factory() as db:
        service._run_subprocess_and_finalize(db, db.get(Execution, execution_id))
        db.expire_all()
        run = db.get(Execution, execution_id)
        assert run.status == "failed"
        assert run.error_code == "incomplete_results"


def test_real_pytest_subprocess_uses_verified_inputs_without_secret_evidence(factory):
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append((self.path, self.headers.get("Authorization"), self.headers.get("X-Api-Key")))
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass
    target = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=target.serve_forever, daemon=True)
    thread.start()
    try:
        case_id = seed(factory)
        env_id = environment(factory)
        with factory() as db:
            db.get(Environment, env_id).base_url = f"http://127.0.0.1:{target.server_port}"
            db.get(TestCase, case_id).request = {"method": "GET", "path": "/before",
                                               "headers": {"X-Api-Key": "synthetic-inline-request-secret"}}
            db.commit()
            preview = service.preview_execution(db, environment_id=env_id)
            result = service.run_execution(db, environment_id=env_id,
                                           expected_selection_digest=preview["selection_digest"])
            assert result["status"] == "completed", result
            assert (result["total"], result["passed"], result["failed"]) == (1, 1, 0)
        assert calls == [("/before", "Bearer synthetic-private-token", "synthetic-inline-request-secret")]
        from pathlib import Path
        evidence = list(Path(service.settings.allure_results_dir).rglob("*.json"))
        assert any("input-contract-" in item.name for item in evidence)
        assert any("-result.json" in item.name for item in evidence)
        for item in evidence:
            raw = item.read_text(encoding="utf-8")
            assert "synthetic-private-token" not in raw
            assert "synthetic-inline-request-secret" not in raw
    finally:
        target.shutdown()
        target.server_close()
        thread.join(timeout=5)


def test_result_recording_waits_for_sqlite_writer_without_losing_result(factory, monkeypatch):
    seed(factory)
    execution_id = prepared(factory)
    engine, data = load(factory, monkeypatch, execution_id)
    attempted = threading.Event()
    errors = []
    database_engine = factory.kw["bind"]
    def before_execute(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO execution_result"):
            attempted.set()
    event.listen(database_engine, "before_cursor_execute", before_execute)
    result = {"status": "passed", "duration_ms": 1, "error_message": "", "request_snapshot": {}, "response_snapshot": {}}
    def record():
        try:
            engine._record(execution_id, data.cases[0], result)
        except Exception as exc:
            errors.append(type(exc).__name__)
    holder = database_engine.connect()
    holder.exec_driver_sql("BEGIN IMMEDIATE")
    worker = threading.Thread(target=record)
    try:
        worker.start()
        assert attempted.wait(5), "recording never reached the contended insert"
    finally:
        holder.rollback()
        holder.close()
        worker.join(timeout=5)
        event.remove(database_engine, "before_cursor_execute", before_execute)
    assert not worker.is_alive() and not errors
    with factory() as db:
        assert db.query(ExecutionResult).filter_by(execution_id=execution_id).count() == 1


def completed_process(factory, execution_id, returncode=0, result_status="passed"):
    with factory() as db:
        row = db.get(Execution, execution_id)
        for case_id in row.case_ids:
            db.add(ExecutionResult(execution_id=execution_id, case_id=case_id, status=result_status))
        db.commit()
    class Process:
        pid = 999999
        def __init__(self):
            self.returncode = returncode
        def communicate(self, timeout=None):
            return "synthetic process result", ""
        def poll(self):
            return self.returncode
    return Process()


def test_sync_startup_poll_keeps_live_execution_running(factory, monkeypatch):
    seed(factory)
    checks = []
    def popen(*args, **kwargs):
        with factory() as db:
            checks.append(service._fixup_stale_executions(db))
        return completed_process(factory, int(kwargs["env"]["ATP_RUN_EXECUTION_ID"]))
    monkeypatch.setattr(service.subprocess, "Popen", popen)
    with factory() as db:
        result = service.run_execution(db)
    assert checks == [0]
    assert result["status"] == "completed"


def test_background_startup_poll_keeps_live_execution_running(factory, monkeypatch):
    seed(factory)
    checks = []
    class ScheduledThread:
        def __init__(self, *, target, args, daemon):
            self.target, self.args = target, args
        def is_alive(self):
            return False
        def start(self):
            # Deterministically yield to a poll after the HTTP handler releases
            # its lock, before the new worker starts executing Python code.
            with factory() as db:
                checks.append(service._fixup_stale_executions(db))
            self.target(*self.args)
    monkeypatch.setattr(service.threading, "Thread", ScheduledThread)
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: completed_process(factory, int(k["env"]["ATP_RUN_EXECUTION_ID"])))
    with factory() as db:
        result = service.start_execution(db)
        db.expire_all()
        status = db.get(Execution, result["execution_id"]).status
    assert checks == [0]
    assert status == "completed"


@pytest.mark.parametrize("returncode", [0, 1, 2, 3, 4, 5, -15])
def test_pytest_infrastructure_exit_codes_never_become_completed(factory, monkeypatch, returncode):
    seed(factory)
    execution_id = prepared(factory)
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: completed_process(
        factory, execution_id, returncode, "failed" if returncode == 1 else "passed"))
    with factory() as db:
        service._run_subprocess_and_finalize(db, db.get(Execution, execution_id))
        db.expire_all()
        run = db.get(Execution, execution_id)
        assert run.status == ("completed" if returncode in (0, 1) else "failed")
        if returncode not in (0, 1):
            assert run.error_code == "subprocess_failed"
            assert run.return_code == returncode


@pytest.mark.parametrize("terminal", ["completed", "cancelled", "failed"])
def test_stale_poll_never_overwrites_a_concurrent_terminal_state(factory, monkeypatch, terminal):
    seed(factory)
    execution_id = prepared(factory)
    def stopped_after_completion(_):
        # The list query already read running; worker/cancellation commits a
        # terminal state before the subsequent liveness check observes exit.
        with factory() as writer:
            row = writer.get(Execution, execution_id)
            row.status = terminal
            row.error_code = "original-terminal-reason"
            writer.commit()
        return False
    monkeypatch.setattr(service, "execution_alive", stopped_after_completion)
    with factory() as db:
        assert service._fixup_stale_executions(db) == 0
        db.expire_all()
        row = db.get(Execution, execution_id)
        assert row.status == terminal
        assert row.error_code == "original-terminal-reason"


@pytest.mark.parametrize("returncode,status", [(1,"passed"), (0,"failed"), (0,"other")])
def test_final_worker_exit_must_agree_with_persisted_outcome(factory, monkeypatch, returncode, status):
    seed(factory)
    execution_id = prepared(factory)
    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: completed_process(
        factory, execution_id, returncode, status))
    with factory() as db:
        service._run_subprocess_and_finalize(db, db.get(Execution, execution_id))
        db.expire_all()
        run = db.get(Execution, execution_id)
        assert run.status == "failed" and run.return_code == returncode
        assert run.error_code == "result_exit_mismatch"
