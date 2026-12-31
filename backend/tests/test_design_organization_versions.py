"""组织树按父子关系取证，编码和历史版本采用独立的读回结果。"""
from datetime import date

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


TREE = "组织架构以树形结构呈现，每个组织单元包含编码、名称、上级单元、负责人、层级、成本中心、生效日期与失效日期八项要素"
CODE = "组织编码全局唯一且创建后不可修改，作为与财务、门禁等外部系统对接的稳定标识"
CHANGE = "新建、调整、撤销组织单元均以“生效日期”为基准，不允许直接修改历史数据"
EXPIRE = "组织单元被撤销时，其失效日期置为撤销生效日，历史版本保留"
VERSION = "组织架构的新建、调整、撤销均按生效日期生成版本，历史版本查询结果正确，重叠区间保存被拒绝"
ALL = (TREE, CODE, CHANGE, EXPIRE, VERSION)


@pytest.mark.parametrize("clauses", [(r,) for r in ALL] + [ALL])
def test_tree_and_org_versions_go_through_both_reviews_with_exact_sources(api, clauses):
    labels = [r.title for q in clauses for r in items(q)]
    assert len(labels) == len(set(labels))
    assert_delivered(api, clauses)


@pytest.mark.parametrize("line,names", [
    (TREE, "编码 名称 上级单元 负责人 层级 成本中心 生效日期 失效日期"),
    ("组织结构以树形展示，每个组织单元包括名称、上级组织、组织编码及负责人4个字段",
     "名称 上级组织 组织编码 负责人"),
    ("部门架构按树形结构展示，每个部门包含编码、名称、上级部门三项要素", "编码 名称 上级部门"),
])
def test_structure_and_record_have_distinct_strong_oracles(line, names):
    rows = items(line)
    tree = next(r for r in rows if "父子关系" in r.data)
    detail = next(r for r in rows if "单元资料" in r.data)
    assert tree is not detail
    links = tree.data["父子关系"]
    assert len(set(links.values())) >= 2
    assert all(child in tree.outcome and parent in tree.outcome for child, parent in links.items())
    assert "树" in str(tree.steps) and "回查" in str(detail.steps)
    assert list(detail.data["单元资料"]) == names.split()
    for key in names.split():
        assert key in detail.outcome and detail.data["单元资料"][key]
    if "生效日期" in names:
        record = detail.data["单元资料"]
        assert date.fromisoformat(record["生效日期"]) < date.fromisoformat(record["失效日期"])
    assert not any("必填" in r.outcome for r in rows)


@pytest.mark.parametrize("entity,key", [("组织", "编码"), ("部门", "编号"), ("门店", "编码")])
def test_global_code_uniqueness_and_immutability_are_not_the_same_condition(entity, key):
    subject = entity + key
    raw = CODE if entity == "组织" else subject + "全局唯一，创建后不得修改"
    rows = items(raw)
    collision = next(r for r in rows if "重复编码" in r.data and "并发" not in r.title)
    race = next(r for r in rows if "并发" in r.title)
    edit = next(r for r in rows if "新编码" in r.data)
    assert all(subject in r.outcome for r in (collision, race, edit))
    assert collision.data["重复编码"] in collision.outcome
    assert "全局" in collision.outcome and "创建" in str(collision.steps)
    assert "并发" in str(race.steps) and "最多" in race.outcome
    assert edit.data["原编码"] != edit.data["新编码"] and edit.data["原编码"] in edit.outcome
    assert "修改" in str(edit.steps) and "重开" in str(edit.steps)
    assert not any("同步成功" in r.outcome or "重试" in r.outcome for r in rows)


def test_subsequent_lookup_uses_original_effective_date_and_keeps_history_immutable():
    actions = items(CHANGE)
    assert {r.data["动作"] for r in actions} >= {"新建", "调整", "撤销", "直接修改历史"}
    for r in actions:
        assert "历史" in str(r.steps) and "生效" in str(r.steps)
        if r.data["动作"] != "直接修改历史":
            assert r.data["生效日期"] in r.outcome and "00:00" not in r.outcome
            assert "前" in str(r.steps)
        else:
            assert "不" in r.outcome
    records = items(EXPIRE)
    assert any("失效日期" in r.outcome and r.data["撤销生效日"] in r.outcome for r in records)
    assert any("历史版本" in r.outcome and "回查" in str(r.steps) for r in records)
    assert all(r.data["撤销生效日"] != r.data["申请日"] for r in records)


def test_version_conflict_requires_actual_interval_overlap_not_shared_endpoint():
    rows = items(VERSION)
    assert {r.data.get("动作") for r in rows} >= {"新建", "调整", "撤销"}
    blocked = next(r for r in rows if "重叠" in r.title)
    a, b = [list(map(date.fromisoformat, blocked.data[k])) for k in ("已有期间", "申请期间")]
    assert a[0] < b[0] < a[1] < b[1]
    assert "拒绝" in blocked.outcome and "回查" in str(blocked.steps)
    assert "历史" in str(rows) and "版本" in str(rows)


@pytest.mark.parametrize("raw", [
    TREE.replace("八项", "七项"), TREE.replace("成本中心", "负责人"),
    CODE.replace("全局唯一", "部门内唯一"), CODE.replace("不可修改", "可修改"),
    CODE.replace("全局唯一", "无需全局唯一"), "如需接入外部系统，" + CODE,
    CHANGE.replace("不允许", "允许"), EXPIRE.replace("撤销生效日", "提交日"),
    VERSION.replace("拒绝", "允许"), VERSION.replace("生效日期", "申请日期"),
    "下期计划：" + TREE, "历史上" + CHANGE, "待确认：" + VERSION, "示例：" + CODE,
])
def test_changed_or_non_target_wording_cannot_inherit_the_check(raw):
    assert not any("单元资料" in r.data or "重复编码" in r.data or "申请期间" in r.data
                   or "撤销生效日" in r.data or "直接修改历史" in str(r.data)
                   for r in structured_plan(raw, raw).items)


@pytest.mark.parametrize("line", [TREE.replace("八项", "七项"), TREE.replace("成本中心", "负责人")])
def test_duplicate_or_mismatched_fields_require_confirmation(line):
    assert not review_source(line).eligible and review_source(line).pending == [line]
    assert not assess_expectation(line, line, line)["eligible"]


def test_disagreeing_org_schema_stops_without_changing_unrelated_fields():
    other = TREE.replace("层级、", "").replace("八项", "七项")
    r = review_source(TREE + "。" + other + "。" + CODE)
    assert r.conflicts and r.eligible == [CODE] and set(r.pending) == {TREE, other}
    same = TREE.replace("编码、名称", "名称、编码")
    assert not review_source(TREE + "。" + same).conflicts


@pytest.mark.parametrize("base,old,new", [
    (CODE, "不可修改", "允许修改"), (CODE, "全局唯一", "仅部门内唯一"),
    (CHANGE, "不允许", "允许"), (EXPIRE, "撤销生效日", "提交日"),
    (VERSION, "被拒绝", "被允许"), (VERSION, "生效日期", "申请日期"),
    (TREE, "成本中心、生效日期与失效日期八项", "生效日期与失效日期七项"),
])
@pytest.mark.parametrize("separator", ["。", "；", "。\n"])
def test_mixed_org_policies_block_only_the_disputed_evidence(base, old, new, separator):
    other = base.replace(old, new)
    source = base + separator + other
    unaffected = "门店编码全局唯一，创建后不可修改"
    got = review_source(source + "。" + unaffected)
    assert got.conflicts and set(got.pending) == {base, other} and got.eligible == [unaffected]
    assert not assess_expectation(source, source, source)["eligible"]
    assert not assess_expectation(base, base, other)["eligible"]


@pytest.mark.parametrize("different", [
    CODE.replace("组织编码", "部门编码").replace("不可修改", "允许修改"),
    CODE.replace("全局唯一", "部门内唯一"), CODE.replace("不可修改", "禁止修改"),
])
def test_org_scope_is_not_inferred_from_another_entity_or_compatible_policies(different):
    r = review_source(CODE + "。" + different)
    assert not r.conflicts and CODE in r.eligible


@pytest.mark.parametrize("alias", ["组织编码", "组织名称"])
def test_duplicate_alias_does_not_create_an_additional_field(alias):
    line = TREE.replace("层级", alias)
    assert not review_source(line).eligible
    assert not structured_plan(line, line).items


@pytest.mark.parametrize("name,suffix,fields", [
    ("岗位编号", "必须全局唯一", {"重复编码"}),
    ("供应商编码", "创建后不能修改", {"新编码"}),
    ("组织编码", "全局唯一，创建后不可修改", {"重复编码", "新编码"}),
])
def test_identity_constraints_do_not_imply_one_another(name, suffix, fields):
    rows = items(name + suffix)
    assert {k for row in rows for k in row.data if k in {"重复编码", "新编码"}} == fields


def test_single_changed_identity_obligation_is_comparable_to_a_composite_clause():
    got = review_source(CODE + "。组织编码创建后允许修改。部门编号全局唯一。")
    assert got.conflicts and got.eligible == ["部门编号全局唯一"] and len(got.pending) == 2
