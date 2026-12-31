"""104. 原句分类从服务端产生，只接收用户可编辑的设计字段。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import ValidationError
from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.reports.worksheet import _Fields, _InputRoute, _ProjectID, _SheetID, _Scope, WorksheetItem
from app.requirement import preparation_store as store
from app.requirement import preparation_impact as impact, preparation_decisions as decisions

router = APIRouter(prefix="/requirements/preparation", route_class=_InputRoute)


class Material(_Fields):
    project_id: _ProjectID | None = None
    source_id: _ProjectID | None = None
    mode: Literal["new", "supplement", "revision"] = "new"
    text: str = Field(min_length=1, max_length=6000)

    @model_validator(mode="after")
    def valid(self):
        if not any(c.isalnum() for c in self.text):
            raise ValueError("请填写有业务含义的需求原文")
        if self.mode != "new" and not (self.project_id and self.source_id):
            raise ValueError("请先选择项目和原需求")
        if self.mode == "new" and self.source_id is not None:
            raise ValueError("新增需求不关联旧事项")
        return self


class PreparationPreview(Material):
    assist: StrictBool = False


@router.post("/preview")
def preview(payload: PreparationPreview, db: Session = Depends(get_db)):
    return _with_checks(db, store.preview(db, payload))


def _with_checks(db, draft):
    result = {**draft, "related_checks": impact.related(db, draft)}
    if original := store.original_preview(db, draft):
        result["original_preview"] = original
    return result


class Question(_Fields):
    question: str = Field(min_length=1, max_length=1000)
    answer: str = Field(default="", max_length=1000)


class Sheet(_Fields):
    questions: list[Question] = Field(max_length=30)
    scenarios: list[WorksheetItem] = Field(min_length=1, max_length=50)
    preparation: str = Field(min_length=1, max_length=1000)
    cleanup: str = Field(min_length=1, max_length=1000)
    checks: str = Field(min_length=1, max_length=4000)


class Design(_Fields):
    # 机器生成的版本摘要可能偶然含手机号形状的数字串。只接受定长十六进制。
    @field_validator("*")
    @classmethod
    def safe_text(cls, value, info):
        if info.field_name in ("source_token", "edit_token"):
            return value
        return super().safe_text(value)

    project_id: _ProjectID
    title: str = Field(min_length=1, max_length=160)
    sheet: Sheet


class DocumentOrigin(_Fields):
    document_id: _ProjectID
    version: _ProjectID


class DocumentRequest(DocumentOrigin):
    project_id: _ProjectID


@router.post("/document-preview")
def document_preview(payload: DocumentRequest, db: Session = Depends(get_db)):
    return _with_checks(db, store.document_preview(db, payload))


class PreparationCreate(Material, Design):
    document_origin: DocumentOrigin | None = None
    project_id: _ProjectID
    source_token: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class ModuleHint(_Fields):
    title: str = Field(min_length=1, max_length=80)
    line: _ProjectID
    rules: _ProjectID
    planned: _ProjectID
    exploratory: StrictInt = Field(ge=0, le=120)


class ModuleRequest(_Fields):
    project_id: _ProjectID
    document_origin: DocumentOrigin | None = None
    text: str = Field(min_length=1, max_length=6000)
    modules: list[ModuleHint] = Field(min_length=2, max_length=16)


@router.post("/modules")
def save_modules(payload: ModuleRequest, db: Session = Depends(get_db)):
    try:
        return store.create_modules(db, payload, PreparationCreate)
    except ValidationError:
        raise HTTPException(422, "章节内容未通过长度或脱敏检查。请检查原文后再试。") from None


class PreparationEdit(Design):
    edit_token: str = Field(pattern="^[0-9a-f]{64}$")


@router.get("/sources")
def sources(
    project_id: _Scope,
    q: str = Query("", max_length=160),
    page: int = Query(1, ge=1, le=2**31 - 1),
    saved: bool = False,
    db: Session = Depends(get_db),
):
    return store.sources(db, project_id, q, page, saved)


@router.post("")
def save(payload: PreparationCreate, db: Session = Depends(get_db)):
    return _with_checks(db, store.create(db, payload))


@router.get("/{rid}")
def get_preparation(rid: _SheetID, project_id: _Scope, db: Session = Depends(get_db)):
    return _with_checks(db, store.detail(db, project_id, rid))


@router.put("/{rid}")
def edit_preparation(rid: _SheetID, payload: PreparationEdit, db: Session = Depends(get_db)):
    return _with_checks(db, store.update(db, rid, payload))


class ImpactChoice(_Fields):
    key: str = Field(min_length=1, max_length=80)
    action: Literal["keep", "edit", "add", "retire"]
    label: str = Field(default="", max_length=160)
    expected: str = Field(default="", max_length=1000)
    write_case: StrictBool = False
    reason: str = Field(default="", max_length=300)


class ImpactApply(_Fields):
    project_id: _ProjectID
    focus: StrictInt = Field(ge=0, le=30)
    token: str = Field(pattern="^[0-9a-f]{64}$")
    rule: str = Field(default="", max_length=1000)
    check: str = Field(default="", max_length=1000)
    resolve: StrictBool = False
    choices: list[ImpactChoice] = Field(default_factory=list, max_length=50)

    @field_validator("*")
    @classmethod
    def safe_text(cls, value, info):
        if info.field_name == "token":
            return value
        return super().safe_text(value)

    @model_validator(mode="after")
    def selected(self):
        if not (self.choices or self.rule or self.check or self.resolve):
            raise ValueError("请至少选择一项要采纳的内容")
        if len({c.key for c in self.choices}) != len(self.choices):
            raise ValueError("不能重复提交同一项设计")
        return self


@router.get("/{rid}/impact")
def preparation_impact(rid: _SheetID, project_id: _Scope, focus: int = Query(ge=0, le=30),
                       db: Session = Depends(get_db)):
    return impact.preview(db, project_id, rid, focus)


@router.post("/{rid}/impact")
def adopt_impact(rid: _SheetID, payload: ImpactApply, db: Session = Depends(get_db)):
    return _with_checks(db, decisions.apply(db, rid, payload))
