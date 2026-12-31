"""完整项目样例的业务顺序、必要条件和日历边界可在同一份设计中独立核对。"""
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from app.requirement.preparation_rules import review_source, supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

RAW = (Path(__file__).resolve().parents[1]/"samples/sample_prd.md").read_text().strip()
QUOTES = [s for line in RAW.splitlines() if not line.startswith("#") for s in line.split("。") if s]


def test_project_document_uses_body_as_evidence_and_never_invents_the_missing_branches(api):
    c, sessions = api
    review = review_source(RAW)
    assert len(QUOTES) == 8 and review.eligible == QUOTES and not review.pending
    rid, points, ids = prepare(api,RAW)
    assert len(points) == len(QUOTES) and len(ids) >= 18
    with sessions() as db:
        rows = db.query(TestCase).all()
        assert {r.expected_result for r in rows} == set(QUOTES)
        assert all(r.evidence[0]["quote"] == r.expected_result for r in rows)
        assert not any("按原文限定条件操作" in str(r.steps) for r in rows)
        assert all(r.status == "needs_review" and r.test_data for r in rows)
        assert len(set(row.name for row in rows)) == len(rows)
    approve_all(c,points,ids)
    report = progress(c,rid,collect=True)
    coverage = report["source_coverage"]
    assert coverage["checks"]["covered"] == coverage["checks"]["planned"]
    assert coverage["checks"]["unmapped"] == 0 and not coverage["pending"]
    assert len(report["bundle"]["items"]) == len(ids)
    for check in coverage["checks"]["rows"]:
        assert check["basis"] in RAW.splitlines()[check["line"]-1]


@pytest.mark.parametrize("role,record,fields,reviewer", [
    ("员工","入职申请",["姓名","工号","入职日期"],"主管"),
    ("店员","补货申请",["货号","申请日期","仓库"],"仓管员"),
])
def test_form_data_and_responsibility_follow_the_actor(role, record, fields, reviewer):
    raw = f"{role}提交{record}，填写{'、'.join(fields)}，提交后由{reviewer}审批"
    rows = matrix(raw)
    entered = next(row for row in rows if "填写" in row.data)
    assert list(entered.data["填写"]) == fields
    assert reviewer in str(rows) and role in entered.steps[0]
    assert all("必填" not in row.outcome for row in rows)
    assert any(reviewer in row.outcome and "审批" in row.outcome for row in rows)
    if role != "员工":
        assert "入职" not in str(rows)


@pytest.mark.parametrize("gate,action", [("审批","创建员工账号"), ("审核","发布公告"), ("复核","启用缴费账户")])
def test_necessary_condition_is_not_a_guarantee_of_success(gate,action):
    rows = matrix(f"{gate}通过后才能{action}")
    cases = {r.data["环节状态"]:r for r in rows}
    assert set(cases) >= {"待处理","已通过","已驳回"}
    for key in ("待处理", "已驳回"):
        assert action in cases[key].outcome and "不能" in cases[key].outcome
    assert "其他" in cases["已通过"].outcome and "一定成功" not in cases["已通过"].outcome


@pytest.mark.parametrize("gate,action", [("审批","创建账号"), ("审核","生成出库单"), ("复核","开通会员")])
def test_rejection_separates_workflow_from_business_side_effects(gate,action):
    rows = matrix(f"{gate}驳回则流程结束，不{action}")
    end, = [r for r in rows if "流程结束" in r.outcome]
    absent, = [r for r in rows if "不"+action in r.outcome]
    assert absent != end and gate in str(absent.steps) and gate in str(end.steps)


@pytest.mark.parametrize("actor", ["人", "个账户", "个会员"])
def test_duplicate_submissions_leave_at_most_one_valid_record(actor):
    rows = matrix(f"每{actor}只能提交一次有效申请，重复提交会被拒绝")
    assert any(r.data.get("提交次数")==2 and "拒绝" in r.outcome for r in rows)
    assert any(r.data.get("窗口数")==2 and "最多" in r.outcome for r in rows)
    assert all("只能成功一次" not in r.outcome for r in rows)


@pytest.mark.parametrize("raw,n,role,op,step", [
    ("请假超过三天的，需要 HR 二次审批", "3","HR",">","1"),
    ("请假不少于5天时需部门主管审批","5","部门主管",">=","1"),
    ("采购金额大于2000元时需要财务复核","2000","财务",">","0.01"),
    ("结算金额不超过30.25元时必须门店经理审核","30.25","门店经理","<=","0.01"),
    ("出库数量低于10件时需库管复核","10","库管","<","1"),
])
def test_action_threshold_equality_and_unstated_inverse(raw,n,role,op,step):
    rows = matrix(raw)
    assert len(rows)==3
    bound, delta = Decimal(n),Decimal(step)
    assert {Decimal(r.data["输入"]) for r in rows} == {bound-delta,bound,bound+delta}
    for r in rows:
        value = Decimal(r.data["输入"])
        match = {">": value>bound, ">=":value>=bound, "<":value<bound, "<=":value<=bound}[op]
        assert match == r.data["适用此条件"] and role in r.outcome
        assert ("应由" in r.outcome) == match
        assert not any(text in r.outcome for text in ("无需审批","免审","直接通过","一定通过"))


@pytest.mark.parametrize("n", [1, 3, 14])
def test_lead_time_inputs_recompute_for_each_request(n):
    rows=matrix(f"员工请假需要提前{n}天提交申请")
    gaps=set()
    for r in rows:
        days=(date.fromisoformat(r.data["开始日"])-date.fromisoformat(r.data["提交日"])).days
        assert days==r.data["提前日数"]
        gaps.add(days)
        if days < n:
            assert r.question and "拒绝" not in r.outcome
    assert {n-1,n} <= gaps


def test_working_calendar_and_minimum_remain_independent():
    raw = QUOTES[-1]
    rows = matrix(raw)
    weekend = next(r for r in rows if "周末" in str(r.steps))
    assert date.fromisoformat(weekend.data["起日"]).weekday() == 5
    assert date.fromisoformat(weekend.data["末日"]).weekday() == 6
    assert "自然日" in weekend.outcome
    assert {Decimal(r.data["时长"]) for r in rows if "时长" in r.data} >= {Decimal(".25"),Decimal(".5")}
    assert not any("必须舍入" in r.outcome or "自动向上取整" in r.outcome for r in rows)


@pytest.mark.parametrize("bad", [
    "并非审核通过后才能发布公告","无需审批通过后才能创建员工账号","只有特殊条件下审批通过后才能创建员工账号",
    "员工不提交入职申请，填写姓名、工号，提交后由主管审批","每个账户只能提交一次有效申请，重复提交不会被拒绝",
    "请假不一定超过三天的，需要 HR 二次审批","建议请假超过三天的，需要 HR 二次审批","请假超过一二天的，需要 HR 二次审批",
    "采购金额大于2000元时并非无需财务复核","审批驳回则流程不结束，不创建账号",
    "请假天数不以自然日计算，最小请假单位为半天","员工请假无需提前一天提交申请",
])
def test_limits_exceptions_and_negation_must_not_reuse_an_incompatible_plan(bad):
    assert not structured_plan(bad).items


def test_an_explicit_waiver_never_inherits_the_positive_review_conclusion():
    rows = matrix("采购金额大于2000元时无需财务复核")
    assert len(rows) == 3
    for row in rows:
        assert ("无需财务复核" in row.outcome) == (Decimal(row.data["输入"]) > 2000)
        assert "应由财务" not in row.outcome


@pytest.mark.parametrize("positive,exempt,threshold", [
    ("退款金额大于100元时必须主管审批", "退款金额不超过100元时无需主管审批","100"),
    ("报销金额不少于350.50元时需要财务审核","报销金额低于350.50元时不需要财务审核","350.50"),
])
def test_complementary_review_rules_reuse_the_same_triplet_without_changing_the_citation(positive,exempt,threshold):
    source = positive+"。"+exempt+"。"
    assert supported_quotes(source)==[positive,exempt]
    covered = []
    for quote in (positive,exempt):
        rows=structured_plan(quote,source).items
        assert len(rows)==2 and all(r.basis==quote for r in rows)
        edge, = [r for r in rows if "边界值" in r.data]
        values = [Decimal(s) for s in edge.data["边界值"]]
        bound = Decimal(threshold)
        assert values == [bound-Decimal(".01"),bound,bound+Decimal(".01")]
        assert all(str(s) in edge.title for s in values)
        hits = {Decimal(s) for s in edge.data["适用值"]}
        assert hits and (("无需" in edge.outcome) == (quote==exempt))
        covered.extend(hits)
    assert sorted(covered)==values


def test_another_threshold_or_reviewer_does_not_change_the_single_clause_scenarios():
    rule="采购金额大于100元时需主管审批"
    individual=structured_plan(rule).items
    assert len(individual)==3
    for other in ("采购金额不超过10元时无需主管审批","采购金额不超过100元时无需财务审批",
                  "采购金额小于100元时无需主管审批","例子：采购金额不超过100元时无需主管审批",
                  "示例：采购金额不超过100元时无需主管审批"):
        assert structured_plan(rule,rule+"。"+other+"。").items==individual
