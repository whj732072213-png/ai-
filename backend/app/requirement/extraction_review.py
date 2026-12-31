"""提取阶段的窄范围复核。来源逐字命中与目标、条件、判断均正确是不同问题。"""
import re
from collections.abc import Callable

from app.requirement import observable
from app.requirement.semantic_review import (
    assess_expectation, classification_text, classify_clauses, quote_preserves_scope,
)
from app.requirement.source_scope import restricted_ranges

_BACKGROUND = "原文只提供了现状、示例、范围外内容或未定提议。本期要验收的目标行为是什么？"
_DETACHED = "原文引文可能遗漏角色、前提、否定或例外。请核对完整条件和适用范围。"
_REVERSED = "提取结果与原文中的方向、数值、频率或状态不一致。请核对原句及关联规则。"


def _not_target(quote: str) -> bool:
    value = classification_text(quote, outline=True)
    if re.match(r"^(?:是否|能否|可否|建议|拟定|举例|示例|本期不涉及|待确认[：:])", value):
        return True
    clauses = classify_clauses(value)
    return bool(clauses) and all(row["kind"] in ("current", "inferred") for row in clauses)


def _reversed(quote: str, candidate: str) -> bool:
    if not candidate or candidate.strip() == quote.strip():
        return False
    if assess_expectation(quote, quote, candidate)["verdict"] == "conflict":
        return True
    before = observable.transition(observable.compact(quote))
    after = observable.transition(observable.compact(candidate))
    return bool(before and after and before.trigger == after.trigger
                and before.subject == after.subject and before.state != after.state)


def document_guard(doc_type: str, raw: str) -> Callable[[str], bool] | None:
    """纯文本标题与正文可能分块。仅作额外否决，不给分块外引文授信。"""
    if doc_type not in ("markdown", "text") or not raw:
        return None
    ranges = restricted_ranges(raw)
    if not ranges:
        return None
    # 与 _quote_ok 一样只折叠空白。区间不含行首尾空白，逐段折叠不会移位。
    spans = []
    parts = []
    cursor = pos = 0
    for a, b in ranges:
        before = re.sub(r"\s+", " ", raw[cursor:a])
        body = re.sub(r"\s+", " ", raw[a:b])
        parts.extend((before, body))
        pos += len(before)
        spans.append((pos, pos + len(body)))
        pos += len(body)
        cursor = b
    parts.append(re.sub(r"\s+", " ", raw[cursor:]))
    text = "".join(parts)

    def restricted(quote: str) -> bool:
        value = " ".join(quote.split())
        if not value:
            return False
        # 区间按原文排好序。重复出现同一引文时，只要有一处在受限范围就需核实。
        start = -1
        for a, b in spans:
            if start + len(value) <= a or start < 0:
                start = text.find(value, max(0, a - len(value) + 1))
                if start < 0:
                    return False
            if start < b:
                return True
        return False

    return restricted


def review_question(chunk, valid_quotes: list[str], item, *, blocked=None) -> str:
    """只对确实引用的内容判断。未知句式不等于错误，不拿多句中的任一句否定整个需求。"""
    if not valid_quotes:
        return ""
    text = getattr(chunk, "text", "") or ""
    restricted = restricted_ranges(text)
    targets = []
    detached = False
    for quote in valid_quotes:
        if _not_target(quote) or (blocked and blocked(quote)):
            continue
        if quote and text.count(quote) == 1 and getattr(chunk, "evidence_text", None) is None:
            start = text.index(quote)
            if any(a < start+len(quote) and start < b for a,b in restricted):
                continue
            if not quote_preserves_scope(text, quote, restricted=restricted):
                detached = True
                continue
        targets.append(quote)
    if not targets:
        return _DETACHED if detached else _BACKGROUND
    if len(valid_quotes) == 1 and _reversed(targets[0], item.description):
        return _REVERSED
    for rule in item.rules or []:
        evidence = rule.evidence or []
        if (rule.is_explicit and not rule.needs_confirmation and len(evidence) == 1
                and evidence[0].quote in targets and _reversed(evidence[0].quote, rule.description)):
            return _REVERSED
    return ""
