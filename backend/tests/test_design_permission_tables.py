"""权限交叉表按表头和操作定位。叙述、范围与单元格冲突都不能自动裁决。"""
from pathlib import Path

import pytest

from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from app.requirement.preparation_rules import review_source
from tests.test_design_guidance import prepare
from tests.test_preparation import api, preview

FILE = Path(__file__).resolve().parents[2] / "docs/demo/directus-content-prd.md"
RAW = FILE.read_text().strip()
TABLE = "\n".join(s for s in RAW.splitlines() if s.startswith("|"))
ALT = """| 操作 | 值班员 | 仓管员 |
|:---|:---:|---:|
| 导出清单 | 禁止 | 允许 |
| 恢复 | 允许 | 禁止 |"""


def test_generic_matrix_follows_header_order_and_exact_original_across_delivery(api):
    c, sessions = api
    doc = "## 权限矩阵\n" + ALT
    panel = preview(c, doc)["action_preview"]
    assert panel["planned"] == 4 and not panel["pending"] and not panel["unmapped"]
    assert all(r["basis"] == ALT and r["line"] == 2 for r in panel["rows"])
    rid, points, ids = prepare(api, doc)
    assert len(points) == 1 and len(ids) == 4
    with sessions() as db:
        rows = db.query(TestCase).filter_by(requirement_id=rid).all()
        assert all(r.expected_result == r.evidence[0]["quote"] == ALT for r in rows)
        lookup = {(r.test_data["角色"], r.test_data["操作"]): r for r in rows}
        assert "不得" in lookup["值班员", "导出清单"].steps[-1]
        assert "导出" in lookup["仓管员", "导出清单"].steps[-1]
        assert "恢复" in lookup["值班员", "恢复"].steps[-1]
        assert "不得" in lookup["仓管员", "恢复"].steps[-1]
        assert all(r.status == "needs_review" for r in rows)
    swapped = ALT.replace("值班员 | 仓管员", "仓管员 | 值班员")
    changed = structured_plan(swapped, swapped)
    assert {(r.data["角色"],r.data["操作"]) for r in changed.items if "不得" in r.outcome} == {
        ("仓管员","导出清单"),("值班员","恢复")}


@pytest.mark.parametrize("doc", [
    "## 待确认\n" + ALT, "## 本期不做\n" + ALT, "旧版：\n" + ALT,
    "仅当完成额外审批时，\n" + ALT, ALT.replace("仓管员", "值班员"),
    ALT.replace("允许", "待确认", 1), ALT.replace("禁止 | 允许", "允许"),
    ALT + "\n| 恢复 | 禁止 | 允许 |", ALT + "\n| 读取 | 禁止 |", ALT.replace("操作", "状态"),
    ALT + "\n以上规则只限已审核订单。", ALT.replace("| 导出清单 |", "| 非导出清单 |"),
    ALT + "\n\n" + ALT, "## 示例\n" + ALT,
])
def test_damaged_partial_duplicate_or_excluded_tables_cannot_admit_an_isolated_cell(doc):
    assert not any("|" in s for s in review_source(doc).eligible)


def test_narrative_is_not_a_grant_and_conflicting_deletion_is_a_question(api):
    c, _ = api
    d = preview(c, RAW)
    panel = d["action_preview"]
    plans = [r for r in panel["rows"] if r["basis"] == TABLE]
    assert TABLE in d["analysis"]["rules"] and len(plans) >= 27
    cells = {(r["data"]["角色"],r["data"]["操作"]): r for r in plans}
    for op in ["发布","重新发布","归档","恢复","读取草稿","读取已归档"]:
        assert "不得" in cells["匿名读者",op]["outcome"]
        assert cells["内容管理员",op]["outcome"]
    assert cells["内容编辑","删除"]["question"] and not cells["内容编辑","删除"]["outcome"]
    assert cells["内容编辑","读取草稿"]["question"]
    assert "不得" in cells["内容编辑","读取已归档"]["outcome"]
    assert cells["匿名读者","读取已发布"]["outcome"]
    assert any("误删" in q["question"] and "禁止" in q["question"] for q in d["sheet"]["questions"])
    assert not any("误删" in r["basis"] and r["outcome"] for r in panel["rows"])
    assert not any(q.startswith(("#",">","---")) for q in d["analysis"]["rules"])


def test_inactive_story_or_an_isolated_matrix_cannot_supply_an_exception():
    for source in [TABLE,"# 旧版\n编辑误删了一篇草稿，管理员恢复：\n# 本次需求\n"+TABLE]:
        plans=structured_plan(TABLE,source).items
        deletion=[x for x in plans if x.data["角色"]=="内容编辑" and x.data["操作"]=="删除"]
        assert len(deletion)==1 and "不得" in deletion[0].outcome



def test_cannot_extract_or_relabel_selected_cells_of_an_existing_matrix():
    from app.requirement.semantic_review import quote_preserves_scope
    assert quote_preserves_scope(ALT,ALT)
    for subset in ("导出清单",ALT.splitlines()[2],ALT.rsplit("\n",1)[0], ALT[2:]):
        assert not quote_preserves_scope(ALT,subset)
    for lead in ["### 权限表（旧版）", "# 待讨论\n### 权限汇总", "以下仅限值班期间：", "## 权限表（下期支持）",
                 "### 权限矩阵（仅海外团队）", "条件未定，以下为示例："]:
        assert ALT not in review_source(lead+"\n"+ALT).eligible
    two=ALT+"\n\n## 权限表\n"+ALT.replace("禁止 | 允许","允许 | 允许")
    assert len(review_source(two).conflicts)>0
    assert not review_source(two).eligible


def test_contradicting_a_cell_does_not_turn_into_two_checks_with_opposite_answers():
    raw="值班员允许导出清单。\n\n## 权限表\n"+ALT
    assert review_source(raw).conflicts
    assert ALT not in review_source(raw).eligible


def test_preview_exposes_pending_narrative_with_original_line_number(api):
    c,_=api
    d=preview(c,RAW)
    p=d["action_preview"]
    expected=next((i,s) for i,s in enumerate(RAW.splitlines(),1) if s.startswith("编辑误删"))
    # 预览改为同次分析的下标引用。按下标还原，原文与唯一行号仍须完全相同。
    ref, = p["pending_sources"]
    quote = d["analysis"][ref["section"]][ref["index"]]
    assert quote == expected[1] and d["text"].count(quote) == 1
    assert 1+d["text"].count("\n", 0, d["text"].index(quote)) == expected[0]
    assert len(p["pending_sources"])==p["pending"]
