"""参数化数据模板后端单测（docs/plans/49 T1.1）。

共享 case 表：读取 e2e-runner/tests/fixtures/template-cases.json（JS 端同源），
保证双端对日期运算与模板语法的理解一致（独立评审 P1-2）。
后端职责 = 静态校验（保存/审核前第二道门）+ 求值语义锁定（不参与 Runner 执行）。
"""
import json
from datetime import date
from pathlib import Path

from app.e2e.templates import (
    TEMPLATE_FUNCTIONS,
    apply_date_offset,
    function_arg_error,
    parse_template,
    template_issues,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CASES_FILE = REPO_ROOT / "e2e-runner" / "tests" / "fixtures" / "template-cases.json"
CASES = json.loads(CASES_FILE.read_text(encoding="utf-8"))


def _wrap(expr: str) -> str:
    return f"${{{expr}}}"


def test_shared_date_case_table():
    assert CASES["dateCases"], "共享 case 表为空——两端一致性失去锁点"
    for item in CASES["dateCases"]:
        result = apply_date_offset(date.fromisoformat(item["base"]), item["expr"]).isoformat()
        assert result == item["expected"], f"{item['base']} {item['expr']} → {result} ≠ {item['expected']}"


def test_shared_valid_template_case_table():
    for expr in CASES["validTemplates"]:
        assert template_issues(_wrap(expr)) == [], f"{expr} 应判合法"


def test_shared_invalid_template_case_table():
    for expr in CASES["invalidTemplates"]:
        assert template_issues(_wrap(expr)), f"{expr} 应判非法"


def test_parse_template_function_priority_and_variables():
    assert parse_template("uuid") == ("function", "uuid", "")
    assert parse_template("rand:6") == ("function", "rand", "6")
    assert parse_template("my_var") == ("variable", "my_var", "")
    assert parse_template("bad-name") is None
    assert parse_template("date:") is None
    assert parse_template(":x") is None


def test_function_arg_errors():
    assert function_arg_error("uuid", "") is None
    assert "不接受参数" in function_arg_error("uuid", "1")
    assert function_arg_error("rand", "6") is None
    assert "1..12" in function_arg_error("rand", "0")
    assert "1..12" in function_arg_error("rand", "13")
    assert function_arg_error("date", "today") is None
    assert function_arg_error("date", "+1M") is None
    assert "today" in function_arg_error("date", "+1X")
    assert function_arg_error("pad", "7,3") is None
    assert function_arg_error("pad", "7,3,0") is None
    assert "value,length" in function_arg_error("pad", "7")
    assert "单字符" in function_arg_error("pad", "7,3,00")
    assert "需要参数" in function_arg_error("upper", "")


def test_template_issues_scans_text_only():
    assert template_issues("合同_${uuid} 与 ${rand:6}") == []
    assert template_issues("${unknown:1}") == ["模板语法非法: ${unknown:1}（只支持白名单函数 uuid/rand/date/seq/pad/upper/lower 或变量名）"]
    assert template_issues("${rand:99}") == ["模板 rand 参数非法: rand 位数必须在 1..12"]
    assert template_issues("普通文本无模板") == []
    assert template_issues("") == []
    assert template_issues(None) == []


def test_template_functions_whitelist_is_closed():
    assert set(TEMPLATE_FUNCTIONS) == {"uuid", "rand", "date", "seq", "pad", "upper", "lower"}


# ---------------------------------------------------------------- 校验器接入

def test_validate_scenario_steps_rejects_invalid_templates():
    from app.e2e.validation import validate_scenario_steps

    errors = validate_scenario_steps(
        [
            {"action": "navigate", "url": "/x"},
            {"action": "fill", "target": {"type": "label", "name": "员工姓名"}, "value": "${bad_fn:1}"},
        ]
    )
    assert any("模板" in error for error in errors)

    errors = validate_scenario_steps(
        [{"action": "fill", "target": {"type": "label", "name": "编号"}, "value": "${rand:99}"}]
    )
    assert any("rand" in error for error in errors)


def test_validate_scenario_steps_accepts_valid_templates():
    from app.e2e.validation import validate_scenario_steps

    steps = [
        {"action": "navigate", "url": "/x"},
        {"action": "fill", "target": {"type": "label", "name": "员工姓名"}, "value": "员工_${uuid}_${date:today}_${seq}"},
        {"action": "assert_text", "target": {"type": "text", "name": "员工_${uuid}"}, "expected": "员工_${uuid}"},
        {"action": "wait_for", "target": {"type": "text", "name": "列表项_${rand:6}"}, "state": "visible"},
    ]
    assert validate_scenario_steps(steps) == []
