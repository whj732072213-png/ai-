"""一笔订单对应多次尝试。区分订单、支付单、渠道调用以及业务副作用。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api, preview

ORDER = "1. 用户提交订单，交易系统校验商品、库存与优惠，生成订单，订单状态置为待支付，同时锁定库存与优惠券"
SHOW = "2. 用户进入收银台，支付中心返回可用支付方式列表、应付金额与优惠明细"
CREATE = "3. 用户选择支付方式并确认支付，支付中心创建支付单，状态置为初始化"
LOST = "6. 平台未在约定时间内收到回调时，触发主动查单，以渠道查询结果为准更新状态"
PAID = "7. 支付成功后，订单状态置为已支付，扣减库存，核销优惠券，向交易系统发送支付成功消息"
RECON = "8. 日终执行对账，校验平台流水与渠道账单一致，差异进入人工处理队列"
GUARD = "支付单状态由支付中心统一维护，任何外部系统不得直接修改"
LOG = "状态迁移必须由明确的业务动作触发，并在操作日志中记录触发来源（用户操作、渠道回调、定时任务、人工干预）"
REL = "订单与支付单为一对多关系"
MULTIPLE = "同一订单在支付超时前可因用户切换支付方式、渠道下单失败重试等原因生成多笔支付单，但同一时刻仅允许一笔支付单处于支付中状态"
REUSE = "新建支付单时，若存在状态为初始化或支付中的支付单，直接复用该支付单并返回原预支付凭证，不重复向渠道下单"
KEY = "接口幂等键为订单号与支付方式编码的组合，同一幂等键在 10 分钟内重复请求返回同一支付单"
RACE = "同一支付单的重复回调、重复查单、并发请求必须以支付单号加状态机版本号做乐观锁控制，保证状态只向前迁移一次"
ONE = "并发场景下，仅允许一个请求进入渠道下单，其余请求返回同一预支付凭证"
FLOW = (ORDER,SHOW,CREATE,LOST,PAID,RECON,GUARD,LOG,REL,MULTIPLE,REUSE,KEY,RACE,ONE)


@pytest.mark.parametrize("raw",FLOW)
def test_offline_payment_flow_preserves_source_data_and_no_payment_is_executed(api,raw):
    rows=items(raw)
    c,sessions=api
    draft=preview(c,raw+"。")
    rid,pts,ids=prepare(api,raw+"。")
    assert len(pts)==1
    assert len(ids)==len(rows)==len(draft["action_preview"]["rows"])
    with sessions() as db:
        assert not db.query(Execution).count()
        for r in db.query(TestCase):
            assert r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"]==raw
            assert not any("条件分支" in msg for msg in r.quality_issues) or r.reasoning_type=="unknown"
    approve_all(c,pts,ids)
    result=progress(c,rid,collect=True)
    checks=result["source_coverage"]["checks"]
    assert checks["covered"]==checks["planned"]>0 and not checks["unmatched_cases"]
    assert len(result["bundle"]["items"])==len(ids)


@pytest.mark.parametrize("raw,markers",[
    (ORDER,("待支付","锁定库存","锁定优惠券")),
    (SHOW,("可用支付方式","应付金额","优惠明细")),
    (CREATE,("支付单","初始化")),
    (PAID,("已支付","扣减库存","核销优惠券","交易系统")),
])
def test_different_resources_use_different_observations(raw,markers):
    rows=items(raw)
    for marker in markers:
        selected=[r for r in rows if marker in r.outcome]
        assert selected and any("回查" in "".join(r.steps) for r in selected)
    if raw in (ORDER,PAID):
        assert len(rows)>=len(markers)
        assert any(isinstance(x.data.get("数量"),int) and x.data["数量"]>=2 for x in rows)
        assert len({tuple(r.steps) for r in rows})>=len(markers)
        assert all("外发" in x.setup or "真实" in x.setup for x in rows)


def test_missing_callback_and_reconciliation_do_not_use_a_guessed_timer_or_resolution():
    rows=items(LOST)
    assert any("未收到" in str(r.data) and "查单" in r.outcome and "渠道" in r.outcome for r in rows)
    assert any(r.question and "时间" in r.question for r in rows)
    assert all("30" not in r.outcome and "超时关闭" not in r.outcome for r in rows)
    recon=items(RECON)
    assert len([r for r in recon if "队列" in r.outcome])>=2
    assert any("金额" in str(r.data) for r in recon)
    assert all("冲正" not in r.outcome for r in recon)


def test_external_guard_and_log_sources_have_origin_evidence():
    rows=items(GUARD)
    assert any("外部" in str(r.data) and "修改" in r.outcome and "不" in r.outcome for r in rows)
    assert not any("403" in r.outcome or "禁止查询" in r.outcome for r in rows)
    rows=items(LOG)
    for source in ("用户操作","渠道回调","定时任务","人工干预"):
        assert any(r.data.get("触发来源")==source and "日志" in r.outcome for r in rows)
    assert any("无" in str(r.data) and "不得" in r.outcome for r in rows)


def test_one_to_many_is_not_a_concurrency_limit():
    relation=items(REL)
    assert any(len(r.data["支付单"])>1 and "订单" in str(r.steps) for r in relation)
    assert all("支付中" not in r.outcome for r in relation)
    rows=items(MULTIPLE)
    assert any("并发" in "".join(r.steps) and "支付中" in r.outcome and "一笔" in r.outcome for r in rows)
    assert any("切换" in str(r.data) for r in rows) and any("重试" in str(r.data) for r in rows)
    assert all("禁止生成多笔" not in r.outcome for r in rows)


def test_reuse_both_states_and_order_does_not_change_which_instrument_is_reused():
    for raw in [REUSE, REUSE.replace("初始化或支付中","支付中或初始化")]:
        rows=items(raw)
        for state in ("初始化","支付中"):
            assert any(r.data["原状态"]==state and "凭证" in r.outcome and "不重复" in r.outcome
                       and "渠道" in "".join(r.steps) for r in rows)


@pytest.mark.parametrize("unit,amount,seconds",[("分钟","10",600),("分钟","两",120),("秒","45",45)])
def test_idempotency_window_keeps_two_fields_and_unknown_expiry(unit,amount,seconds):
    rows=items(KEY.replace("10 分钟",amount+unit))
    assert any(r.data.get("间隔秒")==seconds-1 and "同一支付单" in r.outcome for r in rows)
    assert any(r.data.get("间隔秒")==seconds and r.exploratory for r in rows)
    assert any(r.data.get("间隔秒")==seconds+1 and r.exploratory for r in rows)
    for field in ("订单号","支付方式编码"):
        assert any(r.data.get("仅改变")==field and "键" in r.outcome for r in rows)
    assert all("必须新建" not in r.outcome for r in rows)


def test_version_guard_covers_replay_and_parallel_credential_reuse():
    rows=items(RACE)
    for cause in ("重复回调","重复查单","并发请求"):
        assert any(r.data.get("场景")==cause and "版本" in "".join(r.steps) and "一次" in r.outcome for r in rows)
    concurrent=items(ONE)
    assert any(r.data["请求数"]>=2 and "下单" in "".join(r.steps) and "同一" in r.outcome and "凭证" in r.outcome
               for r in concurrent)


@pytest.mark.parametrize("raw",[
    ORDER.replace("待支付","已退款"), ORDER.replace("锁定","不锁定"),
    "原先"+CREATE,"若库存不足"+PAID,PAID.replace("成功","失败"), PAID.replace("扣减","不扣减"),
    LOST.replace("未在","已在"),GUARD.replace("不得","可"),LOG.replace("必须","无需"),
    REL.replace("一对多","多对多"),MULTIPLE.replace("一笔","两笔"),REUSE.replace("或","和"),
    REUSE.replace("不重复","重复"),KEY.replace("10","0"),KEY.replace("同一支付单","新的支付单"),
    "某些产品"+RACE,ONE.replace("同一","新的"),"旧流程"+SHOW,
])
def test_unsupported_condition_or_reversed_effect_does_not_inherit_expected_charge(raw):
    assert not structured_plan(raw,raw).items


@pytest.mark.parametrize("raw,marker",[
    ("用户提交订单，平台校验商品、库存和优惠，创建订单，订单状态为待付款","待付款"),
    ("用户选择支付方式并确认支付，系统生成支付单，支付单状态为待支付","待支付"),
    ("用户进入收银台，平台返回订单金额和优惠明细","订单金额"),
    ("主订单与子订单为一对多关系","子订单"),
    ("支付成功后，订单状态更新为已付款，扣减库存","扣减库存"),
    ("支付成功后，订单状态变为已支付，核销优惠券，向平台发送支付成功消息","平台"),
    ("订单状态由订单系统统一维护，外部系统禁止直接修改","订单系统"),
    ("同一支付单的重复回调必须以支付单号加状态机版本号做乐观锁控制，保证状态只向前迁移1次","一次"),
    ("状态迁移必须由明确的业务动作触发，并在操作日志中记录触发来源（主动查单、人工干预）","主动查单"),
    ("同一订单在支付超时前可以生成多笔支付单，但同一时刻只允许一笔支付单处于支付中状态","支付中"),
])
def test_order_flow_components_work_without_unmentioned_effects(raw,marker):
    rows=items(raw)
    assert any(marker in r.outcome for r in rows)
    for effect in ("锁定库存","核销优惠券","扣减库存","发送支付成功消息","锁定优惠券","进入人工处理"):
        if effect not in raw:
            assert not any(effect in r.outcome for r in rows)
    if "不同" not in raw and "切换" not in raw and "重试" not in raw:
        assert not any("切换" in r.outcome or "重试" in r.outcome for r in rows)


@pytest.mark.parametrize("left,right",[
    (KEY,KEY.replace("10 分钟","30 秒")), (ORDER,ORDER.replace("待支付","待付款")),
    (GUARD,GUARD.replace("支付中心","订单系统")),
    (CREATE,CREATE.replace("初始化","待支付")),
])
def test_conflicting_payment_settings_require_review(left,right):
    review=review_source(left+"。"+right+"。")
    assert set(review.pending)=={left,right} and not review.eligible and review.conflicts


def test_time_window_does_not_extend_on_single_second_or_treat_zero_as_before():
    rows=items(KEY.replace("10 分钟","1 秒"))
    assert any(r.data.get("间隔毫秒")==999 and "同一支付单" in r.outcome for r in rows)
    assert not any(r.data.get("间隔秒")==0 for r in rows)
