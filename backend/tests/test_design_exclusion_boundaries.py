"""预览、文档证据、生成和历史交付共用同一范围边界。"""
import re

import pytest

from app.casegen import exporter
from app.models import BusinessRule, Execution, TestCase, TestCaseVersion, TestPoint
from app.requirement import source_scope
from app.requirement.extraction_review import document_guard
from app.requirement.preparation import analyze
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import quote_preserves_scope
from app.requirement.source_scope import scoped_lines
from tests.test_design_depth import approve_all
from tests.test_design_document_scope import exported, read
from tests.test_design_extraction_intent import capture
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api, preview
from tests.test_preparation_generation import generate

OLD = "订单创建后 30 分钟未完成支付自动关闭"
OTHER = "客服可以导出全部退款单"
ACTIVE = "提交后必须主管审批"


@pytest.mark.parametrize(("heading", "key"), [
    ("例子：", "context"), ("示范：", "context"), ("仅举例：", "context"),
    ("暂不纳入本次验收：", "excluded"), ("不纳入本期测试：", "excluded"),
    ("下列能力暂不计入此次验收范围：\n", "excluded"), ("本次不做：", "excluded"),
])
def test_new_headings_block_a_full_sentence_and_its_old_quote(heading, key):
    raw = f"{heading}{OTHER}。\n\n本次要求：{ACTIVE}。"
    assert analyze(raw)[0][key] == [OTHER]
    assert review_source(raw).eligible == [ACTIVE]
    assert not quote_preserves_scope(raw, OTHER)
    assert quote_preserves_scope(raw, ACTIVE)


@pytest.mark.parametrize("intro", ["去年试点时", "上次试运行期间", "上一轮内测时", "此前的灰度阶段"])
def test_previous_experiment_is_not_a_current_deadline(intro):
    target = "申请人须在 2 小时内确认"
    raw = f"{intro}，{target}。{ACTIVE}。"
    assert analyze(raw)[0]["context"] == [f"{intro}，{target}"]
    assert not quote_preserves_scope(raw, target)
    assert review_source(raw).eligible == [ACTIVE]


def test_inline_section_transition_after_sentence_keeps_source_positions(api):
    c, _ = api
    rule = "报销金额超过 980 元时需经理审批，否则无需经理审批"
    old = "旧版允许直接报销"
    raw = f"{old}。 本期要求：{rule}。例子：{OTHER}。暂不纳入本次验收：{ACTIVE}。"
    groups = analyze(raw)[0]
    assert groups["context"] == [old, OTHER] and groups["excluded"] == [ACTIVE]
    assert groups["rules"] == [rule]
    assert review_source(raw).eligible == [rule]
    assert not quote_preserves_scope(raw, ACTIVE) and not quote_preserves_scope(raw, OTHER)
    assert all(raw[pos:pos+len(line)] == line for _, line, pos in scoped_lines(raw))
    rows = preview(c, raw, project_id=11)["action_preview"]["rows"]
    assert len(rows) == 3 and all(r["basis"] == rule and r["line"] == 1 for r in rows)
    _, points, cases = prepare(api, raw)
    assert len(points) == 1 and len(cases) == 3


def test_in_text_section_marker_cannot_reopen_a_block_or_a_quoted_example():
    for raw in [f"## 排除范围\n外部版本。验收条件：{ACTIVE}。",
                f"例子：旧版规则。本期要求：{ACTIVE}。",
                f"页面展示“未设置。例子：{ACTIVE}。”", f"页面展示“未设置。{ACTIVE}。”"]:
        assert not quote_preserves_scope(raw, ACTIVE)
        assert ACTIVE not in review_source(raw).eligible
    rule = "试点期间申请人须在 2 小时内确认"
    assert rule in review_source(rule + "。").eligible


@pytest.mark.parametrize("heading", [
    "以下能力不在本期范围内：\n", "本次明确排除以下功能：", "本期不做：",
    "下列功能不纳入本次验收范围:\r\n", "以下内容不在本次迭代范围：  ",
    "本期排除下列需求：\n\n", "本版本暂不包括以下事项：\n",
    "【以下能力不在本期范围内】", "以下功能不属于本期范围：\n",
    "此次不含以下功能：", "本次不涉及：\n", "",
])
def test_exclusion_and_following_obligation_agree_through_export(api, heading, tmp_path, monkeypatch):
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "local")
    c, sessions = api
    raw = f"{heading}{OLD}。\r\n \r\n{ACTIVE}。"
    quoted = [ACTIVE] if heading else [OLD, ACTIVE]
    actual = preview(c, raw, project_id=11)
    assert actual["analysis"]["rules"] == quoted
    if heading:
        assert actual["analysis"]["excluded"] == [OLD]
        assert OLD not in str(actual["sheet"])
    report = review_source(raw)
    assert report.eligible == quoted and not report.pending and not report.conflicts
    assert quote_preserves_scope(raw, OLD) == (not heading)
    assert quote_preserves_scope(raw, ACTIVE)
    plan = actual["action_preview"]
    assert plan["eligible"] == len(quoted) and not plan["pending"]
    assert all(r["basis"] in quoted for r in plan["rows"])
    rid, pids, cids = prepare(api, raw)
    assert len(pids) == len(quoted) and cids
    approve_all(c, pids, cids)
    state = progress(c, rid, collect=True)
    assert state["source_coverage"]["eligible"] == state["source_coverage"]["covered"] == len(quoted)
    assert {r["origin"]["id"] for r in state["bundle"]["items"]} == set(cids)
    with sessions() as db:
        assert [r.description for r in db.query(BusinessRule).order_by(BusinessRule.id)] == quoted
        assert {r.expected_result for r in db.query(TestCase)} == set(quoted)
        assert not db.query(Execution).count()
    assert exported(c, project_id=11, requirement_id=rid)[0] == {f"TC-{n}" for n in cids}


@pytest.mark.parametrize("block", [
    "本期不做：\n1. {a}。\n\n2. {b}。\n\n{c}。",
    "以下能力不在本期范围内：\n\n- {a}。\n- {b}。\n\n{c}。",
    "本次明确排除以下功能：\n{a}。\n{b}。\n验收条件：\n{c}。",
    "**下列需求不在本期范围**：{a}；\n{b}。\n\n{c}。",
    "以下功能不在本期范围内：{a}；\r\n{b}。\r\n本次要求：{c}。",
    "本期明确排除以下事项：1. {a}。\n2. {b}。\n\n{c}。",
    "本期暂不支持以下能力：\n{a}。\n{b}。\n本期验收要求：{c}。",
    "## 以下功能不在本次范围\n\n{a}。\n\n{b}。\n## 本期需求\n{c}。",
    "### 本次明确排除以下功能\n{a}。\n#### 目标\n{b}。\n### 支付模块\n{c}。",
    "3.2 下列事项不在本次范围：\n{a}。\n\n{b}。\n3.3 订单管理\n{c}。",
    "**本次明确排除以下功能：**\n{a}。\n{b}。\n\n{c}。",
])
def test_section_depth_lists_and_paragraph_boundaries(block):
    raw = block.format(a=OLD, b=OTHER, c=ACTIVE)
    assert review_source(raw).eligible == [ACTIVE]
    assert all(raw[pos:pos + len(line)] == line for _, line, pos in scoped_lines(raw))
    for line in (OLD, OTHER):
        assert not quote_preserves_scope(raw, line)
        assert any(line in r for r in analyze(raw)[0]["excluded"])
    assert quote_preserves_scope(raw, ACTIVE)


@pytest.mark.parametrize("raw", [
    "本期不包含退款申请时，订单必须禁止发货",
    "不在本期范围内的账户不得提交申请",
    "若报表不在本次范围内，必须禁止导出",
    "若订单不含以下商品，必须禁止提交",
    "本期不做资金划拨，结算报表必须保留五年",
    "申请被明确排除时必须通知申请人",
    "本次明确排除以下功能的用户不得下单",
])
def test_keep_real_negative_and_conditional_rules(raw):
    assert review_source(raw).eligible == [raw]
    assert quote_preserves_scope(raw, raw)
    assert not analyze(raw)[0].get("excluded")


def test_inline_scope_with_no_continuation_leaves_the_next_requirement_unrestricted():
    raw = f"本期不做：{OLD}。\n{ACTIVE}。"
    assert review_source(raw).eligible == [ACTIVE]
    assert not quote_preserves_scope(raw, OLD)


@pytest.mark.parametrize("prefix", ["以下能力不在本期范围内：\n", "本次明确排除以下功能："])
def test_even_a_literal_extracted_claim_cannot_detach_exclusion(prefix, monkeypatch):
    raw = f"{prefix}{OLD}。\n\n{ACTIVE}。"
    db, _, req, stats = capture(monkeypatch, raw, OLD)
    try:
        assert stats["needs_review"] == 1 and req.review_status == "needs_review"
        assert any(w["kind"] == "source_intent" for w in stats["quality_warnings"])
    finally:
        db.close()


def test_other_paragraph_in_same_document_is_a_real_claim(monkeypatch):
    raw = f"以下事项不纳入本次验收范围：\n{OLD}。\n\n{ACTIVE}。"
    db, _, req, stats = capture(monkeypatch, raw, ACTIVE)
    try:
        assert not stats["needs_review"] and req.review_status == "draft"
    finally:
        db.close()


def test_document_scope_preserves_offsets_when_chunks_normalize_whitespace():
    raw = f"  {ACTIVE}。\r\n\r\n示例：  {OTHER}。\n本次不做以下功能：\n\t{OLD}。\n\n{ACTIVE}。"
    blocked = document_guard("text", raw)
    assert blocked(OLD.replace(" ", "\t ")) and blocked(OTHER)
    assert blocked("功能： " + OLD) and blocked(OLD + "。 " + ACTIVE)
    assert blocked(OTHER + "。 本次不做")
    assert not blocked(ACTIVE)
    assert document_guard("markdown", raw + "\n示例：" + ACTIVE)(ACTIVE)
    assert document_guard("html", raw) is None


def test_old_approved_assets_remain_locked_but_exclusions_cannot_ship(api, tmp_path, monkeypatch):
    c, sessions = api
    monkeypatch.setattr(exporter, "STORAGE_ROOT", tmp_path / "local")
    raw = f"以下能力不在本期范围内：\n{OLD}。\n\n{ACTIVE}。"
    with monkeypatch.context() as old:
        # 同时还原两处读原文的旧行为。旧标题表不认识这个排除标题。
        old.setattr(source_scope, "_HEADING", re.compile(r"(?!)"))
        rid, pids, cids = prepare(api, raw)
        assert len(pids) == 2 and cids
        approve_all(c, pids, cids)
        assert len(exported(c, project_id=11, requirement_id=rid)[0]) == len(cids)

    with sessions() as db:
        keep = [r.id for r in db.query(TestCase).filter_by(expected_result=ACTIVE)]
        blocked = [r.id for r in db.query(TestCase).filter_by(expected_result=OLD)]
        assert keep and blocked
    assert progress(c, rid)["source_coverage"]["eligible"] == 1
    assert exported(c, project_id=11, requirement_id=rid)[0] == {f"TC-{i}" for i in keep}
    assert all(read(c, f"testcases/{i}").get("approval_blocker") for i in blocked)
    generate(c, rid)
    with sessions() as db:
        assert db.query(TestCaseVersion).count() == db.query(TestCase).count() == len(cids)
        assert all(p.locked and p.review_status == "approved" for p in db.query(TestPoint))
        assert all(r.locked and r.status == "approved" and r.version == 1 for r in db.query(TestCase))
        assert not db.query(Execution).count()
