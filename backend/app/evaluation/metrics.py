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
