"""文本型输入和结果以独立比对为准。缺少表格、枚举和上限时不补造参数。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api

FLOW = "输入为原始文本与摘要模式，输出为摘要文本及元信息"
META = "元信息包含原文字数、摘要字数与模式标识，用于前端展示与结果校验"
TRUE = "生成规则：摘要须忠于原文，不得编造原文不存在的信息，不得加入主观评价或延伸观点；不得改变原文的立场、数量与时间等关键事实"
LANG = "摘要语言与原文主要语言保持一致"
MODE = "模式取值为 brief 与 point，二者互斥，必须且只能选择一种，未传时按 brief 处理"
VALIDATE = "提交时按表 4 规则逐项校验，任一规则不通过即终止处理并返回参数错误，不进入模型调用环节"
COUNT = "字数按字符数统计，中英文按字符计，空格与换行计入字符数"
METER = "幂等性方面，相同输入与相同模式多次调用，允许摘要表述存在合理浮动，不要求结果逐字一致；同一请求重复提交不应产生重复计费"
POST = "接口采用 POST 方式提交，请求体为 JSON 格式，字段说明见表 5"
SUCCESS = "生成成功时返回业务码 0，摘要内容、原文字数、摘要字数与模式标识置于 data 字段中"
ERR = "异常场景统一采用“业务码加提示语”的结构返回，错误码与提示语对照见表 6，提示语须与表中文案完全一致，便于前端与自动化断言"
BOTH = "功能层面，合法输入在两种模式下均能返回符合字数与条数要求的摘要，元信息中的字数统计与原文、摘要一致"
ALL = (FLOW,META,TRUE,LANG,MODE,VALIDATE,COUNT,METER,POST,SUCCESS,ERR,BOTH)


def items(raw):
    assert review_source(raw+"。").eligible==[raw]
    plan=structured_plan(raw,raw)
    assert plan.items and not plan.unmapped and any(x.outcome for x in plan.items)
    assert len(set(x.title for x in plan.items))==len(plan.items)
    for r in plan.items:
        assert r.data and r.basis in raw and "核对对象" not in r.data
        assert r.setup and len(r.steps)>=2 and (r.outcome or r.question) and r.outcome!=raw
        assert "隔离" in r.setup or "模拟" in r.setup
    return plan.items


def test_explicit_output_and_fields_are_independently_read_back():
    rows=items(FLOW)
    assert any("模式" in str(r.data) and "原" in str(r.data) and "元信息" in r.outcome for r in rows)
    rows=items(META)
    for name in ("原文字数","摘要字数","模式标识"):
        assert any(name in r.outcome and "回查" in "".join(r.steps) for r in rows)


def test_fact_check_includes_verifiable_denial_and_numbers_without_demanding_exact_rewording():
    rows=items(TRUE)
    assert len(rows)>=2
    for k in ("立场","数量","时间","编造","主观"):
        assert any(k in r.outcome for r in rows)
    assert any("未" in r.data["原文"] and "数量" in str(r.data) and "时间" in str(r.data) for r in rows)
    assert all("必须逐字" not in r.outcome for r in rows)
    langs=items(LANG)
    assert {"中文","英文"}<={r.data["主语言"] for r in langs}
    assert any(r.exploratory and "混合" in r.question for r in langs)


@pytest.mark.parametrize("a,b,default",[("brief","point","brief"),("Long","Short","Short"),
                                         ("basic_v2","rapid","basic_v2")])
def test_enum_missing_is_different_from_double_and_null(a,b,default):
    raw=f"模式取值为 {a} 与 {b}，二者互斥，必须且只能选择一种，未传时按 {default} 处理"
    rows=items(raw)
    for choice in (a,b):
        assert any(r.data["模式"]==choice and choice in r.outcome for r in rows)
    assert any(r.data["模式"]==[a,b] and "互斥" in r.outcome for r in rows)
    assert any(r.data["模式"]=="未传" and default in r.outcome for r in rows)
    assert any(r.data["模式"] is None and r.exploratory for r in rows)
    assert all("400" not in r.outcome and "500" not in r.outcome for r in rows)


@pytest.mark.parametrize("raw,table,words",[(VALIDATE,4,("参数错误","模型调用")),(POST,5,("POST","JSON")),
                                             (ERR,6,("业务码","提示语"))])
@pytest.mark.parametrize("idx",[3,12,86])
def test_reference_can_be_partial_but_no_literal_or_path_is_invented(raw,table,words,idx):
    rows=items(raw.replace(str(table),str(idx)))
    for word in words:
        assert any(word in r.outcome for r in rows)
    assert any(str(idx) in r.question and r.exploratory for r in rows)
    assert all(not any(w in r.outcome for w in ("400","404","500","200","/api/")) for r in rows)


def test_exact_language_count_including_trailing_break_leading_space_and_empty():
    rows=items(COUNT)
    samples={r.data["输入文本"]:r.data["字符数"] for r in rows if r.outcome}
    assert any(" " in k and "\n" in k and "中" in k and "A" in k for k in samples)
    assert any(k.endswith("\n") and k.startswith(" ") for k in samples)
    assert all(len(k)==v and str(v) in str(rows) for k,v in samples.items())
    assert any(r.exploratory and "换行" in r.question for r in rows)
    assert not any("不可提交" in r.outcome for r in rows)


def test_rewording_and_billing_take_different_keys():
    rows=items(METER)
    billing=[r for r in rows if "重复计费" in r.outcome]
    assert len(billing)>=2 and any("同时" in "".join(r.steps) for r in billing)
    for r in billing:
        assert "同一请求" in str(r.data) and "账" in "".join(r.steps)
        assert not any(word in r.outcome for word in ("必须扣费","一定免费","必须相同"))
    assert any("合理浮动" in r.question and "逐字" in r.outcome for r in rows)


@pytest.mark.parametrize("code,path",[(0,"data"),(200,"payload"),(1,"result")])
def test_success_envelope_scope_case_and_code(code,path):
    raw=SUCCESS.replace(" 0，",f" {code}，").replace("data",path)
    assert f"业务码 {code}，" in raw
    rows=items(raw)
    assert all(r.data["业务码"]==code and path in r.outcome for r in rows)
    for word in ("摘要内容","原文字数","摘要字数","模式标识"):
        assert any(word in r.outcome for r in rows)
    assert any("顶层" in "".join(r.steps) for r in rows)
    assert all("HTTP" not in r.outcome for r in rows)


def test_two_mode_assertions_and_unspecified_limits_stay_distinct():
    rows=items(BOTH)
    assert len({r.data["模式"] for r in rows if r.outcome})>=2
    assert all("字数" in r.outcome for r in rows if r.outcome)
    assert any("字数" in r.question and "条数" in r.question for r in rows)
    assert not any(word in r.outcome for word in ("5000","brief","point") for r in rows)


@pytest.mark.parametrize("raw",ALL)
def test_review_case_coverage_and_collect_use_same_source_with_no_live_request(api,raw):
    c,sessions=api
    rid,points,ids=prepare(api,raw+"。")
    assert len(points)==1 and len(ids)==len(items(raw))
    with sessions() as db:
        assert not db.query(Execution).count()
        assert all(r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"]==raw
                   for r in db.query(TestCase))
    approve_all(c,points,ids)
    report=progress(c,rid,collect=True)
    state=report["source_coverage"]["checks"]
    assert state["covered"]==state["planned"]>0 and not state["unmatched_cases"]
    assert len(report["bundle"]["items"])==len(ids)


@pytest.mark.parametrize("raw", [
    MODE.replace("point","brief"),MODE.replace("按 brief","按 xyz"),MODE.replace("互斥","不互斥"),
    MODE.replace("point","point or more"),MODE.replace("未传","传值"),MODE.replace("brief","b r i e f"),
    COUNT.replace("计入","不计入"),COUNT.replace("英文","日文"),COUNT.replace("换行","标点"),
    TRUE.replace("须忠于","不必忠于"),TRUE.replace("不得编造","可以编造"),
    POST.replace("JSON","形式未定"),"不再要求"+VALIDATE,VALIDATE.replace("不进入","仍进入"),
    "现状"+FLOW, SUCCESS.replace("data","DATA 或 data"),SUCCESS.replace("摘要内容","摘要字数"),
    SUCCESS.replace("成功","失败"),ERR.replace("完全一致","不一致"),"暂定"+ERR,
    METER.replace("不应产生","可能产生"),METER.replace("相同模式","不同模式"),
    LANG.replace("保持一致","不必保持一致"),"下期实现"+LANG,BOTH.replace("均能","不一定能"),
])
def test_unknown_reversed_or_ambiguous_does_not_borrow_other_clauses(raw):
    assert not structured_plan(raw,raw).items


@pytest.mark.parametrize("left,right",[
    (MODE,MODE.replace("按 brief","按 point")),
    (MODE,MODE.replace("point","short")),
    (SUCCESS,SUCCESS.replace(" 0，"," 1，")),
    (SUCCESS,SUCCESS.replace(" data "," payload ")),
])
def test_same_enumeration_or_envelope_different_contract_is_pending(left,right):
    from app.requirement.semantic_review import assess_expectation
    assert left != right
    state=review_source(left+"。"+right+"。"+LANG+"。")
    assert state.eligible==[LANG] and state.conflicts and set(state.pending)=={left,right}
    assert not assess_expectation(left,left,right)["eligible"]


@pytest.mark.parametrize("raw",[
    POST.replace("POST","PUT"), SUCCESS.replace("摘要内容、原文字数、摘要字数与模式标识","模式标识、摘要字数与原文字数"),
    "字数按字符数统计，中文和英文按字符计，空格和换行均计入字符数",
    MODE.replace("二者","两者").replace("未传","省略"), LANG.replace("主要语言","主语言"),
    "摘要模式取值为 A1 和 B2，两者互斥，必须且只能选择一种，未传时按 A1 处理",
    ERR.replace("便于前端与自动化断言","便于前端核对").replace("6","13"),
])
def test_safe_format_changes_do_not_drop_a_real_condition(raw):
    assert items(raw)
