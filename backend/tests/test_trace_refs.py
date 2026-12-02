"""A1 编号/章节追溯 · 确定性提取与表格行匹配单测。"""
from types import SimpleNamespace

from app.requirement.trace_refs import (
    build_trace_meta,
    iter_chapter_refs,
    iter_rule_codes,
    match_rule_trace,
)

TABLE = """表11 业务规则清单

| 编号 | 规则内容 | 关联章节 |
| --- | --- | --- |
| R-01 | 编制满特批需集团审批 | 第4章 4.3 |
| R-02 | 员工编号创建后不可修改 | 4.1 |
| E-03 | 审批超时自动驳回 | 表A.1 |
"""


def test_iter_rule_codes_basic():
    assert iter_rule_codes("规则 R-01、R－02 与 E-03，另见 S-4") == ["R-01", "R-02", "E-03", "S-4"]


def test_iter_rule_codes_no_false_positive_on_word_prefix():
    # PR-01 / AR01 不应命中 R-01
    assert "R-01" not in iter_rule_codes("编号 PR-01，AR01 详见附录")


def test_iter_chapter_refs():
    refs = iter_chapter_refs("见第10章 2.4.1 节与 表A.1")
    assert "第10章" in refs and "2.4.1" in refs and "表A.1" in refs


def test_match_rule_trace_maps_code_and_section():
    rules = [SimpleNamespace(name="编制满特批需集团审批")]
    matched = match_rule_trace(TABLE, rules)
    assert matched["编制满特批需集团审批"]["code"] == "R-01"
    assert "第4章" in matched["编制满特批需集团审批"]["section_ref"]


def test_match_rule_trace_paraphrase_substring():
    # LLM 轻微改写规则名（名称包含单元格文本）也能匹配
    rules = [SimpleNamespace(name="规则：员工编号创建后不可修改")]
    matched = match_rule_trace(TABLE, rules)
    assert matched["规则：员工编号创建后不可修改"]["code"] == "R-02"


def test_match_rule_trace_fuzzy_insertion():
    # 单元格中间插入词（创建员工账号 vs 创建账号）：二元组重叠兜底命中
    rules = [SimpleNamespace(name="审批通过后才能创建账号")]
    matched = match_rule_trace(TABLE2, rules)
    assert matched["审批通过后才能创建账号"]["code"] == "R-01"


TABLE2 = """| 编号 | 规则内容 | 关联章节 |
| --- | --- | --- |
| R-01 | 审批通过后才能创建员工账号 | 第2章 2.4 |
"""


def test_match_rule_trace_no_match():
    rules = [SimpleNamespace(name="不存在的规则")]
    assert match_rule_trace(TABLE, rules) == {}


def test_build_trace_meta_shape():
    rules = [SimpleNamespace(name="编制满特批需集团审批"), SimpleNamespace(name="不存在")]
    meta = build_trace_meta(TABLE, rules)
    assert "R-01" in meta["rule_codes"] and "E-03" in meta["rule_codes"]
    assert any("第4章" in section for section in meta["sections"])
    names = {item["name"] for item in meta["rule_trace"]}
    assert names == {"编制满特批需集团审批"}
    trace = meta["rule_trace"][0]
    assert trace["code"] == "R-01"


def test_build_trace_meta_empty_for_plain_text():
    assert build_trace_meta("这是一段没有任何编号的普通文本。", [SimpleNamespace(name="规则X")]) == {}
