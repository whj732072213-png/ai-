"""模型、支付与通知仅使用模拟调用，输入、尝试和副作用分别核对。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

TIMEOUT="模型调用超时时间设置为 15 秒"
RETRY="仅当模型调用出现网络异常或服务端 5xx 时自动重试一次，重试仍失败则返回统一失败提示"
FAST="稳定性方面，模型服务异常时自动重试一次，重试后仍失败则快速失败并返回明确提示，不出现请求长时间挂起"
NOCHANNEL="不满足幂等条件的渠道（如部分扫码支付渠道）不得自动重试，避免生成多笔渠道单"
CHANNEL="渠道下单仅对满足幂等条件的渠道做自动重试，重试次数为 1 次，重试间隔 1 秒"
REFUND="渠道退款失败时按 5 分钟、30 分钟、120 分钟三次间隔重试，三次均失败后置为退款失败并告警，转人工处理"
TERMINAL="安全审核不通过属于终态错误，不触发重试，不占用模型调用配额，也不写入摘要历史"
PRE="原文在进入模型前须经内容安全审核"
THRESHOLD="超过阈值时终止本次生成并返回“生成摘要超时，请稍后重试”，前端允许用户重新提交"
PERF="性能方面，正常长度文本的请求，95% 响应耗时不超过 8 秒，超时率不高于 1%"
EXAMPLES="异常层面，模拟模型响应超过 15 秒触发 504 提示；模拟首次调用失败、重试成功时用户侧无感知；两次均失败时返回 500 提示"


def checks(raw):
    assert review_source(raw+"。").eligible == [raw]
    plan=structured_plan(raw, raw)
    assert plan.items and not plan.unmapped and any(x.outcome for x in plan.items)
    for x in plan.items:
        assert x.data and x.basis and x.basis in raw and "核对对象" not in x.data
        assert len(x.steps)>=2 and (x.outcome or x.question) and x.outcome!=raw
        assert any(w in x.setup for w in ["隔离","模拟"])
    return plan.items


@pytest.mark.parametrize("service",["模型调用","消息服务","渠道查询","支付中心向渠道发起下单请求，"])
@pytest.mark.parametrize("n,unit,ms",[(3,"秒",3000),(12,"秒",12000),(750,"毫秒",750),(2,"分钟",120000)])
def test_correct_timeout_start_and_conversion_without_inventing_error_codes(service,n,unit,ms):
    rows=checks(f"{service}超时时间设置为 {n} {unit}")
    assert {r.data["延迟毫秒"] for r in rows} >= {ms-1,ms,ms+1}
    assert all(r.data["时限毫秒"]==ms and service.rstrip("，") in str(r.steps) for r in rows)
    assert any(x.data["延迟毫秒"]==ms and x.exploratory for x in rows)
    assert not any(w in x.outcome for x in rows for w in ("504","500 错误","自动重试","必须成功"))


@pytest.mark.parametrize("amount,word",[(1,"一"),(2,"2"),(3,"三")])
def test_only_qualified_failures_retry_and_stop_after_recovery(amount,word):
    rows=checks(RETRY.replace("一次",word+"次"))
    for reason in ("网络异常","5xx"):
        group=[r for r in rows if reason in str(r.data)]
        assert any(r.data["尝试次数"]==amount+1 and "失败提示" in r.outcome for r in group)
        assert any("成功" in str(r.data) and r.data["尝试次数"]==2 and "成功" in r.outcome for r in group)
    assert any(r.data["尝试次数"]==1 and "4" in str(r.data) and "不" in r.outcome for r in rows)
    assert all("重试" in str(r.steps) and "超时" not in r.outcome for r in rows)


def test_quick_failure_is_not_a_made_up_duration():
    rows=checks(FAST)
    assert any("快速" in r.question or "时限" in r.question for r in rows)
    assert all("秒" not in r.outcome for r in rows)


@pytest.mark.parametrize("n,delay",[(1,1),(2,3),(3,15)])
def test_channel_qualification_is_not_an_unconditional_retry(n,delay):
    rows=checks(CHANNEL.replace("1 次",f"{n} 次").replace("1 秒",f"{delay} 秒"))
    assert any(x.data["幂等条件"]=="满足" and x.data["重试间隔秒"]==delay and
               x.data["尝试次数"]==n+1 for x in rows)
    assert any(x.data["幂等条件"]=="不满足" and x.data["尝试次数"]==1 for x in rows)
    blocked=checks(NOCHANNEL)
    assert all(x.data["尝试次数"]==1 and "自动重试" in x.outcome for x in blocked)


@pytest.mark.parametrize("times",[(5,30,120),(1,3,8),(10,25,60)])
def test_retry_windows_count_gaps_from_each_failure_not_from_initial_request(times):
    raw=REFUND.replace("5 分钟、30 分钟、120 分钟","、".join(str(n)+"分钟" for n in times))
    rows=checks(raw)
    exhausted=next(x for x in rows if x.data["尝试次数"]==4 and "告警" in x.outcome)
    assert exhausted.data["距上次失败秒"]==[n*60 for n in times]
    assert exhausted.data["累计秒"]==[sum(times[:i])*60 for i in range(1,4)]
    assert "人工" in exhausted.outcome and "退款失败" in exhausted.outcome
    assert any(r.data["尝试次数"]==2 and "成功" in r.outcome for r in rows)


def test_no_side_effect_is_inferred_from_a_finished_error_and_no_model_is_contacted():
    terminal=checks(TERMINAL)
    assert len(terminal)>=3
    for marker in ("重试","配额","历史"):
        assert any(marker in r.outcome and marker in "".join(r.steps) for r in terminal)
    assert all("不通过" in str(r.data) for r in terminal)
    before=checks(PRE)
    assert any("审核" in r.outcome and "模型" in r.outcome for r in before)
    assert not any("配额" in r.outcome for r in before)
    over=checks(THRESHOLD)
    assert any("生成摘要超时，请稍后重试" in r.outcome for r in over)
    assert any("阈值" in r.question for r in over)
    assert all("15" not in r.outcome for r in over)


@pytest.mark.parametrize("ratio,timeout",[(95,1),(98,2),(90,5)])
def test_two_separate_sample_populations_not_an_average(ratio,timeout):
    raw=PERF.replace("95%",f"{ratio}%").replace("1%",f"{timeout}%")
    rows=checks(raw)
    fast=[r for r in rows if "限时内数量" in r.data]
    late=[r for r in rows if "超时数量" in r.data]
    assert {r.data["限时内数量"] for r in fast} >= {ratio,ratio-1}
    assert {r.data["超时数量"] for r in late} >= {timeout,timeout+1}
    for r in fast+late:
        assert r.data["样本量"]==100 and "平均" not in r.outcome
        assert "正常长度" in r.question and "回查" in "".join(r.steps)
    assert any("不满足" in r.outcome for r in late) and any("不满足" in r.outcome for r in fast)


def test_example_status_codes_are_not_swapped():
    rows=checks(EXAMPLES)
    assert len(rows)>=3
    assert any("504" in r.outcome and "15" in str(r.data) for r in rows)
    assert any("500" in r.outcome and "失败" in str(r.data) for r in rows)
    assert any("无感知" in r.outcome and "成功" in str(r.data) for r in rows)


@pytest.mark.parametrize("raw",[TIMEOUT,RETRY,FAST,CHANNEL,NOCHANNEL,REFUND,TERMINAL,PRE,THRESHOLD,PERF,EXAMPLES])
def test_offline_approval_and_reuse_preserve_failures_and_side_effects(api,raw):
    c,sessions=api
    rid,points,ids=prepare(api,raw+"。")
    assert len(points)==1 and len(ids)==len(checks(raw))
    with sessions() as db:
        assert not db.query(Execution).count()
        assert all(r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"]==raw
                   for r in db.query(TestCase))
    approve_all(c,points,ids)
    report=progress(c,rid,collect=True)
    state=report["source_coverage"]["checks"]
    assert state["covered"]==state["planned"]>0 and not state["unmatched_cases"]
    assert len(report["bundle"]["items"])==len(ids)


@pytest.mark.parametrize("raw", [
    TIMEOUT.replace("15","0"),TIMEOUT.replace("15","-1"),TIMEOUT.replace("秒","个工作日"),
    "原先"+TIMEOUT,"并非"+PRE,"尚未确认"+PRE, "不再要求"+PRE,
    RETRY.replace("仅当","即使"), RETRY.replace("一次","零次"), "计划"+RETRY,
    RETRY.replace("或","且"), RETRY.replace("自动重试","不得自动重试"),
    CHANNEL.replace("满足","不满足"),CHANNEL.replace("1 秒","0 秒"),
    "并非"+NOCHANNEL, "不再要求"+NOCHANNEL, NOCHANNEL.replace("不得","可以"),
    REFUND.replace("三次均","两次均"), REFUND.replace("30 分钟","0 分钟"),
    TERMINAL.replace("不触发","可触发"), TERMINAL.replace("不占用","占用"),
    PERF.replace("95%","105%"), PERF.replace("不超过","超过"),
    THRESHOLD.replace("超过","未超过"), THRESHOLD.replace("允许","不允许"),
])
def test_reversed_unusable_or_qualified_outcomes_do_not_inherit_an_oracle(raw):
    assert not structured_plan(raw,raw).items


@pytest.mark.parametrize("raw", [
    "消息服务超时为两秒", "3. 渠道调用的超时时间为1分钟",
    "仅当短信服务出现网络异常或服务端5XX时自动重试两次，重试后仍失败则返回失败提示",
    "仅当模型调用出现网络异常时自动重试1次，重试仍失败则返回失败提示",
    "渠道支付仅对满足幂等条件的渠道自动重试，重试次数为二次，重试间隔为两秒",
    "不满足幂等条件的渠道禁止自动重试",
    "渠道退款失败后按30秒、1分钟两次间隔重试，两次均失败后置为退款失败并告警，转人工处理",
    "内容安全审核未通过时不触发重试", "安全审核不通过时不写入摘要历史",
    "超过阈值时终止本次生成并返回“请稍候， 请重试”，前端允许用户重新提交",
])
def test_service_grammar_can_retain_separate_effects_and_alternate_amounts(raw):
    rows=checks(raw)
    if "请稍候" in raw:
        assert any("请稍候， 请重试" in r.outcome for r in rows)
    if raw.endswith(("重试","历史")):
        assert all("配额" not in r.outcome for r in rows)


@pytest.mark.parametrize("raw", [
    "客户提到"+TIMEOUT, "下个版本"+TIMEOUT, "假如"+TIMEOUT, "本期不支持"+PRE,
    "短信未调用超时为3秒", TIMEOUT.replace("15","1 5"), "6.5秒超时为1分钟",
    REFUND.replace("分钟、30","分、30"), "个人客户"+CHANNEL, "仅渠道甲"+CHANNEL,
    "仅当模型调用出现网络异常时可能自动重试1次，重试仍失败则返回失败提示",
    "仅当模型调用出现网络异常时自动重试100次，重试仍失败则返回失败提示",
    "超过阈值时终止本次生成并返回“”，前端允许用户重新提交",
    "超过阈值时终止本次生成并返回“ ”，前端允许用户重新提交",
])
def test_incomplete_or_unbounded_retry_examples_are_not_guessed(raw):
    assert not structured_plan(raw,raw).items



@pytest.mark.parametrize("left,right", [
    (TIMEOUT,TIMEOUT.replace("15 秒","2 分钟")),
    (TIMEOUT,"模型调用超时时间为15500毫秒"),
    (CHANNEL,CHANNEL.replace("间隔 1 秒","间隔 1 分钟")),
    (RETRY,RETRY.replace("或服务端 5xx","")),
    (EXAMPLES,EXAMPLES.replace("504","503")),
    (REFUND,REFUND.replace("30 分钟","30 秒")),
    (THRESHOLD,THRESHOLD.replace("，请稍后重试","请稍后重试")),
    (THRESHOLD,THRESHOLD.replace("，请稍后重试","， 请稍后重试")),
])
def test_changed_retry_parameters_and_exact_messages_cannot_be_confirmed(left,right):
    from app.requirement.semantic_review import assess_expectation
    blocked=review_source(left+"。"+right+"。"+PRE+"。")
    assert blocked.eligible==[PRE] and set(blocked.pending)=={left,right} and len(blocked.conflicts)==1
    for expected, edited in ((left,right),(right,left)):
        review=assess_expectation(expected,expected,edited)
        assert not review["eligible"] and review["verdict"]=="conflict"


@pytest.mark.parametrize("left,right", [
    (TIMEOUT,TIMEOUT.replace("15 秒","15000 毫秒")),
    (TIMEOUT,"消息服务超时时间设置为 2 分钟"),
    (CHANNEL,CHANNEL.replace("渠道下单","渠道查询").replace("1 秒","3 秒")),
    (RETRY,RETRY.replace("模型调用","消息服务").replace("一次","三次")),
    (RETRY,RETRY.replace("网络异常或服务端 5xx","服务端5XX或网络异常")),
    (REFUND,REFUND.replace("30 分钟","1800 秒")),
    (TERMINAL,"安全审核不通过时不重试"),
])
def test_distinct_targets_complementary_effects_and_equivalent_durations(left,right):
    state=review_source(left+"。"+right+"。")
    assert not state.conflicts and state.eligible==[left,right]
