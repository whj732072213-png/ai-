"""自动起草定位到下一条待核对的原文。用例筛选只标记可重建的输入与判定。"""
from io import BytesIO

from openpyxl import load_workbook
from openpyxl.cell.rich_text import TextBlock

from app.models import Execution, ReviewRecord, TestCase, TestPoint
from tests.test_design_advance import advance
from tests.test_design_depth import CRUISE, approve_all
from tests.test_design_guidance import approve, prepare, progress
from tests.test_design_workbook_delivery import URL
from tests.test_preparation import api
from tests.test_preparation_generation import create


def test_each_point_continues_through_siblings_without_writing_any_other_decision(api):
    c,sessions=api
    rid=create(c,CRUISE)
    first=advance(c,rid)
    assert first["step"]=="review_point" and first["points"]["total"]==3
    other=create(c,"审批驳回则流程结束，不创建账号。")
    second=advance(c,other)
    pid=first["target_id"]
    done=[]
    for index in range(3):
        approve(c,"testpoints",pid)
        done.append(pid)
        step=advance(c,rid,point_id=pid)
        assert step["step"]=="review_case"
        with sessions() as db:
            case=db.get(TestCase,step["target_id"])
            assert case.test_point_id==pid
            assert not db.query(Execution).count()
            assert not db.query(TestCase).filter(TestCase.status=="approved").count()
            assert db.query(TestPoint).filter_by(review_status="approved").count()==len(done)
            assert {r.test_point_id for r in db.query(TestCase)}==set(done)
            assert not any(r.locked for r in db.query(TestPoint).filter(~TestPoint.id.in_(done)))
        if index<2:
            pid=step["next_review_point_id"]
            assert pid not in done and pid!=second["target_id"]
        else:
            assert "next_review_point_id" not in step
    assert progress(c,rid)["cases"]=={"total":21,"approved":0}


def reviewable(c,rid,include=True):
    r=c.get("/api/testcases",params={"project_id":11,"requirement_id":rid,"size":50,
             "include_payload":False,"include_reviewability":include})
    assert r.status_code==200
    return {item["id"]:item for item in r.json()["items"]}


def test_missing_approval_manual_change_and_tampering_cannot_get_a_shortcut(api):
    c,sessions=api
    rid,points,ids=prepare(api,CRUISE)
    assert not any(r.get("local_check") for r in reviewable(c,rid).values())
    for pid in points:
        approve(c,"testpoints",pid)
    hints=reviewable(c,rid)
    assert not any(r.get("local_check") for r in reviewable(c,rid,False).values())
    explicit=[i for i in ids if hints[i]["local_check"]["outcome"]]
    questions=[i for i in ids if not hints[i]["local_check"]["outcome"]]
    assert len(explicit)==17 and len(questions)==4
    for i in explicit:
        assert "本项判定　"+hints[i]["local_check"]["outcome"] in hints[i]["steps"]
    for i in questions:
        assert "待确认　"+hints[i]["local_check"]["question"] in hints[i]["steps"]
    with sessions() as db:
        before=db.query(ReviewRecord).count()
        db.get(TestCase,explicit[0]).manual_edited=True
        db.get(TestCase,explicit[1]).steps=["向仓库提交发货申请","本项判定　这不是原来的步骤"]
        db.get(TestCase,explicit[2]).test_data={"输入":"替换"}
        db.get(TestCase,explicit[3]).stale=True
        db.get(TestCase,explicit[4]).prompt_version="external"
        db.get(TestCase,explicit[5]).quality_issues=["缺少具体步骤"]
        db.get(TestCase,explicit[6]).name="改标题"
        db.get(TestCase,explicit[7]).reasoning_type="inferred"
        db.commit()
    changed=reviewable(c,rid)
    assert not any("local_check" in changed[i] for i in explicit[:8])
    assert all(changed[i]["local_check"]["outcome"] for i in explicit[8:])
    with sessions() as db:
        assert db.query(ReviewRecord).count()==before and db.query(Execution).count()==0


def test_workbook_highlights_only_reconstructed_assertions_and_keeps_plain_values(api,monkeypatch,tmp_path):
    from app.casegen import exporter
    monkeypatch.setattr(exporter,"STORAGE_ROOT",tmp_path/"isolated")
    c,sessions=api
    rid,points,ids=prepare(api,CRUISE)
    approve_all(c,points,ids)
    f=c.post(URL,json={"project_id":11,"requirement_id":rid})
    assert f.status_code==200
    book=load_workbook(BytesIO(f.content),rich_text=True)
    plain=load_workbook(BytesIO(f.content))
    try:
        assert book.active.max_column==15
        with sessions() as db:
            for row in book.active.iter_rows(min_row=2):
                case=db.get(TestCase,int(str(row[0].value)[3:]))
                steps=row[9].value
                assert str(steps)==plain.active[row[9].coordinate].value=="\n".join(case.steps)
                assert row[11].value==case.expected_result
                emphasis=[str(part) for part in steps if isinstance(part,TextBlock) and part.font.b]
                assert emphasis==[s for s in case.steps if s.startswith(("本项判定　","待确认　"))]
    finally:
        book.close()
        plain.close()
