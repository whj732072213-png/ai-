"""人员数量是整数。交集决定同流程相反要求的冲突，计量不明时保留问题。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_guidance import prepare, progress
from tests.test_design_staffing import CHECK, SPECIAL
from tests.test_design_text_contracts import items
from tests.test_preparation import api

PERMIT = SPECIAL.replace("小于等于", "不超过")
DENY = "可用编制{}时，入职流程不得提交"
OVERLAPS = ("小于1", "小于1人", "不足1人", "不超过0人", "≤0人", "≤0", "为0", "为负数", "小于0", "小于0人",
            "等于零人", "为负一人", "少于一名", "不满1人", "不高于０人", "＝ 0 人", "≤ -2人", "大于等于0人",
            "不低于-1人", "为非正数")
DISJOINT = ("为1人", "大于0人", "至少1人", "为正数", "≥1人", "超过零人", "大于等于2人", "1人以上")


@pytest.mark.parametrize("limit", OVERLAPS)
@pytest.mark.parametrize("reverse", [False, True])
def test_integer_intersection_blocks_only_the_same_flow(limit, reverse):
    opposite = DENY.format(limit)
    pair = [opposite, PERMIT] if reverse else [PERMIT, opposite]
    raw = "。\n".join([*pair, CHECK]) + "。"
    r = review_source(raw)
    assert r.conflicts and r.eligible == [CHECK] and set(r.pending) == set(pair)
    view = preview_text(raw, False, with_actions=True)
    assert {x["basis"] for x in view["action_preview"]["rows"]} == {CHECK}
    assert "冲突" in str(view["sheet"]["questions"])


@pytest.mark.parametrize("term", DISJOINT)
def test_nonoverlapping_opposite_actions_are_distinct_human_quoted_rules(term):
    other = DENY.format(term)
    r = review_source(PERMIT + "。" + other + "。")
    assert r.eligible == [PERMIT, other] and not r.conflicts
    assert all(row.data["可用编制"] > 0 for row in items(other) if not row.exploratory)


@pytest.mark.parametrize("term", OVERLAPS[:10])
def test_another_process_does_not_conflict(term):
    other = DENY.format(term).replace("入职", "招聘")
    r = review_source(PERMIT + "。" + other + "。")
    assert r.eligible == [PERMIT, other] and not r.conflicts
    assert all("入职" not in r.outcome for r in items(other))


@pytest.mark.parametrize("term,inside,outside", [
    ("大于0人", {1}, {-1, 0}), ("≥1人", {1, 2}, {0}), ("等于0人", {0}, {-1, 1}),
    ("为负数", {-1}, {0, 1}), ("不足1人", {0}, {1, 2}), ("为非正数", {-1, 0}, {1}),
    ("小于等于零人", {-1, 0}, {1}), ("不低于2人", {2, 3}, {1}),
])
def test_boundary_vectors_respect_the_real_operator(term, inside, outside):
    text = SPECIAL.replace("小于等于 0 ", term)
    rows = items(text)
    assert {e.data["可用编制"] for e in rows if e.outcome} == inside
    assert {e.data["可用编制"] for e in rows if e.exploratory} == outside
    assert all(e.basis == text and e.question for e in rows if not e.outcome)


@pytest.mark.parametrize("term", ["≤0元", "≤0人次", "≤0小时", "≤0%", "不足0.5人", "低于约1人", "小于1 0人",
                                  "到达阈值", "不足", "不低于-零人", "大于等于1天", "不能确定"])
def test_unknown_units_and_conditions_are_not_permission_to_submit(term):
    unknown = DENY.format(term)
    r = review_source(unknown)
    assert r.pending and not r.eligible
    assert not assess_expectation(unknown, unknown, unknown)["eligible"]
    combined = PERMIT + "。" + unknown + "。" + CHECK
    view = preview_text(combined, False, with_actions=True)
    assert review_source(combined).eligible == [CHECK]
    assert {x["basis"] for x in view["action_preview"]["rows"]} == {CHECK}
    assert any("编制" in q["question"] for q in view["sheet"]["questions"])


@pytest.mark.parametrize("separator", ["；", "; ", ";\r\n", "。\n", "。", "\n", "\r\n"])
def test_consistent_conflict_view_and_empty_drafts(api, separator):
    raw = PERMIT + separator + DENY.format("不足1人")
    state = preview_text(raw, False, with_actions=True)
    assert not state["action_preview"]["planned"]
    assert not state["analysis"]["rules"]
    assert not assess_expectation(raw, raw, raw)["eligible"]
    rid, pids, cids = prepare(api, raw)
    assert not pids and not cids
    report = progress(api[0], rid)["source_coverage"]
    assert not report["eligible"] and report["pending"] == 2 and report["conflicts"]


def test_exportable_non_overlapping_or_separate_process_uses_original_terms(api):
    assert_delivered(api, (PERMIT, DENY.format("大于0人"), DENY.format("不足1人").replace("入职", "招聘")))


@pytest.mark.parametrize("separator", ["；", "。\n", "\n"])
@pytest.mark.parametrize("other", [
    "可用编制不满1人时，若不存在豁免，入职流程不得提交",
    "可用编制低于1人且满足附加条件时，入职流程不得提交",
    "可用编制不足时，入职流程不得提交",
    "可用编制低于1人时，入职流程不得提交，特定岗位除外",
])
def test_additional_or_missing_conditions_cannot_leave_a_definite_conclusion(separator, other):
    pair = PERMIT + separator + other
    assert not review_source(pair).eligible
    assert not assess_expectation(pair, pair, pair)["eligible"]
    assert not preview_text(pair, False, with_actions=True)["action_preview"]["planned"]
    different = PERMIT + "。" + other.replace("入职", "招聘")
    assert review_source(different).eligible == [PERMIT]


def test_overlapping_prohibitions_group_evidence_and_do_not_capture_other_intervals():
    opponents = [DENY.format(term) for term in OVERLAPS[:8]]
    outside = DENY.format("超过3人")
    r = review_source("。".join([PERMIT, *opponents, outside]))
    assert set(r.pending) == {PERMIT, *opponents}
    assert len(r.conflicts) == 1 and r.eligible == [outside]


@pytest.mark.parametrize("other,conflict", [
    ("可用编制等于1人时，入职流程不得提交", False),
    ("可用编制不足1人时，招聘流程不得提交", False),
    ("可用编制等于1人时，招聘流程不得提交", False),
    ("可用编制不足1人时，入职流程不得提交", True),
])
def test_doc_level_counts_do_not_use_only_the_prefix_before_the_quantity(other, conflict):
    from app.models import Requirement
    from app.requirement.ambiguity import detect_numeric_conflicts
    permit = PERMIT.replace("不超过 0 ", "等于0人")
    rules = [Requirement(id=i, title="编制核对", description=t) for i, t in enumerate([permit, other], 1)]
    assert bool(detect_numeric_conflicts(rules)) == conflict
    review = review_source(permit + "。" + other)
    assert bool(review.conflicts) == conflict
    assert review.eligible == ([] if conflict else [permit, other])
    rules[0].preconditions = ["仅适用门店"]
    rules[1].preconditions = ["仅适用总部"]
    assert not detect_numeric_conflicts(rules)


def test_one_requirement_with_multiple_policies_reports_the_real_source_once():
    from app.models import Requirement
    from app.requirement.ambiguity import detect_numeric_conflicts
    row = Requirement(id=7, title="人事", description=PERMIT + "；" + DENY.format("不足一人"))
    conflicts = detect_numeric_conflicts([row])
    assert len(conflicts) == 1 and conflicts[0]["requirement_ids"] == [7]
    assert "入职" in conflicts[0]["question"]
