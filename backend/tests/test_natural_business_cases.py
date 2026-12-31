"""日常说法会改变主体、数值和语气。验收检查输入、操作和可观察的业务结果。"""
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.decisions import decision
from app.requirement.partial_claims import partial_claim
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_preparation import api, preview

PEOPLE = ("同一张订单里有甲、乙两名游客，甲的票是350元，乙的是480元。"
          "现在乙不去了，只取消乙的预订，需把乙的票款原路退回，甲的床位保持原样")
COST = "员工提交报销时，单笔金额大于等于 800 元的，先交部门主管复核，低于 800 元的可直接提交"


def concrete(raw):
    state=review_source(raw)
    assert raw in state.eligible, state
    plan=structured_plan(raw,raw)
    assert plan.items and not plan.unmapped
    assert all(x.basis==raw and x.data and len(x.steps)>=2 and x.setup for x in plan.items)
    return [x for x in plan.items if x.outcome]


@pytest.mark.parametrize("text,target,amount,kept,other,seat", [
    (PEOPLE, "乙","480.00","甲","350.00","床位"),
    ("同一笔订单中有乙和甲两位旅客，乙票价为83.20元，甲的票款是157元。仅退订甲，"
     "将甲的票款按原渠道退还，乙的座位保持不变","甲","157.00","乙","83.20","座位"),
    ("同一订单有甲、乙两名乘客，乙的票价是66元，甲的票价是65.99元。仅取消乙的预定，"
     "乙的票款原路退还，甲的铺位不变", "乙","66.00","甲","65.99","铺位"),
])
def test_party_binding_by_identity_not_position(text,target,amount,kept,other,seat):
    rows = concrete(text)
    pay, = [r for r in rows if "整单（元）" in r.data and "退款" in r.outcome and amount in r.outcome]
    assert pay.data["票款（元）"] == {target:amount, kept:other}
    assert pay.data["退订票"]==target and pay.data["保留票"]==[kept]
    assert kept in pay.outcome and "0.00" in pay.outcome
    original = [r for r in rows if "原" in r.outcome and "渠道" in r.outcome]
    assert original and "收款" in str(original[0].steps) and target in original[0].outcome
    assert any(seat+"原编号" in r.data and kept in r.outcome for r in rows)
    assert "手续费" not in str(rows)


@pytest.mark.parametrize("broken", [
    PEOPLE.replace("把乙","把甲"), PEOPLE.replace("甲的床","乙的床"),
    PEOPLE.replace("乙的是","甲的是"), PEOPLE.replace("乙不去","甲不去"),
    PEOPLE.replace("两名","三名"), PEOPLE.replace("480元","480元左右"),
    PEOPLE.replace("只取消","不要取消"), PEOPLE.replace("。","。\n\n"),
    PEOPLE.replace("退回","退回一半"), PEOPLE.replace("原路","可能原路"),
])
def test_no_price_without_coherent_facts(broken):
    assert not partial_claim(broken)
    assert not any("票款（元）" in r.data for q in review_source(broken).eligible for r in structured_plan(q,broken).items)


@pytest.mark.parametrize("raw,threshold,role,cmp", [
    (COST,"800","部门主管",">="),
    ("店员提交采购申请时，采购金额超过312.08元的先交库管复核，不超过312.08元的可以直接提交","312.08","库管",">"),
    ("职员提交差旅报销时，申请金额不足500元的允许直接提交，达到500元的先交由财务经理审核","500","财务经理",">="),
])
def test_referral_and_submission_do_not_imply_payment(raw,threshold,role,cmp):
    rows=concrete(raw)
    pivot=Decimal(threshold)
    assert len(rows)==3
    points={Decimal(next(iter(x.data["输入值"].values()))):x for x in rows}
    assert sorted(points)==[pivot-Decimal(".01"),pivot,pivot+Decimal(".01")]
    for value,x in points.items():
        if value>pivot or (value==pivot and cmp==">="):
            assert role in x.outcome and "首次" in str(x.steps)
        else:
            assert "直接提交" in x.outcome and "自动通过" not in x.outcome
        assert "自动批准" not in x.outcome and "付款成功" not in x.outcome
        assert "提交" in str(x.steps)


@pytest.mark.parametrize("text",[COST.replace("低于","不高于"),COST.replace("低于 800","低于 801"),
    COST.replace("低于","每月总额低于"), COST.replace("先交","无需交"), COST.replace("元的可直接","件的可直接")])
def test_no_unjustified_complement(text):
    assert not decision(text)


def test_real_delivery_pairs_and_currency(api):
    assert_delivered(api,[PEOPLE,COST])
