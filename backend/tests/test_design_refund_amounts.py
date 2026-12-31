"""部分退款的金额、次数、券和余额兜底。舍入误差不能成为任意超退的理由。"""
from datetime import date, timedelta

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

SELECTION = "部分退款以商品为维度发起，支持按单个商品或商品组合选择"
AMOUNT = "退款金额必须大于 0 且不超过可退金额，允许存在 1 分钱的舍入误差视为等于可退金额"
LAST = "同一订单最多允许 5 次部分退款，第 5 次部分退款完成且仍有余额时，剩余金额只能通过全额退款收尾"
WALLET = "渠道不支持原路退回（如渠道账户已注销、超出售后期限）时，转余额退款，需财务审核后在 3 个工作日内到账，并在退款详情中注明退款方式变更及原因"
AUTO = "当订单中所有商品均已完成退款时，订单自动转为全额退款，按第 4.5.2 条处理优惠券返还"
COUPON = "部分退款不返还优惠券，即使退款后剩余商品金额低于优惠券使用门槛，也不追回或返还优惠"
ALL = (SELECTION, AMOUNT, LAST, WALLET, AUTO, COUPON)


@pytest.mark.parametrize("raw", [*ALL, "。\n".join(ALL)])
def test_design_fields_human_approval_coverage_and_collection_are_aligned(api, raw):
    c, sessions = api
    expected = [row for text in raw.split("。\n") for row in items(text)]
    rid, pts, ids = prepare(api, raw + "。")
    assert len(pts) == len(raw.split("。\n")) and len(ids) == len(expected)
    with sessions() as db:
        assert not db.query(Execution).count()
        for case in db.query(TestCase):
            assert case.status == "needs_review" and case.expected_result == case.evidence[0]["quote"] in raw
            assert not any("条件分支" in i for i in case.quality_issues)
    approve_all(c, pts, ids)
    answer = progress(c, rid, collect=True)
    checks = answer["source_coverage"]["checks"]
    assert not checks["unmatched_cases"] and not checks["unmapped"]
    assert checks["covered"] == checks["planned"] == sum(bool(e.outcome) for e in expected)
    assert checks["exploratory_reviewed"] == sum(e.exploratory for e in expected)
    assert len(answer["bundle"]["items"]) == len(ids)


def test_item_selection_is_by_identity_with_an_unselected_control():
    rows = items(SELECTION)
    assert {len(r.data["所选商品"]) for r in rows} >= {1, 2}
    for r in rows:
        assert len(set(r.data["所选商品"])) == len(r.data["所选商品"])
        assert r.data["对照商品"] not in r.data["所选商品"]
        assert all(k in r.outcome for k in r.data["所选商品"])
        assert "回查" in "".join(r.steps) and "退款" in "".join(r.steps)
        assert "实付" not in r.outcome


@pytest.mark.parametrize("cents,phrase", [(1, "1 分钱"), (1, "一分钱"), (2, "2 分"), (5, "0.05 元")])
def test_tolerance_requires_proof_of_rounding_and_cannot_authorize_over_refund(cents, phrase):
    rows = items(AMOUNT.replace("1 分钱", phrase))
    base = [r for r in rows if r.data["可退金额分"] == 10000]
    plain = {r.data["申请金额分"]: r for r in base if r.data["差额来源"] == "人工输入"}
    assert {-1, 0, 1, 9999, 10000, 10000 + cents} <= set(plain)
    for value, r in plain.items():
        allowed = 0 < value <= 10000
        assert r.data["满足金额约束"] is allowed
        assert ("不符合" in r.outcome) == (not allowed)
        assert "到账" not in r.outcome and "视为等于" not in r.outcome
    rounded = {r.data["申请金额分"]: r for r in base if r.data["差额来源"] == "已核实舍入"}
    assert {10000 - cents, 10000 + cents, 10001 + cents} <= set(rounded)
    for value, r in rounded.items():
        assert "舍入" in "".join(r.steps)
        assert ("视为等于" in r.outcome) == (abs(value - 10000) == cents)
        assert "照付" not in r.outcome and "允许超退" not in r.outcome
        assert not r.exploratory
    assert any(r.exploratory and "舍入" in r.question and "凭据" in r.question for r in rows)
    assert any("入账" in r.question and "可退" in r.question for r in rows)


def test_no_declared_rounding_allowance_never_inherits_a_cent():
    rows = items(AMOUNT.split("，")[0])
    assert all("视为等于" not in r.outcome for r in rows)
    assert any(r.data["申请金额分"] == r.data["可退金额分"] + 1 and "不符合" in r.outcome for r in rows)


@pytest.mark.parametrize("n", [1, 2, 5, 8, 12])
def test_last_successful_partial_has_real_balance_and_one_more_is_blocked(n):
    raw = LAST.replace("5", str(n))
    rows = items(raw)
    last = next(r for r in rows if r.data.get("已完成次数") == n and r.data["动作"] == "剩余款处理")
    data = last.data
    assert data["实付分"] - data["累计已退分"] == data["剩余分"] > 0
    assert "全额" in last.outcome and "只能" in last.outcome and "剩余" in "".join(last.steps)
    assert not any(t in last.outcome for t in ("退回原实付全款", "重复支付"))
    extra = next(r for r in rows if r.data.get("申请序号") == n + 1)
    assert "不得" in extra.outcome and str(n) in extra.outcome
    assert any(r.data.get("申请序号") == n for r in rows)
    assert any(r.exploratory and "失败" in r.question and "计" in r.question for r in rows)


@pytest.mark.parametrize("days", [1, 3, 5, 10])
def test_wallet_calendar_requires_approval_then_uses_business_days_excluding_the_simulated_holiday(days):
    rows = items(WALLET.replace("3 个", f"{days} 个"))
    received = next(r for r in rows if r.data.get("期限工作日") == days)
    due = date.fromisoformat(received.data["起始日"])
    n = 0
    while n < days:
        due += timedelta(days=1)
        n += int(due.weekday() < 5 and due.isoformat() not in received.data["模拟休息日"])
    assert due.isoformat() == received.data["次工作日起算示例"]
    assert due.isoformat() in "".join(received.steps) and due.isoformat() not in received.outcome
    assert "审核" in received.outcome and "到账" in received.outcome and f"{days} 个工作日" in received.outcome
    assert "日历" in received.question and "起算" in received.question
    assert any("财务" in r.outcome and "不得" in r.outcome for r in rows if r.data.get("审核") == "未通过")
    assert any("方式变更" in r.outcome and "原因" in r.outcome and "详情" in r.outcome for r in rows)
    assert any("渠道账户已注销" in str(r.data) for r in rows) and any("超出售后期限" in str(r.data) for r in rows)
    assert any(r.exploratory and "失败" in r.question for r in rows)


def test_channel_examples_are_not_automatic_grounds_for_wallet_refund_without_confirmation():
    raw = WALLET.replace("（如渠道账户已注销、超出售后期限）", "")
    rows = items(raw)
    assert all("已注销" not in str(r) and "售后期限" not in str(r) for r in rows)
    assert any("不支持" in str(r.data) and "余额" in r.outcome for r in rows)


def test_all_items_refunded_changes_type_but_missing_rule_does_not_become_an_automatic_coupon_promise():
    rows = items(AUTO)
    assert any("自动转为全额退款" in r.outcome and "最后" in "".join(r.steps) for r in rows)
    assert any("4.5.2" in r.question and "券" in r.question for r in rows)
    assert any("处理中" in str(r.data) for r in rows)
    assert not any("原面额" in r.outcome or "7 天" in r.outcome for r in rows)
    partial = items(COUPON)
    assert any(
        r.data["剩余商品金额分"] < r.data["门槛分"] and "低于" in str(r.data) and "不返还" in r.outcome and "不追回" in r.outcome
        for r in partial
    )
    assert all("优惠" in "".join(r.steps) and "回查" in "".join(r.steps) for r in partial)


@pytest.mark.parametrize(
    "raw",
    [
        SELECTION.replace("商品", "订单"),
        AMOUNT.replace("大于", "大于等于"),
        AMOUNT.replace("不超过", "超过"),
        AMOUNT.replace("允许存在", "不允许存在"),
        AMOUNT.replace("舍入", "任意"),
        AMOUNT.replace("1 分钱", "0 分钱"),
        AMOUNT.replace("1 分钱", "0.001 元"),
        LAST.replace("第 5", "第 6"),
        LAST.replace("最多", "至少"),
        LAST.replace("全额", "部分"),
        LAST.replace("完成", "申请"),
        WALLET.replace("工作日", "自然日"),
        WALLET.replace("不支持", "支持"),
        WALLET.replace("审核后", "审核前"),
        WALLET.replace("财务", "运营"),
        AUTO.replace("所有商品", "某个商品"),
        AUTO.replace("完成", "发起"),
        COUPON.replace("不返还", "返还"),
        COUPON.replace("不追回", "追回"),
        "建议" + AUTO,
    ],
)
def test_do_not_infer_missing_rounding_conditions_or_reuse_the_reversed_route(raw):
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize(
    "first,second",
    [
        (LAST, LAST.replace("5", "6")),
        (AMOUNT, AMOUNT.replace("1 分钱", "2 分钱")),
        (WALLET, WALLET.replace("3 个", "6 个")),
        (AUTO, AUTO.replace("4.5.2", "4.5.4")),
    ],
)
def test_conflicting_limits_times_and_reference_ids_are_questions(first, second):
    state = review_source(first + "。" + second)
    assert state.conflicts and not state.eligible
    assert not assess_expectation(first, first, second)["eligible"]


@pytest.mark.parametrize(
    "raw",
    [
        AMOUNT.replace("1 分钱", "零分"),
        AMOUNT.replace("1 分钱", "-1分"),
        AMOUNT.replace("1 分钱", "0分"),
        AMOUNT.replace("1 分钱", "1 0 分"),
        AMOUNT.replace("1 分钱", "1\u00a00分"),
        AMOUNT.replace("1 分钱", "0.001元"),
        AMOUNT.replace("1 分钱", "若干分"),
        LAST.replace("第 5", "第 4"),
        LAST.replace("5", "若干"),
        LAST.replace("5", "1\u30000"),
        WALLET.replace("3 个", "0 个"),
        WALLET.replace("3 个", "-1 个"),
        WALLET.replace("3 个", "若干个"),
        WALLET.replace("3 个", "1\u00a00 个"),
        WALLET.replace("超出售后期限", "渠道账户已注销"),
    ],
)
def test_invalid_ambiguous_or_fractional_parameters_stay_visible_without_action_plan(raw):
    state = review_source(raw + "。")
    assert not state.eligible and state.pending
    assert not assess_expectation(raw, raw, raw)["eligible"]
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize(
    "first,second",
    [
        (AMOUNT, AMOUNT.replace("1 分钱", "0.01 元")),
        (LAST, LAST.replace("5", "五")),
        (WALLET, WALLET.replace("3 个", "三个")),
    ],
)
def test_equivalent_notation_does_not_create_a_conflict(first, second):
    assert not review_source(first + "。" + second).conflicts
    assert [e.data for e in items(first)] == [e.data for e in items(second)]


def test_different_item_and_wallet_wording_preserves_real_data_and_keeps_limits_separate():
    seq = items("每个订单最多三次部分退款，第三次部分退款成功后且仍有剩余金额时，剩余金额只能以全额退款处理")
    assert any(r.data.get("申请序号") == 4 and "不得" in r.outcome for r in seq)
    amt = items("退款金额应＞０元并且≤可退金额，允许两分的舍入误差，视为等于可退金额")
    assert any(r.data.get("约定误差分") == 2 and r.data["申请金额分"] == 10002 for r in amt)
    money = items("渠道不支持原路退款（如原支付账户已注销）时，转为余额退款，须财务审核后在五个工作日内到账，并在退款详情中标明退款方式变更及原因")
    assert any("原支付账户已注销" in str(r.data) for r in money)
    assert all("渠道账户已注销" not in str(r) for r in money)
