"""只复核写明的商品权重与取整，尾差、金额单位、缺少的公式不能从样本反推。"""
from fractions import Fraction

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.calculation_rules import unclear_calculation
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_allocation import REMAINDER, TOTAL, VALIDATE
from tests.test_design_text_contracts import items
from tests.test_preparation import api

SHARE = ("2. 按各商品实付金额占订单商品总额的比例，计算每个商品应分摊的优惠："
         "分摊值 ＝ 向下取整（D × 该商品金额 ÷ 商品总额）")
ALT = "按每件商品金额占商品总额的比例计算各商品的优惠分摊金额，分摊金额 = 向下取整(T * 本商品金额 / 订单商品总额)"
SHORT = "商品优惠分摊值=向下取整(订单总优惠金额×该商品实付金额÷商品总额)"


@pytest.mark.parametrize("raw,symbol", [
    (SHARE, "D"), (ALT, "T"), (SHORT, "订单总优惠金额"),
    ("3、" + SHORT.replace("订单总优惠金额", "X").replace("实付", ""), "X"),
    ("商品优惠分摊金额 = 向下取整(总优惠 * 单件商品金额 / 商品总额)", "总优惠"),
])
def test_recalculate_each_share_with_no_assumed_unit_or_residual_recipient(raw, symbol):
    assert not unclear_calculation(raw)
    checks = items(raw)
    totals = set()
    distinguish = False
    for r in checks:
        assert not r.exploratory
        data = r.data
        prices, total, discount = data["商品金额"], data["商品总额"], data[symbol]
        assert len(set(prices)) > 1 and total == sum(prices) > discount > 0
        assert all(isinstance(n, int) and n > 0 for n in prices)
        exact = [Fraction(discount * n, total) for n in prices]
        assert data["初分摊值"] == [int(x) for x in exact]
        totals.add(discount - sum(data["初分摊值"]))
        distinguish |= any(x % 1 > Fraction(1, 2) for x in exact)
        assert all(str(n) in r.outcome for n in data["初分摊值"])
        assert "向下取整" in r.outcome and "初分摊" in r.outcome
        assert symbol in str(r.steps) and "回查" in str(r.steps)
        assert "元" not in r.outcome and "单位为分" not in str(r) and "金额分" not in str(data)
        assert not any(s in r.outcome for s in ("尾差计入", "编码最小", "最大商品", "四舍五入", "阻断"))
    assert distinguish and 0 in totals and max(totals) > 0
    assert any("单位" in r.question and "尾差" in r.question for r in checks)


@pytest.mark.parametrize("raw", [
    SHARE.replace("向下取整", "向上取整"), SHARE.replace("向下取整", "四舍五入"),
    SHARE.replace("向下取整", ""), SHARE.replace("÷ 商品总额", "÷ 商品数量"),
    SHARE.replace("该商品金额 ÷ 商品总额", "商品总额 ÷ 该商品金额"),
    SHARE.replace("÷ 商品总额", "÷ 0"), SHARE.replace("该商品金额", "该商品原价"),
    SHARE.replace(" × ", " + "), SHARE.replace("÷ 商品总额", "÷ 商品总额 + 1"),
    SHORT.replace("订单总优惠金额", "X*Y"), SHORT.replace("实付金额", "件数"),
    "如果使用特价券，" + SHORT, "示例：" + SHORT, "本期不做：" + SHARE,
    "旧版：" + SHARE, "不再使用" + SHORT, SHARE + "，但仅限会员", SHORT + "，暂定",
    "优惠分摊的基数和公式待确认", "优惠金额按商品价格比例计算", "按比例分摊优惠，尾差处理见附表",
    "优惠分摊公式：D×商品金额÷商品总额", "按以下公式分摊优惠：分摊金额 = D × 单价 ÷ 数量",
])
def test_no_invented_inputs_or_rule_when_operation_or_direction_is_unsupported(raw):
    assert not any("初分摊值" in r.data for r in structured_plan(raw, raw).items)
    assert not assess_expectation(SHARE, SHARE, raw)["eligible"]
    if any(x in raw for x in ("=", "＝")):
        assert not review_source(raw).eligible


@pytest.mark.parametrize("second", [
    SHARE.replace("D", "T"), SHARE.replace("向下取整", "向上取整"), SHARE.replace("向下取整", "四舍五入"),
    TOTAL.replace(" D", " T"), VALIDATE.replace(" D", " T"),
])
def test_different_discount_symbol_or_rounding_must_be_resolved_first(second):
    assert second != SHARE
    report = review_source(SHARE + "。\n" + second + "。")
    assert report.conflicts and not report.eligible


def test_duplicate_formula_needs_unique_evidence_without_inventing_a_conflict():
    report = review_source(SHARE + "。\n" + SHARE + "。")
    assert not report.eligible and report.pending == [SHARE, SHARE] and not report.conflicts


@pytest.mark.parametrize("raw", [SHARE, ALT, SHORT])
def test_share_preview_official_and_sheet_match_without_losing_original_operators(api, raw):
    assert_delivered(api, (raw,))


def test_surrounding_amount_and_tail_rules_can_still_be_delivered(api):
    assert_delivered(api, (TOTAL, SHARE, REMAINDER, VALIDATE))
