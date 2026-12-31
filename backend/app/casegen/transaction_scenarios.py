"""按同一业务对象核对收退、订单转换、回执和定时同步。只匹配带齐条件的完整分句。"""
import re
from collections.abc import Iterator
from decimal import Decimal

from app.casegen.scenario import Example
from app.requirement.payment_terms import CREATE, payments

_CHANGE = re.compile(r"(?:订单(?:可|可以)?(?:进行)?)?改签[（(](?:补差价|补收差价)[，,、]?(?:不退款|不退差价)[）)]")
_DEPOSIT = r"定金(?:超时|逾期)(?:且)?未完成下单(?:时)?扣除阶梯违约金"
_BALANCE = r"尾款(?:不支持|不允许|禁止)(经销商|分销商|代理商)主动(?:申请)?退款"
_REFUND = re.compile(r"退款[（(]区分定金与尾款[，,]" + _DEPOSIT + r"[，,]" + _BALANCE + r"[）)]")


def _payments(raw: str) -> Iterator[Example]:
    identities = payments(raw)
    if (not identities or len({claim.actor for claim in identities}) != len(identities)
            or any((claim.mode == "定金") != claim.first for claim in identities)):
        return
    setup = "在隔离环境固定商品、数量和币种，准备独立的下单账号与模拟收款账本。记录下单前清单。"
    if CREATE.match(raw):
        yield Example(
            "下单后按提交记录查找新订单", "state_transition", setup, {"样本": "一次有效提交", "对照": "另一账号"},
            ["提交一份有效订单，保存发起人、提交标识、金额和时间。",
             "离开提交页，从订单清单按标识回查生成订单的编号、归属和明细，另查对照账号。"],
            raw, "下单后可查到本次生成的订单，订单归属和明细与该次提交相符。",
        )
    for basis, actor, _, mode in identities:
        data = {"下单身份": actor, "订单金额": "100.00"}
        if mode == "全款":
            yield Example(
                f"{actor}下单按全款收取", "positive", setup, data,
                [f"用{actor}下单，核对结算页应付全款 100.00 元，以模拟收款完成支付。",
                 "按订单编号重开支付明细，独立加总有效实收流水，核对未付额。"],
                basis, f"{actor}付全款，实收与订单金额 100.00 元一致，未付额为 0。",
            )
        else:
            yield Example(
                f"{actor}下单首先收取定金", "state_transition",
                setup + "从独立配置读取本单有效定金，无法取得时先记录阻塞。",
                {**data, "定金": "按当前演练配置读取，须能与全款区分"},
                [f"用{actor}下单，记录试算金额，仅完成第一笔模拟支付，暂不付尾款。",
                 "按订单编号重开详情，对照定金配置、第一笔实收流水和未付余额。"],
                basis, f"{actor}先付定金。首款应等于配置的定金，未付余额应为 100.00 元扣除定金后的差额。",
            )


def _changes(raw: str) -> Iterator[Example]:
    original = Decimal("100.00")
    for label, delta in (("涨价", 1), ("同价", 0), ("降价", -1)):
        price = original + Decimal(delta) / 100
        due = max(Decimal("0.00"), price - original)
        outcome = (f"仅补收 {due} 元，独立账本的实收差额与应补一致。" if delta > 0
                   else "本次无应补差价，也没有退款流水。零元单据和差额记账方式单独记录。")
        yield Example(
            f"改签{label}至 {price} 元的差额", "boundary",
            "在隔离环境准备一张已付清的可改签订单。示例按分计价，其他精度按最小计价单位替换，并隔离其他费用。",
            {"原价": str(original), "新价": str(price), "应补": str(due)},
            [f"保留原价 {original} 元的支付快照，改签至 {price} 元，记录试算的应补差价与改签编号。",
             "完成模拟改签，按原单和改签单分别重查收款、退款流水，独立计算新旧价格之差。"],
            raw, outcome,
        )


def _deposits(raw: str) -> Iterator[Example]:
    setup = ("在隔离时钟准备三个独立定金单。先取得有效的截止时刻、计时精度、阶梯费率表和计费基数。"
             "缺少任一项先记录阻塞，不自行设定时限或费率。")
    for when, state, label in [
        ("超时一刻度", "未完成", "超时且未完成下单"),
        ("到期前一刻度", "未完成", "未超时且未完成下单"),
        ("超时一刻度", "到期前已完成", "到期前已经完成下单"),
    ]:
        applies = when.startswith("超时") and state == "未完成"
        yield Example(
            "定金扣费条件 · " + label, "boundary" if state == "未完成" else "negative", setup,
            {"观察时刻": when, "下单状态": state, "付款阶段": "定金"},
            [f"支付模拟定金，保持下单状态为{state}，将演练时钟移至{when}，运行一次模拟结算。",
             "按同一笔定金回查下单完成时间、扣费明细和账本。记录实际触发条件，另记其他扣费原因。"],
            raw,
            ("超时且未完成下单，应按阶梯扣除违约金。按费率表独立复算所在档位及金额，并与流水逐笔核对。"
             if applies else "本例未同时满足超时和未完成下单两个条件，不应按此条扣阶梯违约金。"),
            "恰好截止时如何判定超时？各档分界、基数和舍入方式如何确定？" if applies else "",
        )


def _balance(raw: str, actor: str) -> Example:
    return Example(
        f"{actor}主动退尾款的受理与出款", "permission",
        "在隔离环境准备已付尾款的订单，保存同一订单的申请清单和模拟账本快照。另备定金单、不同角色对照。",
        {"身份": actor, "付款阶段": "尾款", "发起方式": "主动"},
        [f"以{actor}身份查看尾款退款入口。在模拟环境尝试主动提交，另从此前打开的页面检查限制是否仍生效。",
         "按同一笔尾款回查申请受理记录和退款流水，再切换定金单及其他角色，只记录差异。"],
        raw, f"{actor}主动退尾款不应被受理，也不得实际出款。分别记录前台表现和后台流水，不推定其他角色的权限。",
    )


def _settlement(raw: str) -> Iterator[Example]:
    change, *rest = re.split(r"、(?=退款[（(])", raw)
    if _CHANGE.fullmatch(change):
        if rest and (len(rest) != 1 or not _REFUND.fullmatch(rest[0])):
            return
        yield from _changes(change)
        if not rest:
            return
        raw = rest[0]
    if _REFUND.fullmatch(raw):
        _, deposit, balance = re.split(r"[，,]", raw[:-1])
        yield from _deposits(deposit)
        yield _balance(balance, re.fullmatch(_BALANCE, balance)[1])
    elif re.fullmatch(_DEPOSIT, raw):
        yield from _deposits(raw)
    elif match := re.fullmatch(_BALANCE, raw):
        yield _balance(raw, match[1])


_CONVERT = re.compile(
    r"(?:特殊情况[（(]航次被征用[）)]|航次被征用(?:时|后)[，,]?)"
    r"(?:需|必须|应)批量转换订单[，,]取消旧订单[、，,]生成新订单"
)
_TICKET = re.compile(
    r"(?:优化渠道期票退款流程[，,]实现)?(?:渠道)?期票兑换(?:成功)?后(?:系统)?自动核销"
    r"([，,](?:杜绝未核销退款的资金风险|未核销(?:时)?不得退款))?"
)
_SINGLE_SEND = re.compile(r"订单需同步游客实名(?:制)?信息至外部系统(?:[，,]确保登船顺利)?")
_TIMED_SEND = re.compile(
    r"开航当[日天]手动同步游客实名(?:制)?信息至外部系统[，,]后续"
    r"每([1-9]\d{0,2})?(小时|分钟)自动同步(?:一|1)次"
)


def _convert(raw: str) -> Iterator[Example]:
    setup = "在隔离环境准备同一航次甲乙两单、另一航次丙单。保留转换前的订单清单、状态和原始标识。"
    start = "模拟航次被征用，按同一批次批量转换甲乙两单，保存批次编号和逐单结果。"
    yield Example(
        "征用批次逐笔核对旧单取消", "state_transition", setup, {"批内": ["甲", "乙"], "对照": "丙", "侧重": "旧单"},
        [start, "分别按甲乙原标识重开旧订单，查询取消记录。另比对批次外丙单快照。"],
        raw, "本批转换的两张旧订单都已取消。分别核对原单状态，不能只看批次的成功提示。",
    )
    yield Example(
        "征用批次逐笔核对新单生成", "positive", setup, {"批内": ["甲", "乙"], "对照": "丙", "侧重": "新单"},
        [start, "从新订单清单独立回查本次生成的记录，按批次及原始业务标识核对新旧关联，列出缺失项。"],
        raw, "同一批次应生成新订单。分别核对甲乙两笔原业务对应的新记录，涉及合并、拆单的数量口径另查。",
    )
    yield Example(
        "待确认 · 旧单已取消而新单生成失败", "recovery", setup + "使用可单独暂停新单写入的模拟服务。",
        {"中断位置": "乙单已取消，创建新单失败", "对照": "甲单完整转换"},
        ["模拟航次被征用后发起批量转换，在乙单取消后使新订单生成失败，保留各步回执。",
         "核对甲乙的新旧单和异常清单。在隔离副本恢复服务，检查再次处理后的有效单与关联。"],
        raw, question="旧单取消成功而新单创建失败时，按批还是逐单补偿？重试如何识别已经处理的记录？",
    )


def _tickets(raw: str, refund: bool) -> Iterator[Example]:
    setup = "在隔离环境准备同一订单的两张可兑换期票，保存票甲、票乙初态。使用模拟渠道，保留逐票事件记录。"
    yield Example(
        "兑换成功后按票核对自动核销", "state_transition", setup, {"兑换": "票甲", "未兑换对照": "票乙"},
        ["只兑换票甲，记录兑换成功的事件标识和时间，不执行手动核销。",
         "重开票据明细，将同一张票的核销记录、触发来源与渠道回执按票关联，比较票乙初态。"],
        raw, "兑换后应自动核销票甲。核对实际核销对象和触发来源，记录耗时，时限未给出时不按任意等待时间判失败。",
    )
    yield Example(
        "待确认 · 同票核销回执延迟再重放", "idempotency", setup,
        {"票": "票甲", "回执": "同一事件迟到并重放"},
        ["兑换票甲后暂存核销回执，先查待处理记录，再送达迟到的原回执并重放一次。",
         "按同一张票及事件编号回查核销次数、最终状态和重复处理记录。"],
        raw, question="去重口径待确认。重复或迟到的渠道回执按哪个标识识别，允许触发几次处理？",
    )
    if refund:
        yield Example(
            "核销未完成时核对退款申请和资金流水", "negative", setup + "使用独立测试账本，记录原付款和可退余额。",
            {"业务": "兑换已成功但核销未完成", "对照": "同一张票的回执已到达"},
            ["兑换票甲并暂缓核销回执，确认仍未核销。在模拟渠道发起该票退款申请，记录受理和出款结果。",
             "按同一票和原支付关联独立测试账本、退款单及资金流水。恢复回执后再查状态和余额。"],
            raw, "不得因兑换后未核销而错误出款。区分已受理、已出款与已冲正，不能只看申请提示。",
            "核销未确认时如何处理申请？延迟期间的真实退款结果以哪个账本或流水为准？",
        )
    yield Example(
        "待确认 · 同单两票回执交错", "recovery", setup,
        {"先返回": "票乙", "迟到": "票甲", "关联": "分别按票核对"},
        ["依次兑换票甲和票乙，让票乙先返回核销回执，记录两张票的状态，再送达票甲的迟到回执。",
         "逐票对照兑换事件、核销对象、触发来源和状态变更时间，记录相互影响。"],
        raw, question="同一笔订单的多张票如何关联各自的回执？先到的其他票回执能否改变本票状态？",
    )


def _sync(raw: str, schedule: re.Match | None) -> Iterator[Example]:
    setup = "使用隔离环境和模拟外部接收端，准备两份可区分的虚构游客资料。保存源端和接收端的初始版本。"
    if not schedule:
        yield Example(
            "订单实名资料与外部接收记录一致", "positive", setup,
            {"主样本": "订单甲的游客甲", "对照": "订单乙的游客乙"},
            ["为订单甲准备游客甲的实名制信息，通过已配置的同步入口触发同步，记录订单与游客关联。",
             "从外部模拟接收端独立调取该订单回执和落地明细，逐项比对已确认的字段，另查订单乙。"],
            raw, "订单对应的游客实名信息已同步至外部系统，能按同一游客与源端核对。登船业务结果另行验证。",
        )
        return
    interval = int(schedule[1] or 1) * (60 if schedule[2] == "小时" else 1)
    period = schedule[0].split("后续")[-1]
    yield Example(
        "开航当日手动同步游客实名资料", "positive", setup,
        {"业务日": "该航次开航当天", "触发": "手动"},
        ["将演练时钟设为开航当天，手动同步游客实名制信息，记录触发来源、航次、游客和时间。",
         "从外部模拟接收端回查本次同步的明细，按游客关联逐项对照源端。"],
        raw, "手动触发的实名信息可在外部接收记录中逐人核对，调度任务的记录单列。",
    )
    yield Example(
        f"后续{period}的周期与次数", "boundary", setup + "先确认业务时区、调度起算点和有效窗口。未确定时不判首轮时刻。",
        {"间隔分钟": interval, "连续观察周期": 2, "触发": "自动",
         "观察顺序": ["手动", "首轮", "第二轮"], "游客甲": ["版本1", "版本2", "版本2"],
         "游客乙": ["版本1", "版本1", "版本1"]},
        ["在开航日手动同步，查外部接收端甲乙两人的版本1。首轮取数前只更新游客甲的同步字段至版本2，之后不再手动触发。",
         f"从已确认的起算点逐轮推进隔离时钟，连续观察两个 {interval} 分钟的有效周期。按航次和任务分别核对来源、触发时间和执行次数。",
         "每轮处理完成就独立回查接收记录，按任务和游客保存当轮字段与版本快照，再进下一轮。处理中先保留待查，不自行规定时限。"],
        raw, f"后续{period}。各周期独立计数。首轮完成后接收端甲应为版本2，游客乙保留版本1。第二轮结果相同，补发不能代替首轮核对。",
        "首个周期如何起算？采用哪个时区，何时停止自动同步？",
    )
    yield Example(
        "待确认 · 手动与定时同步交错", "recovery", setup,
        {"先发后到": "手动旧版本", "后发先到": "自动新版本"},
        ["开航当天手动同步旧版本，暂缓模拟接收。更新同一游客后，让定时任务的自动同步先送达。",
         "放行较早的手动记录，按同一游客重查接收端最终值、版本和写入顺序。"],
        raw, question="手动与自动同步交错时以哪一版为准，迟到的旧记录如何避免覆盖新资料？",
    )


def transaction_examples(raw: str) -> Iterator[Example]:
    if _CONVERT.fullmatch(raw):
        yield from _convert(raw)
    elif ticket := _TICKET.fullmatch(raw):
        yield from _tickets(raw, bool(ticket[1]))
    elif timed := _TIMED_SEND.fullmatch(raw):
        yield from _sync(raw, timed)
    elif _SINGLE_SEND.fullmatch(raw):
        yield from _sync(raw, None)
    else:
        yield from _payments(raw)
        yield from _settlement(raw)
