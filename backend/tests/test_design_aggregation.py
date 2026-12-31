"""同时核对来源、步骤、跨页选集与查询次数。汇总过程及请求之间的变化不能被覆盖。"""
from collections import Counter

from sqlalchemy import event, update

from app.casegen import exporter, preparation_cases
from app.models import Document, Requirement
from app.reports import designs
from app.requirement import preparation_rules
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_worksheet_batches import LONG
from tests.test_preparation import api


def test_one_read_per_text_and_plan_per_clause_without_reusing_approvals(api, monkeypatch, tmp_path):
    c, sessions = api
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path/"exports")
    rid, points, ids = prepare(api, LONG)
    approve_all(c, points, ids)
    descriptions, plans, statements = [], [], []
    analyze, plan = preparation_rules.analyze, preparation_cases._single_plan

    def parse(raw, *args, **kwargs):
        descriptions.append(raw)
        return analyze(raw, *args, **kwargs)

    def compute(quote, source=""):
        plans.append((quote, source))
        return plan(quote, source)

    monkeypatch.setattr(preparation_rules, "analyze", parse)
    monkeypatch.setattr(preparation_cases, "_single_plan", compute)
    engine = sessions.kw["bind"]

    def count(conn, cursor, statement, params, ctx, many):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(1)

    event.listen(engine, "before_cursor_execute", count)
    try:
        first = progress(c, rid, case_id=ids[-1], collect=True, batch_no=1)
        a = first["bundle"]
        b = progress(c, rid, case_id=ids[0], collect=True, batch_no=2, batch_snapshot=a["snapshot"])["bundle"]
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert a["total"] == len(ids) and a["pages"] == 2 and a["snapshot"] == b["snapshot"]
    assert [r["origin"]["id"] for r in a["items"]+b["items"]] == sorted(ids)
    assert first["source_coverage"]["checks"]["covered"] > 0
    assert any("本项核对" in item["expected"] for item in b["items"])
    # 两次请求分别重读一次，允许常量成本的新来源查询，不允许随用例增加往返。
    assert (descriptions.count(LONG), len(plans), len(statements) < 100) == (2, 2*len(points), True)
    assert set(Counter(plans).values()) == {2}
    assert all(text == LONG for _, text in plans)

    # 导出先核验证据、再汇总覆盖。两个阶段仍以同一份本次分析为依据。
    descriptions.clear()
    plans.clear()
    payload = {"project_id": 11, "requirement_id": rid}
    preview = c.post("/api/testcases/export-excel?dry_run=true", json=payload)
    assert preview.status_code == 200 and preview.json()["count"] == len(ids)
    assert descriptions.count(LONG) == 1 and len(plans) == len(points)
    download = c.post("/api/testcases/export-excel", json=dict(payload, preview_token=preview.json()["preview_token"]))
    assert download.status_code == 200 and download.content.startswith(b"PK")
    assert descriptions.count(LONG) == 2 and len(plans) == 2*len(points)


def test_document_advancing_during_collection_cannot_return_a_partial_bundle(api, monkeypatch):
    c, sessions = api
    rid, points, ids = prepare(api, "工单列表支持分页，每页最多显示 20 条记录。")
    assert len(ids) >= 3
    approve_all(c, points, ids)
    with sessions() as db:
        doc_id = db.get(Requirement, rid).document_id
    group = designs._group
    reads = []

    def replace_document(db, pid, kind, obj, **kwargs):
        result = group(db, pid, kind, obj, **kwargs)
        reads.append(obj.id)
        if len(reads) == 2:
            db.execute(update(Document).where(Document.id == doc_id).values(version=Document.version+1))
        return result

    monkeypatch.setattr(designs, "_group", replace_document)
    result = progress(c, rid, 409, collect=True, batch_no=1)
    assert len(reads) >= 2 and "bundle" not in result
