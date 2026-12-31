"""112. 新旧版同时观察同一输入。设计迁移只影响本版，所有原有结论不变。"""
from datetime import datetime

import pytest

from app.models import Requirement, ReviewRecord, TestCase, TestCaseVersion
from app.requirement.preparation_store import changes
from tests.test_preparation import API, TICKET, api, edit, preview, read, save
from tests.test_preparation_impact import apply, report, submitted, url


def compare(old, new, mode="revision"):
    return changes({"text":old,"mode":"new"}, new, mode)["comparisons"]


def outcomes(pair):
    return {s["input"]:(s["old"], s["new"]) for s in pair["samples"]}


def test_minutes_and_seconds_cross_check():
    a, = compare("核销时限为5分钟", "核销时限为 2 分钟。")
    assert a["old"] == "核销时限为5分钟" and "2 分钟" in a["new"]
    values = outcomes(a)
    assert values["90 秒"] == ("时限内", "时限内")
    assert values["180 秒"] == ("时限内", "超时")
    assert values["360 秒"] == ("超时", "超时")
    assert "待确认" in values["120 秒"][1] and "待确认" in values["300 秒"][0]
    assert values == outcomes(compare("核销时限为300秒", "核销时限为2分钟")[0])
    assert not compare("核销时限为300秒", "核销时限为5分钟")


@pytest.mark.parametrize("old,new,point,expected", [
    ("核销耗时不超过5分钟","核销耗时不超过120秒","120 秒",("满足","满足")),
    ("核销耗时不超过5分钟","核销耗时不超过120秒","300 秒",("满足","不满足")),
    ("退款金额不超过100元免审","退款金额低于100元免审","100.00 元",("满足","不满足")),
    ("退款金额超过100元时须复核","退款金额不低于100元时须复核","100.00 元",("不满足","满足")),
    ("单次最多5张","单次最多2张","3 张",("满足","不满足")),
    ("人数不得低于2人","人数不得低于5人","2 人",("满足","不满足")),
    ("入职日期不早于 Offer 确认日期","入职日期晚于 Offer 确认日期","同日",("满足","不满足")),
    ("经销商允许申请退款","经销商不得申请退款","同一角色操作",("允许","禁止")),
    ("导出行数不可超过10条","导出行数不能超过8条","9 条",("满足","不满足")),
])
def test_equal_and_direction(old, new, point, expected):
    a, = compare(old, new)
    assert outcomes(a)[point] == expected


@pytest.mark.parametrize("old,new", [
    ("核销时限为5分钟", "退款时限为2分钟"),
    ("核销时限为5分钟", "核销时限为2小时，节假日除外"),
    ("核销时限为5分钟", "核销时限为2分钟。核销时限为3分钟。"),
    ("核销时限为5分钟", "核销时限为2分钟吗？"),
    ("核销时限为5分钟", "下期考虑将核销时限为2分钟"),
    ("核销时限为5分钟", "【背景】\n核销时限为2分钟"),
    ("登录限制为5分钟","登录限制为2人"),
    ("每次最多5张", "每次最多2张（不含2张）"),
    ("金额超过10元免审", "金额不得不超过5元免审"),
    ("金额不超过10元免审", "金额不超过5元需要审批"),
    ("版本号 >= 2.10.3 才支持导入","版本号 >= 2.11.0 才支持导入"),
    ("标题改为“核销时限为5分钟”","标题改为“核销时限为2分钟”"),
    ("经理允许申请退款", "经销商不得申请退款"),
    ("经销商允许申请退款", "经销商不得申请尾款退款"),
    ("单次最多2张", "单次最多0.5张"),
    ("当前仍允许导出", "当前仍禁止导出"),
    ("核销耗时不超过2分钟，退款失败", "核销耗时不超过2分钟，退款成功"),
])
def test_no_cross_subject_or_unknown(old,new):
    assert compare(old,new) == []


KEEP = "仅本人可查看电子票"
REMOVE = "允许下载纸质凭证"
BEFORE = "核销时限为5分钟"
AFTER = "核销时限为2分钟"
ADD = "提交前需填写收款方式"


def revision(c, mode="revision"):
    a = preview(c, "。".join([KEEP, BEFORE, REMOVE]), project_id=11)
    a["sheet"]["scenarios"] = [
        {"label":"本人回查", "expected":KEEP},
        {"label":"核销超时", "expected":BEFORE},
        {"label":"下载", "expected":REMOVE},
        {"label":"手工补充，未说明归属", "expected":"保留操作记录"},
    ]
    old = save(c,a)
    text = "。".join([KEEP, AFTER, ADD, "不再支持下载纸质凭证"]) if mode=="revision" else ADD
    d = preview(c, text, mode=mode, project_id=11, source_id=old["id"])
    return old,d


def test_preview_save_confirm_reread_no_old_write(api):
    c,sessions=api
    old, d=revision(c)
    for field in ["scenarios", "checks", "preparation"]:
        assert "180 秒" in str(d["sheet"][field])
    saved=save(c,d)
    assert saved["changes"] == d["changes"]
    view=report(c,saved,0)
    assert view==report(c,saved,0)
    first,change,retire,other=view["rows"][:4]
    assert [r["action"] for r in [first,change,retire,other]]==["keep","edit","retire","review"]
    assert "180 秒" in change["proposed"] and "超时" in change["proposed"]
    new=next(x for x in view["rows"] if x["action"]=="add")
    assert new["target_position"]
    selections=[
        dict(key=first["key"],action="keep"),
        dict(key=change["key"],action="edit",expected=change["proposed"]),
        dict(key=retire["key"],action="retire",reason="本版停用纸质凭证"),
        dict(key=new["key"],action="add",expected="本版重点回查真实写入"),
    ]
    fresh=apply(c,saved,view,choices=selections)
    assert fresh.status_code==200,fresh.text
    after=fresh.json()
    assert len(after["review_notes"][0]["items"])==4 and after["review_notes"][0]["current"]
    assert "本版重点回查真实写入" in str(after["sheet"]["scenarios"])
    assert sum(s["label"]==new["label"] for s in after["sheet"]["scenarios"])==1
    assert {"label":change["label"],"expected":change["proposed"]} in after["sheet"]["scenarios"]
    assert read(c,old["id"]).json()["sheet"]==old["sheet"]
    assert apply(c,saved,view,choices=selections).status_code==409
    view2=report(c,after,0)
    assert all(row.get("adopted") for row in view2["rows"][:3])
    assert apply(c,after,view2,choices=[selections[0]]).status_code==409
    with sessions() as db:
        assert db.get(Requirement,old["id"]).review_status=="needs_review"
        assert db.get(Requirement,saved["id"]).review_status=="needs_review"
        assert db.query(TestCase).count()==0
        assert db.query(ReviewRecord).filter_by(reason="人工确认版本影响").count()==1


def test_supplement_does_not_retire_or_change_priorities(api):
    c,_=api
    old,d=revision(c,"supplement")
    view=report(c,save(c,d),0)
    assert not any(row["action"]=="retire" for row in view["rows"])
    assert d["changes"]["removed"]==[]
    revised=preview(c,AFTER,mode="supplement",project_id=11,source_id=old["id"])
    assert "优先" in revised["changes"]["impact"]
    assert "优先" in str(revised["sheet"]["scenarios"])
    d2=save(c,revised)
    new=preview(c,BEFORE,mode="revision",project_id=11,source_id=d2["id"])
    assert "未合并" in new["changes"]["impact"]


def test_no_silent_retire_or_keep_on_rewording(api):
    c,_=api
    old,_=revision(c)
    d=save(c,preview(c,"本人可以查看自己的电子票。下载范围另行确认。",project_id=11,
                     source_id=old["id"],mode="revision"))
    rows=report(c,d,0)["rows"]
    assert not any(r["action"] in ("keep","retire") for r in rows)


@pytest.mark.parametrize("attempt",["write","changed_source","new_version","wrong_project","note","resolve","case_deleted","retire_reason"])
def test_protect_case_and_rollback(submitted,attempt):
    c,sessions,old=submitted
    d=save(c,preview(c,old["text"]+"。"+ADD,mode="revision",source_id=old["id"],project_id=old["project_id"]))
    view=report(c,d,0)
    case=next(x for x in view["rows"] if x.get("case_id"))
    assert not case["can_edit_case"]
    data=dict(choices=[dict(key=case["key"],action="keep")])
    with sessions() as db:
        obj=db.get(TestCase,case["case_id"])
        if attempt=="write":
            data["choices"]=[dict(key=case["key"],action="edit",expected="覆盖",write_case=True)]
        elif attempt=="changed_source":
            db.get(Requirement,old["id"]).title="已外部修改"
        elif attempt=="new_version":
            obj.version+=1
        elif attempt=="wrong_project":
            assert c.get(url(d),params={"project_id":12,"focus":0}).status_code==404
            return
        elif attempt=="note":
            data["rule"]="用版本比较冒充评审"
        elif attempt=="resolve":
            data["resolve"]=True
        elif attempt=="case_deleted":
            obj.deleted_at=datetime.utcnow()
        else:
            data["choices"]=[dict(key=case["key"],action="retire")]
        db.commit()
    assert apply(c,d,view,**data).status_code in (409,422)
    assert read(c,d["id"],d["project_id"]).json()["sheet"]==d["sheet"]
    with sessions() as db:
        assert db.query(TestCaseVersion).count()==2


def test_existing_case_remains_protected_and_copy_is_a_design(submitted):
    c,sessions,old=submitted
    with sessions() as db:
        case=db.query(TestCase).order_by(TestCase.id).first()
        case.locked,case.status=True,"approved"
        cid=case.id
        db.commit()
    d=save(c,preview(c,ADD,mode="supplement",project_id=old["project_id"],source_id=old["id"]))
    view=report(c,d,0)
    row=next(x for x in view["rows"] if x.get("case_id")==cid)
    fresh=apply(c,d,view,choices=[dict(key=row["key"],action="keep")]).json()
    assert fresh["review_notes"][0]["items"][0]["case_id"]==cid
    assert row["expected"] in str(fresh["sheet"]["scenarios"])
    with sessions() as db:
        case=db.get(TestCase,cid)
        assert case.status=="approved" and case.locked and case.version==1
        assert db.query(TestCaseVersion).count()==2


@pytest.mark.parametrize("manual", [True,False])
def test_real_previews_should_migrate_without_duplicate_labels_or_losing_manual_notes(api,manual):
    c,_=api
    old=save(c, preview(c,TICKET+"。"+BEFORE+"。"+REMOVE,project_id=11))
    d=preview(c,TICKET+"。"+AFTER+"。不再支持下载纸质凭证",project_id=11,source_id=old["id"],mode="revision")
    target=next(s for s in d["sheet"]["scenarios"] if s["label"]=="核对 · "+AFTER)
    if manual:
        target["expected"]="手工改写，查工单日志与实际完成时刻"
    d=save(c,d)
    view=report(c,d,0)
    row=next(x for x in view["rows"] if x["action"]=="edit")
    assert row["label"]=="核对 · "+BEFORE
    if manual:
        assert not row.get("target_position") and row["proposed_label"]!=target["label"]
    else:
        assert row["target_position"] and row["target_expected"]==target["expected"]
        assert row["proposed_label"]==target["label"]
        assert target["label"] not in [x["label"] for x in view["rows"] if x["action"]=="add"]
    first=next(x for x in view["rows"] if x["action"]=="add")
    result=apply(c,d,view,choices=[
        dict(key=row["key"],action="edit",label=row["proposed_label"],expected=row["proposed"]),
        dict(key=first["key"],action="add",label=first["label"],expected=first["proposed"]),
    ])
    assert result.status_code==200,result.text
    items=result.json()["sheet"]["scenarios"]
    assert (target in items)==manual
    assert len(items)==len(d["sheet"]["scenarios"])+int(manual)
    assert {"label":row["proposed_label"],"expected":row["proposed"]} in items
    reopened=report(c,result.json(),0)
    assert sum(bool(r.get("adopted")) for r in reopened["rows"])==2
    assert row["proposed_label"] not in [r["label"] for r in reopened["rows"] if r["kind"]=="new"]


def test_manual_change_after_adoption_tracks_prior_without_reasserting_old_content(api):
    c,_=api
    old,d=revision(c)
    d=save(c,d)
    view=report(c,d,0)
    row=view["rows"][0]
    item=apply(c,d,view,choices=[{"key":row["key"],"action":"keep"}]).json()
    change=edit(item)
    target=next(s for s in change["sheet"]["scenarios"] if s["label"]==row["label"])
    target["expected"]="增加手工检查归属范围"
    edited=c.put(f"{API}/{d['id']}",json=change).json()
    assert edited["review_notes"][0]["items"][0]["drifted"]
    assert not report(c,edited,0)["rows"][0].get("adopted")
    assert read(c,old["id"]).json()["sheet"]==old["sheet"]


@pytest.mark.parametrize("new",["入职日期不得早于录用日期","入职日期不早于录用日期"])
def test_changing_calendar_equality(new):
    pair, = compare(new,"入职日期必须晚于录用日期")
    assert outcomes(pair)["同日"]==("满足","不满足")


def test_days_and_partial_coverage_do_not_hide_the_limit():
    a="。".join(f"{c}每次最多5张" for c in "甲乙丙丁戊己庚")
    diff=changes({"text":a,"mode":"new"},a.replace("5","4"),"revision")
    assert len(diff["comparisons"])==5 and "仅展示" in diff["impact"]
