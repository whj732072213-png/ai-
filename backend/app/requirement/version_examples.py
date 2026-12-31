"""在两份原文中只匹配同一主体、条件和单位族。比较条件真假，不代替执行结论。"""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from operator import eq, ge, gt, le, lt, ne
import re

from app.requirement.preparation import _OPERATORS, _OP, _fit, analyze

_SECONDS = {"秒": 1, "分钟": 60, "小时": 3600}
_TEST = {"<": lt, "<=": le, ">": gt, ">=": ge, "=": eq, "!=": ne}
_UNSAFE = re.compile(r"[!?？！，,、；;◇“”‘’「」『』\"()（）]|除外|不含|例外|不包括|另计|版本|禁止修改|或者|同时|且|并非|无需|例如|举例|文案|字段名|只改|不调整|不变|仍然|尚未")
_NUMBER = re.compile(
    rf"(?P<op>最多可(?:退|领|购|买|选|用|订|换|申请|领取|购买)|{_OP}|时限(?:为|是)?|限时|上限(?:为|是)?|下限(?:为|是)?)?"
    r"(?P<n>[0-9]{1,8}(?:\.[0-9]{1,2})?)(?P<u>小时|分钟|秒|元|条|件|张|次|间|人|个月|工作日)"
)
_DATE = re.compile(r"(.{2,40}(?:日期|日))(?:应当|必须|需要|须)?(不得早于|不得晚于|不早于|不晚于|晚于|早于)(.{2,40}(?:日期|日))$")
_ACCESS = re.compile(r"([^不无仅只未]{2,22}?)(允许|禁止|不得|不允许|可以|不再支持|支持|不支持)(.{2,36})$")
MAX_COMPARISONS = 5


@dataclass(frozen=True)
class Condition:
    raw: str
    key: tuple[str, str, str]
    op: str
    value: Decimal = Decimal(0)
    # 「时限为」和「内」保留等值疑问，避免凭经验把临界点直接判为成功。
    deadline: bool = False

    def result(self, n: Decimal) -> str:
        if self.deadline:
            if n == self.value:
                return "等值待确认"
            return "时限内" if n < self.value else "超时"
        return "满足" if _TEST[self.op](n, self.value) else "不满足"


def _parse(raw: str) -> Condition | None:
    line = re.sub(r"\s+", "", raw).strip("；;")
    # 仅移除一个完整起算前提后的停顿。前提仍是匹配键的一部分，千分位和多条件继续拒绝。
    line = re.sub(r"^([^，,、；;\d]{2,40}(?:前|后|时))[，,](?=[^，,]*\d)", r"\1", line)
    if len(line) > 150 or _UNSAFE.search(line):
        return None
    if day := _DATE.fullmatch(line):
        op = {"不得早于": ">=", "不得晚于": "<=", "不早于": ">=", "不晚于": "<=", "晚于": ">", "早于": "<"}[day[2]]
        return Condition(raw, (day[1], day[3], "日历"), op)
    if not re.search(r"\d", line):
        role = _ACCESS.fullmatch(line)
        if not role or re.search("优先|除|需要|必须|如果|按|当|时$|由|可否|能否|禁止|拒绝", role[1] + role[3]):
            return None
        return Condition(raw, (role[1], role[3], "操作"), "允许" if role[2] in {"允许", "可以", "支持"} else "禁止")

    m = _NUMBER.search(line)
    if not m:
        return None
    before, after = line[:m.start()], line[m.end():]
    if re.search(r"\d|[<>=±+~～％%./-]", before + after) or re.search(r"[非未不无否或]|禁止|不得|不能|不应", before[-4:]):
        return None
    word, raw_value, unit = m.groups()
    n = Decimal(raw_value)
    op = _OPERATORS.get(word)
    deadline = False
    if unit not in _SECONDS and unit != "元" and n != n.to_integral():
        return None
    if not word and unit in _SECONDS and (ending := re.match("之内|以内|内", after)):
        after, deadline = after[ending.end():], True
    elif word and re.fullmatch("时限[为是]?|限时", word):
        if unit not in _SECONDS:
            return None
        deadline = True
    elif word and word.startswith("最多可"):
        before += word[3:]  # 同一数量、不同动作不能配对。
        op = "<="
    elif word and word.startswith(("上限", "下限")):
        op = "<=" if word.startswith("上限") else ">="
    elif not op:
        return None
    if not before and not after:
        return None
    if unit in _SECONDS:
        n, unit = n * _SECONDS[unit], "秒"
    return Condition(raw, (before, after, unit), op or "<", n, deadline)


def _index(text):
    index = defaultdict(list)
    groups, _ = analyze(text)
    for raw in dict.fromkeys(groups["rules"]):
        if item := _parse(raw):
            index[item.key].append(item)
    return index


def _points(old: Condition, new: Condition):
    lo, hi = sorted([old.value, new.value])
    unit = old.key[2]
    step = Decimal(".01") if unit == "元" else Decimal(1)
    if unit == "秒":
        step = min(step, Decimal(1).scaleb(min(lo.as_tuple().exponent, hi.as_tuple().exponent)))
    if unit == "秒" and lo != hi and lo >= 60:
        # 选一个两边都合规、一个能区分两个时限、一个两边都超时的样本。
        lower = lo - max(1, int(lo / 4))
        upper = hi + max(1, int(hi / 5))
        middle = lo + max(1, int((hi-lo) / 3))
    else:
        lower, upper = lo-step, hi+step
        middle = lo + ((hi-lo)/step//2)*step
    for x in sorted({lo, hi, lower, upper, *([middle] if lo < middle < hi else [])}):
        if x >= 0:
            value = f"{x:.2f}" if unit == "元" else format(x.normalize(), "f")
            yield value + " " + unit, x


def _samples(old, new):
    unit = old.key[2]
    if unit == "操作":
        return [{"input": "同一角色操作", "old": old.op, "new": new.op, "changed": True}]
    tests = [("前一天", -1), ("同日", 0), ("后一天", 1)] if unit == "日历" else _points(old, new)
    samples = []
    for label, value in tests:
        left, right = old.result(value), new.result(value)
        samples.append({"input": label, "old": left, "new": right,
                        "changed": left != right and "待确认" not in left + right})
    return samples


def comparisons(before, after):
    prior, current = _index(before), _index(after)
    results = []
    for key, matches in current.items():
        if len(matches) != 1 or len(prior.get(key, ())) != 1:
            continue
        old, new = prior[key][0], matches[0]
        if old.deadline != new.deadline:
            continue
        if (old.op, old.value, old.deadline) == (new.op, new.value, new.deadline):
            continue
        samples = _samples(old, new)
        results.append({"old": old.raw, "new": new.raw, "samples": samples})
    return results


def contrast(pair, supplement=False):
    example = next((s for s in pair["samples"] if s["changed"]), None)
    difference = (f"同一输入 {example['input']}，旧条件为「{example['old']}」，新条件为「{example['new']}」。"
                  if example else "样本未给出明确反转，请核对等值、单位与适用条件。")
    if any("待确认" in s["old"] + s["new"] for s in pair["samples"]):
        difference += "等值是否计入请先确认。"
    if supplement:
        difference += "补充的适用范围和优先级待确认。"
    return difference


def enrich(sheet, diff, supplement):
    rows, data, checks = [], [], []
    for i, pair in enumerate(diff["comparisons"], 1):
        values = "、".join(s["input"] for s in pair["samples"])
        expected = f"对照「{pair['old']}」与「{pair['new']}」。{contrast(pair, supplement)}"
        rows.append({"label": f"新旧条件对照 {i} · {pair['new'][:110]}", "expected": expected})
        data.append(f"新旧对照 {i}，固定其余条件，输入 {values}。")
        checks.append(f"新旧对照 {i}，{contrast(pair, supplement)}记录两版同一输入的结果与依据。")
    if not rows:
        return
    if len(sheet["scenarios"]) + len(rows) > 50:
        checks.insert(0, "场景仅抽样，请根据原文补齐其余条件。")
    sheet["scenarios"] = (rows + sheet["scenarios"])[:50]
    for field, additions, size in (("checks", checks, 4000), ("preparation", data, 1000)):
        sheet[field] = _fit(additions + sheet[field].splitlines(), size)
