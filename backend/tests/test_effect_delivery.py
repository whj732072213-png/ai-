"""按可观察的结果验收，不用生成条数代替业务判定。"""
import pytest

from app.requirement.preparation import preview_text
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

RESERVE = "库存预留失败时不得扣款，必须提示库存不足"
ORDER = "订单超时后不得自动关闭，必须由客服手动确认"
UPLOAD = "单次最多上传 4 张附件，第 5 张应被拒绝，保留已选的前 4 张"
NUMBER = "提交成功后必须生成申请编号"
LOG = "提交成功后必须记录申请人的工号"


@pytest.mark.parametrize("rule,reason,effect", [
    (RESERVE, "库存不足", "扣款"),
    ("当座位锁定失败时，系统需要提示“余座不足”，并且不允许出票", "余座不足", "出票"),
    ("若支付校验未通过，则禁止发货并提示校验失败", "校验失败", "发货"),
    ("锁库存失败后，不能扣减余额，且需提示余额不足", "余额不足", "扣减余额"),
])
def test_rejection_checks_notice_and_real_effect_independently(rule, reason, effect):
    rows = items(rule)
    assert any(reason in r.outcome and "提示" in r.outcome for r in rows)
    assert any(effect in r.outcome and "回查" in "".join(r.steps) and "0" in r.outcome for r in rows)
    assert all(r.basis == rule and "200" not in r.outcome for r in rows)


@pytest.mark.parametrize("rule,actor,action", [
    (ORDER, "客服", "关闭"),
    ("当申请超时后，禁止自动驳回，须由主管人工审核", "主管", "驳回"),
    ("工单超时后需由管理员手动处理，不允许自动完成", "管理员", "完成"),
])
def test_no_automatic_action_and_no_invented_outcome_after_confirmation(rule, actor, action):
    rows = items(rule)
    assert any("自动" + action in r.outcome and "时钟" in r.setup for r in rows)
    assert any(actor in r.outcome and actor in "".join(r.steps) for r in rows)
    assert all("自动" + action + "成功" not in r.outcome for r in rows)
    assert any(r.question and "后" in r.question for r in rows)


@pytest.mark.parametrize("rule,limit", [
    (UPLOAD, 4),
    ("每次最多可上传 8 个文件，拒绝第 9 个，且保留前 8 个", 8),
    ("一次最多选择 1 张图片，第 2 张图片不允许上传，已选的 1 张保持不变", 1),
    ("单次最多上传十二份附件，第十三份应被拒绝，并保留已选的前十二份", 12),
])
def test_excess_item_never_replaces_an_accepted_one(rule, limit):
    rows = items(rule)
    assert any(r.data.get("尝试数量") == limit and "上限" in r.outcome for r in rows)
    excess = next(r for r in rows if r.data.get("尝试数量") == limit + 1 and r.outcome)
    assert "拒绝" in excess.outcome and "保留" in excess.outcome
    assert str(limit + 1) in excess.outcome and "逐一" in "".join(excess.steps)
    assert all("上传成功" not in r.outcome for r in rows)


@pytest.mark.parametrize("rule,field", [
    (NUMBER, "申请编号"), ("订单创建成功时，系统自动生成订单号", "订单号"),
    (LOG, "申请人"), ("工单保存成功后，需记录操作人的员工编号", "操作人"),
])
def test_committed_identifier_and_record_share_the_right_source(rule, field):
    row, *others = items(rule)
    assert field in row.outcome and "回查" in "".join(row.steps)
    assert all("唯一" not in r.outcome and "短信" not in r.outcome for r in (row, *others))
    if "记录" in rule:
        assert "甲" in row.outcome and "乙" in row.outcome
        source_field = rule.rsplit("的", 1)[-1]
        assert source_field in str(row.data) and source_field in row.outcome


def test_qualifications_do_not_leak_into_required_effect():
    p = preview_text(NUMBER + "。是否发送短信待确认。", False, with_actions=True)
    assert p["action_preview"]["planned"] and p["action_preview"]["pending"] == 1
    assert all("发送短信" not in r["outcome"] for r in p["action_preview"]["rows"])
    q = preview_text("本期不做：自动审批。\n\n本期要求：" + LOG + "。", False, with_actions=True)
    assert q["action_preview"]["planned"]
    assert all(r["line"] == 3 and r["basis"] == LOG for r in q["action_preview"]["rows"])


@pytest.mark.parametrize("rule", [
    "下期实现" + NUMBER, "不要求" + RESERVE, "普通用户提交成功后禁止记录申请人的工号",
    RESERVE + "，会员除外", RESERVE + "或允许人工扣款", "订单超时后是否自动关闭，需由客服确认",
    "订单超时后禁止自动关闭，是否必须由客服手动确认待定", NUMBER + "或流水号", "原规则：" + NUMBER,
    UPLOAD.replace("第 5", "第 6"), UPLOAD.replace("前 4", "前 2"), UPLOAD.replace("第 5 张", "第 5 份"),
    UPLOAD.replace("4 张附件", "1 4 张附件"), UPLOAD + "，付费用户不限",
])
def test_incomplete_contradictory_and_deferred_rules_are_not_effect_claims(rule):
    from app.requirement.effect_claims import effect_claim
    assert effect_claim(rule) is None


def test_checks_survive_review_and_manual_worksheet(api):
    assert_delivered(api, [RESERVE, ORDER, UPLOAD, NUMBER, LOG])


@pytest.mark.parametrize("primary,opposite", [
    (RESERVE, "库存预留失败时仍须扣款"),
    (ORDER, "订单超时后必须自动关闭"),
    (UPLOAD, UPLOAD.replace("4", "6").replace("5", "7")),
    (RESERVE, RESERVE.replace("库存不足", "额度不足")),
])
def test_incompatible_effects_are_withheld_for_review(primary, opposite):
    p = preview_text(primary + "。" + opposite + "。", False, with_actions=True)
    assert sum("冲突" in q["question"] for q in p["sheet"]["questions"]) == 1
    assert not p["action_preview"]["planned"]
    assert p["action_preview"]["pending"] == 2


@pytest.mark.parametrize("raw", [
    "用户提交成功后，系统应自动生成订单编号，并记录操作人的工号",
    "提交成功后必须记录操作人的工号，同时生成订单编号",
])
def test_linked_identifier_and_record_share_the_complete_trigger(raw):
    rows = items(raw)
    assert all(r.basis == raw for r in rows)
    assert any("操作人的工号" in r.outcome for r in rows)
    assert any("订单编号" in r.outcome for r in rows)


def test_preserve_quoted_notice_and_distinguish_timeout_scope():
    rows = items("如库存锁定失败，禁止扣款并提示“库存 不足，请稍后重试”")
    assert any("“库存 不足，请稍后重试”" in r.outcome for r in rows)
    rows = items("当工单处理超时时，系统不得自动关闭，必须由经办人手工确认")
    assert any("工单处理超时" in r.title and "经办人" in r.outcome for r in rows)
    rows = items("订单超时后不自动关闭，需客服人工确认")
    assert any("客服" in r.outcome for r in rows)
