"""舍入误差不是取整方向，天数与金额的取整约定不能互相否定。"""
import pytest

from app.requirement.calculation_rules import unclear_calculation
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.test_design_allocation import EXCESS
from tests.test_design_calculation_inputs import DAILY, LEAVE
from tests.test_design_calculation_scope import conflicts
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_refund_amounts import AMOUNT
from tests.test_preparation import api

DAYS = "年假按在职日历天数折算，最终可用天数向下取整到整天"
MIXED = "员工在年度中间离职时，按已工作月份折算应享天数，公式为：（当年度已工作日历天数 ÷ 365）× 全年应享天数，向下取整到整天"
ROUND_UP = DAILY.replace("四舍五入保留两位小数", "向上取整")


@pytest.mark.parametrize(("first", "second"), [
    (DAYS, DAILY),
    (MIXED, DAILY),
    ("可用天数向上取整为整天", "工资结果向下取整到分"),
    (LEAVE, "结算金额四舍五入到分"),
    (EXCESS, AMOUNT),
    (EXCESS, DAILY),
    ("标题超过 30 个字符时截断显示", DAILY),
    ("退款金额的舍入误差不得超过 1 分", "该金额向下取整"),
    ("允许最多 0.01 元的舍入偏差", DAILY),
    ("金额四舍五入，舍入误差须记录", DAILY),
])
def test_independent_quantities_or_tolerance_do_not_conflict(first, second):
    assert conflicts(first, second) == conflicts(second, first) == []


@pytest.mark.parametrize(("one", "two", "unrelated"), [
    (DAYS, DAYS.replace("向下", "向上"), DAILY),
    (DAYS, "折算的年假天数向上取整到整天", DAILY),
    (DAILY, ROUND_UP, DAYS),
    ("交易金额向下取整到分", "交易金额四舍五入，舍入误差须记录", DAYS),
    ("日工资按分截断", "日工资四舍五入到分", DAYS),
    ("分摊金额四舍五入", "分摊金额向上取整", AMOUNT),
])
def test_genuine_mismatch_only_identifies_contributors(one, two, unrelated):
    note, = conflicts(one, unrelated, two)
    assert note["requirement_ids"] == [1, 3]


def test_without_units_do_not_invent_scope():
    assert conflicts(DAILY, "结果向下取整")
    assert conflicts(DAYS, "结果四舍五入")
    assert conflicts(LEAVE, "结果向上取整")


@pytest.mark.parametrize("raw", [MIXED, MIXED.replace("已工作月份", "在职月数").replace("365", "366")])
def test_months_and_days_need_their_own_question_and_never_suppress_the_wage(raw):
    assert unclear_calculation(raw)
    text = raw + "。\n" + DAILY + "。"
    state = review_source(text)
    assert not state.conflicts and state.eligible == [DAILY] and state.pending == [raw]
    draft = preview_text(text, False, with_actions=True)
    assert raw in draft["analysis"]["unclear"]
    assert {r["basis"] for r in draft["action_preview"]["rows"]} == {DAILY}
    assert any("月" in q["question"] and "天数" in q["question"] for q in draft["sheet"]["questions"])


@pytest.mark.parametrize("raw", [DAILY, LEAVE, MIXED.replace("已工作月份", "已工作日历天数")])
def test_consistent_basis_does_not_prompt_a_month_question(raw):
    assert not unclear_calculation(raw)
    draft = preview_text(raw, False, with_actions=True)
    assert not any("月份" in q["question"] and "日历天数" in q["question"] for q in draft["sheet"]["questions"])


def test_refund_tolerance_and_allocation_keep_independent_review_paths(api):
    c, _ = api
    text = AMOUNT + "。\n" + EXCESS + "。"
    state = review_source(text)
    assert not state.conflicts and state.eligible == [AMOUNT, EXCESS]
    rid, points, cases = prepare(api, text)
    assert len(points) == 2 and len(cases) == 11
    approve_all(c, points, cases)
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == 10
    assert checks["exploratory"] == 1
    assert {r["basis"] for r in checks["rows"]} == {AMOUNT, EXCESS}
