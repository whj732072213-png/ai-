"""T2.2 固定次数循环后端校验与写风险递归（docs/plans/49 1b，与 schema.mjs 双端镜像）。"""
from app.e2e.validation import (
    REPEAT_MAX_TIMES,
    compute_requires_write,
    scenario_has_assertion,
    validate_scenario_steps,
)

CLICK = {"action": "click", "target": {"type": "text", "name": "确认"}}


def _repeat(times=3, steps=None, **extra):
    step = {"action": "repeat", "times": times, "steps": steps if steps is not None else [CLICK]}
    step.update(extra)
    return step


def test_repeat_valid_structures_pass():
    assert validate_scenario_steps([_repeat()]) == []
    with_nested_fields = {
        "action": "repeat",
        "times": 3,
        "steps": [
            {**CLICK, "match": "nth", "index": 0},
            {**CLICK, "when": {"condition": "visible", "target": {"type": "role", "role": "dialog", "name": "可选确认"}}},
        ],
    }
    assert validate_scenario_steps([with_nested_fields]) == []


def test_repeat_invalid_structures_rejected():
    assert any("times" in e for e in validate_scenario_steps([_repeat(times=0)]))
    assert any("times" in e for e in validate_scenario_steps([_repeat(times=REPEAT_MAX_TIMES + 1)]))
    assert any("至少一个子步骤" in e for e in validate_scenario_steps([_repeat(steps=[])]))
    assert any("嵌套 repeat" in e for e in validate_scenario_steps([_repeat(steps=[_repeat()])]))
    assert any("不允许字段" in e for e in validate_scenario_steps([_repeat(target={"type": "text", "name": "x"})]))
    # 子步骤自身的非法结构也会被报告
    bad_sub = _repeat(steps=[{"action": "click", "target": {"type": "bogus", "name": "x"}}])
    assert any("子步骤" in e and "定位器类型不支持" in e for e in validate_scenario_steps([bad_sub]))


def test_repeat_write_risk_recurses_into_sub_steps():
    # 点击「确认」——确认本身是写操作词 → 循环含写词子步骤判写
    assert compute_requires_write([_repeat()]) is True
    assert compute_requires_write([_repeat(steps=[{"action": "click", "target": {"type": "role", "role": "button", "name": "查看"}}])]) is False
    write_sub = {"action": "check", "target": {"type": "role", "role": "checkbox", "name": "全选"}}
    assert compute_requires_write([_repeat(steps=[write_sub])]) is True
    assert compute_requires_write([_repeat(steps=[{"action": "click", "target": {"type": "role", "role": "button", "name": "删除"}}])]) is True


def test_repeat_assertion_recursion():
    assert scenario_has_assertion([_repeat()]) is False
    assert scenario_has_assertion(
        [_repeat(steps=[{"action": "assert_text", "target": {"type": "text", "name": "x"}, "expected": "x"}])]
    ) is True


def test_repeat_times_whitelist_constant():
    assert REPEAT_MAX_TIMES == 20
