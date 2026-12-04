"""rule_refs / covered_rules 统一口径（docs/plans/11 方案 A2 · DEF-005/017 残留）。

权威键 = `BusinessRule.id`（库内稳定，rule_refs 已写入）；
历史行只有 `name` 时按「当前有效规则」名称兜底解析，**限定 requirement_id**
（同名不同需求规则不得互相串）。读取方统一走本模块，不再各自实现。

设计约束：
- 不新增表/列：解析结果只进已有 JSON（rule_refs / stats）；
- 兜底映射由调用方保证输入为「非 stale、非待确认」的有效规则；
- name 兜底命中多个同名 id 时全部计入（宁可少报“未覆盖”，避免误报）。
"""
from __future__ import annotations

from typing import Iterable


def name_to_ids_by_requirement(rules: Iterable) -> dict[int, dict[str, set[int]]]:
    """有效规则列表 → {requirement_id: {name: {rule_id}}}。"""
    result: dict[int, dict[str, set[int]]] = {}
    for rule in rules:
        name = (getattr(rule, "name", None) or "").strip()
        requirement_id = getattr(rule, "requirement_id", None)
        if not name or not isinstance(requirement_id, int):
            continue
        result.setdefault(requirement_id, {}).setdefault(name, set()).add(rule.id)
    return result


def rule_ids_from_refs(
    refs: list | None,
    *,
    requirement_id: int | None,
    name_to_ids: dict[int, dict[str, set[int]]] | None = None,
) -> set[int]:
    """从 rule_refs 解析 rule_id 集合：rule_id 优先；缺失时按 name 在需求范围内兜底。"""
    ids: set[int] = set()
    scope = ((name_to_ids or {}).get(requirement_id) or {}) if isinstance(requirement_id, int) else {}
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        rule_id = ref.get("rule_id")
        if isinstance(rule_id, int) and not isinstance(rule_id, bool):
            ids.add(rule_id)
            continue
        name = (ref.get("name") or "").strip()
        if name:
            ids.update(scope.get(name) or set())
    return ids
