"""证据文本匹配度观测（docs/plans/11 方案 A3 · 新增观测指标）。

现状：`_quote_ok` 只证明“引用字符串存在于原文”，不证明“该证据充分支持这条业务规则”。
本模块在质量校验层增加**确定性共现**观测：规则文本（name+description）与所属需求
的证据引文做字符二元组 Dice 重叠，分档 supported / partial / unsupported / no_evidence。

口径说明（P2-01）：
- 本指标是「证据文本匹配度/相似度观测」，**不是**规则语义正确性评分——文本重叠度
  不能证明引用内容在逻辑上充分支持业务规则（条件、范围、例外、否定关系均未校验）；
- 只产出**报告指标**（写入 QualityCheck.sections），**不生成 issues、不阻断生成、
  不改变任何资产状态**；误判只影响观测数值；
- 阈值是初始试运行阈值（待真实基准校准），不是验收标准；
- LLM 支持度评分为可选增强，当前未实现（用户本轮明确“不继续增加 AI 功能”）。
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# 初始试运行阈值（2026-12-04 真实数据校准维持原值，详见
# docs/test-reports/threshold-calibration-20261204/report.md）：
# supported/partial 分档可靠（标注 60 条：≥0.35 全部相关、0.15-0.35 75% 相关）；
# unsupported 档 55% 实为「值型证据」（默认值/目标值/是否类短单元格引文），
# 属引文切分粒度问题而非阈值问题——任何阈值都无法分离，后续版本在抽取侧根治。
SUPPORTED_THRESHOLD = 0.35
PARTIAL_THRESHOLD = 0.15
ITEMS_CAP = 200

_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


def tokens(text: str) -> set[str]:
    """字符二元组（中文）+ 字母数字词（英文）：无外部依赖的确定性切分。"""
    text = re.sub(r"\s+", "", text or "")
    result: set[str] = set()
    for word in _WORD_RE.findall(text):
        result.add(word.lower())
    for run in _CJK_RE.findall(text):
        result.update(run[index : index + 2] for index in range(len(run) - 1))
    return result


def dice_score(rule_text: str, quote: str) -> float:
    """规则文本与证据引文的二元组 Dice 重叠（0~1）。"""
    rule_tokens = tokens(rule_text)
    quote_tokens = tokens(quote)
    if not rule_tokens or not quote_tokens:
        return 0.0
    return 2 * len(rule_tokens & quote_tokens) / (len(rule_tokens) + len(quote_tokens))


def classify(score: float | None, has_quote: bool) -> str:
    if not has_quote:
        return "no_evidence"
    if score is None:
        return "unsupported"
    if score >= SUPPORTED_THRESHOLD:
        return "supported"
    if score >= PARTIAL_THRESHOLD:
        return "partial"
    return "unsupported"


def evaluate_rules(
    rules: Iterable[Any],
    evidence_quotes_by_requirement: dict[int, list[str]],
    *,
    supported_threshold: float = SUPPORTED_THRESHOLD,
    partial_threshold: float = PARTIAL_THRESHOLD,
    items_cap: int = ITEMS_CAP,
) -> dict:
    """对每条有效规则计算证据支持度观测值。

    rules 传入前应已完成 stale/待确认过滤（由 quality.service 保证）。
    返回结构刻意不含 "total" 键，避免污染 QualityCheck 总数聚合。
    """
    counts = {"supported": 0, "partial": 0, "unsupported": 0, "no_evidence": 0}
    items: list[dict] = []
    for rule in rules:
        quotes = [
            quote for quote in evidence_quotes_by_requirement.get(rule.requirement_id, []) if (quote or "").strip()
        ]
        rule_text = f"{rule.name or ''} {rule.description or ''}"
        if not quotes:
            status, score, best_quote = "no_evidence", None, ""
        else:
            scored = [(dice_score(rule_text, quote), quote) for quote in quotes]
            score, best_quote = max(scored, key=lambda pair: pair[0])
            status = (
                "supported"
                if score >= supported_threshold
                else "partial"
                if score >= partial_threshold
                else "unsupported"
            )
        counts[status] += 1
        items.append(
            {
                "rule_id": rule.id,
                "requirement_id": rule.requirement_id,
                "rule_name": rule.name or "",
                "status": status,
                "score": None if score is None else round(score, 3),
                "best_quote": best_quote,
            }
        )

    items.sort(key=lambda item: item["score"] if item["score"] is not None else -1.0, reverse=True)
    truncated = len(items) > items_cap
    return {
        "title": "证据文本匹配度观测（A3）",
        "rules_total": len(items),
        "with_evidence": counts["supported"] + counts["partial"] + counts["unsupported"],
        "supported": counts["supported"],
        "partial": counts["partial"],
        "unsupported": counts["unsupported"],
        "no_evidence": counts["no_evidence"],
        "note": (
            "确定性共现观测指标（A3）：本指标为「证据文本匹配度/相似度观测」，"
            "不代表规则语义正确性评分；不生成 issues、不阻断生成、不改变资产状态；阈值为试运行值"
        ),
        "limitation": (
            "文本重叠度只能说明规则文本与证据引文在字面上有多接近，"
            "不能证明引文在逻辑上充分支持规则（条件、适用范围、例外与否定关系未校验）；"
            "另注意：默认值/目标值/是否类规则的值型引文（如「20 元/次」「100%」「否」）"
            "文本匹配天然偏低，unsupported 不代表证据缺失；"
            "supported 不代表规则语义正确，建议结合人工复核（2026-12-04 真实数据校准）"
        ),
        "items": items[:items_cap],
        "truncated": truncated,
    }
