"""撤回、代办与访问记录按各自的原文追查。编号和权限均不靠列表位置推断。"""
from datetime import datetime, timedelta

import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation_rules import review_source
from tests.design_delivery_checks import assert_delivered
from tests.test_design_text_contracts import items
from tests.test_preparation import api


RESUBMIT = "撤回后单据状态回到草稿，可修改后重新提交，重新提交生成新的流程实例"
DELEGATE = "代理人操作在流程记录中同时标注审批人与代理人"
ACCESS = "全部访问记录写入审计日志，日志留存 5 年，不可删除、不可修改"


@pytest.mark.parametrize("obj", ["单据", "工单", "申请单", "采购单"])
def test_new_process_is_not_a_new_document_or_a_changed_display_number(obj):
    draft, updated, process = items(RESUBMIT.replace("单据", obj))
    assert "撤回" in draft.outcome and "草稿" in draft.outcome
    assert updated.data["改前"] != updated.data["改后"] and updated.data["改后"] in updated.outcome
    assert "重新提交" in updated.outcome and "回查" in str(updated.steps)
    assert "原流程实例" in process.data and "实例标识" in str(process.steps)
    assert "不同" in process.outcome and "流程实例" in process.outcome
    for r in (draft, updated, process):
        assert obj in r.title and "审批通过" not in r.outcome and "新单号" not in r.outcome
    reused = items(RESUBMIT.replace("生成新的", "沿用原"))[-1]
    assert "同一" in reused.outcome and "不同" not in reused.outcome


@pytest.mark.parametrize("people", ["审批人与代理人", "代理人和审批人", "审批人及代理人"])
def test_delegate_and_approver_are_not_swappable(people):
    rows = items(DELEGATE.replace("审批人与代理人", people))
    assert len(rows) == 2
    for r in rows:
        assert r.data["审批人"] != r.data["代理人"]
        assert all(f"{k}{r.data[k]}" in r.outcome for k in ("审批人","代理人"))
        assert "流程记录" in r.outcome and "回查" in str(r.steps)
    assert rows[0].data["审批人"] == rows[1].data["代理人"]
    assert rows[0].data["代理人"] == rows[1].data["审批人"]


@pytest.mark.parametrize("years,literal", [(1, "一"), (5, "5"), (12, "十二")])
def test_immutable_log_covers_all_events_and_separates_retention_from_both_operations(years, literal):
    for order in ("不可删除、不可修改", "不可修改、不可删除"):
        logged, retention, edit, delete = items(ACCESS.replace("5", literal).replace("不可删除、不可修改", order))
        assert len(set(logged.data["访问标记"])) >= 2 and "逐笔" in logged.outcome
        start = datetime.fromisoformat(retention.data["记入时刻"])
        check = datetime.fromisoformat(retention.data["核对时刻"])
        assert check + timedelta(seconds=1) == start.replace(year=start.year+years)
        assert "可查" in retention.outcome and "删除" not in retention.outcome
        for action, r in (("修改", edit), ("删除", delete)):
            assert r.data["尝试"] == action and "不可"+action in r.outcome
            assert "原记录" in r.outcome and "回查" in str(r.steps) and "隔离" in r.setup
            assert "到期" not in r.outcome


@pytest.mark.parametrize("raw", [
    RESUBMIT.replace("可修改", "不可修改"), RESUBMIT.replace("新的", ""), "若未审批，" + RESUBMIT,
    RESUBMIT.replace("生成新的流程实例", "生成新的单号"), RESUBMIT + "，老流程除外",
    DELEGATE.replace("与代理人", "与审批人"), DELEGATE.replace("与代理人", "或代理人"), "例如：" + DELEGATE,
    ACCESS.replace("5", "0"), ACCESS.replace("5", "1 2"), ACCESS.replace("不可修改", "允许修改"),
    ACCESS.replace("不可删除", "不可修改"), ACCESS.replace("5 年", "5 月"), ACCESS + "，管理员除外",
    "现状：" + ACCESS, "下期" + ACCESS,
])
def test_incomplete_or_conditional_rule_cannot_activate_this_contract(raw):
    keys = {"原流程实例", "改前", "访问标记", "代理人", "尝试"}
    assert not any(keys.intersection(row.data) for row in structured_plan(raw, raw).items)


@pytest.mark.parametrize("first,other", [(RESUBMIT, RESUBMIT.replace("生成新的","沿用原")),
                                         (ACCESS, ACCESS.replace("5","6"))])
def test_conflicting_process_or_retention_policies_do_not_vote(first, other):
    result = review_source(first+"。\n"+other+"。")
    assert result.conflicts and not result.eligible


def test_approval_and_access_history_keep_their_own_evidence(api):
    assert_delivered(api, (RESUBMIT, DELEGATE, ACCESS))
