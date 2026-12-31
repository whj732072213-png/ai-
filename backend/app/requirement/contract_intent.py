"""区分文档说明、缺失引用、字段声明和能在产品上观察的结果。原文与位置始终取自输入。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.closing_contracts import incomplete_closing
from app.requirement.decisions import unclear_decision
from app.requirement.narrative_scope import excluded_inline, missing_standard, narrative
from app.requirement.organization_claims import invalid_schema
from app.requirement.permissions import comparison_text
from app.requirement.refund_amounts import incomplete_refund_amount
from app.requirement.refund_authorization import incomplete_refund
from app.requirement.source_scope import compact
from app.requirement.staffing import ambiguous_staffing

_OVERVIEW = re.compile(
    r"(?:本(?:文档|章|节|文)(?:描述|说明|介绍|概述).{2,100}(?:用于|旨在).{1,140}(?:依据|范围|理解|参考)|"
    r"(?:本|该)\w{0,12}(?:模块|功能|产品).{1,120}(?:可作为|适合作为).{1,48}被测对象,用于验证.{1,96})"
)
_MISSING_LIST = re.compile(
    r"(?:功能|系统|产品|业务|项目)?验收以(?:本(?:文档|文|章)|第).{1,90}(?:基准|依据|标准|准),"
    r"(?:以下|下列)(?:各项|条目|项目)(?:均须|必须|需|须).{1,50}(?:发布|上线|交付|流程)"
)
_RISK_DUTY = re.compile(
    r"(?P<risk>[\w ]{1,24}存在[\w ]{1,16}风险(?:[，,][\w ]{0,18}可能[\w ]{2,32})?)[，,；;]\s*"
    r"(?P<target>\w{0,10}(?:页面|界面|结果页|详情页|列表页|收银台|客户端)(?:必须|须|应当|需要)"
    r"(?:标注|提示|显示|注明|展示)\s*[^。！？?；;\n]{1,128})"
)
_NOT_STANDALONE = re.compile(r"^(?:若|当|在|如|仅|只|因|未|非|任何|针对|对于|禁止)|除非|示例|假设|建议|例如|下期|旧版|旧系统|历史|当前|现状|过去|计划|不允许|不得")
_SCHEMA = re.compile(
    rf"(\w{{1,18}}(?:接口|请求|表单|报文))(?:接收|包含|包括)"
    rf"(\w{{1,22}}(?:、\w{{1,22}}){{1,11}})(?<![\d零一二两三四五六七八九十百])"
    rf"({SMALL_COUNT})(?:个|项)(?:字段|参数|选项)"
)
_OPEN_FIELDS = re.compile(
    r"^[，,。；;\s]*(?:是否|有无|有没)(?:还(?:有|需|需要|包括|包含)|遗漏|漏掉|包含|包括)"
    r"(?:更多|其他|其它|额外)?(?:必填|可选)?(?:字段|参数|选项)"
)
_BOOLEAN = re.compile(r"是否(?:使用|包含|启用|开启|自动|允许|展示|显示|接收|发送|参加|开通|选择|关联|支持)\w{1,16}")
NO_RETRY = re.compile(
    r"(\w{1,20}(?:失败|不通过|未通过|超时|拒绝)(?:、\w{1,20}(?:失败|不通过|未通过|超时|拒绝)){0,6})"
    r"(?:时|后|均|均应|一律)?(?:不重试|禁止重试|不得重试)"
)
BLOCK_REFERENCE = re.compile(
    r"(?:安全层面,)?(\w{1,14})(?:时)?触发([45]\d\d)拦截,(?:返回|提示)文案与(表\d{1,3})一致,"
    r"(?:且)?(?:不泄露|不得泄露|不返回)(\w{2,26})"
)
_DENIED_DUTY = re.compile(
    r"^(?:暂时?|尚)?(?:并非|并不是|不是|不(?:再)?(?:限制|要求|确定)|无[需须]|未(?:确认|确定)|否认)"
)
_UNRESOLVED = re.compile(r"^(?:尚|还|暂)?未(?:确定|确认|决定)(?!的|状态|前|后|时|订单|申请|任务|列表|记录|付款)")
_MISSING_VALUE = re.compile(r"(?:待确定|待核实|未给定|未填明|暂缺|待补充)(?:个?工作日|小时|分钟|秒|天|分|元|次|件|条|笔|份|人|%)")
_DEFERRED = re.compile(
    r"(?:[，,。；;\n]|^)[ \t]*(?:(?:该项|此项|以上(?:要求|规则)?)[ \t]*)?"
    r"(?:(?:下一?期|下一?个?版本|后续版本)(?:才|再|起)?|(?:本期|本次|此版本)(?:暂时?不|不予|不)|暂时?不)"
    r"(?:生效|启用|上线|考虑|实施|落地|执行|实现|交付)(?=$|[，,。；;！!\s])"
)
_RETIRED = re.compile(
    r"^(?:该|此|本|上述|以上|这)(?:项|条)?(?:需求|要求|规则|约定|限制|功能|条款)?(?:已经|已|现已)?"
    r"(?:废弃|作废|废止|取消|失效|不再(?:生效|适用|实施|执行))(?=$|[。；;，,！!\s])"
)
_OPEN_ADOPTION = re.compile(
    r"(?:^|[，,；;。])\s*(?:(?:该|此|本|上述|以上)(?:项|条)?(?:要求|规则|约定|限制|需求|条款|功能)?)?是否(?:采用|采纳|生效|实施|上线|执行|启用)"
    r"(?:仍|还|尚)?(?:需(?:要)?|由业务|待(?:业务|产品)?|另行)?(?:确认|决定|讨论|评审|待定|未定)?(?=$|[？?。；;，,\s])"
)
_EFFECT = re.compile(
    r"(?:[\w]{1,20}(?:成功|完成|通过)时(?:展示|显示)\w{1,16},.{1,120}(?:按条|分行|整段|逐条)显示|"
    r"(?:失败|异常)时在\w{1,20}(?:展示|显示)\w{1,18},不弹窗\w{0,12}|"
    r"命中\w{1,16}(?:策略|规则)时不(?:生成|输出|返回)\w{1,20},(?:统一)?返回固定提示.{1,120},不返回.{1,80}|"
    r"\w{1,18}展示\w{1,18}时间,精确到(?:秒|分钟),格式为.{1,72}|"
    r".{1,96}状态(?:置为|更新为|转为)\w{1,14}(?:,返回\w{1,30})?|"
    r".{1,72}返回\w{1,16}结果并异步(?:回调|通知)\w{1,14}|"
    r"\w{1,14}(?:验签|核对\w{1,8})、去重、校验\w{1,10}后更新\w{1,24}状态|"
    r".{0,70}任一\w{1,18}成功则\w{1,18}为\w{1,16}|"
    r"全部\w{1,20}且无\w{1,14}则\w{1,16}(?:回到|变为|转为)\w{1,24}|"
    r"存在\w{1,18}记录时,\w{1,18}附加\w{1,18}标识,与\w{1,18}(?:分离|独立)存储)"
)


def overview(text: str) -> bool:
    value = compact(text)
    return (narrative(value) or excluded_inline(value) or
            bool(_OVERVIEW.fullmatch(value) and not re.search("必须|不得|不允许|应当|须|禁止|待确认|是否|需要", value)))


def missing_list(text: str) -> bool:
    return bool(_MISSING_LIST.fullmatch(compact(text)))


def duty_start(text: str) -> int:
    """仅分离独立风险说明后的强制展示义务，不丢弃触发前提。"""
    match = _RISK_DUTY.fullmatch(text)
    return match.start("target") if match and not _NOT_STANDALONE.search(match["risk"]) else 0


class Schema(NamedTuple):
    subject: str
    fields: tuple[str, ...]


def schema(text: str) -> Schema | None:
    """只认数量与不重复字段相符的完整枚举，拒绝把是否必填等问题变成参数。"""
    m = _SCHEMA.fullmatch(comparison_text(text).removesuffix("。"))
    if not m or _NOT_STANDALONE.search(m[1]) or re.search("是否|能否|无需|不|拟|未来", m[1]):
        return None
    fields = tuple(m[2].split("、"))
    if len(set(fields)) != len(fields) or len(fields) != number(m[3]):
        return None
    for field in fields:
        if (("是否" in field and not _BOOLEAN.fullmatch(field)) or
                re.search("仍需|还需|待定|待确认|能否|为何|如何|必须|必填|可选|例如|包括|不确定", field)):
            return None
    return Schema(m[1], fields)


def mask_boolean_names(text: str) -> str:
    # 等长替换只用于词性判断。外部候选和规则复核也要通过完整枚举校验。
    return text.replace("是否", "开关") if "是否" in text and schema(text) else text


def incomplete_fields(quote: str, suffix: str) -> bool:
    return bool(_OPEN_FIELDS.match(suffix) and schema(quote))


def deferred(suffix: str) -> bool:
    """相邻的生效时间限制不能从前文剥离。下期新增其他功能仍独立评审。"""
    value = re.sub(r"^[，,。；;\s]+", "", suffix)
    return bool(_RETIRED.match(value) or _DEFERRED.match(value) or _OPEN_ADOPTION.match(value) or re.match(
        r"^(?:暂定|待定|待确认|还需确认|待业务确认|待讨论)[ \t]*(?:$|[。；;，,\r\n])", value
    ))


def reversed_duty(text: str) -> bool:
    """否定的是整项要求时，不把否定词吸收到失败原因或拦截条件里。"""
    if "重试" not in text and "拦截" not in text:
        return False
    value = comparison_text(text).removesuffix("。")
    if not (m := NO_RETRY.fullmatch(value) or BLOCK_REFERENCE.fullmatch(value)):
        return False
    return any(_DENIED_DUTY.match(reason) for reason in m[1].split("、"))


@pure_line
def unresolved(text: str) -> bool:
    """规则未定、依赖缺失和整项否定共用同一门槛。未确认订单等业务状态保留。"""
    return bool(_UNRESOLVED.match(comparison_text(text)) or missing_list(text)
                or missing_standard(text) or reversed_duty(text) or _DEFERRED.search(text) or _OPEN_ADOPTION.search(text)
                or _MISSING_VALUE.search(compact(text)) or incomplete_closing(text) or incomplete_refund(text)
                or incomplete_refund_amount(text) or ambiguous_staffing(text) or invalid_schema(text)
                or unclear_decision(text))


def explicit_action(text: str) -> bool:
    value = comparison_text(text)
    return bool(_EFFECT.fullmatch(value) or NO_RETRY.fullmatch(value)
                or BLOCK_REFERENCE.fullmatch(value) or schema(text))
