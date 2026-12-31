"""角色、数据范围与资源条件分开取值。同一输入的独立结果分开查证。"""
from decimal import Decimal
from itertools import product

import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source, supported_quotes
from app.requirement.semantic_review import assess_expectation
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

BOTH = "功能权限决定能做什么，数据范围决定能看到谁的数据，两者必须同时满足才允许操作"


@pytest.mark.parametrize("role,verb,scope,obj", [
    ("物流员","查看","门店","发货单"), ("部门经理","下载","部门","报表"), ("操作员","导出","租户","对账记录"),
    ("普通员工","查看","人","工资条"),
])
def test_an_exclusive_scope_has_own_and_other_records(role,verb,scope,obj):
    raw = f"{role}仅可{verb}本{scope}的{obj}"
    assert supported_quotes(raw) == [raw]
    inside,outside = matrix(raw)
    for row in (inside,outside):
        assert role in str(row.steps) and obj in row.outcome and verb in str(row.steps)
        assert role in str(row.data) and "甲" in str(row.data)
        if verb in ("导出","下载"):
            assert "文件" in str(row.steps)
    assert "本" + scope in inside.outcome
    assert "不得" in outside.outcome and ("乙" in str(outside.data) or "其他" in str(outside.data))
    assert ("他人" if scope=="人" else "其他"+scope) in outside.outcome


@pytest.mark.parametrize("rule,role,action,negative", [
    ("经销商不得主动申请尾款退款", "经销商","主动申请尾款退款",True),
    ("代理商不得主动退尾款", "代理商","主动退尾款",True),
    ("管理员可导出订单明细", "管理员","导出订单明细",False),
    ("运营人员可以修改运费", "运营人员","修改运费",False),
    ("员工可下载本人的工资条", "员工","下载本人的工资条",False),
    ("游客不可查看报价", "游客","查看报价",True),
])
def test_actor_action_object_and_polarity_without_unstated_ui(rule,role,action,negative):
    rows=matrix(rule)
    assert any(role in r.outcome and action in r.outcome for r in rows)
    assert all(r.kind=="permission" for r in rows)
    assert all(("不得" in r.outcome) == negative for r in rows)
    assert not any("必须隐藏" in r.outcome or "403" in r.outcome for r in rows)
    assert all(not r.exploratory for r in rows)


@pytest.mark.parametrize("condition,action,allowed", [
    ("如果是未支付订单","取消订单",True),("若员工已经离职","修改工资条",False),
    ("当收货信息不完整时","提交申请",False),
])
def test_conditional_permissions_do_not_generalize_the_opposite_arm(condition,action,allowed):
    raw = f"{condition}，\n" + ("允许" if allowed else "不得") + action
    rows = matrix(raw)
    for r in rows:
        assert condition in str(r.steps) and action in str(r.steps)
        assert condition in r.outcome and ("不得" in r.outcome) != allowed
        assert "反之" not in r.outcome


@pytest.mark.parametrize("resource,action,unit", [("账户余额","提现","元"),("可用库存","下单","件"),("可用名额","报名","个")])
def test_insufficient_resource_uses_reproducible_inputs_and_never_claims_success_for_other_values(resource,action,unit):
    raw=f"{resource}不足时禁止{action}"
    checks=matrix(raw)
    row=next(r for r in checks if Decimal(r.data["请求量"]) > Decimal(r.data["可用量"]))
    assert row.data["单位"]==unit and action in row.outcome and "拒绝" in row.outcome
    assert all("一定成功" not in r.outcome for r in checks)


def test_denial_and_retention_are_independent_checks():
    raw="当可用库存不足时，系统应拒绝下单，并保留原始库存"
    rows=matrix(raw)
    assert len(rows)>=2
    assert any("拒绝下单" in r.outcome for r in rows)
    assert any("原始库存" in r.outcome and "不变" in r.outcome for r in rows)
    assert not any("不变" in r.outcome for r in matrix("可用库存不足时禁止下单"))


@pytest.mark.parametrize("field,entity,verb", [
    ("会员编号","编号","注册"),("业务单号","单号","创建"),("合同编号","编号","录入"),
])
def test_uniqueness_is_checked_sequentially_and_in_parallel(field,entity,verb):
    rows = matrix(f"{verb}时，{field}必须唯一，重复{entity}拒绝提交")
    first = next(r for r in rows if r.kind=="negative")
    assert field in str(first.steps) and "拒绝" in first.outcome
    second = next(r for r in rows if r.kind=="idempotency")
    assert field in str(second.steps) and "同时" in str(second.steps)
    assert "最多" in second.outcome and "优先" not in second.outcome


def test_both_conditions_are_necessary_without_promising_the_action_will_always_succeed():
    checks=matrix(BOTH)
    seen=set()
    for r in checks:
        a,b = r.data["功能权限"],r.data["数据范围"]
        assert isinstance(a,bool) and isinstance(b,bool)
        seen.add((a,b))
        assert ("不得" in r.outcome) == (not(a and b))
        assert "必定成功" not in r.outcome
    assert seen==set(product((True,False),repeat=2))


@pytest.mark.parametrize("raw", [
    "暂不支持经销商主动退尾款","不允许管理员可导出订单明细","并非管理员可导出订单明细",
    "管理员可查看且修改订单","审批未完成时用户可以退款","仅当审批通过后员工可下载档案",
    "员工仅在本月可以导出清单", "角色未定时，员工可以下载工资条",
    "当可用库存不足时，系统无需拒绝下单","余额不低于最低值时禁止提现",
    "会员编号无需唯一，重复编号拒绝提交","注册时，会员编号必须唯一，重复名称拒绝提交",
    BOTH.replace("同时满足","任一满足"),
])
def test_unknown_scope_or_reversed_operator_cannot_produce_the_same_plan(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("raw", [
    "部门经理仅可下载本部门的报表", "物流员仅可查看本门店的发货单",
    "经销商不得主动申请尾款退款", "若员工已经离职，\n不得修改工资条",
    "如果是未支付订单，\n允许取消订单","当可用库存不足时，系统应拒绝下单，并保留原始库存",
    "注册时，会员编号必须唯一，重复编号拒绝提交", BOTH,
])
def test_scoped_cases_are_actionable_and_only_count_the_same_reviewed_inputs(api, raw):
    rows = matrix(raw)
    for r in rows:
        case = FunctionalCase(**r.case(raw,raw))
        assert not _validate_case(case, verified_quote=raw)
        if raw.startswith(("若","如果")):
            assert any("条件分支" in w for w in _validate_case(case))
            case.steps[-1] += "若不满足则反之。"
            assert any("条件分支" in w for w in _validate_case(case,verified_quote=raw))
    c, _ = api
    rid, points, cases = prepare(api, raw)
    assert len(points) == 1 and len(cases) == len(rows)
    approve_all(c, points, cases)
    checks=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(rows)
    assert checks["unmapped"] == checks["unmatched_cases"] == 0


@pytest.mark.parametrize("raw", [
    "经理可下载工资条且修改工资", "会员仅可查看本人合同和发票", "管理员可下载报表后删除记录",
    "未审核的主管可导出订单", "部门经理可查看本部门或其他部门的报表", "员工不可取消已完成订单或退货",
    "会员不得主动申请取消但可改签","用户可查看订单不含优惠明细", "如果未付款或已撤销，允许提交申请",
    "若员工离职，允许提交申请并修改订单", "库存不足时禁止下单并退款", "若员工未离职，不能不查看工资条",
    "创建时，会员号和编号必须唯一，重复编号拒绝提交", "若未支付订单，允许删除订单后提交申请",
])
def test_only_one_supported_action_not_a_prefix(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("left,right", [
    ("物流员仅可查看本门店的发货单","物流员不得查看本门店的发货单"),
    ("物流员仅可查看本门店的发货单","物流员可以查看其他门店的发货单"),
    ("部门经理只允许下载本部门的报表","部门经理禁止下载本部门报表"),
    ("会员仅可查看本人合同","会员可查看他人的合同"),
    ("普通员工只能查看本人工资条","普通员工可查看其他人的工资条"),
    ("店长只可导出本店流水","店长可以导出其他店流水"),
    ("客服仅能查询本公司合同","客服能查询其他公司合同"),
    ("如果是已支付订单，\n不得取消订单","如果是已支付订单，允许取消订单"),
])
def test_exclusive_data_scope_and_condition_cannot_be_lost_in_conflict_checks(left,right):
    control = "管理员可导出订单明细"
    for a, b in [(left,right),(right,left)]:
        result = review_source("。".join([a,b,control]))
        assert result.eligible == [control]
        assert sorted(result.pending) == sorted([left, right]) and result.conflicts
        assert assess_expectation(a, a, b)["verdict"] == "conflict"


@pytest.mark.parametrize("left,right", [
    ("物流员仅可查看本门店的发货单","物流员不得查看其他门店的发货单"),
    ("物流员仅可查看本门店的发货单","店长可查看其他门店的发货单"),
    ("物流员仅可查看本门店的发货单","物流员可查看其他门店的报表"),
    ("部门经理只允许下载本部门的报表","部门经理可以查看其他部门的报表"),
    ("会员仅可查看本人合同","会员可查看本人的合同"),
    ("如果是已支付订单，\n不得取消订单","如果是未支付订单，\n允许取消订单"),
    ("如果是已支付订单，\r\n不得取消订单","如果是未支付订单，\r\n允许取消订单"),
    ("若员工已经离职，\n不得修改工资条","若员工仍在职，\n允许修改工资条"),
])
def test_contrast_controls_preserve_different_actor_subject_state_and_line_break(left,right):
    result = review_source(left+"。"+right+"。")
    assert result.eligible == [left, right] and not result.conflicts
    assert assess_expectation(left,left,right)["verdict"] != "conflict"
