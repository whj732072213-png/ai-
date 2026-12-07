"""AI 评测中心 · 规则型指标（P0：M01–M05）。

原则：可解释、可追溯；不可计算时标记 skipped / null，不得伪造。
"""

import json
import re

from app.casegen.assertion_guard import normalize_jsonpath
from app.quality.evidence_support import dice_score, tokens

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


# ---------------------------------------------------------------- docs/plans/29 阶段 1：需求/测试点链指标

VAGUE_EXPECTED_HINTS = ("待定", "TBD", "视情况", "按需", "酌情", "相关处理", "适当")


def _norm_quote_in(quote: str, text: str) -> bool:
    normalized_quote = re.sub(r"\s+", "", quote)
    return bool(normalized_quote) and normalized_quote in re.sub(r"\s+", "", text or "")


def metric_requirement_structure(snapshot: dict) -> dict:
    title = (snapshot.get("title") or "").strip()
    description = (snapshot.get("description") or "").strip()
    priority = snapshot.get("priority")
    if not title or not description:
        return {"code": "structure", "status": "failed", "issues": ["title_or_description_empty"]}
    if priority is not None and priority not in {"P0", "P1", "P2", "P3"}:
        return {"code": "structure", "status": "failed", "issues": ["priority_invalid"]}
    return {"code": "structure", "status": "passed", "issues": []}


def metric_requirement_evidence(snapshot: dict, doc_texts: dict[int, str]) -> dict:
    quotes = [q for q in (snapshot.get("evidence") or []) if isinstance(q, str) and q.strip()]
    if not quotes:
        return {"code": "evidence_traceable", "status": "needs_review", "issues": ["no_evidence"]}
    doc_id = snapshot.get("document_id")
    text = doc_texts.get(doc_id, "") if doc_id is not None else ""
    missing = [q for q in quotes if not _norm_quote_in(q, text)]
    if missing:
        return {"code": "evidence_traceable", "status": "failed", "issues": ["quote_not_in_source"]}
    return {"code": "evidence_traceable", "status": "passed", "issues": []}


def metric_requirement_state(snapshot: dict) -> dict:
    reasoning = snapshot.get("reasoning_type")
    review_status = snapshot.get("review_status")
    if reasoning in ("inferred", "unknown") and review_status != "needs_review":
        return {"code": "state_consistency", "status": "failed", "issues": ["state_inconsistent"]}
    return {"code": "state_consistency", "status": "passed", "issues": []}


def metric_testpoint_structure(snapshot: dict) -> dict:
    if not (snapshot.get("title") or "").strip():
        return {"code": "structure", "status": "failed", "issues": ["title_empty"]}
    return {"code": "structure", "status": "passed", "issues": []}


def metric_testpoint_association(snapshot: dict, valid_requirement_ids: set, rule_ids_by_requirement: dict) -> dict:
    rid = snapshot.get("requirement_id")
    if not rid or rid not in valid_requirement_ids:
        return {"code": "association", "status": "failed", "issues": ["no_association"]}
    valid_rules = rule_ids_by_requirement.get(rid, set())
    for ref in snapshot.get("rule_refs") or []:
        rule_id = ref.get("rule_id") if isinstance(ref, dict) else None
        if not isinstance(rule_id, int) or rule_id not in valid_rules:
            return {"code": "association", "status": "failed", "issues": ["rule_refs_invalid"]}
    return {"code": "association", "status": "passed", "issues": []}


def metric_testpoint_expected(snapshot: dict) -> dict:
    expected = (snapshot.get("expected_behavior") or "").strip()
    if not expected:
        return {"code": "expected_verifiable", "status": "needs_review", "issues": ["empty_expected"]}
    if any(hint in expected for hint in VAGUE_EXPECTED_HINTS):
        return {"code": "expected_verifiable", "status": "needs_review", "issues": ["vague_expected"]}
    return {"code": "expected_verifiable", "status": "passed", "issues": []}


def _duplicate_by_key(snapshots: list[dict], key_fn) -> dict:
    first: dict[str, int] = {}
    duplicates: list[dict] = []
    for index, snapshot in enumerate(snapshots):
        key = key_fn(snapshot)
        if key in first:
            duplicates.append({"sample_index": index, "primary_index": first[key]})
        else:
            first[key] = index
    return {"code": "duplicate", "count": len(duplicates), "groups": duplicates}


def metric_requirement_duplicate(snapshots: list[dict]) -> dict:
    return _duplicate_by_key(snapshots, lambda s: _norm((s.get("title") or "") + "|" + _norm(s.get("module_name") or "")))


def metric_testpoint_duplicate(snapshots: list[dict]) -> dict:
    return _duplicate_by_key(snapshots, lambda s: _norm(str(s.get("requirement_id") or "") + "|" + _norm(s.get("title") or "")))


# ---------------------------------------------------------------- docs/plans/17 阶段三：API 用例 + 金标对照


def metric_contract(snapshot: dict, spec) -> dict:
    """API 用例契约一致性：复用 casegen.contract_guard（方法/路径/参数/必填/断言状态码）
    + assertion_guard 断言字段白名单（P1-04：新增与契约矛盾的断言字段也会被标记）；
    契约缺失（无 ApiSpec）标 skipped，不伪造结论。"""
    from app.casegen import assertion_guard, contract_guard

    if spec is None:
        return {"code": "contract_conformance", "status": "skipped", "issues": ["spec_missing"]}
    issues = contract_guard.validate_case(spec, snapshot.get("request") or {}, snapshot.get("assertions") or [])
    issues += assertion_guard.validate_assertions(spec, snapshot.get("assertions") or [])
    return {"code": "contract_conformance", "status": "failed" if issues else "passed", "issues": issues}


def metric_request(snapshot: dict) -> dict:
    request = snapshot.get("request") or {}
    issues = []
    if not request.get("method"):
        issues.append("empty_method")
    if not request.get("path"):
        issues.append("empty_path")
    return {"code": "request_completeness", "status": "failed" if issues else "passed", "issues": issues}


# ---------------------------------------------------------------- P1-04：金标对照确定性增强

# 相似度阈值（确定性值；2026-12-04 真实数据校准维持 0.6/0.5，依据见
# docs/test-reports/threshold-calibration-20261204/report.md）：
# 真实用例跨测试点无关对 Dice p90=0.235、覆盖率 p90=0.346，现阈值误配率仅 2.3%/2.0%；
# 误配（漏检漂移）代价不对称高于漏配（漏配仍有 needs_review 兜底），故取保守上沿。
TEXT_MATCH_THRESHOLD = 0.6
COVERAGE_THRESHOLD = 0.5
EXPECTED_MISSING_MIN_CHARS = 5
MAX_REFERENCE_ISSUES = 40

# 鉴权/易变请求头不参与对照（执行环境不同属正常差异）
AUTH_HEADER_KEYS = {
    "authorization", "token", "sign", "signature", "timestamp", "nonce",
    "appid", "app_id", "x-app-id", "x-signature", "x-token", "x-auth", "x-nonce", "x-timestamp",
}


def _canonical_value(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _canonical_assertion(assertion: dict) -> str:
    return json.dumps(
        {
            "type": assertion.get("type"),
            "path": assertion.get("path"),
            "expect": assertion.get("expect"),
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _canonical_assertions(assertions) -> set[str]:
    return {_canonical_assertion(assertion) for assertion in assertions or [] if isinstance(assertion, dict)}


def _assertion_identity(assertion: dict) -> tuple[str, str]:
    return (str(assertion.get("type") or ""), normalize_jsonpath(assertion.get("path")))


def _coverage(golden_text: str, current_text: str) -> float:
    """金标二元组被当前文本覆盖的比例（0~1）：衡量内容保留度。"""
    golden_tokens = tokens(golden_text)
    current_tokens = tokens(current_text)
    if not golden_tokens:
        return 1.0
    return len(golden_tokens & current_tokens) / len(golden_tokens)


def _match_items(golden: list[str], current: list[str]) -> tuple[int, int, int]:
    """贪心匹配金标条目（相等/包含/二元组 Dice ≥ 阈值视为同一语义）。
    返回 (匹配数, 金标未匹配数, 当前多余数)。"""
    gs = [_norm(item) for item in golden]
    cs = [_norm(item) for item in current]
    used = [False] * len(cs)
    matched = 0
    for g in gs:
        if not g:
            continue
        for ci, c in enumerate(cs):
            if used[ci] or not c:
                continue
            if g in c or c in g or dice_score(g, c) >= TEXT_MATCH_THRESHOLD:
                used[ci] = True
                matched += 1
                break
    return matched, len([g for g in gs if g]) - matched, sum(1 for flag in used if not flag)


def _match_steps(golden: list[str], current: list[str]) -> tuple[int, int, int, bool]:
    """步骤匹配：返回 (匹配数, 未匹配金标数, 多余数, 是否乱序)。"""
    gs = [_norm(item) for item in golden]
    cs = [_norm(item) for item in current]
    used = [False] * len(cs)
    pairs: list[tuple[int, int]] = []
    for gi, g in enumerate(gs):
        if not g:
            continue
        best_idx, best_score = None, 0.0
        for ci, c in enumerate(cs):
            if used[ci] or not c:
                continue
            if g in c or c in g:
                best_idx, best_score = ci, 1.0
                break
            score = dice_score(g, c)
            if score > best_score:
                best_idx, best_score = ci, score
        if best_idx is not None and best_score >= TEXT_MATCH_THRESHOLD:
            used[best_idx] = True
            pairs.append((gi, best_idx))
    matched = len(pairs)
    reordered = any(pairs[i][1] > pairs[j][1] for i in range(len(pairs)) for j in range(i + 1, len(pairs)))
    return matched, len([g for g in gs if g]) - matched, sum(1 for flag in used if not flag), reordered


def _path_parts(path: str | None) -> list[str]:
    return [part for part in str(path or "").split("/") if part.strip()]


def _compare_path(golden_path: str | None, current_path: str | None) -> str:
    """路径对照：完全一致=ok；仅占位符/数字段渲染差异=rendered；结构变化=changed。"""
    gs = _path_parts(golden_path)
    cs = _path_parts(current_path)
    if gs == cs:
        return "ok"
    if len(gs) != len(cs):
        return "changed"
    rendered = False
    for g, c in zip(gs, cs):
        if g == c:
            continue
        if (g.startswith("{") and g.endswith("}")) or g.isdigit():
            rendered = True
            continue
        return "changed"
    return "rendered" if rendered else "ok"


def _param_value(meta) -> object:
    return meta.get("value") if isinstance(meta, dict) else meta


def _compare_headers(golden_headers: dict, current_headers: dict) -> tuple[int, int]:
    """非鉴权头对照：返回 (缺失数, 值变化数)。"""
    missing = 0
    changed = 0
    for key, value in (golden_headers or {}).items():
        if str(key).strip().lower() in AUTH_HEADER_KEYS:
            continue
        if key not in (current_headers or {}):
            missing += 1
        elif value is not None and _canonical_value(value) != _canonical_value(current_headers[key]):
            changed += 1
    return missing, changed


def _compare_body(golden, current, path: str, critical: list[str], partial: list[str]) -> None:
    """递归对照请求体：缺失→critical；值变化/新增→partial。"""
    if golden is None:
        if current not in (None, {}, []):
            partial.append(f"body_fields_added:{path or 'root'}")
        return
    if isinstance(golden, list):
        if not isinstance(current, list):
            critical.append(f"body_fields_missing:{path or 'root'}")
            return
        if len(current) < len(golden):
            critical.append(f"body_fields_missing:{path or 'root'}")
        for index in range(min(len(golden), len(current))):
            _compare_body(golden[index], current[index], f"{path}[{index}]", critical, partial)
        if len(current) > len(golden):
            partial.append(f"body_fields_added:{path or 'root'}")
        return
    if not isinstance(golden, dict):
        if _canonical_value(golden) != _canonical_value(current):
            partial.append(f"body_field_value_changed:{path or 'root'}")
        return
    if not isinstance(current, dict):
        if golden:
            critical.append(f"body_fields_missing:{path or 'root'}")
        return
    for key, value in golden.items():
        child = f"{path}.{key}" if path else key
        if key not in current:
            critical.append(f"body_fields_missing:{child}")
        else:
            _compare_body(value, current[key], child, critical, partial)
    for key in current:
        if key not in golden:
            child = f"{path}.{key}" if path else key
            partial.append(f"body_fields_added:{child}")


def _cap(issues: list[str]) -> list[str]:
    return issues[:MAX_REFERENCE_ISSUES]


def _reference_functional(snapshot: dict, reference: dict) -> dict:
    critical: list[str] = []
    partial: list[str] = []

    golden_title = _norm(reference.get("name"))
    current_title = _norm(snapshot.get("name"))
    if golden_title and current_title and current_title != golden_title:
        if golden_title in current_title or current_title in golden_title or dice_score(golden_title, current_title) >= TEXT_MATCH_THRESHOLD:
            partial.append("title_rewritten")
        else:
            critical.append("title_changed")

    _, missing_pre, extra_pre = _match_items(reference.get("preconditions") or [], snapshot.get("preconditions") or [])
    if missing_pre:
        critical.append(f"preconditions_missing:{missing_pre}")
    if extra_pre:
        partial.append(f"preconditions_added:{extra_pre}")

    golden_steps = [step for step in (reference.get("steps") or []) if (step or "").strip()]
    current_steps = [step for step in (snapshot.get("steps") or []) if (step or "").strip()]
    matched_steps, missing_steps, extra_steps, reordered = _match_steps(golden_steps, current_steps)
    if missing_steps:
        if matched_steps == 0 and len(golden_steps) >= 2 and missing_steps == len(golden_steps):
            # 全部步骤语义漂移（业务对象完全不同）→ 关键内容缺失
            critical.append(f"steps_changed:all:{missing_steps}")
        else:
            partial.append(f"steps_rewritten:{missing_steps}")
    if extra_steps:
        partial.append(f"steps_added:{extra_steps}")
    if reordered:
        partial.append("steps_reordered")

    golden_expected = _norm(reference.get("expected_result"))
    current_expected = _norm(snapshot.get("expected_result"))
    if golden_expected and current_expected and current_expected != golden_expected:
        if golden_expected in current_expected:
            partial.append("expected_extended")
        elif current_expected in golden_expected:
            if len(golden_expected) - len(current_expected) >= EXPECTED_MISSING_MIN_CHARS:
                critical.append("expected_missing_condition")
            else:
                partial.append("expected_truncated")
        elif _coverage(golden_expected, current_expected) >= COVERAGE_THRESHOLD:
            partial.append("expected_rewritten")
        else:
            critical.append("expected_changed")

    golden_rule_ids = {
        ref.get("rule_id")
        for ref in (reference.get("rule_refs") or [])
        if isinstance(ref, dict) and ref.get("rule_id") is not None
    }
    current_rule_ids = {
        ref.get("rule_id")
        for ref in (snapshot.get("rule_refs") or [])
        if isinstance(ref, dict) and ref.get("rule_id") is not None
    }
    missing_rules = golden_rule_ids - current_rule_ids
    if missing_rules:
        critical.append(f"rule_refs_missing:{len(missing_rules)}")

    return _reference_result(critical, partial)


def _reference_api(snapshot: dict, reference: dict) -> dict:
    critical: list[str] = []
    partial: list[str] = []
    golden_request = reference.get("request") or {}
    current_request = snapshot.get("request") or {}

    if _norm(golden_request.get("method")) != _norm(current_request.get("method")):
        critical.append("method_changed")
    path_result = _compare_path(golden_request.get("path"), current_request.get("path"))
    if path_result == "changed":
        critical.append("path_changed")
    elif path_result == "rendered":
        partial.append("path_rendered")

    golden_params = golden_request.get("path_params") or {}
    current_params = current_request.get("path_params") or {}
    missing_params = [name for name in golden_params if name not in current_params]
    changed_params = [
        name for name in golden_params
        if name in current_params
        and _canonical_value(_param_value(golden_params[name])) != _canonical_value(_param_value(current_params[name]))
    ]
    if missing_params:
        critical.append(f"path_params_missing:{len(missing_params)}")
    if changed_params:
        partial.append(f"path_param_value_changed:{len(changed_params)}")

    golden_query = golden_request.get("query") or {}
    current_query = current_request.get("query") or {}
    missing_query = [key for key in golden_query if key not in current_query]
    changed_query = [
        key for key in golden_query
        if key in current_query
        and golden_query[key] is not None
        and _canonical_value(golden_query[key]) != _canonical_value(current_query[key])
    ]
    extra_query = [key for key in current_query if key not in golden_query]
    if missing_query:
        critical.append(f"query_params_missing:{len(missing_query)}")
    if changed_query:
        partial.append(f"query_param_value_changed:{len(changed_query)}")
    if extra_query:
        partial.append(f"query_params_added:{len(extra_query)}")

    missing_headers, changed_headers = _compare_headers(golden_request.get("headers") or {}, current_request.get("headers") or {})
    if missing_headers:
        critical.append(f"headers_missing:{missing_headers}")
    if changed_headers:
        partial.append(f"header_value_changed:{changed_headers}")

    _compare_body(golden_request.get("body"), current_request.get("body"), "body", critical, partial)

    golden_canon = _canonical_assertions(reference.get("assertions"))
    current_assertions = [item for item in (snapshot.get("assertions") or []) if isinstance(item, dict)]
    current_canon = {_canonical_assertion(item) for item in current_assertions}
    missing_assertions = golden_canon - current_canon
    if missing_assertions:
        critical.append(f"assertions_missing:{len(missing_assertions)}")
    extra_canon = current_canon - golden_canon
    golden_by_identity = {_assertion_identity(item): item for item in (reference.get("assertions") or []) if isinstance(item, dict)}
    conflicts = 0
    added = 0
    for item in current_assertions:
        if _canonical_assertion(item) not in extra_canon:
            continue
        golden_item = golden_by_identity.get(_assertion_identity(item))
        if golden_item is not None and _canonical_assertion(golden_item) != _canonical_assertion(item):
            conflicts += 1
        else:
            added += 1
    if conflicts:
        critical.append(f"assertion_conflict:{conflicts}")
    if added:
        partial.append(f"assertions_added:{added}")

    return _reference_result(critical, partial)


def _reference_result(critical: list[str], partial: list[str]) -> dict:
    issues = _cap(critical + partial)
    if critical:
        verdict = "conflict" if any("conflict" in issue for issue in critical) else "critical_missing"
        return {"code": "reference_match", "status": "failed", "verdict": verdict, "issues": issues}
    if partial:
        return {"code": "reference_match", "status": "needs_review", "verdict": "partial_coverage", "issues": issues}
    return {"code": "reference_match", "status": "passed", "verdict": "exact_match", "issues": []}


def metric_reference(snapshot: dict, reference: dict | None) -> dict:
    """金标对照（P1-04 确定性增强）：目标用例 vs 人工金标参考快照。

    结果四档：exact_match（完全一致）→ passed；partial_coverage（措辞改写/新增步骤/
    字段值变化等非关键差异）→ needs_review；critical_missing（步骤语义漂移、预期遗漏
    关键条件、必填字段缺失、断言缺失等）→ failed；conflict（同路径断言期望冲突等）→ failed。
    参考缺失标 skipped。文本等价改写不被一概判失败，语义漂移不能被判定为完全通过。
    """
    if not reference:
        return {"code": "reference_match", "status": "skipped", "issues": ["reference_missing"]}
    if snapshot.get("case_type") == "api":
        return _reference_api(snapshot, reference)
    return _reference_functional(snapshot, reference)
