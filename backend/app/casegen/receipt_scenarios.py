"""按事件标识核对顺序与并发结果。模拟端提供已判定事件，不接触真实渠道。"""
from collections.abc import Iterator
from itertools import accumulate

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.payment_receipts import receipt_rule
from app.requirement.service_contracts import count, milliseconds, seconds_for

_CLOCK = PAYMENT_SETUP + "统一事件时钟和时间精度，保存处理前状态及每个节点的时间戳。"


def _gateway(raw):
    data = {"入口": "模拟渠道回调", "渠道编码": "甲", "渠道交易号": "演练甲一"}
    order = "验签、解析报文、按渠道编码与渠道交易号查询本地支付单、幂等判断、金额校验、状态更新、返回渠道应答"
    yield Example(
        "统一网关处理七个节点的顺序", "positive", _CLOCK, data,
        ["在模拟端准备各项判断均通过的回调事件，保留网关接收、处理节点及渠道收到应答的时间。",
         "按同一事件标识逐项回查验签、解析、查询、幂等判断、金额校验、更新和应答。比对各节点的调用顺序。"],
        raw, f"回调经统一网关，处理顺序应为{order}。",
    )
    yield Example(
        "不同渠道复用交易号时的支付单定位", "boundary", PAYMENT_SETUP,
        {"渠道编码": ["甲", "乙"], "渠道交易号": ["演练甲一", "演练甲一"], "回调渠道": "乙"},
        ["在两个模拟渠道各准备一笔支付单，渠道交易号相同。仅让乙渠道产生一次已确认的有效回调。",
         "按标识回查实际查询条件和命中记录，对照两张支付单及其状态历史，排除仅按交易号关联。"],
        raw, "查询应同时使用渠道编码与渠道交易号，本次应命中乙渠道的支付单。",
    )


def _invalid(raw):
    for label, step, expected in [
        ("即时应答", "从模拟渠道读取该事件实际收到的应答，按标识排除上次回调。",
         "验签失败的请求直接返回失败应答。"),
        ("安全告警", "回查模拟告警接收端和事件记录，对照来源及发生时间。",
         "应记录与本次验签失败关联的安全告警。"),
        ("业务状态", "按业务标识回查订单、支付单和相关状态变更流水，逐项比对初始快照。",
         "本次验签失败后业务状态保持不变，不得更新关联记录的业务状态。"),
    ]:
        yield Example(
            "验签失败后的" + label, "negative", PAYMENT_SETUP,
            {"模拟网关验签结果": "失败", "核对": label},
            ["让模拟网关仅返回已判定的验签失败事件，记录关联标识与初始业务状态。", step],
            raw, expected,
        )


def _response(raw, amount, unit, *actions):
    limit = milliseconds(amount, unit)
    for delta in (-1, 0, 1):
        ms = limit + delta
        yield Example(
            f"回调应答耗时 {ms} 毫秒", "boundary", _CLOCK,
            {"模拟耗时毫秒": ms, "应答上限毫秒": limit},
            [f"发送有效的模拟回调，控制从收到回调到返回应答的候选耗时为 {ms} 毫秒，保存接收与发出时间。",
             "从独立计时记录重算耗时，核对时限判定。若系统提前应答，按实际耗时另记，不把注入延迟当成实测。"],
            raw, f"实测为 {ms} 毫秒时" + ("超出" if delta > 0 else "未超出") + f" {limit} 毫秒应答时限。" if delta else "",
            "应答恰好在时限到达时发出是否计为达标，采用哪个计时点？" if not delta else "",
        )
    for name in actions:
        yield Example(
            f"{name}延迟期间的回调应答", "recovery", _CLOCK,
            {"延迟动作": name, "阻塞毫秒": limit*2, "应答上限毫秒": limit},
            [f"只在模拟消费端把{name}延迟 {limit*2} 毫秒，保持消息队列可接收。发送一笔有效回调。",
             f"独立回查入队、返回应答、{name}完成的时刻，对照应答耗时和消费端记录。"],
            raw, f"{name}通过消息队列异步执行，不得阻塞应答。应按 {limit} 毫秒的时限核对应答。",
        )


def _trigger(raw, amount, unit):
    seconds = milliseconds(amount, unit) // 1000
    for name, data, start in [
        ("未收到回调", {"未收到回调秒": seconds},
         f"以支付单进入支付中状态为起点，保持回调未到。在 {seconds * 1000 - 1} 毫秒与 {seconds} 秒处各取一次调用记录。"),
        ("下单结果未知", {"渠道下单结果": "未知"},
         "只让模拟渠道下单返回结果未知，保留原始结果和处理时刻，不进行用户点击。"),
        ("用户主动确认", {"点击": "我已支付"},
         "保持回调未到且未触发超时，在结果页单击“我已支付”，记录点击时间与网络请求。"),
    ]:
        yield Example(
            f"{name}时的主动查单", "state_transition", _CLOCK, data,
            [start, "按该笔支付单回查发出的主动查单请求，核实发送时刻及触发来源，区分页面刷新与实际查单。"],
            raw, (f"支付中状态持续 {amount}{unit} 仍未收到回调" if name == "未收到回调" else name) +
            "应触发主动查单。仅核对触发，不根据点击判定付款成功。",
        )


def _decide(raw):
    for value in ("成功", "已关闭", "不存在"):
        success = value == "成功"
        yield Example(
            f"支付中但查单返回{value}", "state_transition", PAYMENT_SETUP,
            {"本地支付单状态": "支付中", "查单返回": value},
            [f"确认本地支付单仍为支付中。固定缓存，模拟渠道查单明确返回{value}，保留查单原始结果。",
             "按标识重新回查处理记录、支付单和用户可用操作。" + ("" if success else "从重新支付入口尝试发起模拟支付。")],
            raw, "查单成功时按支付成功处理。" if success else f"查单{value}时将支付单置为失败并允许用户重新支付。",
        )



def _poll(raw, interval, unit, attempts, message):
    seconds = milliseconds(interval, unit) // 1000
    n = count(attempts)
    yield Example(
        f"持续确认中直至 {n} 次轮询耗尽", "boundary", _CLOCK,
        {"轮询上限": n, "间隔秒": seconds, "查询响应": "持续无结果", "状态": "支付结果确认中"},
        [f"进入支付结果确认中，保持模拟查询无结果。记录首次调用时刻，逐个推进 {seconds} 秒，核对相邻查询间隔。",
         f"回查第 {n} 次调用后的页面提示，尝试再次支付，再推进两个间隔，核对查询总次数和有无重复支付请求。"],
        raw, f"每 {seconds} 秒查询一次，最多轮询 {n} 次。耗尽仍无结果时显示“{message}”，禁止重复支付。",
        "首轮是在进入页面时立即发起还是先等一轮，首次查询是否计入上限？",
    )
    if n > 1:
        yield Example(
            "轮询上限前一轮返回确定结果", "recovery", _CLOCK,
            {"轮询上限": n, "间隔秒": seconds, "第几次返回结果": n-1, "结果": "查单成功"},
            [f"保持页面在确认中，前 {n-2} 次无结果，令第 {n-1} 次查询返回确定结果。",
             "推进时钟至原轮询上限之后，回查实际调用时刻和用户提示，记录确定结果后的请求。"],
            raw, "此时已取得结果，不符合轮询耗尽仍无结果的提示条件。",
            "收到确定结果后何时结束轮询、怎样更新页面？",
        )


def _double(raw):
    prices = {"渠道甲": "108.73", "渠道乙": "101.26"}
    for first, second in [("渠道甲", "渠道乙"), ("渠道乙", "渠道甲")]:
        yield Example(
            f"双端支付成功 · {first}先回调", "idempotency", _CLOCK,
            {"场景": "同一订单双端并发成功", "到账顺序": [second, first],
             "回调先后": [first, second], "实付金额": prices, "单位": "元"},
            [f"同一订单两端并发付款。模拟双方均成功，{second}先到账。仅在隔离事件中使用不同实付金额，以辨别金额来源。",
             f"令{first}的回调先到，{second}随后到达，保存平台收件时间，按回调先后核对有效支付标识。",
             f"分别回查两笔实付、自动退款流水、退款去向和原因，再在短信模拟端比对通知与退款标识。"],
            raw, f"{first}回调先到，应为有效支付。{second}按该笔实付 {prices[second]} 元自动发起全额原路退款，"
            "原因标记为重复支付，并向用户发送退款通知短信。",
        )
    yield Example(
        "双端成功回调记录在同一时刻", "boundary", _CLOCK,
        {"回调": ["渠道甲", "渠道乙"], "接收时间": "同一计时刻度", "实付金额": prices},
        ["固定相同平台接收时刻，同时送达两笔模拟成功事件，保留事件标识与处理顺序。",
         "互换任务的处理顺序再试，按标识回查有效支付与退款记录，并对照短信模拟端。"],
        raw, question="回调同时到达且时间精度无法区分先后时，采用什么依据确定有效支付？",
    )


def _backoff(raw, period, hours, *gaps):
    intervals = [seconds_for(gap) for gap in gaps]
    times = list(accumulate(intervals))
    attempts = len(times)
    deadline = int(hours) * 3600
    setup = _CLOCK + "使用可推进的时钟。核准查单和低频阶段的起点，模拟每次查单均未取得明确结果。"
    yield Example(
        f"从首查逐次核对 {attempts} 次查单的实际间隔", "boundary", setup,
        {"首查及间隔秒": intervals, "累计秒": times, "查单总次数": attempts},
        ["以约定的查单起点为零。推进到各累计时刻之前和到点时，记录同一支付单的渠道请求。",
         "按时间排序，首笔与起点作差，后续每笔与上一笔作差。比对各段秒数，另查总次数。"],
        raw, f"首查在 {gaps[0]} 后，此后间隔依次为{'、'.join(gaps[1:])}，本阶段共 {attempts} 次。",
    )
    yield Example(
        f"第 {attempts} 次未决后转低频查单", "state_transition", setup,
        {"未决次数": attempts, "低频间隔分钟": int(period), "持续小时": int(hours)},
        [f"跟踪第 {attempts} 次未决响应和低频任务创建时间，以约定的低频起点推进时钟。",
         f"持续记录 {hours} 小时内的任务与渠道请求，按同一支付单逐次比对实际间隔，记录首尾边界。"],
        raw, f"第 {attempts} 次结果仍不明时转低频任务，每 {period} 分钟查一次，持续 {hours} 小时。",
        "低频阶段从哪个事件开始计时，首尾时刻是否发起查询？未确认前不固定低频查询总次数。",
    )
    yield Example(
        f"持续未决刚超过 {hours} 小时才挂账", "boundary", setup,
        {"相对秒": [deadline - 1, deadline, deadline + 1], "条件": "持续未取得明确结果"},
        [f"以约定的挂账计时起点为零，对同一支付单分别在 {hours} 小时前一秒、恰好到点和后一秒取快照。",
         "逐次触发适用的超时检查，独立回查挂账标识、变更时间与人工队列，核对是否提前处理。"],
        raw, f"未到时限和恰好 {hours} 小时均不因该条件挂账。超过 {hours} 小时仍未决才标记长期挂账并进入人工处理。",
    )


def receipt_examples(raw: str) -> Iterator[Example]:
    if not (rule := receipt_rule(raw)):
        return
    kind, parts = rule
    factories = {"gateway": _gateway, "invalid": _invalid, "response": _response, "trigger": _trigger,
                 "decision": _decide, "poll": _poll, "double": _double, "backoff": _backoff}
    if kind in factories:
        yield from factories[kind](raw, *parts)
    elif kind == "risk":
        yield Example(
            "风控拦截与提交、收银界面的时间顺序", "negative", _CLOCK,
            {"模拟风控结果": "拦截", "操作": "确认支付"},
            ["让已有测试策略在本次操作返回拦截。按正常路径尝试确认支付，记录风控返回和用户提交的时间。",
             "按标识回查是否进入渠道收银界面，核对拦截、提交与界面弹出事件的先后顺序。"],
            raw, "风控拦截须在用户提交支付前返回，不得等渠道收银界面弹出后再拒绝。",
        )
    elif kind == "priority":
        yield Example(
            "查单与缓存状态冲突", "state_transition", PAYMENT_SETUP,
            {"本地缓存": "支付中", "主动查单": "成功"},
            ["将同一笔支付的本地缓存保留为支付中，让模拟查单返回明确的成功结果。",
             "按交易标识回查实际采用的结果及来源，检查后读的旧缓存是否覆盖本次查单。"],
            raw, "查单结果的处理优先级高于本地缓存。两者冲突时以查单结果为先。",
        )
    elif kind == "states":
        for state in parts:
            yield Example(
                f"支付结果页的{state}状态", "positive", PAYMENT_SETUP, {"显示状态": state},
                [f"使测试记录处于与{state}对应的业务条件，打开支付结果页，读取当前状态。",
                 "独立回查相同标识的结果，再切换其他记录后返回，逐一比对状态名称及是否出现未列举状态。"],
                raw, f"“{state}”属于允许展示的状态。页面展示范围限于{'、'.join(parts)}。",
            )
    elif kind == "unknown":
        yield Example(
            "结果未确认期间的失败展示", "negative", PAYMENT_SETUP,
            {"查询结果": "未确认", "刷新次数": 2},
            ["保持同一笔结果未确认，先后两次刷新结果页，保存完整显示过程。",
             "按请求标识回查后台确认时点，逐段对照未知期间用户看到的状态和提示。"],
            raw, "在结果未确认期间不得展示失败，核对是否短暂出现失败状态。",
        )
    elif kind == "success":
        yield Example(
            "支付成功后的订单信息与查看入口", "positive", PAYMENT_SETUP,
            {"订单": "演练甲", "支付金额": "83.26", "支付方式": "方式乙", "结果": "支付成功"},
            ["模拟演练甲支付成功并进入结果页，独立回查账户记录中的订单标识、金额与支付方式。",
             "逐项对照页面显示，检查“查看订单”入口并记录点击后的实际去向。"],
            raw, "支付成功后结果页应展示本笔订单号、支付金额、支付方式及“查看订单”入口。",
        )
    elif kind == "retry":
        data = {"订单": "演练甲", "支付结果": "失败", "失败原因": "模拟渠道不可用"}
        first = "模拟一次支付失败，保留原订单标识、支付回执与模拟端返回的失败原因。"
        yield Example(
            "支付失败后的原因和入口", "negative", PAYMENT_SETUP, data,
            [first, "回查本次失败记录，逐项核对可见原因与“重新支付”入口。"],
            raw, "支付失败时展示对应的失败原因文案，并提供“重新支付”入口。",
        )
        yield Example(
            "重新支付沿用失败前的订单", "recovery", PAYMENT_SETUP, data,
            [first, "单击“重新支付”入口，按用户及原单标识回查新请求关联的订单和订单创建记录。"],
            raw, "重新支付沿用原订单，不新建订单。", "重新支付时支付单本身怎样处理？",
        )
