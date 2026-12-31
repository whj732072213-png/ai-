"""同一表单中互相独立的输入、动作和读回分别核验。"""
from decimal import Decimal

import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from tests.test_design_condition_matrix import BALANCE, EFFECT, matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import TICKET_TEXT, prepare, progress
from tests.test_preparation import api
from tests.test_review_acceptance import AMOUNT, CABIN, DECIDE, FARE, SCOPE


@pytest.mark.parametrize("raw", [AMOUNT, DECIDE, AMOUNT + DECIDE, CABIN, FARE, SCOPE, BALANCE, EFFECT])
def test_single_outcome_survives_full_original_evidence_and_approval(api, raw):
    c, sessions = api
    rows = matrix(raw)
    rid, pids, cids = prepare(api, raw)
    assert len(cids) == len(rows) and len(pids) == 1
    with sessions() as db:
        for case in db.query(TestCase):
            assert case.expected_result == case.evidence[0]["quote"] == raw.removesuffix("。")
            assert not any("含条件分支" in issue for issue in case.quality_issues)
            assert any(step.startswith("本项判定") for step in case.steps)
            assert case.status == "needs_review"
    approve_all(c, pids, cids)
    state = progress(c, rid, collect=True)
    assert len(state["bundle"]["items"]) == len(rows)
    assert state["source_coverage"]["checks"]["covered"] == len(rows)


def test_external_proposals_cannot_hide_branch_by_imitating_local_instructions():
    model = FunctionalCase(title="退款条件与金额复查", steps=["提交退款申请", "本项判定　账单金额已更新"],
                           expected_result="如果退票申请同意则出款，否则等主管重新审核")
    assert any("含条件分支" in issue for issue in _validate_case(model))


def test_exploratory_approval_does_not_certify_the_main_action(api):
    c, sessions = api
    rid, points, _ = prepare(api, TICKET_TEXT)
    with sessions() as db:
        risk = next(r for r in db.query(TestCase) if "重放" in r.name)
        assert risk.reasoning_type == "unknown"
        assert "待确认" in str(risk.quality_issues)
    approve_all(c, points, [risk.id])
    report = progress(c, rid)["source_coverage"]
    assert report["covered"] == 0 and report["uncovered"] == 1
    assert report["checks"]["exploratory_reviewed"] == 1 and report["checks"]["covered"] == 0


def test_refund_fee_and_decision_do_not_invent_a_fixed_deduction_rule():
    rows = matrix(AMOUNT + DECIDE)
    assert len(rows) >= 5
    reached = set()
    for row in rows:
        if "核准额" in row.data:
            data = row.data
            if data["核准额"] is None:
                assert "留空" in row.title and "阻止" in row.outcome
                reached.add("empty")
            else:
                delta = abs(Decimal(data["申请额"]) - Decimal(data["核准额"]))
                assert delta == Decimal(data["差额绝对值"])
                assert "差异" in row.outcome
                reached.add("equal" if not delta else "different")
        else:
            reached.add(row.data["按钮"])
            assert row.data["按钮"] in DECIDE
            assert "必然到账" not in row.outcome
    assert reached == {"empty", "equal", "different", "驳回退款申请", "同意并退款"}


@pytest.mark.parametrize("source,target,label", [
    ("游轮", "船舶", "船舱名称"), ("门店", "门店", "柜台名称"), ("公司", "公司", "部门名称"),
])
def test_automatic_defaults_and_manual_required_fields_across_forms(source, target, label):
    raw = CABIN.replace("游轮", source).replace("船舶", target).replace("船舱名称", label)
    rows = matrix(raw)
    assert len(rows) >= 3
    assert any("自动带出" in r.outcome and target in r.outcome for r in rows)
    assert any("全部" + target in str(r.data) and "必选" in r.outcome for r in rows)
    assert any(label in r.outcome and "必填" in r.outcome for r in rows)
    assert "行政套房舱" not in str([r.data for r in rows])


def test_price_save_and_template_change_have_different_inputs():
    items = matrix(FARE)
    assert len(items) >= 2
    snapshot = next(item for item in items if "模板改后" in item.data)
    assert len({snapshot.data["航段原价"], snapshot.data["保存价"], snapshot.data["模板改后"]}) == 3
    assert str(snapshot.data["保存价"]) in snapshot.outcome
    assert "不变" in snapshot.outcome


@pytest.mark.parametrize("bad", [
    AMOUNT.replace("必填的", "可选的"), AMOUNT.replace("必填的", "非必填的"), DECIDE.replace("点击", "禁止点击"),
    CABIN.replace("手动必选", "可选"), FARE.replace("不受", "受"), FARE.replace("保存后", "禁止保存后"),
    SCOPE.replace("立即可见", "暂不可见"), "仅显示文案「" + DECIDE + "」",
])
def test_different_or_reversed_fields_do_not_get_the_recipe(bad):
    assert not structured_plan(bad.rstrip("。")).items
