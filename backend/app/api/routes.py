import hashlib
import json
import logging
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, defer, object_session
from sqlalchemy.orm.attributes import flag_modified

from app.evaluation.api_fields import public_snapshot
from app.evaluation.golden import frozen_reference_error

from app.runner.assertions import json_equal
from app.runner.executor import stored_result_view
from app.ai import config_service as ai_config
from app.reports import candidate as candidate_review
from app.consistency import service as consistency_service
from app.casegen import excel_export
from app.casegen.versions import CASE_FIELDS, save_manual_version, snapshot as _case_snapshot
from app.casegen import functional as functional_casegen
from app.casegen import service as casegen_service
from app.casegen.exporter import export_pytest
from app.casegen.service import generate_cases_and_store
from app.evaluation import service as evaluation_service
from app.evaluation.schemas import (
    EvaluationDatasetIn,
    EvaluationReviewIn,
    EvaluationRunIn,
    EvaluationRecheckIn,
    EvaluationSamplingIn,
    RegressionIn,
    RegressionPatchIn,
)
from app.core import jobs as job_governance
from app.core import project_assets
from app.e2e import source_links
from app.core import review as review_guard
from app.core import settings_store
from app.core.audit import record as record_review
from app.core.cache import sha256
from app.core.config import settings
from app.core.conflict import ack_conflict, get_conflicts, has_unresolved, set_conflicts
from app.api import execution_review, fixtures, preparation
from app.core.db import get_db, reserve_write
from app.core.prompt import get_prompt_version
from app.core.stale import STALE_REASON_UPSTREAM
from app.schemas.executions import (
    ApiEnvironmentPage,
    ApiOwnershipPreview,
    ExecutionCancelResponse,
    ExecutionCreateResponse,
    ExecutionDetail,
    ExecutionPage,
    ExecutionPolicyError,
    ExecutionPreview,
    ExecutionSimpleError,
)
from app.schemas.evaluations import (
    EvaluationBatch,
    EvaluationCandidatePage,
    EvaluationDataset,
    EvaluationDatasetDetail,
    EvaluationDatasetPage,
    EvaluationError,
    EvaluationExecuteResponse,
    EvaluationJudgeCalibration,
    EvaluationOverview,
    EvaluationRecheckResponse,
    EvaluationRegressionCheck,
    EvaluationRegressionConstraint,
    EvaluationRegressionList,
    EvaluationRunPage,
    EvaluationRunReport,
    EvaluationRunSummary,
    EvaluationSample,
    EvaluationSampleDetail,
    EvaluationSamplePage,
    EvaluationSamplingPlan,
)
from app.schemas.jobs import JobBrief, JobError, JobRetryResponse
from app.schemas.projects import (
    ProjectArchiveConfirmed,
    ProjectArchivePreview,
    ProjectArchiveResponse,
    ProjectBrief,
    ProjectError,
    ProjectPage,
)
from app.models import (
    AiJob,
    AnalysisChunkCheckpoint,
    ApiSpec,
    BusinessRule,
    Clarification,
    Document,
    DocumentVersion,
    E2EScenario,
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
from app.ingest.service import ingest_with_match
from app.parsers.openapi import parse_document
from app.quality import service as quality_service
from app.requirement import ambiguity as ambiguity_detector
from app.requirement import preparation_store, service as requirement_service
from app.testpoint import design_scope, requirement_rules
from app.runner import service as runner_service
from app.runner.service import run_execution
from app.testpoint import service as testpoint_service
from app.testpoint.service import generate_and_store

router = APIRouter(prefix="/api")
router.include_router(preparation.router)
router.include_router(fixtures.router)
router.include_router(execution_review.router)
logger = logging.getLogger(__name__)

# ---- 枚举白名单：状态/等级取值必须受控，否则会破坏「人工资产保护」不变量 ----
REVIEW_STATUSES = {"generated", "draft", "needs_review", "approved", "rejected"}
CASE_STATUSES = {"draft", "needs_review", "generated", "approved", "rejected"}
REQUIREMENT_STATUSES = {"draft", "needs_review", "generated", "approved", "rejected"}
CLARIFICATION_STATUSES = {"open", "resolved", "closed"}
PRIORITY_LEVELS = {"P0", "P1", "P2", "P3"}
# 方案 60 §5.3：需求列表按质疑点类型筛选（6 类，含 general）；与 /clarifications/summary 的 5 kind 口径区分
CLARIFICATION_KINDS = ("inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible", "general")
CLARIFICATION_FILTER_STATUSES = ("open", "all", "resolved", "closed")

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


class GenCasesIn(BaseModel):
    use_llm: bool = True
    dry_run: bool = False
    wait: bool = True
    prefix: str | None = None
    method: str | None = None
    limit: int | None = None
    expected_version: StrictInt | None = Field(None, gt=0, le=2**53-1)
    expected_project_id: StrictInt | None = Field(None, gt=0, le=2**53-1)

    @field_validator("limit")
    @classmethod
    def _limit_bound(cls, value: int | None) -> int | None:
        return _clamp(value, 1, MAX_GEN_LIMIT)


class GenPointsIn(GenCasesIn):
    use_schemathesis: bool = True
    include_cases: StrictBool = False


def _generation_params(db, document, payload):
    # Keep historical job identities unchanged for clients using the original contract.
    omitted = {field for field in ("expected_version", "expected_project_id", "include_cases")
               if not getattr(payload, field, None)}
    params = {**payload.model_dump(exclude=omitted), "document_id": document.id}
    if params.get("include_cases") and (payload.dry_run or payload.wait or not payload.expected_version
                                        or not payload.expected_project_id):
        raise HTTPException(422, "连续起草需指定项目、文档版本并使用后台生成。")
    try:
        design_scope.guard_generation(db, document.id, params)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return params


class ApproveIn(BaseModel):
    what: str = "both"
    status: str = "approved"


class EnvironmentIn(BaseModel):
    create_only: StrictBool = False
    expected_revision: str | None = None
    allow_writes: StrictBool = False
    id: int | None = None
    name: str
    base_url: str
    token: str = ""
    allow_hosts: list[str] = []
    timeout: float = 30.0
    max_response_bytes: int = 2000000
    # 0031（44 号方向 C）：接口环境接入项目维度；None=未归属
    project_id: int | None = None

    @field_validator("timeout")
    @classmethod
    def _timeout_bound(cls, value: float) -> float:
        return min(max(float(value), 1.0), MAX_ENV_TIMEOUT)

    @field_validator("max_response_bytes")
    @classmethod
    def _bytes_bound(cls, value: int) -> int:
        return min(max(int(value), 1024), MAX_RESPONSE_BYTES_LIMIT)


class EnvironmentOwnershipIn(BaseModel):
    project_id: int
    expected_revision: str | None = None
    clear_tokens: StrictBool = False


class RunIn(BaseModel):
    candidate: candidate_review.Launch | None = None
    execution_mode: Literal["independent", "sequence"] = "independent"
    case_ids: list[StrictInt] | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("case_ids")
    @classmethod
    def _positive_case_ids(cls, value):
        if value is not None and any(ident <= 0 for ident in value):
            raise ValueError("用例ID必须为正整数")
        return value

    environment_id: int | None = None
    levels: list[str] | None = None
    statuses: list[str] = ["approved"]
    wait: bool = True
    expected_selection_digest: str | None = None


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
        # 方案 60 §5.2：任务项目解析用（document 型任务不再依赖前端不存在的 doc.project_id）
        "project_id": document.project_id,
    }


def _upload_result(document: Document, matched: int | None) -> dict:
    return {**_document_brief(document, matched is not None),
            "current_version": document.version, "matched_version": matched}


def _ingest_document(payload: DocumentIn | RawDocumentIn, db: Session):
    project_assets.validate_project_ref(db, payload.project_id)
    try:
        document, matched = ingest_with_match(db, payload.name, payload.raw, project_id=payload.project_id)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _upload_result(document, matched)


@router.post("/documents")
def create_document(payload: DocumentIn, db: Session = Depends(get_db)):
    return _ingest_document(payload, db)


@router.post("/documents/raw")
def create_document_raw(payload: RawDocumentIn, db: Session = Depends(get_db)):
    return _ingest_document(payload, db)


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
    project_assets.validate_project_ref(db, project_id)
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
        document, matched = ingest_with_match(db, filename, data, project_id=project_id, doc_type_hint=doc_type_hint)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _upload_result(document, matched)


@router.get("/documents")
def list_documents(project_id: int | None = None, db: Session = Depends(get_db)):
    """文档列表：project_id 缺省/0=全部，-1=未归属，>0=该项目。"""
    query = db.query(Document).filter(Document.deleted_at.is_(None))
    if project_id == -1:
        query = query.filter(Document.project_id.is_(None))
    elif project_id:  # None 或 0 = 全部；>0 = 指定项目
        query = query.filter(Document.project_id == project_id)
    documents = query.order_by(Document.id.desc()).all()
    doc_ids = [d.id for d in documents] or [0]
    api_design = design_scope.summaries(db, documents)
    # 需求计数口径与一致性分析输入一致：排除软删、包含 stale（同 /projects/{id}/documents）
    requirement_counts = dict(
        db.query(Requirement.document_id, func.count(Requirement.id))
        .filter(Requirement.document_id.in_(doc_ids), Requirement.deleted_at.is_(None))
        .group_by(Requirement.document_id)
        .all()
    )
    owner_ids = {d.project_id for d in documents if d.project_id is not None}
    project_names: dict[int, str] = {}
    if owner_ids:
        project_names = {
            pid: name for pid, name in db.query(Project.id, Project.name).filter(Project.id.in_(owner_ids)).all()
        }
    return [
        {
            "id": d.id,
            "name": d.name,
            "doc_type": d.doc_type,
            "version": d.version,
            "specs": api_design.get(d.id, {}).get("specs", 0),
            "api_design": api_design.get(d.id),
            "diagnosis": d.diagnosis_report,
            "size_bytes": d.size_bytes,
            "created_at": d.created_at,
            "project_id": d.project_id,
            "project_name": project_names.get(d.project_id, "") if d.project_id is not None else "",
            "requirement_count": requirement_counts.get(d.id, 0),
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
    params = _generation_params(db, document, payload)
    if payload.wait or payload.dry_run:
        try:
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
        except design_scope.SourceChanged as exc:
            raise HTTPException(409, str(exc)) from exc
    _ensure_job_capacity(db)
    job, created = _create_document_generation_job(db, document=document, job_type="point_gen", params=params)
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job, db)
    return {"job_id": job.id, "status": "running", "stats": {}}


@router.post("/documents/{document_id}/cases")
def gen_cases(document_id: int, payload: GenCasesIn, db: Session = Depends(get_db)):
    document = _document_or_404(db, document_id)
    params = _generation_params(db, document, payload)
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
    job, created = _create_document_generation_job(db, document=document, job_type="case_gen", params=params)
    if not created:
        return {"job_id": job.id, "status": "running", "stats": {}, "reused": True}
    _spawn_runner(job, db)
    return {"job_id": job.id, "status": "running", "stats": {}}


@router.post("/documents/{document_id}/approve")
def approve(document_id: int, payload: ApproveIn, db: Session = Depends(get_db)):
    reserve_write(db)
    document = _document_or_404(db, document_id)
    _ensure_allowed(payload.status, CASE_STATUSES, "status")
    spec_ids = [api.id for api in document.specs]
    points = (db.query(TestPoint)
              .filter(TestPoint.api_spec_id.in_(spec_ids), TestPoint.deleted_at.is_(None),
                      TestPoint.project_id == document.project_id).all())
    cases = []
    if payload.what in ("cases", "both"):
        cases = (db.query(TestCase)
                 .filter(TestCase.test_point_id.in_([point.id for point in points]),
                         TestCase.case_type == "api",
                         TestCase.project_id == document.project_id, TestCase.deleted_at.is_(None)).all())
    sources = requirement_rules.ApprovalSources(db, [*points, *cases])
    action = {"approved": "approve", "rejected": "reject"}.get(payload.status, "update")
    result = {}
    for name, items, status_attr, target_key, brief in (
        ("points", points, "review_status", "test_point", _point_brief),
        ("cases", cases, "status", "test_case", _case_brief),
    ):
        if payload.what not in (name, "both"):
            continue
        result[name] = 0
        for item in items:
            if getattr(item, status_attr) == "rejected":
                continue
            if action == "approve" and requirement_rules.semantic_approval_blocked(db, item, sources=sources):
                continue
            before = brief(item)
            setattr(item, status_attr, payload.status)
            if action == "approve":
                item.locked = True
            if before != (after := brief(item)):
                record_review(db, target_type=target_key, target_id=item.id, action=action,
                              before=before, after=after, reason=f"按文档 {document_id} 复核")
            result[name] += 1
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
    try:
        parts = urlsplit(base_url)
        if base_url and (not parts.hostname or parts.username is not None or parts.query or parts.fragment):
            raise ValueError
        _ = parts.port
    except ValueError:
        raise HTTPException(status_code=400, detail="接口环境仅支持有效的基础地址，不得包含凭证、查询参数或片段") from None
    if payload.create_only and payload.id is not None:
        raise HTTPException(400, "新建环境不能指定已有编号")
    if payload.expected_revision is not None and payload.id is None:
        raise HTTPException(400, "更新环境需提供目标编号")
    reserve_write(db)
    # 0031（INF1）：写入项目必须存在且未归档（未归属=None 放行）
    if payload.project_id is not None:
        project_assets.validate_project_ref(db, payload.project_id)

    environment: Environment | None = None
    if payload.id is not None:
        # 带 id = 编辑既有环境：按 id 定位，避免改名时误建重复记录
        environment = db.get(Environment, payload.id)
        if environment is None or environment.deleted_at is not None:
            raise HTTPException(status_code=404, detail="environment not found")
        if payload.name != environment.name:
            duplicate = (
                db.query(Environment)
                .filter(
                    Environment.name == payload.name,
                    Environment.id != environment.id,
                    Environment.deleted_at.is_(None),
                )
                .first()
            )
            if duplicate is not None:
                raise HTTPException(status_code=400, detail="环境名称已存在")
    else:
        environment = (
            db.query(Environment)
            .filter(Environment.name == payload.name, Environment.deleted_at.is_(None))
            .first()
        )

    if environment is None:
        environment = Environment(
            name=payload.name,
            isolation_tag="isolated" if payload.allow_writes else "test",
            base_url=base_url,
            static_token=payload.token,
            allow_hosts=payload.allow_hosts,
            timeout=payload.timeout,
            max_response_bytes=payload.max_response_bytes,
            project_id=payload.project_id,
        )
        db.add(environment)
    else:
        if payload.create_only:
            raise HTTPException(409, "已有同名接口环境，本次未覆盖。请更换名称或打开已有环境进行编辑")
        if (payload.expected_revision is not None
                and payload.expected_revision != runner_service.environment_revision(environment)):
            raise HTTPException(409, "接口环境已变化，请重新打开并核对地址、凭据和写入权限")
        changed_project = "project_id" in payload.model_fields_set and payload.project_id != environment.project_id
        if payload.id is None and payload.project_id != environment.project_id:
            raise HTTPException(status_code=409, detail="同名环境属于其他项目，请换名或按编号编辑")
        changed_target = changed_project or base_url != environment.base_url
        if changed_target:
            # An old target's credential and grant must never follow a new URL/project.
            environment.static_token = ""
            environment.isolation_tag = "test"
        elif "allow_writes" in payload.model_fields_set:
            environment.isolation_tag = "isolated" if payload.allow_writes else "test"
        environment.name = payload.name
        environment.base_url = base_url
        if payload.token:
            environment.static_token = payload.token
        environment.allow_hosts = payload.allow_hosts
        environment.timeout = payload.timeout
        environment.max_response_bytes = payload.max_response_bytes
        # 0031：编辑时显式提交 project_id 才变更归属（None=改回未归属也生效）
        if "project_id" in payload.model_fields_set:
            environment.project_id = payload.project_id
    db.commit()
    db.refresh(environment)
    return {
        "id": environment.id,
        "environment_id": environment.id,
        "name": environment.name,
        "base_url": environment.base_url,
        "allow_writes": environment.isolation_tag == "isolated",
        "allow_hosts": environment.allow_hosts,
        "timeout": environment.timeout,
        "max_response_bytes": environment.max_response_bytes,
        "project_id": environment.project_id,
        "project_name": _project_name_or_empty(db, environment.project_id),
    }


def _project_name_or_empty(db: Session, project_id: int | None) -> str:
    """列表/详情展示用项目名（含已归档项目，历史资产仍可见归属）。"""
    if project_id is None:
        return ""
    project = db.get(Project, project_id)
    return project.name if project is not None else ""


@router.get("/environments/page", response_model=ApiEnvironmentPage)
def page_environments(
    project_id: int | None = Query(None, ge=-1, le=2**63 - 1),
    keyword: str | None = Query(None, max_length=255),
    environment_id: int | None = Query(None, alias="id", ge=1, le=2**63 - 1),
    page: int = Query(1, ge=1, le=1_000_000),
    size: int = Query(20, ge=1, le=200),
    db: Session = Depends(get_db),
):
    """接口环境的分页列表与精确回显。按项目和软删过滤，旧裸数组接口保持不变。"""
    query = db.query(Environment).filter(Environment.deleted_at.is_(None))
    if project_id:
        query = query.filter(Environment.project_id.is_(None) if project_id == -1 else Environment.project_id == project_id)
    if environment_id:
        query = query.filter(Environment.id == environment_id)
    term = (keyword or "").strip()
    if term.startswith("#") and term[1:].isdecimal():
        value = int(term[1:]) if len(term) <= 20 else -1
        query = query.filter(Environment.id == (value if 0 < value < 2**63 else -1))
    elif term:
        query = query.filter(or_(Environment.name.contains(term, autoescape=True),
                                 Environment.base_url.contains(term, autoescape=True)))
    total = query.with_entities(Environment.id).count()
    rows = (query.add_columns(Project.name, Project.status).outerjoin(Project, Project.id == Environment.project_id)
            .order_by(Environment.id.desc()).offset((page-1)*size).limit(size).all())
    return {
        "items": [{
            "id": e.id, "name": e.name, "base_url": e.base_url, "allow_writes": e.isolation_tag == "isolated",
            "allow_hosts": e.allow_hosts or [], "timeout": e.timeout if e.timeout is not None else 30.0,
            "max_response_bytes": e.max_response_bytes if e.max_response_bytes is not None else 2000000,
            "project_id": e.project_id, "project_name": name or "", "project_status": status or "",
            "revision": runner_service.environment_revision(e),
        } for e, name, status in rows],
        "total": total, "page": page, "size": size,
    }

@router.get("/environments")
def list_environments(
    project_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
):
    """0031：project_id 筛选（None/0=全部；-1=未归属；N=该项目）+ keyword（名称/地址）。

    返回裸数组（历史契约；执行中心/环境页共用），软删行一律不出现。
    """
    query = db.query(Environment).filter(Environment.deleted_at.is_(None))
    if project_id is not None and project_id != 0:
        if project_id == -1:
            query = query.filter(Environment.project_id.is_(None))
        else:
            query = query.filter(Environment.project_id == project_id)
    if keyword:
        like = f"%{keyword}%"
        query = query.filter(or_(Environment.name.like(like), Environment.base_url.like(like)))
    rows = query.order_by(Environment.id.desc()).all()
    project_names: dict[int, str] = {}
    project_statuses: dict[int, str] = {}
    project_ids = {row.project_id for row in rows if row.project_id is not None}
    if project_ids:
        project_rows = {
            item.id: item for item in db.query(Project).filter(Project.id.in_(sorted(project_ids))).all()
        }
        project_names = {pid: item.name for pid, item in project_rows.items()}
        project_statuses = {pid: item.status for pid, item in project_rows.items()}
    return [
        {
            "id": e.id,
            "name": e.name,
            "base_url": e.base_url,
            "allow_writes": e.isolation_tag == "isolated",
            "allow_hosts": e.allow_hosts,
            "timeout": e.timeout,
            "max_response_bytes": e.max_response_bytes,
            "project_id": e.project_id,
            "project_name": project_names.get(e.project_id, "") if e.project_id is not None else "",
            "project_status": project_statuses.get(e.project_id, "") if e.project_id is not None else "",
        }
        for e in rows
    ]


@router.delete("/environments/{environment_id}")
def delete_environment(environment_id: int, db: Session = Depends(get_db), expected_revision: str | None = None):
    """0031：软删除接口环境（可同名重建）；存在运行中执行时 409 拒绝（不打断在跑任务）。"""
    reserve_write(db)
    environment = db.get(Environment, environment_id)
    if environment is None or environment.deleted_at is not None:
        raise HTTPException(status_code=404, detail="environment not found")
    if expected_revision is not None and expected_revision != runner_service.environment_revision(environment):
        raise HTTPException(409, "接口环境已变化，本次未删除。请刷新后重新核对")
    running = (
        db.query(Execution)
        .filter(Execution.environment_id == environment_id, Execution.status == "running")
        .first()
    )
    if running is not None:
        raise HTTPException(status_code=409, detail=f"环境正在被执行 #{running.id} 使用，取消或等待执行结束后再删除")
    environment.deleted_at = datetime.utcnow()
    record_review(
        db,
        target_type="environment",
        target_id=environment.id,
        action="soft_delete",
        before={"name": environment.name, "project_id": environment.project_id},
        after={"deleted_at": environment.deleted_at.isoformat()},
        reviewer="ui",
        reason="删除接口环境（软删）",
    )
    db.commit()
    return {"deleted": True, "id": environment.id}


def _ownership_scope(db: Session, project_id: int, page: int = 1):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.status == "archived":
        raise HTTPException(status_code=400, detail=f"项目「{project.name}」已归档，不能写入资产")
    rows = (db.query(Environment).filter(Environment.project_id.is_(None), Environment.deleted_at.is_(None))
            .order_by(Environment.id).all())
    scope = [project.id, project.name, [runner_service.environment_revision(row) for row in rows]]
    protected = [row for row in rows if row.static_token or row.isolation_tag == "isolated"]
    size = 6
    resets = [
        {"id":row.id, "name":row.name, "reason":"、".join(label for flag, label in (
            (row.static_token, "访问令牌"), (row.isolation_tag == "isolated", "写权限")
        ) if flag)}
        for row in protected[(page - 1) * size:page * size]
    ]
    return rows, ApiOwnershipPreview(
        protected_environments=len(protected), page=page, size=size, resets=resets,
        project_id=project.id, project_name=project.name, total=len(rows),
        token_count=sum(bool(row.static_token) for row in rows),
        writable_count=sum(row.isolation_tag == "isolated" for row in rows),
        revision=hashlib.sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest(),
    )


@router.get("/environments/ownership/preview", response_model=ApiOwnershipPreview)
def preview_environment_ownership(project_id: int = Query(ge=1, le=2**63 - 1),
                                  page: int = Query(1, ge=1, le=2**31 - 1), db: Session = Depends(get_db)):
    """只读核对全部未归属环境。规模、项目或任意配置变更均需重新确认。"""
    return _ownership_scope(db, project_id, page)[1]


@router.post("/environments/ownership/assign")
def assign_environment_ownership(payload: EnvironmentOwnershipIn, db: Session = Depends(get_db)):
    """仅提供项目的旧调用保留原协议。页面先核对全集，再明确清除旧令牌并归属。"""
    if payload.clear_tokens != (payload.expected_revision is not None):
        raise HTTPException(400, "请先预览并确认归属范围和令牌处理方式")
    reserve_write(db)
    rows, plan = _ownership_scope(db, payload.project_id)
    if payload.expected_revision is not None and payload.expected_revision != plan.revision:
        raise HTTPException(409, "项目或未归属环境已变化，本次未修改。请重新核对")
    for row in rows:
        row.project_id = plan.project_id
        row.isolation_tag = "test"
        if payload.clear_tokens:
            row.static_token = ""
    if rows:
        record_review(
            db,
            target_type="environment",
            target_id=0,
            action="ownership_assign",
            after={"project_id": plan.project_id, "count": plan.total,
                   "cleared_tokens": plan.token_count if payload.clear_tokens else 0},
            reviewer="ui",
            reason=f"批量归属 {plan.total} 个环境到项目 #{plan.project_id}「{plan.project_name}」",
        )
        db.commit()
    return {"assigned": plan.total, "project_id": plan.project_id, "project_name": plan.project_name}


def _fixup_stale_executions(db: Session) -> None:
    """docs/plans/24 C1 僵尸执行兜底：判定与修复收敛到 runner service（并发闸/列表/详情共用）。"""
    runner_service._fixup_stale_executions(db)


def _execution_outcomes(db, runs):
    """Read only frozen facts, including the tail hidden by pagination or filters."""
    from app.runner.outcomes import MESSAGES, completed_record_problem
    from app.runner.snapshot_fields import saved_outcome

    grouped = {run.id: [] for run in runs}
    if not grouped:
        return {}
    for row in db.query(
        ExecutionResult.execution_id, ExecutionResult.case_id, ExecutionResult.status,
        saved_outcome(ExecutionResult.request_snapshot).label("code"),
        ExecutionResult.response_snapshot["status_code"].as_integer().label("http_code"),
    ).filter(ExecutionResult.execution_id.in_(grouped.keys())).order_by(ExecutionResult.id):
        grouped[row.execution_id].append(row)
    warnings = {}
    for run in runs:
        rows = grouped[run.id]
        reasons = {}
        problem = completed_record_problem(run, rows)
        if problem:
            reasons["record"] = problem
        for row in rows:
            if row.code is not None and row.code not in MESSAGES:
                reasons.setdefault("UNKNOWN_OUTCOME", MESSAGES["UNKNOWN_OUTCOME"])
            if row.code in MESSAGES and row.code != "CHAIN_TAIL":
                reasons.setdefault(row.code, f"用例 #{row.case_id} {MESSAGES[row.code]}")
        if not reasons and any(r.code == "CHAIN_TAIL" for r in rows):
            reasons["CHAIN_TAIL"] = MESSAGES["CHAIN_TAIL"]
        if reasons:
            warnings[run.id] = {"outcome_warning": "。".join(reasons.values())}
    return warnings


@router.get("/executions", response_model=ExecutionPage, response_model_exclude_unset=True)
def list_executions(
    page: int = 1,
    size: int = 20,
    project_id: int | None = None,
    keyword: str | None = None,
    db: Session = Depends(get_db),
    include_diagnostics: bool = False,
):
    """0031：project_id 筛选（None/0=全部；-1=未归属；N=该项目）+ keyword（名称/失败摘要）。"""
    page, size = _paginate(page, size)
    _fixup_stale_executions(db)
    query = db.query(Execution).order_by(Execution.id.desc())
    if project_id is not None and project_id != 0:
        if project_id == -1:
            query = query.filter(Execution.project_id.is_(None))
        else:
            query = query.filter(Execution.project_id == project_id)
    if keyword:
        like = f"%{keyword}%"
        query = query.filter(or_(Execution.name.like(like), Execution.error_summary.like(like)))
    total = query.count()
    items = query.offset((page - 1) * size).limit(size).all()
    warnings = _execution_outcomes(db, items) if include_diagnostics else {}
    environment_ids = {item.environment_id for item in items if item.environment_id is not None}
    environment_names: dict[int, str] = {}
    if environment_ids:
        environment_names = {
            env.id: env.name
            for env in db.query(Environment).filter(Environment.id.in_(environment_ids)).all()
        }
    project_ids = {item.project_id for item in items if item.project_id is not None}
    project_rows: dict[int, Project] = {}
    if project_ids:
        project_rows = {
            p.id: p for p in db.query(Project).filter(Project.id.in_(sorted(project_ids))).all()
        }
    return {
        "items": [
            {
                "id": item.id,
                "name": item.name,
                **warnings.get(item.id, {}),
                "environment_id": item.environment_id,
                "environment_name": environment_names.get(item.environment_id, ""),
                "project_id": item.project_id,
                "project_name": project_rows[item.project_id].name if item.project_id in project_rows else "",
                "project_status": project_rows[item.project_id].status if item.project_id in project_rows else "",
                "status": item.status,
                "total": item.total,
                "passed": item.passed,
                "failed": item.failed,
                "started_at": item.started_at,
                "finished_at": item.finished_at,
                "allure_dir": item.allure_dir,
                "execution_mode": item.execution_mode,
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


@router.post(
    "/executions/preview",
    response_model=ExecutionPreview,
    response_model_exclude_unset=True,
    responses={400: {"model": ExecutionPolicyError, "description": "执行策略校验失败"},
               409: {"model": ExecutionSimpleError, "description": "清单失效或构建不一致"}},
)
def preview_execution(payload: RunIn, db: Session = Depends(get_db), include_diagnostics: bool = False):
    """只读预演；提交时仍重新筛选，带摘要可防止确认范围悄悄变化。"""
    try:
        preview = runner_service.preview_execution(
            db, environment_id=payload.environment_id, levels=payload.levels,
            statuses=tuple(payload.statuses),
            case_ids=payload.case_ids,
            execution_mode=payload.execution_mode,
            launch=payload.candidate, include_diagnostics=include_diagnostics,
        )
    except runner_service.ExecutionPolicyError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "errors": exc.errors} if exc.errors else str(exc)) from exc
    except runner_service.ExecutionSelectionChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    environment = db.get(Environment, payload.environment_id) if payload.environment_id else None
    project = db.get(Project, preview["project_id"]) if preview["project_id"] else None
    return {
        **preview,
        "project_name": project.name if project else "未归属",
        "environment_name": environment.name if environment else "未选择环境",
        "base_url": environment.base_url if environment else "",
    }


@router.post(
    "/executions",
    response_model=ExecutionCreateResponse,
    response_model_exclude_unset=True,
    responses={
        400: {"model": ExecutionPolicyError, "description": "执行策略校验失败"},
        409: {"model": ExecutionSimpleError, "description": "预演范围已变化，需重新确认"},
        429: {"model": ExecutionSimpleError, "description": "执行并发已达上限"},
    },
)
def create_execution(payload: RunIn, db: Session = Depends(get_db)):
    # 执行范围由服务层按环境归属限定；未选环境仅匹配未归属用例（旧CLI兼容）。
    project_id: int | None = None
    if payload.environment_id is not None:
        environment = db.get(Environment, payload.environment_id)
        if environment is None or environment.deleted_at is not None:
            raise HTTPException(status_code=400, detail="执行环境不存在或已删除，请重新选择环境")
        project_id = environment.project_id
    try:
        if payload.wait:
            return run_execution(
                db,
                environment_id=payload.environment_id,
                levels=payload.levels,
                statuses=tuple(payload.statuses),
                case_ids=payload.case_ids,
                execution_mode=payload.execution_mode,
                launch=payload.candidate,
                project_id=project_id,
                expected_selection_digest=payload.expected_selection_digest,
            )
        return runner_service.start_execution(
            db,
            environment_id=payload.environment_id,
            levels=payload.levels,
            statuses=tuple(payload.statuses),
            case_ids=payload.case_ids,
            execution_mode=payload.execution_mode,
            launch=payload.candidate,
            project_id=project_id,
            expected_selection_digest=payload.expected_selection_digest,
        )
    except runner_service.ExecutionPolicyError as exc:
        raise HTTPException(status_code=400, detail={"message": str(exc), "errors": exc.errors} if exc.errors else str(exc)) from exc
    except runner_service.ExecutionSelectionChangedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except runner_service.ExecutionConcurrencyError as exc:
        # P1-3：执行并发闸已满——明确 429，不创建空转执行
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get(
    "/executions/{execution_id}",
    response_model=ExecutionDetail,
    response_model_exclude_unset=True,
    responses={
        400: {"model": ExecutionSimpleError, "description": "结果状态筛选不支持"},
        404: {"model": ExecutionSimpleError, "description": "执行不存在"},
    },
)
def get_execution(
    execution_id: int,
    page: int = 1,
    size: int = 0,
    status: str | None = None,
    include_diagnostics: bool = False,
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
    all_results = db.query(ExecutionResult).filter(ExecutionResult.execution_id == execution_id)
    first_failure = None
    if include_diagnostics:
        first = all_results.filter(ExecutionResult.status.in_(("failed","error"))).order_by(ExecutionResult.id.asc()).first()
        if first is not None:
            position = all_results.filter(ExecutionResult.id < first.id).count()
            effective_size = _paginate(page,size)[1] if size and size>0 else max(1,execution.total)
            view = stored_result_view(first.request_snapshot, first.response_snapshot, first.error_message)
            first_failure = {"result_id":first.id,"case_id":first.case_id,"page":position//effective_size+1,
                             "diagnostics":view["response_snapshot"].get("assertion_diagnostics_v1")}
    query = all_results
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
            **(_execution_outcomes(db, [execution]).get(execution_id, {}) if include_diagnostics else {}),
            "status": execution.status,
            "total": execution.total,
            "passed": execution.passed,
            "failed": execution.failed,
            "allure_dir": execution.allure_dir,
            "execution_mode": execution.execution_mode,
            "case_ids": execution.case_ids,
            **({"candidate": candidate_review.observation(execution)} if execution.candidate_binding else {}),
            "error_code": execution.error_code,
            "return_code": execution.return_code,
            "error_summary": execution.error_summary,
            # P1-2/P2-4：前端轮询上限与跳过数披露使用服务端值
            "timeout_seconds": execution.timeout_seconds,
            "skipped_stale": execution.skipped_stale,
            "skipped_conflict": execution.skipped_conflict,
            # 0031：归属快照（详情页/深链展示）
            "project_id": execution.project_id,
            "project_name": _project_name_or_empty(db, execution.project_id),
        },
        "total_results": total_results,
        **({"first_failure":first_failure} if include_diagnostics else {}),
        "results": [
            {
                "case_id": r.case_id,
                **({"result_id":r.id} if include_diagnostics else {}),
                "status": r.status,
                "level": r.level,
                "source": r.source,
                "duration_ms": r.duration_ms,
                **stored_result_view(r.request_snapshot, r.response_snapshot, r.error_message),
            }
            for r in results
        ],
    }


@router.post(
    "/executions/{execution_id}/cancel",
    response_model=ExecutionCancelResponse,
    responses={409: {"model": ExecutionSimpleError, "description": "执行不存在、已结束或取消失败"}},
)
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

def _blind_run_ids(db: Session, runs) -> set[int]:
    ids = [run.id for run in runs if run.target_type == "mixed"]
    if not ids or db is None:
        return set()
    sample = EvaluationSampleResult
    return {run_id for run_id, in db.query(sample.run_id).filter(
        sample.run_id.in_(ids), evaluation_service.blind_pending_condition(),
    ).distinct()}


def _evaluation_run_brief(run, *, blind_ids=None) -> dict:
    if blind_ids is None:
        blind_ids = _blind_run_ids(object_session(run), [run])
    blind = run.id in blind_ids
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
        "config_snapshot": {k:v for k,v in (run.config_snapshot or {}).items() if k != "source_context"},
        "context_frozen": bool((run.config_snapshot or {}).get("source_context")),
        "total_samples": run.total_samples,
        # docs/plans/52 D3：评测范围透明——截断前匹配数与截断标记必须随任务返回
        "scope_total": run.scope_total or 0,
        "scope_truncated": bool(run.scope_truncated),
        # docs/plans/55：校准池标记（抽样默认进入；普通评测默认不进入）
        "calibration_eligible": bool(run.calibration_eligible),
        "completed_samples": run.completed_samples,
        "failed_samples": 0 if blind else run.failed_samples,
        "skipped_samples": 0 if blind else run.skipped_samples,
        "metric_summary": {} if blind else (run.metric_summary or {}),
        "error_message": run.error_message or "",
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "progress": round(run.completed_samples * 100 / run.total_samples, 1) if run.total_samples else 0,
    }


def _evaluation_sample_brief(row, *, reveal=False) -> dict:
    if not reveal and evaluation_service.blind_pending(row):
        return {
            "id": row.id, "run_id": row.run_id, "target_ref": None,
            "target_snapshot": evaluation_service.blind_placeholder(),
            "rule_results": {}, "reference_results": {}, "judge_results": {},
            "overall_status": None, "issue_codes": [],
            "human_review_status": None, "human_review_note": "", "human_review_minutes": None,
        }
    return {
        "id": row.id,
        "run_id": row.run_id,
        "target_ref": row.target_ref,
        "target_snapshot": public_snapshot(row.target_snapshot or {}),
        "rule_results": row.rule_results or {},
        "reference_results": row.reference_results or {},
        "judge_results": row.judge_results or {},
        "overall_status": row.overall_status,
        "issue_codes": row.issue_codes or [],
        "human_review_status": row.human_review_status,
        "human_review_note": row.human_review_note or "",
        "human_review_minutes": row.human_review_minutes,
    }


def _attach_prior_reviews(db: Session, items: list[dict], originals) -> None:
    snapshots = {row.id: row.target_snapshot for row in originals}
    refs = [item["target_ref"] for item in items if item.get("target_ref")]
    if not refs:
        return
    rows = (db.query(EvaluationSampleResult).filter(
        EvaluationSampleResult.target_ref.in_(refs),
        EvaluationSampleResult.human_review_status.isnot(None),
    ).order_by(EvaluationSampleResult.id.desc()).all())
    run_ids = {row.run_id for row in rows} | {item["run_id"] for item in items}
    runs = {run.id: run for run in db.query(EvaluationRun).options(
        defer(EvaluationRun.target_snapshot)
    ).filter(EvaluationRun.id.in_(run_ids)).all()}
    for item in items:
        if not item.get("target_ref"):
            continue
        run = runs.get(item["run_id"])
        previous = next((row for row in rows if row.id < item["id"] and row.run_id != item["run_id"] and row.target_ref == item["target_ref"] and runs.get(row.run_id) and run and runs[row.run_id].project_id == run.project_id), None)
        item["prior_review"] = ({"run_id": previous.run_id, "status": previous.human_review_status, "note": previous.human_review_note or ""} if previous else None)
        item["prior_review_compatible"] = bool(previous and ((run.config_snapshot or {}).get("source_context") or {}).get("hash") and (runs[previous.run_id].config_snapshot or {}).get("evaluator_version") == (run.config_snapshot or {}).get("evaluator_version") and item["target_snapshot"] and previous.target_snapshot == snapshots[item["id"]] and (previous.rule_results or {}) == item["rule_results"] and (previous.reference_results or {}) == item["reference_results"] and (previous.judge_results or {}) == item["judge_results"] and (runs[previous.run_id].config_snapshot or {}).get("metrics") == (run.config_snapshot or {}).get("metrics") and ((runs[previous.run_id].config_snapshot or {}).get("source_context") or {}).get("hash") == ((run.config_snapshot or {}).get("source_context") or {}).get("hash"))


# ---------------- docs/plans/17 阶段三：人工金标数据集 ----------------

@router.post(
    "/evaluations/datasets",
    response_model=EvaluationDataset,
    responses={400: {"model": EvaluationError, "description": "用例不合格/项目不存在等校验失败"}},
)
def create_evaluation_dataset(payload: EvaluationDatasetIn, db: Session = Depends(get_db)):
    dataset, error = evaluation_service.create_dataset(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return evaluation_service._dataset_brief(dataset)


@router.get("/evaluations/datasets", response_model=EvaluationDatasetPage, response_model_exclude_unset=True)
def list_evaluation_datasets(
    project_id: int | None = None, target_type: str | None = None, availability: bool = False, db: Session = Depends(get_db),
):
    items = evaluation_service.list_datasets(db, project_id=project_id, target_type=target_type, availability=availability)
    return {"items": items, "total": len(items)}


@router.get(
    "/evaluations/datasets/{dataset_id}",
    response_model=EvaluationDatasetDetail, response_model_exclude_unset=True,
    responses={404: {"model": EvaluationError, "description": "数据集不存在"}},
)
def get_evaluation_dataset(dataset_id: int, availability: bool = False, db: Session = Depends(get_db)):
    detail = evaluation_service.get_dataset(db, dataset_id, availability=availability)
    if detail is None:
        raise HTTPException(status_code=404, detail="数据集不存在")
    return detail


@router.get("/evaluations/overview", response_model=EvaluationOverview, response_model_exclude_unset=True)
def evaluation_overview(project_id: int | None = None, include_pending: bool = False, db: Session = Depends(get_db)):
    run_query = db.query(EvaluationRun).options(defer(EvaluationRun.target_snapshot))
    run_query = evaluation_service.filter_project(run_query, EvaluationRun, project_id)
    total_runs = run_query.count()
    latest = run_query.order_by(EvaluationRun.id.desc()).first()
    sample_query = db.query(EvaluationSampleResult)
    if project_id:
        # 历史样本只需计数，不加载项目历次执行的大型 JSON 快照。
        sample_query = sample_query.join(EvaluationRun, EvaluationRun.id == EvaluationSampleResult.run_id)
        sample_query = evaluation_service.filter_project(sample_query, EvaluationRun, project_id)
    total_samples = sample_query.count()
    result = {
        "total_runs": total_runs,
        "total_samples": total_samples,
        "latest_run": _evaluation_run_brief(latest) if latest else None,
    }
    if include_pending:
        # 已完成报告的待办可跨过首页五条。按报告分组再统计总量，不传样本或揭晓抽检。
        sample = EvaluationSampleResult
        grouped = db.query(sample.run_id, func.count(sample.id).label("remaining")).join(
            EvaluationRun, EvaluationRun.id == sample.run_id,
        ).filter(EvaluationRun.status == "completed", evaluation_service.pending_sample_condition())
        pending = evaluation_service.filter_project(grouped, EvaluationRun, project_id).group_by(sample.run_id).subquery()
        resume = run_query.join(pending, pending.c.run_id == EvaluationRun.id).add_columns(
            pending.c.remaining, func.count().over(), func.sum(pending.c.remaining).over(),
        ).order_by(EvaluationRun.id.desc()).first()
        row, remaining, runs, samples = resume or (None, 0, 0, 0)
        result.update(pending_runs=runs, pending_samples=samples, resume_pending=remaining,
                      resume_run=_evaluation_run_brief(row) if row else None)
    return result


@router.get("/evaluations/candidates", response_model=EvaluationCandidatePage, responses={400: {"model": EvaluationError}})
def list_evaluation_candidates(
    project_id: int,
    target_type: Literal["functional_testcase", "api_testcase", "requirement", "testpoint"],
    source_type: Literal["manual_selection", "generation_batch", "requirement", "document"] = "manual_selection",
    source_ref: str | None = None,
    q: str = "", priority: str = "", approved_only: bool = False,
    page: int = 1, size: int = 20, shuffle: bool = False, db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    payload = EvaluationRunIn(project_id=project_id, target_type=target_type, source_type=source_type, source_ref=source_ref)
    result, error = evaluation_service.list_candidates(
        db, payload, q=q, priority=priority, approved_only=approved_only, page=page, size=size, shuffle=shuffle
    )
    if error:
        raise HTTPException(400, error)
    return result


@router.get("/evaluations/batches", response_model=list[EvaluationBatch])
def list_evaluation_batches(
    project_id: int | None = None, target_type: Literal["functional_testcase", "api_testcase", "testpoint"] = "functional_testcase",
    db: Session = Depends(get_db),
):
    model = TestPoint if target_type == "testpoint" else TestCase
    rows = (
        db.query(model.batch_id, func.count(model.id), GenerationBatch.started_at)
        .join(GenerationBatch, GenerationBatch.id == model.batch_id)
        .filter(model.deleted_at.is_(None), model.stale.is_(False), model.batch_id > 0)
    )
    if model is TestCase:
        rows = rows.filter(TestCase.case_type == evaluation_service._case_type_filter(target_type))
    if project_id:
        rows = rows.filter(model.project_id == project_id)
    rows = rows.group_by(model.batch_id).order_by(model.batch_id.desc()).all()
    return [
        {"id": row[0], "sample_count": row[1], "started_at": row[2]}
        for row in rows
    ]


@router.get("/evaluations/runs", response_model=EvaluationRunPage, response_model_exclude_unset=True)
def list_evaluation_runs(
    project_id: int | None = None, page: int = 1, size: int = 20, q: str = "",
    status: str = "", source_type: str = "", include_pending: bool = False, pending_only: bool = False,
    db: Session = Depends(get_db),
):
    # N1-3：入口统一收敛 page/size 并回显生效值（page∈[1,MAX_PAGE]，size∈[1,500]）；不改为 422。
    page, size = _paginate(page, size)
    evaluation_service._restore_stale_running(db)
    query = db.query(EvaluationRun).options(defer(EvaluationRun.target_snapshot))
    query = evaluation_service.filter_project(query, EvaluationRun, project_id)
    query = evaluation_service.search_title(query, EvaluationRun, EvaluationRun.name, q)
    if status:
        query = query.filter(EvaluationRun.status == status)
    if source_type:
        query = query.filter(EvaluationRun.source_type == source_type)
    if pending_only:
        # 先按项目、状态和来源筛选，再按是否存在待办筛选，最后才分页。
        sample = EvaluationSampleResult
        query = query.filter(db.query(sample.id).filter(
            sample.run_id == EvaluationRun.id,
            evaluation_service.pending_sample_condition(),
        ).exists())
    total = query.count()
    items = query.order_by(EvaluationRun.id.desc()).offset((page - 1) * size).limit(size).all()
    blind_ids = _blind_run_ids(db, items)
    result = {"items": [_evaluation_run_brief(item, blind_ids=blind_ids) for item in items], "total": total, "page": page, "size": size}
    if include_pending:
        sample = EvaluationSampleResult
        counts = {str(item.id): 0 for item in items}
        pending = db.query(sample.run_id, func.count(sample.id)).join(
            EvaluationRun, EvaluationRun.id == sample.run_id
        ).filter(
            sample.run_id.in_([item.id for item in items]), evaluation_service.pending_sample_condition()
        ).group_by(sample.run_id)
        counts.update({str(run_id): count for run_id, count in pending})
        result["pending_counts"] = counts
        # 依据不足属于独立的核实建议。只计算本页用例，不增加待办，也不泄露原文抽检。
        case_ids = [item.id for item in items if item.target_type in ("functional_testcase", "api_testcase")
                    and item.status == "completed" and (item.config_snapshot or {}).get("basis_counts")]
        if case_ids:
            unknown = db.query(sample.run_id, func.count(sample.id)).filter(
                sample.run_id.in_(case_ids),
                func.coalesce(sample.human_review_status, "") == "",
                sample.target_snapshot["reasoning_type"].as_string() == "unknown",
            ).group_by(sample.run_id)
            result["basis_review_counts"] = {str(run_id): count for run_id, count in unknown}
    return result


@router.post(
    "/evaluations/runs",
    response_model=EvaluationRunSummary,
    responses={400: {"model": EvaluationError, "description": "创建参数/项目/样本校验失败"}},
)
def create_evaluation_run(payload: EvaluationRunIn, db: Session = Depends(get_db)):
    run, error = evaluation_service.create_run(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return _evaluation_run_brief(run)


@router.get(
    "/evaluations/runs/{run_id}",
    response_model=EvaluationRunSummary,
    responses={404: {"model": EvaluationError, "description": "评测任务不存在"}},
)
def get_evaluation_run(run_id: int, db: Session = Depends(get_db)):
    run = db.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    return _evaluation_run_brief(run)


@router.post(
    "/evaluations/runs/{run_id}/execute",
    response_model=EvaluationExecuteResponse,
    responses={
        404: {"model": EvaluationError, "description": "评测任务不存在"},
        409: {"model": EvaluationError, "description": "任务状态不允许执行/正在执行/已完成"},
        500: {"model": EvaluationError, "description": "同步执行失败或未完成"},
    },
)
def execute_evaluation_run(run_id: int, wait: bool = False, db: Session = Depends(get_db)):
    result, status_code = evaluation_service.execute_run(db, run_id, wait=wait)
    if status_code != 200:
        raise HTTPException(status_code=status_code, detail=result.get("error"))
    return result


def _normalize_sample_counts(counts: dict) -> dict[str, int]:
    """历史兼容：迁移允许 overall_status=NULL；旧 JSON 把 None 键写为 "null"。

    响应模型要求字符串键，这里显式保持旧 JSON 形状（不改变质量结论/统计口径；P1-3 单列报告）。
    """
    return {("null" if key is None else key): value for key, value in counts.items()}


@router.get(
    "/evaluations/runs/{run_id}/report",
    response_model=EvaluationRunReport,
    response_model_exclude_unset=True,
    responses={404: {"model": EvaluationError, "description": "评测任务不存在"}},
)
def evaluation_run_report(run_id: int, db: Session = Depends(get_db)):
    run = db.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    all_rows = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id).all()
    rows = [row for row in all_rows if not evaluation_service.blind_pending(row)]
    hidden_count = len(all_rows) - len(rows)
    brief = _evaluation_run_brief(run, blind_ids={run_id} if hidden_count else set())
    issue_distribution: dict[str, int] = {}
    sample_counts: dict[str, int] = {"passed": 0, "failed": 0, "needs_review": 0, "skipped": 0}
    review_counts: dict[str, int] = {}
    judge_unavailable = 0
    # docs/plans/56：skipped/not_applicable 原因独立统计，不得作为缺陷问题码
    not_applicable_reasons: dict[str, dict[str, int]] = {}
    skipped_reasons: dict[str, dict[str, int]] = {}
    for row in rows:
        for issue in evaluation_service.actionable_issue_codes(row):
            issue_distribution[issue] = issue_distribution.get(issue, 0) + 1
        sample_counts[row.overall_status] = sample_counts.get(row.overall_status, 0) + 1
        if row.human_review_status:
            review_counts[row.human_review_status] = review_counts.get(row.human_review_status, 0) + 1
        if (row.judge_results or {}).get("status") == "unavailable":
            judge_unavailable += 1
        for code, item in (row.rule_results or {}).items():
            if not isinstance(item, dict):
                continue
            status = item.get("status")
            reasons = item.get("issues") or []
            if status == "not_applicable":
                bucket = not_applicable_reasons.setdefault(code, {})
            elif status == "skipped":
                bucket = skipped_reasons.setdefault(code, {})
            else:
                continue
            for reason in reasons:
                bucket[reason] = bucket.get(reason, 0) + 1
    brief["issue_distribution"] = issue_distribution
    brief["not_applicable_reasons"] = not_applicable_reasons
    brief["skipped_reasons"] = skipped_reasons
    brief["sample_counts"] = _normalize_sample_counts(sample_counts)
    brief["review_counts"] = review_counts
    brief["review_summary"] = evaluation_service.review_summary(all_rows, sampling=run.source_type == "sampling")
    # docs/plans/55：评测对象状态构成（approved/draft/needs_review/其他）——报告顶部可见
    asset_status: dict[str, int] = {}
    for row in rows:
        review = ((row.target_snapshot or {}).get("review_status")) or "other"
        asset_status[review] = asset_status.get(review, 0) + 1
    brief["asset_status"] = asset_status
    # docs/plans/55：TOP 失败问题码及命中数量（质量结论附主要失败原因）
    failed_issues: dict[str, int] = {}
    for row in rows:
        if row.overall_status != "failed":
            continue
        for issue in evaluation_service.actionable_issue_codes(row):
            failed_issues[issue] = failed_issues.get(issue, 0) + 1
    top_failed = sorted(failed_issues.items(), key=lambda item: -item[1])[:3]
    brief["top_failed_issues"] = [{"code": code, "count": count} for code, count in top_failed]
    # docs/plans/52 D4：报告唯一质量结论——执行状态/样本构成/空/全跳过区分，不把「跑完」呈现为「通过」
    conclusion = evaluation_service._quality_conclusion(run, sample_counts)
    if conclusion["code"] == "issues_found" and top_failed:
        conclusion["text"] += " 主要失败原因：" + "、".join(f"{code}×{count}" for code, count in top_failed)
    if hidden_count and run.status == "completed":
        conclusion = {
            "code": "blind_pending", "severity": "info",
            "label": "先核对原文，再查看完整结论",
            "text": f"还有 {hidden_count} 条原文抽检待复核。标题、结果筛选和问题统计暂不包含这些样本，保存复核后显示完整报告。",
        }
    if reference_error := frozen_reference_error(run):
        conclusion = {
            "code": "reference_mismatch", "severity": "error",
            "label": "基准身份无法核实，原对照结论不可用", "text": reference_error,
        }
    brief["quality_conclusion"] = conclusion
    # docs/plans/52 D3：评测范围透明——选中多少、实际评了多少、是否截断；
    # 缺陷修复批次（docs/plans/53）：evaluated 取实际落库的样本结果数（部分失败/中断时
    # total_samples 只是计划数），pending/running 且尚无结果时为 0。
    brief["scope"] = {
        "matched": run.scope_total or run.total_samples,
        "evaluated": len(all_rows),
        "truncated": bool(run.scope_truncated),
        "limit": (run.config_snapshot or {}).get("sample_limit") or 200,
    }
    judge_enabled = bool((run.config_snapshot or {}).get("judge", {}).get("enabled"))
    brief["degraded"] = judge_enabled and judge_unavailable > 0
    brief["degraded_message"] = (
        f"LLM 评审未完成：{judge_unavailable} 条样本评审不可用（未配置 AI Key 或调用失败），本报告仅含规则检查结论。"
        if brief["degraded"]
        else ""
    )
    signatures = [row.judge_results.get("signature") for row in rows if row.judge_results and row.judge_results.get("signature")]
    signature = signatures[0] if signatures and all(item == signatures[0] for item in signatures) else {}
    brief["judge_calibration"] = evaluation_service.judge_calibration_status(db, project_id=run.project_id if run.project_id is not None else -1, signature=signature, target_type=run.target_type if run.target_type != "mixed" else None)
    from app.evaluation.recheck import comparison
    brief["comparison"] = comparison(db, run, all_rows)
    brief["regression_summary"] = evaluation_service.regression_summary(db, project_id=run.project_id)
    return brief


# ---------------- docs/plans/29 阶段 2/3/4：抽样、评审校准、缺陷回灌 ----------------


@router.get(
    "/evaluations/sampling-plan",
    response_model=EvaluationSamplingPlan,
    responses={404: {"model": EvaluationError, "description": "项目不存在"}},
)
def evaluation_sampling_plan(project_id: int, week: str | None = None, db: Session = Depends(get_db)):
    if db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    plan = evaluation_service.build_sampling_plan(db, project_id, week=week)
    plan["items"] = [evaluation_service.blind_placeholder() if item.get("blind") else item for item in plan["items"]]
    return plan


@router.post(
    "/evaluations/sampling",
    response_model=EvaluationRunSummary,
    responses={
        400: {"model": EvaluationError, "description": "本周暂无抽样产出"},
        404: {"model": EvaluationError, "description": "项目不存在"},
    },
)
def create_evaluation_sampling(payload: EvaluationSamplingIn, db: Session = Depends(get_db)):
    if db.get(Project, payload.project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    run, error = evaluation_service.create_sampling_run(
        db, payload.project_id, week=payload.week, judge_enabled=payload.judge_enabled
    )
    if error:
        raise HTTPException(status_code=400, detail=error)
    return _evaluation_run_brief(run)


@router.get("/evaluations/judge-calibration", response_model=EvaluationJudgeCalibration)
def evaluation_judge_calibration(project_id: int | None = None, db: Session = Depends(get_db)):
    return evaluation_service.judge_calibration_status(db, project_id=project_id)


@router.get("/evaluations/regressions", response_model=EvaluationRegressionList, response_model_exclude_unset=True)
def list_regressions(project_id: int | None = None, db: Session = Depends(get_db)):
    return {"items": evaluation_service.list_regressions(db, project_id=project_id)}


@router.post(
    "/evaluations/regressions",
    response_model=EvaluationRegressionConstraint,
    response_model_exclude_unset=True,
    responses={400: {"model": EvaluationError, "description": "回归约束/项目/文档/金标数据集校验失败"}},
)
def create_regression(payload: RegressionIn, db: Session = Depends(get_db)):
    row, error = evaluation_service.create_regression(db, payload)
    if error:
        raise HTTPException(status_code=400, detail=error)
    return row


@router.patch(
    "/evaluations/regressions/{constraint_id}",
    response_model=EvaluationRegressionConstraint,
    response_model_exclude_unset=True,
    responses={
        400: {"model": EvaluationError, "description": "当前金标无可对照原用例"},
        404: {"model": EvaluationError, "description": "回归约束不存在"},
    },
)
def patch_regression(constraint_id: int, payload: RegressionPatchIn, db: Session = Depends(get_db)):
    row, error = evaluation_service.set_regression_status(db, constraint_id, payload.status)
    if error:
        raise HTTPException(status_code=400, detail=error)
    if row is None:
        raise HTTPException(status_code=404, detail="回归约束不存在")
    return row


@router.post("/evaluations/regressions/check", response_model=EvaluationRegressionCheck, response_model_exclude_unset=True)
def check_regressions(project_id: int | None = None, db: Session = Depends(get_db)):
    return evaluation_service.check_regressions(db, project_id=project_id)


@router.get(
    "/evaluations/runs/{run_id}/samples",
    response_model=EvaluationSamplePage,
    response_model_exclude_unset=True,
    responses={404: {"model": EvaluationError, "description": "评测任务不存在"}},
)
def list_evaluation_samples(
    run_id: int,
    overall_status: str | None = None,
    issue: str | None = None,
    q: str = "",
    basis: Literal["explicit", "inferred", "unknown"] | None = None,
    review_filter: Literal["pending", "reviewed", "unreviewed", "needs_info"] | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    # N1-3：入口统一收敛 page/size（page∈[1,MAX_PAGE]，size∈[1,500]）；SQL 分页与 Python 过滤后分页同口径，
    # 响应回显实际生效值；不改为 422。
    page, size = _paginate(page, size)
    run = db.get(EvaluationRun, run_id, options=[defer(EvaluationRun.target_snapshot)])
    if run is None:
        raise HTTPException(status_code=404, detail="评测任务不存在")
    query = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id)
    if overall_status or basis or issue:
        query = query.filter(~evaluation_service.blind_pending_condition())
    if overall_status:
        query = query.filter(EvaluationSampleResult.overall_status == overall_status)
    if basis:
        query = query.filter(EvaluationSampleResult.target_snapshot["reasoning_type"].as_string() == basis)
    query = evaluation_service.filter_sample_keyword(query, q)
    if issue or review_filter:
        # docs/plans/53：issue 过滤必须在分页前生效——旧实现先分页后 Python 过滤，
        # 会导致 total 虚高、翻页漏样本（评测任务样本 ≤500，全量内存过滤是安全的局部修复）
        # docs/plans/56：按「可执行问题码」过滤——skipped/not_applicable 原因不作为缺陷筛选
        rows = query.order_by(EvaluationSampleResult.id).all()
        if issue:
            rows = [row for row in rows if issue in evaluation_service.actionable_issue_codes(row)]
        if review_filter == "pending":
            rows = [row for row in rows if evaluation_service.sample_needs_review(row, sampling=run.source_type == "sampling")]
            # 先处理尚未复核的样本，暂时无法判断的样本留到最后。
            rows.sort(key=lambda row: row.human_review_status == "needs_info")
        elif review_filter == "needs_info":
            rows = [row for row in rows if row.human_review_status == "needs_info"]
        elif review_filter == "reviewed":
            rows = [row for row in rows if row.human_review_status]
        elif review_filter == "unreviewed":
            rows = [row for row in rows if not row.human_review_status]
        total = len(rows)
        items = rows[(page - 1) * size : page * size]
    else:
        total = query.count()
        items = query.order_by(EvaluationSampleResult.id).offset((page - 1) * size).limit(size).all()
    payload = [_evaluation_sample_brief(item) for item in items]
    _attach_prior_reviews(db, payload, items)
    return {"items": payload, "total": total, "page": page, "size": size}


@router.get(
    "/evaluations/runs/{run_id}/samples/{result_id}",
    response_model=EvaluationSampleDetail,
    response_model_exclude_unset=True,
    responses={404: {"model": EvaluationError, "description": "样本结果不存在"}},
)
def get_evaluation_sample(run_id: int, result_id: int, reveal: bool = False, db: Session = Depends(get_db)):
    row = db.query(EvaluationSampleResult).filter(
        EvaluationSampleResult.id == result_id, EvaluationSampleResult.run_id == run_id
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="样本结果不存在")
    brief = _evaluation_sample_brief(row, reveal=reveal)
    _attach_prior_reviews(db, [brief], [row])
    from app.evaluation.context import sample_evidence
    from app.evaluation.recheck import previous_fields
    run = db.get(EvaluationRun, run_id)
    brief["evidence_context"] = sample_evidence(run, row)
    if not reveal and evaluation_service.blind_pending(row):
        brief["evidence_context"].update(requirements=[], rules=[], specs=[], reference=None)
        return brief
    evidence = brief["evidence_context"]
    evidence["reference"] = public_snapshot(evidence.get("reference"))
    changes = previous_fields(db, run, row)
    if changes:
        brief["previous_fields"] = changes
    return brief


@router.patch(
    "/evaluations/runs/{run_id}/samples/{result_id}/review",
    response_model=EvaluationSample,
    responses={404: {"model": EvaluationError, "description": "样本结果不存在"}},
)
def review_evaluation_sample(run_id: int, result_id: int, payload: EvaluationReviewIn, db: Session = Depends(get_db)):
    row = db.query(EvaluationSampleResult).filter(
        EvaluationSampleResult.id == result_id, EvaluationSampleResult.run_id == run_id
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="样本结果不存在")
    before = {"human_review_status": row.human_review_status, "note": row.human_review_note, "duration_minutes": row.human_review_minutes}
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
        before=before,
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
    expected_revision: str | None = None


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
    expected_revision: str | None = None


class BulkReview(BaseModel):
    ids: list[int]
    action: str
    reason: str = ""
    reviewer: str = "system"
    dry_run: bool = False
    expected_revisions: dict[int, str] | None = None
    preview_token: str | None = None


class BulkDelete(BaseModel):
    ids: list[int]
    preview_token: str | None = None
    confirm: bool = False


def _deletion_proof(kind, *groups, confirm, expected):
    try:
        return review_guard.check_deletion(kind, *groups, confirm=confirm, expected=expected)
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc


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
    expected_revision: str | None = None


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


def _check_revision(db, item, expected):
    if expected is None:
        return
    try:
        sources = design_scope.ReviewSources(db, [item] if item is not None else [])
        review_guard.check_revision(item, expected, revision_for=sources.revision)
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc


def _semantic_approval_blocked(db,obj):
    return requirement_rules.semantic_approval_blocked(db, obj)


@router.patch("/testpoints/{point_id}")
def patch_testpoint(point_id: int, payload: PointPatch, db: Session = Depends(get_db)):
    reserve_write(db)
    point = db.get(TestPoint, point_id)
    _check_revision(db, point, payload.expected_revision)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    # 方案 60 F0：stale 测试点禁止通过 PATCH 改复核状态（与 manual-review 409 语义一致）；
    # 只改 priority/expected_behavior/title 等非复核字段仍允许。
    if payload.review_status is not None:
        try:
            review_guard.ensure_not_stale(point, asset_type="测试点")
        except review_guard.ReviewError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if payload.expected_behavior is not None and payload.expected_behavior != point.expected_behavior and "semantic_review" in (point.extra or {}):
        raise HTTPException(status_code=409,detail="已核验预期请通过重新关联／修订预期预演修改")
    if ("semantic_review" in (point.extra or {}) and payload.review_status=="approved"
            and ((payload.description is not None and payload.description != point.description)
                 or (payload.preconditions is not None and payload.preconditions != (point.preconditions or [])))):
        raise HTTPException(status_code=409, detail="测试条件已修改，请保存后重新核验再批准")
    if payload.review_status=="approved" and _semantic_approval_blocked(db,point):
        raise HTTPException(status_code=409,detail="业务语义或原文依据尚未核验，不能直接批准")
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


def _set_api_json(case: TestCase, field: str, value) -> bool:
    # ORM 默认使用 Python 相等性，嵌套的 True/1 与 False/0 也会被判为未改动。
    # 与执行断言共用 JSON 比较，避免快照已变而数据库仍保留原类型。
    if json_equal(getattr(case, field), value):
        return False
    setattr(case, field, value)
    flag_modified(case, field)
    return True


@router.patch("/testcases/{case_id}")
def patch_testcase(case_id: int, payload: CasePatch, db: Session = Depends(get_db)):
    reserve_write(db)
    case = db.get(TestCase, case_id)
    _check_revision(db, case, payload.expected_revision)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    # 方案 60 F0：stale 用例禁止通过 PATCH 改复核状态（与 manual-review 409 语义一致）；
    # 只改 name/request/assertions 等内容字段仍允许。
    if payload.status is not None:
        try:
            review_guard.ensure_not_stale(case, asset_type="用例")
        except review_guard.ReviewError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    if payload.status=="approved" and (_semantic_approval_blocked(db,case) or
          ("semantic_review" in (case.meta or {}) and payload.expected_result is not None and payload.expected_result!=case.expected_result)):
        raise HTTPException(status_code=409,detail="最终预期或原文依据尚未核验，不能直接批准")
    _ensure_allowed(payload.status, CASE_STATUSES, "status")
    _ensure_allowed(payload.level, PRIORITY_LEVELS, "level")
    if case.case_type == "functional" and "semantic_review" in (case.meta or {}):
        if payload.case_type is not None and payload.case_type != case.case_type:
            raise HTTPException(422, "已有原文依据的功能用例不能直接切换用例类型。")
        if any(not isinstance(text, str) for values in (payload.steps, payload.preconditions) for text in values or []):
            raise HTTPException(422, "功能用例的前置条件和步骤请逐行填写文本。")
    if payload.request is not None:
        from app.runner.sequence import validate_config, VariableError
        try:
            validate_config(payload.request)
        except VariableError as exc:
            raise HTTPException(400, str(exc)) from exc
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
    for field in ("request", "assertions"):
        value = getattr(payload, field)
        if value is not None and _set_api_json(case, field, value):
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
        save_manual_version(db, case, payload.reason, recheck=payload.expected_result is not None)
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


def _bulk_review_design(db, payload, model, *, target_key, status_attr, brief):
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="invalid action")
    if not payload.dry_run:
        reserve_write(db)
    rows = db.query(model).filter(model.id.in_(payload.ids), model.deleted_at.is_(None)).all()
    # 失效与来源受阻分开计数。预演与提交重用相同的判定，各自只读取本次请求的来源。
    active = [row for row in rows if not row.stale]
    stale = len(rows) - len(active)
    sources = requirement_rules.ApprovalSources(db, rows)
    if payload.action == "approve":
        active = [row for row in active if not requirement_rules.semantic_approval_blocked(db, row, sources=sources)]
    blocked = len(rows) - len(active) - stale
    try:
        preview = review_guard.check_preview(
            target_key, payload.action, payload.ids, rows, active, dry_run=payload.dry_run,
            expected_revisions=payload.expected_revisions, preview_token=payload.preview_token,
            revision_for=sources.revision,
        )
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    result = {
        **preview,
        "affected": len(active),
        "skipped": len(rows) - len(active),
        **({"skipped_semantic": blocked} if blocked else {}),
        "ids": [row.id for row in active],
        "dry_run": payload.dry_run,
        "needs_review": sum(1 for item in rows if _review_pending(item)),
        "stale": stale,
    }
    if not payload.dry_run:
        for item in active:
            before = brief(item)
            setattr(item, status_attr, "approved" if payload.action == "approve" else "rejected")
            if payload.action == "approve":
                item.locked = True
            record_review(db, target_type=target_key, target_id=item.id, action=payload.action,
                          before=before, after=brief(item), reviewer=payload.reviewer, reason=payload.reason)
        db.commit()
    return result


@router.post("/testpoints/bulk-review")
def bulk_review_points(payload: BulkReview, db: Session = Depends(get_db)):
    return _bulk_review_design(db, payload, TestPoint, target_key="test_point",
                               status_attr="review_status", brief=_point_brief)


@router.post("/testcases/bulk-review")
def bulk_review_cases(payload: BulkReview, db: Session = Depends(get_db)):
    return _bulk_review_design(db, payload, TestCase, target_key="test_case",
                               status_attr="status", brief=_case_brief)


def _review_record_name(row: ReviewRecord) -> str:
    """从审计快照抽取业务名称（方案 60 §5.4 lite 模式）：after 的 name/title 优先；
    after 无 name/title（即使是其它字段非空）时回退 before 的 name/title；两边都没有则返回空串。
    """
    for snapshot in (row.after, row.before):
        if not isinstance(snapshot, dict):
            continue
        for key in ("name", "title"):
            value = snapshot.get(key)
            if isinstance(value, str) and value.strip():
                return value
    return ""


@router.get("/review-records")
def list_review_records(
    target_type: str | None = None,
    target_id: int | None = None,
    limit: int = 50,
    lite: bool = False,
    offset: int = 0,
    db: Session = Depends(get_db),
):
    """审核审计记录：可按对象过滤；不带过滤时返回全局最近记录（工作台「最近操作」用）。

    lite=true（方案 60 §5.4）：只返回 id/target_type/target_id/action/reason/created_at
    + 从快照抽取的 name，避免工作台首屏拉取大段 before/after 快照；非 lite 响应保持原样。

    offset（方案 63）：可选只读翻页偏移，默认 0（不传时查询/响应与旧版逐字节一致）；
    负数按 0 处理；排序固定为 id 倒序，先 offset 再 limit，因此 offset+limit 可翻完整个历史。
    不改变响应形状、字段、排序、过滤与 limit 默认 50/上限 200 的语义。
    """
    limit = min(max(int(limit or 10), 1), MAX_LIST_LIMIT)
    offset = max(int(offset or 0), 0)
    query = db.query(ReviewRecord)
    if target_type:
        query = query.filter(ReviewRecord.target_type == target_type)
    if target_id is not None:
        query = query.filter(ReviewRecord.target_id == target_id)
    rows = query.order_by(ReviewRecord.id.desc()).offset(offset).limit(limit).all()
    if lite:
        return [
            {
                "id": row.id,
                "target_type": row.target_type,
                "target_id": row.target_id,
                "action": row.action,
                "reason": row.reason,
                "created_at": row.created_at,
                "name": _review_record_name(row),
            }
            for row in rows
        ]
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
    expected_revision: str | None = None
    reviewer: str = "system"
    reason: str = ""


def _diff_snapshots(before: dict, after: dict) -> dict:
    changes = {}
    for field in CASE_FIELDS:
        if not json_equal(before.get(field), after.get(field)):
            changes[field] = {"from": before.get(field), "to": after.get(field)}
    return changes


@router.get("/testcases/{case_id}/versions")
def list_case_versions(case_id: int, include_snapshot: bool = True, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None:
        raise HTTPException(status_code=404, detail="test case not found")
    from sqlalchemy.orm import defer
    query = db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id)
    if not include_snapshot:
        query = query.options(defer(TestCaseVersion.snapshot))
    rows = query.order_by(TestCaseVersion.version.asc()).all()
    return [
        {
            "version": row.version,
            "change_source": row.change_source,
            "reason": row.reason,
            **({"snapshot": row.snapshot} if include_snapshot else {}),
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
    reserve_write(db)
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    _check_revision(db, case, payload.expected_revision)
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
        if field not in snapshot:
            continue
        if field in ("request", "assertions"):
            _set_api_json(case, field, snapshot[field])
        else:
            setattr(case, field, snapshot[field])
    if case.case_type == "functional" and "semantic_review" in (case.meta or {}):
        functional_casegen.recheck_manual_expectation(db, case)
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
        if not active and params.get("include_cases"):
            try:
                design_scope.guard_generation(db, document.id, params, first=True)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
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


def _mark_job_start_failed(db: Session | None, job: AiJob, exc: Exception) -> None:
    """后台任务启动失败收敛：任务落 failed、清理线程注册，释放 running 并发额度。"""
    job_id = job.id
    job_governance.unregister_thread(job_id)
    session = db or object_session(job)
    if session is None:
        logger.error("后台任务启动失败但无可用会话收敛（job_id=%s, error=%s）", job_id, exc)
        return
    try:
        session.rollback()
    except Exception:  # noqa: BLE001
        pass
    message = f"后台任务启动失败：{exc}"[:500]

    def _reapply(target_session):
        target = target_session.get(AiJob, job_id) if job_id is not None else None
        if target is None or target.status != "running":
            return
        target.status = "failed"
        target.error_code = "start_failed"
        target.error = message
        target.finished_at = datetime.utcnow()

    try:
        target = session.get(AiJob, job_id) if job_id is not None else None
        if target is None:
            target = job
        target.status = "failed"
        target.error_code = "start_failed"
        target.error = message
        target.finished_at = datetime.utcnow()
        # 启动失败收敛是短写操作：与取消/恢复一致，遇到 SQLite 写锁时重放状态后重试提交。
        from app.core.db import commit_with_retry

        commit_with_retry(session, reapply=_reapply)
    except Exception:  # noqa: BLE001
        logger.exception("后台任务启动失败收敛写入失败（job_id=%s），请关注是否遗留 running 任务", job_id)
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass


def _start_job_thread(job: AiJob, db: Session | None, target, args=(), kwargs=None) -> None:
    """统一启动后台线程；启动失败时收敛任务并抛出明确错误（不返回裸 500 文本）。"""
    try:
        job_governance.start_background_thread(job, target, args or (), kwargs or {})
    except Exception as exc:  # noqa: BLE001
        _mark_job_start_failed(db, job, exc)
        raise HTTPException(status_code=500, detail=f"后台任务启动失败：{exc}") from exc


def _runner_spec(job: AiJob) -> tuple:
    """返回 (target, args, kwargs)；不支持的遗留/未知类型在创建任务前即可预检。"""
    params = job.params or {}
    job_type = job.type
    if job_type == "point_gen":
        return (
            testpoint_service.run_generation_job,
            (job.id, params.get("document_id")),
            {
                "use_schemathesis": params.get("use_schemathesis", True),
                "use_llm": params.get("use_llm", True),
                "prefix": params.get("prefix"),
                "method": params.get("method"),
                "limit": params.get("limit"),
            },
        )
    if job_type == "case_gen":
        return (
            casegen_service.run_generation_job,
            (job.id, params.get("document_id")),
            {
                "use_llm": params.get("use_llm", True),
                "point_ids": params.get("point_ids"),
                "prefix": params.get("prefix"),
                "method": params.get("method"),
                "limit": params.get("limit"),
            },
        )
    if job_type == "functional_case":
        return (functional_casegen.run_generation_job, (job.id, params.get("test_point_ids") or []), {})
    if job_type == "requirement_testpoint":
        return (requirement_rules.run_requirement_testpoint_job, (job.id, params.get("requirement_id")), {})
    if job_type == "requirement_review":
        return (requirement_service.run_review_job, (job.id, params.get("requirement_id")), {})
    if job_type == "requirement_resplit":
        return (
            requirement_service.run_resplit_job,
            (job.id, params.get("requirement_id"), params.get("note") or "", bool(params.get("reopen"))),
            {},
        )
    if job_type == "requirement_testpoint_bulk":
        return (_run_bulk_testpoint_generation, (job.id, params.get("requirement_ids") or []), {})
    if job_type == "ambiguity_review":
        return (ambiguity_detector.run_ambiguity_review_job, (job.id, params.get("document_id")), {})
    if job_type == "consistency_review":
        return (
            consistency_service.run_consistency_job,
            (job.id, params.get("document_id")),
            {"use_llm": params.get("use_llm", True)},
        )
    if job_type == "e2e_case_draft":
        from app.e2e import case_draft

        return (case_draft.run_case_draft_job, (job.id, params.get("items") or []), {})
    if job_type == "requirement_analysis":
        return (
            requirement_service.run_analysis_job,
            (
                job.id,
                params.get("document_id"),
                params.get("retry_chunk_indexes"),
                not bool(params.get("skip_cache", False)),
            ),
            {},
        )
    raise ValueError(f"unsupported background job type: {job_type}")


def _spawn_runner(job: AiJob, db: Session | None = None) -> None:
    """v1.2 T1-3/T1-5：统一注册并启动后台 runner。

    启动失败不得留下无人执行的 running 任务：先把任务落 failed（error_code=start_failed）
    并清理线程注册，再返回带明确 detail 的 500；调用方无需重复处理。
    """
    session = db or object_session(job)
    try:
        target, args, kwargs = _runner_spec(job)
    except Exception as exc:  # noqa: BLE001
        _mark_job_start_failed(session, job, exc)
        raise HTTPException(status_code=500, detail=f"后台任务启动失败：{exc}") from exc
    _start_job_thread(job, session, target, args, kwargs)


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


def _job_brief(job: AiJob) -> JobBrief:
    """任务响应唯一构造点：字段/类型以 `app.schemas.jobs.JobBrief` 为契约（A1 试点）。"""
    return JobBrief(
        id=job.id,
        type=job.type,
        status=job.status,
        # v1.2 T1-1：规范状态（映射层，旧值兼容并存）
        status_norm=job_governance.normalize_status(job.status),
        stage=(job.result or {}).get("stage") or job.current_stage,  # result.stage 由 runner 持续更新；current_stage 为兜底
        progress=job.progress,
        params=job.params,
        result=job.result,
        prompt_version=job.prompt_version,
        error=job.error,
        error_code=job.error_code,
        retry_count=job.retry_count or 0,
        heartbeat_at=job.heartbeat_at,
        cancel_requested_at=job.cancel_requested_at,
        created_at=job.created_at,
        updated_at=job.updated_at,
        is_stalled=_job_is_stalled(job),
        finished_at=job.finished_at,
    )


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
            _spawn_runner(job, db)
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
        if isinstance(exc, design_scope.SourceChanged):
            raise HTTPException(409, str(exc)) from exc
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
            _spawn_runner(job, db)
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


@router.get(
    "/jobs/{job_id}",
    response_model=JobBrief,
    responses={404: {"model": JobError, "description": "任务不存在"}},
)
def get_job(job_id: int, db: Session = Depends(get_db)):
    job = db.get(AiJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    return _job_brief(job)


@router.get("/jobs", response_model=list[JobBrief])
def list_jobs(limit: int = 20, db: Session = Depends(get_db)):
    limit = min(max(int(limit or 1), 1), MAX_LIST_LIMIT)
    jobs = db.query(AiJob).order_by(AiJob.id.desc()).limit(limit).all()
    return [_job_brief(job) for job in jobs]


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=JobBrief,
    responses={
        404: {"model": JobError, "description": "任务不存在"},
        409: {"model": JobError, "description": "任务不在运行中，无法取消"},
    },
)
def cancel_job_endpoint(job_id: int, db: Session = Depends(get_db)):
    """v1.2 T1-4：请求取消运行中任务（协作式：runner 在块/条目边界响应，已发出的 LLM 调用等其返回）。"""
    job = db.get(AiJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="job not found")
    if job.status != "running":
        raise HTTPException(status_code=409, detail=f"任务不在运行中（status={job.status}），无法取消")
    if job.cancel_requested_at is None:
        # docs/plans/56 P0：lock 重试必须重放状态变更（rollback 会撤销修改，裸重试会提交空事务）
        def _reapply(session):
            target = session.get(AiJob, job_id)
            if target is not None and target.cancel_requested_at is None:
                target.cancel_requested_at = datetime.utcnow()

        job.cancel_requested_at = datetime.utcnow()
        # docs/plans/55：取消写操作对 database is locked 重试（长生成线程持有写锁时不再直接失败）
        from app.core.db import commit_with_retry

        commit_with_retry(db, reapply=_reapply)
    return _job_brief(db.get(AiJob, job_id))


_RETRY_START_LOCK = threading.Lock()


@router.post(
    "/jobs/{job_id}/retry",
    response_model=JobRetryResponse,
    response_model_exclude_unset=True,
    responses={
        404: {"model": JobError, "description": "任务不存在"},
        409: {
            "model": JobError,
            "description": "任务运行中/状态或类型不支持重试/参数无法重试/已达最大重试次数",
        },
        500: {
            "model": JobError,
            "description": "重试任务启动失败（子任务已落 failed，不占用 running 并发）",
        },
    },
)
def retry_job_endpoint(job_id: int, db: Session = Depends(get_db)):
    """v1.2 T1-4：对终态任务创建重试任务（同类型同参数，retry_count+1 参与幂等键）。

    running 且 stalled（僵尸）的任务先落 failed（error_code=stalled）再重试；
    其余 running 任务 409；重试次数达上限 409。生成类重试靠业务指纹幂等，不会重复建资产。
    创建前预检执行器与参数；启动失败时子任务收敛为 failed（error_code=start_failed），
    不留 running 孤儿，并返回明确 500 JSON 错误。
    """
    # 单进程内串行化 retry 的「状态判定 → 创建 → 启动」窗口：并发重复重试时，后到请求在
    # 先到请求完成启动/收敛后再做幂等判定，避免撞上已快速 failed 的冲突行产生裸 500，
    # 也避免复用响应指向刚启动失败的子任务；先到成功时后到仍正常复用同一活跃重试。
    with _RETRY_START_LOCK:
        return _retry_job_locked(job_id, db)


def _retry_job_locked(job_id: int, db: Session):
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
    if job.params is not None and not isinstance(job.params, dict):
        raise HTTPException(status_code=409, detail="任务参数格式异常，无法重试")
    # 创建子任务前先预检执行器，避免「已落 running 才发现类型不支持」留下孤儿。
    try:
        _runner_spec(job)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=f"当前任务类型（{job.type}）不支持重试") from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=409, detail="任务参数无法用于重试") from exc

    resource_type = job.resource_type
    resource_id = job.resource_id
    input_fingerprint = job.input_fingerprint
    if job.type == "requirement_analysis":
        document_id = (job.params or {}).get("document_id")
        if not isinstance(document_id, int) or isinstance(document_id, bool) or document_id <= 0:
            raise HTTPException(status_code=409, detail="任务参数缺少有效 document_id，无法重试")
        # 历史分析任务未写 resource/fingerprint；仅给新重试子任务派生稳定键，
        # 让同一父任务的活跃重试沿用唯一索引复用，避免重复点击并行启动多个分析。
        resource_type = "document"
        resource_id = document_id
        if not input_fingerprint:
            input_fingerprint = f"analysis-retry:{job.id}:doc:{document_id}"

    new_job, created = job_governance.create_job(
        db,
        job_type=job.type,
        params=job.params,
        resource_type=resource_type,
        resource_id=resource_id,
        input_fingerprint=input_fingerprint,
        config_snapshot=job.config_snapshot,
        prompt_version=job.prompt_version,
        retry_of=job.id,
    )
    if not created:
        # response_model_exclude_unset=True：构造实例时显式传 reused，保留历史「复用才返回该键」语义。
        return JobRetryResponse(job_id=new_job.id, status="running", retry_of=job_id, reused=True)
    _spawn_runner(new_job, db)
    return JobRetryResponse(job_id=new_job.id, status="running", retry_of=job_id)


class AnalyzeIn(BaseModel):
    expected_version: StrictInt | None = Field(None, gt=0, le=2**53-1)
    expected_project_id: StrictInt | None = Field(None, gt=0, le=2**53-1)
    dry_run: bool = False
    wait: bool = False
    retry_failed: bool = False
    resume: bool = False
    restart: bool = False
    # 跳过 LLM 缓存强制重抽：接口/服务/抽取三层透传 use_cache；成功结果仍回写缓存
    skip_cache: bool = False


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
    expected_revision: str | None = None


class ClarificationPatch(BaseModel):
    status: str


def _requirement_brief(requirement: Requirement, sources=None) -> dict:
    meta = requirement.meta or {}
    section = (meta.get("preparation") or {}).get("section")
    return {
        **({"preparation_line": section["line"]} if isinstance(section, dict) and type(section.get("line")) is int else {}),
        **({"review_revision": sources.revision(requirement)} if sources else {}),
        "id": requirement.id,
        "preparation_mode": (meta.get("preparation") or {}).get("mode"),
        "source_section": (meta.get("preparation") or {}).get("source_section"),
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
        .join(Requirement, Requirement.id == TestPoint.requirement_id)
        .filter(TestPoint.project_id.is_not_distinct_from(Requirement.project_id))
        .filter(TestPoint.requirement_id.in_(ids), TestPoint.deleted_at.is_(None))
        .group_by(TestPoint.requirement_id)
        .all()
    )
    case_counts = dict(
        db.query(TestCase.requirement_id, func.count(TestCase.id))
        .join(Requirement, Requirement.id == TestCase.requirement_id)
        .filter(TestCase.project_id.is_not_distinct_from(Requirement.project_id))
        .filter(TestCase.requirement_id.in_(ids), TestCase.deleted_at.is_(None))
        .group_by(TestCase.requirement_id)
        .all()
    )
    # 待处理质疑点/澄清数量（列表页徽标用）。
    # 方案 60 §10：徽标纳入 general（6 类 open，排除 resolved/closed），与详情抽屉展示口径一致；
    # /api/clarifications/summary 的待办口径仍只含 5 kind（general 由聚合端点单列 general_open）。
    clarification_counts = dict(
        db.query(Clarification.requirement_id, func.count(Clarification.id))
        .filter(
            Clarification.requirement_id.in_(ids),
            or_(
                Clarification.kind.in_(list(CLARIFICATION_KINDS)),
                Clarification.kind.is_(None),  # 历史行 kind 为空时对外按 general 展示
            ),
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
            "has_unresolved_conflict": has_unresolved(get_conflicts(item)),
        }
        for item in items
    }


def _requirement_with_links(db: Session, requirement: Requirement) -> dict:
    brief = _requirement_brief(requirement, design_scope.ReviewSources(db, [requirement]))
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
        "stale": bool(rule.stale),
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


def _start_analysis_thread(
    job: AiJob,
    db: Session,
    document_id: int,
    retry_chunk_indexes: list[int] | None,
    use_cache: bool = True,
) -> None:
    """分析任务后台启动：复用统一启动助手，失败时落 failed 并释放额度。"""
    _start_job_thread(
        job,
        db,
        requirement_service.run_analysis_job,
        (job.id, document_id, retry_chunk_indexes, use_cache),
        {},
    )


def _resume_job(db: Session, job: AiJob) -> AiJob:
    job.status = "running"
    job.error = ""
    job.error_code = None  # 续跑清掉上一次失败/启动失败的陈旧错误码（A1 契约暴露 error_code）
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
    scope = payload.model_dump(include={"expected_project_id", "expected_version"}, exclude_none=True)
    try:
        design_scope.guard_generation(db, document_id, scope)
    except design_scope.SourceChanged as exc:
        raise HTTPException(409, str(exc)) from exc
    retry_chunk_indexes: list[int] | None = None
    if payload.retry_failed:
        retry_chunk_indexes = _latest_failed_chunks(db, document_id)
        if not retry_chunk_indexes:
            return {"job_id": None, "status": "nothing_to_retry", "stats": {}}
    if payload.dry_run or payload.wait:
        try:
            stats = requirement_service.analyze_document(
                db,
                document,
                dry_run=payload.dry_run,
                retry_chunk_indexes=retry_chunk_indexes,
                use_cache=not payload.skip_cache,
            )
        except design_scope.SourceChanged as exc:
            raise HTTPException(409, str(exc)) from exc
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
            # 续跑沿用任务创建时的口径（params 已固化 skip_cache），避免中途改勾选导致同一任务混用缓存策略
            _start_analysis_thread(
                target,
                db,
                document_id,
                retry_chunk_indexes,
                use_cache=not bool((target.params or {}).get("skip_cache", False)),
            )
            return {"job_id": target.id, "status": "resumed", "stats": {}}

        job = AiJob(
            type="requirement_analysis",
            status="running",
            params={
                "document_id": document_id,
                "expected_version": document.version,
                "expected_project_id": document.project_id,
                "retry_chunk_indexes": retry_chunk_indexes,
                "skip_cache": bool(payload.skip_cache),
            },
            prompt_version=get_prompt_version(),
            updated_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        _start_analysis_thread(job, db, document_id, retry_chunk_indexes, use_cache=not payload.skip_cache)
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
    clarification_kind: str | None = None,
    clarification_status: str | None = None,
    stale: bool | None = None,
    ids: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
    sort: Literal["review", "recent"] = "review",
):
    page, size = _paginate(page, size)
    # 方案 60 §5.3 收口：URL 约定「全部视图」字面量 all → API 层等同不筛选（前端仍映射为不发参数；
    # 空串同样不筛选）；review_status 其它非法值保持现状（按字面过滤，不新增 400，避免破坏兼容）。
    if review_status == "all":
        review_status = None
    if clarification_kind == "all":
        clarification_kind = None
    if reasoning_type is not None and reasoning_type not in ("explicit", "inferred", "unknown"):
        raise HTTPException(status_code=400, detail="reasoning_type 仅支持 explicit/inferred/unknown")
    # 方案 60 §5.3：按质疑点类型/状态筛选（筛选「存在该 kind/status 质疑点」的需求，与其它条件正交）
    if clarification_kind is not None and clarification_kind not in CLARIFICATION_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"clarification_kind 仅支持 {'/'.join(CLARIFICATION_KINDS)}",
        )
    if clarification_status is not None and clarification_status not in CLARIFICATION_FILTER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"clarification_status 仅支持 {'/'.join(CLARIFICATION_FILTER_STATUSES)}",
        )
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
        clarification_kind=clarification_kind,
        clarification_status=clarification_status,
        stale=stale,
        ids=id_list,
        sort=sort,
        page=page,
        size=size,
    )
    links = _requirement_links(db, items)
    sources = design_scope.ReviewSources(db, items)
    payload = []
    for item in items:
        brief = _requirement_brief(item, sources)
        brief.update(links.get(item.id, {}))
        payload.append(brief)
    return {"items": payload, "total": total, "page": page, "size": size}


@router.post("/requirements/bulk-delete")
def bulk_delete_requirements(payload: BulkDelete, db: Session = Depends(get_db)):
    try:
        result = requirement_service.bulk_delete(db, payload.ids, confirm=payload.confirm, preview_token=payload.preview_token)
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    if result.get("blocked"):
        raise HTTPException(status_code=409, detail={"code": "SCENARIO_REFERENCED_BY_SUITE", "message": "下游用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除", "blockers": result.get("blockers")})
    return result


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
    _spawn_runner(job, db)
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
    _spawn_runner(job, db)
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
    _spawn_runner(job, db)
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
    _spawn_runner(job, db)
    return {"job_id": job.id, "status": "running", "type": "consistency_review"}


@router.get("/requirements/{requirement_id}")
def get_requirement(requirement_id: int, db: Session = Depends(get_db)):
    data = requirement_service.get_requirement(db, requirement_id)
    if data is None:
        raise HTTPException(status_code=404, detail="requirement not found")
    requirement = data["requirement"]
    # 抽取附注不等于正式待办。已进入澄清表的（含已处理）不再重复提示。
    answers = {}
    review_notes = []
    questions = None
    preparation_info = (requirement.meta or {}).get("preparation") or {}
    if preparation_info:
        questions = {"state": "unavailable", "items": []}
        if requirement.project_id and preparation_info.get("version_id"):
            try:
                draft = preparation_store.detail(db, requirement.project_id, requirement.id)
            except HTTPException:
                # 快照不可核实时仍能读需求，不能把旧答复当作本次确认的依据。
                pass
            else:
                review_notes = draft["review_notes"]
                questions = preparation_store.review_questions(requirement, data["clarifications"], draft)
                if draft["can_reuse"]:
                    answers = preparation_store.linked_answers(requirement, data["clarifications"])
    tracked = {item.question.strip() for item in data["clarifications"]}
    notes = dict.fromkeys(note.strip() for note in requirement.clarifications or []
                          if isinstance(note, str) and note.strip() and note.strip() not in tracked)
    return {
        "requirement": {
            **_requirement_with_links(db, requirement),
            "preparation_children": preparation_store.children(db, requirement.project_id, requirement.id),
            "user_story": ((requirement.meta or {}).get("preparation") or {}).get("user_story", ""),
            "review_notes": review_notes,
            **({"preparation_questions": questions} if questions else {}),
            "analysis_notes": list(notes),
            "pending_conflicts": [
                {"id": item["id"], "reason": item["reason"]}
                for item in get_conflicts(requirement) or []
                if not item.get("acked") and item.get("id") and item.get("reason")
            ],
            "split_into": _requirement_split_children(db, requirement),
            "semantic_review":(requirement.meta or {}).get("semantic_review"),
        },
        # docs/plans/17 体验优化 C：规则 brief 携带规则级证据（业务规则表证据列）
        "rules": [
            {**_rule_brief(item), "evidence": [_evidence_brief(row) for row in data["rule_evidence"].get(item.id, [])]}
            for item in data["rules"]
        ],
        "evidence": [_evidence_brief(item) for item in data["evidence"]],
        "clarifications": [
            {**_clarification_brief(item), **({"preparation_answer": answers[item.id]} if item.id in answers else {})}
            for item in data["clarifications"]
        ],
    }


class SemanticClassificationIn(BaseModel):
    evidence_id: StrictInt
    document_version_id: StrictInt
    clause_start: StrictInt
    kind: Literal["target","current","inferred","clarify"]
    reason: str = Field(min_length=1,max_length=500)
    approval_basis: str = Field(default="",max_length=1000)


@router.post("/requirements/{requirement_id}/semantic-classification")
def classify_requirement_evidence(requirement_id:int,payload:SemanticClassificationIn,db:Session=Depends(get_db)):
    """Audit a human assessment without overwriting source evidence or approval history."""
    if db.connection().dialect.name=="sqlite" and not db.connection().connection.driver_connection.in_transaction:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    req=db.get(Requirement,requirement_id,populate_existing=True)
    if req is None or req.deleted_at:
        raise HTTPException(status_code=404,detail="需求不存在")
    if (req.stale or req.document_version_id!=payload.document_version_id
            or requirement_rules.document_changed(db, req)):
        raise HTTPException(status_code=409,detail="需求原文版本已变更，请刷新")
    meta=dict(req.meta or {})
    semantic=dict(meta.get("semantic_review") or {})
    rows=[row for row in semantic.get("source_classifications",[]) if row.get("evidence_id")==payload.evidence_id]
    evidence=db.get(Evidence,payload.evidence_id,populate_existing=True)
    if (len(rows)!=1 or evidence is None or evidence.document_id!=req.document_id
        or evidence.document_version_id!=req.document_version_id or evidence.project_id!=req.project_id):
        raise HTTPException(status_code=409,detail="原文证据已变更或归属不一致")
    from app.requirement.semantic_review import classify_clauses, digest
    owner = db.get(BusinessRule, evidence.target_id) if evidence.target_type == "business_rule" else None
    if not ((evidence.target_type == "requirement" and evidence.target_id == req.id)
            or (owner is not None and owner.requirement_id == req.id and owner.project_id == req.project_id
                and not owner.stale and owner.superseded_by is None)):
        raise HTTPException(status_code=409, detail="原文证据已不属于当前需求")
    if (rows[0].get("target_type", evidence.target_type) != evidence.target_type
            or rows[0].get("target_id", evidence.target_id) != evidence.target_id
            or rows[0].get("clauses") != classify_clauses(evidence.quote)):
        raise HTTPException(status_code=409, detail="原文或分类策略已变更，请重新分析后确认")
    clauses=[clause for clause in rows[0].get("clauses",[]) if clause.get("start")==payload.clause_start]
    if len(clauses)!=1 or not payload.reason.strip():
        raise HTTPException(status_code=400,detail="请指定原文子句并填写理由")
    original=clauses[0]
    if payload.kind=="target" and original["kind"]!="target" and not payload.approval_basis.strip():
        raise HTTPException(status_code=400,detail="将非目标原句确认为目标需补充审批依据")
    key=f"{evidence.id}:{payload.clause_start}"
    overrides=dict(semantic.get("manual_classifications") or {})
    previous=overrides.get(key,{"kind":original["kind"]})
    update={"evidence_digest":digest(evidence.quote),"kind":payload.kind,"source_kind":original["kind"],"evidence_id":evidence.id,
            "document_version_id":req.document_version_id,"clause_start":payload.clause_start,
            "reason":payload.reason.strip(),"approval_basis":payload.approval_basis.strip()}
    overrides[key]=update
    semantic["manual_classifications"]=overrides
    req.meta={**meta,"semantic_review":semantic}
    record_review(db,target_type="requirement",target_id=req.id,action="update",before=previous,
                  after={"operation":"semantic_classification",**update},reviewer="ui",reason=payload.reason)
    db.commit()
    return update


@router.patch("/requirements/{requirement_id}")
def update_requirement(requirement_id: int, payload: RequirementPatch, db: Session = Depends(get_db)):
    _ensure_allowed(payload.review_status, REQUIREMENT_STATUSES, "review_status")
    _ensure_allowed(payload.priority, PRIORITY_LEVELS, "priority")
    try:
        requirement = requirement_service.update_requirement(
            db, requirement_id, payload.model_dump(exclude_unset=True), reviewer=payload.reviewer
        )
    except review_guard.ReviewError as exc:
        # 方案 60 F0：stale 需求禁止单条复核（与 manual-review 409 语义一致）
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if requirement is None:
        raise HTTPException(status_code=404, detail="requirement not found")
    return _requirement_brief(requirement, design_scope.ReviewSources(db, [requirement]))


@router.delete("/requirements/{requirement_id}")
def delete_requirement(requirement_id: int, confirm: bool = False, db: Session = Depends(get_db),
                       preview_token: str | None = None):
    try:
        result = requirement_service.delete_requirement(db, requirement_id, confirm=confirm, preview_token=preview_token)
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
    if result.get("blocked"):
        raise HTTPException(status_code=409, detail={"code": "SCENARIO_REFERENCED_BY_SUITE", "message": "下游用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除", "blockers": result.get("blockers")})
    return result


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
            expected_revisions=payload.expected_revisions,
            preview_token=payload.preview_token,
        )
    except review_guard.ReviewError as exc:
        raise HTTPException(409, str(exc)) from exc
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
    if action=="approve" and target_key in ("test_point","test_case") and _semantic_approval_blocked(db,obj):
        raise HTTPException(status_code=409,detail="业务语义或原文依据尚未核验，不能直接批准")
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
    reserve_write(db)
    requirement = db.get(Requirement, requirement_id)
    _check_revision(db, requirement, payload.expected_revision)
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
    reserve_write(db)
    point = db.get(TestPoint, point_id)
    _check_revision(db, point, payload.expected_revision)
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
    reserve_write(db)
    case = db.get(TestCase, case_id)
    _check_revision(db, case, payload.expected_revision)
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


ExportIds = Annotated[
    list[Annotated[StrictInt, Field(gt=0, le=2**53-1)]],
    Field(min_length=1, max_length=200),
]


class ExportExcelIn(BaseModel):
    project_id: StrictInt | None = Field(default=None, ge=-1, le=2**53-1)
    statuses: list[Literal["approved"]] = ["approved"]
    case_type: Literal["api", "functional", "all"] = "functional"
    preview_token: str | None = None
    expected_revisions: dict[int, str] | None = None
    # docs/plans/24 B4：跟随列表筛选（需求/测试点）共同作用于导出与失效跳过统计
    requirement_id: StrictInt | None = Field(default=None, gt=0, le=2**53-1)
    test_point_id: StrictInt | None = Field(default=None, gt=0, le=2**53-1)
    api_document_id: StrictInt | None = Field(default=None, gt=0, le=2**53-1)
    test_point_ids: ExportIds | None = None
    case_ids: ExportIds | None = None
    requirement_document_id: StrictInt | None = Field(default=None, gt=0, le=2**53-1)
    requirement_ids: ExportIds | None = None


def _testpoint_brief(point: TestPoint, api_document_id: int | None = None) -> dict:
    return {
        "id": point.id,
        "api_spec_id": point.api_spec_id,
        "api_document_id": api_document_id,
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


def _testcase_brief(case: TestCase, *, include_payload: bool = True) -> dict:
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
        **({"request": case.request, "assertions": case.assertions} if include_payload else {}),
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
    except requirement_rules.GenerationSourceChanged as exc:
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        job.status = "failed"
        job.error = str(exc)
        job.finished_at = datetime.utcnow()
        db.commit()
        raise HTTPException(status_code=500, detail=f"{job_type} failed: {exc}") from exc

    functional_casegen.finalize_generation_job(job, stats)
    db.commit()
    return {"job_id": job.id, "stats": stats}


def _with_review_hint(db: Session, item, brief: dict, sources):
    # Read the same blocker as the detail drawer. Every decision is revalidated on submit.
    brief["review_revision"] = sources.revision(item)
    if not isinstance(sources, requirement_rules.ApprovalSources):
        return brief
    brief["has_unresolved_conflict"] = has_unresolved(get_conflicts(item))
    if not item.stale:
        issue = requirement_rules.semantic_approval_issue(db, item, sources=sources)
        if issue:
            brief["approval_blocker"] = issue["reason"]
            # A pending point uses the same issue code. Only link a requirement
            # when that requirement is the blocker, using the same read snapshot.
            req = sources.requirements.get(item.requirement_id)
            doc = sources.documents.get(item.requirement_id)
            # 仅从直接上传的同一份文档继续起草。保留旧版审核结果及其拦截，不改变历史资产。
            if req and doc and (req.project_id and req.project_id == item.project_id == doc.project_id
                    and not doc.deleted_at and not req.deleted_at and not req.stale and doc.linked
                    and doc.version and 0 < doc.linked < doc.version):
                info = req.meta.get("preparation") if isinstance(req.meta, dict) else None
                if (isinstance(info, dict) and info.get("version_id") == req.document_version_id
                        and info.get("document_origin") == {"document_id":doc.doc_id, "version":doc.linked}):
                    brief["newer_document"] = dict(document_id=doc.doc_id, previous=doc.linked, current=doc.version)
            brief["approval_requirement_document_id"] = (
                doc.doc_id if issue["code"] == "UPSTREAM_REVIEW" and req and doc
                and req.review_status == "needs_review" and req.project_id == item.project_id
                and doc.project_id == req.project_id and doc.deleted_at is None else None
            )
    return brief


@router.get("/testpoints")
def list_testpoints(
    project_id: int | None = None,
    requirement_id: int | None = None,
    requirement_ids: str | None = None,
    review_status: str | None = None,
    stale: bool | None = None,
    source: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
    api_document_id: Annotated[int | None, Query(gt=0, le=2**53-1)] = None,
    requirement_document_id: Annotated[int | None, Query(gt=0, le=2**53-1)] = None,
    include_reviewability: bool = False,
    ids: str | None = None,
):
    page, size = _paginate(page, size)
    query = db.query(TestPoint).filter(TestPoint.deleted_at.is_(None))
    if ids is not None:
        query = query.filter(TestPoint.id.in_(_case_filter_ids(ids, "ids")))
    if requirement_document_id:
        query = query.filter(design_scope.requirement_filter(TestPoint, requirement_document_id))
    if api_document_id:
        query = query.filter(design_scope.point_filter(api_document_id))
    if project_id == -1:
        query = query.filter(TestPoint.project_id.is_(None))
    elif project_id:
        query = query.filter(TestPoint.project_id == project_id)
    if source:
        # docs/plans/55：来源筛选（需求模板/AI 补充/规则推导/接口模糊测试），白名单校验
        allowed_sources = ("requirement", "llm", "rule", "schemathesis")
        if source not in allowed_sources:
            raise HTTPException(status_code=400, detail=f"source 仅支持 {', '.join(allowed_sources)}")
        query = query.filter(TestPoint.source == source)
    if requirement_id:
        query = query.filter(TestPoint.requirement_id == requirement_id)
    if requirement_ids:
        try:
            rid_list = [int(part) for part in requirement_ids.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="requirement_ids 格式错误，应为逗号分隔的整数")
        if rid_list:
            query = query.filter(TestPoint.requirement_id.in_(rid_list))
    if review_status and review_status != "all":
        # 方案 60 §5.3 收口：字面 all 表示「全部视图」→ 不筛选（空串同样不筛选；未审分组以外的值按字面过滤）
        query = query.filter(review_guard.status_filter(TestPoint.review_status, review_status))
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
    review_sources = (requirement_rules.ApprovalSources if include_reviewability else design_scope.ReviewSources)(db, items)
    sources = {key: value[0] for key, value in review_sources.contracts.items()}
    rows = [_with_review_hint(db, item, _testpoint_brief(item, sources.get(item.id)), review_sources)
            for item in items]
    if include_reviewability and rows:
        counts = dict(db.query(TestCase.test_point_id, func.count(TestCase.id))
                      .join(TestPoint, TestPoint.id == TestCase.test_point_id)
                      .filter(TestCase.test_point_id.in_([item.id for item in items]),
                              TestCase.project_id.is_not_distinct_from(TestPoint.project_id),
                              TestCase.deleted_at.is_(None)).group_by(TestCase.test_point_id).all())
        for row in rows:
            row["case_count"] = counts.get(row["id"], 0)
    return {"items": rows, "total": total, "page": page, "size": size}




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
    _spawn_runner(job, db)
    return {"job_id": job.id, "status": "running", "stats": {}}

@router.post("/testpoints/bulk-delete")
def bulk_delete_testpoints(payload: BulkDelete, db: Session = Depends(get_db)):
    if payload.confirm:
        reserve_write(db)
    points = db.query(TestPoint).filter(TestPoint.id.in_(payload.ids), TestPoint.deleted_at.is_(None)).all()
    now = datetime.utcnow()
    point_ids = [point.id for point in points]
    cases = (
        db.query(TestCase).filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None)).all()
        if point_ids
        else []
    )
    preflight = source_links.preflight_case_delete(db, cases)
    affected = {"testpoints_removed": len(points), "cases_removed": len(cases)}
    if preflight["scenarios"]:
        affected["scenarios_removed"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        if payload.confirm:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SCENARIO_REFERENCED_BY_SUITE",
                    "message": "下游用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除",
                    "blockers": preflight["blockers"],
                },
            )
        return {"requires_confirm": True, "affected": affected, "blockers": preflight["blockers"]}
    proof = _deletion_proof("testpoints", points, cases, preflight["scenarios"],
                            confirm=payload.confirm, expected=payload.preview_token)
    if not payload.confirm:
        return {"requires_confirm": True, "affected": affected, "blockers": [], **proof}
    for point in points:
        point.deleted_at = now
    source_links.soft_delete_case_chain(db, cases, now)
    db.commit()
    return {"deleted": True, "affected": affected}

@router.get("/testpoints/{point_id}")
def get_testpoint(point_id: int, db: Session = Depends(get_db)):
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    sources = requirement_rules.ApprovalSources(db, [point])
    brief = _testpoint_brief(point, sources.contracts.get(point.id, (None,))[0])
    brief["review_revision"] = sources.revision(point)
    semantic = (point.extra or {}).get("semantic_review")
    issue = requirement_rules.semantic_approval_issue(db, point, sources=sources)
    if issue:
        brief["approval_blocker"] = issue["reason"]
    if issue and isinstance(semantic, dict):
        checks = []
        for check in semantic.get("checks") or []:
            if not isinstance(check, dict):
                continue
            if check.get("eligible"):
                check = dict(check, eligible=False, link="unverified", verdict="uncertain",
                             findings=[issue])
            checks.append(check)
        semantic = dict(semantic, checks=checks)
    brief.update(
        {
            "sources": point.sources or [],
            "rule_refs": point.rule_refs or [],
            "evidence": point.evidence or [],
            "reasoning_type": point.reasoning_type or "",
            "requirement_title": "",
            "semantic_review":semantic,
        }
    )
    brief["case_count"] = db.query(TestCase.id).filter(
        TestCase.test_point_id == point.id, TestCase.project_id == point.project_id, TestCase.deleted_at.is_(None)
    ).count()
    if point.requirement_id:
        requirement = db.get(Requirement, point.requirement_id)
        if requirement and requirement.deleted_at is None and requirement.project_id == point.project_id:
            brief["requirement_title"] = requirement.title
            document = db.get(Document, requirement.document_id)
            if document and document.deleted_at is None and document.project_id == requirement.project_id:
                brief["requirement_document_id"] = document.id
    return brief


class SemanticRebindIn(BaseModel):
    rule_id: StrictInt
    evidence_id: StrictInt
    version: StrictInt
    expected_behavior: str = Field(min_length=1,max_length=2000)
    reason: str = Field(default="",max_length=500)
    dry_run: StrictBool = True
    preview_token: str = ""


@router.post("/testpoints/{point_id}/semantic-rebind")
def semantic_rebind_point(point_id: int, payload: SemanticRebindIn, db: Session = Depends(get_db)):
    """Plan 102: preview one current rule rebind, then audit a confirmed manual edit."""
    from app.requirement.semantic_review import POLICY_VERSION, assess_expectation, digest
    from app.requirement.impact import flag_conflict
    from app.core.conflict import reactivate_conflict
    from app.core.protection import is_protected_obj
    if not payload.dry_run and db.connection().dialect.name=="sqlite" and not db.connection().connection.driver_connection.in_transaction:
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    point=db.get(TestPoint,point_id,populate_existing=True)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404,detail="测试点不存在")
    if point.stale or point.locked or point.review_status in ("approved","rejected") or (point.version or 1)!=payload.version:
        raise HTTPException(status_code=409,detail="测试点版本或审核状态已变更，请刷新后处理；已保护资产不直接改写")
    req=db.get(Requirement,point.requirement_id,populate_existing=True) if point.requirement_id else None
    rule=db.get(BusinessRule,payload.rule_id,populate_existing=True)
    if (req is None or req.deleted_at or req.stale or point.project_id!=req.project_id
        or rule is None or not requirement_rules._eligible_rule(req,rule)):
        raise HTTPException(status_code=409,detail="规则不属于当前有效需求或已失效")
    scoped=requirement_rules._scoped_evidence(db,req,[rule])
    matches=[item for item in scoped.get(rule.id,[]) if item["evidence_id"]==payload.evidence_id]
    if len(matches)!=1:
        raise HTTPException(status_code=409,detail="原文证据已变更或归属不一致")
    evidence=matches[0]
    assessment=assess_expectation(rule.description,evidence["quote"],payload.expected_behavior,
        {**requirement_rules.linked_context(evidence), "description": point.description})
    assessment.update(rule_id=rule.id,evidence_id=evidence["evidence_id"],
                      analysis_revision=rule.analysis_revision,source_digest=digest(rule.description),
                      document_version_id=req.document_version_id,project_id=req.project_id)
    cases=db.query(TestCase).filter(TestCase.test_point_id==point.id,TestCase.deleted_at.is_(None)).order_by(TestCase.id).all()
    touched=[{"id":case.id,"version":case.version,"protected":is_protected_obj(case),"stale":case.stale} for case in cases]
    token=sha256(json.dumps({"point":point.id,"version":point.version,"status":point.review_status,
                          "old_expected":point.expected_behavior,"old_refs":point.rule_refs,
                          "document_version":req.document_version_id,"rule":rule.id,"revision":rule.analysis_revision,
                          "assessment":assessment,"input_digest":requirement_rules.input_digest(point),"old_semantic":(point.extra or {}).get("semantic_review"),
                          "evidence":evidence,"new_expected":payload.expected_behavior,"affected":touched},sort_keys=True,ensure_ascii=False,default=str))
    outcome={"preview_token":token,"assessment":assessment,"affected_cases":touched,
             "version":point.version or 1,"dry_run":payload.dry_run}
    if payload.dry_run:
        return outcome
    if not payload.reason.strip() or not payload.preview_token or payload.preview_token!=token:
        raise HTTPException(status_code=409,detail="需要有效预演与人工修改理由；请重新预演")
    before={**_point_brief(point),"version":point.version,"rule_refs":point.rule_refs,
            "expected_behavior":point.expected_behavior,"semantic_review":(point.extra or {}).get("semantic_review")}
    point.rule_refs=[{"rule_id":rule.id,"name":rule.name,"explicit":True}] if assessment["link"]=="verified" else []
    point.evidence=[evidence]
    point.expected_behavior=payload.expected_behavior
    point.extra={**(point.extra or {}),"semantic_review":{"policy_version":POLICY_VERSION,
                 "expected_digest":digest(payload.expected_behavior),"input_digest":requirement_rules.input_digest(point),"checks":[assessment]}}
    point.version=(point.version or 1)+1
    point.manual_edited=True
    point.review_status="draft" if assessment["eligible"] else "needs_review"
    point.reasoning_type="explicit" if assessment["eligible"] else "inferred"
    point.review_reason=None if assessment["eligible"] else "规则或预期需澄清"
    for case in cases:
        if is_protected_obj(case):
            reason="人工重新关联测试点规则，需要重新核对用例"
            flag_conflict(case,"test_case","semantic_point_rebind",point.id,reason)
            set_conflicts(case,reactivate_conflict(get_conflicts(case),source_type="semantic_point_rebind",
                                                  source_id=point.id,reason=reason))
            record_review(db,target_type="test_case",target_id=case.id,action="conflict",
                          after={"source_point_id":point.id,"source_point_version":point.version},
                          reviewer="system",reason=reason)
        else:
            case.stale=True;case.stale_reason=STALE_REASON_UPSTREAM;case.stale_at=datetime.utcnow()
            record_review(db,target_type="test_case",target_id=case.id,action="stale",
                          after={"stale":True,"source_point_id":point.id,"source_point_version":point.version},
                          reviewer="system",reason="测试点规则经人工修订")
    record_review(db,target_type="test_point",target_id=point.id,action="update",before=before,
                  after={**_point_brief(point),"operation":"semantic_rebind","version":point.version,"rule_refs":point.rule_refs,
                         "expected_behavior":point.expected_behavior,"semantic_review":point.extra["semantic_review"],
                         "affected_cases":touched},reviewer="ui",reason=payload.reason)
    db.commit()
    return {**outcome,"version":point.version,"dry_run":False}


class SemanticClarificationIn(BaseModel):
    version: StrictInt
    question: str = Field(min_length=1,max_length=1000)
    reason: str = Field(min_length=1,max_length=500)


@router.post("/testpoints/{point_id}/semantic-clarification")
def semantic_clarification(point_id: int,payload: SemanticClarificationIn,db:Session=Depends(get_db)):
    point=db.get(TestPoint,point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404,detail="测试点不存在")
    if (point.version or 1)!=payload.version or point.stale:
        raise HTTPException(status_code=409,detail="测试点版本已变，请刷新")
    req=db.get(Requirement,point.requirement_id) if point.requirement_id else None
    if not req or req.deleted_at or req.stale or req.project_id!=point.project_id:
        raise HTTPException(status_code=409,detail="关联需求无效")
    question=payload.question.strip()
    if not question or not payload.reason.strip():
        raise HTTPException(status_code=400,detail="请填写澄清问题和理由")
    existing=db.query(Clarification).filter(Clarification.requirement_id==req.id,Clarification.question==question,Clarification.status=="open").first()
    if existing:
        return {"id":existing.id,"created":False}
    row=Clarification(requirement_id=req.id,question=question,reason=payload.reason,kind="ambiguity",status="open")
    db.add(row);db.flush()
    record_review(db,target_type="test_point",target_id=point.id,action="create",after={"operation":"semantic_clarification","clarification_id":row.id},reviewer="ui",reason=payload.reason)
    db.commit()
    return {"id":row.id,"created":True}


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
    if requirement.review_status == "rejected":
        raise HTTPException(status_code=409, detail="该需求已驳回，不能生成测试点")
    if requirement.review_status == "needs_review":
        raise HTTPException(status_code=400, detail="需求待复核，请先确认通过后再生成测试点")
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
    _spawn_runner(job, db)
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
            if requirement.review_status in ("needs_review", "rejected"):
                results.append({"requirement_id": rid, "status": requirement.review_status})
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
            requirement = db.get(Requirement, rid)
            if not requirement or requirement.deleted_at is not None:
                results.append({"requirement_id": rid, "status": "not_found"})
                continue
            if requirement.stale or requirement.review_status in ("needs_review", "rejected"):
                results.append({"requirement_id": rid, "status": "stale" if requirement.stale else requirement.review_status})
                continue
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
            _spawn_runner(job, db)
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
        if requirement.review_status in ("needs_review", "rejected"):
            results.append({"requirement_id": rid, "status": requirement.review_status})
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


@router.delete("/testpoints/{point_id}")
def delete_testpoint(point_id: int, confirm: bool = False, db: Session = Depends(get_db),
                       preview_token: str | None = None):
    if confirm:
        reserve_write(db)
    point = db.get(TestPoint, point_id)
    if point is None or point.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test point not found")
    cases = db.query(TestCase).filter(TestCase.test_point_id == point_id, TestCase.deleted_at.is_(None)).all()
    preflight = source_links.preflight_case_delete(db, cases)
    affected = {"cases": len(cases)}
    if preflight["scenarios"]:
        affected["scenarios"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        if confirm:
            raise HTTPException(409, detail={
                "code": "SCENARIO_REFERENCED_BY_SUITE",
                "message": "测试点下游用例生成的 E2E 场景被套件引用，不能整链删除，请先从套件移除",
                "blockers": preflight["blockers"],
            })
        return {"deleted": False, "requires_confirm": True, "affected": affected, "blockers": preflight["blockers"]}
    proof = _deletion_proof("testpoint", [point], cases, preflight["scenarios"],
                            confirm=confirm, expected=preview_token)
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected, **proof}
    now = datetime.utcnow()
    point.deleted_at = now
    source_links.soft_delete_case_chain(db, cases, now)
    db.commit()
    return {"deleted": True, "affected": {"cases_removed": len(cases)}}


def _case_filter_ids(raw: str, field: str) -> list[int]:
    values = raw.split(",")
    if not 1 <= len(values) <= 200 or any(
        not value.isascii() or not value.isdigit() or len(value) > 19
        or not 0 < int(value) <= 9223372036854775807 for value in values
    ):
        raise HTTPException(400, f"{field}需为最多200个逗号分隔的正整数")
    return [int(value) for value in values]


@router.get("/testcases")
def list_testcases(
    ids: str | None = None,
    include_payload: bool = True,
    project_id: int | None = None,
    test_point_id: int | None = None,
    requirement_id: int | None = None,
    case_type: str | None = None,
    status: str | None = None,
    stale: bool | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
    api_document_id: Annotated[int | None, Query(gt=0, le=2**53-1)] = None,
    test_point_ids: str | None = None,
    requirement_document_id: Annotated[int | None, Query(gt=0, le=2**53-1)] = None,
    requirement_ids: str | None = None,
    include_reviewability: bool = False,
    include_document_queue: bool = False,
    source_order: bool = False,
):
    page, size = _paginate(page, size)
    query = db.query(TestCase).filter(TestCase.deleted_at.is_(None))
    if requirement_document_id:
        query = query.filter(design_scope.requirement_filter(TestCase, requirement_document_id))
    req_ids = _case_filter_ids(requirement_ids, "requirement_ids") if requirement_ids is not None else []
    if req_ids:
        query = query.filter(TestCase.requirement_id.in_(req_ids))
    if api_document_id:
        query = query.filter(design_scope.case_filter(api_document_id))
    if not include_payload:
        query = query.options(defer(TestCase.request), defer(TestCase.assertions))
    if ids is not None:
        query = query.filter(TestCase.id.in_(_case_filter_ids(ids, "ids")))
    point_ids = _case_filter_ids(test_point_ids, "test_point_ids") if test_point_ids is not None else []
    if point_ids:
        query = query.filter(TestCase.test_point_id.in_(point_ids))
    if project_id == -1:
        query = query.filter(TestCase.project_id.is_(None))
    elif project_id:
        query = query.filter(TestCase.project_id == project_id)
    if test_point_id:
        query = query.filter(TestCase.test_point_id == test_point_id)
    if requirement_id:
        query = query.filter(TestCase.requirement_id == requirement_id)
    if case_type:
        query = query.filter(TestCase.case_type == case_type)
    if status and status != "all":
        # 方案 60 §5.3 收口：字面 all 表示「全部视图」→ 不筛选（空串同样不筛选；未审分组以外的值按字面过滤）
        query = query.filter(review_guard.status_filter(TestCase.status, status))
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
    # 整条需求逐页核对时，审核不得把记录挪到其他页。普通队列仍然优先展示待复核行。
    ordering = (TestCase.id.asc(),) if source_order else (
        status_rank, reasoning_rank, TestCase.level.asc(), TestCase.id.desc()
    )
    items = (
        query.order_by(*ordering)
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    review_sources = (requirement_rules.ApprovalSources if include_reviewability else design_scope.ReviewSources)(db, items)
    rows = [_with_review_hint(db, item, _testcase_brief(item, include_payload=include_payload), review_sources)
            for item in items]
    if include_reviewability:
        from app.testpoint.design_coverage import local_review_hints
        local_review_hints(db, items, rows, review_sources)
    result = {"items": rows, "total": total, "page": page, "size": size}
    if (include_document_queue and requirement_document_id and project_id and project_id > 0
            and not ids and not api_document_id and case_type in (None, "", "functional")
            and (not requirement_id or not req_ids or {requirement_id} == set(req_ids))
            and (not test_point_id or not point_ids or {test_point_id} == set(point_ids))):
        result["document_queue"] = design_scope.document_queue(
            db, project_id, requirement_document_id,
            {requirement_id} if requirement_id else set(req_ids),
            {test_point_id} if test_point_id else set(point_ids),
        )
    return result


@router.post("/testcases/bulk-delete")
def bulk_delete_testcases(payload: BulkDelete, db: Session = Depends(get_db)):
    if payload.confirm:
        reserve_write(db)
    cases = db.query(TestCase).filter(TestCase.id.in_(payload.ids), TestCase.deleted_at.is_(None)).all()
    preflight = source_links.preflight_case_delete(db, cases)
    affected = {"cases_removed": len(cases)}
    if preflight["scenarios"]:
        affected["scenarios_removed"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        if payload.confirm:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SCENARIO_REFERENCED_BY_SUITE",
                    "message": "来源用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除",
                    "blockers": preflight["blockers"],
                },
            )
        return {"requires_confirm": True, "affected": affected, "blockers": preflight["blockers"]}
    proof = _deletion_proof("testcases", cases, preflight["scenarios"],
                            confirm=payload.confirm, expected=payload.preview_token)
    if payload.confirm:
        source_links.soft_delete_case_chain(db, cases, datetime.utcnow())
        db.commit()
        return {"deleted": True, "affected": affected}
    return {"requires_confirm": True, "affected": affected, "blockers": [], **proof}


@router.get("/testcases/{case_id}/response-schema")
def testcase_response_schema(case_id: int, db: Session = Depends(get_db)):
    """只读重建当前接口的响应校验结构，不覆盖人工资产或旧版本。"""
    from app.parsers.openapi import load_spec, iter_operations, _responses
    from app.models import ApiSpec
    from yaml import YAMLError
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(404, "用例不存在")
    point = db.get(TestPoint, case.test_point_id)
    spec = db.get(ApiSpec, point.api_spec_id) if point and point.api_spec_id and not point.deleted_at else None
    doc = db.get(Document, spec.document_id) if spec else None
    if not spec or not doc or doc.deleted_at or doc.project_id != case.project_id:
        raise HTTPException(409, "当前接口原文不可用，不能重建响应Schema")
    try:
        raw = load_spec(doc.raw)
        operation = next((op for path, method, op, _ in iter_operations(raw)
                          if path == spec.path and method.upper() == spec.method.upper()), None)
        if operation is None:
            raise ValueError()
        issues = []
        responses = _responses(raw, operation, issues, "当前接口")
        codes = [key for key in responses if key.isdigit() and 200 <= int(key) < 300]
        if not codes:
            raise ValueError()
        return {"schema": responses[codes[0]]["schema"], "status_codes": [int(k) for k in codes],
                "document_id": doc.id, "document_version": doc.version, "issues": issues}
    except (ValueError, TypeError, KeyError, YAMLError):
        raise HTTPException(409, "当前原文没有可用的成功响应Schema，请检查接口规范") from None


@router.get("/testcases/{case_id}")
def get_testcase(case_id: int, db: Session = Depends(get_db)):
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    sources = requirement_rules.ApprovalSources(db, [case])
    brief = _testcase_brief(case)
    brief["review_revision"] = sources.revision(case)
    issue = requirement_rules.semantic_approval_issue(db, case, sources=sources)
    if issue:
        brief["approval_blocker"] = issue["reason"]
        brief["quality_issues"] = list(dict.fromkeys([*(brief["quality_issues"] or []), issue["reason"]]))
    from app.e2e.case_draft import case_content_hash

    brief["content_hash"] = case_content_hash(case)
    brief["requirement_title"] = ""
    brief["testpoint_title"] = ""
    brief["requirement_document_name"] = ""
    if case.review_reason == "assistant_question" and (case.meta or {}).get("assistant_question"):
        brief["review_question"] = case.meta["assistant_question"]
    # A deleted, foreign or inconsistent upstream object must not become a navigation link.
    origin = case.requirement_id
    if case.test_point_id:
        point = db.get(TestPoint, case.test_point_id)
        if (point and point.deleted_at is None and point.project_id == case.project_id
                and (not origin or not point.requirement_id or point.requirement_id == origin)):
            brief["testpoint_title"] = point.title
            if case.case_type == "api":
                brief["api_document_id"] = sources.contracts.get(point.id, (None,))[0]
            origin = origin or point.requirement_id
    if origin:
        requirement = db.get(Requirement, origin)
        if requirement and requirement.deleted_at is None and requirement.project_id == case.project_id:
            brief["requirement_title"] = requirement.title
            document = db.get(Document, requirement.document_id)
            if document and document.deleted_at is None and document.project_id == requirement.project_id:
                brief["requirement_document_id"] = document.id
            brief["source_requirement_id"] = requirement.id
    from app.e2e import case_draft as case_draft_service

    scenarios = (
        db.query(E2EScenario)
        .filter(E2EScenario.source_test_case_id == case.id, E2EScenario.deleted_at.is_(None))
        .order_by(E2EScenario.id.desc())
        .all()
    )
    brief["e2e_scenarios"] = [
        {
            "id": item.id,
            "code": item.code,
            "name": item.name,
            "review_status": item.review_status,
            "source_type": item.source_type,
            "legacy_ai_unverified": case_draft_service.legacy_ai_unverified(item),
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in scenarios
    ]
    return brief


@router.delete("/testcases/{case_id}")
def delete_testcase(case_id: int, confirm: bool = False, db: Session = Depends(get_db),
                       preview_token: str | None = None):
    if confirm:
        reserve_write(db)
    case = db.get(TestCase, case_id)
    if case is None or case.deleted_at is not None:
        raise HTTPException(status_code=404, detail="test case not found")
    preflight = source_links.preflight_case_delete(db, [case])
    affected = {"cases_removed": 1}
    if preflight["scenarios"]:
        affected["scenarios_removed"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        if confirm:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SCENARIO_REFERENCED_BY_SUITE",
                    "message": "来源用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除",
                    "blockers": preflight["blockers"],
                },
            )
        return {"deleted": False, "requires_confirm": True, "affected": affected, "blockers": preflight["blockers"]}
    proof = _deletion_proof("testcase", [case], preflight["scenarios"],
                            confirm=confirm, expected=preview_token)
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected, "blockers": [], **proof}
    source_links.soft_delete_case_chain(db, [case], datetime.utcnow())
    db.commit()
    return {"deleted": True, "affected": affected}


@router.post("/testcases/export-excel")
def export_testcases_excel(payload: ExportExcelIn, db: Session = Depends(get_db), dry_run: bool = False):
    """docs/plans/24 B4：导出范围确认 + 附件流下载。

    - 服务端生成安全文件名（固定导出目录 + 时间戳命名），不接受客户端任意路径；
    - 审核状态固定「已通过」（statuses 默认 approved，与范围确认文案一致）；
    - stale 用例始终不导出，跳过数经 X-Export-Skipped 响应头告知前端。
    """
    filename = f"testcases_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:12]}.xlsx"
    output = None if dry_run else str(excel_export.server_export_path(filename))
    try:
        result = excel_export.export_cases_excel(
            db,
            project_id=payload.project_id,
            output=output,
            dry_run=dry_run,
            preview_token=payload.preview_token,
            expected_revisions=payload.expected_revisions,
            statuses=tuple(payload.statuses),
            case_type=payload.case_type,
            requirement_id=payload.requirement_id,
            test_point_id=payload.test_point_id,
            api_document_id=payload.api_document_id,
            test_point_ids=payload.test_point_ids,
            case_ids=payload.case_ids,
            requirement_document_id=payload.requirement_document_id,
            requirement_ids=payload.requirement_ids,
        )
    except excel_export.ExcelCellError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc
    except review_guard.ReviewError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if dry_run:
        return result
    return FileResponse(
        path=result["output"],
        filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "X-Export-Count": str(result["count"]),
            "X-Export-Skipped": str(result["skipped_stale"]),
            "X-Export-Unverified": str(result["skipped_conflict"]),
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
    config = ai_config.get_model_config(db)
    brief = ai_config.config_brief(config)
    # 与模型客户端保持一致。库中有活动配置时，不再回退到环境变量。
    available = brief["has_key"] if config is not None else bool(settings.llm_api_key)
    return {**brief, "analysis_configured": available}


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
    recheck_of: StrictInt | None = Field(default=None, gt=0, le=2**63 - 1)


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
        # 项目在选中后仍可能归档。保留旧链接的 404，已归档的报告只读。
        project_assets.validate_project_ref(db, payload.project_id)
    try:
        result = quality_service.run_quality_check(
            db,
            project_id=payload.project_id,
            scope=payload.scope,
            job_id=payload.job_id,
            trigger=payload.trigger,
            recheck_of=payload.recheck_of,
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
            "truncated": (check.sections or {}).get("issue_summary", {}).get("truncated"),
        }
    )
    return brief


@router.get("/quality/reports")
def list_quality_reports(
    project_id: int | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
    scope: str | None = None,
    check_id: int | None = Query(None, gt=0, le=2**63 - 1),
):
    """历史摘要。省略 scope 才查全部范围，all 专指一次检查全部资产的报告。"""
    page, size = _paginate(page, size)
    query = db.query(QualityCheck)
    if project_id:
        query = query.filter(QualityCheck.project_id == project_id)
    if scope is not None:
        if scope not in quality_service.SCOPES:
            raise HTTPException(status_code=400, detail="无效的质量报告范围")
        query = query.filter(QualityCheck.scope == scope)
    if check_id is not None:
        query = query.filter(QualityCheck.id == check_id)
    # 先按项目、范围和编号筛选，翻页只读摘要。问题明细和复查对照仅在打开报告时读取。
    total = query.with_entities(QualityCheck.id).count()
    items = (query.options(defer(QualityCheck.issues), defer(QualityCheck.sections), defer(QualityCheck.link_stats))
             .order_by(QualityCheck.id.desc()).offset((page - 1) * size).limit(size).all())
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
            "truncated": (check.sections or {}).get("issue_summary", {}).get("truncated"),
        }
    )
    return brief


class ProjectIn(BaseModel):
    name: str
    description: str = ""
    system_url: str = ""
    status: str = "active"


def _project_brief(db: Session, project: Project, counts: project_assets.Counts | None = None) -> ProjectBrief:
    """项目响应唯一构造点；动态 counts 与未来 provider 键经 extra="allow" 原样保留。"""
    if counts is None:
        counts = project_assets.project_asset_counts(db, project.id)
    data = {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "system_url": project.system_url,
        "status": project.status,
        "is_builtin": bool(project.is_builtin),
        "created_at": project.created_at,
        "updated_at": project.updated_at,
        **counts,
    }
    return ProjectBrief.model_validate(data)


# ---------------------------------------------------------------- 项目归档联动注册（INF2/INF3）
# 既有 4 类资产迁入注册表（行为不变）；Web E2E 资产在 app/api/e2e.py 注册。
# 新模块注册即接入，delete_project / _project_brief 不再硬编码。


def _archive_documents(db: Session, project_id: int, now, apply: bool) -> dict:
    rows = db.query(Document).filter(Document.project_id == project_id, Document.deleted_at.is_(None)).all()
    if apply:
        for row in rows:
            row.deleted_at = now
    return {"documents": len(rows)}


def _archive_requirements(db: Session, project_id: int, now, apply: bool) -> dict:
    rows = (
        db.query(Requirement).filter(Requirement.project_id == project_id, Requirement.deleted_at.is_(None)).all()
    )
    if apply:
        for row in rows:
            row.deleted_at = now
    return {"requirements": len(rows)}


def _archive_testpoints(db: Session, project_id: int, now, apply: bool) -> dict:
    rows = db.query(TestPoint).filter(TestPoint.project_id == project_id, TestPoint.deleted_at.is_(None)).all()
    if apply:
        for row in rows:
            row.deleted_at = now
    return {"testpoints": len(rows)}


def _archive_testcases(db: Session, project_id: int, now, apply: bool) -> dict:
    rows = db.query(TestCase).filter(TestCase.project_id == project_id, TestCase.deleted_at.is_(None)).all()
    if apply:
        for row in rows:
            row.deleted_at = now
    return {"testcases": len(rows)}


def _archive_environments(db: Session, project_id: int, now, apply: bool) -> dict:
    """0031（INF2）：归档项目 → 接口环境软删；执行记录保留（不可变历史，不删）。"""
    rows = db.query(Environment).filter(Environment.project_id == project_id, Environment.deleted_at.is_(None)).all()
    if apply:
        for row in rows:
            row.deleted_at = now
    return {"environments": len(rows)}


project_assets.register_archive_hook("documents", _archive_documents)
project_assets.register_archive_hook("requirements", _archive_requirements)
project_assets.register_archive_hook("testpoints", _archive_testpoints)
project_assets.register_archive_hook("testcases", _archive_testcases)
project_assets.register_archive_hook("environments", _archive_environments)
project_assets.register_count_provider("documents", project_assets.RowCounts(documents=Document))
project_assets.register_count_provider("requirements", project_assets.RowCounts(requirements=Requirement))
project_assets.register_count_provider("testpoints", project_assets.RowCounts(testpoints=TestPoint))
project_assets.register_count_provider("testcases", project_assets.RowCounts(testcases=TestCase))
project_assets.register_count_provider("environments", project_assets.RowCounts(environments=Environment))
project_assets.register_count_provider("executions", project_assets.RowCounts(executions=Execution))


@router.get("/projects", response_model=ProjectPage)
def list_projects(keyword: str | None = None, page: int = 1, size: int = 20, db: Session = Depends(get_db)):
    page, size = _paginate(page, size)
    query = db.query(Project).filter(Project.status != "archived")
    if keyword:
        query = query.filter(Project.name.like(f"%{keyword}%"))
    total = query.count()
    items = query.order_by(Project.id.desc()).offset((page - 1) * size).limit(size).all()
    counts = project_assets.project_page_counts(db, [item.id for item in items])
    return ProjectPage(items=[_project_brief(db, item, counts[item.id]) for item in items],
                       total=total, page=page, size=size)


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


@router.get(
    "/projects/{project_id}",
    response_model=ProjectBrief,
    responses={404: {"model": ProjectError, "description": "项目不存在"}},
)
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
    return project_assets.project_asset_counts(db, project_id)


@router.patch("/projects/{project_id}")
def update_project(project_id: int, payload: ProjectIn, db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    # 内置项目保护（43 号 P2/INF1）：不可改名、不可归档
    if project.is_builtin and payload.name and payload.name != project.name:
        raise HTTPException(status_code=400, detail="内置项目「自动化测试平台（自身）」不可改名")
    if project.is_builtin and payload.status == "archived":
        raise HTTPException(status_code=400, detail="内置项目「自动化测试平台（自身）」不可归档")
    if payload.status == "archived" and project.status != "archived":
        raise HTTPException(status_code=400, detail="请通过项目归档入口预览影响范围并确认归档")
    if payload.name and payload.name != project.name:
        if db.query(Project).filter(Project.name == payload.name, Project.id != project_id).first() is not None:
            raise HTTPException(status_code=400, detail="项目名称已存在，请换一个名称")
        project.name = payload.name
    project.description = payload.description
    project.system_url = payload.system_url
    # 仅显式提交 status 时才更新（44 号复核主表 #4：默认值覆盖会把 archived 项目在任意编辑时复活）
    if "status" in payload.model_fields_set and payload.status:
        if project.status == "archived" and payload.status == "active":
            # 显式恢复项目本身，保留已软删资产与历史执行的原状态。
            record_review(db, target_type="project", target_id=project.id, action="restore", reviewer="ui",
                          before={"status": project.status}, after={"status": payload.status})
        project.status = payload.status
    db.commit()
    db.refresh(project)
    return _project_brief(db, project)


@router.delete(
    "/projects/{project_id}",
    response_model=ProjectArchiveResponse,
    responses={
        400: {"model": ProjectError, "description": "内置项目不可归档"},
        409: {"model": ProjectError, "description": "归档预检与实际处理数量不一致"},
        404: {"model": ProjectError, "description": "项目不存在"},
    },
)
def delete_project(project_id: int, confirm: bool = False, db: Session = Depends(get_db)):
    if confirm:
        reserve_write(db)
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="project not found")
    if project.is_builtin:
        raise HTTPException(status_code=400, detail="内置项目「自动化测试平台（自身）」不可归档")
    affected = project_assets.project_archive_preview(db, project_id)
    if not confirm:
        return ProjectArchivePreview(deleted=False, requires_confirm=True, affected=affected)

    previous = project.status
    project.status = "archived"
    try:
        applied = project_assets.archive_project_assets(db, project_id)
        if applied != affected:
            raise HTTPException(status_code=409, detail="本次归档预检与处理数量不一致，已回滚，请刷新后重试")
        result = ProjectArchiveConfirmed(deleted=True, affected=applied)
    except Exception:
        db.rollback()
        raise
    if previous != "archived" or any(affected.values()):
        record_review(
            db, target_type="project", target_id=project_id, action="archive", reviewer="ui",
            before={"status": previous}, after={"status": project.status, "affected": affected},
        )
    db.commit()
    return result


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
    api_design = design_scope.summaries(db, documents)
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
            "project_id": document.project_id,
            "api_design": api_design.get(document.id),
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
def delete_document(document_id: int, confirm: bool = False, db: Session = Depends(get_db),
                       preview_token: str | None = None):
    if confirm:
        reserve_write(db)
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
    preflight = source_links.preflight_case_delete(db, cases)
    affected = {
        "requirements": len(requirements),
        "testpoints": len(points),
        "testcases": len(cases),
    }
    if preflight["scenarios"]:
        affected["scenarios"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        if confirm:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "SCENARIO_REFERENCED_BY_SUITE",
                    "message": "文档下游用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除",
                    "blockers": preflight["blockers"],
                },
            )
        return {"deleted": False, "requires_confirm": True, "affected": affected, "blockers": preflight["blockers"]}
    proof = _deletion_proof("document", [document], requirements, points.values(), cases, preflight["scenarios"],
                            confirm=confirm, expected=preview_token)
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected, "blockers": [], **proof}

    now = datetime.utcnow()
    document.deleted_at = now
    for requirement in requirements:
        requirement.deleted_at = now
    for point in points.values():
        point.deleted_at = now
    source_links.soft_delete_case_chain(db, cases, now)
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


@router.post(
    "/evaluations/runs/{run_id}/recheck",
    response_model=EvaluationRecheckResponse,
    responses={
        400: {"model": EvaluationError, "description": "项目校验失败（归档/不存在等）"},
        404: {"model": EvaluationError, "description": "原评测任务不存在"},
        409: {"model": EvaluationError, "description": "复测范围/快照/指纹不满足"},
    },
)
def recheck_evaluation_run(run_id: int, payload: EvaluationRecheckIn, db: Session = Depends(get_db)):
    from app.evaluation.recheck import prepare_recheck
    baseline=db.get(EvaluationRun,run_id)
    if baseline is None: raise HTTPException(404,"原评测任务不存在")
    result=prepare_recheck(db,baseline,dry_run=payload.dry_run,expected_fingerprint=payload.expected_fingerprint)
    return result if payload.dry_run else _evaluation_run_brief(result)
