"""P1-04：金标对照（reference_match）确定性增强回归。

口径（docs/plans/19 收尾任务 P1-04）：
- 完全一致/等价改写 → passed（verdict=exact_match）；
- 非关键差异（新增步骤/字段值变化/措辞改写）→ needs_review（verdict=partial_coverage）；
- 关键内容缺失（步骤语义漂移/预期遗漏/必填字段缺失/断言缺失）→ failed（verdict=critical_missing）；
- 与金标矛盾（同路径断言期望值冲突等）→ failed（verdict=conflict）。
"""
from types import SimpleNamespace

from app.evaluation.metrics import metric_contract, metric_reference


def _functional_snapshot(**overrides):
    snapshot = {
        "case_type": "functional",
        "name": "员工提交请假申请",
        "preconditions": ["员工已登录", "存在审批人"],
        "steps": ["进入请假页面", "填写请假表单", "点击提交"],
        "expected_result": "状态变为已提交，并通知审批人",
        "rule_refs": [{"rule_id": 1, "name": "请假需提前一天", "explicit": True}],
    }
    snapshot.update(overrides)
    return snapshot


def _api_snapshot(**overrides):
    snapshot = {
        "case_type": "api",
        "request": {
            "method": "POST",
            "path": "/v1/leave",
            "path_params": {"id": {"value": "u1"}},
            "query": {"page": 1},
            "headers": {"content-type": "application/json", "authorization": "Bearer t1"},
            "body": {"name": "张三", "days": 2},
        },
        "assertions": [
            {"type": "status_code", "expect": 200, "path": None},
            {"type": "jsonpath", "path": "$.code", "expect": "0"},
        ],
    }
    snapshot.update(overrides)
    return snapshot


def _issue_codes(result: dict) -> list[str]:
    return result["issues"]


# ---------------------------------------------------------------- 功能用例对照


def test_functional_exact_match_passes():
    result = metric_reference(_functional_snapshot(), _functional_snapshot())
    assert result["status"] == "passed"
    assert result["verdict"] == "exact_match"
    assert result["issues"] == []


def test_same_title_but_steps_drift_fails():
    reference = _functional_snapshot(steps=["进入订单页面", "选择商品", "提交订单"])
    snapshot = _functional_snapshot(steps=["进入员工页面", "选择考勤", "提交请假"])
    result = metric_reference(snapshot, reference)
    assert result["status"] == "failed"
    assert any("steps_changed" in code for code in _issue_codes(result))


def test_same_step_count_but_different_semantics_fails():
    reference = _functional_snapshot(steps=["提交请假申请", "审批人审批通过"])
    snapshot = _functional_snapshot(steps=["提交报销申请", "审批人直接拒绝"])
    result = metric_reference(snapshot, reference)
    assert result["status"] == "failed"
    assert any("steps_changed" in code for code in _issue_codes(result))


def test_expected_missing_key_condition_fails():
    reference = _functional_snapshot(expected_result="提交后状态变为已提交并通知审批人张三")
    snapshot = _functional_snapshot(expected_result="提交后状态变为已提交")
    result = metric_reference(snapshot, reference)
    assert result["status"] == "failed"
    assert any("expected" in code for code in _issue_codes(result))


def test_precondition_missing_fails():
    snapshot = _functional_snapshot(preconditions=["员工已登录"])
    result = metric_reference(snapshot, _functional_snapshot())
    assert result["status"] == "failed"
    assert any("preconditions_missing" in code for code in _issue_codes(result))


def test_rule_refs_missing_fails():
    snapshot = _functional_snapshot(rule_refs=[])
    result = metric_reference(snapshot, _functional_snapshot())
    assert result["status"] == "failed"
    assert any("rule_refs_missing" in code for code in _issue_codes(result))


def test_reasonable_rewording_not_failed():
    # 内容等价但措辞不同：判定为部分覆盖（待复核），不得一概判失败
    reference = _functional_snapshot(
        steps=["进入请假页面", "填写请假表单", "点击提交"],
        expected_result="状态变为已提交，并通知审批人",
    )
    snapshot = _functional_snapshot(
        steps=["打开请假页面", "填写请假表单", "确认提交"],
        expected_result="单据提交成功，状态更新为已提交，同时提醒审批人处理",
    )
    result = metric_reference(snapshot, reference)
    assert result["status"] in ("passed", "needs_review"), result
    assert result["status"] != "failed"


def test_extra_step_is_partial_not_failed():
    snapshot = _functional_snapshot(steps=["进入请假页面", "填写请假表单", "点击提交", "确认弹窗提示"])
    result = metric_reference(snapshot, _functional_snapshot())
    assert result["status"] == "needs_review"
    assert result["verdict"] == "partial_coverage"
    assert any("steps_added" in code for code in _issue_codes(result))


def test_title_rewritten_is_partial():
    snapshot = _functional_snapshot(name="员工提交请假申请单")
    result = metric_reference(snapshot, _functional_snapshot(name="员工提交请假申请"))
    assert result["status"] in ("passed", "needs_review")


# ---------------------------------------------------------------- API 用例对照


def test_api_method_changed_fails():
    snapshot = _api_snapshot()
    snapshot["request"]["method"] = "PUT"
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert "method_changed" in _issue_codes(result)


def test_api_path_changed_fails():
    snapshot = _api_snapshot()
    snapshot["request"]["path"] = "/v2/leave"
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert "path_changed" in _issue_codes(result)


def test_api_rendered_path_is_partial():
    reference = _api_snapshot()
    reference["request"]["path"] = "/v1/leave/{id}"
    snapshot = _api_snapshot()
    snapshot["request"]["path"] = "/v1/leave/u1"
    result = metric_reference(snapshot, reference)
    assert result["status"] in ("passed", "needs_review")
    assert result["status"] != "failed"


def test_api_required_body_field_missing_fails():
    snapshot = _api_snapshot()
    snapshot["request"]["body"] = {"name": "张三"}
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert any("body_fields_missing" in code for code in _issue_codes(result))


def test_api_required_query_missing_fails():
    snapshot = _api_snapshot()
    snapshot["request"]["query"] = {}
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert any("query_params_missing" in code for code in _issue_codes(result))


def test_api_body_value_change_is_partial():
    snapshot = _api_snapshot()
    snapshot["request"]["body"] = {"name": "李四", "days": 2}
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "needs_review"
    assert any("body_field_value_changed" in code for code in _issue_codes(result))


def test_api_missing_assertion_fails():
    snapshot = _api_snapshot(assertions=[{"type": "status_code", "expect": 200, "path": None}])
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert any("assertions_missing" in code for code in _issue_codes(result))


def test_api_conflicting_extra_assertion_fails():
    # 与金标同路径但期望值不同的新增断言 → 冲突，不得通过
    snapshot = _api_snapshot()
    snapshot["assertions"].append({"type": "jsonpath", "path": "$.code", "expect": "PAY_1001"})
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "failed"
    assert result["verdict"] == "conflict"
    assert any("assertion_conflict" in code for code in _issue_codes(result))


def test_api_extra_independent_assertion_is_partial():
    snapshot = _api_snapshot()
    snapshot["assertions"].append({"type": "jsonpath", "path": "$.data.id", "expect": "u1"})
    result = metric_reference(snapshot, _api_snapshot())
    assert result["status"] == "needs_review"
    assert any("assertions_added" in code for code in _issue_codes(result))


def test_reference_missing_skipped():
    result = metric_reference(_functional_snapshot(), None)
    assert result["status"] == "skipped"
    assert result["issues"] == ["reference_missing"]


# ---------------------------------------------------------------- 契约指标补强：断言字段白名单


def test_metric_contract_flags_undeclared_assertion_field():
    spec = SimpleNamespace(
        method="post",
        path="/v1/leave",
        params_schema={},
        request_body_schema=None,
        responses={"200": {"schema": {"type": "object", "properties": {"data": {"type": "object"}}}}},
        response_schema={},
        security={},
    )
    snapshot = _api_snapshot()
    snapshot["request"]["path"] = "/v1/leave"
    snapshot["assertions"] = [
        {"type": "status_code", "expect": 200, "path": None},
        {"type": "jsonpath", "path": "$.totalCount", "expect": 1},
    ]
    result = metric_contract(snapshot, spec)
    assert result["status"] == "failed"
    assert any("未在文档声明" in issue for issue in result["issues"])
