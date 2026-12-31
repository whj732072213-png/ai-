"""从同一原句找可以相互核对的对象。只生成测试建议，不改原句或复核结论。"""
import re
from typing import NamedTuple


# 先区分文案、只读结果与业务动作。传入的句子已屏蔽引号内的示例。
_DISPLAY = re.compile(
    r"按钮(?:名|文字|标题|改为)|跳[转到至].{0,12}详情|文案|筛选|搜索框|字段名|提示语|列名|列头|"
    r"(?:显示|展示|查看|查询|新增|增加|导出).{0,14}(?:状态|时间|结果|进度|列|字段|详情|记录|提示|按钮|◇)|"
    r"(?:入口|按钮|记录|状态|进度|结果|时间).{0,6}(?:查看|展示|查询|显示|隐藏)"
)
_ACTION = re.compile(
    r"自动核销|(?:直接|手动|人工|自动|发起|触发|执行|提交|处理|允许|可|应|须|需|禁止|不得|不支持).{0,5}(?:退款|同步|放款)|"
    r"同步.{0,10}(?:至|到|给|外部)|(?:退款|同步|放款)(?:至|给|到|成功|失败|时(?!间)|后|前)|按.{1,8}(?:收费|收取)"
)
_SKIP = re.compile(
    r"(?:本次|本期|暂时?|仍|不再)?(?:不做|不涉及|不实现|不改(?!签)动?|不调整|不改变|不变更|不新增|不触发)|"
    r"(?:保持|保留|沿用)(?:原有|现有|原来|当前)|(?:流程|规则|逻辑|功能|行为)(?:仍然?|保持)?不变|不在(?:本期|此次|本次|范围)|不纳入(?:本期|此次|本次)"
)
_STOP = re.compile(r"禁止|不得(?![高低大小于超])|不允许|不支持|不再|不自动|无需|暂停|停止|不执行|不发起|不应(?!超过)|不可|不向|不对|无权|不能|不用")


_REFUND_READ = re.compile(
    r"(?:查阅|查看|查询|浏览|检索|导出|下载|只读).{0,16}退款(?:单|记录|明细|申请|信息|详情|报表|数据|历史|进度|结果|凭证)?|"
    r"退款.{0,12}(?:仅|只)(?:能|允许|可|支持)?(?:查阅|查看|查询|浏览|检索|导出|下载)"
)
_TRANSFER = re.compile(r"(?:发起|办理|执行|申请|提交|触发|主动|自动|原路|实际|直接).{0,5}(?:退款|放款|出款)|退款(?:给|至|到|后)")


def refund_view(part: str) -> bool:
    return bool(_REFUND_READ.search(part) and not _TRANSFER.search(part) and not _SKIP.match(part))


def refund_views(lines: list[str]) -> list[str]:
    return [part for line in lines for part in re.split("[，,；;]", line) if refund_view(part)]


def display_only(text: str) -> bool:
    if refund_view(text):
        return True
    if re.search(r"(?:仅|只)(?:新增|增加|展示|显示|改|修改|调整|查看|查询)", text) and _DISPLAY.search(text):
        return not re.search(r"(?:点击|确认)后.{0,8}(?:发起|提交|自动|执行)", text)
    if re.search(r"(?:展示|新增|显示|查看|导出|增加).{0,16}(?:同步|退款)(?:时间|进度|状态|结果)", text):
        return not re.search(r"同步至|同步到|接收端|外部|第三方", text)
    return bool(_DISPLAY.search(text) and not _ACTION.search(text))


def active_parts(lines: list[str]) -> list[str]:
    """单独看逗号两侧，避免在『只展示 X，实际执行 Y』中把 X 也拿去执行。"""
    actions = []
    for line in lines:
        # “原订单退款由甲发起，本次改为……”仅在同句有明确替代时略去旧动作。
        line = re.sub(
            r"^原[^，,；;]{1,32}退款由[^，,；;]{1,20}发起[，,]\s*(?=(?:本次|本期|现)改为[^，,；;]{1,32}退款)", "", line,
        )
        # 保留金额分组里的逗号，免审条件不能被切成一条独立的退款动作。
        for part in re.split(r"[，;；]|(?<!\d),|,(?!\d)", line):
            part = part.strip()
            if part and not (_SKIP.search(part) or display_only(part)):
                actions.append(part)
    return actions


def amount_review(text: str) -> bool:
    return bool(
        re.search(r"\d\s*元", text)
        and re.search(r"免审|审批|审核|复核", text)
        and not (display_only(text) or _SKIP.match(text))
    )


def sync_actions(parts: list[str]) -> list[str]:
    """『同步关闭待办』与『同步至仓库』含义不同，触发方式也必须属于有效动作。"""
    return [
        part for part in parts
        if "同步" in part
        and not (_STOP.search(part) or re.search(r"(?:关闭|取消).{0,6}同步", part))
        and (
            re.search(r"同步.{0,10}(?:至|到|给)|接收端|外部|第三方|跨系统|跨平台|上下游", part)
            or re.search(r"手动同步|自动同步|定时同步|实时同步|触发同步|执行同步|同步(?:用户|员工|订单|库存|信息|凭证|记录|文件|数据)", part)
            and not re.search(
                r"(?:导出|文件|报表|下载).{0,30}同步|同步(?:释放|扣减|扣除|退还|返还|变更|关闭|取消|更新|记录|展示|保存|显示|删除|回收|处理|提交|写入|生成|修改|完成)",
                part,
            )
        )
    ]


def access_check(line: str) -> bool:
    """对象与权限动作必须同句。权限回收、操作人和查询按钮本身不代表存在越权分支。"""
    line = line.replace("权限回收", "")
    return bool(
        not excluded(line)
        and re.search("查看|导出|下载|可见|访问|可读|审批权|拥有.{0,16}权限|具有.{0,16}权限", line)
        and re.search("可读|可见|仅|只能|本人|权限|角色|审批权|可(?:以)?(?:查看|导出|下载|访问)|无权|授权|其他人", line)
        and re.search("权限|本人|角色|审批权|管理员|员工|用户|访客|经理|HR|无权|授权|其他人|同事", line)
    )


def registration(lines: list[str]) -> str:
    """仅取带有登记校验动作的原句。待入职、入职名单及入职时的编制检查均不补造建档条件。"""
    return next((line for line in lines
                 if re.search(r"入职登记(?:时[，,]?)?(?:系统)?(?:必须|须|应|需|需要)?(?:校验|检查|核对|验证)", line)
                 and not (excluded(line) or display_only(line))), "")


def arrival(lines: list[str]) -> str:
    return next((line for line in lines
                 if re.search(r"入职(?:当日|当天|日)[^。]{0,45}(?:创建|建立|生成)(?:员工|人员)?档案", line)
                 and not (excluded(line) or display_only(line) or _STOP.search(line))), "")


def exchange(lines: list[str]) -> bool:
    # 未兑换或核销只是状态条件。不能仅凭两个动词要求核销一张船票。
    return any(
        "票" in line
        and re.search(r"兑换.{0,28}(?:自动|触发|系统).{0,8}核销", line)
        and not (display_only(line) or _SKIP.match(line))
        and not re.search(
            r"(?:关闭|不再|不得|无需|禁止|不应|暂停|取消|不允许|不支持|停止|不可|不用).{0,6}核销|不自动核销", line
        )
        for line in lines
    )


def refund_limits(parts: list[str]) -> tuple[bool, bool]:
    """受限分支与正向动作可共存。按分句识别，避免一个禁止项使所有业务都能退款。"""
    limited = direct = False
    for part in parts:
        if not re.search("退款|放款|退回.*款", part.replace("不退款", "")):
            continue
        # 核准金额、审核申请或核对费用，并未要求新建退款或放款。
        if (re.search(r"审批|审核|核准|申请额|自动核算|办理意见", part)
                and not _TRANSFER.search(part) and not _STOP.search(part)):
            continue
        if re.search(r"退款(?:已)?(?:失败|到账|成功|状态|时间|记录|结果|进度|明细|回执)", part) and not re.search("发起退款|执行退款|自动退款|允许退款", part):
            continue
        # “退款金额小于 X 元免审”约束审核路径，免审不等于允许放款。
        if amount_review(part) and not re.search(r"(?:发起|实际|触发|主动|自动|允许|执行|禁止|不得)(?:申请)?(?:退款|放款)", part):
            continue
        if _STOP.search(part) or re.search(r"不退|拒绝|禁止|仅限|只允许|只能由|仅允许|不得主动|限制", part):
            limited = True
        else:
            direct = True
    return limited, direct


class Observation(NamedTuple):
    label: str
    expected: str
    data: str
    question: str
    check: str


# 一条澄清可以支持不同操作和反例。共用问题原文，预览仍按完整文本去重，不合并用户答复。
OPERATOR_HISTORY = "换人从旧页重复操作，保留首次经办人和时间还是追加记录？怎样区分代办和本人？"
TICKET_REPLAY = "同单多票时如何逐票核对核销状态？按什么标识归并原回执和补发回执？"
TICKET_REFUND = "本票核销尚未确认时，退款申请如何受理和审批？何时允许实际放款，有哪些例外？"
BALANCE_SCOPE = "尾款主动退款的限制适用于哪些发起方？代办、自动退回和异常冲正分别怎么处理？"
DUE_TIME = "恰好到期完成时如何计费？完成、到账和通知跨档时，按哪个时点判断？"
QUOTA_WRITE = "争用最后一份配额时如何提示冲突？修正后重提如何保留另一人的修改？"
TRANSFER_RETRY = "同批有旧单已取消却没建成新单，恢复旧单还是续建？重试按什么标识跳过成功项？"


def penalty_charge(text: str) -> bool:
    """账本扣收必须有正向动作。展示计费明细不触发扣款或重跑任务。"""
    return bool(re.search("违约金|滞纳金", text)
                and re.search("扣|收取|加收|缴纳|计收|征收|罚款", text)
                and not re.search("免收|豁免|不扣|不收|免扣|不计收|展示|查询|列出|只读|明细|历史", text)
                and not (display_only(text) or excluded(text) or restricted(text)))


def transfer_batch(s: str) -> bool:
    return bool(re.search("批量|批转", s) and re.search("转换|换单|重建|更换", s)
                and re.search("订单|单据|工单", s) and re.search("取消|撤销|作废", s)
                and re.search("生成|创建|重建", s) and not restricted(s))


_APPROVAL_KEY = r"(?:按|以|依据)(?:审批|审核)单(?:编)?号(?:防重|去重)"
_REPEAT = r"同一(?:审批|审核)(?:事件|通知)(?:重复投递|重复送达|重发|重放)"
_RESOURCE = r"(?:同一)?(?:库存池名额|库存名额|库存|名额)"
_ONCE = r"(?:只允许|只能|仅能|仅允许|仅|只)释放一次"
_KEYED_RELEASE = re.compile(
    rf"{_REPEAT}[，,]?{_ONCE}[，,]{_APPROVAL_KEY}|"
    rf"(?:{_REPEAT}|(?:审批|审核)通过后)[，,]{_APPROVAL_KEY}[，,]{_RESOURCE}{_ONCE}|"
    rf"(?:{_RESOURCE}释放|释放{_RESOURCE})[，,]?{_APPROVAL_KEY}"
)
_RELEASE_TRIGGER = re.compile(
    r"(?P<when>审批通过|审核通过|退单完成|退款到账|出款成功)(?:时|后)[，,]?"
    r"(?:系统)?(?:自动流转执行对应[^，,]{1,12}单并|退票并)?(?:同步|立即|自动)?(?:释放|归还)"
)


def comparison_parts(raw: str) -> list[str]:
    """仅定位同一原句中的对照动作。不拆证据，不把引文、括注或带限定的后半句独立授权。"""
    from app.requirement.preparation import _mask

    raw = raw.rstrip("；;").rstrip()
    if not ("；" in raw or ";" in raw):
        return [raw]
    masked = _mask(raw)
    if re.search(r"仅当|仅在|仅适用|只有|如果|除非|否则|示例|举例|待确认|文案|以下|[：:]\s*$", masked):
        return [raw]
    parts = []
    start = depth = 0
    for i, char in enumerate(masked):
        if char in "（(【[":
            depth += 1
        elif char in "）)】]":
            depth -= 1
            if depth < 0:
                return [raw]
        elif not depth and char in "；;":
            parts.append(raw[start:i].strip())
            start = i+1
    parts.append(raw[start:].strip())
    return parts if not depth and all(parts) else [raw]


def _release_target(raw):
    from app.requirement.preparation import _mask

    action = _mask(raw)
    trigger = _RELEASE_TRIGGER.search(action)
    if not trigger or excluded(action) or restricted(action) or display_only(action):
        return None
    resource = raw[trigger.end():].strip()
    match = re.fullmatch(r"((?:该订单所占用的|订单当前占用的)?库存池(?:名额|配额|房量))(?:[，,]不等退款到账)?", resource)
    if not match:
        return None
    scope = raw[:trigger.start()].rstrip("，, ")
    return scope, match[1], trigger["when"].replace("审核通过", "审批通过")


def release_time_conflicts(rows):
    """只有相同条件、相同释放对象才比较时点。保留原文里的编号、人员和退票范围。"""
    by_scope = {}
    for row in rows:
        actions = [_release_target(part) for part in comparison_parts(row.description)]
        if not all(actions):
            continue
        for scope, resource, when in actions:
            by_scope.setdefault((scope, resource), {}).setdefault(when, []).append(row.id)
    for (scope, resource), triggers in by_scope.items():
        if len(triggers) > 1:
            yield {"question": f"{scope}在{'、'.join(sorted(triggers))}中哪个时点释放{resource}？请确认是否有不同适用条件。",
                   "requirement_ids": sorted({i for ids in triggers.values() for i in ids})}


def releases(lines: list[str]) -> list[str]:
    return [s for s in lines if re.search("退款|退票|退单", s) and re.search("释放|归还", s)
            and re.search("库存池|额度池|资源池", s) and not (excluded(s) or restricted(s) or display_only(s))
            and not re.search("不释放|不归还|暂缓释放", s)]


def release_question(lines: list[str]) -> str:
    # 不从支付、发货或其他回调继承防重键。存在不同说法时保留追问。
    keys = [s for s in lines if "释放" in s and re.search("防重|去重|幂等", s)]
    known = bool(keys) and all(_KEYED_RELEASE.fullmatch(s) for s in keys)
    retry = "同一审批单含多条明细时如何区分？" if known else "重试依据哪个编号防重？"
    targets = releases(lines)
    if not targets:
        return "关联操作中途失败时，何时恢复可用量？" + retry
    if not all(_RELEASE_TRIGGER.search(s) for s in targets):
        return "释放依赖审批通过、退单完成还是出款成功？下游失败时如何回补？" + retry
    return "已释放后下游受理失败，由谁回补、如何确认回补完成？" + retry


# 付款状态可以是操作的前置条件。“未支付定金”中的“付定金”不能用作正向收费指令。
_PAY_STATE = re.compile(
    r"(?:未|没(?:有)?|已|待)(?:支付|付(?:清|款)?|到账)|"
    r"(?:未|没(?:有)?|已|待)(?:缴|交)(?:清|纳)?(?:[定订押]金|保证金|[\u4e00-\u9fa5]{0,3}[款费])|"
    r"(?:付款|支付)(?:前|成功|后|完成|失败)|(?:定金|订金|尾款|全款)(?:尚未|到账|付清|未结)"
)
_LIMIT = re.compile(r"禁止|不能|不可|不得|不允许|不支持|方可|才(?:允许|能|可)|限制|仅在|不予")
_DOWNSTREAM = re.compile(r"提交|入住|交车|退票|出票|开票|发货|发运|退款|下载|核销|验票|改签|退订|交付|领券|取件|办理")
_PRICE_CHANGE = re.compile(
    r"(订单金额|票价|单价|价格|服务费|运费|手续费|房价|售价)\s*(?:从|由)\s*"
    r"(\d{1,10}(?:\.\d{1,4})?)\s*元\s*(?:改为|改成|调整[为至]|[上下]调至|调[高低]至|变更为)\s*"
    r"(\d{1,10}(?:\.\d{1,4})?)\s*元"
)


def price_changes(text: str) -> list[re.Match[str]]:
    """限额变更仍交给数值边界。展示文字、退款与账务调账不能推断为商品调价。"""
    if display_only(text) or amount_review(text) or _SKIP.match(text) or re.search(
        r"不调整|不修改|不改变|文案|按钮|门槛|上限|下限|限额|最低|最高|阈值|退款|退回|冲正", text
    ):
        return []
    return list(_PRICE_CHANGE.finditer(text))


def compare_payments(parts: list[str]) -> bool:
    # 必须明示不同付款方式，不从一笔定金推定另有全款用户。
    active = [part for part in parts if not (_STOP.search(part) or re.search("未付|未支付|未缴|待付", part))]
    return any(re.search("付全款|全款支付|一次性付清", part) for part in active) and any(
        re.search("(?:付|交|缴)(?:定金|订金)|分期|分阶段", part) for part in active
    )


def _payment_gate(text: str) -> bool:
    # 支付与限制必须出现在同一条业务条件里，后半句针对其他字段的禁止不算。
    for clause in re.split("[；;]", text):
        if display_only(clause):
            continue
        for state in _PAY_STATE.finditer(clause):
            limit = _LIMIT.search(clause, state.end(), state.end() + 16)
            if not limit:
                continue
            # 允许“未付，仍不得…”，不把逗号后另一个主语的限制归给付款。
            between = clause[state.end():limit.start()].strip()
            if re.search("[，,]", between) and not re.fullmatch(r"[^，,]*[，,]\s*(?:则|仍|也|依然|仍然)?", between):
                continue
            if _DOWNSTREAM.search(clause, limit.end(), limit.end() + 10):
                return True
    return False


def name_length_limit(line: str) -> bool:
    return bool(re.search(r"(?:名称|命名|文字|备注|标题)[^，,；;]{0,15}(?:字符|个字|字节)", line))


def retry_blocked(line: str) -> bool:
    return bool(re.search(
        r"(?:不支持|禁止|不能|不可|不得|无需|不允许|不再)(?!超过)[^，,；;]{0,8}(?:调减|调低|调整|重试|重新|再保存|再次提交)", line
    ))


def quota_retry(line: str) -> str:
    """带纠正步骤的超限场景需要在同一条用例里复核两次保存。"""
    if (not re.search("库存池|配额|房量|容量", line) or not re.search("超配|超限|超额", line)
            or not re.search("调减|调低|降低|下调|减少|修正", line)
            or not re.search("重试|重提|再次|重新|再保存|再提交", line) or retry_blocked(line)):
        return ""
    other = "其他房型" if re.search("房型|房量", line) else "对照对象"
    return f"记录超配时的提示、保存结果和分项原值。只调低最后一项使合计回到上限内，再保存并重开，核对合计、提示和{other}的原值。"


def observations(lines: list[str], *, review_state: bool):
    """聚合、精度、配额和状态对照。只发出命中当前条件的方向，不默认业务承诺。"""
    # 排除仅改文字的句子和被明确保留或禁止改动的部分。状态门槛本身仍值得检查。
    actionable = [
        line for line in lines
        if not _SKIP.match(line)
        and not re.search(r"(?:不支持|禁止|无需|不允许)(?:修改|调整|维护|设置)|只改(?:名|文案)|仅调整名称", line)
        and not (re.search(r"文案|名称|按钮名|表头|列名", line) and display_only(line))
    ]

    def match(subject, condition):
        return any(re.search(subject, line) and re.search(condition, line) for line in actionable)

    if any(_payment_gate(line) for line in actionable):
        yield Observation(
            "保持角色和业务条件相同，只切换付款状态",
            "分别用未付、已付和到账状态延迟的样本尝试原文中的操作。对照提交结果与后续记录，核实受限路径没有实际办理。",
            "准备付款状态不同的同类测试单据，保留付款明细、到账回执和操作前状态。",
            "付款以哪个系统哪个时点为准？付款条件满足后，还有哪些限制会影响放行？",
            "逐笔核对付款状态与处理记录，检查受限时是否存在额外写入、到账延迟时是否被错误放行。",
        )
    if any(amount_review(line) for line in actionable):
        yield Observation(
            "固定申请人和业务类型，按金额核对审批路径",
            "对照每种金额条件下的送审状态、审批人和记录数，另查免审分支有无误建待办。审批结果与业务是否已执行分开核实。",
            "准备相同业务类型、不同金额的隔离申请，留存初始状态和审批记录。",
            "按哪笔金额决定是否送审？改价、拆单或重提后，原审批与新待办怎样处理？",
            "按申请编号回查审批记录、待办和实际处理结果，逐个检查金额条件和适用对象。",
        )
    prices = []
    for line in actionable:
        for change in price_changes(line):
            subject = re.split("[，,；;、]", line[:change.start()])[-1].strip()
            name = subject if len(subject) <= 12 and "◇" not in subject else ""
            field, old, new = change.groups()
            prices.append(f"{name}{field}{old}元改为{new}元")
    distinct = list(dict.fromkeys(prices))
    for detail in distinct[:4]:
        yield Observation(
            f"对照新旧订单的计价记录 · {detail}",
            "同一商品分别在生效前后下单，回查单价、应付和计价明细。重开旧单并模拟后续修改，核对适用价格。",
            "准备改价前已创建的未结单、已结单和生效后新单，保留价格配置与各单原始计价快照。",
            "以创建、确认还是支付时间划分新旧订单？旧单在生效后修改或补付，沿用哪一版价格？",
            "对照生效前后的计价依据、订单明细与最终应付，检查历史单据有没有被意外重算。"
            + ("调价对照仅列前四项，请按原文补齐其余项。" if len(distinct) > 4 else ""),
        )
    if match("汇总|分组统计|合计金额", "定金|预付|实收|金额|账款|应收|费用|收入"):
        yield Observation(
            "分组汇总与逐笔明细对账",
            "同一对象跨两组，再向其中一组加入另一对象。逐组核对明细合计、总额以及未变组，排查重复和漏计。",
            "准备两组不同金额的脱敏明细，保留分组标识、状态和单笔流水。",
            "按哪个标识和时点分组？未到账、已撤销或已退回的金额是否计入？",
            "按分组键独立加总，核对变更前后仅目标组发生预期变化。",
        )
    if any(re.search("配额|库存池|容量|物理房量|总量|池.{0,16}池", line)
           and re.search("超配|超过|总和|之和|总计|合计|上限", line) and not name_length_limit(line) and not retry_blocked(line)
           for line in actionable):
        yield Observation(
            "分项都合法，合计刚好用完或超出一份",
            "其他分项不动，只调整最后一项。分别构造合计差一份、刚好达到和超出上限，重开核对保存结果、剩余量及原值。"
            + next(filter(None, map(quota_retry, actionable)), ""),
            "保留同一对象的总容量与两个分项初值。用另一对象作对照，另备两份同时编辑的快照。",
            QUOTA_WRITE,
            "重新加总所有分项，核对实际可用量、保存失败后的旧值和并发写入结果。",
        )
    if match("库存|名额|可用量|占用量|库位", "释放|占用|对调|调换|换房|调配|调拨|升舱|改房型"):
        yield Observation(
            "按原对象逐笔核对占用与释放",
            "记录动作前后的原库存占用、可用量和变动记录。按同一业务编号核对关联项，重复操作后检查是否多释放或多占用，另查其他对象。",
            "准备不同归属的两笔隔离记录，保存所属分组、占用明细、可用量及关联单号。",
            release_question(lines),
            "逐笔核对库存与操作记录，检查中断或重复处理有无旧占用残留和额外释放。",
        )
    if review_state or match("审批|审核", "仅|只可|入口|按钮|待审|已驳回"):
        yield Observation(
            "同一单据在状态切换前后能做什么",
            "用同一账号对照待审和已处理单据。查入口、详情和返回列表后的状态，再刷新审批前打开的旧页，检查是否重复处理。",
            "准备同类型不同状态的两张隔离单据，另保留一页未刷新的详情。",
            "哪些角色可以查看已处理单据的原结果？",
            "按单号核对审批记录、当前状态与可用操作，单独确认历史页面不会多记一次。",
        )
    if match("核销|签到|签收|点名", "经办人|操作人|处理人|操作员|签收人"):
        yield Observation(
            "相邻两行只处理其中一行",
            "选择相邻且显示名称相近的对象，只操作其中一个。切换筛选并刷新，核对业务标识、经办人、时间和对照行原状态。",
            "准备两行同名不同编号的隔离记录和两个可区分的演练账号。",
            OPERATOR_HISTORY,
            "按对象编号核对记录归属、时间和经办人，排除按列表行号误写。",
        )
    if match("脱敏|打码|遮挡|掩码|隐藏|屏蔽|不可见|不展示", "身份证|证件|电话|手机号|邮箱|联系方式|银行卡"):
        yield Observation(
            "核对展示和导出中的敏感字段",
            "仅用合成标记值，按原文核对脱敏位置。若包含导出，检查文件列、单元格和副本中有无多余原值。",
            "使用可辨认的虚构标记，准备空值及不同长度的样本，不使用个人资料。",
            "不同角色的可见范围相同吗？短值、空值和历史文件如何处理？",
            "独立检查可见结果与导出文件中的字段，避免只在页面遮挡原值。",
        )
    # 支持同稿中的不同精度。同一精度复用方向，不替业务选择截断还是舍入。
    precisions = {}
    for line in actionable:
        if display_only(line):
            continue
        for part in re.split(r"[；;]", line):
            if _SKIP.search(part):
                continue
            zero = re.search(r"(?:填|为|输入|取值)\s*0(?![.\d])|(?:零|0)\s*(?:元)?(?:表示|免|不收)", part)
            for found in re.finditer(r"(?:最多|支持|保留|上限|精确到|允许|限制|不超过)\s*(\d{1,2})\s*位小数", part):
                places = int(found[1])
                precisions[places] = bool(zero) or precisions.get(places, False)
    for places, zero in list(precisions.items())[:4]:
        yield Observation(
            f"按 {places} 位小数保存并回读" + ("，区分零和未填" if zero else ""),
            f"分别填入小数部分为 {places} 位和 {places+1} 位的数，末位取非零。回读保存值并对照实际使用值。"
            + (f"示例值 0.{'0' * (places - 1)}1 和 0.{'0' * places}1。" if 0 < places <= 8 else "")
            + ("另查 0 和空值是否被当成同一个值。" if zero else ""),
            f"准备 {places} 位小数和多一位的相邻样本，记录原始输入、显示值和实际使用值。",
            "超出精度时应拒绝、截断还是舍入？展示精度与计算精度如何区分？",
            f"按 {places} 位小数的条件核对输入、保存、回读和实际计算，避免只检查输入框显示。",
        )
    if match(r"按.{0,15}\d+(?:\.\d+)?\s*[%％]", "收费|手续费|扣除|收取|费用|计费|违约金"):
        yield Observation(
            "固定费率，改变计算基数",
            "保持原文费率不变，替换用于计费的金额，独立算出未舍入结果，回查明细和总额。",
            "选取一笔结果可整除和一笔会产生尾差的模拟金额，保留原金额和各项明细。",
            "按哪个基数计算？在哪一步按什么精度处理尾差？",
            "用相同基数独立复算并核对实际扣收金额和重复处理情况。",
        )


def price_difference(lines):
    """改签和不退差价必须来自同一条有效要求。禁止改签不会产生正向收款建议。"""
    return any(
        "改签" in line and re.search("补差|多补|补收", line) and re.search("不退款|不退差价|差价不退", line)
        and not (display_only(line) or _SKIP.search(line))
        and not re.search(r"禁止|不支持|不得|不允许|不可|不再|不能|关闭|取消改签|只改|文案|提示语", line)
        for line in lines
    )


def excluded(line: str) -> bool:
    return bool(_SKIP.match(line) or re.search("只改|文案|提示语|按钮名|列名", line))


def restricted(part: str) -> bool:
    return bool(_STOP.search(part))
