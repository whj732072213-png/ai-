"""交付 Excel 需要保留业务原文，并区分用例与上游的审核状态。"""
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.casegen import exporter
from app.models import TestCase, TestPoint
from tests.test_design_document_scope import documents
from tests.test_preparation import api

URL = "/api/testcases/export-excel"
PAYLOAD = {"project_id": 11, "case_type": "api"}
ONE = {**PAYLOAD, "case_ids": [1]}


def change(sessions, field, value, cid=1):
    with sessions() as db:
        setattr(db.get(TestCase, cid), field, value)
        db.commit()


@pytest.mark.parametrize("field,value,column,reason", [
    ("expected_result", "对" * 32767 + "失败时禁止重复扣款", "预期结果", "32767"),
    ("expected_result", "=" + "额" * 32766, "预期结果", "32767"),
    ("steps", ["先核对金额", "事" * 32766], "测试步骤", "32767"),
    ("preconditions", ["非公开内容", "执行\x08前"], "前置条件", "第 9 个字符"),
    ("module_name", "非公开内容\uffff", "模块", "第 6 个字符"),
    ("name", "非公开内容\u0000", "标题", "第 6 个字符"),
], ids=["length", "formula-prefix", "joined-steps", "control", "invalid-xml", "nul"])
def test_invalid_cell_stops_preview_and_direct_export_without_saving(documents, field, value, column, reason):
    client, sessions = documents
    before = set(exporter.STORAGE_ROOT.rglob("*.xlsx"))
    plan = client.post(URL + "?dry_run=true", json=PAYLOAD).json()
    change(sessions, field, value, cid=2)
    # 内容更新仍优先走旧预演失效，不能拿上一版确认继续下载。
    assert client.post(URL, json={**PAYLOAD, "preview_token": plan["preview_token"]}).status_code == 409
    for suffix in ("?dry_run=true", ""):
        res = client.post(URL + suffix, json=PAYLOAD)
        assert res.status_code == 400
        problem = res.json()["detail"]
        assert problem["code"] == "EXCEL_CELL_INVALID" and problem["case_id"] == 2
        assert problem["field"] == column and column in problem["message"]
        assert reason in problem["message"] and "TC-2" in problem["message"]
        assert "非公开内容" not in res.text
        assert set(exporter.STORAGE_ROOT.rglob("*.xlsx")) == before
    # 单独勾选正常项不受另一条影响。
    assert client.post(URL, json=ONE).status_code == 200


@pytest.mark.parametrize("value,rendered", [
    ("正文" * 16382 + "保留尾", "正文" * 16382 + "保留尾"),
    ("=" + "额" * 32765, "'=" + "额" * 32765),
    ("#N/A", "#N/A"),
    ("#VALUE!", "#VALUE!"),
    ("申请\t提交\r\n退回\n重新申请🧾", "申请\t提交\r\n退回\n重新申请🧾"),
], ids=["exact-limit", "escaped-limit", "literal-na", "literal-error", "line-breaks"])
def test_cells_remain_literal_text_after_round_trip(documents, value, rendered):
    client, sessions = documents
    change(sessions, "expected_result", value)
    plan = client.post(URL + "?dry_run=true", json=ONE)
    assert plan.status_code == 200
    result = client.post(URL, json={**ONE, "preview_token": plan.json()["preview_token"]})
    assert result.status_code == 200 and result.headers["x-export-count"] == "1"
    book = load_workbook(BytesIO(result.content))
    try:
        cell = book.active["L2"]
        assert cell.value == rendered and cell.data_type == "s"
        assert book.active.max_column == 15 and len(book.sheetnames) == 1
    finally:
        book.close()


def test_show_pending_sources_per_exported_case_without_changing_legacy_approval(documents):
    client, sessions = documents
    with sessions() as db:
        db.get(TestPoint, 2).review_status = "approved"
        db.commit()
    plan = client.post(URL + "?dry_run=true", json=PAYLOAD).json()
    assert plan["count"] == 2 and plan["skipped_stale"] == 1
    assert plan["pending_source_cases"] == 1 and plan["pending_source_examples"] == [1]
    response = client.post(URL, json={**PAYLOAD, "preview_token": plan["preview_token"]})
    assert response.status_code == 200
    book = load_workbook(BytesIO(response.content))
    try:
        assert book.active["M2"].value == book.active["M3"].value == "approved"
        assert "测试点" in book.active["M2"].comment.text and "未通过复核" in book.active["M2"].comment.text
        assert book.active["M3"].comment is None
    finally:
        book.close()
    with sessions() as db:
        db.get(TestPoint, 1).review_status = "approved"
        db.commit()
    assert client.post(URL, json={**PAYLOAD, "preview_token": plan["preview_token"]}).status_code == 409
    refreshed = client.post(URL + "?dry_run=true", json=PAYLOAD).json()
    assert refreshed["pending_source_cases"] == 0 and not refreshed["pending_source_examples"]


def test_pending_sources_deduplicate_both_levels_and_bound_preview_examples(documents):
    from app.models import Requirement
    client, sessions = documents
    with sessions() as db:
        db.add(Requirement(id=20, project_id=11, document_id=1, title="额度复核", review_status="draft"))
        db.flush()
        for ident in range(21, 26):
            point = TestPoint(id=ident, project_id=11, requirement_id=20, title="额度测试点",
                              review_status="approved" if ident == 22 else "draft")
            db.add(point)
            db.flush()
            db.add(TestCase(id=ident, project_id=11, requirement_id=20, test_point_id=ident,
                            name="额度核对", case_type="functional", status="approved"))
        db.commit()
    payload = {"project_id": 11, "requirement_id": 20}
    preview = client.post(URL + "?dry_run=true", json=payload).json()
    assert preview["count"] == preview["pending_source_cases"] == 5
    assert preview["pending_source_examples"] == [21, 22, 23]
    result = client.post(URL, json={**payload, "preview_token": preview["preview_token"]})
    book = load_workbook(BytesIO(result.content))
    try:
        assert "需求和测试点" in book.active["M2"].comment.text
        assert "需求" in book.active["M3"].comment.text and "测试点" not in book.active["M3"].comment.text
    finally:
        book.close()


def test_invalid_source_title_blocked_before_file_is_opened(documents):
    client, sessions = documents
    with sessions() as db:
        db.get(TestPoint, 1).title = "=送审\x0b"
        db.commit()
    res = client.post(URL + "?dry_run=true", json=ONE)
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert detail["field"] == "关联测试点" and "第 4 个字符" in detail["message"]
    assert "送审" not in res.text


@pytest.mark.parametrize("field,value,column", [
    ("preconditions", [None,"内部样本值"], "前置条件"),
    ("preconditions", "内部样本值", "前置条件"),
    ("preconditions", [{"字段":"内部样本值"}], "前置条件"),
    ("steps", "内部样本值", "测试步骤"), ("steps", {"步骤":"内部样本值"}, "测试步骤"),
    ("steps", 17, "测试步骤"),
])
def test_old_invalid_lists_get_a_repairable_error_not_a_server_crash(documents, field, value, column):
    c, sessions = documents
    change(sessions, field, value)
    files = set(exporter.STORAGE_ROOT.rglob("*.xlsx"))
    for suffix in ("?dry_run=true", ""):
        response = c.post(URL+suffix, json=ONE)
        assert response.status_code == 400
        info = response.json()["detail"]
        assert info["code"] == "EXCEL_CELL_INVALID" and info["case_id"] == 1
        assert info["field"] == column and "列表" in info["message"]
        assert "内部样本值" not in response.text
        assert set(exporter.STORAGE_ROOT.rglob("*.xlsx")) == files
