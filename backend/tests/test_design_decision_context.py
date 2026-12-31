"""“否则”需要唯一相邻的前件。新引文保留原字符，旧记录的审批和人工限制不被新识别覆盖。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.requirement.preparation import preview_text
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation, classify_clauses, quote_preserves_scope, validation_span
from tests.design_delivery_checks import assert_delivered
from tests.test_design_decisions import REFUND, OTHERWISE
from tests.test_design_source_scope import REMOVE
from tests.test_preparation import api

APPROVE = "报销金额超过500元时需经理审批"
WAIVE = "否则无需经理审批"
SHIP = "库存数量不少于2件且申请人不在黑名单时允许出库"
BLOCK = "否则禁止出库"
PAIRS = [(APPROVE, WAIVE), (SHIP, BLOCK), (REFUND.partition("；")[0], OTHERWISE)]
SAFE = "组织编码创建后不可修改"
LIST, CONSEQUENCE = REMOVE.split("。")


@pytest.mark.parametrize("gap", ["。", "。\n", "。\r\n  "])
def test_list_bound_failure_is_not_a_detached_fallback(gap):
    rule = LIST + gap + CONSEQUENCE
    source = SAFE + "。\n" + rule + "。"
    assert validation_span(rule) == len(rule)
    clauses = classify_clauses(rule)
    assert clauses[-1] == dict(kind="target", start=len(LIST + gap), end=len(rule), quote=CONSEQUENCE)
    assert review_source(source).eligible == [SAFE, rule]
    assert not quote_preserves_scope(source, LIST) and not quote_preserves_scope(source, CONSEQUENCE)
    assert assess_expectation(rule, rule, rule)["eligible"]
    panel = preview_text(source, False, with_actions=True)["action_preview"]
    blocked = [r for r in panel["rows"] if "阻断撤销" in r["outcome"]]
    assert {r["data"]["变更项"] for r in blocked} == {"在职员工", "未办结的审批单据"}
    assert all(r["line"] == 2 and r["basis"] in rule and "明细" in r["outcome"] for r in blocked)


@pytest.mark.parametrize("raw", [
    CONSEQUENCE, LIST + "。\n\n" + CONSEQUENCE, LIST + "。\r\n \r\n" + CONSEQUENCE,
    LIST.replace("两件", "三件") + "。" + CONSEQUENCE, REMOVE + "（待确认）",
    LIST + "。\n【另一项】\n" + CONSEQUENCE,
])
def test_failure_requires_a_complete_adjacent_verified_list(raw):
    assert validation_span(raw) < len(raw)
    assert all(CONSEQUENCE not in q for q in review_source(raw).eligible)
    assert not assess_expectation(raw, CONSEQUENCE, CONSEQUENCE)["eligible"]
    panel = preview_text(raw, False, with_actions=True)["action_preview"]
    assert not any("阻断撤销" in r["outcome"] for r in panel["rows"])


@pytest.mark.parametrize("first,tail", PAIRS)
@pytest.mark.parametrize("sep", ["，", ",", "；", ";", "。", "。\n", "\n", "\r\n", "；\n", ";\r\n", "。\t\r\n  ",
                                  "； \t\n  ", ";   \r\n", "，\r\n", "。\r\n"])
def test_adjacent_branch_outcomes_use_literal_spans_in_all_views(first, tail, sep):
    citation = first + sep + tail
    source = SAFE + "。\n" + citation + "。"
    got = review_source(source)
    assert got.eligible == [SAFE, citation] and not got.pending and not got.conflicts
    assert quote_preserves_scope(source, citation)
    assert not quote_preserves_scope(source, first) and not quote_preserves_scope(source, tail)
    expected = structured_plan(first + "；" + tail).items
    rows = [r for r in preview_text(source, False, with_actions=True)["action_preview"]["rows"] if r["line"] == 2]
    assert rows and all(r["basis"] == citation for r in rows)
    assert [r["data"] for r in rows] == [r.data for r in expected]
    assert [r["outcome"] for r in rows] == [r.outcome for r in expected]


@pytest.mark.parametrize("sep", ["。\n", "\n", "；\n"])
def test_linked_drafts_keep_each_original_line_and_review_basis(api, sep):
    assert_delivered(api, (SAFE, APPROVE + sep + WAIVE, SHIP + sep + BLOCK))


@pytest.mark.parametrize("tail", [WAIVE, BLOCK, OTHERWISE, "否则自动通过", "不满足时禁止出库", "未满足时需主管复核"])
def test_an_orphan_is_never_a_permission_or_an_independent_rule(tail):
    raw = tail + "。"
    assert review_source(raw).pending == [tail] and not review_source(raw).eligible
    assert not quote_preserves_scope(raw, tail)
    assert not assess_expectation(tail, tail, tail)["eligible"]
    assert not preview_text(raw, False, with_actions=True)["action_preview"]["planned"]


@pytest.mark.parametrize("sep", ["。\n\n", "。\n  \n", "；\r\n\r\n", "。\n## 订单管理\n",
                                  "。\n验收条件：\n", "。\n2. ", "。\n- ", "。\n其他要求：\n"])
def test_paragraph_heading_and_next_bullet_cannot_supply_a_condition(sep):
    raw = APPROVE + sep + WAIVE + "。"
    r = review_source(raw)
    assert not any("否则" in q for q in r.eligible)
    assert any(WAIVE in q for q in r.pending)
    assert not quote_preserves_scope(raw, WAIVE)
    assert not any("命中条件" in q["data"] for q in preview_text(raw, False, with_actions=True)["action_preview"]["rows"])


@pytest.mark.parametrize("raw,tail", [
    (APPROVE + "。否则禁止出库", BLOCK), (SHIP + "\n否则无需经理审批", WAIVE),
    (APPROVE + "。采购金额超过100元时需经理审批。\n" + WAIVE, WAIVE),
    (APPROVE + "；采购金额超过100元时需经理审批。\n" + WAIVE, WAIVE),
    (APPROVE + "。" + SAFE + "。" + WAIVE, WAIVE),
    ("本期排除以下功能：" + SHIP + "。\n" + BLOCK, BLOCK),
    ("示例：" + APPROVE + "。\n" + WAIVE, WAIVE),
    ("待确认：" + SHIP + "。\n" + BLOCK, BLOCK),
    ("原来" + APPROVE + "。\n" + WAIVE, WAIVE),
    (SHIP + "。\n否则禁止发货", "否则禁止发货"),
    (APPROVE + "。\n否则无需采购经理审批", "否则无需采购经理审批"),
    (APPROVE + "，否则无需经理审批。\n否则需财务审批", "否则需财务审批"),
])
def test_unrelated_competing_or_restricted_statements_do_not_authorize_an_else_branch(raw, tail):
    r = review_source(raw + "。")
    assert not any(tail in q for q in r.eligible)
    assert not quote_preserves_scope(raw, tail)


def test_otherwise_in_a_quoted_message_is_not_a_branch():
    from tests.test_design_interaction_contracts import LOADING
    q = LOADING.replace("正在生成摘要", "正在生成。否则无需经理审批")
    assert review_source(q).eligible == [q]
    assert not any("命中条件" in r.data for r in structured_plan(q).items)


@pytest.mark.parametrize("raw", [
    "仅当报销金额不超过500元时，才可自动通过",
    "只有采购金额不超过500元才允许自动通过",
    "仅当采购金额不高于500元时才可以自动通过",
])
def test_a_necessary_condition_can_disprove_but_cannot_establish_success(raw):
    rows = structured_plan(raw, raw).items
    assert review_source(raw).eligible == [raw] and len(rows) == 3
    for r in rows:
        n = float(next(iter(r.data["输入值"].values())))
        if n > 500:
            assert "不能自动通过" in r.outcome and "人工" not in r.outcome
        else:
            assert r.exploratory and not r.outcome and r.question


def test_cannot_directly_submit_is_not_a_ban_on_any_submission():
    raw = "订单金额超过500元且用户是会员时，不可直接提交，否则允许提交"
    rows = structured_plan(raw).items
    assert rows and any("不可直接提交" in r.outcome for r in rows)
    assert all("不可提交" not in r.outcome for r in rows)


@pytest.mark.parametrize("kind", ["clarify", "current", "inferred", "target"])
def test_a_manual_decision_on_the_former_tail_cannot_authorize_the_regrouped_pair(kind):
    from types import SimpleNamespace
    from app.requirement.semantic_review import classify_clauses, digest, evidence_kind
    raw = APPROVE + "。\r\n" + WAIVE
    start = raw.index(WAIVE)
    spans = [
        dict(start=0, end=len(APPROVE), quote=APPROVE, kind="target"),
        dict(start=start, end=len(raw), quote=WAIVE, kind="target"),
    ]
    saved = dict(document_version_id=4, evidence_id=11, clause_start=start, evidence_digest=digest(raw), kind=kind)
    req = SimpleNamespace(document_version_id=4, meta={"semantic_review": {
        "source_classifications": [dict(evidence_id=11, clauses=spans)],
        "manual_classifications": {f"11:{start}": saved},
    }})
    assert [x["quote"] for x in classify_clauses(raw)] == [raw]
    assert evidence_kind(req, SimpleNamespace(id=11, quote=raw)) == (kind if kind != "target" else "clarify")
