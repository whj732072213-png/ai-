"""沿一条需求起草、核对和复用设计。运行数据和执行结论不进入草稿。"""
import unicodedata
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import Field, StrictInt, field_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session
from app.core import review
from app.core.conflict import obj_has_unresolved
from app.core.db import get_db
from app.core.project_assets import validate_project_ref
from app.models import Document, ReviewWorksheet, Requirement, TestCase, TestPoint
from app.reports import candidate
from app.reports.worksheet import _InputRoute, _Fields, _ProjectID, WorksheetItem, _visible
from app.requirement import preparation_store as store, related_checks
from app.requirement.preparation_rules import LOCAL_VERSION, is_pasted, saved_quotes, verified_original
from app.requirement.semantic_review import input_digest
from app.testpoint.design_coverage import source_coverage
from app.testpoint.requirement_rules import ApprovalSources, document_changed, semantic_approval_issue

router = APIRouter(route_class=_InputRoute)


class DesignSearch(_Fields):
    project_id: _ProjectID
    kind: Literal["worksheet", "preparation", "case"]
    q: str = Field("", max_length=160)
    page: StrictInt = Field(1, ge=1, le=2**31 - 1)


def _query(db, pid, kind, q="", ident=None):
    if kind == "worksheet":
        model = ReviewWorksheet
        query = _visible(db, pid)
        titles = [model.title]
    elif kind == "preparation":
        model = Requirement
        query = (
            db.query(model)
            .filter_by(project_id=pid, deleted_at=None)
            .filter(
                model.meta["preparation"]["mode"].as_string().isnot(None),
                model.review_status != "rejected",
                model.stale.is_(False),
            )
        )
        titles = [model.title]
    else:
        model = TestCase
        query = (
            db.query(model)
            .join(Requirement, Requirement.id == model.requirement_id)
            .filter(
                model.project_id == pid,
                model.deleted_at.is_(None),
                model.case_type == "functional",
                model.status == "approved",
                model.stale.is_(False),
                model.version > 0,
                Requirement.deleted_at.is_(None),
                Requirement.project_id == pid,
                Requirement.review_status == "approved",
            )
        )
        titles = [model.name, Requirement.title]
    if ident is not None:
        return query.filter(model.id == ident)
    if q:
        match = [field.contains(q, autoescape=True) for field in titles]
        if q.isdecimal() and len(q) <= 18:
            match.append(model.id == int(q))
            if kind == "case":
                match.append(model.requirement_id == int(q))
        query = query.filter(or_(*match))
    return query.order_by(model.id.desc())


def _answer_changed(notes, item):
    """同一问题对同一设计的最新采纳优先。只隔离仍在使用的旧预期。"""
    checked = set()
    for note in notes:
        question = note["question"]
        if not question or question in checked:
            continue
        if any(row["action"] != "retire" and row.get("label") == item["label"]
               and row.get("expected") == item["expected"] for row in note["items"]):
            if not note["current"]:
                return True
            checked.add(question)
    return False


def _case_expectation(case, req, point, templates=None):
    """Carry the reviewed local observation with the citation, never test data or run results."""
    quote = case.expected_result
    if (not is_pasted(req) or case.prompt_version != LOCAL_VERSION or case.manual_edited
            or not quote or quote != point.expected_behavior or not case.steps):
        return quote
    # Rebuild once per quote in this request and verify all inputs. Never copy
    # arbitrary edited instructions, model responses or user-supplied test data.
    from app.casegen.preparation_cases import designs_from_plan, display_title, structured_plan
    if templates is None:
        templates = {}
    refs = case.rule_refs
    name = refs[0].get("name") if isinstance(refs, list) and refs and isinstance(refs[0], dict) else None
    if not isinstance(name, str) or not name:
        name = quote
    source = req.description
    key = ("inputs", req.id, source, quote, name)
    if key not in templates:
        # 同一次请求按原文复用跨句方案。单条引用和手工保存也必须重新核实当前来源。
        joint = ("joint", req.id, source)
        if joint not in templates:
            templates[joint] = related_checks.for_source(source, verified=saved_quotes(req)) or ()
        plan = ("plan", req.id, source, quote)
        if plan not in templates:
            templates[plan] = structured_plan(quote, source, joint=templates[joint])
        templates[key] = {
            (title, row["scenario_type"], input_digest(row))
            for row in designs_from_plan(quote, name, templates[plan])
            for title in (row["title"], display_title(row["title"], quote))
        }
    if (case.name, case.scenario_type, input_digest(case)) not in templates[key]:
        return quote
    steps = [s for s in case.steps if s != "在隔离环境按原文限定条件操作，保留对照记录。"]
    if not steps:
        return quote
    # Keep the observation and any open question readable as separate lines.
    combined = f"原文要求　{quote}\n本项核对　" + "\n".join(steps)
    if len(combined) > 1000:
        combined = f"原文要求　{quote}\n本项核对　{''.join(steps)}"
    if len(combined) > 1000:
        return quote
    try:
        _Fields.safe_text(combined)
    except ValueError:
        return quote
    return combined


def _group(db, pid, kind, obj, *, sources=None, templates=None, batch_documents=None):
    if obj is None:
        return None
    notes = []
    if kind == "worksheet":
        title, rev, raw, binding = obj.title, obj.revision, obj.items, obj.revision
        description = "原单设计"
    elif kind == "preparation":
        try:
            data = store.detail(db, pid, obj.id)
        except HTTPException:
            return None
        if not data["can_reuse"]:
            return None
        notes = data["review_notes"]
        title, rev, raw, binding = data["title"], data["revision"], data["sheet"]["scenarios"], data["edit_token"]
        description = "已审需求的设计" if obj.review_status == "approved" else "评审草稿，预期待核对"
    else:
        req = db.get(Requirement, obj.requirement_id)
        point = db.get(TestPoint, obj.test_point_id)
        if not req or obj_has_unresolved(obj):
            return None
        documents = {} if batch_documents is None else batch_documents
        coordinate = (req.id, req.project_id, req.document_id, req.document_version_id)
        if coordinate not in documents:
            documents[coordinate] = not document_changed(db, req)
        if not documents[coordinate]:
            return None
        try:
            upstream = candidate.upstream(db, obj, point, sources=sources)
        except ValueError:
            return None
        title, rev = obj.name, obj.version
        raw = [{"label": obj.name, "expected": _case_expectation(obj, req, point, templates)}]
        binding = store._digest(
            upstream,
            point.version,
            point.title,
            req.title,
            req.description,
            req.updated_at,
            obj.preconditions,
            obj.steps,
            obj.scenario_type,
            obj.test_data,
        )
        description = f"已审功能用例 · 需求编号 {req.id}"
    try:
        _Fields.safe_text(title)
        items = [WorksheetItem(label=r["label"], expected=r["expected"]).model_dump() for r in raw]
    except (ValueError, KeyError, TypeError):
        return None
    if not items or len(items) > 50 or not title or not rev:
        return None
    token = binding if kind == "preparation" else store._digest(pid, kind, obj.id, rev, title, binding, items)
    for index, item in enumerate(items, 1):
        if _answer_changed(notes, item):
            item.update(expected="", blocked="答复已变化，请回准备单重新核对这项预期。")
        item["origin"] = dict(kind=kind, id=obj.id, revision=rev, position=index, token=token)
    return dict(id=obj.id, title=title, revision=rev, description=description, items=items)


@router.post("/designs")
def designs(payload: DesignSearch, db: Session = Depends(get_db)):
    pid, kind = payload.project_id, payload.kind
    validate_project_ref(db, pid)
    size = 5
    query = _query(db, pid, kind, payload.q)
    rows = query.offset((payload.page - 1) * size).limit(size + 1).all()
    sources = ApprovalSources(db, rows[:size]) if kind == "case" else None
    templates = {}
    groups = [g for r in rows[:size] if (g := _group(db, pid, kind, r, sources=sources, templates=templates))]
    return dict(
        project_id=pid,
        kind=kind,
        page=payload.page,
        more=len(rows) > size,
        groups=groups,
        hidden=min(size, len(rows)) - len(groups),
    )


def _blocker(db, asset, status, *, sources=None):
    if asset.stale:
        return "已失效。先核对失效原因和版本，确认仍适用再恢复。"
    if obj_has_unresolved(asset):
        return "有变更待核对。请先确认哪些内容仍然适用，记录核对结果。"
    if status == "rejected":
        return "已驳回。先查看原因，修正后再复核。"
    issue = semantic_approval_issue(db, asset, sources=sources)
    return issue["reason"] if issue else None


@router.get("/requirements/{requirement_id}/design-progress")
def design_progress(
    requirement_id: int = Path(gt=0, le=2**53 - 1),
    project_id: int = Query(gt=0, le=2**53 - 1),
    point_id: int | None = Query(None, gt=0, le=2**53 - 1),
    case_id: int | None = Query(None, gt=0, le=2**53 - 1),
    collect: bool = False,
    batch_no: int | None = Query(None, ge=1, le=2**31 - 1),
    batch_snapshot: str | None = Query(None, pattern=r"^[0-9a-f]{64}$"),
    db: Session = Depends(get_db),
):
    if (batch_no and not collect) or (batch_snapshot and not batch_no):
        raise HTTPException(422, "请同时指定汇总和批次编号。")
    if batch_no and batch_no > 1 and not batch_snapshot:
        raise HTTPException(409, "请先重新汇总已审用例，再选择批次。")
    return _progress(db, project_id, requirement_id, point_id, case_id, collect,
                     batch_no=batch_no, batch_snapshot=batch_snapshot)


def _local_group(db, req, points, coverage, templates, sources, *, approved):
    """一条本机需求的全组预演。禁止把勾选、分页、人工增改或先前已有用例的范围混进来。"""
    if (not 2 <= len(points) <= 50 or not coverage or coverage["conflicts"]
            or coverage["eligible"] != len(points) or coverage["checks"]["unmapped"]
            or coverage.get("questions_unavailable") or req.review_status != "approved"):
        return []
    if db.query(TestCase.id).filter(TestCase.test_point_id.in_(list(points))).first():
        return []
    quotes = saved_quotes(req, reviewed=sources.review_source(req.description))
    if len(quotes) != len(points) or len(set(quotes)) != len(points):
        return []
    lookup = {}
    start = 0
    for quote in quotes:
        plan = templates.get(("plan", req.id, req.description, quote))
        if not plan or not any(item.outcome and not item.exploratory for item in plan.items):
            return []
        lookup[quote] = list(range(start, start + len(plan.items)))
        start += len(plan.items)
    if start != len(coverage["checks"]["rows"]):
        return []
    result = []
    for p in points.values():
        quote = p.expected_behavior
        indexes = lookup.pop(quote, None)
        if (not indexes or p.source != "requirement" or p.api_spec_id or p.prompt_version != LOCAL_VERSION
                or p.manual_edited or p.reasoning_type != "explicit" or len(p.rule_refs or []) != 1
                or not isinstance(p.rule_refs[0], dict) or not p.rule_refs[0].get("explicit")
                or "semantic_review" not in (p.extra or {})
                or p.review_status != ("approved" if approved else "draft") or bool(p.locked) != approved
                or _blocker(db, p, p.review_status, sources=sources)):
            return []
        result.append(dict(id=p.id, title=p.title, quote=quote, check_indexes=indexes, review_revision=sources.revision(p)))
    return result


def _progress(db, project_id, requirement_id, point_id=None, case_id=None, collect=False,
              *, batch_no=None, batch_snapshot=None, suggest_sibling=False):
    """Read one lineage. A selected child is never silently replaced by a sibling."""
    validate_project_ref(db, project_id)
    missing = HTTPException(404, "找不到这条设计关联，请核对项目、需求和来源编号。")
    req = db.query(Requirement).filter_by(id=requirement_id, project_id=project_id, deleted_at=None).first()
    if not req:
        raise missing
    scope = dict(project_id=project_id, requirement_id=requirement_id, deleted_at=None)
    points = {p.id: p for p in db.query(TestPoint).filter_by(**scope).order_by(TestPoint.id)}
    cases = {c.id: c for c in db.query(TestCase).filter_by(**scope, case_type="functional").order_by(TestCase.id)}
    if case_id:
        if case_id not in cases or (point_id and cases[case_id].test_point_id != point_id):
            raise missing
        point_id = cases[case_id].test_point_id
        if not point_id:
            raise missing
    if point_id and point_id not in points:
        raise missing

    coverage = None

    def result(step, target, reason, **extra):
        if (point_id and not case_id and not cases and step in ("review_point", "make_cases")
                and is_pasted(req) and coverage):
            group = _local_group(db, req, points, coverage, templates, sources, approved=step == "make_cases")
            if group:
                if step == "review_point":
                    extra["review_group"] = group
                else:
                    extra["group_sizes"] = {item["id"]: len(item["check_indexes"]) for item in group}
        # 只为明确的本地起草操作提供导航建议。不挪用目标编号，不替相邻测试点生成或批准。
        if (suggest_sibling and point_id and not case_id and is_pasted(req)
                and step in ("review_case", "ready") and points[point_id].review_status == "approved"):
            for other in points.values():
                if (other.id != point_id and other.review_status in ("draft", "needs_review")
                        and not other.api_spec_id and not _blocker(db, other, other.review_status, sources=sources)):
                    extra["next_review_point_id"] = other.id
                    break
        # Approval counts reflect records, never a promise that every case can be reused.
        return dict(
            project_id=project_id, requirement_id=req.id, requirement_title=req.title,
            source_coverage=coverage,
            review_status=req.review_status, step=step, target_id=target, reason=reason, local_drafts=is_pasted(req),
            points=dict(total=len(points), approved=sum(p.review_status == "approved" for p in points.values())),
            cases=dict(total=len(cases), approved=sum(c.status == "approved" for c in cases.values())), **extra,
        )

    doc = db.get(Document, req.document_id)
    if req.stale or req.review_status == "rejected" or obj_has_unresolved(req):
        return result("fix_requirement", req.id, "这条需求" + _blocker(db, req, req.review_status))
    if (not doc or doc.deleted_at or doc.project_id != project_id or document_changed(db, req)
            or (is_pasted(req) and not verified_original(db, req))):
        return result("fix_requirement", req.id, "原文或来源版本已变化。先核对最新资料，再决定是否继续。")
    sources = ApprovalSources(db, [*points.values(), *cases.values()])
    templates = {}
    if is_pasted(req):
        coverage = source_coverage(db, req, cases.values(), sources, templates=templates)
    if coverage and not coverage["eligible"]:
        return result("clarify", req.id, "还没有能单独核对的完整规则。请确认条件、例外或相反的说法，再用「补充或改版」更新。")
    if req.review_status != "approved":
        return result("review_requirement", req.id, "先核对原文和待确认问题。只在规则明确时通过需求。")
    if not points:
        return result("make_points", req.id, "需求已通过。生成测试点，看看有哪些条件和例外需要检查。")

    # Prefer the most advanced usable branch. Show a real blocker if none is
    # actionable. Check existing gates lazily, only within this requirement.
    groups = {pid: [] for pid in points if not point_id or pid == point_id}
    for case in cases.values():
        if case.test_point_id in groups and (not case_id or case.id == case_id):
            groups[case.test_point_id].append(case)
    fallback = {}
    for pid in sorted(groups, key=lambda n: (points[n].review_status != "approved", not groups[n])):
        point = points[pid]
        issue = _blocker(db, point, point.review_status, sources=sources)
        if issue:
            fallback.setdefault("fix_point", (pid, issue))
            continue
        if point.review_status != "approved":
            fallback.setdefault("review_point", (pid, "先核对测试点的条件和预期。来源通过后，功能用例才能用于人工核验。"))
            continue
        if not groups[pid]:
            fallback.setdefault("make_cases", (pid, "该测试点还没有功能用例。生成后请核对操作步骤和预期结果。"))
            continue
        for case in sorted(groups[pid], key=lambda c: c.status == "approved"):
            issue = _blocker(db, case, case.status, sources=sources)
            if issue:
                fallback.setdefault("fix_case", (case.id, issue))
            elif case.status != "approved":
                return result("review_case", case.id, "核对用例步骤和预期，确认它们与原文一致后再通过。")
            elif "ready" not in fallback:
                group = (_group(db, project_id, "case", case, sources=sources, templates=templates)
                         if case.version and case.version > 0 else None)
                if group:
                    fallback["ready"] = group["items"][0]
                else:
                    fallback.setdefault("fix_case", (case.id, "这条用例暂时不能引用。请核对来源、版本和预期内容。"))

    for step in ("review_point", "make_cases", "ready", "fix_case", "fix_point"):
        if step not in fallback:
            continue
        if step == "ready":
            item = fallback[step]
            ready = result(step, item["origin"]["id"], "这条用例可以带入核验单草稿。还没有执行或记录结果。", item=item)
            if collect:
                ready["bundle"] = _bundle(db, req, len(cases), item, sources, templates, batch_no, batch_snapshot)
            return ready
        return result(step, *fallback[step])
    raise missing


def _bundle(db, req, total, current, sources, templates, batch_no, batch_snapshot):
    """小单保留所选项优先。多单按稳定编号分组，不随打开的用例换页。"""
    revision = review.revision(req)
    documents = {}
    items = [current]
    query = _query(db, req.project_id, "case").filter(
        TestCase.requirement_id == req.id, TestCase.id != current["origin"]["id"]
    )
    for case in query.order_by(None).order_by(TestCase.id):
        group = _group(db, req.project_id, "case", case, sources=sources, templates=templates,
                       batch_documents=documents)
        if not group:
            continue
        if not batch_no and len(items) == 50:
            raise HTTPException(409, "有超过 50 条可引用用例。请在核验单中分批挑选。")
        items.extend(group["items"])
    names = set()
    for item in items:
        name = " ".join(unicodedata.normalize("NFKC", item["label"]).casefold().split())
        if name in names:
            raise HTTPException(409, "已审用例里有重名行为。请先区分适用条件，或在核验单里逐条挑选。")
        names.add(name)
    sheet = {}
    if is_pasted(req):
        saved = store.detail(db, req.project_id, req.id)
        if saved["can_reuse"]:
            sheet = saved["sheet"]
    # 只在本次汇总内按文档核对一次。返回前重读来源，避免把中途更新后的残缺集合交给用户。
    fresh = db.get(Requirement, req.id, populate_existing=True)
    if (not fresh or review.revision(fresh) != revision or document_changed(db, fresh)
            or (is_pasted(fresh) and not verified_original(db, fresh))):
        raise HTTPException(409, "汇总期间需求或原文已变化，请重新核对并汇总。")
    count = len(items)
    shared = dict(excluded=total-count, preparation=sheet.get("preparation", ""), cleanup=sheet.get("cleanup", ""))
    if not batch_no:
        return dict(items=items, **shared)
    if count > 50:
        items.sort(key=lambda item: item["origin"]["id"])
    snapshot = store._digest(req.project_id, req.id, shared, [item["origin"] for item in items])
    if batch_snapshot is not None and snapshot != batch_snapshot:
        raise HTTPException(409, "已审范围或来源已变化，请重新汇总并核对已有核验单。")
    start = (batch_no - 1) * 50
    if start >= count:
        raise HTTPException(409, "批次已超出当前可引用范围，请重新汇总。")
    return dict(items=items[start:start + 50], **shared, total=count, number=batch_no, pages=(count+49)//50,
                snapshot=snapshot, start=start + 1, end=min(count, start + 50))


class DraftCases(_Fields):
    project_id: _ProjectID
    point_ids: list[_ProjectID] = Field(min_length=2, max_length=50)

    @field_validator("point_ids")
    @classmethod
    def unique_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("测试点不得重复")
        return value


@router.post("/requirements/{requirement_id}/draft-cases")
def draft_group_cases(
    payload: DraftCases,
    requirement_id: int = Path(gt=0, le=2**53 - 1),
    db: Session = Depends(get_db),
):
    """批量审核由原有入口完成。这里只在写锁下为已审、完整、首次起草的一组本机测试点生成草稿。"""
    from app.casegen import functional

    store._begin(db)
    pid, ids = payload.project_id, payload.point_ids
    state = _progress(db, pid, requirement_id, ids[0])
    sizes = state.get("group_sizes")
    if not sizes or set(sizes) != set(ids):
        raise HTTPException(409, "本组范围或来源已变化，或已有用例。未重新生成，请刷新后核对。")
    try:
        functional.generate_cases_for_points(db, ids, local_group=sizes)
    except functional.LocalGroupChanged as exc:
        db.rollback()
        raise HTTPException(409, "本组用例未能完整起草，没有写入部分结果。测试点审核记录已保留。") from exc
    db.expire_all()
    return _progress(db, pid, requirement_id)


class DraftNext(_Fields):
    project_id: _ProjectID
    point_id: _ProjectID | None = None


@router.post("/requirements/{requirement_id}/draft-next")
def draft_next(
    payload: DraftNext,
    requirement_id: int = Path(gt=0, le=2**53 - 1),
    db: Session = Depends(get_db),
):
    """每次只补一步本地草稿。并发、重试、人工改写和原有审核状态都不能触发重生成。"""
    from app.casegen import functional
    from app.testpoint import requirement_rules

    pid, point = payload.project_id, payload.point_id
    # The short SQLite write lock spans the existence check and local generation.
    # Do not call a model or start a background job inside it.
    store._begin(db)
    state = _progress(db, pid, requirement_id, point, suggest_sibling=True)
    if not state["local_drafts"]:
        raise HTTPException(409, "只有粘贴原文的准备单才支持本机连续起草。请先查看生成范围。")
    if state["step"] != ("make_cases" if point else "make_points"):
        return state
    if point:
        history = db.query(TestCase.id).filter_by(test_point_id=point, case_type="functional")
    else:
        history = db.query(TestPoint.id).filter_by(requirement_id=requirement_id)
    if history.first():
        return {**state, "pause": "曾有记录被删除或移动，已停止自动起草。核对后可手动生成。"}
    try:
        if point:
            stats = functional.generate_cases_for_points(db, [point])
        else:
            stats = requirement_rules.regenerate_for_requirement(db, requirement_id, use_llm=False)
    except requirement_rules.GenerationSourceChanged as exc:
        raise HTTPException(409, "来源已更新，请重新核对后再起草。") from exc
    db.expire_all()
    latest = _progress(db, pid, requirement_id, point, suggest_sibling=True)
    if latest["step"] == state["step"] and not stats["inserted"]:
        latest["pause"] = "没有能安全起草的内容。请核对原文、例外和关联规则。"
    return latest


def resolve(db, pid, items, *, collection=None):
    """Re-read under the worksheet write lock and store only the source coordinates."""
    store._begin(db)
    groups = {}
    if collection:
        first = items[0].origin
        if not first or first.kind != "case":
            raise HTTPException(409, "本批用例范围不完整，请重新汇总。")
        state = _progress(db, pid, collection.requirement_id, case_id=first.id, collect=True,
                          batch_no=collection.number, batch_snapshot=collection.snapshot)
        page = state.get("bundle", {}).get("items", [])
        if not page or [r["origin"] for r in page] != [i.origin.model_dump() if i.origin else None for i in items]:
            raise HTTPException(409, "本批范围或来源已变化，请重新汇总并核对已有核验单。")
        for row in page:
            groups[("case", row["origin"]["id"])] = {"items": [row]}
    templates = {}
    saved = []
    for i, item in enumerate(items, 1):
        fields = item.model_dump(exclude={"origin"})
        origin = item.origin
        if origin:
            key = origin.kind, origin.id
            if key not in groups:
                row = _query(db, pid, origin.kind, ident=origin.id).populate_existing().first()
                groups[key] = _group(db, pid, origin.kind, row, templates=templates)
            group = groups[key]
            old = group["items"][origin.position - 1] if group and origin.position <= len(group["items"]) else None
            if old and old.get("blocked"):
                raise HTTPException(409, f"行为 {i} 的答复已变化，请移除旧引用，重新核对预期")
            if not old or old["origin"] != origin.model_dump():
                raise HTTPException(409, f"行为 {i} 的设计来源已变化，请移除旧引用后重新挑选")
            fields["origin"] = {
                **origin.model_dump(exclude={"token"}),
                "edited": any(old[k] != v for k, v in fields.items()),
            }
        saved.append(dict(id=i, **fields))
    return saved
