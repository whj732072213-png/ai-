"""Read-only P2 scope, independent of any running platform or remote model."""
from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.api.reports import reports_router
from app.core.db import Base, configure_sqlite_engine, get_db
from app.models import (
    ApiSpec, Document, E2EScenario, E2ESourceScan, Environment, Execution, Project, Requirement, TestCase, TestPoint,
)
from app.runner import service

URL = "/api/reports/impact"
INPUT = {"project_id": 1, "requirement_ids": [1], "operations": ["GET /credits"],
         "files": ["src/credits.ts"], "before_id": 2, "after_id": 3}
OK = [{"type": "jsonpath", "path": "$.balance", "expect": 25}]


def api(ident, path="/credits", **values):
    return TestCase(**{"id": ident, "test_point_id": 1, "name": f"核对 {ident}", "status": "approved",
                       "project_id": 1, "requirement_id": 1, "assertions": OK,
                       "request": {"method": "GET", "path": path}, **values})


@pytest.fixture()
def sandbox(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'impact.db'}")
    configure_sqlite_engine(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        db.add_all([Project(id=1, name="本项目"), Project(id=2, name="其他项目"),
                    Project(id=3, name="已归档", status="archived")])
        db.flush()
        for i in range(1, 6):
            db.add(Document(id=i, name=f"材料{i}", project_id=2 if i == 4 else 1,
                            doc_type="text" if i == 1 else "openapi", content_hash=str(i), raw="raw-hidden",
                            deleted_at=datetime.utcnow() if i == 5 else None))
        db.flush()
        db.add_all([Requirement(id=1, project_id=1, document_id=1, review_status="approved", title="核对"),
                    Requirement(id=2, project_id=2, document_id=4, review_status="approved", title="other-hidden")])
        db.flush()
        for i, doc, path, kind in [(1, 2, "/credits", "string"), (2, 3, "/credits", "number"),
                                    (3, 2, "/fixed", "number"), (4, 3, "/fixed", "number")]:
            db.add(ApiSpec(id=i, document_id=doc, spec_hash=str(i), operation_id=path, path=path, method="GET",
                           response_schema={"properties": {"balance": {"type": kind, "description": f"note{i}"}}},
                           responses={"200": {"description": f"desc{i}"}}))
        db.flush()
        db.add_all([TestPoint(id=1, title="新", project_id=1, requirement_id=1, review_status="approved", api_spec_id=2),
                    TestPoint(id=2, title="旧", project_id=1, requirement_id=1, review_status="approved", api_spec_id=1),
                    TestPoint(id=3, title="独立", project_id=1, review_status="approved"),
                    E2ESourceScan(id=1, project_id=1, commit="abc1234", warnings=[], candidates=[{
                        "source_refs": [{"file": "src/credits.ts", "line": 3}],
                        "api": {"method": "get", "path": "/credits"}, "imported_scenario_id": 8}]),
                    E2ESourceScan(id=2, project_id=2, commit="foreign", candidates=[]),
                    E2EScenario(id=8, project_id=1, name="页面查询", code="WEB_8")])
        db.flush()
        db.add_all([api(1, request={"method": "GET", "path": "/credits", "body": {"extra": "body-hidden"}}),
                    api(2, status="draft"), api(3, stale=True), api(4, case_type="functional"),
                    api(5, test_point_id=2), api(6, project_id=2, name="other-hidden", requirement_id=2),
                    api(7, deleted_at=datetime.utcnow()), api(8, "/fixed", test_point_id=3, requirement_id=None)])
        db.commit()
    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def observe(_conn, _cursor, sql, *_args):
        if sql.strip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
            statements.append(sql)

    def session():
        with factory() as db:
            yield db

    app = FastAPI()
    app.include_router(reports_router)
    app.dependency_overrides[get_db] = session
    with TestClient(app) as client:
        yield client, factory, statements
    engine.dispose()


def report(client, scope=INPUT):
    response = client.post(URL, json=scope)
    assert response.status_code == 200, response.text
    assert "-hidden" not in response.text
    data = response.json()
    assert data["release_authorized"] is False
    return data


def confirm(client, result, ids, scope=INPUT):
    return client.post(URL + "/confirm", json={"scope": scope, "fingerprint": result["fingerprint"], "case_ids": ids})


def test_scoped_explanations_and_precise_transfer(sandbox):
    client, _, writes = sandbox
    info = client.get(URL + "/options", params={"project_id": 1}).json()
    assert [row["id"] for row in info["documents"]] == [3, 2]
    assert info["scan_id"] == 1 and info["commit"] == "abc1234"
    result = report(client)
    rows = {(row["kind"], row["id"]): row for row in result["candidates"]}
    assert len(rows) == len(result["candidates"]) == 6
    assert {key for key, row in rows.items() if row["selectable"]} == {("api", 1)}
    assert len(rows["api", 1]["reasons"]) == 4
    assert rows["web", 8]["blockers"] and rows["functional", 4]["blockers"]
    assert "balance" in str(result["changes"]) and "/fixed" not in str(result["changes"])
    assert confirm(client, result, [1]).json() == {"project_id": 1, "case_ids": [1], "fingerprint": result["fingerprint"]}
    for ids in ([], [1, 1], [1, 2], [5], [1, 8], [6], [True], [1] * 201):
        assert confirm(client, result, ids).status_code in (400, 409, 422)
    assert not writes


@pytest.mark.parametrize("change", ["edited", "revoked", "unbound", "document", "scan", "project", "assertions"])
def test_stale_confirmation_never_hands_off(sandbox, change):
    client, factory, _ = sandbox
    previous = report(client)
    with factory() as db:
        if change == "edited":
            db.get(TestCase, 1).request = {"method": "GET", "path": "/credits", "query": {"q": "new"}}
        elif change == "revoked":
            db.get(TestPoint, 1).review_status = "draft"
        elif change == "unbound":
            db.get(TestCase, 1).requirement_id = None
        elif change == "document":
            db.get(Document, 3).deleted_at = datetime.utcnow()
        elif change == "scan":
            db.add(E2ESourceScan(project_id=1, candidates=[]))
        elif change == "project":
            db.get(Project, 1).status = "archived"
        else:
            db.get(TestCase, 1).assertions = [{"type": "jsonpath", "path": "$.balance", "expect": 26}]
        db.commit()
    assert confirm(client, previous, [1]).status_code == 409


@pytest.mark.parametrize("patch", [
    {"assertions": [{"type": "status_code", "expect": 200}]},
    {"assertions": [{"type": "jsonpath", "path": "$.status", "expect": "accepted"}]},
    {"assertions": [{"type": "jsonpath", "path": "$.id", "expect": "id-hidden"}]},
    {"assertions": [{"type": "jsonpath", "path": "$.balance", "expect": "{{previous}}"}]},
    {"assertions": [{"type": "unknown", "expect": 1}]},
    {"request": {"method": "GET", "path": "/credits", "extract": [{"name": "n", "path": "$.id"}]}},
    {"request": {"method": "GET", "path": "/credits", "headers": {"Authorization": "Bearer key-hidden"}}},
    {"request": {"method": "GET", "path": "/credits?token=key-hidden"}},
    {"request": {"method": "GET", "path": "/other"}},
    {"request": {"method": "GET", "path": "/credits", "body": {"ref": "{{unknown}}"}}},
    {"meta": {"conflicts": [{"acked": False}]}}, {"meta": {"semantic_review": {}}},
])
def test_bad_candidates_visible_but_never_selectable(sandbox, patch):
    client, factory, _ = sandbox
    with factory() as db:
        case = db.get(TestCase, 1)
        for field, value in patch.items():
            setattr(case, field, value)
        db.commit()
    result = report(client)
    first = next(row for row in result["candidates"] if row["id"] == 1)
    assert first["blockers"] and not first["selectable"]
    assert confirm(client, result, [1]).status_code in (400, 409)


@pytest.mark.parametrize("scope", [
    {}, {"operations": ["GET https://a.example"]}, {"operations": ["GET /a/../b"]},
    {"operations": ["GET /a?token=xyz"]}, {"files": ["../outside"]}, {"files": ["/tmp/secret"]},
    {"files": ["C:\\work"]}, {"files": ["a/./test.py"]}, {"requirement_ids": [True]},
    {"before_id": 2}, {"before_id": 3, "after_id": 3}, {"before_id": 2, "after_id": 4},
    {"before_id": 2, "after_id": 5}, {"before_id": 1, "after_id": 2},
    {"project_id": 3, "requirement_ids": [1]}, {"operations": ["GET /x"] * 201},
])
def test_reject_bad_scope(sandbox, scope):
    client, _, _ = sandbox
    response = client.post(URL, json={"project_id": 1, **scope})
    assert response.status_code in (400, 404, 422), response.text


def test_no_scan_and_unmapped_inputs_are_explicit_gaps(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.query(E2ESourceScan).filter_by(project_id=1).delete()
        db.commit()
    data = report(client, {"project_id": 1, "files": ["src/credits.ts"],
                           "operations": ["POST /credits"], "requirement_ids": [2, 999]})
    assert not data["candidates"]
    assert all(x in str(data["gaps"]) for x in ["src/credits.ts", "POST /credits", "999", "需求编号 2"])


def test_changed_operations_only_and_machine_safe_reasons(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.add_all([ApiSpec(document_id=2, spec_hash="old", operation_id="retired", method="GET", path="/retired"),
                    ApiSpec(document_id=3, spec_hash="new", operation_id="created", method="POST", path="/new"),
                    api(9, "/retired", test_point_id=3, requirement_id=None)])
        db.get(ApiSpec, 2).request_body_schema = {"properties": {"token": {"default": "token-hidden"}}}
        db.get(ApiSpec, 2).security = {"schemes": {"auth-hidden": {"key": "secret-hidden"}}}
        db.commit()
    result = report(client, {"project_id": 1, "before_id": 2, "after_id": 3})
    assert all(text in str(result["changes"]) for text in ("/retired", "删除", "新增", "/new", "balance"))
    assert "/new" in str(result["gaps"])
    assert not any(row["id"] == 8 for row in result["candidates"])
    assert not next(row for row in result["candidates"] if row["id"] == 9)["selectable"]


def test_source_snapshot_exact_file_and_template_only(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.add(api(9, test_point_id=3, requirement_id=None,
                   request={"method": "GET", "path_template": "/path/{row}", "path_params": {"row": "value-hidden"}}))
        db.add(E2ESourceScan(project_id=1, candidates=[{
            "source_refs": [{"file": "src/new.ts"}], "api": {"method": "GET", "path": "/path/${id}"}
        }]))
        db.commit()
    result = report(client, {"project_id": 1, "files": ["src/new.ts", "new.ts"]})
    assert [row["id"] for row in result["candidates"]] == [9]
    assert "new.ts" in str(result["gaps"])


def test_request_template_must_be_bound_before_handoff(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.add_all([
            api(9, test_point_id=3, requirement_id=None,
                request={"method": "GET", "path_template": "/tickets/{item}"}),
            api(10, test_point_id=3, requirement_id=None,
                request={"method": "GET", "path_template": "/tickets/{item}", "path_params": {"item": "demo"},
                         "headers": {"Authorization": "Bearer {{token}}"}}),
            api(11, test_point_id=3, requirement_id=None,
                request={"method": "GET", "path": "/tickets/{item}"}),
        ])
        db.commit()
    data = report(client, {"project_id": 1, "operations": ["GET /tickets/{ticket}"]})
    assert [row["id"] for row in data["candidates"] if row["selectable"]] == [10]


def test_confirmed_scan_backend_prefix_and_no_source_code_needed(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.add(api(9, "/api/history", test_point_id=3, requirement_id=None))
        db.add(E2ESourceScan(project_id=1, candidates=[{
            "source_refs": [{"file": "src/view.vue"}],
            "api": {"method": "get", "path": "/history", "backend_match": True},
        }]))
        db.commit()
    data = report(client, {"project_id": 1, "files": ["src/view.vue"]})
    assert [row["id"] for row in data["candidates"]] == [9]


def test_real_parser_selects_only_the_modified_template(sandbox):
    import json
    from app.parsers.openapi import parse_document

    client, factory, _ = sandbox
    with factory() as db:
        versions = []
        for version in [1, 2]:
            paths = {}
            for path in ("/credits", "/fixed"):
                schema = {"type": "object", "required": ["amount", "state"][::1 if version == 1 else -1],
                          "properties": {"state": {"type": "string", "example": f"example-hidden-{version}"},
                                         "amount": {"type": "integer", "minimum": version if path == "/credits" else 0}}}
                paths[path] = {"get": {"operationId": path[1:], "responses": {
                    "200": {"description": f"desc-hidden-{version}",
                            "content": {"application/json": {"schema": schema}}}}}}
            raw = {"openapi": "3.0.3", "info": {"title": "demo", "version": str(version)}, "paths": paths}
            doc, _ = parse_document(db, "demo.json", json.dumps(raw), project_id=1)
            versions.append(doc.id)
    data = report(client, {"project_id": 1, "before_id": versions[0], "after_id": versions[1]})
    assert "amount" in str(data["changes"]) and "/fixed" not in str(data)
    assert "state" not in str(data["changes"])


def test_upstream_document_change_invalidates_manual_selection(sandbox):
    client, factory, _ = sandbox
    plain = {"project_id": 1, "operations": ["GET /credits"]}
    current = report(client, plain)
    with factory() as db:
        db.get(Document, 1).version += 1
        db.commit()
    assert confirm(client, current, [1], plain).status_code == 409


@pytest.mark.parametrize("field", ["body", "query"])
def test_unredacted_credentials_never_eligible(sandbox, field):
    client, factory, _ = sandbox
    with factory() as db:
        db.get(TestCase, 1).request = {"method": "GET", "path": "/credits", field: {"access_token": "auth-hidden"}}
        db.commit()
    assert not any(row["selectable"] for row in report(client)["candidates"])


def test_handoff_only_previews_selected_ids_and_preserves_environment_policy(sandbox):
    client, factory, _ = sandbox
    scope = {"project_id": 1, "operations": ["GET /credits", "GET /fixed", "POST /update"]}
    with factory() as db:
        db.add_all([Environment(id=1, project_id=1, name="演练", base_url="http://127.0.0.1:9"),
                    api(9, requirement_id=None, test_point_id=3, request={"method": "POST", "path": "/update"})])
        db.commit()
    result = report(client, scope)
    with factory() as db:
        ids = confirm(client, result, [1], scope).json()["case_ids"]
        preview = service.preview_execution(db, environment_id=1, case_ids=ids, include_diagnostics=True)
        assert preview["case_ids"] == [1] and preview["selection_mode"] == "explicit"
        assert preview["execution_mode"] == "independent" and "outcome_warning" not in preview["cases"][0]
        write_ids = confirm(client, result, [9], scope).json()["case_ids"]
        with pytest.raises(service.ExecutionPolicyError, match="隔离环境"):
            service.preview_execution(db, environment_id=1, case_ids=write_ids)
        assert db.query(Execution).count() == 0


def test_requirement_only_does_not_collect_unrelated_or_deleted_assets(sandbox):
    client, _, _ = sandbox
    scope = {"project_id": 1, "requirement_ids": [1, 1]}
    response = report(client, scope)
    assert [row["id"] for row in response["candidates"]] == [1, 2, 3, 4, 5]
    assert response["changes"] == ["核对需求编号 1 的关联检查"]
    assert confirm(client, response, [1], {**scope, "operations": ["GET /credits"]}).status_code == 409


def test_selectable_summary_cannot_leak_a_known_secret_in_a_title(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        row = db.get(TestCase, 1)
        row.request = {"method": "GET", "path": "/credits", "headers": {"Authorization": "xyz-hidden"}}
        row.name = "核对 xyz-hidden"
        db.commit()
    data = report(client)
    assert not data["candidates"][0]["selectable"]


@pytest.mark.parametrize("status,label", [
    ("draft", "草稿"), ("needs_review", "待复核"), ("approved", "已审核"), ("rejected", "已驳回"),
])
def test_functional_review_explains_status_stale_and_changed_source(sandbox, status, label):
    from app.models import DocumentVersion
    client, factory, _ = sandbox
    with factory() as db:
        db.add(DocumentVersion(id=10, document_id=1, version=1, content_hash="old", raw="old"))
        db.get(Document, 1).version = 2
        db.get(Requirement, 1).document_version_id = 10
        row = db.get(TestCase, 4)
        row.status, row.stale = status, True
        db.commit()
    result = report(client, {"project_id": 1, "requirement_ids": [1]})
    row = next(r for r in result["candidates"] if r["id"] == 4)
    assert not row["selectable"]
    assert all(s in str(row["blockers"]) for s in (label, "已失效", "文档版本"))


def test_sequence_path_explains_dependency_without_echoing_variable(sandbox):
    client, factory, _ = sandbox
    with factory() as db:
        db.get(TestCase, 1).request = {"method": "GET", "path": "/orders/{{sensitiveVariable}}"}
        db.commit()
    row = report(client)["candidates"][0]
    assert not row["selectable"] and "顺序" in str(row["blockers"])
    assert "sensitiveVariable" not in str(row) and "配置不完整" not in str(row["blockers"])


def test_private_input_never_in_impact_validation_errors(sandbox):
    client, _, _ = sandbox
    marker = "sensitive-marker-123"
    responses = [
        client.get(URL + "/options", params={"project_id": marker}),
        client.post(URL, json={"project_id": 1, "operations": ["GET /a?token=" + marker]}),
        client.post(URL + "/confirm", json={"scope": INPUT, "case_ids": [marker], "fingerprint": marker}),
    ]
    for response in responses:
        assert response.status_code == 422 and marker not in response.text
        assert isinstance(response.json()["detail"], str)
