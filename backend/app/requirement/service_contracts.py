"""只识别完整的调用约定。重试次数不含首调，文案从未归一化的原句取值。"""
import re
from typing import NamedTuple

from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.source_scope import compact


class ServiceRule(NamedTuple):
    kind: str
    parts: tuple[str, ...]


def count(value: str) -> int:
    return int(value) if value.isdecimal() else int(number(value))


def milliseconds(value: str, unit: str) -> int:
    return count(value) * {"毫秒": 1, "秒": 1000, "分钟": 60_000}[unit]


_SUBJECT = (r"(?:(?:模型|消息|短信|通知|邮件|渠道|支付|退款|库存|订单|运费|物流|报价|结算|查询|搜索|审批|网关|下单)"
            r"(?:服务|接口|请求|调用|查询|下单|支付|退款|推送|发送){1,2}|支付中心向渠道发起(?:下单|退款|查询)请求)")
_N = rf"(?:[1-9][0-9]{{3,5}}|{SMALL_COUNT})"
_TIMEOUT = re.compile(rf"({_SUBJECT}),?的?超时(?:时间|时长)?(?:设置为|设为|为)({_N})(毫秒|秒|分钟)")
_TIMEOUT_RETRY = re.compile(
    rf"({_SUBJECT})(?:首次|第一次)(?:调用)?超时后,?(?:等|等待)({_N})(毫秒|秒|分钟)(?:再)?重试(?:一|1)次,"
    r"(?:重试后)?仍超时(?:则|时)返回“[^“”\r\n]{1,80}”"
)
_CAUSE = r"(?:网络异常|网络错误|网络中断|服务端5[xX]{2})"
_RETRY = re.compile(
    rf"仅当({_SUBJECT})(?:出现|发生)({_CAUSE}(?:或{_CAUSE})?)时,?自动重试({SMALL_COUNT})次,"
    r"重试(?:后)?仍失败(?:则|时)返回((?:统一|明确)?失败提示)"
)
_FAST = re.compile(
    rf"(?:稳定性方面,)?({_SUBJECT})异常时,?自动重试({SMALL_COUNT})次,"
    r"重试(?:后)?仍失败(?:则|时)快速失败并返回明确提示(?:,不出现请求长时间挂起)?"
)
_CHANNEL = re.compile(
    rf"(渠道(?:下单|支付|查询|退款))仅对满足幂等条件的渠道(?:做|进行)?自动重试,"
    rf"重试次数为({SMALL_COUNT})次,重试间隔(?:为)?({_N})(秒|分钟)"
)
_NO_CHANNEL = re.compile(
    r"不满足幂等条件的渠道(?:\(如部分(?:扫码支付|支付|退款)渠道\))?(?:不得|禁止|不允许)自动重试(?:,避免生成多笔渠道单)?"
)
_GAP = rf"{_N}(?:秒|分钟)"
_SCHEDULE = re.compile(
    rf"(?:渠道)?退款失败(?:时|后),?按({_GAP}(?:、{_GAP}){{1,7}})({SMALL_COUNT})次间隔重试,"
    rf"({SMALL_COUNT})次均失败后(?:置为|标记为)退款失败并告警,转人工处理"
)
_EFFECT = r"(?:不触发重试|不重试|不占用模型调用配额|不写入摘要历史)"
_TERMINAL = re.compile(
    rf"(?:内容)?安全审核(?:不|未)通过(?:属于终态错误,|(?:时|后),?)({_EFFECT}(?:,也?{_EFFECT}){{0,2}})"
)
_PRE = re.compile(r"(原文|输入文本)(?:在)?进入模型前(?:须|必须|需)(?:经|经过|进行)(内容安全审核|安全审核)")
_LIMIT = re.compile(
    r"超过阈值时,?终止本次生成并返回“[^“”\n]{1,80}”,前端允许用户重新提交"
)
_PERF = re.compile(
    rf"(?:性能方面,)?(正常长度文本的请求|正常请求|全部请求),([1-9][0-9]?|100)%响应耗时不超过({_N})(毫秒|秒|分钟),"
    r"超时率不高于(0|[1-9][0-9]?)%"
)
_EXAMPLES = re.compile(
    rf"(?:异常层面,)?模拟(模型|渠道|服务)响应超过({_N})(毫秒|秒|分钟)触发([45][0-9]{{2}})提示;"
    r"模拟首次调用失败、重试成功时用户侧无感知;(?:两|2)次均失败时返回([45][0-9]{2})提示"
)
_RULES = {
    "timeout_retry": _TIMEOUT_RETRY,
    "timeout": _TIMEOUT, "retry": _RETRY, "fast": _FAST, "channel": _CHANNEL, "blocked": _NO_CHANNEL,
    "schedule": _SCHEDULE, "terminal": _TERMINAL, "pre": _PRE, "limit": _LIMIT,
    "performance": _PERF, "examples": _EXAMPLES,
}


def service_claim(raw: str) -> ServiceRule | None:
    if not re.search(r"超时|重试|安全审核|阈值|响应超过", raw) or re.search(r"\d\s+\d", raw):
        return None
    text = compact(re.sub(r"^\s*(?:[1-9]\d{0,2}[.、）)]\s+|[-•*]\s+)", "", raw))
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if kind in ("limit", "timeout_retry"):
            literal = re.search(r"“([^“”\r\n]{1,80})”", raw)
            if literal is None or not literal[1].strip():
                return None
            parts = (*parts, literal[1])
        if kind == "terminal":
            parts = tuple(re.split(",也?", parts[0].replace("不触发重试", "不重试")))
            if len(set(parts)) != len(parts):
                return None
        if kind == "schedule":
            gaps = parts[0].split("、")
            if count(parts[1]) != len(gaps) or count(parts[2]) != len(gaps):
                return None
            parts = tuple(gaps)
        if kind == "retry":
            causes = parts[1].lower().split("或")
            if count(parts[2]) > 9 or len(set(causes)) != len(causes):
                return None
        if kind in {"fast", "channel"} and count(parts[1]) > 9:
            return None
        return ServiceRule(kind, parts)
    return None



def seconds_for(gap: str) -> int:
    """已由间隔语法限制为正整数秒或分钟。"""
    amount, unit = re.fullmatch(r"(.+?)(秒|分钟)", gap).groups()
    return milliseconds(amount, unit) // 1000


def service_setting(raw: str) -> tuple[str, tuple] | None:
    """只比较同对象同环节下的完整设置。独立副作用可以相互补充。"""
    claim = service_claim(raw)
    if not claim:
        return None
    kind, parts = claim
    if kind == "timeout":
        return parts[0] + "的超时时间", (milliseconds(*parts[1:]),)
    if kind == "timeout_retry":
        return parts[0] + "首次超时后的重试间隔与提示", (milliseconds(*parts[1:3]), parts[3])
    if kind == "channel":
        return parts[0] + "的幂等重试", (count(parts[1]), milliseconds(*parts[2:]))
    if kind == "schedule":
        label = "渠道退款" if "渠道退款" in raw else "退款"
        return label + "的重试安排", tuple(map(seconds_for, parts))
    if kind == "retry":
        causes = tuple(sorted(parts[1].lower().split("或")))
        return parts[0] + "的重试条件和次数", (causes, count(parts[2]))
    if kind == "fast":
        return parts[0] + "异常后的重试次数", (count(parts[1]),)
    if kind == "examples":
        return parts[0] + "超时与连续失败的提示", (milliseconds(*parts[1:3]), *parts[3:])
    if kind == "limit":
        return "生成超过阈值时的提示语", parts
    return None
