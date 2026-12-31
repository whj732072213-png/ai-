"""按已知的日历和时点取证。未知的反面、第三种办理方式、截止时刻均不得补写。"""
from datetime import date, timedelta

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


NIGHT = "跨天班次的判定以上班时间为准：若下班时间早于或等于上班时间，视为跨天，下班打卡归属次日"
LEAVE = "请假时长按排班工作日计算，跨休息日的请假区间自动跳过休息日，不计入请假天数"
LATE = "加班需事前申请或事后 3 个工作日内补提，超期不可补提"
OVERLAP = "出差与请假区间重叠时，重叠部分按请假处理，出差天数扣减重叠天数"
START = "调薪支持设置生效日期为当月 1 日或次月 1 日，不允许设置为月中日期，避免同月出现两个薪资标准"


@pytest.mark.parametrize("compare", ["早于或等于", "小于等于", "不晚于"])
def test_same_time_means_next_date_without_inventing_duration_or_reverse(compare):
    rows = items(NIGHT.replace("早于或等于", compare))
    earlier, same, later = rows
    assert earlier.data["下班"] < earlier.data["上班"]
    assert same.data["下班"] == same.data["上班"]
    assert later.data["下班"] > later.data["上班"]
    for r in (earlier, same):
        day = date.fromisoformat(r.data["上班日期"])
        next_day = (day + timedelta(days=1)).isoformat()
        assert next_day in r.outcome and "跨天" in r.outcome and "下班打卡" in r.outcome
        assert "小时" not in r.outcome and "回查" in str(r.steps)
    assert later.exploratory and not later.outcome


def test_same_leave_interval_different_rosters_and_reversed_weekend():
    slate, other = items(LEAVE)
    assert slate.data["日期"] == other.data["日期"]
    assert slate.data["排班工作日"] != other.data["排班工作日"]
    assert any(date.fromisoformat(x).weekday() >= 5 for x in slate.data["排班工作日"])
    assert any(date.fromisoformat(x).weekday() < 5 for x in slate.data["休息日"])
    for row in (slate, other):
        work, rest = map(set, (row.data["排班工作日"], row.data["休息日"]))
        assert work | rest == set(row.data["日期"]) and not work & rest
        assert f"{len(work)} 天" in row.outcome and "逐日" in str(row.steps)


@pytest.mark.parametrize(("n", "literal"), [(1, "1"), (3, "3"), (6, "六"), (11, "十一")])
def test_late_request_uses_workdays_and_preserves_ambiguity_of_cutoff_time(n, literal):
    raw = LATE.replace(" 3 ", literal)
    early, during, late = items(raw)
    assert "事前" in early.outcome and "成功" not in early.outcome
    for row in (during, late):
        d = row.data
        begin, end = map(date.fromisoformat, (d["起始日"], d["次工作日起算示例"]))
        work = sum((begin + timedelta(days=i)).weekday() < 5
                   and (begin + timedelta(days=i)).isoformat() not in d["模拟休息日"]
                   for i in range(1, (end-begin).days+1))
        assert work == d["期限工作日"] == n
        assert "工作日" in row.outcome and "回查" in str(row.steps)
        assert d["次工作日起算示例"] not in row.outcome
    assert "到期前" in during.data["时点"] and "超期" in late.data["时点"] and "禁止补提" in late.outcome
    assert "截止" in str(rows_questions := [r.question for r in [early, during, late]])
    assert "起算" in str(rows_questions) and "00:00" not in str(rows_questions)


def test_overlap_partial_and_full_reconcile_independently():
    rows = items(OVERLAP)
    remaining = set()
    for row in rows:
        d = row.data
        trip, leave = set(d["出差日期"]), set(d["请假日期"])
        assert trip & leave and set(d["重叠日期"]) == trip & leave
        assert f"扣减 {len(trip & leave)} 天" in row.outcome
        assert f"剩余 {len(trip - leave)} 天" in row.outcome and "按请假" in row.outcome
        assert "逐日" in str(row.steps) and "重复" in str(row.steps)
        remaining.add(len(trip - leave))
    assert 0 in remaining and max(remaining) > 0


def test_two_month_starts_cross_year_without_deciding_another_month():
    same, following, middle = items(START)
    current = date.fromisoformat(same.data["业务日期"])
    assert current.month == 12
    assert date.fromisoformat(same.data["生效日期"]) == current.replace(day=1)
    assert date.fromisoformat(following.data["生效日期"]) == date(current.year + 1, 1, 1)
    assert date.fromisoformat(middle.data["生效日期"]).day == 15
    assert all("支持" in r.outcome and "发薪" not in r.outcome for r in (same, following))
    assert "不允许" in middle.outcome


@pytest.mark.parametrize("raw", [
    "例如：" + NIGHT, NIGHT.replace("早于或等于", "早于"), NIGHT.replace("归属次日", "归属当日"),
    LEAVE.replace("排班工作日", "自然日"), LEAVE.replace("跳过", "包含"), "若为正式员工，" + LEAVE,
    LATE.replace("3", "0"), LATE.replace("3", "1 5"), LATE.replace("工作日", "自然日"),
    LATE.replace("不可", "仍可"), LATE + "，节假日除外", "现状：" + LATE,
    OVERLAP.replace("按请假", "按出差"), OVERLAP.replace("出差天数", "请假天数"),
    START.replace("次月 1", "次月 2"), "若绩效合格，" + START,
])
def test_no_clock_or_schedule_borrowed_from_incomplete_or_conditional_statement(raw):
    fields = {"上班日期", "期限工作日", "重叠日期", "排班工作日", "业务日期"}
    assert not any(fields.intersection(r.data) for r in structured_plan(raw, raw).items)


def test_different_late_windows_on_same_event_are_not_merged():
    r = review_source(LATE + "。\n" + LATE.replace("3", "5") + "。")
    assert r.conflicts and not r.eligible


@pytest.mark.parametrize("clauses", [(NIGHT, LEAVE, OVERLAP), (LATE, START)])
def test_handoff_uses_the_original_business_calendar_clause(api, clauses):
    assert_delivered(api, clauses)
