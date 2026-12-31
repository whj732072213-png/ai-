"""长规则标题指出原句位置，规则顺序不能冒充行号。"""
import pytest

from app.models import BusinessRule, TestCase, TestPoint
from app.requirement.preparation_rules import _rule_name
from tests.test_design_depth import PARAGRAPH, SYNC, approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api
from tests.test_preparation_generation import create, generate


@pytest.mark.parametrize("text", ["无出处", PARAGRAPH + "。" + PARAGRAPH])
def test_missing_or_ambiguous_position_has_no_line_label(text):
    assert _rule_name(text, PARAGRAPH, 2) == f"规则序号 2 · {PARAGRAPH[:56]}…"


@pytest.mark.parametrize(("prefix", "position"), [
    ("背景：旧系统已下线。\n\n", "原文第 3 行"),
    (SYNC + "。", f"原文第 1 行第 {len(SYNC)+2} 字起"),
    ("背景：已更新。\n" + SYNC + "。\n", "原文第 3 行"),
])
def test_long_heading_uses_exact_position_even_after_background_or_other_rule(api, prefix, position):
    c, sessions = api
    rid, points, cases = prepare(api, prefix + PARAGRAPH + "。")
    with sessions() as db:
        rule = db.query(BusinessRule).filter_by(description=PARAGRAPH).one()
        assert rule.name == f"{position} · {PARAGRAPH[:56]}…"
        point = db.query(TestPoint).filter_by(expected_behavior=PARAGRAPH).one()
        assert point.title.endswith(rule.name)
        assert point.rule_refs[0]["name"] == rule.name
        assert all(item.expected_result == PARAGRAPH for item in db.query(TestCase).filter_by(test_point_id=point.id))
    approve_all(c, points, cases)
    checks = progress(c, rid)["source_coverage"]["checks"]
    assert checks["planned"] == checks["covered"] > 0
    assert {r["line"] for r in checks["rows"] if r["basis"] in PARAGRAPH} == {1 + prefix.count("\n")}


def test_two_long_quotes_with_same_prefix_on_same_line_keep_distinct_titles_and_identifiers(api):
    c, sessions = api
    other = PARAGRAPH.replace("航次被征用", "航次被临时征用")
    assert other[:56] == PARAGRAPH[:56] and other != PARAGRAPH
    rid = create(c, PARAGRAPH + "。" + other + "。")
    generate(c, rid)
    with sessions() as db:
        rules = db.query(BusinessRule).order_by(BusinessRule.id).all()
        assert len(rules) == len({r.fingerprint for r in rules}) == 2
        assert rules[0].name.startswith("原文第 1 行 · ")
        assert rules[1].name.startswith(f"原文第 1 行第 {len(PARAGRAPH)+2} 字起 · ")
        assert {p.expected_behavior for p in db.query(TestPoint)} == {PARAGRAPH, other}


def test_short_and_previously_saved_names_are_not_relabelled(api):
    c, sessions = api
    rid = create(c, SYNC + "。\n" + PARAGRAPH + "。")
    old = f"原文 2 · {PARAGRAPH[:56]}…"
    with sessions() as db:
        assert db.query(BusinessRule).filter_by(description=SYNC).one().name == SYNC
        stored = db.query(BusinessRule).filter_by(description=PARAGRAPH).one()
        stored.name = old
        db.commit()
    generate(c, rid)
    with sessions() as db:
        assert db.query(BusinessRule).filter_by(description=PARAGRAPH).one().name == old
        assert db.query(TestPoint).filter_by(expected_behavior=PARAGRAPH).one().title.endswith(old)
