"""Every recognized check needs an observable result tied to its complete citation."""
import pytest

from app.casegen.preparation_cases import structured_plan
from app.casegen.scenario import local_outcome
from app.models import TestCase
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api
from tests.test_preparation_generation import PRECISION, APPROVAL, CHANGE, LIMIT


DAILY = "同一员工每天只能提交一次出差申请。已撤回的申请"
RACE = "同一场次仅剩一个名额时，两人同时提交，最多一人成功"
MONEY = "失败者不得扣款"
CANCEL = "取消成功后释放名额"


@pytest.mark.parametrize("raw,words", [
    (LIMIT, ["9", "10", "11", "并发", "船方"]),
    (CHANGE, ["9", "10", "11", "并发", "实时"]),
    (DAILY+"不占用次数", ["一份", "不再占用", "次日"]),
    (DAILY+"仍计入次数", ["一份", "仍占用", "次日"]),
    (RACE, ["至多一人"]), (MONEY, ["不得扣款"]), (CANCEL, ["释放"]),
    (PRECISION, ["不收", "四位"]), (APPROVAL, ["已驳回"]),
])
def test_each_specialized_observation_has_its_own_outcome_and_no_invented_guarantees(raw, words):
    quote = raw.rstrip("。")
    items = structured_plan(quote, raw).items
    assert len(items) == len(words)
    for item, word in zip(items, words):
        assert word in item.outcome and item.outcome != quote
        assert item.basis and item.basis in quote
        assert local_outcome(item.instructions()) == item.outcome
        assert not any(m in item.outcome for m in ("一定成功", "必须通过", "必须舍入", "必须恰好一人"))
    assert len({item.outcome for item in items}) == len(words)


@pytest.mark.parametrize("raw", [LIMIT, PRECISION, DAILY+"不占用次数", APPROVAL, RACE])
def test_the_saved_expectation_remains_verbatim_and_observations_survive_handoff(api, raw):
    c, sessions = api
    rid, points, cases = prepare(api, raw)
    assert cases
    with sessions() as db:
        for row in db.query(TestCase):
            assert row.expected_result == row.evidence[0]["quote"] in raw
            assert local_outcome(row.steps)
            assert row.status == "needs_review"
    approve_all(c, points, cases)
    state = progress(c, rid, collect=True)
    checks = state["source_coverage"]["checks"]
    assert checks["covered"] == checks["planned"] == len(cases)
    rows = {i["origin"]["id"]: i["expected"] for i in state["bundle"]["items"]}
    for proof in checks["rows"]:
        assert proof["basis"] in raw and proof["outcome"]
        assert proof["outcome"] in rows[proof["case_id"]]
        assert "本项判定" in rows[proof["case_id"]]
