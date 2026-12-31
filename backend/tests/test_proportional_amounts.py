"""带明确分位、分母、结果指标的比例计算。不把初始结果当作尾差分配。"""
from fractions import Fraction

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

DISCOUNT = "商品应分摊的抵扣额等于总抵扣额乘以商品金额再除以订单总金额，结果向下取整到分"
SUBSIDY = "单品补贴额（分）＝向下取整（补贴总额 × 单品实付金额 ÷ 订单实付总额）"
REBATE = "每件商品返利金额(分) = 向下取整(订单返利总额 * 该商品金额 / 订单总金额)"


@pytest.mark.parametrize(("raw", "target", "pool", "line", "total"), [
    (DISCOUNT, "抵扣额", "总抵扣额", "商品金额", "订单总金额"),
    (SUBSIDY, "补贴额", "补贴总额", "单品实付金额", "订单实付总额"),
    (REBATE, "返利金额", "订单返利总额", "该商品金额", "订单总金额"),
    ("每个单品应分摊的减免金额等于减免总额乘以单品实付金额除以订单实付总额，向下取整至分",
     "减免金额", "减免总额", "单品实付金额", "订单实付总额"),
])
def test_amounts_use_the_named_pool_and_same_basis_divisor(raw, target, pool, line, total):
    differences = set()
    distinguish = False
    for row in items(raw):
        d = row.data
        assert row.basis == raw and d["演练单位"] == "分"
        assert sum(d[line]) == d[total] > d[pool] > 0 and len(set(d[line])) > 1
        exact = [Fraction(d[pool] * n, d[total]) for n in d[line]]
        assert d["逐件取整结果"] == [int(x) for x in exact]
        distinguish |= any(x % 1 > Fraction(1, 2) for x in exact)
        differences.add(d[pool] - sum(d["逐件取整结果"]))
        assert target in row.outcome and "向下取整" in row.outcome
        assert all(f"{n} 分" in row.outcome for n in d["逐件取整结果"])
        assert all(x in str(row.steps) for x in (line, pool, total, "回查"))
        assert not any(x in row.outcome for x in ("尾差计入", "编码最小", "按原价", "最大商品", "四舍五入"))
        if d[pool] != sum(d["逐件取整结果"]):
            assert "尾差" in row.question
    assert distinguish and 0 in differences and max(differences) > 0


@pytest.mark.parametrize("raw", [
    SUBSIDY.replace("（分）", ""), SUBSIDY.replace("分", "元"), SUBSIDY.replace("补贴总额", "返利总额"),
    SUBSIDY.replace("实付总额", "总金额"), SUBSIDY.replace("实付金额", "原价"),
    SUBSIDY.replace("订单实付总额", "订单实付总额 + 1"), SUBSIDY.replace("×", "+"),
    SUBSIDY.replace("补贴总额", "未知变量"), SUBSIDY.replace("订单实付总额", "0"),
    DISCOUNT.replace("到分", "到元"), DISCOUNT.replace("乘以", "加上"),
    DISCOUNT.replace("订单总金额", "全部客户金额"), DISCOUNT.replace("商品金额", "商品数量"),
    "不再使用" + DISCOUNT, DISCOUNT + "，只适用于新人", "若使用积分，" + SUBSIDY, SUBSIDY + "，差额规则见附件",
])
def test_incomplete_or_mixed_expression_cannot_borrow_a_formula(raw):
    assert not structured_plan(raw, raw).items
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]
    assert not review_source(raw).eligible


@pytest.mark.parametrize("marker", ["示例：", "旧版：", "下期才实现：", "本期不做：", "待确认："])
def test_only_in_scope_formulas_create_drafts(marker):
    assert not review_source(marker + SUBSIDY + "。").eligible


@pytest.mark.parametrize("raw", [SUBSIDY, DISCOUNT])
@pytest.mark.parametrize("direction", ["向上取整", "四舍五入"])
def test_rounding_conflict_is_detected_before_building_examples(raw, direction):
    other = raw.replace("向下取整", direction)
    for a, b in ((raw, other), (other, raw)):
        report = review_source(a + "。\n" + b + "。")
        assert report.conflicts and not report.eligible and set(report.pending) == {a, b}
    assert not review_source(other).eligible


def test_distinct_rounding_bases_for_same_pool_need_a_decision():
    other = SUBSIDY.replace("实付金额", "金额").replace("实付总额", "总金额")
    assert review_source(SUBSIDY + "。\n" + other + "。").conflicts


def test_no_generated_amounts_replacing_source_in_export_or_review(api):
    assert_delivered(api, [DISCOUNT, SUBSIDY, REBATE])
