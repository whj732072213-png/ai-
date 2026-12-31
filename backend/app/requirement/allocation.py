"""优惠分摊各步骤独立取证。只要求已经声明的尾差口径，不补造初分摊算法。"""
import re

from app.requirement.calculation_rules import share_formula
from app.requirement.payment_flow import PaymentRule, payment_text


_TOTAL = r"(?:订单)?总优惠(?:金额)?"
_SUM = r"(?:各)?商品(?:的)?分摊(?:值|金额)(?:之和|合计)"
_REF = r"R-[0-9]{1,4}"
_RULES = {
    "compensation": re.compile(
        r"((?:优惠|折扣|补贴|返利|费用)分摊|订单按(?:月|季度|年)分摊(?:返利|优惠|补贴)),?"
        r"采用按?比例分摊[加和与]尾差补偿(?:的方式)?(?:,具体规则如下)?"
    ),
    "cents": re.compile(
        r"(?:全链路|全流程)金额(?:以分为单位|均按分)存储[与和并]计算,(?:禁止|不得)使用浮点数参与金额运算"
    ),
    "total": re.compile(rf"计算{_TOTAL},记为([A-Z]),单位为分"),
    "remainder": re.compile(
        rf"将各商品(?:的)?分摊(?:值|金额)求和,与([A-Z]|{_TOTAL})的差额记为尾差,"
        r"尾差全部计入(?:订单中)?金额最大的商品;金额相同时计入商品编码最小者"
    ),
    "validate": re.compile(
        rf"分摊完成后(?:校验|核对){_SUM}等于([A-Z]|{_TOTAL}),"
        r"(?:不相等|不一致)时记录告警日志并阻断流程,(?:不得|禁止)继续支付"
    ),
    "minimum": re.compile(r"(?:单个|每个)商品分摊后的金额不得为负数,最低为0分"),
    "excess": re.compile(
        r"(?:若|如果)向下取整导致某商品分摊值超过其金额,则该商品分摊值取其金额,"
        r"超出部分按第([1-9]\d{0,2})条重新分配到其他商品"
    ),
    "item": re.compile(
        r"部分退款时,退款金额按该商品的实付金额计算,即商品原价减去该商品分摊的优惠(?:金额)?"
    ),
    "cost": re.compile(
        r"用户不会因(?:为)?部分退款额外获得优惠补偿,平台也不会重复承担优惠成本"
    ),
    "accept": re.compile(
        rf"应付金额、优惠明细与分摊结果满足({_REF})[与和及]({_REF}),任意订单的分摊和等于{_TOTAL}"
    ),
    "balance": re.compile(
        rf"(?:任意订单的分摊和|{_SUM})(?:必须|须|应)?等于{_TOTAL}"
    ),
}


def allocation(raw: str) -> PaymentRule | None:
    if not any(word in raw for word in ("分摊", "总优惠", "浮点数", "优惠补偿")):
        return None
    if (share := share_formula(raw)) and share.symbol and share.rounding == "向下取整":
        return PaymentRule("initial", (share.symbol,))
    text = payment_text(raw)
    for kind, pattern in _RULES.items():
        if m := pattern.fullmatch(text):
            return PaymentRule(kind, m.groups())
    return None


def allocation_setting(rule: PaymentRule) -> tuple[str, tuple] | None:
    kind, parts = rule
    if kind in ("total", "initial", "remainder", "validate") and len(parts[0]) == 1:
        return "分摊使用的总优惠代号", parts
    if kind == "initial":
        return "初分摊的取整方式", ("向下取整",)
    if kind == "excess":
        return "单件优惠超额后的重新分配条款", parts
    if kind == "accept":
        return "分摊验收引用的规则", tuple(sorted(parts))
    return None
