"""比较同一个输入在两条约定中的走向。未规定的一侧和不同字段的条件均不补义。"""
from collections import defaultdict
from decimal import Decimal
from itertools import combinations, product

from app.requirement.decision_terms import SECONDS, Term
from app.requirement.decisions import Decision, Effect, decision


def _key(term: Term):
    return (term.field, "秒" if term.elapsed else term.unit)


def _normalized(term: Term) -> Term:
    return term._replace(value=term.value * SECONDS[term.unit], unit="秒") if term.elapsed else term


def _truth_pairs(first: Term, second: Term):
    # 两数值条件只会在界点上改变真假。对同一非负值域取端点及相邻的可表示点。
    a, b = _normalized(first), _normalized(second)
    if a.unit:
        step = Decimal(1)
        if a.unit == "元":
            step = min(Decimal(".01"), *(Decimal(1).scaleb(t.value.as_tuple().exponent) for t in (a, b)))
        candidates = {v for t in (a, b) for v in (t.value - step, t.value, t.value + step) if v >= 0}
    else:
        candidates = {True, False}
    return {(a.accepts(v), b.accepts(v)) for v in candidates}


def _opposite(a: Effect | None, b: Effect | None) -> bool:
    if not a or not b or a == b:
        return False
    kinds = {a.kind, b.kind}
    if kinds == {"review", "exempt"}:
        return a.action == b.action and (a.actor == b.actor or not (a.actor and b.actor))
    if kinds == {"allow", "deny"}:
        return a.action == b.action
    if kinds == {"state"}:
        return a.state != b.state
    return "auto" in kinds and bool(kinds & {"manual", "review"})


def _different(first: Decision, second: Decision):
    if first.event and second.event and first.event != second.event:
        return False
    other = {_key(term): term for term in second.criteria}
    pairs = [_truth_pairs(t, other[_key(t)]) for t in first.criteria]
    left = all if first.logic == "all" else any
    right = all if second.logic == "all" else any
    for values in product(*pairs):
        a, b = zip(*values)
        if _opposite(first.match if left(a) else first.fallback, second.match if right(b) else second.fallback):
            return True
    return False


def decision_conflicts(entries):
    groups = defaultdict(lambda: defaultdict(set))
    for i, quote in entries:
        if rule := decision(quote, include_single_review=True):
            scope = tuple(sorted(map(_key, rule.criteria)))
            groups[scope][rule].add(i)
    for scope, rules in groups.items():
        changed = set()
        for first, second in combinations(rules, 2):
            if _different(first, second):
                changed.update(rules[first] | rules[second])
        if changed:
            yield "、".join(name for name, _ in scope), sorted(changed)
