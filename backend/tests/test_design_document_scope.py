"""116. An interface document is a strict filter for both review and delivery."""
from io import BytesIO
import pytest
from openpyxl import load_workbook

from app.casegen import exporter
from app.models import ApiSpec, Document, TestCase, TestPoint
from tests.test_preparation import api


@pytest.fixture
def documents(api, monkeypatch, tmp_path):
    c, sessions = api
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "storage")
    with sessions() as db:
        for ident, project in [(1,11),(2,11),(3,12),(4,None)]:
            db.add(Document(id=ident, project_id=project, name="同名接口", doc_type="openapi", raw="{}", content_hash=str(ident)))
            db.flush()
            db.add(ApiSpec(id=ident, document_id=ident, spec_hash=str(ident), operation_id="list", path="/items", method="GET"))
            db.flush()
            db.add(TestPoint(id=ident, api_spec_id=ident, project_id=project, title="同名测试点", review_status="draft"))
            db.flush()
            db.add(TestCase(id=ident, project_id=project, test_point_id=ident, name="同名接口", case_type="api", status="approved"))
        db.add(TestPoint(id=5,project_id=11,api_spec_id=1,title="已驳回",review_status="rejected"))
        db.add(TestPoint(id=6,project_id=12,api_spec_id=1,title="归属不一致"))
        db.flush()
        for i,point,project,kind,stale in [(5,1,11,"api",True),(6,1,11,"functional",False),
                                           (7,1,12,"api",False),(8,6,12,"api",False)]:
            db.add(TestCase(id=i,project_id=project,test_point_id=point,name="其他记录",case_type=kind,status="approved",stale=stale))
        db.commit()
    return api


def read(c, resource, **params):
    res=c.get("/api/"+resource,params=params)
    assert res.status_code==200, res.text
    return res.json()


def exported(c, **params):
    res=c.post("/api/testcases/export-excel",json=params)
    assert res.status_code==200,res.status_code
    records=list(load_workbook(BytesIO(res.content)).active.values)[1:]
    assert len(records)==int(res.headers["x-export-count"])
    return {row[0] for row in records},int(res.headers["x-export-skipped"])


def test_document_progress_and_strict_filters(documents):
    c, _ = documents
    for path in ("documents","projects/11/documents"):
        doc=next(r for r in read(c,path) if r["id"]==1)
        assert doc["api_design"]=={"specs":1,"points":2,"available":1,"cases":2}
        assert doc["project_id"]==11
    points=read(c,"testpoints",api_document_id=1,size=1)
    assert points["total"]==2 and points["items"][0]["api_document_id"]==1
    assert read(c,"testpoints/1")["api_document_id"]==1
    assert not read(c,"testpoints/6").get("api_document_id")
    assert read(c,"testcases/1")["api_document_id"]==1
    assert read(c,"testcases",api_document_id=1)["total"]==2
    assert read(c,"testcases",api_document_id=1,stale=False)["total"]==1
    assert read(c,"testcases",api_document_id=1,test_point_id=2)["total"]==0
    assert read(c,"testcases",api_document_id=1,case_type="functional")["total"]==0
    for path in ("testpoints","testcases"):
        assert read(c,path,api_document_id=1,project_id=12)["total"]==0
        assert read(c,path,api_document_id=1000)["total"]==0
        assert read(c,path,api_document_id=4,project_id=-1)["total"]==1
        for bad in (0,-1,2**63):
            assert c.get("/api/"+path,params={"api_document_id":bad}).status_code==422


def test_export_matches_visible_range_including_all_types(documents):
    c, _ = documents
    assert exported(c,api_document_id=1,case_type="api")==({"TC-1"},1)
    assert exported(c,api_document_id=1,case_type="all")==({"TC-1"},1)
    assert exported(c,api_document_id=1,project_id=12,case_type="api")== (set(),0)
    assert exported(c,api_document_id=1,test_point_id=2,case_type="api")== (set(),0)
    assert exported(c,project_id=-1,case_type="api")==({"TC-4"},0)
    assert exported(c,project_id=11,case_type="all")==({"TC-1","TC-2","TC-6"},1)
    assert exported(c,project_id=11)==({"TC-6"},0)
    for bad in (0,-1,True,2**63):
        assert c.post("/api/testcases/export-excel",json={"api_document_id":bad}).status_code==422


@pytest.mark.parametrize("model", [Document,TestPoint,TestCase])
def test_soft_delete_never_leaves_a_document_link(documents, model):
    c, sessions = documents
    with sessions() as db:
        row=db.get(model,1)
        row.deleted_at=row.created_at
        db.commit()
    assert read(c,"testcases",api_document_id=1,stale=False)["total"]==0
    assert not exported(c,api_document_id=1,case_type="api")[0]
    if model!=Document:
        doc=next(r for r in read(c,"documents") if r["id"]==1)
        assert doc["api_design"]["cases"]==(1 if model==TestCase else 0)
    else:
        assert not read(c,"testpoints/1").get("api_document_id")
        assert read(c,"testpoints",api_document_id=1)["total"]==0


def test_selected_points_and_cases_only_narrow_lists_and_exports(documents):
    c, _ = documents
    project = {"project_id": 11, "case_type":"api"}
    assert read(c,"testcases",**project,test_point_ids="1,3")["total"]==2  # 1 and its stale sibling
    assert read(c,"testcases",**project,test_point_ids="1,3",ids="2")["total"]==0
    assert read(c,"testcases",**project,test_point_ids="2,3",test_point_id=1)["total"]==0
    assert exported(c,**project,test_point_ids=[1,3])==({"TC-1"},1)
    assert exported(c,**project,test_point_ids=[1,2],case_ids=[2,3])==({"TC-2"},0)
    assert exported(c,**project,test_point_ids=[1,3],case_ids=[2])==(set(),0)
    assert exported(c,**project,test_point_ids=[1,2],api_document_id=2)==({"TC-2"},0)
    assert exported(c,**project,test_point_ids=[2],case_ids=[999])==(set(),0)
    for value in ("", "1,", "-1,2", "0", "1.2", "２", "1, 2", "9"*20, ",".join(["1"]*201)):
        assert c.get("/api/testcases",params={"test_point_ids":value}).status_code==400
    for key in ("case_ids","test_point_ids"):
        for bad in ([],[0],[-1],[False],[1,2**63],["1"],[1.1],[1]*201):
            assert c.post("/api/testcases/export-excel",json={key:bad}).status_code==422


def test_two_exports_cannot_overwrite_one_another_in_same_second(documents, monkeypatch):
    from app.api import routes
    from datetime import datetime

    class Frozen(datetime):
        @classmethod
        def utcnow(cls):
            return datetime(2026,12,1)

    c,_ = documents
    monkeypatch.setattr(routes, "datetime", Frozen)
    files = []
    for ident in (1,2):
        res = c.post("/api/testcases/export-excel",json={"case_type":"api","test_point_id":ident})
        assert res.status_code==200
        files.append(res.headers["content-disposition"])
    assert files[0]!=files[1]
    assert len(list(exporter.STORAGE_ROOT.glob("testcases_*.xlsx")))==2


@pytest.mark.parametrize("resource,model,field",[
    ("testpoints",TestPoint,"extra"),("testcases",TestCase,"meta")
])
def test_list_can_show_exact_review_gate_without_writing(documents,resource,model,field):
    c, sessions = documents
    with sessions() as db:
        setattr(db.get(model,1),field,{"semantic_review":{"checks":[]}})
        db.commit()
    assert "approval_blocker" not in read(c,resource,project_id=11)["items"][0]
    visible = read(c,resource,project_id=11,include_reviewability=True)["items"]
    hint = next(row for row in visible if row["id"]==1)
    assert hint["approval_blocker"]==read(c,resource+"/1")["approval_blocker"]
    assert not next(row for row in visible if row["id"]==2).get("approval_blocker")
    if resource == "testpoints":
        # Exclude the stray other-project item. Include stale history so it won't be silently regenerated.
        assert hint["case_count"] == 3
        assert next(row for row in visible if row["id"]==5)["case_count"] == 0
    preview=c.post("/api/"+resource+"/bulk-review",json={"ids":[1,2],"action":"approve","dry_run":True})
    assert preview.json()["ids"]==[2]


def test_document_context_also_filters_requirement_design_and_delivery(documents):
    from app.models import Requirement

    c, sessions = documents
    with sessions() as db:
        for ident, did, project in [(21,11,11),(22,11,11),(23,12,11),(24,11,12)]:
            if not db.get(Document, did):
                db.add(Document(id=did, project_id=11, name="PRD", doc_type="markdown", raw="x", content_hash=str(did)))
                db.flush()
            db.add(Requirement(id=ident, document_id=did, project_id=project,title="同名需求"))
            db.flush()
            db.add(TestPoint(id=ident, project_id=project, requirement_id=ident, title="检查项"))
            db.flush()
            db.add(TestCase(id=ident, project_id=project, requirement_id=ident, test_point_id=ident,
                            name="同名用例", case_type="functional", status="approved"))
            db.flush()
        db.commit()
    scope={"requirement_document_id":11}
    for resource in ("testpoints","testcases"):
        assert read(c,resource+"/21")["requirement_document_id"]==11
        assert {r["id"] for r in read(c,resource,**scope)["items"]}=={21,22}
        assert read(c,resource,**scope,requirement_id=23)["total"]==0
        assert read(c,resource,**scope,requirement_ids="21,23")["total"]==1
        assert c.get("/api/"+resource,params={"requirement_document_id":-1}).status_code==422
    assert read(c,"testcases",requirement_ids="21,23")["total"]==2
    assert exported(c,**scope)==({"TC-21","TC-22"},0)
    assert exported(c,**scope,requirement_ids=[22,23])==({"TC-22"},0)
    with sessions() as db:
        row=db.get(Requirement,22)
        row.deleted_at=row.created_at
        db.commit()
    assert exported(c,**scope)==({"TC-21"},0)
    with sessions() as db:
        row=db.get(Document,11)
        row.deleted_at=row.created_at
        db.commit()
    assert exported(c,**scope)==(set(),0)
    assert read(c,"testpoints",**scope)["total"]==0
