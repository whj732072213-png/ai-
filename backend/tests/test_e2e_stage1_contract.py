"""阶段一 T2（2026-12-11）：E2E DSL 三层契约——后端侧测试。

跨层 fixture（e2e-runner/tests/fixtures/stage1-contract.json）由前端 serializeSteps
最终保存格式生成，同一 JSON 同时交给后端 validate_scenario_steps 与 Node
validateScenario 校验（Node 侧对应断言见 e2e-runner/tests/schema.test.mjs），
不 mock 被测的序列化/校验函数。
"""
import json
from pathlib import Path

from app.e2e.validation import validate_scenario_steps

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "e2e-runner"
    / "tests"
    / "fixtures"
    / "stage1-contract.json"
)


def _load_fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_assert_value_extract_from_value_accepted():
    """assert_value + expected + extract.from=value 接受（前端最终保存格式）。"""
    errors = validate_scenario_steps(
        [
            {
                "action": "assert_value",
                "target": {"type": "css", "name": ".status-input"},
                "expected": "已生效",
                "exact": True,
                "extract": {"from": "value", "as": "savedValue"},
            }
        ]
    )
    assert errors == [], errors


def test_assert_value_extract_from_non_value_rejected():
    errors = validate_scenario_steps(
        [
            {
                "action": "assert_value",
                "target": {"type": "css", "name": ".status-input"},
                "expected": "x",
                "extract": {"from": "text", "as": "savedValue"},
            }
        ]
    )
    assert any("extract.from" in e for e in errors)


def test_unknown_field_on_regular_action_rejected_e2e_016():
    """click 携带 schema 未定义字段 → 拒绝，信息含步骤序号与字段名（E2E_016）。"""
    errors = validate_scenario_steps(
        [{"action": "click", "target": {"type": "text", "name": "确认"}, "foo": "bar"}]
    )
    assert any("第 1 步" in e and "foo" in e and "E2E_016" in e for e in errors), errors


def test_unknown_field_rejected_across_actions():
    cases = [
        {"action": "fill", "target": {"type": "label", "name": "x"}, "value": "v", "bogus": 1},
        {"action": "wait_for", "target": {"type": "text", "name": "x"}, "extra": True},
        {"action": "assert_visible", "target": {"type": "text", "name": "x"}, "nope": 1},
        {"action": "navigate", "url": "/", "target": {"type": "text", "name": "x"}},
    ]
    for step in cases:
        errors = validate_scenario_steps([step])
        assert any("不允许字段" in e for e in errors), (step, errors)


def test_repeat_unknown_field_keeps_specific_message():
    errors = validate_scenario_steps(
        [
            {
                "action": "repeat",
                "times": 2,
                "steps": [{"action": "click", "target": {"type": "text", "name": "x"}}],
                "foo": 1,
            }
        ]
    )
    assert any("repeat 步骤不允许字段: foo" in e for e in errors), errors


def test_specific_messages_for_known_misplaced_fields_preserved():
    """scope/match/when/extract 放错动作仍走专属报错（不降级为未知字段报错）。"""
    assert any(
        "when 只支持" in e
        for e in validate_scenario_steps(
            [{"action": "assert_visible", "target": {"type": "text", "name": "x"}, "when": {"condition": "visible"}}]
        )
    )
    assert any(
        "match 只支持" in e
        for e in validate_scenario_steps(
            [{"action": "wait_for", "target": {"type": "text", "name": "x"}, "match": "first"}]
        )
    )
    assert any(
        "assert_hidden 不接受 expected 字段" in e
        for e in validate_scenario_steps([{"action": "assert_hidden", "target": {"type": "text", "name": "x"}, "expected": "y"}])
    )


def test_cross_layer_fixture_same_verdicts_as_node():
    """跨层 fixture：合法场景后端接受；未知字段场景后端拒绝（与 Node 同源判定）。"""
    fixture = _load_fixture()
    assert validate_scenario_steps(fixture["valid_scenario"]["steps"]) == []
    errors = validate_scenario_steps(fixture["invalid_unknown_field"]["steps"])
    assert any("第 1 步" in e and "foo" in e and "E2E_016" in e for e in errors), errors


def test_url_extraction_and_early_returns_follow_the_runner_contract():
    valid = {"action": "assert_url", "expected": "/ready", "extract": {"from": "url", "as": "page_url"}}
    assert validate_scenario_steps([valid]) == []
    for invalid in [
        {**valid, "extract": {"from": "value", "as": "url"}},
        {**valid, "extract": {"from": "url", "as": "9bad"}},
        {**valid, "extract": None},
        {"action": "navigate", "url": "/ready", "extract": valid["extract"]},
        {"action": "reload", "extract": valid["extract"]},
        {"action": "check_all_visible", "extract": valid["extract"]},
        {"action": "check_table_row", "row": {"type": "text", "name": "订单"}, "extract": valid["extract"]},
    ]:
        errors = validate_scenario_steps([invalid])
        assert any("extract" in issue for issue in errors), (invalid, errors)
        nested = {"action": "repeat", "times": 2, "steps": [valid, invalid]}
        assert any("子步骤 2" in issue and "extract" in issue for issue in validate_scenario_steps([nested]))


def test_numeric_boundaries_same_in_main_children_and_cleanup():
    from app.e2e.validation import validate_scenario_structure

    click = {"action": "click", "target": {"type": "text", "name": "查看"}}
    for value in [False, True, None, "1", -1, 0.5, 0, 1, 20, 21, 2**53]:
        whole = type(value) is int and 0 <= value <= 2**53 - 1
        for row, valid in [
            ({"action": "repeat", "times": value, "steps": [click]}, whole and 1 <= value <= 20),
            ({**click, "match": "nth", "index": value}, whole),
            ({**click, "when": {"condition": "count_eq", "count": value}}, whole),
            ({**click, "when": {"condition": "count_gt", "count": value}}, whole),
            ({**click, "action": "assert_count", "expected": value}, whole),
        ]:
            assert (not validate_scenario_steps([row])) == valid, row
            cleanup = validate_scenario_structure([click], [row])
            if row["action"] == "repeat":
                # 循环容器只用于主体。清理中既要报告次数非法，也要说明不支持循环。
                assert any("清理第 1 步" in msg and "循环" in msg for msg in cleanup)
                assert any("times" in msg for msg in cleanup) == (not valid)
            else:
                assert (not cleanup) == valid, row
                if not valid:
                    assert any("清理第 1 步" in msg for msg in cleanup), cleanup
            if row["action"] != "repeat":
                loop = {"action": "repeat", "times": 2, "steps": [click, row]}
                assert (not validate_scenario_structure([loop], [])) == valid
                if not valid:
                    assert any("子步骤 2" in reason for reason in validate_scenario_steps([loop]))
