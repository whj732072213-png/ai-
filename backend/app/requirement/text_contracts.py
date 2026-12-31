"""完整的文本输入、结果与接口约定。结构可核对时仍保留缺失的表格依赖。"""
import re
from typing import NamedTuple

from app.requirement.source_scope import compact


class TextRule(NamedTuple):
    kind: str
    parts: tuple[str, ...]


_FIELD = r"(?:原文字数|摘要字数|模式标识)"
_LANG = r"(?:纯?中文|纯?英文|中英(?:文)?混合)"
_LANGS = rf"({_LANG}(?:[、和与及]{_LANG}){{2}})"
_COMPAT = r"(?:兼容性?(?:层面|方面),)?"
_VALUE = r"[A-Za-z][A-Za-z0-9_]{0,23}"
_TABLE = r"(表[1-9][0-9]{0,3})"
_ENUM = re.compile(
    rf"((?:摘要)?模式)(?:取值为|可取)({_VALUE})[与和、]({_VALUE}),(?:二|两)者互斥,"
    rf"(?:必须且只能|有且只能)选择(?:一种|1种),(?:未传|省略|缺省)时按({_VALUE})处理"
)
_PATTERNS = {
    "flow": re.compile(r"输入为(?:原始文本|原文)[与和及]摘要模式,输出为(?:摘要文本|摘要)[与和及](元信息|元数据)"),
    "metadata": re.compile(
        rf"(元信息|元数据)(?:包含|包括)({_FIELD}(?:[、和与及]{_FIELD}){{1,2}})(?:,用于前端展示与结果校验)?"
    ),
    "facts": re.compile(
        r"(?:生成规则:)?摘要(?:须|应|必须)忠于原文,不得编造原文不存在的信息,不得加入主观评价或延伸观点"
        r"[;,]不得改变原文的立场、数量[和与及]时间(?:等关键事实)?"
    ),
    "language": re.compile(r"摘要(?:的)?语言[与和]原文(?:的)?主(?:要)?语言(?:保持)?一致"),
    "mixed": re.compile(
        rf"{_COMPAT}{_LANGS}(?:三|3)类文本均(?:可|能)(?:正常)?生成摘要,"
        r"(?:且)?摘要的?语言[与和]原文的?主(?:要)?语言(?:保持)?一致"
    ),
    "plain": re.compile(
        rf"{_COMPAT}支持{_LANGS}文本,暂?不支持其他语种[;,]"
        r"摘要(?:结果)?(?:按|以)纯文本返回,不(?:包含|含)富文本标记"
    ),
    "enum": _ENUM,
    "validation": re.compile(
        rf"提交时按{_TABLE}(?:的)?规则逐项校验,任一(?:规则|校验)不通过(?:即|则)终止处理并返回参数错误,"
        r"不进入模型调用(?:环节)?"
    ),
    "count": re.compile(
        r"(?:字数|文本长度)按字符数统计,中(?:文[与和及、])?英文按字符计(?:数)?,空格[与和及、]换行(?:均)?计入字符数"
    ),
    "billing": re.compile(
        r"(?:幂等性方面,)?相同输入[与和及]相同模式多次调用,允许摘要表述存在合理浮动,不要求结果逐字一致"
        r"[;,]同一请求重复提交(?:不应|不得|不能)产生重复计费"
    ),
    "request": re.compile(
        rf"接口(?:采用|使用)(POST|PUT|PATCH)(?:方式)?提交,请求体(?:为|采用)JSON(?:格式)?,字段说明(?:详)?见{_TABLE}"
    ),
    "response": re.compile(
        rf"生成成功时返回业务码(0|[1-9][0-9]{{0,5}}),((?:摘要内容|{_FIELD})(?:[、与和及](?:摘要内容|{_FIELD})){{1,3}})"
        rf"(?:置于|放在)({_VALUE})字段中"
    ),
    "error": re.compile(
        rf"异常场景统一采用“业务码加提示语”的结构返回,错误码与提示语对照见{_TABLE},"
        r"提示语须与表中文案完全一致(?:,便于前端(?:与自动化断言|核对))?"
    ),
    "limits": re.compile(
        r"(?:功能层面,)?合法输入在(?:两|2)种模式下均能返回符合字数[与和及]条数要求的摘要,"
        r"(元信息|元数据)中的字数统计[与和]原文、摘要一致"
    ),
}


def text_claim(raw: str) -> TextRule | None:
    if not re.search(r"摘要|模式|元信息|元数据|模型调用|字符数|请求体|提示语", raw):
        return None
    text = compact(raw)
    for kind, pattern in _PATTERNS.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups()
        if re.search(r"[A-Za-z0-9_]\s+[A-Za-z0-9_]", raw):
            return None
        if kind in ("mixed", "plain"):
            parts = tuple(re.split("[、和与及]", parts[0].replace("纯", "").replace("中英文", "中英")))
            if set(parts) != {"中文", "英文", "中英混合"}:
                return None
        if kind == "enum":
            _, a, b, default = parts
            if a.casefold() == b.casefold() or default not in (a, b):
                return None
        if kind in ("metadata", "response"):
            fields = re.split("[、与和及]", parts[1])
            if len(set(fields)) < len(fields):
                return None
            parts = (parts[0], *parts[2:], *fields)
        return TextRule(kind, parts)
    return None


def text_setting(rule: TextRule) -> tuple[str, tuple] | None:
    if rule.kind == "plain":
        return "支持的摘要语种和返回格式", (*sorted(rule.parts), "纯文本")
    if rule.kind in ("language", "mixed"):
        return "摘要语言", ("原文主语言",)
    if rule.kind == "enum":
        field, a, b, default = rule.parts
        return field+"的取值和默认值", (tuple(sorted((a, b))), default)
    if rule.kind == "response":
        code, container, *_ = rule.parts
        return "生成成功后的业务码与返回层级", (code, container)
    return None
