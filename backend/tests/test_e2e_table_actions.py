"""T1.3 表格/弹窗动作后端校验与写门禁（docs/plans/49 1a，与 schema.mjs 双端镜像）。"""
from app.e2e.validation import (
    ACTIONS,
    ALWAYS_WRITE_ACTIONS,
    compute_requires_write,
    validate_scenario_steps,
)


def test_new_actions_in_whitelist():
    for action in ("check", "uncheck", "check_table_row", "click_table_row", "select_modal_row", "check_all_visible"):
        assert action in ACTIONS


def test_new_action_valid_structures_pass():
    assert validate_scenario_steps([{"action": "check", "target": {"type": "role", "role": "checkbox", "name": "全选"}}]) == []
    assert validate_scenario_steps([{"action": "uncheck", "target": {"type": "role", "role": "checkbox", "name": "全选"}}]) == []
    assert validate_scenario_steps([{"action": "check_table_row", "row": {"type": "text", "name": "张三"}}]) == []
    assert (
        validate_scenario_steps(
            [{"action": "check_table_row", "row": {"type": "text", "name": "张三"}, "target": {"type": "css", "name": ".row-check"}}]
        )
        == []
    )
    assert (
        validate_scenario_steps(
            [
                {
                    "action": "click_table_row",
                    "row": {"type": "text", "name": "张三"},
                    "target": {"type": "role", "role": "button", "name": "删除"},
                }
            ]
        )
        == []
    )
    assert validate_scenario_steps([{"action": "select_modal_row", "target": {"type": "text", "name": "政策包 B"}}]) == []
    assert (
        validate_scenario_steps(
            [
                {
                    "action": "select_modal_row",
                    "target": {"type": "text", "name": "政策包 B"},
                    "modal": {"type": "text", "name": "选择政策包"},
                }
            ]
        )
        == []
    )
    assert validate_scenario_steps([{"action": "check_all_visible"}]) == []
    assert (
        validate_scenario_steps(
            [
                {
                    "action": "check_all_visible",
                    "target": {"type": "css", "name": ".row-check"},
                    "scope": {"type": "container", "locator": {"type": "css", "name": "table"}},
                }
            ]
        )
        == []
    )


def test_new_action_invalid_structures_rejected():
    assert any("缺少 row" in e for e in validate_scenario_steps([{"action": "check_table_row", "target": {"type": "text", "name": "x"}}]))
    assert any(
        "click_table_row 缺少 target" in e
        for e in validate_scenario_steps([{"action": "click_table_row", "row": {"type": "text", "name": "x"}}])
    )
    assert any(
        "select_modal_row 缺少 target" in e
        for e in validate_scenario_steps([{"action": "select_modal_row", "modal": {"type": "text", "name": "x"}}])
    )
    assert any(
        "match 只支持" in e
        for e in validate_scenario_steps([{"action": "check_all_visible", "match": "first"}])
    )
    assert any(
        "match 只支持" in e
        for e in validate_scenario_steps(
            [{"action": "check_table_row", "row": {"type": "text", "name": "x"}, "match": "nth", "index": 0}]
        )
    )


def test_new_actions_are_unconditionally_write():
    """T1.3 独立评审 P1-3：勾选/行内点击/弹窗选行无法确认只读语义 → 一律按写处理。"""
    for action, step in [
        ("check", {"action": "check", "target": {"type": "role", "role": "checkbox", "name": "全选"}}),
        ("uncheck", {"action": "uncheck", "target": {"type": "role", "role": "checkbox", "name": "全选"}}),
        ("check_table_row", {"action": "check_table_row", "row": {"type": "text", "name": "张三"}}),
        (
            "click_table_row",
            {"action": "click_table_row", "row": {"type": "text", "name": "张三"}, "target": {"type": "role", "role": "button", "name": "查看"}},
        ),
        ("select_modal_row", {"action": "select_modal_row", "target": {"type": "text", "name": "政策包 A"}}),
        ("check_all_visible", {"action": "check_all_visible"}),
    ]:
        assert compute_requires_write([step]) is True, f"{action} 必须按写操作处理"
    # 只读语义的既有动作仍按文案判定（如「查看」按钮 click 不含写词 → 只读）
    assert compute_requires_write([{"action": "click", "target": {"type": "role", "role": "button", "name": "查看"}}]) is False


def test_always_write_actions_whitelist_closed():
    assert ALWAYS_WRITE_ACTIONS == {
        "check",
        "uncheck",
        "check_table_row",
        "click_table_row",
        "select_modal_row",
        "check_all_visible",
    }
