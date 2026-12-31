"""币种范围、部分退款、尾差补偿需要独立核对，不能从支持范围推出交易成功。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

PAY = "本期仅支持日元支付"
REF = "部分退款时，商品对应的优惠金额按第 7.12.3 条规则同步扣减，不向用户退还优惠部分"
DIST = "返利分摊采用按比例分摊加尾差补偿的方式，具体规则如下"


@pytest.mark.parametrize("raw,unit,scope", [
    (PAY, "日元", "支付"), ("退款仅支持港币", "港币", "退款"),
    ("跨境支付与多币种结算，本期仅支持人民币", "人民币", "跨境"),
    ("本次结算仅支持欧元", "欧元", "结算"),
])
def test_compare_currency_on_one_operation_without_promising_settlement(raw, unit, scope):
    rows = items(raw)
    check = next(r for r in rows if r.outcome)
    assert check.data["范围内"] == unit and check.data["范围外"] != unit
    assert "同一" in "".join(check.steps) and scope in str(check)
    assert "范围外" in check.outcome and unit in check.outcome
    assert not any(term in check.outcome for term in ("成功", "拒绝", "报错", "汇率"))
    if "跨境" in raw:
        assert any(r.exploratory and all(k in r.question for k in ("跨境", "结算")) for r in rows)


@pytest.mark.parametrize("raw,tail", [
    ("退款仅支持欧元", "汇率计算另行确认"), ("本期仅支持美元支付", "换汇规则待确认"),
    ("本期仅支持人民币支付", "外币换算规则另行评审"),
])
def test_a_missing_exchange_policy_stays_out_of_the_verdict(raw, tail):
    result = review_source(raw+"，"+tail+"。")
    assert result.eligible == [raw] and tail in result.pending
    assert all("汇率" not in r.outcome for r in items(raw))


@pytest.mark.parametrize("ref", ["2", "12.4", "39.8.12"])
def test_item_offer_reduces_alongside_partial_refund_but_not_refunded_to_buyer(ref):
    rows = items(REF.replace("7.12.3", ref))
    r = next(row for row in rows if row.outcome)
    assert r.data["所退商品"] != r.data["对照商品"]
    assert r.data["实付分"] > 0 and r.data["已知优惠分"] > 0
    assert "扣减" in r.outcome and "不" in r.outcome and "优惠" in r.outcome
    assert "流水" in "".join(r.steps)
    assert any(row.exploratory and "第 "+ref+" 条" in row.question for row in rows)
    assert not any(term in r.outcome for term in ("优惠券", "四舍五入", "全额退款"))


@pytest.mark.parametrize("text", [DIST, "优惠分摊采用比例分摊加尾差补偿的方式，具体规则如下",
                                   "订单按季度分摊返利，采用按比例分摊加尾差补偿的方式，具体规则如下"])
def test_positive_residual_in_controlled_sample_does_not_define_recipient(text):
    rows = items(text)
    case = next(r for r in rows if r.outcome)
    before, total = case.data["已核准初分摊分"], case.data["应分摊总额分"]
    assert len(before) >= 2 and total > sum(before)
    assert case.data["补偿前差额分"] == total-sum(before)
    assert str(total) in case.outcome and "合计" in case.outcome
    assert all(x not in case.outcome for x in ("最大", "最小", "向下", "四舍五入", "最后一项"))
    assert any(r.exploratory and all(k in r.question for k in ("基数", "精度", "尾差")) for r in rows)


@pytest.mark.parametrize("left,right", [
    (PAY, "本期仅支持人民币支付"), (REF, REF.replace("7.12.3", "7.12.4")),
])
def test_inconsistent_currency_or_reference_requires_review(left, right):
    assert not review_source(left+"。"+right+"。").eligible


@pytest.mark.parametrize("raw", [PAY, REF, DIST])
def test_historical_planned_and_uncertain_phrases_do_not_turn_into_checks(raw):
    for prefix in ("下一期才支持的功能如下：\n1. ", "现状：", "以下功能不在本次交付范围内：\n"):
        assert not review_source(prefix+raw+"。").eligible
    assert not review_source(raw+"，是否实施待定？").eligible
    assert not any(r.outcome for r in structured_plan("建议"+raw, "建议"+raw).items)


def test_missing_or_ambiguous_scope_is_not_extended_to_new_actions():
    assert not review_source("当前仅支持美元支付，换汇规则待确认。").eligible
    for raw in ("支付仅支持人民币退款", REF.replace("7.12.3","7. 1 2.3"),
                REF.replace("不向", "向"), DIST.replace("尾差补偿", "不补偿尾差"),
                "本期仅支持欧元支付，是否需要严格限制币种尚未确定"):
        assert not any(r.outcome for r in structured_plan(raw, raw).items)


def test_money_checks_and_reference_questions_round_trip(api):
    assert_delivered(api, [PAY, REF, DIST])
