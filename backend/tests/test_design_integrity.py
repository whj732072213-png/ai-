"""116 复验，真实提交边界、跨会话撤回和交付口径。"""
from datetime import datetime

import pytest
from sqlalchemy import event

from app.casegen import service as casegen
from app.models import Document, Execution, ReviewRecord, TestCase, TestCaseVersion, TestPoint
from tests.test_design_api_drafts import first_upload, run, start
from tests.test_design_document_scope import documents, exported, read
from tests.test_preparation import api


@pytest.mark.parametrize("change", ["delete", "reject", "edit", "move", "stale", "conflict"])
def test_recheck_point_after_planning_before_inserting(first_upload, monkeypatch, change):
    client, sessions, did = first_upload
    original = casegen.generate_for_point
    affected = []

    def interrupt(point, *args, **kw):
        rows = original(point, *args, **kw)
        if affected or not rows:
            return rows
        affected.append(point.id)
        url = f"/api/testpoints/{point.id}"
        if change == "delete":
            assert client.delete(url, params={"confirm": True}).status_code == 200
        elif change == "reject":
            assert client.post(url+"/manual-review", json={"action": "reject", "reason": "不适用"}).status_code == 200
        elif change == "edit":
            assert client.patch(url, json={"title": "当前条件已经调整", "reason": "更正"}).status_code == 200
        else:
            with sessions() as db:
                obj = db.get(TestPoint, point.id)
                if change == "move":
                    obj.project_id = 12
                elif change == "stale":
                    obj.stale = True
                else:
                    obj.extra = {"conflicts": [{"resolved": False, "reason": "核对新依据"}]}
                db.commit()
        return rows

    monkeypatch.setattr(casegen, "generate_for_point", interrupt)
    job = run(sessions, start(client, did)["job_id"])
    assert affected
    assert job.status == "partial_succeeded"
    assert job.result["cases"]["skipped_source"] == 1
    assert str(affected[0]) in job.result["cases_paused"]
    with sessions() as db:
        assert not db.query(TestCase).filter_by(test_point_id=affected[0]).count()
        assert not db.query(Execution).count()


@pytest.mark.parametrize("change", ["delete", "reject", "stale", "conflict", "move", "document", "own_conflict"])
def test_api_source_checked_for_hint_approval_and_delivery(documents, change):
    client, sessions = documents
    with sessions() as db:
        point = db.get(TestPoint, 1)
        if change == "delete":
            point.deleted_at = datetime.utcnow()
        elif change == "reject":
            point.review_status = "rejected"
        elif change == "stale":
            point.stale = True
        elif change == "conflict":
            point.extra = {"conflicts": [{"resolved": False, "reason": "需核对契约"}]}
        elif change == "move":
            point.project_id = 12
        elif change == "document":
            db.get(Document, 1).deleted_at = datetime.utcnow()
        else:
            db.get(TestCase, 1).meta = {"conflicts": [{"resolved": False, "reason": "需核对预期"}]}
        db.commit()
    assert exported(client, project_id=11, case_type="api", case_ids=[1])[0] == set()
    data = read(client, "testcases", ids="1", include_reviewability=True)["items"][0]
    assert data["approval_blocker"] == read(client, "testcases/1")["approval_blocker"]
    payload = {"ids": [1], "action": "approve"}
    assert client.post("/api/testcases/bulk-review", json=payload).json()["affected"] == 0
    response = client.post("/api/testcases/1/manual-review", json={"action":"approve","reason":"复核"})
    assert response.status_code == 409
    with sessions() as db:
        assert db.query(ReviewRecord).filter_by(action="approve").count() == 0


@pytest.fixture
def design(api):
    from tests.test_preparation import RISK, TICKET
    from tests.test_preparation_generation import cases, create, generate
    client, sessions = api
    rid = create(client, RISK + "。\n" + TICKET + "。")
    generate(client, rid)
    with sessions() as db:
        pid = db.query(TestPoint).filter_by(requirement_id=rid).one().id
    cases(client, [pid])
    with sessions() as db:
        cid = db.query(TestCase).filter_by(test_point_id=pid).first().id
    return client, sessions, rid, pid, cid


def test_review_hints_reuse_only_the_current_page_sources(design):
    client, sessions, rid, pid, cid = design
    with sessions() as db:
        engine = db.get_bind()
        case = db.get(TestCase, cid)
        fields = {k.key: getattr(case, k.key) for k in case.__mapper__.column_attrs
                  if k.key not in ("id", "fingerprint")}
        db.add_all([TestCase(**fields, fingerprint=f"copy-{i}") for i in range(30)])
        db.commit()
    sql = []

    def collect(conn, cursor, stmt, *args):
        if stmt.lstrip().upper().startswith("SELECT"):
            sql.append(stmt)

    event.listen(engine, "before_cursor_execute", collect)
    try:
        def page(size):
            sql.clear()
            rows = read(client, "testcases", project_id=11, size=size,
                        include_reviewability=True, include_payload=False)["items"]
            assert len(rows) == size and all("request" not in row or not row["request"] for row in rows)
            return len(sql), rows
        baseline, _ = page(1)
        full, rows = page(25)
        assert full <= baseline + 2 and full < 22
        assert not any(r.get("approval_blocker") for r in rows)
        with sessions() as db:
            db.get(TestPoint, pid).review_status = "rejected"
            db.commit()
        _, rows = page(25)
        assert all("驳回" in r["approval_blocker"] for r in rows)
    finally:
        event.remove(engine, "before_cursor_execute", collect)



@pytest.mark.parametrize("resource", ["requirements", "testpoints", "testcases"])
@pytest.mark.parametrize("action", ["approve", "reject"])
def test_review_and_edit_compare_the_original_draft_across_tabs(design, resource, action):
    client, sessions, rid, pid, cid = design
    ident = {"requirements": rid, "testpoints": pid, "testcases": cid}[resource]
    path = f"{resource}/{ident}"

    def current():
        row = read(client, path)
        return row["requirement"] if resource == "requirements" else row

    original = current()["review_revision"]
    listing = read(client, resource, ids=str(ident), include_payload=False, include_reviewability=True)
    assert original == next(i for i in listing["items"] if i["id"] == ident)["review_revision"]
    bulk = f"/api/{resource}/bulk-review"
    body = {"ids": [ident], "action": action}
    preview = client.post(bulk, json={**body, "expected_revisions": {ident: original}, "dry_run": True}).json()
    assert preview["ids"] == [ident] and preview["preview_token"]
    field = "name" if resource == "testcases" else "title"
    url = "/api/" + path
    edits = {field: "另一页面改后的内容", "reason": "二次核对", "expected_revision": original}
    if resource == "testcases":
        edits["steps"] = ["核对已修改内容"]
    result = client.patch(url, json=edits)
    assert result.status_code == 200, result.text
    changed = current()
    assert original != changed["review_revision"]
    with sessions() as db:
        audit = db.query(ReviewRecord).count()
        versions = db.query(TestCaseVersion).count()
    for res in [
        client.post(url+"/manual-review", json={"action": action, "expected_revision": original}),
        client.post(bulk, json={**body, "expected_revisions": {ident: original}}),
        client.post(bulk, json={**body, "preview_token": preview["preview_token"]}),
        client.post(bulk, json={**body, "expected_revisions": {ident: original}, "dry_run": True}),
        client.patch(url, json={**edits, field: "过期覆盖"}),
    ]:
        assert res.status_code == 409 and "刷新" in res.text, res.text
    assert current()["review_revision"] == changed["review_revision"]
    with sessions() as db:
        assert audit == db.query(ReviewRecord).count()
        assert versions == db.query(TestCaseVersion).count()
    res = client.post(url+"/manual-review", json={"action": action, "expected_revision": changed["review_revision"]})
    if resource == "testcases" and action == "approve":
        # 新步骤仍需重验语义，刷新不能绕过原有来源门禁。
        assert res.status_code == 409 and "刷新" not in res.text
    else:
        assert res.status_code == 200, res.text


@pytest.mark.parametrize("empty", [False, True])
def test_preview_excludes_recovered_requirement_even_if_commit_resends_it(api, empty):
    from app.models import Requirement
    from tests.test_preparation import TICKET, HR
    from tests.test_preparation_generation import create
    client, sessions = api
    a = create(client, HR, approve=False)
    b = create(client, TICKET, approve=False)
    with sessions() as db:
        db.get(Requirement, b).stale = True
        db.commit()
    url = "/api/requirements/bulk-review"
    body = {"ids": [b] if empty else [a,b], "action": "approve"}
    preview = client.post(url, json={**body, "dry_run": True}).json()
    assert preview["ids"] == ([] if empty else [a]) and preview["preview_token"]
    result = client.post(f"/api/requirements/{b}/restore", json={"confirm": True, "reason": "已核实"})
    assert result.status_code == 200, result.text
    submit = {**body, "preview_token": preview["preview_token"]}
    for ask in (submit, {**submit, "ids": preview["ids"], "action": "reject"},
                {**submit, "ids": [a,a]}, {**submit, "ids": [a], "preview_token": ""}):
        assert client.post(url, json=ask).status_code == 409
    with sessions() as db:
        assert not db.query(ReviewRecord).filter_by(action="approve").count()
    if not empty:
        result = client.post(url, json={**submit, "ids": [a]})
        assert result.status_code == 200 and result.json()["ids"] == [a]
    with sessions() as db:
        assert db.get(Requirement, b).review_status != "approved"
        assert not db.get(Requirement, b).locked
        assert db.query(ReviewRecord).filter_by(action="approve").count() == int(not empty)



def test_point_scope_is_checked_before_pagination_and_intersects_other_filters(documents):
    client, _ = documents
    rows = read(client, "testpoints", ids="1,3,5", project_id=11, size=1)
    assert rows["total"] == 2
    assert read(client, "testpoints", ids="1,3", api_document_id=2)["total"] == 0
    assert read(client, "testpoints", ids="1,4", project_id=-1)["items"][0]["id"] == 4
    for bad in ("", "1,not-a-number", "0", "3,", "1,4,-1", ",".join(["1"]*201)):
        assert client.get("/api/testpoints", params={"ids": bad}).status_code == 400



@pytest.mark.parametrize("mode", ["disabled", "empty", "unavailable", "changed"])
def test_missing_optional_source_does_not_retire_same_contract(first_upload, monkeypatch, mode, tmp_path):
    from app.casegen import exporter
    from app.core.conflict import obj_has_unresolved
    from app.testpoint import service
    from tests.test_walkthrough_fixes import _fake_schemathesis
    client, sessions, did = first_upload
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "files")
    monkeypatch.setattr(service.schemathesis_gen, "generate_points", _fake_schemathesis)

    def supplement(api, base):
        return [dict(api_spec_id=api.id, title="模型补充指标", description="核对返回订单",
                     source="llm", sources=["llm"], priority="P2", category="semantic",
                     review_status="draft", extra={})], {"status": "ok"}

    monkeypatch.setattr(service.llm_semantic, "generate_points", supplement)
    with sessions() as db:
        doc = db.get(Document, did)
        service.generate_and_store(db, doc, use_llm=True, use_schemathesis=True)
        optional = db.query(TestPoint).filter(TestPoint.source.in_(["llm", "schemathesis"])).order_by(TestPoint.id).all()
        assert len(optional) == 8
        for point in optional[:2]:
            point.review_status = "approved"
            point.locked = True
        for point in optional:
            db.add(TestCase(test_point_id=point.id, project_id=11, name="核对边界", status="approved"))
        if mode == "changed":
            doc.raw = doc.raw.replace('"version": "1"', '"version": "2"')
        db.commit()
        monkeypatch.setattr(service.schemathesis_gen, "generate_points", lambda *a, **kw: [])
        monkeypatch.setattr(service.llm_semantic, "generate_points", lambda *a, **kw: ([], {
            "status": "unavailable" if mode == "unavailable" else "ok"}))
        enabled = mode in ("empty", "unavailable")
        options = dict(use_llm=enabled, use_schemathesis=enabled)
        for dry_run in (True, False):
            stats = service.generate_and_store(db, doc, dry_run=dry_run, **options)
            assert (stats["to_stale"], stats["to_conflict"]) == ((6, 2) if mode == "changed" else (0, 0))
            if mode != "changed":
                assert stats["retained_optional"] == 8
            if dry_run:
                assert not any(point.stale or obj_has_unresolved(point) for point in optional)
        db.expire_all()
        assert sum(bool(p.stale) for p in optional) == (6 if mode == "changed" else 0)
        assert sum(obj_has_unresolved(p) for p in optional) == (2 if mode == "changed" else 0)
        assert db.query(ReviewRecord).filter_by(action="stale").count() == int(mode == "changed")
    if mode == "changed":
        assert stats["conflict_cases"] == 6
        assert exported(client, project_id=11, case_type="api")[0] == set()
    else:
        assert len(exported(client, project_id=11, case_type="api")[0]) == 8



@pytest.mark.parametrize("endpoint", ["documents", "documents/raw", "documents/upload"])
def test_duplicate_upload_identifies_the_matching_input_and_current_version(api, endpoint):
    from app.models import DocumentVersion
    client, sessions = api

    def upload(raw, project=11):
        options = ({"files": {"file": ("条款.md", raw.encode())}, "data": {"project_id": project}}
                   if endpoint.endswith("upload") else {"json": {"name": "条款.md", "raw": raw, "project_id": project}})
        response = client.post("/api/"+endpoint, **options)
        assert response.status_code == 200, response.text
        return response.json()

    v1 = "撤销订单前必须由主管批准。"
    v2 = "撤销订单前无需主管批准。"
    first, second, old, same = upload(v1), upload(v2), upload(v1), upload(v2)
    did = first["document_id"]
    assert not first["cache_hit"] and not second["cache_hit"]
    assert old["document_id"] == second["document_id"] == did
    assert old["cache_hit"] and old["matched_version"] == 1
    assert old["current_version"] == old["version"] == 2
    assert same["matched_version"] == same["current_version"] == 2
    assert read(client, f"documents/{did}/versions/1")["raw"] == v1
    assert read(client, f"documents/{did}/versions/2")["raw"] == v2
    assert not upload(v1, 12)["cache_hit"]
    with sessions() as db:
        assert db.query(DocumentVersion).filter_by(document_id=did).count() == 2
        assert db.get(Document, did).raw == v2



def test_excel_preview_is_read_only_and_never_accepts_new_matches_or_edits(documents):
    from app.casegen import exporter
    client, sessions = documents
    url="/api/testcases/export-excel"
    payload={"project_id":11,"case_type":"api"}
    initial = set(exporter.STORAGE_ROOT.rglob("*.xlsx"))
    result = client.post(url+"?dry_run=true",json=payload)
    assert result.status_code==200 and result.headers["content-type"].startswith("application/json")
    plan = result.json()
    assert set(exporter.STORAGE_ROOT.rglob("*.xlsx"))==initial
    assert plan["count"]==2 and plan["skipped_stale"]==1 and plan["preview_token"]
    with sessions() as db:
        row=db.get(TestCase,1)
        row.name="另一页面已改名"
        row.version+=1
        db.commit()
    assert client.post(url,json={**payload,"preview_token":plan["preview_token"]}).status_code==409
    assert set(exporter.STORAGE_ROOT.rglob("*.xlsx"))==initial
    fresh = client.post(url+"?dry_run=true",json=payload).json()
    with sessions() as db:
        db.get(TestCase,5).stale=False
        db.commit()
    assert client.post(url,json={**payload,"preview_token":fresh["preview_token"]}).status_code==409
    assert client.post(url,json={**payload,"statuses":["draft"]}).status_code in (400,422)
    assert set(exporter.STORAGE_ROOT.rglob("*.xlsx"))==initial
    latest = client.post(url+"?dry_run=true",json=payload).json()
    assert latest["count"]==3 and latest["skipped_stale"]==0
    delivered, _ = exported(client, **payload, preview_token=latest["preview_token"])
    assert delivered=={"TC-1","TC-2","TC-5"}



@pytest.mark.parametrize("kind,changed", [
    ("testcases","point"), ("testcases","requirement"), ("testpoints","requirement"),
    ("testpoints","document"), ("requirements","document"),
])
def test_review_binds_to_the_upstream_version_seen_by_the_operator(design, kind, changed):
    from app.models import Requirement
    client,sessions,rid,pid,cid=design
    ident={"requirements":rid,"testpoints":pid,"testcases":cid}[kind]
    path=f"{kind}/{ident}"
    def version():
        value=read(client, path)
        return value.get("requirement", value)["review_revision"]

    seen=version()
    payload={"ids":[ident],"action":"approve"}
    batch=f"/api/{kind}/bulk-review"
    preview=client.post(batch,json={**payload,"dry_run":True}).json()
    assert preview["ids"]==[ident]
    with sessions() as db:
        count=db.query(ReviewRecord).count()
        req=db.get(Requirement,rid)
        if changed=="point":
            db.get(TestPoint,pid).title="新的操作条件"
        elif changed=="requirement":
            req.title="另一页面修改适用范围"
        else:
            db.get(Document,req.document_id).version+=1
        db.commit()
    single=client.post("/api/"+path+"/manual-review",json={"action":"approve","expected_revision":seen})
    assert single.status_code==409
    assert version()!=seen
    assert client.post(batch,json={**payload,"preview_token":preview["preview_token"]}).status_code==409
    with sessions() as db:
        assert db.query(ReviewRecord).count()==count


def test_review_and_export_recheck_api_contract_on_the_same_record(documents):
    c, sessions = documents
    old = read(c,"testcases/1")["review_revision"]
    url = "/api/testcases/export-excel"
    payload = {"project_id":11,"case_type":"api","test_point_id":1}
    plan = c.post(url+"?dry_run=true",json=payload).json()
    with sessions() as db:
        db.get(Document,1).version += 1
        db.commit()
    assert c.post("/api/testcases/1/manual-review",json={"action":"approve","expected_revision":old}).status_code==409
    assert c.post(url,json={**payload,"preview_token":plan["preview_token"]}).status_code==409


@pytest.mark.parametrize("issue", ["deleted", "project", "version"])
def test_plain_case_loses_delivery_when_its_real_document_no_longer_matches(design, monkeypatch, tmp_path, issue):
    from app.casegen import exporter
    from app.models import Requirement
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "files")
    c,sessions,rid,pid,cid=design
    with sessions() as db:
        case=db.get(TestCase,cid)
        point=db.get(TestPoint,pid)
        case.meta={}
        point.extra={}
        case.status=point.review_status="approved"
        db.commit()
    assert exported(c,project_id=11,case_ids=[cid])[0]=={f"TC-{cid}"}
    with sessions() as db:
        doc=db.get(Document,db.get(Requirement,rid).document_id)
        if issue=="deleted":
            doc.deleted_at=datetime.utcnow()
        elif issue=="project":
            doc.project_id=12
        else:
            doc.version+=1
        db.commit()
    assert exported(c,project_id=11,case_ids=[cid])[0]==set()
    assert read(c,f"testcases/{cid}").get("approval_blocker")



def test_source_checks_are_batched_for_delivery_and_execution_selection(documents):
    from app.runner.service import _upstream_exclusions
    c,sessions=documents
    with sessions() as db:
        engine=db.get_bind()
        db.add_all([TestCase(id=100+i, name="按接口核对", case_type="api", project_id=11, test_point_id=1,
                             status="approved") for i in range(30)])
        db.commit()
    statements=[]
    def collect(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)
    event.listen(engine,"before_cursor_execute",collect)
    try:
        with sessions() as db:
            cases=db.query(TestCase).filter(TestCase.id>=100).all()
            statements.clear()
            assert _upstream_exclusions(db,cases)==(set(),set())
            assert len(statements)<10
        statements.clear()
        assert len(exported(c,project_id=11,test_point_id=1,case_type="api")[0])==31
        assert len(statements)<12
        with sessions() as db:
            db.get(TestPoint,1).review_status="rejected"
            db.commit()
            cases=db.query(TestCase).filter(TestCase.id>=100).all()
            assert _upstream_exclusions(db,cases)==(set(),{row.id for row in cases})
        assert exported(c,project_id=11,test_point_id=1,case_type="api")[0]==set()
    finally:
        event.remove(engine,"before_cursor_execute",collect)



def test_contract_changes_during_planning_skip_all_affected_points(first_upload, monkeypatch):
    from app.models import ApiSpec
    client, sessions, did = first_upload
    original = casegen.generate_for_point
    changed = []

    def change_contract(point, *args, **kwargs):
        rows = original(point, *args, **kwargs)
        if not changed:
            with sessions() as db:
                changed.append(point.api_spec_id)
                db.get(ApiSpec, point.api_spec_id).spec_hash = "revised-contract"
                db.commit()
        return rows

    monkeypatch.setattr(casegen, "generate_for_point", change_contract)
    job = run(sessions, start(client, did)["job_id"])
    assert job.status == "partial_succeeded"
    with sessions() as db:
        affected = db.query(TestPoint).filter_by(api_spec_id=changed[0]).count()
        assert job.result["cases"]["skipped_source"] == affected > 0
        assert db.query(TestCase).count() == 0


@pytest.mark.parametrize("model", [TestPoint, TestCase])
def test_invalid_stored_reference_blocks_approval_instead_of_breaking_page(design, model):
    client, sessions, _, pid, cid = design
    with sessions() as db:
        db.get(model, pid if model is TestPoint else cid).rule_refs = 37
        db.commit()
    assert read(client, "testcases", ids=str(cid), include_reviewability=True)["items"][0]["approval_blocker"]
    res = client.post(f"/api/testcases/{cid}/manual-review", json={"action": "approve", "reason": "已核对"})
    assert res.status_code == 409


def test_legacy_document_approval_respects_source_and_leaves_audit(documents):
    client, sessions = documents
    with sessions() as db:
        db.get(TestCase, 1).status = "draft"
        db.get(TestCase, 8).status = "draft"
        db.commit()
    res = client.post("/api/documents/1/approve", json={"what": "both"})
    assert res.status_code == 200
    with sessions() as db:
        assert db.get(TestPoint, 1).locked and db.get(TestCase, 1).locked
        assert db.get(TestPoint, 5).review_status == "rejected"
        assert db.get(TestPoint, 6).review_status == db.get(TestCase, 8).status == "draft"
        approved = {(r.target_type, r.target_id) for r in db.query(ReviewRecord).filter_by(action="approve")}
        assert ("test_point", 1) in approved and ("test_case", 1) in approved
        assert not any(ident in (5, 6, 7, 8) for _, ident in approved)



def test_exporting_selected_cases_requires_the_versions_shown_before_preview(documents):
    """另一页把所选草稿批准后，不能直接把它作为本页看到的已审版交付。"""
    from app.casegen import exporter
    client, sessions = documents
    url = "/api/testcases/export-excel"
    with sessions() as db:
        db.get(TestCase, 2).status = "draft"
        db.commit()
    rows = read(client, "testcases", ids="1,2", include_reviewability=True,
                include_payload=False)["items"]
    payload = dict(case_ids=[1, 2], project_id=11, case_type="api",
                   expected_revisions={row["id"]: row["review_revision"] for row in rows})
    initial = client.post(url+"?dry_run=true", json=payload)
    assert initial.status_code == 200 and initial.json()["count"] == 1
    with sessions() as db:
        db.get(TestCase, 2).status = "approved"
        db.commit()
    for path in [url+"?dry_run=true", url]:
        assert client.post(path, json=payload).status_code == 409
        assert client.post(path, json={**payload, "case_ids": [1]}).status_code == 409
    assert not list(exporter.STORAGE_ROOT.rglob("*.xlsx"))
    payload["expected_revisions"][2] = read(client, "testcases/2")["review_revision"]
    fresh = client.post(url+"?dry_run=true", json=payload).json()
    assert fresh["count"] == 2
    assert exported(client, **payload, preview_token=fresh["preview_token"])[0] == {"TC-1","TC-2"}



@pytest.mark.parametrize("resource,bulk", [
    ("testpoints", False), ("testpoints", True), ("requirements", False),
    ("requirements", True), ("documents", False), ("projects", False),
])
def test_confirmed_chain_delete_includes_generation_already_writing(design, resource, bulk):
    """先让生成拿到写锁，等删除连接真的尝试写入，再让生成提交。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.models import Requirement

    client, sessions, rid, pid, _ = design
    waiting = Event()
    with sessions() as writer:
        engine = writer.get_bind()
        req = writer.get(Requirement, rid)
        ident = {"testpoints": pid, "requirements": rid, "documents": req.document_id, "projects": 11}[resource]
        late = TestCase(name="正在保存的草稿", project_id=11, requirement_id=rid,
                        test_point_id=pid, case_type="functional", status="draft")
        writer.add(late)
        writer.flush()

        def observe(conn, cursor, statement, *args):
            if statement.lstrip().upper().startswith(("BEGIN IMMEDIATE", "UPDATE ", "INSERT ", "DELETE ")):
                waiting.set()

        def delete():
            if bulk:
                return client.post(f"/api/{resource}/bulk-delete", json={"ids": [ident], "confirm": True})
            return client.delete(f"/api/{resource}/{ident}", params={"confirm": True})

        event.listen(engine, "before_cursor_execute", observe)
        try:
            with ThreadPoolExecutor(1) as pool:
                result = pool.submit(delete)
                try:
                    assert waiting.wait(5), "删除尚未尝试取得写锁"
                finally:
                    writer.commit()
                res = result.result(timeout=10)
                assert res.status_code == 200 and res.json()["deleted"], res.text
        finally:
            event.remove(engine, "before_cursor_execute", observe)
    with sessions() as db:
        assert db.get(TestPoint, pid).deleted_at
        assert db.get(TestCase, late.id).deleted_at
        assert not db.query(TestCase).filter_by(test_point_id=pid, deleted_at=None).count()



@pytest.mark.parametrize("resource,bulk", [
    ("testpoints", False), ("testpoints", True), ("requirements", False),
    ("requirements", True), ("documents", False), ("testcases", True), ("testcases", False),
])
def test_delete_rechecks_the_exact_chain_seen_at_preview(design, resource, bulk):
    from app.models import Requirement

    client, sessions, rid, pid, cid = design
    with sessions() as db:
        did = db.get(Requirement, rid).document_id
    ident = {"documents": did, "requirements": rid, "testpoints": pid, "testcases": cid}[resource]

    def request(confirm=False, token=None):
        fields = {"confirm": confirm}
        if token is not None:
            fields["preview_token"] = token
        if bulk:
            return client.post(f"/api/{resource}/bulk-delete", json={"ids": [ident], **fields})
        return client.delete(f"/api/{resource}/{ident}", params=fields)

    first = request().json()
    assert first["requires_confirm"] and first.get("preview_token")
    # The number of children is unchanged. A fresh approval or edit is still a different decision.
    with sessions() as db:
        row = db.get(TestCase, cid)
        row.status = "approved"
        row.locked = True
        db.commit()
    res = request(True, first["preview_token"])
    assert res.status_code == 409 and "删除" in res.json()["detail"]
    newer = request().json()
    assert newer["affected"] == first["affected"] and newer["preview_token"] != first["preview_token"]
    if resource != "testcases":
        with sessions() as db:
            db.add(TestCase(name="预览之后生成", project_id=11, requirement_id=rid,
                            test_point_id=pid, case_type="functional", status="draft"))
            db.commit()
        assert request(True, newer["preview_token"]).status_code == 409
    with sessions() as db:
        assert all(not db.get(model, key).deleted_at for model, key in [
            (Document, did), (Requirement, rid), (TestPoint, pid), (TestCase, cid)])
    current = request().json()
    assert request(True, current["preview_token"]).json()["deleted"]
    with sessions() as db:
        assert db.get(TestCase, cid).deleted_at
        if resource != "testcases":
            assert not db.query(TestCase).filter_by(test_point_id=pid, deleted_at=None).count()
