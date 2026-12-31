"""A2 第二组：接口执行响应契约（列表 / 预演 / 创建 / 详情 / 取消）。

设计要点：
- 字段顺序与现响应一致；可空字段显式 `T | None` 且必需（键始终存在，值可为 null）。
- 全部模型 `extra="allow"`：兼容未来字段，禁止因 response_model 过滤已有/新增字段；
  `ExecutionResult` 的 snapshot 保持动态字典，脱敏后的任意嵌套键原样透传。
- 创建端点兼容两种结构：
  * `ExecutionSyncResponse`（wait=true）：同步非空 12 键；零用例时无 `status/error_code`
    （两字段为可选默认值，路由 `response_model_exclude_unset=True` 在输出时省略未设置项）；
  * `ExecutionBackgroundResponse`（wait=false）：仅 6 键，`status="running"`。
  `ExecutionCreateResponse` 为二者联合；同步 status 仅终态 completed/failed/cancelled，
  与后台 running 联合互斥，前端可据 status 判别。
- 错误响应保持现有结构：400 策略错误 detail 为字符串或 `{message, errors}` 对象；
  404/409/429/详情 400 为字符串 detail；422 沿用 FastAPI 默认。
- 本模块只做响应契约；不改执行服务、状态机、并发闸、取消竞态、派发/顺序链/脱敏引擎。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, StrictInt


class ExecutionSummary(BaseModel):
    """GET /api/executions 列表项（20 键，顺序同现响应）。"""

    model_config = ConfigDict(extra="allow")

    id: StrictInt
    name: str
    environment_id: StrictInt | None
    environment_name: str
    project_id: StrictInt | None
    project_name: str
    project_status: str
    status: str
    total: StrictInt
    passed: StrictInt
    failed: StrictInt
    started_at: datetime | None
    finished_at: datetime | None
    allure_dir: str
    execution_mode: Literal["independent", "sequence"]
    error_code: str
    error_summary: str
    timeout_seconds: StrictInt | None
    skipped_stale: StrictInt | None
    skipped_conflict: StrictInt | None
    outcome_warning: str | None = None


class ExecutionPage(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[ExecutionSummary]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class CandidateObservation(BaseModel):
    plan_id: str
    build: str
    source: Literal["manual"]
    observed_at: str


class ExecutionBrief(BaseModel):
    """GET /api/executions/{id} 的 execution 对象（16 个必需字段，清单执行另含人工观察）。"""

    model_config = ConfigDict(extra="allow")

    id: StrictInt
    status: str
    total: StrictInt
    passed: StrictInt
    failed: StrictInt
    allure_dir: str
    execution_mode: Literal["independent", "sequence"]
    case_ids: list[StrictInt]
    error_code: str
    return_code: StrictInt | None
    error_summary: str
    timeout_seconds: StrictInt | None
    skipped_stale: StrictInt | None
    skipped_conflict: StrictInt | None
    project_id: StrictInt | None
    project_name: str
    candidate: CandidateObservation | None = None
    outcome_warning: str | None = None


class ExecutionResult(BaseModel):
    """执行详情 results 项；snapshot 为动态脱敏对象，任意键原样保留。"""

    model_config = ConfigDict(extra="allow")

    case_id: StrictInt | None
    status: str
    level: str
    source: str
    duration_ms: StrictInt
    error_message: str
    request_snapshot: dict[str, Any]
    response_snapshot: dict[str, Any]
    result_id: StrictInt | None = None


class ExecutionFailureSummary(BaseModel):
    result_id: StrictInt
    case_id: StrictInt | None
    page: StrictInt
    diagnostics: dict[str, Any] | None


class ExecutionDetail(BaseModel):
    model_config = ConfigDict(extra="allow")

    execution: ExecutionBrief
    total_results: StrictInt
    results: list[ExecutionResult]
    first_failure: ExecutionFailureSummary | None = None


class ApiEnvironmentRow(BaseModel):
    id: StrictInt
    project_id: StrictInt | None
    project_name: str
    project_status: str
    name: str
    base_url: str
    allow_writes: bool
    allow_hosts: list[str]
    timeout: float
    max_response_bytes: StrictInt
    revision: str


class ApiEnvironmentReset(BaseModel):
    id: StrictInt
    name: str
    reason: str


class ApiOwnershipPreview(BaseModel):
    project_id: StrictInt
    project_name: str
    total: StrictInt
    token_count: StrictInt
    writable_count: StrictInt
    protected_environments: StrictInt
    page: StrictInt
    size: StrictInt
    resets: list[ApiEnvironmentReset]
    revision: str


class ApiEnvironmentPage(BaseModel):
    items: list[ApiEnvironmentRow]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class ExecutionPreviewCase(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: StrictInt
    # 历史 TestCase.version 列可空；保留真实可空性，避免旧数据预演 500。
    version: StrictInt | None
    name: str
    level: str
    outcome_warning: str | None = None
    assertion_error: str | None = None


class ExecutionPreview(BaseModel):
    """POST /api/executions/preview 响应（12 个必需字段，清单预演另含编号）。"""

    model_config = ConfigDict(extra="allow")

    execution_mode: Literal["independent", "sequence"]
    project_id: StrictInt | None
    total: StrictInt
    skipped_stale: StrictInt
    skipped_conflict: StrictInt
    selection_digest: str
    selection_mode: Literal["explicit", "filtered"]
    case_ids: list[StrictInt]
    cases: list[ExecutionPreviewCase]
    project_name: str
    environment_name: str
    base_url: str
    candidate_plan_id: str | None = None
    environment_id: StrictInt | None = None
    allow_writes: bool | None = None
    write_positions: list[StrictInt] | None = None


class ExecutionSyncResponse(BaseModel):
    """同步执行（wait=true）响应。

    同步非空返回 12 键；零用例返回 10 键（无 status/error_code）。
    `status`/`error_code` 的默认值仅用于让 Pydantic 接受缺省输入并在校验后保持
    `model_fields_set` 不含它们；路由配合 `response_model_exclude_unset=True` 输出时省略。
    `status` 仅允许同步终态，与后台分支的 `running` 互斥，便于联合判别。
    """

    model_config = ConfigDict(extra="allow")

    execution_id: StrictInt
    status: Literal["completed", "failed", "cancelled"] = "completed"
    total: StrictInt
    passed: StrictInt
    failed: StrictInt
    allure_dir: str
    error_code: str = ""
    returncode: StrictInt
    stdout: str
    skipped_stale: StrictInt
    skipped_conflict: StrictInt
    timeout_seconds: StrictInt


class ExecutionBackgroundResponse(BaseModel):
    """后台执行（wait=false）立即返回结构（6 键）。"""

    model_config = ConfigDict(extra="allow")

    execution_id: StrictInt
    status: Literal["running"]
    total: StrictInt
    skipped_stale: StrictInt
    skipped_conflict: StrictInt
    timeout_seconds: StrictInt


# POST /api/executions 200：同步/后台两种返回结构（保持各自键集合）。
ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse


class ExecutionCancelResponse(BaseModel):
    """成功取消执行（200）响应；不存在/已终态/状态变化由 409 表示。"""

    model_config = ConfigDict(extra="allow")

    cancelled: Literal[True]
    execution_id: StrictInt
    status: Literal["cancelled"]


class ExecutionPolicyErrorDetail(BaseModel):
    """精确选例整批阻断等策略错误的 detail 对象结构（既有 `{message, errors}`）。"""

    model_config = ConfigDict(extra="allow")

    message: str
    errors: list[str]


class ExecutionPolicyError(BaseModel):
    """预演/创建 400 策略错误：detail 可为字符串或 `{message, errors}` 对象。"""

    model_config = ConfigDict(extra="allow")

    detail: str | ExecutionPolicyErrorDetail


class ExecutionSimpleError(BaseModel):
    """404/409/429 以及详情 400 的字符串 detail 错误结构。"""

    model_config = ConfigDict(extra="allow")

    detail: str
