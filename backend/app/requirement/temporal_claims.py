"""完整事件与时限。固定间隔可换算为秒，工作日和自然日保留日历语义。"""
import re
from decimal import Decimal

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import Claim, SMALL_COUNT, number
from app.requirement.permissions import FIXED_SECONDS, TIME_WINDOW, comparison_text
from app.requirement.source_scope import scoped_lines

_NEGATED = re.compile(r"未|不|无|非|尚|仅|才|而|暂|拟|预计|旧|原本|示例|例外|但|可能|需要|允许|可否|如果|除非|若|或|并|且|同时|应当|建议|在.+时|下期")
_EVENT = re.compile(r"\w{0,12}(?:支付|付款|签收|提交|创建|退款|申请|下单|结算|注册|预订|订票|购票|出票|发货|退货|收货|开通|核销|取消|预约|审核|审批|兑换)(?:成功|完成|通过)?")
_ACTION = re.compile(r"(?:发起|申请)?(?:退款|退货|退票|换货|改签|取消|撤销|撤回|修改|提交|支付|付款|确认|补缴)(?:申请|订单|付款|发货|预约|资料|地址|信息)?")
_CLOSE = re.compile(
    rf"(?:(下单|提交|创建|预约成功|下单成功|提交成功|创建成功)后,?)?"
    rf"超过({SMALL_COUNT})(小时|分钟|秒钟?)(?:仍)?未(支付|付款|确认|审核|受理)的"
    r"(订单|预约单?|申请单?|预订单|工单)自动(关闭|取消|作废)"
)
_NOTICE = re.compile(r"(\w{2,18}(?:成功|通过|完成))后,?(?:系统)?自动发送(短信|邮件|站内信)通知")
_ATTEMPT = r"(登录|验证|认证|操作|提交|校验)"
_RELOGIN = r"后,?(?:用户)?(?:需要|必须|需|须)重新登录"
_FAILURE = re.compile(rf"连续{_ATTEMPT}?失败({SMALL_COUNT})次{_RELOGIN}")
_COUNT_FIRST = re.compile(rf"连续({SMALL_COUNT})次{_ATTEMPT}失败{_RELOGIN}")
_PERIOD = re.compile(rf"每({SMALL_COUNT})?(小时|分钟|秒)自动(同步|刷新|更新|轮询|备份|清理|统计|检查)({SMALL_COUNT})次")
_DUE = re.compile(
    r"(\w{1,12}(?:到岗|入职|提交(?:申请单?|工单|订单|材料|资料)?|送达|到货|签收|通过|受理))后,"
    rf"(\w{{1,12}}?)(?:必须|须|应|需要|需)在({SMALL_COUNT})个?工作日内完成(确认|复核|审核|审批|受理|验收|登记|处理|核对)"
)
_RELEASE = re.compile(
    rf"(订单|预约|申请|预订)取消(?:成功)?后,?({SMALL_COUNT})(分钟|小时|秒钟?)内自动释放(库存|名额|额度|座位)"
    r"(?:[。;,]但?((?:人工|手动|已)冻结的\1)除外)?"
)
_SLOT = re.compile(
    r"(会议室|场地|工位|教室|设备|车辆|球场)(预订|预约)取消后,?(?:系统)?(?:须|应|必须|需要|需)在"
    rf"({SMALL_COUNT})(分钟|小时|秒钟?)内释放(?:对应的?|原)时段"
)
_WITHDRAW = re.compile(r"(\w{0,10}申请)提交后进入(待确认|待审核|待审批|待处理)状态,(申请人|提交人)(?:可|可以|允许)(主动)?撤回")
_STAFF = re.compile(r"(\w{0,10}提交)后,?(无需|无须|不需要|不必|需要|需|须|必须)(?:经过|由|经)?(\w{1,12}?)(审批|审核|复核)")
_PATTERNS = {
    "close": _CLOSE, "notify": _NOTICE, "count": _FAILURE, "count_first": _COUNT_FIRST,
    "schedule": _PERIOD, "due": _DUE, "slot": _SLOT, "release": _RELEASE,
    "withdraw": _WITHDRAW, "staff": _STAFF,
}


def seconds(value: str, unit: str) -> int:
    return int(number(value or "1") * FIXED_SECONDS[unit])


@pure_line
def timed_limit(raw: str) -> tuple[str, int, str] | None:
    """同一对象、事件、动作和计量口径才能比较阈值。工作日不按固定秒数换算。"""
    if len(raw) > 160 or not any(k in raw for k in ("自动", "释放", "重新登录", "工作日")):
        return None
    if not (claim := temporal(raw)):
        return None
    if claim.kind == "close":
        origin, literal, unit, pending, record, action = claim.parts
        start = origin + "后" if origin else ""
        return f"{start}未{pending}的{record}自动{action}时限", seconds(literal, unit), "秒"
    if claim.kind == "slot":
        resource, event, literal, unit = claim.parts
        return f"{resource}{event}取消后释放时段的时限", seconds(literal, unit), "秒"
    if claim.kind == "due":
        event, role, literal, action = claim.parts
        return f"{event}后{role}完成{action}的时限", int(number(literal)), "工作日"
    if claim.kind == "count":
        action, literal = claim.parts
        return f"要求重新登录的连续{action}失败次数", int(number(literal)), "次"
    return None


@pure_line
def temporal(raw: str) -> Claim | None:
    if re.search(r"\d\s+\d", raw):
        return None
    text = comparison_text(raw).removesuffix("。").removeprefix("新规则:")
    if window := TIME_WINDOW.fullmatch(text):
        event, after, literal, unit, relation, modal, action = window.groups()
        if (unit not in FIXED_SECONDS or not _EVENT.fullmatch(event) or _NEGATED.search(event)
                or not _ACTION.fullmatch(action)):
            return None
        duration = Decimal(literal) * FIXED_SECONDS[unit]
        if duration == int(duration) and duration > 0:
            if relation == "内" and after == "后":
                return Claim("window", (event, literal, unit, modal, action))
            if relation == "后" and after in ("超过", "后超过"):
                return Claim("after", (event, literal, unit, modal, action))
        return None
    if text.startswith("每半小时"):
        text = "每30分钟" + text[4:]
    for kind, pattern in _PATTERNS.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups("")
        if kind == "count_first":
            kind, parts = "count", (m[2], m[1])
        # 只检查开放的主语和角色，否定助词由模式本身解释。
        free = {"notify": (0,), "due": (0, 1), "withdraw": (0,), "staff": (0, 2)}.get(kind, ())
        if any(_NEGATED.search(parts[i]) for i in free):
            return None
        if kind == "count" and number(parts[1]) < 2:
            return None
        return Claim(kind, parts)
    return None


def paired_window(raw: str, source: str) -> Claim | None:
    """分配时点，不借另一条原文作断言。严格超过不回答等号属于哪边。"""
    if not source or "内" not in source or "超过" not in source:
        return None
    current = temporal(raw)
    if not current or current.kind not in ("window", "after"):
        return None
    event, literal, unit, _, action = current.parts
    opposite = "window" if current.kind == "after" else "after"
    for scope, line, _ in scoped_lines(source):
        if scope not in (None, "rules"):
            continue
        for clause in line.split("。"):
            if not (m := temporal(clause)) or m.kind != opposite:
                continue
            trigger, value, measure, _, verb = m.parts
            if (event, action, seconds(literal, unit)) == (trigger, verb, seconds(value, measure)):
                return current
    return None
