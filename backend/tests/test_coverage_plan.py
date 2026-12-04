"""B2 生成前覆盖规划 · 维度映射/缺口清单/提示/生成后对照单测。"""
from types import SimpleNamespace

from app.testpoint.coverage_plan import (
    build_coverage_plan,
    coverage_hint_text,
    covered_dimensions_of_rule,
    dimension_for_category,
    suggested_dimensions,
    unresolved_after_generation,
)


def test_dimension_mapping_chinese_and_english():
    assert dimension_for_category("positive") == "positive"
    assert dimension_for_category("state_transition") == "state"
    assert dimension_for_category("idempotency") == "idempotent"
    assert dimension_for_category("业务主流程") == "positive"
    assert dimension_for_category("异常分支") == "negative"
    assert dimension_for_category("边界条件") == "boundary"
    assert dimension_for_category("权限控制") == "permission"
    assert dimension_for_category("状态流转") == "state"
    assert dimension_for_category("重复提交") == "idempotent"
    assert dimension_for_category("不存在的分类") is None


def test_suggested_dimensions_keyword_hints():
    state_rule = SimpleNamespace(name="审批通过后才能创建账号", description="审批通过后才能创建")
    assert suggested_dimensions(state_rule) == ["positive", "state"]
    boundary_rule = SimpleNamespace(name="金额上限", description="金额不得超过 10000 元")
    assert "boundary" in suggested_dimensions(boundary_rule)
    plain_rule = SimpleNamespace(name="员工信息完整", description="信息完整")
    assert suggested_dimensions(plain_rule) == ["positive"]


def test_build_coverage_plan_gaps_and_covered():
    rules = [
        SimpleNamespace(id=1, name="审批通过后才能创建账号", description="审批"),
        SimpleNamespace(id=2, name="金额上限", description="金额不得超过 10000 元"),
    ]
    existing = [
        SimpleNamespace(category="positive", rule_refs=[{"rule_id": 1, "name": "审批通过后才能创建账号"}]),
    ]
    plan = build_coverage_plan(SimpleNamespace(id=9), rules, existing, evidence_rule_ids={1})
    assert plan["rules_total"] == 2
    assert plan["gap_count"] == 2
    by_rule = {gap["rule_id"]: gap for gap in plan["gaps"]}
    assert by_rule[1]["missing_dimensions"] == ["state"]
    assert by_rule[1]["covered_dimensions"] == ["positive"]
    assert by_rule[1]["unverified_dimensions"] == []
    assert "positive" in by_rule[2]["missing_dimensions"]


def test_unverified_association_keeps_gap_and_lists_unverified():
    """docs/plans/17 §3.5：有关联但规则无证据 → 维度不验证、缺口不消除，另行列「待验证」。"""
    rules = [SimpleNamespace(id=1, name="审批通过后才能创建账号", description="审批")]
    points = [SimpleNamespace(category="positive", rule_refs=[{"rule_id": 1}])]
    plan = build_coverage_plan(SimpleNamespace(id=9), rules, points, evidence_rule_ids=set())
    assert plan["gap_count"] == 1
    gap = plan["gaps"][0]
    assert set(gap["missing_dimensions"]) == {"positive", "state"}
    assert gap["unverified_dimensions"] == ["positive"]


def test_verified_association_with_rule_evidence():
    """规则有证据 → 关联维度已验证，仅无关联维度保持缺口。"""
    rules = [SimpleNamespace(id=1, name="审批通过后才能创建账号", description="审批")]
    points = [SimpleNamespace(category="positive", rule_refs=[{"rule_id": 1}])]
    plan = build_coverage_plan(SimpleNamespace(id=9), rules, points, evidence_rule_ids={1})
    gap = plan["gaps"][0]
    assert gap["missing_dimensions"] == ["state"]
    assert gap["unverified_dimensions"] == []


def test_coverage_hint_text_empty_when_no_gaps():
    assert coverage_hint_text({"gaps": []}) == ""
    hint = coverage_hint_text(
        {"gap_count": 1, "gaps": [{"rule_id": 1, "rule_name": "金额上限", "missing_dimensions": ["boundary"]}]}
    )
    assert "金额上限" in hint and "boundary" in hint


def test_unresolved_after_generation():
    rules = [SimpleNamespace(id=1, name="审批通过后才能创建账号", description="审批")]
    plan = build_coverage_plan(SimpleNamespace(id=9), rules, [], evidence_rule_ids={1})
    candidates = [
        {"category": "positive", "rule_refs": [{"rule_id": 1, "name": "审批通过后才能创建账号"}]},
        {"category": "state", "rule_refs": [{"rule_id": 1, "name": "审批通过后才能创建账号"}]},
    ]
    assert unresolved_after_generation(plan, rules, candidates, evidence_rule_ids={1}) == []
    partial = [{"category": "positive", "rule_refs": [{"rule_id": 1, "name": "审批通过后才能创建账号"}]}]
    unresolved = unresolved_after_generation(plan, rules, partial, evidence_rule_ids={1})
    assert len(unresolved) == 1 and unresolved[0]["missing_dimensions"] == ["state"]


def test_unresolved_unverified_association_not_resolved():
    """规则无证据时，候选点关联不验证 → 对照仍列未解决。"""
    rules = [SimpleNamespace(id=1, name="审批通过后才能创建账号", description="审批")]
    plan = build_coverage_plan(SimpleNamespace(id=9), rules, [], evidence_rule_ids=set())
    candidates = [
        {"category": "positive", "rule_refs": [{"rule_id": 1}]},
        {"category": "state", "rule_refs": [{"rule_id": 1}]},
    ]
    unresolved = unresolved_after_generation(plan, rules, candidates, evidence_rule_ids=set())
    assert len(unresolved) == 1
    assert set(unresolved[0]["missing_dimensions"]) == {"positive", "state"}
    assert set(unresolved[0]["unverified_dimensions"]) == {"positive", "state"}


def test_covered_dimensions_supports_dict_points():
    points = [{"category": "权限控制", "rule_refs": [{"rule_id": 5}]}]
    assert covered_dimensions_of_rule(points, 5) == {"permission"}
