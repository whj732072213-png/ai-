"""未支付关单的计时、扫描、各处释放和失败补偿分别核对。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import BusinessRule, Execution, TestCase
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation, quote_preserves_scope
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

TIME = "订单创建后 30 分钟未完成支付自动关闭"
CONFIG = TIME + "，该时长由运营后台配置，可选值为 15 分钟、30 分钟、60 分钟，按业务线维度配置"
SCAN = "关单任务由定时任务每分钟扫描一次到期订单"
ACTIONS = (
    "关闭订单并将状态置为已关闭",
    "释放锁定的库存",
    "退回未使用的优惠券并恢复其可用状态",
    "关闭该订单下所有未完成的支付单",
    "向渠道关闭已生成但未支付的预支付单",
)
MAIN = "关单动作包含五步：" + "；".join(ACTIONS)
TAIL = "五步动作需保证最终一致，任一步骤失败进入重试队列，重试 3 次仍失败时告警"
BOTH = MAIN + "。" + TAIL
FULL = CONFIG + "。" + SCAN + "。\n" + BOTH + "。"


@pytest.mark.parametrize("n", [1, 2, 15, 35, 90, 120])
def test_close_exercises_before_at_and_after_without_conflating_threshold_and_scan(n):
    rows = items(TIME.replace("30", str(n)))
    live = [r for r in rows if r.data.get("支付状态") == "未完成支付" and r.outcome]
    seconds = n * 60
    assert {seconds - 1, seconds, seconds + 1} <= {r.data["距创建秒"] for r in live}
    for r in live:
        assert "订单" in "".join(r.steps) and "关闭" in r.outcome
        assert ("尚未" in r.outcome) == (r.data["距创建秒"] < seconds)
        assert not any(word in r.outcome for word in ("立即", "恰好关闭", "最多延迟", "扫描周期"))
    assert any(r.data.get("支付状态") == "已完成支付" for r in rows)
    assert any(r.exploratory and "同时" in r.question for r in rows)


@pytest.mark.parametrize(
    "raw,current,allowed",
    [
        (CONFIG, 30, {15, 30, 60}),
        (CONFIG.replace("60 分钟", "1 小时"), 30, {15, 30, 60}),
        (CONFIG.replace("30 分钟", "五分钟").replace("15 分钟", "三分钟"), 5, {3, 5, 60}),
        (CONFIG.replace("15 分钟、30 分钟、60 分钟", "30 分钟、45 分钟"), 30, {30, 45}),
    ],
)
def test_configuration_values_are_parsed_and_compared_across_lines(raw, current, allowed):
    rows = items(raw)
    assert any(r.data.get("原文分钟") == current for r in rows)
    assert {r.data["配置分钟"] for r in rows if r.data.get("配置分钟")} == allowed
    for delay in allowed:
        assert any(
            r.data.get("配置分钟") == delay and "订单" in "".join(r.steps) and str(delay) in r.outcome and "关闭" in r.outcome
            for r in rows
        )
    assert any("甲" in str(r.data) and "乙" in str(r.data) and "业务线" in r.outcome for r in rows)
    assert any(r.data.get("非候选分钟") not in (None, *allowed) and "可选" in r.outcome for r in rows)
    assert all("默认" not in r.outcome and "告警" not in r.outcome for r in rows)


@pytest.mark.parametrize("interval,sec", [("每分钟", 60), ("每 2 分钟", 120), ("每五分钟", 300), ("每小时", 3600)])
def test_scan_frequency_by_three_successive_dispatches_does_not_set_a_completion_sla(interval, sec):
    rows = items(SCAN.replace("每分钟", interval))
    point = next(r for r in rows if r.data.get("扫描间隔秒") == sec)
    assert len(point.data["采样秒"]) >= 3 and all(b - a == sec for a, b in zip(point.data["采样秒"], point.data["采样秒"][1:]))
    assert "到期订单" in point.outcome and str(sec) in point.outcome and "立即关闭" not in point.outcome
    assert "扫描" in "".join(point.steps) and "任务" in "".join(point.steps)


def test_actual_inventory_coupons_payment_orders_and_channel_are_reconciled_independently():
    rows = items(MAIN)
    verified = [r for r in rows if r.outcome]
    assert {r.basis for r in verified} == set(ACTIONS)
    assert len({tuple(r.steps) for r in verified}) >= 5
    for action, labels in zip(ACTIONS, [("已关闭",), ("释放", "库存"), ("可用", "优惠券"), ("未完成", "支付单"), ("渠道", "预支付单")]):
        row = next(r for r in verified if r.basis == action)
        assert all(label in row.outcome for label in labels)
        assert "回查" in "".join(row.steps) and row.data
    assert all("重试队列" not in r.outcome and "告警" not in r.outcome for r in rows)
    assert any("两" in str(r.data) or "2" in str(r.data) for r in rows if r.basis == ACTIONS[3])


@pytest.mark.parametrize("attempts", [1, 2, 3, 5])
@pytest.mark.parametrize("gap", ["。", "。\n", "\r\n", "；"])
def test_fault_at_every_step_counts_additional_retries_then_recovery(attempts, gap):
    tail = TAIL.replace("3", str(attempts))
    raw = MAIN + gap + tail
    rows = items(raw)
    failed = [r for r in rows if "告警" in r.outcome]
    assert {r.data["故障动作"] for r in failed} == set(ACTIONS)
    assert len(failed) == len(ACTIONS)
    for row in failed:
        assert row.data["重试次数"] == attempts and row.data["总尝试次数"] == attempts + 1
        steps = "".join(row.steps)
        assert row.basis == tail and "告警" in steps and "队列" in steps and "重试" in row.outcome
        assert "回滚" not in row.outcome and "立即" not in row.outcome
    recovered = [r for r in rows if r.data.get("恢复于第几次重试") == attempts]
    assert {r.data["故障动作"] for r in recovered} == set(ACTIONS)
    assert all("最终一致" in r.outcome and "告警" not in r.outcome for r in recovered)
    assert any(r.question and "间隔" in r.question for r in rows)


def test_counted_actions_accept_other_counts_and_source_order_without_inventing_steps():
    pair = "关单动作包括 2 步：" + ACTIONS[3] + "；" + ACTIONS[0] + "。" + TAIL.replace("五步", "两步")
    rows = items(pair)
    assert [r.basis for r in rows if r.basis in ACTIONS] == [ACTIONS[3], ACTIONS[0]]
    assert {r.data.get("故障动作") for r in rows if r.data.get("故障动作")} == {ACTIONS[0], ACTIONS[3]}
    assert all("优惠券" not in r.outcome and "库存" not in r.outcome for r in rows)


@pytest.mark.parametrize(
    "raw",
    [
        TIME.replace("未完成支付", "完成支付"),
        TIME.replace("30", "0"),
        CONFIG.replace("30 分钟未", "20 分钟未"),
        CONFIG.replace("60 分钟", "半小时"),
        CONFIG.replace("60 分钟", "30 分钟"),
        CONFIG.replace("30 分钟", "3 0 分钟"),
        SCAN.replace("一次", "两次"),
        SCAN.replace("到期", "未到期"),
        MAIN.replace("五步", "四步"),
        MAIN.replace(ACTIONS[0], ACTIONS[1]),
        MAIN.replace("释放", "不释放"),
        "建议" + MAIN,
        "旧版" + BOTH,
        "不要求" + MAIN,
        TAIL,
        BOTH.replace("3 次", "0 次"),
        BOTH.replace("3 次", "待定次数"),
        BOTH.replace("五步动作", "四步动作"),
        BOTH.replace("失败进入", "失败不进入"),
        BOTH.replace("告警", "不告警"),
        BOTH.replace("最终一致", "强一致"),
    ],
)
def test_mismatches_unknown_effects_and_changed_predicates_do_not_reuse_confirmed_plans(raw):
    assert not structured_plan(raw, raw).items
    assert MAIN not in review_source(raw).eligible


@pytest.mark.parametrize(
    "first,second",
    [
        (TIME, TIME.replace("30", "20")),
        (CONFIG, CONFIG.replace("15 分钟", "10 分钟")),
        (SCAN, SCAN.replace("每分钟", "每 3 分钟")),
        (BOTH, BOTH.replace("3 次", "5 次")),
    ],
)
def test_conflicting_clocks_and_retry_counts_do_not_generate_two_truths(first, second):
    raw = first + "。" + second + "。"
    report = review_source(raw)
    assert not report.eligible and report.conflicts
    assert not assess_expectation(first, first, second)["eligible"]


@pytest.mark.parametrize("raw", [FULL, FULL.replace("；", "；\n"), FULL.replace("。五步动作", "。\r\n五步动作")])
def test_from_original_to_each_check_and_worksheet_with_persisted_grouping(api, raw):
    c, sessions = api
    state = review_source(raw)
    assert len(state.eligible) == 3 and not state.pending and not state.conflicts
    original = state.eligible[-1]
    assert ACTIONS[-1] in original and TAIL in original
    assert not quote_preserves_scope(raw, original[: original.index("。")])
    assert not quote_preserves_scope(raw, TAIL)
    rid, pts, ids = prepare(api, raw)
    assert len(pts) == 3 and len(ids) == sum(len(structured_plan(q, raw).items) for q in state.eligible)
    with sessions() as db:
        assert not db.query(Execution).count()
        assert [r.description for r in db.query(BusinessRule).order_by(BusinessRule.id)] == state.eligible
        for r in db.query(TestCase):
            assert r.status == "needs_review" and r.expected_result == r.evidence[0]["quote"] in state.eligible
            assert not any("条件分支" in issue for issue in r.quality_issues)
    approve_all(c, pts, ids)
    status = progress(c, rid, collect=True)
    checks = status["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] > 0
    assert not (checks["unmatched_cases"] or checks["unmapped"])
    assert all(row["line"] == 1 + raw[: raw.index(row["basis"])].count("\n") for row in checks["rows"])
    assert len(status["bundle"]["items"]) == len(ids)


@pytest.mark.parametrize(
    "simple,extended",
    [
        (TIME, CONFIG),
        (TIME.replace("创建", "生成"), CONFIG),
        (TIME.replace("30 分钟", "一小时"), CONFIG.replace("30 分钟未", "60 分钟未")),
        (MAIN, BOTH),
        (MAIN.replace("五步", "5 步"), BOTH),
        (CONFIG, CONFIG.replace("15 分钟、30 分钟、60 分钟", "1 小时、15 分钟、30 分钟")),
    ],
)
def test_unspecified_dimension_and_equivalent_units_are_not_a_conflict(simple, extended):
    report = review_source(simple + "。" + extended + "。")
    assert not report.conflicts and extended in report.eligible
    assert not assess_expectation(extended, extended, simple)["eligible"]


@pytest.mark.parametrize("bad", ["待确定", "未给定", "未明确", "待核实", "0", "-5", "三 〇", "30 或 60"])
def test_unknown_or_invalid_close_time_is_a_question_even_if_some_trigger_is_visible(bad):
    raw = TIME.replace("30", bad)
    state = review_source(raw + "。")
    assert not state.eligible and state.pending
    assert not structured_plan(raw, raw).items


@pytest.mark.parametrize("value", ["待确定", "待核实", "未给定"])
def test_unassigned_approval_threshold_is_not_a_default_or_a_generic_rule(value):
    raw = "单笔退款金额大于" + value + "元时必须由财务审核"
    assert not review_source(raw).eligible and not assess_expectation(raw, raw, raw)["eligible"]


def test_order_close_recovers_only_named_resources_without_two_simultaneous_active_payments():
    rows = items(BOTH)
    states = next(r.data for r in rows if r.basis == ACTIONS[3])
    assert len(states["本单初态"]) == 2 and states["本单初态"].count("支付中") == 1
    assert all("立即到账" not in r.outcome and "自动退款" not in r.outcome for r in rows)
