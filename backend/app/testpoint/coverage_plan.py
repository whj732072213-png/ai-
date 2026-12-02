"""生成前覆盖规划（docs/11 方案 B2 · 关联 DEF-017/DEF-011）。

生成测试点**之前**按「规则 × 维度（正/反/边界/状态/权限/幂等）」计算缺口清单：
- 维度由确定性关键字提示（无需 LLM）；
- 已有测试点覆盖按 `rule_refs.rule_id + category` 回填；
- 结果只输出到任务结果（`stats.coverage_plan`）并注入 LLM 生成提示，**不落新表、
  不阻断生成**；生成后同一算法回算「未解决缺口」作为对照基线。

设计约束：读取期归一（LLM 中文分类与模板英文分类统一映射到同一维度枚举，
兼容 DEF-019 分类混用场景），不重写分类体系。
"""
from __future__ import annotations

from typing import Iterable

COVERAGE_DIMENSIONS = ("positive", "negative", "boundary", "state", "permission", "idempotent")

# category（模板英文 / LLM 中文）→ 统一维度
CATEGORY_TO_DIMENSION = {
    "positive": "positive",
    "negative": "negative",
    "boundary": "boundary",
    "state": "state",
    "state_transition": "state",
    "permission": "permission",
    "idempotent": "idempotent",
    "idempotency": "idempotent",
    "recovery": "negative",
    "业务主流程": "positive",
    "主流程": "positive",
    "正向": "positive",
    "异常分支": "negative",
    "异常流": "negative",
    "失败分支": "negative",
    "边界条件": "boundary",
    "边界值": "boundary",
    "权限控制": "permission",
    "权限": "permission",
    "状态流转": "state",
    "状态转换": "state",
    "幂等": "idempotent",
    "重复提交": "idempotent",
    "数据一致性": "state",
}

# 维度关键字提示（确定性；只做“建议”，不判定缺陷）
DIMENSION_HINTS = {
    "permission": ("权限", "角色", "越权", "无权", "授权", "可见"),
    "state": ("审批", "状态", "流转", "驳回", "生效", "作废", "失效"),
    "idempotent": ("重复", "幂等", "多次提交", "重复提交"),
    "boundary": ("边界", "上限", "下限", "最大", "最小", "长度", "金额", "范围", "不超过", "不得超过", "必须大于", "超过", "阈值", "天数", "次数", "比例"),
    "negative": ("拒绝", "失败", "不允许", "禁止", "异常", "错误", "撤回"),
}

GAP_HINT_CAP = 10


def dimension_for_category(category: str | None) -> str | None:
    return CATEGORY_TO_DIMENSION.get((category or "").strip())


def suggested_dimensions(rule) -> list[str]:
    """规则建议覆盖维度：正向恒有；其余按关键字提示（去重、保序）。"""
    text = f"{rule.name or ''} {rule.description or ''}"
    dims: list[str] = ["positive"]
    for dim, keywords in DIMENSION_HINTS.items():
        if any(key in text for key in keywords) and dim not in dims:
            dims.append(dim)
    return dims


def covered_dimensions_of_rule(points: Iterable, rule_id: int) -> set[str]:
    dims: set[str] = set()
    for point in points:
        if isinstance(point, dict):
            refs, category = point.get("rule_refs") or [], point.get("category")
        else:
            refs, category = point.rule_refs or [], getattr(point, "category", None)
        if not any(isinstance(ref, dict) and ref.get("rule_id") == rule_id for ref in refs):
            continue
        dim = dimension_for_category(category)
        if dim:
            dims.add(dim)
    return dims


def build_coverage_plan(requirement, rules: list, existing_points: list) -> dict:
    """生成前缺口清单（rules 应为非失效、非待确认规则；existing_points 为当前有效测试点）。"""
    gaps: list[dict] = []
    for rule in rules:
        suggested = suggested_dimensions(rule)
        covered = covered_dimensions_of_rule(existing_points, rule.id)
        missing = [dim for dim in suggested if dim not in covered]
        if missing:
            gaps.append(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.name,
                    "suggested_dimensions": suggested,
                    "covered_dimensions": sorted(covered),
                    "missing_dimensions": missing,
                }
            )
    return {"rules_total": len(rules), "gap_count": len(gaps), "gaps": gaps}


def coverage_hint_text(plan: dict) -> str:
    """把缺口清单转成注入 LLM 提示的简短文本（空缺口返回空串）。"""
    gaps = plan.get("gaps") or []
    if not gaps:
        return ""
    lines = ["覆盖规划缺口（优先补齐下列维度；已有维度的测试点不要重复生成）："]
    for gap in gaps[:GAP_HINT_CAP]:
        lines.append(f"- 规则「{gap['rule_name']}」缺少维度：{'、'.join(gap['missing_dimensions'])}")
    if len(gaps) > GAP_HINT_CAP:
        lines.append(f"- …共 {plan.get('gap_count')} 项缺口")
    return "\n".join(lines)


def unresolved_after_generation(plan: dict, rules: list, candidates: list[dict]) -> list[dict]:
    """生成后对照：缺口规则中仍未被候选点（rule_refs+category）覆盖维度的清单。"""
    rules_by_id = {rule.id: rule for rule in rules}
    unresolved: list[dict] = []
    for gap in plan.get("gaps") or []:
        rule_id = gap["rule_id"]
        covered = covered_dimensions_of_rule(candidates, rule_id)
        missing = [dim for dim in gap["missing_dimensions"] if dim not in covered]
        if missing:
            matched = rules_by_id.get(rule_id)
            unresolved.append(
                {
                    "rule_id": rule_id,
                    "rule_name": matched.name if matched is not None else gap["rule_name"],
                    "missing_dimensions": missing,
                }
            )
    return unresolved
