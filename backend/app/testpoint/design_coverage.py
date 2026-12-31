"""按准备单的原句计数。只统计当前范围内可复核的已审设计，不表示测试已经执行。"""
from app.casegen.preparation_cases import display_title, structured_plan
from app.requirement import related_checks
from app.requirement.preparation_rules import LOCAL_VERSION, is_pasted, saved_quotes, verified_original
from app.requirement.semantic_review import input_digest
from app.testpoint.requirement_rules import semantic_approval_blocked


def _checks(raw, quotes, approved, templates=None, requirement_id=None, *, listed_only=False):
    """仅匹配当前版本、同一原句的完整输入。改过步骤的案例可人工认领其价值，不据标题猜测覆盖。"""
    rows = []
    gaps = []
    index = {}
    for quote, case in approved:
        if case.prompt_version == LOCAL_VERSION and case.expected_result == quote:
            index.setdefault((quote, case.name, case.scenario_type, input_digest(case)), case.id)
    joint = tuple(related_checks.combinations(quotes))
    if templates is not None:
        templates[("joint", requirement_id, raw)] = joint
    # 列表只重建当前页涉及的原句。跨句条件仍须使用整份来源。
    visible = {quote for quote, _ in approved} if listed_only else None
    for quote in quotes:
        if visible is not None and quote not in visible:
            continue
        plan = structured_plan(quote, raw, joint=joint)
        if templates is not None:
            templates[("plan", requirement_id, raw, quote)] = plan
        offset = raw.index(quote)
        for part in plan.unmapped:
            gaps.append({"line": 1 + raw.count("\n", 0, offset + quote.index(part)), "quote": part})
        for example in plan.items:
            basis = example.basis or quote
            title = display_title(example.title, quote)
            key = (quote, title, example.kind, input_digest(example.case(quote, quote)))
            rows.append(dict(
                title=title, kind=example.kind, basis=basis,
                line=1 + raw.count("\n", 0, offset + quote.index(basis)),
                outcome=example.outcome, question=example.question, exploratory=example.exploratory,
                case_id=index.pop(key, None),
            ))
    confirmed = [row for row in rows if not row["exploratory"]]
    planned = len(confirmed)
    covered = sum(row["case_id"] is not None for row in confirmed)
    exploratory_reviewed = sum(row["exploratory"] and row["case_id"] is not None for row in rows)
    matched = {row["case_id"] for row in rows if row["case_id"] is not None}
    unmatched = []
    for quote, case in sorted(approved, key=lambda r: r[1].id):
        if case.id in matched:
            continue
        offset = raw.find(quote) if quote else -1
        unmatched.append(dict(case_id=case.id, basis=quote if offset >= 0 else "",
                              line=1 + raw.count("\n", 0, offset) if offset >= 0 else None))
    return dict(
        planned=planned, covered=covered, uncovered=planned-covered,
        exploratory=len(rows)-planned, exploratory_reviewed=exploratory_reviewed,
        unmapped=len(gaps), unmatched_cases=len(unmatched),
        rows=rows, gaps=gaps, unmatched=unmatched,
    )


def source_coverage(db, req, cases, sources, *, templates=None):
    """调用方已核实准备单的原始版本。多条用例指向同一条规则时只计一次。"""
    raw = req.description
    review = sources.review_source(raw)
    eligible = saved_quotes(req, reviewed=review)
    approved = []
    if req.review_status == "approved":
        for case in cases:
            point = sources.points.get(case.test_point_id)
            if (case.status != "approved" or case.case_type != "functional" or case.requirement_id != req.id
                    or not point or point.review_status != "approved" or "semantic_review" not in (case.meta or {})
                    or semantic_approval_blocked(db, case, sources=sources)):
                continue
            rule = sources.rules[case.rule_refs[0]["rule_id"]]
            approved.append((rule.description, case))
    covered = {quote for quote, case in approved if case.reasoning_type != "unknown"}
    missing = [text for text in eligible if text not in covered]
    remaining = []
    positions = {}
    for kind, texts in (("pending", review.pending), ("uncovered", missing)):
        for text in texts:
            pos = raw.find(text, positions.get(text, 0))
            if pos >= 0:
                positions[text] = pos + len(text)
            remaining.append({"kind": kind, "line": 1 + raw.count("\n", 0, pos) if pos >= 0 else None, "quote": text})
    remaining.sort(key=lambda row: row["line"] or 0)
    from app.requirement.preparation_store import unanswered_questions
    questions = unanswered_questions(req.meta["preparation"])
    result = dict(eligible=len(eligible), covered=len(eligible)-len(missing),
                  uncovered=len(missing), pending=len(review.pending), remaining=remaining,
                  conflicts=review.conflicts, questions=questions or [],
                  checks=_checks(raw, eligible, approved, templates, req.id))
    section = req.meta["preparation"].get("section")
    if section:
        for row in [*remaining,*result["checks"]["rows"],*result["checks"]["gaps"],*result["checks"]["unmatched"]]:
            if row["line"] is not None:
                row["line"] += section["line"]-1
    if questions is None:
        result["questions_unavailable"] = True
    return result


def local_review_hints(db, cases, records, sources):
    """列表只为原样的本地设计附上逐项判定。这里不改变已审覆盖，不认可标题或步骤中的自报标签。"""
    candidates = {}
    for case, row in zip(cases, records, strict=True):
        if (case.case_type != "functional" or case.prompt_version != LOCAL_VERSION or case.manual_edited
                or case.stale or row.get("approval_blocker") or row.get("has_unresolved_conflict")
                or "semantic_review" not in (case.meta or {}) or len(case.rule_refs or []) != 1):
            continue
        point = sources.points.get(case.test_point_id)
        req = sources.requirements.get(case.requirement_id)
        ref = case.rule_refs[0]
        rule = sources.rules.get(ref.get("rule_id")) if isinstance(ref, dict) else None
        if (not point or point.review_status != "approved" or not is_pasted(req) or req.review_status != "approved"
                or not rule or rule.requirement_id != req.id or rule.description != case.expected_result
                or point.expected_behavior != case.expected_result):
            continue
        candidates.setdefault(req.id, []).append((case, row, rule.description))
    for rid, items in candidates.items():
        req = sources.requirements[rid]
        if not verified_original(db, req):
            continue
        raw = req.description
        quotes = saved_quotes(req, reviewed=sources.review_source(raw))
        matched_inputs = [(q, case) for case, _, q in items if q in quotes]
        if not matched_inputs:
            continue
        matched = {r["case_id"]: r for r in _checks(raw, quotes, matched_inputs, listed_only=True)["rows"] if r["case_id"]}
        for case, row, _ in items:
            detail = matched.get(case.id)
            if not detail or (not detail["exploratory"] and (case.quality_issues or case.reasoning_type != "explicit")):
                continue
            row["requirement_document_id"] = req.document_id
            row["local_check"] = {key: detail[key] for key in ("outcome", "question", "exploratory")}


def export_coverage(db, cases, sources, *, notes=None) -> tuple[dict | None, dict | None]:
    """同一原文的待答问题按来源去重，独立检查按勾选范围汇总。导出预览不返回原文。"""
    by_requirement = {}
    for case in cases:
        if case.case_type == "functional" and case.requirement_id:
            by_requirement.setdefault(case.requirement_id, []).append(case)
    counts = dict(eligible=0, covered=0, uncovered=0, pending=0)
    checks = dict(planned=0, covered=0, uncovered=0, exploratory=0, exploratory_reviewed=0, unmapped=0, unmatched_cases=0)
    included = unanswered = unavailable = 0
    for rid, rows in by_requirement.items():
        req = sources.requirements.get(rid)
        if not is_pasted(req) or not verified_original(db, req):
            continue
        current = source_coverage(db, req, rows, sources)
        if notes is not None:
            detail = current["checks"]
            for group in ("rows", "unmatched"):
                notes.update((r["case_id"], r) for r in detail[group] if r["case_id"] is not None)
        for name in counts:
            counts[name] += current[name]
        for name in checks:
            checks[name] += current["checks"][name]
        unanswered += len(current["questions"])
        unavailable += int(bool(current.get("questions_unavailable")))
        included += 1
    if not included:
        return None, None
    if unanswered:
        counts["unanswered_questions"] = unanswered
    if unavailable:
        counts["unverified_sheets"] = unavailable
    return dict(requirements=included, **counts), checks
