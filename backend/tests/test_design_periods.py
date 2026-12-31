"""隔离时钟、实际记录与金额追踪。保留期限不等于删除日，固定日期不等于月末。"""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

AUDIT = "每次人工调整记录操作人、审批人、事由和调整前后状态，日志保留3年"
ANNUAL = "工龄在每年 2 月 1 日统一重算，当年内因工龄跨档导致的额度变化，在次年 2 月 1 日生效，不在当年追加"
PAYROLL = "每月固定日期，绩效明细推送至薪酬模块参与核算，核算完成后生成工资条并发放"
MONTHLY = "加班费计算结果保留两位小数，同一月内多笔加班分别计算后再求和，不合并时数计算"
TRIP = "外勤申请审批通过后，外勤区间内的日期自动豁免考勤判定，不再产生缺卡、早退、迟到异常"
WEEKEND = "请假期间若跨周末，周六和周日不计入请假天数"


@pytest.mark.parametrize("years,literal", [(1,"一"), (3,"3"), (7,"七"), (12,"十二")])
def test_audit_fields_and_calendar_anniversary_not_365_day_multiples(years,literal):
    log, retention = items(AUDIT.replace("3年", literal+"年"))
    assert log.data["操作人"] != log.data["审批人"] and log.data["事由"]
    assert log.data["调整前状态"] != log.data["调整后状态"]
    assert all(x in log.outcome for x in ("操作人","审批人","事由","状态"))
    start = datetime.fromisoformat(retention.data["记入时刻"])
    check = datetime.fromisoformat(retention.data["核对时刻"])
    assert check+timedelta(seconds=1) == start.replace(year=start.year+years)
    assert "可查" in retention.outcome and "删除" not in retention.outcome


def test_yearly_recalculation_keeps_the_current_year_unchanged():
    current, following = items(ANNUAL)
    assert "跨档" in current.title and "不追加" in current.outcome
    assert current.data["模拟员工"] == following.data["模拟员工"]
    assert "2 月 1 日" in following.outcome and "重算" in following.outcome and "生效" in following.outcome
    assert "1 月 1 日" not in following.outcome


def test_payroll_needs_configured_day_and_separate_trigger_and_payslip_evidence():
    rows = items(PAYROLL)
    assert any("绩效明细" in r.outcome and "核算" in r.outcome for r in rows)
    assert any("工资条" in r.outcome and "发放" in r.outcome and "完成前" in "".join(r.steps) for r in rows)
    assert any(r.exploratory and "固定日期" in r.question for r in rows)
    assert not any("月末" in r.outcome or "到账" in r.outcome for r in rows)


@pytest.mark.parametrize("raw,places", [
    (MONTHLY,2), ("销售提成保留三位小数，同一季度内多笔提成分别计算后再求和，不合并金额计算",3),
    ("差旅补贴保留1位小数，同一月内多笔补贴分别计算后再求和，不合并金额计算",1),
])
def test_precision_and_itemized_sum_use_exact_decimal_and_trace(raw,places):
    precision, detail, question = items(raw)
    assert str(places)+" 位小数" in precision.outcome
    totals = detail.data["已核准逐笔金额"]
    assert len(totals) == 2 and all(-Decimal(t).as_tuple().exponent == places for t in totals)
    assert all(t[-1] != "0" for t in totals)
    assert str(sum(map(Decimal,totals))) in detail.outcome
    assert "轨迹" in "".join(detail.steps) and "逐笔" in detail.outcome
    assert question.exploratory and "舍入" in question.question and "基准" in question.question
    assert not any("四舍五入" in r.outcome for r in (precision,detail,question))


def test_only_original_anomalies_are_exempt_on_dates_covered_by_an_approved_request():
    rows = items(TRIP)
    assert {r.data["对照异常"] for r in rows} == {"缺卡","早退","迟到"}
    for r in rows:
        assert "审批通过" in r.outcome and "区间内" in r.outcome
        assert r.data["对照异常"] in r.outcome and "豁免" in r.outcome
        assert "对照" in "".join(r.steps) and "旷工" not in r.outcome


def test_two_weekend_dates_and_no_assumed_other_holidays():
    r, = items(WEEKEND)
    assert [datetime.fromisoformat(day).weekday() for day in r.data["不计日期"]] == [5,6]
    assert "周六" in r.outcome and "周日" in r.outcome and "不计" in r.outcome


@pytest.mark.parametrize("raw", [
    AUDIT.replace("3年","0年"), AUDIT.replace("审批人","操作人"),
    ANNUAL.replace("次年 2", "次年 6"), ANNUAL.replace("2 月 1", "2 月 30"),
    PAYROLL.replace("固定日期", "不固定日期"), MONTHLY.replace("两位", "多位"),
    MONTHLY.replace("多笔加班", "多笔报销"), TRIP.replace("外勤区间","出差区间"),
    TRIP.replace("迟到","早退"), TRIP.replace("审批通过", "审批前"),
    WEEKEND.replace("周六和周日","周一和周二"),
])
def test_fail_closed_on_ambiguous_dates_unapproved_exemptions_and_mismatched_fields(raw):
    assert not any(r.outcome for r in structured_plan(raw,raw).items)


@pytest.mark.parametrize("raw,change", [(AUDIT,("3年","6年")), (MONTHLY, ("两位","四位")),
                                         (ANNUAL, ("2 月","3 月"))])
def test_incompatible_dates_or_precision_cannot_both_be_approved(raw,change):
    assert not review_source(raw+"。\n"+raw.replace(*change)+"。").eligible


@pytest.mark.parametrize("raw",[AUDIT,ANNUAL,PAYROLL,MONTHLY,TRIP,WEEKEND])
def test_excluded_and_later_policy_has_no_test_points(raw):
    for prefix in ("背景：", "下个版本才上线的能力：\n- ", "本期不实现以下功能："):
        assert not review_source(prefix+raw+"。").eligible
    assert not review_source(raw+"，是否采用待确认？").eligible


def test_period_examples_are_still_traceable_after_review(api):
    assert_delivered(api,[AUDIT,ANNUAL,PAYROLL,MONTHLY,TRIP,WEEKEND])
