"""局部实验判定必须明确。整句取证不得让模拟的双分支绕过审查。"""
import pytest

from app.casegen.functional import FunctionalCase, _validate_case
from app.casegen.preparation_cases import structured_plan
from app.models import TestCase
from tests.test_design_calculation_inputs import DAILY, DUE, EXTRA, LEAVE, OVERTIME
from tests.test_design_event_boundaries import APPEAL
from tests.test_design_guidance import prepare
from tests.test_design_text_contracts import MODE, TRUE
from tests.test_preparation import api


@pytest.mark.parametrize("raw",[DAILY,DUE,EXTRA,LEAVE,OVERTIME,TRUE,MODE,APPEAL])
def test_local_fact_or_calculated_amount_has_one_decision_even_if_the_quote_contains_more(api,raw):
    c,sessions=api
    _,points,ids=prepare(api,raw+"。")
    assert len(points)==1 and len(ids)>=2
    with sessions() as db:
        for row in db.query(TestCase):
            assert row.status=="needs_review"
            assert row.expected_result==raw
            assert not any("条件分支" in msg for msg in row.quality_issues)
            if row.reasoning_type=="unknown":
                assert "待确认" in str(row.quality_issues)


@pytest.mark.parametrize("raw",[DAILY,TRUE,MODE,APPEAL])
@pytest.mark.parametrize("bad",["如果异常可以退回。","可能报错。","取消或成功。","待确认。","二者择一。"])
def test_real_branch_in_local_decision_cannot_be_suppressed(raw,bad):
    row=next(x for x in structured_plan(raw,raw).items if x.outcome)
    example=FunctionalCase(**row.case(raw,raw))
    example.steps[-1]+=bad
    assert "条件分支" in str(_validate_case(example,verified_quote=raw))


def test_external_claim_or_deceptive_status_remains_reviewable():
    for raw in (MODE,"结果二者互斥，也可能分别生效。","汇总进入待确认状态，也可能直接跳过。"):
        case=FunctionalCase(title="演练模式",steps=["尝试任意模式","本项判定　只能选择一个"],expected_result=raw)
        assert any("条件分支" in w for w in _validate_case(case))
