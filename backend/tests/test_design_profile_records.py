"""跨组织唯一性、次数上限、状态变迁和历史版本都要能独立重放。"""
from datetime import date
from itertools import product

import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.models import Execution
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

PROFILE = "档案包含基础信息、任职信息、合同信息、联系信息、紧急联系人五组字段，其中证件号码全局唯一，重复录入时必须拦截"
PUNCH = "补卡每月最多提交 3 次，每次仅可补当日的一次打卡，补卡申请需直属主管审批"
TIMEOUT = "超时自动通过仅允许配置在非资金类、非人事异动类流程上，涉及金额与员工状态的流程禁止自动通过"
JOIN = "2. 入职当日，员工状态由待入职转为试用，系统按入职日期建立档案与考勤账户，同时生成试用期到期提醒"
ID = "员工档案以“员工编号”为唯一标识，编号规则为分公司简码加 6 位流水号，入职时自动生成且不可修改"
HISTORY = "调薪生效后，历史薪资记录保留，查询时按时间点返回当时的薪资标准"
SETTLED = "薪资标准变更不影响已核算完成的历史月份数据"


@pytest.mark.parametrize("subject,groups,ident", [
    ("档案",["基本信息","联系方式","项目资料"],"证件号码"),
    ("供应商档案",["企业信息","开户信息","合作记录","联系人"],"企业编号"),
    ("客户档案",["注册信息","地区信息"],"客户编号"),
])
def test_group_count_and_global_uniqueness_across_units(subject,groups,ident):
    raw=f"{subject}包含{'、'.join(groups)}{len(groups)}组字段，其中{ident}全局唯一，重复录入时必须拦截"
    fields,repeat,race=matrix(raw)
    assert list(fields.data["分组"])==groups and len(set(fields.data["分组"].values()))==len(groups)
    assert "全局" in repeat.outcome and ident in repeat.outcome and "拦截" in repeat.outcome
    assert repeat.data["原组织"]!=repeat.data["另一组织"]
    assert "同时" in str(race.steps) and "最多" in race.outcome and ident in race.outcome
    assert not any("真实证件" in str(r.data) for r in (fields,repeat,race))


@pytest.mark.parametrize("literal,n", [("一",1),("2",2),("三",3),("8",8)])
@pytest.mark.parametrize("role", ["直属主管","人事经理"])
def test_monthly_punch_limit_is_not_a_daily_or_per_session_limit(literal,n,role):
    raw=PUNCH.replace(" 3 ",literal).replace("直属主管",role)
    rows=matrix(raw)
    observed=set()
    for r in rows:
        if "当月第几次" in r.data:
            i=r.data["当月第几次"]
            observed.add(i)
            assert r.data["当天打卡条数"]==1
            assert ("超过上限" in r.outcome)==(i>n)
            assert "必定成功" not in r.outcome
    assert observed>={n,n+1}
    assert any(r.data.get("当天打卡条数")==2 and "同一" in r.outcome for r in rows)
    assert any(r.data.get("打卡相对日")==-1 and "前一天" in r.outcome for r in rows)
    assert any("次月" in str(r.steps) and "次数" in r.outcome for r in rows)
    assert any(role in r.outcome and "审批" in r.outcome for r in rows)
    assert not any("每天最多" in r.outcome or "每天只能" in r.outcome for r in rows)


@pytest.mark.parametrize("a,b", [("资金","人事异动"), ("采购","人员调整")])
def test_combination_ambiguity_is_explicit_in_both_single_category_controls(a,b):
    raw=TIMEOUT.replace("非资金","非"+a).replace("非人事异动","非"+b)
    rows=matrix(raw)
    flags={(r.data[a+"类"],r.data[b+"类"]):r for r in rows}
    assert set(flags)==set(product((True,False),repeat=2))
    assert "配置" in flags[False,False].outcome and "一定" not in flags[False,False].outcome
    assert "禁止" in flags[True,True].outcome
    for k in ((True,False),(False,True)):
        assert flags[k].exploratory and not flags[k].outcome
        assert "自动通过" in flags[k].question and "是否" in flags[k].question


@pytest.mark.parametrize("event,actor,before,after,first,second", [
    ("入职","员工","待入职","试用","档案","考勤账户"),
    ("报到","学员","待报到","在读","学籍","学习账户"),
])
def test_event_side_effects_keep_the_same_identity_and_event_date(event,actor,before,after,first,second):
    raw=f"2. {event}当日，{actor}状态由{before}转为{after}，系统按{event}日期建立{first}与{second}，同时生成到期提醒"
    rows=matrix(raw)
    assert len(rows)==4
    assert len({(r.data["演练对象"],r.data["业务日期"]) for r in rows})==1
    assert all(actor in str(r.steps) and event in str(r.steps) for r in rows)
    assert any(before in r.outcome and after in r.outcome for r in rows)
    assert any(first in r.outcome and "建立" in r.outcome for r in rows)
    assert any(second in r.outcome and "建立" in r.outcome for r in rows)
    assert any("提醒" in r.outcome and "通知已送达" not in r.outcome for r in rows)
    assert not any("零点" in r.outcome for r in rows)


@pytest.mark.parametrize("digits,subject,field,code,trigger", [
    (4,"会员档案","会员编号","门店简码","注册"),(6,"员工档案","员工编号","分公司简码","入职"),
    (9,"客户档案","客户编号","区域代码","开户"),
])
def test_generated_identifier_has_a_length_and_remains_stable_across_edits(digits,subject,field,code,trigger):
    raw=f"{subject}以“{field}”为唯一标识，编号规则为{code}加 {digits} 位流水号，{trigger}时自动生成且不可修改"
    rows=matrix(raw)
    assert all(field in r.outcome for r in rows)
    first=next(r for r in rows if "流水号" in r.outcome)
    assert first.data["流水号位数"]==digits
    assert code in str(first.steps) and trigger in str(first.steps)
    assert any("同时" in str(r.steps) and "唯一" in r.outcome for r in rows)
    assert any("修改" in str(r.steps) and "不变" in r.outcome for r in rows)
    assert not any("必须补零" in r.outcome or "必须连续" in r.outcome for r in rows)


@pytest.mark.parametrize("event,ledger,field", [
    ("调薪","薪资","薪资标准"), ("调价","价格","单价"), ("定级","职级","职级标准"),
])
def test_point_in_time_lookup_does_not_relabel_earlier_records(event,ledger,field):
    raw=f"{event}生效后，历史{ledger}记录保留，查询时按时间点返回当时的{field}"
    rows=matrix(raw)
    assert any("保留" in r.outcome and "历史" in r.outcome for r in rows)
    versions={r.data["查询日期"]:r for r in rows if "查询日期" in r.data}
    assert len(versions)>=2
    for day,r in versions.items():
        assert date.fromisoformat(day)!=date.fromisoformat(r.data["生效日期"])
        key="旧值" if day<r.data["生效日期"] else "新值"
        assert field in r.outcome and str(r.data[key]) in r.outcome
    assert any("生效" in r.question and "时刻" in r.question for r in rows)


def test_settled_month_is_compared_as_a_snapshot_not_overwritten_or_recomputed():
    row,=matrix(SETTLED)
    assert row.data["已核算月份"]<row.data["变更日期"][:7]
    assert "逐项" in str(row.steps) and "已核算" in row.outcome and "不变" in row.outcome
    assert "重新计算" not in row.outcome


@pytest.mark.parametrize("raw",[PROFILE,PUNCH,TIMEOUT,JOIN,ID,HISTORY,SETTLED])
def test_profile_chain_matches_evidence_and_retains_human_review(api,raw):
    rows=matrix(raw)
    assert supported_quotes(raw)==[raw]
    for r in rows:
        if not r.exploratory:
            assert not _validate_case(FunctionalCase(**r.case(raw,raw)),verified_quote=raw)
    c,sessions=api
    rid,points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)
    approve_all(c,points,cases)
    checks=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert checks["covered"]==checks["planned"]==sum(not r.exploratory for r in rows)
    assert checks["exploratory_reviewed"]==sum(r.exploratory for r in rows)
    assert not checks["unmapped"] and not checks["unmatched_cases"]
    with sessions() as db:
        assert not db.query(Execution).count()


@pytest.mark.parametrize("raw",[
    PROFILE.replace("五组","六组"),PROFILE.replace("基础信息","任职信息"),PROFILE.replace("全局唯一","组织内唯一"),
    PROFILE.replace("必须拦截","无需拦截"), PUNCH.replace("最多","至少"),PUNCH.replace("仅可","不可"),
    PUNCH.replace("需直属","无需直属"),PUNCH.replace("每月","每日"),PUNCH.replace("一次","两次"),
    TIMEOUT.replace("禁止","允许"),TIMEOUT.replace("与","或"),TIMEOUT.replace("非资金","资金"),
    JOIN.replace("当日","次日"),JOIN.replace("建立","不建立"),JOIN.replace("同时生成","不生成"),
    ID.replace("不可修改","可以修改"),ID.replace(" 6 "," 0 "),ID.replace("自动","手动"),
    HISTORY.replace("记录保留","记录不保留"),"旧版"+HISTORY,SETTLED.replace("不影响","影响"),
    "可能"+PROFILE,"仅当编制充足时，"+JOIN,"旧版"+ID,"并非"+PUNCH,
])
def test_changed_scope_does_not_get_the_original_obligation(raw):
    assert not structured_plan(raw).items



def test_identifier_is_reopened_by_an_independent_key_even_when_edit_is_disabled():
    row=next(r for r in matrix(ID) if "不变" in r.outcome)
    steps="\n".join(row.steps)
    assert "另开窗口" in steps and "对象标识" in steps and "回查" in steps
    assert "不可编辑" in steps and "独立" in steps


@pytest.mark.parametrize("process", ["核算","结算","对账"])
def test_historical_month_keeps_the_operation_name(process):
    row,=matrix(SETTLED.replace("核算",process))
    assert row.data[f"已{process}月份"]=="2026-05"
    assert process=="核算" or "核算" not in str(row)
