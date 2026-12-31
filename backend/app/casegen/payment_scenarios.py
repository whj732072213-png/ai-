"""模拟渠道内按标识与时序核对支付回调。账单、订单、资金、消息分别观察。"""
from collections.abc import Iterator
from decimal import Decimal
import re

from app.casegen.scenario import Example
from app.casegen.temporal_scenarios import workday_example
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.permissions import comparison_text

_MISMATCH = re.compile(
    r"(?:渠道)?回调金额(?:与|和)支付单应付金额(?:不一致|不相等)时,支付单状态(?:保持)?不变"
    r"(?:,标记为(金额异常|金额差异|金额不符)并转入(人工(?:核对|复核|核查|审核))队列)?"
    r"(?:,(?:同时)?向(运营|财务|风控|客服)(?:人员)?发送告警)?"
)
_DUPLICATE = re.compile(
    r"(?:支付)?回调重复(?:推送|送达)时,(?:若|如果)支付单已(?:是|为)成功(?:态|状态)?,"
    r"(?:直接)?返回成功(?:应答|响应),不重复执行后续动作"
)
_CREATE = re.compile(
    r"(支付中心|平台|系统)向渠道发起下单\(预支付\),获取渠道凭证,支付单状态(?:置为|变为|更新为)"
    r"(支付中|待支付),返回前端(?:唤起|拉起)渠道收银(?:界面|台)"
)
_CALLBACK = re.compile(
    r"用户在渠道完成(?:付款|支付),渠道返回支付结果并异步回调(平台|支付中心|系统);"
    r"\1验签、去重、校验金额后更新支付单[与和]订单状态"
)
_DURING = re.compile(
    r"(?:若|如果)?在(?:关单|关闭订单)(?:动作)?执行期间收到支付成功回调,(?:按超时后支付成功处理:)?"
    r"支付单保留成功状态(?:以供|用于|供)对账,订单不恢复为已支付,自动发起全额退款,"
    rf"退款在({SMALL_COUNT})个?工作日内原路退回"
    rf"(?:,(?:同时)?补偿用户(?:一|1)张与本次优惠等额的优惠券,补偿券有效期({SMALL_COUNT})天)?"
)
_AGGREGATE = re.compile(
    r"订单的?支付状态以支付单状态聚合计算:任一支付单成功则订单为已支付;"
    r"全部支付单关闭且无成功记录则订单回到待支付或已关闭;"
    r"存在退款成功记录时,订单附加退款状态标识,与实际支付状态(?:分离|独立)存储"
)
_STUB = "使用隔离支付环境和获准的模拟渠道，不接真实资金及外部消息。每次恢复初态，保存订单号和支付单标识。"


def _mismatch(raw, flag, queue, team):
    setup = _STUB + "准备应付 100.00 元且可接收结果的支付单，保存处理前状态。除金额外，回调的其他条件均满足。"
    expected = Decimal("100.00")
    for cents, side in [(-1, "少一分"), (1, "多一分")]:
        value = str(expected + Decimal(cents) / 100)
        data = {"应付金额": str(expected), "回调金额": value, "单位": "元"}
        start = f"给应付 100.00 元的支付单模拟 {value} 元的回调。按分复算金额（{side}），保留处理标识。"
        yield Example(
            f"回调{side}后的支付单状态", "negative", setup, data,
            [start, "等待处理结束，另开查询按支付单标识回查状态和变更记录，逐项与回调前对照。"],
            raw, "回调金额与应付金额不一致，支付单状态不变。核对实际状态与原始快照相同。",
        )
        if flag and cents > 0:
            yield Example(
                f"回调金额偏高时的{flag}标记", "negative", setup, {**data, "检查": "标记"},
                [start, "按支付单标识查询本次回调产生的异常标记，核对类型、归属和发生时间。"],
                raw, f"回调金额不一致应标记为{flag}。按同一支付单关联本次异常。",
            )
        if queue and cents < 0:
            yield Example(
                f"回调金额偏低时转入{queue}队列", "negative", setup, {**data, "检查": "队列"},
                [start, f"以有权处理的测试账号查询{queue}队列，按支付单与回调标识核实新增事项。"],
                raw, f"该笔金额异常应转入{queue}队列，核实队列中的业务标识。",
            )
        if team and cents > 0:
            yield Example(
                f"{team}接收回调金额异常告警", "negative", setup, {**data, "告警对象": team},
                [start, f"从模拟告警接收端回查发往{team}的消息，核对触发原因、支付单和接收对象。"],
                raw, f"应向{team}发送本次回调金额异常的告警，核对发送和接收记录。",
            )


def _duplicate(raw):
    setup = _STUB + "先完成一笔成功支付，确认首次处理已结束。保存首次应答、处理流水和已执行动作清单。"
    data = {"支付单初态": "成功", "重复次数": 1}
    start = "确认同一支付单已成功，用模拟渠道第二次推送原回调，沿用同一业务标识和内容。"
    yield Example(
        "已成功支付单的重复回调应答", "idempotency", setup, data,
        [start, "从模拟渠道回查第二次回调收到的应答，核实它与本次推送对应，排除首次应答。"],
        raw, "支付单已是成功态，重复回调应直接返回成功应答。",
    )
    for times in [1, 2]:
        step = start if times == 1 else "确认同一支付单已成功，在两个模拟会话同时推送两份与原回调相同的内容，保留两份回执。"
        yield Example(
            f"首次成功后{'再次' if times == 1 else '同时重复'}回调的后续动作", "idempotency",
            setup, {**data, "重复次数": times, "核对": "新增执行次数"},
            [step, "等待本轮处理结束，按支付单标识回查后续处理日志，逐项对照首次处理清单，统计新增执行次数。"],
            raw, "不重复执行后续动作，首次成功后相同回调引起的额外执行次数为 0。",
        )


def _create(raw, actor, state):
    setup = _STUB + "使用两笔金额相同、标识不同的合成订单。仅操作甲单，在实际付款前停止。"
    start = f"为甲单进入支付流程，由{actor}向模拟渠道发起下单（预支付），保存本次关联标识。"
    yield Example(
        "预支付与渠道凭证的归属", "positive", setup, {"单据": "甲", "对照": "乙", "阶段": "预支付"},
        [start, "对照渠道下单记录和平台接收记录，核对返回凭证的归属。只记脱敏关联标识，另查乙单对照。"],
        raw, f"{actor}应取得与本次预支付关联的渠道凭证。",
    )
    yield Example(
        f"预支付后的支付单状态为{state}", "state_transition", setup, {"单据": "甲", "阶段": "已取得预支付凭证"},
        [start, "模拟渠道成功返回凭证。按单号独立回查支付单状态，核对状态变更与返回凭证时间。"],
        raw, f"取得渠道凭证后，对应支付单状态应置为{state}。",
    )
    yield Example(
        "前端唤起模拟渠道收银界面", "positive", setup, {"单据": "甲", "阶段": "回到前端"},
        [start, "让渠道返回演练凭证，记录前端拉起的收银界面并对照甲单标识和渠道，停止在付款前。"],
        raw, "返回前端后唤起关联的渠道收银界面，核实与本次预支付对应。",
    )


def _callback(raw, actor):
    setup = _STUB + "使用测试渠道内置的正常支付回执，保留业务系统的验证和审计记录。"
    start = f"用户在模拟渠道完成付款，保留同步返回结果。延迟投递异步回调，记录{actor}接收前两类单据的初值。"
    yield Example(
        "异步回调处理与状态写入顺序", "state_transition", setup, {"回调来源": "模拟渠道", "送达": "延迟"},
        [start, "恢复投递，按回调标识查阅处理日志。核对验签、去重、校验金额和状态更新的执行顺序。"],
        raw, f"{actor}在验签、去重、校验金额之后更新状态。核实检查与写入属于本次回调。",
    )
    yield Example(
        "回调后的支付单与订单分别读回", "state_transition", setup, {"回调来源": "模拟渠道", "核对": ["订单", "支付单"]},
        [start, "恢复投递。待正常回调处理结束，按关联标识分别回查支付单、订单状态及各自的变更记录。"],
        raw, "正常回调完成规定检查后，应更新关联的支付单与订单状态。逐项核对处理记录。",
        "不同支付结果分别映射到什么状态？同步结果与异步回调冲突时以哪一个为准？",
    )


def _during(raw, limit, lifetime):
    days = int(number(limit))
    setup = _STUB + "使用演练时钟，控制关单任务开始和结束时点。暂不放行关单结束步骤，准备渠道成功回执。"
    data = {"关单开始秒": 0, "成功回调秒": 2, "关单结束秒": 5, "实付金额": "100.00", "单位": "元"}
    start = ("第 0 秒开始关单，执行期间第 2 秒投递支付成功回调，第 5 秒结束关单。"
             "用日志确认先后顺序与实际处理重叠，未重叠则重做。")
    yield Example(
        "关单期间支付成功的对账状态", "state_transition", setup, dict(data),
        [start, "按支付单标识从对账明细和支付记录分别回查状态，核对回调归属及记账结果。"],
        raw, "支付单保留成功状态以供对账。按业务标识与回调时间核对。",
    )
    yield Example(
        "关单期间支付成功的订单状态", "state_transition", setup, {**data, "核对": "订单"},
        [start, "待关单与回调都处理结束，按订单号回查订单及状态变更历史，单独对照支付单状态。"],
        raw, "订单不恢复为已支付。核实订单与支付单各自的状态。",
    )
    yield Example(
        "关单期间收到成功回调的全额退款", "recovery", setup, {**data, "应退金额": data["实付金额"]},
        [start, "不手工发起退款。回查原支付流水和自动退款明细，独立比对本次实付金额、退款金额及触发来源。"],
        raw, "自动发起全额退款，应退金额与本笔实付金额相同。此处只判发起及金额。",
    )
    calendar = workday_example(days)
    yield Example(
        f"关单后退款在 {days} 个工作日内原路退回", "boundary",
        setup + "配置周末与模拟休息日，先核实实际的工作日历和计时起点。", {**data, **calendar},
        [start, f"按演练日历从 {calendar['起始日']} 的次工作日开始计数，跳过非工作日，复算至 {calendar['次工作日起算示例']}。",
         "按实际口径核对原支付渠道及收款归属，从模拟渠道回查到账流水。分别记录退款发起、受理与到账时间。"],
        raw, f"退款应在 {days} 个工作日内原路退回，判定依据包括退回路径和到账记录。",
        "从哪个事件起算，起始日是否计入？采用哪份工作日历和截止时刻？",
    )
    if not lifetime:
        return
    valid = int(number(lifetime))
    coupon_setup = setup + "在隔离环境为甲单使用 10.00 元优惠，核对实付 100.00 元。保留用户券清单和另一用户对照。"
    coupon = {**data, "本次优惠": "10.00", "补偿券金额": "10.00", "有效天数": valid}
    yield Example(
        "关单期间支付成功的补偿券数量与金额", "recovery", coupon_setup, coupon,
        [start, "按用户、订单和补偿来源查询新增优惠券，逐张核对张数与面额。比较本次优惠金额、实付和退款金额。"],
        raw, "补偿用户一张与本次优惠等额的优惠券，示例为一张 10.00 元券。核对券的归属。",
    )
    yield Example(
        f"补偿券 {valid} 天有效期", "boundary", coupon_setup, {**coupon, "核对": "有效期"},
        [start, "按补偿来源回查本张优惠券的有效期配置、发放和到期时间，按已确认的计日口径独立复算。"],
        raw, f"补偿券有效期为 {valid} 天，按本次发放的券记录核对。",
    )
    yield Example(
        "待确认 · 补偿券生效及失效端点", "boundary", coupon_setup, {**coupon, "距截止秒数": [-1, 0, 1]},
        [start, f"核实补偿券 {valid} 天的起算点。用独立副本和模拟核销，分别在截止前 1 秒、截止时、截止后 1 秒试算可用性。"],
        raw, question="补偿券从哪个时刻起算？按自然日还是固定时长计，截止时刻是否仍可使用？",
    )


def _aggregate(raw):
    setup = _STUB + "为同一订单甲准备两笔独立支付单，另设乙单作对照。每组恢复订单初态和退款记录。"
    for states in [["成功", "关闭"], ["关闭", "成功"]]:
        yield Example(
            f"第 {states.index('成功')+1} 笔支付单成功时的订单状态", "state_transition", setup, {"支付单状态": states},
            [f"将同一订单的两笔支付单依次设为{states[0]}、{states[1]}，触发状态聚合并保存两笔标识。",
             "重新查询两笔支付单，确认有成功记录，回查同一订单的支付状态，另核对乙单。"],
            raw, "同一订单任一支付单成功，订单应为已支付。核对实际成功的支付单与订单归属。",
        )
    closed = "使同一订单的两笔支付单全部关闭，回查历史确认无成功记录，保存聚合事件。"
    yield Example(
        "全部支付单关闭且无成功记录的状态范围", "state_transition", setup,
        {"支付单状态": ["关闭", "关闭"], "成功记录数": 0},
        [closed, "按订单标识查询聚合后的状态，先核对是否落在原文允许的集合内，单独记录业务条件。"],
        raw, "订单状态应在「待支付、已关闭」范围内。本项只核对状态范围，具体去向另查。",
    )
    yield Example(
        "待确认 · 全部关闭后两种去向的条件", "state_transition", setup,
        {"支付单状态": ["关闭", "关闭"], "核对": "分支条件"},
        [closed, "使用两份独立订单对照聚合前的业务状态和后续状态，分别记录待支付、已关闭对应的处理依据。"],
        raw, question="全部关闭且无成功记录时，哪些条件使订单回到待支付，哪些条件使订单变为已关闭？",
    )
    yield Example(
        "退款标识和支付状态独立回查", "state_transition", setup,
        {"支付单状态": ["成功", "关闭"], "退款结果": "成功"},
        ["保存甲单原有支付状态，使用模拟通道为成功的支付单产生一笔退款成功记录。",
         "按订单标识回查退款状态标识和实际支付状态。从获准查阅的明细核实两者分开保存，另查乙单。"],
        raw, "存在退款成功记录时，订单附加退款状态标识，与实际支付状态分离存储。",
    )


def payment_examples(raw: str) -> Iterator[Example]:
    text = comparison_text(raw)
    if m := _MISMATCH.fullmatch(text):
        yield from _mismatch(raw, *m.groups())
    elif _DUPLICATE.fullmatch(text):
        yield from _duplicate(raw)
    elif m := _CREATE.fullmatch(text):
        yield from _create(raw, *m.groups())
    elif m := _CALLBACK.fullmatch(text):
        yield from _callback(raw, *m.groups())
    elif m := _DURING.fullmatch(text):
        yield from _during(raw, *m.groups())
    elif _AGGREGATE.fullmatch(text):
        yield from _aggregate(raw)
