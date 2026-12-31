"""事件顺序用受控时间与已知的模拟处理结果核对，不构造真实支付请求。"""
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

RISK = "风控拦截必须在用户提交支付前返回，不得在渠道收银界面弹出后再拒绝，避免用户已完成付款却被平台拦截"
GATE = "渠道回调接入统一网关，处理流程依次为：验签、解析报文、按渠道编码与渠道交易号查询本地支付单、幂等判断、金额校验、状态更新、返回渠道应答"
FAIL = "验签失败的请求直接返回失败应答并记录安全告警，不得更新任何业务状态"
BUDGET = "回调处理必须在 500 毫秒内返回应答，耗时的后续动作（发货通知、积分发放、消息推送）通过消息队列异步执行，不得阻塞应答"
SEARCH = "主动查单用于覆盖回调丢失、回调延迟与结果未知三类情况，触发时机包括：支付单进入支付中状态后 30 秒未收到回调；渠道下单返回结果未知；用户在结果页点击“我已支付”"
PREFERRED = "查单结果的处理优先级高于本地缓存状态"
DECIDE = "当查单返回成功而支付单仍为支付中时，直接按支付成功处理；当查单返回已关闭或不存在而支付单为支付中时，将支付单置为失败并允许用户重新支付"
STATES = "支付结果页仅展示三种状态：支付成功、支付结果确认中、支付失败"
UNKNOWN = "禁止在结果未确认时展示失败"
POLL = "展示“支付结果确认中”时，页面每 3 秒调用一次结果查询接口，最多轮询 10 次，仍无结果时提示“支付结果确认中，请稍后在订单列表查看”，并禁止用户重复支付"
SUCCESS = "支付成功后结果页展示订单号、支付金额、支付方式与“查看订单”入口"
RETRY = "支付失败时展示失败原因文案，并提供“重新支付”入口，重新支付沿用原订单，不新建订单"
BOTH = "同一订单在不同渠道同时支付成功（用户在多端重复操作）时，以先到达的回调为有效支付，后到的支付单自动发起原路退款，退款金额为该笔支付的实付金额全额，退款原因标记为重复支付，并向用户发送退款通知短信"
ALL=(RISK,GATE,FAIL,BUDGET,SEARCH,PREFERRED,DECIDE,STATES,UNKNOWN,POLL,SUCCESS,RETRY,BOTH)


@pytest.mark.parametrize("raw",ALL)
def test_approved_receipt_cases_reuse_exact_source_in_worksheet_without_executions(api,raw):
    rows=items(raw)
    c,sessions=api
    rid,pts,ids=prepare(api,raw+"。")
    assert len(pts)==1 and len(ids)==len(rows)
    with sessions() as db:
        assert not db.query(Execution).count()
        for r in db.query(TestCase):
            assert r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"]==raw
            assert not any("条件分支" in msg for msg in r.quality_issues) or r.reasoning_type=="unknown"
    approve_all(c,pts,ids)
    report=progress(c,rid,collect=True)
    check=report["source_coverage"]["checks"]
    assert check["covered"]==check["planned"]>0 and not check["unmatched_cases"]
    assert len(report["bundle"]["items"])==len(ids)


def test_capture_order_is_not_assumed_to_be_submit_or_handler_return_order():
    risk=items(RISK)
    assert any("提交" in str(r.steps) and "前" in r.outcome and "风控" in r.outcome for r in risk)
    gate=items(GATE)
    ordered=next(r for r in gate if "顺序" in r.outcome)
    sequence=["验签","解析报文","查询本地支付单","幂等判断","金额校验","状态更新","返回渠道应答"]
    assert all(ordered.outcome.index(x)<ordered.outcome.index(y) for x,y in zip(sequence,sequence[1:]))
    assert any("渠道编码" in str(r.data) and "渠道交易号" in str(r.data) for r in gate)
    fail=items(FAIL)
    for effect in ("失败应答","告警","不变"):
        assert any(effect in r.outcome for r in fail)
    assert len(fail)>=3 and all("模拟" in r.setup for r in fail)


@pytest.mark.parametrize("n,unit,ms",[("500","毫秒",500),("3","秒",3000),("750","毫秒",750)])
def test_receipt_response_is_measured_separately_from_async_tasks(n,unit,ms):
    rows=items(BUDGET.replace("500 毫秒",n+unit))
    assert any(r.data.get("模拟耗时毫秒")==ms-1 and "应答" in r.outcome for r in rows)
    assert any(r.data.get("模拟耗时毫秒")==ms and r.exploratory for r in rows)
    assert any(r.data.get("模拟耗时毫秒")==ms+1 and "超出" in r.outcome for r in rows)
    for action in ("发货通知","积分发放","消息推送"):
        assert any(action in str(r.data) and "队列" in r.outcome and "应答" in r.outcome and
                   r.data.get("阻塞毫秒",0)>ms for r in rows)


@pytest.mark.parametrize("seconds",[10,30,45])
def test_all_three_triggers_for_order_inquiry(seconds):
    rows=items(SEARCH.replace("30",str(seconds)))
    assert any(r.data.get("未收到回调秒")==seconds and "支付中" in "".join(r.steps) for r in rows)
    assert any("未知" in str(r.data) and "查单" in r.outcome for r in rows)
    assert any("我已支付" in str(r.data) and "查单" in r.outcome for r in rows)
    assert all("已支付状态" not in r.outcome for r in rows)


def test_inquiry_overrides_cache_without_inventing_an_unstated_result():
    priority=items(PREFERRED)
    assert any("缓存" in r.outcome and "查单" in r.outcome and "回查" in str(r.steps) for r in priority)
    rows=items(DECIDE)
    for result in ("成功","已关闭","不存在"):
        row=next(r for r in rows if r.data.get("查单返回")==result)
        if result=="成功":
            assert "支付成功" in row.outcome and "重新支付" not in row.outcome
        else:
            assert "失败" in row.outcome and "重新支付" in row.outcome
    assert all("支付中" in str(r.data) for r in rows)


@pytest.mark.parametrize("n,interval",[(10,3),(3,1),(1,10),(25,6)])
def test_bounded_polling_does_not_quietly_assume_first_tick_or_final_failure(n,interval):
    msg="确认中， 请前往记录页"
    raw=POLL.replace(" 3 秒",f" {interval} 秒").replace("10 次",f"{n} 次").replace("支付结果确认中，请稍后在订单列表查看",msg)
    rows=items(raw)
    end=next(r for r in rows if r.data.get("轮询上限")==n and "无结果" in str(r.data))
    assert end.data["间隔秒"]==interval and msg in end.outcome and "重复支付" in end.outcome
    assert "失败" not in end.outcome and "首" in end.question
    if n>1:
        assert any(r.data.get("第几次返回结果")==n-1 and "耗尽" in r.outcome for r in rows)


def test_page_states_and_retry_reuse_one_order():
    states=items(STATES)
    assert {r.data.get("显示状态") for r in states} >= {"支付成功","支付失败","支付结果确认中"}
    unknown=items(UNKNOWN)
    assert all("失败" in r.outcome and ("不得" in r.outcome or "禁止" in r.outcome) for r in unknown)
    success=items(SUCCESS)
    assert all(any(word in r.outcome for r in success) for word in ("订单号","支付金额","支付方式","查看订单"))
    retry=items(RETRY)
    assert any("不新建" in r.outcome and "回查" in "".join(r.steps) for r in retry)
    assert any("失败原因" in r.outcome and "重新支付" in r.outcome for r in retry)


def test_late_receipt_is_refunded_in_full_to_its_own_channel():
    rows=items(BOTH)
    firsts=set()
    for r in rows:
        if not r.outcome:
            continue
        d=r.data
        assert d["到账顺序"]!=d["回调先后"]
        first,second=d["回调先后"]
        firsts.add(first)
        assert Decimal(d["实付金额"][first])!=Decimal(d["实付金额"][second])
        assert first in r.outcome and second in r.outcome and d["实付金额"][second] in r.outcome
        assert all(k in r.outcome for k in ("全额","原路","重复支付","短信"))
        assert "回查" in "".join(r.steps)
    assert len(firsts)==2
    assert any(r.exploratory and "同时" in r.question for r in rows)


@pytest.mark.parametrize("raw",[
    RISK.replace("必须","无需"), "已废弃"+RISK, GATE.replace("验签、解析报文","解析报文、验签"),
    FAIL.replace("不得","可以"),FAIL.replace("失败的","成功的"),
    BUDGET.replace("500","0"),BUDGET.replace("异步","同步"),BUDGET.replace("不得","允许"),
    SEARCH.replace("三类","四类"),SEARCH.replace("未收到","已收到"),PREFERRED.replace("高于","低于"),
    DECIDE.replace("支付中","已关闭"),STATES.replace("三种","两种"),
    "并非"+UNKNOWN,"不再"+UNKNOWN, POLL.replace("10 次","0 次"),POLL.replace("禁止","允许"),
    POLL.replace("一次","两次"), "不再要求"+SUCCESS, RETRY.replace("不新建","新建"),
    BOTH.replace("先到达","后到达"), BOTH.replace("全额","一半"), BOTH.replace("原路","余额"),
])
def test_negative_or_incomplete_workflow_does_not_imply_a_payment_result(raw):
    assert not structured_plan(raw,raw).items


@pytest.mark.parametrize("raw",[
    BUDGET.replace("发货通知、积分发放、消息推送","通知用户、库存更新"),
    BUDGET.replace("回调处理必须","回调处理须").replace("500 毫秒","两秒"),
    SEARCH.replace("30 秒","两分钟"), SEARCH.replace("用于覆盖回调丢失、回调延迟与结果未知三类情况，",""),
    DECIDE.replace("已关闭或不存在","不存在或已关闭"),
    STATES.replace("三种","3种").replace("支付成功、支付结果确认中、支付失败","支付失败、支付成功、支付结果确认中"),
    POLL.replace(" 3 秒","两分钟").replace(" 10 次","三次"),
    BOTH.replace("（用户在多端重复操作）",""),
])
def test_callback_grammar_survives_alternate_delays_and_order(raw):
    rows=items(raw)
    if "库存更新" in raw:
        assert all(any(name in r.outcome for r in rows) for name in ("通知用户","库存更新"))
        assert not any("发货通知" in r.outcome for r in rows)


@pytest.mark.parametrize("a,b",[
    (BUDGET,BUDGET.replace("500 毫秒","1 秒")),(SEARCH,SEARCH.replace("30 秒","2 分钟")),
    (POLL,POLL.replace("订单列表","订单 列表")), (POLL,POLL.replace("3 秒","3 分钟")),
])
def test_receipt_text_and_timing_conflicts(a,b):
    from app.requirement.preparation_rules import review_source
    state=review_source(a+"。"+b+"。")
    assert state.conflicts and not state.eligible and set(state.pending)=={a,b}
