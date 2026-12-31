"""到达与超过、固定耗时和明确起点分别取证。"""
import pytest

from app.requirement.decisions import decision
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.temporal_claims import temporal
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


CAP = "报名人数达到 30 人时停止报名，未达到时仍可报名"
DUE = "下单后超过 10 分钟仍未确认的预约自动取消"
WORK = "领取人提交申请后，仓管员应在 2 个工作日内完成复核"
SEQUENCE = "连续三次验证失败后，必须重新登录"
RELEASE = "会议室预订取消后，系统须在 5 分钟内释放对应时段"


@pytest.mark.parametrize(("raw", "trigger", "actor", "count"), [
    (WORK, "领取人提交申请", "仓管员", 2),
    ("申请人提交申请单后，主管须在三工作日内完成审批", "申请人提交申请单", "主管", 3),
    ("用户提交工单后，客服需在1个工作日内完成受理", "用户提交工单", "客服", 1),
])
def test_due_uses_the_submission_event_not_the_current_time(raw, trigger, actor, count):
    actual, boundary = items(raw)
    assert trigger in actual.outcome and actor in actual.outcome
    assert actual.data["期限工作日"] == count and "日历" in actual.question
    assert actual.data["次工作日起算示例"] not in actual.outcome
    assert boundary.exploratory and "截止" in boundary.question


@pytest.mark.parametrize(("raw", "action", "count"), [
    (SEQUENCE, "验证", 3), ("连续5次认证失败后用户需要重新登录", "认证", 5),
    ("连续两次操作失败后，须重新登录", "操作", 2),
])
def test_count_before_action_keeps_the_interrupted_attempt_separate(raw, action, count):
    before, at, broken = items(raw)
    assert (before.data["连续失败次数"], at.data["连续失败次数"]) == (count - 1, count)
    assert action in before.outcome and "未达到" in before.outcome
    assert action in at.outcome and "需要重新登录" in at.outcome
    assert broken.exploratory and "计数" in broken.question


@pytest.mark.parametrize(("raw", "resource", "limit"), [
    (RELEASE, "会议室", 300),
    ("场地预约取消后，应在2小时内释放原时段", "场地", 7200),
    ("工位预订取消后，系统必须在60秒内释放对应的时段", "工位", 60),
])
def test_slot_release_tracks_resource_interval_and_deadline_without_inferring_automation(raw, resource, limit):
    row, = items(raw)
    assert row.data["资源"] == resource and row.data["时限秒数"] == limit
    assert resource in row.outcome and "时段" in row.outcome and "自动" not in row.outcome
    assert "相邻" in str(row.steps) and "回查" in str(row.steps)
    assert "恰好" in row.question and "其他" not in row.outcome


@pytest.mark.parametrize("raw", [
    "非" + SEQUENCE, "示例：" + SEQUENCE, SEQUENCE.replace("连续", "累计"), SEQUENCE.replace("三", "一"),
    SEQUENCE.replace("三", "1 2"), SEQUENCE.replace("必须", "不必"), SEQUENCE + "，管理员除外",
    "不要求" + WORK, WORK.replace("工作日", "自然日"), WORK.replace("应在", "不应在"),
    "假设" + RELEASE, "旧版" + RELEASE, RELEASE.replace("对应时段", "所有时段"),
    RELEASE.replace("须在", "可能在"), RELEASE.replace("5 分钟", "5 个工作日"), RELEASE + "，节假日除外",
])
def test_timing_match_keeps_conditions_and_day_types(raw):
    assert not temporal(raw)


def test_counter_calendar_and_slot_survive_review(api):
    assert_delivered(api, [WORK, SEQUENCE, RELEASE])


def test_rephrased_timing_is_grouped_only_for_the_same_action():
    assert review_source(SEQUENCE + "。连续验证失败4次后，必须重新登录。").conflicts
    assert review_source(RELEASE + "。" + RELEASE.replace("5 分钟", "301秒") + "。").conflicts
    assert not review_source(RELEASE + "。" + RELEASE.replace("5 分钟", "300秒") + "。").conflicts
    assert not review_source(WORK + "。" + WORK.replace("复核", "审批").replace("2 ", "3 ") + "。").conflicts


@pytest.mark.parametrize(("raw", "verb", "n", "inclusive"), [
    (CAP, "报名", 30, True),
    ("当预约人数达到十人时，暂停预约，未达到时仍可预约", "预约", 10, True),
    ("登记人数超过 8 人时停止登记，未超过时仍可登记", "登记", 8, False),
    ("报名人数达到1人时停止报名，否则仍可报名", "报名", 1, True),
])
def test_distinguish_current_count_and_new_participant(raw, verb, n, inclusive):
    rows = items(raw)
    actual = {int(r.data["输入值"][verb + "人数"]): r for r in rows}
    assert set(actual) == {n - 1, n, n + 1}
    for count, row in actual.items():
        stopped = count >= n if inclusive else count > n
        assert row.data["命中条件"] is stopped
        assert ("停止" + verb in row.outcome or "暂停" + verb in row.outcome) == stopped
        assert ("允许" + verb in row.outcome) != stopped
        assert "操作前" in str(row.steps) and "回查" in str(row.steps)
        assert "自动" not in row.outcome and "候补" not in row.outcome


@pytest.mark.parametrize(("raw", "origin", "limit", "action", "result"), [
    (DUE, "下单", 600, "确认", "取消"),
    ("提交后，超过一小时仍未审核的申请自动作废", "提交", 3600, "审核", "作废"),
    ("创建后超过30秒未付款的订单自动关闭", "创建", 30, "付款", "关闭"),
    ("预约成功后超过2分钟未确认的预约单自动取消", "预约成功", 120, "确认", "取消"),
])
def test_strict_expiry_uses_declared_origin_and_a_completed_control(raw, origin, limit, action, result):
    rows = items(raw)
    pending = {r.data["经过秒数"]: r for r in rows if "未" + action in r.data.values()}
    assert len(rows) == 4 and set(pending) == {limit - 1, limit, limit + 1}
    for row in rows:
        assert row.data["计时起点"] == origin and origin in str(row.steps)
        assert "立即" not in row.outcome and "起算" not in row.question
        if action != "付款":
            assert "支付" not in str(row)
    for second, row in pending.items():
        assert ("应自动" + result in row.outcome) == (second > limit)
    assert "恰好等于" in str(pending[limit].steps)
    assert "延迟" in pending[limit + 1].question
    complete, = [r for r in rows if "已" + action in r.data.values()]
    assert "不符合" in complete.outcome and "自动" + result in complete.outcome


@pytest.mark.parametrize("raw", [
    CAP.replace("未达到", "未超过"), CAP.replace("未达到", "超过"),
    CAP.replace("停止报名", "停止登记"), CAP.replace("仍可报名", "仍可预约"),
    CAP.replace("仍可报名", "仍需报名"), CAP.replace("30", "3 0"), CAP.replace("30", "0"),
    CAP.replace("30 人", "30 个"), CAP.replace("停止", "不停止"),
    CAP.replace("30", "总计超过2"), CAP.replace("30", "最低达到1"),
    "假如" + CAP, "例如" + CAP, CAP + "，VIP除外", "原先" + CAP, "仅当" + CAP,
    DUE.replace("超过", "达到"), DUE.replace("超过", "未超过"), DUE.replace("仍未", "已"),
    DUE.replace("10", "1 0"), DUE.replace("自动", "不自动"), "示例" + DUE,
    "上次" + DUE, "超过10分钟未确认或未支付的预约自动取消", DUE + "，节假日除外",
])
def test_partial_or_inconsistent_threshold_does_not_create_a_branch(raw):
    assert not decision(raw) and not temporal(raw)
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("命中条件" in r["data"] or "计时起点" in r["data"] for r in rows)


def test_equal_units_and_same_trigger_can_be_compared_without_guessing_an_origin():
    other = DUE.replace("10 分钟", "12 分钟")
    assert review_source(DUE + "。" + other + "。").conflicts
    assert review_source(DUE + "。" + DUE.replace("10 分钟", "601秒") + "。").conflicts
    assert not review_source(DUE + "。" + DUE.replace("10 分钟", "600秒") + "。").conflicts
    assert not review_source(DUE + "。" + other.replace("下单后", "创建后") + "。").conflicts
    assert not review_source(DUE + "。" + other.replace("预约", "订单") + "。").conflicts
    assert review_source(CAP + "。" + CAP.replace("30 人", "31 人") + "。").conflicts


def test_confirmed_boundaries_are_retained_at_every_step(api):
    assert_delivered(api, [CAP, DUE])


@pytest.mark.parametrize("raw", [
    "旧版" + CAP, "现状：" + CAP, "背景：\n" + CAP, "目前报名人数达到30人时仍可报名",
    "当前仍可预约", "下期计划：" + CAP, "本期不做：" + CAP,
])
def test_existing_behavior_stays_outside_the_confirmed_action(raw):
    assert not review_source(raw + "。").eligible
