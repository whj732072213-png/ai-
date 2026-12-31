"""执行中心的只读选例、复测与运行对比。所有写入仍由原预演和提交入口管理。"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.runner import review
from app.runner.service import ExecutionSelectionChangedError

router = APIRouter(prefix="/executions")


class ExecutionChoice(BaseModel):
    id: int
    project_id: int | None
    name: str
    module_name: str
    version: int | None
    level: str
    path: str
    method: str
    writes: bool
    defines: list[str]
    exports: list[str]
    uses: list[str]
    problems: list[str]


class ExecutionChoices(BaseModel):
    items: list[ExecutionChoice]
    total: int
    page: int
    size: int


class ExecutionBaseline(BaseModel):
    id: int
    name: str
    total: int
    failed: int


class ExecutionChange(BaseModel):
    case_id: int | None
    step: int | None
    result_id: int | None
    previous_result_id: int | None
    previous_status: str
    status: str
    state: Literal["new_failure", "recovered", "persistent", "passed", "unverified"]
    reason: str


class ExecutionReview(BaseModel):
    id: int
    project_id: int | None
    environment_id: int | None
    plan_id: str | None
    mode: Literal["independent", "sequence"]
    retry_ids: list[int]
    failed_count: int
    error_count: int
    changed_ids: list[int]
    blocked: list[str]
    previous: list[ExecutionBaseline]
    comparison: list[ExecutionChange]


@router.get("/choices", response_model=ExecutionChoices)
def choices(project_id: int, ids: str | None = None, keyword: str = Query("", max_length=200),
            level: str = "", page: int = Query(1, ge=1, le=1000000), size: int = Query(20, ge=1, le=200),
            db: Session = Depends(get_db)):
    try:
        return review.choices(db, project_id, ids, keyword, level, page, size)
    except ExecutionSelectionChangedError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/{execution_id}/review", response_model=ExecutionReview)
def review_execution(execution_id: int, against: int | None = None, db: Session = Depends(get_db)):
    if any(not 0 < rid <= 2**63 - 1 for rid in (execution_id, against) if rid is not None):
        raise HTTPException(400, "执行编号无效")
    try:
        return review.review_execution(db, execution_id, against)
    except ExecutionSelectionChangedError as exc:
        raise HTTPException(409, str(exc)) from exc


class ExecutionResultPosition(BaseModel):
    execution_id: int
    result_id: int
    project_id: int | None
    case_id: int | None
    position: int


@router.get("/{execution_id}/results/{result_id}/position", response_model=ExecutionResultPosition)
def result_position(execution_id: int, result_id: int, project_id: int, db: Session = Depends(get_db)):
    """按详情页相同的顺序返回从零起算的位置。核实项目、整次执行与具体结果，无需下载请求正文。"""
    if (not 0 < execution_id < 2**63 or not 0 < result_id < 2**63
            or (project_id != -1 and not 0 < project_id < 2**63)):
        raise HTTPException(400, "请指定项目、执行和结果编号")
    return review.result_position(db, project_id, execution_id, result_id)
