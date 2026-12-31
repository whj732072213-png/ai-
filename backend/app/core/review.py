"""审核/恢复统一判定与恢复副作用（B0 决策清单 v3.2 B5/B6/D6/D13 · v1.4 T4）。

边界（T4）：只做通用校验 / 资格判定 / 恢复副作用；不统一领域模型、不持有业务领域规则。
- 恢复副作用只清 stale 三列（stale/stale_reason/stale_at），不动 locked/manual_edited/review_status（B5.2）；
- 恢复不确认/清除冲突（F6 矩阵：恢复与冲突确认是两条独立生命周期）。
"""
from typing import Any

from app.core.fingerprint import build
from app.core.conflict import get_conflicts, has_unresolved
from app.core.protection import is_protected_obj
from app.core.stale import (
    MANUAL_STALE_REASONS,
    SYSTEM_STALE_REASONS,
    STALE_REASON_UPSTREAM,
)

# Read-only group for the design lists. It is never a stored status or a decision.
UNREVIEWED = ("needs_review", "draft", "generated")


def status_filter(column, status: str):
    return column.in_(UNREVIEWED) if status == "unreviewed" else column == status


# 上游有效性分类（B6 判定表对外主分类 → skipped 映射）
UPSTREAM_ALLOWED = "allowed"
UPSTREAM_UNVERIFIED = "skipped_unverified"          # 链断裂/不存在/无法验证/上游 stale NULL
UPSTREAM_MANUAL = "skipped_manual_upstream"          # 上游人为失效
UPSTREAM_UNRESOLVED = "skipped_unresolved_upstream"  # 上游其他失效
UPSTREAM_CONFLICT = "skipped_conflict_upstream"      # 上游有效但有未解决冲突


class ReviewError(ValueError):
    """业务校验失败（路由层按需转 400/409）。"""


def revision(obj) -> str:
    """A read-only identity for what was displayed. Never replace the stable generation fingerprint.

    API payloads are deliberately deferred on list pages. Their edits already bump
    the case version and timestamp. Points can change without bumping a version.
    """
    values = {col.key: getattr(obj, col.key) for col in obj.__table__.columns
              if col.key not in ("request", "assertions")}
    return build({"type": obj.__tablename__, "row": values})


CHANGED = "内容、状态或本次复核范围已变化，未提交。请先保留修改，再核对刷新后的记录。"


def check_revision(obj, expected: str | None, *, revision_for=revision) -> None:
    if expected is not None and (obj is None or revision_for(obj) != expected):
        raise ReviewError(CHANGED)


def check_deletion(kind, *groups, confirm: bool, expected: str | None) -> dict:
    """Bind the preview to the actual descendants, including equal-count edits and substitutions."""
    if confirm and expected is None:
        return {}  # Keep existing one-shot clients working. The browser always sends the proof.
    token = build({
        "delete": kind,
        "chain": [sorted(revision(item) for item in group) for group in groups],
    })
    if confirm and expected != token:
        raise ReviewError("记录或下游影响已变化，未删除。请刷新后重新核对删除范围。")
    return {"preview_token": token}


def check_preview(kind: str, action: str, ids: list[int], selected: list, eligible: list, *,
                  dry_run: bool, expected_revisions: dict[int, str] | None,
                  preview_token: str | None, revision_for=revision) -> dict:
    """预演仅绑定本次可处理的子集。提交在获得写锁后重算，整批校验先于第一条更改。"""
    if not dry_run and expected_revisions is None and preview_token is None:
        return {}  # 兼容不经预演的一次性 API 调用。
    versions = {item.id: revision_for(item) for item in selected}
    if expected_revisions is not None and (set(ids) != set(versions) or versions != expected_revisions):
        raise ReviewError(CHANGED)
    current = {item.id: versions[item.id] for item in eligible}
    token = build({"kind": kind, "action": action, "eligible": current})
    if dry_run:
        return {"preview_token": token}
    if (len(ids) != len(current) or set(ids) != set(current)
            or (preview_token is not None and preview_token != token)):
        raise ReviewError(CHANGED)
    return {}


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
