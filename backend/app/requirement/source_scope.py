"""原文的小标题和续行。评审和引用复核使用同一份字符位置，不改写原文。"""
import re
from collections.abc import Iterator
from unicodedata import normalize

from app.requirement.analysis_reuse import pure_line


@pure_line
def compact(raw: str) -> str:
    """仅供声明比对，不能替代原文取证。"""
    return re.sub(r"\s+", "", normalize("NFKC", raw)).removesuffix("。")


EXAMPLES = ("示例", "使用示例", "举例", "仅举例", "例如", "反例", "错误示范", "样例", "例子", "示范")
QUOTED = re.compile(r'“[^”\n]*”|「[^」\n]*」|‘[^’\n]*’|"[^"\n]*"|『[^』\n]*』')


def mask_quotes(text: str) -> str:
    return QUOTED.sub(lambda m: "◇" * len(m[0]), text)


_HEADINGS = {
    "context": ("需求背景", "业务背景", "背景", "现状", "当前情况", "当前问题", "原规则", "旧版", "现行流程", "示例说明",
                "旧规则", "原版要求", "旧版规则", "历史版本", "旧版要求", "旧版需求", "已废弃规则", "废弃规则", "以下是示例",
                "以下仅为示例", "以下为示例", "以下是反例", *EXAMPLES),
    "excluded": ("暂不实现", "暂不支持", "暂不做", "不在范围内", "排除范围", "范围外", "非目标",
                 "范围外需求", "不纳入验收", "非本期需求", "本期排除项",
                 *(f"{scope}{phrase}" for scope in ("本次", "本期")
                   for phrase in ("不做", "暂不做", "不包含", "不涉及", "暂不实现", "不包括")),
                 *(f"不在{scope}范围{tail}" for scope in ("本次", "本期") for tail in ("", "内"))),
    "unclear": ("待讨论", "待确认", "待澄清", "待评审", "待定事项", "疑问", "下期计划", "后续计划"),
    "rules": ("目标", "本期", "本次", "本期改动", "需求目标", "本次需求", "需求描述", "需求说明", "本期需求", "改动", "新规则", "验收条件",
              "本期要求", "本次要求", "本期验收要求", "本次验收要求"),
}
_SECTIONS = {title: key for key, titles in _HEADINGS.items() for title in titles}
# 只匹配完整的范围标题。不能把“不在本期范围内的用户不得下单”拆成一个标题和一条放宽后的规则。
_RELEASE = r"(?:本期|本次|此次|本版本|当前版本|这一期)(?:迭代|版本|发布)?"
_LIST = r"(?:以下|下列|如下)(?:各项|各)?(?:功能|能力|需求|特性|事项|内容|范围|模块|条目|场景|项目|变更|改动|调整)?"
NEXT_VERSION = r"(?:下一?个?版本|下一版|后续版本)"
_NEXT_RELEASE = rf"(?:下一?期|{NEXT_VERSION})"
# 明确推迟的清单会约束标题后的整段。含有“下期”的业务条件或本期验收说明不能套用。
_DEFERRED_HEADING = (
    rf"(?:{_NEXT_RELEASE}才|仅在{_NEXT_RELEASE})(?:开放|支持|实现|交付|上线|启用)"
    r"的(?:功能|能力|需求|特性|事项|模块|场景)(?:如下)?"
)
_OUTSIDE = (
    rf"{_LIST}\s*(?:均|都|暂时?)?(?:不在|不属于|不纳入|不计入|不列入|不包含在)\s*{_RELEASE}"
    r"(?:的)?(?:验收|交付|实现|测试|开发)?范围(?:之?内)?"
    rf"|(?:暂时?)?(?:不纳入|不计入|不列入){_RELEASE}的?(?:验收|交付|测试)"
    rf"|{_RELEASE}\s*(?:明确|暂时?|均)?(?:排除|不含|不做|不包含|不包括|不涉及|不纳入|不实现|不支持)"
    rf"\s*{_LIST}"
    rf"|{_DEFERRED_HEADING}"
)
_LABEL = "|".join(sorted(_SECTIONS, key=len, reverse=True)) + "|" + _OUTSIDE
_HEADING = re.compile(rf"^(?:\*\*)?【?({_LABEL})\s*(?:(?<=示例)。|(?<=反例)。|】[：:]?|(?:\*\*)?[：:]|(?=\*\*$)|$)(?:\*\*)?\s*(.*)$")
_INLINE_HEADING = re.compile(rf"(?<=[。！？!?])\s*({_LABEL})\s*[：:]\s*")
_ORDINAL = re.compile(r"^(?P<md>#{1,6}\s*)?(?P<num>\d{1,4}(?:\.\d{1,4}){0,6}(?:[、.)）]\s*|\s+)|[一二三四五六七八九十]+、)?")
_LIST_MARK = re.compile(r"^(?:[-*•·▪]\s*|[（(]\d+[)）]\s*)")
_CONTINUATION = re.compile(
    r"^(?:(?:若|如果|仅当|仅在|只有|除非|针对|对于)[^。！？?；;\n]{1,120}|当.{1,100}时|在.{1,100}情况下)[，,：:]$"
)
SCOPE_QUESTION = re.compile(r"^(?:但|其中)?(?:是否对.{1,32}(?:也|同样)?适用|.{0,30}是否(?:也|同样)?(?:适用|例外|除外))\s*[?？]?$")
SCOPE_LIMIT = re.compile(
    r"(?:(?:但|(?:以上|上述|前述)(?:规则|要求|条款)?|该(?:规则|要求|条款))"
    r"(?:仅限|只限|限于|仅对|只对|仅适用|不适用|适用于)[\w·、（）() ]{1,64}|"
    r"(?:仅限|只限|仅适用于|只适用于|不适用于)(?![\w·、 ]{0,32}(?:可|须|应|允许|禁止|导出|修改|提交|审批|删除|生效))"
    r"[\w·、 ]{0,36}(?:会员|用户|账户|企业|订单|员工|商户|客户|管理员)|"
    r"以(?:后续|下期|另行)(?:通知|公告|要求|说明)为准)[。！!？?]?"
)
CONSEQUENCE = re.compile(r"^任一(?:校验|条件)(?:不通过|不满足|失败)")


def mask_status(text: str) -> str:
    """仅在分类副本区分流程状态和未决问题，不改原文及其长度。"""
    return re.sub(r"(进入|转为|设为|状态为)待确认(?=状态)", r"\1待核对", text)


def continued(text: str) -> bool:
    return bool(_CONTINUATION.fullmatch(text.strip()))


def _inline_sections(kind: str | None, line: str, offset: int) -> Iterator[tuple[str | None, str, int]]:
    """同一行的下一句可另带标题。引号内和已被排除的段落不能由此重新开放。"""
    if kind not in (None, "rules") or ("：" not in line and ":" not in line):
        yield kind, line, offset
        return
    cursor = 0
    for heading in _INLINE_HEADING.finditer(mask_quotes(line)):
        yield kind, line[cursor:heading.start()], offset + cursor
        kind = _SECTIONS.get(heading[1], "excluded")
        cursor = heading.end()
    if cursor < len(line):
        yield kind, line[cursor:], offset + cursor


def inside_quoted_text(raw: str, start: int, end: int) -> bool:
    """只过滤被引号包住的子串，完整要求仍可包含带引号的原样文案。"""
    if not start or end == len(raw) or raw[start - 1] not in "。！？!?，,、：:（(「“『‘\" \t":
        return False
    left = raw.rfind("\n", 0, start) + 1
    right = raw.find("\n", end)
    return any(m.start() < start and end < m.end()
               for m in QUOTED.finditer(raw, left, len(raw) if right < 0 else right))


_PASTED_BREAK = re.compile(r"(?<=[。！？：:])[ \t]*(?:(?:\\r)?\\n[ \t]*)+(?=[\u4e00-\u9fff#【])")


@pure_line
def paragraph_layout(text: str) -> str:
    """判读中文段落间的可见换行。逐字符保留位置，原文、引文及面向用户的物理行号均不改写。"""
    if "\\n" not in text:
        return text
    result = []
    fence = ""
    for raw in text.splitlines(keepends=True):
        line = raw.lstrip()
        if not fence and line.startswith(("~~~", "```")):
            fence = line[:3]
            result.append(raw)
            continue
        if fence and line.startswith(fence):
            fence = ""
            result.append(raw)
            continue
        if fence or "\\n" not in raw or "`" in raw:
            result.append(raw)
            continue
        visible = mask_quotes(raw)
        # 引号没有闭合时不猜测其范围，也不把文案、路径和代码当结构。
        if re.search(r"""["'“”「」‘’『』]""", visible):
            result.append(raw)
            continue
        end = 0
        for part in _PASTED_BREAK.finditer(visible):
            if raw[part.start() - 1] in "：:":
                heading = _HEADING.fullmatch(visible[end:part.start()].strip())
                if not heading or heading[2]:
                    continue
            result.append(raw[end:part.start()])
            result.append(" " * (len(part[0]) - 1) + "\n")
            end = part.end()
        result.append(raw[end:])
    return "".join(result)


def scoped_lines(text: str) -> Iterator[tuple[str | None, str, int]]:
    """正式章节到同级标题。普通排除清单到段尾，首项前和列表项间的空行不结束清单。"""
    section = None
    depth = None
    has_body = paragraph_break = False
    offset = 0
    for raw in paragraph_layout(text).splitlines(keepends=True):
        line = raw.strip()
        if not line:
            if section == "excluded" and depth is None and has_body:
                paragraph_break = True
            offset += len(raw)
            continue
        prefix = _ORDINAL.match(line)
        md, number = prefix.groups()
        # 单级的“1. 允许查看”是列表，不用来结束章节。
        level = len(md.strip()) if md else None
        if not md and number and re.match(r"[1-9]\d*\.\d", number):
            rest = line[prefix.end():]
            if not re.match(r"(?:元|[天小时分秒日周份年月倍笔件张])(?:以|内|外|起|可|允许|应|不|需|$)", rest):
                level = number.rstrip(" .\t").count(".") + 1
        if paragraph_break and not (number or _LIST_MARK.match(line)):
            section = None
        paragraph_break = False
        if match := _HEADING.match(line[prefix.end():]):
            kind = _SECTIONS.get(match[1], "excluded")
            line = match[2].strip()
            if section == "excluded" and depth and (not level or level > depth):
                # 例如排除章节中的“目标：”小节，不得借此绕开上级范围。
                kind = section
            elif not line:
                section, depth = kind, level
                has_body = False
            elif kind == "excluded" and (line.endswith(("；", ";", "、"))
                                         or _ORDINAL.match(line)["num"] or _LIST_MARK.match(line)):
                # 行内已开始列表，后续条目仍受同一范围约束。
                section, depth = kind, level
            elif kind == "rules" and section == "excluded":
                section, depth = None, None
        else:
            if level and depth and level <= depth and re.fullmatch(r"[^。；;！？!?，,]{2,48}", line[prefix.end():]):
                section, depth = None, None
                line = ""
            elif md and re.fullmatch(r"[\w &·/]{1,36}(?:管理|模块|概述|业务说明)", line[prefix.end():]):
                # 仅排除明确的模块标题；不能把标题里的实质要求当成普通分组。
                if not re.search(r"不得|禁止|仅限|必须|应当|可以|需要|须由", line):
                    line = ""
            kind = section
        if line:
            has_body = True
            yield from _inline_sections(kind, line, offset + raw.rfind(line))
        offset += len(raw)


def restricted_ranges(text: str) -> list[tuple[int, int]]:
    """原文有非目标标题时，截取其中的半行也不能作为新需求证据。"""
    return [(pos, pos + len(line)) for kind, line, pos in scoped_lines(text)
            if kind in ("context", "unclear", "excluded")]
