"""105. Recommendations require real links, never authorization or execution."""
import pytest

from app.models import Execution, ExecutionResult, TestCase, Requirement
from tests.test_regression_impact import sandbox, report, URL, INPUT
from tests.test_preparation import api, preview, API, TICKET


def ask(c, p, scope=INPUT, **more):
    return c.post(URL + "/advice", json={"scope": scope, "fingerprint": p["fingerprint"], **more})


def run(db, n, status="failed", pid=1, case=1, **kw):
    r = Execution(
        id=n,
        project_id=pid,
        status="completed",
        case_ids=[case],
        total=1,
        failed=int(status == "failed"),
        passed=int(status == "passed"),
    )
    for k, v in kw.items():
        setattr(r, k, v)
    db.add(r)
    db.flush()
    db.add(
        ExecutionResult(
            case_id=case,
            execution_id=n,
            status=status,
            error_message="SECRET-HISTORY",
            response_snapshot={"password": "do not include"},
        )
    )
    db.commit()


def test_priority_follows_scope_and_prior_failures(sandbox):
    c, f, writes = sandbox
    p = report(c)
    with f() as db:
        run(db, 23)
        run(db, 24, "passed")
        run(db, 25, pid=2)
        run(db, 26, case=8)
        run(db, 27, case_ids=[99])
        run(db, 28, case_ids=[1, 1])
        run(db, 29, case_ids=[1], total=0)
        run(db, 30, case_ids=[1])
        db.add(ExecutionResult(execution_id=30, case_id=1, status="passed"))
        db.commit()
    writes.clear()
    r = ask(c, p)
    assert r.status_code == 200, r.text
    assert not any(v in r.text for v in ["hidden", "SECRET", "/credits", "password", "src/", "页面查询", "do not include"])
    a = r.json()
    assert len(a["rows"]) == len(p["candidates"])
    assert a["release_authorized"] is False and a["executed"] is False
    top = a["rows"][0]
    assert top["id"] == 1 and top["kind"] == "api" and top["priority"] == "first"
    assert top["history"] == {"failed_run": 23, "latest_run": 24, "latest_status": "passed"}
    assert set(top["basis"]) >= {"requirement", "schema"}
    assert not any(i["history"] for i in a["rows"][1:])
    assert not writes
    assert ask(c, p, snapshot=a["snapshot"]).json() == a
    with f() as db:
        run(db, 31)
    assert ask(c, p, snapshot=a["snapshot"]).status_code == 409
    assert ask(c, p).json()["rows"][0]["history"]["latest_run"] == 31
    with f() as db:
        db.get(TestCase, 1).version += 1
        db.commit()
    assert ask(c, p).status_code == 409


@pytest.mark.parametrize("status", ["running", "failed", "cancelled"])
def test_ignore_incomplete_histories(sandbox, status):
    c, f, _ = sandbox
    with f() as db:
        run(db, 31)
        db.get(Execution, 31).status = status
        db.commit()
    scope = {"project_id": 1, "requirement_ids": [1]}
    p = report(c, scope)
    assert not any(i["history"] for i in ask(c, p, scope).json()["rows"])
    assert ask(c, p, scope | {"project_id": 3}).status_code == 409


def test_empty_scope_is_gap_and_no_promotion(sandbox):
    c, f, writes = sandbox
    scope = {"project_id": 1, "requirement_ids": [2]}
    res = ask(c, report(c, scope), scope).json()
    assert res["rows"] == [] and res["gap_count"] == 1 and not writes


def test_changed_text_scope_link_and_stale(api):
    c, f = api
    text = "开航当天手动同步游客实名制信息至外部系统，后续每小时自动同步一次。"
    old = preview(c, text)
    orig = c.post(API, json={"text": text, "title": old["title"], "sheet": old["sheet"], "project_id": 11}).json()
    params = {"mode": "revision", "project_id": 11, "source_id": orig["id"]}
    newtext = "开航当天手动同步游客实名制信息至外部系统，后续每2小时自动同步一次。"
    new = preview(c, newtext, **params)
    saved = c.post(
        API,
        json=params
        | {"text": newtext, "title": new["title"], "sheet": new["sheet"], "source_token": new["source_token"]},
    ).json()
    scope = {"project_id": 11, "requirement_ids": [orig["id"]]}
    p = report(c, scope)
    link = {"preparation_id": saved["id"], "edit_token": saved["edit_token"]}
    r = ask(c, p, scope, **link)
    assert r.status_code == 200 and "实名" not in r.text
    change = r.json()["comparison"]
    assert change["added"] == 1 and change["removed"] == 1 and "boundary" in change["focus"]
    with f() as db:
        db.get(Requirement, saved["id"]).review_status = "rejected"
        db.commit()
    assert ask(c, p, scope, **link).status_code == 409
    assert ask(c, p, scope, preparation_id=2).status_code == 422


@pytest.mark.parametrize(
    ("delta", "expected", "excluded"),
    [
        ("重复兑换同一张票不得重复核销。", "repeat", "access"),
        ("跨日班次归属次日。", "boundary", "access"),
        ("经销商不得主动发起尾款退款。", "access", "repeat"),
    ],
)
def test_review_focus_follows_specific_change(api, delta, expected, excluded):
    c, f = api
    draft = preview(c, TICKET)
    orig = c.post(API, json={"text": TICKET, "project_id": 11, "title": draft["title"], "sheet": draft["sheet"]}).json()
    params = {"mode": "supplement", "project_id": 11, "source_id": orig["id"]}
    previewed = preview(c, delta, **params)
    saved = c.post(
        API,
        json=params
        | {
            "text": delta,
            "title": previewed["title"],
            "sheet": previewed["sheet"],
            "source_token": previewed["source_token"],
        },
    ).json()
    scope = {"project_id": 11, "requirement_ids": [orig["id"]]}
    result = ask(c, report(c, scope), scope, preparation_id=saved["id"], edit_token=saved["edit_token"]).json()
    assert expected in result["comparison"]["focus"] and excluded not in result["comparison"]["focus"]
