"""回调、主动查单、展示和重复付款。保留提示字面值与原始时序。"""
import re

from app.requirement.application_claims import SMALL_COUNT
from app.requirement.payment_flow import PaymentRule, payment_text
from app.requirement.service_contracts import count, milliseconds, seconds_for

_ASYNC = r"(?:发货通知|积分发放|消息推送|通知用户|发送短信|库存更新)"
_PAID = r"(?:支付成功|支付结果确认中|支付失败)"
_INTERVAL = rf"{SMALL_COUNT}(?:秒|分钟)"
_RULES = {
    "backoff": re.compile(
        rf"查单(?:频率)?采用退避策略:首次({_INTERVAL})后查询,(?:之后|后续)间隔依次为"
        rf"({_INTERVAL}(?:、{_INTERVAL}){{0,8}}),共({SMALL_COUNT})次;"
        rf"仍未取得明确结果时,?转入低频任务,每({SMALL_COUNT})分钟查询(?:一|1)次,持续({SMALL_COUNT})小时;"
        rf"超过({SMALL_COUNT})小时仍无明确结果的支付单,?标记为长期挂账并(?:进入|转入)人工处理"
    ),
    "risk": re.compile(
        r"风控拦截(?:必须|须|应)在用户提交支付前返回,(?:不得|禁止)在渠道收银界面弹出后再拒绝"
        r"(?:,避免用户已完成付款却被平台拦截)?"
    ),
    "gateway": re.compile(
        r"渠道回调接入统一网关,处理流程依次为:验签、解析报文、按渠道编码[与和]渠道交易号查询本地支付单、"
        r"幂等判断、金额校验、状态更新、返回渠道应答"
    ),
    "invalid": re.compile(
        r"(?:回调)?验签(?:失败|不通过)的请求直接返回失败应答并记录安全告警,(?:不得|禁止)更新任何业务状态"
    ),
    "response": re.compile(
        rf"回调处理(?:必须|须|应)在([1-9][0-9]{{3,5}}|{SMALL_COUNT})(毫秒|秒)内返回应答,"
        rf"(?:耗时的)?后续动作\(({_ASYNC}(?:、{_ASYNC}){{0,5}})\)通过消息队列异步执行,不得阻塞应答"
    ),
    "trigger": re.compile(
        r"主动查单(?:用于覆盖回调丢失、回调延迟与结果未知(?:三|3)类情况,)?触发时机包括:"
        rf"支付单进入支付中状态后({SMALL_COUNT})(秒|分钟)未收到回调;渠道下单返回结果未知;用户在结果页点击“我已支付”"
    ),
    "priority": re.compile(r"查单结果(?:的处理)?优先级高于本地缓存状态"),
    "decision": re.compile(
        r"当查单返回成功而支付单(?:仍)?为支付中时,(?:直接)?按支付成功处理;"
        r"当查单返回(?:已关闭或不存在|不存在或已关闭)而支付单(?:仍)?为支付中时,将支付单置为失败并允许用户重新支付"
    ),
    "states": re.compile(rf"支付结果页仅(?:展示|显示)(?:三|3)种状态:({_PAID})、({_PAID})、({_PAID})"),
    "unknown": re.compile(r"(?:禁止|不得)在(?:支付)?结果未确认时(?:展示|显示)(?:支付)?失败"),
    "poll": re.compile(
        rf"(?:展示|显示)“支付结果确认中”时,页面每({SMALL_COUNT})(秒|分钟)调用(?:一|1)次结果查询接口,"
        rf"最多轮询({SMALL_COUNT})次,仍无结果时提示“[^“”]{{1,90}}”,并禁止用户重复支付"
    ),
    "success": re.compile(
        r"支付成功后结果页(?:展示|显示)订单号、支付金额、支付方式[与和及]“查看订单”入口"
    ),
    "retry": re.compile(
        r"支付失败时(?:展示|显示)失败原因(?:文案)?,并提供“重新支付”入口,重新支付沿用原订单,不新建订单"
    ),
    "double": re.compile(
        r"同一订单在不同渠道同时支付成功(?:\(用户在多端重复操作\))?时,以先到达的回调为有效支付,"
        r"后到的支付单自动发起原路退款,退款金额为该笔支付的实付金额全额,"
        r"退款原因标记为重复支付,并向用户发送退款通知短信"
    ),
}


def receipt_rule(raw: str) -> PaymentRule | None:
    if not re.search(r"支付|回调|查单|验签|未确认时", raw):
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if kind == "backoff":
            gaps = (m[1], *m[2].split("、"))
            if len(gaps) != count(m[3]) or count(m[5]) != count(m[6]) or count(m[4]) > 60 * count(m[5]):
                return None
            parts = (str(count(m[4])), str(count(m[5])), *gaps)
        if kind == "response":
            actions = parts[-1].split("、")
            if len(actions) != len(set(actions)):
                return None
            parts = (*parts[:2], *actions)
        if kind == "poll":
            messages = re.findall(r"“([^“”\r\n]{1,90})”", raw)
            if len(messages) != 2 or not messages[1].strip() or messages[0] != "支付结果确认中":
                return None
            parts = (*parts, messages[1])
        if kind == "states" and len(set(parts)) != 3:
            return None
        if kind in ("trigger", "success", "retry") and any(
            re.search(r"\s", title) for title in re.findall(r"“([^“”]+)”", raw)
        ):
            return None
        return PaymentRule(kind, parts)
    return None


def receipt_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind == "backoff":
        return "支付单查单间隔及挂账时限", (*parts[:2], tuple(map(seconds_for, parts[2:])))
    if kind == "response":
        return "回调处理的应答时限", (milliseconds(*parts[:2]),)
    if kind == "trigger":
        return "支付中未收到回调的主动查单起点", (milliseconds(*parts),)
    if kind == "poll":
        return "支付结果查询频率、次数和提示", (milliseconds(*parts[:2]), count(parts[2]), parts[3])
    return None
