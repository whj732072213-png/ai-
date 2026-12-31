"""工作台只读聚合端点（方案 60 §5.1 · F1a）。

- `GET /api/dashboard/summary`：纯只读、零副作用、零迁移；每个数据源独立降级（失败源 null + errors 标记）；
- 口径与 `/api/e2e/runs/stats`、`/api/clarifications/summary`、`/api/projects` 同源；
- 不承载动态数据（AI 配置/调用日志、任务列表、最近操作、执行动态 feed 仍走各自端点）。
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.dashboard.service import get_dashboard_summary

dashboard_router = APIRouter(prefix="/api/dashboard")


@dashboard_router.get("/summary")
def dashboard_summary(db: Session = Depends(get_db)):
    """工作台首页只读聚合（资产 / 质疑点 / E2E / 执行 / 项目 / 错误标记）。"""
    return get_dashboard_summary(db)
