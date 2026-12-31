"""事件的主体、对象、触发时间和回查证据要在原文到用例之间保持一致。"""
from decimal import Decimal
from itertools import product

import pytest

from app.models import Execution, TestCase
from app.requirement.preparation import preview_text
from app.requirement.semantic_review import quote_preserves_scope
from tests.test_design_fee_and_routing import concrete, plan
from tests.test_design_guidance import prepare
from tests.test_preparation import api

EARLY = "已支付订单原先在 5 分钟内核销。现改为 2 分钟内核销，超时只告警，不自动退款。"
CLOSE = "下单后 15 分钟内未支付则自动关单。关单后 2 小时内允许买家申诉，但不得恢复库存占用。"
AGENT = "改版后经销商不得发起尾款退款。仅航次被征用且平台审批通过时，平台可代办。"
MONEY = "优惠券不退回不等于不能退款。部分退货只退该商品实付金额，运费不退。"
REPLAY = "同一订单同一支付流水的成功回调重复到达只记一笔。不同订单即使金额相同也不得合并。"
LATE = "首次回调失败、第二次成功时记账一次。成功之后迟到的失败回调不得把订单改回未支付。"
BATCH = "批量换船只处理已付款且未登船的乘客。已登船的订单跳过。部分失败允许只重试失败项，成功项不得重复出票。"
ORIGINAL = "已确认退票必须原路退回。待确认银行渠道是否走人工处理，预计 48 小时到账。"


@pytest.mark.parametrize("value,unit,seconds,action", [(2,"分钟",120,"核销"),(18,"秒",18,"入账"),(3,"小时",10800,"出票")])
def test_deadline_observations_before_exact_and_after_include_real_side_effects(value,unit,seconds,action):
    raw = EARLY.replace("2 分钟", f"{value} {unit}").replace("核销",action)
    rows = plan(raw)["rows"]
    assert all("5 分钟" not in str(r) for r in rows)
    checks = {r["data"]["经过秒数"]:r for r in rows}
    assert checks[seconds]["exploratory"] and checks[seconds]["question"]
    assert action in checks[seconds-1]["outcome"]
    overdue = checks[seconds+1]
    assert all(word in overdue["outcome"] for word in ["告警","不","自动退款"])
    assert "告警记录" in str(overdue["steps"]) and "退款流水" in str(overdue["steps"])
    if value == 2:
        assert "告警" in checks[180]["outcome"]


@pytest.mark.parametrize("window,role", [(2,"买家"),(5,"会员")])
def test_closing_and_appeal_keep_both_time_origins_and_stock(window,role):
    raw = CLOSE.replace("2 小时",f"{window} 小时").replace("买家",role)
    rows = plan(raw)["rows"]
    assert any(r["data"].get("起点")=="下单" and r["data"]["经过秒数"]>900 and
               "自动关单" in r["outcome"] and "未支付" in str(r["data"]) for r in rows)
    appeals=[r for r in rows if r["data"].get("起点")=="关单"]
    assert {r["data"]["经过秒数"] for r in appeals} >= {window*3600+i for i in (-1,0,1)}
    first = next(r for r in appeals if r["data"]["经过秒数"]==window*3600-1)
    assert role in first["outcome"] and "库存占用" in first["outcome"] and "占用明细" in str(first["steps"])
    assert all(r["exploratory"] for r in appeals if r["data"]["经过秒数"] >= window*3600)


@pytest.mark.parametrize("initiator,agent,approver,fee,event", [
    ("经销商","平台","平台","尾款","航次被征用"),
    ("平台","经销商","经销商","尾款","航次被征用"),
    ("分销商","客服","财务","定金","航班取消"),
])
def test_exception_checks_single_condition_failures_and_actor_swap(initiator,agent,approver,fee,event):
    blocked = f"改版后{initiator}不得发起{fee}退款"
    gate = f"仅{event}且{approver}审批通过时，{agent}可代办"
    raw = "当前"+initiator+"仍可直接退"+fee+"。"+blocked+"。"+gate+"。"
    rows = concrete(raw)
    direct = [r for r in rows if r["data"].get("发起人")==initiator]
    assert direct and all("不得" in r["outcome"] and fee in r["outcome"] and "流水" in str(r["steps"]) for r in direct)
    branches = [r for r in rows if r["data"].get("代办人")==agent]
    assert len(branches)==4
    seen = set()
    for row in branches:
        data = row["data"]
        a, b = data[event], data["审批通过"]
        seen.add((a,b))
        assert data["审批方"]==approver
        assert ("允许代办" if a and b else "不得代办") in row["outcome"]
        assert "退款成功" not in row["outcome"] and "流水" in str(row["steps"])
        assert "当前" not in row["basis"] and blocked in row["basis"] and gate in row["basis"]
    assert seen == set(product((False,True), repeat=2))
    assert not quote_preserves_scope(raw,blocked)
    assert not quote_preserves_scope(raw,gate)


@pytest.mark.parametrize("benefit,cost", [("优惠券","运费"),("代金券","配送费")])
def test_partial_return_uses_actual_receipts_and_does_not_turn_negation_into_refund_denial(benefit,cost):
    rows = concrete(MONEY.replace("优惠券",benefit).replace("运费",cost))
    assert len(rows) >= 2
    for row in rows:
        data = row["data"]
        returned = data["退货商品"]
        assert Decimal(data[returned+"实付"]) == Decimal(data["应退款"]) < Decimal(data[returned+"原价"])
        assert Decimal(data[cost]) > 0
        assert "退款流水" in str(row["steps"]) and benefit in str(row["steps"])
        assert cost in row["outcome"] and "不能退款" not in row["outcome"] and "必须退券" not in row["outcome"]
    assert {r["data"]["退货商品"] for r in rows} >= {"甲","乙"}


@pytest.mark.parametrize("key", ["支付流水","渠道流水","交易号"])
def test_same_amount_another_order_is_not_a_duplicate(key):
    rows = concrete(REPLAY.replace("支付流水",key))
    assert any(r["data"].get("同单重复次数",0) >= 2 and key in str(r["steps"]) and "1 笔" in r["outcome"] for r in rows)
    two = next(r for r in rows if r["data"].get("不同订单数")==2)
    assert two["data"]["甲金额"] == two["data"]["乙金额"]
    assert "分别" in two["outcome"] and all("账" in str(r["steps"]) for r in rows)


def test_arrival_order_and_successful_item_replay():
    rows = concrete(LATE)
    assert any("1 笔" in r["outcome"] and r["data"]["回调顺序"] == ["失败","成功"] for r in rows)
    assert any("未支付" in r["outcome"] and r["data"]["回调顺序"][-2:] == ["成功","失败"] for r in rows)
    batch = concrete(BATCH)
    assert any(len(r["data"].get("同批样本",{}))>=4 and "已登船" in r["outcome"] and "未付款" in r["outcome"] for r in batch)
    retry = next(r for r in batch if "重试" in r["title"])
    assert "出票" in retry["outcome"] and "票号" in str(retry["steps"]) and retry["data"]["重试范围"]==["乙"]


def test_unconfirmed_delivery_time_cannot_be_used_as_a_refund_promise():
    rows = concrete(ORIGINAL)
    assert rows and all("48" not in str(r) and "原路" in r["outcome"] for r in rows)
    assert "48" in str(preview_text(ORIGINAL,False)["analysis"]["unclear"])
    assert all("其他渠道" in str(r["steps"]) for r in rows)


@pytest.mark.parametrize("raw", [
    "仅限会员时，部分退货只退该商品实付金额，运费不退。",
    "以下是示例。"+AGENT, "旧版规则：\n"+REPLAY, "待确认："+LATE,
    "仅航次被征用且平台审批通过时，平台可代办。",
    "改版后经销商不得发起尾款退款。仅航次被征用或平台审批通过时，平台可代办。",
    "未付订单将来可能改为 2 分钟内核销，超时只告警，不自动退款。",
    "同一订单同一支付流水的成功回调重复到达只记一笔，但境外渠道另议。",
    "批量换船只处理未付款且未登船的乘客，付款后除外。",
    "客服表示关单后 1 小时内允许买家申诉，但不得恢复库存占用。",
])
def test_unclear_polarity_or_context_blocks_event_outcomes(raw):
    assert not concrete(raw)


@pytest.mark.parametrize("raw", [EARLY,CLOSE,AGENT+"定金规则不变。",MONEY,REPLAY,LATE,BATCH,ORIGINAL])
def test_event_workflow_saved_steps_match_evidence_without_extra_commitments(api,raw):
    preview = plan(raw)
    assert preview["planned"] and not preview["unmapped"]
    assert not preview["pending"] or raw==ORIGINAL
    _, _, ids = prepare(api,raw)
    assert len(ids)==len(preview["rows"])
    with api[1]() as db:
        assert not db.query(Execution).count()
        by_name = {db.get(TestCase,key).name: db.get(TestCase,key) for key in ids}
        for row in preview["rows"]:
            case = by_name[row["title"]]
            assert case.test_data==row["data"] and case.expected_result in raw
            assert all(step in case.steps for step in row["steps"]) and case.status!="approved"
            if row["outcome"]:
                assert not case.quality_issues, (case.name, case.quality_issues)
