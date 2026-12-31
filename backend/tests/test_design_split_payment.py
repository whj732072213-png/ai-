"""组合支付各账本使用可手算的分值。已退部分、审核和渠道失败不得互相替代。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


AVAILABLE = "组合支付指余额与渠道支付同时使用，仅当用户账户余额大于 0 且小于应付金额时可用"
DEBIT = "组合支付时余额优先扣减，剩余金额由所选渠道支付，两笔资金在支付单中分别记录，渠道单仅记录渠道实付部分"
REVERSE = "组合支付的退款按支付顺序逆向退回：先退渠道支付部分，渠道部分退完后剩余金额退回余额"
FAILED = "渠道支付部分退款失败时，不得直接退至余额，必须先完成渠道退款或经财务审核后转余额"
CLAUSES = (AVAILABLE, DEBIT, REVERSE, FAILED)


@pytest.mark.parametrize("entries", [(r,) for r in CLAUSES] + [CLAUSES])
def test_previews_generation_and_manual_sheets_preserve_distinct_refund_paths(api, entries):
    assert_delivered(api, entries)
    if FAILED in entries:
        _, sessions = api
        with sessions() as db:
            cases = db.query(TestCase).filter_by(expected_result=FAILED).all()
            open_cases = [c for c in cases if any("条件分支" in msg for msg in c.quality_issues)]
            assert len(open_cases) == 1 and "同时" in open_cases[0].name
            assert not any(s.startswith("本项判定") for s in open_cases[0].steps)


@pytest.mark.parametrize(
    "raw",
    [
        AVAILABLE,
        "仅当账户余额大于零且小于应付金额时，组合支付可用",
        "组合支付仅在账户余额＞0元且余额＜应付金额时可用",
    ],
)
def test_availability_is_a_strict_interval_and_not_a_promise_of_success(raw):
    rows = items(raw)
    for due in {e.data["应付分"] for e in rows}:
        examples = {e.data["余额分"]: e for e in rows if e.data["应付分"] == due}
        assert {0, 1, due - 1, due, due + 1} <= set(examples)
        for balance, e in examples.items():
            eligible = 0 < balance < due
            assert e.data["符合余额条件"] is eligible
            assert "组合支付" in e.outcome and "支付成功" not in e.outcome
            assert ("不可用" in e.outcome) == (not eligible)
            assert "余额" in "".join(e.steps) and "应付" in "".join(e.steps)
            if eligible:
                assert "余额条件" in e.outcome
    assert any(r.data["余额分"] == 1 for r in rows)


def test_remaining_channel_debit_and_both_independent_records():
    rows = items(DEBIT)
    assert len({e.data["余额分"] for e in rows}) >= 3
    for r in rows:
        d = r.data
        assert d["应付分"] == d["余额分"] + d["渠道实付分"] and 0 < d["余额分"] < d["应付分"]
        assert "回查" in "".join(r.steps)
        assert str(d["渠道实付分"]) in r.outcome or str(d["余额分"]) in r.outcome
    assert any("先" in r.outcome and "余额" in r.outcome and "渠道" in r.outcome for r in rows)
    assert any("支付单" in r.outcome and "分别" in r.outcome for r in rows)
    assert any("渠道单" in r.outcome and "仅" in r.outcome for r in rows)
    assert any(r.data["渠道实付分"] == 1 for r in rows)


def test_reverse_refund_recomputes_channel_capacity_for_each_refund():
    seen = set()
    for r in items(REVERSE):
        d = r.data
        channel = d["原渠道实付分"] - d["渠道已退分"]
        wallet = d["原余额实付分"] - d["余额已退分"]
        request = d["本次退款分"]
        assert 0 < request <= wallet + channel
        channel_return = min(request, channel)
        assert d["本次退渠道分"] == channel_return
        assert d["本次退余额分"] == request - channel_return
        assert request - channel_return <= wallet
        assert "渠道" in "".join(r.steps) and "回查" in "".join(r.steps)
        assert str(channel_return) in r.outcome and str(request - channel_return) in r.outcome
        if request > channel > 0:
            assert "先" in r.outcome and "后" in r.outcome
        seen.add((request - channel, bool(d["渠道已退分"])))
    assert {(-1, False), (0, False), (1, False), (1, True)} <= seen
    assert any(e.data["渠道已退分"] == e.data["原渠道实付分"] for e in items(REVERSE))
    assert any(e.data["余额已退分"] > 0 for e in items(REVERSE))


def test_channel_failure_needs_an_actual_decision_before_fallback():
    rows = items(FAILED)
    for status in ("未提交", "审核中", "未通过"):
        failed = next(e for e in rows if e.data["财务审核"] == status and e.data["渠道退款"] == "失败")
        assert "不得" in failed.outcome and "余额" in failed.outcome
        assert "财务" in "".join(failed.steps) and "账本" in "".join(failed.steps)
    approved = next(e for e in rows if e.data["财务审核"] == "已通过")
    assert "财务" in approved.outcome and "转余额" in approved.outcome and "到账" not in approved.outcome
    recovered = next(e for e in rows if e.data["渠道退款"] == "重试完成")
    assert "渠道" in recovered.outcome and "余额" in recovered.outcome
    assert any(e.exploratory and "同时" in e.question for e in rows)
    assert all("工作日" not in str(e) for e in rows)


@pytest.mark.parametrize(
    "raw",
    [
        AVAILABLE.replace("大于", "大于等于"),
        AVAILABLE.replace("小于", "小于等于"),
        AVAILABLE.replace("且", "或"),
        AVAILABLE.replace("可用", "不可用"),
        AVAILABLE.replace("0", "10"),
        DEBIT.replace("余额优先", "渠道优先"),
        DEBIT.replace("分别", "合并"),
        DEBIT.replace("渠道实付", "全部实付"),
        REVERSE.replace("逆向", "正向"),
        REVERSE.replace("先退渠道", "先退余额"),
        REVERSE.replace("退完后", "退完前"),
        FAILED.replace("不得", "可以"),
        FAILED.replace("财务", "客服"),
        FAILED.replace("或", "且"),
        FAILED.replace("审核后", "审核前"),
        "历史版本：" + AVAILABLE,
        "计划" + REVERSE,
    ],
)
def test_reversing_operators_or_ledger_order_never_reuses_checks(raw):
    assert not structured_plan(raw, raw).items
