"""检查触发动作、回查值及提示。未说明的提交资格、后续动作和时间不可补写。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

FAILED = "库存预留失败时不得扣款，必须提示库存不足"
TIMEOUT = "订单超时后不得自动关闭，必须由客服手动确认"
LOCK = "发票审核通过后立即锁定抬头，退回后允许修改"
AMOUNT = "申请提交后必须锁定金额"
NUMBER = "提交成功后必须生成申请编号"
STAFF = "提交成功后必须记录申请人的工号"
RETURN = "税单退回后必须保留原始编号并提示重新提交"


@pytest.mark.parametrize(("raw", "event", "message"), [
    (FAILED, "库存预留失败", "库存不足"),
    ("余额校验失败时，禁止扣款，须提示余额不足", "余额校验失败", "余额不足"),
    ("额度冻结失败后不能扣费，需提示可用额度不足", "额度冻结失败", "可用额度不足"),
])
def test_no_charge_and_failure_prompt_are_both_proven(raw, event, message):
    money, tip = items(raw)
    assert event in str(money.steps) and "流水" in str(money.steps) and "余额" in str(money.steps)
    assert "发生" in money.outcome and "扣" in money.outcome and "冲正" in str(money.steps)
    assert event in str(tip.steps) and message in tip.outcome and "提示" in str(tip.steps)
    assert all("退款" not in r.outcome and "逐字" not in r.outcome for r in (money, tip))


@pytest.mark.parametrize(("raw", "role", "action"), [
    (TIMEOUT, "客服", "关闭"),
    ("工单超时后，禁止自动取消，须由值班员人工确认", "值班员", "取消"),
])
def test_manual_confirmation_does_not_assume_an_automatic_next_state(raw, role, action):
    control, manual = items(raw)
    assert "超时" in control.outcome and "不得自动" + action in control.outcome
    assert "时钟" in str(control.steps) and "任务" in str(control.steps)
    assert role in manual.outcome and "确认" in manual.outcome and "回查" in str(manual.steps)
    assert action not in manual.outcome
    assert "时限" in (control.question + manual.question)
    assert "分钟" not in str([control.data, manual.data])


@pytest.mark.parametrize(("raw", "field"), [
    (LOCK, "抬头"), ("合同审批通过后立即锁定签约方，退回后可以更改", "签约方"),
])
def test_editable_again_requires_a_separate_returned_sample(raw, field):
    locked, returned = items(raw)
    assert "通过" in locked.outcome and "立即" in locked.outcome and "锁定" in locked.outcome
    assert "退回" in returned.outcome and "允许修改" in returned.outcome
    for row in (locked, returned):
        assert field in row.outcome and row.data["原值"] != row.data["拟改值"]
        assert "回查" in str(row.steps)
    assert locked.data["触发条件"] != returned.data["触发条件"]


def test_one_way_lock_does_not_imply_approval_or_unlock_conditions():
    row, = items(AMOUNT)
    assert "金额" in row.outcome and "提交" in row.outcome and "锁定" in row.outcome
    assert row.data["原值"] != row.data["拟改值"]
    assert "审批" not in row.outcome and "立即" not in row.outcome and "解锁" not in row.outcome
    missing = "解除锁定的条件见未提供的表 3"
    report = review_source(AMOUNT + "。" + missing + "。")
    assert report.eligible == [AMOUNT] and missing in report.pending


@pytest.mark.parametrize(("raw", "field"), [(NUMBER, "申请编号"), ("创建成功后系统应生成订单号", "订单号")])
def test_identifier_presence_and_ownership_without_implied_uniqueness(raw, field):
    row, = items(raw)
    assert "生成" in row.outcome and field in row.outcome and "回查" in str(row.steps)
    assert "成功" in str(row.steps) and "标识" in str(row.steps)
    assert all(word not in str(row.outcome) for word in ("唯一", "短信", "连续", "自增", "位数"))


@pytest.mark.parametrize(("raw", "role", "field"), [(STAFF, "申请人", "工号"), ("审核通过后应记录审核人的员工编号", "审核人", "员工编号")])
def test_audit_attribute_uses_the_specified_actor_and_distinct_control(raw, role, field):
    row, = items(raw)
    assert role in row.outcome and field in row.outcome and "回查" in str(row.steps)
    assert row.data["目标身份"] == role and row.data["目标值"] != row.data["对照值"]
    assert row.data["目标值"] in row.outcome and row.data["对照值"] not in row.outcome


@pytest.mark.parametrize("raw", [RETURN, "申请单被驳回后应保留原单号，同时提示修改后重提"])
def test_return_retains_the_original_value_and_prompts_without_resubmitting(raw):
    original, reminder = items(raw)
    assert original.data["原值"] in original.outcome and "回查" in str(original.steps)
    assert "提示" in reminder.outcome and ("重新提交" in reminder.outcome or "修改后重提" in reminder.outcome)
    assert "自动提交" not in str([r.outcome for r in (original, reminder)])


@pytest.mark.parametrize("raw", [
    "如果是特价单，" + FAILED, "本期不做：" + FAILED, FAILED.replace("不得", "可以"),
    FAILED.replace("库存不足", "库存不足或网络故障"), FAILED.replace("必须", "可能"),
    "下期才支持的功能如下：\n" + TIMEOUT, TIMEOUT.replace("客服", "客服或主管"), TIMEOUT + "，会员除外",
    LOCK.replace("通过", "未通过"), LOCK.replace("允许修改", "是否允许修改尚未确认"),
    "原来" + LOCK, "待确认：" + AMOUNT, AMOUNT.replace("必须", "无需"),
    NUMBER.replace("成功", "失败"), NUMBER.replace("必须", "未确定是否"), NUMBER + "或记录原因",
    STAFF.replace("申请人", "申请人或经办人"), STAFF.replace("记录", "不记录"), "示例：" + STAFF,
    RETURN.replace("必须", "无需"), RETURN.replace("保留", "清除"), RETURN + "，管理员除外",
])
def test_incomplete_mixed_or_out_of_scope_must_not_use_the_affirmative_path(raw):
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("触发条件" in r["data"] for r in rows)


@pytest.mark.parametrize(("raw", "opposite"), [
    (LOCK, LOCK.replace("允许修改", "禁止修改")),
    (TIMEOUT, TIMEOUT.replace("客服", "管理员")),
    (FAILED, FAILED.replace("库存不足", "库存预留失败")),
    (AMOUNT, AMOUNT.replace("必须", "禁止")),
    (NUMBER, NUMBER.replace("必须", "不得")),
    (STAFF, STAFF.replace("必须", "不得")),
])
def test_conflicting_outcomes_only_block_the_same_effect(raw, opposite):
    independent = "预订数量不得超过4间"
    report = review_source("。\n".join([raw, opposite, independent]) + "。")
    assert report.conflicts and report.eligible == [independent]
    assert set(report.pending) == {raw, opposite}


def test_follow_up_questions_never_turn_into_a_sms_or_unlock_expectation():
    text = NUMBER + "。是否发送短信待确认。\n\n本期不做：自动审批。\n\n本期要求：" + STAFF + "。"
    report = review_source(text)
    assert report.eligible == [NUMBER, STAFF]
    rows = preview_text(text, False, with_actions=True)["action_preview"]["rows"]
    assert {r["basis"] for r in rows} == {NUMBER, STAFF}
    assert "短信" not in str(rows) and "自动审批" not in str(rows)


@pytest.mark.parametrize("clauses", [(FAILED, TIMEOUT, RETURN), (LOCK, AMOUNT, NUMBER, STAFF)])
def test_event_actions_make_it_to_the_human_handoff(api, clauses):
    assert_delivered(api, clauses)
