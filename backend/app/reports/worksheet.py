"""登记 103 · 人工核验单。范围冻结后仅追加人工观察，不写自动执行、评测或发布状态。"""
import re
import unicodedata
from collections import Counter
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import project_assets
from app.core.audit import record as audit_record
from app.core.db import get_db
from app.models import Project, ReviewWorksheet


class _InputRoute(APIRoute):
    """FastAPI 默认 422 包含原始 input。核验单必须避免把误粘贴的凭据原样返回。"""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                error = exc.errors()[0]
                reason = "请核对项目、版本、行为编号、状态和必填字段"
                if error["type"] == "value_error":
                    reason = error["msg"].removeprefix("Value error, ")
                elif error["type"] == "string_too_long":
                    reason = f"每项输入最多 {error['ctx']['max_length']} 个字符，超长内容请改用摘要"
                elif error["type"] in ("too_long", "too_short"):
                    reason = "每单需填写 1 至 50 项行为"
                raise HTTPException(422, reason) from None

        return guarded


router = APIRouter(prefix="/worksheets", route_class=_InputRoute)
_ProjectID = Annotated[StrictInt, Field(gt=0, lt=2**63)]
_SheetID = Annotated[int, Path(gt=0, lt=2**63)]
_Scope = Annotated[int, Query(gt=0, lt=2**63)]
# 允许描述“按票号回查”等设计。禁止凭据、带值的敏感字段以及可直接访问的链接。
_PRIVATE = re.compile(
    r"(?i)(?:bearer\s+\S|(?:authorization|password|passwd|token|cookie|secret|credential|api[-_ ]?key|"
    r"access[-_ ]?key|密钥|密码|口令|令牌|验证码)\s*['\"]?\s*(?:[:=]|\s+\S)|"
    r"(?:ticket|order)[_.-]?(?:id|no|number|code)\s*['\"]?\s*[:=]|"
    r"(?:身份证(?:号)?|姓名|手机号|订单号|票号|证件号|银行卡号|电话号码)\s*['\"]?\s*[:=]|"
    r"(?:https?|file|javascript|data|mailto):|www\.|[\w.+-]+@[\w.-]+\.\w+|"
    r"(?<!\d)1[3-9]\d{9}(?!\d)|\d{15,}|sk-[a-z0-9_-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY)"
)


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*")
    @classmethod
    def safe_text(cls, value):
        if isinstance(value, str):
            normalized = unicodedata.normalize("NFKC", value)
            if _PRIVATE.search(normalized) or any(
                c not in "\n\r\t" and unicodedata.category(c) in {"Cf", "Cc", "Cs"} for c in normalized
            ):
                raise ValueError("请移除凭据、个人信息、业务单号、链接或不可见字符，仅记录脱敏摘要")
        return value


class WorksheetItem(_Fields):
    label: str = Field(min_length=1, max_length=160)
    expected: str = Field(min_length=1, max_length=1000)


class _BoundInput(_Fields):
    project_id: _ProjectID
    build: str = Field(min_length=1, max_length=120)
    environment: str = Field(min_length=1, max_length=120)


class DesignOrigin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["worksheet", "preparation", "case"]
    id: _ProjectID
    revision: _ProjectID
    position: StrictInt = Field(ge=1, le=50)
    token: str = Field(pattern=r"^[0-9a-f]{64}$")


class FrozenBehavior(WorksheetItem):
    origin: DesignOrigin | None = None


class CollectionRef(BaseModel):
    """Transient guard for a complete page of reviewed cases. Never persisted as evidence."""
    model_config = ConfigDict(extra="forbid")
    requirement_id: _ProjectID
    number: StrictInt = Field(ge=1, le=2**31 - 1)
    snapshot: str = Field(pattern=r"^[0-9a-f]{64}$")


class WorksheetIn(_BoundInput):
    title: str = Field(min_length=1, max_length=160)
    owner: str = Field(min_length=1, max_length=80)
    preparation: str = Field(min_length=1, max_length=1000)
    cleanup: str = Field(min_length=1, max_length=1000)
    items: list[FrozenBehavior] = Field(min_length=1, max_length=50)
    collection: CollectionRef | None = None

    @field_validator("items")
    @classmethod
    def distinct_items(cls, items):
        names = {" ".join(unicodedata.normalize("NFKC", item.label).casefold().split()) for item in items}
        if len(names) != len(items):
            raise ValueError("同一单的行为名称不能重复，请合并同一行为或区分适用条件")
        refs = [(i.origin.kind, i.origin.id, i.origin.position) for i in items if i.origin]
        if len(set(refs)) != len(refs):
            raise ValueError("同一来源的同一行为不能重复引用")
        return items


class EventIn(_BoundInput):
    revision: StrictInt = Field(gt=0, lt=2**63)
    item_id: StrictInt | None = Field(gt=0, le=50)
    status: Literal["passed", "failed", "blocked", "done", "not_needed"]
    actual: str = Field(min_length=1, max_length=1000)
    evidence: str = Field(min_length=1, max_length=80)
    reviewer: str = Field(min_length=1, max_length=80)

    @field_validator("evidence")
    @classmethod
    def short_code(cls, value):
        if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9_-]+", value):
            raise ValueError("证据代号仅支持中文、英文字母、数字、下划线和短横线，最多 80 个字符")
        return value

    @model_validator(mode="after")
    def validate_kind(self):
        allowed = {"done", "failed", "not_needed"} if self.item_id is None else {"passed", "failed", "blocked"}
        if self.status not in allowed:
            raise ValueError("清理记录与行为记录的状态不匹配")
        return self


def _assessment(sheet):
    """摘要与详情共用一次顺序计算。首败不会因受阻或后续成功而消失。"""
    statuses = {item["id"]: "missing" for item in sheet.items}
    failures = set()
    cleanup = "pending"
    for event in sheet.events:
        item_id, status = event["item_id"], event["status"]
        if item_id is None:
            cleanup = status
            continue
        if cleanup != "failed":
            cleanup = "pending"
        if status == "failed":
            failures.add(item_id)
        if status == "passed":
            statuses[item_id] = "review" if item_id in failures else "passed"
        else:
            statuses[item_id] = "failed" if item_id in failures else "missing"
    return statuses, cleanup


def _view(sheet, *, detail=False):
    statuses, cleanup = _assessment(sheet)
    counts = Counter(statuses.values())
    summary = {key: counts[key] for key in ("passed", "failed", "review", "missing")}
    summary["total"] = len(sheet.items)
    result = {
        "id": sheet.id, "project_id": sheet.project_id, "revision": sheet.revision,
        "title": sheet.title, "build": sheet.build, "environment": sheet.environment,
        "owner": sheet.owner, "created_at": sheet.created_at.isoformat(),
        "summary": summary, "cleanup_status": cleanup,
    }
    if detail:
        result.update(
            items=[{**item, "status": statuses[item["id"]]} for item in sheet.items],
            events=sheet.events, preparation=sheet.preparation, cleanup=sheet.cleanup,
            release_authorized=False,
        )
    return result


def _visible(db, project_id):
    query = db.query(ReviewWorksheet).join(Project).filter(
        ReviewWorksheet.deleted_at.is_(None), Project.status == "active",
    )
    # 新单只允许绑定具体项目，-1 查询必为空，不能回落到“全部项目”。
    if project_id:
        query = query.filter(ReviewWorksheet.project_id == project_id)
    return query


def _require(db, worksheet_id, project_id):
    sheet = _visible(db, project_id).filter(ReviewWorksheet.id == worksheet_id).one_or_none()
    if sheet is None:
        raise HTTPException(404, "当前项目中没有这份有效核验单")
    return sheet


def _write_revision(db, sheet, revision, **values):
    """按原项目、活跃状态和客户端版本原子写入，避免并发追加覆盖或删除后复活。"""
    # 数据库的版本可能在读取和 UPDATE 之间推进。用于拼接事件的内存快照也必须匹配。
    conflict = "核验单已变化，请刷新核对最新记录再提交"
    if sheet.revision != revision:
        raise HTTPException(409, conflict)
    active = select(Project.id).where(Project.id == sheet.project_id, Project.status == "active").exists()
    result = db.execute(
        update(ReviewWorksheet)
        .where(ReviewWorksheet.id == sheet.id, ReviewWorksheet.project_id == sheet.project_id,
               ReviewWorksheet.deleted_at.is_(None), ReviewWorksheet.revision == revision, active)
        .values(revision=revision + 1, **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, conflict)
    db.refresh(sheet)


@router.get("")
def list_worksheets(project_id: int = Query(0, ge=-1, lt=2**63), page: int = Query(1, ge=1, le=2**31-1),
                    size: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    query = _visible(db, project_id)
    total = query.count()
    rows = query.order_by(ReviewWorksheet.id.desc()).offset((page - 1) * size).limit(size)
    return {"items": [_view(sheet) for sheet in rows], "total": total, "page": page, "size": size}


@router.post("")
def create_worksheet(payload: WorksheetIn, db: Session = Depends(get_db)):
    project_assets.validate_project_ref(db, payload.project_id)
    from app.reports.designs import resolve

    sheet = ReviewWorksheet(
        **payload.model_dump(exclude={"items", "collection"}),
        items=resolve(db, payload.project_id, payload.items, collection=payload.collection),
    )
    db.add(sheet)
    db.flush()
    # 校验和首个写事务之间仍可能发生项目归档，持有写锁后再核实一次。
    if db.scalar(select(Project.status).where(Project.id == payload.project_id)) != "active":
        db.rollback()
        raise HTTPException(400, "仅可在活跃项目创建核验单")
    audit_record(db, target_type="review_worksheet", target_id=sheet.id, action="create",
                 reviewer=sheet.owner, after={"revision": 1, "project_id": sheet.project_id, "total": len(sheet.items)})
    result = _view(sheet, detail=True)
    db.commit()
    return result


@router.get("/{worksheet_id}")
def get_worksheet(worksheet_id: _SheetID, project_id: _Scope, db: Session = Depends(get_db)):
    return _view(_require(db, worksheet_id, project_id), detail=True)


@router.post("/{worksheet_id}/events")
def append_event(worksheet_id: _SheetID, payload: EventIn, db: Session = Depends(get_db)):
    project_assets.validate_project_ref(db, payload.project_id)
    sheet = _require(db, worksheet_id, payload.project_id)
    if (sheet.build, sheet.environment) != (payload.build, payload.environment):
        raise HTTPException(409, "构建或环境与冻结范围不符，请核对本单或另建核验单")
    if payload.item_id is not None and payload.item_id > len(sheet.items):
        raise HTTPException(400, "该行为不在本单冻结范围内")
    event = payload.model_dump(include={"item_id", "status", "actual", "evidence", "reviewer"})
    event["created_at"] = datetime.utcnow().isoformat()
    _write_revision(db, sheet, payload.revision, events=[*sheet.events, event])
    audit_record(db, target_type="review_worksheet", target_id=sheet.id, action="append",
                 reviewer=payload.reviewer, before={"revision": payload.revision},
                 after={"revision": sheet.revision, "project_id": sheet.project_id,
                        "item_id": payload.item_id, "status": payload.status})
    result = _view(sheet, detail=True)
    db.commit()
    return result


@router.delete("/{worksheet_id}")
def delete_worksheet(worksheet_id: _SheetID, project_id: _Scope, revision: _Scope,
                     db: Session = Depends(get_db)):
    project_assets.validate_project_ref(db, project_id)
    sheet = _require(db, worksheet_id, project_id)
    _write_revision(db, sheet, revision, deleted_at=datetime.utcnow())
    audit_record(db, target_type="review_worksheet", target_id=sheet.id, action="delete", reviewer="ui",
                 before={"revision": revision, "project_id": project_id},
                 after={"revision": sheet.revision, "deleted_at": sheet.deleted_at})
    db.commit()
    return {"deleted": True, "id": worksheet_id}


def _project_rows(db, project_id):
    return db.query(ReviewWorksheet).filter(
        ReviewWorksheet.project_id == project_id, ReviewWorksheet.deleted_at.is_(None),
    )


_counts = project_assets.RowCounts(omit_zero=True, worksheets=ReviewWorksheet)


def _archive(db, project_id, now, apply):
    if not apply:
        return _counts(db, project_id)
    count = _project_rows(db, project_id).update(
        {"deleted_at": now, "revision": ReviewWorksheet.revision + 1}, synchronize_session=False,
    )
    return {"worksheets": count} if count else {}


project_assets.register_count_provider("worksheets", _counts)
project_assets.register_archive_hook("worksheets", _archive)
