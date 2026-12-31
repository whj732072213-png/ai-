"""分别改变一个身份、归属、字段或状态。明确判定不能来自示例或待补的条款。"""
import pytest

from app.requirement.access_claims import role_read
from app.requirement.field_claims import field_claim
from app.requirement.organization_claims import organization_rule
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


KEY = "员工工号在同一企业内不得重复，创建后不允许修改"
ACCESS = "档案导出仅限本部门主管，普通员工无权导出"
EDIT = "发票审核通过后立即锁定抬头，退回后允许修改"
LOCK = "申请提交后必须锁定金额"


@pytest.mark.parametrize("raw,field,scope", [
    (KEY, "员工工号", "企业"),
    ("同一公司内，员工编号必须唯一，新增后禁止变更", "员工编号", "公司"),
    ("商品编码在每个门店内要保持唯一；一旦创建就不得修改", "商品编码", "门店"),
    ("同一租户下的客户编号不能重复，创建后不可编辑", "客户编号", "租户"),
])
def test_scoped_collision_and_edit_use_different_values(raw, field, scope):
    rows = items(raw)
    collision = next(x for x in rows if "同一" in x.title)
    race = next(x for x in rows if "并发" in x.title)
    edit = next(x for x in rows if "修改" in x.title)
    assert len(rows) == 3
    assert all(x.basis == raw and field in x.title for x in rows)
    assert scope in collision.outcome and collision.data[field] in collision.outcome
    assert scope in race.outcome and "最多" in race.outcome and "并发" in str(race.steps)
    assert edit.data["原编码"] != edit.data["新编码"] and edit.data["原编码"] in edit.outcome
    assert "未占用" in str(edit.steps) and "回查" in str(edit.steps)
    assert "其他"+scope in collision.question and "其他"+scope not in collision.outcome
    assert not any("全局唯一" in x.outcome for x in rows)


@pytest.mark.parametrize("raw,doc,scope,supervisor,actor,action", [
    (ACCESS, "档案", "部门", "主管", "普通员工", "导出"),
    ("仅允许本门店经理下载销售报表，普通店员不得下载", "销售报表", "门店", "经理", "普通店员", "下载"),
    ("只有本公司负责人才能导出客户清单，普通用户禁止导出客户清单", "客户清单", "公司", "负责人", "普通用户", "导出"),
    ("人事档案的导出权限仅限本部门的经理，普通员工不允许导出", "人事档案", "部门", "经理", "普通员工", "导出"),
])
def test_one_variable_at_a_time_distinguishes_role_from_membership(raw, doc, scope, supervisor, actor, action):
    rows = items(raw)
    assert len(rows) == 3
    own, other, ordinary = rows
    assert own.data["角色"] == other.data["角色"] == supervisor+"甲"
    assert own.data["记录归属"] == ordinary.data["记录归属"] == scope+"甲"
    assert other.data["记录归属"] == scope+"乙" and other.data["标识"] != own.data["标识"]
    assert ordinary.data["角色"] == actor and ordinary.data["标识"] == own.data["标识"]
    assert all(doc in x.outcome and action in x.title and "文件" in str(x.steps) for x in rows)
    assert "本"+scope in own.outcome and "成功" not in own.outcome
    assert all("不得" in x.outcome for x in (ordinary, other))
    assert all("403" not in x.outcome for x in rows)


@pytest.mark.parametrize("raw,field,return_state", [
    (EDIT, "抬头", "退回"),
    ("报销单审批通过后，报销金额不可修改；驳回后可以编辑报销金额", "报销金额", "驳回"),
    ("合同复核通过后须锁定合同名称，退回后允许变更", "合同名称", "退回"),
])
def test_separate_records_for_return_and_lock_and_stale_page(raw, field, return_state):
    rows = items(raw)
    frozen = next(x for x in rows if "锁定" in x.title)
    stale = next(x for x in rows if "旧页" in x.title)
    editable = next(x for x in rows if return_state in x.title)
    assert len(rows) == 2 and stale is frozen
    for x in rows:
        assert field in x.outcome and x.data["原值"] != x.data["拟改值"]
        assert "回查" in str(x.steps)
    assert "旧页" in str(stale.steps) and "通过" in stale.outcome
    assert str(frozen.data["原值"]) in frozen.outcome and str(stale.data["原值"]) in stale.outcome
    assert str(editable.data["拟改值"]) in editable.outcome and return_state in editable.outcome
    assert "立即" in frozen.outcome if "立即" in raw else "立即" not in frozen.outcome


def test_unknown_unlock_is_separate_from_the_immediate_lock():
    text = LOCK + "。解除锁定的条件见未提供的表 3。"
    preview = preview_text(text, False, with_actions=True)
    p = preview["action_preview"]
    assert p["planned"] and p["pending"] and p["unmapped"] == 0
    assert all(x["basis"] == LOCK and "退回" not in x["outcome"] for x in p["rows"])
    assert any("表 3" in x["question"] for x in preview["sheet"]["questions"])
    assert all("金额" in x["outcome"] for x in p["rows"] if x["outcome"])


@pytest.mark.parametrize("line", [
    "下期计划：" + KEY, "示例：" + ACCESS, "暂不实现：" + EDIT, "如果审批成功，" + LOCK,
    "未经授权的用户" + ACCESS, KEY.replace("不得重复", "可以重复"), KEY.replace("创建后", "审批通过后"),
    EDIT.replace("抬头", "库存"), EDIT.replace("允许修改", "是否允许修改"),
    EDIT.replace("允许修改", "允许修改金额"), EDIT.replace("退回", "其他申请退回"),
    ACCESS.replace("主管", "主管或财务"), ACCESS.replace("无权导出", "无权删除"),
    ACCESS.replace("无权导出", "无权导出报表"), ACCESS.replace("仅限", "不限于"),
    LOCK.replace("必须", "无需"), LOCK + "，管理员除外", LOCK + "，锁定条件待定",
])
def test_missing_conditions_exceptions_and_other_objects_do_not_inherit_field_examples(line):
    assert field_claim(line) is None and role_read(line) is None
    local = organization_rule(line)
    assert not local or (local.kind == "scoped_key" and "允许重复" in local.parts)


@pytest.mark.parametrize("clauses", [
    (KEY, ACCESS, EDIT, LOCK),
    ("同一租户下的客户编号不能重复，创建后不可编辑", "仅允许本门店经理下载销售报表，普通店员不得下载",
     "合同复核通过后须锁定合同名称，退回后允许变更"),
])
def test_reviewed_examples_keep_their_own_basis_and_result(api, clauses):
    assert_delivered(api, clauses)


def test_different_exclusive_roles_conflict_only_for_the_same_scope_and_operation():
    opposite = ACCESS.replace("主管", "经理")
    disputed = review_source(ACCESS + "。" + opposite + "。")
    assert not disputed.eligible and disputed.conflicts
    different = opposite.replace("档案", "销售报表")
    assert review_source(ACCESS + "。" + different + "。").eligible == [ACCESS, different]


def test_allow_and_lock_are_distinct_and_cannot_both_be_counted():
    release = "申请提交后允许修改金额"
    checks = items(release)
    assert all("允许修改金额" in x.outcome for x in checks)
    for other in (release, "申请提交后金额可更改"):
        result = review_source(f"{LOCK}。{other}。")
        assert result.conflicts and not result.eligible
    independent = "申请提交后可以编辑备注"
    assert review_source(f"{LOCK}。{independent}。").eligible == [LOCK, independent]


@pytest.mark.parametrize("line", [
    "订单审核通过后必须立即锁定金额，审核退回后可以修改",
    "申请提交后不得修改金额，撤回后允许修改",
    "发票审批通过后，抬头禁止变更，审批驳回后可重新编辑抬头",
])
def test_same_trigger_writes_and_matching_return_are_bound_together(line):
    checks = items(line)
    assert len(checks) == 2 and "旧页" in str(checks[0].steps)
    assert "允许修改" in checks[-1].outcome
    assert "不得生效" in checks[0].outcome


def test_scope_can_be_given_directly_without_implying_immutable():
    checks = items("员工工号在企业内不得重复")
    assert not any("修改" in x.title for x in checks)
    assert any("企业" in x.outcome for x in checks)


@pytest.mark.parametrize(("first", "second"), [
    ("考勤报表仅允许本部门主管导出，普通员工不得导出", "普通员工可以导出考勤报表"),
    ("考勤报表仅允许本部门主管导出，普通员工不得导出", "但特批人员除外"),
    ("同一仓库内，物料编码必须唯一，新增后禁止变更", "物料编码在同一仓库内允许重复"),
])
def test_conflicts_survive_word_order_and_scope_changes(first, second):
    view = preview_text(first + "。\n" + second + "。", False, with_actions=True)["action_preview"]
    assert view["planned"] == view["eligible"] == 0
    assert view["pending"] == 2


def test_independent_rules_do_not_inherit_passenger_or_role_details():
    partial = "同一订单有两名游客，只取消其中一人的预订时，必须保留另一人的床位，只退被取消游客的票款"
    failure = "库存预留失败时不得扣款，必须提示库存不足"
    rules = [partial, failure, ACCESS]
    view = preview_text("。\n".join(rules) + "。", False, with_actions=True)["action_preview"]
    assert (view["planned"], view["exploratory"], view["unmapped"]) == (8, 1, 0)
    for line, (basis, count) in enumerate(zip(rules, [4, 2, 3], strict=True), start=1):
        rows = [row for row in view["rows"] if row["basis"] == basis]
        assert len(rows) == count and all(row["line"] == line for row in rows)
        assert len({row["title"] for row in rows}) == count
