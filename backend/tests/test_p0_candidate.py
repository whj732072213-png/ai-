"""The inventory and the candidate review must never authorize a release."""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.reports import candidate
from app.main import app
from app.models import Environment, RegressionConstraint, TestPoint
from tests.test_p0_evidence import add_case, attempt, db


@pytest.fixture()
def client(db):
    # The route runs on an ASGI worker. The fixture uses a shared in-memory connection.
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def freeze(client, cases, **kwargs):
    return client.post("/api/reports/candidate/freeze", json={
        "project_id":1, "environment_id":1, "case_ids":[c.id for c in cases],
        "build":"rc-12", "owner":"tester", **kwargs})


def check(client, plan, **kwargs):
    response = client.post("/api/reports/candidate/assess", json={
        "plan":plan, "observed_build":"rc-12", "reviewer":"reviewer", "cleanup_confirmed":True, **kwargs})
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["release_authorized"] is False
    return out


def execute(db, case, status="passed", *, plan=None, **values):
    run = attempt(db, case, status, **values)
    run.started_at = datetime.utcnow()
    run.finished_at = run.started_at + timedelta(microseconds=1)
    if plan:
        run.candidate_binding = candidate.bind(run, candidate.Plan(**plan))
    db.commit()
    return run


def test_freeze_run_fail_retry_and_refreeze(db, client):
    a,b = add_case(db), add_case(db)
    execute(db,a)
    frozen = freeze(client,[a,b])
    assert frozen.status_code == 200
    plan = frozen.json()
    assert check(client,plan)["passed"] == 0
    execute(db,a,plan=plan)
    execute(db,a,plan=plan)
    partial = check(client,plan)
    assert (partial["state"], partial["passed"], partial["total"]) == ("insufficient",1,2)
    execute(db,b,environment=2,plan=plan)
    assert check(client,plan)["state"] == "insufficient"
    first = execute(db,b,"failed",plan=plan)
    assert check(client,plan)["state"] == "blocked"
    execute(db,b,plan=plan)
    review = check(client,plan)
    assert review["state"] == "needs_review"
    assert review["items"][1]["failure_id"] == first.id
    assert "private detail" not in str(review)
    plan = freeze(client,[a,b],build="rc-13").json()
    assert check(client,plan,observed_build="rc-13")["passed"] == 0
    execute(db,a,plan=plan)
    execute(db,b,plan=plan)
    assert check(client,plan,observed_build="rc-13")["state"] == "passed"
    assert check(client,plan)["state"] == "insufficient"
    assert check(client,plan)["passed"] == 0
    assert check(client,plan,observed_build="rc-13",reviewer="")["state"] == "needs_review"
    assert check(client,plan,observed_build="rc-13",cleanup_confirmed=False)["state"] == "insufficient"


@pytest.mark.parametrize("change", ["target", "version", "revoked", "assertion", "point", "conflict",
    "interrupted", "regression", "skipped", "legacy", "incomplete", "wrong_project"])
def test_unsafe_conditions(db, client, change):
    c = add_case(db)
    db.commit()
    plan = freeze(client,[c]).json()
    run = execute(db,c,plan=plan)
    if change == "version": c.version = 2
    if change == "target": db.get(Environment,1).base_url = "http://127.0.0.1:9191"
    if change == "revoked": c.status = "draft"
    if change == "point": db.get(TestPoint,1).stale = True
    if change == "assertion": c.assertions = [{"type":"status_code","expect":200}]
    if change == "conflict": c.meta = {"conflicts":[{"acked":False}]}
    if change == "interrupted": run.status = "cancelled"
    if change == "wrong_project": run.project_id = 2
    if change == "skipped": run.skipped_stale = 1
    if change == "legacy": run.results[0].request_snapshot = {}
    if change == "incomplete": run.total = 2
    if change == "regression":
        db.add(RegressionConstraint(project_id=1, status="confirmed", last_check_status="failed"))
    db.commit()
    out = check(client,plan)
    assert out["state"] == ("blocked" if change == "regression" else "insufficient")
    assert out["reasons"]


def test_invalid_or_corrupt_scope_cannot_be_accepted(db, client):
    c = add_case(db)
    foreign = add_case(db,project_id=2)
    db.commit()
    for cases in ([], [c,c], [foreign], [c,foreign]):
        assert freeze(client,cases).status_code in (400,422)
    plan = freeze(client,[c]).json()
    plan["build"] = "rc-14"
    assert client.post("/api/reports/candidate/assess",json={"plan":plan, "observed_build":"rc-14"}).status_code in (400,409,422)


def test_identical_freezes_ordinary_runs_and_missing_results_are_isolated(db, client):
    a, b, c = [add_case(db) for _ in range(3)]
    db.commit()
    plan, other = [freeze(client, [a, b, c]).json() for _ in range(2)]
    assert plan["plan_id"] != other["plan_id"]
    for case in (a, b, b):
        execute(db, case, plan=plan)
    execute(db, c)
    execute(db, a, "failed", plan=other)
    execute(db, b, "failed")
    report = check(client, plan)
    assert (report["state"], report["passed"], report["total"]) == ("insufficient", 2, 3)
    assert report["items"][2]["execution_id"] is None
    assert check(client, other)["state"] == "blocked"
    execute(db, c, plan=plan)
    assert check(client, plan)["state"] == "passed"
    cancelled = execute(db, c, None, plan=plan)
    cancelled.status = "cancelled"
    db.commit()
    report = check(client, plan)
    assert (report["state"], report["passed"]) == ("insufficient", 2)
    assert report["items"][2]["execution_id"] == cancelled.id
    assert check(client, other)["state"] == "blocked"


@pytest.mark.parametrize("field", ["build", "observed_at", "source", "proof"])
def test_malformed_observation_never_revives_previous_success(db, client, field):
    case = add_case(db)
    db.commit()
    plan = freeze(client, [case]).json()
    execute(db, case, plan=plan)
    latest = execute(db, case, plan=plan)
    latest.candidate_binding = dict(latest.candidate_binding, **{field: "changed"})
    db.commit()
    report = check(client, plan)
    assert report["state"] == "insufficient" and report["passed"] == 0
    assert client.get(f"/api/executions/{latest.id}").status_code == 200


@pytest.mark.parametrize("wait", [True, False])
def test_wrong_scope_or_replayed_preview_never_starts_work(db, client, wait):
    from app.models import Execution
    a, b, outside = [add_case(db) for _ in range(3)]
    db.commit()
    plan, other = [freeze(client, [a, b]).json() for _ in range(2)]
    launch = {"plan": plan, "observed_build": "rc-12"}
    request = {"environment_id": 1, "case_ids": [a.id], "candidate": launch, "wait": wait}
    url = "/api/executions"
    preview = client.post(url + "/preview", json=request)
    assert preview.status_code == 200 and preview.json()["candidate_plan_id"] == plan["plan_id"]
    assert client.post(url, json=request).status_code == 409
    request.update(expected_selection_digest=preview.json()["selection_digest"])
    for change, code in [
        ({"candidate": None}, 409), ({"candidate": dict(launch, plan=other)}, 409),
        ({"candidate": dict(launch, plan=dict(plan, plan_id=other["plan_id"]))}, 409),
        ({"candidate": dict(launch, observed_build="rc-13")}, 409),
        ({"candidate": dict(launch, observed_build=" ")}, 422),
        ({"case_ids": [b.id]}, 409), ({"case_ids": [outside.id]}, 400),
        ({"case_ids": None}, 400), ({"case_ids": [a.id, a.id]}, 400), ({"environment_id": 2}, 400),
    ]:
        assert client.post(url, json=request | change).status_code == code
    # Even a change outside the retry subset invalidates its frozen scope.
    b.version += 1
    db.commit()
    assert client.post(url, json=request).status_code == 409
    assert not db.query(Execution).count()
