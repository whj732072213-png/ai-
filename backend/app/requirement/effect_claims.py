"""完整匹配触发事件与结果。未写明的逆向分支和例外不从局部关键词推导。"""
import re

from app.requirement.application_claims import Claim
from app.requirement.source_scope import compact


_MUST = r"(?:系统)?(?:必须|应当|应|须|需要|需|要)?(?:由系统)?"
_STOP = r"(?:系统)?(?:不得|不能|不准|禁止|不可|不允许|不应|不)"
_JOIN = r"(?:[,;](?:并且|且|并|同时)?|并且|且|并|同时)"
_HEAD = r"(?:当|若|如果|如)?"
_NEXT = r"(?:时|后)?,?(?:则)?"
_FAILURE = re.compile(
    r"(?:(下单时|下单前|支付时|付款时|提交订单时|创建订单时|结算时),?)?" + _HEAD + r"((?:库存|座位|床位|房间|房量|车票|票额|名额|额度)(?:预留|预占|锁定|校验|扣减)"
    r"|(?:预留|预占|锁定|锁|扣减)(?:库存|座位|床位|房间|名额|额度)|(?:支付|订单|资格|余额|优惠券|身份)校验)"
    r"(失败|未通过|不通过)" + _NEXT
)
_SIDE_EFFECT = r"(扣款|扣费|扣减余额|扣减库存|出票|发货|下单|生成订单|创建订单|核销优惠券)"
_REASON = r"(?:库存|余座|车票|座位|床位|房量|名额|额度|余额|资格|支付|校验|预留|锁定|积分)(?:不足|已满|失败|不可用|已售罄|不通过|未通过)"
_NOTICE = _MUST + rf"(?:向用户)?(?:提示|显示提示|给出提示|提示用户):?(“[^“”]{{1,64}}”|{_REASON})"
_TIMEOUT = re.compile(_HEAD + r"((?:订单|工单|申请|预订|预约|退款单|支付单|审批单|任务|运单)(?:处理)?)超时" + _NEXT)
_AUTO_ACTION = r"(关闭|取消|作废|通过|驳回|完成|退款|放行|确认|审批|审核)"
_MANUAL = r"(?:交由|由)?(客服|管理员|主管|运营人员|财务|负责人|审批人|经办人)(?:手动|人工|手工)?(确认|处理|审批|复核|审核|关闭|取消)"
_DONE = re.compile(_HEAD + r"((?:用户|申请|订单|工单|表单|单据|报销单|审批单|退款单|预约|任务|记录)?(?:提交|保存|创建|登记|支付|受理|下单))成功" + _NEXT)
_IDENTIFIER = _MUST + r"(?:自动)?生成((?:申请|订单|流水|业务|工单|单据|凭证|支付|交易|受理|审批|预约|退款|任务)(?:编号|单号|号)|编号)"
_RECORD = (_MUST + r"(?:自动)?(?:记录|保存|写入|登记)(申请人|提交人|操作人|经办人|创建人|审批人|发起人|审核人)的?"
           r"(工号|员工编号|员工号|部门编号|部门名称|姓名|账号|用户编号)")


def _both(text: str, first: str, second: str) -> tuple[str, ...] | None:
    """两个结果同受前件约束，按第一项（单个捕获组）和第二项返回。"""
    if match := re.fullmatch(first + _JOIN + second, text):
        return match.groups()
    if match := re.fullmatch(second + _JOIN + first, text):
        *others, primary = match.groups()
        return primary, *others
    return None


def effect_claim(text: str) -> Claim | None:
    if not re.search(r"失败|通过|超时|成功", text):
        return None
    value = compact(text)
    if m := _FAILURE.match(value):
        if pair := _both(value[m.end():], _STOP + _SIDE_EFFECT, _NOTICE):
            effect, reason = pair
            if reason.startswith("“"):
                # 字面文案须按原文比对，保留内部空格和标点。
                literal = re.search(r"“([^“”\n\r]{1,64})”", text)
                if not literal or not literal[1].strip():
                    return None
                reason = literal[0]
            return Claim("failure", ((m[1] or "") + m[2] + m[3], effect, reason))
    elif m := _TIMEOUT.match(value):
        if pair := _both(value[m.end():], _STOP + "自动" + _AUTO_ACTION, _MUST + _MANUAL):
            return Claim("manual", (m[1], *pair))
    elif m := _DONE.match(value):
        tail = value[m.end():]
        if identifier := re.fullmatch(_IDENTIFIER, tail):
            return Claim("generate", (m[1] + "成功", "必须", identifier[1]))
        if record := re.fullmatch(_RECORD, tail):
            return Claim("identity", (m[1] + "成功", "必须", *record.groups()))
        if pair := _both(tail, _IDENTIFIER, _RECORD):
            return Claim("both", (m[1] + "成功", *pair))
    return None


def required_action(raw: str) -> tuple[str, tuple] | None:
    """单独的正向要求只参与矛盾识别，不能单凭反向规则推断成功后果。"""
    if not re.search("超时|失败|通过", raw):
        return
    value = compact(raw)
    if m := _TIMEOUT.match(value):
        event, target = m[1] + "超时", "自动" + _AUTO_ACTION
    elif m := _FAILURE.match(value):
        event, target = (m[1] or "") + m[2] + m[3], _SIDE_EFFECT
    else:
        return
    positive = r"(?:系统)?(?:仍|仍然|照常)?(?:必须|应当|应|须|需要|需|要)"
    tail = value[m.end():]
    if required := re.fullmatch(positive + "(" + target + ")", tail):
        return event + "是否" + required[1], (True,)
    elif target == _SIDE_EFFECT and (pair := _both(tail, positive + target, _NOTICE)):
        return event + "是否" + pair[0], (True,)
