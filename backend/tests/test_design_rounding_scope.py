"""相同的取整维度在有无引导语时都要先消歧。不得让其他指标或非目标参与。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.test_design_guidance import prepare, progress
from tests.test_design_initial_shares import SHARE
from tests.test_preparation import api

A = "优惠分摊值=向下取整({}*该商品金额/商品总额)"
B = "优惠分摊值＝向下取整（{} × 该商品金额 ÷ 商品总额）"
PAY = "日工资＝应发工资÷21.75，四舍五入保留两位小数"


@pytest.mark.parametrize("template", [A, B])
@pytest.mark.parametrize("base", ["总优惠金额", "D"])
@pytest.mark.parametrize("direction", ["向上取整", "四舍五入"])
@pytest.mark.parametrize("front", [True, False])
def test_short_formula_conflicts_even_when_other_direction_is_not_automated(template, base, direction, front):
    raw = template.format(base)
    other = raw.replace("向下取整", direction)
    left, right = (raw, other) if front else (other, raw)
    text = left + "。\n" + right + "。"
    state = review_source(text)
    assert state.conflicts and not state.eligible and set(state.pending) == {raw, other}
    view = preview_text(text, False, with_actions=True)
    assert not view["action_preview"]["planned"] and not view["action_preview"]["rows"]
    assert "冲突" in str(view["sheet"]["questions"])
    assert review_source(raw).eligible == [raw]
    assert review_source(other).pending == [other]


@pytest.mark.parametrize("raw", [SHARE, A.format("D"), B.format("订单总优惠金额")])
def test_distinct_business_quantities_can_choose_different_precisions(raw):
    r = review_source(raw + "。\n" + PAY + "。")
    assert not r.conflicts and r.eligible == [raw, PAY]


@pytest.mark.parametrize("prefix", ["示例：", "本次排除以下能力：", "旧版：", "待确认："])
def test_non_targets_never_vote_in_a_rounding_conflict(prefix):
    raw = A.format("D")
    other = B.format("D").replace("向下取整", "四舍五入")
    state = review_source(prefix + other + "。\n\n" + raw + "。")
    assert not state.conflicts and state.eligible == [raw]


@pytest.mark.parametrize("unknown", ["X+Y", "D1", "0", "未知变量", "D-D"])
def test_unknown_operand_does_not_gain_review_rights(unknown):
    raw = A.format(unknown)
    assert not review_source(raw).eligible
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize("join", ["；", ";\r\n", "。\n", "；\n"])
@pytest.mark.parametrize("operand", ["D", "X+Y", "未知变量"])
def test_opaque_operand_still_exposes_the_conflicting_rounding_directive(join, operand):
    first = A.format("D")
    second = B.format(operand).replace("向下取整", "四舍五入")
    text = first + join + second
    r = review_source(text)
    assert r.conflicts and not r.eligible
    assert not preview_text(text, False, with_actions=True)["action_preview"]["planned"]


def test_one_unrelated_rule_survives_the_mixed_length_conflict_through_delivery(api):
    other = B.format("D").replace("向下取整", "四舍五入")
    text = f"{SHARE}。\n{other}。\n{PAY}。"
    view = preview_text(text, False, with_actions=True)
    assert {r["basis"] for r in view["action_preview"]["rows"]} == {PAY}
    rid, points, ids = prepare(api, text)
    assert len(points) == 1 and ids
    cov = progress(api[0], rid)["source_coverage"]
    assert cov["eligible"] == 1 and cov["pending"] == 2 and cov["conflicts"]
    assert {r["basis"] for r in cov["checks"]["rows"]} == {PAY}
