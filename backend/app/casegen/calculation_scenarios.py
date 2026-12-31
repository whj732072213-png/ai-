"""为完整算式生成有独立数值判据的隔离样本，只在原文明确时应用舍入规则。"""
from fractions import Fraction
import re

from app.casegen.scenario import Example
from app.requirement.calculation_rules import Formula, formula
from app.requirement.source_scope import compact


_FEE_CAP = re.compile(
    r"([\u4e00-\u9fff]{1,14}(?:费用|扣款|服务费|手续费|运费|积分))按次计算,"
    r"每次(扣|扣除|收取|加|记|增加)([1-9]\d{0,5})(元|分),单月上限(?:为)?([1-9]\d{0,7})\4"
)


def _number(value: Fraction, digits: int | None = None) -> str | None:
    """按整数商和余数输出有限小数，没有声明舍入时不近似。"""
    for places in range(5) if digits is None else (digits,):
        whole, remainder = divmod(value * 10**places, 1)
        if remainder:
            continue
        if places == 0:
            return str(whole)
        integer, tail = divmod(whole, 10**places)
        return f"{integer}.{tail:0{places}d}"
    return None


def _result(spec: Formula, value: Fraction):
    if value < 0 or value > 100_000_000:
        return None
    if spec.rounding == "floor":
        return str(int(value))
    if spec.rounding == "half_up":
        scale = 10**spec.digits
        rounded = int(value * scale + Fraction(1, 2))
        return _number(Fraction(rounded, scale), spec.digits)
    rendered = _number(value)
    if rendered and "." in rendered and len(rendered.split(".")[-1]) > 2:
        return None
    return rendered


def _initial(field: str, i: int):
    choices = (
        ("剩余日历天数|已工作日历天数", 180),
        ("全年.*天数", 10),
        ("时数|时长|小时数", 4),
        ("天数|日数", 2),
        ("编制数", 10), ("占用数", 4),
        ("基数|固定项合计", 4350),
        ("日工资", 200),
        ("数量|件数", 3 if i else 20),
    )
    return Fraction(next((value for pattern,value in choices if re.search(pattern,field)), (120,15,5,4,3,2)[i]))


def _exact(spec: Formula, data):
    divisions = []
    value = spec.value(data, divisions=divisions)
    if not spec.rounding and any(_number(part) is None for part in divisions):
        return None
    return _result(spec, value)


def _vectors(spec: Formula):
    base = {name: _initial(name, i) for i,name in enumerate(spec.fields)}
    original = spec.value(base)
    start = _exact(spec, base)
    if start is None and not spec.rounding and len(base) == 1 and 0 < original < 100_000_000:
        field = spec.fields[0]
        if original.denominator <= 100 and not re.search("时长|时数|天数|日数", field):
            base[field] *= original.denominator
            start = _exact(spec, base)
    if start is None:
        return
    yield "基准复算", base, start
    seen = {tuple(base.values())}
    for field in base:
        for delta in (*range(1, 32), 60, 87, 100, 174, base[field]):
            new = base[field] + delta
            if "日历天数" in field and new > 365:
                break
            if "时数" in field and new > 24 or "天数" in field and "日历" not in field and new > 31:
                break
            changed = {**base, field:new}
            result = _exact(spec, changed)
            if result is not None and result != start:
                yield f"只调整{field}", changed, result
                seen.add(tuple(changed.values()))
                break
    if len(spec.postfix) == 3 and len(base) == 2 and spec.postfix[-1] == "-":
        first, second = spec.fields
        equal = {first:base[first],second:base[first]}
        yield "差额为零", equal, "0" if not spec.rounding else _result(spec, Fraction(0))
    if spec.rounding == "half_up":
        # 从合法的分位输入中搜索进位前、恰好半个末位单位、进位后三种样本。
        field = spec.fields[0]
        if re.search("数量|人数|天数|件数|编制|库存", field):
            return
        found = set()
        for cents in range(1, 101):
            changed = {**base, field:base[field]+Fraction(cents, 100)}
            calc = spec.value(changed)
            remainder = calc * 10**spec.digits % 1
            if not remainder:
                continue
            label = "恰好半位" if remainder == Fraction(1, 2) else "舍去尾数" if remainder < Fraction(1, 2) else "进位"
            if label not in found and tuple(changed.values()) not in seen and (result := _result(spec, calc)) is not None:
                yield label, changed, result
                found.add(label)
                if len(found) == 3:
                    break


def _monthly_fee(raw: str):
    line = compact(raw)
    m = _FEE_CAP.fullmatch(line)
    if not m or re.search("若|禁止|除非|不再|示例|建议|旧版|仅当|历史|当前|曾经|无需", m[1]):
        return
    subject, action, price, unit, limit = m.groups()
    rate, cap = int(price), int(limit)
    first = (cap+rate-1)//rate
    if first > 10000:
        return
    setup = "在隔离账本准备同一计费对象的独立月度记录，清空其他影响，保留原值和可恢复快照。"
    for label, count, previous in (
        ("封顶前", first - 1, 0), ("首次达到上限", first, 0), ("封顶后再增加一次", first + 1, 0),
        ("跨月重计", 1, cap),
    ):
        amount = min(count*rate, cap)
        yield Example(
            f"{subject} · {label}", "boundary", setup,
            {"单次": rate, "单月上限": cap, "单位": unit, "上月合计": previous,
             "本月次数": count, "本月合计": amount},
            [f"把上月{subject}合计设为 {previous} {unit}，另建本月 {count} 次独立有效记录，逐条记下编号。",
             f"按每次{action} {rate} {unit} 独立汇总，未封顶值为 {count*rate} {unit}。回查本月明细、上限和上月数据。"],
            raw, f"本月{subject}合计应为 {amount} {unit}，单月最多 {cap} {unit}，上月额度不挤占本月上限。",
        )


def calculation_examples(raw: str):
    spec = formula(raw)
    if not spec:
        yield from _monthly_fee(raw)
        return
    operands = "、".join(spec.fields)
    rule = ("，最后向下取整" if spec.rounding=="floor" else
            f"，最后四舍五入保留 {spec.digits} 位小数" if spec.rounding else "")
    formula_text = spec.expression.replace("*", "×").replace("/", "÷")
    setup = f"隔离环境准备可重置的合成记录。确认{operands}的单位，保留初值与计算明细。"
    selection = {}
    if day := re.fullmatch(r"(法定节假日|休息日|工作日)加班费", spec.result):
        selection["日别"] = day[1]
        if multiplier := re.search(r"加班时数×(\d+(?:\.\d+)?)$", formula_text):
            selection["倍数"] = multiplier[1]
        setup += f"选择业务日历中已确认的{day[1]}，核实排班和加班类别。"
    if spec.rounding:
        setup += "保留未舍入的中间值，便于复查最后一步的取整。"
    for index, (label, values, result) in enumerate(_vectors(spec)):
        data = {name:_number(value) for name,value in values.items()}
        assigned = "、".join(f"{name}取{value}" for name,value in data.items())
        first = "建立独立样本" if index == 0 else "从基准快照另建记录"
        yield Example(
            f"{spec.result} · {label}", "positive" if index == 0 else "boundary", setup,
            {**selection, "算式": formula_text, "输入值": data, "独立复算": result},
            [f"{first}，{assigned}。先核对输入单位和原始值，再触发{spec.result}计算，留存实际参与运算的字段及结果。",
             f"独立按 {formula_text} 复算{rule}。按记录标识回查{spec.result}和明细，与独立结果逐项比对。"],
            raw, f"按这组输入{rule}，{spec.result}应为 {result}。",
        )
