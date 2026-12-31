"""将分组前的人工依据、单句检查与跨句探索放在同一份材料中复验。"""
import pytest

from app.models import Execution, Requirement, TestCase, TestPoint
from app.requirement import preparation, preparation_rules, related_checks
from app.reports.designs import _case_expectation
from tests.test_cruise_preparation import CHANGE, APPROVAL, RELEASE
from tests.test_design_depth import approve_all
from tests.test_design_guidance import progress
from tests.test_design_independent_clauses import MODE, PRE
from tests.test_preparation import api, preview
from tests.test_preparation_generation import cases, create, generate


JOINED = MODE + "；" + PRE
PARTS = (CHANGE, APPROVAL, RELEASE)
RAW = "\n".join((JOINED + "。", *PARTS))


def test_one_preview_verifies_the_whole_source_once_and_does_not_lose_earlier_points(api, monkeypatch):
    c, _ = api
    original = preparation_rules.supported_quotes
    calls = []

    def observed(text):
        calls.append(text)
        return original(text)

    monkeypatch.setattr(preparation_rules, "supported_quotes", observed)
    draft = preview(c, RAW, project_id=11)
    assert not calls
    a = draft["action_preview"]
    assert a["eligible"] == 5 and len(a["rows"]) == a["planned"] + a["exploratory"]
    [(check, anchor)] = related_checks.combinations(original(RAW))
    match = [x for x in a["rows"] if x["title"] == check.title]
    assert len(match) == 1 and match[0]["basis"] == anchor and match[0]["exploratory"]
    assert not match[0]["outcome"] and match[0]["question"] == check.question
    assert all(any(x["basis"] == basis and x["line"] == 1 for x in a["rows"]) for basis in (PRE, MODE))


@pytest.mark.parametrize("legacy", [False, True])
def test_cross_check_generation_collection_and_direct_pick_reuse_the_approved_grouping(api, monkeypatch, legacy):
    c, sessions = api
    with monkeypatch.context() as older:
        if legacy:
            older.setattr(preparation, "independent_parts", lambda _: ())
        rid = create(c, RAW)
    with sessions() as db:
        req = db.get(Requirement, rid)
        saved = preparation_rules.saved_quotes(req)
    assert saved[0] == (JOINED if legacy else MODE)
    assert generate(c, rid)["inserted"] == len(saved)
    with sessions() as db:
        points = [p.id for p in db.query(TestPoint)]
    called = []
    original = related_checks.for_source

    def capture(text, *, verified=None):
        if text == RAW:
            called.append(tuple(verified or []))
        return original(text, verified=verified)

    monkeypatch.setattr(related_checks, "for_source", capture)
    result = cases(c, points)
    assert result["inserted"] and not result["failed"]
    assert called == [tuple(saved)]
    [(check, anchor)] = related_checks.combinations(saved)
    with sessions() as db:
        ids = [r.id for r in db.query(TestCase)]
        assert not db.query(Execution).count()
    approve_all(c, points, ids)
    called.clear()
    state = progress(c, rid, collect=True, batch_no=1)
    checks = state["source_coverage"]["checks"]
    assert state["source_coverage"]["eligible"] == len(saved)
    assert len(state["bundle"]["items"]) == len(ids)
    assert not called
    title = check.title
    matches = [r for r in checks["rows"] if r["title"] == title]
    assert len(matches) == 1 and matches[0]["case_id"] in ids and matches[0]["exploratory"]
    assert not any(r["case_id"] == matches[0]["case_id"] for r in checks["unmatched"])
    with sessions() as db:
        case = db.get(TestCase, matches[0]["case_id"])
        picked = _case_expectation(case, db.get(Requirement, rid), db.get(TestPoint, case.test_point_id))
        assert check.question in picked and anchor in picked
        assert called == [tuple(saved)]
