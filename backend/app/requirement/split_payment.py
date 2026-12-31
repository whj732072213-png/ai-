"""组合支付与逆序退款。余额条件只决定该项准入，资金方向须有完整约定。"""
import re

from app.requirement.payment_flow import PaymentRule, payment_text


_BALANCE = r"(?:用户)?账户余额(?:大于|>)(?:0|零)(?:元|分)?且(?:余额)?(?:小于|<)应付金额"
_RULES = {
    "available": re.compile(
        rf"(?:(?:组合支付指余额[与和]渠道支付同时使用,)?组合支付仅(?:当|在){_BALANCE}时可用|"
        rf"组合支付指余额[与和]渠道支付同时使用,仅当{_BALANCE}时可用|仅当{_BALANCE}时,组合支付可用)"
    ),
    "debit": re.compile(
        r"组合支付时(?:余额优先扣减|优先扣减余额),剩余金额由所选渠道支付,"
        r"两笔资金在支付单中分别记录,渠道单仅记录渠道实付部分"
    ),
    "reverse": re.compile(
        r"组合支付(?:的)?退款按支付顺序逆向退回:先退渠道支付部分,渠道部分退完后剩余金额退回余额"
    ),
    "failed": re.compile(
        r"(?:组合支付的?)?渠道支付部分退款失败时,(?:不得|禁止)直接退至余额,"
        r"(?:必须|须)先完成渠道退款或经财务审核后转余额"
    ),
}


def split_payment(raw: str) -> PaymentRule | None:
    if "组合支付" not in raw and "渠道支付部分退款" not in raw:
        return None
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if pattern.fullmatch(text):
            return PaymentRule(kind, ())
    return None
