"""仅接受可完整解析的业务等式。词法表之外的表达式不参与演算。"""
from fractions import Fraction
import re
from typing import NamedTuple

from app.requirement.source_scope import compact, mask_quotes


_MEASURE = re.compile(
    r"[\u4e00-\u9fff]{0,20}(?:金额|单价|原价|价格|工资|合计|总计|成本|收入|收益|扣款|税额|费用|奖金|"
    r"补贴|补助|补偿|津贴|加班费|运费|服务费|手续费|余额|额度|限额|基数|总价|订金|定金|本金|"
    r"数量|件数|天数|日数|时数|时长|小时数|编制|编制数|人数|库存|占用数|名额|名额数|房量|容量|积分)"
)
_PREFIX = re.compile(
    r"(?:[\u4e00-\u9fff]{2,26}按(?:下式|以下公式|如下公式)计算|"
    r"[\u4e00-\u9fff]{2,36}计算,公式为|(?:计算)?公式为?)[:：]"
)
_INVALID = re.compile(
    r"不再|不得|不能|不应|无需|禁止|取消|并非|旧版|历史上|目前|原来|原先|当前(?:版本|系统)|曾经|现状|"
    r"拟定|暂定|建议|预计|假设|如果|仅限|仅当|除外|尚未|原本|不确定|待确认|是否|以后|将来|示例|不使用|"
    r"^(?:若|当(?!年|月|日)|在|如|拟|计划|例如|建议|新规|以下|演示|旧系统|样例|一旦|除非|未确认)"
)
_ROUND = re.compile(r",(?:计算)?(?:结果)?四舍五入(?:并)?(?:保留|到|至)([0-6零一二两三四五六])位小数$")
_FLOOR = re.compile(r"[,;](?:计算结果不足1整天的部分不享受,即)?(?:结果)?向下取整(?:到整天|至整天)?$")
_TOKEN = re.compile(r"[\u4e00-\u9fff]{1,24}|(?:0|[1-9]\d{0,6})(?:\.\d{1,6})?|[()+\-*/]")
_PRECEDENCE = {"+": 1, "-": 1, "*": 2, "/": 2}
_ARITHMETIC = str.maketrans({"×": "*", "÷": "/", "−": "-"})
# 商品比重只能除以商品总额。独立识别这一个有业务定义的分母，不放开通用表达式中的变量除数。
_SHARE = re.compile(
    r"(?:[1-9]\d{0,2}[.、)])?"
    r"(?:按(?:各|每件|每个)商品(?:实付)?金额占(?:订单)?商品总额的比例,?计算"
    r"(?:每个|每件|各)商品(?:应分摊的优惠|的优惠分摊金额)[:,])?"
    r"(?:商品)?(?:优惠)?分摊(?:值|金额)=(向下取整|向上取整|四舍五入)"
    r"\(([\w+*/-]{1,32})\*(?:该|本|单件)商品(?:实付)?金额/(?:订单)?商品总额\)"
)


class ShareFormula(NamedTuple):
    rounding: str
    symbol: str | None


def share_formula(raw: str) -> ShareFormula | None:
    """同一分摊项即使代号待核也可能有相反的取整指令。只向演练传递已支持的代号。"""
    if len(raw) > 300 or "分摊" not in raw or "优惠" not in raw or re.search(r"\d\s+\d", raw):
        return None
    m = _SHARE.fullmatch(compact(raw).translate(_ARITHMETIC))
    if not m:
        return None
    symbol = m[2] if re.fullmatch(r"[A-Z]|(?:订单)?总优惠(?:金额)?", m[2]) else None
    return ShareFormula(m[1], symbol)


# 订单内分摊。分子、分母必须采用同一口径，总额与待求项必须同名。
_ITEM = r"(?:各|每件|每个|单件|单个|该|本)?(?:商品|单品)"
_METRIC = r"(?:抵扣|减免|补贴|返利|优惠|折扣)"
_RATIO_CUE = re.compile(
    rf"(?:[1-9]\d{{0,2}}[.、)])?{_ITEM}(?:应?分摊)?的?(({_METRIC})"
    r"(?:分摊)?(?:金额|额|值|(?=\()))(?:\(([元角分])\))?(?:等于|=|为)"
)
_POOL = rf"(?:订单)?(?:总{_METRIC}|{_METRIC}总)(?:金额|额)"
_WEIGHT = rf"{_ITEM}(?:实付)?金额"
_RATIO_TERMS = re.compile(
    rf"({_POOL}|{_WEIGHT})(?:\*|乘以?)({_POOL}|{_WEIGHT}),?(?:再)?(?:/|除以)"
    r"(订单(?:实付)?(?:总金额|总额|金额))"
)
_MODE = r"(向下取整|向上取整|四舍五入)"
_TO_UNIT = re.compile(rf"(.+)[,;](?:计算)?(?:结果)?{_MODE}(?:到|至)([元角分])")
_UNIT_VALUE = re.compile(rf"{_MODE}\(([^()]+)\)")


class AmountRatio(NamedTuple):
    category: str
    result: str
    pool: str
    item: str
    denominator: str
    rounding: str
    precision: str

    @property
    def supported(self):
        return self.precision == "分" and self.rounding == "向下取整"


def amount_ratio(raw: str) -> AmountRatio | None:
    """不同精度、舍入方向参与冲突检测。仅向下取到分的声明用于复算。"""
    if len(raw) > 300 or "订单" not in raw or ("商品" not in raw and "单品" not in raw):
        return None
    text = compact(raw).translate(_ARITHMETIC)
    head = _RATIO_CUE.match(text)
    if not head:
        return None
    result, category, unit = head.groups()
    expression = text[head.end():]
    if suffix := _TO_UNIT.fullmatch(expression):
        inner, direction, precision = suffix.groups()
        if unit and unit != precision and (unit, precision) != ("元", "分"):
            return None
    elif unit and (call := _UNIT_VALUE.fullmatch(expression)):
        direction, inner = call.groups()
        precision = unit
    else:
        return None
    parts = _RATIO_TERMS.fullmatch(inner)
    if not parts:
        return None
    pool, item, total = parts.groups()
    if category in item:
        pool, item = item, pool
    if category not in pool or not re.fullmatch(_WEIGHT, item) or ("实付" in item) != ("实付" in total):
        return None
    return AmountRatio(category, result, pool, item, total, direction, precision)


class Formula(NamedTuple):
    basis: str
    result: str
    expression: str
    fields: tuple[str, ...]
    postfix: tuple[str, ...]
    rounding: str
    digits: int

    @property
    def signature(self):
        return self.postfix, self.rounding, self.digits

    def value(self, data: dict[str, Fraction], *, divisions=None) -> Fraction:
        stack = []
        for token in self.postfix:
            if token not in _PRECEDENCE:
                stack.append(data[token] if token in self.fields else Fraction(token))
                continue
            right, left = stack.pop(), stack.pop()
            if token == "+":
                stack.append(left + right)
            elif token == "-":
                stack.append(left - right)
            elif token == "*":
                stack.append(left * right)
            else:
                stack.append(left / right)
                if divisions is not None:
                    divisions.append(stack[-1])
        return stack[0]


def _tokens(expression: str, result: str):
    """中缀转后缀。只允许正数常量作为除数，禁止一元运算、隐式相乘及自引用。"""
    tokens = _TOKEN.findall(expression)
    if len(tokens) > 31 or "".join(tokens) != expression:
        return None
    fields, output, operators = [], [], []
    needs_operand = True
    for i, token in enumerate(tokens):
        if needs_operand:
            if token[0].isdigit():
                if not 0 < Fraction(token) <= 1_000_000:
                    return None
            elif i > 0 and tokens[i-1] == "/":
                return None
            elif token == "(":
                if operators.count("(") >= 4:
                    return None
                operators.append(token)
                continue
            elif _MEASURE.fullmatch(token) and token != result and token not in fields:
                fields.append(token)
            else:
                return None
            output.append(token)
            needs_operand = False
        elif token == ")":
            if "(" not in operators:
                return None
            while operators[-1] != "(":
                output.append(operators.pop())
            operators.pop()
        elif token in _PRECEDENCE:
            while operators and _PRECEDENCE.get(operators[-1], 0) >= _PRECEDENCE[token]:
                output.append(operators.pop())
            operators.append(token)
            needs_operand = True
        else:
            return None
    if needs_operand or "(" in operators or not 1 <= len(fields) <= 6:
        return None
    output.extend(reversed(operators))
    if not any(x in _PRECEDENCE for x in output):
        return None
    return tuple(fields), tuple(output)


def formula(raw: str) -> Formula | None:
    if len(raw) > 300 or not ("=" in raw or "＝" in raw):
        return None
    value = compact(raw).translate(_ARITHMETIC)
    if _INVALID.search(value) or value.count("=") != 1 or re.search(r"\d\s+\d", raw):
        return None
    rounding, digits = "", 0
    if suffix := _ROUND.search(value):
        rounding = "half_up"
        digits = int(suffix[1]) if suffix[1].isdigit() else "零一二三四五六".index(suffix[1].replace("两", "二"))
        value = value[:suffix.start()]
    elif suffix := _FLOOR.search(value):
        rounding = "floor"
        value = value[:suffix.start()]
    if prefix := _PREFIX.match(value):
        value = value[prefix.end():]
    target, expression = value.split("=")
    if prefix and "按" in prefix[0]:
        # 不能让前文所称的指标与等号左侧互换。允许“应发金额 / 应发合计”等同一口径称谓。
        header = prefix[0].split("按", 1)[0]
        if not header.endswith(target) and not (
            target.endswith("合计") and header == target[:-2]+"金额"
        ):
            return None
    if not _MEASURE.fullmatch(target) or not (parsed := _tokens(expression, target)):
        return None
    return Formula(raw.strip().removesuffix("。"), target, expression, *parsed, rounding, digits)


def formula_parts(line: str):
    """保留分号后属于同一道算式的舍入约定。"""
    if line.count("=")+line.count("＝") < 2:
        return [line]
    return [s.strip() for s in re.split(r"[；;](?=[^；;。]{1,90}[=＝])", line) if s.strip()]


def mixed_proration_basis(line: str) -> bool:
    """按月份折算与按日历天数占全年天数的比例不是同一个基数。只追问，不代选算法。"""
    if "月" not in line or "天" not in line:
        return False
    text = compact(mask_quotes(line))
    return bool(re.search(
        r"(?:按照?|根据|依据)(?:已)?(?:工作|在职|任职|服务|出勤)(?:月份|月数)(?:折算|计算|换算)"
        r"[^。;]{0,42}(?:公式|算式)[^。;]{0,36}日历天数(?:÷|/|除以)(?:365|366)(?![\d.])", text))


def unclear_calculation(line: str) -> bool:
    if mixed_proration_basis(line):
        return True
    if not any(op in line for op in ("=", "＝", "等于", "为")):
        return False
    for part in formula_parts(line):
        if ratio := amount_ratio(part):
            if not ratio.supported:
                return True
            continue
        text = compact(part).translate(_ARITHMETIC)
        left, _, right = text.partition("=")
        if "分摊" in left and "优惠" in text and re.search(r"取整|四舍五入|[*/]", right):
            share = share_formula(part)
            if share and share.symbol and share.rounding == "向下取整":
                continue
            if not formula(part):
                return True
        # 被限定、缺基数或单位不明的同类算式都不能借用已支持的例子。
        if (_RATIO_CUE.search(text) and re.search("乘|除以|[*/]|取整|四舍五入", text)
                and not formula(part)):
            return True
        if "=" not in text:
            continue
        if (re.search(r"[\u4e00-\u9fff\d)][+\-*/][\u4e00-\u9fff\d(]", right)
                and _MEASURE.search(left) and not formula(part)):
            # A mixed statement may continue with a separate rule after a semicolon.
            pieces = re.split(r"[；;]", part)
            if len(pieces) == 1 or not formula(pieces[0]) or any(
                re.match(r"\s*(?:仅|除|示例|若|但|不再|需确认|待定|建议|只适用)", s) for s in pieces[1:]
            ):
                return True
    return False


def formula_conflicts(rows):
    groups = {}
    for row in rows:
        for part in formula_parts(row.description):
            if spec := formula(part):
                groups.setdefault(spec.result, []).append((row.id, spec.signature))
    for name, versions in groups.items():
        if len({s for _,s in versions}) > 1:
            yield dict(requirement_ids=list(dict.fromkeys(i for i,_ in versions)),
                       question=f"「{name}」有不同算式或取整口径，请明确各自适用条件和最终公式。")
