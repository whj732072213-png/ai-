"""保存前只读预演。只读完整原文，复用起草与覆盖统计的规则，不读取已编辑的设计。"""
from dataclasses import dataclass, field
from itertools import zip_longest
import json

from app.casegen.preparation_cases import display_title, structured_plan
from app.reports.worksheet import WorksheetItem, _Fields
from app.requirement import related_checks
from app.requirement.application_claims import application
from app.requirement.calculation_rules import formula
from app.requirement.explicit_contracts import explicit_contract
from app.requirement.preparation_rules import review_candidates
from app.requirement.review_guides import Guide, guide_for
from app.requirement.review_trials import pending_trial

_MAX_ROWS = 120
_MAX_BYTES = 224_000
_GUIDE_BYTES = 32_000
_CORE = 40  # 其余位置留给跨规则风险与补充观察，整单仍受 50 项上限保护。


@dataclass
class Suggestions:
    # This request's full source review, including a verified empty result.
    joint: tuple[tuple[related_checks.Check, str], ...]
    quotes: set[str] = field(default_factory=set)
    guides: dict[str, Guide] = field(default_factory=dict)
    items: list[dict] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    data: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)
    sampled: bool = False


def _fair(groups):
    """超长文优先分配到不同原句，避免首条规则的排列组合把后文挤掉。"""
    for cycle in zip_longest(*groups):
        yield from (entry for entry in cycle if entry is not None)


def _size(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _select(groups):
    rows = [row for group in groups for row in group]
    if len(rows) <= _MAX_ROWS and _size(rows) <= _MAX_BYTES:
        return rows
    remaining = _MAX_BYTES
    selected = set()
    for row in _fair(groups):
        cost = _size(row) + 2
        if cost <= remaining:
            selected.add(id(row))
            remaining -= cost
            if len(selected) == _MAX_ROWS:
                break
    return [row for row in rows if id(row) in selected]


def _item(row):
    lines = [f"{i}. {step}" for i, step in enumerate(row["steps"], 1)]
    if row["outcome"]:
        lines.append("本项判定　" + row["outcome"])
    if row["question"]:
        lines.append("待确认　" + row["question"])
    expected = "\n".join(lines)
    data = "演练输入　" + json.dumps(row["data"], ensure_ascii=False)
    # 保存表单沿用原长度和脱敏限制。任何一行都不能截断成另一种含义。
    try:
        _Fields.safe_text(row["setup"])
        _Fields.safe_text(row["question"])
        return WorksheetItem(label=row["title"], expected=data+"\n"+expected).model_dump()
    except ValueError:
        try:
            _Fields.safe_text(row["setup"])
            return WorksheetItem(label=row["title"], expected=expected).model_dump()
        except ValueError:
            return None


def _draft(groups, joint):
    result = Suggestions(joint=joint)
    seen = set()
    for quote, rows in groups:
        result.quotes.add(quote)
        for row in rows:
            if row["question"] and row["question"] not in result.questions:
                result.questions.append(row["question"])
    for row in _fair([rows for _,rows in groups]):
        if len(result.items) >= _CORE:
            result.sampled = True
            break
        if row["title"] in seen or not (item := _item(row)):
            result.sampled = True
            continue
        seen.add(row["title"])
        result.items.append(item)
        if row["setup"] not in result.data:
            result.data.append(row["setup"])
        if row["outcome"]:
            result.checks.append(f"{row['title']}　{row['outcome']}")
    if result.sampled:
        result.checks.insert(0, "核心场景仅抽样，请逐条复核其余原文及限制。")
    return result


def build_preview(raw, groups, conflicts, *, disputed=frozenset()):
    held_rules: dict[int, str] = {}
    reviewed = review_candidates(raw, groups, conflicts, held_rules=held_rules)
    joint = tuple(related_checks.combinations(reviewed.eligible))
    entries, gaps, tailored = [], [], []
    planned = exploratory = 0
    for quote in reviewed.eligible:
        plan = structured_plan(quote, raw, joint=joint)
        start = raw.index(quote)

        def line(part):
            return 1 + raw.count("\n", 0, start + quote.index(part))

        items = []
        for ex in plan.items:
            basis = ex.basis or quote
            items.append(dict(
                title=display_title(ex.title, quote), basis=basis, line=line(basis), setup=ex.setup,
                steps=ex.steps, data=ex.data, outcome=ex.outcome, question=ex.question, exploratory=ex.exploratory,
            ))
            if ex.exploratory:
                exploratory += 1
            else:
                planned += 1
        gaps.extend(dict(line=line(part), quote=part) for part in plan.unmapped)
        if items:
            entries.append(items)
            # 原有业务专用准备单继续保留。只替换已有逐项演练的完整约定及公式。
            if not plan.unmapped and all(
                explicit_contract(r["basis"]) or formula(r["basis"]) or application(r["basis"]) for r in items
            ):
                tailored.append((quote, items))
    rows = _select(entries)
    draft = _draft(tailored, joint)
    remaining = _GUIDE_BYTES
    # 补写参考只附在缺口上，不改变检查抽样、规则资格或明确判定数量。
    for gap in gaps:
        if remaining > 0 and (guide := guide_for(gap["quote"])):
            preview = guide.preview()
            cost = _size(preview) + 12
            if cost <= remaining:
                gap["guide"] = preview
                draft.guides[gap["quote"]] = guide
                remaining -= cost
    panel = dict(eligible=len(reviewed.eligible), pending=len(reviewed.pending), planned=planned,
                 exploratory=exploratory, unmapped=len(gaps), gaps=gaps, rows=rows,
                 truncated=len(rows) < planned + exploratory)
    if reviewed.pending:
        # 只引用同一预览的分类和下标。重复原句分别保留，不能据此推测行号或创建测试点。
        refs = [dict(section="unclear", index=i, reason="conflict" if q in disputed else "clarify")
                for i, q in enumerate(groups["unclear"])]
        refs.extend(dict(section="rules", index=i, reason=reason) for i, reason in held_rules.items())
        panel["pending_sources"] = refs
        # 仅对有唯一出处、范围明确、但还缺业务结果的规则展示人工对照动作。关联同次分类的下标。
        if not conflicts and remaining > 0:
            for index, reason in held_rules.items():
                if reason != "target":
                    continue
                quote = groups["rules"][index]
                if not (trial := pending_trial(quote)) or raw.count(quote) != 1:
                    continue
                guide = Guide(*trial)
                hint = dict(index=index, guide=guide.preview())
                cost = _size(hint) + 2
                if cost <= remaining:
                    panel.setdefault("pending_guides", []).append(hint)
                    draft.guides[quote] = guide
                    remaining -= cost
    return panel, draft
