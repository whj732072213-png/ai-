"""可独立验证的角色、时间、版本、文案约定。只识别完整声明，版本和日期不按小数处理。"""
from datetime import date
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact, mask_quotes


class Lifecycle(NamedTuple):
    kind: str
    fields: tuple[str, ...]


_CLOCK = r"(?:零点|零时|0:00|00:00)"
_ROLE = r"(?:直属经理|直属主管|上级|部门经理|部门主管|人事|财务|主管|经理|管理员|其他员工|其他人|开票员|财务人员)"
_CHANNEL = r"(?:短信|邮件|站内信|应用内|企业微信|手机推送|微信|钉钉)"
_VALUES = r"(?:已支付|未支付|已付款|未付款|已提交|待提交|已完成|已确认|已签收|待审批|已通过|已驳回|已作废|已取消|草稿)"
_MONTH = r"(1[0-2]|[1-9])月"
_NAME = r"((?:险种|产品|套餐|方案|计划)(?:[甲乙丙丁戊己]|[A-Z]\d{0,3}))"
_VERSION = r"([vV]\d{1,4}\.\d{1,4}\.\d{1,4})"
_ROTATE = re.compile(r"(?:发票|蓝票)(?:被)?(?:冲红|红冲)后(原发票|原票|原蓝票)(?:为|变为)?只读")
_DOWNLOAD = re.compile(r"(红票|红字发票|红冲发票)(?:本身)?仍(?:然)?(?:可|可以|允许)下载")
_CHANGE = re.compile(
    rf"(?:仅|只将){_NAME}的?(缴费|计费|收费)起始月(?:由|从){_MONTH}(?:调整至|调整为|改为|改到|变更为){_MONTH},"
    rf"{_NAME}(?:仍|继续)按{_MONTH}(?:开始)?(?:计费|收费|缴费)"
)
_EXCLUSION = re.compile(r"(未生效|已失效|已到期|已终止)的?(合同|保单|协议)(?:不在本次调整范围内|不在调整范围|不参与本次调整)")
_BUILD = re.compile(rf"(客户端|移动端|应用){_VERSION}起(?:支持|可以)查看(\d{{4}}\.\d{{1,2}}\.\d{{1,2}})(?:当日|当天)的?(账单|明细|订单|报表)")
_PREVIOUS = re.compile(rf"(?:客户端|移动端|应用)?{_VERSION}(?:仍|继续)显示(旧提示|原提示|原有提示)")
_PAIR = {"red_letter": (_ROTATE, _DOWNLOAD), "billing": (_CHANGE, _EXCLUSION), "release": (_BUILD, _PREVIOUS)}
_ATOM = {
    "revoke": re.compile(
        rf"(员工|用户|成员|职工)(离职|离岗|离任|离开部门)(?:后)?(?:次日|翌日|第二天){_CLOCK}"
        r"(?:撤销|收回|取消)(审批|查看|导出|审核|开票|下单)(?:权|权限)"
    ),
    "owner": re.compile(
        rf"(历史申请|历史订单|个人申请|历史报销单|历史记录)(?:仅|只有)(?:本人|申请人本人)(?:可读|可见|可以查看),"
        rf"({_ROLE})(?:也)?(?:不可见|不能查看|不得查看|不可查看)"
    ),
    "issue": re.compile(rf"(?:只有|仅)({_ROLE})(?:才)?(?:可|可以|允许|能)(重新开票|重新开具发票|重开发票)"),
    "notification": re.compile(
        rf"(?:本期|本次|本阶段)只(?:上线|支持|开放)({_CHANNEL})(提醒|通知)?,"
        rf"(?:不做|不支持|不发送|不开放)({_CHANNEL})(提醒|通知)?"
    ),
    "lifecycle": re.compile(
        rf"({_VALUES})的?(订单|申请|申请单|发票|工单|记录|报销单|合同)(?:时)?"
        r"(不得|禁止|不能|不允许|不可|可以|允许|可)(删除|取消|修改|撤回|提交|作废)"
    ),
    "search": re.compile(
        r"(?:工单[A-Z]{1,12}-\d{1,8}[|:])?(仓库|门店|区域)([A-Z]\d{0,4}|甲|乙|丙|丁)的?(条码|编码|货号|商品编号)"
        r"(?:含有|包含)([#/+&@._%-])(?:和|、|与)([#/+&@._%-])时(?:可以|可|支持|必须能)(?:正常)?(?:查询|搜索|检索)"
    ),
    "baseline": re.compile(r"(?:其他|其余)(仓库|地区|门店|区域)(?:保持)?不变"),
}
_CANCEL = re.compile(
    r"(?:用户|客户|买家)?(取消订单|取消预订|撤销申请|退订|下单|提交订单)后(?:显示|弹出)"
    r"“([^“”\n\r]{1,60})”(?:提示|提示框|对话框)[，,](?:点击|选择|按)取消(?:时|后)?(?:不得|不能|禁止)"
    r"(发起退款|扣款|提交申请|发起支付|发起申请|提交订单)"
)
_LITERAL = re.compile(
    r"(商品名|产品名|名称|订单备注|备注|标题)(?:包含|含有)\s*"
    r"(<[\u4e00-\u9fffA-Za-z0-9]{1,16}>)、\s*([a-zA-Z0-9]{1,8}&[A-Za-z0-9]{1,8})\s*[和及与]\s*“([^“”\r\n]{1,28})”\s*时"
    r"[，,]列表(?:必须|应|须)按原文显示[，,]导出后仍与(?:原名|原文|原值)一致"
)


def _older(first, second):
    try:
        date(*(int(x) for x in first[3].split(".")))
    except ValueError:
        return False
    def parts(version):
        return tuple(map(int, version[1:].split(".")))
    return parts(first[2]) > parts(second[1])


@pure_line
def lifecycle(raw: str) -> Lifecycle | None:
    if len(raw)>240 or re.search(r"\n\s*\n|\d\s+\d", raw):
        return None
    literal = raw.strip().removesuffix("。")
    if cancel := _CANCEL.fullmatch(literal):
        return Lifecycle("cancel", cancel.groups())
    if label := _LITERAL.fullmatch(literal):
        return Lifecycle("literal", label.groups())
    text = compact(raw)
    for kind, pattern in _ATOM.items():
        if found := pattern.fullmatch(text):
            fields = found.groups("")
            if kind == "notification" and fields[0] == fields[2]:
                return None
            if kind == "search" and fields[-1] == fields[-2]:
                return None
            return Lifecycle(kind, fields)
    pieces = re.split("[。;]", text, maxsplit=1)
    if len(pieces) != 2:
        return None
    left, right = pieces
    for kind, (prefix, suffix) in _PAIR.items():
        if not ((a := prefix.fullmatch(left)) and (b := suffix.fullmatch(right))):
            continue
        if kind == "billing" and (a[1] == a[5] or a[3] == a[4] or a[1][:2] != a[5][:2]):
            return None
        if kind == "release" and not _older(a,b):
            return None
        return Lifecycle(kind, a.groups() + b.groups())
    return None


def linked_lifecycle(first, second):
    if len(first) + len(second) > 240:
        return None
    if any(prefix.fullmatch(compact(first)) and suffix.fullmatch(compact(second)) for prefix, suffix in _PAIR.values()):
        return "paired" if lifecycle(first + "。" + second) else "uncertain"
    return None


def lifecycle_labels(text):
    rule = lifecycle(text)
    if rule and rule.kind in ("cancel", "literal"):
        return mask_quotes(text)
    if rule and rule.kind == "red_letter":
        return text.replace("仍然可", "支持再").replace("仍可", "支持")
    return text


def lifecycle_dimensions(item):
    p = item.fields
    if item.kind == "lifecycle":
        yield f"{p[0]}{p[1]}的{p[3]}权限", (p[2] in ("可以","允许","可"),)
    elif item.kind == "issue":
        yield p[1] + "的角色", (p[0],)
    elif item.kind == "billing":
        yield p[0] + p[1] + "起始月", (p[3],)
        yield p[4] + p[1] + "起始月", (p[5],)
    elif item.kind == "notification":
        yield p[0] + "通知渠道", (True,)
        yield p[2] + "通知渠道", (False,)
    elif item.kind == "cancel":
        yield p[0] + "后提示及取消行为", p[1:]
    elif item.kind == "release":
        yield p[0]+p[2]+p[3]+"的可见版本", (p[1],)
