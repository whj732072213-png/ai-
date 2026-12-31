"""A2 第一组：项目接口响应契约（列表 / 详情 / 归档预览与确认）。

核心字段与当前基线统计字段显式声明且必填；`extra="allow"` 保留 `project_assets`
注册机制带来的未来动态统计键（如新模块的 `performance_runs`）与兼容新增字段，
禁止因 response_model 过滤动态 counts。

归档响应分两种实际键集合：
- 预览 `ProjectArchivePreview`：`deleted=false, requires_confirm=true, affected`；
- 确认 `ProjectArchiveConfirmed`：`deleted=true, affected`；
`ProjectArchiveResponse` 为二者联合；`affected` 的基线归档键必填，未来归档钩子新键经
`ProjectArchiveAffected.extra="allow"` 原样保留。
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt


class ProjectBrief(BaseModel):
    """项目列表/详情响应契约（字段与 `_project_brief` 对应）。"""

    model_config = ConfigDict(extra="allow")

    id: StrictInt
    name: str
    description: str
    system_url: str
    status: str
    is_builtin: StrictBool
    created_at: datetime
    updated_at: datetime

    # 基线统计贡献（project_assets.register_count_provider 当前已注册）
    documents: StrictInt
    requirements: StrictInt
    testpoints: StrictInt
    testcases: StrictInt
    environments: StrictInt
    executions: StrictInt
    e2e_environments: StrictInt
    e2e_scenarios: StrictInt
    e2e_suites: StrictInt
    e2e_runs: StrictInt


class ProjectPage(BaseModel):
    model_config = ConfigDict(extra="allow")

    items: list[ProjectBrief]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class ProjectArchiveAffected(BaseModel):
    """归档影响面计数：基线归档钩子键必填；未来注册钩子的新键经 extra 保留。"""

    model_config = ConfigDict(extra="allow")

    documents: StrictInt
    requirements: StrictInt
    testpoints: StrictInt
    testcases: StrictInt
    environments: StrictInt
    e2e_environments: StrictInt
    e2e_scenarios: StrictInt
    e2e_suites: StrictInt


class ProjectArchivePreview(BaseModel):
    model_config = ConfigDict(extra="allow")

    deleted: Literal[False]
    requires_confirm: Literal[True]
    affected: ProjectArchiveAffected


class ProjectArchiveConfirmed(BaseModel):
    model_config = ConfigDict(extra="allow")

    deleted: Literal[True]
    affected: ProjectArchiveAffected


# DELETE /api/projects/{id} 200：预览/确认两种响应（保持各自键集合）。
ProjectArchiveResponse = ProjectArchivePreview | ProjectArchiveConfirmed


class ProjectError(BaseModel):
    """项目端点 400/404 业务错误的 OpenAPI 响应结构。"""

    model_config = ConfigDict(extra="allow")

    detail: str = Field(description="错误说明（既有文案不变）")
