"""Validate downloaded Excel files, not only the preview counts."""
from io import BytesIO
import json

from openpyxl import load_workbook
import pytest

from app.casegen import exporter
from app.casegen.excel_export import COLUMNS
from app.models import TestCase, Execution
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare
from tests.test_design_excel_quality import ONE, URL, change, documents
from tests.test_preparation import api


def download(c, payload, *, direct=False):
    preview = c.post(URL+"?dry_run=true",json=payload)
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert not any(key in str(plan) for key in ["原文第","测试数据","输入值","库管员","回查实付"])
    result = c.post(URL,json=payload if direct else {**payload,"preview_token":plan["preview_token"]})
    assert result.status_code == 200, result.status_code
    book = load_workbook(BytesIO(result.content))
    assert len(book.sheetnames)==1 and book.active.max_column == len(COLUMNS) == 15
    assert book.active.max_row-1 == plan["count"] == int(result.headers["x-export-count"])
    assert [x.value for x in book.active[1]] == [name for name,width in COLUMNS]
    return plan, book


@pytest.mark.parametrize("direct",[True,False])
def test_workbook_distinguishes_review_execution_exploration_and_unmapped_cases(api,monkeypatch,tmp_path,direct):
    c,sessions=api
    monkeypatch.setattr(exporter,"STORAGE_ROOT",tmp_path/"exports")
    lines=["可退金额=实付金额-已退金额-处理金额", "会员支付成功后15分钟内可以申请退款", "库管员必须复核特殊物料清单"]
    rid,points,ids=prepare(api,"。\n".join(lines)+"。")
    approve_all(c,points,ids)
    plan,book=download(c,{"project_id":11,"requirement_id":rid},direct=direct)
    try:
        sheet=book.active
        assert sheet.freeze_panes == "C2" and sheet.auto_filter.ref == f"A1:O{len(ids)+1}"
        assert sheet.row_dimensions[1].height > 22 and sheet.row_dimensions[2].height > 40
        assert sheet.sheet_view.showGridLines is False
        assert "明确检查" in sheet["L1"].comment.text and "未拆解 1" in sheet["L1"].comment.text
        assert "实测" in sheet["M1"].comment.text and "JSON" in sheet["K1"].comment.text
        categories=set()
        with sessions() as db:
            assert not db.query(Execution).count()
            for index,row in enumerate(sheet.iter_rows(min_row=2),2):
                case=db.get(TestCase,int(row[0].value[3:]))
                assert row[11].value == case.expected_result in lines
                assert row[12].value == "approved" and not row[12].comment
                assert row[9].value == "\n".join(case.steps)
                assert json.loads(row[10].value)==case.test_data and row[10].data_type=="s"
                assert 40 <= sheet.row_dimensions[index].height <= 409
                assert all(c.data_type != "f" and not c.hyperlink for c in row)
                note = row[11].comment.text
                assert "原文第 "+str(lines.index(case.expected_result)+1)+" 行" in note
                if case.expected_result==lines[-1]:
                    assert "未匹配" in note and "本项判定" not in note
                    categories.add("unmatched")
                elif any(step.startswith("本项判定") for step in case.steps):
                    assert "本项判定" in note
                    categories.add("covered")
                else:
                    assert "待确认探索" in note and "待确认" in row[9].value
                    categories.add("explore")
        assert categories == {"unmatched","explore","covered"}
    finally:
        book.close()


@pytest.mark.parametrize("data",[
    {"输入值":{"数量":0,"开关":False,"备注":None},"场景":["甲","乙","=1+1"]},
    {"输入":["a\nb","=1+1"," +12","@演示"],"值":"#N/A"}, {"布尔": True}, [0,False,None], 0, False,
])
def test_readable_data_round_trips_without_changing_types_or_enabling_formulas(documents,data):
    c,sessions=documents
    change(sessions,"test_data",data)
    _,book=download(c,ONE)
    try:
        cell=book.active["K2"]
        assert cell.data_type=="s" and json.loads(cell.value)==data
        assert type(json.loads(cell.value)) is type(data)
        assert book.active["L2"].comment is None
    finally:
        book.close()


def test_formatting_falls_back_to_compact_json_before_rejecting_raw_input(documents):
    c,sessions=documents
    data={"文本":"中"*32758}
    assert len(json.dumps(data,ensure_ascii=False,separators=(",",":"))) <= 32767
    change(sessions,"test_data",data)
    _,book=download(c,ONE)
    try:
        assert json.loads(book.active["K2"].value)==data
    finally:
        book.close()
    change(sessions,"test_data",{"文本":"隐私"*17000})
    for path in (URL+"?dry_run=true",URL):
        response=c.post(path,json=ONE)
        assert response.status_code==400
        assert "测试数据" in response.text and "隐私" not in response.text


def test_one_selected_case_has_its_own_denominator_and_no_sibling_data(api,monkeypatch,tmp_path):
    c,_=api
    monkeypatch.setattr(exporter,"STORAGE_ROOT",tmp_path/"exports")
    rid,pids,cids=prepare(api,"可用库存=实际库存-冻结数量。")
    approve_all(c,pids,cids)
    plan,book=download(c,{"project_id":11,"case_ids":cids[:1]})
    try:
        assert book.active.max_row==2 and len(cids)>=3
        note=book.active["L1"].comment.text
        assert f"明确检查 1/{len(cids)}" in note
        assert plan["design_checks"]["covered"]==1 and plan["source_coverage"]["covered"]==1
    finally:
        book.close()
