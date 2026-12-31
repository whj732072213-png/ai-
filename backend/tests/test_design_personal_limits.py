"""区分同一身份同时持有量、一笔记录的归属，以及状态变化后仍可执行的独立操作。"""
import pytest

from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


PERSONAL = "值班申请只能由申请人本人撤回"
CARD = "借书证挂失后，持证人不能继续借书"
LIMIT = "每个会员最多可以同时借阅 6 本图书"
NOTES = "已交付的工单不能再改派，备注仍可补充"


@pytest.mark.parametrize(("raw", "person", "target"), [
    (PERSONAL, "申请人", "值班申请"),
    ("调休申请单仅允许提交人本人撤回", "提交人", "调休申请单"),
    ("采购申请仅能由申请人本人撤回", "申请人", "采购申请"),
])
def test_withdrawal_needs_the_same_person_not_merely_the_role(raw, person, target):
    own, peer = items(raw)
    assert [r.data["操作者"] for r in (own, peer)] == ["甲", "乙"]
    assert all(r.data[person] == "甲" and target in str(r.steps) and "回查" in str(r.steps) for r in (own, peer))
    assert "本人" in own.outcome and "身份" in own.outcome and "成功" not in own.outcome
    assert "不得" in peer.outcome and "状态" in own.question + peer.question


@pytest.mark.parametrize(("raw", "record", "verb", "event"), [
    (CARD, "借书证", "借书", "挂失"),
    ("会员卡冻结后，持卡人不得继续兑换积分", "会员卡", "兑换积分", "冻结"),
    ("借阅证失效后持证人禁止继续借阅", "借阅证", "借阅", "失效"),
])
def test_blocked_operation_is_bound_to_the_affected_card(raw, record, verb, event):
    row, = items(raw)
    assert event in row.outcome and record in row.outcome and "不得" in row.outcome and verb in row.outcome
    assert "回查" in str(row.steps) and record in str(row.steps)
    assert not any(term in row.outcome for term in ("还书", "续借", "所有", "注销", "提示"))


@pytest.mark.parametrize(("raw", "actor", "resource", "n"), [
    (LIMIT, "会员", "图书", 6),
    ("每位读者最多同时借阅三本图书", "读者", "图书", 3),
    ("每名员工至多可同时借用2台设备", "员工", "设备", 2),
    ("每位用户同时最多借用1件器材", "用户", "器材", 1),
])
def test_concurrent_holdings_are_not_per_request_or_lifetime_totals(raw, actor, resource, n):
    reaches, exceeds = items(raw)
    assert [r.data["当前未归还"] for r in (reaches, exceeds)] == [n - 1, n]
    assert all(r.data["本次新增"] == 1 and actor in str(r.steps) and resource in str(r.steps)
               and "已归还" in str(r.steps) and "回查" in str(r.steps) for r in (reaches, exceeds))
    assert "未超过" in reaches.outcome and "不得超过" in exceeds.outcome
    assert not any(t in r.outcome for t in ("借阅成功", "提示", "禁止提交", "拒绝整单") for r in (reaches, exceeds))


@pytest.mark.parametrize(("raw", "record", "blocked", "allowed"), [
    (NOTES, "工单", "改派", "备注"),
    ("已关闭的任务不得再转交，说明仍可补充", "任务", "转交", "说明"),
])
def test_other_action_in_same_state_is_separately_verified(raw, record, blocked, allowed):
    deny, keep = items(raw)
    assert blocked in deny.outcome and "禁止" in deny.outcome
    assert "允许" in keep.outcome and allowed in keep.outcome
    assert blocked not in keep.outcome and allowed not in deny.outcome
    assert all(record in str(r.steps) and "回查" in str(r.steps) for r in (deny, keep))


@pytest.mark.parametrize("raw", [
    "并非" + PERSONAL, "例如" + PERSONAL, PERSONAL + "，委托代理除外", PERSONAL.replace("本人", "或代理人"),
    PERSONAL.replace("只能", "也可"), "示例" + CARD, CARD + "，管理员除外", CARD.replace("不能", "仍可"),
    "旧版" + LIMIT, LIMIT.replace("同时", "每天"), LIMIT.replace("同时", "累计"),
    LIMIT.replace("6", "1 2"), LIMIT.replace("6", "6.5"), LIMIT.replace("本图书", "台图书"),
    LIMIT.replace("图书", "图书或设备"), LIMIT + "，馆员除外", "过去" + NOTES,
    "现状：" + NOTES, "下期" + NOTES, NOTES.replace("仍可", "不可"), NOTES.replace("不能", "可以"),
])
def test_no_changed_scope_or_alternative_action_enters_the_specialized_checks(raw):
    rows = preview_text(raw, False, with_actions=True)["action_preview"]["rows"]
    assert not any("当前未归还" in r["data"] or "同一角色" in r["data"] or "凭证状态" in r["data"]
                   or "补充内容" in r["data"] for r in rows)


def test_concurrent_limit_compares_units_and_record_type():
    assert review_source(LIMIT + "。每位会员最多同时借阅八本图书。").conflicts
    assert not review_source(LIMIT + "。每位会员最多同时借用八台设备。").conflicts


@pytest.mark.parametrize(("clause", "other"), [
    (NOTES, "工单状态为已交付时允许改派"),
    (NOTES, "工单状态为已交付时禁止补充备注"),
    (PERSONAL, "值班申请只能由提交人本人撤回"),
    (CARD, "借书证挂失后，持证人允许继续借书"),
])
def test_same_operation_in_another_sentence_must_not_disagree(clause, other):
    state = review_source(clause + "。" + other + "。")
    assert state.conflicts and not state.eligible


def test_individual_restrictions_travel_to_saved_checklist(api):
    assert_delivered(api, [PERSONAL, CARD, LIMIT, NOTES])
