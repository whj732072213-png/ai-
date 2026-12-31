"""在一条完整约定内区分字段在不同状态下能否修改。"""
import re

from app.requirement.application_claims import Claim
from app.requirement.permissions import comparison_text


_DENY = r"(?:不得|不可(?:以)?|不能|不允许|禁止|无权)"
_CHANGE = r"(?:修改|编辑|变更|更改)"
_DOCUMENT = r"(?:发票|合同|订单|报价单|采购单|凭证|表单|单据|报销单|(?:报销|退款|采购|付款|开票|借款)?申请(?:单)?)"
_FIELD = r"(?:发票)?抬头|(?:申请|合同|订单|报销|开票|退款|付款|采购)?金额|合同名称|收款方|备注|单价|数量|税率"
_TRIGGER = rf"({_DOCUMENT}(?:(?:审核|审批|复核)通过|提交(?:成功)?|确认))后,?"
_ALLOW = r"(?:允许|可以|可|能够|能)"
_EDITABLE = re.compile(rf"{_TRIGGER}(?:{_ALLOW}{_CHANGE}({_FIELD})|({_FIELD}){_ALLOW}{_CHANGE})")
_LOCK = re.compile(
    rf"{_TRIGGER}(?:系统)?(?:应当|必须|应|须|需)?(立即|马上|立刻)?"
    rf"(?:(?:锁定|{_DENY}{_CHANGE})({_FIELD})|({_FIELD})(?:锁定|只读|{_DENY}{_CHANGE}))"
    rf"(?:[,;]((?:审核|审批|复核)?(?:退回|驳回)|撤回)后,?{_ALLOW}(?:重新)?{_CHANGE}({_FIELD})?)?"
)


def field_claim(text: str) -> Claim | None:
    if not any(key in text for key in ("锁定", "只读", "修改", "编辑", "变更", "更改")):
        return None
    value = comparison_text(text).removesuffix("。")
    if m := _EDITABLE.fullmatch(value):
        return Claim("editable", (m[1], m[2] or m[3]))
    if m := _LOCK.fullmatch(value):
        field = m[3] or m[4]
        if not m[6] or m[6] == field:
            record = re.match(_DOCUMENT, m[1])[0]
            return Claim("lock", (m[1], record, field, "必须", "立即" if m[2] else "", m[5] or "",
                                  "允许" if m[5] else ""))
    return None
