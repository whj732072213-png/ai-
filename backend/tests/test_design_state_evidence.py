"""状态下的可用操作、保留项、事件轨迹和重复提交必须在同一业务对象上验证。"""
import pytest

from app.requirement.event_effects import event_effect
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


ADDRESS = "已签收的配送单不可修改收件地址，其他字段的权限不变"
CANCEL = "订单状态为已取消时，禁止再次支付"
AUDIT = "审批通过时写入一条变更日志，日志不可修改、不可删除"
RETRY = "付款失败时保留原订单状态，并显示失败原因，允许重新发起支付"
REPLAY = "同一预约单被重复提交时只占用一次名额"
REVOCATION = "申请人在审批人处理前可以撤回，审批通过后不得撤回"


@pytest.mark.parametrize(("raw", "field", "state"), [
    (ADDRESS, "收件地址", "已签收"),
    ("已发货的订单不得修改联系电话，其他字段权限保持不变", "联系电话", "已发货"),
    ("已确认的申请单禁止修改申请金额，其余字段的权限不变", "申请金额", "已确认"),
])
def test_only_named_field_is_locked_and_comparator_does_not_assume_permissions(raw, field, state):
    locked, baseline = items(raw)
    assert locked.data["状态"] == state and locked.data["字段"] == field
    assert "禁止修改" + field in locked.outcome and "回查" in str(locked.steps)
    assert "其他字段" in baseline.outcome and "基线" in baseline.outcome
    assert "基线" in baseline.question and "均可" not in baseline.outcome
    assert "不可修改整" not in locked.outcome


@pytest.mark.parametrize(("raw", "state", "verb"), [
    (CANCEL, "已取消", "再次支付"), ("预约单状态为已关闭时不得重新提交", "已关闭", "重新提交"),
    ("退款单状态为已作废时，不允许再次提交", "已作废", "再次提交"),
])
def test_blocked_action_is_observed_downstream_instead_of_assuming_a_ui_control(raw, state, verb):
    row, = items(raw)
    assert state in row.outcome and "禁止" + verb in row.outcome
    assert "标识" in str(row.steps) and "回查" in str(row.steps)
    assert all(word not in row.outcome for word in ("按钮", "置灰", "提示", "状态不变"))


@pytest.mark.parametrize(("raw", "event", "log"), [
    (AUDIT, "审批通过", "变更日志"),
    ("工单审核通过后，系统生成1条操作日志，日志禁止删除、禁止修改", "工单审核通过", "操作日志"),
    ("提交成功时，写入一条审计日志，审计日志不得修改，不得删除", "提交成功", "审计日志"),
])
def test_one_event_is_correlated_to_one_log_and_both_mutations_are_reviewed(raw, event, log):
    created, edited, removed = items(raw)
    assert created.data["触发条件"] == event and "恰好一条" in created.outcome
    assert "标识" in str(created.steps) and log in created.outcome
    for row, verb in ((edited, "修改"), (removed, "删除")):
        assert row.data["尝试"] == verb and log + "不可" + verb in row.outcome
        assert "副本" in row.setup and "回查" in str(row.steps)
    assert "年" not in str([r.outcome for r in (created, edited, removed)])


@pytest.mark.parametrize(("raw", "subject"), [
    (RETRY, "订单"), ("支付失败后，保持原支付单状态并提示失败原因，可再次发起付款", "支付单"),
])
def test_state_reason_and_manual_retry_are_separate(raw, subject):
    preserved, reason, retry = items(raw)
    assert subject in preserved.outcome and "一致" in preserved.outcome and "回查" in str(preserved.steps)
    assert "失败原因" in reason.outcome and "逐字" not in reason.outcome
    assert "允许" in retry.outcome and "再次发起" in retry.outcome and "自动重试" in str(retry.steps)
    assert "成功" not in retry.outcome and "未支付" not in preserved.outcome
    assert all("模拟" in r.setup for r in (preserved, reason, retry))


@pytest.mark.parametrize(("raw", "record", "resource"), [
    (REPLAY, "预约单", "名额"), ("同一订单重复提交时，仅扣减1次库存", "订单", "库存"),
    ("同一个申请单被重复提交时只占用一次额度", "申请单", "额度"),
])
def test_repeat_submits_change_resources_once_per_record_not_one_unit(raw, record, resource):
    repeated, concurrent = items(raw)
    assert [r.data["提交方式"] for r in (repeated, concurrent)] == ["先后", "并发"]
    for row in (repeated, concurrent):
        assert row.data["业务对象"] == record and row.data["资源"] == resource
        assert "对照" in str(row.steps) and "明细" in str(row.steps)
        assert "一次" in row.outcome and not any(w in row.outcome for w in ("拒绝", "一个", "成功两次"))
        assert "重复" in row.question


@pytest.mark.parametrize(("raw", "actor", "reviewer"), [
    (REVOCATION, "申请人", "审批人"),
    ("提交人在审核人处理前可主动撤回，审核通过后禁止撤回", "提交人", "审核人"),
])
def test_withdrawal_does_not_guess_what_happens_during_review(raw, actor, reviewer):
    permitted, denied = items(raw)
    assert all(r.data["操作者"] == actor and "回查" in str(r.steps) for r in (permitted, denied))
    assert reviewer + "处理前" in permitted.outcome and "允许撤回" in permitted.outcome
    assert "通过后禁止撤回" in denied.outcome
    assert "处理中" in permitted.question + denied.question
    assert "草稿" not in permitted.outcome


@pytest.mark.parametrize("raw", [
    "比如" + RETRY, RETRY + "，特殊账户除外", RETRY.replace("允许", "禁止自动"),
    RETRY.replace("支付", "退款"), ADDRESS + "，管理员除外", "原先" + ADDRESS,
    CANCEL + "，VIP例外", "目前" + CANCEL, "是否" + CANCEL, CANCEL.replace("禁止", "不禁止"),
    "拟" + REPLAY, "如果" + REPLAY, REPLAY.replace("同一", "不同"), REPLAY.replace("只", "不只"),
    REPLAY.replace("一次", "至少一次"), REPLAY.replace("一次", "一 次 或 两 次"),
    AUDIT.replace("删除", "修改"), AUDIT.replace("一条", "两条"), AUDIT.replace("，日志", "，操作日志"),
    AUDIT.replace("不可修改", "可以修改"), "下期" + AUDIT, "例如" + REVOCATION,
    REVOCATION.replace("审批通过", "审核通过"), REVOCATION.replace("审批通过", "代理人审批通过"),
])
def test_conditions_examples_other_objects_and_different_quantifiers_are_not_absorbed(raw):
    assert not event_effect(raw)
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("触发条件" in r["data"] or "提交方式" in r["data"] for r in rows)


def test_opposite_permissions_do_not_form_two_ready_requirements():
    for clause, opposed in [(CANCEL, CANCEL.replace("禁止", "允许")),
                            (ADDRESS, ADDRESS.replace("不可修改", "可修改")),
                            (REVOCATION, REVOCATION.replace("不得", "允许"))]:
        source = review_source(clause + "。\n" + opposed + "。")
        assert source.conflicts and not source.eligible
    assert not review_source(CANCEL + "。" + CANCEL.replace("已取消", "已确认").replace("禁止", "允许") + "。").conflicts


def test_state_contracts_survive_collection(api):
    assert_delivered(api, [ADDRESS, CANCEL, AUDIT, RETRY, REPLAY, REVOCATION])
