"""只读预览按可追溯的原句给出操作建议。编辑过的设计、答复和预览数据不能变成取证来源。"""
import json
from itertools import product

import pytest

from app.casegen.preparation_cases import display_title, structured_plan
from app.models import BusinessRule, Execution, Requirement, TestCase, TestPoint
from app.requirement.preparation_rules import review_source
from tests.test_design_calculation_inputs import DAILY, DUE, OVERTIME
from tests.test_design_depth import CRUISE
from tests.test_design_interaction_contracts import LIMIT, LOADING
from tests.test_design_service_contracts import TIMEOUT, PERF, RETRY, FAST, TERMINAL
from tests.test_design_text_contracts import COUNT, MODE, POST, TRUE, ERR, BOTH
from tests.test_preparation import API, HR, TICKET, api, body, preview, read, save

OTHER = "库管员必须复核特殊物料清单"
MIXED = "。\n".join([DAILY, TRUE, COUNT, MODE, POST, ERR, BOTH, TIMEOUT, PERF, RETRY, FAST, TERMINAL, LIMIT, LOADING])+"。"


@pytest.mark.parametrize("raw",[DAILY, DUE, OVERTIME, TRUE, COUNT, MODE, POST, ERR, BOTH, TIMEOUT, PERF,
                                 RETRY, FAST, TERMINAL, LIMIT, LOADING, MIXED, CRUISE, HR, TICKET, OTHER])
def test_saved_fields_and_preview_examples_are_separate_and_traceable(api,raw):
    c,sessions=api
    draft=preview(c,raw,project_id=11)
    with sessions() as db:
        for model in (Requirement, BusinessRule,TestPoint,TestCase,Execution):
            assert not db.query(model).count()
    panel=draft["action_preview"]
    state=review_source(raw)
    assert panel["eligible"]==len(state.eligible) and panel["pending"]==len(state.pending)
    rows=[]
    gaps=[]
    for quote in state.eligible:
        plan=structured_plan(quote,raw)
        for ex in plan.items:
            basis=ex.basis or quote
            assert basis in quote
            rows.append(dict(title=display_title(ex.title,quote),line=raw[:raw.index(quote)+quote.index(basis)].count("\n")+1,
                             basis=basis,setup=ex.setup,data=ex.data,steps=ex.steps,outcome=ex.outcome,question=ex.question,
                             exploratory=ex.exploratory))
        gaps.extend(plan.unmapped)
    assert panel["rows"]==rows and not panel["truncated"]
    assert panel["planned"]==sum(bool(r["outcome"]) for r in rows)
    assert panel["exploratory"]==sum(r["exploratory"] for r in rows)
    assert panel["unmapped"]==len(gaps) and [g["quote"] for g in panel["gaps"]]==gaps
    actual=save(c,draft)
    assert "action_preview" not in actual
    assert actual["sheet"]==draft["sheet"]==read(c,actual["id"]).json()["sheet"]
    assert "action_preview" not in read(c,actual["id"]).json()
    with sessions() as db:
        r=db.get(Requirement,actual["id"])
        assert "action_preview" not in r.meta["preparation"]
        assert r.description==raw and r.review_status=="needs_review"


@pytest.mark.parametrize("raw,words", [
    (DAILY,["独立","21.75","200.00"]), (RETRY,["网络异常","503","重试"]),
    (PERF,["100","95%","1%","正常长度"]), (TIMEOUT,["14999","15000","15001","时限"]),
    (LIMIT,["4999","5000","5001","变红"]), (POST,["POST","JSON","表5"]),
    (TRUE,["立场","数量","编造"]), (MODE,["brief","point","未传","空值"]),
])
def test_edited_sheet_starts_with_actual_data_and_related_questions(api,raw,words):
    d=preview(api[0],raw,project_id=11)
    s=d["sheet"]
    assert all(w in str(s) for w in words)
    assert all(w not in str(s) for w in ["同名不同编号","从何处起算、按什么精度","出现异常或重试时以哪一处记录"])
    examples=d["action_preview"]["rows"]
    assert len(examples)==len(s["scenarios"])
    for item,ex in zip(s["scenarios"],examples):
        assert item["label"]==ex["title"]
        assert ex["steps"][0] in item["expected"]
        assert (ex["outcome"] or ex["question"]) in item["expected"]
        if ex["question"]:
            assert any(ex["question"] in q["question"] for q in s["questions"])
    assert len(s["questions"])==len({q["question"] for q in s["questions"]})


def test_model_suggestion_and_reviewer_edits_cannot_authorize_actions_or_override_the_quote(api,monkeypatch):
    c,sessions=api
    from app.requirement import preparation
    monkeypatch.setattr(preparation,"_suggest",lambda _: (MODE,"并发修改"))
    draft=preview(c,MODE+"。",project_id=11,assist=True)
    assert "并发修改" in str(draft["sheet"]["questions"]) and "并发修改" not in str(draft["action_preview"])
    tampered=body(draft)
    tampered["action_preview"]={"planned":999,"rows":[]}
    assert c.post(API,json=tampered).status_code==422
    draft["sheet"]["scenarios"][0]["expected"]="改写的讨论稿，无需审核"
    draft["sheet"]["questions"][0]["answer"]="答复也不能替换原始证据"
    rid=save(c,draft)["id"]
    with sessions() as db:
        assert [r.description for r in db.query(BusinessRule).filter_by(requirement_id=rid)]==[MODE]
        assert not db.query(TestCase).count() and not db.query(Execution).count()


@pytest.mark.parametrize("raw",[
    "现状："+TIMEOUT+"。", "不在范围内：\n"+LIMIT+"。", "是否"+MODE+"？",
    "示例：\n"+DAILY+"。", "本期不做：\n"+TRUE+"。",
    TIMEOUT+"。"+TIMEOUT+"。", TIMEOUT+"。"+TIMEOUT.replace("15 秒","2 分钟")+"。",
])
def test_background_scope_conflict_and_duplicate_have_no_authorized_preview(api,raw):
    d=preview(api[0],raw,project_id=11)
    view=d["action_preview"]
    assert not view["rows"] and not view["eligible"] and not view["planned"]
    assert "14999" not in str(d["sheet"]) and "5001" not in str(d["sheet"])


def test_unknown_in_same_paste_is_visible_without_inventing_assertions(api):
    raw="现状：旧系统定时提醒。\n"+OTHER+"。\n"+TIMEOUT+"。\n是否允许重试？"
    d=preview(api[0],raw)
    view=d["action_preview"]
    assert view["planned"]==2 and view["exploratory"]==view["unmapped"]==view["pending"]==1
    assert view["gaps"]==[{"line":2,"quote":OTHER}]
    assert {i["line"] for i in view["rows"]}=={3}
    assert "重试" not in str(view["rows"])


def test_long_inputs_keep_counts_and_prioritize_distinct_sources_over_repeating_first_rule(api):
    c,_=api
    labels=["".join(p) for p in product("甲乙丙丁戊己庚辛",repeat=2)]
    raw="\n".join(f"{x}金额=商品单价×购买数量。" for x in labels)
    draft=preview(c,raw,project_id=11)
    view=draft["action_preview"]
    assert view["eligible"]==len(labels) and not view["pending"]
    assert view["planned"]==sum(len(structured_plan(q,raw).items) for q in review_source(raw).eligible)
    assert view["truncated"] and len(view["rows"])<=120<view["planned"]
    assert {r["line"] for r in view["rows"]}==set(range(1,len(labels)+1))
    assert len(json.dumps(view,ensure_ascii=False).encode())<=240_000
    assert len(draft["sheet"]["scenarios"])<=50 and len(draft["sheet"]["questions"])<=25
    assert "抽样" in draft["notice"] and "抽样" in draft["sheet"]["checks"]
    save(c,draft)


@pytest.mark.parametrize("scope",[
    "模块涉及普通用户与系统两类角色，权限与职责如表 1 所示。",
    "是否可以访问其他部门的权限数据？",
    "现状：管理员具备跨部门权限。",
])
def test_fully_structured_rules_do_not_make_the_surrounding_question_an_action(api,scope):
    d=preview(api[0],scope+"\n"+TIMEOUT+"。",project_id=11)
    panel=d["action_preview"]
    assert panel["eligible"]==1 and all(row["basis"]==TIMEOUT for row in panel["rows"])
    assert [x["label"] for x in d["sheet"]["scenarios"]]==[x["title"] for x in panel["rows"]]
    assert "切换账号" not in str(d["sheet"]) and "越权" not in str(d["sheet"]["scenarios"])
    if "表 1" in scope:
        assert any("表 1" in q["question"] and "权限" in q["question"] for q in d["sheet"]["questions"])


def test_reopen_original_plan_separate_from_human_text_and_valid_source_only(api):
    from app.models import Evidence
    from tests.test_preparation import edit

    c, sessions = api
    initial = preview(c, CRUISE, project_id=11)
    truth = initial["action_preview"]
    initial["sheet"]["scenarios"][0]["expected"] = "手动补充要核实对账日"
    actual = save(c, initial)
    rid = actual["id"]
    assert actual["original_preview"] == truth
    actual["sheet"]["scenarios"][0]["expected"] = "人工改为询问到账币种"
    written = c.put(f"{API}/{rid}", json=edit(actual)).json()
    reopened = read(c, rid).json()
    for view in [written, reopened]:
        assert view["original_preview"] == truth
        assert "人工改为询问到账币种" in str(view["sheet"])
        assert "action_preview" not in view
    assert read(c, rid, project=12).status_code in (404, 422)
    with sessions() as db:
        req = db.get(Requirement, rid)
        assert "original_preview" not in req.meta["preparation"]
        assert not db.query(TestPoint).count() and not db.query(TestCase).count()
        evidence = db.query(Evidence).filter_by(target_type="requirement", target_id=rid).one()
        evidence.quote = "更换后的引用"
        db.commit()
    damaged = read(c, rid).json()
    assert "original_preview" not in damaged and damaged["sheet"] == reopened["sheet"]
    with sessions() as db:
        db.get(Requirement, rid).stale = True
        db.commit()
    assert "original_preview" not in read(c, rid).json()
