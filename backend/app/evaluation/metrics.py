"""AI 评测中心 · 规则型指标（P0：M01–M05）。

原则：可解释、可追溯；不可计算时标记 skipped / null，不得伪造。
"""

import re

VAGUE_PATTERNS = ("正常", "成功", "正确", "符合预期", "无异常", "通过")
VAGUE_BARE_MAX_LEN = 8


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def metric_structure(snapshot: dict) -> dict:
    issues = []
    if not (snapshot.get("name") or "").strip():
        issues.append("empty_title")
    steps = [step for step in (snapshot.get("steps") or []) if (step or "").strip()]
    if not steps:
        issues.append("empty_steps")
    if not (snapshot.get("expected_result") or "").strip():
        issues.append("empty_expected")
    if snapshot.get("case_type") != "functional":
        issues.append("wrong_type")
    if not snapshot.get("requirement_id") and not snapshot.get("test_point_id"):
        issues.append("missing_association")
    return {"code": "structure_completeness", "status": "failed" if issues else "passed", "issues": issues}


def metric_association(snapshot: dict, valid_requirement_ids: set, valid_point_ids: set) -> dict:
    rid = snapshot.get("requirement_id")
    pid = snapshot.get("test_point_id")
    if not rid and not pid:
        return {"code": "association", "status": "failed", "issues": ["no_association"]}
    ok = (rid and rid in valid_requirement_ids) or (pid and pid in valid_point_ids)
    return {"code": "association", "status": "passed" if ok else "failed", "issues": [] if ok else ["invalid_association"]}


def metric_expected_verifiability(snapshot: dict) -> dict:
    expected = (snapshot.get("expected_result") or "").strip()
    if not expected or len(expected) <= 1:
        return {"code": "expected_verifiability", "status": "failed", "issues": ["empty_expected"]}
    if any(pattern in expected for pattern in VAGUE_PATTERNS) and len(expected) <= VAGUE_BARE_MAX_LEN:
        return {"code": "expected_verifiability", "status": "needs_review", "issues": ["vague_expected_result"]}
    return {"code": "expected_verifiability", "status": "passed", "issues": []}


def _duplicate_keys(snapshots: list[dict]) -> list[str]:
    keys = []
    for snapshot in snapshots:
        keys.append(
            _norm(snapshot.get("name"))
            + "|"
            + _norm("".join(snapshot.get("steps") or []))
            + "|"
            + _norm(snapshot.get("expected_result"))
        )
    return keys


def metric_duplicate(snapshots: list[dict]) -> dict:
    keys = _duplicate_keys(snapshots)
    first: dict[str, int] = {}
    duplicates: list[dict] = []
    for index, key in enumerate(keys):
        if key in first:
            duplicates.append({"sample_index": index, "primary_index": first[key]})
        else:
            first[key] = index
    return {"code": "duplicate_detection", "count": len(duplicates), "groups": duplicates}


def metric_traceability(snapshot: dict, valid_requirement_ids: set, point_to_requirement: dict) -> dict:
    rid = snapshot.get("requirement_id")
    pid = snapshot.get("test_point_id")
    if not rid and not pid:
        return {"code": "traceability", "status": "skipped", "issues": ["no_association"]}
    traceable = (rid and rid in valid_requirement_ids) or (
        pid and point_to_requirement.get(pid) in valid_requirement_ids
    )
    return {"code": "traceability", "status": "passed" if traceable else "failed", "issues": [] if traceable else ["not_traceable"]}


def overall_status(results: list[dict]) -> str:
    statuses = [result["status"] for result in results]
    if any(status == "failed" for status in statuses):
        return "failed"
    if any(status == "needs_review" for status in statuses):
        return "needs_review"
    if statuses and all(status == "skipped" for status in statuses):
        return "skipped"
    return "passed"


# ---------------------------------------------------------------- docs/17 阶段三：API 用例 + 金标对照


def metric_contract(snapshot: dict, spec) -> dict:
    """API 用例契约一致性：复用 casegen.contract_guard（方法/路径/参数/必填/断言状态码）；
    契约缺失（无 ApiSpec）标 skipped，不伪造结论。"""
    from app.casegen import contract_guard

    if spec is None:
        return {"code": "contract_conformance", "status": "skipped", "issues": ["spec_missing"]}
    issues = contract_guard.validate_case(spec, snapshot.get("request") or {}, snapshot.get("assertions") or [])
    return {"code": "contract_conformance", "status": "failed" if issues else "passed", "issues": issues}


def metric_request(snapshot: dict) -> dict:
    request = snapshot.get("request") or {}
    issues = []
    if not request.get("method"):
        issues.append("empty_method")
    if not request.get("path"):
        issues.append("empty_path")
    return {"code": "request_completeness", "status": "failed" if issues else "passed", "issues": issues}


def _canonical_assertions(assertions) -> set[str]:
    import json

    result = set()
    for assertion in assertions or []:
        if not isinstance(assertion, dict):
            continue
        result.add(
            json.dumps(
                {
                    "type": assertion.get("type"),
                    "path": assertion.get("path"),
                    "expect": assertion.get("expect"),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    return result


def metric_reference(snapshot: dict, reference: dict | None) -> dict:
    """金标对照：目标用例 vs 人工金标参考快照（docs/17 阶段三）。
    功能：标题/步骤数/预期结果；API：方法/路径/断言集合。参考缺失标 skipped。"""
    if not reference:
        return {"code": "reference_match", "status": "skipped", "issues": ["reference_missing"]}
    issues: list[str] = []
    if snapshot.get("case_type") == "api":
        if _norm((snapshot.get("request") or {}).get("method")) != _norm((reference.get("request") or {}).get("method")):
            issues.append("method_changed")
        if _norm((snapshot.get("request") or {}).get("path")) != _norm((reference.get("request") or {}).get("path")):
            issues.append("path_changed")
        current = _canonical_assertions(snapshot.get("assertions"))
        golden = _canonical_assertions(reference.get("assertions"))
        missing = golden - current
        if missing:
            issues.append(f"assertions_missing:{len(missing)}")
    else:
        if _norm(snapshot.get("name")) != _norm(reference.get("name")):
            issues.append("title_changed")
        current_steps = len([step for step in (snapshot.get("steps") or []) if (step or "").strip()])
        golden_steps = len([step for step in (reference.get("steps") or []) if (step or "").strip()])
        if current_steps < golden_steps:
            issues.append("steps_missing")
        expected_current = _norm(snapshot.get("expected_result"))
        expected_golden = _norm(reference.get("expected_result"))
        if expected_golden and expected_current != expected_golden and expected_golden not in expected_current:
            issues.append("expected_changed")
    return {"code": "reference_match", "status": "failed" if issues else "passed", "issues": issues}
