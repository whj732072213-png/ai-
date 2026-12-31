"""同句里另有一条已明确的审批改动。只取各自原句，不把缺少的样式、错误角色或历史描述当承诺。"""
from decimal import Decimal

import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

VISUAL = "本轮调整报表按钮颜色"
REVISION = "将报销金额超过700元改为需总监审批，否则无需总监审批"
DOC = VISUAL + "，同时" + REVISION


@pytest.mark.parametrize(
    "visual,sep,rule,aspect,field,bound,inclusive,role",
    [
        (VISUAL, "，同时", REVISION, "色值", "报销金额", "700", False, "总监"),
        ("本次修改付款按钮的图标", "，另外", "把支付金额达到360.85元调整为需要经理审核，否则无需经理审核", "图标", "支付金额", "360.85", True, "经理"),
        ("本期调整订单页面字号", "，同时，", "将订单金额超过42元变更为需要财务复核，否则无需财务复核", "字号", "订单金额", "42", False, "财务"),
        (VISUAL, "。", REVISION, "色值", "报销金额", "700", False, "总监"),
    ],
)
def test_real_changed_gate_survives_an_unspecified_widget(
    visual, sep, rule, aspect, field, bound, inclusive, role
):
    raw = visual + sep + rule
    out = preview_text(raw + "。", False, with_actions=True)
    assert out["analysis"]["unclear"] == [visual]
    assert out["analysis"]["rules"] == [rule]
    msg = [q["question"] for q in out["sheet"]["questions"]]
    assert len(msg) == 1 and visual in msg[0] and aspect in msg[0] and rule not in msg[0]
    assert quote_preserves_scope(raw, rule)
    assert not quote_preserves_scope(raw, rule.split("，否则")[0])
    panel = out["action_preview"]
    assert panel["planned"] == 3 and panel["pending"] == 1 and panel["eligible"] == 1
    actual = {}
    for r in panel["rows"]:
        assert r["basis"] == rule and "自动通过" not in r["outcome"]
        val = Decimal(r["data"]["输入值"][field])
        assert role in r["outcome"] and role in "".join(r["steps"])
        actual[val] = "无需" not in r["outcome"]
    base = Decimal(bound)
    assert actual == {base - Decimal("0.01"): False, base: inclusive, base + Decimal("0.01"): True}


@pytest.mark.parametrize(
    "raw",
    [
        "下期" + DOC,
        "建议" + DOC,
        "待确认：" + DOC,
        "示例：" + DOC,
        "历史版本：" + DOC,
        "如果" + DOC,
        DOC + "，但总部除外",
        DOC + "？",
        DOC + "。仅供参考",
        DOC + "。但指定客户除外",
        DOC.replace("总监", "谁"),
        DOC.replace("总监", "何人"),
        DOC.replace("本轮调整", "本轮只调整"),
        DOC.replace("调整报表", "调整仅在报表"),
        DOC.replace("报销金额", "历史报销金额"),
        DOC.replace("报销金额", "某些报销金额"),
        DOC.replace("报销金额", "前述金额"),
        DOC.replace("报销金额", "旧版报销金额"),
        DOC.replace("否则无需总监审批", "否则无需经理审批"),
        DOC.replace("同时将", "同时暂不将"),
        DOC.replace("同时将", "只有外部用户才将"),
        "按钮文字改为「" + DOC + "」",
        DOC.replace("700元", "700"),
        DOC.replace("700元", "700至800元"),
        DOC.replace("元改为", "元是否改为"),
        DOC.replace("，同时", "，且仅限"),
    ],
)
def test_do_not_detach_non_targets_or_missing_conditions(raw):
    out = preview_text(raw, False, with_actions=True)
    assert not any("输入值" in r["data"] for r in out["action_preview"]["rows"])
    assert REVISION not in review_source(raw).eligible


def test_source_identity_survives_saving_and_approving_the_independent_gate(api):
    rid, pids, cids = prepare(api, DOC + "。")
    assert len(pids) == 1 and len(cids) == 3
    approve_all(api[0], pids, cids)
    report = progress(api[0], rid, collect=True)
    checks = report["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == 3
    assert len(report["bundle"]["items"]) == 3
