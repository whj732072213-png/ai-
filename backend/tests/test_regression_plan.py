"""114. 可推迟项必须有保留的同源同输入只读检查。每条建议都可追溯。"""
import pytest

from app.models import TestCase, Execution
from tests.test_regression_impact import sandbox, report, INPUT
from tests.test_regression_advice import ask, run
from tests.test_preparation_impact import submitted, apply, proposal, report as decisions


# submitted 使用的 api 是准备单测试夹具，生成接口用例的工厂单独命名。
from tests.test_regression_impact import api as new_case
from tests.test_preparation import api

SCOPE = {"project_id": 1, "operations": ["GET /credits"]}


def add(factory, *cases):
    with factory() as db:
        db.add_all(cases)
        db.commit()


def plan(c, scope=SCOPE, **more):
    p = report(c, scope)
    response = ask(c, p, scope, **more)
    assert response.status_code == 200, response.text[:200]
    return response.json(), p


def row(a, cid, kind="api"):
    return next(item for item in a["rows"] if item["kind"] == kind and item["id"] == cid)


def pair(factory, **extra):
    add(factory, new_case(10, name="航次库存核对"), new_case(11, **{"name": "航次库存核对", **extra}))


def test_only_exact_approved_read_equivalents_can_defer(sandbox):
    c, f, writes = sandbox
    pair(f)
    writes.clear()
    a, p = plan(c, INPUT)
    assert not writes
    assert len(a["rows"]) == len(p["candidates"])
    assert row(a, 10)["selection"] == "include" and row(a, 10)["ci"]
    duplicate = row(a, 11)
    assert duplicate["selection"] == "defer" and duplicate["same_as"] == 10
    assert duplicate["ci"] and duplicate["reason"] == "equivalent"
    assert row(a, 2)["selection"] == "review" and not row(a, 2)["ci"]
    assert row(a, 5)["selection"] == "review" and not row(a, 5)["ci"]
    assert row(a, 4, "functional")["selection"] in ("priority", "review")
    assert row(a, 8, "web")["selection"] == "review"
    assert ask(c, p, INPUT, snapshot=a["snapshot"]).json() == a
    assert not any(x in str(a) for x in ["航次库存", "credits", "$.balance", "hidden", "src/", "raw-"])
    assert not a["executed"] and not a["release_authorized"] and not writes


@pytest.mark.parametrize(
    "delta",
    [
        dict(request={"method": "GET", "path": "/credits", "query": {"amount": "0.01"}}),
        dict(request={"method": "GET", "path": "/credits", "headers": {"X-Scope": "other"}}),
        dict(request={"method": "GET", "path": "/credits", "body": {"field": "test"}}),
        dict(assertions=[{"type": "jsonpath", "path": "$.balance", "expect": 26}]),
        dict(assertions=[{"type": "jsonpath", "path": "$.balance", "expect": "25"}]),
        dict(version=2),
        dict(level="P0"),
        dict(locked=True),
        dict(manual_edited=True),
        dict(test_point_id=2),
        dict(test_data={"balance": "low"}),
        dict(steps=["只改第二笔"]),
        dict(preconditions=["已过期"]),
        dict(scenario_type="negative"),
        dict(rule_refs=[21]),
        dict(source_ref="other"),
        dict(expected_result="到期后可查"),
        dict(name="其他场景"),
        dict(meta={"role": "dealer"}),
        dict(quality_issues=["needs-confirmation"]),
    ],
)
def test_distinct_boundary_inputs_or_manual_intent_are_not_treated_as_repeats(sandbox, delta):
    c, f, _ = sandbox
    pair(f, **delta)
    a, _ = plan(c)
    assert row(a, 11)["selection"] == "include" and row(a, 11)["same_as"] is None


@pytest.mark.parametrize(
    "flag", ["locked", "manual_edited", "level", "post", "history", "error", "failure_then_pass"]
)
def test_even_a_pair_of_matching_high_risk_checks_is_preserved(sandbox, flag):
    c, f, _ = sandbox
    pair(f)
    with f() as db:
        if flag == "post":
            for i in (10, 11):
                b = db.get(TestCase, i)
                b.test_point_id = 3
                b.requirement_id = None
                b.request = {"method": "POST", "path": "/credits"}
        elif flag in ("history", "failure_then_pass", "error"):
            run(db, 29, "error" if flag == "error" else "failed", case=10, failed=1)
            if flag == "failure_then_pass":
                run(db, 31, "passed", case=10)
        else:
            for i in (10, 11):
                setattr(db.get(TestCase, i), flag, "P0" if flag == "level" else True)
        db.commit()
    a, _ = plan(c, SCOPE if flag != "post" else {"project_id": 1, "operations": ["POST /credits"]})
    assert all(row(a, i)["selection"] == "include" for i in (10, 11))
    if flag == "post":
        assert not row(a, 10)["ci"]
    if flag in ("history", "error", "failure_then_pass"):
        assert row(a, 10)["reason"] == "past_problem"


def test_selection_snapshot_covers_inputs_beyond_request_digest(sandbox):
    c, f, _ = sandbox
    pair(f)
    a, p = plan(c)
    with f() as db:
        db.get(TestCase, 11).preconditions = ["隐含其他入口"]
        db.commit()
    assert ask(c, p, SCOPE, snapshot=a["snapshot"]).status_code == 409
    other, _ = plan(c)
    assert row(other, 11)["selection"] == "include"
    assert a["snapshot"] != other["snapshot"]


@pytest.mark.parametrize("action", ["edit", "retire", "keep"])
def test_human_choice_prioritizes_the_corresponding_case_only_while_current(submitted, action):
    c, f, d = submitted
    view = decisions(c, d)
    choice = proposal(view)
    cid = int(choice["key"].split(":")[1])
    choice["write_case"] = False
    if action != "edit":
        choice = dict(key=choice["key"], action=action, reason="已核实本次范围")
    adopted = apply(c, d, view, choices=[choice])
    assert adopted.status_code == 200, adopted.text[:200]
    current = adopted.json()
    scope = {"project_id": d["project_id"], "requirement_ids": [d["id"]]}
    link = dict(preparation_id=d["id"], edit_token=current["edit_token"])
    a, p = plan(c, scope, **link)
    item = row(a, cid, "functional")
    assert not item["ci"] and not item["selectable"]
    assert item["reason"] == "decision_" + action
    assert item["selection"] == ("priority" if action == "edit" else "review")
    with f() as db:
        assert not db.query(Execution).count()
        db.get(TestCase, cid).version += 1
        db.commit()
    again, _ = plan(c, scope, **link)
    assert row(again, cid, "functional")["reason"] != "decision_" + action
    assert ask(c, p, scope, **link, snapshot=a["snapshot"]).status_code == 409


@pytest.mark.parametrize(
    "word,category",
    [
        ("换房后回查库存占用", "capacity"),
        ("多个池超配后要调减配额", "capacity"),
        ("待审批与已驳回分别核对是否展示操作入口", "approval"),
        ("重新核对驳回状态", "approval"),
    ],
)
def test_review_focus_domains(word, category):
    from app.reports.regression_plan import focus_codes

    assert category in focus_codes(word)


def test_a_pending_hypothesis_is_not_a_confirmed_expected_result(sandbox):
    c, f, _ = sandbox
    with f() as db:
        b = db.get(TestCase, 4)
        b.meta = {"assistant_question": "SECRET-question"}
        b.level = "P0"
        db.commit()
    a, _ = plan(c, INPUT)
    b = row(a, 4, "functional")
    assert b["reason"] == "pending_rule" and b["selection"] == "review"
    assert "SECRET" not in str(a)


@pytest.mark.parametrize(
    "name,visible",
    [
        ("待确认 · 同订单乙票不能替甲票完成核销", True),
        ("待确认 · 账号 18888888888", False),
        ("待确认 · 密钥不可用", False),
        ("待确认 · https://site.test", False),
        ("待确认 · 取值 access_token", False),
    ],
)
def test_pending_scenarios_keep_readable_names_without_exposing_credentials(sandbox, name, visible):
    c, f, _ = sandbox
    with f() as db:
        db.get(TestCase, 4).name = name
        db.commit()
    found = next(x for x in report(c)["candidates"] if x["id"] == 4)
    assert ("乙票不能替甲票" in found["name"]) == visible
    if not visible:
        assert found["name"] == "检查编号 4"


@pytest.mark.parametrize("also_failed", [True, False])
def test_recovered_execution_error_keeps_its_own_check_and_trace(sandbox, also_failed):
    c, f, _ = sandbox
    pair(f)
    with f() as db:
        run(db, 23, "error", case=11, failed=1)
        run(db, 24, "error", case=11, failed=1)
        if also_failed:
            run(db, 25, "failed", case=11)
        run(db, 26, "passed", case=11)
        run(db, 27, "error", case=11, pid=2, failed=1)
    a, _ = plan(c)
    assert all(row(a, i)["selection"] == "include" for i in (10, 11))
    assert row(a, 11)["reason"] == "past_problem"
    assert row(a, 11)["history"] == {
        "latest_run": 26,
        "latest_status": "passed",
        "failed_run": 25 if also_failed else None,
        "error_run": 24,
    }
