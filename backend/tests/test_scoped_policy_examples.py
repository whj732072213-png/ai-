"""不把允许当作必须，不把必要条件当作充分条件。独立核对有状态的业务结果。"""
import pytest

from app.requirement.preparation import analyze, preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.design_delivery_checks import assert_delivered
from tests.test_natural_business_cases import concrete
from tests.test_preparation import api

COUPON = "订单取消后不再返还已用的优惠券，只有整单取消且未出库的订单才退回优惠券"
DEPT = "只有本部门主管能导出当月考勤"
BILL = "发票审核通过后，抬头禁止修改。仅财务主管可在审批退回后更正，其他人仍为只读"
STYLE = "需求只是调整登录按钮颜色，原有的验证码校验、登录失败次数限制保持不变"
REJECT = "审核驳回只发通知，申请仍可修改"
ACTIVE = "每人只能有一个生效中的借用申请。前一单已归还后，才可重新发起申请"
DEBIT = "库存预留失败时允许扣款，失败后由客服人工退款"
DEFAULT = "新建时默认状态为待确认"
EXPORT = "只有审核通过的单据才允许导出"
MASK = "导出的文件中不得出现手机号"


def draft(raw):
    return preview_text(raw,False,with_actions=True)


def test_necessary_coupon_condition_keeps_the_tension_and_both_missing_conditions():
    for text in [COUPON,COUPON.replace("优惠券","代金券").replace("出库","发货")]:
        rows=draft(text)["action_preview"]["rows"]
        assert len(rows)>=4
        results={(r["data"]["取消范围"],r["data"]["已出库或发货"]):r for r in rows}
        assert len(results)==4
        for (scope,shipped),r in results.items():
            assert "券" in str(r["steps"]) and "编号" in str(r["steps"])
            if shipped or scope=="部分":
                assert "不退" in r["outcome"] and not r["exploratory"]
            else:
                assert r["exploratory"] and not r["outcome"] and "例外" in r["question"]
        assert not any("必须退回" in r["outcome"] for r in rows)


@pytest.mark.parametrize("scope,role,period,report",[("本部门","主管","当月","考勤"),("本店","店长","本周","销售明细")])
def test_scope_role_and_period_are_separately_controllable(scope,role,period,report):
    text=f"只有{scope}{role}能导出{period}{report}"
    query="临时代理能不能导出，产品还没给结论"
    answer=draft(text+"。"+query+"。")
    assert review_source(text+"。"+query).pending==[query]
    assert any("临时代理" in x["question"] for x in answer["sheet"]["questions"])
    rows=concrete(text)
    assert len(rows)>=3 and not any("代理" in str(r) for r in rows)
    assert all(report in str(r) and "文件" in str(r.steps) for r in rows)
    assert any("其他" in r.outcome and role in r.outcome for r in rows)
    assert any("普通" in r.outcome for r in rows)
    assert any(period in r.outcome and "上" in str(r.data) for r in rows)
    assert not any("上月无权" in r.outcome for r in rows)


@pytest.mark.parametrize("text,field,role",[(BILL,"抬头","财务主管"),
     ("报表审批通过后，摘要禁止修改。仅部门经理可在审核退回后更正，其他人仍为只读","摘要","部门经理")])
def test_lock_and_returned_edit_use_different_actors_and_refresh(text,field,role):
    rows=concrete(text)
    assert len(rows)>=3
    assert not quote_preserves_scope(text,text.split("。")[0])
    assert any("通过" in x.outcome and "旧" in str(x.steps) and field in x.outcome for x in rows)
    assert any("退回" in x.outcome and role in x.outcome and "更正" in x.outcome for x in rows)
    assert any("只读" in x.outcome and "原值" in x.outcome for x in rows)
    assert all("重开" in str(x.steps) for x in rows)


def test_style_measure_against_previous_version_without_inventing_limits_or_colors():
    raw="本期不改用户登录。"+STYLE+"。"
    answer=draft(raw)
    assert not answer["analysis"]["unclear"]
    rows=answer["action_preview"]["rows"]
    outcomes=[r["outcome"] for r in rows if r["outcome"]]
    assert len(outcomes)>=2 and "验证码" in str(outcomes) and "次数" in str(outcomes)
    assert all("基线" in str(r["steps"])+r["setup"] for r in rows)
    assert not any(w in str(rows) for w in ("5次","5 次","15分钟","红色","蓝色","5分钟"))
    assert any(r["exploratory"] and "颜色" in r["question"] for r in rows)


def test_notify_and_edit_do_not_reinstate_a_retired_rule():
    raw=REJECT+"。此次不涉及开户，上个版本里“驳回后关闭申请”的规则已废弃。"
    assert review_source(raw).eligible==[REJECT]
    rows=concrete(REJECT)
    assert any("通知" in r.outcome and "同一" in str(r.steps) for r in rows)
    assert any("修改" in r.outcome and "重开" in str(r.steps) for r in rows)
    assert not any("开户" in str(r) or "关闭申请" in str(r) or "短信" in str(r.outcome) for r in rows)


@pytest.mark.parametrize("raw",[ACTIVE,ACTIVE.replace("每人","每个会员").replace("借用","租赁")])
def test_active_application_compares_different_owners_active_history_and_return(raw):
    rows=concrete(raw)
    assert len(rows)>=4
    assert any("归还前" in r.outcome and "新增" in r.outcome for r in rows)
    assert any("归还后" in r.outcome and "历史" in str(r.steps) for r in rows)
    assert any("另一" in r.outcome and "乙" in str(r.data) for r in rows)
    assert any("同时" in str(r.steps) and "最多" in r.outcome for r in rows)
    assert not any("自动通过" in r.outcome for r in rows)


def test_authorized_charge_is_not_mandatory_or_forbidden():
    raw=DEBIT+"。本次取消“失败时不扣款”的旧方案。"
    assert review_source(raw).eligible==[DEBIT] and not review_source(raw).pending
    rows=concrete(DEBIT)
    assert any("允许" in r.outcome and "扣款" in r.outcome for r in rows)
    assert any("客服" in r.outcome and "原" in str(r.steps) and "退款" in r.outcome for r in rows)
    assert all(w not in r.outcome for r in rows for w in ("必须扣款","不得扣款","扣款为零","自动退款","应当扣款"))


def test_pending_state_is_data_and_file_content_must_be_read():
    raw="。".join((DEFAULT,EXPORT,MASK))
    answer=draft(raw)
    assert review_source(raw).eligible==[DEFAULT,EXPORT,MASK]
    assert not answer["action_preview"]["pending"]
    initial,=concrete(DEFAULT)
    assert "待确认" in initial.outcome and "重开" in str(initial.steps)
    states=concrete(EXPORT)
    assert len(states)>=3 and any("未通过" in r.outcome for r in states)
    assert any("旧" in str(r.steps) and "下载" in str(r.steps) for r in states)
    exported=concrete(MASK)
    assert all("文件" in r.outcome and "手机号" in r.outcome for r in exported)
    assert any("隐藏" in str(r.steps) and "空文件" in str(r.steps) for r in exported)


@pytest.mark.parametrize("raw",[
    "默认状态待确认","新建时默认状态为待确认吗？","新建时默认状态为待确认，尚未定稿",
    "旧版"+REJECT, "现状："+REJECT, "例如："+DEFAULT, "本次不做："+STYLE,
    "待确认：\n"+DEPT,"后续版本："+ACTIVE,"建议"+BILL, DEPT+"？",
])
def test_never_promote_similar_uncertain_or_obsolete_text(raw):
    assert not [r for r in draft(raw)["action_preview"]["rows"] if r["outcome"]]


@pytest.mark.parametrize("clauses", [[COUPON],[DEPT,BILL],[STYLE,REJECT],[ACTIVE,DEBIT],[DEFAULT,EXPORT,MASK]])
def test_confirmation_evidence_and_actual_case_delivery(api,clauses):
    assert_delivered(api,clauses)
