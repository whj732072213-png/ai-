"""用变体、跨段冲突和隔离交付核对清单。未给预期的输入只能产生待确认项。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

ORDER = "申请页从上到下依次为费用类型、金额与收款账户三部分"
SERVICES = "结算模块依赖汇率服务、费率接口及账务服务，任一依赖不可用时进入降级状态，返回统一失败提示"
LANGUAGE = "纯中文、纯英文、中英混合3类文本均可生成摘要，摘要语言与原文主语言保持一致"
OUTPUT = "支持英文、中文和中英混合文本，暂不支持其他语种；摘要按纯文本返回，不包含富文本标记"
BOUND = "空文本、纯空格、15 字符、16 字符四类边界输入分别返回预期结果，模式传非法值时返回模式错误"


@pytest.mark.parametrize("sentence,names", [
    (ORDER, ["费用类型", "金额", "收款账户"]),
    ("支付页面由上至下为抬头、明细、合计、支付按钮4部分，交互细节如下", ["抬头", "明细", "合计", "支付按钮"]),
    ("列表页自上而下依次展示标题、日期、备注", ["标题", "日期", "备注"]),
])
def test_layout_matches_exact_list_and_order_without_inventing_controls(sentence, names):
    row, = items(sentence)
    assert row.data["展示顺序"] == names
    assert "上" in row.outcome and "下" in row.outcome
    assert " → ".join(names) in row.outcome
    assert "必填" not in row.outcome


def test_compare_the_failure_feedback_with_only_one_service_off_at_a_time():
    rows = items(SERVICES)
    deps = {"汇率服务", "费率接口", "账务服务"}
    assert {row.data["唯一不可用"] for row in rows} == deps
    for row in rows:
        assert set(row.data["其余可用"]) == deps - {row.data["唯一不可用"]}
        assert "降级" in row.outcome and "一致" in row.outcome
        assert "503" not in row.outcome and "重试" not in row.outcome


def test_only_the_documented_bad_parameter_has_a_verdict():
    rows = items(BOUND)
    decided = [r for r in rows if r.outcome]
    assert len(decided) == 1 and "模式错误" in decided[0].outcome
    assert "有效" in str(decided[0].data) and "仅" in "".join(decided[0].steps)
    unknown = [r for r in rows if r.exploratory]
    assert unknown and all(not r.outcome for r in unknown)
    assert all(k in str(unknown) for k in ("空文本", "纯空格", "15字符", "16字符"))
    assert len(items(BOUND.replace("15 字符、16 字符四", "29 字符三"))) >= 2


def test_mixed_language_and_unstated_ties_are_distinct():
    rows = items(LANGUAGE)
    for lang in ("中文", "英文"):
        assert any(lang in r.outcome and r.data["主语言"] == lang and "纯" in str(r) for r in rows)
        assert any(lang in r.outcome and r.data["主语言"] == lang and "混合" in r.title for r in rows)
    assert any(r.exploratory and "主语言" in r.question for r in rows)


def test_supported_inputs_raw_output_and_other_languages_have_separate_checks():
    rows = items(OUTPUT)
    for lang in ("中文", "英文", "中英混合"):
        assert any(r.data.get("语种") == lang and "支持" in r.outcome for r in rows)
    assert any("富文本" in r.outcome and "原始" in "".join(r.steps) for r in rows)
    assert any("范围外" in r.outcome and "报错" not in r.outcome for r in rows)


@pytest.mark.parametrize("raw", [
    ORDER.replace("三部分", "两部分"), ORDER.replace("金额", "收款账户"),
    ORDER.replace("金额", "可能展示金额"), ORDER.replace("金额", "不显示金额"),
    ORDER.replace("与", "或"), SERVICES.replace("费率接口", "汇率服务"),
    SERVICES.replace("任一", "所有"), LANGUAGE.replace("3类", "4类"),
    OUTPUT.replace("英文", "中文"), BOUND.replace("四类", "五类"),
    BOUND.replace("15 ", "16 "), BOUND.replace("15", "1 5"),
])
def test_incomplete_duplicate_and_conditional_lists_cannot_supply_an_assertion(raw):
    assert not any(row.outcome for row in structured_plan(raw, raw).items)


@pytest.mark.parametrize("raw", [ORDER, SERVICES, LANGUAGE, OUTPUT, BOUND])
def test_never_turns_a_proposal_or_current_state_into_a_test_obligation(raw):
    for prefix in ("现状：", "下个版本才上线的能力：\n- ", "不在范围内："):
        assert not review_source(prefix+raw+"。").eligible
    assert not review_source(raw+"，是否采用待确认？").eligible


def test_different_order_in_same_scope_needs_a_decision():
    other = ORDER.replace("费用类型、金额", "金额、费用类型")
    both = ORDER+"。\n"+other+"。"
    assert not review_source(both).eligible
    assert len(review_source(both.replace("申请页", "报销页", 1)).eligible) == 2


def test_list_examples_retain_source_and_open_questions_after_review(api):
    assert_delivered(api, [ORDER, SERVICES, LANGUAGE, OUTPUT, BOUND])
