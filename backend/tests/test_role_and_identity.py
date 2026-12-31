"""归属变化与角色变化分别验证。唯一性范围不推导跨企业许可。"""
import pytest

from app.requirement.permissions import opposite_expected
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api

FILES = "档案导出仅限本部门主管，普通员工无权导出"
REPORTS = "业绩报表下载仅限本门店店长，普通店员不得下载"
STAFF = "员工工号在同一企业内不得重复，创建后不允许修改"
PRODUCTS = "商品编码在同一租户内必须唯一，新增后不可更改"
TRAVEL = "普通员工只能查看本人提交的出差申请，主管可查看本部门申请"
LEAVE = "员工仅可查询本人提交的请假申请，经理只能查询本团队的请假申请"


@pytest.mark.parametrize(("raw", "actor", "reviewer", "unit", "record", "exclusive"), [
    (TRAVEL, "普通员工", "主管", "部门", "出差申请", False),
    (LEAVE, "员工", "经理", "团队", "请假申请", True),
    ("普通店员只允许查看本人提交的报销单，店长可以查看本门店报销单", "普通店员", "店长", "门店", "报销单", False),
])
def test_private_submissions_and_team_grant(raw, actor, reviewer, unit, record, exclusive):
    own, colleague, outsider, team, *outside_team = items(raw)
    assert [r.data["角色"] for r in (own, colleague, outsider, team)] == [actor, actor, actor, reviewer]
    assert [r.data["提交人"] for r in (own, colleague, outsider, team)] == ["甲", "乙", "丙", "乙"]
    assert "允许" in own.outcome and "本人提交" in own.outcome
    assert "不得" in colleague.outcome and "同" + unit in colleague.outcome
    assert "不得" in outsider.outcome and "其他" + unit in outsider.outcome
    assert "允许" in team.outcome and "本" + unit in team.outcome
    assert all(record in str(row.steps) and "标识" in str(row.steps) for row in (own, colleague, outsider, team))
    if exclusive:
        assert len(outside_team) == 1 and "不得" in outside_team[0].outcome
        assert outside_team[0].data["提交人"] == "丙" and outside_team[0].data["角色"] == reviewer
    else:
        assert not outside_team and "其他" + unit in team.question
        assert "其他" + unit not in team.outcome


@pytest.mark.parametrize("raw", [
    "是否" + TRAVEL, "例如" + TRAVEL, "目前" + TRAVEL, "原先" + TRAVEL, TRAVEL + "，外派人员除外",
    TRAVEL.replace("查看本部门", "导出本部门"), TRAVEL.replace("本人提交", "本人审批"),
    TRAVEL.replace("本部门申请", "本部门报销单"), TRAVEL.replace("本部门申请", "本部门请假申请"),
    TRAVEL.replace("可查看本部门", "不可查看本部门"), TRAVEL.replace("只能", "也可"),
    TRAVEL.replace("出差申请", "出差申请和请假申请"), TRAVEL.replace("普通员工", "非普通员工"),
])
def test_unverified_or_unrelated_grants_do_not_get_combined(raw):
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("提交人" in r["data"] and "角色" in r["data"] for r in rows)


@pytest.mark.parametrize(("raw", "opposite"), [
    (TRAVEL, "普通员工可以查看他人提交的出差申请"),
    (TRAVEL, "普通员工不得查看本人提交的出差申请"),
    (TRAVEL, "主管禁止查看本部门申请"),
    (TRAVEL, "主管不得查看本部门的出差申请"),
    (TRAVEL, "普通员工可查看其他人提交的出差申请"),
    (LEAVE, "经理可查询其他团队的请假申请"),
])
def test_conflicting_read_must_match_the_role_object_and_action(raw, opposite):
    assert opposite_expected(raw, opposite)
    state = review_source(raw + "。" + opposite + "。")
    assert state.conflicts and not state.eligible
    assert not opposite_expected(TRAVEL, "主管可查看其他部门申请")
    assert not opposite_expected(TRAVEL, "普通员工可查看他人提交的请假申请")


def test_team_and_author_reach_the_saved_review(api):
    assert_delivered(api, [TRAVEL, LEAVE])


@pytest.mark.parametrize(("raw", "actor", "blocked", "scope", "action", "name"), [
    (FILES, "主管", "普通员工", "部门", "导出", "档案"),
    (REPORTS, "店长", "普通店员", "门店", "下载", "业绩报表"),
    ("合同查看仅限本公司负责人，普通员工不能查看", "负责人", "普通员工", "公司", "查看", "合同"),
])
def test_scope_and_role_are_independent_changes(raw, actor, blocked, scope, action, name):
    rows = items(raw)
    assert len(rows) == 3
    own, other, denied = rows
    assert all(action in r.outcome and name in r.outcome and r.kind == "permission" for r in rows)
    assert actor in own.outcome and "本" + scope in own.outcome and "可以" in own.outcome
    assert actor in other.outcome and "其他" + scope in other.outcome and "不得" in other.outcome
    assert blocked in denied.outcome and "不得" in denied.outcome
    assert own.data["标识"] == denied.data["标识"] and own.data["标识"] != other.data["标识"]
    assert own.data["记录归属"] == denied.data["记录归属"] and denied.data["角色"] != own.data["角色"]
    if action in ("下载", "导出"):
        assert all("文件" in str(r.steps) for r in rows)
    assert all("403" not in str(r) and "404" not in str(r) for r in rows)
    assert opposite_expected(raw, blocked + "可以" + action + name)


@pytest.mark.parametrize("other", ["普通员工可以导出档案", "主管可以导出其他部门档案", "主管不得导出本部门档案"])
def test_explicit_opposite_cannot_generate_two_approved_paths(other):
    r = review_source(FILES + "。\n" + other + "。")
    assert r.conflicts and not r.eligible and set(r.pending) == {FILES, other}


@pytest.mark.parametrize(("raw", "scope", "field"), [
    (STAFF, "企业", "员工工号"), (PRODUCTS, "租户", "商品编码"),
    ("客户编号在同一公司内不允许重复，建立后禁止修改", "公司", "客户编号"),
])
def test_same_owner_uniqueness_and_non_editable_field_are_independent(raw, scope, field):
    rows = items(raw)
    assert len(rows) == 3
    sequential, concurrent, edit = rows
    assert field in sequential.outcome and "重复" in sequential.outcome
    assert "同时" in str(concurrent.steps) and "重叠" in str(concurrent.steps)
    for row in (sequential, concurrent):
        assert scope in str(row.data) and scope in row.outcome
        assert "回查" in str(row.steps) and "其他" + scope + "允许" not in row.outcome
        assert "唯一" in row.outcome or "最多" in row.outcome
    assert "其他" + scope in sequential.question
    assert edit.data["原编码"] != edit.data["新编码"] and field in edit.outcome
    assert "修改" in edit.outcome and "原值" in edit.outcome
    assert "回查" in str(edit.steps) and "未占用" in str(edit.steps)


@pytest.mark.parametrize("raw", [
    FILES.replace("仅限", "不限"), FILES.replace("主管", "主管或经理"),
    FILES.replace("普通员工", "主管"), FILES.replace("无权导出", "无权删除"),
    "原来" + FILES, "未确认" + REPORTS, "假设" + REPORTS, "仅在归档后，" + FILES,
    FILES + "，外派人员除外", "本次排除：" + STAFF, "下期才支持的功能如下：\n" + STAFF,
    STAFF.replace("不允许修改", "允许修改"), PRODUCTS.replace("同一", "不同"),
    STAFF.replace("创建后", "审批后"), STAFF + "，但主管可以修改", "建议" + STAFF,
])
def test_no_scoped_scenario_from_missing_denial_or_exception(raw):
    view = preview_text(raw, False, with_actions=True)["action_preview"]
    assert not any("记录归属" in row["data"] or "新编码" in row["data"] for row in view["rows"])


@pytest.mark.parametrize("second", [
    "员工工号创建后允许修改", "员工工号在同一企业内允许重复",
    STAFF.replace("不允许修改", "可以修改"),
])
def test_scoped_key_policy_compares_each_constraint_with_an_opposite_clause(second):
    report = review_source(STAFF + "。\n" + second + "。")
    assert report.conflicts and not report.eligible and set(report.pending) == {STAFF, second}


def test_scoped_uniqueness_does_not_exclude_a_stronger_global_one():
    report = review_source(STAFF + "。\n员工工号全局唯一。")
    assert not report.conflicts and len(report.eligible) == 2


def test_only_one_exclusive_actor_for_the_same_action_and_scope():
    report = review_source(FILES + "。\n" + FILES.replace("主管", "经理") + "。")
    assert report.conflicts and not report.eligible


def test_approved_export_keeps_full_permission_and_field_context(api):
    assert_delivered(api, [STAFF, FILES])
