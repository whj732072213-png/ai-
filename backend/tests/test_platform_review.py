"""整合走查。准备单中的建议须与实际可核验的规则一致。"""
from decimal import Decimal

import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


QUANTITY = "出库数量必须是 1 到 50 之间的整数，含首尾；否则禁止提交"
GUESTS = "预订人数须为2至8的整数（含两端），否则不得保存"


def test_closed_integer_bounds_reach_review_and_worksheet(api):
    assert_delivered(api, [QUANTITY, GUESTS])


@pytest.mark.parametrize("raw,field,lo,hi,action", [
    (QUANTITY, "出库数量", 1, 50, "提交"),
    (GUESTS, "预订人数", 2, 8, "保存"),
    ("每页条数必须为 10 至 11 的整数，包含上下限，否则不允许保存", "每页条数", 10, 11, "保存"),
    ("申请份数必须是０到３之间的整数（含首尾）；否则禁止提交", "申请份数", 0, 3, "提交"),
])
def test_each_bound_fraction_and_outside_value_has_own_verdict(raw, field, lo, hi, action):
    rows = items(raw)
    values = {Decimal(str(row.data["输入"])) for row in rows}
    assert len(rows) == len(values)
    assert {lo-1, lo, hi, hi+1} <= values
    assert any(lo < n < hi and n % 1 for n in values)
    if hi-lo > 1:
        assert any(lo < n < hi and not n % 1 for n in values)
    for row in rows:
        value = Decimal(str(row.data["输入"]))
        assert row.basis == raw and row.data["核对项"] == field
        if lo <= value <= hi and not value % 1:
            assert "满足" in row.outcome and "其他条件" in row.outcome
            assert "成功" not in row.outcome and "禁止" not in row.outcome
        else:
            assert "禁止" + action in row.outcome
            assert "允许" not in row.outcome


@pytest.mark.parametrize("change", [
    ("1 到 50", "50 到 1"), ("1 到 50", "1 到 5 0"), ("1 到 50", "1.1 到 50"),
    ("含首尾", "不含首尾"), ("，含首尾", ""), ("整数", "小数"),
    ("出库数量", "假设出库数量"), ("出库数量", "原来出库数量"),
    ("禁止提交", "允许提交"), ("禁止提交", "禁止提交，管理员除外"),
    ("否则禁止提交", "否则是否禁止提交待确认"),
])
def test_unclear_or_changed_integer_constraints_cannot_use_closed_rule(change):
    raw = QUANTITY.replace(*change)
    view = preview_text(raw, False, with_actions=True)["action_preview"]
    assert not any("区间下限" in row["data"] for row in view["rows"])
    assert not view["planned"]


@pytest.mark.parametrize("prefix", ["本期不做：", "下一期才支持的功能如下：\n", "本版本明确排除以下能力："])
def test_excluded_integer_rule_never_becomes_a_check(prefix):
    view = preview_text(prefix + QUANTITY + "。", False, with_actions=True)["action_preview"]
    assert not view["eligible"] and not view["rows"]


@pytest.mark.parametrize("heading", ["下一期才支持的功能如下：", "下个版本才实现的需求：", "仅在下期开放的功能："])
@pytest.mark.parametrize("bullet", ["", "1. ", "- "])
def test_next_release_list_cannot_supply_checks_for_current_release(heading, bullet):
    future = "申请金额大于500元需经理审批"
    active = "预订人数须为2至8的整数（含两端），否则不得保存"
    raw = f"{heading}\r\n{bullet}{future}。\r\n\r\n本期要求：\r\n{active}。"
    draft = preview_text(raw, False, with_actions=True)
    assert review_source(raw).eligible == [active]
    assert any(future in q for q in draft["analysis"]["excluded"])
    assert {item["basis"] for item in draft["action_preview"]["rows"]} == {active}
    assert not assess_expectation(raw, future, future)["eligible"]
    assert assess_expectation(raw, active, active)["eligible"]


def test_incompatible_intervals_do_not_license_a_verdict():
    other = QUANTITY.replace("50", "20")
    assert not assess_expectation(QUANTITY, QUANTITY, other)["eligible"]
    combined = QUANTITY + "。" + other + "。"
    assert not review_source(combined).eligible
    assert not preview_text(combined, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize("raw", [
    "申请金额大于300元需经财务审核。",
    "申请金额大于500元需经理审批。",
    "报销金额超过500元时需经理审批，否则无需经理审批。",
    "申请金额不超过 200 元时自动通过，超过 200 元时必须由主管审批。",
    "差旅金额超过800元时需主管审核。\n否则无需主管审核。",
])
def test_approval_draft_does_not_invent_accounting_work(raw):
    draft = preview_text(raw, False, with_actions=True)
    assert draft["action_preview"]["planned"] >= 3
    lines = [s["expected"] for s in draft["sheet"]["scenarios"]]
    assert any("审批" in s or "审核" in s for s in lines)
    assert not any(token in " ".join(lines) for token in ("应收", "余额", "逐笔明细"))
