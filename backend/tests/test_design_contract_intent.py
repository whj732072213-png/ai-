"""文档用途、明确动作、显式参数名和未给出的验收清单需分别处理。"""
import pytest

from app.requirement.preparation import analyze, preview_text
from app.requirement.preparation_rules import review_source, supported_quotes
from app.requirement.semantic_review import assess_expectation, classify_clauses, needs_clarification, quote_preserves_scope
from tests.test_design_guidance import prepare
from tests.test_preparation import api

LABEL = "产品页面须标注“输出由 AI 生成，仅供参考”"
RISK = "生成模型存在内容失真风险，报告可能遗漏输入细节"
INTRO = "本文档描述结算模块二期的产品需求，用于统一产研与验收方对业务范围的理解，并作为测试设计与发布的共同依据"
ABOUT = "本模块输入清晰，同时包含正常流程与多类异常分支，可作为自动化平台的被测对象，用于验证用例设计与接口自动化能力"
REFERENCE = "功能验收以本文第 2 章和第 3 章为比对基准，下列各项必须全部通过方可进入发布流程"
FIELDS = "创建订阅接口接收客户号、订阅编码、来源、批次标识、是否使用折扣五个参数"
REFUSAL = "内容违规时触发 422 拦截，返回文案与表 3 一致，且不泄露命中的具体内容"
SURFACE = "结果区在成功时展示报告正文，简短模式下整段显示，清单模式下按条显示；失败时在结果区原位展示对应提示语，不弹窗打断操作"
NO_RETRY = "输入校验失败、权限审核不通过均不重试"
MASKED = "命中审核策略时不生成报告，统一返回固定提示“内容不符合约定”，不返回命中的具体词句和原文片段"
CHECKOUT = "3. 支付中心向渠道发起下单（预支付），获取渠道凭证，支付单状态置为支付中，返回前端唤起渠道收银界面"
CALLBACK = "7. 用户在渠道完成付款，渠道返回支付结果并异步回调平台；平台验签、去重、校验金额后更新支付单与订单状态"
AGGREGATE = "订单的支付状态以支付单状态聚合计算：任一支付单成功则订单为已支付；全部支付单关闭且无成功记录则订单回到待支付或已关闭；存在退款成功记录时，订单附加退款状态标识，与实际支付状态分离存储"
CLOCK = "订单页展示订单剩余支付时间，精确到秒，格式为“剩余支付时间 09:58”"


@pytest.mark.parametrize("text", [INTRO, ABOUT, INTRO.replace("本文档","本节")])
def test_document_purpose_does_not_prove_any_product_action(text):
    groups,conflicts=analyze(text+"。")
    assert groups["context"]==[text] and not groups["rules"] and not groups["unclear"] and not conflicts
    assert not assess_expectation(text,text,text)["eligible"]
    assert not supported_quotes(text)


def test_acceptance_that_only_refers_to_another_list_needs_the_list():
    result=review_source(REFERENCE)
    assert not result.eligible and result.pending==[REFERENCE]
    assert not assess_expectation(REFERENCE,REFERENCE,REFERENCE)["eligible"]
    questions=preview_text(REFERENCE,False)["sheet"]["questions"]
    assert any("清单" in row["question"] or "引用" in row["question"] for row in questions)


@pytest.mark.parametrize("joiner", ["，",", ","；"])
@pytest.mark.parametrize("duty", [LABEL,"结果页必须显示“结果仅供演练”"])
def test_risk_preface_is_not_the_display_obligation(joiner,duty):
    raw=RISK+joiner+duty
    groups,_=analyze(raw)
    assert groups["context"]==[RISK] and not groups["unclear"]
    assert supported_quotes(raw)==[duty]
    labels=classify_clauses(raw)
    assert all(raw[x["start"]:x["end"]]==x["quote"] for x in labels)
    assert [x["quote"] for x in labels if x["kind"]=="target"] == [duty]


@pytest.mark.parametrize("raw", [
    "仅当报告可能遗漏细节时，"+LABEL,"只有存在失真风险，"+LABEL,
    "旧版存在误导风险，"+LABEL,"示例："+RISK+"，"+LABEL,"当存在误导风险时，"+LABEL,
    "若提示缺失存在合规风险，"+LABEL,"报告存在偏差风险，建议"+LABEL,
    RISK+"，下期"+LABEL,"非目标："+RISK+"，"+LABEL,
])
def test_a_condition_example_or_old_requirement_must_not_be_cut_off(raw):
    assert LABEL not in supported_quotes(raw)
    assert not any(x["quote"]==LABEL and x["kind"]=="target" for x in classify_clauses(raw))


@pytest.mark.parametrize("raw", [
    FIELDS, FIELDS.replace("五个","5个"),
    "查询库存接口接收仓库标识、是否包含已占用量、日期三个参数",
    "登记表单包含姓名、是否开启提醒两个字段",
    "预约请求包含日期、时间、是否允许候补三项参数",
    "登记接口接收姓名、证件类型、是否启用回执3个参数",
])
def test_boolean_names_in_a_complete_schema_are_not_questions(raw):
    assert supported_quotes(raw + "。") == [raw]
    assert not needs_clarification(raw) and assess_expectation(raw,raw,raw)["eligible"]
    assert classify_clauses(raw)==[{"start":0,"end":len(raw),"kind":"target","quote":raw}]


@pytest.mark.parametrize("raw", [
    FIELDS.replace("五个","六个"),FIELDS.replace("是否使用折扣","是否使用折扣还有待确认"),FIELDS+"？",
    FIELDS.replace("订阅编码","客户号"), FIELDS.replace("接口接收","接口是否接收"),
    FIELDS.replace("是否使用折扣","是否必填"),FIELDS.replace("是否使用折扣","需确认是否使用折扣"),
    "接口接收标识、金额，是否需要使用折扣？", "登记表单包含姓名、是否开启提醒两个字段吗",
    "计划新增"+FIELDS, "示例："+FIELDS, FIELDS+"，是否还有其他字段？",
])
def test_uncertain_or_inconsistent_schema_cannot_be_marked_as_a_complete_target(raw):
    assert not supported_quotes(raw)


@pytest.mark.parametrize("raw", [
    SURFACE, NO_RETRY, "参数校验失败、安全审核不通过均不重试", "服务校验失败时不重试",
    MASKED, REFUSAL, CHECKOUT, CALLBACK, AGGREGATE, CLOCK,
])
def test_complete_checked_behaviour_is_not_dropped_by_naive_keyword_matching(raw):
    result = review_source(raw+"。")
    assert result.eligible == [raw] and not result.pending and not result.conflicts
    assert assess_expectation(raw,raw,raw)["eligible"]


@pytest.mark.parametrize("raw", [
    "修改拦截提示文案为“返回 403”","文案仅改名为“参数校验失败不重试”",
    "文案：存在退款成功记录时订单状态为已退款", "举例："+MASKED, "仅改按钮名为“自动发起全额退款”",
    "建议"+REFUSAL, "用户反馈"+SURFACE, "旧版"+CHECKOUT,"下期"+CALLBACK,"是否"+CLOCK+"？",
])
def test_labels_and_future_mentions_never_authorize_implementation(raw):
    assert not supported_quotes(raw)


@pytest.mark.parametrize("raw", [FIELDS, REFUSAL, MASKED, NO_RETRY, RISK+"，"+LABEL, CALLBACK, AGGREGATE])
def test_eligible_sources_can_generate_locally_with_the_literal_quote(api,raw):
    result=review_source(raw)
    assert result.eligible==([LABEL] if raw.endswith(LABEL) else [raw])
    _,points,cases=prepare(api,raw)
    assert len(points)==1 and cases


@pytest.mark.parametrize("count", ["15","55","05","零五","二十五","十五","２５","两五"])
def test_mismatched_count_is_not_a_suffix_on_the_final_field(count):
    raw=FIELDS.replace("五个",count+"个")
    assert not supported_quotes(raw) and not assess_expectation(raw,raw,raw)["eligible"]


@pytest.mark.parametrize("question", ["是否还有其他字段？","是否还需其他参数？","是否遗漏必填字段？","是否包含额外选项？"])
@pytest.mark.parametrize("joiner", ["，","。","。\n"])
def test_inventory_question_applies_to_the_preceding_count(joiner,question):
    raw=FIELDS+joiner+question
    assert not supported_quotes(raw)
    assert not quote_preserves_scope(raw,FIELDS)


def test_unrelated_schema_questions_do_not_hide_the_confirmed_count():
    assert supported_quotes(FIELDS+"。其中优惠字段是否必填？")==[FIELDS]
    assert supported_quotes("提交后需要业务主管审批。是否还有其他字段？")==["提交后需要业务主管审批"]
