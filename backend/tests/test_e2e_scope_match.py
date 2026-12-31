"""T1.2 Scope/Match 后端校验（docs/plans/49 1a，与 e2e-runner/src/schema.mjs 双端镜像）。"""
from app.e2e.validation import MATCH_VALUES, SCOPE_TYPES, validate_scenario_steps

BASE = {"action": "click", "target": {"type": "text", "name": "确认"}}


def test_assert_value_supported():
    """断言输入值：合法（target+expected）通过；缺 expected 报错；extract 允许 from=value。"""
    assert validate_scenario_steps([{"action": "assert_value", "target": {"type": "css", "name": "#email"}, "expected": "a@b.c"}]) == []
    errors = validate_scenario_steps([{"action": "assert_value", "target": {"type": "css", "name": "#email"}}])
    assert any("assert_value" in e and "expected" in e for e in errors), errors
    extract_ok = validate_scenario_steps([
        {"action": "assert_value", "target": {"type": "css", "name": "#email"}, "expected": "a@b.c",
         "extract": {"from": "value", "as": "login_email"}},
    ])
    assert extract_ok == [], extract_ok


def test_xpath_locator_supported():
    """XPath 定位类型：合法表达式通过校验；缺少表达式报错（与 runner 双端白名单一致）。"""
    assert validate_scenario_steps([{"action": "click", "target": {"type": "xpath", "name": "//button[@id='save']"}}]) == []
    assert validate_scenario_steps([{"action": "click", "target": {"type": "xpath", "name": "xpath=//div[@class='row']"}}]) == []
    errors = validate_scenario_steps([{"action": "click", "target": {"type": "xpath", "name": ""}}])
    assert any("xpath" in e and "name" in e for e in errors), errors


def test_scope_and_match_whitelists():
    assert SCOPE_TYPES == {"modal", "row", "card", "container"}
    assert MATCH_VALUES == {"unique", "first", "last", "nth"}


def test_valid_scope_and_match_pass():
    for scope_type in SCOPE_TYPES:
        step = {**BASE, "scope": {"type": scope_type, "locator": {"type": "text", "name": "标志"}}}
        assert validate_scenario_steps([step]) == []
    for match in ("unique", "first", "last"):
        assert validate_scenario_steps([{**BASE, "match": match}]) == []
    assert validate_scenario_steps([{**BASE, "match": "nth", "index": 0}]) == []


def test_invalid_match_values_and_index_rejected():
    assert any("match 不支持" in e for e in validate_scenario_steps([{**BASE, "match": "all"}]))
    assert any("match=nth" in e for e in validate_scenario_steps([{**BASE, "match": "nth"}]))
    assert any("match=nth" in e for e in validate_scenario_steps([{**BASE, "match": "nth", "index": -1}]))
    assert any("match=nth" in e for e in validate_scenario_steps([{**BASE, "match": "nth", "index": 1.5}]))


def test_scope_invalid_structure_rejected():
    bogus_type = {**BASE, "scope": {"type": "bogus", "locator": {"type": "text", "name": "x"}}}
    assert any("scope.type" in e for e in validate_scenario_steps([bogus_type]))
    missing_locator = {**BASE, "scope": {"type": "row"}}
    assert any("scope 缺少 locator" in e for e in validate_scenario_steps([missing_locator]))
    bad_locator = {**BASE, "scope": {"type": "row", "locator": {"type": "bogus", "name": "x"}}}
    assert any("scope" in e and "定位器类型不支持" in e for e in validate_scenario_steps([bad_locator]))


def test_scope_match_rejected_on_non_action_actions():
    assert_scope = {
        "action": "assert_visible",
        "target": {"type": "text", "name": "x"},
        "scope": {"type": "row", "locator": {"type": "text", "name": "y"}},
    }
    assert any("scope 只支持" in e for e in validate_scenario_steps([assert_scope]))
    wait_match = {"action": "wait_for", "target": {"type": "text", "name": "x"}, "match": "first"}
    assert any("match 只支持" in e for e in validate_scenario_steps([wait_match]))


def test_scope_does_not_affect_write_heuristic_target_text():
    from app.e2e.validation import compute_requires_write

    step = {
        "action": "click",
        "target": {"type": "role", "role": "button", "name": "删除"},
        "scope": {"type": "row", "locator": {"type": "text", "name": "数据行 2"}},
    }
    assert compute_requires_write([step]) is True  # 行内删除仍是写操作
