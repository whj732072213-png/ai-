"""Synthetic P0 regressions for assertion truth, outbound decisions and portable exports."""
import json
import runpy
from urllib.parse import quote

import httpx
import pytest

from app.api.routes import EnvironmentIn, create_environment
from app.casegen import exporter
from app.models import Environment, Execution, TestCase
from app.runner import executor, service
from tests.test_p0_evidence import add_case, db


def invoke(monkeypatch, payload, assertions, request=None, *, token=""):
    monkeypatch.setattr(executor, "_request_with_limit", lambda *a, **kw: (
        200, httpx.Headers(), json.dumps(payload).encode(), False))
    return executor.execute_case(request or {"path": "/verify"}, assertions,
        base_url="http://127.0.0.1", token=token, allow_hosts=["127.0.0.1"])


@pytest.mark.parametrize("actual, expected", [(0, False), (True, 1), ([True], [1]), ({"count": 0}, {"count": False})])
def test_json_types_are_not_interchangeable(monkeypatch, actual, expected):
    result = invoke(monkeypatch, {"refund": actual}, [{"type":"jsonpath", "path":"$.refund", "expect": expected}])
    assert result["status"] == "failed"


@pytest.mark.parametrize("assertion", [
    {"type":"jsonpath", "path":"$.refund"}, {"type":"contains", "expect":""},
    {"type":"contains", "expect":"  "}, {"type":"status_not_in", "expect":[]},
    {"type":"status_not_in", "expect":["500"]}, {"type":"schema", "expect":{}},
    {"type":"schema", "expect":{"type":"invalid"}}, {"type":"unknown"}, None,
])
def test_bad_assertion_stops_before_request(monkeypatch, assertion):
    monkeypatch.setattr(executor, "_request_with_limit", lambda *a, **k: pytest.fail("invalid assertion sent"))
    result = executor.execute_case({"method":"POST", "path":"/"}, [assertion],
        base_url="http://127.0.0.1", token="", allow_hosts=["127.0.0.1"])
    assert result["status"] == "error"


def test_token_is_removed_across_headers_query_body_and_encoded_path(monkeypatch):
    secret = "DEMO +/CREDENTIAL"
    request = {"path_template": "/auth/{token}", "path_params": {"token": {"value":secret}},
               "headers":{"X-User-Password":secret, "X-Other":secret}, "query":{"q":secret},
               "body":{"nested":{"session":secret}}, "mutation":{"before":secret}}
    result = invoke(monkeypatch, {"echo":quote(secret, safe="")}, [{"type":"status_code", "expect":200}], request)
    assert result["status"] == "passed"
    assert "CREDENTIAL" not in json.dumps(result)


def test_contains_diagnostic_does_not_reveal_literal(monkeypatch):
    result = invoke(monkeypatch, {}, [{"type":"contains","expect":"SYNTHETIC_PRIVATE_TEXT"}])
    assert result["status"] == "failed"
    assert "SYNTHETIC_PRIVATE_TEXT" not in result["error_message"]


@pytest.mark.parametrize("method", ["POST", "put", "DELETE", "PATCH", "{{method}}"])
def test_write_requires_isolation_before_creating_a_run(db, method):
    c = add_case(db, request={"path":"/", "method":method})
    with pytest.raises(service.ExecutionPolicyError, match="隔离"):
        service._prepare_execution(db, environment_id=1, case_ids=[c.id])
    assert not db.query(Execution).count()


def test_write_grant_cannot_travel_to_other_target(db):
    c = add_case(db, request={"method":"DELETE", "path":"/item"})
    row = create_environment(EnvironmentIn(id=1, name="stage", project_id=1,
        base_url="http://127.0.0.1", token="LOCAL_DEMO", allow_writes=True), db)
    assert row["allow_writes"]
    preview = service.preview_execution(db, environment_id=1, case_ids=[c.id])
    assert preview["selection_digest"]
    updated = create_environment(EnvironmentIn(id=1, name="stage", project_id=1, base_url="http://127.0.0.1:8199"), db)
    assert not updated["allow_writes"]
    assert not db.get(Environment, 1).static_token
    with pytest.raises(service.ExecutionPolicyError):
        service.preview_execution(db, environment_id=1, case_ids=[c.id])


def test_implicit_upsert_cannot_move_project(db):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        create_environment(EnvironmentIn(name="stage", project_id=2, base_url="http://127.0.0.1"), db)
    assert db.get(Environment, 1).project_id == 1


def test_pytest_export_obeys_environment_and_refuses_empty_selection(db, monkeypatch, tmp_path):
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    add_case(db, request={"method":"GET", "path":"/verify"})
    foreign = add_case(db, project_id=2, name="FOREIGN_ONLY")
    dest = tmp_path / "test_scope.py"
    out = exporter.export_pytest(db, output=str(dest), environment_id=1)
    assert out["cases"] == 1 and "FOREIGN_ONLY" not in dest.read_text()
    for ids in ([], [foreign.id]):
        with pytest.raises(ValueError):
            exporter.export_pytest(db, output=str(dest), environment_id=1, case_ids=ids)


def test_pytest_export_refuses_embedded_credential(db, monkeypatch, tmp_path):
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    add_case(db, request={"method":"GET", "headers":{"X-Api-Key":"LOCAL_DEMO"}})
    with pytest.raises(ValueError):
        exporter.export_pytest(db, output=str(tmp_path/"secret.py"), environment_id=1)
    assert not (tmp_path/"secret.py").exists()


@pytest.mark.parametrize("body, assertion", [
    (b"{}", {"type":"jsonpath", "path":"$.refund", "expect":None}),
    (b'{"refund":false}', {"type":"jsonpath", "path":"$.refund", "expect":0}),
    (b"", {"type":"schema","expect":{"type":"object"}}),
])
def test_exported_assertions_do_not_false_pass(db, monkeypatch, tmp_path, body, assertion):
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    add_case(db, request={"method":"GET", "path":"/verify"}, assertions=[assertion])
    out = exporter.export_pytest(db, output=str(tmp_path/"test_generated.py"), environment_id=1)
    generated = runpy.run_path(out["output"])
    monkeypatch.setattr(httpx, "request", lambda *a, **k: httpx.Response(200, content=body))
    with pytest.raises(AssertionError):
        generated["_run"](generated["CASES"][0])


def test_write_grant_revoked_between_preview_and_dispatch(db):
    from app.runner import input_contract
    from app.models import Project
    case = add_case(db, request={"method":"DELETE","path":"/demo"})
    env = db.get(Environment, 1)
    env.isolation_tag = "isolated"
    run = Execution(status="running", project_id=1, environment_id=1, case_ids=[case.id])
    db.add(run)
    db.flush()
    key = "ab" * 32
    contract = {"cases":[{"id":case.id, "digest":input_contract.case_digest(case,key)}],
                "project_id":1, "environment_id":1, "environment_digest":input_contract.environment_digest(env,key)}
    project = db.get(Project,1)
    assert input_contract.dispatch_error(run,case,env,contract,key,project) is None
    env.isolation_tag = "test"
    assert "未发送" in input_contract.dispatch_error(run,case,env,contract,key,project)


def test_project_change_can_never_reuse_another_environment_by_name(db):
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        create_environment(EnvironmentIn(name="stage", base_url="http://127.0.0.1"), db)


def test_json_array_index_does_not_accept_a_string(monkeypatch):
    assertion = {"type":"jsonpath", "path":"$.tickets[0]", "expect":"A"}
    assert invoke(monkeypatch, {"tickets":"A"}, [assertion])["status"] == "failed"
    assert invoke(monkeypatch, {"tickets":["A"]}, [assertion])["status"] == "passed"


def test_inline_query_never_persists_in_snapshot_or_script(db, monkeypatch, tmp_path):
    request = {"method":"GET", "path_template":"/check?token=LOCAL_PRIVATE_TEXT"}
    status = [{"type":"status_code","expect":200}]
    result = invoke(monkeypatch, {"echo":"LOCAL_PRIVATE_TEXT"}, status, request)
    assert "LOCAL_PRIVATE_TEXT" not in json.dumps(result)
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    add_case(db, request=request)
    with pytest.raises(ValueError):
        exporter.export_pytest(db, output=str(tmp_path/"secret.py"), environment_id=1)
