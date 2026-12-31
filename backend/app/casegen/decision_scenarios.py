"""以一组已知输入驱动一笔操作。每个边界只变一个量，其余条件固定为不遮蔽该量的取值。"""
from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import product

from app.casegen.scenario import Example
from app.requirement.decision_terms import SECONDS, Term
from app.requirement.decisions import Decision, Effect, decision

_TIME = datetime(2026, 6, 12, 10)
_SETUP = ("在隔离环境使用独立演练单号，确认权限、流程版本及其他准入条件一致。"
          "按原始业务明细准备样本，开通只读流程追踪，外部调用使用模拟回执。")


def _samples(term: Term):
    if not term.unit:
        return (term.value, not term.value)
    if term.elapsed:
        # 实际比较使用整数秒。整点两侧各取一分钟，分钟和秒的两侧各取一秒。
        n = int(term.value) * SECONDS[term.unit]
        delta = 60 if term.unit == "小时" else 1
    else:
        n = term.value
        delta = Decimal(1)
        if term.unit == "元":
            delta = min(Decimal(".01"), Decimal(1).scaleb(n.as_tuple().exponent))
            n = n.quantize(delta)
    return tuple(v for v in (n, n - delta, n + delta) if v >= 0)


def _matches(term, value):
    if term.elapsed:
        term = term._replace(value=term.value * SECONDS[term.unit])
    return term.accepts(value)


def _vectors(rule: Decision):
    """最多三条件。先覆盖可达真值组合，随后补齐每个数值单独变化时的等值和邻点。"""
    samples = [_samples(t) for t in rule.criteria]
    choices = []
    for term, group in zip(rule.criteria, samples, strict=True):
        by_truth = {}
        for v in group:
            by_truth.setdefault(_matches(term, v), v)
        choices.append(by_truth)
    pivot = rule.logic == "all"
    if not all(pivot in c for c in choices):
        return
    base = [c[pivot] for c in choices]
    seen = set()
    for i, group in enumerate(samples):
        for value in group:
            values = (*base[:i], value, *base[i+1:])
            if values not in seen:
                seen.add(values)
                yield values
    for values in product(*(c.values() for c in choices)):
        if values not in seen:
            yield values


def _duration(seconds):
    hours, rem = divmod(seconds, 3600)
    minutes, sec = divmod(rem, 60)
    return " ".join(f"{n} {u}" for n, u in ((hours, "小时"), (minutes, "分钟"), (sec, "秒")) if n) or "0 秒"


def _sample_data(rule: Decision, values):
    inputs, events, tested, labels = {}, {}, [], []
    for term, v in zip(rule.criteria, values, strict=True):
        hit = _matches(term, v)
        field = term.field
        tested.append({"字段": field, "比较": term.op, "条件值": str(term.value) if term.unit else term.value,
                       "单位": term.unit, "满足": hit})
        if not term.unit:
            inputs[field] = v
            labels.append(field + ("＝是" if v else "＝否"))
        elif term.elapsed:
            events[field] = (_TIME - timedelta(seconds=v)).isoformat(" ")
            inputs[field + "后秒数"] = v
            labels.append(f"{field}后 {_duration(v)}")
        else:
            inputs[field] = str(v)
            labels.append(f"{field} {v} {term.unit}")
    combine = all if rule.logic == "all" else any
    result = {"输入值": inputs, "条件核对": tested, "组合方式": "全部满足" if combine is all else "任一满足",
              "命中条件": combine(c["满足"] for c in tested)}
    if events:
        result.update({"事件时间": events, "判定时间": _TIME.isoformat(" ")})
    return result, labels


def _outcome(effect: Effect):
    role, action = effect.actor, effect.action
    if effect.kind == "necessary":
        return f"必要条件未满足，本笔不能{action}。"
    if effect.kind == "state":
        passed = "自动通过，" if action == "自动通过" else ""
        pending = f"，{action}" if "人工" in action else ""
        return f"{passed}进入{effect.state}状态{pending}。"
    if effect.kind == "auto":
        return f"本次{action}。"
    if effect.kind == "manual":
        return f"转入{action}。"
    if effect.kind == "review" and effect.wording == "先交":
        return f"本笔应先交{role}{action}。首次流转中应有对应处理人的任务，不能绕过该节点。"
    if effect.kind == "review":
        return "本次需" + ("由" if role else "") + f"{role}{action}，记录中的处理节点与要求一致。"
    if effect.kind == "exempt":
        return f"本次无需{role}{action}，不能将该节点作为继续办理的必要条件。"
    if effect.kind == "deny":
        return f"本次{effect.wording}{action}，回查没有本次{action}成功记录。"
    return f"允许{action}，本条条件不阻断该操作。"


def _steps(rule, labels, data):
    steps = ["准备" + "、".join(labels) + "的独立样本。按单号回查实际数据，逐项记录各条件是否满足。"]
    if events := data.get("事件时间"):
        origins = "、".join(f"{field}为 {stamp}" for field, stamp in events.items())
        steps.append(f"按实际事件回执核实{origins}。以同一时间源在 {data['判定时间']} 触发判定，复算经过的秒数。")
    branches = [e for e in (rule.match, rule.fallback) if e]
    if rule.capacity_gate:
        steps[0] = f"在操作前核实{labels[0]}，保留现有人员明细，排除本次操作和其他同时进入的人员。"
    subjects = list(dict.fromkeys(e.actor + e.action for e in branches if e.kind in ("exempt", "review")))
    operation = next((e.action for e in branches if e.kind in ("allow", "deny")), "提交本笔业务")
    trigger = "触发原文的“" + rule.event + "”" if rule.event else operation
    steps.append(f"{trigger}，留存单号和处理回执。按原始输入与边界逐一比较，按{data['组合方式']}复算命中情况。")
    focus = ("，核对" + "、".join(subjects) + "节点、实际处理人和是否要求该节点完成") if subjects else ""
    steps.append(f"按单号重开并回查本次操作结果、首次处理状态与流转记录{focus}。对照本笔实际走向与复算结果。")
    if any(e.wording == "先交" for e in branches):
        steps.append("保持审核人尚未操作，分别读提交回执、第一条待办和最终审批状态，区分能否提交与是否已批准。")
    return steps


def decision_examples(raw: str) -> Iterator[Example]:
    if not (rule := decision(raw)):
        return
    for values in _vectors(rule):
        data, labels = _sample_data(rule, values)
        effect = rule.match if data["命中条件"] else rule.fallback
        title = "、".join(labels)
        question = ("已满足该必要条件，还需满足哪些要求才能继续，实际应走哪条路径？" if not rule.match else
                    "该组输入未命中原文条件，实际应走哪条路径，按什么结果判定？")
        yield Example(
            title, "negative" if effect and effect.kind == "deny" else "boundary", _SETUP, data,
            _steps(rule, labels, data), raw, _outcome(effect) if effect else "",
            "" if effect else question,
        )
