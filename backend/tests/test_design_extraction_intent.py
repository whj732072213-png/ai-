"""即使模型标注 explicit 并逐字引用，也需检查来源是本期目标还是现状、例外或未决问题。"""
import pytest

from app.ingest.service import ingest_document
from app.models import BusinessRule, Clarification, Evidence, Requirement, TestPoint
from app.requirement.extractor import RequirementExtractionResult
from app.requirement.preparation_rules import review_source
from app.requirement.service import analyze_document
from app.testpoint.requirement_rules import regenerate_for_requirement
from tests.test_requirement_analysis import _session


def capture(monkeypatch, text, quote, summary=None, rule=None):
    db = _session()
    doc, _ = ingest_document(db, "验收材料.md", text)
    claim = dict(title="待核对的独立需求", description=summary or quote, priority="P1",
                 reasoning_type="explicit", confidence=.99, evidence=[dict(quote=quote)], rules=[
                     dict(name="业务条件", description=rule or summary or quote, is_explicit=True,
                          needs_confirmation=False, evidence=[dict(quote=quote)])])
    def answer(chunk, **kwargs):
        return RequirementExtractionResult.model_validate(dict(requirements=[claim] if quote in chunk.text else []))
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", answer)
    stats = analyze_document(db, doc)
    assert stats["requirements_inserted"] == 1 and not stats["errors"], stats
    row = db.query(Requirement).one()
    assert db.query(Evidence).filter_by(target_type="requirement").one().quote == quote
    assert db.query(Evidence).filter_by(target_type="business_rule").one().quote == quote
    assert db.query(BusinessRule).one().description == (rule or summary or quote)
    return db, doc, row, stats


@pytest.mark.parametrize("text,quote", [
    ("渠道期票兑换后未核销，平台仍允许退款，存在资金风险。","渠道期票兑换后未核销，平台仍允许退款，存在资金风险"),
    ("过去员工可以修改审批结论。","过去员工可以修改审批结论"),
    ("# 需求背景\n\n用户可以直接下载工资表。","用户可以直接下载工资表"),
    ("## 本期不做\n\n用户可以直接下载工资表。","用户可以直接下载工资表"),
    ("示例：用户可以直接下载工资表。","用户可以直接下载工资表"),
    ("# 本次不包含\n\n员工可以导出全部报表。","员工可以导出全部报表"),
    ("建议允许员工撤回申请。","建议允许员工撤回申请"),
    ("是否允许员工撤回申请？","是否允许员工撤回申请"),
    ("若由主管授权，员工可导出明细。","员工可导出明细"),
    ("每人每天最多提交两次申请。已撤回的申请不计入次数。","每人每天最多提交两次申请"),
    ("禁止用户下载报价。","用户下载报价"),
])
def test_background_or_detached_evidence_cannot_drive_generation(monkeypatch, text, quote):
    db, doc, req, stats = capture(monkeypatch, text, quote)
    assert req.review_status == "needs_review" and req.reasoning_type == "explicit"
    assert stats["needs_review"] == 1
    question = db.query(Clarification).one().question
    assert "原文" in question and question in req.clarifications
    assert any(w["kind"] == "source_intent" and w["requirement_id"] == req.id for w in stats["quality_warnings"])
    result = regenerate_for_requirement(db, req.id, use_llm=False)
    assert not result["inserted"] and not db.query(TestPoint).count()
    again = analyze_document(db, doc)
    assert db.query(Clarification).count() == 1 and not again["clarifications"]
    db.close()


@pytest.mark.parametrize("quote,summary,rule", [
    ("用户不得下载报价","用户可下载报价",None),
    ("申请额度不能低于10元","申请额度低于10元",None),
    ("每小时自动同步一次","每小时自动同步一次","每天自动同步一次"),
    ("单笔退款金额不超过200元","退款时限制单笔金额","单笔退款金额低于200元"),
    ("仓库确认发货后，系统将订单状态置为已发货","仓库确认发货后，系统将订单状态置为未发货",None),
])
def test_exact_evidence_does_not_excuse_a_reversed_extraction(monkeypatch, quote, summary, rule):
    db, doc, req, stats = capture(monkeypatch, quote + "。",quote,summary,rule)
    assert req.review_status == "needs_review"
    assert "不一致" in db.query(Clarification).one().question
    assert any(w["kind"]=="source_intent" for w in stats["quality_warnings"])
    db.close()


@pytest.mark.parametrize("raw,quote,summary", [
    ("# 验收条件\n\n用户不得下载报价。","用户不得下载报价","用户不能下载报价"),
    ("# 目标\n\n用户可以直接下载工资表。", "用户可以直接下载工资表",None),
    ("审批通过后才能创建员工账号。","审批通过后才能创建员工账号","未审批通过不得创建账号"),
    ("当前版本必须允许查询历史账单。","当前版本必须允许查询历史账单",None),
    ("系统进入待确认状态。","系统进入待确认状态",None),
    ("若由主管授权，员工可导出明细。","若由主管授权，员工可导出明细",None),
    ("当前仍允许手工改账。新规则：用户不得改账。","用户不得改账",None),
    ("单笔退款金额不得超过200元。","单笔退款金额不得超过200元","单笔退款金额小于等于200元"),
    ("今日提交的申请均由当前处理人复核。","今日提交的申请均由当前处理人复核",None),
])
def test_complete_rules_and_non_literal_equivalents_stay_reviewable_as_drafts(monkeypatch, raw, quote, summary):
    db, doc, req, stats = capture(monkeypatch,raw,quote,summary)
    assert req.review_status == "draft" and not db.query(Clarification).count()
    assert not any(w["kind"]=="source_intent" for w in stats["quality_warnings"])
    db.close()


def test_protected_analysis_is_never_reclassified_or_overwritten(monkeypatch):
    quote = "原来用户可直接下载工资表"
    db, doc, req, _ = capture(monkeypatch,quote+"。",quote)
    req.review_status = "approved"
    req.locked = True
    req.description = "已由项目人员核对并保留"
    db.commit()
    evidence_ids = [e.id for e in db.query(Evidence)]
    questions = db.query(Clarification).count()
    stats = analyze_document(db,doc)
    assert stats["skipped_protected"] == 1 and db.query(Clarification).count() == questions
    assert req.description == "已由项目人员核对并保留" and req.review_status == "approved"
    assert evidence_ids == [e.id for e in db.query(Evidence)]
    db.close()


@pytest.mark.parametrize("heading", [
    "本次不包含", "不在本次范围", "不在本期范围内", "本期不涉及", "本次暂不实现",
    "范围外需求", "不纳入验收", "非本期需求", "本期排除项", "示例说明", "现行流程", "待定事项",
])
@pytest.mark.parametrize("format", ["## {title}\n{line}\n## 验收条件\n", "【{title}】{line}。\n", "{title}：{line}。\n"])
def test_ordinary_out_of_scope_headings_also_work_when_pasted(heading,format):
    source = format.format(title=heading,line="员工可以导出所有工资表") + "员工可查看本人工资条。"
    report = review_source(source)
    assert report.eligible == ["员工可查看本人工资条"]
    if heading == "待定事项":
        assert report.pending
    else:
        assert not report.pending
