import json
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, field_validator
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.ai import config_service as ai_config
from app.consistency import service as consistency_service
from app.casegen import excel_export
from app.casegen import functional as functional_casegen
from app.casegen import service as casegen_service
from app.casegen.exporter import export_pytest
from app.casegen.service import generate_cases_and_store
from app.evaluation import service as evaluation_service
from app.evaluation.schemas import (
    EvaluationDatasetIn,
    EvaluationReviewIn,
    EvaluationRunIn,
    EvaluationSamplingIn,
    RegressionIn,
    RegressionPatchIn,
)
from app.core import jobs as job_governance
from app.core import review as review_guard
from app.core import settings_store
from app.core.audit import record as record_review
from app.core.cache import sha256
from app.core.config import settings
from app.core.conflict import ack_conflict, get_conflicts, has_unresolved, set_conflicts
from app.core.db import get_db
from app.core.prompt import get_prompt_version
from app.core.stale import STALE_REASON_UPSTREAM
from app.models import (
    AiJob,
    AnalysisChunkCheckpoint,
    ApiSpec,
    BusinessRule,
    Clarification,
    Document,
    DocumentVersion,
    Environment,
    Evidence,
    EvaluationRun,
    EvaluationSampleResult,
    GenerationBatch,
    Requirement,
    Execution,
    ExecutionResult,
    LlmCallLog,
    Project,
    PromptTemplate,
    QualityCheck,
    ReviewRecord,
    TestCase,
    TestCaseVersion,
    TestPoint,
)
from app.ingest import service as ingest_service
from app.ingest.service import ingest_document
from app.parsers.openapi import parse_document
from app.quality import service as quality_service
from app.requirement import ambiguity as ambiguity_detector
from app.requirement import service as requirement_service
from app.testpoint import requirement_rules
from app.runner import service as runner_service
from app.runner.service import run_execution
from app.testpoint import service as testpoint_service
from app.testpoint.service import generate_and_store

router = APIRouter(prefix="/api")

# ---- 枚举白名单：状态/等级取值必须受控，否则会破坏「人工资产保护」不变量 ----
REVIEW_STATUSES = {"generated", "draft", "needs_review", "approved", "rejected"}
CASE_STATUSES = {"draft", "needs_review", "generated", "approved", "rejected"}
REQUIREMENT_STATUSES = {"draft", "needs_review", "generated", "approved", "rejected"}
CLARIFICATION_STATUSES = {"open", "resolved", "closed"}
PRIORITY_LEVELS = {"P0", "P1", "P2", "P3"}

# ---- 数值上限：避免单次请求把整表拉进内存 ----
MAX_PAGE_SIZE = 500
MAX_PAGE = 100_000
MAX_LIST_LIMIT = 200
MAX_GEN_LIMIT = 5000
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_ENV_TIMEOUT = 600.0
MAX_RESPONSE_BYTES_LIMIT = 100_000_000
MAX_TEMPERATURE = 2.0


def _ensure_allowed(value: str | None, allowed: set[str], field: str) -> None:
    if value is None:
        return
    if value not in allowed:
        raise HTTPException(
            status_code=400,
            detail=f"{field} 取值非法：{value}；允许值：{'、'.join(sorted(allowed))}",
        )


def _paginate(page: int, size: int) -> tuple[int, int]:
    """分页参数收敛到安全区间：page 落在 [1, MAX_PAGE]，size 上限 MAX_PAGE_SIZE。"""
    safe_page = min(max(1, int(page or 1)), MAX_PAGE)
    safe_size = min(max(1, int(size or 1)), MAX_PAGE_SIZE)
    return safe_page, safe_size


def _clamp(value: int | None, low: int, high: int) -> int | None:
    if value is None:
        return None
    return min(max(int(value), low), high)


class DocumentIn(BaseModel):
    name: str
    raw: str
    project_id: int | None = None


class RawDocumentIn(BaseModel):
    name: str
    raw: str
    project_id: int | None = None


class GenPointsIn(BaseModel):
    use_schemathesis: bool = True
    use_llm: bool = True
    dry_run: bool = False
    wait: bool = True
    prefix: str | None = None
    method: str | None = None
    limit: int | None = None

    @field_validator("limit")
    @classmethod
    def _limit_bound(cls, value: int | None) -> int | None:
        return _clamp(value, 1, MAX_GEN_LIMIT)


class GenCasesIn(BaseModel):
    use_llm: bool = True
    dry_run: bool = False
    wait: bool = True
    prefix: str | None = None
    method: str | None = None
    limit: int | None = None

    @field_validator("limit")
    @classmethod
    def _limit_bound(cls, value: int | None) -> int | None:
        return _clamp(value, 1, MAX_GEN_LIMIT)


class ApproveIn(BaseModel):
    what: str = "both"
    status: str = "approved"


class EnvironmentIn(BaseModel):
    id: int | None = None
    name: str
    base_url: str
    token: str = ""
    allow_hosts: list[str] = []
    timeout: float = 30.0
    max_response_bytes: int = 2000000

    @field_validator("timeout")
    @classmethod
    def _timeout_bound(cls, value: float) -> float:
        return min(max(float(value), 1.0), MAX_ENV_TIMEOUT)

    @field_validator("max_response_bytes")
    @classmethod
    def _bytes_bound(cls, value: int) -> int:
        return min(max(int(value), 1024), MAX_RESPONSE_BYTES_LIMIT)


class RunIn(BaseModel):
    environment_id: int | None = None
    levels: list[str] | None = None
    statuses: list[str] = ["approved"]
    wait: bool = True


class ExportIn(BaseModel):
    output: str
    environment_id: int | None = None
    statuses: list[str] = ["approved"]


class SettingIn(BaseModel):
    key: str
    value: str


def _document_or_404(db: Session, document_id: int) -> Document:
    document = db.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status_code=404, detail="document not found")
    return document


@router.get("/ping")
def ping():
    return {"pong": True}


def _document_brief(document: Document, cache_hit: bool) -> dict:
    return {
        "document_id": document.id,
        "cache_hit": cache_hit,
        "name": document.name,
        "doc_type": document.doc_type,
        "version": document.version,
        "size_bytes": document.size_bytes,
        "specs": len(document.specs),
        "diagnosis": document.diagnosis_report,
        "meta": document.meta,
    }


@router.post("/documents")
def create_document(payload: DocumentIn, db: Session = Depends(get_db)):
    try:
        document, hit = ingest_document(db, payload.name, payload.raw, project_id=payload.project_id)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document_brief(document, hit)


@router.post("/documents/raw")
def create_document_raw(payload: RawDocumentIn, db: Session = Depends(get_db)):
    try:
        document, hit = ingest_document(db, payload.name, payload.raw, project_id=payload.project_id)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document_brief(document, hit)


SUPPORTED_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".pdf", ".docx", ".doc",
    ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg", ".webp",
    ".yaml", ".yml", ".json", ".sql", ".html", ".htm", ".zip",
}


@router.post("/documents/upload")
def upload_document(
    file: UploadFile = File(...),
    project_id: int | None = Form(None),
    doc_type_hint: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """同步端点：解析（pdfplumber/python-docx/视觉转写等）是 CPU/IO 密集操作，
    同步 def 由 FastAPI 自动丢线程池执行，避免阻塞唯一 worker 的事件循环。"""
    filename = file.filename or "upload"
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=(
                f"不支持的文件格式「{extension or '未知'}」，支持："
                "Markdown/TXT/PDF/DOCX/DOC/图片(PNG/JPG/WEBP)/XLSX/OpenAPI(JSON/YAML)/SQL/HTML/ZIP 原型包"
            ),
        )
    # 限制单次上传体积，避免超大文件把进程内存打满
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"文件过大：单个文件不得超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
        )
    if not data or not data.strip():
        raise HTTPException(status_code=400, detail="文件为空或无可解析内容")
    try:
        document, hit = ingest_document(db, filename, data, project_id=project_id, doc_type_hint=doc_type_hint)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _document_brief(document, hit)


@router.get("/documents")
def list_documents(db: Session = Depends(get_db)):
    documents = (
        db.query(Document)
        .filter(Document.deleted_at.is_(None))
        .order_by(Document.id.desc())
        .all()
    )
    # 预取 spec 计数：避免对每个文档懒加载 specs（N+1）
    spec_counts = dict(
        db.query(ApiSpec.document_id, func.count(ApiSpec.id))
        .filter(ApiSpec.document_id.in_([d.id for d in documents] or [0]))
        .group_by(ApiSpec.document_id)
        .all()
    )
    return [
        {
            "id": d.id,
            "name": d.name,
            "doc_type": d.doc_type,
            "version": d.version,
            "specs": spec_counts.get(d.id, 0),
            "diagnosis": d.diagnosis_report,
        }
        for d in documents
    ]


@router.get("/documents/{document_id}")
def get_document(document_id: int, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    return _document_brief(document, False)


@router.get("/documents/{document_id}/versions")
def list_document_versions(document_id: int, db: Session = Depends(get_db)):
    _document_or_404(db, document_id)
    versions = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version.asc())
        .all()
    )
    return [
        {
            "version": item.version,
            "content_hash": item.content_hash,
            "diagnosis": item.diagnosis,
            "created_at": item.created_at,
        }
        for item in versions
    ]


@router.get("/documents/{document_id}/versions/{version}")
def get_document_version(document_id: int, version: int, db: Session = Depends(get_db)):
    _document_or_404(db, document_id)
    item = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document_id, DocumentVersion.version == version)
        .first()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="document version not found")
    return {
        "version": item.version,
        "content_hash": item.content_hash,
        "raw": item.raw,
        "parsed": item.parsed,
        "diagnosis": item.diagnosis,
    }


@router.post("/documents/{document_id}/points")
def gen_points(document_id: int, payload: GenPointsIn, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    if payload.wait or payload.dry_run:
        return generate_and_store(
            db,
            document,
            use_schemathesis=payload.use_schemathesis,
            use_llm=payload.use_llm,
            dry_run=payload.dry_run,
            prefix=payload.prefix,
            method=payload.method,
            limit=payload.limit,
        )
    _ensure_job_capacity(db)
    params = {**payload.model_dump(), "document_id": document.id}
    job, created = _create_document_generation_job(db, document=document, job_type="point_gen", params=params)
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "stats": {}}


@router.post("/documents/{document_id}/cases")
def gen_cases(document_id: int, payload: GenCasesIn, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    if payload.wait or payload.dry_run:
        return generate_cases_and_store(
            db,
            document,
            use_llm=payload.use_llm,
            dry_run=payload.dry_run,
            prefix=payload.prefix,
            method=payload.method,
            limit=payload.limit,
        )
    _ensure_job_capacity(db)
    params = {**payload.model_dump(), "document_id": document.id}
    job, created = _create_document_generation_job(db, document=document, job_type="case_gen", params=params)
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "stats": {}}


@router.post("/documents/{document_id}/approve")
def approve(document_id: int, payload: ApproveIn, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    _ensure_allowed(payload.status, CASE_STATUSES, "status")
    spec_ids = [api.id for api in document.specs]
    point_ids = [
        point.id
        for point in db.query(TestPoint)
        .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None))
        .all()
    ]
    result = {}
    if payload.what in ("points", "both"):
        result["points"] = (
            db.query(TestPoint)
            .filter(
                TestPoint.api_spec_id.in_(spec_ids),
                TestPoint.deleted_at.is_(None),
                TestPoint.review_status != "rejected",
            )
            .update({TestPoint.review_status: payload.status}, synchronize_session=False)
        )
    if payload.what in ("cases", "both"):
        result["cases"] = (
            db.query(TestCase)
            .filter(
                TestCase.test_point_id.in_(point_ids),
                TestCase.deleted_at.is_(None),
                TestCase.status != "rejected",
            )
            .update({TestCase.status: payload.status}, synchronize_session=False)
        )
    db.commit()
    return result


@router.get("/documents/{document_id}/stats")
def document_stats(document_id: int, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    spec_ids = [api.id for api in document.specs]
    points = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None))
        .all()
    )
    point_ids = [point.id for point in points]
    cases = (
        db.query(TestCase)
        .filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None))
        .all()
        if point_ids
        else []
    )
    return {
        "points_total": len(points),
        "points_by_source": dict(Counter(point.source for point in points)),
        "points_by_priority": dict(Counter(point.priority for point in points)),
        "points_by_review": dict(Counter(point.review_status for point in points)),
        "points_multi_source": sum(1 for point in points if len(point.sources or []) > 1),
        "cases_total": len(cases),
        "cases_by_status": dict(Counter(case.status for case in cases)),
        "cases_by_level": dict(Counter(case.level for case in cases)),
    }


@router.post("/environments")
def create_environment(payload: EnvironmentIn, db: Session = Depends(get_db)):
    base_url = (payload.base_url or "").strip()
    if base_url and not base_url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Base URL 必须以 http:// 或 https:// 开头")

    environment: Environment | None = None
    if payload.id is not None:
        # 带 id = 编辑既有环境：按 id 定位，避免改名时误建重复记录
        environment = db.get(Environment, payload.id)
        if environment is None:
            raise HTTPException(status_code=404, detail="environment not found")
        if payload.name != environment.name:
            duplicate = (
                db.query(Environment)
                .filter(Environment.name == payload.name, Environment.id != environment.id)
                .first()
            )
            if duplicate is not None:
                raise HTTPException(status_code=400, detail="环境名称已存在")
    else:
        environment = db.query(Environment).filter(Environment.name == payload.name).first()

    if environment is None:
        environment = Environment(
            name=payload.name,
            base_url=base_url,
            static_token=payload.token,
            allow_hosts=payload.allow_hosts,
            timeout=payload.timeout,
            max_response_bytes=payload.max_response_bytes,
        )
        db.add(environment)
    else:
        environment.name = payload.name
        environment.base_url = base_url
        if payload.token:
            environment.static_token = payload.token
        environment.allow_hosts = payload.allow_hosts
        environment.timeout = payload.timeout
        environment.max_response_bytes = payload.max_response_bytes
    db.commit()
    db.refresh(environment)
    return {
        "id": environment.id,
        "environment_id": environment.id,
        "name": environment.name,
        "base_url": environment.base_url,
        "allow_hosts": environment.allow_hosts,
        "timeout": environment.timeout,
        "max_response_bytes": environment.max_response_bytes,
    }


@router.get("/environments")
def list_environments(db: Session = Depends(get_db)):
    return [
        {
            "id": e.id,
            "name": e.name,
            "base_url": e.base_url,
            "allow_hosts": e.allow_hosts,
            "timeout": e.timeout,
            "max_response_bytes": e.max_response_bytes,
        }
        for e in db.query(Environment).all()
    ]


def _fixup_stale_executions(db: Session) -> None:
    """docs/plans/24 C1 僵尸执行兜底：判定与修复收敛到 runner service（并发闸/列表/详情共用）。"""
    runner_service._fixup_stale_executions(db)


@router.get("/executions")
def list_executions(page: int = 1, size: int = 20, db: Session = Depends(get_db)):
    page, size = _paginate(page, size)
    _fixup_stale_executions(db)
    query = db.query(Execution).order_by(Execution.id.desc())
    total = query.count()
    items = query.offset((page - 1) * size).limit(size).all()
    environment_ids = {item.environment_id for item in items if item.environment_id is not None}
    environment_names: dict[int, str] = {}
    if environment_ids:
        environment_names = {
            env.id: env.name
            for env in db.query(Environment).filter(Environment.id.in_(environment_ids)).all()
        }
    return {
        "items": [
            {
                "id": item.id,
                "name": item.name,
                "environment_id": item.environment_id,
                "environment_name": environment_names.get(item.environment_id, ""),
                "status": item.status,
                "total": item.total,
                "passed": item.passed,
                "failed": item.failed,
                "started_at": item.started_at,
                "finished_at": item.finished_at,
                "allure_dir": item.allure_dir,
                "error_code": item.error_code,
                "error_summary": item.error_summary,
                # P1-2/P2-4：服务端动态超时与失效跳过数（历史行 NULL，前端回退本地公式）
                "timeout_seconds": item.timeout_seconds,
                "skipped_stale": item.skipped_stale,
                "skipped_conflict": item.skipped_conflict,
            }
            for item in items
        ],
        "total": total,
        "page": page,
        "size": size,
    }


@router.post("/executions")
def create_execution(payload: RunIn, db: Session = Depends(get_db)):
    try:
        if payload.wait:
            return run_execution(
                db, environment_id=payload.environment_id, levels=payload.levels, statuses=tuple(payload.statuses)
            )
        return runner_service.start_execution(
            db, environment_id=payload.environment_id, levels=payload.levels, statuses=tuple(payload.statuses)
        )
    except runner_service.ExecutionConcurrencyError as exc:
        # P1-3：执行并发闸已满——明确 429，不创建空转执行
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/executions/{execution_id}")
def get_execution(
    execution_id: int,
    page: int = 1,
    size: int = 0,
    status: str | None = None,
    db: Session = Depends(get_db),
):
    """执行详情。加固批次：results 支持服务端分页与状态过滤（size=0 兼容旧行为=全量）。

    轮询进度用 `size=1` 只取总数（total_results），详情页按页拉取，避免大批次全量扫描+大 JSON。
    """
    _fixup_stale_executions(db)
    execution = db.get(Execution, execution_id)
    if execution is None:
        raise HTTPException(status_code=404, detail="execution not found")
    if status is not None and status not in ("passed", "failed", "error", "skipped"):
        raise HTTPException(status_code=400, detail="status 仅支持 passed/failed/error/skipped")
    query = db.query(ExecutionResult).filter(ExecutionResult.execution_id == execution_id)
    if status:
        query = query.filter(ExecutionResult.status == status)
    total_results = query.count()
    if size and size > 0:
        page, size = _paginate(page, size)
        results = query.order_by(ExecutionResult.id.asc()).offset((page - 1) * size).limit(size).all()
    else:
        results = query.all()
    return {
        "execution": {
            "id": execution.id,
            "status": execution.status,
            "total": execution.total,
            "passed": execution.passed,
            "failed": execution.failed,
            "allure_dir": execution.allure_dir,
            "error_code": execution.error_code,
            "return_code": execution.return_code,
            "error_summary": execution.error_summary,
            # P1-2/P2-4：前端轮询上限与跳过数披露使用服务端值
            "timeout_seconds": execution.timeout_seconds,
            "skipped_stale": execution.skipped_stale,
            "skipped_conflict": execution.skipped_conflict,
        },
        "total_results": total_results,
        "results": [
            {
                "case_id": r.case_id,
                "status": r.status,
                "level": r.level,
                "source": r.source,
                "duration_ms": r.duration_ms,
                "error_message": r.error_message,
                "request_snapshot": r.request_snapshot or {},
                "response_snapshot": r.response_snapshot or {},
            }
            for r in results
        ],
    }


@router.post("/executions/{execution_id}/cancel")
def cancel_execution(execution_id: int, db: Session = Depends(get_db)):
    """docs/plans/24 C1：批次取消——终止 pytest 进程组；已结束的执行不可取消。"""
    result = runner_service.cancel_execution(db, execution_id)
    if not result.get("cancelled"):
        raise HTTPException(status_code=409, detail=result.get("error", "取消失败"))
    return result


@router.post("/exports")
def export_scripts(payload: ExportIn, db: Session = Depends(get_db)):
    try:
        return export_pytest(db, output=payload.output, environment_id=payload.environment_id, statuses=tuple(payload.statuses))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------- AI 评测中心 ----------------

def _evaluation_run_brief(run) -> dict:
    return {
        "id": run.id,
        "project_id": run.project_id,
        "name": run.name,
        "target_type": run.target_type,
        "source_type": run.source_type,
        "source_ref": run.source_ref,
        "dataset_id": run.dataset_id,
        "dataset_version": run.dataset_version,
        "status": run.status,
        "config_snapshot": run.config_snapshot or {},
        "total_samples": run.total_samples,
        "completed_samples": run.completed_samples,
        "failed_samples": run.failed_samples,
        "skipped_samples": run.skipped_samples,
        "metric_summary": run.metric_summary or {},
        "error_message": run.error_message or "",
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "progress": round(run.completed_samples * 100 / run.total_samples, 1) if run.total_samples else 0,
    }


def _evaluation_sample_brief(row) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "target_ref": row.target_ref,
        "target_snapshot": row.target_snapshot or {},
        "rule_results": row.rule_results or {},
        "reference_results": row.reference_results or {},
        "judge_results": row.judge_results or {},
        "overall_status": row.overall_status,
        "issue_codes": row.issue_codes or [],
        "human_review_status": row.human_review_status,
        "human_review_note": row.human_review_note or "",
    }


# ---------------- docs/plans/17 阶段三：人工金标数据集 ----------------

@router.post("/evaluations/datasets")
def create_evaluation_dataset(payload: EvaluationDatasetIn, db: Session = Depends(get_db)):
    dataset, error = evaluation_service.create_dataset(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return evaluation_service._dataset_brief(dataset)


@router.get("/evaluations/datasets")
def list_evaluation_datasets(project_id: int | None = None, target_type: str | None = None, db: Session = Depends(get_db)):
    items = evaluation_service.list_datasets(db, project_id=project_id, target_type=target_type)
    return {"items": items, "total": len(items)}


@router.get("/evaluations/datasets/{dataset_id}")
def get_evaluation_dataset(dataset_id: int, db: Session = Depends(get_db)):
    detail = evaluation_service.get_dataset(db, dataset_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="数据集不存在")
    return detail


@router.get("/evaluations/overview")
def evaluation_overview(project_id: int | None = None, db: Session = Depends(get_db)):
    run_query = db.query(EvaluationRun)
    if project_id:
        run_query = run_query.filter(EvaluationRun.project_id == project_id)
    total_runs = run_query.count()
    latest = run_query.order_by(EvaluationRun.id.desc()).first()
    sample_query = db.query(EvaluationSampleResult)
    if project_id:
        run_ids = [row.id for row in run_query.all()]
        if run_ids:
            sample_query = sample_query.filter(EvaluationSampleResult.run_id.in_(run_ids))
        else:
            sample_query = sample_query.filter(False)
    total_samples = sample_query.count()
    return {
        "total_runs": total_runs,
        "total_samples": total_samples,
        "latest_run": _evaluation_run_brief(latest) if latest else None,
    }


@router.get("/evaluations/batches")
def list_evaluation_batches(project_id: int | None = None, db: Session = Depends(get_db)):
    rows = (
        db.query(TestCase.batch_id, func.count(TestCase.id), GenerationBatch.started_at)
        .join(GenerationBatch, GenerationBatch.id == TestCase.batch_id)
        .filter(
            TestCase.case_type == "functional",
            TestCase.deleted_at.is_(None),
            TestCase.batch_id > 0,
        )
    )
    if project_id:
        rows = rows.filter(TestCase.project_id == project_id)
    rows = rows.group_by(TestCase.batch_id).order_by(TestCase.batch_id.desc()).limit(200).all()
    return [
        {"id": row[0], "sample_count": row[1], "started_at": row[2]}
        for row in rows
    ]


@router.get("/evaluations/runs")
def list_evaluation_runs(project_id: int | None = None, page: int = 1, size: int = 20, db: Session = Depends(get_db)):
    evaluation_service._restore_stale_running(db)
    query = db.query(EvaluationRun)
    if project_id:
        query = query.filter(EvaluationRun.project_id == project_id)
    total = query.count()
    items = query.order_by(EvaluationRun.id.desc()).offset((page - 1) * min(max(size, 1), 500)).limit(min(max(size, 1), 500)).all()
    return {"items": [_evaluation_run_brief(item) for item in items], "total": total, "page": page, "size": size}


@router.post("/evaluations/runs")
def create_evaluation_run(payload: EvaluationRunIn, db: Session = Depends(get_db)):
    run, error = evaluation_service.create_run(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return _evaluation_run_brief(run)


@router.get("/evaluations/runs/{run_id}")
def get_evaluation_run(run_id: int, db: Session = Depends(get_db)):
    run = db.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    return _evaluation_run_brief(run)


@router.post("/evaluations/runs/{run_id}/execute")
def execute_evaluation_run(run_id: int, wait: bool = False, db: Session = Depends(get_db)):
    result, status_code = evaluation_service.execute_run(db, run_id, wait=wait)
    if status_code != 200:
        raise HTTPException(status_code=status_code, detail=result.get("error"))
    return result


@router.get("/evaluations/runs/{run_id}/report")
def evaluation_run_report(run_id: int, db: Session = Depends(get_db)):
    run = db.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    brief = _evaluation_run_brief(run)
    issue_distribution: dict[str, int] = {}
    for row in db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id).all():
        for issue in row.issue_codes or []:
            issue_distribution[issue] = issue_distribution.get(issue, 0) + 1
    brief["issue_distribution"] = issue_distribution
    brief["judge_calibration"] = evaluation_service.judge_calibration_status(db)
    brief["regression_summary"] = evaluation_service.regression_summary(db, project_id=run.project_id)
    return brief


# ---------------- docs/plans/29 阶段 2/3/4：抽样、评审校准、缺陷回灌 ----------------


@router.get("/evaluations/sampling-plan")
def evaluation_sampling_plan(project_id: int, week: str | None = None, db: Session = Depends(get_db)):
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return evaluation_service.build_sampling_plan(db, project_id, week=week)


@router.post("/evaluations/sampling")
def create_evaluation_sampling(payload: EvaluationSamplingIn, db: Session = Depends(get_db)):
    if db.get(Project, payload.project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    run, error = evaluation_service.create_sampling_run(db, payload.project_id, week=payload.week)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return _evaluation_run_brief(run)


@router.get("/evaluations/judge-calibration")
def evaluation_judge_calibration(db: Session = Depends(get_db)):
    return evaluation_service.judge_calibration_status(db)


@router.get("/evaluations/regressions")
def list_regressions(project_id: int | None = None, db: Session = Depends(get_db)):
    return {"items": evaluation_service.list_regressions(db, project_id=project_id)}


@router.post("/evaluations/regressions")
def create_regression(payload: RegressionIn, db: Session = Depends(get_db)):
    row, error = evaluation_service.create_regression(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return row


@router.patch("/evaluations/regressions/{constraint_id}")
def patch_regression(constraint_id: int, payload: RegressionPatchIn, db: Session = Depends(get_db)):
    row = evaluation_service.set_regression_status(db, constraint_id, payload.status)
    if row is None:
        raise HTTPException(status_code=404, detail="回归约束不存在")
    return row


@router.post("/evaluations/regressions/check")
def check_regressions(project_id: int | None = None, db: Session = Depends(get_db)):
    return evaluation_service.check_regressions(db, project_id=project_id)


@router.get("/evaluations/runs/{run_id}/samples")
def list_evaluation_samples(
    run_id: int,
    overall_status: str | None = None,
    issue: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    if db.get(EvaluationRun, run_id) is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    query = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id)
    if overall_status:
        query = query.filter(EvaluationSampleResult.overall_status == overall_status)
    total = query.count()
    items = query.order_by(EvaluationSampleResult.id).offset((page - 1) * min(max(size, 1), 500)).limit(min(max(size, 1), 500)).all()
    payload = [_evaluation_sample_brief(item) for item in items]
    if issue:
        payload = [item for item in payload if issue in (item["issue_codes"] or [])]
    return {"items": payload, "total": total, "page": page, "size": size}


@router.get("/evaluations/runs/{run_id}/samples/{result_id}")
def get_evaluation_sample(run_id: int, result_id: int, db: Session = Depends(get_db)):
    row = db.query(EvaluationSampleResult).filter(
        EvaluationSampleResult.id == result_id, EvaluationSampleResult.run_id == run_id
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="样本结果不存在")
    return _evaluation_sample_brief(row)


@router.patch("/evaluations/runs/{run_id}/samples/{result_id}/review")
def review_evaluation_sample(run_id: int, result_id: int, payload: EvaluationReviewIn, db: Session = Depends(get_db)):
    row = db.query(EvaluationSampleResult).filter(
        EvaluationSampleResult.id == result_id, EvaluationSampleResult.run_id == run_id
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="样本结果不存在")
    row.human_review_status = payload.human_review_status
    row.human_review_note = payload.note
    if payload.duration_minutes is not None:
        # docs/plans/29 阶段 2：抽检实测耗时（分钟），不用 ReviewRecord 墙钟时间冒充人工工时
        row.human_review_minutes = payload.duration_minutes
    from app.core.audit import record

    record(
        db,
        target_type="evaluation_result",
        target_id=row.id,
        action="review",
        before={},
        after={
            "human_review_status": payload.human_review_status,
            "note": payload.note,
            "duration_minutes": payload.duration_minutes,
        },
        reviewer="ui",
        reason="evaluation_review",
    )
    db.commit()
    return _evaluation_sample_brief(row)


@router.get("/llm/logs")
def llm_logs(limit: int = 20, db: Session = Depends(get_db)):
    limit = min(max(int(limit or 1), 1), MAX_LIST_LIMIT)
    logs = db.query(LlmCallLog).order_by(LlmCallLog.id.desc()).limit(limit).all()
    return [
        {
            "id": log.id,
            "status": log.status,
            "cache_hit": log.cache_hit,
            "model": log.model,
            "prompt_version": log.prompt_version,
            "tokens_in": log.tokens_in,
            "tokens_out": log.tokens_out,
            "cost": log.cost,
            "latency_ms": log.latency_ms,
        }
        for log in logs
    ]


@router.get("/settings")
def get_settings():
    return {
        "schemathesis_enabled": settings_store.get_bool_setting("schemathesis_enabled", True),
        "schemathesis_max_examples": settings_store.get_int_setting("schemathesis_max_examples", 30),
    }


@router.post("/settings")
def set_settings(payload: SettingIn):
    settings_store.set_setting(payload.key, payload.value)
    return {"key": payload.key, "value": payload.value}


class PointPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    review_status: str | None = None
    review_reason: str | None = None
    priority: str | None = None
    category: str | None = None
    module_name: str | None = None
    expected_behavior: str | None = None
    preconditions: list | None = None
    reviewer: str = "system"
    reason: str = ""


class CasePatch(BaseModel):
    status: str | None = None
    name: str | None = None
    request: dict | None = None
    assertions: list | None = None
    level: str | None = None
    review_reason: str | None = None
    preconditions: list | None = None
    steps: list | None = None
    test_data: dict | None = None
    expected_result: str | None = None
    module_name: str | None = None
    requirement_id: int | None = None
    project_id: int | None = None
    case_type: str | None = None
    reviewer: str = "system"
    reason: str = ""


class BulkReview(BaseModel):
    ids: list[int]
    action: str
    reason: str = ""
    reviewer: str = "system"
    dry_run: bool = False


class BulkDelete(BaseModel):
    ids: list[int]
    confirm: bool = False


class MergeIn(BaseModel):
    target_id: int


class ResplitIn(BaseModel):
    """单条需求按需细拆：dry_run=true 仅预览候选；false 提交落库（异步 job）。

    docs/plans/24 §2：reopen=true 为显式「重新开放并拆分」——允许对已审核/已驳回/
    人工编辑/锁定需求在人工预览+二次确认后拆分，审计 action=resplit_reopen。
    """
    dry_run: bool = True
    note: str = ""
    reopen: bool = False


class ManualReviewIn(BaseModel):
    """单条人工复核（D6/T15）：stale → 409；批量复核保持跳过语义。"""
    action: str
    reason: str = ""
    reviewer: str = "system"


class RestoreIn(BaseModel):
    """单条恢复（D2/D13）：confirm=true + reason 必填；人为失效/受保护/NULL 原因需二次确认。"""
    confirm: bool = False
    reason: str = ""
    reviewer: str = "system"


class BulkRestoreIn(BaseModel):
    ids: list[int]
    confirm: bool = False
    reason: str = ""
    reviewer: str = "system"
    dry_run: bool = False


class ConflictAckIn(BaseModel):
    """单个冲突确认（D3 §4.2.3）：conflict_id 或 (source_type, source_id) 二选一定位。"""
    conflict_id: str | None = None
    source_type: str | None = None
    source_id: int | None = None
    confirm: bool = False
    reason: str = ""
    reviewer: str = "system"


def _point_brief(point: TestPoint) -> dict:
    return {
        "review_status": point.review_status,
        "review_reason": point.review_reason,
        "priority": point.priority,
        "category": point.category,
        "locked": bool(point.locked),
        "manual_edited": bool(point.manual_edited),
    }


def _case_brief(case: TestCase) -> dict:
    return {
        "status": case.status,
        "name": case.name,
        "level": case.level,
        "locked": bool(case.locked),
        "manual_edited": bool(case.manual_edited),
        "version": case.version,
    }


@router.patch("/testpoints/{point_id}")
def patch_testpoint(point_id: int, payload: PointPatch, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    _ensure_allowed(payload.review_status, REVIEW_STATUSES, "review_status")
    _ensure_allowed(payload.priority, PRIORITY_LEVELS, "priority")
    before = _point_brief(point)
    changed = False
    if payload.review_status is not None:
        point.review_status = payload.review_status
        if payload.review_status == "approved":
            point.locked = True
        changed = True
    if payload.review_reason is not None:
        point.review_reason = payload.review_reason
        changed = True
    if payload.priority is not None:
        point.priority = payload.priority
        point.manual_edited = True
        changed = True
    if payload.category is not None:
        point.category = payload.category
        point.manual_edited = True
        changed = True
    if payload.module_name is not None:
        point.module_name = payload.module_name
        point.manual_edited = True
        changed = True
    if payload.expected_behavior is not None:
        point.expected_behavior = payload.expected_behavior
        point.manual_edited = True
        changed = True
    if payload.preconditions is not None:
        point.preconditions = payload.preconditions
        point.manual_edited = True
        changed = True
    if payload.title is not None and payload.title != point.title:
        point.title = payload.title
        point.manual_edited = True
        changed = True
    if payload.description is not None and payload.description != point.description:
        point.description = payload.description
        point.manual_edited = True
        changed = True
    after = _point_brief(point)
    if changed:
        record_review(
            db,
            target_type="test_point",
            target_id=point.id,
            action="update",
            before=before,
            after=after,
            reviewer=payload.reviewer,
            reason=payload.reason,
        )
        db.commit()
    return {"id": point.id, **after}


@router.patch("/testcases/{case_id}")
def patch_testcase(case_id: int, payload: CasePatch, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    _ensure_allowed(payload.status, CASE_STATUSES, "status")
    _ensure_allowed(payload.level, PRIORITY_LEVELS, "level")
    before = _case_brief(case)
    content_changed = False
    if payload.status is not None:
        case.status = payload.status
        if payload.status == "approved":
            case.locked = True
    if payload.review_reason is not None:
        case.review_reason = payload.review_reason
    if payload.name is not None and payload.name != case.name:
        case.name = payload.name
        content_changed = True
    if payload.request is not None and payload.request != case.request:
        case.request = payload.request
        content_changed = True
    if payload.assertions is not None and payload.assertions != case.assertions:
        case.assertions = payload.assertions
        content_changed = True
    if payload.level is not None and payload.level != case.level:
        case.level = payload.level
        content_changed = True
    if payload.preconditions is not None and payload.preconditions != case.preconditions:
        case.preconditions = payload.preconditions
        content_changed = True
    if payload.steps is not None and payload.steps != case.steps:
        case.steps = payload.steps
        content_changed = True
    if payload.test_data is not None and payload.test_data != case.test_data:
        case.test_data = payload.test_data
        content_changed = True
    if payload.expected_result is not None and payload.expected_result != case.expected_result:
        case.expected_result = payload.expected_result
        content_changed = True
    if payload.module_name is not None and payload.module_name != case.module_name:
        case.module_name = payload.module_name
        content_changed = True
    if payload.requirement_id is not None and payload.requirement_id != case.requirement_id:
        case.requirement_id = payload.requirement_id
        content_changed = True
    if payload.project_id is not None and payload.project_id != case.project_id:
        case.project_id = payload.project_id
        content_changed = True
    if payload.case_type is not None and payload.case_type != case.case_type:
        case.case_type = payload.case_type
        content_changed = True
    if content_changed:
        case.manual_edited = True
        if case.status in ("approved", "rejected"):
            case.status = "draft"
            case.review_reason = "modified_after_approval"
        case.version = (case.version or 1) + 1
        db.flush()
        db.add(
            TestCaseVersion(
                case_id=case.id,
                version=case.version,
                snapshot={
                    "name": case.name,
                    "request": case.request,
                    "assertions": case.assertions,
                    "level": case.level,
                    "status": case.status,
                    "review_reason": case.review_reason,
                    "case_type": case.case_type,
                    "preconditions": case.preconditions,
                    "steps": case.steps,
                    "test_data": case.test_data,
                    "expected_result": case.expected_result,
                    "module_name": case.module_name,
                    "version": case.version,
                },
                change_source="manual",
                reason=payload.reason or "manual edit",
            )
        )
    after = _case_brief(case)
    record_review(
        db,
        target_type="test_case",
        target_id=case.id,
        action="update",
        before=before,
        after=after,
        reviewer=payload.reviewer,
        reason=payload.reason,
    )
    db.commit()
    return {"id": case.id, **after}


def _review_pending(item) -> bool:
    """待复核状态判定：测试点看 review_status，用例看 status。"""
    status = getattr(item, "review_status", None)
    if status is None:
        status = getattr(item, "status", "")
    return status == "needs_review"


@router.post("/testpoints/bulk-review")
def bulk_review_points(payload: BulkReview, db: Session = Depends(get_db)):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    points = db.query(TestPoint).filter(TestPoint.id.in_(payload.ids), TestPoint.deleted_at.is_(None)).all()
    # docs/plans/24 B2：通过与驳回均跳过已失效条目；affected/skipped 为实际处理数，
    # needs_review/stale 保持全选口径（预演信息量不缩水，告知用户选择里有什么会被跳过）
    active_items = [item for item in points if not item.stale]
    skipped = len(points) - len(active_items)
    affected_items = active_items
    pending_before = sum(1 for item in points if _review_pending(item))
    stale_before = sum(1 for item in points if item.stale)
    affected = []
    for point in active_items:
        if payload.dry_run:
            affected.append(point.id)
            continue
        before = _point_brief(point)
        point.review_status = "approved" if payload.action == "approve" else "rejected"
        if payload.action == "approve":
            point.locked = True
        record_review(
            db,
            target_type="test_point",
            target_id=point.id,
            action=payload.action,
            before=before,
            after=_point_brief(point),
            reviewer=payload.reviewer,
            reason=payload.reason,
        )
        affected.append(point.id)
    if not payload.dry_run:
        db.commit()
    return {
        "affected": len(affected),
        "skipped": skipped,
        "ids": affected,
        "dry_run": payload.dry_run,
        "needs_review": pending_before,
        "stale": stale_before,
    }


@router.post("/testcases/bulk-review")
def bulk_review_cases(payload: BulkReview, db: Session = Depends(get_db)):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    cases = db.query(TestCase).filter(TestCase.id.in_(payload.ids), TestCase.deleted_at.is_(None)).all()
    affected_items = cases
    pending_before = sum(1 for item in affected_items if _review_pending(item))
    stale_before = sum(1 for item in affected_items if item.stale)
    affected = []
    for case in cases:
        if payload.dry_run:
            affected.append(case.id)
            continue
        before = _case_brief(case)
        case.status = "approved" if payload.action == "approve" else "rejected"
        if payload.action == "approve":
            case.locked = True
        record_review(
            db,
            target_type="test_case",
            target_id=case.id,
            action=payload.action,
            before=before,
            after=_case_brief(case),
            reviewer=payload.reviewer,
            reason=payload.reason,
        )
        affected.append(case.id)
    if not payload.dry_run:
        db.commit()
    return {
        "affected": len(affected),
        "ids": affected,
        "dry_run": payload.dry_run,
        "needs_review": pending_before,
        "stale": stale_before,
    }


@router.get("/review-records")
def list_review_records(
    target_type: str | None = None,
    target_id: int | None = None,
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """审核审计记录：可按对象过滤；不带过滤时返回全局最近记录（工作台「最近操作」用）。"""
    limit = min(max(int(limit or 10), 1), MAX_LIST_LIMIT)
    query = db.query(ReviewRecord)
    if target_type:
        query = query.filter(ReviewRecord.target_type == target_type)
    if target_id is not None:
        query = query.filter(ReviewRecord.target_id == target_id)
    rows = query.order_by(ReviewRecord.id.desc()).limit(limit).all()
    return [
        {
            "id": row.id,
            "target_type": row.target_type,
            "target_id": row.target_id,
            "action": row.action,
            "before": row.before,
            "after": row.after,
            "reviewer": row.reviewer,
            "reason": row.reason,
            "created_at": row.created_at,
        }
        for row in rows
    ]


class RollbackIn(BaseModel):
    version: int
    reviewer: str = "system"
    reason: str = ""


CASE_FIELDS = ["name", "request", "assertions", "level", "status", "review_reason"]


def _diff_snapshots(before: dict, after: dict) -> dict:
    changes = {}
    for field in CASE_FIELDS:
        if before.get(field) != after.get(field):
            changes[field] = {"from": before.get(field), "to": after.get(field)}
    return changes


def _case_snapshot(case: TestCase) -> dict:
    return {
        "name": case.name,
        "request": case.request,
        "assertions": case.assertions,
        "level": case.level,
        "status": case.status,
        "review_reason": case.review_reason,
        "version": case.version,
    }


@router.get("/testcases/{case_id}/versions")
def list_case_versions(case_id: int, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="test case not found")
    rows = (
        db.query(TestCaseVersion)
        .filter(TestCaseVersion.case_id == case_id)
        .order_by(TestCaseVersion.version.asc())
        .all()
    )
    return [
        {
            "version": row.version,
            "change_source": row.change_source,
            "reason": row.reason,
            "snapshot": row.snapshot,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.get("/testcases/{case_id}/versions/diff")
def diff_case_versions(case_id: int, from_version: int, to_version: int, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="test case not found")
    left = (
        db.query(TestCaseVersion)
        .filter(TestCaseVersion.case_id == case_id, TestCaseVersion.version == from_version)
        .first()
    )
    right = (
        db.query(TestCaseVersion)
        .filter(TestCaseVersion.case_id == case_id, TestCaseVersion.version == to_version)
        .first()
    )
    if left is None or right is None:
        raise HTTPException(status_code=404, detail="version not found")
    return {
        "from": from_version,
        "to": to_version,
        "changes": _diff_snapshots(left.snapshot or {}, right.snapshot or {}),
    }


@router.post("/testcases/{case_id}/rollback")
def rollback_case(case_id: int, payload: RollbackIn, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    target = (
        db.query(TestCaseVersion)
        .filter(TestCaseVersion.case_id == case_id, TestCaseVersion.version == payload.version)
        .first()
    )
    if target is None:
        raise HTTPException(status_code=404, detail="version not found")
    snapshot = target.snapshot or {}
    before = _case_brief(case)
    # V1.0.0 收尾修复（真实文档验收发现）：回滚必须恢复业务内容——
    # 原 CASE_FIELDS 只覆盖 API 用例字段，功能用例的步骤/前置/预期/数据/模块不恢复，
    # 导致功能用例「回滚」只改状态与版本号、内容不还原。快照中存在的字段一律恢复
    # （旧快照可能缺字段，用 `field in snapshot` 守卫保持兼容）。
    rollback_fields = (
        "name", "request", "assertions", "level", "status", "review_reason",
        "preconditions", "steps", "test_data", "expected_result", "module_name",
    )
    for field in rollback_fields:
        if field in snapshot:
            setattr(case, field, snapshot[field])
    case.manual_edited = True
    case.version = (case.version or 1) + 1
    db.flush()
    db.add(
        TestCaseVersion(
            case_id=case.id,
            version=case.version,
            snapshot=_case_snapshot(case),
            change_source="rollback",
            reason=payload.reason or f"rollback to v{payload.version}",
        )
    )
    record_review(
        db,
        target_type="test_case",
        target_id=case.id,
        action="rollback",
        before=before,
        after=_case_brief(case),
        reviewer=payload.reviewer,
        reason=payload.reason or f"rollback to v{payload.version}",
    )
    db.commit()
    return {"id": case.id, **_case_brief(case)}


class GeneratePointsJob(BaseModel):
    document_id: int
    use_schemathesis: bool = True
    use_llm: bool = True
    dry_run: bool = False
    wait: bool = True


class GenerateCasesJob(BaseModel):
    document_id: int
    use_llm: bool = True
    point_ids: list[int] | None = None
    dry_run: bool = False
    wait: bool = True


def _job_last_active(job: AiJob):
    # v1.2 T1-5：心跳优先（独立 heartbeat_at），缺失回退业务更新时间
    return job.heartbeat_at or job.updated_at or job.created_at


def _ensure_job_capacity(db: Session) -> None:
    """v1.2 T1-6：后台任务并发闸（只限制新的后台任务，不影响同步 wait 路径与续跑）。"""
    running = job_governance.running_job_count(db)
    if running >= settings.background_job_max_concurrency:
        raise HTTPException(
            status_code=429,
            detail=f"后台任务并发已达上限（{settings.background_job_max_concurrency}），请等待现有任务完成后再发起",
        )


def _job_fingerprint(payload_text: str) -> str:
    return sha256(payload_text)[:64]


# P2-2：同文档生成任务互斥（后端权威保证，前端单页 guard 只能覆盖当前页面实例）。
# 检查 + 幂等创建在同一把进程锁内串行化（SQLite 单进程约束），消除跨标签页/API 的先查后插竞争窗口。
_GENERATION_CLAIM_LOCK = threading.Lock()
_GENERATION_JOB_TYPES = {"point_gen", "case_gen"}


def _active_document_generation(db: Session, document_id: int) -> AiJob | None:
    """返回该文档当前活跃的生成任务（point_gen/case_gen），无则 None。调用方须持有 _GENERATION_CLAIM_LOCK。"""
    return (
        db.query(AiJob)
        .filter(
            AiJob.resource_type == "document",
            AiJob.resource_id == document_id,
            AiJob.type.in_(_GENERATION_JOB_TYPES),
            AiJob.status.in_(("running", "queued", "pending")),
        )
        .order_by(AiJob.id.asc())
        .first()
    )


def _create_document_generation_job(
    db: Session,
    *,
    document: Document,
    job_type: str,
    params: dict,
) -> tuple[AiJob, bool]:
    """P2-2：同文档生成任务互斥创建。返回 (job, created)。

    - 同文档已有另一类型任务 → HTTPException 409（明确可重试提示，不创建）；
    - 同类型同参数重放 → 幂等复用（created=False）；
    - 同类型但参数不同且旧任务仍活跃 → 409（不产生第二个并行生成任务）；
    - 不同文档互不影响（跨文档并行保持）。
    """
    with _GENERATION_CLAIM_LOCK:
        active = _active_document_generation(db, document.id)
        if active is not None and active.type != job_type:
            kind_label = "用例生成" if active.type == "case_gen" else "测试点生成"
            raise HTTPException(
                status_code=409,
                detail=f"该文档已有{kind_label}任务进行中（任务 #{active.id}），测试点与用例生成互斥，请等待完成后再发起",
            )
        fingerprint_value = _job_fingerprint(json.dumps(params, sort_keys=True))
        if active is not None and active.type == job_type and active.input_fingerprint != fingerprint_value:
            raise HTTPException(
                status_code=409,
                detail=f"该文档已有生成任务进行中（任务 #{active.id}），请等待完成或取消后再发起新的生成参数",
            )
        job, created = job_governance.create_job(
            db,
            job_type=job_type,
            params=params,
            resource_type="document",
            resource_id=document.id,
            input_fingerprint=fingerprint_value,
            prompt_version=get_prompt_version(),
        )
    return job, created


def _spawn_runner(job: AiJob) -> None:
    """v1.2 T1-3/T1-5：统一注册并启动后台 runner（全部 AiJob 任务线程注册进 jobs 注册表）。"""
    params = job.params or {}
    job_type = job.type
    if job_type == "point_gen":
        document_id = params.get("document_id")
        job_governance.start_background_thread(
            job,
            testpoint_service.run_generation_job,
            (job.id, document_id),
            {
                "use_schemathesis": params.get("use_schemathesis", True),
                "use_llm": params.get("use_llm", True),
                "prefix": params.get("prefix"),
                "method": params.get("method"),
                "limit": params.get("limit"),
            },
        )
    elif job_type == "case_gen":
        document_id = params.get("document_id")
        job_governance.start_background_thread(
            job,
            casegen_service.run_generation_job,
            (job.id, document_id),
            {
                "use_llm": params.get("use_llm", True),
                "point_ids": params.get("point_ids"),
                "prefix": params.get("prefix"),
                "method": params.get("method"),
                "limit": params.get("limit"),
            },
        )
    elif job_type == "functional_case":
        job_governance.start_background_thread(
            job, functional_casegen.run_generation_job, (job.id, params.get("test_point_ids") or [])
        )
    elif job_type == "requirement_testpoint":
        job_governance.start_background_thread(
            job, requirement_rules.run_requirement_testpoint_job, (job.id, params.get("requirement_id"))
        )
    elif job_type == "requirement_review":
        job_governance.start_background_thread(
            job, requirement_service.run_review_job, (job.id, params.get("requirement_id"))
        )
    elif job_type == "requirement_resplit":
        job_governance.start_background_thread(
            job,
            requirement_service.run_resplit_job,
            (job.id, params.get("requirement_id"), params.get("note") or "", bool(params.get("reopen"))),
        )
    elif job_type == "requirement_testpoint_bulk":
        job_governance.start_background_thread(
            job, _run_bulk_testpoint_generation, (job.id, params.get("requirement_ids") or [])
        )
    elif job_type == "ambiguity_review":
        job_governance.start_background_thread(
            job, ambiguity_detector.run_ambiguity_review_job, (job.id, params.get("document_id"))
        )
    elif job_type == "consistency_review":
        job_governance.start_background_thread(
            job,
            consistency_service.run_consistency_job,
            (job.id, params.get("document_id")),
            {"use_llm": params.get("use_llm", True)},
        )
    else:
        raise ValueError(f"unsupported background job type: {job_type}")


def _job_is_stalled(job: AiJob | None) -> bool:
    if job is None or job.status != "running":
        return False
    # 本进程内线程仍存活说明只是某个慢块暂时没有心跳，不是僵尸任务
    if requirement_service.analysis_thread_alive(job.id):
        return False
    last = _job_last_active(job)
    if last is None:
        return True
    return last < datetime.utcnow() - timedelta(seconds=settings.analysis_stall_seconds)


def _latest_running_analysis(db: Session, document_id: int) -> AiJob | None:
    jobs = (
        db.query(AiJob)
        .filter(AiJob.type == "requirement_analysis", AiJob.status == "running")
        .order_by(AiJob.id.desc())
        .all()
    )
    for job in jobs:
        if (job.params or {}).get("document_id") == document_id:
            return job
    return None


def _latest_resumable_analysis(db: Session, document_id: int) -> AiJob | None:
    jobs = (
        db.query(AiJob)
        .filter(
            AiJob.type == "requirement_analysis",
            AiJob.status.in_(("running", "failed", "partial_succeeded")),
        )
        .order_by(AiJob.id.desc())
        .all()
    )
    for job in jobs:
        if (job.params or {}).get("document_id") == document_id:
            return job
    return None


def _job_brief(job: AiJob) -> dict:
    return {
        "id": job.id,
        "type": job.type,
        "status": job.status,
        # v1.2 T1-1：规范状态（映射层，旧值兼容并存）
        "status_norm": job_governance.normalize_status(job.status),
        "stage": (job.result or {}).get("stage") or job.current_stage,  # result.stage 由 runner 持续更新；current_stage 为兜底
        "progress": job.progress,
        "params": job.params,
        "result": job.result,
        "prompt_version": job.prompt_version,
        "error": job.error,
        "error_code": job.error_code,
        "retry_count": job.retry_count or 0,
        "heartbeat_at": job.heartbeat_at,
        "cancel_requested_at": job.cancel_requested_at,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
        "is_stalled": _job_is_stalled(job),
        "finished_at": job.finished_at,
    }


@router.post("/testpoints/generate")
def generate_points_job(payload: GeneratePointsJob, db: Session = Depends(get_db)):
    document = _document_or_404(db, payload.document_id)
    if payload.dry_run:
        stats = generate_and_store(
            db,
            document,
            use_schemathesis=payload.use_schemathesis,
            use_llm=payload.use_llm,
            dry_run=True,
        )
        return {"job_id": None, "dry_run": True, "stats": stats}

    _ensure_job_capacity(db)
    params = {**payload.model_dump(), "document_id": document.id}
    if not payload.wait:
        job, created = _create_document_generation_job(db, document=document, job_type="point_gen", params=params)
        if created:
            _spawn_runner(job)
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": not created}
    job, created = job_governance.create_job(
        db,
        job_type="point_gen",
        params=params,
        resource_type="document",
        resource_id=document.id,
        input_fingerprint=_job_fingerprint(json.dumps(params, sort_keys=True)),
        prompt_version=get_prompt_version(),
    )
    try:
        stats = generate_and_store(
            db,
            document,
            use_schemathesis=payload.use_schemathesis,
            use_llm=payload.use_llm,
            job_id=job.id,
        )
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=f"generation failed: {exc}") from exc
    testpoint_service.finalize_generation_job(job, stats)
    db.commit()
    return {"job_id": job.id, "stats": stats}


@router.post("/testcases/generate")
def generate_cases_job(payload: GenerateCasesJob, db: Session = Depends(get_db)):
    document = _document_or_404(db, payload.document_id)
    if payload.dry_run:
        stats = generate_cases_and_store(
            db,
            document,
            use_llm=payload.use_llm,
            point_ids=payload.point_ids,
            dry_run=True,
        )
        return {"job_id": None, "dry_run": True, "stats": stats}

    _ensure_job_capacity(db)
    params = {**payload.model_dump(), "document_id": document.id}
    if not payload.wait:
        job, created = _create_document_generation_job(db, document=document, job_type="case_gen", params=params)
        if created:
            _spawn_runner(job)
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": not created}
    job, created = job_governance.create_job(
        db,
        job_type="case_gen",
        params=params,
        resource_type="document",
        resource_id=document.id,
        input_fingerprint=_job_fingerprint(json.dumps(params, sort_keys=True)),
        prompt_version=get_prompt_version(),
    )
    try:
        stats = generate_cases_and_store(
            db,
            document,
            use_llm=payload.use_llm,
            point_ids=payload.point_ids,
            job_id=job.id,
        )
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=f"generation failed: {exc}") from exc
    casegen_service.finalize_generation_job(job, stats)
    db.commit()
    return {"job_id": job.id, "stats": stats}


@router.post("/jobs/recover")
def recover_jobs(document_id: int | None = None, db: Session = Depends(get_db)):
    return requirement_service.recover_stalled_jobs(db, document_id=document_id)


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(AiJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return _job_brief(job)


@router.get("/jobs")
def list_jobs(limit: int = 20, db: Session = Depends(get_db)):
    limit = min(max(int(limit or 1), 1), MAX_LIST_LIMIT)
    jobs = db.query(AiJob).order_by(AiJob.id.desc()).limit(limit).all()
    return [_job_brief(job) for job in jobs]


@router.post("/jobs/{job_id}/cancel")
def cancel_job_endpoint(job_id: int, db: Session = Depends(get_db)):
    """v1.2 T1-4：请求取消运行中任务（协作式：runner 在块/条目边界响应，已发出的 LLM 调用等其返回）。"""
    job = db.get(AiJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status != "running":
        raise HTTPException(status_code=409, detail=f"任务不在运行中（status={job.status}），无法取消")
    if job.cancel_requested_at is None:
        job.cancel_requested_at = datetime.utcnow()
        db.commit()
    return _job_brief(db.get(AiJob, job_id))


@router.post("/jobs/{job_id}/retry")
def retry_job_endpoint(job_id: int, db: Session = Depends(get_db)):
    """v1.2 T1-4：对终态任务创建重试任务（同类型同参数，retry_count+1 参与幂等键）。

    running 且 stalled（僵尸）的任务先落 failed（error_code=stalled）再重试；
    其余 running 任务 409；重试次数达上限 409。生成类重试靠业务指纹幂等，不会重复建资产。
    """
    job = db.get(AiJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status == "running":
        if _job_is_stalled(job):
            job.status = "failed"
            job.error_code = "stalled"
            job.error = "任务中断（进程重启或平台关闭），由重试接管"
            job.finished_at = datetime.utcnow()
            db.commit()
        else:
            raise HTTPException(status_code=409, detail="任务仍在运行，无法重试")
    if job.status not in ("failed", "partial_succeeded", "cancelled"):
        raise HTTPException(status_code=409, detail=f"当前状态（{job.status}）不支持重试")
    if (job.retry_count or 0) >= settings.job_max_retries:
        raise HTTPException(status_code=409, detail=f"已达最大重试次数（{settings.job_max_retries}）")
    new_job, created = job_governance.create_job(
        db,
        job_type=job.type,
        params=job.params,
        resource_type=job.resource_type,
        resource_id=job.resource_id,
        input_fingerprint=job.input_fingerprint,
        config_snapshot=job.config_snapshot,
        prompt_version=job.prompt_version,
        retry_of=job.id,
    )
    if not created:
        return {"job_id": new_job.id, "status": "running", "retry_of": job_id, "reused": True}
    _spawn_runner(new_job)
    return {"job_id": new_job.id, "status": "running", "retry_of": job_id}


class AnalyzeIn(BaseModel):
    dry_run: bool = False
    wait: bool = False
    retry_failed: bool = False
    resume: bool = False
    restart: bool = False


class RequirementPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    module_name: str | None = None
    priority: str | None = None
    preconditions: list | None = None
    postconditions: list | None = None
    review_status: str | None = None
    reviewer: str = "system"
    reason: str = ""


class ClarificationPatch(BaseModel):
    status: str


def _requirement_brief(requirement: Requirement) -> dict:
    meta = requirement.meta or {}
    return {
        "id": requirement.id,
        "project_id": requirement.project_id,
        "document_id": requirement.document_id,
        "document_version_id": requirement.document_version_id,
        "module_name": requirement.module_name,
        "title": requirement.title,
        "description": requirement.description,
        "preconditions": requirement.preconditions,
        "postconditions": requirement.postconditions,
        "priority": requirement.priority,
        "confidence": requirement.confidence,
        "reasoning_type": requirement.reasoning_type,
        "review_status": requirement.review_status,
        "locked": bool(requirement.locked),
        "manual_edited": bool(requirement.manual_edited),
        "stale": bool(requirement.stale),
        "stale_reason": requirement.stale_reason,
        "stale_at": requirement.stale_at,
        "superseded_by": meta.get("superseded_by"),
        # docs/plans/17 阶段四：生成产物 Prompt 版本追溯（需求链由 meta 承载）
        "prompt_version": meta.get("prompt_version") or "",
        # A1 编号/章节追溯：meta 承载，历史行无键时为「待回溯」
        "trace": {
            "rule_codes": meta.get("rule_codes") or [],
            "sections": meta.get("sections") or [],
            "rule_trace": meta.get("rule_trace") or [],
        },
        "created_at": requirement.created_at,
        "updated_at": requirement.updated_at,
    }


def _requirement_links(db: Session, items: list[Requirement]) -> dict[int, dict]:
    ids = [item.id for item in items]
    if not ids:
        return {}
    doc_ids = {item.document_id for item in items if item.document_id}
    doc_names: dict[int, str] = {}
    if doc_ids:
        for doc in db.query(Document).filter(Document.id.in_(doc_ids)).all():
            doc_names[doc.id] = doc.name
    testpoint_counts = dict(
        db.query(TestPoint.requirement_id, func.count(TestPoint.id))
        .filter(TestPoint.requirement_id.in_(ids), TestPoint.deleted_at.is_(None))
        .group_by(TestPoint.requirement_id)
        .all()
    )
    case_counts = dict(
        db.query(TestCase.requirement_id, func.count(TestCase.id))
        .filter(TestCase.requirement_id.in_(ids), TestCase.deleted_at.is_(None))
        .group_by(TestCase.requirement_id)
        .all()
    )
    # 待处理质疑点/澄清数量（列表页徽标用）
    clarification_counts = dict(
        db.query(Clarification.requirement_id, func.count(Clarification.id))
        .filter(
            Clarification.requirement_id.in_(ids),
            Clarification.kind.in_(["inconsistency", "ambiguity", "infeasible", "incomplete", "duplicate"]),
            or_(
                Clarification.status.is_(None),
                ~Clarification.status.in_(["resolved", "closed"]),
            ),
        )
        .group_by(Clarification.requirement_id)
        .all()
    )
    return {
        item.id: {
            "document_name": doc_names.get(item.document_id, ""),
            "testpoint_count": testpoint_counts.get(item.id, 0),
            "case_count": case_counts.get(item.id, 0),
            "pending_clarification_count": clarification_counts.get(item.id, 0),
        }
        for item in items
    }


def _requirement_with_links(db: Session, requirement: Requirement) -> dict:
    brief = _requirement_brief(requirement)
    brief.update(_requirement_links(db, [requirement]).get(requirement.id, {}))
    return brief


def _requirement_split_children(db: Session, requirement: Requirement) -> list[dict]:
    """docs/plans/24 B1：拆分谱系——返回所有未软删的关联子需求（含失效子需求，带 stale 标记）。"""
    rows = (
        db.query(Requirement)
        .filter(
            Requirement.document_id == requirement.document_id,
            Requirement.deleted_at.is_(None),
            Requirement.meta.isnot(None),
        )
        .all()
    )
    children = [row for row in rows if (row.meta or {}).get("split_from") == requirement.id]
    children.sort(key=lambda row: row.id)
    return [
        {"id": row.id, "title": row.title, "review_status": row.review_status, "stale": bool(row.stale)}
        for row in children
    ]


def _rule_brief(rule: BusinessRule) -> dict:
    return {
        "id": rule.id,
        "name": rule.name,
        "description": rule.description,
        "rule_type": rule.rule_type,
        "is_explicit": bool(rule.is_explicit),
        "needs_confirmation": bool(rule.needs_confirmation),
        "reasoning_type": rule.reasoning_type,
        "review_status": rule.review_status,
    }


def _evidence_brief(item: Evidence) -> dict:
    return {
        "id": item.id,
        "section": item.section,
        "page": item.page,
        "paragraph": item.paragraph,
        "quote": item.quote,
    }


def _clarification_brief(item: Clarification) -> dict:
    kind = item.kind or "general"
    return {
        "id": item.id,
        "question": item.question,
        "reason": item.reason,
        "reason_text": requirement_service.clarification_reason_text(item.reason, kind),
        "kind": kind,
        "status": item.status,
    }


_ANALYSIS_LOCK = threading.Lock()


def _start_analysis_thread(job_id: int, document_id: int, retry_chunk_indexes: list[int] | None) -> None:
    thread = threading.Thread(
        target=requirement_service.run_analysis_job,
        args=(job_id, document_id, retry_chunk_indexes),
        daemon=True,
    )
    requirement_service.register_analysis_thread(job_id, thread)
    thread.start()


def _resume_job(db: Session, job: AiJob) -> AiJob:
    job.status = "running"
    job.error = ""
    job.finished_at = None
    job.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(job)
    return job


def _resume_version_conflict(db: Session, job: AiJob, document_id: int) -> bool:
    """待恢复任务的检查点若来自非当前最新文档版本，则不能复用（否则旧内容混入新版分析）。"""
    latest = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    if latest is None:
        return False
    used = {
        version_id
        for (version_id,) in db.query(AnalysisChunkCheckpoint.document_version_id)
        .filter(AnalysisChunkCheckpoint.job_id == job.id)
        .all()
        if version_id is not None
    }
    return bool(used) and used != {latest.id}


@router.get("/documents/{document_id}/analyze/preview")
def preview_analysis(document_id: int, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    return requirement_service.preview_document(db, document)


def _latest_failed_chunks(db: Session, document_id: int) -> list[int]:
    job = (
        db.query(AiJob)
        .filter(AiJob.type == "requirement_analysis", AiJob.status == "partial_succeeded")
        .order_by(AiJob.id.desc())
        .all()
    )
    for item in job:
        if (item.params or {}).get("document_id") != document_id:
            continue
        failed = (item.result or {}).get("failed_chunks") or []
        indexes = [entry.get("index") for entry in failed if isinstance(entry, dict) and entry.get("index") is not None]
        if indexes:
            return indexes
        break
    return []


@router.post("/documents/{document_id}/analyze")
def analyze_document(document_id: int, payload: AnalyzeIn, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    retry_chunk_indexes: list[int] | None = None
    if payload.retry_failed:
        retry_chunk_indexes = _latest_failed_chunks(db, document_id)
        if not retry_chunk_indexes:
            return {"job_id": None, "status": "nothing_to_retry", "stats": {}}
    if payload.dry_run or payload.wait:
        stats = requirement_service.analyze_document(
            db, document, dry_run=payload.dry_run, retry_chunk_indexes=retry_chunk_indexes
        )
        return {"job_id": stats.get("job_id"), "status": "done", "stats": stats}
    if (document.doc_type or "") == "openapi":
        return {"job_id": None, "status": "skipped", "stats": {"errors": ["OpenAPI 文档不参与需求分析"]}}

    with _ANALYSIS_LOCK:
        running = _latest_running_analysis(db, document_id)
        if payload.restart and running is not None:
            running.status = "failed"
            running.error = "已放弃并重新分析"
            running.finished_at = datetime.utcnow()
            db.commit()
            running = None

        target = None
        if payload.resume:
            if running is not None and not _job_is_stalled(running):
                return {"job_id": running.id, "status": "running", "stats": {}}
            target = _latest_resumable_analysis(db, document_id)
        elif running is not None and _job_is_stalled(running):
            target = running
        elif running is not None:
            return {"job_id": running.id, "status": "running", "stats": {}}

        if target is not None:
            if _resume_version_conflict(db, target, document_id):
                target.status = "failed"
                target.error = "文档已更新版本，检查点失效，请重新分析"
                target.finished_at = datetime.utcnow()
                db.commit()
                return {"job_id": None, "status": "document_changed", "stats": {}}
            _resume_job(db, target)
            _start_analysis_thread(target.id, document_id, retry_chunk_indexes)
            return {"job_id": target.id, "status": "resumed", "stats": {}}

        job = AiJob(
            type="requirement_analysis",
            status="running",
            params={"document_id": document_id, "retry_chunk_indexes": retry_chunk_indexes},
            prompt_version=get_prompt_version(),
            updated_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        _start_analysis_thread(job.id, document_id, retry_chunk_indexes)
        return {"job_id": job.id, "status": "running", "stats": {}}


@router.get("/documents/{document_id}/analyze/status")
def analyze_status(document_id: int, db: Session = Depends(get_db)):
    _document_or_404(db, document_id)
    jobs = (
        db.query(AiJob)
        .filter(AiJob.type == "requirement_analysis")
        .order_by(AiJob.id.desc())
        .all()
    )
    latest = None
    for item in jobs:
        if (item.params or {}).get("document_id") == document_id:
            latest = item
            break
    if latest is None:
        return {"job": None, "is_stalled": False, "checkpoints": {"total": 0, "succeeded": 0, "failed": 0}}
    rows = db.query(AnalysisChunkCheckpoint).filter(AnalysisChunkCheckpoint.job_id == latest.id).all()
    return {
        "job": _job_brief(latest),
        "is_stalled": _job_is_stalled(latest),
        "checkpoints": {
            "total": len(rows),
            "succeeded": sum(1 for row in rows if row.status == "succeeded"),
            "failed": sum(1 for row in rows if row.status == "failed"),
        },
    }


@router.get("/sample-reviews")
def sample_reviews(
    target_type: str,
    count: int = 5,
    status: str = "approved",
    project_id: int | None = None,
    db: Session = Depends(get_db),
):
    """随机抽验：从指定类型、指定审核状态的资产里随机抽取若干条供人工复核。"""
    if target_type not in ("requirement", "testpoint", "testcase"):
        raise HTTPException(status_code=400, detail="target_type 仅支持 requirement/testpoint/testcase")
    count = min(max(int(count or 1), 1), 20)
    if target_type == "requirement":
        if status not in REQUIREMENT_STATUSES:
            raise HTTPException(status_code=400, detail=f"status 仅支持：{sorted(REQUIREMENT_STATUSES)}")
        query = db.query(Requirement).filter(Requirement.deleted_at.is_(None), Requirement.review_status == status)
        if project_id:
            query = query.filter(Requirement.project_id == project_id)
        rows = query.order_by(func.random()).limit(count).all()
        items = [
            {
                "id": row.id,
                "title": row.title,
                "module_name": row.module_name,
                "priority": row.priority,
                "reasoning_type": row.reasoning_type,
                "review_status": row.review_status,
            }
            for row in rows
        ]
    elif target_type == "testpoint":
        if status not in REVIEW_STATUSES:
            raise HTTPException(status_code=400, detail=f"status 仅支持：{sorted(REVIEW_STATUSES)}")
        query = db.query(TestPoint).filter(TestPoint.deleted_at.is_(None), TestPoint.review_status == status)
        if project_id:
            query = query.filter(TestPoint.project_id == project_id)
        rows = query.order_by(func.random()).limit(count).all()
        items = [
            {
                "id": row.id,
                "title": row.title,
                "priority": row.priority,
                "source": row.source,
                "reasoning_type": row.reasoning_type,
                "review_status": row.review_status,
            }
            for row in rows
        ]
    else:
        if status not in CASE_STATUSES:
            raise HTTPException(status_code=400, detail=f"status 仅支持：{sorted(CASE_STATUSES)}")
        query = db.query(TestCase).filter(TestCase.deleted_at.is_(None), TestCase.status == status)
        if project_id:
            query = query.filter(TestCase.project_id == project_id)
        rows = query.order_by(func.random()).limit(count).all()
        items = [
            {
                "id": row.id,
                "name": row.name,
                "level": row.level,
                "case_type": row.case_type,
                "reasoning_type": row.reasoning_type,
                "status": row.status,
            }
            for row in rows
        ]
    return {"items": items, "count": len(items)}


@router.get("/requirements")
def list_requirements(
    project_id: int | None = None,
    document_id: int | None = None,
    review_status: str | None = None,
    reasoning_type: str | None = None,
    stale: bool | None = None,
    ids: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    if reasoning_type is not None and reasoning_type not in ("explicit", "inferred", "unknown"):
        raise HTTPException(status_code=400, detail="reasoning_type 仅支持 explicit/inferred/unknown")
    id_list: list[int] | None = None
    if ids:
        try:
            id_list = [int(part) for part in ids.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="ids 格式错误，应为逗号分隔的整数")
    items, total = requirement_service.list_requirements(
        db,
        project_id=project_id,
        document_id=document_id,
        review_status=review_status,
        reasoning_type=reasoning_type,
        stale=stale,
        ids=id_list,
        page=page,
        size=size,
    )
    links = _requirement_links(db, items)
    payload = []
    for item in items:
        brief = _requirement_brief(item)
        brief.update(links.get(item.id, {}))
        payload.append(brief)
    return {"items": payload, "total": total, "page": page, "size": size}


@router.post("/requirements/bulk-delete")
def bulk_delete_requirements(payload: BulkDelete, db: Session = Depends(get_db)):
    return requirement_service.bulk_delete(db, payload.ids, confirm=payload.confirm)


@router.post("/requirements/{requirement_id}/merge")
def merge_requirement_endpoint(requirement_id: int, payload: MergeIn, db: Session = Depends(get_db)):
    return requirement_service.merge_requirement(db, requirement_id, payload.target_id)


@router.post("/requirements/{requirement_id}/resplit")
def resplit_requirement_endpoint(requirement_id: int, payload: ResplitIn, wait: bool = False, db: Session = Depends(get_db)):
    """单条需求按需细拆（替代原「拆得太粗 → 文档级重新分析」反馈）：

    - dry_run=true（默认）：同步返回候选子需求预览，不落库；
    - dry_run=false：默认异步 job（wait=false 返回 job_id 轮询 `GET /jobs/{id}`）；
      wait=true 保留同步契约（脚本/测试用）。锁定/人工确认的需求拒绝拆分（人工资产保护）。
    """
    if payload.dry_run or wait:
        return requirement_service.resplit_requirement(
            db, requirement_id, dry_run=payload.dry_run, note=payload.note, reopen=payload.reopen
        )
    _ensure_job_capacity(db)
    job, created = job_governance.create_job(
        db,
        job_type="requirement_resplit",
        params={"requirement_id": requirement_id, "note": payload.note or "", "reopen": payload.reopen},
        resource_type="requirement",
        resource_id=requirement_id,
        input_fingerprint=f"req:{requirement_id}",
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "type": "requirement_resplit", "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "type": "requirement_resplit"}


@router.post("/requirements/{requirement_id}/review")
def review_requirement_endpoint(requirement_id: int, wait: bool = False, db: Session = Depends(get_db)):
    """D3：需求 AI 评审（单次 LLM 可达 1~2 分钟）。

    加固批次：默认异步（wait=false）——返回 job_id，前端轮询 `GET /jobs/{id}`，
    不再占用同步请求 300s（点击即响应）；`wait=true` 保留同步契约。
    """
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="requirement not found")
    if wait:
        return requirement_service.review_requirement(db, requirement_id)
    _ensure_job_capacity(db)
    params = {"requirement_id": requirement_id}
    job, created = job_governance.create_job(
        db,
        job_type="requirement_review",
        params=params,
        resource_type="requirement",
        resource_id=requirement_id,
        input_fingerprint=f"req:{requirement_id}",
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "type": "requirement_review", "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "type": "requirement_review"}


@router.post("/documents/{document_id}/ambiguity-review")
def review_document_ambiguity_endpoint(document_id: int, wait: bool = False, db: Session = Depends(get_db)):
    """DEF-004：文档级歧义/冲突评审（确定性规则 + 分块并发 LLM），产出 kind 化 Clarification。

    默认异步（wait=false）：立即返回 job_id，用 `GET /api/jobs/{id}` 轮询进度与结果。
    长文档（759 条需求 → 7 块、串行实测约 6 分钟）同步调用必然超过前端 120s 超时，
    故默认改为后台任务；`wait=true` 保留原同步行为（脚本/测试用）。
    同一文档已有运行中的评审任务时复用该 job，避免重复计费。
    """
    document = _document_or_404(db, document_id)
    if wait:
        return ambiguity_detector.review_document_ambiguities(db, document)
    running = (
        db.query(AiJob)
        .filter(AiJob.type == "ambiguity_review", AiJob.status == "running")
        .order_by(AiJob.id.desc())
        .all()
    )
    for existing in running:
        if (existing.params or {}).get("document_id") != document.id:
            continue
        if not _job_is_stalled(existing):
            return {"job_id": existing.id, "status": "running", "type": "ambiguity_review", "reused": True}
    _ensure_job_capacity(db)
    # 幂等键 = 文档内容指纹：并发重复点击复用同一任务；内容未变时已完成任务不阻塞再次评审（部分索引只覆盖 running）
    job, created = job_governance.create_job(
        db,
        job_type="ambiguity_review",
        params={"document_id": document.id},
        resource_type="document",
        resource_id=document.id,
        input_fingerprint=document.content_hash or f"doc:{document.id}",
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "type": "ambiguity_review", "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "type": "ambiguity_review"}


@router.post("/documents/{document_id}/consistency-review")
def consistency_review_endpoint(document_id: int, wait: bool = False, use_llm: bool = True, db: Session = Depends(get_db)):
    """v1.2 阶段 2：需求一致性分析（Fact 抽取→候选召回→LLM 精审→归并→Clarification）。

    全部需求进入候选发现（无 400 上限）；覆盖口径区分「无候选/待精审/精审完成/失败」。
    默认异步：返回 job_id，用 `GET /api/jobs/{id}` 轮询（stage/stage_label/coverage）；
    `wait=true` 同步返回完整结果。旧 `/ambiguity-review` 保留兼容（同一 Clarification 幂等去重，不重复）。
    """
    document = _document_or_404(db, document_id)
    if wait:
        return consistency_service.run_consistency(db, document, use_llm=use_llm)
    _ensure_job_capacity(db)
    params = {"document_id": document.id, "use_llm": use_llm}
    job, created = job_governance.create_job(
        db,
        job_type="consistency_review",
        params=params,
        resource_type="document",
        resource_id=document.id,
        input_fingerprint=f"{(document.content_hash or f'doc:{document.id}')}:consistency",
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "type": "consistency_review", "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "type": "consistency_review"}


@router.get("/requirements/{requirement_id}")
def get_requirement(requirement_id: int, db: Session = Depends(get_db)):
    data = requirement_service.get_requirement(db, requirement_id)
    if data is None:
        raise HTTPException(status_code=404, detail="requirement not found")
    requirement = data["requirement"]
    return {
        "requirement": {
            **_requirement_with_links(db, requirement),
            "split_into": _requirement_split_children(db, requirement),
        },
        # docs/plans/17 体验优化 C：规则 brief 携带规则级证据（业务规则表证据列）
        "rules": [
            {**_rule_brief(item), "evidence": [_evidence_brief(row) for row in data["rule_evidence"].get(item.id, [])]}
            for item in data["rules"]
        ],
        "evidence": [_evidence_brief(item) for item in data["evidence"]],
        "clarifications": [_clarification_brief(item) for item in data["clarifications"]],
    }


@router.patch("/requirements/{requirement_id}")
def update_requirement(requirement_id: int, payload: RequirementPatch, db: Session = Depends(get_db)):
    _ensure_allowed(payload.review_status, REQUIREMENT_STATUSES, "review_status")
    _ensure_allowed(payload.priority, PRIORITY_LEVELS, "priority")
    requirement = requirement_service.update_requirement(
        db, requirement_id, payload.model_dump(exclude_unset=True), reviewer=payload.reviewer
    )
    if requirement is None:
        raise HTTPException(status_code=404, detail="requirement not found")
    return _requirement_brief(requirement)


@router.delete("/requirements/{requirement_id}")
def delete_requirement(requirement_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    return requirement_service.delete_requirement(db, requirement_id, confirm=confirm)


@router.post("/requirements/bulk-review")
def bulk_review_requirements(payload: BulkReview, db: Session = Depends(get_db)):
    try:
        return requirement_service.bulk_review(
            db,
            payload.ids,
            payload.action,
            reason=payload.reason,
            reviewer=payload.reviewer,
            dry_run=payload.dry_run,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ============================================================ B2 单条复核 / 恢复 / 冲突确认

def _stale_state(obj) -> dict:
    stale_at = getattr(obj, "stale_at", None)
    return {
        "stale": bool(getattr(obj, "stale", None)),
        "stale_reason": getattr(obj, "stale_reason", None),
        "stale_at": stale_at.isoformat() if stale_at else None,
    }


def _upstream_chain_for_point(db: Session, point: TestPoint) -> list:
    if point.requirement_id is None:
        return [None]  # 接口测试点无需求上游：链断裂 → 无法追溯
    return [db.get(Requirement, point.requirement_id)]


def _upstream_chain_for_case(db: Session, case: TestCase) -> list:
    if case.test_point_id is None:
        return [None]
    point = db.get(TestPoint, case.test_point_id)
    chain = [point]
    if point is not None and point.requirement_id is not None:
        chain.append(db.get(Requirement, point.requirement_id))
    return chain


def _chain_class(nodes: list) -> str:
    """B6 上游链分类：按优先级返回第一个非 allowed 分类（deleted/链断 > manual > unresolved > conflict）。"""
    for node in nodes:
        cls = review_guard.upstream_classify(node)
        if cls != review_guard.UPSTREAM_ALLOWED:
            return cls
    return review_guard.UPSTREAM_ALLOWED


def _manual_review(db: Session, obj, *, asset_type: str, target_key: str, status_attr: str, action: str, reason: str, reviewer: str, brief_fn) -> dict:
    review_guard.ensure_not_stale(obj, asset_type=asset_type)
    before = brief_fn(obj)
    setattr(obj, status_attr, "approved" if action == "approve" else "rejected")
    if action == "approve":
        obj.locked = True
    record_review(
        db,
        target_type=target_key,
        target_id=obj.id,
        action=action,
        before=before,
        after=brief_fn(obj),
        reviewer=reviewer,
        reason=reason,
    )
    db.commit()
    return brief_fn(obj)


@router.post("/requirements/{requirement_id}/manual-review")
def manual_review_requirement(requirement_id: int, payload: ManualReviewIn, db: Session = Depends(get_db)):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="requirement not found")
    try:
        return _manual_review(
            db, requirement, asset_type="需求", target_key="requirement", status_attr="review_status",
            action=payload.action, reason=payload.reason, reviewer=payload.reviewer,
            brief_fn=_requirement_brief,
        )
    except review_guard.ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/testpoints/{point_id}/manual-review")
def manual_review_point(point_id: int, payload: ManualReviewIn, db: Session = Depends(get_db)):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    try:
        return _manual_review(
            db, point, asset_type="测试点", target_key="test_point", status_attr="review_status",
            action=payload.action, reason=payload.reason, reviewer=payload.reviewer,
            brief_fn=_point_brief,
        )
    except review_guard.ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/testcases/{case_id}/manual-review")
def manual_review_case(case_id: int, payload: ManualReviewIn, db: Session = Depends(get_db)):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    try:
        return _manual_review(
            db, case, asset_type="用例", target_key="test_case", status_attr="status",
            action=payload.action, reason=payload.reason, reviewer=payload.reviewer,
            brief_fn=_case_brief,
        )
    except review_guard.ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _restore_single(db: Session, obj, *, asset_type: str, target_key: str, upstream_class: str, payload: RestoreIn, brief_fn) -> dict:
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="恢复需 confirm=true")
    if not payload.reason.strip():
        raise HTTPException(status_code=400, detail="恢复需填写 reason（人工核实说明）")
    allowed, skip = review_guard.restore_eligibility(obj, upstream_class=upstream_class, allow_protected=True)
    if not allowed:
        raise HTTPException(status_code=409, detail=skip)
    before = _stale_state(obj)
    review_guard.apply_restore(obj)
    record_review(
        db, target_type=target_key, target_id=obj.id, action="restore",
        before=before, after=_stale_state(obj), reviewer=payload.reviewer, reason=payload.reason,
    )
    db.commit()
    return {"restored": True, "id": obj.id, "asset_type": asset_type}


@router.post("/requirements/{requirement_id}/restore")
def restore_requirement(requirement_id: int, payload: RestoreIn, db: Session = Depends(get_db)):
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="requirement not found")
    return _restore_single(
        db, requirement, asset_type="requirement", target_key="requirement",
        upstream_class=review_guard.UPSTREAM_ALLOWED, payload=payload, brief_fn=_requirement_brief,
    )


@router.post("/testpoints/{point_id}/restore")
def restore_point(point_id: int, payload: RestoreIn, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    upstream = review_guard.UPSTREAM_ALLOWED
    if point.stale_reason == STALE_REASON_UPSTREAM:
        upstream = _chain_class(_upstream_chain_for_point(db, point))
    return _restore_single(
        db, point, asset_type="test_point", target_key="test_point",
        upstream_class=upstream, payload=payload, brief_fn=_point_brief,
    )


@router.post("/testcases/{case_id}/restore")
def restore_case(case_id: int, payload: RestoreIn, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    upstream = review_guard.UPSTREAM_ALLOWED
    if case.stale_reason == STALE_REASON_UPSTREAM:
        upstream = _chain_class(_upstream_chain_for_case(db, case))
    return _restore_single(
        db, case, asset_type="test_case", target_key="test_case",
        upstream_class=upstream, payload=payload, brief_fn=_case_brief,
    )


def _bulk_restore(db: Session, items: list, *, asset_type: str, target_key: str, chain_fn, payload: BulkRestoreIn, batch_id: str) -> dict:
    unique_ids = list(dict.fromkeys(payload.ids))
    skipped = {
        "skipped_not_stale": 0, "skipped_manual": 0, "skipped_protected": 0,
        "skipped_unverified": 0, "skipped_unresolved_upstream": 0,
        "skipped_manual_upstream": 0, "skipped_conflict_upstream": 0,
    }
    not_found = 0
    restored = 0
    restored_ids = []
    found = {item.id: item for item in items}
    for asset_id in unique_ids:
        obj = found.get(asset_id)
        if obj is None or getattr(obj, "deleted_at", None) is not None:
            not_found += 1
            continue
        upstream_class = review_guard.UPSTREAM_ALLOWED
        if getattr(obj, "stale_reason", None) == STALE_REASON_UPSTREAM:
            upstream_class = _chain_class(chain_fn(db, obj))
        allowed, skip = review_guard.restore_eligibility(obj, upstream_class=upstream_class, allow_protected=False)
        if payload.dry_run:
            if allowed:
                restored += 1
            elif skip in skipped:
                skipped[skip] += 1
            else:
                not_found += 1
            continue
        if not allowed:
            if skip in skipped:
                skipped[skip] += 1
            continue
        before = _stale_state(obj)
        review_guard.apply_restore(obj)
        record_review(
            db, target_type=target_key, target_id=obj.id, action="batch_restore",
            before=before, after={**_stale_state(obj), "batch_id": batch_id},
            reviewer=payload.reviewer, reason=payload.reason,
        )
        restored += 1
        restored_ids.append(obj.id)
    if not payload.dry_run:
        db.commit()
    return {
        "restored": restored,
        "affected": restored,
        "ids": restored_ids,
        "requested": len(payload.ids),
        "unique": len(unique_ids),
        "not_found": not_found,
        "dry_run": payload.dry_run,
        "batch_id": batch_id,
        **skipped,
    }


@router.post("/requirements/bulk-restore")
def bulk_restore_requirements(payload: BulkRestoreIn, db: Session = Depends(get_db)):
    if len(payload.ids) > 200:
        raise HTTPException(status_code=400, detail="ids 超过上限 200")
    if not payload.dry_run and (not payload.confirm or not payload.reason.strip()):
        raise HTTPException(status_code=400, detail="正式恢复需 confirm=true 且 reason 非空")
    requirements = db.query(Requirement).filter(Requirement.id.in_(payload.ids)).all()
    return _bulk_restore(
        db, requirements, asset_type="requirement", target_key="requirement",
        chain_fn=lambda db, obj: [], payload=payload, batch_id=uuid.uuid4().hex,
    )


@router.post("/testpoints/bulk-restore")
def bulk_restore_points(payload: BulkRestoreIn, db: Session = Depends(get_db)):
    if len(payload.ids) > 200:
        raise HTTPException(status_code=400, detail="ids 超过上限 200")
    if not payload.dry_run and (not payload.confirm or not payload.reason.strip()):
        raise HTTPException(status_code=400, detail="正式恢复需 confirm=true 且 reason 非空")
    points = db.query(TestPoint).filter(TestPoint.id.in_(payload.ids)).all()
    return _bulk_restore(
        db, points, asset_type="test_point", target_key="test_point",
        chain_fn=_upstream_chain_for_point, payload=payload, batch_id=uuid.uuid4().hex,
    )


@router.post("/testcases/bulk-restore")
def bulk_restore_cases(payload: BulkRestoreIn, db: Session = Depends(get_db)):
    if len(payload.ids) > 200:
        raise HTTPException(status_code=400, detail="ids 超过上限 200")
    if not payload.dry_run and (not payload.confirm or not payload.reason.strip()):
        raise HTTPException(status_code=400, detail="正式恢复需 confirm=true 且 reason 非空")
    cases = db.query(TestCase).filter(TestCase.id.in_(payload.ids)).all()
    return _bulk_restore(
        db, cases, asset_type="test_case", target_key="test_case",
        chain_fn=_upstream_chain_for_case, payload=payload, batch_id=uuid.uuid4().hex,
    )


def _conflict_ack(db: Session, obj, *, asset_type: str, target_key: str, payload: ConflictAckIn) -> dict:
    if not payload.confirm:
        raise HTTPException(status_code=400, detail="确认冲突需 confirm=true")
    conflicts = get_conflicts(obj) or []
    if not conflicts:
        raise HTTPException(status_code=409, detail="无冲突可确认")
    target = None
    if payload.conflict_id:
        target = next((c for c in conflicts if c.get("id") == payload.conflict_id), None)
    elif payload.source_type and payload.source_id:
        target = next(
            (c for c in conflicts if c.get("source_type") == payload.source_type and c.get("source_id") == payload.source_id),
            None,
        )
    else:
        raise HTTPException(status_code=400, detail="需提供 conflict_id 或 (source_type, source_id)")
    if target is None:
        raise HTTPException(status_code=409, detail="未找到指定冲突")
    if target.get("acked"):
        raise HTTPException(status_code=409, detail="冲突已确认（幂等：无操作）")
    before_has_unresolved = has_unresolved(conflicts)
    new_conflicts = ack_conflict(conflicts, target["id"])
    set_conflicts(obj, new_conflicts)
    record_review(
        db, target_type=target_key, target_id=obj.id, action="conflict_acked",
        before={"conflicts": conflicts}, after={"conflicts": new_conflicts},
        reviewer=payload.reviewer, reason=payload.reason,
    )
    cleared = before_has_unresolved and not has_unresolved(new_conflicts)
    if cleared:
        record_review(
            db, target_type=target_key, target_id=obj.id, action="conflict_cleared",
            before={"conflicts": new_conflicts}, after={}, reviewer=payload.reviewer, reason="全部冲突已确认",
        )
    db.commit()
    return {"acked": True, "conflict_id": target["id"], "cleared": cleared}


@router.post("/requirements/{requirement_id}/conflict-ack")
def conflict_ack_requirement(requirement_id: int, payload: ConflictAckIn, db: Session = Depends(get_db)):
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="requirement not found")
    return _conflict_ack(db, requirement, asset_type="requirement", target_key="requirement", payload=payload)


@router.post("/testpoints/{point_id}/conflict-ack")
def conflict_ack_point(point_id: int, payload: ConflictAckIn, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    return _conflict_ack(db, point, asset_type="test_point", target_key="test_point", payload=payload)


@router.post("/testcases/{case_id}/conflict-ack")
def conflict_ack_case(case_id: int, payload: ConflictAckIn, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    return _conflict_ack(db, case, asset_type="test_case", target_key="test_case", payload=payload)


@router.get("/requirements/{requirement_id}/evidence")
def list_requirement_evidence(requirement_id: int, db: Session = Depends(get_db)):
    return [_evidence_brief(item) for item in requirement_service.list_evidence(db, requirement_id)]


@router.get("/requirements/{requirement_id}/clarifications")
def list_requirement_clarifications(requirement_id: int, db: Session = Depends(get_db)):
    return [_clarification_brief(item) for item in requirement_service.list_clarifications(db, requirement_id)]


@router.get("/clarifications/summary")
def clarification_summary(project_id: int | None = None, db: Session = Depends(get_db)):
    """待处理质疑点/澄清汇总（工作台待办用）。"""
    query = (
        db.query(Clarification)
        .outerjoin(Requirement, Requirement.id == Clarification.requirement_id)
        .filter(
            Clarification.kind.in_(["inconsistency", "ambiguity", "infeasible", "incomplete", "duplicate"]),
            or_(Clarification.status.is_(None), ~Clarification.status.in_(["resolved", "closed"])),
            # 已删除需求的澄清不再计入待办（幽灵待办）
            or_(Clarification.requirement_id.is_(None), Requirement.deleted_at.is_(None)),
        )
    )
    if project_id is not None:
        query = query.filter(Requirement.project_id == project_id)
    rows = query.all()
    return {
        "pending": len(rows),
        "by_kind": dict(Counter(item.kind or "general" for item in rows)),
    }


@router.patch("/clarifications/{clarification_id}")
def update_clarification(clarification_id: int, payload: ClarificationPatch, db: Session = Depends(get_db)):
    _ensure_allowed(payload.status, CLARIFICATION_STATUSES, "status")
    item = requirement_service.update_clarification(db, clarification_id, payload.status)
    if item is None:
        raise HTTPException(status_code=404, detail="clarification not found")
    return _clarification_brief(item)


class GenCasesForPoints(BaseModel):
    test_point_ids: list[int]
    use_llm: bool = True
    dry_run: bool = False
    wait: bool = False


class ExportExcelIn(BaseModel):
    project_id: int | None = None
    statuses: list[str] = ["approved"]
    case_type: str = "functional"
    # docs/plans/24 B4：跟随列表筛选（需求/测试点）共同作用于导出与失效跳过统计
    requirement_id: int | None = None
    test_point_id: int | None = None


def _testpoint_brief(point: TestPoint) -> dict:
    return {
        "id": point.id,
        "api_spec_id": point.api_spec_id,
        "project_id": point.project_id,
        "requirement_id": point.requirement_id,
        "module_name": point.module_name,
        "title": point.title,
        "description": point.description,
        "source": point.source,
        "category": point.category,
        "priority": point.priority,
        "expected_behavior": point.expected_behavior,
        "preconditions": point.preconditions,
        "review_status": point.review_status,
        "review_reason": point.review_reason or "",
        "reasoning_type": point.reasoning_type or "",
        "locked": bool(point.locked),
        "manual_edited": bool(point.manual_edited),
        "stale": bool(point.stale),
        "stale_reason": point.stale_reason,
        "stale_at": point.stale_at,
        "version": point.version,
    }


def _testcase_brief(case: TestCase) -> dict:
    return {
        "id": case.id,
        "test_point_id": case.test_point_id,
        "project_id": case.project_id,
        "requirement_id": case.requirement_id,
        "module_name": case.module_name,
        "name": case.name,
        "case_type": case.case_type,
        "level": case.level,
        "status": case.status,
        "preconditions": case.preconditions,
        "steps": case.steps,
        "test_data": case.test_data,
        "expected_result": case.expected_result,
        "request": case.request,
        "assertions": case.assertions,
        "review_reason": case.review_reason,
        "locked": bool(case.locked),
        "manual_edited": bool(case.manual_edited),
        "stale": bool(case.stale),
        "stale_reason": case.stale_reason,
        "stale_at": case.stale_at,
        "version": case.version,
        "rule_refs": case.rule_refs or [],
        "scenario_type": case.scenario_type or "",
        "quality_issues": case.quality_issues or [],
        "reasoning_type": case.reasoning_type or "",
        "evidence": case.evidence or [],
    }


def _run_generation_job(db: Session, job_type: str, params: dict, fn):
    job = AiJob(type=job_type, status="running", params=params, prompt_version=get_prompt_version())
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        stats = fn()
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=f"{job_type} failed: {exc}") from exc

    functional_casegen.finalize_generation_job(job, stats)
    db.commit()
    return {"job_id": job.id, "stats": stats}


@router.get("/testpoints")
def list_testpoints(
    project_id: int | None = None,
    requirement_id: int | None = None,
    requirement_ids: str | None = None,
    review_status: str | None = None,
    stale: bool | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    query = db.query(TestPoint).filter(TestPoint.deleted_at.is_(None))
    if project_id:
        query = query.filter(TestPoint.project_id == project_id)
    if requirement_id:
        query = query.filter(TestPoint.requirement_id == requirement_id)
    if requirement_ids:
        try:
            rid_list = [int(part) for part in requirement_ids.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="requirement_ids 格式错误，应为逗号分隔的整数")
        if rid_list:
            query = query.filter(TestPoint.requirement_id.in_(rid_list))
    if review_status:
        query = query.filter(TestPoint.review_status == review_status)
    if stale is not None:
        query = query.filter(TestPoint.stale == stale)
    total = query.count()
    status_rank = case(
        (TestPoint.review_status == "needs_review", 0),
        (TestPoint.review_status == "draft", 1),
        (TestPoint.review_status == "generated", 1),
        (TestPoint.review_status == "approved", 2),
        else_=3,
    )
    reasoning_rank = case(
        (TestPoint.reasoning_type == "unknown", 0),
        (TestPoint.reasoning_type == "inferred", 1),
        (TestPoint.reasoning_type == "explicit", 2),
        else_=3,
    )
    items = (
        query.order_by(status_rank, reasoning_rank, TestPoint.priority.asc(), TestPoint.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return {"items": [_testpoint_brief(item) for item in items], "total": total, "page": page, "size": size}




@router.post("/testpoints/generate-cases")
def generate_functional_cases(payload: GenCasesForPoints, db: Session = Depends(get_db)):
    if payload.dry_run:
        stats = functional_casegen.generate_cases_for_points(db, payload.test_point_ids, dry_run=True)
        return {"job_id": None, "stats": stats}
    if payload.wait:
        return _run_generation_job(
            db,
            "functional_case",
            {"test_point_ids": payload.test_point_ids},
            lambda: functional_casegen.generate_cases_for_points(db, payload.test_point_ids),
        )
    _ensure_job_capacity(db)
    params = {"test_point_ids": payload.test_point_ids}
    job, created = job_governance.create_job(
        db,
        job_type="functional_case",
        params=params,
        resource_type="testpoint",
        input_fingerprint=_job_fingerprint(json.dumps(sorted(payload.test_point_ids))),
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "stats": {}}

@router.post("/testpoints/bulk-delete")
def bulk_delete_testpoints(payload: BulkDelete, db: Session = Depends(get_db)):
    points = db.query(TestPoint).filter(TestPoint.id.in_(payload.ids), TestPoint.deleted_at.is_(None)).all()
    now = datetime.utcnow()
    affected = {"testpoints_removed": 0, "cases_removed": 0}
    for point in points:
        removed = (
            _soft_delete_point(db, point, now)
            if payload.confirm
            else db.query(TestCase)
            .filter(TestCase.test_point_id == point.id, TestCase.deleted_at.is_(None))
            .count()
        )
        affected["testpoints_removed"] += 1
        affected["cases_removed"] += removed
    if payload.confirm:
        db.commit()
        return {"deleted": True, "affected": affected}
    return {"requires_confirm": True, "affected": affected}

@router.get("/testpoints/{point_id}")
def get_testpoint(point_id: int, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    brief = _testpoint_brief(point)
    brief.update(
        {
            "sources": point.sources or [],
            "rule_refs": point.rule_refs or [],
            "evidence": point.evidence or [],
            "reasoning_type": point.reasoning_type or "",
            "requirement_title": "",
        }
    )
    if point.requirement_id:
        requirement = db.get(Requirement, point.requirement_id)
        if requirement is not None:
            brief["requirement_title"] = requirement.title
    return brief


class GenerateReqPointsIn(BaseModel):
    dry_run: bool = False
    wait: bool = True


@router.post("/requirements/{requirement_id}/testpoints/generate")
def generate_requirement_testpoints(requirement_id: int, payload: GenerateReqPointsIn, db: Session = Depends(get_db)):
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="requirement not found")
    if requirement.stale:
        # 失效需求（已被合并/上游规则失效）不再产出测试点，明确告知去哪儿改
        target = (requirement.meta or {}).get("superseded_by")
        detail = "该需求已失效（上游规则变更或已被合并），不能再生成测试点"
        if target:
            detail += f"；请改用需求 #{target}"
        raise HTTPException(status_code=409, detail=detail)
    if requirement.review_status == "needs_review":
        raise HTTPException(status_code=400, detail="需求待复核，请先确认（通过/驳回）后再生成测试点")
    if payload.dry_run:
        stats = requirement_rules.regenerate_for_requirement(db, requirement_id, dry_run=True)
        return {"job_id": None, "stats": stats}
    if payload.wait:
        return _run_generation_job(
            db,
            "requirement_testpoint",
            {"requirement_id": requirement_id},
            lambda: requirement_rules.regenerate_for_requirement(db, requirement_id),
        )
    _ensure_job_capacity(db)
    params = {"requirement_id": requirement_id}
    job, created = job_governance.create_job(
        db,
        job_type="requirement_testpoint",
        params=params,
        resource_type="requirement",
        resource_id=requirement_id,
        input_fingerprint=f"req:{requirement_id}",
        prompt_version=get_prompt_version(),
    )
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job)
    return {"job_id": job.id, "status": "running", "stats": {}}


@router.post("/requirements/{requirement_id}/testpoints/regenerate")
def regenerate_requirement_testpoints(requirement_id: int, payload: GenerateReqPointsIn, db: Session = Depends(get_db)):
    return generate_requirement_testpoints(requirement_id, payload, db)


class BulkGeneratePointsIn(BaseModel):
    requirement_ids: list[int] = []
    dry_run: bool = False
    wait: bool = True


BULK_GENERATE_LIMIT = 5


def _run_bulk_testpoint_generation(job_id: int, ids: list[int]) -> None:
    """后台线程执行批量需求测试点生成（每需求一次 LLM 调用，最长 5 个，不阻塞请求）。"""
    from app.core.db import SessionLocal

    db = SessionLocal()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        total = len(ids)
        results = []
        succeeded = failed = skipped = degraded = 0
        for index, rid in enumerate(ids):
            # v1.2 T1-4：协作式取消（逐需求边界检查）
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            requirement = db.get(Requirement, rid)
            if requirement is None or requirement.deleted_at is not None:
                results.append({"requirement_id": rid, "status": "not_found"})
                skipped += 1
                continue
            if requirement.stale:
                results.append({"requirement_id": rid, "status": "stale"})
                skipped += 1
                continue
            if requirement.review_status == "needs_review":
                results.append({"requirement_id": rid, "status": "needs_review"})
                skipped += 1
                continue
            try:
                stats = requirement_rules.regenerate_for_requirement(db, rid)
                # R1：批量任务同样区分降级——LLM 失败但模板点有产出=degraded；无产出=llm_failed
                produced = int(stats.get("inserted") or 0) + int(stats.get("updated") or 0)
                llm_status = (stats.get("llm") or {}).get("status")
                if llm_status in ("unavailable", "error"):
                    if produced == 0:
                        results.append({"requirement_id": rid, "status": "llm_failed", "stats": stats})
                        failed += 1
                    else:
                        results.append({"requirement_id": rid, "status": "degraded", "stats": stats})
                        degraded += 1
                else:
                    results.append({"requirement_id": rid, "status": "ok", "stats": stats})
                    succeeded += 1
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                results.append({"requirement_id": rid, "status": "error", "message": str(exc)[:300]})
                failed += 1
            done = index + 1
            job.heartbeat_at = datetime.utcnow()
            job.progress = max(0, min(99, int(done * 99 / max(1, total))))
            job.result = {
                "stage": "generating",
                "done": done,
                "total": total,
                "succeeded": succeeded,
                "failed": failed,
                "degraded": degraded,
                "skipped": skipped,
            }
            db.commit()

        if failed == 0 and degraded == 0:
            job.status = "succeeded"
        elif succeeded == 0 and degraded == 0:
            job.status = "failed"
            job.error = "全部需求生成失败"
        else:
            job.status = "partial_succeeded"
            job.error = f"部分需求 LLM 降级或失败（失败 {failed}、降级 {degraded}），请查看结果清单"
        job.progress = 100
        job.result = {
            "stage": "done",
            "results": results,
            "succeeded": succeeded,
            "failed": failed,
            "degraded": degraded,
            "skipped": skipped,
        }
        job.finished_at = datetime.utcnow()
        db.commit()
        # docs/plans/29 阶段 2：为每个成功需求自动跑测试点链硬检查（失败不影响主任务）
        try:
            from app.evaluation import service as evaluation_service

            for rid in ids:
                requirement = db.get(Requirement, rid)
                if requirement is not None:
                    evaluation_service.auto_evaluate_testpoint_chain(
                        db, project_id=requirement.project_id, requirement_id=rid, job_id=job_id
                    )
        except Exception:  # noqa: BLE001
            db.rollback()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if job is not None:
            job = db.get(AiJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = str(exc)[:500]
                job.finished_at = datetime.utcnow()
                db.commit()
    finally:
        job_governance.unregister_thread(job_id)
        db.close()


@router.post("/requirements/testpoints/generate-bulk")
def generate_requirement_testpoints_bulk(payload: BulkGeneratePointsIn, db: Session = Depends(get_db)):
    ids = list(dict.fromkeys(payload.requirement_ids or []))
    if not ids:
        raise HTTPException(status_code=400, detail="请至少选择一个需求")
    if len(ids) > BULK_GENERATE_LIMIT:
        raise HTTPException(
            status_code=400,
            detail=f"一次最多生成 {BULK_GENERATE_LIMIT} 个需求的测试点，请分批进行",
        )
    if payload.dry_run:
        results = []
        for rid in ids:
            try:
                stats = requirement_rules.regenerate_for_requirement(db, rid, dry_run=True)
                results.append({"requirement_id": rid, "status": "ok", "stats": stats})
            except Exception as exc:  # noqa: BLE001
                results.append({"requirement_id": rid, "status": "error", "message": str(exc)[:300]})
        db.rollback()
        return {"job_id": None, "results": results}

    _ensure_job_capacity(db)
    params = {"requirement_ids": ids}
    job, created = job_governance.create_job(
        db,
        job_type="requirement_testpoint_bulk",
        params=params,
        resource_type="requirement",
        input_fingerprint=_job_fingerprint(json.dumps(ids)),
        prompt_version=get_prompt_version(),
    )

    if not payload.wait:
        if created:
            _spawn_runner(job)
        return {"job_id": job.id, "status": "running", "results": [], "reused": not created}

    results = []
    succeeded = failed = skipped = 0
    for rid in ids:
        requirement = db.get(Requirement, rid)
        if requirement is None or requirement.deleted_at is not None:
            results.append({"requirement_id": rid, "status": "not_found"})
            skipped += 1
            continue
        if requirement.stale:
            results.append({"requirement_id": rid, "status": "stale"})
            skipped += 1
            continue
        if requirement.review_status == "needs_review":
            results.append({"requirement_id": rid, "status": "needs_review"})
            skipped += 1
            continue
        try:
            stats = requirement_rules.regenerate_for_requirement(db, rid)
            results.append({"requirement_id": rid, "status": "ok", "stats": stats})
            succeeded += 1
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            results.append({"requirement_id": rid, "status": "error", "message": str(exc)[:300]})
            failed += 1

    # docs/plans/29 阶段 2：同步批量路径同样自动跑测试点链硬检查（每次调用独立标记，不做幂等复用）
    try:
        from app.evaluation import service as evaluation_service

        sync_marker = -int(datetime.utcnow().timestamp() * 1000)
        for rid in ids:
            requirement = db.get(Requirement, rid)
            if requirement is not None:
                evaluation_service.auto_evaluate_testpoint_chain(
                    db, project_id=requirement.project_id, requirement_id=rid, job_id=sync_marker
                )
    except Exception:  # noqa: BLE001
        db.rollback()

    if failed == 0:
        job.status = "succeeded"
    elif succeeded == 0:
        job.status = "failed"
        job.error = "全部需求生成失败"
    else:
        job.status = "partial_succeeded"
    job.progress = 100
    job.result = {
        "results": results,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
    }
    job.finished_at = datetime.utcnow()
    db.commit()
    return {
        "job_id": job.id,
        "succeeded": succeeded,
        "failed": failed,
        "skipped": skipped,
        "results": results,
    }


def _soft_delete_point(db: Session, point: TestPoint, now: datetime) -> int:
    cases = db.query(TestCase).filter(TestCase.test_point_id == point.id, TestCase.deleted_at.is_(None)).all()
    point.deleted_at = now
    removed = 0
    for case in cases:
        case.deleted_at = now
        removed += 1
    return removed


@router.delete("/testpoints/{point_id}")
def delete_testpoint(point_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    cases = db.query(TestCase).filter(TestCase.test_point_id == point_id, TestCase.deleted_at.is_(None)).all()
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": {"cases": len(cases)}}
    removed = _soft_delete_point(db, point, datetime.utcnow())
    db.commit()
    return {"deleted": True, "affected": {"cases_removed": removed}}



@router.get("/testcases")
def list_testcases(
    project_id: int | None = None,
    test_point_id: int | None = None,
    requirement_id: int | None = None,
    case_type: str | None = None,
    status: str | None = None,
    stale: bool | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    query = db.query(TestCase).filter(TestCase.deleted_at.is_(None))
    if project_id:
        query = query.filter(TestCase.project_id == project_id)
    if test_point_id:
        query = query.filter(TestCase.test_point_id == test_point_id)
    if requirement_id:
        query = query.filter(TestCase.requirement_id == requirement_id)
    if case_type:
        query = query.filter(TestCase.case_type == case_type)
    if status:
        query = query.filter(TestCase.status == status)
    if stale is not None:
        query = query.filter(TestCase.stale == stale)
    total = query.count()
    status_rank = case(
        (TestCase.status == "needs_review", 0),
        (TestCase.status == "draft", 1),
        (TestCase.status == "generated", 1),
        (TestCase.status == "approved", 2),
        else_=3,
    )
    reasoning_rank = case(
        (TestCase.reasoning_type == "unknown", 0),
        (TestCase.reasoning_type == "inferred", 1),
        (TestCase.reasoning_type == "explicit", 2),
        else_=3,
    )
    items = (
        query.order_by(status_rank, reasoning_rank, TestCase.level.asc(), TestCase.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return {"items": [_testcase_brief(item) for item in items], "total": total, "page": page, "size": size}


@router.post("/testcases/bulk-delete")
def bulk_delete_testcases(payload: BulkDelete, db: Session = Depends(get_db)):
    cases = db.query(TestCase).filter(TestCase.id.in_(payload.ids), TestCase.deleted_at.is_(None)).all()
    if payload.confirm:
        now = datetime.utcnow()
        for case in cases:
            case.deleted_at = now
        db.commit()
        return {"deleted": True, "affected": {"cases_removed": len(cases)}}
    return {"requires_confirm": True, "affected": {"cases_removed": len(cases)}}


@router.get("/testcases/{case_id}")
def get_testcase(case_id: int, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    brief = _testcase_brief(case)
    brief["requirement_title"] = ""
    brief["testpoint_title"] = ""
    brief["requirement_document_name"] = ""
    if case.test_point_id:
        point = db.get(TestPoint, case.test_point_id)
        if point is not None:
            brief["testpoint_title"] = point.title
            if point.requirement_id:
                requirement = db.get(Requirement, point.requirement_id)
                if requirement is not None:
                    brief["requirement_title"] = requirement.title
    if case.requirement_id:
        requirement = db.get(Requirement, case.requirement_id)
        if requirement is not None:
            brief["requirement_title"] = requirement.title
    return brief


@router.delete("/testcases/{case_id}")
def delete_testcase(case_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    if not confirm:
        return {"deleted": False, "requires_confirm": True}
    case.deleted_at = datetime.utcnow()
    db.commit()
    return {"deleted": True}


@router.post("/testcases/export-excel")
def export_testcases_excel(payload: ExportExcelIn, db: Session = Depends(get_db)):
    """docs/plans/24 B4：导出范围确认 + 附件流下载。

    - 服务端生成安全文件名（固定导出目录 + 时间戳命名），不接受客户端任意路径；
    - 审核状态固定「已通过」（statuses 默认 approved，与范围确认文案一致）；
    - stale 用例始终不导出，跳过数经 X-Export-Skipped 响应头告知前端。
    """
    filename = f"testcases_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.xlsx"
    output = str(excel_export.server_export_path(filename))
    try:
        result = excel_export.export_cases_excel(
            db,
            project_id=payload.project_id,
            output=output,
            statuses=tuple(payload.statuses),
            case_type=payload.case_type,
            requirement_id=payload.requirement_id,
            test_point_id=payload.test_point_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(
        path=result["output"],
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "X-Export-Count": str(result["count"]),
            "X-Export-Skipped": str(result["skipped_stale"]),
        },
    )


class AIConfigIn(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    temperature: float | None = None
    embedding_model: str | None = None

    @field_validator("temperature")
    @classmethod
    def _temperature_bound(cls, value: float | None) -> float | None:
        if value is None:
            return None
        return min(max(float(value), 0.0), MAX_TEMPERATURE)


class PromptIn(BaseModel):
    name: str = ""
    task_type: str = ""
    version: str = "v1"
    content: str = ""
    is_active: bool = True


def _prompt_brief(row: PromptTemplate) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "task_type": row.task_type,
        "version": row.version,
        "content": row.content,
        "is_active": bool(row.is_active),
    }


def _log_brief(row: LlmCallLog) -> dict:
    return {
        "id": row.id,
        "model": row.model,
        "task_type": row.task_type,
        "prompt_version": row.prompt_version,
        "operation_id": row.operation_id,
        "cache_hit": bool(row.cache_hit),
        "tokens_in": row.tokens_in,
        "tokens_out": row.tokens_out,
        "cost": row.cost,
        "latency_ms": row.latency_ms,
        "status": row.status,
        "created_at": row.created_at,
    }


@router.get("/ai/config")
def get_ai_config(db: Session = Depends(get_db)):
    return ai_config.config_brief(ai_config.get_model_config(db))


@router.put("/ai/config")
def put_ai_config(payload: AIConfigIn, db: Session = Depends(get_db)):
    try:
        config = ai_config.save_model_config(db, payload.model_dump(exclude_unset=True))
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ai_config.config_brief(config)


@router.post("/ai/test-connection")
def test_ai_connection(payload: AIConfigIn | None = None):
    overrides = payload.model_dump(exclude_unset=True) if payload else {}
    return ai_config.test_connection(overrides)


@router.post("/ai/test-embedding")
def test_ai_embedding(payload: AIConfigIn | None = None):
    """测试 Embedding 模型连通性（用于需求语义去重的配置自检）。"""
    overrides = payload.model_dump(exclude_unset=True) if payload else {}
    return ai_config.test_embedding(overrides)


@router.get("/ai/prompts")
def list_ai_prompts(task_type: str | None = None, db: Session = Depends(get_db)):
    return [_prompt_brief(row) for row in ai_config.list_prompts(db, task_type=task_type)]


@router.post("/ai/prompts")
def create_ai_prompt(payload: PromptIn, db: Session = Depends(get_db)):
    row = ai_config.save_prompt(db, payload.model_dump())
    return _prompt_brief(row)


@router.patch("/ai/prompts/{prompt_id}")
def update_ai_prompt(prompt_id: int, payload: PromptIn, db: Session = Depends(get_db)):
    row = ai_config.save_prompt(db, payload.model_dump(exclude_unset=True), prompt_id=prompt_id)
    if row is None:
        raise HTTPException(status_code=404, detail="prompt not found")
    return _prompt_brief(row)


@router.get("/ai/call-logs")
def list_ai_call_logs(
    task_type: str | None = None,
    status: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    items, total = ai_config.list_call_logs(db, task_type=task_type, status=status, page=page, size=size)
    return {"items": [_log_brief(row) for row in items], "total": total, "page": page, "size": size}


class QualityCheckIn(BaseModel):
    project_id: int | None = None
    scope: str = "all"
    job_id: int | None = None
    trigger: str = "manual"


def _quality_check_brief(check: QualityCheck) -> dict:
    return {
        "id": check.id,
        "project_id": check.project_id,
        "scope": check.scope,
        "trigger": check.trigger,
        "status": check.status,
        "total_count": check.total_count,
        "passed_count": check.passed_count,
        "warning_count": check.warning_count,
        "failed_count": check.failed_count,
        "scores": check.scores or {},
        "created_at": check.created_at,
    }


@router.post("/quality/check")
def run_quality_check_endpoint(payload: QualityCheckIn, db: Session = Depends(get_db)):
    """执行质量检查（scope: requirement/test_point/test_case/all）。

    自动触发（trigger=auto）必须携带 job_id：同一生成任务幂等，不重复建检查记录。
    手动触发（trigger=manual）每次独立新建历史记录。
    """
    if payload.scope not in quality_service.SCOPES:
        raise HTTPException(status_code=400, detail=f"scope 仅支持：{', '.join(quality_service.SCOPES)}")
    if payload.project_id:
        project = db.get(Project, payload.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
    try:
        result = quality_service.run_quality_check(
            db,
            project_id=payload.project_id,
            scope=payload.scope,
            job_id=payload.job_id,
            trigger=payload.trigger,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    check = db.get(QualityCheck, result["check_id"])
    brief = _quality_check_brief(check)
    brief.update(
        {
            "sections": check.sections or {},
            "issues": check.issues or [],
            "link_stats": check.link_stats or {},
            "reused": result["reused"],
            "truncated": result.get("truncated", False),
        }
    )
    return brief


@router.get("/quality/reports")
def list_quality_reports(
    project_id: int | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    query = db.query(QualityCheck)
    if project_id:
        query = query.filter(QualityCheck.project_id == project_id)
    total = query.count()
    items = query.order_by(QualityCheck.id.desc()).offset((page - 1) * size).limit(size).all()
    return {
        "items": [_quality_check_brief(item) for item in items],
        "total": total,
        "page": page,
        "size": size,
    }


@router.get("/quality/reports/{check_id}")
def get_quality_report(check_id: int, db: Session = Depends(get_db)):
    check = db.get(QualityCheck, check_id)
    if check is None:
        raise HTTPException(status_code=404, detail="quality report not found")
    brief = _quality_check_brief(check)
    brief.update(
        {
            "sections": check.sections or {},
            "issues": check.issues or [],
            "link_stats": check.link_stats or {},
        }
    )
    return brief


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    system_url: str = ""
    status: str = "active"


def _project_brief(db: Session, project: Project) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "system_url": project.system_url,
        "status": project.status,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        "documents": db.query(Document)
        .filter(Document.project_id == project.id, Document.deleted_at.is_(None))
        .count(),
        "requirements": db.query(Requirement)
        .filter(Requirement.project_id == project.id, Requirement.deleted_at.is_(None))
        .count(),
        "testpoints": db.query(TestPoint)
        .filter(TestPoint.project_id == project.id, TestPoint.deleted_at.is_(None))
        .count(),
        "testcases": db.query(TestCase)
        .filter(TestCase.project_id == project.id, TestCase.deleted_at.is_(None))
        .count(),
    }


@router.get("/projects")
def list_projects(keyword: str | None = None, page: int = 1, size: int = 20, db: Session = Depends(get_db)):
    page, size = _paginate(page, size)
    query = db.query(Project).filter(Project.status != "archived")
    if keyword:
        query = query.filter(Project.name.like(f"%{keyword}%"))
    total = query.count()
    items = query.order_by(Project.id.desc()).offset((page - 1) * size).limit(size).all()
    return {"items": [_project_brief(db, item) for item in items], "total": total, "page": page, "size": size}


@router.post("/projects")
def create_project(payload: ProjectIn, db: Session = Depends(get_db)):
    if db.query(Project).filter(Project.name == payload.name).first() is not None:
        raise HTTPException(status_code=400, detail="项目名称已存在，请换一个名称")
    project = Project(
        name=payload.name,
        description=payload.description,
        system_url=payload.system_url,
        status=payload.status or "active",
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return _project_brief(db, project)


@router.get("/projects/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    return _project_brief(db, project)


@router.get("/projects/{project_id}/stats")
def project_stats(project_id: int, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    brief = _project_brief(db, project)
    return {key: brief[key] for key in ("documents", "requirements", "testpoints", "testcases")}


@router.patch("/projects/{project_id}")
def update_project(project_id: int, payload: ProjectIn, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    if payload.name and payload.name != project.name:
        if db.query(Project).filter(Project.name == payload.name, Project.id != project_id).first() is not None:
            raise HTTPException(status_code=400, detail="项目名称已存在，请换一个名称")
        project.name = payload.name
    project.description = payload.description
    project.system_url = payload.system_url
    project.status = payload.status or project.status
    db.commit()
    db.refresh(project)
    return _project_brief(db, project)


@router.delete("/projects/{project_id}")
def delete_project(project_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    documents = db.query(Document).filter(Document.project_id == project_id, Document.deleted_at.is_(None)).all()
    requirements = (
        db.query(Requirement).filter(Requirement.project_id == project_id, Requirement.deleted_at.is_(None)).all()
    )
    points = db.query(TestPoint).filter(TestPoint.project_id == project_id, TestPoint.deleted_at.is_(None)).all()
    cases = db.query(TestCase).filter(TestCase.project_id == project_id, TestCase.deleted_at.is_(None)).all()
    affected = {
        "documents": len(documents),
        "requirements": len(requirements),
        "testpoints": len(points),
        "testcases": len(cases),
    }
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected}

    now = datetime.utcnow()
    project.status = "archived"
    for document in documents:
        document.deleted_at = now
    for requirement in requirements:
        requirement.deleted_at = now
    for point in points:
        point.deleted_at = now
    for case in cases:
        case.deleted_at = now
    db.commit()
    return {"deleted": True, "affected": affected}


@router.get("/projects/{project_id}/documents")
def list_project_documents(project_id: int, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    documents = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.deleted_at.is_(None))
        .order_by(Document.id.desc())
        .all()
    )
    # docs/plans/24 A3：需求计数口径与一致性分析输入一致——排除软删、包含 stale
    requirement_counts = dict(
        db.query(Requirement.document_id, func.count(Requirement.id))
        .filter(Requirement.document_id.in_([d.id for d in documents] or [0]), Requirement.deleted_at.is_(None))
        .group_by(Requirement.document_id)
        .all()
    )
    return [
        {
            "id": document.id,
            "name": document.name,
            "doc_type": document.doc_type,
            "version": document.version,
            "size_bytes": document.size_bytes,
            "diagnosis": document.diagnosis_report,
            "created_at": document.created_at,
            "requirement_count": requirement_counts.get(document.id, 0),
        }
        for document in documents
    ]


class DocumentsSummaryIn(BaseModel):
    project_ids: list[int] = []


@router.post("/projects/documents-summary")
def documents_summary(payload: DocumentsSummaryIn, db: Session = Depends(get_db)):
    """工作台批量口径：一次查询返回各项目的文档类型摘要，避免前端按项目逐个请求（扇出）。"""
    project_ids = list(dict.fromkeys(payload.project_ids or []))[:200]
    if not project_ids:
        return {"projects": {}}
    rows = (
        db.query(Document.project_id, Document.doc_type, func.count(Document.id))
        .filter(
            Document.project_id.in_(project_ids),
            Document.deleted_at.is_(None),
        )
        .group_by(Document.project_id, Document.doc_type)
        .all()
    )
    result: dict[str, list] = {}
    for project_id, doc_type, count in rows:
        key = str(project_id)
        result.setdefault(key, [])
        result[key].append({"doc_type": doc_type or "", "count": count})
    return {"projects": result}


@router.delete("/documents/{document_id}")
def delete_document(document_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status_code=404, detail="document not found")
    requirements = (
        db.query(Requirement)
        .filter(Requirement.document_id == document_id, Requirement.deleted_at.is_(None))
        .all()
    )
    requirement_ids = [item.id for item in requirements]
    requirement_points = (
        db.query(TestPoint)
        .filter(TestPoint.requirement_id.in_(requirement_ids), TestPoint.deleted_at.is_(None))
        .all()
        if requirement_ids
        else []
    )
    spec_ids = [spec.id for spec in document.specs]
    spec_points = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None))
        .all()
        if spec_ids
        else []
    )
    points = {item.id: item for item in [*requirement_points, *spec_points]}
    point_ids = list(points)
    cases = (
        db.query(TestCase)
        .filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None))
        .all()
        if point_ids
        else []
    )
    affected = {"requirements": len(requirements), "testpoints": len(points), "testcases": len(cases)}
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected}

    now = datetime.utcnow()
    document.deleted_at = now
    for requirement in requirements:
        requirement.deleted_at = now
    for point in points.values():
        point.deleted_at = now
    for case in cases:
        case.deleted_at = now
    db.commit()
    return {"deleted": True, "affected": affected}


@router.post("/documents/{document_id}/reparse")
def reparse_document(document_id: int, db: Session = Depends(get_db)):
    document = db.get(Document, document_id)
    if document is None or document.deleted_at is not None:
        raise HTTPException(status_code=404, detail="document not found")
    if document.doc_type in ("pdf", "docx", "spreadsheet"):
        raise HTTPException(status_code=400, detail="二进制文档请删除后重新上传（本地仅保存解析文本）")
    if document.doc_type == "openapi":
        return {"ok": True, "reparsed": False, "message": "OpenAPI 内容未变化，无需重新解析"}
    if document.doc_type == "api_markdown":
        return {"ok": True, "reparsed": False, "message": "接口文档解析结果依赖源文件，请删除后重新上传"}
    parsed, diagnosis, meta, _ = ingest_service._extract(
        document.doc_type or "text", document.name, document.raw, document.raw
    )
    # docs/plans/16 第 2 步：不再原地覆盖同版本 parsed（会与旧检查点的 chunk 内容错配），
    # 改为新建版本行；旧版本与旧分析结果完整保留，新分析按新版本重跑。
    max_version = (
        db.query(func.max(DocumentVersion.version))
        .filter(DocumentVersion.document_id == document_id)
        .scalar()
        or 0
    )
    new_version = max_version + 1
    db.add(
        DocumentVersion(
            document_id=document_id,
            version=new_version,
            content_hash=document.content_hash,
            raw=document.raw,
            parsed=parsed,
            diagnosis=diagnosis,
        )
    )
    document.version = new_version
    document.diagnosis_report = diagnosis
    document.meta = meta
    db.commit()
    return {"ok": True, "reparsed": True, "version": new_version}
