"""同项目准备单的答复与版本影响。查询不写入；人工采纳时在同一事务重新取数。"""
from collections import Counter

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session, aliased

from app.core.conflict import obj_has_unresolved
from app.core.cache import sha256
from app.core.protection import is_protected_obj
from app.models import BusinessRule, Clarification, Document, DocumentVersion, Evidence, Requirement, TestCase, TestPoint
from app.reports.worksheet import WorksheetItem, _Fields
from app.requirement import answer_impact, related_checks, version_impact, preparation_store as store


def _safe(*texts):
    try:
        for text in texts:
            if not isinstance(text, str) or not text.strip():
                return False
            _Fields.safe_text(text)
    except ValueError:
        return False
    return True


def related(db, draft: dict) -> list[dict]:
    """仅在查看时给出同项目原文线索，既不传送其他答复也不加入可写清单。"""
    pid = draft.get("project_id")
    if not pid or not draft.get("can_reuse", True):
        return []
    pairs = related_checks.comparisons(draft["analysis"]["rules"])
    if not pairs:
        return []
    wanted = {key for key, _, _ in pairs}
    terms = related_checks.candidate_terms(wanted)
    proof = aliased(Evidence)
    # 需求与规则都要有当前版本证据。补充与改版已有独立导航，不能当作平行需求。
    current = (
        db.query(Requirement, BusinessRule.description, Document.content_hash)
        .join(Document, Document.id == Requirement.document_id)
        .join(DocumentVersion, DocumentVersion.id == Requirement.document_version_id)
        .join(BusinessRule, BusinessRule.requirement_id == Requirement.id)
        .join(Evidence, (Evidence.target_type == "business_rule") & (Evidence.target_id == BusinessRule.id))
        .join(proof, (proof.target_type == "requirement") & (proof.target_id == Requirement.id))
        .filter(
            Requirement.project_id == pid, Requirement.deleted_at.is_(None), Requirement.stale.is_(False),
            Requirement.review_status != "rejected", Requirement.id.notin_([draft.get("id") or 0, draft.get("source_id") or 0]),
            Requirement.meta["preparation"]["mode"].as_string() == "new",
            Document.project_id == pid, Document.deleted_at.is_(None), Document.raw == Requirement.description,
            Document.meta["review_snapshot"].as_boolean().is_(True),
            DocumentVersion.document_id == Document.id, DocumentVersion.version == Document.version,
            DocumentVersion.raw == Document.raw, DocumentVersion.content_hash == Document.content_hash,
            proof.project_id == pid, proof.document_id == Document.id, proof.document_version_id == DocumentVersion.id,
            or_(proof.quote == Requirement.description, proof.quote == BusinessRule.description),
            BusinessRule.project_id == pid, BusinessRule.stale.is_(False), BusinessRule.superseded_by.is_(None),
            BusinessRule.is_explicit.is_(True), BusinessRule.needs_confirmation.is_(False),
            BusinessRule.review_status.notin_(["needs_review", "rejected"]), Evidence.project_id == pid,
            Evidence.document_id == Document.id, Evidence.document_version_id == DocumentVersion.id,
            Evidence.quote == BusinessRule.description,
        ).order_by(Requirement.id.desc(), BusinessRule.id)
    )
    if terms:
        current = current.filter(or_(*(BusinessRule.description.contains(term) for term in terms)))
    results, first = {}, {}
    for req, text, digest in current.yield_per(40):
        if (req.id in results or obj_has_unresolved(req)
                or (req.meta.get("semantic_review") or {}).get("manual_classifications")):
            continue
        info = req.meta.get("preparation")
        if (not isinstance(info, dict) or info.get("version_id") != req.document_version_id
                or info.get("snapshot_hash") != digest or digest != sha256(req.description)
                or not _safe(req.title, text) or req.description.count(text) != 1):
            continue
        matches = related_checks.topics(text)
        for key, quote, reason in pairs:
            if key in matches and (key not in first or len(results) < 4) and not related_checks.incompatible(quote, text):
                first.setdefault(key, req.id)
                results[req.id] = {"id": req.id, "title": req.title, "reason": reason}
                break
        if len(results) >= 4 and first.keys() >= wanted:
            break
    # 每类取最近的一条，再按新旧补足。避免多张同类审批单挤掉唯一的换房线索。
    order = dict.fromkeys([*(first[key] for key, _, _ in pairs if key in first), *results])
    return [results[i] for i in list(order)[:4]]


def _rules(db, req, draft):
    records = db.query(BusinessRule).filter_by(
        requirement_id=req.id, project_id=req.project_id, stale=False, superseded_by=None,
    ).filter(BusinessRule.review_status != "rejected").order_by(BusinessRule.id).all()
    results = [{
        "id": r.id, "name": r.name, "text": r.description,
        "pending": bool(r.needs_confirmation or not r.is_explicit or r.review_status == "needs_review"),
        "revision": r.analysis_revision,
    } for r in records if _safe(r.name, r.description)]
    for text in draft["analysis"]["rules"]:
        if not any(row["text"].strip("。") == text.strip("。") for row in results):
            results.append({"id": None, "name": "准备单原句", "text": text})
    return results


def _linked_tasks(db, req):
    tasks = db.query(Clarification).filter_by(requirement_id=req.id).all()
    linked = store.linked_answers(req, tasks)
    return [{"id": t.id, "question": t.question, "status": t.status} for t in tasks if t.id in linked]


def _match_position(case, scenarios, names):
    """只合并原文和设计能一一对上的行。相同标题、原位修改或重排都不能错写。"""
    if names[case.name] != 1:
        return None
    matches = [
        i for i, s in enumerate(scenarios, 1)
        if s["label"] == case.name and (
            s["expected"] == case.expected_result or
            s["expected"].startswith(case.expected_result + "\n仅作风险假设。")
        )
    ]
    return matches[0] if len(matches) == 1 else None


def design_rows(db: Session, req: Requirement, scenarios: list[dict], *, from_version: bool,
                conditions: dict[str, str] | None = None) -> tuple[list, list, int]:
    """历史设计不回写。在答复路径仅允许显式勾选、同一准备单未受保护的功能用例。"""
    records = (
        db.query(TestCase, TestPoint)
        .join(TestPoint, TestPoint.id == TestCase.test_point_id)
        .filter(
            TestCase.project_id == req.project_id, TestPoint.project_id == req.project_id,
            TestCase.requirement_id == req.id, TestPoint.requirement_id == req.id,
            TestCase.deleted_at.is_(None), TestPoint.deleted_at.is_(None),
            TestCase.case_type == "functional", TestCase.status != "rejected",
            TestPoint.review_status != "rejected", TestCase.stale.is_(False), TestPoint.stale.is_(False),
            TestCase.version > 0,
        ).order_by(TestCase.id).all()
    )
    rows, bindings, used = [], [], set()
    names = Counter(case.name for case, _ in records)
    skipped = 0
    for case, point in records:
        if obj_has_unresolved(case) or obj_has_unresolved(point):
            skipped += 1
            continue
        try:
            content = WorksheetItem(label=case.name, expected=case.expected_result).model_dump()
        except ValueError:
            skipped += 1
            continue
        position = _match_position(case, scenarios, names)
        if position:
            used.add(position)
        if conditions is not None:
            # 只在服务端判断适用范围。条件已参与下方版本摘要，不回传步骤和测试数据。
            conditions[f"case:{case.id}"] = " ".join(
                step for values in (case.preconditions, case.steps, [related_checks.sample_ids(case.test_data)])
                if isinstance(values, list)
                for step in values if isinstance(step, str)
            )
        rows.append({
            "key": f"case:{case.id}", "kind": "case", "case_id": case.id, "version": case.version,
            "position": position, "protected": is_protected_obj(case), "status": case.status,
            "can_edit_case": not (from_version or is_protected_obj(case)), **content,
        })
        # 令牌包括被引用的父点和测试条件，但不会把用例请求、执行数据传回前端。
        bindings.append(store._digest(
            point.id, point.version, point.title, point.review_status, point.expected_behavior, point.rule_refs,
            point.extra, case.updated_at, case.preconditions, case.steps, case.test_data, case.rule_refs,
            case.meta, case.manual_edited, case.locked, case.status, case.name, case.expected_result,
        ))
    for i, item in enumerate(scenarios, 1):
        if i not in used:
            rows.append({"key": f"scenario:{i}", "kind": "scenario", "position": i,
                         "can_edit_case": False, **item})
    return rows, bindings, skipped


def _mark_previous(rows, current, focus):
    """避免旧索引指向已经重排的场景。版本采纳只说明当时的选择，不是持续有效的通过结论。"""
    question = current["sheet"]["questions"][focus-1] if focus else {}
    scenarios = current["sheet"]["scenarios"]
    linked = set()
    for note in current["review_notes"]:
        if not note["current"] or note["question"] != question.get("question"):
            continue
        by_key = {r["key"]:r for r in note["items"]}
        for row in rows:
            item = by_key.get(row["key"])
            if not item or item.get("drifted"):
                continue
            if row["kind"] == "case" and row["version"] != item.get("written_version", item.get("version")):
                continue
            if row["kind"] != "case" and row["label"] != item.get("source_label", item["label"]) and row["label"] != item["label"]:
                continue
            if row["expected"] not in (item["before"], item.get("expected")):
                continue
            row["adopted"] = item["action"]
            if (focus and row["kind"] == "case" and not row.get("position") and row["can_edit_case"]
                    and not item.get("written_version") and item["action"] == "edit"):
                matches = [i for i,s in enumerate(scenarios,1)
                           if s["label"] == item["label"] and s["expected"] == item["expected"]]
                if len(matches) == 1 and matches[0] not in linked:
                    row.update(target_position=matches[0], target_expected=item["expected"])
                    linked.add(matches[0])
    if linked:
        rows[:] = [row for row in rows if row["kind"] != "scenario" or row["position"] not in linked]


def preview(db: Session, project_id: int, rid: int, focus: int, *, with_related: bool = True) -> dict:
    current = store.detail(db, project_id, rid)
    req = db.get(Requirement, rid)
    if not current["can_reuse"] or obj_has_unresolved(req):
        raise HTTPException(409, "准备单或关联原文已变化、驳回或存在冲突，请先复核。")
    context = {
        "id": rid, "project_id": project_id, "focus": focus, "revision": current["revision"],
        "edit_token": current["edit_token"], "source_id": current["source_id"],
        "rules": _rules(db, req, current), "read_only": current["read_only"],
    }
    questions = current["sheet"]["questions"]
    if focus == 0:
        source = current["source"]
        if not source or not current["changes"]:
            raise HTTPException(409, "只有补充与完整改版能对照旧版。")
        prior = db.get(Requirement, source["id"])
        if obj_has_unresolved(prior) or not _safe(source["text"], source["title"]):
            raise HTTPException(409, "旧版存在冲突或未脱敏内容，请先核对来源。")
        scenarios = []
        if (prior.meta or {}).get("preparation"):
            original = store.detail(db, project_id, prior.id)
            if not original["can_reuse"]:
                raise HTTPException(409, "原准备单或其上游来源已过期，请先回看文档。")
            scenarios = original["sheet"]["scenarios"]
        rows, bindings, skipped = design_rows(db, prior, scenarios, from_version=True)
        version_impact.advise(context, rows, source, current)
    elif 1 <= focus <= len(questions):
        context.update(answer_impact.answer_context(questions, focus, _linked_tasks(db, req)))
        conditions = {}
        rows, bindings, skipped = design_rows(db, req, current["sheet"]["scenarios"],
                                             from_version=False, conditions=conditions)
        answer_impact.advise(context, rows, conditions=conditions)
    else:
        raise HTTPException(409, "没有对应问题，请重新打开准备单。")
    _mark_previous(rows, current, focus)
    context.update(rows=rows, skipped=skipped)
    context["token"] = store._digest(context, bindings)
    if focus and with_related:
        context["related_checks"] = related(db, current)
    return context
