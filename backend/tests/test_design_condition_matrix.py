"""124. 用独立日期、布尔、算术判定复查可执行示例，不按生成条数给分。"""
from datetime import date
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_source_scope import REMOVE
from tests.test_preparation import HR, api

GATES = "离职流程包含交接确认、资产归还、权限回收、薪资结算四个必经节点，任一节点未完成不得办结"
LEAVE = "请假申请提交时校验额度：年假与调休假余额不足时阻断提交，其余假别允许超额提交但需 HR 复核"
BALANCE = "请假审批通过后立即扣减额度；审批被驳回或申请人撤回时，额度实时退回"
UNITS = "最小请假单位为 0.5 天的假期，申请时长必须为 0.5 的整数倍；最小单位为 1 天的，申请时长必须为整数"
EFFECT = "生效日期可以是当天或未来日期，不允许早于当天；若业务确实需要追溯调整，须由系统管理员在审计留痕状态下执行，并强制填写调整原因"
SCHEDULE = "同一员工同一天只允许存在一条排班记录，重复排班时后设置覆盖前设置并记录操作日志"
PAYSLIP = "工资条展示应发合计、各项明细、扣减明细、实发金额与计税月份，员工仅可查看本人工资条"
RESUME = "薪酬核算任务中断后可从断点续跑，不产生重复计算"


def matrix(raw):
    quote = raw.removesuffix("。")
    plan = structured_plan(quote)
    assert plan.items and not plan.unmapped
    assert all(r.setup and r.basis and r.basis in quote and len(r.steps) >= 2 for r in plan.items)
    assert all(r.outcome or r.question for r in plan.items)
    assert len({r.title for r in plan.items}) == len(plan.items)
    return plan.items


@pytest.mark.parametrize("raw", [HR, REMOVE, GATES, LEAVE, BALANCE, UNITS, EFFECT, SCHEDULE, PAYSLIP, RESUME])
def test_end_to_end_checks_and_citation_survive_review(api, raw):
    c, sessions = api
    planned = matrix(raw)
    rid, pids, cids = prepare(api, raw)
    assert len(pids) == 1 and len(cids) == len(planned)
    with sessions() as db:
        for row in db.query(TestCase).order_by(TestCase.id):
            assert row.expected_result == raw.removesuffix("。") == row.evidence[0]["quote"]
            assert row.status == "needs_review" and len(row.steps) >= 3 and row.test_data
            assert not any("按原文限定条件操作" in s for s in row.steps)
        assert not db.query(Execution).count()
    approve_all(c, pids, cids)
    state = progress(c, rid, collect=True)
    checks = state["source_coverage"]["checks"]
    assert checks["planned"] == checks["covered"] == len([r for r in planned if not r.exploratory])
    assert checks["unmapped"] == checks["unmatched_cases"] == 0
    assert len(state["bundle"]["items"]) == len(cids)


@pytest.mark.parametrize("op", ["不早于", "不晚于"])
def test_date_eligibility_both_directions_and_an_unrelated_domain(op):
    raw = f"预订登记需校验两项内容：入住日期{op}合同确认日期；房号未重复。任一校验不通过则阻断预订，并提示具体原因。"
    assert supported_quotes(raw) == [raw[:-1]]
    items = matrix(raw)
    seen = set()
    for item in items:
        if "入住日期" in item.data:
            delta = (date.fromisoformat(item.data["入住日期"])-date.fromisoformat(item.data["合同确认日期"])).days
            seen.add(delta)
            allowed = delta >= 0 if op == "不早于" else delta <= 0
            assert ("不应" in item.outcome) is allowed
            assert ("应阻断预订" in item.outcome) is not allowed
    assert seen == {-1, 0, 1}
    assert any("房号" in x.title and "重复" in x.title for x in items)
    assert "入职" not in str(items)


def test_single_failure_at_a_time_and_reason_reported():
    negative = [r for r in matrix(HR) if "应阻断入职" in r.outcome]
    assert len(negative) >= 7
    for row in negative:
        assert "原因" in row.outcome and ("其余" in row.setup or "其他" in row.setup)
    assert {"组织单元", "薪资方案", "岗位与职级组合", "证件号码"} <= {r.data.get("变更项") for r in negative}
    mandatory = matrix(REMOVE)
    assert len([r for r in mandatory if "阻断撤销" in r.outcome and "明细" in r.outcome]) == 2


@pytest.mark.parametrize("nodes", [("库存核对", "财务复核"), ("验收", "领用", "归档"), ("交接确认", "资产归还", "权限回收", "薪资结算")])
def test_every_required_node_fails_in_isolation(nodes):
    text = f"交付流程包含{'、'.join(nodes)}{len(nodes)}个必经节点，任一节点未完成不得办结"
    rows = matrix(text)
    for missing in nodes:
        row, = [r for r in rows if r.data.get("未完成节点") == missing]
        assert set(row.data["已完成节点"]) == set(nodes) - {missing}
        assert "不得办结" in row.outcome
    assert any(set(r.data.get("已完成节点", [])) == set(nodes) and "不得办结" not in r.outcome for r in rows)


@pytest.mark.parametrize("text", [
    GATES.replace("四个", "三个"), GATES.replace("权限回收", "资产归还"), GATES.replace("资产归还、", ""),
])
def test_inconsistent_or_repeated_nodes_cannot_be_proved_by_count(text):
    assert not supported_quotes(text)
    assert not structured_plan(text).items


@pytest.mark.parametrize("unit,step", [("0.5", "0.5"), ("0.25", "0.25"), ("1", "1"), ("2", "2")])
def test_quantity_step_uses_exact_decimal_multiples(unit, step):
    raw = f"最小请假单位为 {unit} 天的假期，申请时长必须为 {step} 的整数倍"
    rows = matrix(raw)
    actual = {Decimal(r.data["申请时长"]) for r in rows}
    assert Decimal(unit) in actual and Decimal(unit)*Decimal("1.5") in actual
    for row in rows:
        multiple = Decimal(row.data["申请时长"]) % Decimal(step) == 0
        assert ("不符合" not in row.outcome) == multiple


def test_per_type_quota_does_not_treat_every_overrun_as_rejection():
    for raw in (LEAVE, LEAVE.replace("年假与调休假", "培训假与关怀假").replace("HR", "人事专员")):
        special = {"年假", "调休假"} if "年假" in raw else {"培训假", "关怀假"}
        at_limit=set()
        over=set()
        for r in matrix(raw):
            kind = r.data["假别"]
            excess = r.data["申请"] - r.data["余额"]
            if excess > 0 and kind in special:
                assert "阻断提交" in r.outcome
                over.add(kind)
            elif excess == 0 and kind in special:
                assert "不应" in r.outcome
                at_limit.add(kind)
            elif kind not in special:
                assert excess > 0 and "允许" in r.outcome and "复核" in r.outcome
                assert ("HR" if raw == LEAVE else "人事专员") in r.outcome
                over.add(kind)
        assert at_limit == special and over == special | {"其余假别"}


def test_balances_are_validated_from_the_same_record_and_event():
    items = [row for row in matrix(BALANCE) if not row.exploratory]
    assert {r.data["动作"] for r in items} == {"通过", "驳回", "撤回"}
    for r in items:
        result = r.data["变更前"] + r.data["申请"] * (-1 if r.data["动作"]=="通过" else 1)
        assert r.data["变更后"] == result and str(result) in r.outcome
        assert "流水" in str(r.steps)


def test_admin_exception_needs_every_prerequisite():
    rows = matrix(EFFECT)
    ordinary = [r for r in rows if not r.data.get("追溯")]
    assert {r.data["偏移天数"] for r in ordinary} == {-1,0,1}
    exception = [r for r in rows if r.data.get("追溯")]
    assert len(exception) >= 4
    for row in exception:
        required = row.data["系统管理员"] and row.data["审计留痕"] and row.data["已填原因"]
        assert ("不得" not in row.outcome) == required


@pytest.mark.parametrize("raw", [
    GATES.replace("未完成不得", "未完成仍可"), LEAVE.replace("阻断提交", "允许提交"),
    PAYSLIP.replace("仅可查看", "不允许查看"), RESUME.replace("可从", "不可从"),
    SCHEDULE.replace("后设置覆盖前设置", "不允许覆盖前设置"), UNITS.replace("0.5 的整数倍", "0.25 的整数倍").split("；")[0],
    EFFECT.replace("强制填写", "无需填写"),
])
def test_changed_meaning_disables_the_specialized_recipe(raw):
    assert not structured_plan(raw).items
