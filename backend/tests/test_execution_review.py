"""选例与复测只读，测试数据全部在内存。"""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.main import app
from app.models import Environment, Execution, ExecutionResult, Project, TestCase, TestPoint
from app.runner.input_contract import target_id


@pytest.fixture
def review():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as db:
        db.add_all([Project(id=7, name="订单"), Project(id=8, name="配送")])
        db.add(Environment(id=2, name="沙箱", project_id=7, base_url="http://127.0.0.1:1",
                           static_token="do-not-print", isolation_tag="isolated"))
        db.add(TestPoint(id=1, project_id=7, title="核对订单明细"))
        db.flush()
        for i in range(1, 66):
            db.add(TestCase(id=i, test_point_id=1, project_id=8 if i == 65 else 7,
                            status="approved" if i != 64 else "draft", name=f"余额核对 {i}", version=2,
                            level="P0" if i == 30 else "P1", module_name="跨页检索" if i == 30 else "账目",
                            request={"path": f"/orders/item-{i}?key=do-not-print", "method": "POST" if i == 1 else "GET",
                                     "headers": {"Authorization": "do-not-print"},
                                     "body": {"value": "{{order}}" if i == 2 else "do-not-print"},
                                     "variables": [{"name": "local_id", "value": "do-not-print"}],
                                     "extract": [{"name": "order", "path": "$.id"}] if i == 1 else []},
                            assertions=[{"type": "status_code", "expect": 200}]))
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        try:
            yield TestClient(app), db
        finally:
            app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def run(db, rid, ids, failures=(), mode="independent", project=7, versions=None, errors=(), binding=None):
    now = datetime(2026, 1, 1) + timedelta(hours=rid)
    db.add(Execution(id=rid, project_id=project, environment_id=2, status="completed", total=len(ids),
                     execution_mode=mode, case_ids=ids, started_at=now, finished_at=now + timedelta(minutes=1),
                     passed=len(ids)-len(failures)-len(errors), failed=len(failures)+len(errors),
                     candidate_binding=binding, return_code=int(bool(failures or errors))))
    db.flush()
    for step, cid in enumerate(ids, 1):
        db.add(ExecutionResult(execution_id=rid, case_id=cid, status="failed" if step in failures else
                               "error" if step in errors else "passed", request_snapshot={
                                   "case_version": versions[step-1] if versions else 2,
                                   "target_id": target_id("http://127.0.0.1:1"), "body": "do-not-print"},
                               response_snapshot={"status_code": 200, "body": "do-not-print"}))
    db.commit()


def test_choices_search_all_pages_versions_and_dependencies(review):
    client, db = review
    url = "/api/executions/choices"
    assert client.get(url, params={"project_id": 0}).status_code == 400
    def choices(**params):
        r = client.get(url, params={"project_id": 7, **params})
        assert r.status_code == 200, r.text
        assert "do-not-print" not in r.text
        return r.json()
    assert choices()["total"] == 63
    for q in ["#30", "30", "跨页检索", "/item-30", "余额核对 30"]:
        data = choices(keyword=q, level="P0")
        assert data["total"] == 1 and data["items"][0]["id"] == 30
    assert choices(keyword="%")["total"] == 0
    assert choices(keyword="do-not-print")["total"] == 0
    data = choices(ids="1,2,64,65,69")
    assert data["total"] == 3
    rows = {row["id"]: row for row in data["items"]}
    assert rows[1]["defines"] == ["local_id"] and rows[1]["exports"] == ["order"]
    assert rows[1]["writes"] and not rows[2]["writes"] and rows[2]["uses"] == ["order"]
    assert rows[64]["problems"] and rows[1]["path"] == "/orders/item-1"
    db.get(TestPoint, 1).stale = True
    db.commit()
    assert "失效" in str(choices(ids="1")["items"][0]["problems"])
    assert client.get(url, params={"project_id":7, "ids":"1,0"}).status_code == 400
    assert db.query(Execution).count() == 0


def test_review_full_scope_failures_including_later_pages_and_diff(review):
    client, db = review
    ids = list(range(1, 61))
    run(db, 1, ids, failures=[1, 4, 60])
    run(db, 2, ids, failures=[2, 60], errors=[58], versions=[2]*3+[3]+[2]*56)
    reply = client.get("/api/executions/2/review?against=1")
    assert reply.status_code == 200, reply.text
    assert "do-not-print" not in reply.text
    data = reply.json()
    assert data["retry_ids"] == [2, 58, 60]
    assert not data["blocked"] and data["environment_id"] == 2
    assert [row["id"] for row in data["previous"]] == [1]
    changes = {row["case_id"]: row["state"] for row in data["comparison"]}
    assert len(changes) == 60
    assert changes[1] == "recovered" and changes[2] == "new_failure" and changes[60] == "persistent"
    assert changes[58] == "unverified" and changes[4] == "unverified" and changes[3] == "passed"
    assert data["comparison"][-1]["result_id"] == 120
    assert db.query(Execution).count() == 2


def test_review_ordered_repeated_cases_keep_prerequisites_and_build(review):
    client, db = review
    ids = [1, 2, 2, 3]
    binding = dict(plan_id="e"*32, source="manual", build="v1", observed_at="2026-01-01")
    run(db, 1, ids, mode="sequence", failures=[3], errors=[4])
    run(db, 2, ids, mode="sequence", failures=[3], errors=[4])
    info = client.get("/api/executions/2/review?against=1").json()
    assert info["retry_ids"] == ids and not info["blocked"]
    assert [r["case_id"] for r in info["comparison"]] == ids
    assert info["comparison"][2]["state"] == "persistent" and info["comparison"][3]["state"] == "unverified"
    run(db, 3, [1, 3, 2, 2], mode="sequence")
    assert client.get("/api/executions/3/review?against=1").status_code == 409
    run(db, 4, [1], failures=[1], binding=binding)
    assert client.get("/api/executions/4/review").json()["plan_id"] == "e"*32
    run(db, 5, [1], failures=[1], project=8)
    assert client.get("/api/executions/5/review?against=4").status_code == 409
    assert client.get("/api/executions/2/review?against=2").status_code == 409


def test_review_detects_changed_target_bad_data_and_missing_members(review):
    client, db = review
    run(db, 1, [1, 2], failures=[2])
    run(db, 2, [1, 2], failures=[2])
    path = "/api/executions/2/review"
    db.get(Environment, 2).base_url = "http://127.0.0.1:2"
    db.commit()
    assert "地址" in str(client.get(path).json()["blocked"])
    db.get(Environment, 2).base_url = "http://127.0.0.1:1"
    db.get(TestCase, 2).deleted_at = datetime.utcnow()
    db.commit()
    assert "不可用" in str(client.get(path).json()["blocked"])
    db.get(ExecutionResult, 4).case_id = 56
    db.commit()
    data = client.get(path + "?against=1").json()
    assert data["blocked"] and all(r["state"] == "unverified" for r in data["comparison"])
    assert client.get("/api/executions/999/review").status_code == 404


def test_invalid_target_or_negative_version_cannot_claim_recovery(review):
    client, db = review
    run(db, 1, [1, 2], failures=[1, 2])
    run(db, 2, [1, 2])
    for row in db.query(ExecutionResult):
        bad = {"target_id": "missing"} if row.case_id == 1 else {"case_version": -1}
        row.request_snapshot = {**row.request_snapshot, **bad}
    db.commit()
    path = "/api/executions/2/review?against=1"
    assert [r["state"] for r in client.get(path).json()["comparison"]] == ["unverified", "unverified"]
    db.get(Execution, 2).case_ids = [{"bad": True}]
    db.commit()
    assert client.get(path).status_code == 409
    assert client.get(path.split("?")[0]).json()["blocked"]


def test_result_position_is_bound_to_project_execution_and_exact_repeated_row(review):
    client, db = review
    ids = list(range(1, 55)) + [2, 2]
    run(db, 1, ids, mode="sequence", failures=[55])
    run(db, 2, [2])
    path = "/api/executions/1/results/55/position"
    assert client.get(path).status_code == 422
    assert client.get(path, params={"project_id": 7}).json() == {
        "execution_id": 1, "project_id": 7, "case_id": 2, "result_id": 55, "position": 54}
    for wrong in [8, -1, 0]:
        assert client.get(path, params={"project_id": wrong}).status_code in (400, 404)
    for bad in [path.replace("/55/", "/57/"), path.replace("/1/", "/2/"), path.replace("/55/", "/99999/")]:
        assert client.get(bad, params={"project_id": 7}).status_code == 404
    assert client.get(path.replace("/55/", "/999999999999999999999/"), params={"project_id": 7}).status_code in (400,422)
    assert db.query(Execution).count() == 2


@pytest.mark.parametrize("invalid, expected", [
    ([], "无断言"),
    ([{"type":"status_code", "expected":200}], "缺少预期值"),
    ([{"type":"status_code", "expect":700}], "有效状态码"),
    ([{"type":"jsonpath", "path":"", "expect":"do-not-print"}], "JSON 路径不能为空"),
    ([{"type":"contains", "expect":"  "}], "文本断言不能为空"),
    ([{"type":"schema", "expect":{"$ref":"https://invalid.example/do-not-print"}}], "仅支持文档内"),
    ([{"type":"do-not-print", "expect":1}], "未知断言类型"),
    ([None], "缺少预期值"),
])
def test_preview_assertion_config_only_proven_errors_are_actionable(review, invalid, expected):
    client, db = review
    db.get(TestCase, 3).assertions = invalid
    db.get(TestCase, 4).assertions = [{"type":"status_code", "expect":200}]
    db.commit()
    request = {"environment_id":2, "case_ids":[3,4,3], "execution_mode":"sequence"}
    old = client.post("/api/executions/preview",json=request).json()
    response = client.post("/api/executions/preview?include_diagnostics=true",json=request)
    assert response.status_code == 200 and "do-not-print" not in response.text
    detail = response.json()
    assert old["selection_digest"] == detail["selection_digest"]
    assert all("assertion_error" not in row for row in old["cases"])
    for i in (0,2):
        assert expected in detail["cases"][i]["assertion_error"]
        assert "outcome_warning" not in detail["cases"][i]
    assert "assertion_error" not in detail["cases"][1]
    assert not db.query(Execution).count()


def test_preview_points_to_exact_assertion_and_keeps_content_checks_valid(review):
    client, db = review
    content = {"type":"jsonpath","path":"$.price", "expect":None}
    db.get(TestCase, 3).assertions = [content, {"type":"contains","expected":"do-not-print"}]
    db.get(TestCase, 4).assertions = [content]
    db.commit()
    result = client.post("/api/executions/preview?include_diagnostics=true",json={"environment_id":2,"case_ids":[3,4]})
    assert result.status_code == 200 and "do-not-print" not in result.text
    wrong, valid = result.json()["cases"]
    assert "第 2 条断言" in wrong["assertion_error"]
    assert "assertion_error" not in valid and "outcome_warning" not in valid


def test_preview_allows_variable_rendering_and_keeps_weak_assertion_a_warning(review):
    client, db = review
    db.get(TestCase, 1).assertions = [{"type":"status_code", "expect":200}]
    db.get(TestCase, 2).assertions = [{"type":"status_code", "expect":"{{order}}"}]
    db.get(TestCase, 3).assertions = [{"type":"status_code", "expected":200}]
    db.get(TestCase, 4).assertions = []
    db.commit()
    path = "/api/executions/preview?include_diagnostics=true"
    items = client.post(path,json={"environment_id":2,"case_ids":[1,2],"execution_mode":"sequence"}).json()["cases"]
    assert all("assertion_error" not in item for item in items)
    display = client.post(path,json={"environment_id":2,"case_ids":[3,4]}).json()["cases"]
    for row in display:
        assert "assertion_error" in row
    row = client.post(path,json={"environment_id":2,"case_ids":[1]}).json()["cases"][0]
    assert "assertion_error" not in row and "内容断言" in row["outcome_warning"]

@pytest.mark.parametrize("assertion,problem", [
    ({"type":"status_code", "expect":[200, "{{local_id}}"]}, None),
    ({"type":"status_not_in", "expect":["{{local_id}}", 500]}, None),
    ({"type":"status_code", "expect":[999, "{{local_id}}"]}, "有效状态码"),
    ({"type":"status_code", "expect":"2{{local_id}}"}, "有效状态码"),
    ({"type":"jsonpath", "path":"", "expect":"{{local_id}}"}, "JSON 路径不能为空"),
    ({"type":"wrong", "expect":"{{local_id}}"}, "未知断言类型"),
    ({"type":"contains", "expect":"", "note":"{{local_id}}"}, "文本断言不能为空"),
    ({"type":"json_schema", "expect":{"maxLength":"{{local_id}}"}}, None),
    ({"type":"json_schema", "expect":{"properties":{"id":{"$ref":"{{local_id}}"}}}}, None),
    ({"type":"json_schema", "expect":{"$ref":"https://invalid.example/{{local_id}}"}}, "仅支持文档内"),
    ({"type":"json_schema", "expect":{"$ref":"https://invalid.example/do-not-print", "title":"{{local_id}}"}}, "仅支持文档内"),
])
def test_preview_checks_static_fields_even_if_assertion_contains_variable(review,assertion,problem):
    client, db = review
    db.get(TestCase, 3).assertions = [assertion]
    db.commit()
    result = client.post("/api/executions/preview?include_diagnostics=true", json={"environment_id":2,"case_ids":[3]})
    assert result.status_code == 200 and "do-not-print" not in result.text
    row = result.json()["cases"][0]
    if problem is not None:
        assert problem in row["assertion_error"]
    else:
        assert "assertion_error" not in row


def test_deferred_schema_reference_is_still_validated_at_execution():
    from app.runner.assertions import validate_assertions
    from app.runner.sequence import SequenceContext

    context = SequenceContext()
    item = {"type":"json_schema", "expect":{"$ref":"{{schema}}" }}
    context.values["schema"] = "https://invalid.example/secret"
    with pytest.raises(ValueError, match="仅支持文档内"):
        validate_assertions(context.render([item]))
    context.values["schema"] = "#/$defs/local"
    validate_assertions(context.render([item]))

@pytest.mark.parametrize("gap", ["NO_OUTCOME", "DO-NOT-PRINT", False, 0, "", None])
def test_compare_pass_needs_business_evidence_on_both_sides(review, gap):
    client, db = review
    run(db, 1, [1, 2, 3, 4, 5], failures=[3, 5])
    run(db, 2, [1, 2, 3, 4, 5], failures=[2])
    for row_id in [1, 2, 8]:
        row = db.get(ExecutionResult, row_id)
        row.request_snapshot = {**row.request_snapshot, "outcome_code": gap}
    db.commit()
    reply = client.get("/api/executions/2/review?against=1")
    assert reply.status_code == 200 and "DO-NOT-PRINT" not in reply.text
    changes = reply.json()["comparison"]
    assert [item["state"] for item in changes] == ["unverified", "unverified", "unverified", "passed", "recovered"]
    assert all("基准" in item["reason"] for item in changes[:2]) and "本次" in changes[2]["reason"]
    assert changes[1]["status"] == "failed" and reply.json()["retry_ids"] == [2]


def test_compare_boolean_version_is_not_version_one(review):
    client, db = review
    run(db, 1, [1, 2], failures=[1], versions=[True, 1])
    run(db, 2, [1, 2], versions=[1, 1])
    data = client.get("/api/executions/2/review?against=1").json()
    assert [r["state"] for r in data["comparison"]] == ["unverified", "passed"]
    assert "版本" in data["comparison"][0]["reason"]


def test_incomplete_chain_requires_review_of_missing_versions(review):
    client, db = review
    run(db, 1, [1, 2, 2, 3], failures=[1], mode="sequence")
    db.get(Execution, 1).status = "interrupted"
    db.query(ExecutionResult).filter(ExecutionResult.id > 1).delete()
    db.commit()
    data = client.get("/api/executions/1/review").json()
    assert not data["blocked"] and data["retry_ids"] == [1, 2, 2, 3]
    assert data["changed_ids"] == [2, 3]


def test_null_frozen_code_visible_in_summary_even_when_filtered_out(review):
    client, db = review
    run(db, 1, [1, 2], failures=[2])
    result = db.get(ExecutionResult, 1)
    result.request_snapshot = {**result.request_snapshot, "outcome_code": None}
    db.commit()
    listed = client.get("/api/executions?include_diagnostics=true").json()["items"][0]
    filtered = client.get("/api/executions/1?status=failed&include_diagnostics=true").json()["execution"]
    for result in (listed, filtered):
        assert "证据标记" in result.get("outcome_warning", "")
