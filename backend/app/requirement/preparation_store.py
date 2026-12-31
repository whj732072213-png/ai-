"""评审草稿只拥有自己的设计。原需求与文档从不就地改版。"""
from collections import Counter
import re

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.cache import sha256
from app.core.db import reserve_write as _begin
from app.core.fingerprint import canonical
from app.core.project_assets import validate_project_ref
from app.core.protection import PROTECTED_STATUSES
from app.ingest.service import add_review_snapshot
from app.models import Document, DocumentVersion, Evidence, Requirement, TestCase
from app.requirement import preparation_rules, version_examples
from app.requirement.document_material import matches_source, permission_changes, read_material
from app.requirement.document_sections import module_plans, propose_modules, section_text
from app.requirement.preparation import analyze, preview_text, sampled, sentences
from app.requirement.semantic_review import POLICY_VERSION, classify_clauses
from app.requirement.service import _requirement_fp
from app.testpoint.requirement_rules import document_changed


def _digest(*parts):
    return sha256(canonical([str(v) if hasattr(v, "isoformat") else v for v in parts]))


def _scoped(db, project_id):
    return (
        db.query(Requirement, Document)
        .join(Document, Requirement.document_id == Document.id)
        .filter(
            Requirement.project_id == project_id,
            Document.project_id == project_id,
            Requirement.deleted_at.is_(None),
            Document.deleted_at.is_(None),
        )
    )


def _get(db, project_id, rid):
    row = _scoped(db, project_id).filter(Requirement.id == rid).populate_existing().first()
    if not row:
        raise HTTPException(404, "在当前项目中找不到这条需求或其文档，请重新选择")
    return row


def _token(r, doc):
    return _digest(
        r.id,
        r.project_id,
        r.title,
        r.description,
        r.preconditions,
        r.postconditions,
        r.document_version_id,
        r.updated_at,
        r.review_status,
        r.locked,
        r.manual_edited,
        r.meta,
        doc.id,
        doc.name,
        doc.version,
        doc.content_hash,
        sha256(doc.raw),
    )


def _brief(r, doc):
    info = (r.meta or {}).get("preparation") or {}
    return {
        "id": r.id,
        "title": r.title,
        "document_name": doc.name,
        "mode": info.get("mode"),
        "project_id": r.project_id,
        "stale": r.stale,
        "review_status": r.review_status,
    }


def sources(db, project_id, q, page, saved):
    validate_project_ref(db, project_id)
    query = _scoped(db, project_id)
    if saved:
        query = query.filter(Requirement.meta["preparation"]["mode"].as_string().isnot(None))
    else:
        query = query.filter(Requirement.stale.is_(False))
    if q := q.strip():
        term = q.lstrip("#").strip()
        expressions = [Requirement.title.contains(q, autoescape=True), Document.name.contains(q, autoescape=True)]
        if term.isdecimal() and len(term) <= 18:
            expressions.append(Requirement.id == int(term))
        query = query.filter(or_(*expressions))
    size = 10
    rows = query.order_by(Requirement.id.desc()).limit(size).offset((page - 1) * size).all()
    return {"items": [_brief(*row) for row in rows], "total": query.count(), "page": page, "size": size}


def _source(db, project_id, source_id):
    if not source_id:
        return None
    r, doc = _get(db, project_id, source_id)
    if r.stale or document_changed(db, r):
        raise HTTPException(409, "原需求已失效或绑定版本与文档不一致，请核对文档后重新选择")
    text = (r.description or "").strip()
    if not text:
        raise HTTPException(409, "原需求缺少正文，无法只凭标题对比。请补齐描述后再试。")
    return {**_brief(r, doc), "text": text, "token": _token(r, doc), "document_version_id": r.document_version_id}


def changes(source, text, mode):
    if not source:
        return None
    old = sentences(source["text"])
    counts = Counter(old)
    added, kept = [], []
    for sentence in sentences(text):
        if counts[sentence]:
            counts[sentence] -= 1
            kept.append(sentence)
        else:
            added.append(sentence)
    if mode == "supplement":
        removed = []
        impact = "仅追加本次材料，未提及的内容不视为删除。与旧规则有冲突时，请确认优先级和适用范围。"
    else:
        removed = list(counts.elements())
        impact = "仅比较所选需求正文。旧句未出现可能是改写，请确认哪些预期应调整，哪些仍需回归。" if added or removed else "未发现增减句子，仍请检查语序、依赖条件和适用范围。"
    if source["mode"] == "supplement":
        impact = "所选原项是补充，仅对比这条补充，未合并更早的规则。" + impact
    delta = "。".join(added + removed)
    if re.search(r"\d|时限|截止|至少|最多", delta):
        impact += " 复查等值边界、单位和新旧条件能否区分。"
    if re.search(r"仅|禁止|不得|允许|权限|除外", delta):
        impact += " 复查受影响的角色、权限和例外。"
    pairs = version_examples.comparisons(source["text"], text)
    limit = version_examples.MAX_COMPARISONS
    if len(pairs) > limit:
        impact += f" 新旧条件仅展示前 {limit} 组，其余请拆分核对。"
    return {"added": added, "kept": kept, "removed": removed, "impact": impact,
            "comparisons": pairs[:limit]}


def document_preview(db, payload):
    doc, version = read_material(db, payload.project_id, payload)
    material = preview_text(version.raw, False, with_actions=True)
    propose_modules(version.raw, material)
    if changes := permission_changes(db, doc, version):
        material["permission_changes"] = changes
    return {
        **material, "text": version.raw, "mode": "new", "project_id": doc.project_id,
        **({"word_tables":len(version.parsed["tables"])} if doc.doc_type=="docx"
           and (version.parsed or {}).get("tables") else {}),
        "document_name": doc.name, "document_origin": {"document_id": doc.id, "version": doc.version},
        "source_id": None, "source_token": None, "source": None, "changes": None,
    }


def preview(db, payload):
    validate_project_ref(db, payload.project_id)
    source = _source(db, payload.project_id, payload.source_id)
    material = preview_text(payload.text, payload.assist, with_actions=True)
    if not source and not payload.assist:
        propose_modules(payload.text, material)
    diff = changes(source, payload.text, payload.mode)
    if source:
        version_examples.enrich(material["sheet"], diff, payload.mode == "supplement")
        material["title"] += " · 补充" if payload.mode == "supplement" else " · 改版"
        question = "新旧条件同时适用时优先执行哪条？还需保留哪些例外？" if payload.mode == "supplement" else "本次未出现的旧句是取消还是改写？原有验收条件中哪些要保留？"
        material["sheet"]["questions"].insert(0, {"question": question, "answer": ""})
    return {
        **payload.model_dump(exclude={"assist"}),
        **material,
        "source": source,
        "changes": diff,
        "source_token": source["token"] if source else None,
    }


def _linked_questions(requirement, clarifications):
    """Only match a saved link to a unique, unchanged question on its own requirement."""
    info = (requirement.meta or {}).get("preparation") or {}
    links = info.get("question_links")
    if (not links or requirement.stale or requirement.deleted_at
            or requirement.document_version_id != info.get("version_id")
            or sha256(requirement.description or "") != info.get("snapshot_hash")):
        return {}
    tracked = {c.id: c.question for c in clarifications if c.requirement_id == requirement.id}
    questions = info["sheet"]["questions"]
    counts = Counter(q["question"] for q in questions)
    unique = {q["question"]: q for q in questions if counts[q["question"]] == 1}
    return {
        link["id"]: unique[link["question"]] for link in links
        if link["question"] in unique and tracked.get(link["id"]) == link["question"]
    }


def linked_answers(requirement, clarifications):
    """Saving an answer never resolves its formal task."""
    return {key: item["answer"] for key, item in _linked_questions(requirement, clarifications).items()
            if item["answer"]}


def review_questions(requirement, clarifications, draft):
    """Expose only current sheet questions not already shown on a linked task."""
    if not draft["can_reuse"]:
        return {"state": "historical", "items": []}
    linked = {q["question"] for q in _linked_questions(requirement, clarifications).values()}
    return {
        "state": "current",
        "editable": not draft["read_only"],
        "items": [
            {"question": item["question"], "answer": item["answer"]}
            for item in draft["sheet"]["questions"] if item["question"] not in linked
        ],
    }


def review_notes(info, valid=True):
    """编辑问题或答复后，不允许把上一次口径继续当成当前确认结论。"""
    notes = info.get("review_notes", [])
    questions = info["sheet"]["questions"]
    counts = Counter(q["question"] for q in questions)
    active = {(q["question"], q["answer"]) for q in questions if counts[q["question"]] == 1}
    scenarios = {(item["label"], item["expected"]) for item in info["sheet"]["scenarios"]}
    results = []
    for note in notes:
        current = valid and (not note["question"] or (note["question"], note["answer"]) in active)
        items = [
            {**row, "drifted": row["action"] != "retire" and (row["label"], row.get("expected")) not in scenarios}
            for row in note["items"]
        ]
        results.append({**note, "current": current, "items": items})
    return results


def _check_saved_fields(info):
    """A partial historical JSON record must not hide the requirement or imply a blank answer."""
    def rows(items, fields):
        return isinstance(items, list) and all(
            isinstance(item, dict) and all(isinstance(item.get(key), kind) for key, kind in fields.items())
            for item in items
        )

    required = {"version_id", "snapshot_hash", "source_id", "source_token", "revision", "sheet", "analysis"}
    sheet = info.get("sheet") if isinstance(info, dict) else None
    if (
        not isinstance(sheet, dict) or not required.issubset(info)
        or type(info["version_id"]) is not int or type(info["revision"]) is not int
        or (info["source_id"] is not None and (type(info["source_id"]) is not int or "changes" not in info))
        or not rows(sheet.get("questions"), {"question": str, "answer": str})
        or not rows(sheet.get("scenarios"), {"label": str, "expected": str})
        or not rows(info.get("question_links", []), {"id": int, "question": str})
    ):
        raise HTTPException(409, "准备单记录不完整，无法核对答复。请回需求详情核对原文。")


def unanswered_questions(info) -> list[str] | None:
    """None means the saved answers cannot be checked, distinct from a completed sheet."""
    try:
        _check_saved_fields(info)
    except HTTPException:
        return None
    return [item["question"] for item in info["sheet"]["questions"]
            if item["question"].strip() and not item["answer"].strip()]


def detail(db, project_id, rid):
    validate_project_ref(db, project_id)
    r, doc = _get(db, project_id, rid)
    info = (r.meta or {}).get("preparation")
    if not info:
        raise HTTPException(404, "该需求没有测试准备单")
    _check_saved_fields(info)
    version = db.get(DocumentVersion, info["version_id"])
    original = section_text(version.raw, info) if version and version.raw else None
    if not original or version.document_id != doc.id or sha256(original) != info["snapshot_hash"]:
        raise HTTPException(409, "无法验证准备单原文快照，请回需求详情核对依据")
    reason = ""
    valid = (
        not r.stale
        and not document_changed(db, r)
        and r.document_version_id == version.id
        and doc.raw == version.raw
        and r.description == original
        and (not {"document_origin","section"}.intersection(info) or matches_source(doc, version, info))
    )
    if not valid:
        reason = "需求或原文版本已变化，以下仅供回看。请重新核对原文。"
    elif r.locked or r.review_status in PROTECTED_STATUSES:
        reason = "需求已锁定或已复核，准备单只读。可从原需求另起补充或改版。"
    source = None
    if info["source_id"]:
        try:
            source = _source(db, project_id, info["source_id"])
        except HTTPException:
            pass
        if not source or source["token"] != info["source_token"]:
            valid = False
            source = None
            reason = "原需求已变更或不可用，旧对比已隐藏。请先核对原需求。"
    can_reuse = valid and r.review_status != "rejected" and (not source or source["review_status"] != "rejected")
    related = children(db, project_id, r.id)
    return {
        **_brief(r, doc),
        "revision": info["revision"],
        "case_count": db.query(TestCase.id).filter_by(
            project_id=project_id, requirement_id=rid, deleted_at=None
        ).count(),
        "sheet": info["sheet"],
        "text": original,
        **({"section": info["section"]} if "section" in info else {}),
        **({"document_origin": info["document_origin"]} if "document_origin" in info else {}),
        "analysis": info["analysis"],
        "source": source,
        "source_id": info["source_id"],
        "source_token": info["source_token"],
        "changes": info["changes"] if source else None,
        "related": related,
        "read_only": reason,
        "review_notes": review_notes(info, can_reuse),
        "can_reuse": can_reuse,
        "notice": info.get("notice", ""),
        **({"user_story": info["user_story"]} if info.get("user_story") else {}),
        **({"tracked_questions": True} if info.get("question_links") else {}),
        "edit_token": _token(r, doc),
        "document_version_id": r.document_version_id,
    }


def original_preview(db, draft):
    """只为可验证的新增原文重新推演。独立返回，不写入准备单，不使用人工场景、问题答复或外部模型。"""
    if (not draft.get("id") or not draft.get("can_reuse") or draft.get("mode") != "new"
            or draft.get("source_id") or draft.get("stale")):
        return None
    req = db.get(Requirement, draft["id"])
    if (not preparation_rules.is_pasted(req) or req.project_id != draft["project_id"]
            or req.description != draft["text"] or not preparation_rules.verified_original(db, req)):
        return None
    from app.casegen.preparation_preview import build_preview
    groups, conflicts = analyze(req.description)
    panel, _ = build_preview(req.description, groups, conflicts)
    return panel if panel["planned"] else None


def children(db, project_id, rid):
    linked = (
        _scoped(db, project_id)
        .filter(Requirement.meta["preparation"]["source_id"].as_integer() == rid)
        .order_by(Requirement.id.desc())
        .all()
    )
    return [_brief(*row) for row in linked]


def _snapshot_info(payload, identity, source, version):
    groups, _ = analyze(payload.text)
    info = {
        "mode": payload.mode,
        "source_id": payload.source_id,
        "source_token": payload.source_token,
        "identity": identity,
        "revision": 1,
        "analysis": groups,
        "sheet": payload.sheet.model_dump(),
        "version_id": version.id,
        "snapshot_hash": version.content_hash,
        "changes": changes(source, payload.text, payload.mode),
    }
    if sampled(groups["rules"]):
        info["notice"] = "场景仅抽样，请按完整原文补齐其余条件，特别核对限制和例外。"
    return info


def create(db: Session, payload):
    _begin(db)
    validate_project_ref(db, payload.project_id)
    source = _source(db, payload.project_id, payload.source_id)
    if (source["token"] if source else None) != payload.source_token:
        raise HTTPException(409, "原需求已变化，请保留当前编辑，重新生成后再核对差异")
    original = None
    if payload.document_origin:
        if payload.mode != "new" or source:
            raise HTTPException(422, "文档起草仅用于完整原文，不能指定其他需求。")
        original = read_material(db, payload.project_id, payload.document_origin)
        doc, version = original
        if payload.text != version.raw.strip():
            raise HTTPException(409, "原文与文档不一致，未保存。请核对版本或将修改后的文字单独粘贴起草。")
        # 请求模型清理首尾空白。正文与证据必须恢复文档原有空行，行号才能回查。
        payload = payload.model_copy(update={"text": version.raw})
        identity = _digest("document", doc.project_id, doc.id, version.id, version.content_hash, version.raw)
    else:
        identity = _digest(payload.project_id, payload.mode, payload.source_id, payload.source_token, payload.text)
    previous = (
        _scoped(db, payload.project_id)
        .filter(Requirement.meta["preparation"]["identity"].as_string() == identity)
        .first()
    )
    if previous:
        return {**detail(db, payload.project_id, previous[0].id), "duplicate": True}
    doc, version = original or add_review_snapshot(db, payload.project_id, payload.title, payload.text)
    info = _snapshot_info(payload, identity, source, version)
    if original:
        info.update(document_origin=payload.document_origin.model_dump(), file_hash=version.content_hash,
                    snapshot_hash=sha256(version.raw))
    r = _insert(db, payload, doc, version, info)
    result = detail(db, payload.project_id, r.id)
    db.commit()
    return {**result, "duplicate": False}


def _insert(db, payload, doc, version, info):
    section = info.get("section")
    module = section["title"] if section else "需求评审"
    quotes = preparation_rules.supported_quotes(payload.text)
    exact_target = quotes == [payload.text.strip().rstrip("。")]
    r = Requirement(
        document_id=doc.id,
        document_version_id=version.id,
        project_id=doc.project_id,
        title=payload.title,
        description=payload.text,
        module_name=module,
        manual_edited=True,
        review_status="needs_review",
        reasoning_type="explicit" if exact_target or section else "unknown",
        fingerprint=_requirement_fp(doc.id, module, payload.title),
    )
    db.add(r)
    db.flush()
    ev = Evidence(
        document_id=doc.id,
        document_version_id=version.id,
        project_id=doc.project_id,
        target_type="requirement",
        target_id=r.id,
        quote=payload.text,
        section="评审原文",
    )
    db.add(ev)
    db.flush()
    r.meta = {
        "preparation": info,
        "semantic_review": {
            "policy_version": POLICY_VERSION,
            "document_version_id": version.id,
            "source_classifications": [
                {
                    "evidence_id": ev.id,
                    "target_type": ev.target_type,
                    "target_id": r.id,
                    "section": ev.section,
                    "kind": None,
                    "document_version_id": version.id,
                    "source_offset": section["start"] if section else 0,
                    "clauses": classify_clauses(ev.quote),
                }
            ],
        },
    }
    preparation_rules.attach_rules(db, r, version, quotes)
    record(
        db,
        target_type="requirement",
        target_id=r.id,
        action="create",
        reviewer="ui",
        reason="保存需求测试准备单",
        after={
            "title": r.title,
            "document_version_id": version.id,
            "mode": payload.mode,
            "source_id": payload.source_id,
            "source_token": payload.source_token,
            "review_status": r.review_status,
            "revision": 1,
            "rule_count": len(quotes),
            "sheet": info["sheet"],
        },
    )
    db.flush()
    return r


def create_modules(db, payload, prepare):
    """一笔事务一次生成同版独立需求。不覆盖人工修改，不补活已删除章节。"""
    _begin(db)
    pid=payload.project_id
    validate_project_ref(db,pid)
    original=read_material(db,pid,payload.document_origin) if payload.document_origin else None
    raw=original[1].raw if original else payload.text
    if raw.strip()!=payload.text:
        raise HTTPException(409, "正文已变化，请重读本版文档。")
    plans=module_plans(raw)
    if not plans or [hint for _,hint,_ in plans]!=[item.model_dump() for item in payload.modules]:
        raise HTTPException(409,"章节或检查项已变化，请按完整原文重新预览。")
    identities=[_digest("section",pid,original[1].id if original else None,raw,part.start,part.end)
                for part,_,_ in plans]
    requirements=db.query(Requirement).filter(
        Requirement.project_id==pid, Requirement.meta["preparation"]["identity"].as_string().in_(identities)
    ).populate_existing().all()
    ids=[]
    if requirements:
        prior={r.meta["preparation"]["identity"]:r for r in requirements}
        if (len(prior)!=len(identities) or len(requirements)!=len(prior)
                or len({r.document_version_id for r in requirements})!=1
                or any(not preparation_rules.verified_original(db,r) for r in requirements)):
            raise HTTPException(409,"这批需求已有变动。请在已存准备单中核对，未覆盖或恢复历史记录。")
        ids=[prior[key].id for key in identities]
        doc_id=requirements[0].document_id
    else:
        # 所有章节都需先通过相同的长度和脱敏校验，才创建新快照。
        drafts=[prepare(project_id=pid,text=section.body(raw),mode="new",title=section.title,
                        sheet=sheet,document_origin=payload.document_origin) for section,_,sheet in plans]
        doc,version=original or add_review_snapshot(db,pid,plans[0][0].title+"等",raw)
        doc_id=doc.id
        for (section,_,_),identity,draft in zip(plans,identities,drafts,strict=True):
            info=_snapshot_info(draft,identity,None,version)
            info.update(section=section._asdict(),full_hash=sha256(raw),snapshot_hash=sha256(draft.text))
            if original:
                info.update(document_origin=payload.document_origin.model_dump(),file_hash=version.content_hash)
            req=_insert(db,draft,doc,version,info)
            if not preparation_rules.verified_original(db,req):
                raise HTTPException(409,"章节与文档证据不一致，整批未保存。")
            ids.append(req.id)
    db.commit()
    return dict(project_id=pid,document_id=doc_id,requirement_ids=ids,duplicate=bool(requirements))


def update(db: Session, rid, payload):
    _begin(db)
    current = detail(db, payload.project_id, rid)
    if current["read_only"] or current["edit_token"] != payload.edit_token:
        raise HTTPException(409, current["read_only"] or "准备单版本已变化，上次提交可能已保存。请先复制本次编辑，再重新打开核对。")
    sheet = payload.sheet.model_dump()
    if current["title"] == payload.title and current["sheet"] == sheet:
        return current
    r = db.get(Requirement, rid)
    revision = current["revision"] + 1
    r.meta = {**r.meta, "preparation": {**r.meta["preparation"], "sheet": sheet, "revision": revision}}
    r.title, r.manual_edited = payload.title, True
    r.fingerprint = _requirement_fp(r.document_id, r.module_name, r.title)
    record(
        db,
        target_type="requirement",
        target_id=rid,
        action="update",
        reviewer="ui",
        reason="人工修改需求测试准备单",
        before={k: current[k] for k in ("title", "sheet", "revision")},
        after={"title": r.title, "sheet": sheet, "revision": revision},
    )
    db.flush()
    result = detail(db, payload.project_id, rid)
    db.commit()
    return result
