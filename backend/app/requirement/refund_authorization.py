"""退款入口、财务复核、日志和全额退款权益。金额按分核对，审批人不外推。"""
from decimal import Decimal
import re

from app.requirement.application_claims import SMALL_COUNT
from app.requirement.payment_flow import PaymentRule, payment_text
from app.requirement.service_contracts import count

_CHANNELS = {
    "客服工作台(按订单号发起)": "客服工作台",
    "商家后台(仅限本店铺订单)": "商家后台",
    "运营后台(批量与人工补退)": "运营后台",
}
_LOG_FIELD = r"(?:操作人|操作入口|退款原因|退款金额|请求来源IP|操作时间|请求来源)"
_OPS = {"大于": ">", "超过": ">", "大于等于": ">=", "不低于": ">=", "至少": ">=", "达到": ">=",
        ">": ">", ">=": ">=", "≥": ">="}
_PREREQUISITE = r"(已支付|部分退款)"
_RULES = {
    "entries": re.compile(rf"退款(?:可|可以)由({SMALL_COUNT})个入口发起:(.{{1,130}})"),
    "review": re.compile(
        r"(财务人员(?:拥有|具有)退款审核权限,)?单笔退款(?:金额)?(大于等于|不低于|至少|达到|大于|超过|>=|>|≥)"
        r"((?:[1-9]\d{0,8}|0)(?:\.\d{1,2})?)元(?:时)?(?:必须|须|需)(?:由|经)财务(?:二次审核|二审),"
        r"(?:审批|审核)通过后(?:才|方可)(?:向渠道发起(?:退款)?|提交至渠道)"
    ),
    "log": re.compile(
        rf"所有退款请求(?:必须|须)记录({_LOG_FIELD}(?:[、和及与]{_LOG_FIELD}){{1,6}}),"
        r"操作日志不可删除、不可(修改|篡改)"
    ),
    "audit": re.compile(r"所有资金相关操作记录审计日志,日志不可删除、不可(修改|篡改)"),
    "definition": re.compile(r"全额退款(?:是)?指退款金额(?:等于|等同于)订单实付金额"),
    "eligibility": re.compile(
        rf"发起全额退款时,系统(?:校验|检查)订单状态为{_PREREQUISITE}或{_PREREQUISITE},且不存在处理中的退款单"
    ),
    "settled": re.compile(
        r"全额退款成功后,支付单状态(?:置|设)为已全额退款,订单附加全额退款标识,同步扣回已发放的"
        r"(积分[与和及]成长值|成长值[与和及]积分|积分|成长值)"
    ),
    "coupon": re.compile(
        r"全额退款默认同时返还用户使用的优惠券,返还条件以券的规则为准:"
        rf"标注“退款可返”的券按原面额返还并重置有效期({SMALL_COUNT})天;"
        r"标注“退款不返”的券不予返还,仅在退款详情中说明"
    ),
}


def refund_authorization(raw: str) -> PaymentRule | None:
    if not ("退款" in raw or "审计日志" in raw):
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if kind == "entries":
            entries = parts[1].split("、")
            if (len(set(entries)) != len(entries) or len(entries) != count(parts[0])
                    or not all(e in _CHANNELS for e in entries)):
                return None
            parts = tuple(_CHANNELS[e] for e in entries)
        elif kind == "review":
            if Decimal(m[3]) <= 0:
                return None
            parts = _OPS[m[2]], m[3], m[1] or ""
        elif kind == "log":
            fields = re.split("[、和及与]", m[1])
            if len(set(fields)) != len(fields):
                return None
            parts = (*fields, m[2])
        elif kind == "eligibility" and m[1] == m[2]:
            return None
        elif kind == "settled":
            parts = tuple(re.split("[与和及]", m[1]))
        elif kind == "coupon" and re.findall("“([^“”]+)”", raw) != ["退款可返", "退款不返"]:
            return None
        return PaymentRule(kind, parts)
    return None


def incomplete_refund(raw: str) -> bool:
    if "退款" not in raw:
        return False
    text = payment_text(raw)
    if m := _RULES["entries"].fullmatch(text):
        names = [e.partition("(")[0] for e in m[2].split("、")]
        return len(names) != count(m[1]) or not all(names) or len(set(names)) != len(names)
    if _RULES["log"].fullmatch(text) or _RULES["eligibility"].fullmatch(text):
        return refund_authorization(raw) is None
    # 不把厘、毫精度的阈值静默换算为分。
    return bool(re.search(r"单笔退款(?:金额)?(?:大于等于|不低于|至少|达到|大于|超过|>=|>|≥)\d+\.\d{3,}元", text))


def refund_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind == "entries":
        return "退款入口与可用范围", tuple(sorted(parts))
    if kind == "review":
        return "退款财务二审的触发金额", (parts[0], Decimal(parts[1]))
    if kind == "coupon":
        return "全额退款可返券的重置天数", (count(parts[0]),)
    return None
