"""登记 123 · 用执行原件排查失败。缺陷关联只经人工操作，撤销保留审计记录。"""
import re
import threading
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.core.audit import record
from app.core.db import get_db
from app.e2e import ai, locator_advice
from app.models import ReviewRecord
from app.reports import failure_facts, worksheet

_id = Annotated[StrictInt, Field(gt=0, lt=2**63)]
_link_lock = threading.Lock()
_code = re.compile(r"(?=[A-Z0-9_-]{2,40}$)(?=.*[0-9])[A-Z][A-Z0-9]*(?:[-_][A-Z0-9]+)*")


class _InputRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except RequestValidationError as error:
                first = error.errors()[0]
                detail = "请核对执行、项目、结果编号和复核信息。请勿填写敏感数据。"
                if first["type"] == "value_error":
                    detail = first["msg"].removeprefix("Value error, ")
                raise HTTPException(422, detail) from None

        return guarded


router = APIRouter(prefix="/failures", route_class=_InputRoute)


class FailureRef(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["api", "web"]
    project_id: StrictInt = Field(ge=-1, lt=2**63)
    run_id: _id
    result_id: _id | None = None

    @field_validator("project_id")
    @classmethod
    def specific(cls, value):
        if not value:
            raise ValueError("请指定本次执行的项目")
        return value


class FailureQuestion(FailureRef):
    use_model: StrictBool = False


class FailureLink(FailureRef):
    result_id: _id
    expected_revision: StrictInt = Field(ge=0, lt=2**63)
    defect: str | None = Field(max_length=40)
    reviewer: str = Field(min_length=1, max_length=40)
    confirmed: StrictBool

    @field_validator("defect")
    @classmethod
    def defect_code(cls, value):
        if value is None:
            return None
        code = worksheet._Fields.safe_text(value).upper()
        if not _code.fullmatch(code) or re.search(r"\d{10}|(?:TOKEN|PASSW|SECRET|APIKEY|BEARER)", code):
            raise ValueError("请填写脱敏缺陷编号，例如 QA-37，不能填写单号、链接或描述")
        return code

    @field_validator("reviewer")
    @classmethod
    def safe_name(cls, value):
        return worksheet._Fields.safe_text(value)


class LocatorQuestion(FailureRef):
    result_id: _id
    source: str = Field(pattern="^[a-f0-9]{64}$")
    confirmed: StrictBool
    choice: dict | None = None


class LocatorPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview: dict


def _links(db, info, history):
    members = {r["result_id"]: r for r in [info, *history]}
    for row in members.values():
        row.update(revision=0, defect=None)
    if not info["active"]:
        return
    # 只认对应项目、类型与证据编号的最后一条审核。撤销不能回退到旧的关联。
    records = (
        db.query(ReviewRecord)
        .filter(
            ReviewRecord.target_type == info["kind"] + "_failure",
            ReviewRecord.target_id.in_(members.keys()),
            ReviewRecord.action.in_(("link_defect", "unlink_defect")),
        )
        .order_by(ReviewRecord.id.desc())
    )
    for event in records:
        row = members[event.target_id]
        after = event.after or {}
        if row["revision"] or not isinstance(after, dict):
            continue
        if (after.get("project_id"), after.get("run_id"), after.get("asset_id")) != (
            info["project_id"],
            row["run_id"],
            row["asset_id"],
        ):
            continue
        row["revision"] = event.id
        code = after.get("defect")
        if event.action == "link_defect" and isinstance(code, str) and _code.fullmatch(code):
            row["defect"] = code
            row["confirmed_at"] = event.created_at.isoformat()


@router.post("/inspect")
def inspect_failure(payload: FailureQuestion, db: Session = Depends(get_db)):
    info = failure_facts.inspect(db, payload)
    rows, truncated = failure_facts.history(db, info)
    _links(db, info, rows)
    rows.sort(
        key=lambda row: (
            not row["defect"],
            row["version"] != info["version"],
            row["environment_id"] != info["environment_id"],
            -row["run_id"],
            -row["result_id"],
        )
    )
    model = (
        ai.explain_observation(info["facts"], info["kind"], info["result_id"]) if payload.use_model else None
    )
    return dict(
        **info,
        model=model,
        degraded=payload.use_model and not model,
        history=rows[:8],
        limited=truncated or len(rows) > 8,
        locator=locator_advice.availability(db, info) if payload.kind == "web" else None
    )


@router.post("/link")
def link_failure(payload: FailureLink, db: Session = Depends(get_db)):
    if not payload.confirmed:
        raise HTTPException(409, "请先核对缺陷和本次证据")
    with _link_lock:
        info = failure_facts.inspect(db, payload)
        if not info["active"] or not info["asset_id"]:
            raise HTTPException(409, "仅能在活跃项目的明确失败原件上关联缺陷")
        _links(db, info, [])
        if info["revision"] != payload.expected_revision or info["defect"] == payload.defect:
            raise HTTPException(409, "关联已变化或无需修改，请刷新本条失败重新核对")
        snapshot = {k: info[k] for k in ("project_id", "run_id", "asset_id", "version", "code", "defect")}
        web = payload.kind == "web"
        record(
            db,
            target_type="web_failure" if web else "api_failure",
            target_id=payload.result_id,
            action="link_defect" if payload.defect else "unlink_defect",
            reviewer=payload.reviewer,
            before=snapshot,
            after=dict(snapshot, defect=payload.defect),
        )
        db.flush()
        _links(db, info, [])
        db.commit()
        return {key: info[key] for key in ("project_id", "kind", "run_id", "result_id", "defect", "revision")}


@router.post("/locators")
def inspect_locators(payload: LocatorQuestion, db: Session = Depends(get_db)):
    if not payload.confirmed or payload.kind != "web":
        raise HTTPException(409, "仅可在人工确认后检查 Web 失败页面")
    info = failure_facts.inspect(db, payload)
    return locator_advice.suggest(db, info, payload.source, payload.choice)


@router.post("/preview")
def preview_locator(payload: LocatorPreview, db: Session = Depends(get_db)):
    ticket = locator_advice.verify_preview(payload.preview)
    ref = FailureRef(**ticket["ref"])
    return locator_advice.preview(db, failure_facts.inspect(db, ref), ticket)
