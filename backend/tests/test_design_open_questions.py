"""问题不能变成验收结论。每个追问都要能回到本次原文，引用中不做业务推断。"""
import re

import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_questions import question_for
from app.requirement.preparation_rules import review_source
from tests.test_preparation import api, preview, read, save


def questions(text):
    d = preview_text(text, False, with_actions=True)
    assert not review_source(text).eligible
    panel = d["action_preview"]
    assert not any(panel[key] for key in ("planned", "eligible", "exploratory", "unmapped"))
    assert not any(q["answer"] for q in d["sheet"]["questions"])
    rows = [q["question"] for q in d["sheet"]["questions"]]
    assert not any("哪一项条件变化" in q or "目标行为待确认" in q for q in rows)
    assert 1 <= len(rows) <= 2 and len(rows) == len(set(rows))
    assert not any("演练输入" in item["expected"] for item in d["sheet"]["scenarios"])
    return "\n".join(rows)


@pytest.mark.parametrize(("text", "subject"), [
    ("到账要尽快，大客户特殊处理。", "大客户"),
    ("短信提醒要及时，重点商户另行处理。", "重点商户"),
    ("发票要尽快开出，协议客户另外处理。", "协议客户"),
])
def test_vague_sla_and_exception_have_operational_questions_instead_of_made_up_days(text, subject):
    q = questions(text)
    assert all(w in q for w in ("起算", "最迟", subject, "识别", "不同"))
    assert not re.search(r"\d|免审|VIP", q)


@pytest.mark.parametrize(("text", "evidence"), [
    ("目前未核销也能退款，有资金风险，产品还没定解决方案。", ("未核销", "申请", "实际", "退款")),
    ("目前付款回执超时后重复扣款，业务方案未定。", ("回执", "重复扣款", "流水", "笔")),
    ("现状：偶发多次扣费，存在资金风险。", ("多次扣费", "流水", "笔")),
])
def test_current_risk_asks_for_a_target_without_guessing_the_resolution(text, evidence):
    q = questions(text)
    assert all(w in q for w in ("目标", *evidence))
    assert not any(w in q for w in ("自动核销", "必须拒绝", "禁止退款", "只能扣", "自动补偿"))
    assert not review_source(text).pending


@pytest.mark.parametrize("scope", ["门店","网点","仓库"])
def test_unassigned_scope_does_not_make_a_blanket_grant_or_ban(scope):
    text=f"并非所有{scope}都能自提。哪些{scope}开放还没定，不能默认全开。"
    q=questions(text)
    assert all(w in q for w in (scope, "自提", "默认", "配置", "范围"))
    assert not any(w in q for w in ("全部不支持", "一律关闭", "默认关闭"))
    assert "不能默认全开" not in review_source(text).eligible


def test_suggested_deadline_is_only_a_question_and_retry_needs_a_stop_condition():
    q=questions("退款是否改成 24 小时内到账？如果失败，是否应该自动补偿？")
    assert all(w in q for w in ("24 小时", "起算", "失败", "补偿", "重复"))
    assert not any(w in q for w in ("必须到账", "必须补偿","自动补偿三次"))
    q=questions("审核是否需要在15分钟内完成？")
    assert "15分钟" in q and "起算" in q and "到账" not in q


@pytest.mark.parametrize("stem,suffix", [("每人每日最多领", "张体验券"), ("每个账号每周至多可兑换","份礼包")])
def test_conflicting_caps_offer_both_original_candidates_in_a_single_question(stem, suffix):
    text=f"{stem} 4 {suffix}。\n{stem} 6 {suffix}。"
    q=questions(text)
    assert "冲突" in q and "\n" not in q
    assert all(part in q for part in text.rstrip("。").split("。\n"))
    assert "N"+suffix not in q
    assert questions(text.splitlines()[1]+"\n"+text.splitlines()[0]).count("冲突待确认")==1


def test_literals_and_known_targets_are_not_buried_under_speculative_risk_questions():
    assert not question_for("按钮文案为“支付失败是否补偿？”")
    assert not question_for("消息显示“尽快，商户特殊处理”")
    assert not question_for("已经明确到账最迟不得超过30分钟")
    text="目前付款回执超时后重复扣款，业务方案未定。\n已支付订单不得删除，是否允许归档？"
    d = preview_text(text,False,with_actions=True)
    assert review_source(text).eligible == ["已支付订单不得删除"]
    assert len(d["action_preview"]["rows"])==1
    assert not any("扣款" in r["question"] for r in d["sheet"]["questions"])
    assert "归档" in str(d["sheet"]["questions"])


def test_context_question_roundtrips_without_creating_a_rule(api):
    c,_=api
    raw="目前未核销也能退款，有资金风险，产品还没定解决方案。"
    d=preview(c,raw,project_id=11)
    wanted=d["sheet"]["questions"]
    assert "未核销" in wanted[0]["question"] and "实际" in wanted[0]["question"]
    result=save(c,d)
    saved=read(c,result["id"]).json()
    assert saved["sheet"]["questions"]==wanted
    assert not saved["analysis"]["rules"] and not saved.get("original_preview")
