"""冲突存储（B0 决策清单 v3.2 B8/B10/B18）：受保护资产遇上游变化的资产级标记。

冲突 ID = `cf_` + sha256(asset_type:asset_id:source_type:source_id)[:32]（128 bit 截断，派生标识）。
幂等键 = `(asset_type, asset_id, source_type, source_id)`（业务唯一性依据，同键 upsert 幂等）。
存储位置：Requirement.meta / TestPoint.extra / TestCase.meta 顶层 `conflicts` 数组（SQLAlchemy JSON 须整字典回写）。

注意：冲突是「受保护资产的上游变化」标记，与失效（stale）是两条独立生命周期——
冲突确认不清 stale，恢复不清冲突（见 v3.2 F6 矩阵）。
"""
import hashlib
from datetime import datetime, timezone
from typing import Any

CONFLICT_SOURCE_TYPES = frozenset(
    {
        "requirement_merged",
        "requirement_split",
        "absent_in_reanalysis",
        "rule_absent_on_reanalysis",
        "not_regenerated",
        "upstream_invalid",
        "semantic_point_rebind",
    }
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def conflict_id(asset_type: str, asset_id: int, source_type: str, source_id: int) -> str:
    """派生冲突 ID（128 bit 截断，含资产维度避免跨资产 ack 歧义）。"""
    if source_type not in CONFLICT_SOURCE_TYPES:
        raise ValueError(f"未知冲突来源类型: {source_type}")
    if source_id is None or source_id <= 0:
        raise ValueError(f"冲突来源 ID 必须为正整数，收到: {source_id!r}")
    raw = f"{asset_type}:{asset_id}:{source_type}:{source_id}"
    return "cf_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def add_conflict(
    conflicts: list | None,
    *,
    asset_type: str,
    asset_id: int,
    source_type: str,
    source_id: int,
    reason: str,
) -> list:
    """幂等添加冲突：同 (source_type, source_id) 已存在则更新 reason（不新增、不重复 at）。"""
    items = [dict(c) for c in (conflicts or [])]
    for c in items:
        if c.get("source_type") == source_type and c.get("source_id") == source_id:
            c["reason"] = reason
            return items
    items.append(
        {
            "id": conflict_id(asset_type, asset_id, source_type, source_id),
            "source_type": source_type,
            "source_id": source_id,
            "at": _now(),
            "acked": False,
            "reason": reason,
        }
    )
    return items


def has_unresolved(conflicts: list | None) -> bool:
    """是否存在未确认（acked=false）的冲突。键缺失/空 = 无冲突（过渡期 fail-open）。"""
    return any(not c.get("acked") for c in (conflicts or []))


def get_conflicts(obj) -> list | None:
    """对象级冲突读取：Requirement.meta / TestPoint.extra / TestCase.meta 顶层 conflicts。"""
    for attr in ("meta", "extra"):
        value = getattr(obj, attr, None)
        if isinstance(value, dict) and "conflicts" in value:
            return value.get("conflicts")
    return None


def obj_has_unresolved(obj) -> bool:
    """对象级未解决冲突判定（生成/执行/导出拦截、B6 上游有效性共用）。"""
    return has_unresolved(get_conflicts(obj))


def set_conflicts(obj, conflicts: list) -> None:
    """对象级冲突回写：Requirement/TestCase.meta 或 TestPoint.extra 顶层 conflicts（SQLAlchemy JSON 整字典回写）。"""
    if hasattr(obj, "meta"):
        meta = dict(obj.meta or {})
        meta["conflicts"] = conflicts
        obj.meta = meta
    elif hasattr(obj, "extra"):
        extra = dict(obj.extra or {})
        extra["conflicts"] = conflicts
        obj.extra = extra
    else:
        raise TypeError(f"对象无 meta/extra 承载冲突: {type(obj).__name__}")


def unresolved_ids(conflicts: list | None) -> list[str]:
    """未确认冲突的 id 列表（供 warnings 定位）。"""
    return [c["id"] for c in (conflicts or []) if not c.get("acked")]


def ack_conflict(conflicts: list | None, conflict_id_: str) -> list:
    """确认单个冲突（幂等：不存在/已确认不改变）。只处理冲突，不清 stale。"""
    items = [dict(c) for c in (conflicts or [])]
    for c in items:
        if c.get("id") == conflict_id_ and not c.get("acked"):
            c["acked"] = True
    return items


def reactivate_conflict(
    conflicts: list | None, *, source_type: str, source_id: int, reason: str
) -> list:
    """条件变化时重新激活已确认冲突（同源 acked 置回 False 并更新 reason）。"""
    items = [dict(c) for c in (conflicts or [])]
    for c in items:
        if c.get("source_type") == source_type and c.get("source_id") == source_id:
            c["acked"] = False
            c["reason"] = reason
            return items
    return items
