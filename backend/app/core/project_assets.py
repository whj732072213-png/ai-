"""平台级项目资产联动注册机制（docs/plans/43 §0.5 INF1/INF2/INF3 · 44 号方向 A）。

- INF1 `validate_project_ref`：资产创建/更新/导入时校验 project 存在且未归档；
- INF2 归档联动：模块注册资产处置钩子，`delete_project` 遍历注册表（不再硬编码资产类型，
  历史教训：E2E 资产因未注册而被归档漏掉，成为幽灵数据）；
- INF3 统计贡献：模块注册计数函数，`_project_brief` 聚合（项目卡/工作台自动带新模块口径）。

新模块（如性能测试）注册即接入，无需修改 delete_project / _project_brief 核心函数。
钩子必须幂等、只做软删（平台软删除全局约定）、返回 affected 计数。
"""
from collections.abc import Callable, Iterable
from datetime import datetime
from inspect import iscoroutinefunction, signature

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

Counts = dict[str, int]
ArchiveHook = Callable[[Session, int, datetime | None, bool], Counts]
CountProvider = Callable[[Session, int], Counts]
_ARCHIVE_HOOKS: dict[str, ArchiveHook] = {}
_COUNT_PROVIDERS: dict[str, CountProvider] = {}

# 贡献值在项目详情中与项目身份字段平铺，不能覆盖身份或状态。
_PROJECT_FIELDS = frozenset({
    "id", "name", "description", "system_url", "status", "is_builtin", "created_at", "updated_at"
})


def _register(registry: dict, key: str, fn: Callable, arity: int) -> None:
    if not isinstance(key, str) or not key or key.strip() != key:
        raise ValueError("注册名必须是非空字符串且首尾不能有空白")
    if not callable(fn) or iscoroutinefunction(fn):
        raise TypeError(f"{key} 需要同步回调函数")
    try:
        signature(fn).bind(*([None] * arity))
    except (TypeError, ValueError) as exc:
        raise TypeError(f"{key} 回调需要支持 {arity} 个位置参数") from exc
    if key in registry and registry[key] is not fn:
        raise ValueError(f"项目资产注册名 {key} 已被其他回调占用")
    registry[key] = fn


def register_archive_hook(key: str, fn: ArchiveHook) -> None:
    """同一函数可重复注册。预览不落库，执行只修改当前事务。"""
    _register(_ARCHIVE_HOOKS, key, fn, 4)


def register_count_provider(key: str, fn: CountProvider) -> None:
    """返回独立、非负的统计项，同一函数可重复注册。"""
    _register(_COUNT_PROVIDERS, key, fn, 2)


class RowCounts:
    """按项目统计资产行数。支持批量读取整页，单项目和项目列表共用软删与零值语义。"""

    def __init__(self, *, omit_zero: bool = False, **models: type):
        self.models = models
        self.omit_zero = omit_zero

    def by_project(self, db: Session, ids: list[int]) -> dict[int, Counts]:
        counts: dict[int, Counts] = {pid: {} for pid in ids}
        for key, model in self.models.items():
            if not self.omit_zero:
                for row in counts.values():
                    row[key] = 0
            query = db.query(model.project_id, func.count()).filter(model.project_id.in_(ids))
            if hasattr(model, "deleted_at"):
                query = query.filter(model.deleted_at.is_(None))
            for pid, total in query.group_by(model.project_id):
                counts[pid][key] = total
        return counts

    def __call__(self, db: Session, project_id: int) -> Counts:
        return self.by_project(db, [project_id])[project_id]


def project_page_counts(db: Session, ids: list[int]) -> dict[int, Counts]:
    """普通回调仍逐项目调用，已注册的行数统计只按表分组一次。无跨请求缓存。"""
    if not ids:
        return {}
    providers = tuple(_COUNT_PROVIDERS.items())
    grouped = {key: fn.by_project(db, ids) for key, fn in providers if isinstance(fn, RowCounts)}
    return {
        pid: _merge((key, grouped[key][pid] if key in grouped else fn(db, pid)) for key, fn in providers)
        for pid in ids
    }


def _collect(registry: dict, *args) -> Counts:
    return _merge((key, fn(*args)) for key, fn in tuple(registry.items()))


def _merge(contributions: Iterable[tuple[str, Counts]]) -> Counts:
    counts: Counts = {}
    owner: dict[str, str] = {}
    for module, values in contributions:
        if not isinstance(values, dict):
            raise ValueError(f"{module} 必须返回计数字典")
        for key, value in values.items():
            if not isinstance(key, str) or not key or key.strip() != key or key in _PROJECT_FIELDS:
                raise ValueError(f"{module} 的计数键 {key!r} 无效或已保留")
            if key in owner:
                raise ValueError(f"计数键 {key} 同时来自 {owner[key]} 和 {module}")
            if type(value) is not int or value < 0:
                raise ValueError(f"{module} 的计数 {key} 必须是非负整数")
            counts[key] = value
            owner[key] = module
    return counts


def validate_project_ref(db: Session, project_id: int | None) -> None:
    """INF1：project_id 非空时必须指向存在且未归档的项目；否则 400（指明原因）。"""
    if project_id is None:
        return
    from app.models import Project  # 延迟导入，避免循环

    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=400, detail=f"项目 #{project_id} 不存在，请重新选择项目")
    if project.status == "archived":
        raise HTTPException(status_code=400, detail=f"项目「{project.name}」已归档，不能再写入资产")


def project_archive_preview(db: Session, project_id: int) -> dict[str, int]:
    """归档影响面预检（不落库）：返回各注册模块的资产计数。"""
    return _collect(_ARCHIVE_HOOKS, db, project_id, None, False)


def archive_project_assets(db: Session, project_id: int) -> Counts:
    """同批资产使用相同软删时间，提交与回滚由调用者控制。"""
    return _collect(_ARCHIVE_HOOKS, db, project_id, datetime.utcnow(), True)


def project_asset_counts(db: Session, project_id: int) -> Counts:
    """聚合各模块统计贡献。"""
    return _collect(_COUNT_PROVIDERS, db, project_id)
