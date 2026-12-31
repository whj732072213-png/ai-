"""独立换算时间。端点、计数主体和反向结果未写明时，记录问题而不编造结论。"""
from datetime import date, timedelta

import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source, supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

WINDOW = "用户支付成功后30分钟内可以申请退款"
CLOSE = "超过 24 小时未支付的订单自动关闭"
NOTICE = "申请成功后自动发送短信通知"
COUNT = "连续失败3次后需要重新登录"
SCHEDULE = "每小时自动同步一次"
DUE = "新员工到岗后，部门负责人须在 2 个工作日内完成确认"
EXCLUDED = "订单取消后15分钟内自动释放库存。人工冻结的订单除外"
STATE = "申请提交后进入待确认状态，申请人可主动撤回"
WAIVE = "提交后无需主管审批"


@pytest.mark.parametrize("event,n,unit,mult,verb", [
    ("用户支付成功",30,"分钟",60,"申请退款"),("订单签收",60,"秒",1,"退货"),
    ("订票",2,"小时",3600,"改签"),("支付",1,"分钟",60,"撤销订单"),
])
@pytest.mark.parametrize("modal", ["可以","允许","可","不得","禁止"])
def test_allowed_or_forbidden_inside_window_only(event,n,unit,mult,verb,modal):
    raw = f"{event}后{n}{unit}内{modal}{verb}"
    assert supported_quotes(raw) == [raw]
    limit = n * mult
    rows = {r.data["距事件秒数"]: r for r in matrix(raw)}
    assert set(rows) == {limit - 1, limit, limit + 1}
    for value, r in rows.items():
        assert event in str(r.steps) and verb in str(r.steps) and str(value) in str(r.steps)
        assert "时钟" in str(r.steps) and "回查" in str(r.steps)
        if value < limit:
            assert not r.exploratory and verb in r.outcome
            assert ("不得" in r.outcome) == (modal in ("不得","禁止"))
        else:
            assert r.exploratory and not r.outcome and "？" in r.question
    assert "包含" in rows[limit].question


@pytest.mark.parametrize("n,unit,mult", [(24,"小时",3600),(10,"分钟",60),(90,"秒",1)])
@pytest.mark.parametrize("payment,verb", [("支付","关闭"),("付款","取消")])
def test_strict_unpaid_timeout_and_paid_control(n,unit,mult,payment,verb):
    raw=f"超过{n}{unit}未{payment}的订单自动{verb}"
    limit=n*mult
    rows=matrix(raw)
    unpaid={r.data["经过秒数"]:r for r in rows if r.data["支付状态"]=="未"+payment}
    assert set(unpaid)=={limit-1,limit,limit+1}
    for sec,r in unpaid.items():
        assert verb in r.outcome and "时钟" in str(r.steps) and "订单" in str(r.steps)
        assert ("应自动" in r.outcome) == (sec>limit)
        assert ("未达到" in r.outcome) == (sec<=limit)
        assert "立即" not in r.outcome
    assert any(r.data["支付状态"]=="已"+payment and r.data["经过秒数"]>limit and "不符合" in r.outcome for r in rows)
    assert any("起算" in r.question for r in rows)


@pytest.mark.parametrize("event,channel", [("申请成功","短信"),("支付成功","邮件"),("订单创建成功","站内信")])
def test_notice_checks_send_and_receipt_without_implying_sla_or_target(event,channel):
    row=matrix(f"{event}后自动发送{channel}通知")[0]
    assert channel in row.outcome and "自动" in row.outcome
    assert event in str(row.steps) and "模拟" in str(row.setup)+str(row.steps)
    assert "接收" in str(row.steps) and "发送" in str(row.steps)
    assert "收件" in row.question and "分钟" not in row.outcome and "本人" not in row.outcome


@pytest.mark.parametrize("count,n", [("2",2),("三",3),("十",10),("12",12)])
@pytest.mark.parametrize("action", ["","登录","验证"])
def test_consecutive_failure_is_not_cumulative(count,n,action):
    raw=f"连续{action}失败{count}次后需要重新登录"
    assert supported_quotes(raw)==[raw]
    rows=matrix(raw)
    before=next(r for r in rows if r.data.get("连续失败次数")==n-1)
    at=next(r for r in rows if r.data.get("连续失败次数")==n)
    assert f"{n-1} 次" in str(before.steps) and "未达到" in before.outcome
    assert f"{n} 次" in str(at.steps) and "重新登录" in at.outcome
    assert all("锁定" not in r.outcome for r in rows)
    interrupted=next(r for r in rows if r.exploratory)
    assert "成功" in str(interrupted.steps) and "连续" in str(interrupted.steps) and "计数" in interrupted.question


@pytest.mark.parametrize("period,action,n,seconds,times", [
    ("小时","同步","一",3600,1),("半小时","刷新","一",1800,1),("2分钟","轮询","3",120,3),
    ("三十分钟","清理","二",1800,2),("90秒","更新","2",90,2),
])
def test_period_check_counts_distinct_triggers_in_two_full_cycles(period,action,n,seconds,times):
    raw=f"每{period}自动{action}{n}次"
    row=matrix(raw)[0]
    assert row.data["周期秒数"]==seconds and row.data["每周期次数"]==times
    assert row.data["连续观察周期"]>=2
    assert action in str(row.steps) and "自动" in str(row.steps)
    assert "起算" in row.question and "重试" in str(row.steps)
    assert "整点" not in row.outcome


@pytest.mark.parametrize("days,role,action", [(1,"财务","复核"),(2,"部门负责人","确认"),(5,"业务主管","审核")])
def test_workday_fixtures_skip_weekend_and_local_holiday_without_guessing_first_day(days,role,action):
    raw=f"新员工到岗后，{role}须在 {days} 个工作日内完成{action}"
    row = matrix(raw)[0]
    start = date.fromisoformat(row.data["起始日"])
    assert start.weekday() == 4
    excluded = [date.fromisoformat(value) for value in row.data["模拟休息日"]]
    assert any(d.weekday()<5 for d in excluded)
    after = start + timedelta(days=1)
    count=0
    while True:
        if after.weekday()<5 and after not in excluded:
            count+=1
            if count==days:
                break
        after+=timedelta(days=1)
    assert row.data["次工作日起算示例"]==after.isoformat()
    assert "日历" in str(row.steps) and role in str(row.steps)
    assert role in row.outcome and action in row.outcome and "工作日" in row.outcome
    assert "是否" in row.question and "截止" in row.question
    assert after.isoformat() not in row.outcome


@pytest.mark.parametrize("stop", ["。","。\n","，但","；但"])
def test_exception_is_explicitly_exercised_without_creating_a_reverse_obligation(stop):
    raw = EXCLUDED.replace("。",stop)
    rows = matrix(raw)
    included = next(r for r in rows if not r.exploratory)
    excluded = next(r for r in rows if r.exploratory and "人工冻结" in r.title)
    assert included.data["时限秒数"] == 900 and "释放" in included.outcome and "未冻结" in str(included.steps)
    assert "库存" in str(excluded.steps) and "人工冻结" in str(excluded.steps)
    assert "是否" in excluded.question and not excluded.outcome


def test_pending_status_is_not_a_question_and_withdrawal_belongs_to_submitter():
    rows=matrix(STATE)
    assert len(rows)==2
    state=next(r for r in rows if r.kind=="state_transition")
    withdraw=next(r for r in rows if r.kind=="permission")
    assert "待确认" in state.outcome and not state.exploratory
    assert "申请人" in str(withdraw.steps) and "撤回" in withdraw.outcome
    assert "删除" not in withdraw.outcome and "其他人" not in withdraw.outcome


@pytest.mark.parametrize("modal,mandatory", [("必须",True),("需",True),("不需要",False),("无需",False)])
def test_named_reviewer_only(modal,mandatory):
    raw=f"提交后{modal}主管审批"
    row=matrix(raw)[0]
    assert "主管" in row.outcome and "审批" in row.outcome
    assert ("无需" in row.outcome) != mandatory
    assert "提交" in str(row.steps) and "回查" in str(row.steps)
    assert "自动通过" not in row.outcome and "所有" not in row.outcome


@pytest.mark.parametrize("raw", [
    "旧版每小时自动同步一次", "无需每小时自动同步一次", "暂不支持每小时自动同步一次", "下期每分钟自动更新一次",
    "每0小时自动同步一次", "每分钟自动同步零次","每两小时不自动同步一次","每半小时同步一次",
    "每个工作日自动同步一次", "连续失败0次后需要重新登录", "连续失败3次后不需要重新登录",
    "非连续失败3次后需要重新登录","连续失败3次后无需重新登录","不连续失败三次后需要重新登录",
    "申请成功后禁止自动发送短信通知","未申请成功后自动发送短信通知","申请成功后可能自动发送邮件通知",
    "非新员工到岗后，部门负责人须在2个工作日内完成确认","订单取消后15分钟内不自动释放库存",
    "超过24小时未支付的订单不自动关闭","超过24小时已支付的订单自动关闭","未支付成功后30分钟内可以退款",
    "用户支付后30分钟内不可以不申请退款","用户支付后30分钟内可以退款但需审批",
    "申请提交后不进入待确认状态，申请人可主动撤回","提交后并非无需主管审批",
    "新员工到岗后，业务主管无须在2个工作日内完成确认","用户支付成功后30分钟内可申请退款，人工支付除外",
])
def test_incomplete_opposite_or_calendar_does_not_generate_a_similar_case(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("raw", [WINDOW,CLOSE,NOTICE,COUNT,SCHEDULE,DUE,EXCLUDED,STATE,WAIVE])
def test_time_claim_reaches_actual_review_without_automatic_approval(api,raw):
    rows = matrix(raw)
    for r in rows:
        case=FunctionalCase(**r.case(raw,raw))
        if not r.exploratory:
            assert not _validate_case(case,verified_quote=raw)
    c,_=api
    rid,points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)
    approve_all(c,points,cases)
    result=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert result["covered"]==result["planned"]==sum(not r.exploratory for r in rows)
    assert result["exploratory_reviewed"]==result["exploratory"]==sum(r.exploratory for r in rows)
    assert result["unmapped"]==result["unmatched_cases"]==0


def test_window_overlap_blocks_both_sides_while_two_disjoint_ranges_are_not_invented():
    issue=review_source("支付后30分钟内可以申请退款。支付后15分钟内禁止申请退款。")
    assert issue.conflicts and not issue.eligible
    both=review_source("支付后30分钟内可以申请退款。支付超过30分钟后禁止申请退款。")
    assert not both.conflicts and len(both.eligible)==2


def test_days_and_deadline_are_independently_reviewable():
    days, deadline = matrix(DUE)
    assert not days.exploratory and deadline.exploratory
    assert deadline.data["距截止秒数"] == [-1,0,1]
    assert "部门负责人" in str(deadline.steps) and "工作日" in str(deadline.steps)
    assert "是否" in deadline.question and not deadline.outcome
    assert all(mark in str(deadline.steps) for mark in ["提前 1 秒","恰好","超过 1 秒"])


def test_timeout_can_be_executed_without_reading_the_case_title():
    rows=matrix(CLOSE)
    steps=next(str(r.steps) for r in rows if r.data["经过秒数"]==86400)
    assert "恰好等于" in steps and "24 小时" in steps and "86400" in steps


@pytest.mark.parametrize("prefix", ["新规则：","1、","2. ","（3）","- "])
def test_numbering_and_active_label_not_lost_in_the_full_quote(prefix):
    raw=prefix + WAIVE
    row=matrix(raw)[0]
    assert row.basis==raw and "无需主管审批" in row.outcome


@pytest.mark.parametrize("prefix", ["旧版：","下期：","计划：","示例：","暂不支持：","非目标：","如需：","1.3"])
def test_non_target_labels_or_decimal_values_are_not_bullets(prefix):
    assert not structured_plan(prefix+WAIVE).items


@pytest.mark.parametrize("modal", ["禁止","允许"])
def test_explicit_timeout_rule_has_an_action_after_the_strict_cutoff(modal):
    raw="支付超过30分钟后"+modal+"申请退款"
    rows=matrix(raw)
    after=next(r for r in rows if r.data["距事件秒数"]==1801)
    assert "申请退款" in after.outcome and ("不得" in after.outcome) == (modal=="禁止")
    assert all((r.exploratory or "适用" in r.outcome) for r in rows if r.data["距事件秒数"]<=1800)


def test_complementary_windows_only_ask_about_the_unresolved_endpoint():
    a = "支付后30分钟内可以申请退款"
    b = "支付超过1800秒后禁止申请退款"
    raw = a + "。" + b
    rows = [r for q in [a,b] for r in structured_plan(q,raw).items]
    assert len(rows)==3
    inside,exact,outside=sorted(rows,key=lambda r:r.data["距事件秒数"])
    assert inside.basis==a and outside.basis==b
    assert "允许" in inside.outcome and "不得" in outside.outcome
    assert exact.exploratory and exact.data["距事件秒数"]==1800
    for prefix in ["旧版：","暂不支持：","示例：","\n## 需求背景\n"]:
        plan=structured_plan(a,a+"。"+prefix+b)
        assert len(plan.items)==3 and plan.items[-1].exploratory


@pytest.mark.parametrize("changed", [
    "签收超过30分钟后禁止申请退款","支付超过40分钟后禁止申请退款",
    "支付超过30分钟后禁止申请退货","支付超过30天后禁止申请退款",
])
def test_different_events_units_actions_or_limits_cannot_answer_a_window_question(changed):
    a="支付后30分钟内可以申请退款"
    rows=structured_plan(a,a+"。"+changed).items
    assert len(rows)==3 and rows[-1].exploratory



@pytest.mark.parametrize("raw", [
    "计划支付后5分钟内可撤销", "计划支付后5分钟内可以撤销", "拟在申请成功后自动发送短信通知",
    "拟每小时自动同步一次", "计划每小时自动同步一次","计划提交后无需主管审批",
    "希望申请成功后自动发送短信通知", "后续版本每小时自动同步一次", "下期连续失败3次后需要重新登录",
    "用户反馈支付后5分钟内可撤销","建议用户支付后5分钟内可以申请退款","可能每小时自动同步一次",
])
def test_temporal_idea_is_not_an_approved_requirement(raw):
    assert not supported_quotes(raw)
    assert not structured_plan(raw).items


@pytest.mark.parametrize("raw", [
    "计划任务每小时自动同步一次", "付款计划提交后需要主管审批",
    "计划单提交后必须主管审批", "用户支付后5分钟内可以撤销", "申请成功后自动发送短信通知",
])
def test_business_object_named_plan_is_not_a_tentative_release(raw):
    assert supported_quotes(raw) == [raw]


@pytest.mark.parametrize("phrase", ["每2分钟自动同步一次","每半小时自动同步两次"])
def test_sync_compares_target_per_period_and_other_actions_do_not_assume_a_receiver(phrase):
    row=matrix(phrase)[0]
    assert row.data["源版本"]==[1,2,3]
    assert "接收" in str(row.steps) and "版本" in row.outcome and "补" in row.outcome
    assert "重试" in str(row.steps) and "起算" in row.question
    assert "源版本" not in matrix(phrase.replace("同步","清理"))[0].data
