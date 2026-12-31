"""时效、数据权限、升级与文本显示。预期独立于生成条数，核对来源、实际样本及正反方向。"""
import pytest

from app.models import TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_fee_and_routing import concrete, plan
from tests.test_design_guidance import prepare
from tests.test_preparation import api

EXIT = "员工离职次日零点撤销审批权。历史申请仅本人可读，直属经理也不可见。"
RED = "发票冲红后原发票只读。红票本身仍可下载。只有财务可以重新开票。"
MONTH = "仅险种甲的缴费起始月由 4 月调整至 5 月，险种乙仍按 4 月计费。未生效的合同不在本次调整范围内。"
VERSION = "客户端 v2.10.3 起支持查看 2026.12.31 当日的账单。v2.9.9 仍显示旧提示。"
CHANNEL = "本期只上线短信提醒，不做邮件提醒。下期考虑支持企业微信。"
CANCEL = "用户取消订单后显示“是否立即申请退款？”提示，点击取消时不得发起退款。"
DELETE = "已支付订单不得删除，是否允许归档？未支付订单可以删除。"
LABEL = "商品名包含 <停售>、A&B 和 “0.01” 时，列表必须按原文显示，导出后仍与原名一致。"
SEARCH = "工单 REQ-208｜仓库 B 的条码含有 # 和 / 时可以正常搜索。其他仓库不变。"


@pytest.mark.parametrize("permission,supervisor", [("审批","直属经理"),("导出","部门主管")])
def test_revocation_uses_local_midnight_and_confirms_owner_not_their_manager(permission,supervisor):
    checks = concrete(EXIT.replace("审批",permission).replace("直属经理",supervisor))
    times = {r["data"]["相对秒数"]:r for r in checks if "相对秒数" in r["data"]}
    assert 0 in times and 1 in times
    for r in times.values():
        assert "零点" in str(r) and "旧" in str(r["steps"]) and permission in r["outcome"]
    assert any(r["data"].get("查阅人")==supervisor and "不可见" in r["outcome"] and
               "详情" in str(r["steps"]) and "列表" in str(r["steps"]) for r in checks)
    assert any(r["data"].get("查阅人")=="本人" and "可读" in r["outcome"] for r in checks)
    assert "24 小时后" not in str(checks)


@pytest.mark.parametrize("role",["财务","开票员"])
def test_red_document_is_not_the_readonly_original_and_role_is_not_implied(role):
    rows = concrete(RED.replace("财务",role))
    assert any("原发票" in r["outcome"] and "只读" in r["outcome"] and "旧" in str(r["steps"]) for r in rows)
    assert any("红票" in r["outcome"] and "下载" in r["outcome"] and "文件" in str(r["steps"]) for r in rows)
    assert any(r["data"].get("开票角色") == role and "可以重新开票" in r["outcome"] for r in rows)
    assert any(r["data"].get("开票角色") == "非"+role and "不得重新开票" in r["outcome"] for r in rows)


@pytest.mark.parametrize("origin,start,first,second", [(4,5,"险种甲","险种乙"),(8,6,"险种丙","险种丁")])
def test_effective_month_changes_only_one_product_and_eligible_contracts(origin,start,first,second):
    raw = MONTH.replace("4",str(origin)).replace("5",str(start)).replace("险种甲",first).replace("险种乙",second)
    rows = concrete(raw)
    for name, expected in [(first,start),(second,origin)]:
        r = next(r for r in rows if r["data"].get("险种")==name and r["data"]["合同状态"]=="已生效")
        assert r["data"]["起始月"]==expected and f"{expected} 月" in r["outcome"]
        assert set(r["data"]["核对月份"]).issuperset({origin,start})
        assert "账单" in str(r["steps"])
    outside = next(r for r in rows if r["data"]["合同状态"]=="未生效")
    assert "不" in outside["outcome"] and "起始月" not in outside["data"] and "不计费" not in outside["outcome"]


@pytest.mark.parametrize("new,old,day", [("v2.10.3","v2.9.9","2026.12.31"),("v10.0.0","v9.11.1","2028.02.29")])
def test_version_components_and_calendar_values_are_preserved(new,old,day):
    rows = concrete(VERSION.replace("v2.10.3",new).replace("v2.9.9",old).replace("2026.12.31",day))
    assert {r["data"]["客户端版本"] for r in rows} == {new,old}
    assert all(r["data"]["业务日期"]==day for r in rows)
    assert all(("旧提示" if r["data"]["客户端版本"]==old else "查看") in r["outcome"] for r in rows)
    assert all("账单" in str(r["steps"]) for r in rows)


def test_text_keeps_case_punctuation_quotes_and_turns_off_side_effect_only_on_cancel():
    cancel = concrete(CANCEL)
    assert any("是否立即申请退款？" in r["outcome"] for r in cancel)
    assert any("取消" in str(r["steps"]) and "退款单" in str(r["steps"]) and "不得" in r["outcome"] for r in cancel)
    assert not any("必须退款" in r["outcome"] for r in cancel)
    label = concrete(LABEL)
    assert all(all(v in r["data"]["商品名"] for v in ("<停售>","A&B","0.01")) for r in label)
    assert any("列表" in r["outcome"] for r in label) and any("导出" in r["outcome"] for r in label)
    search = concrete(SEARCH.replace("REQ-208","QA-60").replace(" B "," D "))
    assert any(r["data"].get("仓库")=="D" and "#/" in r["data"]["条码"] and "搜索" in r["outcome"] for r in search)
    assert any("其他仓库" in r["outcome"] and "版本" in str(r["steps"]) for r in search)


def test_release_scope_and_splitting_actual_question_from_delete_permission():
    rows = concrete(CHANNEL)
    assert any("短信" in r["outcome"] and "接收" in str(r["steps"]) for r in rows)
    assert any("邮件" in r["outcome"] and "发件" in str(r["steps"]) for r in rows)
    assert not any("企业微信" in str(r) for r in rows)
    pending = review_source(DELETE).pending
    assert any("归档" in q for q in pending)
    rows = concrete(DELETE)
    assert any(r["data"].get("状态")=="已支付" and "不得删除" in r["outcome"] for r in rows)
    assert any(r["data"].get("状态")=="未支付" and "允许删除" in r["outcome"] for r in rows)
    assert not any("归档" in r["outcome"] for r in rows)


@pytest.mark.parametrize("raw", [
    VERSION.replace("2026.12.31","2026.02.29"),VERSION.replace("v2.9.9","v2.11.0"),
    MONTH.replace("险种乙","险种甲"),MONTH.replace("5 月","13 月"),
    "原版要求："+EXIT, "待讨论："+LABEL, "下期考虑"+CHANNEL, "旧版："+RED,
    CANCEL.replace("不得","是否"), CANCEL.replace("取消时不得","确认时不得"),
    "未支付订单可以删除。未支付订单不能删除。",
    "历史申请是否仅本人可读，直属经理也不可见？", "红票本身仍可下载。",
])
def test_dates_old_scope_and_incomplete_permissions_are_not_actionable(raw):
    assert not concrete(raw)


@pytest.mark.parametrize("raw",[EXIT,RED,MONTH,VERSION,CHANNEL,CANCEL,DELETE,LABEL,SEARCH])
def test_actual_persisted_inputs_and_quoted_expectations(api,raw):
    preview = plan(raw)
    assert preview["planned"] and not preview["unmapped"]
    if raw not in (CHANNEL,DELETE):
        assert not preview["pending"]
    rid, _, ids = prepare(api, raw)
    assert rid and len(ids)==len(preview["rows"])
    with api[1]() as db:
        saved = {db.get(TestCase,i).name: db.get(TestCase,i) for i in ids}
        for r in preview["rows"]:
            case = saved[r["title"]]
            assert r["basis"] in case.expected_result and case.expected_result in raw
            assert case.test_data == r["data"] and all(step in case.steps for step in r["steps"])
            assert case.status != "approved"
            if r["outcome"]:
                assert not case.quality_issues, (case.name, case.quality_issues)
