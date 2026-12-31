"""条件分支须由原文完整授权。以独立算式验证输入、单项条件、组合及命中后的业务判定。"""
from datetime import datetime
from decimal import Decimal
from itertools import product, permutations

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

CONDITIONS = ("退款金额不超过 500 元", "订单支付成功超过 24 小时", "用户无异常退款记录")
THEN = "三项同时满足时自动通过，直接进入退款中状态"
OTHERWISE = "不满足时进入待审核状态等待人工处理"
REFUND = "退款请求提交后先执行自动审核规则：" + "、".join(CONDITIONS) + THEN + "；" + OTHERWISE
COST = "报销金额超过500元时需部门经理审批，否则无需部门经理审批"
SUPPLY = "发货数量不少于5件且库存充足时允许发货，否则禁止发货"
OR = "当订单金额低于50元或用户为会员时，允许提交，否则不允许提交"
LIST = "金额超过 500 元且申请人不在白名单时，需经理审批；否则自动通过"
PENDING = "如果退款金额大于300元，进入待审核状态"


@pytest.mark.parametrize("clauses", [(REFUND,), (COST, SUPPLY, OR), (LIST,), (PENDING,)])
def test_declared_decisions_match_preview_review_coverage_and_worksheet(api, clauses):
    assert_delivered(api, clauses)


@pytest.mark.parametrize("parts", list(permutations(CONDITIONS)))
def test_automatic_review_checks_all_combinations_and_both_boundaries(parts):
    text = REFUND.replace("、".join(CONDITIONS), "、".join(parts))
    checks = items(text)
    states, amounts, ages = set(), set(), set()
    for row in checks:
        d = row.data
        value = Decimal(d["输入值"]["退款金额"])
        duration = datetime.fromisoformat(d["判定时间"]) - datetime.fromisoformat(d["事件时间"]["订单支付成功"])
        seconds = int(duration.total_seconds())
        missing = not d["输入值"]["用户有异常退款记录"]
        vector = value <= 500, seconds > 86400, missing
        assert not row.exploratory and d["命中条件"] is all(vector)
        assert row.basis == text and "退款" in row.title and "回查" in str(row.steps)
        assert "自动审核" in str(row.steps)
        assert str(value) in str(row.steps) and "异常退款记录" in str(row.steps)
        assert ("自动通过" in row.outcome and "退款中" in row.outcome) == all(vector)
        assert ("待审核" in row.outcome and "人工" in row.outcome) == (not all(vector))
        assert not any(word in row.outcome for word in ("退款到账", "自动打款", "退款成功", "拒绝退款"))
        states.add(vector)
        if vector[1] and vector[2]:
            amounts.add(value)
        if value == 500 and missing:
            ages.add(seconds)
    assert states == set(product([True, False], repeat=3))
    assert amounts >= {Decimal("499.99"), Decimal("500.00"), Decimal("500.01")}
    assert ages >= {86400 - 60, 86400, 86400 + 60}


@pytest.mark.parametrize("op,other,limit", [
    ("小于", "不少于", "320.25"), ("大于", "不超过", "1000"),
    ("低于", "达到", "40"), ("≤", "高于", "599.80"),
])
def test_both_directions_are_calculated_from_the_actual_numbers(op, other, limit):
    raw = f"采购金额{op}{limit}元时由财务主管复核，{other}{limit}元自动通过"
    rows = items(raw)
    n = Decimal(limit)
    assert {Decimal(r.data["输入值"]["采购金额"]) for r in rows} == {n, n-Decimal(".01"), n+Decimal(".01")}
    for row in rows:
        d = row.data
        v = Decimal(d["输入值"]["采购金额"])
        positive = {"小于": v < n, "大于": v > n, "低于": v < n, "≤": v <= n}[op]
        assert d["命中条件"] is positive
        assert ("财务主管复核" in row.outcome) == positive
        assert ("自动通过" in row.outcome) != positive
        assert "回查" in str(row.steps) and "财务主管" in str(row.steps)


@pytest.mark.parametrize("raw,field,flag,is_any,negative", [
    (SUPPLY, "发货数量", "库存充足", False, "禁止发货"),
    (OR, "订单金额", "用户为会员", True, "不允许提交"),
    (LIST, "金额", "申请人在白名单", False, "自动通过"),
])
def test_any_all_and_negative_membership_are_not_interchangeable(raw, field, flag, is_any, negative):
    states = set()
    for r in items(raw):
        d = r.data["输入值"]
        number, enabled = Decimal(d[field]), d[flag]
        assert type(enabled) is bool
        first, second = {
            "发货数量": (number >= 5, enabled), "订单金额": (number < 50, enabled), "金额": (number > 500, not enabled),
        }[field]
        states.add((first, second))
        match = any((first, second)) if is_any else all((first, second))
        assert r.data["命中条件"] is match and (negative in r.outcome) != match
        assert "回查" in str(r.steps) and flag in str(r.steps)
    assert states == set(product([False, True], repeat=2))


def test_unstated_side_is_an_open_question_without_inferred_permission():
    rows = items(PENDING)
    assert all(r.exploratory and "待审核" not in r.outcome for r in rows if not r.data["命中条件"])
    assert any("待审核" in r.outcome for r in rows if r.data["命中条件"])
    assert any(r.question and not r.outcome for r in rows)


@pytest.mark.parametrize("a,b", [
    (COST, COST.replace("超过", "不超过")),
    (COST, "报销金额超过500元时无需部门经理审批，否则需部门经理审批"),
    (COST, "报销金额超过500元时无需部门经理审批"),
    (COST, "报销金额不超过500元时需部门经理审批"),
    (REFUND, REFUND.replace("超过 24", "不少于 24")),
    (REFUND, REFUND.replace("用户无", "用户有")),
    (SUPPLY, SUPPLY.replace("且", "或")),
])
def test_incompatible_branches_require_a_decision_even_if_only_one_direction_changed(a, b):
    r = review_source(a + "。" + b + "。组织编码全局唯一。")
    assert r.conflicts and set(r.pending) == {a, b} and r.eligible == ["组织编码全局唯一"]
    assert not assess_expectation(a, a, b)["eligible"]
    assert not assess_expectation(a + "。" + b, a + "。" + b, a + "。" + b)["eligible"]


@pytest.mark.parametrize("raw", [
    COST.replace("500元", "500"), COST.replace("500元", "50 0元"), COST.replace("500元", "阈值"),
    COST.replace("否则", "满足时"), COST.replace("否则", "否则可能"),
    REFUND.replace("三项", "两项"), REFUND.replace("、用户无异常退款记录", ""),
    REFUND.replace(CONDITIONS[1], CONDITIONS[0]), REFUND.replace(" 24 小时", " 24 个单位"),
    REFUND.replace("用户无", "用户是否有"), LIST.replace("且", "或用户为会员且"),
    SUPPLY.replace("5件", "5.5件"), "仅当报销金额不超过500元时，可能自动通过",
    COST + "，紧急单除外", "例如：" + COST, "暂定" + REFUND, "下期计划：" + SUPPLY,
    "旧版" + COST, "不要求" + LIST, COST.replace("需部门经理", "不一定需要部门经理", 1),
])
def test_incomplete_lists_mixed_logic_and_exceptions_cannot_get_business_outcomes(raw):
    assert all("输入值" not in r.data for r in structured_plan(raw, raw).items)
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize("text", [
    COST.replace("500元", "500"), COST.replace("500元", "阈值"),
    REFUND.replace("三项", "四项"), REFUND.replace("、用户无异常退款记录", ""),
    REFUND.replace(CONDITIONS[1], CONDITIONS[0]), LIST.replace("且", "或用户为会员且"),
])
def test_known_gaps_do_not_produce_generic_drafts(text):
    result = review_source(text)
    assert not result.eligible and result.pending
    assert not assess_expectation(text, text, text)["eligible"]


def test_independent_actions_preserve_unambiguous_other_scopes(api):
    other = COST.replace("报销", "采购").replace("500", "600")
    assert_delivered(api, (COST, other, SUPPLY), separator="；\n")


@pytest.mark.parametrize("syntax,actor", [
    ("需经理", "经理"), ("需经办人", "经办人"), ("需经主管", "主管"), ("需经过经理", "经理"),
    ("须由经理", "经理"), ("需经由业务经理", "业务经理"), ("必须经经办人", "经办人"),
    ("需要经销商主管", "经销商主管"), ("需经营负责人", "经营负责人"),
])
@pytest.mark.parametrize("otherwise", ["", "，否则自动通过"])
def test_reviewer_name_is_not_a_preposition(syntax, actor, otherwise):
    raw = f"采购金额高于200元时{syntax}审批{otherwise}"
    rows = items(raw) if otherwise else structured_plan(raw, raw).items
    active = [r for r in rows if "审批" in r.outcome]
    assert active and all(actor + "审批" in r.outcome and actor in str(r.steps) for r in active)
    assert all(r.data.get("处理人", actor) == actor for r in rows)


@pytest.mark.parametrize("raw", [
    "报销金额不超过500元时无需部门经理审批，否则需部门经理审批",
    "报销金额低于500元时无需部门经理审批", "采购金额超过500元时无需部门经理审批",
    "报销金额超过500元时无需人事经理审批", "报销金额超过500元时无需部门经理复核",
])
def test_compatible_or_different_obligations_do_not_mask_each_other(raw):
    r = review_source(COST + "。" + raw)
    assert not r.conflicts and set(r.eligible) == {COST, raw}


def test_timing_and_boundary_are_both_readable_and_recomputable():
    rows = items(REFUND)
    assert any("24 小时 1 分钟" in r.title for r in rows)
    assert any("23 小时 59 分钟" in r.title for r in rows)
    assert all("退款请求" in str(r.steps) and "提交" in str(r.steps) for r in rows)
    assert not any("已到账" in str(r) for r in rows)
