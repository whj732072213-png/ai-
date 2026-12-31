"""免审规则单独出现时不套用送审路径，对未说明的一侧不推测。"""
from decimal import Decimal
import operator

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source, supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api


@pytest.mark.parametrize("label,compare", [
    ("大于",operator.gt),("超过",operator.gt),("高于或等于",operator.ge),("不少于",operator.ge),
    ("低于",operator.lt),("小于",operator.lt),("不超过",operator.le),("≤",operator.le),
])
@pytest.mark.parametrize("value,unit,step", [("100","元","0.01"),("19.005","元","0.001"),("2","天","1")])
@pytest.mark.parametrize("modal", ["无需","不需要","不必","无须"])
def test_negative_approval_is_only_applied_to_the_stated_interval(label,compare,value,unit,step,modal):
    field="请假时间" if unit=="天" else "报销金额"
    raw=f"{field}{label}{value}{unit}时{modal}财务复核"
    rows=matrix(raw)
    d,h=Decimal(value),Decimal(step)
    assert [Decimal(r.data["输入"]) for r in rows]==[d-h,d,d+h]
    for r in rows:
        v=Decimal(r.data["输入"])
        assert r.data["适用此条件"]==compare(v,d)
        assert ("无需财务复核" in r.outcome)==compare(v,d)
        assert not any(x in r.outcome for x in ("必须","禁止","自动通过","应由","流程结束"))
        assert "复核" in str(r.steps) and "财务" in str(r.steps) and r.basis==raw
        assert "业务编号" in str(r.steps) and "节点" in str(r.steps)


@pytest.mark.parametrize("raw", [
    "采购金额大于2000元时无需财务复核", "请假时间不超过两天时不需要主管审批",
    "报销金额低于15.50元时无须财务审核", "退款金额不超过100元时不必由主管二次审批",
])
def test_single_exemption_is_reviewed_against_its_own_evidence(api,raw):
    assert supported_quotes(raw)==[raw]
    rows=matrix(raw)
    c,_=api
    rid,points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)==3
    approve_all(c,points,cases)
    proof=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert proof["planned"]==proof["covered"]==3 and proof["unmapped"]==0


@pytest.mark.parametrize("raw", [
    "并非采购金额大于2000元时无需财务复核","金额大于100元时不一定需要财务复核",
    "金额大于100元时不需要也不允许财务审批","金额大于100元时无须财务或业务主管审核",
    "未确定采购金额超过500元时无需主管审批","金额超过30元时不需要财务审批，紧急单除外",
])
def test_qualification_or_double_negation_does_not_prove_exemption(raw):
    assert not structured_plan(raw).items


def test_strict_negative_only_threshold_does_not_get_full_credit_from_nonnegative_samples():
    raw="调整金额小于0元时无需主管审核"
    plan=structured_plan(raw)
    assert all(r.exploratory for r in plan.items) or any(Decimal(r.data["输入"])<0 for r in plan.items)


def test_mutually_exclusive_requirements_still_block_exemption():
    a="报销金额低于500元时无需财务复核"
    b="报销金额低于500元时需要财务复核"
    result=review_source(a+"。"+b)
    assert not result.eligible and result.conflicts



@pytest.mark.parametrize("opener", ["未确定","尚未确定","还未决定","暂未确定","还未确认"])
def test_an_unsettled_waiver_remains_a_question(opener):
    raw=opener+"采购金额超过500元时无需主管审批"
    assert not supported_quotes(raw) and not structured_plan(raw).items


def test_unconfirmed_is_also_a_possible_status_and_not_always_a_question():
    raw="未确认的订单必须提交审核"
    assert supported_quotes(raw)==[raw]
