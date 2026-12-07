"""审核/恢复统一判定与恢复副作用（B0 决策清单 v3.2 B5/B6/D6/D13 · v1.4 T4）。

边界（T4）：只做通用校验 / 资格判定 / 恢复副作用；不统一领域模型、不持有业务领域规则。
- 恢复副作用只清 stale 三列（stale/stale_reason/stale_at），不动 locked/manual_edited/review_status（B5.2）；
- 恢复不确认/清除冲突（F6 矩阵：恢复与冲突确认是两条独立生命周期）。
"""
from typing import Any

from app.core.conflict import get_conflicts, has_unresolved
from app.core.protection import is_protected_obj
from app.core.stale import (
    MANUAL_STALE_REASONS,
    SYSTEM_STALE_REASONS,
    STALE_REASON_UPSTREAM,
)

# 上游有效性分类（B6 判定表对外主分类 → skipped 映射）
UPSTREAM_ALLOWED = "allowed"
UPSTREAM_UNVERIFIED = "skipped_unverified"          # 链断裂/不存在/无法验证/上游 stale NULL
UPSTREAM_MANUAL = "skipped_manual_upstream"          # 上游人为失效
UPSTREAM_UNRESOLVED = "skipped_unresolved_upstream"  # 上游其他失效
UPSTREAM_CONFLICT = "skipped_conflict_upstream"      # 上游有效但有未解决冲突


class ReviewError(ValueError):
    """业务校验失败（路由层按需转 400/409）。"""


def ensure_not_stale(obj: Any, *, asset_type: str) -> None:
    """单条审核前置（D6）：stale=true → 409。deleted 由路由层 404。"""
    if getattr(obj, "stale", None) is True:
        raise ReviewError(f"{asset_type} 已失效，无法单条复核")


def upstream_classify(upstream: Any | None) -> str:
    """B6 上游有效性判定表。upstream=None 表示链断裂/上游不存在。"""
    if upstream is None or getattr(upstream, "deleted_at", None) is not None:
        return UPSTREAM_UNVERIFIED
    stale = getattr(upstream, "stale", None)
    if stale is None:
        return UPSTREAM_UNVERIFIED
    if stale is True:
        reason = getattr(upstream, "stale_reason", None)
        if reason in MANUAL_STALE_REASONS:
            return UPSTREAM_MANUAL
        return UPSTREAM_UNRESOLVED
    # stale is False：上游有效，但仍需无未解决冲突（B6 优先级 4）
    if has_unresolved(get_conflicts(upstream)):
        return UPSTREAM_CONFLICT
    return UPSTREAM_ALLOWED


def restore_eligibility(
    obj: Any,
    *,
    upstream_class: str = UPSTREAM_ALLOWED,
    allow_protected: bool = True,
) -> tuple[bool, str]:
    """恢复资格（B5.1）。返回 (allowed, skip_reason)。

    - allow_protected=True：单条恢复超集（允许人为失效/受保护/NULL 原因，但需路由层二次确认）；
    - allow_protected=False：批量恢复严格子集（只允许系统自动失效 + 通过上游追溯的 upstream_invalid）。
    """
    if getattr(obj, "deleted_at", None) is not None:
        return False, "not_found"
    if getattr(obj, "stale", None) is not True:
        return False, "skipped_not_stale"
    reason = getattr(obj, "stale_reason", None)

    if reason in SYSTEM_STALE_REASONS:
        return True, "allowed"

    if reason == STALE_REASON_UPSTREAM:
        if upstream_class == UPSTREAM_ALLOWED:
            return True, "allowed"
        return False, upstream_class

    if not allow_protected:
        # 批量恢复严格子集：人为失效/受保护/NULL 原因一律跳过
        if reason in MANUAL_STALE_REASONS:
            return False, "skipped_manual"
        if is_protected_obj(obj):
            return False, "skipped_protected"
        return False, "skipped_unverified"  # reason IS NULL（不猜测）

    # 单条恢复超集：人为失效 / 受保护 / NULL 原因，均需 confirm+reason+二次确认（路由层把关）
    return True, "allowed"


def apply_restore(obj: Any) -> None:
    """恢复副作用（B5.2/B5.4）：清 stale 三列，不清保护字段、不清冲突、不改内容。"""
    obj.stale = False
    obj.stale_reason = None
    obj.stale_at = None
