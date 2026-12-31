"""Read-only prioritization of an existing, scoped impact report.

Only codes, counts and local identifiers leave this API. Historical observations do
not establish a defect, current case version, deployed build or release status.
"""
import hmac
from collections import defaultdict
from itertools import islice
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.fingerprint import build
from app.reports.regression_plan import focus_codes, recommend
from app.models import Execution, ExecutionResult
from app.reports.regression_impact import _ImpactRoute, _KEY, _report, Identifier, ImpactScope
from app.requirement.preparation_store import detail
from app.runner.input_contract import _digest

router = APIRouter(route_class=_ImpactRoute)
CONFLICT = "候选、来源或历史记录已变化，请重新分析影响"
PATTERN = r"^[a-f0-9]{64}$"


class AdviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: ImpactScope
    fingerprint: str = Field(pattern=PATTERN)
    snapshot: str | None = Field(None, pattern=PATTERN)
    preparation_id: Identifier | None = None
    edit_token: str | None = Field(None, pattern=PATTERN)

    @model_validator(mode="after")
    def paired(self):
        if (self.preparation_id is None) != (self.edit_token is None):
            raise ValueError("请从当前版本准备单重新打开")
        return self


def _history(db, pid, ids):
    if not ids:
        return {}
    # Validate a whole run by identifier and totals without loading messages/bodies.
    selected = db.query(ExecutionResult.execution_id).filter(ExecutionResult.case_id.in_(ids))
    runs = (
        db.query(Execution.id, Execution.case_ids, Execution.total, Execution.failed, Execution.passed)
        .filter(Execution.project_id == pid, Execution.status == "completed", Execution.id.in_(selected))
        .order_by(Execution.id.desc())
    )
    history = {}
    stream = iter(runs.yield_per(200))
    while batch := list(islice(stream, 200)):
        results = defaultdict(list)
        for row in db.query(
            ExecutionResult.execution_id, ExecutionResult.case_id, ExecutionResult.status
        ).filter(ExecutionResult.execution_id.in_([r.id for r in batch])):
            results[row.execution_id].append(row)
        for run in batch:
            if not isinstance(run.case_ids, list) or not all(type(n) is int and n > 0 for n in run.case_ids):
                continue
            scope = set(run.case_ids)
            if (
                len(scope) != len(run.case_ids)
                or run.total != len(scope)
                or run.total != run.failed + run.passed
            ):
                continue
            rows = results[run.id]
            if len(rows) != run.total or {r.case_id for r in rows} != scope:
                continue
            if any(r.status not in ("failed", "passed", "error") for r in rows):
                continue
            if sum(r.status == "passed" for r in rows) != run.passed:
                continue
            for _, cid, status in rows:
                if cid not in ids:
                    continue
                item = history.setdefault(cid, dict(latest_run=run.id, latest_status=status, failed_run=None))
                if not item["failed_run"] and status == "failed":
                    item["failed_run"] = run.id
                if status == "error":
                    # 执行异常与业务断言失败分开留存。按倒序只取最近一条，后续通过也不清空。
                    item.setdefault("error_run", run.id)
    return history


def _comparison(db, req):
    if req.preparation_id is None:
        return None, None
    d = detail(db, req.scope.project_id, req.preparation_id)
    if (
        not d["can_reuse"]
        or not hmac.compare_digest(d["edit_token"], req.edit_token)
        or (d["source_id"] or d["id"]) not in req.scope.requirement_ids
    ):
        raise HTTPException(409, CONFLICT)
    changes = d["changes"] or {"added": d["analysis"]["rules"], "removed": [], "kept": []}
    delta = " ".join(changes["added"] + changes["removed"])
    focus = focus_codes(delta)
    return d, dict(
        preparation_id=d["id"],
        revision=d["revision"],
        mode=d["mode"],
        source_id=d["source_id"],
        focus=focus,
        **{key: len(changes[key]) for key in ("added", "removed", "kept")},
    )


def _basis(text):
    for prefix, key in [
        ("需求编号", "requirement"),
        ("指定接口", "operation"),
        ("源码", "source"),
        ("来源用例", "linked"),
        ("修改接口", "schema"),
        ("删除接口", "removed"),
        ("新增接口", "added"),
    ]:
        if text.startswith(prefix):
            return key
    return "linked"


@router.post("/impact/advice")
def advice(req: AdviceRequest, db: Session = Depends(get_db)):
    return review(req, db)[0]


def review(req: AdviceRequest, db: Session):
    """The second value stays on this machine. New snapshots still expire on process restart."""
    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN")
    try:
        p = _report(db, req.scope)
        draft, change = _comparison(db, req)
    except HTTPException as exc:
        raise HTTPException(409, CONFLICT) from exc
    if not hmac.compare_digest(p["fingerprint"], req.fingerprint):
        raise HTTPException(409, CONFLICT)
    history = _history(db, p["project_id"], {c["id"] for c in p["candidates"] if c["kind"] == "api"})
    rows = []
    for c in p["candidates"]:
        basis = list(dict.fromkeys(_basis(s) for s in c["reasons"]))
        evidence = history.get(c["id"]) if c["kind"] == "api" else None
        if evidence and evidence["failed_run"]:
            priority = "first"
        elif set(basis) & {"removed", "schema", "added"} or (
            change and "requirement" in basis and (change["added"] or change["removed"])
        ):
            priority = "changed"
        elif c["selectable"]:
            priority = "linked"
        else:
            priority = "manual"
        rows.append(
            dict(
                kind=c["kind"],
                id=c["id"],
                version=c["version"],
                priority=priority,
                basis=basis,
                history=evidence,
                selectable=c["selectable"],
            )
        )
    rows.sort(
        key=lambda r: (
            ["first", "changed", "linked", "manual"].index(r["priority"]),
            not r["selectable"],
            r["id"],
        )
    )
    context = recommend(db, p["project_id"], rows, draft, change)
    data = dict(
        project_id=p["project_id"],
        comparison=change,
        rows=rows,
        gap_count=len(p["gaps"]),
        release_authorized=False,
        executed=False,
    )
    binding = build(
        {
            "scope": req.scope.model_dump(),
            "report": {k: v for k, v in p.items() if k != "fingerprint"},
            "inputs": context,
            "recommendations": data,
            "preparation": req.edit_token,
        }
    )
    snapshot = _digest([binding, p["fingerprint"]], _KEY)
    if req.snapshot is not None and not hmac.compare_digest(snapshot, req.snapshot):
        raise HTTPException(409, CONFLICT)
    return {**data, "snapshot": snapshot, "fingerprint": p["fingerprint"]}, binding
