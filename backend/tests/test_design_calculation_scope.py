"""A mixed source may state different rounding policies for different metrics."""
import pytest

from app.models import Requirement
from app.requirement.ambiguity import detect_rounding_conflicts
from app.requirement.preparation_rules import review_source
from tests.test_design_calculation_inputs import DAILY, LEAVE, CAPACITY, PAY, EXTRA, HOURS, REFUND, DUE
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api


def conflicts(*lines):
    return detect_rounding_conflicts([Requirement(id=i,title="",description=text) for i,text in enumerate(lines,1)])


def test_multiple_formulas_do_not_share_a_single_rounding_rule(api):
    c,_=api
    rules=[DUE, REFUND, CAPACITY, LEAVE, PAY, DAILY, HOURS, EXTRA]
    raw="。\n".join(rules)+"。"
    assert not conflicts(*rules)
    state = review_source(raw)
    assert state.eligible == rules and not state.conflicts
    rid,points,ids = prepare(api,raw)
    assert len(points) == 8 and len(ids)>=16
    approve_all(c,points,ids)
    report = progress(c,rid)["source_coverage"]
    assert report["checks"]["covered"] == len(ids)
    assert report["eligible"] == report["covered"] == 8


def test_only_the_metric_with_two_rounding_modes_pauses():
    lower = DAILY.replace("四舍五入保留两位小数", "向下取整")
    notes=conflicts(DAILY, LEAVE, lower)
    assert len(notes) == 1
    assert notes[0]["requirement_ids"] == [1,3]
    state=review_source("。".join([DAILY,LEAVE,lower]))
    assert state.eligible == [LEAVE] and set(state.pending)=={DAILY,lower}


@pytest.mark.parametrize("extra", ["结果向下取整","实发工资向下取整到分","系统按向下取整计算工资"])
def test_unscoped_rounding_notes_still_require_clarification(extra):
    assert conflicts(DAILY,extra)


def test_conflicting_precisions_remain_ambiguous_even_when_rounding_style_agrees():
    other=DAILY.replace("两位","三位")
    assert not review_source(DAILY+"。"+other).eligible
    assert not conflicts(LEAVE,DAILY,DAILY)
