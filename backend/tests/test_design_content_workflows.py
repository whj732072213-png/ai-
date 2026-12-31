"""内容平台原始 PRD 与改写。核对可失败的末端状态，不以关键词数量代替检查。"""
from datetime import datetime
from pathlib import Path

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api, preview

RAW=(Path(__file__).resolve().parents[2]/"docs/demo/directus-content-prd.md").read_text().strip()


def test_whole_document_uses_one_copyable_check_per_observable_and_preserves_sources(api):
    c, sessions=api
    draft=preview(c, RAW)
    p=draft["action_preview"]
    rows=p["rows"]
    assert not p["truncated"] and not p["unmapped"]
    assert p["exploratory"] >= 3
    # 12 个故事的事实行，叙述中的误删是冲突来源。表格保留表头和所有行。
    required = set()
    for i,line in enumerate(RAW.splitlines(),1):
        if line[0:1].isnumeric() or line.startswith(("| 操作","读者每阅读")):
            required.add(i)
    detailed={r["line"] for r in rows if r["outcome"] and r["data"] and len(r["steps"])>=2}
    assert required == detailed
    assert len({r["title"] for r in rows})==len(rows)
    assert all(r["basis"] in RAW and r["line"]==RAW[:RAW.index(r["basis"])].count("\n")+1 for r in rows)
    assert all(bool(r["outcome"]) != bool(r["question"]) for r in rows)
    assert all("误删" in s for s in review_source(RAW).pending)
    assert any("通知" in r["outcome"] and "draft" in r["outcome"] for r in rows)
    assert any("匿名" in r["title"] and "归档" in r["title"] and "不得" in r["outcome"] for r in rows)
    assert any("物理" in r["outcome"] and "标记" in r["outcome"] for r in rows)
    assert any("旧" in str(r["steps"]) and "不能" in r["outcome"] and "归档" in r["outcome"] for r in rows)
    rid,points,ids=prepare(api, RAW)
    assert len(points)==len(required)
    assert len(ids)==len(rows)
    with sessions() as db:
        expected={r["title"]:r for r in rows}
        for case in db.query(TestCase).filter_by(requirement_id=rid):
            before=expected[case.name]
            assert case.expected_result==case.evidence[0]["quote"]==before["basis"]
            assert case.test_data==before["data"]
            assert case.status=="needs_review"
            if before["outcome"]:
                assert case.reasoning_type=="explicit" and not case.quality_issues, (case.name,case.quality_issues)
                assert case.steps[-1]=="本项判定　"+before["outcome"]
            else:
                assert "用例存在待确认内容，需人工复核" in case.quality_issues and before["question"] in case.steps[-1]
    report=progress(c,rid)["source_coverage"]
    assert report["checks"]["planned"]==p["planned"] and report["checks"]["covered"]==0


def steps(raw):
    assert review_source(raw).eligible==[raw]
    plan=structured_plan(raw,raw)
    assert plan.items and not plan.unmapped
    return plan.items


@pytest.mark.parametrize("object_name",["文章","公告","稿件"])
def test_time_order_and_restoring_a_nondefault_prior_state(object_name):
    quote=f"发布时间不得早于{object_name}创建时间"
    cases=steps(quote)
    delta={int((datetime.fromisoformat(r.data["发布时间"])-datetime.fromisoformat(r.data["创建时间"])).total_seconds()):r for r in cases}
    assert min(delta)<0<max(delta) and 0 in delta
    assert "不得" in delta[min(delta)].outcome and "相同" in delta[0].outcome and "早于" in delta[max(delta)].outcome
    restore=steps(f"恢复后{object_name}回到删除前的状态")
    assert len({r.data["删除前"] for r in restore})>=2
    assert all(r.data["删除前"] in r.outcome and "标识" in str(r.steps) for r in restore)
    assert all(object_name in r.title for r in restore)


@pytest.mark.parametrize("size,limit",[(7,43),(12,55),(20,100)])
def test_default_custom_page_and_upper_bound_do_not_invent_error_code(size,limit):
    rows=steps(f"列表支持分页：每页默认 {size} 条，最大 {limit} 条")
    by_value={r.data["每页"]:r for r in rows}
    assert {None,limit-1,limit,limit+1}<=by_value.keys()
    assert str(size) in by_value[None].outcome
    assert "最多" in by_value[limit+1].outcome and "拒绝" not in by_value[limit+1].outcome
    assert any("重复" in r.outcome and "遗漏" in r.outcome for r in rows)


def test_nonzero_counter_and_custom_name_are_not_reinterpreted():
    quote="公告带阅读量字段，初始为 12，只增不减"
    plans=steps(quote)
    assert any(r.data.get("初始值")==12 and "12" in r.outcome for r in plans)
    logs=steps("用户每阅读一篇公告，系统为该公告累计一次阅读量")
    assert any(r.data["甲原值"]+1==r.data["甲期望"] and r.data["乙原值"]==r.data["乙期望"] for r in logs)
    assert all("公告" in r.title and "阅读量" in r.title for r in logs)


@pytest.mark.parametrize("raw",[
    "草稿（published）可以发布为已发布（draft）","新建文章的状态默认为草稿（archived）",
    "只有值班时才可以归档，归档后对读者不可见，后台仍可查询",
    "重新发布时自动更新发布时间为当前时间，定时任务除外","发布时间可以早于文章创建时间",
    "文章被删除时直接物理删除","新建文章的状态默认为草稿，活动例外",
    "列表支持分页：每页默认60条，最大30条","只读用户每阅读一篇文章，不累计浏览量",
    "恢复后文章不回到删除前的状态","发布成功后读者立即可见吗？","下期支持草稿发布为已发布",
])
def test_alias_mismatches_conditions_and_reversed_intent_do_not_get_standard_outcomes(raw):
    from app.requirement.content_contracts import content_rule
    assert content_rule(raw) is None


def test_two_incompatible_pagination_rules_are_held_back():
    raw="列表支持分页：每页默认15条，最大40条。\n2. 列表支持分页：每页默认10条，最大40条。"
    review=review_source(raw)
    assert not review.eligible and review.conflicts
