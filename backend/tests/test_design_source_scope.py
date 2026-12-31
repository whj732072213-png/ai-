"""124. 原文范围从粘贴、证据到测试点都不能丢失。"""
import pytest

from app.models import BusinessRule, Evidence, TestCase, TestPoint
from app.requirement.preparation import analyze
from app.requirement.preparation_rules import review_source, supported_quotes
from app.requirement.semantic_review import assess_expectation, classify_clauses, quote_preserves_scope
from tests.test_design_guidance import prepare
from tests.test_preparation import HR, api


@pytest.mark.parametrize("heading", [
    "2.3.2　本期不做", "### 2.1 业务背景", "【使用示例】", "## 示例", "反例：", "三、暂不实现", "**非目标**", "待澄清",
])
def test_document_section_cannot_be_reused_as_explicit_evidence(api, heading):
    old = "主管可查看全公司工资条"
    new = "普通员工仅可查看本人工资条"
    raw = f"{heading}\n{old}。\n### 3.1 验收条件\n{new}。"
    assert supported_quotes(raw) == [new]
    assert not quote_preserves_scope(raw, old)
    assert quote_preserves_scope(raw, new)
    _, ids, cases = prepare(api, raw)
    assert len(ids) == 1 and cases
    with api[1]() as db:
        assert db.query(BusinessRule).one().description == new
        assert db.query(TestPoint).one().expected_behavior == new
        assert all(c.expected_result == new for c in db.query(TestCase))


@pytest.mark.parametrize("lead", ["示例", "使用示例", "例如", "错误示范", "反例", "举例"])
def test_inline_example_is_not_a_rule_or_an_executable_expected_result(lead):
    example = f"{lead}：提交后必须审批"
    target = "普通员工仅可查看本人工资条"
    raw = example + "。\n" + target + "。"
    assert supported_quotes(raw) == [target]
    assert not quote_preserves_scope(raw, "提交后必须审批")
    assert not assess_expectation(example, example, example)["eligible"]
    assert "提交后必须审批" in str(analyze(raw)[0]["context"])


def test_section_ends_at_a_peer_heading_but_not_a_numbered_list_item():
    raw = ("2.3.2　本期不做\n1. 允许主管退货。\n2. 允许店长出款。\n"
           "2.4　交易管理\n店员不得跨店查看订单。")
    assert supported_quotes(raw) == ["店员不得跨店查看订单"]
    assert len(analyze(raw)[0]["excluded"]) == 2
    assert not quote_preserves_scope(raw, "允许店长出款")
    assert quote_preserves_scope(raw, "店员不得跨店查看订单")


@pytest.mark.parametrize("intro", ["如果是未支付订单，", "仅当订单未发货时，", "若库存充足，", "当申请已通过时："])
@pytest.mark.parametrize("gap", ["\n", "\r\n  "])
def test_wrapped_qualifier_is_verbatim_and_cannot_be_detached(api, intro, gap):
    body = "允许取消订单"
    quote = intro + gap + body
    raw = "验收条件：\n" + quote + "。"
    assert supported_quotes(raw) == [quote]
    assert not quote_preserves_scope(raw, body)
    assert not quote_preserves_scope(raw, intro)
    assert all(row["quote"] == quote[row["start"]:row["end"]] for row in classify_clauses(quote))
    _, pids, cids = prepare(api, raw)
    assert len(pids) == 1 and cids
    with api[1]() as db:
        assert db.query(TestPoint).one().expected_behavior == quote
        assert db.query(Evidence).filter_by(target_type="business_rule").one().quote == quote


@pytest.mark.parametrize("raw", [
    "如果是未支付订单，\n是否允许取消订单？",
    "仅当经理批准时，\n建议允许退款。",
    "如果是未支付订单，\n\n允许取消订单。",
    "审批通过后不得修改申请。是否对管理员也适用？",
    "所有提交后不得修改的申请。\n例外是否适用？",
    "若账户尚未激活，\n【待确认】\n允许转账。",
    "若库存已满，",
    "如果已经付款，\n允许撤销订单，但特殊订单是否适用？",
])
def test_incomplete_scope_cannot_become_an_unqualified_rule(raw):
    assert not supported_quotes(raw)


@pytest.mark.parametrize("raw", [
    "请假审批通过后立即扣减额度；审批被驳回或申请人撤回时，额度实时退回",
    "申请通过后扣减余额；审核被驳回时，余额退回",
    "薪酬核算任务中断后可从断点续跑，不产生重复计算",
    "调薪生效后，历史薪资记录保留，查询时按时间点返回当时的薪资标准",
    "薪资标准变更不影响已核算完成的历史月份数据",
    "生效日期可以是当天或未来日期，不允许早于当天；若业务确实需要追溯调整，须由系统管理员在审计留痕状态下执行，并强制填写调整原因",
    "申请提交后进入待确认状态，申请人可主动撤回",
    "付款后进入待确认状态",
])
def test_explicit_outputs_reach_testpoints_without_paraphrasing(api, raw):
    assert supported_quotes(raw + "。") == [raw]
    _, ids, cases = prepare(api, raw + "。")
    assert len(ids) == 1 and cases
    with api[1]() as db:
        assert all(c.expected_result == raw for c in db.query(TestCase))


@pytest.mark.parametrize("raw", [
    "方案待确认，员工可撤回申请。", "进入待确认状态后是否可撤回？",
    "建议进入待确认状态。", "目前申请提交后进入待确认状态。", "计划进入待确认状态。",
    "未来支持调薪生效后保留历史薪资记录。", "旧版申请通过后立即扣减额度。",
    "历史上审批通过后立即扣减额度。", "未明确历史薪资记录是否保留。",
    "生效日期可以是未来日期，未来考虑支持追溯调整。",
    "目前薪酬核算任务中断后可从断点续跑，不产生重复计算。",
])
def test_observable_words_do_not_bypass_uncertainty(raw):
    assert raw.rstrip("。") not in supported_quotes(raw)


def test_unrelated_open_question_and_old_policy_do_not_erase_a_confirmed_outcome():
    review = review_source("每笔最多报销 300 元，超出部分如何处理？")
    assert review.eligible == ["每笔最多报销 300 元"] and review.pending == ["超出部分如何处理？"]
    old = "旧版必须主管审批，新规则：提交后无需主管审批。"
    assert len(supported_quotes(old)) == 1 and supported_quotes(old)[0].endswith("提交后无需主管审批")
    assert "旧版" not in supported_quotes(old)[0]
    assert not quote_preserves_scope("审批通过后不得修改申请。是否对管理员也适用？", "审批通过后不得修改申请")


REMOVE = "撤销前必须完成两件事：该单元下无在职员工；该单元下无未办结的审批单据。任一条件不满足时，系统阻断撤销并列出阻塞明细"


@pytest.mark.parametrize("quote", [HR.rstrip("。"), REMOVE, REMOVE.replace("撤销", "注销")])
def test_counted_prerequisites_keep_consequence_and_position_even_mid_document(api, quote):
    raw = "【背景】\n原本可以忽略限制。\n【验收条件】\n" + quote + "。"
    assert supported_quotes(raw) == [quote]
    assert not quote_preserves_scope(raw, quote.split("。")[0])
    assert not quote_preserves_scope(raw, quote.split("。")[1])
    _, ids, cases = prepare(api, raw)
    assert len(ids) == 1 and cases


@pytest.mark.parametrize("text", [
    REMOVE.replace("两件", "三件"), REMOVE.replace("必须完成", "无需完成"),
    REMOVE.replace("无在职员工", "是否有在职员工"), "暂定" + REMOVE,
    HR.replace("证件号码未重复", "证件号码可能重复"),
    "批量上传必须满足三项条件：文件存在；映射存在。任一校验不通过则阻断上传。",
])
def test_bad_counts_unclear_preconditions_and_unbound_consequences_stay_unverified(text):
    assert not supported_quotes(text)


@pytest.mark.parametrize("text", [
    "旧系统允许跨部门查看工资条", "曾经允许提交申请", "预计进入待确认状态", "计划转为待确认状态",
    "未来考虑支持提现", "下期开放自动退款", "旧系统提交后进入待确认状态", "上个版本必须审批",
    "计划开放提交申请", "示例：员工必须转账", "反例：申请可以撤回",
])
def test_document_assessment_does_not_promote_obsolete_or_planned_rules(text):
    assert not supported_quotes(text)
    assert not assess_expectation(text, text, text)["eligible"]


@pytest.mark.parametrize("raw,partial", [
    ("2.1 业务背景\n## 示例\n旧系统允许下单。\n2.2 目标\n提交后必须审核。", "旧系统允许下单"),
    ("【示例】\n仅管理人员可核对业绩。\n【目标】\n每人只能提交一次。", "管理人员可核对业绩"),
    ("当申请单已完成时，\n不得删除申请单。", "不得删除申请单"),
    ("验收条件：若已完成付款，\n订单不得删除。", "订单不得删除"),
    ("示例：经销商得以退款。", "示例：经销商得以退款"),
    ("如果票据已核销，\n只允许查询票据。", "只允许查询票据。"),
])
def test_direct_document_recheck_also_blocks_detached_proofs(raw, partial):
    assert not quote_preserves_scope(raw, partial)


def test_positive_requirement_after_inline_context_is_not_hidden():
    old = "背景：过去允许导出客户清单。"
    new = "普通员工不得导出客户清单"
    text = old + "\n" + new + "。"
    assert supported_quotes(text) == [new]
    assert quote_preserves_scope(text, new)
    assert not quote_preserves_scope(text, "过去允许导出客户清单")


def test_short_example_heading_does_not_capture_a_decimal_or_time_as_a_peer_section():
    text = "2.3 现状\n0.5 天以上可以提交申请\n付款后允许退款。\n2.4 验收条件\n未付款时不得提交申请。"
    assert supported_quotes(text) == ["未付款时不得提交申请"]
