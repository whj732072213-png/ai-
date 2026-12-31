"""没有独立判定的校对方向只出一条，保留未拆解的统计和原文。"""
import pytest

from app.casegen.preparation_cases import designs, structured_plan
from app.models import Execution, TestCase
from app.requirement.preparation import preview_text
from tests.test_design_depth import approve_all
from tests.test_design_guidance import prepare, progress
from tests.test_preparation import api


UNSPECIFIED = (
    "库管员必须复核特殊物料清单",
    "操作人员应当复核交接清单",
    "管理员必须核验发运清单",
    "系统必须核对成本分录",
)


@pytest.mark.parametrize("raw", UNSPECIFIED)
def test_unknown_business_steps_do_not_force_names_identifiers_or_repeat_the_same_comparison(raw):
    assert not structured_plan(raw, raw).items
    draft = preview_text(raw + "。", False, with_actions=True)
    panel = draft["action_preview"]
    assert panel["unmapped"] == 1 and panel["planned"] == panel["exploratory"] == 0
    assert panel["gaps"] == [dict(quote=raw, line=1)]
    sheet = draft["sheet"]
    assert len(sheet["scenarios"]) == 1 and "输入" in str(sheet["questions"])
    cases = designs(raw, raw, source=raw + "。")
    assert len(cases) == 1 and cases[0]["expected_result"] == raw
    assert not any(w in str((cases, sheet["scenarios"])) for w in ("同名", "相同姓名", "按编号", "编号不同", "切换对象"))
    assert not any("本项判定" in s for s in cases[0]["steps"])


def test_collect_does_not_present_redundant_suggestions_as_confirmed_coverage(api):
    c, sessions = api
    rid, pts, ids = prepare(api, "。\n".join(UNSPECIFIED) + "。")
    assert len(pts) == len(ids) == len(UNSPECIFIED)
    approve_all(c, pts, ids)
    state = progress(c, rid, collect=True, batch_no=1)
    checks = state["source_coverage"]["checks"]
    assert not checks["covered"] and not checks["planned"]
    assert checks["unmapped"] == checks["unmatched_cases"] == len(ids)
    assert len(state["bundle"]["items"]) == len(ids)
    with sessions() as db:
        assert not db.query(Execution).count()
        assert {r.expected_result for r in db.query(TestCase)} == set(UNSPECIFIED)


@pytest.mark.parametrize(
    "raw",
    [
        "在入职当日建立员工档案",
        "保存时必须检查员工的入职资格",
        "员工可下载本人薪资证明",
        "禁止修改历史明细",
        "可用仓位小于等于 0 时需主管特批",
    ],
)
def test_unsupported_employee_references_cannot_trigger_an_unrelated_device_or_transfer(raw):
    rows = designs(raw, raw, source=raw)
    assert not any(w in str(rows) for w in ("同一候选人", "外部模拟接收端", "逐次替换无效组织"))
