"""A2 rule_refs/covered_rules 统一口径 · 解析与兜底映射单测。"""
from types import SimpleNamespace

from app.testpoint.rule_refs import name_to_ids_by_requirement, rule_ids_from_refs


def _rule(rule_id, name, requirement_id):
    return SimpleNamespace(id=rule_id, name=name, requirement_id=requirement_id)


def test_rule_id_preferred():
    refs = [{"rule_id": 7, "name": "旧名"}]
    assert rule_ids_from_refs(refs, requirement_id=1, name_to_ids={}) == {7}


def test_name_fallback_within_requirement():
    rules = [_rule(11, "请假需提前一天", 5), _rule(12, "请假需提前一天", 6)]
    name_to_ids = name_to_ids_by_requirement(rules)
    refs = [{"name": "请假需提前一天"}]
    assert rule_ids_from_refs(refs, requirement_id=5, name_to_ids=name_to_ids) == {11}
    # 限定 requirement_id：不得串到需求 6 的同名规则
    assert rule_ids_from_refs(refs, requirement_id=6, name_to_ids=name_to_ids) == {12}


def test_name_fallback_missing_name():
    assert rule_ids_from_refs([{"name": "不存在的规则"}], requirement_id=5, name_to_ids={}) == set()


def test_same_name_all_ids_included():
    rules = [_rule(21, "金额校验", 9), _rule(22, "金额校验", 9)]
    name_to_ids = name_to_ids_by_requirement(rules)
    assert rule_ids_from_refs([{"name": "金额校验"}], requirement_id=9, name_to_ids=name_to_ids) == {21, 22}


def test_rule_id_zero_counted_and_bool_ignored():
    # rule_id=0 是合法整数 id 应计入；True/False 是布尔不得当作 id（防御）
    refs = [{"rule_id": 0}, {"rule_id": True, "name": "x"}]
    assert rule_ids_from_refs(refs, requirement_id=1, name_to_ids={}) == {0}


def test_non_dict_refs_ignored():
    assert rule_ids_from_refs([None, "字符串", 3], requirement_id=1, name_to_ids={}) == set()


def test_name_to_ids_skips_blank_names():
    rules = [_rule(31, "", 1), _rule(32, "   ", 1), _rule(33, "正常规则", 1)]
    name_to_ids = name_to_ids_by_requirement(rules)
    assert 1 in name_to_ids and "正常规则" in name_to_ids[1] and len(name_to_ids[1]) == 1
