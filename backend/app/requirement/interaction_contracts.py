"""有明确控件、触发动作和界面反馈的文本输入约定。"""
import re
from typing import NamedTuple

from app.requirement.decision_terms import plain
from app.requirement.source_scope import compact


class InteractionRule(NamedTuple):
    kind: str
    parts: tuple[str, ...]


_BUTTON = r"(提交|保存|发送|确认|生成|查询|发布|导出|申请|上传|下载|搜索)按钮"
_NAME = r"([\u4e00-\u9fff]{1,8}模式)"
_LIMIT = re.compile(
    r"((?:文本|内容|备注|说明|意见|反馈|描述)?输入区)为多行文本框,支持粘贴,"
    r"([左右][上下]角)实时(?:显示|展示)已输入字符数[与和及]上限[;,]"
    rf"(超过|达到)([1-9][0-9]{{0,5}})(?:个)?字符时,?计数文字变红并禁用{_BUTTON}"
)
_SELECT = re.compile(
    rf"模式选择区为单选(?:控件|框),包含{_NAME}[和与及、]{_NAME},默认选中{_NAME},"
    r"切换模式(?:时)?不清空(?:已输入|输入的)文本"
)
_LOADING = re.compile(
    rf"{_BUTTON}点击后进入加载态并置灰,加载文案为“[^“”\n]{{1,90}}”,"
    r"(?:加载)?期间(?:不允许|禁止|不得)重复提交[;,](生成|提交|保存|请求|处理|上传|下载)(?:结束|完成|成功)或报错后恢复可点击状态"
)
_LITERAL = re.compile(r"“([^“”\r\n]{1,90})”")
_TEXT_CAP = re.compile(
    r"([\u4e00-\u9fff]{0,12}(?:备注|描述|名称|说明|标题|昵称|内容|正文|评语|反馈|摘要|留言|文本))"
    r"(?:长度)?(?:最多|至多|不超过)([1-9][0-9]{0,2})个?字符[,;]"
    r"(?:超出|超过)(?:上限|限制)?(?:时|后|则)?(提示并)?(?:不得|禁止|拒绝|不允许)(提交|保存)"
)
_PAGES = re.compile(
    r"(?:(?:支持|可)按([\u4e00-\u9fff、]{3,96})组合查询[,;])?"
    r"((?:查询|搜索)结果|(?:结果|订单|工单|审批|用户|员工|商品|任务|记录|明细|客户|申请|退款|合同|库存|导出|入库|出库|交易|发货|调拨)?(?:列表|清单))"
    r"(?:(?:支持)?分页(?:展示|显示)?|按页展示)?[,;]?"
    r"(?:单页|每页)(?:(?:最多|至多)(?:显示|展示)?|不超过|上限为)([1-9][0-9]{0,5})条(?:记录|数据)?"
)


def _pagination(raw: str, text: str) -> InteractionRule | None:
    m = _PAGES.fullmatch(text)
    if not m or re.search(r"\d\s+\d", raw):
        return None
    fields, subject, n = m.groups()
    keys = fields.split("、") if fields else []
    if fields and (not 2 <= len(keys) <= 12 or len(set(keys)) != len(keys)
                   or re.search("不|禁止|除外|下期|待定|未定|允许|取消|如果|例如|暂|仅|或者", fields)
                   or any(not 1 <= len(key) <= 16 for key in keys)):
        return None
    return InteractionRule("pagination", (subject, n, *keys))


def interaction(raw: str) -> InteractionRule | None:
    if not re.search("输入区|单选|加载态|单页|每页|字符", raw):
        return None
    text = compact(raw)
    if m := _TEXT_CAP.fullmatch(text):
        if plain(m[1]) and not re.search(r"\d\s+\d|\n\s*\n", raw) and int(m[2])<=256:
            return InteractionRule("text_cap", (m[1], m[2], m[3] or "", m[4]))
    elif m := _LIMIT.fullmatch(text):
        if not re.search(r"\d\s+\d", raw):
            return InteractionRule("length", m.groups())
    elif m := _SELECT.fullmatch(text):
        a, b, default = m.groups()
        if (not re.search(r"不|无须|如果|未来|禁止|未定|下期|并非|例如|暂|取消|支持|默认", a+b)
                and a != b and default in (a, b)):
            return InteractionRule("choice", m.groups())
    elif m := _LOADING.fullmatch(text):
        if (literal := _LITERAL.search(raw)) and literal[1].strip():
            return InteractionRule("loading", (m[1], m[2], literal[1]))
    elif "单页" in text or "每页" in text:
        return _pagination(raw, text)
    return None


def interaction_setting(rule: InteractionRule) -> tuple[str, tuple]:
    kind, parts = rule
    if kind == "pagination":
        subject, n, *keys = parts
        scope = "、".join(sorted(keys)) + "组合查询的" if keys else ""
        return scope + subject + "单页上限", (n,)
    if kind == "length":
        field, location, comparison, amount, button = parts
        return field + "的字数限制与提示", (location, comparison, amount, button)
    if kind == "text_cap":
        field, amount, _, action = parts
        return field + "的" + action + "字符上限", (amount,)
    if kind == "choice":
        a, b, default = parts
        return "模式单选项和默认选中项", (tuple(sorted((a, b))), default)
    button, action, message = parts
    return button + "按钮的加载提示和恢复条件", (action, message)
