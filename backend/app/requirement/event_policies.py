"""显式事件与相邻限定。角色、时钟起点、退款对象、回调标识和批次范围保留原值。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact


class EventPolicy(NamedTuple):
    kind: str
    parts: tuple[str, ...]


_ROLE = r"(?:经销商|分销商|代理商|平台|运营|商家|财务|客服|管理员|供应商|渠道方|门店|买家|会员|用户|客户|乘客|旅客|申请人)"
_TIME = r"([1-9]\d{0,3})(秒|分钟|小时)"
_KEY = r"(?:支付流水|渠道流水|交易流水|交易号|支付流水号|渠道流水号|支付单号|交易流水号)"
_BLOCK = re.compile(rf"(?:改版后|新规下|本期起)?({_ROLE})(?:不得|禁止|不允许)(?:主动)?发起(尾款|定金|订单|票款)退款")
_DELEGATE = re.compile(
    rf"(?:仅当|仅|只有)(航次被征用|航次取消|航班取消|活动取消|班次取消|列车停运|订单取消)"
    rf"(?:且|并且)(?:经)?({_ROLE})(审批|审核|复核)通过时,?({_ROLE})(?:才)?(?:可|可以|允许)代办(?:退款)?"
)
_BENEFIT = re.compile(r"(优惠券|代金券|抵扣券|积分)不(?:退回|返还|退还)不等于不(?:能|允许|可以)退款")
_RETURN = re.compile(r"(部分退货|部分退款)(?:只|仅)退(?:回)?(?:该|所退)(商品|物品)的?实付金额,(运费|配送费|包装费|手续费)不退(?:回)?")
_REPLAY = re.compile(rf"同一(订单|交易)(?:下)?同一({_KEY})的?成功(回调|回执)(?:重复到达|重复投递|重放)(?:时)?(?:只|仅)(?:记|入账|记账)(?:一|1)笔")
_DISTINCT = re.compile(r"不同(订单|交易)(?:即使|即便)?金额相同(?:时)?(?:也)?(?:不得|不允许|不能)合并")
_SEQUENCE = re.compile(r"(?:首次|第一次)(回调|回执)失败[,、](?:第二次|再次)成功时(?:记账|入账)(?:一|1)次")
_LATE = re.compile(r"成功(?:之后|后)迟到的失败(回调|回执)(?:不得|不允许|不能)(?:把|将)(订单|支付单|交易)(?:改回|变回|回退到)(未支付|未付款|待支付)")
_BATCH = re.compile(r"批量(换船|换班|改签|换票|改期|换航班)(?:只|仅)处理已(付款|支付)且未(登船|登机|检票|入场|乘车)的(乘客|订单|旅客|游客)")
_SKIP = re.compile(r"已(登船|登机|检票|入场|乘车)的?(?:订单|乘客|旅客|游客)(?:跳过|不处理)")
_SINGLE = {
    "deadline": re.compile(
        rf"(?:现改为|现调整为|改版后|调整为|要求|应在|须在|必须在){_TIME}内(?:完成)?(核销|入账|出票|对账|确认支付|发货),"
        r"(?:超时|逾期)(?:仅|只)(告警|报警|提醒|通知),(?:不|不得|禁止)自动(退款|取消订单|关单)"
    ),
    "closing": re.compile(rf"(下单|订单创建|提交订单)后{_TIME}内未(支付|付款)(?:则|时)?自动(关单|关闭订单|取消订单)"),
    "appeal": re.compile(
        rf"(关单|订单关闭|取消订单|订单取消)后{_TIME}内(?:允许|支持)({_ROLE})(申诉|申请复核|申请仲裁),"
        r"(?:但)?(?:不得|不允许|不能)(?:恢复|重新)(库存占用|占用库存|名额占用)"
    ),
    "unchanged": re.compile(r"(定金|尾款|首款|预付款|运费|服务费)(退款|收费|计费)?规则(?:保持)?不变"),
    "original": re.compile(r"(?:已确认|新规要求)?(退票|退款|退货退款|取消退款)(?:必须|须|应|要求)(?:按)?原路(?:退回|退还|退款)"),
    "retry": re.compile(r"部分失败(?:时|后)?(?:允许|可以|支持)(?:只|仅)重试失败项,成功项(?:不得|不能|不允许)重复(出票|扣款|发货|退款|发券|入账)"),
}
_PAIR = {
    "agency": (_BLOCK, _DELEGATE),
    "refund": (_BENEFIT, _RETURN),
    "receipt": (_REPLAY, _DISTINCT),
    "sequence": (_SEQUENCE, _LATE),
    "batch": (_BATCH, _SKIP),
}


@pure_line
def event_policy(raw: str) -> EventPolicy | None:
    if len(raw) > 220 or re.search(r"\n\s*\n|\d\s+\d", raw):
        return None
    text = compact(raw)
    for kind, pattern in _SINGLE.items():
        if match := pattern.fullmatch(text):
            return EventPolicy(kind, match.groups(""))
    left, *rest = re.split("[。;]", text, maxsplit=1)
    for kind, (prefix, suffix) in _PAIR.items():
        if not (first := prefix.fullmatch(left)):
            continue
        if not rest:
            if kind in ("agency", "receipt", "sequence", "batch"):
                return EventPolicy(kind, first.groups())
            return None
        if not (last := suffix.fullmatch(rest[0])):
            return None
        if kind in ("receipt", "sequence") and first[1] != last[1]:
            return None
        if kind == "batch" and first[3] != last[1]:
            return None
        if kind == "agency" and first[1] == last[4]:
            return None
        return EventPolicy(kind, first.groups() + last.groups())
    if item := _RETURN.fullmatch(text):
        return EventPolicy("refund", ("", *item.groups()))
    return None


def linked_event(first, second):
    left, right = compact(first), compact(second)
    for kind, (prefix, suffix) in _PAIR.items():
        if not prefix.fullmatch(left):
            continue
        if (suffix.fullmatch(right)
                or kind == "agency" and re.match(r"^(?:仅|只有|除非|但|不过|例外|特殊情况)", right)
                or kind == "batch" and re.match(r"^(?:已|未).{1,12}(?:跳过|不处理|除外)", right)):
            return "paired" if event_policy(first + "。" + second) else "uncertain"
    return None


def event_dimensions(policy):
    p = policy.parts
    if policy.kind == "deadline":
        yield p[2] + "的时限及超时处理", p[:2] + p[3:]
    elif policy.kind == "agency":
        yield p[0] + "发起" + p[1] + "退款", (False,)
        if len(p) > 2:
            yield p[-1] + "代办" + p[1] + "退款的条件", p[2:-1]
    elif policy.kind in ("closing", "appeal"):
        yield p[0] + ("后自动关闭" if policy.kind == "closing" else "后的申请期限"), p[1:3]
    elif policy.kind == "receipt":
        yield p[0] + "成功" + p[2] + "的重复识别", (p[1],)
    elif policy.kind == "batch":
        yield "批量" + p[0] + "的筛选范围", p[1:4]
