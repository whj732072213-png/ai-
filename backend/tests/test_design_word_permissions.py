"""同版正文、角色列、单元格和表后限制应完整进入审核，转换不得推断缺项。"""
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document as Word
from docx.oxml import OxmlElement

from app.models import Document, DocumentVersion, Evidence, Requirement, TestCase, TestPoint
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import verified_original
from tests.test_design_guidance import approve
from tests.test_preparation import api, read
from tests.test_preparation_document import LOCAL, draft, submit, upload
from tests.test_preparation_generation import cases, generate


ROLES = ("借用人", "资产管理员", "审计员")
CELLS = {
    "查看申请": ("允许", "允许", "允许"),
    "审批申请": ("禁止", "允许", "禁止"),
    "导出清单": ("禁止", "允许", "允许"),
    "下载凭证": ("允许", "禁止", "允许"),
}
TITLE = "设备借用需求说明书"
BEFORE = "每名员工至多可同时借用 2 台设备。"
AFTER = "每次最多上传 3 个附件，超过时禁止上传。"


def word(*, roles=ROLES, cells=CELLS, change=None, after=AFTER):
    doc=Word()
    doc.add_heading(TITLE,level=0)
    doc.add_paragraph(BEFORE)
    doc.add_heading("操作权限表",level=1)
    table=doc.add_table(rows=len(cells)+1,cols=len(roles)+1)
    for i,row in enumerate([["操作",*roles],*[[op,*values] for op,values in cells.items()]]):
        for j,text in enumerate(row):
            table.cell(i,j).text=text
    doc.add_heading("上传附件",level=1)
    doc.add_paragraph(after)
    if change:
        change(doc,table)
    data=BytesIO()
    doc.save(data)
    return data.getvalue()


def file(c,data):
    return upload(c,data,"设备借用.docx")


def test_table_between_paragraphs_with_cell_level_authority_to_download_and_export(api):
    client,sessions=api
    origin=file(client,word())
    d=draft(client,origin)
    view=d["action_preview"]
    assert (view["eligible"],view["pending"],view["planned"],view["unmapped"])==(3,0,17,0)
    assert d["title"]==TITLE and d["word_tables"]==1
    assert d["text"].index(BEFORE)<d["text"].index("| 操作 |")<d["text"].index(AFTER)
    rows=[r for r in view["rows"] if r["data"].get("角色") in ROLES]
    assert len(rows)==12 and {r["line"] for r in rows}=={4}
    lookup={(r["data"]["角色"],r["data"]["操作"]):r for r in rows}
    for ri,(operation,values) in enumerate(CELLS.items(),1):
        for col,(role,value) in enumerate(zip(ROLES,values),2):
            case=lookup[role,operation]
            assert case["data"]["原单元格"]==value
            assert case["data"]["数据行"]==ri and case["data"]["表内列"]==col
            assert ("不得" in case["outcome"]) == (value=="禁止")
            assert case["basis"] in d["text"] and role in case["basis"]
            if operation=="下载凭证":
                assert "下载" in str(case["steps"]) and "导出" not in str(case["steps"])
            if operation=="审批申请":
                assert "审批" in str(case["steps"]) and "审批" in case["outcome"] and "记录" in case["outcome"]
    saved=submit(client,d).json()
    assert saved["text"]==d["text"] and saved["can_reuse"]
    rid=saved["id"]
    assert submit(client,d).json()["duplicate"]
    assert read(client,rid).json()["original_preview"]["planned"]==17
    approve(client,"requirements",rid)
    generate(client,rid)
    with sessions() as db:
        points=[row.id for row in db.query(TestPoint)]
        assert len(points)==3
    for ident in points:
        approve(client,"testpoints",ident)
    cases(client,points)
    with sessions() as db:
        assert verified_original(db,db.get(Requirement,rid))
        version=db.query(DocumentVersion).one()
        assert version.raw==db.query(Document).one().raw==d["text"]
        assert all(e.quote in version.raw for e in db.query(Evidence) if e.target_type=="requirement")
        items=list(db.query(TestCase))
        assert len(items)==17 and sum("| 操作 |" in r.expected_result for r in items)==12
        assert all(r.status!="approved" and r.expected_result in version.raw for r in items)
        assert not [(r.name,r.quality_issues) for r in items if r.quality_issues]
    listing=client.get("/api/testcases",params={"requirement_id":rid,"size":50,"include_reviewability":True}).json()
    assert listing["total"] == len(listing["items"]) == 17
    assert all(r["local_check"]["outcome"] and not r["local_check"]["exploratory"] for r in listing["items"])


def test_from_already_approved_cases_to_the_revised_document_no_guessing_other_owners(api):
    c,sessions=api
    initial=file(c,word())
    rid=submit(c,draft(c,initial)).json()["id"]
    approve(c,"requirements",rid)
    generate(c,rid)
    with sessions() as db:
        points=[p.id for p in db.query(TestPoint)]
    for key in points:
        approve(c,"testpoints",key)
    cases(c,points)
    with sessions() as db:
        item=db.query(TestCase).order_by(TestCase.id).first().id
    approve(c,"testcases",item)
    def rows(which):
        return c.get("/api/"+which,params={"project_id":11,"include_reviewability":True,"size":50}).json()["items"]
    assert not any(row.get("newer_document") for row in rows("testcases")+rows("testpoints"))
    updated=file(c,word(cells={**CELLS,"下载凭证":("禁止","允许","允许")}))
    expected=dict(document_id=initial["document_id"],previous=1,current=2)
    changed=rows("testcases")+rows("testpoints")
    assert len(changed)==20 and updated["version"]==2
    assert all(row.get("newer_document")==expected and row["approval_blocker"] for row in changed)
    assert not any(row.get("local_check") for row in changed)
    assert any(row.get("status")=="approved" and row["locked"] for row in changed)
    assert not any(row.get("newer_document") for row in c.get("/api/testpoints").json()["items"])
    with sessions() as db:
        doc=db.get(Document,initial["document_id"])
        doc.project_id=12
        db.commit()
    assert not any(row.get("newer_document") for row in rows("testcases")+rows("testpoints"))


def test_old_window_conflicts_identify_current_version_without_authorizing_another_save(api):
    c,sessions=api
    origin=file(c,word())
    stale=draft(c,origin)
    edited={**CELLS,"下载凭证":("禁止","允许","允许")}
    new=file(c,word(cells=edited))
    response=submit(c,stale)
    assert response.status_code==409 and response.headers.get("X-Document-Version")=="2"
    assert c.post(LOCAL,json=origin).headers.get("X-Document-Version")=="2"
    other=c.post(LOCAL,json={**origin,"project_id":12})
    assert other.status_code==404 and "X-Document-Version" not in other.headers
    assert "X-Document-Version" not in c.post(LOCAL,json={**origin,"version":99}).headers
    preview=draft(c,new)
    assert preview["permission_changes"]==[
        dict(role="借用人",operation="下载凭证",before="允许",after="禁止"),
        dict(role="资产管理员",operation="下载凭证",before="禁止",after="允许")]
    assert "permission_changes" not in stale
    with sessions() as db:
        assert not db.query(Requirement).count()
    third=file(c,word(cells={**edited,"查看申请":("允许","允许","禁止")}))
    assert draft(c,third)["permission_changes"]==[
        dict(role="审计员",operation="查看申请",before="允许",after="禁止")]
    with sessions() as db:
        db.query(DocumentVersion).filter_by(version=2).one().raw+=" 附加"
        db.commit()
    assert not draft(c,third).get("permission_changes")


@pytest.mark.parametrize("extra",[
    dict(roles=("员工","资产管理员","审计员")),
    dict(after="每次最多上传 5 个附件，超过时禁止上传。"),
    dict(cells={k:v for k,v in CELLS.items() if k!="查看申请"}),
    dict(change=lambda d,t:d.paragraphs[2].__setattr__("text","历史版本")),
])
def test_do_not_pair_different_tables_or_different_business_text(api,extra):
    c,_=api
    file(c,word(**extra))
    changed=file(c,word(cells={**CELLS,"查看申请":("禁止","允许","允许")}))
    assert not draft(c,changed).get("permission_changes")


def test_swapping_roles_in_same_filename_invalidates_old_preview_and_changes_permissions(api):
    c,_=api
    origin=file(c,word())
    old=draft(c,origin)
    changed=file(c,word(roles=ROLES[::-1]))
    assert changed["document_id"]==origin["document_id"] and changed["version"]==2
    assert submit(c,old).status_code==409 and c.post(LOCAL,json=origin).status_code==409
    new=draft(c,changed)
    def cell(d):
        entry,=[r for r in d["action_preview"]["rows"] if r["data"].get("角色")=="借用人"
                and r["data"].get("操作")=="导出清单"]
        return entry["data"]["原单元格"],entry["outcome"]
    assert cell(old)[0]=="禁止" and cell(new)[0]=="允许" and cell(old)[1]!=cell(new)[1]
    changes = new["permission_changes"]
    assert len(changes)==2
    assert {tuple(r[k] for k in ("role","operation","before","after")) for r in changes}=={
        ("借用人","导出清单","禁止","允许"), ("审计员","导出清单","允许","禁止") }


@pytest.mark.parametrize("change",[
    lambda d,t:t.cell(1,1).merge(t.cell(1,2)),
    lambda d,t:t.cell(1,1).add_table(rows=1,cols=1),
    lambda d,t:t.cell(2,2).paragraphs[0].add_run("仅试点"),
    lambda d,t:t.cell(2,2).paragraphs[0]._p.append(OxmlElement("w:ins")),
    lambda d,t:setattr(t.cell(3,2),"text",""),
    lambda d,t:setattr(t.cell(0,1),"text","审计员"),
    lambda d,t:setattr(t.cell(0,1),"text","角色|其他身份"),
    lambda d,t:setattr(t.cell(2,1),"text","允许\n限已确认"),
    lambda d,t:d.add_table(rows=1,cols=1),
])
def test_unrepresentable_constraints_block_instead_of_dropping_a_word_cell(api,change):
    c,sessions=api
    origin=file(c,word(change=change))
    response=c.post(LOCAL,json=origin)
    assert response.status_code==422 and "表格" in response.json()["detail"]
    assert "借用人" not in response.text
    with sessions() as db:
        assert not db.query(Requirement).count() and not db.query(TestPoint).count()


def test_word_cell_conflicts_stay_visible_and_do_not_admit_other_cells_as_a_whole(api):
    c,_=api
    d=draft(c,file(c,word(after="资产管理员禁止导出清单。")))
    assert d["action_preview"]["pending"]>=2
    assert "冲突" in str(d["sheet"]["questions"])
    assert all("| " not in r["basis"] and "导出清单" not in r["basis"] for r in d["action_preview"]["rows"])


def test_word_body_changed_in_parsed_fields_cannot_be_saved_as_unchanged_evidence(api):
    c,sessions=api
    origin=file(c,word())
    d=draft(c,origin)
    rid=submit(c,d).json()["id"]
    with sessions() as db:
        version=db.query(DocumentVersion).one()
        version.parsed={**version.parsed,"ordered_blocks":version.parsed["ordered_blocks"][:-1]}
        db.commit()
    assert c.post(LOCAL,json=origin).status_code in (409,422)
    with sessions() as db:
        assert not verified_original(db,db.get(Requirement,rid))


def test_whole_doc_uses_single_explicit_title_and_never_relabels_a_conflict_or_multiple_modules():
    raw=(Path(__file__).resolve().parents[2]/"docs/demo/directus-content-prd.md").read_text()
    assert preview_text(raw,False)["title"]==raw.splitlines()[0][2:]
    sample=("# 第一份需求说明书\n已支付订单不得删除。\n# 第二份需求说明书\n未支付订单可以删除。")
    assert "第一份" not in preview_text(sample,False)["title"]
    assert "冲突" in preview_text("# 门店需求说明书\n每人最多领1张券。每人最多领2张券。",False)["title"]
