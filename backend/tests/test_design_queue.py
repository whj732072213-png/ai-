"""Continuation follows the same document, with no change to stored review states."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import event

from app.models import Clarification, Document, Requirement, ReviewRecord, TestCase, TestPoint
from tests.test_preparation import api


@pytest.fixture
def lineage(api):
    client, sessions = api
    with sessions() as db:
        for ident, project in ((1, 11), (2, 11), (3, 12)):
            db.add(Document(id=ident, project_id=project, doc_type="prd", name="换货", raw="换货", content_hash=str(ident)))
        db.flush()
        for ident, document, project in ((1, 1, 11), (2, 1, 11), (3, 1, 11), (4, 2, 11), (5, 3, 12)):
            db.add(Requirement(id=ident, document_id=document, project_id=project, title=f"换货 {ident}",
                               review_status="approved", locked=True))
            db.add(TestPoint(id=ident, requirement_id=ident, project_id=project, title="换货", review_status="approved"))
        db.flush()
        for ident in range(1, 6):
            db.add(TestCase(id=ident, project_id=12 if ident == 5 else 11, requirement_id=ident,
                            test_point_id=ident, name="换货", case_type="functional",
                            status="approved" if ident <= 3 else "draft"))
        db.commit()
    return client, sessions


@pytest.mark.parametrize("resource,field", [("requirements", "review_status"), ("testpoints", "review_status"),
                                             ("testcases", "status")])
def test_unreviewed_is_a_list_filter_only_and_precedes_pagination(lineage, resource, field):
    client, sessions = lineage
    with sessions() as db:
        for ident, state in enumerate(("needs_review", "draft", "generated", "approved", "rejected", "draft"), 10):
            db.add(Requirement(id=ident, project_id=11, document_id=1, title="同名", review_status=state, stale=ident==15))
            db.add(TestPoint(id=ident, project_id=11, requirement_id=1, title="同名", review_status=state, stale=ident==15))
            db.flush()
            db.add(TestCase(id=ident, project_id=11, requirement_id=1, test_point_id=1, name="同名",
                            case_type="functional", status=state, stale=ident==15))
        db.commit()
    def page(value, **extra):
        doc_filter = "document_id" if resource == "requirements" else "requirement_document_id"
        res = client.get("/api/" + resource, params={"project_id": 11, field: value, doc_filter: 1, **extra})
        assert res.status_code == 200
        return res.json()
    first = page("unreviewed", size=2, stale=False)
    second = page("unreviewed", size=2, stale=False, page=2)
    assert first["total"] == second["total"] == 3
    assert {row[field] for row in first["items"] + second["items"]} == {"needs_review", "draft", "generated"}
    assert {row["id"] for row in page("unreviewed", stale=True)["items"]} == {15}
    assert [row["id"] for row in page("needs_review")["items"]] == [10]
    assert page("unknown_state")["total"] == 0
    with sessions() as db:
        assert not db.query(ReviewRecord).count()


def queue(client, **overrides):
    params = dict(project_id=11, requirement_document_id=1, requirement_id=1,
                  include_document_queue=True, case_type="functional", status="approved")
    res = client.get("/api/testcases", params={k: v for k, v in {**params, **overrides}.items() if v is not None})
    assert res.status_code == 200, res.text
    return res.json()


def test_continuation_finds_unreviewed_siblings_and_never_expands_the_list(lineage):
    client, sessions = lineage
    assert "document_queue" not in queue(client, include_document_queue=False)
    assert queue(client)["document_queue"]["next"] is None
    with sessions() as db:
        db.add(TestCase(id=20, project_id=11, requirement_id=2, test_point_id=2, name="再次换货",
                        case_type="functional", status="draft"))
        db.add(TestPoint(id=22, project_id=11, requirement_id=3, title="改地址", review_status="generated"))
        db.commit()
    result = queue(client)
    assert [item["id"] for item in result["items"]] == [1]
    work = result["document_queue"]
    assert (work["requirements"], work["points"], work["cases"]) == (0, 1, 1)
    assert work["next"] == {"id": 2, "title": "换货 2", "step": "review_case", "count": 1}
    assert queue(client, requirement_id=2)["document_queue"]["next"]["step"] == "review_point"
    with sessions() as db:
        db.get(TestCase, 20).status = "approved"
        db.commit()
    assert queue(client)["document_queue"]["next"]["step"] == "review_point"
    with sessions() as db:
        db.get(TestPoint, 22).review_status = "approved"
        db.commit()
    assert queue(client)["document_queue"]["next"]["step"] == "make_cases"
    with sessions() as db:
        db.add(Requirement(id=30, document_id=1, project_id=11, title="退款", review_status="needs_review"))
        db.commit()
    assert queue(client)["document_queue"]["next"] == {
        "id": 30, "title": "退款", "step": "review_requirement", "count": 1}
    assert queue(client, status="needs_review")["total"] == 0
    with sessions() as db:
        assert not db.query(ReviewRecord).count()


def test_case_scope_reports_other_open_points_and_questions_separately(lineage):
    client, sessions = lineage
    with sessions() as db:
        for status in ("open", "resolved", "closed"):
            db.add(Clarification(requirement_id=1, question="次数是否退回？", status=status))
        db.add(Clarification(requirement_id=2, question="其他需求的疑问"))
        for i, status in enumerate(("draft", "needs_review", "rejected", "draft", "draft", "draft"), 10):
            db.add(TestPoint(id=i, project_id=12 if i == 15 else 11, requirement_id=1, title="核对",
                             review_status=status, stale=i == 13, deleted_at=datetime.utcnow() if i == 14 else None))
        db.commit()
    result = queue(client, test_point_id=1)
    assert result["document_queue"]["focus"] == {"requirement_id": 1, "unreviewed_points": 2, "open_questions": 1}
    assert [row["id"] for row in result["items"]] == [1]
    assert result["document_queue"]["next"] is None
    assert not queue(client, requirement_id=None, requirement_ids="1,2")["document_queue"].get("focus")
    assert not queue(client, requirement_id=1, requirement_ids="1,4").get("document_queue")
    assert not queue(client, test_point_id=1, test_point_ids="1,4").get("document_queue")
    with sessions() as db:
        db.get(Requirement, 1).stale = True
        db.commit()
    assert not queue(client, test_point_id=1)["document_queue"].get("focus")


def test_sibling_notice_does_not_count_the_selected_points_or_change_delivery(lineage):
    client, sessions = lineage
    with sessions() as db:
        db.add(TestPoint(id=8, project_id=11, requirement_id=1, title="补寄", review_status="approved"))
        db.flush()
        for ident, point in ((8,8), (9,1)):
            db.add(TestCase(id=ident, project_id=11, requirement_id=1, test_point_id=point,
                            name="补寄", case_type="functional", status="draft"))
        db.commit()
    single = queue(client, test_point_id=1)
    assert [item["id"] for item in single["items"]] == [1]
    assert single["document_queue"]["outside_points"] == {"requirement_id": 1, "cases": 1}
    assert not queue(client, test_point_ids="1,8")["document_queue"].get("outside_points")
    assert not queue(client)["document_queue"].get("outside_points")


def test_continuation_never_offers_a_different_scope_or_retired_work(lineage):
    client, sessions = lineage
    for overrides in ({"project_id": 12}, {"project_id": 0}, {"requirement_document_id": 3},
                      {"requirement_id": 4}, {"requirement_id": 9876}, {"case_type": "api"},
                      {"test_point_id": 4}, {"test_point_ids": "1,4"}, {"api_document_id": 1}):
        assert not queue(client, **overrides).get("document_queue"), overrides
    with sessions() as db:
        for i in range(20, 25):
            db.add(TestCase(id=i, project_id=12 if i==20 else 11, requirement_id=2, test_point_id=1 if i==21 else 2,
                            name="排除", case_type="api" if i==22 else "functional", status="draft", stale=i==23,
                            deleted_at=datetime.now(timezone.utc) if i==24 else None))
        db.get(Requirement, 3).stale = True
        db.get(TestCase, 3).status = "needs_review"
        db.add(Requirement(id=80, document_id=1, project_id=11, title="拒绝", review_status="rejected"))
        db.add(Requirement(id=81, document_id=1, project_id=11, title="冲突", meta={"conflicts": [{"acked":False}]}))
        db.commit()
    assert queue(client)["document_queue"]["next"] is None
    with sessions() as db:
        db.get(Document, 1).deleted_at = datetime.now(timezone.utc)
        db.commit()
    assert not queue(client).get("document_queue")


def test_document_queue_reaches_beyond_the_options_limit_without_per_row_reads(lineage):
    client, sessions = lineage
    with sessions() as db:
        # The actionable case is attached to the oldest requirement not in the first 500 options.
        db.add_all(Requirement(id=i, document_id=1, project_id=11, title="同名", review_status="approved")
                   for i in range(100, 604))
        db.get(TestCase, 2).status = "needs_review"
        db.commit()
        engine = db.get_bind()
    queries = []
    def count(conn, cursor, statement, *args):
        queries.append(statement)
    event.listen(engine, "before_cursor_execute", count)
    try:
        response = queue(client, size=1)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response["document_queue"]["next"]["id"] == 2
    assert len(queries) <= 10


def test_export_counts_sheet_questions_once_per_source_without_disclosing_the_text(api, monkeypatch, tmp_path):
    from app.casegen import exporter
    from tests.test_design_guidance import approve, prepare, progress
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path)
    client, sessions = api
    rid, points, ids = prepare(api, "同一员工同一天只能提交一次改班申请。已撤回的申请不计入次数。")
    assert len(points) == 1 and len(ids) > 1
    approve(client, "testpoints", points[0])
    for cid in ids:
        approve(client, "testcases", cid)
    coverage = progress(client, rid)["source_coverage"]
    assert coverage["pending"] == 0 and coverage["questions"]
    payload = {"project_id": 11, "requirement_id": rid}
    url = "/api/testcases/export-excel?dry_run=true"
    before = client.post(url, json=payload)
    assert before.status_code == 200
    counts = before.json()["source_coverage"]
    assert counts["unanswered_questions"] == len(coverage["questions"])
    assert counts["pending"] == 0 and counts["covered"] == counts["eligible"]
    assert all(q not in before.text for q in coverage["questions"])
    one = client.post(url, json={**payload, "case_ids": ids[:1]}).json()
    assert one["count"] == 1 and one["source_coverage"] == counts
    # Historical data can still have a valid original but an unreadable answer.
    with sessions() as db:
        req = db.get(Requirement, rid)
        info = req.meta["preparation"]
        sheet = {**info["sheet"], "questions": [{"question": "旧问题", "answer": 7}]}
        req.meta = {**req.meta, "preparation": {**info, "sheet": sheet}}
        db.commit()
    proof = progress(client, rid)["source_coverage"]
    assert proof["questions_unavailable"] and not proof["questions"]
    changed = client.post(url, json=payload).json()
    assert changed["source_coverage"]["unverified_sheets"] == 1
    assert changed["count"] == len(ids)
    assert changed["preview_token"] != before.json()["preview_token"]
    old = {**payload, "preview_token": before.json()["preview_token"]}
    assert client.post("/api/testcases/export-excel", json=old).status_code == 409
    assert not list(tmp_path.rglob("*.xlsx"))


def test_design_case_source_pages_remain_complete_across_changed_review_status(lineage):
    # 按复核优先级排序时，第一页决策后，尚未看的记录会从第二页搬进第一页。
    client,sessions=lineage
    with sessions() as db:
        for ident in range(11,127):
            db.add(TestCase(id=ident, project_id=11, requirement_id=1, test_point_id=1,
                            name=f"逐行检查{ident}",case_type="functional",
                            status="needs_review" if ident%19==0 else "draft"))
        db.commit()

    def ids(page, **kw):
        params=dict(project_id=11,requirement_id=1,case_type="functional",requirement_document_id=1,
                    page=page,size=50)
        r=client.get("/api/testcases",params={**params,**kw})
        assert r.status_code==200,r.text
        return [item["id"] for item in r.json()["items"]]

    expected=[1,*range(11,127)]
    assert ids(1)[0]%19==0
    assert ids(1,source_order=False)==ids(1)
    seen=[]
    for page in (1,2,3):
        batch=ids(page,source_order=True)
        seen.extend(batch)
        with sessions() as db:
            for item in db.query(TestCase).filter(TestCase.id.in_(batch)):
                if item.status=="draft":
                    item.status="approved"
            db.commit()
        assert ids(page,source_order=True)==batch
    assert seen==expected
    assert ids(1,status="unreviewed",source_order=True)==[ident for ident in expected if ident%19==0]
    assert ids(1,source_order=True,project_id=12)==[]
    assert ids(1,source_order=True,requirement_document_id=2)==[]
    assert ids(1,source_order=True,test_point_id=2)==[]
    assert ids(1,source_order=True,case_type="api")==[]
    assert ids(1,source_order=True,ids="1,12,4,5")==[1,12]
