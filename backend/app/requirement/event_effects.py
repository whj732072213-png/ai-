"""按事件和业务对象对照已声明的副作用。禁止把下一状态、编号规则或提示文案补进原句。"""
import re

from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import Claim
from app.requirement.source_scope import compact
from app.requirement.effect_claims import effect_claim
from app.requirement.field_claims import field_claim


_MUST = r"(?:必须|应当|应该|应|须|需|需要)"
_DENY = r"(?:禁止|不得|不能|不允许|不可)"
_MODE = rf"({_MUST}|{_DENY})"
_RECORD = r"(?:申请单|申请|发票|合同|工单|采购单|订单|报销单|退款单|表单|税单|单据|审批单|登记单)"
_EVENT = rf"((?:{_RECORD})?(?:提交成功|创建成功|保存成功|审批通过|审核通过))后,?(?:系统)?"
_FIELD = r"(抬头|发票抬头|名称|税号|签约方|地址|收款方|付款方|数量|单价|金额|总金额|申请金额|报销金额|订单金额)"
_FORM = rf"(?:{_RECORD}|预约单|配送单|发货单|报名单|支付单|预订单|采购申请|预约|预订|报名|任务)"
_STATE = r"(已签收|已发货|已完成|已关闭|已取消|已作废|已提交|已确认|已支付|待支付|已退回|已通过|已驳回|已交付|已结案)"
_PERMISSION = rf"({_DENY}|允许|可以|可)"
_LOG = r"(?:变更|操作|审批|审计|审核)日志"
_RULES = {
    "annotation": re.compile(
        rf"(已交付|已完成|已关闭|已结案)的(工单|任务|订单|申请单){_DENY}再(改派|转交|撤销|撤回),"
        r"(备注|说明|处理说明)仍(?:可|可以|允许)补充"
    ),
    "field_scope": re.compile(
        rf"{_STATE}的({_FORM}){_PERMISSION}(?:修改|更改)(收件地址|收货地址|收件人|联系电话|收货人|申请金额|数量|金额|备注),"
        r"(?:其他|其余)字段的?权限(?:保持)?不变"
    ),
    "state_action": re.compile(
        rf"({_FORM})状态为{_STATE}时,?{_PERMISSION}"
        r"((?:重新|再次)?(?:支付|付款|提交|撤回|撤销|取消|发货|申请退款|改派|转交)|补充(?:备注|说明|处理说明))"
    ),
    "journal": re.compile(
        rf"((?:{_FORM})?(?:提交成功|创建成功|保存成功|审批通过|审核通过|审批驳回|退款成功))(?:时|后),?"
        rf"(?:系统)?(?:自动)?(?:写入|生成)(?:一|1)条({_LOG}),(\2|日志)"
        rf"{_DENY}(删除|修改)[、,]{_DENY}(删除|修改)"
    ),
    "payment_retry": re.compile(
        r"((?:支付|付款)失败)(?:时|后),?(?:保留|保持)原(订单|支付单|预约单)状态,?并(?:显示|提示)失败原因,"
        r"(?:允许|可以|可)(?:重新|再次)发起(支付|付款)"
    ),
    "once": re.compile(
        rf"同一个?({_FORM})(?:被)?重复提交时,?(?:只|仅)(占用|扣减|冻结|预留)(?:一|1)次(库存|名额|额度|余额|积分|座位)"
    ),
    "withdrawal": re.compile(
        rf"(申请人|提交人)在(审批|审核|复核)人处理前{_PERMISSION}(?:主动)?撤回,\2通过后{_PERMISSION}撤回"
    ),
    "resubmit": re.compile(
        rf"撤回后,?({_RECORD})状态(?:回到|变为|恢复为|退回)(?:草稿|草稿态),"
        r"(?:可|可以|允许)修改后重新提交,重新提交(?:时|后)?(?:系统)?(生成新的?|创建新的?|沿用原有的?|沿用原)流程实例"
    ),
    "delegate": re.compile(
        r"代理人操作(?:时|后)?在(流程记录|审批记录)中同时(?:标注|记录)(?:审批人[与及和、]代理人|代理人[与及和、]审批人)"
    ),
    "failure": re.compile(
        rf"((?:库存|余额|额度|名额)(?:预留|冻结|锁定|校验|检查|验证|预占)失败)(?:时|后),?(?:系统)?"
        rf"{_DENY}(扣款|扣费),{_MUST}提示((?:可用)?(?:库存|额度|名额|余额)(?:不足|预留失败|冻结失败|校验失败))"
    ),
    "manual": re.compile(
        rf"({_RECORD})超时后,?(?:系统)?{_DENY}自动(关闭|取消|完成|通过|作废),"
        rf"{_MUST}由(客服|值班员|管理员|运营主管|审核员|经办人|负责人|主管)(?:手动|人工)确认"
    ),
    "lock": re.compile(
        rf"(({_RECORD})(?:提交|提交成功|审批通过|审核通过|确认))后,?(?:系统)?"
        rf"({_MUST}|{_DENY}|立即)(立即)?锁定{_FIELD}"
        rf"(?:,(退回|驳回)后(允许|可以|可|{_DENY})(?:修改|更改))?"
    ),
    "generate": re.compile(
        rf"{_EVENT}{_MODE}(?:自动)?生成((?:申请|审批|受理|订单|工单|业务|流水|单据)(?:编号|单号|号))"
    ),
    "identity": re.compile(
        rf"{_EVENT}{_MODE}记录(申请人|提交人|审核人|审批人|操作人|经办人|复核人)的(工号|员工编号|员工编码|账号|姓名)"
    ),
    "return": re.compile(
        rf"({_RECORD})(?:被)?(退回|驳回)后,?(?:系统)?{_MUST}保留(原始|原)(编号|订单号|单号|申请编号|流水号)"
        r"(?:,?并|,同时)提示(重新提交|修改后重提|修改后重新提交|补充材料后重新提交)"
    ),
}


_TRIGGERS = ("扣款", "扣费", "确认", "锁定", "生成", "记录", "保留", "流程实例", "权限", "补充",
             "状态为", "日志", "失败原因", "重复提交", "撤回")


def _permission(mode: str) -> str:
    return "禁止" if re.fullmatch(_DENY, mode) else "允许"


@pure_line
def event_effect(raw: str) -> Claim | None:
    if len(raw) > 180:
        return None
    return _exact_effect(raw) or effect_claim(raw) or field_claim(raw)


def _exact_effect(raw: str) -> Claim | None:
    if not any(key in raw for key in _TRIGGERS):
        return None
    text = compact(raw)
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        if kind in ("field_scope", "state_action"):
            state, record = (m[1], m[2]) if kind == "field_scope" else (m[2], m[1])
            return Claim(kind, (record, state, _permission(m[3]), m[4]))
        if kind == "withdrawal":
            return Claim(kind, (m[1], m[2], _permission(m[3]), _permission(m[4])))
        if kind == "journal":
            return None if m[4] == m[5] else Claim(kind, (m[1], m[2]))
        if kind == "resubmit":
            return Claim(kind, (m[1], "沿用" if m[2].startswith("沿用") else "新建"))
        if kind == "lock":
            trigger, record, mode, immediate, field, returned, edit = m.groups("")
            denied = re.fullmatch(_DENY, mode)
            if (denied and (immediate or returned)) or (mode == "立即" and immediate):
                return None
            edit = _permission(edit) if returned else ""
            speed = "立即" if immediate or mode == "立即" else ""
            return Claim(kind, (trigger, record, field, "禁止" if denied else "必须", speed, returned, edit))
        if kind in ("generate", "identity"):
            event, mode, *fields = m.groups()
            return Claim(kind, (event, "禁止" if re.fullmatch(_DENY, mode) else "必须", *fields))
        return Claim(kind, m.groups())
    return None


def effect_dimensions(effect: Claim):
    """未提退回处理不能当作禁止编辑。不同事件或字段不互相投票。"""
    kind, parts = effect
    if kind == "annotation":
        state, record, verb, field = parts
        yield f"{record}在{state}时{verb}", ("禁止",)
        yield f"{record}在{state}时补充{field}", ("允许",)
    elif kind in ("field_scope", "state_action"):
        record, state, mode, verb = parts
        if kind == "field_scope":
            verb = "修改" + verb
        yield f"{record}在{state}时{verb}", (mode,)
    elif kind == "journal":
        yield f"{parts[0]}写入{parts[1]}", ("一条", "不可修改", "不可删除")
    elif kind == "payment_retry":
        yield f"{parts[0]}时{parts[1]}状态及后续操作", ("保留", "可再次发起支付")
    elif kind == "once":
        yield f"同一{parts[0]}重复提交时{parts[1]}{parts[2]}的次数", ("一次",)
    elif kind == "withdrawal":
        actor, review, before, after = parts
        yield f"{actor}在{review}人处理前撤回", (before,)
        yield f"{actor}在{review}通过后撤回", (after,)
    elif kind == "resubmit":
        yield parts[0]+"撤回后重新提交的流程实例", (parts[1],)
    elif kind == "delegate":
        yield parts[0]+"的代办人员标注", ("审批人", "代理人")
    elif kind == "lock":
        trigger, record, field, mode, _, returned, edit = parts
        yield f"{trigger}后锁定{field}", (mode,)
        if mode == "必须":
            yield f"{trigger.removesuffix('成功')}后能否修改{field}", (False,)
        if returned:
            yield f"{record}{returned}后修改{field}", (edit,)
    elif kind == "editable":
        trigger, field = parts
        yield f"{trigger.removesuffix('成功')}后能否修改{field}", (True,)
    elif kind == "both":
        event, identifier, actor, field = parts
        yield from effect_dimensions(Claim("generate", (event, "必须", identifier)))
        yield from effect_dimensions(Claim("identity", (event, "必须", actor, field)))
    elif kind in ("generate", "identity"):
        event, mode, *fields = parts
        verb = "生成" if kind == "generate" else "记录"
        yield f"{event}后{verb}{'的'.join(fields)}", (mode,)
    elif kind == "failure":
        event, verb, tip = parts
        yield f"{event}不{verb}时的提示", (tip.strip("“”"),)
        yield event + "是否" + verb, (False,)
    elif kind == "manual":
        record, action, actor, *steps = parts
        yield f"{record}超时是否自动{action}", (False,)
        yield f"{record}超时后禁止自动{action}时的确认人", (actor, steps[0] if steps else "确认")
    else:
        record, event, _, field, tip = parts
        yield f"{record}{event}后保留{field}时的提示", (tip,)
