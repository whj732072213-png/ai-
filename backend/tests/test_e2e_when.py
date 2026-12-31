"""T2.1 条件执行 when 后端校验（docs/plans/49 1b，与 schema.mjs 双端镜像）。"""
from app.e2e.validation import WHEN_CONDITIONS, validate_scenario_steps

BASE = {"action": "click", "target": {"type": "text", "name": "确认"}}


def test_when_conditions_whitelist():
    assert WHEN_CONDITIONS == {"visible", "not_visible", "exists", "count_gt", "count_eq"}


def test_when_valid_structures_pass():
    for condition in WHEN_CONDITIONS:
        when = {"condition": condition}
        if condition in ("count_gt", "count_eq"):
            when["count"] = 1
        assert validate_scenario_steps([{**BASE, "when": when}]) == []
    with_target = {
        **BASE,
        "when": {"condition": "visible", "target": {"type": "role", "role": "dialog", "name": "可选确认"}},
    }
    assert validate_scenario_steps([with_target]) == []


def test_when_invalid_structures_rejected():
    assert any("when.condition" in e for e in validate_scenario_steps([{**BASE, "when": {"condition": "bogus"}}]))
    assert any("count" in e for e in validate_scenario_steps([{**BASE, "when": {"condition": "count_gt"}}]))
    assert any("count" in e for e in validate_scenario_steps([{**BASE, "when": {"condition": "count_eq", "count": -1}}]))
    assert any("when 必须是对象" in e for e in validate_scenario_steps([{**BASE, "when": "visible"}]))
    bad_target = {**BASE, "when": {"condition": "visible", "target": {"type": "bogus", "name": "x"}}}
    assert any("when" in e and "定位器类型不支持" in e for e in validate_scenario_steps([bad_target]))


def test_when_rejected_on_non_action_actions():
    assert_visible = {
        "action": "assert_visible",
        "target": {"type": "text", "name": "x"},
        "when": {"condition": "visible"},
    }
    assert any("when 只支持" in e for e in validate_scenario_steps([assert_visible]))


def test_when_does_not_change_write_detection():
    from app.e2e.validation import compute_requires_write

    # 「确认」本身是写操作词 → when 只是条件，不改变既有判定（含 when 的写动作仍判写）
    assert compute_requires_write([{**BASE, "when": {"condition": "visible"}}]) is True
    # 只读文案 + when → 仍只读
    read_step = {
        "action": "click",
        "target": {"type": "role", "role": "button", "name": "查看详情"},
        "when": {"condition": "visible", "target": {"type": "text", "name": "可选弹窗"}},
    }
    assert compute_requires_write([read_step]) is False
