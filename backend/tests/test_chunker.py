from app.requirement.chunker import _split_blocks, chunk_document, estimate_output_potential, estimate_planned_output


def test_estimate_output_potential_table_rows():
    text = "\n".join(["| 字段 | 说明 |", "| --- | --- |"] + [f"| f{i} | 说明{i} |" for i in range(10)])
    assert estimate_output_potential(text) == 10


def test_estimate_output_potential_list_items():
    text = "\n".join(f"- 功能点{i}" for i in range(10))
    assert estimate_output_potential(text) == 7


def test_estimate_output_potential_prose_char_floor():
    # 长散文段落：纯段数系数会低估，字符/500 作保守下限
    assert estimate_output_potential("甲" * 1000) == 2
    assert estimate_output_potential("短文本。") == 1
    assert estimate_output_potential("") == 0


def test_estimate_planned_output_cells():
    # 表头+分隔+10 数据行 = 12 行 × 3 列 = 36 单元格 → 0.4×36 = 14.4 → 14
    text = "\n".join(["| a | b | c |", "| --- | --- | --- |"] + [f"| x{i} | y{i} | z{i} |" for i in range(10)])
    assert estimate_planned_output(text) == 14


def test_estimate_planned_output_sentences():
    assert estimate_planned_output("句子一。句子二。句子三。") == 3
    assert estimate_planned_output("") == 0


def test_estimate_planned_output_list_items():
    # 2.7 × 10 = 27（标定系数，docs/plans/16 Q1）
    assert estimate_planned_output("\n".join(f"- 项{i}" for i in range(10))) == 27


def test_long_paragraph_split_within_limit():
    paragraph = "员工提交入职申请。" * 600
    assert len(paragraph) > 5000
    blocks = _split_blocks(paragraph, max_chars=1200)
    assert len(blocks) >= 5
    for block in blocks:
        assert 0 < len(block) <= 1200


def test_long_paragraph_no_content_loss():
    paragraph = "员工提交入职申请，填写姓名、工号、入职日期；提交后由 HR 审批。审批通过后才能创建员工账号！" * 300
    blocks = _split_blocks(paragraph, max_chars=800)
    joined = "".join(blocks)
    original = paragraph.replace(" ", "").replace("\n", "")
    assert "".join(block.replace(" ", "").replace("\n", "") for block in blocks) == original


def test_list_items_kept_intact():
    paragraph = "\n".join(f"- 功能点{i}：描述内容比较长，这里是第 {i} 条列表项。" for i in range(1, 60))
    blocks = _split_blocks(paragraph, max_chars=400)
    lines = [line for block in blocks for line in block.splitlines() if line.strip().startswith("- ")]
    assert len(lines) == 59
    for index, line in enumerate(lines, start=1):
        assert line.startswith(f"- 功能点{index}：")


def test_single_oversized_sentence_hard_split():
    paragraph = "A" * 5000
    blocks = _split_blocks(paragraph, max_chars=1200)
    assert all(0 < len(block) <= 1200 for block in blocks)
    assert "".join(blocks) == paragraph


def test_split_preserves_sentence_boundary_preference():
    sentences = [f"这是第{i}句，用于验证切分点优先落在句末标点而不是词语中间。！" for i in range(1, 80)]
    paragraph = "".join(sentences)
    blocks = _split_blocks(paragraph, max_chars=500)
    for block in blocks[:-1]:
        assert block.endswith(("。", "！", "？", "；"))


def test_chunk_context_prev_tail():
    text = "# 模块A\n\n" + "第一段：" + "内容甲" * 60 + "\n\n" + "第二段：" + "内容乙" * 40
    parsed = {"sections": [{"title": "模块A", "content": [text]}]}
    chunks = chunk_document(parsed, "markdown", max_chars=200)
    assert len(chunks) >= 2
    for chunk in chunks[1:]:
        assert chunk.prev_tail
    assert chunks[1].prev_tail.endswith("内容乙") or chunks[1].prev_tail.endswith("内容甲")
    assert chunks[0].prev_tail == ""
