"""优惠分摊检查独立复算。舍入前算法、引用条款及不可行输入不补作确定承诺。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


CENTS = "全链路金额以分为单位存储与计算，禁止使用浮点数参与金额运算"
TOTAL = "1. 计算订单总优惠金额，记为 D，单位为分"
REMAINDER = "3. 将各商品分摊值求和，与 D 的差额记为尾差，尾差全部计入订单中金额最大的商品；金额相同时计入商品编码最小者"
VALIDATE = "4. 分摊完成后校验各商品分摊值之和等于 D，不相等时记录告警日志并阻断流程，不得继续支付"
MINIMUM = "5. 单个商品分摊后的金额不得为负数，最低为 0 分"
EXCESS = "若向下取整导致某商品分摊值超过其金额，则该商品分摊值取其金额，超出部分按第 3 条重新分配到其他商品"
REFUND = "部分退款时，退款金额按该商品的实付金额计算，即商品原价减去该商品分摊的优惠"
NO_BONUS = "用户不会因为部分退款额外获得优惠补偿，平台也不会重复承担优惠成本"
ACCEPT = "应付金额、优惠明细与分摊结果满足 R-01 与 R-13，任意订单的分摊和等于总优惠"
RULES = (CENTS, TOTAL, REMAINDER, VALIDATE, MINIMUM, EXCESS, REFUND, NO_BONUS, ACCEPT)


@pytest.mark.parametrize("clauses", [(r,) for r in RULES] + [RULES])
def test_single_and_long_form_are_consistent_in_preview_generation_approval_and_worksheet(api, clauses):
    assert_delivered(api, clauses)


def test_check_calculation_and_storage_types_even_if_the_display_is_correct():
    rows = items(CENTS)
    assert any("存储" in r.outcome and "分" in r.outcome and "回查" in "".join(r.steps) for r in rows)
    trace = next(r for r in rows if "浮点" in r.outcome)
    assert all(type(v) is int for v in trace.data["金额分"])
    assert sum(trace.data["金额分"]) == trace.data["合计分"]
    assert "运算" in "".join(trace.steps) and "类型" in "".join(trace.steps)
    total = items(TOTAL)
    assert any("D" in r.outcome and str(r.data["总优惠分"]) in r.outcome for r in total if r.outcome)
    assert any("优惠" in r.question and "构成" in r.question for r in total)


@pytest.mark.parametrize(("symbol", "separator"), [("D", "；"), ("T", ";"), ("A", "；"), ("D", "; ")])
def test_residual_chooses_greatest_amount_then_smallest_code_independent_of_line_order(symbol, separator):
    rows = items(REMAINDER.replace(" D ", f" {symbol} ").replace("；", separator))
    ties = set()
    distinct = False
    for r in rows:
        if r.exploratory:
            continue
        data = r.data
        raw = data["商品明细"]
        total = data["总优惠分"]
        residual = total - sum(row["初分摊分"] for row in raw)
        assert residual == data["尾差分"] > 0
        biggest = max(row["金额分"] for row in raw)
        candidates = [row for row in raw if row["金额分"] == biggest]
        code = min(row["商品编码"] for row in candidates)
        assert code == data["承接编码"] and code in r.outcome and str(residual) in r.outcome
        assert "尾差" in "".join(r.steps) and symbol in "".join(r.steps)
        after = {row["商品编码"]: row["初分摊分"] + (residual if row["商品编码"] == code else 0) for row in raw}
        assert data["计入后分摊分"] == after and sum(after.values()) == total
        assert all(0 <= after[row["商品编码"]] <= row["金额分"] for row in raw)
        if len(candidates) > 1:
            ties.add(tuple(row["商品编码"] for row in candidates))
            assert "编码" in r.outcome and "最小" in r.outcome
        else:
            distinct = True
            assert "最大" in r.outcome
        assert "按比例" not in r.outcome
    assert len(ties) >= 2 and distinct
    assert any(r.data.get("尾差分", 0) > 1 for r in rows)
    assert any("初" in r.question and "分摊" in r.question for r in rows)


@pytest.mark.parametrize("symbol", ["D", "K"])
def test_both_directions_of_imbalance_block_payment_and_leave_independent_evidence(symbol):
    rows = items(VALIDATE.replace(" D", f" {symbol}"))
    for diff in (-1, 0, 1):
        relevant = [r for r in rows if sum(r.data["分摊分"]) - r.data["总优惠分"] == diff]
        assert relevant and all(symbol in "".join(r.steps) for r in relevant)
        if diff:
            assert any("告警日志" in r.outcome and "回查" in "".join(r.steps) for r in relevant)
            assert any("阻断" in r.outcome and "不得继续支付" in r.outcome and "渠道" in "".join(r.steps) for r in relevant)
        else:
            assert any("相等" in r.outcome and "支付成功" not in r.outcome for r in relevant)


def test_minimum_and_cap_do_not_invent_the_policy_of_the_missing_step():
    values = items(MINIMUM)
    assert {r.data["金额分"] - r.data["分摊分"] for r in values} >= {-1, 0, 1}
    assert all("负" in r.outcome or "0 分" in r.outcome for r in values)
    excess = items(EXCESS)
    cap = next(r for r in excess if r.data.get("超出分", 0) > 0 and r.outcome)
    d = cap.data
    assert d["拟分摊分"] - d["金额分"] == d["超出分"]
    assert "注入" in "".join(cap.steps) and str(d["金额分"]) in cap.outcome and "其他商品" in cap.outcome
    assert not any("编码最小" in r.outcome or "金额最大" in r.outcome for r in excess)
    assert any("第 3 条" in r.question and "分配" in r.question for r in excess)


def test_item_refund_uses_that_items_share_only_and_does_not_pay_twice():
    rows = items(REFUND)
    assert len(rows) >= 3
    for case in rows:
        d = case.data
        assert d["原价分"] - d["分摊优惠分"] == d["应退分"] >= 0
        assert str(d["应退分"]) in case.outcome and "回查" in "".join(case.steps)
        assert "其他商品分摊分" in d and "退款成功" not in case.outcome
    assert len({r.data["原价分"] for r in rows}) >= 2 and len({r.data["分摊优惠分"] for r in rows}) >= 2
    costs = items(NO_BONUS)
    assert any("用户" in r.outcome and "补偿" in r.outcome for r in costs)
    assert any("平台" in r.outcome and "成本" in r.outcome for r in costs)
    assert all("部分退款" in "".join(r.steps) and "回查" in "".join(r.steps) for r in costs)


def test_keep_reference_open_and_only_assert_conservation_for_acceptance():
    results = items(ACCEPT)
    assert any("总优惠" in e.outcome and "相等" in e.outcome for e in results)
    assert all("阻断" not in e.outcome and "告警" not in e.outcome for e in results)
    assert any("R-01" in e.question and "R-13" in e.question for e in results)
    assert len({len(e.data["商品原价分"]) for e in results if e.outcome}) >= 2


@pytest.mark.parametrize(
    "raw",
    [
        CENTS.replace("禁止", "允许"),
        CENTS.replace("分为", "元为"),
        TOTAL.replace("为分", "为元"),
        REMAINDER.replace("最大", "最小"),
        REMAINDER.replace("最小者", "最大者"),
        REMAINDER.replace("全部", "部分"),
        REMAINDER.replace("相同时", "不同时"),
        REMAINDER.replace(" D ", " - "),
        VALIDATE.replace("不相等", "相等"),
        VALIDATE.replace("不得", "可以"),
        VALIDATE.replace("阻断", "跳过"),
        MINIMUM.replace("不得", "可以"),
        MINIMUM.replace(" 0 ", " 1 "),
        EXCESS.replace("超过", "低于"),
        EXCESS.replace("其他商品", "该商品"),
        REFUND.replace("减去", "加上"),
        NO_BONUS.replace("不会", "会"),
        ACCEPT.replace("任意订单", "特定订单"),
        "上一版本：" + REMAINDER,
        "待定：" + VALIDATE,
    ],
)
def test_no_structured_conclusion_from_a_different_unit_direction_or_scope(raw):
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (EXCESS, EXCESS.replace(" 3 ", " 6 ")),
        (ACCEPT, ACCEPT.replace("R-13", "R-14")),
    ],
)
def test_incompatible_references_do_not_both_reach_approval(first, second):
    scope = review_source(first + "。" + second)
    assert scope.conflicts and not scope.eligible
    assert not assess_expectation(first, first, second)["eligible"]


@pytest.mark.parametrize(
    "raw", [ACCEPT, ACCEPT.replace("R-01 与 R-13", "R-22 和 R-05"), "各商品分摊值之和必须等于订单总优惠金额", "商品分摊金额合计应等于总优惠"]
)
def test_acceptance_runs_the_real_allocation_step_without_prescribing_a_share_vector(raw):
    rows = items(raw)
    assert {len(e.data["商品原价分"]) for e in rows} >= {1, 2, 3}
    assert len({e.data["总优惠分"] for e in rows}) >= 2
    for e in rows:
        assert not any("分摊分" in k for k in e.data)
        assert all(type(p) is int and p > 0 for p in e.data["商品原价分"])
        assert 0 < e.data["总优惠分"] < sum(e.data["商品原价分"])
        assert "触发" in "".join(e.steps) and "加总" in "".join(e.steps) and "回查" in "".join(e.steps)
        assert "注入" not in "".join(e.steps)
        assert str(e.data["总优惠分"]) in e.outcome and "相等" in e.outcome
        assert not any(bad in e.outcome for bad in ("阻断", "成功", "比例", "尾差", "平均", "告警"))
    if "R-22" in raw:
        assert any("R-22" in e.question and "R-05" in e.question for e in rows)
    if "R-" not in raw:
        assert all("R-" not in str(e) for e in rows)


@pytest.mark.parametrize("raw", [VALIDATE.replace(" D", " T"), REMAINDER.replace(" D", " T")])
def test_changed_symbol_between_steps_requires_a_definition(raw):
    result = review_source(TOTAL + "。" + raw)
    assert result.conflicts and not result.eligible


def test_identical_pair_of_rule_ids_cannot_satisfy_two_distinct_references():
    bad = ACCEPT.replace("R-13", "R-01")
    results = items(bad)
    assert all("相等" in e.outcome and "R-" not in e.outcome for e in results)
    assert any("重复" in e.question and "R-01" in e.question for e in results)
    assert all("R-13" not in str(e) for e in results)


def test_tie_breaker_and_extra_parameters_must_not_be_detached():
    for raw in (REMAINDER.replace("；", "；\n"), REMAINDER.replace("；", ";\r\n")):
        rows = items(raw)
        assert any("最小" in r.outcome and r.basis == raw for r in rows)
    assert not structured_plan(REMAINDER + "，但仅适用于会员", REMAINDER).items
