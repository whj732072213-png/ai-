"""只识别完整的可观察声明。在分类副本上归一标点和空白，引用始终使用调用方原文。"""
import re
from datetime import date
from decimal import Decimal
from typing import NamedTuple

from app.requirement.ambiguity import _OPERATOR_NAMES
from app.requirement.source_scope import compact

OVERVIEW = re.compile(r"^本(?:章|节|文档)(?:汇总|列举|概述|介绍).{0,60}(?:供.{1,40}引用|便于.{1,30}查阅)$")
_CLOCK = re.compile(r"(?:当日|当天|次日|每日|每天|\d{1,2}日|截止(?:时刻|时间)为)(\d{1,2}):(\d{2})(?![:\d])")
_DATE = re.compile(r"(?<!\d)(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日")
_NEGATIVE_INPUT = re.compile(
    r"(?:输入|填入|录入|选择|提交)(?:当日|当天|日期|时间|日期为|时间为)?"
    r"(?:\d{1,2}:\d{2}|(?:\d{4}年)?\d{1,2}月\d{1,2}日)(?:时|后)?,?(?:系统)?(?:应当|应|必须|须)?"
    r"(?:拒绝|禁止|不允许|不可|不能|报错|提示.{0,8}(?:无效|有误|非法|错误))"
)
_RESTRICTED = re.compile(r"不|无须|无需|禁止|并非|没|无权|可能|计划|示例|举例|例如|建议|假设|除非|示范|拟定|旧版|是否")
_STATUS = re.compile(
    r"(?P<trigger>[\w]{2,40}(?:后|时)),?(?:系统)?(?:将|把)?(?P<subject>[\w]{0,12}?)状态"
    r"(?:自动)?(?:变为|置为|设为|转为|更新为)(?P<state>[\w]{1,18})(?:,(?P<rest>.+))?"
)
_NOTICE = re.compile(r"(?:并)?(?:于|在)(当日|当天|次日)(\d{1,2}:\d{2})向([\w]{1,12}?)(推送|发送)([\w]{1,20})")
_NOTE = re.compile(r"(?:并)?在([\w]{1,12})中标记为[“「\"]([^”」\"]{1,32})[”」\"],供([\w]{1,12})复核")
_PENDING = re.compile(r"([\w]{1,20}(?:后|时))进入([\w]{2,10})状态,(.+)")
_DUE = re.compile(r"([\w]{1,18}?)(可)?在(每月)?([1-9]|[12]\d|3[01])日前([\w]{2,20})")
_CARRY = re.compile(
    r"(?:当年|本年)(?:未使用的|剩余的?)([\w]{1,12})可结转至次年,结转上限为([1-9]\d{0,6})"
    r"(天|张|分|件|份|次|小时|个),超出部分在(\d{1,2})月(\d{1,2})日(\d{1,2}:\d{2})自动失效并生成失效记录"
)
_CLAMP = re.compile(
    r"([\w]{1,15}?)(?:低于|小于)(?:当地|本地)?下限时按下限(?:执行|计算),"
    r"(?:高于|大于)上限时按上限(?:执行|计算),上下限(?:在参数中)?按([\w]{1,10}?)分别配置"
)
_RECHECK = re.compile(
    r"([\w]{1,20}审批通过后)重新执行(当日|当天|本次)([\w]{2,16}),"
    r"原([\w]{1,12}记录)被冲销,\4保留历史痕迹"
)
PAIR = re.compile(
    r"(\w{1,10})变更(\w{1,20}),(\w{1,10})变更(\w{1,20}),"
    r"两者(?:可|可以)同时发起(?:也可|也可以|也能)分别发起"
)
LOOKUP = re.compile(
    r"查询(?:某一天|指定日期|指定日)的(\w{1,15})时,(?:取|返回|读取)该日期落在生效区间内的版本"
)
_LIMIT = re.compile(
    r"([^\W\d_]{1,24}?)(" + "|".join(map(re.escape, sorted(_OPERATOR_NAMES, key=len, reverse=True))) + r")"
    r"(报销|购买|领取|申请|提交|上传|导出|下载|使用|添加|选择|持有|分配|预订)?"
    r"(\d{1,12}(?:\.\d{1,4})?)(元|件|张|份|人|个|次|间|条|笔|套|台|项|本|枚)"
)


def invalid_calendar(raw: str) -> bool:
    # 无效值本身可以是待测输入。只排除已写明拒绝结果的那一段，继续核对真实业务日期。
    text = _NEGATIVE_INPUT.sub("", compact(raw))
    for h, m in _CLOCK.findall(text):
        if int(m) > 59 or int(h) > 24 or (int(h) == 24 and int(m)):
            return True
    for year, month, day in _DATE.findall(text):
        try:
            date(int(year or 2000), int(month), int(day))  # 无年份时保留闰日。
        except ValueError:
            return True
    return False


class Limit(NamedTuple):
    subject: str
    op: str
    value: Decimal
    unit: str


def limit(raw: str) -> Limit | None:
    m = _LIMIT.fullmatch(compact(raw))
    if not m or _RESTRICTED.search(m[1]) or re.search(r"仅在|如果|若|未(?!成年)|(?:至少|最多|至多|最少)$", m[1]):
        return None
    value = Decimal(m[4])
    if m[5] != "元" and value != value.to_integral_value():
        return None
    return Limit(m[1] + (m[3] or ""), _OPERATOR_NAMES[m[2]], value, m[5])


class Transition(NamedTuple):
    trigger: str
    subject: str
    state: str
    delivery: tuple[str, ...] = ()
    note: tuple[str, ...] = ()


def transition(text: str) -> Transition | None:
    m = _STATUS.fullmatch(text)
    if (not m or _RESTRICTED.search(m["trigger"] + m["subject"])
            or re.search(r"或|且|并|除外|否则|然后|同时|但是|之后|随后", m["state"])):
        return None
    rest = m["rest"] or ""
    notice, note = _NOTICE.fullmatch(rest), _NOTE.fullmatch(rest)
    if rest and not (notice or note):
        return None
    return Transition(m["trigger"], m["subject"], m["state"], notice.groups() if notice else (), note.groups() if note else ())


def deadlines(text: str):
    state = _PENDING.fullmatch(text)
    if not state or _RESTRICTED.search(text):
        return None
    actors = [_DUE.fullmatch(part) for part in state[3].split(",")]
    if not all(actors) or not actors[0][3] or not all(1 < int(m[4]) <= 28 for m in actors):
        return None
    return state[1], state[2], [m.groups() for m in actors]


def carry(text: str):
    return _CARRY.fullmatch(text)


def clamp(text: str):
    m = _CLAMP.fullmatch(text)
    if m and not re.search(r"不$|不得|应当|(?:如果|假设|仅在|禁止|不得|不允许|可能|建议|旧版|目前|示例)", m[1]):
        return m
    return None


def recheck(text: str):
    return _RECHECK.fullmatch(text)


def explicit_result(raw: str) -> bool:
    text = compact(raw)
    return bool(transition(text) or clamp(text) or recheck(text) or limit(text)
                or PAIR.fullmatch(text) or LOOKUP.fullmatch(text))
