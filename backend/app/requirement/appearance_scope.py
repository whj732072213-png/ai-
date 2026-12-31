"""只改界面时，区分外观目标、保留原状的范围和真正的产品动作。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact, mask_quotes


class Appearance(NamedTuple):
    aspect: str
    specified: bool

    def question(self, source: str) -> str:
        return f"「{source}」请提供目标{self.aspect}或对应的设计稿，哪些页面和控件状态需要核对？"


_PERIOD = r"(?:(?:本期|本次|此次|这次|本版本|本轮)(?:需求)?)?"
_ATTRIBUTE = r"背景色|字体颜色|文字颜色|颜色|配色|字号|字体|样式|图标|圆角|文案|文字"
_WIDGET = r"[\w◇·\-]{0,22}?(?:按钮|链接|图标|标签|控件|列表|页面|标题|输入框|弹窗|菜单|选项卡|提示框)"
_CHANGE = r"(?:只|仅仅?)(?:调整|变更|修改|更换|替换|改变|改动|改|把|将)"
_CHANGE_VERB = re.compile(_CHANGE)
# “本轮调整…”在并列的另一项已单独成句后仍是在说本次改动。前置条件和未改的范围不可丢弃。
_SINGLE_TARGET = re.compile(
    rf"(?:本轮|本期|本次|此次|这次)(?:调整|修改|变更|更换){_WIDGET}的?(?:{_ATTRIBUTE})"
)
_NON_TARGET = re.compile(
    r"不(?:调整|改|变更|涉及|动|更换|替换)|暂不|尚未|未改|未替换|建议|旧版|现有|目前|当时|此前|原先|现状|背景(?!色)|计划|示例"
)
_TARGET = re.compile(
    rf"{_PERIOD}(?:{_CHANGE}(?:一下)?{_WIDGET}|{_WIDGET}(?:{_CHANGE})?)的?(?P<attr>{_ATTRIBUTE})"
    r"(?:(?:改为|改成|修改为|替换为|调整为|换为|设为|变更为|变为|为)(?P<value>[\w#◇.\-]{1,80}))?"
)
_NO_CHANGE = r"[不未](?:改变|变更|调整|修改|改动|改|涉及|影响|变)"
_UNCHANGED = re.compile(
    rf"{_PERIOD}(?:(?:并|且|也)?{_NO_CHANGE}(?P<after>[\w、◇]{{1,65}})|"
    rf"(?P<before>[\w、◇]{{1,60}})(?:{_NO_CHANGE}|(?:保持|维持)(?:原样|原状|不变)|照旧|沿用原规则|按原规则执行))"
)
_EXTRA_CHANGE = re.compile(r"修改|调整|改变|改为|变更|新增|增加|移除|删除|取消|改动|更换|替换|改成")
# 不把一个带条件或有独立义务的分句当作限定语，也不解释引号内的产品文案。
_OTHER = re.compile(
    r"必须|需要|禁止|不得|不允许|仍需|可以|允许|仅限|应当|须|同时|但|否则|如果|若|"
    r"是否|待定|待确认|之前|之后|通过[后时]|提交[后时]|且应|同步|自动|点击|触发|超[过出]|最多|至少|[=<>?？]"
)


def independent_appearance(source: str) -> bool:
    """并列时只接受自带本次改动和控件的短句。带“只改”、适用条件或业务操作的范围不能解除。"""
    if len(source) > 100:
        return False
    part = compact(mask_quotes(source))
    return bool(_SINGLE_TARGET.fullmatch(part)
                and not re.search(r"只|仅|若|除|限于|针对|对于|示例|旧版|历史|待定|未定|建议|用于|某些|不|之后|之前", part)
                and appearance_only(source))


@pure_line
def appearance_only(source: str) -> Appearance | None:
    if len(source) > 180 or not re.search(_ATTRIBUTE, source):
        return None
    parts = re.split(r"[,;]", compact(mask_quotes(source)).rstrip(";"))
    target = None
    for part in parts:
        if _OTHER.search(part):
            return None
        if match := _TARGET.fullmatch(part):
            if target is not None or _NON_TARGET.search(part):
                return None
            if (not _CHANGE_VERB.search(part) and not match["value"]
                    and not (len(parts) == 1 and _SINGLE_TARGET.fullmatch(part))):
                return None
            attr = match["attr"]
            target = Appearance("色值" if "色" in attr else attr, bool(match["value"]))
        elif stable := _UNCHANGED.fullmatch(part):
            # “修改审批条件且退款时限保持原样”中的前半句仍须核对。
            if _EXTRA_CHANGE.search(stable["before"] or stable["after"]):
                return None
        else:
            return None
    return target


_APPROVAL_CHANGE = re.compile(r"(?:同时|并且?|也)?(?:修改|调整|变更|改变)(?:审批条件|审批规则)")


def approval_change_question(source: str) -> str:
    """只在一段是外观、另一段只声明审批有变时追问差异。具体条件仍走原来的分析。"""
    if len(source) > 180 or "审批" not in source:
        return ""
    parts = re.split("[,;]", compact(mask_quotes(source)).rstrip(";"))
    if len(parts) != 2:
        return ""
    for change, other in (parts, parts[::-1]):
        if _APPROVAL_CHANGE.fullmatch(change) and (visual := appearance_only(other)):
            extra = "" if visual.specified else f"请同时提供{visual.aspect}或对应的设计稿。"
            return f"「{source}」审批条件具体改了哪一条？请举例说明改动前后各在什么情况下需要审批。{extra}"
    return ""
