"""统一校验结构：Issue / 状态聚合 / 评分 / 文本归一。

规则码前缀约定：REQ_ 需求 / TP_ 测试点 / TC_ 用例 / REL_ 关联 / DUP_ 重复。
级别：error（阻断）/ warning（警告）/ info（提示）。
"""
import re

LEVEL_ERROR = "error"
LEVEL_WARNING = "warning"
LEVEL_INFO = "info"

LEVEL_RANK = {LEVEL_ERROR: 0, LEVEL_WARNING: 1, LEVEL_INFO: 2}

# 复用评测中心的笼统预期判定（M03，同源规则）
from app.evaluation.metrics import VAGUE_BARE_MAX_LEN, VAGUE_PATTERNS  # noqa: F401

_PUNCT = re.compile(r"[\s\W_]+", re.UNICODE)


def norm_text(text: str | None) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def normalize_for_dup(text: str | None) -> str:
    """重复检查用归一化：去首尾空格、统一小写、去除空白与常见标点。"""
    return _PUNCT.sub("", str(text or "")).lower()


def make_issue(
    *,
    object_type: str,
    object_id: int,
    code: str,
    level: str,
    message: str,
    field: str = "",
    requirement_id: int | None = None,
    requirement_title: str = "",
    test_point_id: int | None = None,
    related_id: int | None = None,
) -> dict:
    return {
        "object_type": object_type,
        "object_id": object_id,
        "requirement_id": requirement_id,
        "requirement_title": requirement_title,
        "test_point_id": test_point_id,
        "code": code,
        "level": level,
        "message": message,
        "field": field,
        "related_id": related_id,
    }


def section_stats(total: int, issues: list[dict], score: int | None) -> dict:
    """每个对象只归入最高等级。提示是建议，与 aggregate_status 一致，不扣除通过数。"""
    errors = {item["object_id"] for item in issues if item["level"] == LEVEL_ERROR}
    warnings = {item["object_id"] for item in issues if item["level"] == LEVEL_WARNING} - errors
    return {
        "total": total,
        "passed": total - len(errors) - len(warnings),
        "warning": len(warnings),
        "failed": len(errors),
        "score": score,
    }


def aggregate_status(issues: list[dict]) -> str:
    if any(item["level"] == LEVEL_ERROR for item in issues):
        return "failed"
    if any(item["level"] == LEVEL_WARNING for item in issues):
        return "warning"
    return "passed"


def compute_score(weights: dict[str, int], passed_dimensions: set[str]) -> int | None:
    """按权重计算得分；不适用维度从分母剔除（weights 只含适用维度）。"""
    total_weight = sum(weights.values())
    if total_weight <= 0:
        return None
    earned = sum(weight for name, weight in weights.items() if name in passed_dimensions)
    return round(earned * 100 / total_weight)


def cap_issues(issues: list[dict], limit: int = 1000) -> tuple[list[dict], bool]:
    """截断策略：error 优先，若已超过上限则只保留前 limit 条；warning/info 按规则码轮询抽样，保证各规则码都有代表性样本。"""
    if len(issues) <= limit:
        return issues, False
    errors = [item for item in issues if item["level"] == LEVEL_ERROR]
    others = [item for item in issues if item["level"] != LEVEL_ERROR]
    by_code: dict[str, list[dict]] = {}
    for item in others:
        by_code.setdefault(item["code"], []).append(item)
    kept = list(errors)
    budget = max(0, limit - len(kept))
    if budget <= 0:
        return kept[:limit], True
    # 轮询抽样：每轮给每个规则码一个名额，直到预算耗尽
    code_lists = list(by_code.values())
    for group in code_lists:
        group.sort(key=lambda item: item["object_id"])
    taken_per_code = [0] * len(code_lists)
    while budget > 0:
        progressed = False
        for index, group in enumerate(code_lists):
            if taken_per_code[index] < len(group) and budget > 0:
                kept.append(group[taken_per_code[index]])
                taken_per_code[index] += 1
                budget -= 1
                progressed = True
        if not progressed:
            break
    return kept, True
