from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


def _now() -> datetime:
    return datetime.utcnow()


class Document(Base):
    __tablename__ = "document"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    fmt: Mapped[str] = mapped_column(String(32), default="openapi")
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    raw: Mapped[str] = mapped_column(Text)
    diagnosis_report: Mapped[dict] = mapped_column(JSON, default=dict)
    doc_type: Mapped[str | None] = mapped_column(String(32), default="openapi", index=True)
    source_filename: Mapped[str | None] = mapped_column(String(512), default="")
    size_bytes: Mapped[int | None] = mapped_column(Integer, default=0)
    meta: Mapped[dict | None] = mapped_column(JSON, default=dict)
    version: Mapped[int | None] = mapped_column(Integer, default=1)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    specs: Mapped[list["ApiSpec"]] = relationship(back_populates="document", cascade="all, delete-orphan")
    versions: Mapped[list["DocumentVersion"]] = relationship(back_populates="document", cascade="all, delete-orphan")


class ApiSpec(Base):
    __tablename__ = "api_spec"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"))
    spec_hash: Mapped[str] = mapped_column(String(64), index=True)
    method: Mapped[str] = mapped_column(String(16))
    path: Mapped[str] = mapped_column(String(512))
    operation_id: Mapped[str] = mapped_column(String(255), index=True)
    summary: Mapped[str] = mapped_column(String(512), default="")
    params_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    request_body_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    response_schema: Mapped[dict] = mapped_column(JSON, default=dict)
    auth_required: Mapped[bool] = mapped_column(Boolean, default=False)
    spec_missing: Mapped[dict] = mapped_column(JSON, default=dict)
    responses: Mapped[dict | None] = mapped_column(JSON, default=dict)
    security: Mapped[dict | None] = mapped_column(JSON, default=dict)
    request_content_types: Mapped[list | None] = mapped_column(JSON, default=list)
    param_styles: Mapped[dict | None] = mapped_column(JSON, default=dict)
    parse_issues: Mapped[list | None] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    document: Mapped["Document"] = relationship(back_populates="specs")
    points: Mapped[list["TestPoint"]] = relationship(back_populates="spec", cascade="all, delete-orphan")


class TestPoint(Base):
    __test__ = False
    __tablename__ = "test_point"

    id: Mapped[int] = mapped_column(primary_key=True)
    api_spec_id: Mapped[int | None] = mapped_column(ForeignKey("api_spec.id"), nullable=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    requirement_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    module_name: Mapped[str | None] = mapped_column(String(128), default="")
    expected_behavior: Mapped[str | None] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(String(512))
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(32), default="rule")
    sources: Mapped[list] = mapped_column(JSON, default=list)
    priority: Mapped[str] = mapped_column(String(8), default="P1")
    category: Mapped[str] = mapped_column(String(32), default="positive")
    review_status: Mapped[str] = mapped_column(String(32), default="draft")
    review_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    extra: Mapped[dict] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str | None] = mapped_column(String(64), default="", index=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, default=0, index=True)
    locked: Mapped[bool | None] = mapped_column(Boolean, default=False)
    manual_edited: Mapped[bool | None] = mapped_column(Boolean, default=False)
    stale: Mapped[bool | None] = mapped_column(Boolean, default=False, index=True)
    stale_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stale_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int | None] = mapped_column(Integer, default=1)
    evidence: Mapped[list | None] = mapped_column(JSON, default=list)
    reasoning_type: Mapped[str | None] = mapped_column(String(16), default="")
    rule_refs: Mapped[list | None] = mapped_column(JSON, default=list)
    confidence: Mapped[float | None] = mapped_column(Float, default=0.0)
    preconditions: Mapped[list | None] = mapped_column(JSON, default=list)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    spec: Mapped["ApiSpec"] = relationship(back_populates="points")
    cases: Mapped[list["TestCase"]] = relationship(back_populates="point", cascade="all, delete-orphan")


class TestCase(Base):
    __test__ = False
    __tablename__ = "test_case"

    id: Mapped[int] = mapped_column(primary_key=True)
    test_point_id: Mapped[int] = mapped_column(ForeignKey("test_point.id"))
    name: Mapped[str] = mapped_column(String(512))
    request: Mapped[dict] = mapped_column(JSON, default=dict)
    assertions: Mapped[list] = mapped_column(JSON, default=list)
    level: Mapped[str] = mapped_column(String(8), default="P1")
    status: Mapped[str] = mapped_column(String(32), default="draft")
    review_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    source_ref: Mapped[str] = mapped_column(String(64), default="")
    fingerprint: Mapped[str | None] = mapped_column(String(64), default="", index=True)
    batch_id: Mapped[int | None] = mapped_column(Integer, default=0, index=True)
    locked: Mapped[bool | None] = mapped_column(Boolean, default=False)
    manual_edited: Mapped[bool | None] = mapped_column(Boolean, default=False)
    stale: Mapped[bool | None] = mapped_column(Boolean, default=False, index=True)
    stale_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stale_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int | None] = mapped_column(Integer, default=1)
    evidence: Mapped[list | None] = mapped_column(JSON, default=list)
    meta: Mapped[dict | None] = mapped_column(JSON, default=dict)
    case_type: Mapped[str | None] = mapped_column(String(16), default="api", index=True)
    rule_refs: Mapped[list | None] = mapped_column(JSON, default=list)
    scenario_type: Mapped[str | None] = mapped_column(String(32), default="")
    quality_issues: Mapped[list | None] = mapped_column(JSON, default=list)
    reasoning_type: Mapped[str | None] = mapped_column(String(16), default="")
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    requirement_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    module_name: Mapped[str | None] = mapped_column(String(128), default="")
    preconditions: Mapped[list | None] = mapped_column(JSON, default=list)
    steps: Mapped[list | None] = mapped_column(JSON, default=list)
    test_data: Mapped[dict | None] = mapped_column(JSON, default=dict)
    expected_result: Mapped[str | None] = mapped_column(Text, default="")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)

    point: Mapped["TestPoint"] = relationship(back_populates="cases")


class Environment(Base):
    __tablename__ = "environment"
    # 0031：name 唯一性改为「仅活跃行」部分唯一——软删行不再占用名称（软删后可同名重建）
    __table_args__ = (
        Index(
            "uq_environment_name_active",
            "name",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    base_url: Mapped[str] = mapped_column(String(512), default="")
    static_token: Mapped[str] = mapped_column(String(1024), default="")
    isolation_tag: Mapped[str] = mapped_column(String(64), default="test")
    allow_hosts: Mapped[list | None] = mapped_column(JSON, default=list)
    timeout: Mapped[float | None] = mapped_column(Float, default=30.0)
    max_response_bytes: Mapped[int | None] = mapped_column(Integer, default=2000000)
    # 0031（44 号方向 C）：接口环境接入项目维度与软删除（性能模块将复用此底座）
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Execution(Base):
    __tablename__ = "execution"

    id: Mapped[int] = mapped_column(primary_key=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("environment.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(255), default="")
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    execution_mode: Mapped[str] = mapped_column(String(16), default="independent", server_default="independent")
    total: Mapped[int] = mapped_column(Integer, default=0)
    passed: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    case_ids: Mapped[list] = mapped_column(JSON, default=list)
    allure_dir: Mapped[str] = mapped_column(String(512), default="")
    # docs/plans/24 C1：基础设施级失败原因持久化（结构化码 + 脱敏摘要，不存完整 stdout/stderr）
    error_code: Mapped[str] = mapped_column(String(64), default="")
    return_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_summary: Mapped[str] = mapped_column(Text, default="")
    # docs/reviews/2026-12-06 P1-2/P2-4：创建时落库的服务端动态超时（秒，前端轮询上限以它为准）与
    # 失效用例跳过数（启动提示/结果摘要披露「跳过失效 M 条」，区分未执行与执行失败）
    timeout_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skipped_stale: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skipped_conflict: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 0031（44 号方向 C）：执行时项目归属快照（取自执行环境；无环境=未归属；历史行 NULL）
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    # NULL for ordinary and historical runs, including runs after a freeze.
    candidate_binding: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)

    results: Mapped[list["ExecutionResult"]] = relationship(back_populates="execution", cascade="all, delete-orphan")


class ExecutionResult(Base):
    __tablename__ = "execution_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    execution_id: Mapped[int] = mapped_column(ForeignKey("execution.id"))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("test_case.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="")
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str] = mapped_column(Text, default="")
    request_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    response_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    level: Mapped[str] = mapped_column(String(8), default="")
    source: Mapped[str] = mapped_column(String(32), default="")

    execution: Mapped["Execution"] = relationship(back_populates="results")


class LlmCallLog(Base):
    __tablename__ = "llm_call_log"

    id: Mapped[int] = mapped_column(primary_key=True)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    model: Mapped[str] = mapped_column(String(128), default="")
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    operation_id: Mapped[str] = mapped_column(String(255), default="")
    spec_hash: Mapped[str] = mapped_column(String(64), default="")
    request_hash: Mapped[str] = mapped_column(String(64), default="", index=True)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="ok")
    task_type: Mapped[str | None] = mapped_column(String(32), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PromptTemplate(Base):
    __tablename__ = "prompt_template"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(32))
    task_type: Mapped[str | None] = mapped_column(String(32), default="", index=True)
    content: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class PlatformSetting(Base):
    __tablename__ = "platform_setting"

    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(128), unique=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class LlmCache(Base):
    __tablename__ = "llm_cache"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    response: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class ReviewRecord(Base):
    __tablename__ = "review_record"

    id: Mapped[int] = mapped_column(primary_key=True)
    target_type: Mapped[str] = mapped_column(String(32), index=True)
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(32))
    before: Mapped[dict] = mapped_column(JSON, default=dict)
    after: Mapped[dict] = mapped_column(JSON, default=dict)
    reviewer: Mapped[str] = mapped_column(String(128), default="system")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class TestCaseVersion(Base):
    __test__ = False
    __tablename__ = "test_case_version"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("test_case.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    change_source: Mapped[str] = mapped_column(String(32), default="ai")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class GenerationBatch(Base):
    __tablename__ = "generation_batch"

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(32), default="")
    document_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class AiJob(Base):
    __tablename__ = "ai_job"
    # v1.2 0017：幂等唯一约束只覆盖「活跃且指纹非空」行（终态任务不阻塞再次运行）；
    # 与迁移 0017 同步维护（测试环境用 create_all 建表，需元数据一致）
    __table_args__ = (
        Index("ix_ai_job_resource", "resource_type", "resource_id"),
        Index(
            "uq_ai_job_idempotency",
            "type",
            "resource_type",
            "resource_id",
            "input_fingerprint",
            "retry_count",
            unique=True,
            sqlite_where=text("input_fingerprint IS NOT NULL AND status IN ('queued','running','pending')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    prompt_version: Mapped[str] = mapped_column(String(32), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # v1.2 阶段 1 T1-2：任务治理扩展（全可空，存量 NULL 兼容；docs/plans/21 §9）
    resource_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    retry_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_retries: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    current_stage: Mapped[str | None] = mapped_column(String(32), nullable=True)
    progress_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_completed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    progress_failed: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AnalysisChunkCheckpoint(Base):
    __test__ = False
    __tablename__ = "analysis_chunk_checkpoint"
    __table_args__ = (UniqueConstraint("job_id", "chunk_index", name="uq_analysis_chunk_job_chunk"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    document_id: Mapped[int] = mapped_column(Integer, index=True)
    document_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_index: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(255), default="")
    # 块文本内容指纹：续跑复用守卫（docs/plans/16 第 2 步），存量行为 NULL（不参与复用）
    chunk_fp: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, default="")
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, nullable=True)


class DocumentVersion(Base):
    __test__ = False
    __tablename__ = "document_version"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    content_hash: Mapped[str] = mapped_column(String(64), index=True)
    raw: Mapped[str] = mapped_column(Text, default="")
    parsed: Mapped[dict] = mapped_column(JSON, default=dict)
    diagnosis: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)

    document: Mapped["Document"] = relationship(back_populates="versions")


class Project(Base):
    __test__ = False
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255), unique=True)
    description: Mapped[str] = mapped_column(Text, default="")
    system_url: Mapped[str] = mapped_column(String(512), default="")
    status: Mapped[str] = mapped_column(String(32), default="active")
    # 内置项目（0029）：「自动化测试平台（自身）」，不可归档/改名；智能发现「平台自身」判定的依据
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class Requirement(Base):
    __test__ = False
    __tablename__ = "requirement"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    document_version_id: Mapped[int | None] = mapped_column(ForeignKey("document_version.id"), nullable=True)
    module_name: Mapped[str] = mapped_column(String(128), default="", index=True)
    title: Mapped[str] = mapped_column(String(512))
    description: Mapped[str] = mapped_column(Text, default="")
    preconditions: Mapped[list | None] = mapped_column(JSON, default=list)
    postconditions: Mapped[list | None] = mapped_column(JSON, default=list)
    priority: Mapped[str] = mapped_column(String(8), default="P2")
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    reasoning_type: Mapped[str] = mapped_column(String(16), default="unknown")
    review_status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    clarifications: Mapped[list | None] = mapped_column(JSON, default=list)
    meta: Mapped[dict | None] = mapped_column(JSON, default=dict)
    fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    manual_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stale_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class BusinessRule(Base):
    __test__ = False
    __tablename__ = "business_rule"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    rule_type: Mapped[str] = mapped_column(String(32), default="business")
    is_explicit: Mapped[bool] = mapped_column(Boolean, default=True)
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, default=False)
    reasoning_type: Mapped[str] = mapped_column(String(16), default="unknown")
    review_status: Mapped[str] = mapped_column(String(32), default="draft")
    fingerprint: Mapped[str] = mapped_column(String(64), default="", index=True)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    stale_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    stale_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    superseded_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    analysis_revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Evidence(Base):
    __test__ = False
    __tablename__ = "evidence"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    document_version_id: Mapped[int | None] = mapped_column(ForeignKey("document_version.id"), nullable=True)
    target_type: Mapped[str] = mapped_column(String(32), index=True)
    target_id: Mapped[int] = mapped_column(Integer, index=True)
    section: Mapped[str] = mapped_column(String(255), default="")
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paragraph: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quote: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Clarification(Base):
    __test__ = False
    __tablename__ = "clarification"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    question: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(32), default="general")
    status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class RequirementEmbedding(Base):
    __test__ = False
    __tablename__ = "requirement_embedding"

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    model: Mapped[str] = mapped_column(String(128))
    text_hash: Mapped[str] = mapped_column(String(64), index=True)
    vector: Mapped[list | None] = mapped_column(JSON, default=list)
    # v1.2 0018：向量元数据（§5.3B）；存量行 NULL = 无元数据，比较前按同模型+同版本过滤
    dimension: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class Fact(Base):
    """v1.2 §5.2：需求可比较业务事实（确定性规则优先抽取；LLM 补充为可选）。

    Fact 不等于已确认业务规则：携带来源证据与抽取方式/版本/置信度，仅作候选发现输入。
    """

    __test__ = False
    __tablename__ = "fact"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    business_entity: Mapped[str | None] = mapped_column(String(128), nullable=True)
    business_module: Mapped[str | None] = mapped_column(String(128), nullable=True)
    field_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    operator: Mapped[str | None] = mapped_column(String(32), nullable=True)
    value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    scope: Mapped[str | None] = mapped_column(String(255), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(255), nullable=True)
    time_window: Mapped[str | None] = mapped_column(String(32), nullable=True)
    rule_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_evidence_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    extraction_method: Mapped[str] = mapped_column(String(32), default="rule")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    extraction_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class IssueCandidate(Base):
    """v1.2 §5.3/§6.2：候选关系（A<B 规范排序，唯一约束防双向重复），精审结论落 judge_result。"""

    __test__ = False
    __tablename__ = "issue_candidate"
    __table_args__ = (
        UniqueConstraint(
            "document_id",
            "requirement_a_id",
            "requirement_b_id",
            "candidate_type",
            name="uq_issue_candidate_pair_type",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), index=True)
    requirement_a_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), nullable=False)
    requirement_b_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), nullable=False)
    candidate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    judge_result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    model_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)


class EvaluationDataset(Base):
    __test__ = False
    __tablename__ = "evaluation_dataset"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text, default="")
    target_type: Mapped[str] = mapped_column(String(32), default="functional_testcase")
    version: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32), default="active")
    # docs/plans/29 阶段 1：锚点集标记——固定校准样本防退化，不参与滚动替换
    is_anchor: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)


class EvaluationDatasetSample(Base):
    __test__ = False
    __tablename__ = "evaluation_dataset_sample"

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("evaluation_dataset.id"), index=True)
    sample_key: Mapped[str] = mapped_column(String(255))
    requirement_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    test_point_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reference_case_snapshot: Mapped[dict | None] = mapped_column(JSON, default=dict)
    scenario_tags: Mapped[list | None] = mapped_column(JSON, default=list)
    source_type: Mapped[str] = mapped_column(String(32), default="manual")
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class EvaluationRun(Base):
    __test__ = False
    __tablename__ = "evaluation_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    target_type: Mapped[str] = mapped_column(String(32), default="functional_testcase")
    source_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dataset_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    dataset_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    config_snapshot: Mapped[dict | None] = mapped_column(JSON, default=dict)
    target_snapshot: Mapped[list | None] = mapped_column(JSON, default=list)
    total_samples: Mapped[int] = mapped_column(Integer, default=0)
    # docs/plans/52：评测范围透明——截断前匹配候选数与是否因上限截断（报告必须暴露，不能悄悄截断）
    scope_total: Mapped[int] = mapped_column(Integer, default=0)
    scope_truncated: Mapped[bool] = mapped_column(Boolean, default=False)
    # docs/plans/55：校准池——显式 eligible 标记；抽样任务默认 True，普通评测默认 False（不自动进入校准池）
    calibration_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_samples: Mapped[int] = mapped_column(Integer, default=0)
    failed_samples: Mapped[int] = mapped_column(Integer, default=0)
    skipped_samples: Mapped[int] = mapped_column(Integer, default=0)
    metric_summary: Mapped[dict | None] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class EvaluationSampleResult(Base):
    __test__ = False
    __tablename__ = "evaluation_sample_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("evaluation_run.id"), index=True)
    target_ref: Mapped[str | None] = mapped_column(String(255), default="")
    target_snapshot: Mapped[dict | None] = mapped_column(JSON, default=dict)
    rule_results: Mapped[dict | None] = mapped_column(JSON, default=dict)
    reference_results: Mapped[dict | None] = mapped_column(JSON, default=dict)
    judge_results: Mapped[dict | None] = mapped_column(JSON, default=dict)
    overall_status: Mapped[str] = mapped_column(String(32), default="passed")
    issue_codes: Mapped[list | None] = mapped_column(JSON, default=list)
    human_review_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    human_review_note: Mapped[str | None] = mapped_column(Text, default="")
    # docs/plans/29 阶段 2：抽检实测耗时（分钟）——不用 ReviewRecord 墙钟时间冒充人工工时
    human_review_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)


class RequirementTestPoint(Base):
    __test__ = False
    __tablename__ = "requirement_test_point"
    __table_args__ = (UniqueConstraint("requirement_id", "test_point_id", name="uq_requirement_test_point"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    test_point_id: Mapped[int] = mapped_column(ForeignKey("test_point.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class RegressionConstraint(Base):
    """docs/plans/29 阶段 4：缺陷回灌的回归约束（短约束，不复制标准答案）。

    kind：must_include（当前资产应包含该内容）/ must_not（不得包含）/
          must_be_traceable（需求须可追溯）/ must_be_testable（测试点须有可判定预期）。
    status：draft 待确认 / confirmed 参与硬回归 / dismissed 忽略。
    last_check_status：passed / failed / skipped / pending（命中检查结果，只提示不改资产）。
    """

    __test__ = False
    __tablename__ = "regression_constraint"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    document_id: Mapped[int | None] = mapped_column(ForeignKey("document.id"), nullable=True, index=True)
    # docs/plans/56：match_golden 约束绑定的金标数据集（防多金标集同用例取到不确定参考快照）
    dataset_id: Mapped[int | None] = mapped_column(ForeignKey("evaluation_dataset.id"), nullable=True, index=True)
    chain: Mapped[str] = mapped_column(String(16), default="requirement")
    # docs/plans/55：用例链范围限定（functional/api）；仅 chain=testcase 时有效
    case_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), default="must_include")
    note: Mapped[str] = mapped_column(Text, default="")
    evidence_quote: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    last_check_status: Mapped[str] = mapped_column(String(16), default="pending")
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now)


class AIModelConfig(Base):
    __test__ = False
    __tablename__ = "ai_model_config"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), default="deepseek")
    base_url: Mapped[str] = mapped_column(String(512))
    model: Mapped[str] = mapped_column(String(128))
    api_key_ciphertext: Mapped[str] = mapped_column(Text, default="")
    temperature: Mapped[float] = mapped_column(Float, default=0.0)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class QualityCheck(Base):
    __test__ = False
    __tablename__ = "quality_check"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), nullable=True, index=True)
    scope: Mapped[str] = mapped_column(String(16), default="all")
    trigger: Mapped[str] = mapped_column(String(16), default="manual")
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    passed_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    scores: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="passed")
    sections: Mapped[dict] = mapped_column(JSON, default=dict)
    issues: Mapped[list] = mapped_column(JSON, default=list)
    link_stats: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


# ============================================================ Web E2E 冒烟（docs/plans/33/34/35 · WP2a）
# 命名约定：e2e_ 前缀与既有 environment/execution 明确区分；环境/场景/套件带软删；
# run/step_result/artifact 为不可变历史（不软删，按保留策略清理，见 34 §9.1/§9.5）。


class E2EEnvironment(Base):
    __tablename__ = "e2e_environment"
    # code 唯一性（0029 起）为「项目内唯一」：活跃行按 (project_id, code) 判重；
    # 未归属行（project_id IS NULL）单独全局判重（SQLite 复合唯一索引对 NULL 不判重，需兜底索引）。
    __table_args__ = (
        Index(
            "uq_e2e_environment_project_code_active",
            "project_id",
            "code",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_e2e_environment_code_null_project_active",
            "code",
            unique=True,
            sqlite_where=text("deleted_at IS NULL AND project_id IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(64))
    base_url: Mapped[str] = mapped_column(String(512), default="")
    # auth_config: {mode: none|form|manual, username, password_encrypted, login_url, success_locator}
    # 凭证必须经 app/core/crypto.py 加密落库；响应不回传 password_encrypted（只报 has_password）
    auth_config: Mapped[dict] = mapped_column(JSON, default=dict)
    browser_config: Mapped[dict] = mapped_column(JSON, default=dict)
    timeout_config: Mapped[dict] = mapped_column(JSON, default=dict)
    allow_origins: Mapped[list] = mapped_column(JSON, default=list)
    isolated: Mapped[bool] = mapped_column(Boolean, default=False)  # 写操作隔离沙箱标记（34 §9.1）
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)


class E2EScenario(Base):
    __tablename__ = "e2e_scenario"
    # code 唯一性（0029 起）为「项目内唯一」+ 未归属兜底（同 E2EEnvironment 口径）
    __table_args__ = (
        Index(
            "uq_e2e_scenario_project_code_active",
            "project_id",
            "code",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_e2e_scenario_code_null_project_active",
            "code",
            unique=True,
            sqlite_where=text("deleted_at IS NULL AND project_id IS NULL"),
        ),
        Index(
            "uq_e2e_scenario_source_case_active",
            "source_test_case_id",
            unique=True,
            sqlite_where=text(
                "deleted_at IS NULL AND source_test_case_id IS NOT NULL AND source_type = 'testcase_ai'"
            ),
        ),
        Index("ix_e2e_scenario_source_test_point", "source_test_point_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    module: Mapped[str] = mapped_column(String(128), default="")
    name: Mapped[str] = mapped_column(String(255))
    code: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(8), default="P1")
    preconditions: Mapped[list] = mapped_column(JSON, default=list)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    cleanup_steps: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual | ai
    review_status: Mapped[str] = mapped_column(String(32), default="draft", index=True)  # draft | approved
    requires_write: Mapped[bool] = mapped_column(Boolean, default=False, index=True)  # 写操作场景：仅 isolated 环境可执行
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    current_version: Mapped[int] = mapped_column(Integer, default=1)
    # 0032（docs/plans/45 P0-T1 需求追溯）：场景可选关联所测需求（须同项目，NULL=未关联）
    requirement_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    # 0033（docs/plans/49 阶段 1a，独立评审 P1-6）：步骤 DSL 版本，默认 "1.0" 兼容存量；
    # 阶段 1b when/loop 等结构变大时用于新旧 DSL 兼容判断
    schema_version: Mapped[str] = mapped_column(String(16), default="1.0", server_default="1.0")
    # 0035（49 号 1b T2.3）：资产「建议默认模式」元数据（仅创建执行时预填；执行模式本身是 Run 级策略）
    suggested_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # 0039（方案 57）：来源链追溯；历史行保持 NULL，由序列化层派生兼容展示口径
    source_type: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    source_test_case_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_test_point_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_case_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_case_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)


class E2EScenarioVersion(Base):
    """场景版本历史（镜像 TestCaseVersion 模式；34 §9.1）。"""
    __tablename__ = "e2e_scenario_version"

    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("e2e_scenario.id"), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    change_source: Mapped[str] = mapped_column(String(32), default="manual")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class E2ESuite(Base):
    __tablename__ = "e2e_suite"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text, default="")
    scenario_refs: Mapped[list] = mapped_column(JSON, default=list)  # 主体 [{scenario_id, version}]
    # 业务链三阶段（0028）：前置/后置；老套件两列均为空 = 旧链（行为不变）
    setup_refs: Mapped[list] = mapped_column(JSON, default=list)
    teardown_refs: Mapped[list] = mapped_column(JSON, default=list)
    config: Mapped[dict] = mapped_column(JSON, default=dict)  # flow 链策略 + continue_on_failure 等
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)


class E2ERun(Base):
    """执行记录（不可变历史；不软删）。生命周期独立于 AiJob（33 §8.7/34 §9.1）。"""
    __tablename__ = "e2e_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    suite_id: Mapped[int | None] = mapped_column(ForeignKey("e2e_suite.id"), nullable=True, index=True)
    environment_id: Mapped[int | None] = mapped_column(ForeignKey("e2e_environment.id"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)  # queued/preparing/running/passed/failed/error/cancelled/interrupted
    trigger_type: Mapped[str] = mapped_column(String(16), default="manual")  # manual | ai
    # 0035（49 号 1b T2.3）：执行期策略（Run 级），smoke|regression；存量默认 smoke
    execution_mode: Mapped[str] = mapped_column(String(16), default="smoke", server_default="smoke")
    config_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    scenario_snapshot: Mapped[list] = mapped_column(JSON, default=list)
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    passed_count: Mapped[int] = mapped_column(Integer, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    blocked_count: Mapped[int] = mapped_column(Integer, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0)
    runner_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chromium_pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error_summary: Mapped[str] = mapped_column(Text, default="")
    # AI 失败分析结论（33 §11.2）：只存分析，不改变 run 原始状态
    analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class E2EStepResult(Base):
    __tablename__ = "e2e_step_result"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("e2e_run.id"), index=True)
    scenario_id: Mapped[int | None] = mapped_column(ForeignKey("e2e_scenario.id"), nullable=True, index=True)
    scenario_version: Mapped[int] = mapped_column(Integer, default=0)
    phase: Mapped[str] = mapped_column(String(16), default="main")  # setup|main|teardown（0028）
    step_index: Mapped[int] = mapped_column(Integer, default=0)
    # 0034（49 号 1b T2.2）：循环轮次——repeat 展开的子步骤按 round=1..N 落库，
    # 非循环步骤保持 0（存量兼容）；循环摘要行 action="repeat"/"repeat:round"
    round: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    action: Mapped[str] = mapped_column(String(32), default="")
    target_snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    expected: Mapped[dict] = mapped_column(JSON, default=dict)
    actual: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="")
    error_code: Mapped[str] = mapped_column(String(16), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class E2EArtifact(Base):
    __tablename__ = "e2e_artifact"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("e2e_run.id"), index=True)
    step_result_id: Mapped[int | None] = mapped_column(ForeignKey("e2e_step_result.id"), nullable=True, index=True)
    artifact_type: Mapped[str] = mapped_column(String(32), default="")  # SCREENSHOT | TRACE | LOG | VIDEO
    relative_path: Mapped[str] = mapped_column(String(512), default="")
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)


class E2ELocatorCheck(Base):
    """页面探测/定位器验证历史（方案 58 · 迭代 2A）；只记录事实，不改 steps。"""
    __tablename__ = "e2e_locator_check"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    scenario_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    phase: Mapped[str] = mapped_column(String(16), default="main")
    step_index: Mapped[int] = mapped_column(Integer, default=0)
    action: Mapped[str] = mapped_column(String(32), default="")
    locator: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="")
    match_count: Mapped[int] = mapped_column(Integer, default=0)
    page_url: Mapped[str] = mapped_column(String(512), default="")
    page_title: Mapped[str] = mapped_column(String(255), default="")
    screenshot_path: Mapped[str] = mapped_column(String(512), default="")
    dom_excerpt: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    checked_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)
    checked_by: Mapped[str] = mapped_column(String(128), default="ui")


class E2ESourceScan(Base):
    """源码辅助探索的扫描快照（34 §6）：候选永远只是 Draft 素材，不自动审核/执行。"""
    __tablename__ = "e2e_source_scan"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # 0029：扫描归属项目
    commit: Mapped[str] = mapped_column(String(64), default="")
    files: Mapped[list] = mapped_column(JSON, default=list)  # [{path, fingerprint}]
    candidates: Mapped[list] = mapped_column(JSON, default=list)  # 候选路径（含 source_refs/uncertainty/imported_scenario_id）
    warnings: Mapped[list | None] = mapped_column(JSON, nullable=True)  # 0030：结构层扫描警告（随快照落库）
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now, index=True)


class E2ESourceConfig(Base):
    """项目级「被测系统源码位置」配置（0030 · docs/plans/40 方案 B 多目标智能发现）。

    内置项目使用平台默认布局（不建配置行）；非内置项目配置后即可对其源码执行智能发现。
    路径均相对仓库根；保存时校验存在性（路由文件必填）。"""
    __tablename__ = "e2e_source_config"
    __table_args__ = (Index("uq_e2e_source_config_project", "project_id", unique=True),)

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, nullable=False)
    repo_root: Mapped[str] = mapped_column(String(512))
    routes_file: Mapped[str] = mapped_column(String(512))
    views_dir: Mapped[str] = mapped_column(String(512), default="")
    api_dir: Mapped[str] = mapped_column(String(512), default="")
    backend_route_files: Mapped[list] = mapped_column(JSON, default=list)  # [{file, prefix}]
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, default=_now, onupdate=_now, nullable=True)


class ReviewWorksheet(Base):
    """本版人工核验范围与按提交顺序保存的观察记录，不产生自动执行结果。"""
    __tablename__ = "review_worksheet"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    title: Mapped[str] = mapped_column(String(160))
    build: Mapped[str] = mapped_column(String(120))
    environment: Mapped[str] = mapped_column(String(120))
    owner: Mapped[str] = mapped_column(String(80))
    preparation: Mapped[str] = mapped_column(Text)
    cleanup: Mapped[str] = mapped_column(Text)
    items: Mapped[list] = mapped_column(JSON)
    events: Mapped[list] = mapped_column(JSON, default=list)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)


class FixtureBatch(Base):
    """登记 113。独立于需求版本的可回收合成样本；轨迹只追加到 ReviewRecord。"""
    __tablename__ = "fixture_batch"
    __table_args__ = (
        Index("uq_fixture_request", "project_id", "request_id", unique=True),
        Index("uq_fixture_live_source", "project_id", "preparation_id", unique=True,
              sqlite_where=text("deleted_at IS NULL AND status != 'cleaned'")),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    preparation_id: Mapped[int] = mapped_column(ForeignKey("requirement.id"), index=True)
    source_token: Mapped[str] = mapped_column(String(64))
    source_title: Mapped[str] = mapped_column(String(160))
    request_id: Mapped[str] = mapped_column(String(32))
    request_digest: Mapped[str] = mapped_column(String(64))
    recipe: Mapped[str] = mapped_column(String(32))
    recipe_digest: Mapped[str] = mapped_column(String(64))
    recipe_version: Mapped[int] = mapped_column(Integer, default=1)
    exclusive: Mapped[bool] = mapped_column(Boolean, default=False)
    rows: Mapped[list] = mapped_column(JSON, default=list)
    manifest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
