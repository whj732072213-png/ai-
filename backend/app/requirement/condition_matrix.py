"""把金额、计数、枚举、库存分支还原为可求值条件。不能补齐的分支留空。"""
import re
from decimal import Decimal
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.decision_terms import INVERSE, OP, OPERATORS, Term
from app.requirement.source_scope import compact
from app.requirement.scoped_counts import CountRule, Monthly, Uploads, associated_count, counted_rule


class Fee(NamedTuple):
    term: Term
    name: str
    priced: bool
    once: bool


class Route(NamedTuple):
    term: Term
    state: str
    exempt: str
    action: str
    protected: bool


class Stock(NamedTuple):
    field: str
    quantity: int
    actions: tuple[tuple[str, bool], ...]


_AMOUNT = r"(?:实付金额|实付总额|订单金额|商品金额|应付金额|交易金额|消费金额|支付金额|结算金额|退款金额)"
_CHARGE = r"(?:服务费|运费|手续费|配送费|包装费|管理费|操作费|附加费)"
_PRICE = rf"({OP})(\d{{1,8}}(?:\.\d{{1,2}})?)元(?:时)?"
_FREE = re.compile(rf"({_AMOUNT}){_PRICE},?(?:免收?|不收取?)({_CHARGE})")
_PAY = re.compile(rf"({_AMOUNT})?{_PRICE},?(?:才|即|则|应|需要|需)?(?:收取?|计收)({_CHARGE}|费)([,;]每(?:单|笔订单)(?:仅|只)(?:收取?|计收)(?:一|1)次)?")
_TRIGGER = r"(?:转(?:入|交)?人工(?:审核|审批|处理|复核)?|生成工单|进入复核队列)"
_IDENTIFIER = r"[A-Za-z][A-Za-z_0-9]{0,30}"
_COUNTER = rf"(?:{_IDENTIFIER}|重试次数|失败次数|调用次数|请求次数)"
_CODE = rf"(?:{_IDENTIFIER}|状态|订单状态|支付状态)"
_ENUM = r"(?:[A-Z][A-Z0-9_]{0,23}|已支付|已完成|已取消|成功|失败)"
_CONDITION = re.compile(
    rf"(?:当|若|如果)?({_COUNTER})({OP})(\d{{1,6}})(?:次)?(?:并且|且|&&|AND)"
    rf"({_CODE})(?:!=|<>|≠|不为|不等于)({_ENUM})(?:时|则)?,?({_TRIGGER})"
)
_EXEMPT = re.compile(rf"({_CODE})(?:==|=|为|等于)({_ENUM})(?:时)?,?(?:不得|禁止|不允许|不能)({_TRIGGER})")
_ON_STOCK = re.compile(r"(库存|可售库存|剩余库存|可用库存|余票|剩余名额)(?:为|等于|==?)(\d{1,7})(?:件|张|个)?时,?(.+)")
_OP = re.compile(r"(允许|可以|可|禁止|不允许|不能|不可|不得)(订阅到货通知|预约到货提醒|订阅补货提醒|加入购物车|下单|购买|预订|预约|报名)")
_RANGE = ("<=", ">=", "<", ">")


def _fee(first, second):
    field, op, limit, name = first.groups()
    operator = OPERATORS[op]
    if operator not in _RANGE:
        return None
    price = Decimal(limit)
    if not second:
        return Fee(Term(field, operator, price, "元"), name, False, False)
    if not (charge := _PAY.fullmatch(second)):
        return None
    subject, rule, number, fee, once = charge.groups()
    if (subject not in (None, field) or fee not in ("费", name)
            or price != Decimal(number) or INVERSE[operator] != OPERATORS[rule]):
        return None
    return Fee(Term(field, operator, price, "元"), name, True, bool(once))


@pure_line
def condition_matrix(raw: str) -> Fee | Route | Stock | CountRule | None:
    if len(raw) > 240 or re.search(r"\n\s*\n|\d\s+\d", raw):
        return None
    text = compact(raw)
    first, *rest = re.split("[。;]", text, maxsplit=1)
    second = rest[0] if rest else ""
    if exempt := _FREE.fullmatch(first):
        return _fee(exempt, second)
    if rule := _CONDITION.fullmatch(first):
        counter, op, threshold, field, value, action = rule.groups()
        if field.casefold() == counter.casefold() or OPERATORS[op] not in _RANGE:
            return None
        if second and not ((denial := _EXEMPT.fullmatch(second)) and denial.groups() == (field, value, action)):
            return None
        return Route(Term(counter, OPERATORS[op], Decimal(threshold), "次"), field, value, action, bool(second))
    if stock := _ON_STOCK.fullmatch(text):
        field, number, effects = stock.groups()
        actions = {}
        for item in re.split("[,;、]", effects):
            if not (action := _OP.fullmatch(item)) or action[2] in actions:
                return None
            actions[action[2]] = action[1] in ("允许", "可以", "可")
        if actions:
            return Stock(field, int(number), tuple(actions.items()))
    return counted_rule(text)


def pair_status(left: str, right: str) -> str | None:
    """只把同一费用或相同字段的相邻分支放在一起。条件不闭合时不跳过限定句。"""
    if len(left)+len(right)<=240 and associated_count(compact(left),compact(right)):
        return "paired" if condition_matrix(left + "。" + right) else "uncertain"
    first = condition_matrix(left)
    if isinstance(first, Fee) and not first.priced:
        if not _PAY.fullmatch(compact(right)):
            return None
    elif isinstance(first, Route) and not first.protected:
        if not _EXEMPT.fullmatch(compact(right)):
            return None
    else:
        return None
    return "paired" if condition_matrix(left + "。" + right) else "uncertain"


def matrix_dimensions(item):
    if isinstance(item, Monthly):
        yield f"每{item.actor}每月{item.action}{item.item}的上限", (item.limit, item.unit)
    elif isinstance(item, Uploads):
        for role, limit in item.limits:
            yield f"{role}上传{item.item}的上限", (limit, item.unit)
    elif isinstance(item, Stock):
        for action, permitted in item.actions:
            yield f"{item.field}为{item.quantity}时{action}", (permitted,)
    elif isinstance(item, Route):
        yield f"{item.term.field}与{item.state}触发{item.action}的条件", (item.term.op, item.term.value, item.exempt)
    elif isinstance(item, Fee):
        yield f"按{item.term.field}免{item.name}的条件", (item.term.op, item.term.value)
