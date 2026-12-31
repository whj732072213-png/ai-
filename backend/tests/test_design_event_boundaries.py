"""跨业务复验事件、日期、收件人和上下限。改变名词、方向或数值，不允许沿用原样本结论。"""
from datetime import datetime
from decimal import Decimal
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from app.requirement.preparation import analyze
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

CARRY = "当年未使用的年假可结转至次年，结转上限为 5 天，超出部分在 12 月 31 日 24:00 自动失效并生成失效记录"
PAY = "银行返回成功后，系统将核算状态置为已发薪，并于当日 18:00 向员工推送工资条"
REGULAR = "审批未在试用期到期前完成时，系统将状态自动置为正式，并在台账中标记为“超期自动转正”，供 HR 复核"
APPEAL = "汇总生成后进入待确认状态，员工可在每月 3 日前发起申诉，主管与 HRBP 在 5 日前完成处理"
BASE = "基数低于当地下限时按下限执行，高于上限时按上限执行，上下限在参数中按城市分别配置"
CLOCK = "补卡审批通过后重新执行当日考勤判定，原异常记录被冲销，异常记录保留历史痕迹"
CATEGORY = "本章汇总全文的关键业务规则，编号供需求、开发、测试各方在评审与用例设计中引用"


@pytest.mark.parametrize("raw", [CARRY, PAY, REGULAR, APPEAL, BASE, CLOCK])
def test_real_sentences_reach_current_checked_delivery(api, raw):
    c, sessions = api
    assert supported_quotes(raw + "。") == [raw]
    items = matrix(raw)
    rid, pids, cids = prepare(api, raw + "。")
    assert len(pids) == 1 and len(items) == len(cids) >= 2
    with sessions() as db:
        assert all(r.expected_result == r.evidence[0]["quote"] == raw for r in db.query(TestCase))
    approve_all(c, pids, cids)
    result = progress(c, rid, collect=True)
    rows = result["source_coverage"]["checks"]
    assert rows["planned"] == rows["covered"] and not rows["unmapped"]
    assert len(result["bundle"]["items"]) == len(items)


@pytest.mark.parametrize("event,subject,status,receiver,verb,target,time", [
    ("银行返回成功", "核算", "已发薪", "员工", "推送", "工资条", "18:00"),
    ("仓库确认发货", "订单", "已发货", "客户", "发送", "物流通知", "15:35"),
    ("财务确认开票", "开票", "已开票", "申请人", "推送", "电子发票", "09:45"),
])
def test_event_scope_and_timed_delivery_work_across_domains(event, subject, status, receiver, verb, target, time):
    raw = f"{event}后，系统将{subject}状态置为{status}，并于当日 {time} 向{receiver}{verb}{target}"
    assert supported_quotes(raw) == [raw]
    checks = matrix(raw)
    confirmed = [r for r in checks if not r.exploratory]
    state, = [r for r in confirmed if status in r.outcome]
    assert subject in state.outcome and event in str(state.steps)
    sent, = [r for r in confirmed if time in r.outcome]
    assert receiver in sent.outcome and target in sent.outcome and event in str(sent.steps)
    assert sent.data["时刻"] == time
    assert any(time in r.question for r in checks)
    if receiver != "员工":
        assert "银行" not in str(checks) and "工资条" not in str(checks)


@pytest.mark.parametrize("limit,subject,unit", [(5, "年假", "天"), (25, "积分", "分"), (7, "兑换券", "张")])
def test_carry_examples_conserve_the_balance_and_handle_end_of_day(limit, subject, unit):
    raw = CARRY.replace("5 天", f"{limit} {unit}").replace("年假", subject)
    rows = [r for r in matrix(raw) if not r.exploratory]
    assert {r.data["原有"] for r in rows} >= {limit-1, limit, limit+1}
    for row in rows:
        data = row.data
        assert data["结转"] == min(limit, data["原有"])
        assert data["失效"] == data["原有"] - data["结转"]
        assert datetime.fromisoformat(data["截止时刻"]) == datetime(data["演练年度"] + 1, 1, 1)
        assert subject in str(row.steps) and str(limit) in str(row.steps)
        if data["失效"]:
            assert "记录" in row.outcome and "24:00" in str(row.steps)
        if subject != "年假":
            assert "年假" not in str(row)


@pytest.mark.parametrize("field,scope", [("基数", "城市"), ("申报额", "门店"), ("计费值", "区域")])
def test_clipping_uses_the_scoped_parameters_and_does_not_invent_a_default(field, scope):
    raw = BASE.replace("基数", field).replace("城市", scope)
    rows = matrix(raw)
    exercised = set()
    for r in rows:
        if "输入" not in r.data:
            continue
        low, high, value = (r.data[k] for k in ("下限", "上限", "输入"))
        assert low < high
        assert field in str(r.steps) and scope in str(r.steps)
        if value < low or value > high:
            assert r.data["执行值"] == max(low, min(value, high))
            assert str(r.data["执行值"]) in r.outcome
        else:
            assert "执行值" not in r.data
        exercised.add("low" if value < low else "high" if value > high else "equal" if value in (low, high) else "inside")
    assert exercised == {"low", "high", "equal", "inside"}
    assert any(scope+"乙" in str(r.steps) for r in rows)


@pytest.mark.parametrize("raw", [
    PAY.replace("成功后", "失败后").replace("置为", "不得置为"),
    PAY.replace("18:00", "25:70"), PAY.replace("向员工推送", "无需向员工推送"),
    "旧系统" + PAY, "建议" + PAY, "示例：" + PAY, "是否" + PAY + "？",
    CARRY.replace("12 月 31", "2 月 31"), CARRY.replace("24:00", "24:01"),
    CARRY.replace("上限为", "上限未确认，暂定为"), BASE.replace("低于", "不低于"),
    CLOCK.replace("历史痕迹", "历史痕迹待确认"),
])
def test_disabled_context_invalid_times_and_changed_polarity_cannot_use_a_positive_pattern(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("invalid", ["25:00", "24:01", "18:65", "99:99"])
def test_bad_clock_does_not_make_it_to_a_rule(invalid):
    assert not supported_quotes(PAY.replace("18:00", invalid))


def test_monthly_deadline_keeps_both_actors_and_leaves_cutoff_day_open():
    raw = APPEAL.replace("3 日", "8 日").replace("5 日", "12 日").replace("HRBP", "合规员")
    checks = matrix(raw)
    assert any(r.data.get("截止日") == 8 and "员工" in r.outcome for r in checks)
    assert any(r.data.get("截止日") == 12 and "主管" in r.outcome and "合规员" in r.outcome for r in checks)
    assert any("包含" in r.question for r in checks)
    assert "HRBP" not in str(checks)


def test_chapter_introduction_is_not_a_pending_business_decision():
    assert analyze(CATEGORY)[0] == {"rules": [], "unclear": [], "context": [CATEGORY]}
    assert not supported_quotes(CATEGORY)


@pytest.mark.parametrize("raw,op,unit,step", [
    ("每笔最多报销 300 元", "<=", "元", "0.01"),
    ("单次购买数量不得超过12件", "<=", "件", "1"),
    ("每单最少购买4张", ">=", "张", "1"),
    ("申请金额小于100.50元", "<", "元", "0.01"),
    ("单笔退款金额大于20元", ">", "元", "0.01"),
    ("每人最多领取2份", "<=", "份", "1"),
])
def test_scalar_boundaries_choose_their_own_equality_direction(raw, op, unit, step):
    rows = matrix(raw)
    assert len(rows) >= 3
    for row in rows:
        v = Decimal(row.data["输入"])
        threshold = Decimal(row.data["阈值"])
        if v != threshold:
            assert abs(v-threshold) == Decimal(step)
        ok = {"<=": v <= threshold, ">=": v >= threshold, "<": v < threshold, ">":v > threshold}[op]
        assert row.data["单位"] == unit
        assert ("不满足" not in row.outcome) == ok
        assert "自动成功" not in row.outcome
    assert any(row.data["输入"] == row.data["阈值"] for row in rows)


@pytest.mark.parametrize("prefix,op", [
    ("不能低于", ">="), ("不得少于", ">="), ("不得小于", ">="), ("不可低于", ">="), ("不应少于", ">="),
    ("不得多于", "<="), ("不能大于", "<="), ("不得高于", "<="), ("不应超过", "<="), ("不可超过", "<="),
    ("低于或等于", "<="), ("大于或等于", ">="),
])
def test_compare_the_whole_operator_including_its_negation(prefix, op):
    from app.requirement.ambiguity import changed_limit

    raw = f"每份金额{prefix}10元"
    checks = matrix(raw)
    assert all(r.data["比较"] == op for r in checks)
    assert [("不满足" not in r.outcome) for r in checks] == ([True, True, False] if op == "<=" else [False, True, True])
    assert changed_limit("每份金额低于10元", raw)
    assert not changed_limit("每份金额" + op + "10元", raw)


@pytest.mark.parametrize("raw", [
    "并非每份金额不能低于10元", "每份金额不一定低于10元", "每份金额未必低于10元", "每份金额不再低于10元",
    "举例每人最多领取3份", "本次不涉及付款后系统将订单状态置为已支付",
    "订单付款后系统不将订单状态置为已支付", "订单付款后系统将订单状态置为已支付或待复核",
    "订单付款后系统将订单状态置为已支付且发送通知", "订单付款后系统将订单状态置为已支付并自动退款",
    "订单付款后系统将订单状态置为已支付除外", "订单付款后系统将订单状态置为已支付否则撤回",
    APPEAL.replace("员工可", "员工不可"), APPEAL.replace("员工可", "员工不能"),
])
def test_mixed_or_unsupported_claims_do_not_generate_a_single_positive_outcome(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("raw", [
    "输入2月31日时，系统应拒绝保存", "输入当日25:00时，系统应拒绝提交",
    "填入2025年2月29日时，必须提示日期无效",
])
def test_invalid_date_as_negative_input_is_a_valid_rule(raw):
    assert supported_quotes(raw) == [raw]


@pytest.mark.parametrize("raw", [
    "到期日为2025年2月29日时系统自动失效", "到期日为2月31日时系统自动失效",
    "系统于当日25:00自动拒绝申请", "每年4月31日系统自动拒绝保存",
])
def test_impossible_activation_dates_still_block_the_target(raw):
    assert not supported_quotes(raw)
