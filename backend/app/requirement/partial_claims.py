"""部分退订只组合相邻、有明确指代的约定。价格、收款人、名额与原票分别取证。"""
from decimal import Decimal
import re
from typing import NamedTuple

from app.requirement.service_contracts import count
from app.requirement.source_scope import compact


class Partial(NamedTuple):
    size: int
    take: int
    keep: str = ""
    refund: str = ""
    trigger: str = ""
    room: str = ""
    fee: str = ""
    deduction: Decimal | None = None
    replay: bool = False
    prices: tuple[Decimal, ...] = ()
    person: str = ""
    last: str = ""
    refusal: str = ""
    fixed_position: bool = False
    original_channel: bool = False


_PERSON = r"(?:游客|旅客|乘客|出行人|乘船人)"
_N = r"(?:10|[1-9一两二三四五六七八九十])"
_UNIT = rf"(?:人|[名位]{_PERSON}?)"
_ORDER = r"(?:同一[笔个张]?订单|同单|一单|同行|一[笔张]船票订单|一笔订单)"
_GROUP = re.compile(
    rf"{_ORDER}(?:中|内|里)?(?:共有|包含|包括|共|有|含)?({_N}){_UNIT}(?:同行)?"
    rf"|({_N}){_UNIT}(?:共用|同住)一间(舱房|客房|房间)"
)
_CANCEL = re.compile(
    rf"[,;]?(?:若|如果|当)?(?:只|仅)?(?:为|给)?(?:"
    rf"(?:取消|退订|退掉|退)(?:其中)?({_N})(?:{_UNIT}|张(?:船)?票)(?:的?(?:预订|预定|船票|票))?"
    rf"|(?:其中)?({_N}){_UNIT}(?:办理|申请)?(?:取消预订|退票|退订|取消))"
    r"(?:(?:并|,)?((?:审核|审批)通过))?(?:时|后)?,?则?"
)
_PAIR = re.compile(r"(?:双人|两人|2人)订单,?部分(?:退订|退票|取消)(?:时|后)?,?")
_REST = rf"(?P<who>(?:另外|其余|剩余|其他)(?P<remaining>{_N}){_UNIT}|(?:同行)?另[一1](?:人|[名位]{_PERSON})|第{_N}人|(?:其余|剩余|其他|未退票|未取消|未退订)的?(?:{_PERSON}|人员|人|同行人)|同行人)的?"
_RESOURCE = r"(?P<resource>床位|座位|舱位|铺位|预订|预定|船票|车票)"
_MUST = r"(?:系统)?(?:必须|应当|应|须|需要|需)?"
_KEEP = re.compile(_MUST + r"(?:继续)?保留" + _REST + _RESOURCE)
_RETAIN = re.compile(_REST + _RESOURCE + _MUST + r"(?P<how>保持不变|不变|不受影响|继续保留|保留|仍然?有效|保持有效|继续有效|不得释放|不能释放|不得取消)")
_TARGET = rf"(?:(?:被取消|已取消|退订|退票|取消预订)的?{_PERSON}|该{_PERSON}|该人|退票人|退订人)"
_FARE = re.compile(_MUST + rf"(只|仅|不)(?:退还|退回|返还|退)(?:{_TARGET}|退票({_N})人)的?(?:票款|票价|船票款)")
_RECIPIENT = re.compile(_MUST + rf"(?:只|仅)(?:退款给{_TARGET}|向{_TARGET}退款)|退款(?:只|仅)退给{_TARGET}")
_AMOUNT = r"([1-9]\d{0,7}(?:\.\d{1,2})?|0\.(?:[1-9]\d?|0[1-9]))"
_COST = r"(?:手续费|港务费|服务费|退票费)"
_FIXED = re.compile(rf"(?:退款金额)?{_MUST}(?:扣除每人|每人扣除){_AMOUNT}元({_COST})")
_INCURRED = re.compile(rf"(?:退款金额|退款时){_MUST}扣除已(?:经)?发生的({_COST})")
_REPEAT = re.compile(r"(?:再次|重复)提交同一(?:笔|次)?(?:退订|退票|退款)(?:申请)?(?:时)?,?(?:不得|不能|禁止)重复退款")
_LAST = re.compile(r"(?:但)?(?:若|当)另一人的(?:床位|铺位)随后也被取消,则应释放整间(客房|舱房)")
# 票价明确时不能换成通用的演练值，也不能自行对调指定对象。
_PASSENGERS = re.compile(
    rf"{_ORDER}(?:里|中|内)?(?:有|含|包括)(甲|乙)(?:、|和|与)(甲|乙)(?:两|二|2){_UNIT}"
)
_PRICED = re.compile(rf"(甲|乙)的?(?:票价|票款|票)(?:为|是)?{_AMOUNT}元")
_OTHER_PRICE = re.compile(rf"(甲|乙)的(?:为|是){_AMOUNT}元")
_PERSON_CANCEL = re.compile(
    r"(?:(?:现在)?(?P<reason>甲|乙)(?:不去了|无法出行|不再出行),)?"
    r"(?:只|仅)(?:取消|退订)(?P<target>甲|乙)(?:的?(?:预订|预定|船票|车票))?(?:时|后)?"
)
_ORIGINAL = re.compile(_MUST + r"(?:把|将)?(甲|乙)的?(?:全部)?票款(?:原路|按原渠道)(?:退还|退回|返还)")
_UNTOUCHED = re.compile(rf"(甲|乙)的?{_RESOURCE}{_MUST}(?:保持原样|保持不变|不变|不受影响|不得释放|仍有效)")


def _priced_party(text: str) -> Partial | None:
    """按人关联两张票，不按出现顺序分配。每个指代都须与取消、退款和保留一致。"""
    parts = re.split(r"[,;。]", text)
    if len(parts) not in (6, 7):
        return None
    group = _PASSENGERS.fullmatch(parts[0])
    first = _PRICED.fullmatch(parts[1])
    second = _PRICED.fullmatch(parts[2]) or _OTHER_PRICE.fullmatch(parts[2])
    cancel = _PERSON_CANCEL.fullmatch(",".join(parts[3:-2]))
    refund = _ORIGINAL.fullmatch(parts[-2])
    keep = _UNTOUCHED.fullmatch(parts[-1])
    if not all((group, first, second, cancel, refund, keep)):
        return None
    target = cancel["target"]
    if (group[1] == group[2] or first[1] == second[1] or target != refund[1] or target == keep[1]
            or cancel["reason"] and cancel["reason"] != target):
        return None
    prices = {claim[1]: Decimal(claim[2]) for claim in (first, second)}
    return Partial(2, 1, keep["resource"], "fare", prices=(prices["甲"], prices["乙"]),
                   person=target, original_channel=True)


_NAMED = re.compile(
    rf"{_ORDER}(?:有|含)?(?:两|二|2){_UNIT},甲的?票价(?:为)?{_AMOUNT}元,乙的?票价(?:为)?{_AMOUNT}元[。;]"
    rf"(?:只|仅)(?:取消|退订)(甲|乙)(?:时|后)?,退还\3的全部票款,(甲|乙)的{_RESOURCE}不得释放"
)
_REVIEW = re.compile(
    rf"{_ORDER}(?:包括|有|含)(甲|乙)、(甲|乙)(?:两|二|2){_UNIT}[。;]"
    rf"(?:退订|取消)(甲|乙),((?:审核|审批)通过)后(?:只|仅)释放\3的(床位|铺位|座位)[;。]"
    rf"\3的退款被拒绝时,不改变(甲|乙)的(入住资格|乘船资格|出行资格)"
)
_RELEASE = re.compile(
    r"(?:审批|审核)通过(?:后|时),?(?:系统)?自动(?:流转)?执行(?:对应的?)?(退款/退票单|退款单|退票单)"
    r"(?:并|,并?|且)同步释放(?:该|本)订单所?占用的库存池名额"
)


def release_form(text: str) -> str:
    if "库存池" in text and (m := _RELEASE.fullmatch(compact(text))):
        return m[1]
    return ""


def _begin(value: str):
    if pair := _PAIR.match(value):
        return Partial(2, 1), pair.end()
    if (group := _GROUP.match(value)) and (cancel := _CANCEL.match(value, group.end())):
        size, take = count(group[1] or group[2]), count(cancel[1] or cancel[2])
        if "申请" in cancel[0] and not cancel[3]:
            return None
        if 1 <= take < size <= 10:
            return Partial(size, take, trigger=cancel[3] or "", room=group[3] or ""), cancel.end()
    return None


def _extend(rule: Partial, part: str) -> Partial | None:
    if not rule.keep and (m := _KEEP.fullmatch(part) or _RETAIN.fullmatch(part)):
        who = m["who"]
        if m["remaining"]:
            if rule.size - rule.take != count(m["remaining"]):
                return None
        elif "另" in who and rule.size - rule.take != 1:
            return None
        if who.startswith("第") and (rule.take + 1 != rule.size or count(who[1:-1]) != rule.size):
            return None
        if m.re is _RETAIN and "释放" in m["how"] and m["resource"] in ("预订", "预定", "船票", "车票"):
            return None
        return rule._replace(keep=m["resource"], fixed_position=who.startswith("第"))
    if rule.keep and re.search(r"(?:给|向|退|退还|退回)该(?:人|乘客|旅客|游客)", part):
        # “保留另一人的床位，退款给该人”紧挨另一个主体，不猜测代词。
        return None
    if not rule.refund and (m := _FARE.fullmatch(part)):
        if (count(m[2]) if m[2] else 1) == rule.take:
            return rule._replace(refund="none" if m[1] == "不" else "fare")
    elif not rule.refund and rule.take == 1 and _RECIPIENT.fullmatch(part):
        return rule._replace(refund="recipient")
    elif rule.refund == "fare" and not rule.fee:
        if m := _FIXED.fullmatch(part):
            return rule._replace(fee=m[2], deduction=Decimal(m[1]))
        if rule.take == 1 and (m := _INCURRED.fullmatch(part)):
            return rule._replace(fee=m[1])
    if not rule.replay and _REPEAT.fullmatch(part):
        return rule._replace(replay=True)
    if rule.keep in ("床位", "铺位") and rule.size == 2 and not rule.last and (m := _LAST.fullmatch(part)):
        if rule.keep in part:
            return rule._replace(last=m[1])
    return None


def partial_claim(text: str) -> Partial | None:
    if len(text) > 480 or not ("退" in text or "取消" in text):
        return None
    if re.search(r"\d\s+\d|\n[ \r\t]*\n", text):
        return None
    value = compact(text)
    if "原路" in value or "原渠道" in value:
        return _priced_party(value)
    if m := _REVIEW.fullmatch(value):
        if m[1] != m[2] and m[3] != m[6]:
            return Partial(2, 1, m[5], trigger=m[4], person=m[3], refusal=m[7])
        return None
    if m := _NAMED.fullmatch(value):
        if m[3] != m[4]:
            return Partial(2, 1, m["resource"], "fare", prices=(Decimal(m[1]), Decimal(m[2])), person=m[3])
        return None
    if not (head := _begin(value)):
        return None
    rule, end = head
    body, separator, last = value[end:].rpartition("。")
    if not separator or not _LAST.fullmatch(last):
        body, last = value[end:], ""
    for part in re.split(r"[,;。](?:并且|并|且|同时)?|并且|并|且|同时", body):
        if not (rule := _extend(rule, part)):
            return None
    if last:
        return _extend(rule, last)
    return rule if rule.keep or rule.refund else None


def completes_partial(first: str, tail: str) -> bool:
    """相邻互补，不能从空白段落、标题、其他单据借条件。"""
    return bool(("退" in first or "取消" in first or "票价" in first or "订单" in first) and partial_claim(first + "。" + tail))


def uncertain_price(first: str, tail: str) -> bool:
    """有附加限制但不能确认算法时，前半句不能独立推导原价退费。"""
    if not re.search("扣|折|费|退|适用|%|％", tail):
        return False
    rule = partial_claim(first)
    return bool(rule and rule.refund == "fare" and re.match(
        rf"^(?:(?:另|还|直接|每人|每张票|单人|每票)?(?:需|应|须|需再|还需)?扣|{_COST}|"
        r"(?:退款|票款|应退|实退|退票|只退|仅退|不退|实际退款).{0,28}(?:扣|减|费|折|%|成|一半|不含|为准|不退|比例|按|最多|上限)|"
        r"不退票款|仅.{1,16}支持(?:该|上述|以上)退订)", compact(tail)
    ))


def partial_setting(rule: Partial):
    if rule.refund in ("fare", "none") and not rule.person:
        return (f"{rule.size}人退{rule.take}人{rule.trigger}的票款处理", (rule.refund, rule.fee, rule.deduction))
    return None
