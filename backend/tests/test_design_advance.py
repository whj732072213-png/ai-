"""连续设计只补空白，确认、驳回、执行和结果仍由人决定。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from app.models import Execution, Requirement, ReviewRecord, ReviewWorksheet, TestCase, TestCaseVersion, TestPoint
from tests.test_design_guidance import TICKET_TEXT, TWO_RULES, approve, progress
from tests.test_design_reuse import WORK, design
from tests.test_preparation import api
from tests.test_preparation_generation import create


def advance(c, rid, status=200, **kw):
    result = c.post(f"/api/reports/requirements/{rid}/draft-next", json={"project_id": 11, **kw})
    assert result.status_code == status, result.text
    return result.json()


def test_fill_only_the_missing_local_step(api, monkeypatch):
    from app.casegen import functional
    from app.testpoint import requirement_rules
    monkeypatch.setattr(functional, "_llm_generate_for_point", lambda *a, **kw: pytest.fail("不可调用模型"))
    monkeypatch.setattr(requirement_rules, "_llm_points", lambda *a, **kw: pytest.fail("不可调用模型"))
    c, sessions = api
    rid = create(c, TICKET_TEXT, approve=False)
    with sessions() as db:
        initial_reviews = db.query(ReviewRecord).count()
    assert progress(c, rid)["local_drafts"]
    assert advance(c, rid)["step"] == "review_requirement"
    with sessions() as db:
        assert db.query(TestPoint).count() == 0
        assert db.query(ReviewRecord).count() == initial_reviews
    approve(c, "requirements", rid)
    with ThreadPoolExecutor(2) as pool:
        states = list(pool.map(lambda _: advance(c, rid), range(2)))
    assert [s["step"] for s in states] == ["review_point"] * 2
    point = states[0]["target_id"]
    assert point == states[1]["target_id"]
    assert advance(c, rid, point_id=point)["step"] == "review_point"
    with sessions() as db:
        assert db.query(TestPoint).one().review_status == "draft"
        assert db.query(TestCase).count() == 0
    approve(c, "testpoints", point)
    # Replaying the prior requirement action must not generate cases.
    assert advance(c, rid)["step"] == "make_cases"
    with ThreadPoolExecutor(2) as pool:
        states = list(pool.map(lambda _: advance(c, rid, point_id=point), range(2)))
    assert states[0]["target_id"] == states[1]["target_id"]
    assert states[0]["step"] == "review_case" and states[0]["cases"] == {"total":4,"approved":0}
    with sessions() as db:
        reviews = db.query(ReviewRecord).count()
        row = db.get(TestCase, states[0]["target_id"])
        assert row.status == "needs_review"
        row.name, row.manual_edited = "手工改写保留", True
        db.commit()
    assert advance(c, rid, point_id=point)["step"] == "review_case"
    with sessions() as db:
        assert db.query(TestCase).count() == db.query(TestCaseVersion).count() == 4
        assert db.get(TestCase, states[0]["target_id"]).name == "手工改写保留"
        assert db.query(ReviewRecord).count() == reviews
        assert db.query(Execution).count() == db.query(ReviewWorksheet).count() == 0


def test_bad_link_conflicts_and_nonlocal_requirements_do_not_generate(api):
    c, sessions = api
    rid = create(c, TICKET_TEXT)
    blocked = create(c, TWO_RULES)
    assert advance(c, blocked)["step"] == "clarify"
    advance(c, rid, 404, project_id=12)
    advance(c, blocked, 404, point_id=999999)
    for payload in ({"point_id":0}, {"point_id":True}, {"case_id":4}, {"project_id":"11"}, {"approve":True}):
        advance(c, rid, 422, **payload)
    with sessions() as db:
        db.get(Requirement, rid).meta = {}
        db.commit()
    assert not progress(c, rid)["local_drafts"]
    advance(c, rid, 409)
    with sessions() as db:
        assert db.query(TestCase).count() == db.query(TestPoint).count() == 0


@pytest.mark.parametrize("kind", ["point", "case"])
def test_does_not_recreate_deleted_children(api, kind):
    c, sessions = api
    rid = create(c, TICKET_TEXT)
    pid = advance(c, rid)["target_id"]
    kw = {}
    if kind == "case":
        approve(c, "testpoints", pid)
        kw = {"point_id":pid}
        assert advance(c, rid, **kw)["step"] == "review_case"
    with sessions() as db:
        cls = TestCase if kind == "case" else TestPoint
        for row in db.query(cls):
            row.deleted_at = datetime.utcnow()
        db.commit()
    state = advance(c, rid, **kw)
    assert "删除" in state["pause"] and not state["cases"]["total"]
    with sessions() as db:
        assert not db.query(cls).filter_by(deleted_at=None).first()


def test_combine_only_currently_eligible_approved_cases_and_recheck_at_save(api):
    c, sessions = api
    rid = create(c, TICKET_TEXT)
    pid = advance(c, rid)["target_id"]
    approve(c, "testpoints", pid)
    advance(c, rid, point_id=pid)
    with sessions() as db:
        a, b, d, pending = [row.id for row in db.query(TestCase)]
    for cid in (a,b,d):
        approve(c, "testcases", cid)
    with sessions() as db:
        db.get(TestCase, d).stale = True
        db.commit()
    assert "bundle" not in progress(c, rid, case_id=a)
    assert "bundle" not in progress(c, rid, case_id=pending, collect=True)
    bundle = progress(c, rid, case_id=a, collect=True)["bundle"]
    items = bundle["items"]
    assert {r["origin"]["id"] for r in items} == {a,b}
    assert bundle["preparation"] and bundle["cleanup"]
    assert bundle["excluded"] == 2 and not bundle.get("owner") and not bundle.get("build")
    assert c.post(WORK, json=design(items=items)).status_code == 200
    with sessions() as db:
        assert db.query(ReviewWorksheet).one().events == []
        db.get(TestCase, b).version += 1
        db.commit()
    assert c.post(WORK, json=design(items=items)).status_code == 409
    with sessions() as db:
        db.get(TestPoint, pid).stale = True
        db.commit()
    assert "bundle" not in progress(c, rid, case_id=a, collect=True)
