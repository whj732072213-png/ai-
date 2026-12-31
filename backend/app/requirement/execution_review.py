"""功能用例的可执行性核对。仅检查明确缺陷，不回显用户输入、账号、密钥或虚构参数。"""
import re
from collections.abc import Iterator
from unicodedata import normalize

from app.requirement.permissions import roles_in
from app.requirement.source_scope import mask_status

MISSING_ACTION = "测试步骤为空"
NO_ACTION = "步骤缺少明确操作对象，请写出对哪条记录做什么、从哪里核对结果"
MISSING_INPUT = "测试数据仍有占位内容，请填写隔离样本或说明取得该数据的具体步骤"
UNCERTAIN_INPUT = "演练参数尚未确认，请标明样本与适用条件，核实实际取值来源再判定结果"
UI_ASSUMPTION = "原文没有明确这项交互方式，请区分业务限制与入口显示、提示文案或响应码"
ACTOR_MISMATCH = "操作角色与规则指定的角色不同，请核对身份，另列对照场景"
RECHECK_MESSAGES = (MISSING_ACTION, NO_ACTION, MISSING_INPUT, UNCERTAIN_INPUT, UI_ASSUMPTION, ACTOR_MISMATCH)
_BOILERPLATE = re.compile(
    r"(?:按(?:照)?|根据)?(?:原文|需求|要求|相关要求|用例|说明|步骤|流程|实际情况)?"
    r"(?:进行|执行|完成|按照)?(?:相关|具体|上述|相应|实际|正常)?(?:操作|步骤|测试|流程|验证)"
    r"(?:并(?:核对|检查|观察|查看)(?:实际)?结果)?|"
    r"(?:进入|打开|登录|退出)(?:系统|页面|应用)|"
    r"(?:查看|核对|确认|对比|检查|观察|验证)(?:系统|实际|执行|返回|操作)?(?:结果|是否符合预期|是否正常|正常|符合预期)"
)
_PLACEHOLDER = re.compile(
    r"(?:待(?:需求方|业务方|项目方|测试方|人工|用户)?(?:提供|填写|补充|补齐|替换|填入)|"
    r"请(?:填写|填入|替换为)(?:实际|具体)(?:数据|值)|稍后补充)(?:\(.{0,100}\))?[。.]?|"
    r"(?:tbd|todo|tbc|x{3,}|\?{2,})", re.I
)
_OPEN_VALUE = re.compile(
    r"(?:待确定|需确认|尚未明确|未给出|尚未提供|示例假设|暂定为)|"
    r"待确认(?!状态|订单|申请|列表|记录|任务|数据|中)|(?:阈值|时限|比例|金额|档位|参数|时长|时间)(?:待定|未定|不详)"
)
_STATE = re.compile(r"[(「“\"']?(?:待确认|未确认|尚待确认)[)」”\"']?(?:状态)?")
_ACTOR_FIELDS = ("操作角色", "登录角色", "执行角色", "发起角色", "当前角色")
_ENTRY = re.compile(r"(?:不展示|隐藏|不显示|不可见|置灰|禁用).{0,18}(?:入口|按钮|链接)|(?:入口|按钮|链接).{0,10}(?:隐藏|不可见|禁用|置灰)")
_MESSAGE = re.compile(r"(?:提示|文案|错误信息|提示信息).{0,9}[「“\"'【]")
_STATUS_CODE = re.compile(r"(?:http(?:状态码)?|响应码|状态码|返回)[:为]?([1-5]\d{2})(?!\d)", re.I)


def _strings(value) -> Iterator[str]:
    # 仅检查值。用显式栈兼容较深的 JSON，空字符串、null 和 0 本身可以是合法反例。
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield normalize("NFKC", item).strip()
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, (list, tuple)):
            stack.extend(item)


def _generic(step: str) -> bool:
    text = re.sub(r"\s+", "", step.strip().rstrip("。.!！"))
    text = re.sub(r"^(?:步骤)?\d{1,3}[.、):]", "", text)
    return not text or step.startswith(("本项判定 ", "待确认 ")) or bool(_BOILERPLATE.fullmatch(text))


def input_blockers(case) -> list[str]:
    """只把没有任何可操作步骤或明确待填的输入作为硬缺口。"""
    get = case.get if isinstance(case, dict) else lambda key: getattr(case, key, None)
    for key, label in (("steps", "测试步骤"), ("preconditions", "前置条件")):
        values = get(key)
        if values is not None and (not isinstance(values, list) or not all(isinstance(line, str) for line in values)):
            return [label + "格式无效，请逐行填写文本"]
    steps = [s for s in _strings(get("steps")) if s]
    issues = []
    if not steps:
        issues.append(MISSING_ACTION)
    elif all(_generic(s) for s in steps):
        issues.append(NO_ACTION)
    for value in _strings(get("test_data")):
        text = value.strip("<>{}[] ")
        if _PLACEHOLDER.fullmatch(text) and not any(
            text and text in step and re.search(r"字面|原样|非法字符|作为无效|作为非法", step) for step in steps
        ):
            issues.append(MISSING_INPUT)
            break
    return issues


def input_warnings(case) -> list[str]:
    messages = input_blockers(case)
    fields = [case.preconditions, case.test_data, case.steps]
    for value in _strings(fields):
        if (_STATE.fullmatch(value) or value.startswith(("本项判定 ", "待确认 ")) or _PLACEHOLDER.fullmatch(value)):
            continue
        if _OPEN_VALUE.search(mask_status(value)):
            messages.append(UNCERTAIN_INPUT)
            break
    return messages


def source_warnings(case, rule: str) -> list[str]:
    """交互和角色偏差仅提请复核。业务限制本身不蕴含具体提示和按钮实现。"""
    reference = re.sub(r"\s+", "", normalize("NFKC", rule or ""))
    expected = re.sub(r"\s+", "", normalize("NFKC", case.expected_result or ""))
    issues = []
    if not reference:
        return issues
    if ((_ENTRY.search(expected) and not _ENTRY.search(reference))
            or (_MESSAGE.search(expected) and not _MESSAGE.search(reference))
            or set(_STATUS_CODE.findall(expected)) - set(_STATUS_CODE.findall(reference))):
        issues.append(UI_ASSUMPTION)
    roles = roles_in(reference)
    if len(roles) == 1 and isinstance(case.test_data, dict):
        actors = [(case.test_data or {}).get(k) for k in _ACTOR_FIELDS]
        explicit = {s.strip() for s in actors if isinstance(s, str) and s.strip() in roles_in(s)}
        if len(explicit) == 1 and roles[0] not in explicit:
            issues.append(ACTOR_MISMATCH)
    return issues
