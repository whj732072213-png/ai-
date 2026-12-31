"""隔离数据生命周期。动作只接受自己的批次，行内容只能由已注册模板产生。"""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core import project_assets
from app.core.audit import record
from app.core.conflict import obj_has_unresolved
from app.core.fingerprint import build, canonical
from app.fixtures.party import PARTIES
from app.fixtures.recipes import CATALOG, LABELS, VERSION, recommend
from app.fixtures.transitions import transition, differences
from app.models import FixtureBatch, Project, Requirement, ReviewRecord
from app.requirement import preparation_store as store

_EVENT_LABELS = {
    "prepare": "准备初态",
    "interrupt": "模拟中断",
    "restore": "恢复初态",
    "exercise": "模拟变化",
    "replay": "重复送达",
    "cleanup": "清理并回查",
}
_STATES = {"ready", "changed", "interrupted", "cleaned"}


def _conflict(reason):
    raise HTTPException(409, reason)


def _source(db, pid, rid):
    draft = store.detail(db, pid, rid)
    req = db.get(Requirement, rid)
    if not draft["can_reuse"] or obj_has_unresolved(req):
        _conflict("准备单、原文或审核状态不可用，请重新核对。已生成的样本可从数据记录清理。")
    return draft


def _current(db, b):
    try:
        return _source(db, b.project_id, b.preparation_id)["edit_token"] == b.source_token
    except HTTPException:
        return False


def _manifest(b):
    # 以服务端持有的整批内容、范围和状态检测漂移，不能由客户端提交任意行或条件。
    return build(
        {
            "id": b.id,
            "project": b.project_id,
            "source": b.preparation_id,
            "title": b.source_title,
            "version": b.source_token,
            "request": b.request_digest,
            "key": b.request_id,
            "exclusive": b.exclusive,
            "recipe": b.recipe,
            "format": b.recipe_version,
            "template": b.recipe_digest,
            "revision": b.revision,
            "status": b.status,
            "rows": b.rows,
        }
    )


def _owned(b):
    if b.manifest != _manifest(b) or b.status not in _STATES or type(b.rows) is not list:
        return False
    if (b.status == "cleaned") != (len(b.rows) == 0):
        return False
    return all(
        isinstance(row, dict) and row.get("id") == f"LAB-{b.id}-{i}" for i, row in enumerate(b.rows, 1)
    )


def _known(b):
    recipe = CATALOG.get(b.recipe)
    return bool(
        recipe
        and b.recipe_version == VERSION
        and b.recipe_digest == recipe.digest()
        and canonical(recipe.render(b.id, b.status)) == canonical(b.rows)
    )


def _project(db, pid):
    return db.query(FixtureBatch).filter_by(project_id=pid, deleted_at=None)


def _get(db, pid, bid):
    project_assets.validate_project_ref(db, pid)
    batch = _project(db, pid).filter_by(id=bid).populate_existing().first()
    if not batch:
        raise HTTPException(404, "在本项目中找不到该批次。")
    return batch


def _brief(b):
    ok = _owned(b)
    item = CATALOG.get(b.recipe)
    return {
        "id": b.id,
        "preparation_id": b.preparation_id,
        "project_id": b.project_id,
        "recipe": b.recipe if item else "",
        "title": item.name if item else "历史模板",
        "source_title": b.source_title if ok else "",
        "count": len(b.rows) if type(b.rows) is list else 0,
        "exclusive": b.exclusive,
        "status": b.status if b.status in _STATES else "unknown",
        "verified": ok,
        "revision": b.revision,
        "updated_at": b.updated_at,
    }


def listing(db, pid, active, page):
    query = (
        db.query(FixtureBatch)
        .join(Project, Project.id == FixtureBatch.project_id)
        .filter(
            FixtureBatch.deleted_at.is_(None),
            Project.status != "archived",
        )
    )
    if pid:
        query = query.filter(FixtureBatch.project_id == pid)
    opened = query.filter(FixtureBatch.status != "cleaned")
    if active:
        query = opened
    size = 12
    items = (
        query.order_by(FixtureBatch.updated_at.desc(), FixtureBatch.id.desc())
        .offset((page - 1) * size)
        .limit(size)
    )
    return {
        "items": [_brief(b) for b in items],
        "total": query.count(),
        "live": opened.count(),
        "page": page,
        "size": size,
    }


def _active(db, pid, rid):
    return (
        _project(db, pid).filter_by(preparation_id=rid).filter(FixtureBatch.status != "cleaned").one_or_none()
    )


def _description(key):
    recipe = CATALOG[key]
    if key == "partial":
        return "同单 2 张退 1 张，另有 1 张他单对照。只释放申请票一次。"
    if key == "capacity":
        initial = recipe.initial[0]
        return f"固定样本上限 {initial['limit']}，已分配 {initial['used']}。{recipe.steps[1]}。请核对是否适用。"
    return recipe.steps[1]


def plan(db, pid, rid):
    draft = _source(db, pid, rid)
    active = _active(db, pid, rid)
    suggested = recommend(draft["analysis"]["rules"], source=draft["text"])
    return {
        "project_id": pid,
        "preparation_id": rid,
        "edit_token": draft["edit_token"],
        "recipe": suggested,
        "active": _brief(active) if active else None,
        "options": [
            {
                "key": k,
                "name": r.name,
                "action": r.action,
                "count": len(r.initial),
                "description": _description(k),
                "snapshot": build(dict(source=draft["edit_token"], recipe=k, digest=r.digest()))[:16],
            }
            for k, r in CATALOG.items()
            if k not in PARTIES or k == suggested
        ],
    }


def _events(db, batch):
    # 审计保留全量。日常展示最近记录，额外保留首次中断便于复测对照。
    query = db.query(ReviewRecord).filter_by(target_type="fixture", target_id=batch.id)
    recent = query.order_by(ReviewRecord.id.desc()).limit(30).all()[::-1]
    first = query.filter_by(action="interrupt").order_by(ReviewRecord.id).first()
    if first and first not in recent:
        recent.insert(0, first)
    return [
        {
            "action": event.action,
            "label": _EVENT_LABELS[event.action],
            "time": event.created_at,
            "revision": event.after["revision"],
            "remaining": event.after["remaining"],
            "note": event.reason,
        }
        for event in recent
        if event.action in _EVENT_LABELS
    ]


def _detail(db, b, *, reused=False):
    item = _brief(b)
    current = item["verified"] and _current(db, b)
    known = item["verified"] and _known(b)
    active = b.status != "cleaned"
    reason = ""
    if not item["verified"]:
        reason = "清单或归属不一致，已停止读写。请保留现场并核对本机数据库备份。"
    elif active and not current:
        reason = "需求、项目或原文已变动。样本不再提供给测试，只能清理本批。"
    elif active and not known:
        reason = "模板版本已变化，只能清理本批。"
    elif active and b.status == "interrupted":
        reason = "模拟中断，批次仍有样本。可恢复初态，或复位后重试并清理。"
    return {
        **item,
        "token": _manifest(b),
        "source_current": current,
        "reused": reused,
        "warning": reason,
        "fields": LABELS,
        "events": _events(db, b),
        "action_label": CATALOG[b.recipe].action if known else "",
        "can_use": active and current and known,
        "rows": b.rows if active and current and known else [],
        "delta": differences(b, CATALOG[b.recipe]) if active and current and known else [],
    }


def read(db, pid, bid):
    return _detail(db, _get(db, pid, bid))


def dataset(db, pid, bid, revision):
    b = _get(db, pid, bid)
    if (
        b.revision != revision
        or b.status not in {"ready", "changed"}
        or not _owned(b)
        or not _known(b)
        or not _current(db, b)
    ):
        _conflict("样本已变化、中断或已清理，请回到数据记录确认本批状态。")
    return {
        "schema": "atp-fixtures/v1",
        "synthetic": True,
        "project_id": pid,
        "batch_id": bid,
        "preparation_id": b.preparation_id,
        "recipe": b.recipe,
        "revision": revision,
        "status": b.status,
        "rows": b.rows,
    }


def _checkpoint(db, b, action, status, note):
    """所有里程碑都在一个事务内落库、读回并核对。外层操作失败时状态和轨迹一起回滚。"""
    previous = {"status": b.status, "remaining": len(b.rows), "revision": b.revision}
    if status in ("changed", "interrupted"):
        b.rows = transition(b, CATALOG[b.recipe], status)
    elif status == "cleaned":
        b.rows = []
    else:
        b.rows = CATALOG[b.recipe].render(b.id, "ready")
    b.status, b.revision = status, b.revision + 1
    b.manifest = _manifest(b)
    expected = b.manifest
    db.flush()
    db.refresh(b)
    if not _owned(b) or b.manifest != expected or (status != "cleaned" and not _known(b)):
        _conflict("写入后的清单不一致，已回滚，请检查存储。")
    record(
        db,
        target_type="fixture",
        target_id=b.id,
        action=action,
        reviewer="local" if b.exclusive else "ui",
        before=previous,
        reason=note,
        after={
            "project_id": b.project_id,
            "preparation_id": b.preparation_id,
            "status": b.status,
            "remaining": len(b.rows),
            "revision": b.revision,
            "recipe": b.recipe,
        },
    )


def _cleanup(db, b):
    if not _owned(b):
        _conflict("清单或归属变化，未清理任何样本。")
    _checkpoint(db, b, "cleanup", "cleaned", f"仅回收本批 {len(b.rows)} 条样本，回读活动样本为零。")


def _change(db, b, action):
    recipe = CATALOG[b.recipe]
    if action == "interrupt":
        if b.status != "ready":
            _conflict("请先恢复初态，再做中断演练。")
        _checkpoint(db, b, action, "interrupted", recipe.steps[0])
        return
    if action in {"restore", "exercise_clean"} and b.status != "ready":
        _checkpoint(db, b, "restore", "ready", "按同一批次恢复所有初始字段及对照项。")
    if action == "restore":
        return
    if b.status == "interrupted":
        _conflict("当前演练中断，请先恢复初态。")
    if b.status == "changed":
        _checkpoint(db, b, "replay", "changed", "再次应用同一事件，逐行回读状态不变。")
        return
    _checkpoint(db, b, "exercise", "changed", recipe.steps[1])
    if action == "exercise_clean":
        _cleanup(db, b)


def _finish(db, b, reused=False):
    db.flush()
    result = _detail(db, b, reused=reused)
    db.commit()
    return result


def create(db: Session, payload):
    store._begin(db)
    pid, rid = payload.project_id, payload.preparation_id
    draft = _source(db, pid, rid)
    if draft["edit_token"] != payload.edit_token:
        _conflict("准备单已变化，请重新打开后再准备数据。")
    fingerprint = build(payload.model_dump(exclude={"request_id"}))
    existing = _project(db, pid).filter_by(request_id=payload.request_id).first()
    if existing:
        if existing.request_digest != fingerprint or not _owned(existing):
            _conflict("请求标识已使用或批次无法核对，未另建数据。")
        return _finish(db, existing, True)
    active = _active(db, pid, rid)
    if active:
        if (
            payload.exclusive
            or active.exclusive
            or payload.exercise_clean
            or not _owned(active)
            or active.source_token != payload.edit_token
            or (payload.recipe and payload.recipe != active.recipe)
        ):
            _conflict("已有未清理批次，请先从数据记录核对和清理。")
        return _finish(db, active, True)
    suggested = recommend(draft["analysis"]["rules"], source=draft["text"])
    if payload.recipe in PARTIES and payload.recipe != suggested:
        _conflict("同单人数与当前准备单不一致，请重新核对后准备。")
    recipe = payload.recipe or suggested
    if recipe not in CATALOG:
        raise HTTPException(422, "未识别到适用的模板，请选择一种隔离数据。")
    b = FixtureBatch(
        project_id=pid,
        preparation_id=rid,
        source_token=payload.edit_token,
        source_title=draft["title"][:160],
        request_id=payload.request_id,
        request_digest=fingerprint,
        recipe=recipe,
        recipe_version=VERSION,
        recipe_digest=CATALOG[recipe].digest(),
        exclusive=payload.exclusive,
        rows=[],
        manifest="",
        status="preparing",
        revision=0,
    )
    db.add(b)
    db.flush()
    _checkpoint(db, b, "prepare", "ready", "按模板生成合成样本，核对批次与编号。")
    if payload.exercise_clean:
        _change(db, b, "exercise_clean")
    return _finish(db, b)


def act(db: Session, bid, payload):
    store._begin(db)
    b = _get(db, payload.project_id, bid)
    if (
        not _owned(b)
        or b.revision != payload.revision
        or b.manifest != payload.token
        or b.status == "cleaned"
    ):
        _conflict("批次已变化、已清理或清单不一致。请刷新后复核，未重复操作。")
    if (
        b.exclusive
        and b.request_id != payload.owner
        and not (payload.release_abandoned and payload.action == "cleanup")
    ):
        _conflict("本机脚本独占中，确认脚本已退出后才可回收。")
    if payload.action == "cleanup":
        _cleanup(db, b)
    else:
        if not _known(b) or not _current(db, b):
            _conflict("原需求、数据或模板已变更，仅允许核实后清理。")
        _change(db, b, payload.action)
    return _finish(db, b)


_counts = project_assets.RowCounts(omit_zero=True, fixture_batches=FixtureBatch)


def _archive(db, pid, now: datetime, apply):
    counts = _counts(db, pid)
    if apply:
        for b in _project(db, pid).all():
            if not _owned(b):
                _conflict("有样本清单不一致，本次归档已回滚，请核对数据记录。")
            if b.status != "cleaned":
                if b.exclusive:
                    _conflict("请先等待独占的本机测试结束或处理遗留批次。")
                _cleanup(db, b)
            b.deleted_at = now
    return counts


project_assets.register_count_provider("fixture_batches", _counts)
project_assets.register_archive_hook("fixture_batches", _archive)
