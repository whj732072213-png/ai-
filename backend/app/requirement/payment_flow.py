"""按订单、支付单、渠道分开提取。只有整句成立才给出状态和联系方式。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import SMALL_COUNT
from app.requirement.service_contracts import milliseconds
from app.requirement.source_scope import compact


class PaymentRule(NamedTuple):
    kind: str
    parts: tuple[str, ...]


_ACTOR = r"(交易系统|订单系统|支付中心|平台|系统)"
_BULLET = re.compile(r"^\s*(?:[1-9]\d{0,2}[.．、）)]\s*|[-•*]\s+)(?!\d)")
_STATE = r"(?:状态(?:置为|设为|更新为|变为|为))"
_LOG_SOURCE = r"(?:用户操作|渠道回调|定时任务|人工干预|主动查单)"
_PRESENT = r"(?:可用支付方式列表|应付金额|优惠明细|订单金额)"
_EVENT = r"(?:重复回调|重复查单|并发请求)"
_MONEY_ACTION = r"(?:支付|退款|结算|收款|充值|提现|扣款)"
_CURRENCY = r"(?:人民币|欧元|美元|日元|港币|英镑|澳元|加元|新加坡元)"
_EXCHANGE_PENDING = re.compile(
    r"[，,；;]\s*((?:外币换算|汇率|换汇)(?:规则|计算|口径)?(?:另行(?:确认|评审|讨论)|待确认|待定))$"
)
_RULES = {
    "currency": re.compile(
        rf"(?:(跨境支付[与和及]多币种结算),)?(?:本期|本次|本版本)?({_MONEY_ACTION})?"
        rf"(?:仅|只)支持({_CURRENCY})({_MONEY_ACTION})?"
    ),
    "order": re.compile(
        rf"用户提交订单,{_ACTOR}(?:校验|检查)商品、库存[与和及]优惠,(?:生成|创建)订单,订单{_STATE}"
        r"(待支付|待付款|待确认)(?:,(?:同时)?锁定(库存与优惠券|库存和优惠券|库存|优惠券))?"
    ),
    "show": re.compile(rf"用户进入收银台,{_ACTOR}返回({_PRESENT}(?:[、与和及]{_PRESENT}){{1,3}})"),
    "create": re.compile(
        rf"用户选择支付方式并确认支付,{_ACTOR}(?:创建|生成)支付单,(?:支付单)?{_STATE}(初始化|待支付|待付款)"
    ),
    "lost": re.compile(
        rf"{_ACTOR}未在约定时间内收到(?:渠道)?回调时,(?:触发|发起)主动查单,以渠道查询结果为准更新(支付单|订单)?状态"
    ),
    "paid": re.compile(
        rf"支付成功后,订单{_STATE}(已支付|已付款),"
        rf"(扣减库存,核销优惠券|核销优惠券,扣减库存|扣减库存|核销优惠券)(?:,向{_ACTOR}发送支付成功消息)?"
    ),
    "reconcile": re.compile(
        r"日终(?:执行|进行)对账,(?:校验|核对)平台流水[与和]渠道账单一致,差异(?:进入|转入)(人工处理|人工复核)队列"
    ),
    "guard": re.compile(rf"(支付单|订单)状态由{_ACTOR}统一维护,(?:任何)?外部系统(?:不得|禁止|不允许)直接修改"),
    "log": re.compile(
        rf"(?:支付单)?状态迁移必须由明确的业务动作触发,并在操作日志中记录触发来源\(({_LOG_SOURCE}(?:、{_LOG_SOURCE}){{1,4}})\)"
    ),
    "relation": re.compile(r"(订单|主订单)[与和](支付单|子订单|退款单)(?:为|是)一对多关系"),
    "multiple": re.compile(
        r"同一订单在支付超时前(?:可因用户切换支付方式、渠道下单失败重试等原因|可(?:以)?)生成多笔支付单,"
        r"但同一时刻(?:仅允许|只允许|最多允许)(?:一|1)笔支付单处于支付中状态"
    ),
    "reuse": re.compile(
        r"(?:新建|创建)支付单时,(?:若|如果)存在状态为(初始化|支付中)或(初始化|支付中)的支付单,"
        r"(?:直接)?复用该支付单并返回原预支付凭证,不重复向渠道下单"
    ),
    "key": re.compile(
        rf"(?:接口)?幂等键为(订单号|业务单号)[与和](支付方式编码|渠道编码)的组合,"
        rf"同一幂等键在({SMALL_COUNT})(秒|分钟)内重复请求返回同一支付单"
    ),
    "race": re.compile(
        rf"同一支付单的({_EVENT}(?:、{_EVENT}){{0,2}})必须以支付单号加状态机版本号做乐观锁控制,"
        r"保证状态只向前迁移(?:一|1)次"
    ),
    "one": re.compile(
        r"并发场景下,(?:仅允许|只允许)(?:一|1)个请求进入渠道下单,其余请求返回同一预支付凭证"
    ),
}


@pure_line
def payment_text(raw: str) -> str:
    if re.search(r"\d\s+\d", raw):
        return ""
    return compact(_BULLET.sub("", raw))


def payment_rule(raw: str) -> PaymentRule | None:
    if not re.search("支付|订单|对账|渠道|回调|状态迁移|仅支持|只支持", raw):
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups("")
        if kind == "currency":
            scope, before, currency, after = parts
            if sum(bool(s) for s in (scope, before, after)) != 1:
                return None
            parts = (scope or before or after, currency)
        if kind in {"show", "race", "log"}:
            parts = (*parts[:-1], *re.split("[、与和及]", parts[-1]))
            if len(parts) != len(set(parts)):
                return None
        if kind == "reuse" and parts[0] == parts[1]:
            return None
        return PaymentRule(kind, parts)
    return None


def currency_with_pending_exchange(raw: str) -> tuple[str, str] | None:
    """换算口径未给定，仅拆出已明示的币种范围，保留两段的原始字面。"""
    if "汇" in raw or "换算" in raw:
        if m := _EXCHANGE_PENDING.search(raw):
            clause = raw[:m.start()].rstrip()
            if (rule := payment_rule(clause)) and rule.kind == "currency":
                return clause, m[1]
    return None


def payment_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind == "currency":
        return parts[0] + "支持的币种", (parts[1],)
    if kind == "key":
        return "创建支付单的幂等键与时限", (*parts[:2], milliseconds(*parts[2:]))
    if kind in {"order", "create"}:
        target = "支付单" if kind == "create" else "订单"
        return parts[0]+"创建"+target+"后的初始状态", (parts[1],)
    if kind == "paid":
        return "支付成功后的订单状态", (parts[0],)
    if kind == "guard":
        return parts[0]+"的状态维护方", (parts[1],)
    return None
