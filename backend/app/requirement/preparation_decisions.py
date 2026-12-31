"""将用户选择的评审意见一次写入。原文、历史用例和审核结论都不由建议引擎更新。"""
from copy import deepcopy
import unicodedata

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.casegen.versions import save_manual_version
from app.core.audit import record
from app.core.protection import is_protected_obj
from app.models import Clarification, Requirement, TestCase
from app.requirement import preparation_impact as impact, preparation_store as store


def _resolve(db, view):
    link = view.get("clarification")
    if not link or link["status"] != "open":
        raise HTTPException(409, "没有唯一匹配且仍开放的待办，未关闭任何问题。")
    task = db.get(Clarification, link["id"])
    task.status = "resolved"
    record(db, target_type="requirement", target_id=view["id"], action="update", reviewer="ui",
           reason="人工核对准备单答复后标记已解决", before={"status": "open"},
           after={"status": task.status, "clarification_id": task.id, "question": task.question,
                  "answer": view["answer"]})


def _edit_case(db, row, view, expected):
    if not view["focus"] or not row.get("can_edit_case"):
        raise HTTPException(409, "这条用例属于旧版、已复核或受保护，只可在准备单中另做设计。")
    case = db.get(TestCase, row["case_id"])
    if (case.requirement_id != view["id"] or case.project_id != view["project_id"]
            or case.version != row["version"] or is_protected_obj(case)):
        raise HTTPException(409, "用例版本或保护状态已变化，请重查。")
    if expected == case.expected_result:
        raise HTTPException(409, "新预期与原用例相同。如需保留，请选择沿用。")
    before = {"expected_result": case.expected_result, "status": case.status, "version": case.version}
    case.expected_result, case.status = expected, "needs_review"
    reason = f"人工核对需求 {view['id']} 准备单第 {view['revision']} 版的答复，修订预期"
    save_manual_version(db, case, reason, recheck=True)
    record(db, target_type="test_case", target_id=case.id, action="update", reviewer="ui",
           reason=reason, before=before, after={
               "expected_result": expected, "status": case.status, "version": case.version,
               "requirement_id": view["id"], "question": view["question"], "answer": view["answer"],
           })
    return case.version


def _name(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _design(choice, row):
    if choice.action == "keep":
        if choice.label or choice.expected:
            raise HTTPException(422, "沿用时不接受替换内容，请选择修改。")
        return {"label": row["label"], "expected": row["expected"]}
    if not choice.expected:
        raise HTTPException(422, "请为选中的设计填写可验证的预期。")
    return {"label": choice.label or row["label"], "expected": choice.expected}


def _merge(scenarios, edits, additions):
    """按预演时的行号一次合并，前一项停用不能让后一项写错。"""
    merged = [edits.get(i, row) for i, row in enumerate(scenarios, 1)]
    merged = [item for item in merged if item is not None]
    for new in additions:
        if new in merged:
            continue
        if any(_name(item["label"]) == _name(new["label"]) for item in merged):
            raise HTTPException(409, "这份准备单有同名但预期不同的场景，请先区分标题。")
        merged.append(new)
    if not 1 <= len(merged) <= 50:
        raise HTTPException(409, "每份准备单需保留 1 到 50 个场景，请调整所选项。")
    if len({_name(item["label"]) for item in merged}) != len(merged):
        raise HTTPException(409, "场景标题重复，请先区分同名场景。")
    return merged


def _apply_choices(db, view, choices, sheet):
    by_key = {row["key"]: row for row in view["rows"]}
    changes, additions, selected = {}, [], []
    for choice in choices:
        row = by_key.get(choice.key)
        if not row:
            raise HTTPException(409, "所选项目未列入本次预演。请重新查看影响。")
        is_new = row["kind"] == "new"
        if is_new != (choice.action == "add") or (choice.write_case and choice.action != "edit"):
            raise HTTPException(422, "选项与可用的处理方式不符。")
        entry = {
            "key": row["key"], "action": choice.action, "label": row["label"], "source_label": row["label"],
            "reason": choice.reason or row["reason"], "case_id": row.get("case_id"),
            "version": row.get("version"), "before": row["expected"],
        }
        # 只在当前准备单中处理原位场景，旧版的 position 属于另一个不可变的快照。
        position = row.get("position") if view["focus"] else None
        if not position and choice.action in ("edit", "add"):
            position = row.get("target_position")
        if row.get("adopted") == choice.action and choice.action in ("keep", "retire"):
            raise HTTPException(409, "这一处理已采纳，请取消重复选择。")
        if choice.action == "retire":
            if not choice.reason:
                raise HTTPException(422, "停用前请填写本版不再适用的原因。")
            if position:
                changes[position] = None
        else:
            item = _design(choice, row)
            entry.update(item)
            if choice.write_case:
                entry["written_version"] = _edit_case(db, row, view, item["expected"])
            if position and choice.action in ("edit", "add"):
                changes[position] = item
            elif not position:
                additions.append(item)
        selected.append(entry)
    if choices:
        sheet["scenarios"] = _merge(sheet["scenarios"], changes, additions)
    return selected


def _note(info, view, payload, selected):
    """同一问题的新选择保留其他已采纳项。历史修订由 ReviewRecord 留存。"""
    notes = list(info.get("review_notes", []))
    key = (view.get("question"), view.get("answer"))
    prior = next((n for n in notes if (n.get("question"), n.get("answer")) == key), {})
    entries = {row["key"]: row for row in prior.get("items", [])}
    entries.update({row["key"]: row for row in selected})
    note = {
        "question": key[0], "answer": key[1], "source_id": view["source_id"],
        "revision": info["revision"] + 1, "rule": payload.rule or prior.get("rule", ""),
        "check": payload.check or prior.get("check", ""), "items": list(entries.values()),
        "resolved": payload.resolve or prior.get("resolved", False),
    }
    return [note, *(n for n in notes if n is not prior)]


def apply(db: Session, rid: int, payload) -> dict:
    store._begin(db)
    view = impact.preview(db, payload.project_id, rid, payload.focus, with_related=False)
    if view["token"] != payload.token:
        raise HTTPException(409, "准备单、问题或关联用例已变化。请重新打开核对，本次未重复写入。")
    if message := view["read_only"] or view["blocked"]:
        raise HTTPException(409, message)
    req = db.get(Requirement, rid)
    info = req.meta["preparation"]
    sheet = deepcopy(info["sheet"])
    if not payload.focus and (payload.resolve or payload.rule or payload.check):
        raise HTTPException(422, "版本影响只处理设计，如需采纳答复，请打开对应问题。")
    if payload.resolve:
        _resolve(db, view)
    selected = _apply_choices(db, view, payload.choices, sheet)
    notes = _note(info, view, payload, selected)
    if sheet == info["sheet"] and not payload.resolve and any(
        all(previous.get(k) == v for k, v in notes[0].items() if k != "revision")
        for previous in info.get("review_notes", [])
    ):
        raise HTTPException(409, "这些内容已经采纳，无需重复保存。")
    updated = {**info, "revision": info["revision"] + 1, "review_notes": notes, "sheet": sheet}
    req.meta, req.manual_edited = {**req.meta, "preparation": updated}, True
    record(db, target_type="requirement", target_id=rid, action="update", reviewer="ui",
           reason="人工确认评审答复与设计影响" if payload.focus else "人工确认版本影响",
           before={"revision": info["revision"], "sheet": info["sheet"]},
           after={"revision": updated["revision"], "sheet": sheet, "decision": notes[0]})
    db.flush()
    result = store.detail(db, payload.project_id, rid)
    db.commit()
    return result
