"""本机按已核实的影响范围登记最少字段的 CI 文件和外部回执。无环境参数或执行入口。"""
from collections import deque
import secrets
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.db import get_db
from app.models import ReviewRecord
from app.reports import ci_contract as contract
from app.reports.regression_advice import AdviceRequest, PATTERN, review
from app.reports.regression_impact import _ImpactRoute, Identifier
from app.requirement.preparation_store import _begin

router = APIRouter(prefix="/impact/ci", route_class=_ImpactRoute)
PLAN = "ci_export"
RESULT = "ci_receipt"


class CiCheck(AdviceRequest):
    snapshot: str = Field(pattern=PATTERN)


class CiExport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis: CiCheck
    build_id: StrictInt = Field(gt=0, le=contract.MAX_BUILD)
    case_ids: list[Identifier] = Field(min_length=1, max_length=contract.MAX_CASES)


class CiImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis: CiCheck
    plan_id: str = Field(pattern="^[a-f0-9]{32}$")
    receipt: str = Field(min_length=1, max_length=contract.MAX_SIZE)


def _stale():
    raise HTTPException(409, "找不到对应的当前计划。请核对项目、来源、用例版本、历史记录和构建编号。")


def _scope_check(db, analysis):
    # 共享事务保证核对后至落库间不会插入另一项编辑、计划或回执。
    _begin(db)
    return review(analysis, db)


def _query(db, pid, binding, action):
    return db.query(ReviewRecord).filter(
        ReviewRecord.target_type == "ci_scope",
        ReviewRecord.target_id == pid,
        ReviewRecord.action == action,
        ReviewRecord.after["binding"].as_string() == binding,
    )


def _plans(db, pid, binding):
    return _query(db, pid, binding, PLAN).order_by(ReviewRecord.id.desc())


def _receipts(db, pid, binding, plan_id):
    return (
        _query(db, pid, binding, RESULT)
        .filter(ReviewRecord.after["plan_id"].as_string() == plan_id)
        .order_by(ReviewRecord.id)
    )


def _record(db, pid, binding, plan_id, action, body):
    record(
        db,
        target_type="ci_scope",
        target_id=pid,
        action=action,
        reviewer="ui",
        after={"binding": binding, "plan_id": plan_id, "payload": body},
        reason="只读 CI 计划已登记，尚未执行。" if action == PLAN else "外部 CI 回执已登记，来源未认证，不计入平台测试结果。",
    )


def _restore(event):
    try:
        plan = contract.validate_plan(event.after["payload"])
        if event.target_id != plan["project_id"] or event.after["plan_id"] != plan["plan_id"]:
            _stale()
        return plan
    except (contract.Invalid, KeyError, TypeError):
        _stale()


def _entry(db, binding, plan):
    seen = _receipts(db, plan["project_id"], binding, plan["plan_id"])
    first = latest = None
    recent = deque(maxlen=5)
    try:
        for n, event in enumerate(seen.yield_per(32), 1):
            if latest and latest is not first:
                recent.appendleft(latest)
            latest = contract.summarize(event.after["payload"], plan)
            if latest["attempt"] != n:
                _stale()
            if not first and latest["status"] == "failed":
                first = latest
    except (contract.Invalid, KeyError, TypeError):
        _stale()
    return dict(
        plan=plan,
        first_failure=first,
        latest=latest,
        recent=list(recent),
        executed=False,
        verified=False,
        release_authorized=False,
    )


def _finish(db, a, binding, plan, duplicate=False):
    db.flush()
    entry = _entry(db, binding, plan)
    db.commit()
    return dict(project_id=a["project_id"], snapshot=a["snapshot"], duplicate=duplicate, entry=entry)


@router.post("/history")
def history(check: CiCheck, page: int = Query(1, ge=1, le=10**6), db: Session = Depends(get_db)):
    a, binding = review(check, db)
    plans = _plans(db, a["project_id"], binding)
    return dict(
        project_id=a["project_id"],
        snapshot=a["snapshot"],
        total=plans.count(),
        page=page,
        size=8,
        items=[_entry(db, binding, _restore(r)) for r in plans.offset((page - 1) * 8).limit(8)],
    )


@router.post("/plan")
def export(payload: CiExport, db: Session = Depends(get_db)):
    a, binding = _scope_check(db, payload.analysis)
    pid = a["project_id"]
    selected = set(payload.case_ids)
    available = {r["id"]: r for r in a["rows"] if r["ci"]}
    must = {k for k, r in available.items() if r["selection"] == "include"}
    if not must or len(selected) != len(payload.case_ids) or not must <= selected <= available.keys():
        raise HTTPException(409, "请按当前只读推荐范围重新核对。可额外选入同组检查，不能遗漏推荐项或带入未通过核对的检查。")
    cases = [dict(id=i, version=available[i]["version"]) for i in sorted(selected)]
    for event in _plans(db, pid, binding).filter(
        ReviewRecord.after["payload"]["build_id"].as_integer() == payload.build_id
    ):
        plan = _restore(event)
        if plan["cases"] == cases:
            return _finish(db, a, binding, plan, True)
    plan = dict(
        schema=contract.PLAN,
        project_id=pid,
        plan_id=secrets.token_hex(16),
        build_id=payload.build_id,
        executed=False,
        release_authorized=False,
        cases=cases,
        gap_count=a["gap_count"],
        manual_count=len(a["rows"]) - len(available),
        deferred_count=len(available) - len(selected),
    )
    plan["digest"] = contract.digest(plan)
    try:
        contract.validate_plan(plan)
    except contract.Invalid:
        _stale()
    _record(db, pid, binding, plan["plan_id"], PLAN, plan)
    return _finish(db, a, binding, plan)


@router.post("/receipt")
def receive(payload: CiImport, db: Session = Depends(get_db)):
    try:
        data = contract.validate_receipt(contract.parse(payload.receipt))
    except contract.Invalid:
        raise HTTPException(422, "回执格式无效。请使用测试程序输出的原始 JSON 回执，不要添加日志、路径或重复项。") from None
    if payload.plan_id != data["plan_id"]:
        raise HTTPException(409, "回执与当前选中的计划不同。请先切换至对应计划。")
    a, binding = _scope_check(db, payload.analysis)
    pid = a["project_id"]
    event = (
        _plans(db, pid, binding).filter(ReviewRecord.after["plan_id"].as_string() == data["plan_id"]).first()
    )
    if not event:
        _stale()
    plan = _restore(event)
    try:
        contract.validate_receipt(data, plan)
    except contract.Invalid:
        _stale()
    query = _receipts(db, pid, binding, plan["plan_id"])
    current = query.count()
    if data["attempt"] <= current:
        prior = query.offset(data["attempt"] - 1).first()
        if prior.after["payload"] == data:
            return _finish(db, a, binding, plan, True)
    if data["attempt"] != current + 1:
        raise HTTPException(409, f"本计划已有 {current} 次记录。请按顺序导入第 {current+1} 次回执，不能覆盖历史。")
    _record(db, pid, binding, plan["plan_id"], RESULT, data)
    return _finish(db, a, binding, plan)
