"""A1 任务接口契约试点：响应模型（单一来源）。

- `JobBrief`：`GET /api/jobs`、`GET /api/jobs/{job_id}`、`POST /api/jobs/{job_id}/cancel`
  以及 `_job_brief` 其他复用点的稳定响应结构。
- `JobRetryResponse`：`POST /api/jobs/{job_id}/retry` 的响应；新建时省略 `reused`，
  幂等复用时返回 `reused=true`（保持历史响应键集合）。
- `JobError`：404/409 业务错误的 OpenAPI 契约（运行时仍由 HTTPException 抛出）。

兼容性策略：所有当前字段均显式声明且必填，字段丢失/类型变化会被响应校验与测试发现；
`extra="allow"` 允许未来兼容新增字段原样透传，不做过滤；`params` / `result` 保持动态
JSON 对象结构，不定义固定键。`status` 是历史原始值，`status_norm` 是规范映射值；
运行中僵尸任务仍为 `status=status_norm="running"` + `is_stalled=true`，不是 `stalled` 状态。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt


class JobBrief(BaseModel):
    """任务列表/详情/取消接口的完整响应契约（字段与 `_job_brief` 一一对应）。"""

    model_config = ConfigDict(extra="allow")

    id: StrictInt
    type: str
    status: str = Field(description="历史原始任务状态，原样保留（如 succeeded/partial_succeeded/queued）")
    status_norm: str = Field(description="规范状态映射（如 completed/partial_success/pending）；未知值原样，空值 unknown")
    stage: str | None = Field(description="result.stage 优先，回退 current_stage")
    progress: StrictInt
    params: dict[str, Any] = Field(description="任务入参，动态 JSON 对象")
    result: dict[str, Any] = Field(description="任务结果/进度快照，动态 JSON 对象")
    prompt_version: str = Field(description="任务创建时的 Prompt 版本；空串表示未记录")
    error: str = Field(description="失败/取消说明；空串表示无错误")
    error_code: str | None = Field(description="结构化失败码，如 stalled")
    retry_count: StrictInt = Field(description="重试代次；历史 NULL 归一为 0")
    heartbeat_at: datetime | None
    cancel_requested_at: datetime | None
    created_at: datetime
    updated_at: datetime | None
    is_stalled: StrictBool = Field(description="仅运行中且本进程无线程、最后活跃超过 stall 阈值时为 true")
    finished_at: datetime | None


class JobRetryResponse(BaseModel):
    """重试接口响应；`reused` 仅在幂等复用活跃重试任务时出现。"""

    model_config = ConfigDict(extra="allow")

    job_id: StrictInt
    status: str
    retry_of: StrictInt
    reused: StrictBool = Field(default=False, description="复用已有活跃重试任务时为 true；新建响应省略该字段")


class JobError(BaseModel):
    """任务端点 404/409 业务错误的 OpenAPI 响应结构。"""

    model_config = ConfigDict(extra="allow")

    detail: str
