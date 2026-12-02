from app.core.prompt import requirement_extraction_prompt


def test_extraction_prompt_has_few_shot_example():
    system, _ = requirement_extraction_prompt("文档", "章节", None, "文本", prev_tail="")
    assert "输出示范" in system
    assert "订单金额必须大于0" in system
    assert "退款时效" in system


def test_extraction_prompt_prev_tail_not_evidence():
    system, user = requirement_extraction_prompt("文档", "章节", None, "文本", prev_tail="上文")
    assert "仅用于理解上下文" in system
    assert "上文" in user
    assert "只输出 JSON" in user


def test_extraction_prompt_no_fabrication_rule():
    system, _ = requirement_extraction_prompt("文档", "章节", None, "文本", prev_tail="")
    assert "禁止臆造" in system
    assert "不得根据行业常识臆造" in system


def test_extraction_prompt_table_guidance():
    system, _ = requirement_extraction_prompt("文档", "章节", None, "文本", prev_tail="")
    assert "Markdown 表格" in system


def test_extraction_prompt_contains_schema_fields():
    system, _ = requirement_extraction_prompt("文档", "章节", None, "文本", prev_tail="")
    assert '"requirements"' in system
    assert "needs_confirmation" in system
    assert "clarifications" in system
