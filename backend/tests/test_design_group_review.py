"""需求整组测试点的预演、人工审核和起草是不同决定。任何一次失败不得扩大写入范围。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from app.casegen import functional
from app.models import Execution, Requirement, ReviewRecord, TestCase, TestCaseVersion, TestPoint
from tests.test_design_advance import advance
from tests.test_design_depth import CRUISE
from tests.test_design_guidance import approve, progress
from tests.test_preparation import api
from tests.test_preparation_generation import create


def group(c):
    rid = create(c, CRUISE)
    step = advance(c, rid)
    assert "review_group" not in step
    preview = progress(c, rid, point_id=step["target_id"])
    assert preview["step"] == "review_point"
    rows = preview["review_group"]
    assert len(rows) == 3
    assert len({r["quote"] for r in rows}) == 3 and all(r["quote"] in CRUISE for r in rows)
    allocated = [i for r in rows for i in r["check_indexes"]]
    checks = preview["source_coverage"]["checks"]["rows"]
    assert sorted(allocated) == list(range(21)) and len(checks) == 21
    assert all(checks[i]["basis"] in r["quote"] for r in rows for i in r["check_indexes"])
    return rid, rows


def approve_group(c, rows):
    payload = {"ids":[row["id"] for row in rows], "reviewer":"ui", "action":"approve"}
    revisions = {row["id"]:row["review_revision"] for row in rows}
    url = "/api/testpoints/bulk-review"
    dry = c.post(url,json={**payload,"expected_revisions":revisions,"dry_run":True})
    assert dry.status_code == 200, dry.text
    assert sorted(dry.json()["ids"]) == sorted(payload["ids"])
    return url, {**payload, "preview_token":dry.json()["preview_token"]}


def draft(c, rid, ids):
    return c.post(f"/api/reports/requirements/{rid}/draft-cases", json={"project_id":11, "point_ids":ids})


def test_only_after_real_approval_and_replay_cannot_overwrite(api, monkeypatch):
    c, sessions = api
    def forbid(*args, **kwargs):
        pytest.fail("集中核对过程中不能使用模型")
    monkeypatch.setattr(functional, "_llm_generate_for_point", forbid)
    rid, rows = group(c)
    ids = [r["id"] for r in rows]
    endpoint, payload = approve_group(c, rows)
    with sessions() as db:
        reviews = db.query(ReviewRecord).count()
        assert all(not row.locked and row.review_status == "draft" for row in db.query(TestPoint))
    assert draft(c, rid, ids).status_code == 409
    with sessions() as db:
        assert db.query(ReviewRecord).count() == reviews and db.query(TestCase).count() == 0
    assert c.post(endpoint,json=payload).json()["affected"] == 3
    assert not progress(c, rid, point_id=ids[0]).get("review_group")
    with sessions() as db:
        assert db.query(ReviewRecord).count() == reviews+3 and db.query(TestCase).count() == 0
    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(lambda _:draft(c, rid, ids), range(2)))
    assert sorted(r.status_code for r in responses)==[200,409]
    state = next(r.json() for r in responses if r.status_code==200)
    assert state["step"]=="review_case" and state["cases"]=={"total":21,"approved":0}
    with sessions() as db:
        assert all(p.locked and p.review_status=="approved" for p in db.query(TestPoint))
        assert db.query(ReviewRecord).count()==reviews+3 and not db.query(Execution).count()
        assert db.query(TestCase).count()==db.query(TestCaseVersion).count()==21
        assert not db.query(TestCase).filter_by(status="approved").count()
        db.query(TestCase).first().deleted_at=datetime.utcnow()
        db.commit()
    assert draft(c, rid, ids).status_code==409


@pytest.mark.parametrize("change", ["modified", "stale", "removed", "partial", "changed_source"])
def test_stale_preview_and_changed_scope_api_recheck_before_deciding(api, change):
    c, sessions = api
    rid, rows = group(c)
    ids = [r["id"] for r in rows]
    endpoint, payload = approve_group(c, rows)
    if change=="partial":
        approve(c, "testpoints", ids[-1])
    else:
        with sessions() as db:
            last=db.get(TestPoint,ids[-1])
            if change=="modified":
                last.manual_edited=True
                last.title="改过的测试点"
            elif change=="stale":
                last.stale=True
            elif change=="removed":
                last.deleted_at=datetime.utcnow()
            else:
                db.get(Requirement,rid).stale=True
            db.commit()
    assert c.post(endpoint,json=payload).status_code==409
    assert "review_group" not in progress(c,rid,point_id=ids[0])
    assert draft(c,rid,ids).status_code==409
    with sessions() as db:
        assert not db.query(TestCase).count()
        assert db.get(TestPoint,ids[0]).review_status=="draft"


def test_exact_scope_rejection_no_fallback_to_other_project_or_external_model(api):
    c, sessions = api
    rid, rows = group(c)
    ids = [r["id"] for r in rows]
    other = create(c,"员工提交入职申请，填写姓名、工号、入职日期，提交后由主管审批。")
    outsider=advance(c,other)["target_id"]
    endpoint, payload = approve_group(c,rows)
    assert c.post(endpoint,json=payload).status_code==200
    for altered in [ids[:2], [*ids[:2],outsider], [*ids,outsider]]:
        assert draft(c, rid, altered).status_code==409
    for invalid in [[],[ids[0]],ids*2,["1","2"],[True,2],[1,-1],list(range(1,52))]:
        assert draft(c, rid, invalid).status_code==422
    with sessions() as db:
        assert not db.query(TestCase).count()
        assert not db.get(TestPoint, outsider).locked


def test_failed_point_leaves_no_partial_drafts_and_recovery_needs_no_repeat_approval(api,monkeypatch):
    c, sessions = api
    rid, rows = group(c)
    ids = [r["id"] for r in rows]
    endpoint, payload = approve_group(c,rows)
    assert c.post(endpoint,json=payload).json()["affected"]==len(ids)
    original = functional._local_for_point
    def fail_one(context, point, **kwargs):
        if point.id == ids[-1]:
            return [], {"status":"error","error_code":"synthetic_failure"}
        return original(context,point,**kwargs)
    with monkeypatch.context() as m:
        m.setattr(functional, "_local_for_point", fail_one)
        assert draft(c, rid, ids).status_code==409
    with sessions() as db:
        assert not db.query(TestCase).count() and not db.query(TestCaseVersion).count()
        assert all(p.locked for p in db.query(TestPoint))
    assert draft(c, rid, ids).json()["cases"]["total"]==21
