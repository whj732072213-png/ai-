"""114. 计划与回执仅登记在本机，不把未签名回执当作平台运行、审批或发布依据。"""
from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from app.models import Execution, Project, ReviewRecord, TestCase, TestPoint
from tests.test_regression_advice import run
from tests.test_regression_impact import sandbox, URL, INPUT
from tests.test_regression_plan import pair, plan, SCOPE

END = URL + "/ci"
SECRET = "never-log-regression-raw"


def ok(r):
    assert r.status_code == 200, r.text[:200]
    assert not any(
        v in r.text
        for v in (SECRET, "航次", "$.balance", "credits", "source_token", "edit_token", "path", "raw-hidden")
    )
    return r.json()


def checked(c, scope=SCOPE):
    a, p = plan(c, scope)
    return dict(scope=scope, fingerprint=p["fingerprint"], snapshot=a["snapshot"])


def export(c, check, ids=(10,), build=3501, **extra):
    return c.post(END + "/plan", json=dict(analysis=check, build_id=build, case_ids=list(ids), **extra))


def history(c, check):
    return c.post(END + "/history", json=check)


def response(c, check, body, **extra):
    if "plan_id" not in extra:
        extra["plan_id"] = body["plan_id"] if isinstance(body, dict) else "0" * 32
    return c.post(
        END + "/receipt",
        json=dict(analysis=check, receipt=body if isinstance(body, str) else json.dumps(body), **extra),
    )


def deliver(plan, attempt=1, statuses=None):
    vals = statuses if statuses is not None else ["passed"] * len(plan["cases"])
    return {
        "schema": "atp-ci-receipt/v1",
        "plan_id": plan["plan_id"],
        "project_id": plan["project_id"],
        "build_id": plan["build_id"],
        "digest": plan["digest"],
        "attempt": attempt,
        "results": [dict(case, status=s) for case, s in zip(plan["cases"], vals)],
    }


@pytest.fixture
def ready(sandbox):
    c, f, writes = sandbox
    pair(f)
    with f() as db:
        # Quarantine the old spec in this test so the only CI-eligible pair is 10/11.
        db.get(TestCase, 5).status = "draft"
        db.commit()
    check = checked(c)
    writes.clear()
    return c, f, check, writes


def test_export_stable_ids_replay_and_manual_supplement(ready):
    c, f, check, writes = ready
    assert ok(history(c, check))["items"] == [] and not writes
    a = ok(export(c, check))
    p = a["entry"]["plan"]
    assert not a["duplicate"] and not p["executed"] and not p["release_authorized"]
    assert p["schema"] == "atp-ci-plan/v1" and len(p["plan_id"]) == 32 and len(p["digest"]) == 64
    assert p["cases"] == [{"id": 10, "version": 1}] and p["deferred_count"] == 1
    assert p["manual_count"] >= 3 and p["gap_count"] == 0
    assert a["entry"]["latest"] is None and a["entry"]["first_failure"] is None
    again = ok(export(c, check))
    assert again["duplicate"] and again["entry"] == a["entry"]
    full = ok(export(c, check, [11, 10]))["entry"]["plan"]
    assert full["plan_id"] != p["plan_id"] and full["deferred_count"] == 0
    assert full["cases"] == [{"id": 10, "version": 1}, {"id": 11, "version": 1}]
    assert ok(export(c, check, [10, 11]))["duplicate"]
    assert ok(export(c, check, build=3502))["entry"]["plan"]["plan_id"] != p["plan_id"]
    assert len(ok(history(c, check))["items"]) == 3
    with f() as db:
        assert not db.query(Execution).count()
        rows = db.query(ReviewRecord).all()
        assert len(rows) == 3 and all(r.target_type == "ci_scope" and r.target_id == 1 for r in rows)
        assert not any(
            v in str([r.after for r in rows])
            for v in ["/credits", "$.balance", "航次", "hidden", "source_token", check["fingerprint"]]
        )


@pytest.mark.parametrize(
    "ids,build",
    [
        ([], 4),
        ([10], True),
        ([10], "4"),
        ([10], 0),
        ([10], -2),
        ([10], 10**14),
        ([11], 4),
        ([10, 10], 4),
        ([10, 6], 4),
        ([10, 1], 4),
        ([10, 5], 4),
        ([10, 2], 4),
        ([10, 4], 4),
        ([10, 7], 4),
        ([10, 3], 4),
        ([True], 4),
        ([10.0], 4),
        ([10] * 201, 4),
    ],
)
def test_export_never_accepts_wrong_scope_or_silently_drops_recommended(ready, ids, build):
    c, f, check, writes = ready
    assert export(c, check, ids, build).status_code in (409, 422)
    assert not writes


def test_no_ci_when_only_functional_or_unlinked(sandbox):
    c, f, writes = sandbox
    check = checked(c, {"project_id": 1, "requirement_ids": [2]})
    assert export(c, check, [1]).status_code == 409
    assert not writes


def test_export_and_return_require_checked_snapshot(ready):
    c, f, check, writes = ready
    assert export(c, {k: v for k, v in check.items() if k != "snapshot"}).status_code == 422
    assert history(c, dict(check, snapshot="a" * 64)).status_code == 409
    assert export(c, check, api_key=SECRET).status_code == 422
    with f() as db:
        run(db, 31, case=10)
    writes.clear()
    assert export(c, check).status_code == 409 and not writes


def test_partial_failure_duplicate_and_full_retest_preserve_history(ready):
    c, f, check, writes = ready
    p = ok(export(c, check, [10, 11]))["entry"]["plan"]
    one = deliver(p, statuses=["passed"])
    first = ok(response(c, check, one))["entry"]
    assert first["latest"]["status"] == "incomplete" and first["latest"]["missing"] == [11]
    assert first["latest"]["passed"] == 1 and not first["first_failure"]
    assert ok(response(c, check, one))["duplicate"]
    assert response(c, check, deliver(p)).status_code == 409
    assert response(c, check, deliver(p, 3)).status_code == 409
    bad = deliver(p, 2, ["failed", "error"])
    second = ok(response(c, check, bad))["entry"]
    assert second["latest"]["status"] == "failed"
    assert second["latest"]["failed"] == [10] and second["latest"]["error"] == [11]
    assert second["first_failure"] == second["latest"]
    third = ok(response(c, check, deliver(p, 3, ["skipped", "passed"])))["entry"]
    assert third["latest"]["status"] == "incomplete" and third["latest"]["skipped"] == [10]
    good = ok(response(c, check, deliver(p, 4)))["entry"]
    assert good["latest"]["status"] == "reported_passed" and good["first_failure"] == second["latest"]
    assert good["latest"]["attempt"] == 4
    assert ok(response(c, check, one))["entry"] == good
    assert ok(history(c, check))["items"] == [good]
    assert all(not good[k] for k in ("release_authorized", "verified", "executed"))
    with f() as db:
        assert db.query(ReviewRecord).count() == 5
        assert not db.query(Execution).count() and db.get(TestCase, 10).version == 1


@pytest.mark.parametrize(
    "mutant",
    [
        {"schema": "v0"},
        {"project_id": 2},
        {"build_id": 3502},
        {"plan_id": "a" * 32},
        {"digest": "0" * 64},
        {"release_authorized": True},
        {"attempt": True},
        {"attempt": 0},
        {"attempt": 1.0},
        {"attempt": "01"},
        {"raw": SECRET},
        {"results": None},
        {"results": {}},
        {"results": [{"id": 10, "version": 1, "status": "ok"}]},
        {"results": [{"id": 10, "version": 2, "status": "passed"}]},
        {"results": [{"id": 10, "version": True, "status": "passed"}]},
        {"results": [{"id": "10", "version": 1, "status": "passed"}]},
        {"results": [{"id": 10, "version": 1, "status": "passed", "log": SECRET}]},
        {"results": [{"id": 11, "version": 1, "status": "passed"}]},
        {"results": [{"id": 10, "version": 1, "status": "passed"}] * 2},
    ],
)
def test_reject_wrong_tampered_or_overcomplete_receipts_without_logging(ready, mutant):
    c, f, check, writes = ready
    p = ok(export(c, check))["entry"]["plan"]
    writes.clear()
    r = response(c, check, deliver(p) | mutant)
    assert r.status_code in (409, 422) and SECRET not in r.text and not writes
    assert ok(history(c, check))["items"][0]["latest"] is None


def test_raw_file_duplicate_keys_depth_and_size_guard(ready):
    c, f, check, writes = ready
    p = ok(export(c, check))["entry"]["plan"]
    raw = json.dumps(deliver(p))
    writes.clear()
    for data in [
        raw.replace('"attempt": 1', '"attempt": 4,"attempt": 1'),
        raw.replace('"id": 10', '"id": 7,"id": 10'),
        SECRET,
        "[]",
        "[null]",
        "[" * 1100 + "]" * 1100,
        raw + " " * 131073,
    ]:
        r = response(c, check, data)
        assert r.status_code == 422 and SECRET not in r.text and not writes
    assert ok(response(c, check, deliver(p, statuses=[])))["entry"]["latest"]["missing"] == [10]


@pytest.mark.parametrize(
    "change", ["approval", "revision", "point", "manual", "history", "different_scope", "archived"]
)
def test_old_plan_not_reusable_after_drift_or_with_a_second_scope(ready, change):
    c, f, check, writes = ready
    p = ok(export(c, check))["entry"]["plan"]
    with f() as db:
        if change == "approval":
            db.get(TestCase, 10).status = "rejected"
        if change == "revision":
            db.get(TestCase, 10).version = 2
        if change == "point":
            db.get(TestPoint, 1).title = "更新测试点"
        if change == "manual":
            db.get(TestCase, 10).steps = ["修改测试条件"]
        if change == "history":
            run(db, 21, case=10)
        if change == "archived":
            db.get(Project, 1).status = "archived"
        db.commit()
    writes.clear()
    if change != "different_scope":
        assert response(c, check, deliver(p)).status_code == 409
    if change != "archived":
        fresh = checked(c, INPUT if change == "different_scope" else SCOPE)
        assert ok(history(c, fresh))["total"] == 0
        assert response(c, fresh, deliver(p)).status_code == 409
    assert not writes


def test_same_export_and_receipt_posted_concurrently_append_only_once(ready):
    c, f, check, writes = ready
    with ThreadPoolExecutor(2) as pool:
        packets = list(pool.map(lambda _: ok(export(c, check)), range(2)))
        assert sum(a["duplicate"] for a in packets) == 1
        p = packets[0]["entry"]["plan"]
        receipts = list(pool.map(lambda _: ok(response(c, check, deliver(p))), range(2)))
        assert sum(a["duplicate"] for a in receipts) == 1
    with f() as db:
        assert db.query(ReviewRecord).count() == 2


def test_receipt_must_match_the_open_plan_even_when_both_belong_to_current_scope(ready):
    c, f, check, writes = ready
    a = ok(export(c, check))["entry"]["plan"]
    b = ok(export(c, check, build=3202))["entry"]["plan"]
    writes.clear()
    assert response(c, check, deliver(a), plan_id=b["plan_id"]).status_code == 409
    assert not writes


def test_paging_finds_the_original_build_after_ten_exports(ready):
    c, f, check, _ = ready
    for b in range(10):
        ok(export(c, check, build=b + 1))
    h = ok(c.post(END + "/history?page=2", json=check))
    assert h["page"] == 2 and h["size"] == 8 and h["total"] == 10
    assert [x["plan"]["build_id"] for x in h["items"]] == [2, 1]


def test_reopening_unchanged_scope_after_restart_requires_fresh_preview(ready, monkeypatch):
    from app.reports import regression_impact, regression_advice

    c, f, check, _ = ready
    p = ok(export(c, check))["entry"]["plan"]
    monkeypatch.setattr(regression_impact, "_KEY", "f" * 64)
    monkeypatch.setattr(regression_advice, "_KEY", "e" * 64)
    assert response(c, check, deliver(p)).status_code == 409
    fresh = checked(c)
    assert fresh["snapshot"] != check["snapshot"]
    assert ok(history(c, fresh))["items"][0]["plan"] == p
    assert ok(response(c, fresh, deliver(p)))["entry"]["latest"]["status"] == "reported_passed"


def test_middle_round_does_not_disappear_or_replace_first_failure_after_refresh(ready):
    c, f, check, _ = ready
    packet = ok(export(c, check))["entry"]["plan"]
    for attempt in range(1, 11):
        state = "failed" if attempt == 1 else ("passed" if attempt == 10 else "skipped")
        ok(response(c, check, deliver(packet, attempt, [state])))
    entry = ok(history(c, check))["items"][0]
    assert entry["first_failure"]["attempt"] == 1
    assert entry["latest"]["attempt"] == 10
    assert [item["attempt"] for item in entry["recent"]] == [9, 8, 7, 6, 5]
    assert all(r["status"] == "incomplete" and r["skipped"] == [10] for r in entry["recent"])
    with f() as db:
        assert db.query(ReviewRecord).filter_by(action="ci_receipt").count() == 10
