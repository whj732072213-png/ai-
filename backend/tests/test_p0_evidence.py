"""P0 acceptance cases. All attempts are synthetic and scoped to an in-memory project."""
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.db import Base
from app.runner.input_contract import target_id
from app.models import (
    Project, Document, Requirement, TestPoint, TestCase, Environment, Execution,
    ExecutionResult, E2EScenario, E2ERun, E2EEnvironment, E2EStepResult,
)
from app.reports.service import coverage, requirement_trace


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([
            Project(id=1, name="tickets"), Project(id=2, name="other"),
            Environment(id=1, project_id=1, name="stage", base_url="http://127.0.0.1"),
            Environment(id=2, project_id=1, name="qa", base_url="http://127.0.0.1"),
            Document(id=1, project_id=1, name="doc", fmt="markdown", content_hash="demo", raw="#"),
            Requirement(id=1, project_id=1, document_id=1, title="redeem", review_status="approved"),
            TestPoint(id=1, project_id=1, requirement_id=1, title="verify", review_status="approved"),
        ])
        session.flush()
        yield session
    engine.dispose()


def add_case(db, **values):
    row = TestCase(**dict(dict(project_id=1, requirement_id=1, test_point_id=1, name="ticket",
        case_type="api", status="approved", version=1,
        assertions=[{"type": "jsonpath", "path": "$.used", "expect": True}]), **values))
    db.add(row)
    db.flush()
    return row


def attempt(db, case, result="passed", *, status="completed", project=1, environment=1, version=1):
    start = datetime(2026, 1, 1) + timedelta(minutes=db.query(Execution).count())
    run = Execution(project_id=project, environment_id=environment, status=status, total=1,
                    passed=int(result == "passed"), failed=int(result == "failed"),
                    started_at=start, finished_at=start+timedelta(seconds=2), case_ids=[case.id])
    db.add(run)
    db.flush()
    if result is not None:
        db.add(ExecutionResult(execution_id=run.id, case_id=case.id, status=result,
            request_snapshot={"case_version": version, "target_id": target_id(db.get(Environment,environment).base_url)} if version else {},
            response_snapshot={"status_code": 200}, error_message="private detail"))
        db.flush()
    return run


def report(db, project=1):
    db.flush()
    return coverage(db, project_id=project)["items"][0]


def test_superseded_pass_does_not_cover_replacement(db):
    old = add_case(db)
    attempt(db, old)
    old.stale = True
    new = add_case(db)
    assert report(db)["coverage_state"] == "not_executed"
    attempt(db, new, "failed")
    row = report(db)
    assert row["coverage_state"] == "failed"
    assert row["evidence"]["total"] == 1
    assert len(requirement_trace(db, 1)["api_executions"]) == 2


@pytest.mark.parametrize("change", ["version", "legacy", "empty", "cancelled", "running", "failed",
    "zero_rows", "missing_duplicate", "no_body", "wrong_environment", "upstream", "stale", "stale_point",
    "schema", "status_only", "draft", "removed_doc", "conflict", "point_conflict", "archived"])
def test_ineligible_evidence_cannot_pass(db, change):
    case = add_case(db)
    run = attempt(db, case, version=None if change == "legacy" else 1)
    if change in ("cancelled", "running", "failed"):
        attempt(db, case, None, status=change)
    elif change == "version":
        case.version = 2
    elif change == "empty":
        case.assertions = []
    elif change == "zero_rows":
        attempt(db, case, None)
    elif change == "missing_duplicate":
        run.case_ids = [case.id, case.id]
        run.total = 2
    elif change == "no_body":
        run.results[0].response_snapshot = {}
    elif change == "wrong_environment":
        db.get(Environment, 1).project_id = 2
    elif change == "upstream":
        db.get(Requirement, 1).meta = {"conflicts": [{"acked": False}]}
    elif change == "stale":
        db.get(Requirement, 1).stale = True
    elif change == "stale_point":
        db.get(TestPoint, 1).stale = True
    elif change == "schema":
        case.assertions = [{"type": "schema", "expect": {"type": "object"}}]
    elif change == "status_only":
        case.assertions = [{"type": "status_code", "expect": 200}]
    elif change == "draft":
        db.get(Requirement, 1).review_status = "draft"
    elif change == "removed_doc":
        db.get(Document, 1).deleted_at = datetime.now()
    elif change == "conflict":
        case.meta = {"conflicts": [{"acked": False}]}
    elif change == "point_conflict":
        db.get(TestPoint, 1).extra = {"conflicts": [{}]}
    elif change == "archived":
        db.get(Project, 1).status = "archived"
    row = report(db)
    assert row["coverage_state"] != "passed"
    assert row["evidence"]["issues"]


def test_missing_item_and_mixed_environments(db):
    a, b = add_case(db), add_case(db)
    attempt(db, a)
    row = report(db)
    assert row["coverage_state"] == "insufficient"
    assert (row["evidence"]["passed"], row["evidence"]["total"]) == (1, 2)
    attempt(db, b, environment=2)
    assert report(db)["coverage_state"] == "insufficient"
    attempt(db, b)
    assert report(db)["coverage_state"] == "passed"


def test_rerun_keeps_first_failure_id(db):
    c = add_case(db)
    failed = attempt(db, c, "failed")
    attempt(db, c)
    attempt(db, c)
    row = report(db)
    assert row["coverage_state"] == "needs_review"
    assert str(failed.id) in " ".join(row["evidence"]["issues"])


def test_foreign_runs_and_assets_never_leak_even_in_all_projects(db):
    c = add_case(db)
    attempt(db, c, project=2)
    add_case(db, project_id=2, name="foreign")
    db.add(TestPoint(project_id=2, title="foreign", requirement_id=1))
    db.add(E2EScenario(project_id=2, name="foreign", code="foreign", requirement_id=1))
    for pid in (1, 0):
        row = report(db, pid)
        assert row["counts"]["cases"] == row["counts"]["testpoints"] == 1
        assert row["last_execution"] is None
    trace = requirement_trace(db, 1)
    assert "foreign" not in str(trace)
    assert trace["api_executions"] == []


@pytest.mark.parametrize("change", ["ok", "missing", "wrong_version", "no_assert", "skipped",
    "cancelled", "wrong_project", "disabled", "wrong_step_version", "cleanup_failed", "source_changed"])
def test_web_requires_current_scenario_and_executed_assertion(db, change):
    c = add_case(db, case_type="functional")
    db.add(E2EEnvironment(id=1, project_id=1, name="web", code="web"))
    db.add(E2EScenario(id=1, project_id=1, name="verify", code="verify", requirement_id=1,
        source_test_case_id=c.id, source_case_version=1, current_version=1, review_status="approved",
        enabled=change != "disabled"))
    run = E2ERun(id=1, project_id=2 if change=="wrong_project" else 1, environment_id=1,
        status="cancelled" if change=="cancelled" else "passed", total_count=1, passed_count=1,
        scenario_snapshot=[{"scenario_id": 1, "version": 2 if change=="wrong_version" else 1}])
    db.add(run)
    if change == "source_changed":
        c.version = 2
    if change != "missing":
        db.add(E2EStepResult(run_id=1, scenario_id=1, scenario_version=1, step_index=-1,
            action="scenario:result", status="skipped" if change=="skipped" else "passed"))
    if change != "no_assert":
        db.add(E2EStepResult(run_id=1, scenario_id=1, scenario_version=2 if change=="wrong_step_version" else 1,
            action="assert_text", status="passed"))
    if change == "cleanup_failed":
        db.add(E2EStepResult(run_id=1, scenario_id=1, scenario_version=1, action="cleanup:click", status="failed"))
    row = report(db)
    assert (row["coverage_state"] == "passed") == (change == "ok")
    if change == "missing":
        assert requirement_trace(db, 1)["scenarios"][0]["last_run"]["status"] != "passed"


@pytest.mark.parametrize("change", ["changed_address", "skipped", "unknown_time"])
def test_an_execution_with_missing_target_or_skips_cannot_be_current(db, change):
    c = add_case(db)
    run = attempt(db, c)
    assert report(db)["coverage_state"] == "passed"
    if change == "changed_address":
        db.get(Environment, 1).base_url = "http://127.0.0.1:8118"
    elif change == "skipped":
        run.skipped_conflict = 1
    else:
        run.finished_at = None
    assert report(db)["coverage_state"] == "insufficient"


@pytest.mark.parametrize("fault", ["none","missing","duplicated","wrong_index","wrong_action",
                                  "cleanup_missing","cleanup_duplicate","skipped","wrong_round","wrong_phase"])
def test_snapshot_requires_every_assertion_and_cleanup_row(fault):
    from types import SimpleNamespace as Obj
    from app.reports.evidence import _web_attempt
    run = Obj(status="passed", skipped_count=0, error_count=0, failed_count=0, blocked_count=0,
              total_count=1, passed_count=1)
    snap = {"version": 1, "steps": [{"action":"assert_text"}, {"action":"repeat", "times":2,
        "steps":[{"action":"assert_count"}]}], "cleanup_steps":[{"action":"click"},{"action":"assert_hidden"}]}
    def row(idx, action, round_no=0):
        return Obj(step_index=idx, action=action, round=round_no, scenario_version=1, status="passed", phase="main")
    rows = [row(-1,"scenario:result"),row(0,"assert_text"),row(1,"assert_count",1),row(1,"assert_count",2),
            row(1,"repeat"), row(100,"cleanup:click"), row(101,"cleanup:assert_hidden"), row(199,"cleanup:result")]
    if fault == "missing": rows.pop(1)
    if fault == "duplicated": rows[1]=rows[2]
    if fault == "wrong_index": rows[1].step_index=7
    if fault == "wrong_action": rows[1].action="assert_count"
    if fault == "wrong_round": rows[2].round=2
    if fault == "wrong_phase": rows[1].phase="setup"
    if fault == "cleanup_missing": rows.pop(6)
    if fault == "cleanup_duplicate": rows[6]=rows[5]
    if fault == "skipped": rows[1].status="skipped"
    assert (_web_attempt(run,[snap],rows).status == "passed") == (fault=="none")


@pytest.mark.parametrize("where", ["main", "repeat", "cleanup"])
@pytest.mark.parametrize("observed", [0, 1, False, "0", None, "missing", "no_target"])
def test_saved_count_evidence(where, observed):
    from types import SimpleNamespace as Obj
    from app.e2e.evidence import run_warning
    from app.reports.evidence import _web_attempt

    run = Obj(status="passed", skipped_count=0, error_count=0, failed_count=0, blocked_count=0,
              total_count=1, passed_count=1)
    def count(part):
        if part == where and observed == "no_target":
            return {"action": "assert_count"}
        return {"action": "assert_count", "expected": 0}

    plan = {"scenario_id": 3, "version": 1, "steps": [count("main"), {"action": "repeat", "times": 1,
            "steps": [count("repeat")]}], "cleanup_steps": [count("cleanup")]}
    run.scenario_snapshot = [plan]

    def row(idx, action, part="", number=0):
        actual = None
        if part and not (part == where and observed in ("missing", "no_target")):
            actual = {"operator": "equals", "expected": 0, "observed": observed if part == where else 0}
        return Obj(step_index=idx, action=action, round=number, scenario_id=3, scenario_version=1,
                   status="passed", phase="main", actual=actual)

    rows = [row(-1, "scenario:result"), row(0, "assert_count", "main"),
            row(1, "assert_count", "repeat", 1), row(1, "repeat"),
            row(100, "cleanup:assert_count", "cleanup"), row(199, "cleanup:result")]
    valid = type(observed) is int and observed == 0
    assert (run_warning(run, rows, False) == "") == valid
    assert (_web_attempt(run, [plan], rows).status == "passed") == valid


@pytest.mark.parametrize("mode,expected", [("sequence","insufficient"), ("independent","passed")])
def test_successful_step_does_not_certify_an_unfinished_business_chain(db,mode,expected):
    c = add_case(db)
    run = attempt(db, c)
    run.execution_mode = mode
    run.total = 2
    run.failed = 1
    run.case_ids = [c.id, 999]
    db.add(ExecutionResult(execution_id=run.id,case_id=999,status="failed",
                           request_snapshot={"case_version":1},response_snapshot={"status_code":200}))
    assert report(db)["coverage_state"] == expected
    attempt(db,c)
    if mode == "sequence":
        assert report(db)["coverage_state"] == "needs_review"


@pytest.mark.parametrize("status,outcome", [("failed","passed"),("completed","error")])
def test_infrastructure_failure_then_success_is_not_unconditional_green(db,status,outcome):
    c = add_case(db)
    first = attempt(db,c,outcome,status=status)
    if outcome == "error":
        first.failed = 1
    assert report(db)["coverage_state"] == "insufficient"
    attempt(db,c)
    row = report(db)
    assert row["coverage_state"] == "needs_review"
    assert str(first.id) in " ".join(row["evidence"]["issues"])


def test_old_approval_with_invalid_semantic_source_does_not_certify_current_check(db):
    case = add_case(db)
    attempt(db,case)
    assert report(db)["coverage_state"] == "passed"
    point = db.get(TestPoint, 1)
    point.extra = {"semantic_review":{"policy_version":1,"checks":[]}}
    assert report(db)["coverage_state"] == "insufficient"
    assert point.review_status == "approved"


def fields(**expect):
    return [{"type": "jsonpath", "path": "$." + key, "expect": value} for key, value in expect.items()]


@pytest.mark.parametrize("assertions,hint", [
    (fields(accepted=True), "受理"),
    (fields(received=True, ticket="T"), "受理"),
    (fields(status="QUEUED"), "受理"),
    (fields(**{"data.accepted": True}), "受理"),
    (fields(accepted=True, code=200), "受理"),
    ([{"type":"contains", "expect":"已受理"}], "受理"),
    (fields(created=2, cancelled=2), "归属"),
    (fields(createdCount=3, canceled_count=3, success=True), "归属"),
    (fields(ticket="one"), "标识"),
    (fields(order_id="one", ticket_no="two"), "标识"),
    (fields(**{"rows[0].ticket": "one", "rows[1].verified": True}), "同一"),
    (fields(**{"echo.orderNo": "one", "order.paid": 100}), "同一"),
    (fields(created=2, cancelled=2, status="COMPLETED"), "归属"),
    (fields(createdCount="2", cancelled_count="2"), "归属"),
    (fields(**{"batch[0].created":2,"batch[1].cancelled":2}), "归属"),
    (fields(created=2, cancelled=2, status="COMPLETED", region="one", channel="two"), "归属"),
    (fields(**{"echo.ticket":"one", "echo.source":"AUTO", "result.verified":True}), "同一"),
    (fields(created=2, cancelled=2, currency="EUR", vendor="X1"), "归属"),
    (fields(created=0, cancelled=0, currency="EUR"), "归属"),
    (fields(created=0, cancelled=0, active=0), "归属"),
    (fields(created=2.0, cancelled=2.0), "归属"),
    (fields(created="2.0", cancelled="2.0"), "归属"),
    (fields(created=2, cancelled=2, **{"mappings[0].oldId":"o1","mappings[0].newId":"n1",
                                      "mappings[1].oldId":"o2","mappings[1].newId":"n1"}), "归属"),
    (fields(created=1, cancelled=1, **{"mappings[0].oldId":"o1","mappings[1].newId":"n1"}), "归属"),
    (fields(created=1, cancelled=1, **{"mappings[0].oldId":"o1","mapping[0].newId":"n1"}), "归属"),
    (fields(created=1, cancelled=1, **{"mappings[1].oldId":"o1","mappings[1].newId":"n1"}), "归属"),
    (fields(source="AUTO"), "仅核对了来源"),
    (fields(channel="agency", region="west", timestamp=599), "仅核对了来源"),
    (fields(status="PROCESSING", code=202), "受理"),
    (fields(status="IN_PROGRESS", requestId="R"), "受理"),
    (fields(**{"tickets[0].id":"one","tickets[1].verified":True}), "同一"),
    (fields(created=2, cancelled=2, mappings={}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1"}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1","old2":"new1"}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1","old2":None}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1","old2":True}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1","old2":""}), "归属"),
    (fields(created=2, cancelled=2, mappings={"old1":"new1","old2":"old2"}), "归属"),
    (fields(created=2, cancelled=2, mappings=[{"oldId":1,"newId":3},{"oldId":1,"newId":4}]), "归属"),
    (fields(created=2, cancelled=2, mappings=[{"oldId":1,"newId":3},{"oldId":2,"newId":3}]), "归属"),
    (fields(created=2, cancelled=2, **{"mappings.old1":"one","mappings.old2":"one"}), "归属"),
    (fields(**{"data.created":2,"data.cancelled":2,"meta.mappings":{"a":"c","b":"d"}}), "归属"),
])
def test_weak_outcomes_cannot_certify_business_result(db, assertions, hint):
    c = add_case(db, assertions=assertions)
    attempt(db, c)
    row = report(db)
    assert row["coverage_state"] == "insufficient"
    assert hint in " ".join(row["evidence"]["issues"])


@pytest.mark.parametrize("assertions", [
    fields(accepted=True, used=True, ticket="T"), fields(accepted=False, paid=0),
    fields(created=2, cancelled=2, mappings={"old1":"new1","old2":"new2"}),
    fields(count=0), fields(refunds=0), fields(state="COMPLETED"),
    fields(**{"rows[0].ticket":"one","rows[0].verified":True}),
    fields(created=2, cancelled=2, **{"mappings[0].oldId":"o2","mappings[0].newId":"n2",
                                     "mappings[1].oldId":"o1","mappings[1].newId":"n1"}),
    fields(**{"data.created":1,"data.cancelled":1,"data.mappings[0].old_id":1,"data.mappings[0].new_id":2}),
    fields(created=2, cancelled=2, **{"A":"NEW-A","B":"NEW-B"}),
    fields(created=2, cancelled=2, **{"order31":"order31-v2","order44":"order44-v2"}),
    fields(created=1.0, cancelled="1.0", mappings={"old":"new"}),
    fields(**{"tickets[0].id":"one","tickets[0].verified":True}),
    fields(created=0, cancelled=0, active=2),
    fields(created=2, cancelled=2, **{"mappings.old1":"new1","mappings.old2":"new2"}),
    fields(created=2, cancelled=2, mappings=[{"oldId":1,"newId":3},{"oldId":2,"newId":4}]),
    fields(**{"data.created":2,"data.cancelled":2,"data.mappings":{"b":"d","a":"c"}}),
])
def test_result_evidence_still_counts(db, assertions):
    c = add_case(db, assertions=assertions)
    attempt(db, c)
    assert report(db)["coverage_state"] == "passed"


@pytest.mark.parametrize("variant,want", [
    ("confirmed","passed"), ("confirmation_first","insufficient"), ("other_point","insufficient"),
    ("independent","insufficient"), ("reversed_log","insufficient"), ("status_only_tail","insufficient"),
])
def test_ack_requires_later_result_in_same_chain_and_point(db, variant, want):
    start = add_case(db, assertions=fields(accepted=True))
    final = add_case(db, assertions=fields(used=True, ticket="T"))
    if variant == "other_point":
        db.add(TestPoint(id=2,project_id=1,requirement_id=1,title="another",review_status="approved"))
        final.test_point_id = 2
    if variant == "status_only_tail":
        final.assertions = [{"type":"status_code", "expect":200}]
    ids = [start.id, final.id]
    if variant == "confirmation_first":
        ids.reverse()
    run = attempt(db, db.get(TestCase,ids[0]))
    run.execution_mode = "independent" if variant == "independent" else "sequence"
    run.total = run.passed = 2
    run.case_ids = ids[::-1] if variant == "reversed_log" else ids
    db.add(ExecutionResult(execution_id=run.id,case_id=ids[-1],status="passed",
          request_snapshot={"case_version":1,"target_id":target_id("http://127.0.0.1")},
          response_snapshot={"status_code":200}))
    row = report(db)
    assert row["coverage_state"] == want
    if variant in ("confirmation_first","reversed_log","status_only_tail"):
        assert row["evidence"]["passed"] == 0


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_retry_after_aborted_run_without_rows_is_visible(db, status):
    c = add_case(db)
    first = attempt(db,c,None,status=status)
    attempt(db,c)
    item = report(db)
    assert item["coverage_state"] == "needs_review"
    assert str(first.id) in " ".join(item["evidence"]["issues"])


@pytest.mark.parametrize("case_variant,should_pass", [
    ("correlated", True), ("same_token_other_business_field", False),
    ("missing", False), ("fixed_value", False), ("shadowed", False),
    ("only_echo", False), ("only_echo_plus_receipt", False), ("echo_and_other", False),
    ("same_row", True), ("wrong_row", False), ("wrong_row_with_ack", False),
    ("wrong_row_with_other_success", False), ("case_sensitive_rows", False),
])
def test_extracted_ticket_must_identify_the_observed_result(db, case_variant, should_pass):
    start = add_case(db, assertions=fields(accepted=True),
                     request={"extract":[{"name":"ref","path":"$.ticket"}]})
    values = {"used":True, "ticket":"{{ref}}"}
    request = {"path":"/result/{{ref}}"}
    if case_variant == "same_token_other_business_field":
        values["orderId"] = values.pop("ticket")
    elif case_variant == "missing":
        del values["ticket"]
    elif case_variant == "fixed_value":
        values["ticket"] = "FIXED"
    elif case_variant == "shadowed":
        request["variables"] = [{"name":"ref","value":"FIXED"}]
    elif case_variant == "echo_and_other":
        values = {"request.ticket":"{{ref}}","result.used":True}
    elif case_variant == "case_sensitive_rows":
        values = {"tickets.ticket":"{{ref}}","Tickets.used":True}
    elif "row" in case_variant:
        index = 0 if case_variant == "same_row" else 1
        values = {"rows[0].ticket":"{{ref}}", f"rows[{index}].used":True}
        if case_variant == "wrong_row_with_ack":
            values["rows[0].accepted"] = True
        if case_variant == "wrong_row_with_other_success":
            values.update({"rows[1].ticket":"other", "rows[0].code":200})
    elif case_variant.startswith("only_echo"):
        del values["used"]
        if case_variant.endswith("receipt"):
            values["received"] = True
    terminal = add_case(db, assertions=fields(**values), request=request)
    run = attempt(db,start)
    run.total = run.passed = 2
    run.execution_mode = "sequence"
    run.case_ids = [start.id,terminal.id]
    db.add(ExecutionResult(execution_id=run.id,case_id=terminal.id,status="passed",
          request_snapshot={"case_version":1,"target_id":target_id("http://127.0.0.1")},
          response_snapshot={"status_code":200}))
    row = report(db)
    assert row["coverage_state"] == ("passed" if should_pass else "insufficient")
    if not should_pass:
        assert row["evidence"]["passed"] == 0
        assert any("同一" in issue for issue in row["evidence"]["issues"])


@pytest.mark.parametrize("indices,expected", [
    ((0, 0, 1), "insufficient"),
    ((0, 1, 0, 1), "passed"),
])
def test_repeated_case_extractions_are_distinct_obligations(db, indices, expected):
    issue = add_case(db, assertions=fields(accepted=True),
                     request={"extract":[{"name":"ref","path":"$.ticket"}]})
    check = add_case(db, assertions=fields(verified=True, ticket="{{ref}}"))
    run = attempt(db, issue)
    run.execution_mode = "sequence"
    run.case_ids = [[issue.id, check.id][index] for index in indices]
    run.total = run.passed = len(indices)
    for cid in run.case_ids[1:]:
        db.add(ExecutionResult(execution_id=run.id, case_id=cid, status="passed",
              request_snapshot={"case_version":1, "target_id":target_id("http://127.0.0.1")},
              response_snapshot={"status_code":200}))
    assert report(db)["coverage_state"] == expected


def test_retry_origin_is_still_reachable_beyond_recent_trace_rows(db):
    case = add_case(db)
    first = attempt(db, case, "failed")
    for _ in range(12):
        attempt(db, case)
    assert first.id not in {r["execution_id"] for r in requirement_trace(db, 1)["api_executions"]}
    result = report(db)
    assert result["coverage_state"] == "needs_review"
    assert result["evidence"]["retry_sources"] == [
        {"kind": "api", "asset_id": case.id, "run_id": first.id,
         "result_id": db.query(ExecutionResult).filter_by(execution_id=first.id).one().id}
    ]


@pytest.mark.parametrize("prior", ["interrupted", "error", "missing_result", "cleanup_failed", "other_project", "other_version"])
def test_web_retry_never_erases_prior_interruption_or_false_success(db, prior):
    source = add_case(db, case_type="functional")
    db.add(E2EEnvironment(id=1, project_id=1, name="web", code="web"))
    db.add(E2EScenario(id=1, project_id=1, name="check", code="check", requirement_id=1,
        source_test_case_id=source.id, source_case_version=1, current_version=2,
        review_status="approved", enabled=True))
    for index in (1, 2):
        interrupted = index == 1 and prior in ("interrupted", "error", "other_project", "other_version")
        version = 1 if index == 1 and prior == "other_version" else 2
        run = E2ERun(id=index, project_id=2 if index == 1 and prior == "other_project" else 1,
            environment_id=1, status=("interrupted" if prior == "interrupted" else "error") if interrupted else "passed",
            total_count=1, passed_count=int(not interrupted), error_count=int(interrupted),
            scenario_snapshot=[{"scenario_id": 1, "version": version}])
        db.add(run)
        if interrupted:
            continue
        if index == 2 or prior != "missing_result":
            db.add(E2EStepResult(run_id=index, scenario_id=1, scenario_version=version, step_index=-1,
                                 action="scenario:result", status="passed"))
        db.add(E2EStepResult(run_id=index, scenario_id=1, scenario_version=version, action="assert_text", status="passed"))
        if index == 1 and prior == "cleanup_failed":
            db.add(E2EStepResult(run_id=index, scenario_id=1, scenario_version=version,
                                 action="cleanup:click", status="failed"))
    item = report(db)
    if prior in ("other_project", "other_version"):
        assert item["coverage_state"] == "passed"
        assert not item["evidence"].get("retry_sources")
    else:
        assert item["coverage_state"] == "needs_review"
        assert item["evidence"]["review"] == 1
        assert item["evidence"]["retry_sources"] == [{"kind": "e2e", "asset_id": 1, "run_id": 1}]


@pytest.mark.parametrize("prior", ["missing_result", "missing_http", "missing_finish", "worker_failure", "zero_total", "contradictory_exit"])
def test_api_ambiguous_terminal_attempt_prevents_unqualified_retry_pass(db, prior):
    case = add_case(db)
    first = attempt(db, case)
    result = db.query(ExecutionResult).one()
    if prior == "missing_result":
        db.delete(result)
    elif prior == "missing_http":
        result.response_snapshot = {}
    elif prior == "missing_finish":
        first.finished_at = None
    elif prior == "worker_failure":
        first.error_code = "worker_crashed"
    elif prior == "zero_total":
        first.total = 0
    else:
        first.return_code = 1
    assert report(db)["coverage_state"] != "passed"
    from app.api.routes import get_execution, list_executions
    for display in (get_execution(first.id, db=db, include_diagnostics=True)["execution"],
                    list_executions(db=db, include_diagnostics=True)["items"][0]):
        assert "不一致" in display["outcome_warning"] or "响应" in display["outcome_warning"]
    attempt(db, case)
    item = report(db)
    assert item["coverage_state"] == "needs_review"
    assert item["evidence"]["retry_sources"][0]["run_id"] == first.id


def test_coverage_points_to_the_failed_occurrence_even_if_last_step_passed(db):
    case = add_case(db)
    run = attempt(db, case, "failed")
    failed = db.query(ExecutionResult).one()
    run.execution_mode = "sequence"
    run.case_ids = [case.id, case.id]
    run.total, run.passed = 2, 1
    later = ExecutionResult(execution_id=run.id, case_id=case.id, status="passed",
                            request_snapshot=failed.request_snapshot, response_snapshot=failed.response_snapshot)
    db.add(later)
    row = report(db)
    assert row["coverage_state"] == "failed"
    assert row["last_execution"]["result_id"] == failed.id
    assert row["evidence"]["failure_sources"] == [
        {"kind": "api", "run_id": run.id, "asset_id": case.id, "result_id": failed.id}]
    trace = requirement_trace(db, 1)
    assert [item["result_id"] for item in trace["api_executions"]] == [later.id, failed.id]
    assert trace["cases"][0]["last_execution"]["result_id"] == later.id
    assert "private detail" not in str(row)
    attempt(db, case)
    new = report(db)
    assert new["evidence"]["retry_sources"][0]["result_id"] == failed.id
    assert not new["evidence"].get("failure_sources")

@pytest.mark.parametrize("damage", [
    {"outcome_code": None}, {"outcome_code": False}, {"outcome_code": ""},
    {"case_version": True}, {"case_version": 1.0},
])
def test_invalid_frozen_api_metadata_does_not_certify_coverage(db, damage):
    case = add_case(db)
    run = attempt(db, case, version=damage.get("case_version", 1))
    row = run.results[0]
    row.request_snapshot = {**row.request_snapshot, **damage}
    db.flush()
    db.refresh(row)
    assert type(row.request_snapshot["case_version"]) is type(damage.get("case_version", 1))
    item = report(db)
    assert item["coverage_state"] != "passed" and item["evidence"]["issues"]
