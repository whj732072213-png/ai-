"""可从演练输入独立复算逐项金额。尾差和零基数不自动套用任何产品结论。"""
from fractions import Fraction

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.calculation_rules import amount_ratio
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

CREDIT = "商品应分摊的抵扣额等于总抵扣额乘以商品金额再除以订单总金额，结果向下取整到分"
SUBSIDY = "单品补贴额（分）＝向下取整（补贴总额 × 单品实付金额 ÷ 订单实付总额）"
REBATE = "每件商品的返利金额 = 订单总返利金额 * 本商品金额 / 订单总额，向下取整至分"
PAID = "每个商品分摊的补贴金额(分) = 向下取整(总补贴金额 * 该商品实付金额 / 订单实付金额)"


@pytest.mark.parametrize("raw,metric,paid", [
    (CREDIT, "抵扣", False), (SUBSIDY, "补贴", True), (REBATE, "返利", False), (PAID, "补贴", True),
    ("单件商品补贴额（元）= 补贴总额 × 单件商品金额 ÷ 订单总金额，结果向下取整至分", "补贴", False),
    ("商品优惠分摊金额等于总优惠金额乘商品金额除以订单总金额，计算结果向下取整到分", "优惠", False),
])
def test_fractional_cents_and_zero_are_checked_per_item_before_residual(raw, metric, paid):
    rows = items(raw)
    ratio = amount_ratio(raw)
    assert ratio and ratio.supported
    exact, fractional, tiny = False, False, False
    for r in rows:
        d = r.data
        assert metric in r.title
        assert ("实付" in r.setup) == paid
        assert "尾差" in str(r.steps) and "回查" in str(r.steps)
        if r.exploratory:
            continue
        weights, total, pool = d[ratio.item], d[ratio.denominator], d[ratio.pool]
        assert total == sum(weights) and total > pool > 0
        assert len(set(weights)) > 1
        values = [Fraction(n * pool, total) for n in weights]
        shares = [int(v) for v in values]
        assert d["逐件取整结果"] == shares and d["尾差分"] == pool - sum(shares)
        assert all(f"{n} 分" in r.outcome for n in shares)
        assert "向下取整" in r.outcome and "元" in r.outcome and metric in r.outcome
        assert f"{sum(shares)//100}.{sum(shares)%100:02d} 元" in r.outcome
        assert not any(x in r.outcome for x in ("最大", "最小", "成功", "失败", "四舍五入"))
        exact |= all(v.denominator == 1 for v in values)
        fractional |= any(v % 1 > Fraction(1, 2) for v in values)
        tiny |= 0 in shares
    assert exact and fractional and tiny
    assert any("尾差" in r.question for r in rows)
    assert any("为 0" in r.question and "不代入公式、不判对错" in r.question for r in rows)
    assert not any("分母为零" in r.outcome for r in rows)
    panel = preview_text(raw, False, with_actions=True)
    assert any("尾差" in r["question"] for r in panel["sheet"]["questions"])
    assert any("取整" in s["expected"] for s in panel["sheet"]["scenarios"])


@pytest.mark.parametrize("wrong", [
    CREDIT.replace("总抵扣额", "总优惠额"), CREDIT.replace("分摊", "不分摊"),
    CREDIT.replace("到分", "到角"), CREDIT.replace("到分", "到元"), CREDIT.replace("到分", ""),
    CREDIT.replace("商品金额", "商品实付金额"), CREDIT.replace("订单总金额", "订单实付总额"),
    CREDIT.replace("乘以", "加上"), CREDIT.replace("乘以商品金额再除以订单总金额", "乘以订单总金额再除以商品金额"),
    SUBSIDY.replace("实付总额", "总额"), SUBSIDY.replace("额（分）", "额（元）"),
    SUBSIDY.replace("向下", "向上"), SUBSIDY.replace("向下取整", "四舍五入"),
    SUBSIDY.replace("÷", "×"), SUBSIDY.replace("单品实付金额", "单品数量"),
    SUBSIDY.replace("补贴总额", "补贴总额（元）"), SUBSIDY.replace("订单实付总额", "订单实付总额+1"),
    "本次不实施：" + CREDIT, "仅限新客，" + CREDIT, "示例：" + SUBSIDY,
    CREDIT + "，但仅限会员", SUBSIDY + "，结果保留到元", "不再执行" + CREDIT,
])
def test_wrong_operation_unit_or_basis_never_gets_the_original_verdict(wrong):
    assert not any(r.outcome for r in structured_plan(wrong, wrong).items)
    assert not assess_expectation(SUBSIDY if "补贴" in wrong else CREDIT, SUBSIDY if "补贴" in wrong else CREDIT, wrong)["eligible"]
    assert not preview_text(wrong, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize("raw,other", [
    (CREDIT, CREDIT.replace("向下", "向上")), (SUBSIDY, SUBSIDY.replace("向下取整", "四舍五入")),
    (PAID, PAID.replace("实付金额 / 订单实付金额", "金额 / 订单总额")),
])
def test_disagreeing_direction_or_weight_requires_review(raw, other):
    review = review_source(raw + "。\n" + other + "。")
    assert review.conflicts and not review.eligible


def test_independent_amount_and_salary_rounding_do_not_cancel_each_other():
    wage = "日工资＝应发工资÷21.75，四舍五入保留两位小数"
    state = review_source("。\n".join((CREDIT, SUBSIDY, wage)) + "。")
    assert not state.conflicts and state.eligible == [CREDIT, SUBSIDY, wage]


def test_share_delivery_stays_aligned_with_the_exact_source_and_sheet(api):
    assert_delivered(api, (CREDIT, SUBSIDY, REBATE))


@pytest.mark.parametrize("raw", [
    "每个商品分摊的折扣额为商品金额乘以总折扣额，再除以订单金额；结果向下取整至分",
    "单品的补贴（分）= 向下取整（单品实付金额 * 订单补贴总额 / 订单实付总金额）",
    "本商品返利额为本商品金额 × 总返利额 ÷ 订单总额，向下取整到分",
])
def test_product_order_punctuation_and_paid_control(raw):
    rows = items(raw)
    ratio = amount_ratio(raw)
    assert ratio and ratio.supported
    claims = [r for r in rows if r.outcome]
    assert len(claims) >= 3
    if "实付" in raw:
        for row in claims:
            data = row.data
            listed = data["对照原价分"]
            assert all(n >= paid for n, paid in zip(listed, data[ratio.item], strict=True))
            assert "原价" in str(row.steps)
            assert data["逐件取整结果"] != [n * data[ratio.pool] // sum(listed) for n in listed]
    questions = {r.question for r in claims if r.question}
    assert len(questions) == 2 and any("尾差" in q for q in questions) and any("分母为零" in q for q in questions)


@pytest.mark.parametrize("raw,other", [
    (CREDIT, CREDIT.replace("到分", "到元")), (SUBSIDY, SUBSIDY.replace("额（分）", "额（元）")),
    (CREDIT, CREDIT.replace("到分", "到角")),
])
def test_two_incompatible_units_block_both_instead_of_approving_one(raw, other):
    state = review_source(raw + "。\n" + other + "。")
    assert state.conflicts and not state.eligible


@pytest.mark.parametrize("wrong", [
    "商品抵扣额等于商品金额×订单总金额÷总抵扣额，向下取整到分",
    "商品优惠额等于本商品金额除以总优惠金额乘订单金额，向下取整至分",
    "单品返利（分）= 向下取整（单品实付金额 × 补贴总额 ÷ 订单实付总额）",
    "每件商品补贴额（分）为向下取整（补贴总额 × 商品实付金额 ÷ 订单总额）",
    "单品补贴额（分）= 向下取整（补贴总额 × 单品金额 ÷ 订单总额）+ 1",
    "原先单品返利额等于返利总额 × 商品金额 ÷ 订单金额，向下取整到分",
    "单品补贴金额（分）= 向下取整（补贴总额 × 单品金额 ÷ 订单总额）；仅适用于特价品",
])
def test_independent_operand_scope_and_direction_mutations(wrong):
    assert not preview_text(wrong, False, with_actions=True)["action_preview"]["planned"]
