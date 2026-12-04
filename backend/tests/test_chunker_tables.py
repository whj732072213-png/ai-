import io

from app.requirement.chunker import _table_chunks, _table_to_markdown, chunk_document


def test_table_to_markdown_basic():
    md = _table_to_markdown([["字段", "说明"], ["name", "姓名"], ["age", "年龄"]])
    assert "| 字段 | 说明 |" in md
    assert "| --- | --- |" in md
    assert "| name | 姓名 |" in md


def test_table_to_markdown_empty_cells_and_none():
    md = _table_to_markdown([["a", "b", "c"], [None, "x", ""]])
    assert "|  | x |  |" in md


def test_table_to_markdown_pipe_escaped():
    md = _table_to_markdown([["字段"], ["a|b"]])
    assert "a\\|b" in md


def test_oversized_table_split_keeps_header():
    rows = [["id", "name"]] + [[str(i), f"n{i}"] for i in range(1, 150)]
    parts = _table_chunks(rows)
    assert len(parts) > 1
    for part in parts:
        assert "| id | name |" in part
        assert "| --- | --- |" in part


def test_docx_ordered_blocks_interleaved():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "段落A：说明字段。", "style": "Normal"},
            {"type": "table", "rows": [["字段", "说明"], ["name", "姓名"]]},
            {"type": "paragraph", "text": "段落B：后续说明。", "style": "Normal"},
            {"type": "table", "rows": [["状态", "含义"], ["1", "启用"]]},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    # 小表格并入相邻段落块：总长未超限时全部合并为一块，顺序保持
    assert len(chunks) == 1
    text = chunks[0].text
    assert "段落A：说明字段。" in text
    assert "| 字段 | 说明 |" in text
    assert "段落B：后续说明。" in text
    assert "| 状态 | 含义 |" in text
    assert text.index("段落A") < text.index("| 字段 |") < text.index("段落B") < text.index("| 状态 |")


def test_docx_heading_section_kept():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "支付模块", "style": "Heading 1"},
            {"type": "paragraph", "text": "支付说明。", "style": "Normal"},
            {"type": "table", "rows": [["渠道", "限额"], ["微信", "5000"]]},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    assert chunks[0].section == "支付模块"
    table_chunk = next(c for c in chunks if "| 渠道 |" in c.text)
    assert table_chunk.section == "支付模块"


def test_docx_legacy_parsed_fallback():
    parsed = {"paragraphs": [{"text": "旧段落", "style": "Normal"}]}
    chunks = chunk_document(parsed, "docx")
    assert chunks and chunks[0].text == "旧段落"


def test_pdf_table_only_page_not_skipped():
    parsed = {"pages": [{"page": 1, "text": "", "tables": [[["a", "b"], ["1", "2"]]]}]}
    chunks = chunk_document(parsed, "pdf")
    assert len(chunks) == 1
    assert "| a | b |" in chunks[0].text
    assert chunks[0].section == "第1页"


def test_pdf_page_text_and_table():
    parsed = {"pages": [{"page": 2, "text": "页面说明文字。", "tables": [[["x", "y"]]]}]}
    chunks = chunk_document(parsed, "pdf")
    texts = [c.text for c in chunks]
    assert any("页面说明文字" in t for t in texts)
    assert any("| x | y |" in t for t in texts)


def test_pdf_blank_page_skipped():
    parsed = {"pages": [{"page": 1, "text": "", "tables": []}, {"page": 2, "text": "有内容。", "tables": []}]}
    chunks = chunk_document(parsed, "pdf")
    assert len(chunks) == 1
    assert chunks[0].text == "有内容。"


def test_spreadsheet_empty_cell_positions():
    parsed = {"sheets": [{"name": "s", "rows": [["A", "B", "C"], [None, "x", "z"]]}]}
    chunks = chunk_document(parsed, "spreadsheet")
    text = "\n".join(c.text for c in chunks)
    assert "A | B | C" in text
    assert " | x | z" in text


def test_extract_docx_ordered_blocks_roundtrip():
    from docx import Document

    from app.ingest.extractors import extract_docx

    doc = Document()
    doc.add_heading("模块", level=1)
    doc.add_paragraph("说明段落")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "字段"
    table.rows[0].cells[1].text = "说明"
    table.rows[1].cells[0].text = "name"
    table.rows[1].cells[1].text = "姓名\n别名"
    doc.add_paragraph("结尾段落")
    buffer = io.BytesIO()
    doc.save(buffer)
    parsed = extract_docx(buffer.getvalue())
    types = [b["type"] for b in parsed["ordered_blocks"]]
    assert types == ["paragraph", "paragraph", "table", "paragraph"]
    table_block = parsed["ordered_blocks"][2]
    assert table_block["rows"][1][1] == "姓名 别名"
    assert parsed["paragraphs"][0]["style"] == "Heading 1"
    assert len(parsed["tables"]) == 1


def test_extract_docx_merged_cells_placeholder():
    from docx import Document

    from app.ingest.extractors import extract_docx

    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    merged = table.rows[0].cells[0].merge(table.rows[1].cells[0])
    merged.text = "合并"
    buffer = io.BytesIO()
    doc.save(buffer)
    parsed = extract_docx(buffer.getvalue())
    rows = parsed["ordered_blocks"][0]["rows"]
    assert rows[0][0] == "合并"
    assert rows[1][0] == ""


def test_docx_front_matter_and_toc_skipped():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "人力资源数字化平台产品需求文档", "style": "Title"},
            {"type": "paragraph", "text": "目　　录", "style": "Normal"},
            {"type": "paragraph", "text": "1　文档说明\t1", "style": "TOC 1"},
            {"type": "paragraph", "text": "1　文档说明", "style": "Heading 1"},
            {"type": "paragraph", "text": "正文A：组织结构说明。", "style": "Normal"},
            {"type": "paragraph", "text": "表4　角色权限矩阵", "style": "TableCaption"},
            {"type": "table", "rows": [["角色", "范围"], ["普通员工", "本人"]]},
            {"type": "paragraph", "text": "2　组织架构", "style": "Heading 1"},
            {"type": "paragraph", "text": "正文B：组织变更说明。", "style": "Normal"},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    full = "\n".join(c.text for c in chunks)
    assert "人力资源数字化平台产品需求文档" not in full
    assert "目　　录" not in full and "1　文档说明\t1" not in full
    assert "正文A" in full and "正文B" in full
    # 表题与表格同块
    cap_chunks = [c for c in chunks if "表4　角色权限矩阵" in c.text]
    assert cap_chunks
    assert all("| 角色 | 范围 |" in c.text for c in cap_chunks)
    assert cap_chunks[0].section == "1　文档说明"


def test_docx_small_sections_merge_with_heading_prefix():
    # docs/plans/16 第 2 步：不再「每章节必切」；产出预算内的小章节合并为一块，
    # 跨章节合并时正文前补章节标题，chunk.section 记首节。
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "1　组织", "style": "Heading 1"},
            {"type": "paragraph", "text": "甲" * 500, "style": "Normal"},
            {"type": "paragraph", "text": "2　员工", "style": "Heading 1"},
            {"type": "paragraph", "text": "乙" * 500, "style": "Normal"},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.section == "1　组织"
    assert "甲" * 50 in chunk.text and "乙" * 50 in chunk.text
    # 合并进来的章节标题出现在正文中，模型可见归属
    assert "2　员工" in chunk.text


def test_docx_output_budget_splits_table_groups():
    # 大表格组按产出预算独立成块（MAX_TABLE_ROWS=10/MAX_TABLE_CELLS=36 预切 + est 定界），不与其他内容挤压
    rows = [["编号", "内容"]] + [[f"E-{i:02d}", "x"] for i in range(1, 61)]
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "1　异常场景", "style": "Heading 1"},
            {"type": "paragraph", "text": "表16　异常场景清单", "style": "TableCaption"},
            {"type": "table", "rows": rows},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    assert len(chunks) >= 2
    table_chunks = [c for c in chunks if "| 编号 | 内容 |" in c.text]
    assert all("表16　异常场景清单" in c.text for c in table_chunks)


def test_docx_long_table_caption_repeated_across_table_chunks():
    rows = [["编号", "内容"]] + [[f"E-{i:02d}", "场景" * 60] for i in range(1, 61)]
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "1　异常场景", "style": "Heading 1"},
            {"type": "paragraph", "text": "表16　异常与边界场景处理要求", "style": "TableCaption"},
            {"type": "table", "rows": rows},
        ]
    }
    chunks = chunk_document(parsed, "docx")
    table_chunks = [c for c in chunks if "| 编号 | 内容 |" in c.text]
    assert len(table_chunks) > 1
    assert all("表16　异常与边界场景处理要求" in c.text for c in table_chunks)


def test_wide_table_split_by_cell_budget():
    """docs/plans/16 P2-① 补强：宽表按单元格预算切分（行/字符均未超限时）。"""
    from app.requirement.chunker import MAX_TABLE_CELLS, _table_chunks

    rows = [["c" + str(i) for i in range(6)]] + [["v"] * 6 for _ in range(12)]
    parts = _table_chunks(rows)
    assert len(parts) > 1
    for part in parts:
        cells = sum(len([c for c in line.split("|") if c.strip()]) for line in part.splitlines() if line.strip().startswith("|"))
        assert cells <= MAX_TABLE_CELLS
