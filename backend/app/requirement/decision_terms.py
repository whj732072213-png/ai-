"""可按独立明细复算的条件。表达式只作分类副本，原文、单位、正反方向不能丢。"""
from decimal import Decimal
import operator
import re
from typing import NamedTuple

from app.requirement.ambiguity import _OPERATOR_NAMES
from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.source_scope import compact

OPERATORS = {
    **_OPERATOR_NAMES, "未超过": "<=", "未达到": "<", "不足": "<", "达到": ">=", "未满": "<", "不满": "<",
    "满": ">=", "等于": "=", "不等于": "!=", "!=": "!=", "≠": "!=", "<>": "!=", "==": "=", "=": "=",
}
OP = "|".join(map(re.escape, sorted(OPERATORS, key=len, reverse=True)))
_COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
            "=": operator.eq, "!=": operator.ne}
INVERSE = {"<": ">=", ">": "<=", "<=": ">", ">=": "<", "=": "!=", "!=": "="}
SECONDS = {"秒": 1, "分钟": 60, "小时": 3600}
_VALUE = rf"(?:[0-9]{{1,10}}(?:\.[0-9]{{1,4}})?|{SMALL_COUNT}|零)"
_UNIT = r"(?:元|件|笔|张|台|次|人|份|个|条|小时|分钟|秒|天)"
_FIELD = r"[A-Za-z\u4e00-\u9fff]{1,20}?"
_NUMBER = re.compile(rf"({_FIELD})({OP})({_VALUE})({_UNIT})")
_SUFFIX = re.compile(rf"({_FIELD})在?({_VALUE})({_UNIT})(及以上|及以下)")
_EVENT = re.compile(r"(.{0,16}?(?:成功|完成|提交|创建|生效|签收|发货|下单|到账))(?:后)?(?:已)?")
_MEMBER = re.compile(r"(.{1,12}?)(不在|在|未列入|已列入)(白名单|黑名单|名单)(?:中|内)?")
_RECORD = re.compile(r"(.{1,12}?)(不存在|没有|存在|无|有)([\w]{0,12}(?:记录|申请|异常|欠款|权限))")
_IDENTITY = re.compile(r"(.{1,12}?)(不是|不为|是|为)(会员|新用户|老用户|正式员工|试用员工|管理员|首次申请)")
_QUALIFIED = re.compile(r"(.{1,10}?)(不充足|不足|充足|已通过|未通过|已认证|未认证|已实名|未实名)")
_BAD = re.compile(
    r"示例|例如|建议|应当|不得|必须|不|无|非|需|除|仅|若|只|但|如果|当|且|或|是否|尚|可能|考虑|计划|取消|暂|"
    r"下期|仍|对于|除了|并|均|满足|旧|历史上|原来|假设|目前|未来|仅限|根据|优先|可以|未|禁止|测试时|"
    r"假如|大于|小于|高于|低于|超过|等于|满$|达$|到$|须|每当|正在|条件|例外|适用"
)


class Term(NamedTuple):
    field: str
    op: str
    value: Decimal | bool
    unit: str

    def accepts(self, value) -> bool:
        return _COMPARE[self.op](value, self.value)

    @property
    def elapsed(self) -> bool:
        return self.unit in SECONDS and bool(_EVENT.fullmatch(self.field))


def plain(text: str) -> bool:
    return bool(re.fullmatch(_FIELD, text) and not _BAD.search(text))


class IntegerRange(NamedTuple):
    field: str
    low: int
    high: int
    action: str

    @property
    def text_field(self) -> str:
        return self.field[:-2] if self.field.endswith("长度") else ""


# 只在两端是否包含、整数限制、不满足时的动作均有原文时给出阻断结论。
_CLOSED = r"(?:包含|含)(?:首尾|两端|上下限|边界)"
_INTEGER_RANGE = re.compile(
    r"(?:(?:当前|本期)(?:只|仅)?要求)?"
    r"([\u4e00-\u9fff]{0,15}(?:数量|人数|件数|册数|份数|条数|次数|天数|间数|页码|页数|张数|笔数|箱数|台数|本数)"
    r"|(?:用户名|登录名|账户名|账号名|显示名|昵称|标题|别名|商品名称|商品名|备注|摘要|正文|评论内容)长度)"
    r"(?:必须|须|应当)(?:为|是)([0-9]{1,10})(?:到|至)([0-9]{1,10})(?:之间)?的整数"
    rf"(?:,{_CLOSED}|\({_CLOSED}\))[,;]否则(?:禁止|不得|不允许|拒绝)(提交|保存|入库|出库|登记|下单)"
)


def integer_range(raw: str) -> IntegerRange | None:
    if "整数" not in raw or len(raw) > 180 or re.search(r"\d\s+\d|\n[ \t\r]*\n", raw):
        return None
    m = _INTEGER_RANGE.fullmatch(compact(raw))
    if not m or not plain(m[1]) or m[1].startswith(("原有", "原先", "目前", "之前")) or int(m[2]) >= int(m[3]):
        return None
    # 仅短字段生成可直接复制的样本，避免按未经限制的声明大小分配字符串。
    if m[1].endswith("长度") and int(m[3]) > 256:
        return None
    return IntegerRange(m[1], int(m[2]), int(m[3]), m[4])


class HoldingLimit(NamedTuple):
    actor: str
    action: str
    resource: str
    unit: str
    count: int

    @property
    def subject(self) -> str:
        unit = "本" if self.unit == "册" else self.unit
        return f"每位{self.actor}同时{self.action}{self.resource}的上限（{unit}）"


_HOLDING = re.compile(
    r"每(?:个|位|名)(会员|员工|用户|读者|学生|教师)"
    r"(?:(?:最多|至多)(?:可以|可)?同时|同时(?:最多|至多)(?:可以|可)?)"
    rf"(借阅|借用|租用)({SMALL_COUNT})(本|件|台|套|册)(图书|教材|书籍|设备|器材|工具|仪器)"
)


@pure_line
def holding_limit(raw: str) -> HoldingLimit | None:
    if "同时" not in raw or len(raw) > 120 or re.search(r"\d\s+\d", raw):
        return None
    if m := _HOLDING.fullmatch(compact(raw)):
        actor, action, literal, unit, resource = m.groups()
        books = resource in ("图书", "教材", "书籍")
        if books == (unit in ("本", "册")) and (books or action != "借阅"):
            return HoldingLimit(actor, action, resource, unit, int(number(literal)))
    return None


class UploadLimit(NamedTuple):
    field: str
    unit: str
    count: int
    action: str
    overflow: str = "reject_new"


_UPLOAD_HEAD = rf"(?:本期(?:调整|修改|改)为)?(?:单次|每次)(?:最多|至多)上传({SMALL_COUNT})([张个份件])(附件|图片|照片|文件|材料|凭证),"
_UPLOAD_LIMIT = re.compile(
    rf"(?:本期(?:调整|修改|改)为)?(?:单次|每次|一次)(?:最多(?:允许|可|可以)?|至多)(上传|选择|添加)({SMALL_COUNT})([张个份件])(附件|文件|图片|照片|文档|材料|凭证)[,;]"
    rf"(?:(?:\1)?第({SMALL_COUNT})\3\4?时?(?:应|必须|需)?(?:被拒绝|拒绝|禁止上传|不允许上传|不得上传|不得选入)"
    rf"|(?:应|必须|需)?拒绝第({SMALL_COUNT})\3\4?)"
    rf"(?:[,;](?:并且|且|并|同时)?|并且|且|并|同时)(?:应|必须|需)?"
    rf"(?:保留(?:已选(?:择)?的?|之前选择的)?前?({SMALL_COUNT})\3\4?"
    rf"|(?:已选(?:择)?的?前?|前)({SMALL_COUNT})\3\4?(?:保持不变|不变|不能丢失))"
)
_UPLOAD_OVERFLOW = re.compile(_UPLOAD_HEAD +
    r"(?:超过|超出)(?:数量上限|上限)?(?:时|后|则),?"
    r"(?:(?:禁止|不允许|不得)上传|(保留)(?:已选|已选择)的?\3并提示(?:文件|\3)?数量超限)"
)


def upload_limit(raw: str) -> UploadLimit | None:
    if len(raw)>180 or not ("最多" in raw or "至多" in raw) or re.search(r"\d\s+\d|\n\s*\n", raw):
        return None
    text = compact(raw)
    if m := _UPLOAD_OVERFLOW.fullmatch(text):
        n = int(number(m[1]))
        if 1 <= n <= 100:
            return UploadLimit(m[3], m[2], n, "上传", "keep_warn" if m[4] else "block")
        return None
    if not (m := _UPLOAD_LIMIT.fullmatch(text)):
        return None
    n = int(number(m[2]))
    if not 1 <= n <= 100 or n != number(m[7] or m[8]) or n + 1 != number(m[5] or m[6]):
        return None
    return UploadLimit(m[4], m[3], n, m[1])


def quantity(raw: str) -> Term | None:
    if not any(ch.isdigit() for ch in raw) and not re.search(SMALL_COUNT, raw):
        return None
    if m := _NUMBER.fullmatch(raw):
        field, op, literal, unit = m.groups()
        op = OPERATORS[op]
    elif m := _SUFFIX.fullmatch(raw):
        field, literal, unit, direction = m.groups()
        op = ">=" if direction == "及以上" else "<="
    else:
        return None
    if not plain(field):
        return None
    if unit in SECONDS and (anchor := _EVENT.fullmatch(field)):
        field = anchor[1]
    elif field.endswith("已"):
        return None
    value = number(literal)
    if unit != "元" and (value != value.to_integral() or value > 999999):
        return None
    if (unit == "元" and re.search(r"数量|人数|时间|时长|天数|件数", field)
            or unit != "元" and re.search(r"金额|价款|总价|费用", field)):
        return None
    return Term(field, op, value, unit)


def predicate(raw: str) -> Term | None:
    if amount := quantity(raw):
        return amount
    if (m := _MEMBER.fullmatch(raw)) and plain(m[1]):
        return Term(m[1] + "在" + m[3], "=", m[2] in ("在", "已列入"), "")
    if (m := _RECORD.fullmatch(raw)) and plain(m[1]) and plain(m[3]):
        return Term(m[1] + "有" + m[3], "=", m[2] in ("存在", "有"), "")
    if (m := _IDENTITY.fullmatch(raw)) and plain(m[1]):
        return Term(m[1] + "为" + m[3], "=", m[2] in ("是", "为"), "")
    if (m := _QUALIFIED.fullmatch(raw)) and plain(m[1]):
        word = m[2]
        key = "充足" if word in {"不充足", "不足"} else word.replace("未", "已")
        return Term(m[1] + key, "=", key == word, "")
    return None


_LIST = re.compile(rf",?(?:以上|上述)?(?:({SMALL_COUNT})项)?(?:条件)?(同时满足|全部满足|均满足|任一满足|任一项满足)$")
_JOIN = re.compile(r"并且|而且|且|或者|或(?!等于|高于|大于|低于|小于|超过)|、|,")


def terms(raw: str):
    """只接收有唯一逻辑的同层条件。枚举须有量词或明确连接词，混用且/或时不推断优先级。"""
    mode = ""
    expected = None
    if m := _LIST.search(raw):
        mode = "any" if m[2].startswith("任") else "all"
        expected = int(number(m[1])) if m[1] else None
        raw = raw[:m.start()]
    joins = _JOIN.findall(raw)
    for join in joins:
        if join in ("、", ","):
            if not mode:
                return None
            continue
        how = "any" if join.startswith("或") else "all"
        if mode and how != mode:
            return None
        mode = how
    parts = _JOIN.split(raw)
    if (expected is not None and expected != len(parts)) or not 1 <= len(parts) <= 3:
        return None
    result = tuple(predicate(text) for text in parts)
    if not all(result) or len({v.field for v in result}) != len(parts):
        return None
    return mode or "all", result
