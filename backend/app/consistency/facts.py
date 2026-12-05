"""v1.2 T2-1：Fact 确定性抽取（数值阈值/舍入口径/时间口径），带证据关联与内容指纹。

复用 ambiguity.py 的数值/单位正则与中文数字解析（不重复实现）；
Fact 不等于已确认业务规则：携带来源证据/抽取方式/版本/置信度，仅作候选发现输入（docs/plans/20 §5.2.3）。
"""
from __future__ import annotations

import re

from app.core.cache import sha256
from app.core.config import settings
from app.models import BusinessRule, Evidence, Fact, Requirement
from app.requirement import ambiguity

# 比较符（出现在数值前，用于确定阈值方向）
_OPERATOR_WORDS = (
    "不低于",
    "不少于",
    "不大于",
    "不超过",
    "不高于",
    "不少于",
    "大于等于",
    "小于等于",
    "高于",
    "低于",
    "超过",
    "大于",
    "小于",
    "至少",
    "最多",
    "上限",
    "下限",
    "≥",
    "≤",
    ">=",
    "<=",
    ">",
    "<",
    "=",
)
_TIME_WINDOWS = ("自然日", "工作日", "日历日", "自然月", "日历月", "自然年", "自然周", "连续", "累计", "当日", "次日")
_ROUND_MODES = ("四舍五入", "向上取整", "进一法", "向下取整", "去尾", "截断")

_CJK_STRIP = re.compile(r"[^\u4e00-\u9fa5A-Za-z0-9]")

FACT_VERSION = settings.fact_extraction_version


def _clean(text: str) -> str:
    return re.sub(r"\s+", "", _CJK_STRIP.sub("", text or ""))


def _numeric_needles(value: float, unit: str) -> list[str]:
    needles = [f"{value}{unit}"]
    if float(value).is_integer():
        needles.append(f"{int(value)}{unit}")
    return needles


def _fact_fingerprint(document_id: int, requirement_id: int, parts: dict) -> str:
    raw = (
        f"fact|{document_id}|{requirement_id}|{parts.get('rule_type')}|{parts.get('rule_id')}|"
        f"{parts.get('field_name')}|{parts.get('operator')}|{parts.get('value')}|{parts.get('unit')}|"
        f"{parts.get('time_window')}|{parts.get('scope')}|{parts.get('condition')}"
    )
    return sha256(raw)[:64]


def _evidence_for(db, requirement_id: int, needles: list[str]) -> int | None:
    """找包含任一 needle 的需求证据行（quote 定位），供事实溯源。"""
    if not needles:
        return None
    rows = (
        db.query(Evidence)
        .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement_id)
        .all()
    )
    for row in rows:
        quote = row.quote or ""
        if any(needle and needle in quote for needle in needles):
            return row.id
    return None


def extract_facts(db, requirement: Requirement, *, rules: list[BusinessRule] | None = None, replace: bool = True) -> int:
    """抽取单条需求的事实并落库（replace=True 时先清旧事实再写入，保证重跑一致）。

    文本来源 = 标题 + 描述 + 业务规则（rule 命中的事实记录 rule_id，业务实体取规则名）。
    返回新写入的事实条数。不 commit（由调用方统一提交）。
    """
    sources: list[tuple[str, BusinessRule | None]] = [
        (f"{requirement.title}\n{requirement.description or ''}", None)
    ]
    sources += [(f"{rule.name} {rule.description or ''}", rule) for rule in (rules or [])]
    facts: list[dict] = []

    for text, rule in sources:
        # 1) 数值阈值事实（本模块自带 16 字上下文窗口，不复用旧链路的 4 字窗口——避免字段截断成无意义片段）
        for match in ambiguity._NUM_RE.finditer(text):
            value = ambiguity._cn_to_float(match.group(1))
            if value is None:
                continue
            unit = match.group(2)
            raw_ctx = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text[max(0, match.start() - 16) : match.start()])[-12:]
            operator = None
            for op in sorted(_OPERATOR_WORDS, key=len, reverse=True):
                pos = raw_ctx.rfind(op)
                if pos >= 0 and pos >= len(raw_ctx) - len(op) - 2:
                    operator = op
                    raw_ctx = raw_ctx[:pos]
                    break
            field = raw_ctx or None
            window = next((w for w in _TIME_WINDOWS if w in (field or "") or w in text[max(0, match.start() - 16) : match.start()]), None)
            facts.append(
                {
                    "rule_type": "threshold",
                    "rule_id": rule.id if rule is not None else None,
                    "business_entity": rule.name if rule is not None else None,
                    "field_name": (field or "").strip() or None,
                    "operator": operator,
                    "value": str(value),
                    "unit": unit,
                    "time_window": window,
                    "needles": _numeric_needles(value, unit),
                }
            )

        # 2) 舍入口径事实
        if any(keyword in text for keyword in ("舍入", "取整", "小数", "四舍五入")):
            modes = [mode for mode in _ROUND_MODES if mode in text]
            if modes:
                for mode in modes:
                    facts.append(
                        {
                            "rule_type": "rounding",
                            "rule_id": rule.id if rule is not None else None,
                            "business_entity": rule.name if rule is not None else None,
                            "field_name": "舍入口径",
                            "value": mode,
                            "unit": None,
                            "time_window": None,
                            "needles": [mode],
                        }
                    )

    seen: set[str] = set()
    inserted = 0
    if replace:
        db.query(Fact).filter(Fact.requirement_id == requirement.id).delete(synchronize_session="fetch")
        db.flush()
    for item in facts:
        fingerprint = _fact_fingerprint(requirement.document_id or 0, requirement.id, item)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        evidence_id = _evidence_for(db, requirement.id, item.get("needles") or [])
        db.add(
            Fact(
                document_id=requirement.document_id,
                requirement_id=requirement.id,
                rule_id=item.get("rule_id"),
                business_entity=item.get("business_entity"),
                business_module=requirement.module_name or None,
                field_name=item.get("field_name"),
                operator=item.get("operator"),
                value=item.get("value"),
                unit=item.get("unit"),
                time_window=item.get("time_window"),
                rule_type=item.get("rule_type"),
                source_evidence_id=evidence_id,
                extraction_method="rule",
                confidence=0.9,
                fingerprint=fingerprint,
                extraction_version=FACT_VERSION,
            )
        )
        inserted += 1
    db.flush()  # 调用方可能在 autoflush=False 会话中立即查询
    return inserted
