"""完整章节在同一文档上分别送审，不能靠截去原文或越过范围制造覆盖。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import BusinessRule, Document, DocumentVersion, Evidence, Requirement, ReviewRecord, TestCase, TestPoint
from app.requirement.preparation_rules import verified_original
from tests.test_design_application_flow import RAW, QUOTES
from tests.test_design_depth import approve_all
from tests.test_design_guidance import approve, progress
from tests.test_preparation import API, api, preview, read
from tests.test_preparation_document import upload, draft
from tests.test_preparation_generation import cases, generate

PATH = API + "/modules"


def request(d, **kw):
    return {"project_id":d["project_id"], "text":d["text"], "document_origin":d.get("document_origin"),
            "modules":d["modules"],**kw}


def test_original_sample_with_half_day_is_a_real_approval_boundary(api):
    c,_=api
    d = preview(c,RAW)
    panel=d["action_preview"]
    rule=[r for r in panel["rows"] if r["basis"]==QUOTES[5]]
    samples={Decimal(x["data"]["输入"]):x for x in rule}
    assert {Decimal("2.5"),Decimal("3"),Decimal("3.5")} <= samples.keys()
    assert "应由HR二次审批" in samples[Decimal("3.5")]["outcome"]
    assert not samples[3]["data"]["适用此条件"] and "无需" not in samples[3]["outcome"]
    assert "半天" in samples[Decimal("3.5")]["setup"]
    other = [r for r in panel["rows"] if r["basis"]==QUOTES[3] and "乙" in r["outcome"]]
    assert other and any("另一" in r["outcome"] for r in other)
    assert len(panel["rows"])==len(d["sheet"]["scenarios"])<=50
    assert all(any(x["label"]==r["title"] for x in d["sheet"]["scenarios"]) for r in panel["rows"])


@pytest.mark.parametrize("raw", [
    QUOTES[5] + "。\n旧版：\n" + QUOTES[-1],
    QUOTES[5] + "。\n# 其他模块\n" + QUOTES[-1],
    QUOTES[5] + "。" + QUOTES[-1].replace("请假","调休"),
    QUOTES[5] + "。" + QUOTES[-1] + "。" + QUOTES[-1].replace("半天","一天"),
    QUOTES[5] + "。\n待确认：\n" + QUOTES[-1],
    "# 待确认\n" + QUOTES[5] + "。" + QUOTES[-1],
    "# 范围外\n## 请假管理\n" + QUOTES[5] + "。" + QUOTES[-1],
])
def test_no_borrowed_calendar(raw):
    rows=structured_plan(QUOTES[5],raw).items
    assert not any(x.data.get("输入")=="3.5" for x in rows)


@pytest.mark.parametrize("from_file",[False,True])
def test_split_records_share_one_version_without_losing_module_or_lineage(api,from_file):
    c,sessions=api
    d=draft(c,upload(c)) if from_file else preview(c,RAW,project_id=11)
    modules=d["modules"]
    assert [m["title"] for m in modules]==["员工入职管理","请假管理"]
    assert [m["rules"] for m in modules]==[4,4]
    assert sum(m["planned"] for m in modules)==d["action_preview"]["planned"]
    with sessions() as db:
        assert db.query(Requirement).count()==0 and db.query(Document).count()==int(from_file)
    result=c.post(PATH,json=request(d))
    assert result.status_code==200,result.text
    info=result.json()
    ids=info["requirement_ids"]
    assert not info["duplicate"] and len(set(ids))==len(ids)==2 and info["project_id"]==11
    assert c.post(PATH,json=request(d)).json()=={**info,"duplicate":True}
    with sessions() as db:
        version=db.query(DocumentVersion).one()
        assert version.document_id==db.query(Document).one().id==info["document_id"]
        assert version.raw==d["text"]
        reqs=db.query(Requirement).order_by(Requirement.id).all()
        assert [r.id for r in reqs]==ids
        assert db.query(BusinessRule).count()==8
        assert not db.query(TestPoint).count()
        for r,m in zip(reqs,modules,strict=True):
            assert r.module_name==r.title==m["title"] and r.reasoning_type=="explicit"
            assert r.review_status=="needs_review" and not r.locked and verified_original(db,r)
            assert r.document_version_id==version.id
            assert r.description in version.raw and r.description.startswith("# "+r.title)
            assert len(db.query(BusinessRule).filter_by(requirement_id=r.id).all())==4
            evidence=db.query(Evidence).filter_by(target_type="requirement",target_id=r.id).one()
            assert evidence.quote==r.description and evidence.document_version_id==version.id
            assert r.meta["semantic_review"]["source_classifications"][0]["source_offset"]==version.raw.index(evidence.quote)
            detail=read(c,r.id).json()
            assert detail["text"]==evidence.quote and detail["can_reuse"]
            assert detail["section"]["line"]==m["line"]
    for i,rid in enumerate(ids):
        approve(c,"requirements",rid)
        generate(c,rid)
        with sessions() as db:
            pids=[p.id for p in db.query(TestPoint).filter_by(requirement_id=rid)]
            assert len(pids)==4
            if not i:
                assert db.get(Requirement,ids[1]).review_status=="needs_review"
        cases(c,pids)
        with sessions() as db:
            rows=db.query(TestCase).filter_by(requirement_id=rid).all()
            quotes=QUOTES[i*4:i*4+4]
            assert {r.expected_result for r in rows}==set(quotes)
            assert all(r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"] for r in rows)
            if i:
                assert any(r.test_data.get("输入")=="3.5" for r in rows)
        approve_all(c,pids,[r.id for r in rows])
        report=progress(c,rid,collect=True)
        checks=report["source_coverage"]["checks"]
        assert checks["covered"]==checks["planned"]==modules[i]["planned"]
        assert len(report["bundle"]["items"])==len(rows)
        for check in checks["rows"]:
            assert check["basis"] in d["text"].splitlines()[check["line"]-1]
    assert c.post(PATH,json=request(d)).json()=={**info,"duplicate":True}


@pytest.mark.parametrize("raw",[
    "有共同例外，试用期员工除外。\n"+RAW,
    RAW.replace("# 请假管理","# 员工入职管理"),
    RAW.replace("# 请假管理","# 本期不做"),
    RAW.replace("# 请假管理","# 待确认"),
    RAW.replace(QUOTES[-1],QUOTES[0]),
    RAW.replace(QUOTES[0],"另见下文"),
    "# 费用管理\n低于100元无须审批。\n# 内容管理\n规则另定。",
    "# 甲组管理\n金额超过200元必须审核。\n# 乙组管理\n金额超过200元无需审核。",
])
def test_ambiguous_headings_or_shared_context_do_not_create_separate_assets(api,raw):
    d=preview(api[0],raw,project_id=11)
    assert not d.get("modules")


def test_no_half_saved_modules_or_changed_file(api):
    c, sessions=api
    origin=upload(c)
    d=draft(c,origin)
    bad=deepcopy(d["modules"])
    bad[1]["title"]="人为伪造标题"
    for changes in [dict(modules=bad),dict(modules=bad[:1]),dict(text=RAW.replace("提前","延迟")),
                    dict(project_id=12),dict(assist=True),dict(sheet=d["sheet"])]:
        assert c.post(PATH,json=request(d,**changes)).status_code in {404,409,422}
    upload(c,RAW.replace("三天","五天"))
    assert c.post(PATH,json=request(d)).status_code==409
    with sessions() as db:
        assert db.query(Requirement).count()==db.query(BusinessRule).count()==db.query(Evidence).count()==0


def test_safe_repeated_saves_and_refuse_partial_archive(api):
    c,sessions=api
    d=preview(c,RAW,project_id=11)
    with ThreadPoolExecutor(2) as workers:
        results=list(workers.map(lambda _:c.post(PATH,json=request(d)), range(2)))
    assert all(r.status_code==200 for r in results)
    assert sorted(r.json()["duplicate"] for r in results)==[False,True]
    with sessions() as db:
        from datetime import datetime, timezone
        rows=db.query(Requirement).all()
        assert len(rows)==2 and db.query(Document).count()==1
        rows[0].deleted_at=datetime.now(timezone.utc)
        db.commit()
    assert c.post(PATH,json=request(d)).status_code==409
    with sessions() as db:
        assert db.query(Requirement).count()==2


def test_module_switcher_receives_line_and_version_from_server_not_request_scope(api):
    c, _ = api
    d = preview(c, RAW, project_id=11)
    result = c.post(PATH, json=request(d)).json()
    items = c.get("/api/requirements",params={"project_id":11,"document_id":result["document_id"]}).json()["items"]
    assert len(items) == 2 and len({item["document_version_id"] for item in items}) == 1
    assert [item["id"] for item in sorted(items,key=lambda r:r["preparation_line"])] == result["requirement_ids"]
    assert {item["preparation_line"] for item in items} == {m["line"] for m in d["modules"]}
