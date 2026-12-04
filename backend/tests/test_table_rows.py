"""docs/plans/16 Q4 试点：表格行确定性直采的单元测试。"""
from app.requirement.table_rows import extract_table_candidates


def test_docx_ordered_caption_and_section():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "3.1　支付主流程", "style": "Heading 1"},
            {"type": "paragraph", "text": "表8　各支付方式退款到账时效", "style": "TableCaption"},
            {"type": "table", "rows": [["支付方式", "到账时效"], ["微信", "T+1"], ["支付宝", "实时"]]},
        ]
    }
    candidates = extract_table_candidates(parsed, "docx")
    assert len(candidates) == 2
    assert candidates[0]["title"] == "表8　各支付方式退款到账时效：微信"
    assert candidates[0]["evidence_section"] == "3.1　支付主流程"
    assert "| 微信 | T+1 |" in candidates[0]["evidence_quote"]
    assert candidates[1]["title"] == "表8　各支付方式退款到账时效：支付宝"


def test_empty_first_cell_row_skipped():
    parsed = {
        "ordered_blocks": [
            {"type": "table", "rows": [["字段", "说明"], ["name", "姓名"], [None, "说明行应跳过"]]},
        ]
    }
    candidates = extract_table_candidates(parsed, "docx")
    assert len(candidates) == 1
    assert candidates[0]["row_key"] == "name"


def test_header_only_table_no_candidates():
    parsed = {"ordered_blocks": [{"type": "table", "rows": [["a", "b"]]}]}
    assert extract_table_candidates(parsed, "docx") == []


def test_legacy_docx_tables_without_caption():
    parsed = {"tables": [[["键", "值"], ["k1", "v1"]]]}
    candidates = extract_table_candidates(parsed, "docx")
    assert len(candidates) == 1
    assert candidates[0]["title"] == "表格：k1"


def test_pdf_table_section_is_page():
    parsed = {"pages": [{"page": 3, "text": "", "tables": [[["x", "y"], ["1", "2"]]]}]}
    candidates = extract_table_candidates(parsed, "pdf")
    assert len(candidates) == 1
    assert candidates[0]["evidence_section"] == "第3页"


def test_other_types_empty():
    assert extract_table_candidates({"sections": []}, "markdown") == []

def test_business_table_with_create_caption_not_metadata():
    from app.requirement.table_rows import is_metadata_row

    # 表14 创建支付单字段说明 是业务表，不得按元数据排除（doc6 实证回归）
    assert is_metadata_row("表14　创建支付单字段说明", "orderNo") is False
    assert is_metadata_row("表2　文档修订记录", "V1.0") is True
    assert is_metadata_row("", "编写人") is True
