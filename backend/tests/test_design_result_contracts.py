"""用合成事实和独立观察记录验证内容、展示和失败收尾。"""
import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import supported_quotes
from tests.test_design_condition_matrix import matrix
from tests.test_design_contract_intent import LABEL, MASKED, NO_RETRY, REFUSAL, SURFACE
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

SUMMARY = "提供文本摘要能力：接收用户输入的原始文本，由大模型自动生成精简摘要，保留原文核心信息，支持两种摘要模式，满足快速预览与要点提取两类使用场景"
POINTS = "要点模式输出时，每条要点单独成行并以序号标注，序号格式统一，不输出与原文无关的分点"


@pytest.mark.parametrize("surface,verb,label", [
    ("产品页面","标注","摘要由 AI 生成，仅供参考"),("列表页","展示","信息仅供演练"),
    ("结果页","显示","本次内容供核对"),("客户端","注明","AI 内容  未经确认"),
])
def test_labeled_string_keeps_spaces_and_only_checks_the_given_surface(surface,verb,label):
    raw=f"{surface}须{verb}“{label}”"
    row, = matrix(raw)
    assert row.data["原文提示"]==label and label in row.outcome
    assert surface in str(row.steps) and "逐字" in str(row.steps)
    assert "弹窗" not in row.outcome and "颜色" not in row.outcome


@pytest.mark.parametrize("body,short,points", [("摘要","短","要点"), ("报告","简短","清单")])
def test_mode_and_failure_controls_are_three_distinct_actions(body,short,points):
    raw=SURFACE.replace("报告",body).replace("简短",short).replace("清单",points)
    rows=matrix(raw)
    assert len(rows)==3
    a,b,c=rows
    assert short+"模式" in str(a.steps) and "整段" in a.outcome
    assert points+"模式" in str(b.steps) and "按条" in b.outcome
    assert a.data["返回正文"]!=b.data["返回正文"] and len(b.data["返回正文"])>=2
    assert c.kind=="negative" and "原位" in c.outcome and "不弹窗" in c.outcome
    assert all(body in str(r.steps) for r in (a,b))
    assert "具体" in c.question and "重试" not in c.outcome


def test_summary_input_has_a_checkable_fact_table_without_claiming_identical_wording():
    rows = matrix(SUMMARY)
    assert len(rows)>=2
    a,b=rows[:2]
    assert "两种" in str(a.steps) and "原文" in str(a.steps)
    facts=b.data["核对事实"]
    assert len(facts)>=3 and all(value and value in b.data["原文"] for value in facts.values())
    assert "核对" in str(b.steps) and "来源" in str(b.steps)
    assert "逐字相同" not in b.outcome and not any("%" in r.outcome for r in rows)
    assert all("短模式" not in str(r) for r in rows)


def test_numbered_output_is_checked_for_form_and_grounded_content():
    style,content=matrix(POINTS)
    assert "序号" in style.outcome and "成行" in style.outcome and "三条" in str(style.steps)
    assert "连续" not in style.outcome and "从 1" not in style.outcome
    assert "原文" in content.data and "逐" in str(content.steps)
    assert "无关" in content.outcome and "相同" not in content.outcome


@pytest.mark.parametrize("msg", ["内容不符合约定", "资料无法生成，请核对", "请检查  输入"])
def test_failure_does_not_leak_test_markers_or_lose_the_exact_hint(msg):
    raw=MASKED.replace("内容不符合约定",msg)
    a,b,c=matrix(raw)
    assert "不生成" in a.outcome and "报告" in a.outcome
    assert msg in b.outcome and "逐字" in str(b.steps)
    assert "原文" in c.outcome and "词句" in c.outcome and "类型" not in c.outcome
    assert {"演练原文","命中词标记"}<=set(c.data)
    assert c.data["命中词标记"] in c.data["演练原文"] and "模拟" in c.setup
    assert all("真实违规" not in r.data for r in (a,b,c))


def test_non_retry_is_counted_per_reason_and_keeps_first_attempt_separate():
    raw="参数校验失败、安全审核不通过、渠道拒绝均不重试"
    rows=matrix(raw)
    assert len(rows)==3 and len({r.data["失败原因"] for r in rows})==3
    for r in rows:
        assert r.data["失败原因"] in str(r.steps) and r.data["重试次数"]==0
        assert "首次" in str(r.steps) and "日志" in str(r.steps)
        assert "重试" in r.outcome and "0" in r.outcome and "总调用" not in r.outcome
        assert "秒" not in r.outcome


@pytest.mark.parametrize("status,table", [(403,6),(422,3),(451,11)])
def test_reference_without_copy_requires_the_exact_table_before_judgement(status,table):
    raw=REFUSAL.replace("422",str(status)).replace("表 3","表 "+str(table))
    rows=matrix(raw)
    assert len(rows)==3
    assert any(r.data.get("响应码")==status and str(status) in r.outcome for r in rows)
    assert any("命中" in r.outcome and "不泄露" in r.outcome and "标记" in str(r.data) for r in rows)
    question=next(r for r in rows if r.exploratory)
    assert f"表{table}" in question.question.replace(" ","") and "文案" in question.question
    assert not question.outcome
    assert all("无法生成摘要" not in str(r) for r in rows)


@pytest.mark.parametrize("raw", [
    LABEL,SURFACE,NO_RETRY,MASKED,REFUSAL,SUMMARY,POINTS,
])
def test_result_contracts_go_through_human_review_and_dry_collection(api,raw):
    rows = matrix(raw)
    assert supported_quotes(raw)==[raw]
    for r in rows:
        if not r.exploratory:
            assert not _validate_case(FunctionalCase(**r.case(raw,raw)),verified_quote=raw)
    c,sessions=api
    rid,points,cases=prepare(api,raw)
    assert len(points)==1 and len(cases)==len(rows)
    with sessions() as db:
        assert not db.query(Execution).count()
        assert all(case.status=="needs_review" and case.expected_result==raw for case in db.query(TestCase))
    approve_all(c,points,cases)
    proof=progress(c,rid,collect=True)["source_coverage"]["checks"]
    assert proof["covered"]==proof["planned"]==sum(not r.exploratory for r in rows)
    assert proof["exploratory_reviewed"]==sum(r.exploratory for r in rows)
    assert proof["unmapped"]==0


@pytest.mark.parametrize("raw", [
    "示例："+LABEL, "暂不要求"+LABEL,"产品页面无需标注“内容供参考”", "仅当申请失败时"+LABEL,
    "不建议"+NO_RETRY,"并非"+NO_RETRY, NO_RETRY.replace("不重试","重试一次"),"可能"+NO_RETRY,
    REFUSAL.replace("不泄露","泄露"), REFUSAL.replace("拦截","放行"), "旧系统"+SURFACE, "尚未明确"+SURFACE,
    MASKED.replace("不生成","仍生成"), MASKED.replace("不返回","可以返回"),
    SUMMARY.replace("两种","三种"), SUMMARY.replace("保留","不保留"),
    POINTS.replace("不输出","允许输出"), POINTS.replace("统一","不统一"),
])
def test_action_contract_requires_the_whole_polarity(raw):
    assert not structured_plan(raw).items


@pytest.mark.parametrize("prefix", [
    "不限制", "不再要求", "无需", "并不是", "暂时不要求", "未确认", "尚未确定", "并非", "不确定",
])
@pytest.mark.parametrize("raw", ["参数校验失败时不重试",REFUSAL])
def test_reversed_or_unsettled_predicate_never_implies_a_firm_obligation(prefix,raw):
    assert not structured_plan(prefix+raw).items
    assert not supported_quotes(prefix+raw)


@pytest.mark.parametrize("raw", [
    "参数校验失败不重试","支付失败、安全审核未通过均不重试", "提交超时时不重试", "人脸验证不通过时不重试",
    "服务拒绝后不得重试", "请求校验失败、参数校验失败均禁止重试",
])
def test_a_negative_event_can_still_have_a_clear_no_retry_rule(raw):
    assert supported_quotes(raw)==[raw] and matrix(raw)
