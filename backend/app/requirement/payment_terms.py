"""仅从带明确下单身份和支付方式的完整陈述判断首款。"""
import re
from typing import NamedTuple

PAYMENT = re.compile(r"([BC]端|企业用户|个人用户)(?:订单|用户)?(?:下单时)?(?:需|须|必须)?(先)?(?:支付|付)(全款|定金)")
CREATE = re.compile(r"(?:用户)?下单后[，,](?:系统)?生成订单[，,]")


class Payment(NamedTuple):
    quote: str
    actor: str
    first: bool
    mode: str


def payments(text: str) -> list[Payment]:
    create = CREATE.match(text)
    parts = re.split("[、，,]", text[create.end():] if create else text)
    result = []
    for part in parts:
        match = PAYMENT.fullmatch(re.sub(r"\s+", "", part))
        if not match:
            return []
        result.append(Payment(part.strip(), match[1], bool(match[2]), match[3]))
    return result


def first_payment_conflicts(rows):
    evidence = {}
    for row in rows:
        for part in re.split("[；;]", row.description):
            claims = payments(part.strip())
            if not claims:
                # 不能把前面未能解析的业务范围丢掉，再当作无条件支付。
                break
            for _, actor, first, mode in claims:
                if (mode == "定金") == first:
                    evidence.setdefault(actor, {}).setdefault(mode, set()).add(row.id)
    for actor, rules in evidence.items():
        if len(rules) > 1:
            yield {"question": f"{actor}下单时应支付全款还是先付定金？请核对适用条件。",
                   "requirement_ids": sorted(set.union(*rules.values()))}
