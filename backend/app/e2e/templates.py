"""参数化数据模板（docs/plans/49 阶段 1a T1.1 · 独立评审 P0-3/决策 1，2026-12-10 拍板）。

与 e2e-runner/src/templates.mjs 双端同语义（共享 case 表见
e2e-runner/tests/fixtures/template-cases.json，两端测试都读同一份）。

语义要点：
- 白名单函数模板 `${fn}` / `${fn:args}`：uuid / rand / date / seq / pad / upper / lower；
  变量引用（合法变量名且不在函数白名单）由运行变量表解析。
- 稳定函数（uuid/rand/date/pad/upper/lower）：同一 Run 内同一表达式求值一次并缓存（数据闭环）；
  不稳定函数 seq：每次出现自增 1（从 1 开始）。
- 后端职责：保存/审核前的静态语法校验（第二道门）；求值实现主要用于双端语义一致性
  单测与未来预览，不参与 Runner 实际执行。
- pad/upper/lower 的参数：变量名语法 → 运行时按变量解析（未定义即失败，防拼写错误静默）；
  非变量名语法 → 按字面量（如 pad 的数字/补位符）。
"""
import re
from datetime import date, timedelta

TEMPLATE_FUNCTIONS = ("uuid", "rand", "date", "seq", "pad", "upper", "lower")
VARIABLE_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

RAND_MAX_DIGITS = 12
PAD_MAX_LENGTH = 64


def parse_template(expr: str):
    """返回 (kind, fn_or_name, args)；非法返回 None。kind ∈ {"function", "variable"}。"""
    if expr in TEMPLATE_FUNCTIONS:
        return "function", expr, ""
    if ":" in expr:
        fn, _, args = expr.partition(":")
        if fn not in TEMPLATE_FUNCTIONS or not args:
            return None
        return "function", fn, args
    if VARIABLE_PATTERN.match(expr):
        return "variable", expr, ""
    return None


def function_arg_error(fn: str, args: str) -> str | None:
    """校验函数参数格式：合法返回 None，否则返回错误描述。"""
    if fn in ("uuid", "seq"):
        return None if args == "" else f"{fn} 不接受参数"
    if fn == "rand":
        if not re.fullmatch(r"\d+", args):
            return "rand 参数必须是位数（如 rand:6）"
        digits = int(args)
        if digits < 1 or digits > RAND_MAX_DIGITS:
            return f"rand 位数必须在 1..{RAND_MAX_DIGITS}"
        return None
    if fn == "date":
        if args == "today" or re.fullmatch(r"[+-]\d+[DWMY]", args):
            return None
        return "date 参数必须是 today 或 ±N(D|W|M|Y)（如 date:+1M）"
    if fn == "pad":
        parts = args.split(",")
        if len(parts) < 2 or len(parts) > 3 or not re.fullmatch(r"\d+", parts[1]):
            return "pad 参数必须是 value,length[,char]（如 pad:7,3,0）"
        length = int(parts[1])
        if length < 1 or length > PAD_MAX_LENGTH:
            return f"pad 长度必须是 1..{PAD_MAX_LENGTH} 的整数"
        if len(parts) == 3 and len(parts[2]) != 1:
            return "pad 补位字符必须是单字符"
        return None
    if fn in ("upper", "lower"):
        return None if args else f"{fn} 需要参数（字面量或变量名）"
    return f"未知模板函数: {fn}"


def template_issues(text: str) -> list[str]:
    """文本中的模板语法校验：返回错误列表（空 = 通过）。变量引用只查语法、不查存在性。"""
    issues: list[str] = []
    if not isinstance(text, str):
        return issues
    for match in re.finditer(r"\$\{([^}]*)\}", text):
        expr = match.group(1).strip()
        parsed = parse_template(expr)
        if parsed is None:
            issues.append(
                f"模板语法非法: ${{{expr}}}（只支持白名单函数 {'/'.join(TEMPLATE_FUNCTIONS)} 或变量名）"
            )
            continue
        kind, fn, args = parsed
        if kind == "function":
            error = function_arg_error(fn, args)
            if error:
                issues.append(f"模板 {fn} 参数非法: {error}")
    return issues


# ---------------------------------------------------------------- 日期运算
# 月末 clamp（2026-01-31 +1M → 2026-02-28）、闰年、本地时区（面向被测系统业务日期）。
# 与 e2e-runner/src/templates.mjs applyDateOffset 同语义；共享 case 表锁定一致性。

def apply_date_offset(base: date, expr: str) -> date:
    """expr = ±N(D|W|M|Y)；月/年偏移保持日数，超出当月天数时 clamp 到月末。"""
    amount = int(expr[:-1])
    unit = expr[-1]
    if unit == "D":
        return base + timedelta(days=amount)
    if unit == "W":
        return base + timedelta(weeks=amount)
    if unit == "Y":
        return _clamp_day(base, year=base.year + amount, month=base.month, day=base.day)
    if unit == "M":
        total = (base.year * 12 + (base.month - 1)) + amount
        year, month = divmod(total, 12)
        return _clamp_day(base, year=year, month=month + 1, day=base.day)
    raise ValueError(f"日期偏移单位不支持: {unit}")


def _clamp_day(base: date, *, year: int, month: int, day: int) -> date:
    """构造目标年月，日数超出当月天数时 clamp 到月末（闰年由 date 构造自然处理）。"""
    if month == 12:
        days_in_month = (date(year + 1, 1, 1) - timedelta(days=1)).day
    else:
        days_in_month = (date(year, month + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(day, days_in_month))
