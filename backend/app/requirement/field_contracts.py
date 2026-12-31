"""从列表中的完整字段定义抽取长度、唯一性和父子条件。仅归一化用于匹配的副本。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.source_scope import compact, scoped_lines


class FieldRule(NamedTuple):
    kind: str
    field: str
    parts: tuple = ()


_BULLET = re.compile(r"^(?:[-*•]\s+|\d{1,3}[.、)）]\s+|[（(]\d{1,3}[)）]\s*)")
_BOLD = re.compile(r"\*\*([^\n*]{1,100})\*\*")
_NAME = r"(?:[\u4e00-\u9fff]{0,5}(?:名称|标题|简介|昵称|说明|描述|摘要|备注|正文|内容|姓名|编号|别名|标签|简称)|用户名|登录名|显示名)"
_LIMIT = r"([1-9]\d{0,4})"
_RANGE = re.compile(
    rf"({_NAME})必填(?:[,、且]?(?:长度(?:为)?|且)){_LIMIT}(?:–|—|-|~|至|到){_LIMIT}(?:个)?字符"
    rf"(?:;({_NAME})必填)?(?:,同一父(栏目|分类|目录|部门|节点)下名称不得重复)?"
)
_MAX = re.compile(rf"({_NAME})(?:最多|不超过){_LIMIT}(?:个)?(字|字符)")
_MAIL = re.compile(r"(邮箱|电子邮箱)必填且(?:必须)?符合邮箱格式,(同一邮箱只能建档一次|且?全局唯一|同一邮箱不得重复)")
_TREE = r"(栏目|分类|目录|部门|节点)"
_DEPTH = re.compile(rf"{_TREE}(?:\([a-z_]+\))?包含:?名称、父\1\(可空,最多支持({SMALL_COUNT})级(?:层级)?\)")
_CYCLE = re.compile(rf"(?:不能|禁止)把(?:某个)?{_TREE}自身或(?:它的|其)后代\1设置为自己的父\1(?:\(防止循环引用\))?")
_NO_CYCLE = re.compile(rf"{_TREE}不得形成循环引用")
_FIELDS = re.compile(r"([\u4e00-\u9fff]{2,10})(?:\([a-z_]+\))?(?:包含|包括):([\w]{2,10}(?:、[\w]{2,10}){1,11})")
_QUALIFIED = re.compile(
    r"仅|建议|未|若|旧|不|当|时|待定|示例|例外|无需|禁止|范围|限制|必须|必填|可以|允许|可能|是否|含有|排除|除外|按照|"
    r"临时|假设|外部|以下|需要|支持|可选|除非|本期|尚|只|如|暂|为必|忽略|默认|下次|拟|下期|备注为"
)


@pure_line
def listed_text(raw: str) -> str:
    if len(raw) > 500 or "\n" in raw.strip() or re.search(r"\d\s+\d", raw):
        return ""
    return compact(_BOLD.sub(r"\1", _BULLET.sub("", raw.strip())))


@pure_line
def field_contract(raw: str) -> FieldRule | None:
    if not any(word in raw for word in ("必填", "字", "包含", "包括", "循环", "后代")):
        return None
    text = listed_text(raw)
    if m := _MAIL.fullmatch(text):
        return FieldRule("mail", m[1], ("全局" if "全局" in m[2] else "建档",))
    if m := _RANGE.fullmatch(text):
        if (int(m[2]) > int(m[3]) or m[1] == m[4] or _QUALIFIED.search(m[1] + (m[4] or ""))
                or m[5] and m[1] != m[5] + "名称"):
            return None
        return FieldRule("range", m[1], (int(m[2]), int(m[3]), "字符", m[4], m[5]))
    if (m := _MAX.fullmatch(text)) and not _QUALIFIED.search(m[1]):
        return FieldRule("range", m[1], (None, int(m[2]), m[3], None, None))
    if (m := _DEPTH.fullmatch(text)) and 2 <= number(m[2]) <= 20:
        return FieldRule("hierarchy", m[1], (int(number(m[2])),))
    if m := _CYCLE.fullmatch(text) or _NO_CYCLE.fullmatch(text):
        return FieldRule("cycle", m[1])
    if (m := _FIELDS.fullmatch(text)) and not _QUALIFIED.search(text.replace("时间","日期")):
        names = tuple(m[2].split("、"))
        if len(set(names)) == len(names) and not re.search(r"规则|流程|约束|功能|需求|条件|步骤|范围|方式|场景|校验", m[1]):
            return FieldRule("schema", m[1], names)
    return None


def field_dimensions(rule):
    if rule.kind == "range":
        lo, hi, unit, *_ = rule.parts
        if lo:
            yield rule.field+"的最小长度", (lo, unit)
        yield rule.field+"的最大长度", (hi, unit)
    elif rule.kind == "hierarchy":
        yield rule.field+"的最大层级", rule.parts


def recap_line(raw, source, contract, parse):
    """汇总与正文的对象和条件完全相同时只做一致性检查。不跨示例、待定或范围外内容复用。"""
    if not source or "汇总" not in source or source.count(raw) != 1:
        return None
    position = source.index(raw)
    first = None
    recap = False
    for kind, line, offset in scoped_lines(source):
        if offset >= position:
            return first if recap and offset == position else None
        if line.startswith("#"):
            recap = "汇总" in line
        elif (not recap and kind in (None, "rules") and line.rstrip("。") != raw and parse(line) == contract):
            first = source.count("\n", 0, offset) + 1
    return None
