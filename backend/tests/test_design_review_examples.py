"""待核原文可供实操，但没有新增审批、判定、覆盖或执行。"""
import pytest

from app.models import Requirement, Execution
from app.requirement.preparation import preview_text
from app.requirement.review_guides import guide_for
from tests.test_preparation import api, preview, save, read


def draft(raw):
    return preview_text(raw,False,with_actions=True)


@pytest.mark.parametrize("raw, words",[
    ("每份合同需要两名不同的法务人员复核，两人都通过后才允许盖章",
     ["法务","盖章","同一人","同名","两人","驳回","节点","身份"]),
    ("每笔付款需要两名不同的财务人员复核，两人都通过后才允许支付",
     ["财务","支付","同一人","两人","驳回","节点"]),
    ("一旦导入文件包含无效行，整批数据都不能写入，并展示无效行号",
     ["表头","第 3 行","更新","写入了哪些","清单","逐行"]),
    ("新用户首次下单可使用一张新人券，同一订单不能再叠加满减券",
     ["首次","新人券","满减券","次单","单独","明细","余额","使用顺序"]),
    ("同一张兑换券在有效期内仅可核销一次，并发核销时只能有一笔成功",
     ["兑换券","核销","并发","先后","有效期","标识","实际生效","回执"]),
    ("同一张入场券在有效期内仅可验票一次，并发验票时只能有一笔成功",
     ["入场券","验票","先后","实际生效","回执"]),
    ("报修单创建成功后须自动生成工单编号",["报修单","工单编号","对应","原始标识","回查"]),
    ("退货申请提交成功后应自动生成退货单号",["退货申请","退货单号","对应","原始标识","回查"]),
])
def test_suggestions_name_the_actual_objects_and_distinct_samples(raw,words):
    guide=guide_for(raw)
    assert guide and all(word in str(guide) for word in words)
    assert len(guide.steps)==2 and guide.question.endswith("？")
    assert "本项判定" not in guide.direction() and "自动通过" not in str(guide)


@pytest.mark.parametrize("cap",[1,3,25,108])
def test_paging_uses_the_input_limit_not_an_assumed_page_size(cap):
    guide=guide_for(f"调休清单每页最多展示 {cap} 条记录")
    assert all(f"{n} 条" in guide.sample for n in (cap-1,cap,cap+1,2*cap+1))
    assert all(w in str(guide) for w in ("相同","排序","首尾","重复","漏项","上限"))


@pytest.mark.parametrize("duration,unit,seconds",[(1,"分钟",60),(45,"分钟",2700),(2,"小时",7200),(50,"秒",50)])
def test_use_actual_creation_origin_and_clock_not_the_display_text(duration,unit,seconds):
    guide=guide_for(f"订单创建后 {duration} {unit}仍未完成支付时，系统自动关闭订单")
    assert all(f"{s} 秒" in str(guide) for s in (seconds-1,seconds,seconds+1))
    assert all(w in str(guide) for w in ("临界","已支付","未支付","创建","关闭","时钟","时间戳"))
    assert "必须在" not in str(guide)


@pytest.mark.parametrize("raw,absent",[
    ("需求评审需要三名不同的法务人员复核，任意两人通过可以用印","盖章"),
    ("同一张兑换券并发处理时尝试记录两个请求","有效期内"),
    ("每页默认显示 60 条记录","61 条"),
    ("每页最多展示 6 0 条记录","61 条"),
    ("每页最多展示 1.5 条记录","2.5 条"),
    ("超过 15 分钟才开始计费，支付失败时自动关闭订单","900 秒"),
    ("订单创建后 1 5 分钟仍未完成支付时，系统自动关闭订单","900 秒"),
    ("订单创建后 1.5 分钟仍未完成支付时，系统自动关闭订单","900 秒"),
    ("上传附件编号按订单编号分配","工单编号"),
])
def test_do_not_inject_unstated_values_or_entities(raw,absent):
    assert absent not in str(guide_for(raw))


@pytest.mark.parametrize("raw, words",[
    ("外出申请需填写目的地、出发时间和返回时间等",["目的地","出发时间","返回时间","只留空","草稿","提交"]),
    ("用户取消预约后，所有候补人员按指定顺序递补",["候补","报名","09:00","09:05","相同","名额"]),
])
def test_held_target_gets_observations_not_a_supported_rule(api,raw,words):
    c,sessions=api
    d=preview(c,raw,project_id=11)
    view=d["action_preview"]
    assert view["planned"]==view["eligible"]==view["unmapped"]==0 and not view["rows"]
    assert view["pending_sources"]==[dict(section="rules",index=0,reason="target")]
    extra,=view["pending_guides"]
    assert set(extra)=={"index","guide"} and extra["index"]==0
    help=extra["guide"]
    assert all(word in str(help) for word in words)
    assert help["sample"] in str(d["sheet"]["scenarios"]) and "本项判定" not in str(help)
    assert any(q["question"]==help["question"] for q in d["sheet"]["questions"])
    assert len(d["sheet"]["questions"])==1
    r=save(c,d)
    assert read(c,r["id"]).json()["sheet"]==d["sheet"]
    with sessions() as db:
        assert not db.query(Execution).count()
        assert "pending_guides" not in str(db.get(Requirement,r["id"]).meta)


@pytest.mark.parametrize("prefix",["已取消：","原先：","示例：","不在本期范围内：","待确认："])
def test_no_pending_exercise_for_other_versions_or_questions(prefix):
    raw="外出申请需填写目的地、出发时间和返回时间"
    for src in (prefix+raw,raw+"。"+raw,"是否"+raw+"？"):
        assert not draft(src)["action_preview"].get("pending_guides")


def test_only_ask_for_the_unknown_clock_and_scheduler_not_the_stated_time_origin():
    material=draft("订单创建后 45 分钟仍未完成支付时，系统自动关闭订单。")
    questions=material["sheet"]["questions"]
    assert len(questions)==1 and "延迟" in questions[0]["question"]
    assert "从何处起算" not in str(questions)
    assert material["action_preview"]["planned"] == 3
