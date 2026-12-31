"""解析部分退款限制。金额统一按分比较，次数、工作日及被引用条款分别判冲突。"""
from decimal import Decimal
import re

from app.requirement.application_claims import SMALL_COUNT
from app.requirement.payment_flow import PaymentRule, payment_text
from app.requirement.service_contracts import count


_REASON = r"(?:渠道账户已注销|超出售后期限|原支付账户已注销|超过渠道退款期限)"
_AMOUNT = r"退款金额(?:必须|须|应)(?:大于|>)0(?:元|分)?(?:且|并且)(?:不超过|不得超过|<=|≤)可退金额"
_RULES = {
    "discount": re.compile(
        r"部分退款时,?(?:该)?商品对应的优惠(?:金额)?按第([1-9]\d{0,2}(?:\.\d{1,3}){0,4})条(?:规则)?同步扣减,"
        r"不向用户退还优惠部分"
    ),
    "selection": re.compile(
        r"部分退款(?:以商品为维度|按商品)发起,支持按单个商品或商品组合选择"
    ),
    "amount": re.compile(
        rf"{_AMOUNT}(?:,允许(?:存在)?(?:({SMALL_COUNT})分钱?|(0\.\d{{1,2}})元)的舍入误差(?:,)?视为等于可退金额)?"
    ),
    "last": re.compile(
        rf"(?:同一|每个)订单最多(?:允许)?({SMALL_COUNT})次部分退款,第({SMALL_COUNT})次部分退款"
        r"(?:完成|成功)(?:后)?且仍有(?:余额|剩余金额)时,剩余金额只能(?:通过|以)全额退款(?:收尾|处理)"
    ),
    "wallet": re.compile(
        rf"渠道不支持原路(?:退回|退款)(?:\(如({_REASON}(?:、{_REASON}){{0,3}})\))?时,转(?:为)?余额退款,"
        rf"(?:需|须)财务审核后在({SMALL_COUNT})个工作日内到账,并在退款详情中(?:注明|标明)退款方式变更及原因"
    ),
    "auto": re.compile(
        r"(?:当)?订单中所有商品均已(?:完成退款|退款成功)时,订单自动转为全额退款,"
        r"按第([1-9]\d{0,2}(?:\.\d{1,3}){0,4})条处理优惠券返还"
    ),
    "coupon": re.compile(
        r"部分退款(?:时)?不返还优惠券,即使退款后剩余商品金额低于优惠券使用门槛,也不追回或返还优惠"
    ),
}


def refund_amount(raw: str) -> PaymentRule | None:
    if "退款" not in raw:
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if kind == "amount":
            if m[1]:
                parts = (str(count(m[1])),)
            elif m[2]:
                cents = int(Decimal(m[2]) * 100)
                if not cents:
                    return None
                parts = (str(cents),)
            else:
                parts = ()
        elif kind == "last":
            if count(m[1]) != count(m[2]):
                return None
            parts = (str(count(m[1])),)
        elif kind == "wallet":
            reasons = m[1].split("、") if m[1] else []
            if len(reasons) != len(set(reasons)):
                return None
            parts = (str(count(m[2])), *reasons)
        return PaymentRule(kind, parts)
    return None


def incomplete_refund_amount(raw: str) -> bool:
    if "退款" not in raw:
        return False
    text = payment_text(raw)
    if _RULES["last"].fullmatch(text) or _RULES["wallet"].fullmatch(text):
        return refund_amount(raw) is None
    if m := re.match(_AMOUNT + r",允许(?:存在)?([^,;]{0,16}?)的?舍入误差", text):
        return not re.fullmatch(rf"(?:{SMALL_COUNT}分钱?|0\.(?:[1-9]\d?|0[1-9])元)", m[1])
    if m := re.match(r"(?:同一|每个)订单最多(?:允许)?([^,;]{1,12})次部分退款,第([^,;]{1,12})次部分退款", text):
        return any(not re.fullmatch(SMALL_COUNT, part) for part in m.groups())
    if text.startswith("渠道不支持原路") and "余额退款" in text:
        if m := re.search(r"财务审核后在([^,;]{1,12})个工作日内到账", text):
            return not re.fullmatch(SMALL_COUNT, m[1])
    return False


def refund_amount_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind == "discount":
        return "部分退款的优惠扣减条款", parts
    if kind == "auto":
        return "全部商品退款后的退券条款", parts
    if kind == "wallet":
        return "余额退款审核后的到账工作日", parts[:1]
    if kind == "last":
        return "部分退款次数上限", parts
    if kind == "amount" and parts:
        return "退款金额舍入差额分", parts
    return None
