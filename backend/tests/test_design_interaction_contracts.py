"""用输入长度、选项与异步结果分别检查用户操作，不把临界内直接等同于整单通过。"""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation_rules import review_source
from app.requirement.semantic_review import assess_expectation
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_design_text_contracts import items
from tests.test_preparation import api

LIMIT = "输入区为多行文本框，支持粘贴，右下角实时显示已输入字符数与上限；超过 5000 字符时计数文字变红并禁用提交按钮"
MODES = "模式选择区为单选控件，包含简短模式与要点模式，默认选中简短模式，切换模式不清空已输入文本"
LOADING = "提交按钮点击后进入加载态并置灰，加载文案为“正在生成摘要”，期间不允许重复提交；生成结束或报错后恢复可点击状态"


@pytest.mark.parametrize("n",[1,8,20,300,5000,28000])
@pytest.mark.parametrize("condition",["超过","达到"])
def test_threshold_transition_reproducible_without_long_copied_inputs(n,condition):
    rows=items(LIMIT.replace("5000",str(n)).replace("超过",condition))
    sample=[r for r in rows if "目标字符数" in r.data and r.outcome]
    assert {x.data["目标字符数"] for x in sample} >= {n-1,n,n+1}
    for r in sample:
        count=r.data["目标字符数"]
        assert len(r.data["重复字符"])==1 and r.data["上限"]==n
        assert str(count) in r.outcome and "粘贴" in "".join(r.steps)
        assert len(str(r.data))<200
        if count>n or count==n and condition=="达到":
            assert "变红" in r.outcome and "禁用" in r.outcome
        else:
            assert "必须成功" not in r.outcome and "可以提交" not in r.outcome
            assert "变红" not in r.outcome and "禁用" not in r.outcome
    assert any("右下角" in r.outcome for r in rows)
    assert any("删" in "".join(r.steps) and "恢复" in r.question for r in rows)


@pytest.mark.parametrize("first,second,default",[
    ("简短","要点","简短"),("精简","完整","完整"),("自然","正式","自然")])
def test_single_selection_and_text_preservation_run_in_both_directions(first,second,default):
    raw=f"模式选择区为单选控件，包含{first}模式与{second}模式，默认选中{default}模式，切换模式不清空已输入文本"
    rows=items(raw)
    assert any(default in r.outcome and "默认" in r.outcome and "单选" in r.outcome for r in rows)
    for a,b in ((first,second),(second,first)):
        assert any(r.data.get("切换前")==a+"模式" and r.data.get("切换后")==b+"模式"
                   and "\n" in r.data["输入文本"] and "清空" in r.outcome and "切换" in "".join(r.steps)
                   for r in rows)


@pytest.mark.parametrize("msg",["正在生成摘要","处理中，请等候","确认中， 先不要离开","生成 1.0 中"])
@pytest.mark.parametrize("button",["提交","保存","发送"])
def test_loading_text_preserves_punctuation_and_success_and_failure_restore_action(msg,button):
    raw=LOADING.replace("正在生成摘要",msg).replace("提交按钮",button+"按钮")
    rows=items(raw)
    assert any(msg in r.outcome and "置灰" in r.outcome for r in rows)
    assert any("连点" in str(r.data) and "重复" in r.outcome and "请求" in "".join(r.steps) for r in rows)
    for end in ("成功","报错"):
        assert any(end in str(r.data) and "恢复" in r.outcome and button in "".join(r.steps) for r in rows)


@pytest.mark.parametrize("raw",[LIMIT,MODES,LOADING])
def test_interaction_steps_survive_approval_and_collection(api,raw):
    c,sessions=api
    rid,pts,ids=prepare(api,raw+"。")
    assert len(pts)==1 and len(ids)==len(items(raw))
    with sessions() as db:
        assert not db.query(Execution).count()
        assert all(r.status=="needs_review" and r.expected_result==r.evidence[0]["quote"]==raw
                   for r in db.query(TestCase))
    approve_all(c,pts,ids)
    report=progress(c,rid,collect=True)
    state=report["source_coverage"]["checks"]
    assert state["covered"]==state["planned"]>0 and not state["unmatched_cases"]
    assert len(report["bundle"]["items"])==len(ids)


@pytest.mark.parametrize("raw",[
    LIMIT.replace("超过","未超过"),LIMIT.replace("5000","5 000"),LIMIT.replace("5000","0"),
    LIMIT.replace("禁用","启用"),LIMIT.replace("实时","偶尔"),"原先"+LIMIT,
    MODES.replace("单选","多选"),MODES.replace("不清空","清空"),MODES.replace("选中简短","选中其他"),
    MODES.replace("要点","简短"),MODES.replace("简短","不支持简短"),
    LOADING.replace("不允许","允许"),LOADING.replace("置灰","激活"),LOADING.replace("恢复","不恢复"),
    LOADING.replace("摘要","摘要”或“摘要"),LOADING.replace("正在生成摘要"," "), "下个版本"+LOADING,
])
def test_reversed_ui_and_contradictory_defaults_do_not_get_positive_examples(raw):
    assert not structured_plan(raw,raw).items


@pytest.mark.parametrize("a,b",[
    (LIMIT,LIMIT.replace("超过","达到")), (LIMIT,LIMIT.replace("5000","1000")),
    (MODES,MODES.replace("选中简短","选中要点")),
    (LOADING,LOADING.replace("生成摘要","生成 摘要")),
])
def test_conflicting_interaction_designs_do_not_silently_choose_a_value(a,b):
    state=review_source(a+"。"+b+"。")
    assert not state.eligible and set(state.pending)=={a,b} and state.conflicts
    assert not assess_expectation(a,a,b)["eligible"]
