"""从上传原文起草必须绑定同项目同一版。重试不重复创建，旧版不能冒充最新。"""
from io import BytesIO

from docx import Document as Word
import pytest

from app.models import Document, DocumentVersion, Evidence, Requirement, TestCase, TestPoint
from app.requirement.preparation_rules import verified_original
from tests.test_design_application_flow import RAW
from tests.test_design_guidance import approve
from tests.test_preparation import API, api, body, preview, read, save
from tests.test_preparation_generation import cases, generate

LOCAL = API + "/document-preview"
TEXT = "\n" + RAW + "\n"


def upload(c, text=TEXT, name="员工制度.md", pid=11):
    data = text if isinstance(text, bytes) else text.encode()
    res = c.post("/api/documents/upload", data={"project_id": pid}, files={"file": (name, data)})
    assert res.status_code == 200, res.text
    return {"document_id": res.json()["document_id"], "version": res.json()["version"], "project_id": pid}


def draft(c, origin):
    res = c.post(LOCAL, json=origin)
    assert res.status_code == 200, res.text
    d = res.json()
    assert d["document_origin"] == {k: v for k,v in origin.items() if k!="project_id"}
    return d


def submit(c, d, **changes):
    return c.post(API, json={**body(d), "document_origin": d["document_origin"], **changes})


def test_file_source_preserves_exact_evidence_without_duplicate_document_or_approval(api, monkeypatch):
    c, sessions = api
    from app.core import llm_client
    monkeypatch.setattr(llm_client, "_client", lambda *_: pytest.fail("local preview invoked model"))
    origin = upload(c)
    d = draft(c, origin)
    assert d["text"] == TEXT and d["action_preview"]["planned"] >= 18
    for row in d["action_preview"]["rows"]:
        assert row["basis"] in TEXT.splitlines()[row["line"]-1]
    with sessions() as db:
        assert not db.query(Requirement).count()
    res = submit(c, d)
    assert res.status_code == 200, res.text
    saved = res.json()
    rid = saved["id"]
    assert saved["document_origin"] == d["document_origin"] and saved["review_status"] == "needs_review"
    assert saved["text"] == TEXT and saved["can_reuse"] and saved["revision"] == 1
    again = submit(c, d).json()
    assert again["duplicate"] and again["id"] == rid
    with sessions() as db:
        req = db.query(Requirement).one()
        doc = db.query(Document).one()
        version = db.query(DocumentVersion).one()
        assert req.document_id == doc.id == origin["document_id"] and req.document_version_id == version.id
        assert verified_original(db, req) and not req.locked
        assert not (doc.meta or {}).get("review_snapshot")
        assert req.description == TEXT
        assert all(e.document_version_id == version.id and e.quote in TEXT for e in db.query(Evidence))
    assert c.post(f"/api/requirements/{rid}/testpoints/generate", json={"wait": True}).status_code == 400
    approve(c, "requirements", rid)
    generate(c, rid)
    with sessions() as db:
        points = list(db.query(TestPoint))
        assert len(points) == 8 and all(p.review_status != "approved" for p in points)
    cases(c, [p.id for p in points])
    with sessions() as db:
        rows = list(db.query(TestCase))
        assert len(rows) >= 18 and all(row.status == "needs_review" and row.expected_result in TEXT for row in rows)


def test_no_cross_project_edit_or_silent_fallback_to_paste(api):
    c, sessions = api
    origin = upload(c)
    d = draft(c, origin)
    for patch in [{"project_id": 12}, {"version": 2}, {"document_id": 999}]:
        assert c.post(LOCAL, json={**origin, **patch}).status_code in (404,409)
    for patch in [{"text": "审批通过后允许直接创建账号"}, {"project_id": 12},
                  {"document_origin": {**d["document_origin"], "version": 2}}, {"mode":"supplement","source_id":77}]:
        assert submit(c,d,**patch).status_code in (404,409,422)
    for patch in [{"version": True}, {"assist": True}, {"text": TEXT}]:
        assert c.post(LOCAL, json={**origin, **patch}).status_code == 422
    with sessions() as db:
        assert db.query(Document).count()==1 and db.query(Requirement).count()==0
    plain = save(c,preview(c, TEXT, project_id=11))
    attached = submit(c, d).json()
    assert attached["id"] != plain["id"] and not attached["duplicate"]


def test_older_version_cannot_drive_generation_or_wrongly_reuse_current(api):
    c, sessions = api
    origin = upload(c)
    d = draft(c, origin)
    first = submit(c,d).json()
    new = upload(c, TEXT.replace("三天","五天"))
    assert new["document_id"] == origin["document_id"] and new["version"] == 2
    assert c.post(LOCAL, json=origin).status_code == 409
    assert submit(c,d).status_code == 409
    old = read(c,first["id"]).json()
    assert not old["can_reuse"] and old["read_only"] and old["text"] == TEXT
    with sessions() as db:
        assert not verified_original(db,db.get(Requirement,first["id"]))
    latest = draft(c,new)
    newer = submit(c,latest).json()
    assert newer["id"] != first["id"] and "五天" in newer["text"]
    with sessions() as db:
        assert db.query(Document).count()==1
        assert db.query(DocumentVersion).count()==db.query(Requirement).count()==2


@pytest.mark.parametrize("text,reason", [("测试需求"*1501,"6000"), ("姓名：禁止泄露的样本","脱敏")])
def test_do_not_crop_or_echo_an_unsafe_file(api,text,reason):
    c,_=api
    result=c.post(LOCAL,json=upload(c,text))
    assert result.status_code==422 and reason in result.json()["detail"] and text not in result.text


def test_word_text_and_table_are_not_confused(api):
    c,_=api
    word = Word()
    word.add_paragraph("请假超过三天的，需要 HR 二次审批。")
    buf = BytesIO()
    word.save(buf)
    origin = upload(c,buf.getvalue(),"休假.docx")
    d=draft(c,origin)
    assert d["action_preview"]["planned"]>=3
    assert submit(c,d).json()["can_reuse"]
    word.add_table(rows=1,cols=1).cell(0,0).text="兼职人员不适用"
    buf = BytesIO()
    word.save(buf)
    newer = upload(c,buf.getvalue(),"休假.docx")
    res=c.post(LOCAL,json=newer)
    assert res.status_code==422 and "表格" in res.json()["detail"]


def test_model_setup_for_upload_considers_environment_without_disclosing_it(api, monkeypatch):
    from app.core.config import settings
    c, _ = api
    monkeypatch.setattr(settings, "llm_api_key", "")
    assert c.get("/api/ai/config").json()["analysis_configured"] is False
    monkeypatch.setattr(settings, "llm_api_key", "local-test-value-never-returned")
    result = c.get("/api/ai/config")
    assert result.json()["analysis_configured"] is True and settings.llm_api_key not in result.text
    assert not result.json()["has_key"]


def test_saved_uploaded_evidence_rejects_corrupt_hash_and_archived_sources(api):
    c,sessions=api
    origin=upload(c)
    d=draft(c,origin)
    rid=submit(c,d).json()["id"]
    with sessions() as db:
        req=db.get(Requirement,rid)
        doc=db.get(Document,origin["document_id"])
        version=db.get(DocumentVersion,req.document_version_id)
        version.content_hash=doc.content_hash="a"*64
        db.commit()
        assert not verified_original(db,req)
    assert not read(c,rid).json()["can_reuse"]
    with sessions() as db:
        from datetime import datetime, timezone
        db.get(Document,origin["document_id"]).deleted_at=datetime.now(timezone.utc)
        db.commit()
    assert c.post(LOCAL,json=origin).status_code==404
    assert submit(c,d).status_code==404
