"""分别复核参数清单、持久化快照、金额合计与相对时间。"""
from decimal import Decimal
from ipaddress import ip_address

import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_contract_intent import CLOCK, FIELDS
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

BILL = "支付单需记录订单号、用户标识、支付方式、应付金额、优惠明细快照、客户端 IP、设备标识与创建时间"
PARAMS = "创建支付单接口接收订单号、支付方式编码、客户端类型、优惠券标识、是否使用余额抵扣五个参数"
MONEY = "各项金额之和必须等于展示的优惠总额，不允许出现明细与合计不一致"
DRIFT = "倒计时以服务端返回的超时时间为基准，前端本地递减，每 60 秒向服务端校准一次，避免因客户端时间被修改导致倒计时失真"


@pytest.mark.parametrize("raw,keys,flag", [
    (PARAMS,["订单号","支付方式编码","客户端类型","优惠券标识","是否使用余额抵扣"],"是否使用余额抵扣"),
    (FIELDS,["客户号","订阅编码","来源","批次标识","是否使用折扣"],"是否使用折扣"),
    ("预约请求包含日期、时间、是否允许候补三项参数",["日期","时间","是否允许候补"],"是否允许候补"),
    ("查询库存接口接收仓库标识、是否包含已占用量、日期三个参数",["仓库标识","是否包含已占用量","日期"],"是否包含已占用量"),
])
def test_capture_actual_parameter_names_and_both_boolean_inputs_without_inventing_validation(raw,keys,flag):
    main,control=matrix(raw)
    assert list(main.data["输入"])==keys and all(main.data["输入"].values())
    assert all(k in str(main.steps) for k in keys) and "接收" in main.outcome
    assert control.data["变更字段"]==flag and control.data["取值"]==[True,False]
    assert flag in str(control.steps) and "对照" in str(control.steps)
    assert not any(any(word in r.outcome for word in ("必填","抵扣成功","一定成功","可选")) for r in (main,control))


def test_multiple_boolean_fields_are_exercised_independently():
    raw="提交订单接口接收订单号、是否启用折扣、是否使用抵扣三个参数"
    a,*others=matrix(raw)
    assert set(a.data["输入"])=={"订单号","是否启用折扣","是否使用抵扣"}
    assert {r.data["变更字段"] for r in others}=={"是否启用折扣","是否使用抵扣"}


@pytest.mark.parametrize("field,subject", [("优惠明细快照","支付单"),("单价快照","采购单"),("库存快照","预订单")])
def test_changed_source_does_not_silently_replace_the_billed_snapshot(field,subject):
    raw=BILL.replace("优惠明细快照",field).replace("支付单",subject)
    main,secondary=matrix(raw)
    values=main.data["原始值"]
    assert set(values)=={"订单号","用户标识","支付方式","应付金额",field,"客户端IP","设备标识","创建时间"}
    assert Decimal(values["应付金额"])>0 and not ip_address(values["客户端IP"]).is_global
    assert all(name in str(main.steps).replace(" ","") for name in values)
    assert secondary.data["原始快照"]!=secondary.data["后续值"]
    assert field in secondary.outcome and "回查" in str(secondary.steps)
    assert subject in str(main.steps) and subject in str(secondary.steps)


def test_no_undeclared_snapshot_on_a_different_record():
    rows=matrix("登记单需要记录申请编号、操作人和提交时间")
    assert len(rows)==1
    assert "支付" not in str(rows[0]) and "快照" not in str(rows[0])


@pytest.mark.parametrize("total", ["优惠总额","应付总额","费用合计"])
def test_recompute_amounts_and_force_both_one_cent_differences(total):
    rows=matrix(MONEY.replace("优惠总额",total))
    seen=set()
    for r in rows:
        assert len(r.data["明细"])>=2 and total in r.outcome
        expected=sum(Decimal(x) for x in r.data["明细"])
        diff=Decimal(r.data["候选合计"])-expected
        seen.add(diff)
        assert (r.kind=="negative")==bool(diff)
        assert "拒绝" not in r.outcome and "报错" not in r.outcome
        assert "分" in str(r.steps)
    assert seen=={Decimal(0),Decimal("0.01"),Decimal("-0.01")}


@pytest.mark.parametrize("clock", ["29:58","09:58","10:00","00:59","00:01"])
def test_countdown_decrements_in_seconds_including_borrow(clock):
    raw=CLOCK.replace("09:58",clock)
    row=matrix(raw)[0]
    mm,ss=map(int,clock.split(":"))
    prior=mm*60+ss
    assert row.data["初始剩余秒数"]==prior
    assert clock in str(row.steps) and f"{(prior-1)//60:02d}:{(prior-1)%60:02d}" in str(row.steps)
    assert "秒" in row.outcome
    assert "默认" not in row.outcome and "总时长" not in row.outcome


@pytest.mark.parametrize("period", [15,45,60,90,120])
def test_source_calibration_and_both_clock_shifts_are_independently_checked(period):
    initial,sync,*shifts=matrix(DRIFT.replace("60",str(period)))
    assert "服务端" in initial.outcome and "本地" in str(initial.steps)
    assert sync.data["观测秒数"]==[period-1,period,period+1,period*2]
    assert str(period) in sync.outcome and "校准" in sync.outcome
    assert {r.data["客户端偏移秒数"] for r in shifts}=={-120,120}
    assert all("服务端" in r.outcome and "校准" in str(r.steps) and "模拟" in r.setup for r in shifts)
    assert all("立即" not in r.outcome for r in shifts)


@pytest.mark.parametrize("raw", [BILL,PARAMS,MONEY,CLOCK,DRIFT])
def test_submission_checks_can_be_reviewed_and_collected_without_touching_real_services(api,raw):
    assert supported_quotes(raw)==[raw]
    rows=matrix(raw)
    for r in rows:
        assert not _validate_case(FunctionalCase(**r.case(raw,raw)),verified_quote=raw)
    c,_=api
    rid,points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)
    approve_all(c,points,cases)
    checks=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert checks["covered"]==checks["planned"]==len(rows)
    assert not checks["unmapped"] and not checks["unmatched_cases"]


@pytest.mark.parametrize("raw",[
    PARAMS.replace("五个","四个"), "不允许"+PARAMS, "并非"+BILL, "禁止"+BILL,
    BILL.replace("需记录","无需记录"), BILL.replace("用户标识","订单号"),
    BILL.replace("支付方式","支付方式或账号"), BILL.replace("支付方式","访问密钥"),
    "旧版"+MONEY, MONEY.replace("等于","不等于"), MONEY.replace("不允许","允许"),
    CLOCK.replace("09:58","29:60"), CLOCK.replace("精确到秒","精确到分钟"),
    DRIFT.replace("每 60","每 0"), DRIFT.replace("服务端返回","客户端返回"),
    DRIFT.replace("本地递减","本地递增"), "不支持"+DRIFT,
])
def test_never_reuse_a_similar_but_inapplicable_contract(raw):
    assert not structured_plan(raw).items



@pytest.mark.parametrize("sep",[""," ","  ","　"])
def test_display_example_preserves_the_literal_separator(sep):
    label="剩余支付时间"+sep+"09:58"
    row=matrix(CLOCK.replace("剩余支付时间 09:58",label))[0]
    assert row.data["显示示例"] == label
    assert label in row.steps[0] and label.replace("09:58","09:57") in row.steps[1]


@pytest.mark.parametrize("prefix", ["不支持","非","并不是","暂时不要求","不允许","禁止","无需","没有要求"])
@pytest.mark.parametrize("raw",[BILL,CLOCK,DRIFT])
def test_negation_is_not_part_of_a_field_or_device_name(prefix,raw):
    assert not structured_plan(prefix+raw).items


def test_sums_in_field_names_are_not_list_separators():
    raw="结算单需记录编号、金额总和、数量总和与支付方式"
    row,=matrix(raw)
    assert list(row.data["原始值"])==["编号","金额总和","数量总和","支付方式"]
