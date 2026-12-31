"""时序以服务已记录的时点为锚。重试不含首调，查单次数含首查。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

RETRY = "物流查询接口第一次超时后等待3秒再重试1次，仍超时则返回“未查到轨迹”"
POLL = ("查单频率采用退避策略：首次 10 秒后查询，之后间隔依次为 20 秒、1 分钟、90 秒，共 4 次；"
        "仍未取得明确结果时，转入低频任务，每 15 分钟查询一次，持续 8 小时；"
        "超过 8 小时仍无明确结果的支付单，标记为长期挂账并进入人工处理")


@pytest.mark.parametrize("raw,ms,literal", [
    (RETRY, 3000, "未查到轨迹"),
    ("查询服务首次超时后等 1 分钟重试一次，仍超时则返回“请 稍后再查”", 60000, "请 稍后再查"),
    ("支付接口首次超时后等待250毫秒再重试1次，仍超时则返回“查询延迟，请重试”", 250, "查询延迟，请重试"),
])
def test_timeout_uses_first_timeout_not_call_start_and_replays_literal(raw, ms, literal):
    rows = items(raw)
    failed = next(r for r in rows if literal in r.outcome)
    assert failed.data["等待毫秒"] == ms
    assert failed.data["总调用次数"] == 2 and failed.data["重试次数"] == 1
    assert "首次超时" in "".join(failed.steps)
    assert "第 3 次" in failed.outcome and "不" in failed.outcome
    assert not any("自动成功" in r.outcome or "504" in r.outcome for r in rows)


def test_multiple_gaps_are_intervals_with_a_later_separate_deadline():
    first, slow, limit = items(POLL)
    assert first.data["首查及间隔秒"] == [10,20,60,90]
    assert first.data["累计秒"] == [10,30,90,180]
    assert "4 次" in first.outcome
    assert "第 4 次" in slow.outcome and "15 分钟" in slow.outcome and "8 小时" in slow.outcome
    assert limit.data["相对秒"] == [28799,28800,28801]
    assert "恰好" in limit.outcome and "超过" in limit.outcome and "长期挂账" in limit.outcome
    assert "人工" in limit.outcome and "支付失败" not in limit.outcome


def test_a_short_schedule_changes_inputs_and_does_not_guess_endpoint_inclusivity():
    raw = POLL.replace("20 秒、1 分钟、90 秒，共 4 次", "1 分钟，共两次").replace("15 分钟","20 分钟")
    first, slow, limit = items(raw)
    assert first.data["累计秒"] == [10,70]
    assert "第 2 次" in slow.outcome and "20 分钟" in slow.outcome
    assert not any("24 次" in r.outcome for r in (slow,limit))


@pytest.mark.parametrize("raw", [
    POLL.replace("共 4", "共 3"), POLL.replace("超过 8", "超过 12"),
    POLL.replace("15 分钟", "0 分钟"), POLL.replace("10 秒", "1 0 秒"),
    POLL.replace("仍无明确结果", "已有明确结果"), POLL.replace("超过", "达到"),
    RETRY.replace("1次", "2次"), RETRY.replace("3秒", "0秒"), RETRY.replace("未查到轨迹", "  "),
    RETRY.replace("第一次超时", "第一次成功"),
])
def test_inconsistent_count_or_ambiguous_anchors_do_not_emit_timed_verdict(raw):
    assert not any(r.outcome for r in structured_plan(raw,raw).items)


@pytest.mark.parametrize("raw", [POLL, RETRY])
def test_scope_and_explicit_adoption_gate(raw):
    for prefix in ("现状：", "下期才支持的功能如下：\n- ", "本次暂不实现："):
        assert not review_source(prefix+raw+"。").eligible
    assert not review_source(raw+"，是否采用待确认？").eligible


def test_compare_equal_intervals_by_unit_but_not_different_messages():
    assert len(review_source(RETRY+"。\n"+RETRY.replace("3秒", "3000毫秒")+"。").eligible) == 2
    for source, altered in [(RETRY, RETRY.replace("3秒","1分钟")), (RETRY, RETRY.replace("未查到轨迹","未知")),
                            (POLL, POLL.replace("10 秒","18 秒")), (POLL, POLL.replace("15 分钟","25 分钟"))]:
        assert not review_source(source+"。\n"+altered+"。").eligible


def test_retry_and_polling_delivery(api):
    assert_delivered(api,[RETRY, POLL])
