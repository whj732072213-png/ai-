"""隔离支付通道。分清同一事件的各实体、时序与金额，不能靠一次响应推断全部结果。"""
from datetime import date,timedelta
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.casegen.functional import FunctionalCase, _validate_case
from app.models import Execution, TestCase
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_contract_intent import AGGREGATE, CALLBACK, CHECKOUT
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

MISMATCH = "回调金额与支付单应付金额不一致时，支付单状态不变，标记为金额异常并转入人工核查队列，同时向运营发送告警"
DUPLICATE = "回调重复推送时，若支付单已是成功态，直接返回成功应答，不重复执行后续动作"
LATE = ("若在关单动作执行期间收到支付成功回调，按超时后支付成功处理：支付单保留成功状态以供对账，"
        "订单不恢复为已支付，自动发起全额退款，退款在 7 个工作日内原路退回，同时补偿用户一张与本次优惠等额的优惠券，补偿券有效期 30 天")


@pytest.mark.parametrize("team,flag,queue", [
    ("运营","金额异常","人工核查"), ("财务","金额差异","人工复核"), ("风控","金额不符","人工核对"),
])
def test_amount_mismatch_both_sides_and_independent_effects(team,flag,queue):
    raw=MISMATCH.replace("运营",team).replace("金额异常",flag).replace("人工核查",queue)
    rows=matrix(raw)
    assert len(rows)>=5
    state=[r for r in rows if "状态不变" in r.outcome]
    assert {Decimal(r.data["回调金额"])-Decimal(r.data["应付金额"]) for r in state}=={Decimal("-.01"),Decimal(".01")}
    for r in rows:
        if not r.exploratory:
            assert Decimal(r.data["回调金额"])!=Decimal(r.data["应付金额"])
            assert "回调" in str(r.steps) and "支付单" in str(r.steps)
    assert any(flag in r.outcome and "标记" in str(r.steps) for r in rows)
    assert any(queue+"队列" in r.outcome and "查询" in str(r.steps) for r in rows)
    assert any(team in r.outcome and "告警" in r.outcome and "接收" in str(r.steps) for r in rows)
    assert all("自动退款" not in r.outcome and "支付失败" not in r.outcome for r in rows)


@pytest.mark.parametrize("mode", ["支付中","待支付"])
def test_prepayment_response_and_state_are_not_payment_success(mode):
    rows=matrix(CHECKOUT.replace("置为支付中","置为"+mode))
    assert len(rows)>=3 and all("已支付" not in r.outcome for r in rows)
    assert any("预支付" in str(r.steps) and "凭证" in r.outcome and "关联" in str(r.steps) for r in rows)
    assert any(mode in r.outcome and "回查" in str(r.steps) for r in rows)
    assert any("收银" in r.outcome and "前端" in str(r.steps) for r in rows)


def test_asynchronous_order_uses_only_stubbed_authorized_channel_and_does_not_invent_target_states():
    rows=matrix(CALLBACK)
    assert len(rows)>=2
    gate=next(r for r in rows if "验签" in r.outcome)
    assert all(s in str(gate.steps) for s in ("异步","回调","验签","去重","金额","顺序"))
    both=next(r for r in rows if "订单" in r.outcome and "支付单" in r.outcome and r!=gate)
    assert "回查" in str(both.steps) and "关联" in str(both.steps)
    assert "已支付" not in str([r.outcome for r in rows]) and not any("私钥" in str(r) for r in rows)


@pytest.mark.parametrize("deadline,valid", [(7,30),(3,15),(10,90)])
def test_close_payment_race_has_independent_financial_and_compensation_checks(deadline, valid):
    raw=LATE.replace(" 7 ",f" {deadline} ").replace(" 30 ",f" {valid} ")
    rows=matrix(raw)
    resolved=[r for r in rows if not r.exploratory]
    assert len(resolved)>=6
    for r in resolved:
        assert "关单" in str(r.steps) and "回调" in str(r.steps)
        assert r.data["关单开始秒"] < r.data["成功回调秒"] < r.data["关单结束秒"]
        assert "模拟" in r.setup or "隔离" in r.setup
    assert any("支付单" in r.outcome and "保留成功" in r.outcome and "对账" in str(r.steps) for r in resolved)
    assert any("订单不恢复为已支付" in r.outcome for r in resolved)
    refund=next(r for r in resolved if "自动" in r.outcome and "全额退款" in r.outcome)
    assert Decimal(refund.data["实付金额"])==Decimal(refund.data["应退金额"])>0
    returned=next(r for r in resolved if "原路" in r.outcome)
    assert str(deadline) in returned.outcome and "工作日" in returned.outcome and "日历" in str(returned.steps)
    assert "到账" in str(returned.steps) and "发起" in str(returned.steps)
    start=date.fromisoformat(returned.data["起始日"])
    end=date.fromisoformat(returned.data["次工作日起算示例"])
    working=[start+timedelta(days=i+1) for i in range((end-start).days)]
    assert len([d for d in working if d.weekday()<5 and d.isoformat() not in returned.data["模拟休息日"]])==deadline
    coupon=next(r for r in resolved if "一张" in r.outcome)
    assert Decimal(coupon.data["本次优惠"])==Decimal(coupon.data["补偿券金额"])>0
    assert Decimal(coupon.data["实付金额"])!=Decimal(coupon.data["补偿券金额"])
    assert any(f"{valid} 天" in r.outcome and "有效期" in r.outcome and "回查" in str(r.steps) for r in resolved)
    assert any(r.exploratory and "起算" in r.question and str(valid) in str(r.data) for r in rows)


def test_removing_the_coupon_requirement_does_not_add_a_coupon_check():
    raw=LATE.split("，同时补偿")[0]
    rows=matrix(raw)
    assert len(rows)>=4 and all("补偿券" not in str(r) for r in rows)


def test_order_aggregate_never_confuses_refunds_with_payment_status():
    rows=matrix(AGGREGATE)
    success=[r for r in rows if "应为已支付" in r.outcome]
    assert success and any(len(r.data["支付单状态"])>=2 and set(r.data["支付单状态"])=={"成功","关闭"} for r in success)
    closed=next(r for r in rows if r.data.get("支付单状态")==["关闭","关闭"] and not r.exploratory)
    assert "待支付" in closed.outcome and "已关闭" in closed.outcome and "或" not in closed.outcome
    assert any(r.exploratory and "待支付" in r.question and "已关闭" in r.question for r in rows)
    assert any("退款状态标识" in r.outcome and "支付状态" in r.outcome and "分离" in r.outcome for r in rows)


def test_response_and_effects_after_success_are_checked_independently():
    rows=matrix(DUPLICATE)
    assert any("应答" in r.outcome and "成功" in r.outcome for r in rows)
    effects=next(r for r in rows if r.kind=="idempotency" and "后续动作" in r.outcome)
    assert "已成功" in str(effects.steps) and "新增" in str(effects.steps)
    assert all("同一" in str(r.steps) and r.data["支付单初态"]=="成功" for r in rows)
    assert any(r.data["重复次数"]>=2 and "同时" in str(r.steps) for r in rows)
    assert all("200" not in r.outcome for r in rows)


@pytest.mark.parametrize("raw",[MISMATCH,CHECKOUT,CALLBACK,LATE,AGGREGATE,DUPLICATE])
def test_full_isolated_payment_chain_preserves_the_raw_rule_and_review_gates(api,raw):
    rows=matrix(raw)
    for row in rows:
        if not row.exploratory:
            assert not _validate_case(FunctionalCase(**row.case(raw,raw)),verified_quote=raw)
        assert "隔离" in row.setup or "模拟" in row.setup
    c,sessions=api
    assert supported_quotes(raw)==[raw]
    rid, points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)
    with sessions() as db:
        assert not db.query(Execution).count()
        assert all(r.status=="needs_review" and r.evidence[0]["quote"]==raw==r.expected_result for r in db.query(TestCase))
    approve_all(c,points,cases)
    proof=progress(c,rid,collect=True)
    checks=proof["source_coverage"]["checks"]
    assert checks["covered"]==checks["planned"]==sum(not r.exploratory for r in rows)
    assert checks["exploratory_reviewed"]==checks["exploratory"]==sum(r.exploratory for r in rows)
    assert checks["unmapped"]==0 and checks["unmatched_cases"]==0
    assert len(proof["bundle"]["items"])==len(rows)


@pytest.mark.parametrize("raw",[
    MISMATCH.replace("不一致","一致"), MISMATCH.replace("不变","变为失败"),MISMATCH.replace("转入","不转入"),
    MISMATCH.replace("向运营","不向运营"),MISMATCH.replace("金额异常","无异常"),
    DUPLICATE.replace("已是成功态","未成功"),DUPLICATE.replace("不重复","仍重复"),
    CHECKOUT.replace("支付中心","未知主体"), CHECKOUT.replace("获取","未获取"),
    CHECKOUT.replace("置为","不置为"),CALLBACK.replace("后更新","前更新"),
    "旧版"+CALLBACK,LATE.replace("执行期间","执行之前"),LATE.replace("全额","部分"),
    LATE.replace("不恢复为","恢复为"),LATE.replace("工作日内","小时内"),LATE.replace("一张","两张"),
    LATE.replace("等额","双倍"),LATE.replace(" 7 "," 0 "),AGGREGATE.replace("任一","全部"),
    AGGREGATE.replace("无成功","有成功"), AGGREGATE.replace("分离存储","合并存储"),
    "示例："+MISMATCH,"若客户特殊授权，"+DUPLICATE,
])
def test_a_similar_reversed_or_incomplete_rule_never_inherits_financial_expectations(raw):
    assert not structured_plan(raw).items
