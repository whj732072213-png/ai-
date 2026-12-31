"""用同一张申请从自然日试算走到实际流转和生效清单。其他章节、对象和待核规则不能借用。"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.casegen.preparation_cases import structured_plan
from tests.test_design_application_flow import RAW, QUOTES
from tests.test_preparation import api, preview


def verify_interval(data, instructions):
    value = Decimal(data["输入"])
    first = date.fromisoformat(data["起日"])
    last = date.fromisoformat(data["末日"])
    days = [Decimal(x) for x in data["逐日天数"]]
    assert len(days) == (last - first).days + 1
    assert sum(days) == value and set(days) <= {Decimal(".5"), 1}
    assert first.weekday() == 4 and first.isoformat() in instructions and last.isoformat() in instructions
    assert "逐日" in instructions and "编号" in instructions and "周末" in instructions
    assert "半天" in instructions if value % 1 else "整日" in instructions
    return value


def test_hr_calendar_stays_in_scope_across_splitting(api):
    c, _ = api
    for src in [RAW, RAW[RAW.index("# 请假管理") :]]:
        checks = preview(c, src)["action_preview"]["rows"]
        assert len(checks) == (20 if src == RAW else 10)
        rows = [r for r in checks if r["basis"] in QUOTES[5:7]]
        assert len(rows) == 5
        for row in rows:
            value = verify_interval(row["data"], "".join(row["steps"]))
            assert row["basis"] in src.splitlines()[row["line"] - 1]
            if row["basis"] == QUOTES[5]:
                assert row["data"]["适用此条件"] == (value > 3)
                assert "审批明细" in str(row["steps"]) and "试算" in str(row["steps"])
            else:
                assert value == Decimal("3.5")
                assert row["data"]["处理人"] == "HR"
                assert QUOTES[5] in row["setup"] and QUOTES[7] in row["setup"]
                assert "对照" in row["outcome"] and "不生效" in row["outcome"]
                assert "开始" in str(row["steps"]) and "同一" in str(row["steps"])


@pytest.mark.parametrize(
    "topic,role,limit,comparison,hit",
    [
        ("调休", "片区主管", "五", "超过", "5.5"),
        ("出差", "主管", "2.5", "达到", "2.5"),
        ("休假", "经理", "2", "大于", "2.5"),
    ],
)
def test_joint_rules_use_actual_person_subject_and_operator(topic, role, limit, comparison, hit):
    boundary = f"{topic}{comparison}{limit}天的，需要{role}二次审核"
    effect = f"未经二次审核通过的{topic}申请不生效"
    cal = f"{topic}天数按自然日计算，最小单位为0.5天"
    src = "。\n".join([boundary, effect, cal])
    examples = structured_plan(effect, src).items
    assert len(examples) == 2
    assert {r.data["状态"] for r in examples} == {"待处理", "已驳回"}
    for r in examples:
        assert verify_interval(r.data, "".join(r.steps)) == Decimal(hit)
        assert r.data["处理人"] == role and role in "".join(r.steps)
        assert "HR" not in str(r) and "请假" not in str(r)
        assert r.basis == effect and "不生效" in r.outcome


@pytest.mark.parametrize(
    "before,after",
    [
        (QUOTES[5].replace("请假", "调休"), QUOTES[7]),
        (QUOTES[5].replace("二次", "再次"), QUOTES[7]),
        (QUOTES[5].replace("需要", "无需"), QUOTES[7]),
        (QUOTES[5].replace("三", "三十"), QUOTES[7]),
        (QUOTES[5], QUOTES[7].replace("半", "一")),
        (QUOTES[5], "旧版：\n" + QUOTES[7]),
        ("旧版：" + QUOTES[5], QUOTES[7]),
        ("示例：" + QUOTES[5], QUOTES[7]),
        ("# 另一业务\n" + QUOTES[5] + "。\n# 请假管理\n", QUOTES[7]),
        (QUOTES[5], QUOTES[7] + "。\n" + QUOTES[5].replace("HR", "老板")),
        (QUOTES[5], QUOTES[7] + "。\n" + QUOTES[5].replace("三", "六")),
        (QUOTES[5], QUOTES[7] + "。\n但试用期员工除外"),
        (QUOTES[5], QUOTES[7] + "。\n待确认：节假日算几天？"),
        (QUOTES[5], QUOTES[7] + "。\n请假按工作日计算"),
    ],
)
def test_do_not_manufacture_joint_inputs(before, after):
    src = before + "。\n" + QUOTES[6] + "。\n" + after
    examples = structured_plan(QUOTES[6], src).items
    assert len(examples) == 2
    assert all("输入" not in r.data and "起日" not in r.data and "HR" not in str(r) for r in examples)


@pytest.mark.parametrize("prefix", ["未达到", "尚未达到", "不曾达到", "未曾达到", "没有达到", "未能达到", "预计达到", "可能达到"])
def test_negative_and_uncertain_are_not_positive_review_examples(prefix):
    from app.requirement.application_claims import application

    assert not application(f"调休{prefix}3天的，需要主管二次审核")


def test_single_day_lead_uses_two_adjacent_workdays_and_unit_setup_has_no_weekend_instruction():
    sample = structured_plan(QUOTES[4]).items[0]
    for key in ("开始日", "提交日"):
        assert date.fromisoformat(sample.data[key]).weekday() < 5
    fractions = [r for r in structured_plan(QUOTES[-1]).items if "时长" in r.data]
    assert len(fractions) == 2 and all("按整日" not in r.setup for r in fractions)


@pytest.mark.parametrize("extra", ["请假按工作日计算", "请假期间周末不计入", "待确认：节假日算几天？", "但调班日除外"])
def test_no_calendar_boundary_when_day_definition_is_disputed(extra):
    rows = structured_plan(QUOTES[5], RAW + "\n" + extra).items
    assert not any("逐日天数" in r.data for r in rows)
