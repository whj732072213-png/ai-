"""从同一业务标识分别取证。不依赖真实支付、外部回调和计费。"""
from collections.abc import Iterator
import re

from app.casegen.scenario import Example
from app.requirement.payment_flow import payment_rule
from app.requirement.service_contracts import milliseconds

PAYMENT_SETUP = ("仅在隔离环境使用合成订单、模拟渠道、账本及消息接收端。关闭真实资金与消息外发。"
                 "每项恢复初始快照，保存订单、支付单和渠道请求的关联标识。")


def _order(raw, actor, state, lock):
    stock = {"商品": "演练甲", "可用库存": 8, "数量": 2, "优惠券": "可用券甲"}
    submit = f"为演练甲选择两件商品和一张可用券，提交订单。保存{actor}的商品、库存和优惠校验结果。"
    yield Example(
        f"{actor}生成订单后的初始状态", "positive", PAYMENT_SETUP, stock,
        [submit, "停止后续支付，按本次标识回查三个校验节点、订单创建记录和首次状态，排除旧订单。"],
        raw, f"{actor}完成商品、库存和优惠校验，生成订单，初始状态为{state}。",
    )
    for target in re.split("[与和]", lock) if lock else []:
        check, outcome = {
            "库存": ("回查商品锁定明细与本单关联数量，区分可售、已锁定和已扣减数量，对照另一商品。",
                   "本单应锁定库存 2 件，按商品和订单标识核实锁定记录。"),
            "优惠券": ("回查所用券的锁定记录和关联订单，对照未使用的券，单列核销事件。",
                     "本单应锁定优惠券甲，按券标识核实归属。"),
        }[target]
        yield Example(f"生成订单同时锁定{target}", "state_transition", PAYMENT_SETUP,
                      {**stock, "核对": target}, [submit, check], raw, outcome)
    yield Example(
        f"{actor}下单校验的失败处理", "negative", PAYMENT_SETUP,
        {**stock, "可用库存": 1, "变化": "仅库存不足"},
        ["维持商品和券可用，仅将库存设为 1 件。仍提交 2 件，保留回执和校验结果。",
         "按标识回查订单是否生成及库存、优惠券的占用，记录用户反馈和残留记录。"],
        raw, question="商品、库存、优惠校验未通过时，各自应如何反馈并处理已占用资源？",
    )


def _show(raw, actor, *fields):
    data = {"可用支付方式列表": ["方式甲", "方式乙"], "应付金额": "86.00",
            "优惠明细": ["优惠甲减 10.00", "优惠乙减 4.00"], "订单金额": "100.00"}
    for name in fields:
        yield Example(
            f"进入收银台时的{name}", "positive", PAYMENT_SETUP, {"核对字段": name, "参考值": data[name]},
            [f"准备{name}与演练数据一致的合成订单，先打开另一订单，再用目标订单进入收银台。",
             f"回查{actor}返回的{name}并与目标订单对应来源逐项对比，排查缺项和串单。"],
            raw, f"{actor}应返回当前订单对应的{name}，与已准备的来源逐项一致。",
        )


def _paid(raw, state, effects, actor):
    data = {"支付结果": "成功", "商品": "演练甲", "数量": 2, "优惠券": "券甲"}
    start = "保留本单两件商品和所用券的原始记录，模拟支付成功，用同一标识记录成功时点。"
    yield Example(
        f"支付成功后订单进入{state}", "state_transition", PAYMENT_SETUP, data,
        [start, "另开窗口回查订单状态及变更轨迹，区分支付单状态与订单状态。"],
        raw, f"支付成功后，该订单状态应为{state}。",
    )
    observations = {
        "扣减库存": ("按订单和商品标识回查库存流水，将原锁定量和实际扣减量单列，避免重复扣减。",
                 "本单应按购买数量扣减库存 2 件，按扣减明细核对。"),
        "核销优惠券": ("按券标识回查优惠券核销流水和绑定订单，区分锁定与核销。",
                   "本单应核销优惠券甲，核销记录须对应本单。"),
    }
    for effect in effects.split(","):
        step, expected = observations[effect]
        yield Example(f"支付成功后{effect}", "state_transition", PAYMENT_SETUP,
                      {**data, "核对": effect}, [start, step], raw, expected)
    if actor:
        yield Example(
            "支付成功消息的目的系统和关联订单", "positive", PAYMENT_SETUP, {**data, "接收端": actor},
            [start, f"在模拟{actor}接收端回查本次消息，核对消息类型、目标系统、订单标识与支付结果。"],
            raw, f"应向{actor}发送本单的支付成功消息。",
        )


def _reconcile(raw, queue):
    for label, amount, channel in [("渠道缺少流水", "83.00", None), ("平台缺少流水", None, "83.00"),
                                   ("双方金额差一分", "83.00", "82.99")]:
        yield Example(
            "日终对账 · " + label, "negative", PAYMENT_SETUP,
            {"差异": label, "平台金额": amount, "渠道金额": channel, "一致对照": "100.00"},
            [f"在同一业务日用合成交易准备{label}的样本，空值表示该侧没有流水。另备一笔两边金额均为 100.00 的一致记录。",
             f"模拟日终，执行对账。按交易标识回查平台流水、渠道账单、差异清单和{queue}队列。"],
            raw, f"平台流水和渠道账单中的差异应进入{queue}队列，核对差异所属交易和两侧原始值。",
        )


def _log(raw, sources):
    for source in sources:
        yield Example(
            f"状态迁移记录{source}来源", "state_transition", PAYMENT_SETUP,
            {"触发来源": source, "迁移次数": 1},
            [f"为{source}选择一条允许迁移的测试记录，留存原状态和明确的业务动作，只触发一次。",
             "按标识回查变更历史与操作日志，对照原动作、发生时刻及触发来源，排除其他任务。"],
            raw, f"本次迁移应有明确业务动作，操作日志记录触发来源为{source}。",
        )
    yield Example(
        "无触发动作时的状态对照", "negative", PAYMENT_SETUP,
        {"触发来源": "无业务动作", "操作": "仅读取"},
        ["隔离可能改变状态的作业与回执，只刷新同一记录两次，留存每次状态。",
         "回查状态变更记录和操作日志，逐笔核对是否存在真实业务动作。"],
        raw, "没有业务动作触发时，状态不得自行迁移。",
    )


def _multiple(raw):
    for trigger, action in [("切换支付方式", "保留首笔尝试后切换到另一种支付方式"),
                            ("下单失败重试", "让首次渠道下单明确失败后由用户发起再试")]:
        yield Example(
            f"支付超时前{trigger}的多笔尝试", "state_transition", PAYMENT_SETUP,
            {"订单": "甲", "动作": trigger, "尝试次数": 2, "支付窗口": "未到期"},
            [f"在同一订单还未超出支付时限时发起第一次支付。{action}，保留两次尝试的标识。",
             "按订单回查两次尝试关联的全部支付单和状态起止时间，核查两段支付中区间是否重叠。"],
            raw, "同一订单在支付超时前允许多笔支付单，同一时刻至多一笔处于支付中。这一规则未要求每次都新建。",
        )
    yield Example(
        "两个窗口并发争用同一订单的支付中状态", "idempotency", PAYMENT_SETUP,
        {"订单": "甲", "请求数": 2, "触发": "未超时，两个窗口并发切换方式"},
        ["两个窗口各自读取同一未超时订单，选择不同支付方式。在同一时钟点并发放行两次提交，保留到达时间，暂停两次渠道响应。",
         "独立回查两笔尝试的状态变更时间线，按每个变更点计算支付中的笔数，逐一放行并保留最终状态。"],
        raw, "同一订单在任一时刻最多一笔支付单处于支付中。只看最终状态不足以排除短暂重叠。",
        "并发时如何选择保留的尝试，另一个请求应得到什么提示？",
    )


def _reuse(raw, states):
    for state in states:
        yield Example(
            f"已有{state}支付单时的原凭证复用", "idempotency", PAYMENT_SETUP,
            {"原状态": state, "原支付单": "模拟甲", "原凭证": "占位甲", "渠道调用初值": 1},
            [f"为同一业务请求准备一笔状态为{state}且已有模拟凭证的支付单，记录凭证标记和原渠道请求计数。",
             "再次请求创建支付单，独立回查原单标识、返回的预支付凭证及模拟渠道新增调用次数。"],
            raw, f"{state}时应复用原支付单并返回原预支付凭证，不重复向渠道下单，新增调用为 0 次。",
            "若初始化阶段还没有预支付凭证，重复请求如何返回？" if state == "初始化" else "",
        )


def _key(raw, key_a, key_b, amount, unit):
    seconds = milliseconds(amount, unit) // 1000
    # 窗口仅一秒时不能把提前一秒的样本退化为并发首调。
    scale, tick = (1000, "毫秒") if seconds == 1 else (1, "秒")
    fields = [key_a, key_b]
    for delta, title in [(-1, "窗口结束前"), (0, "窗口端点"), (1, "窗口结束后")]:
        elapsed = seconds * scale + delta
        yield Example(
            f"重复创建支付单 · {title} {elapsed} {tick}", "boundary", PAYMENT_SETUP,
            {"幂等键组成": fields, "请求": "同一组合重复提交", "间隔"+tick: elapsed},
            [f"固定{key_a}与{key_b}，创建一笔支付单，记录原始标识与提交时刻。模拟即刻响应。",
             f"推进时钟 {elapsed} {tick}，保持其他条件有效，原样重放一次。按组合及返回标识回查支付单记录。"],
            raw, f"两次请求相隔 {elapsed} {tick}，在 {amount}{unit}内，返回同一支付单。" if delta < 0 else "",
            ("窗口从发起还是完成起算，恰好到期是否还需复用？" if delta == 0
             else "超过窗口后如何处理已有支付单，是否仍需复用？" if delta > 0 else ""),
        )
    for changed in fields:
        yield Example(
            "组合幂等键只改变" + changed, "idempotency", PAYMENT_SETUP,
            {"幂等键组成": fields, "仅改变": changed, "取值": ["模拟甲", "模拟乙"]},
            [f"准备两份合法请求，仅改变{changed}，在同一时钟时点分别提交，记录各自取值。",
             f"回查两次请求定位到的组合键及关联支付单，独立比对{key_a}和{key_b}，排查键值串用。"],
            raw, f"只改变{changed}后已属于不同幂等键，本条同键复用约定不规定异键的建单策略。",
        )


def _race(raw, causes):
    for cause in causes:
        arrange = {
            "重复回调": "模拟同一渠道结果连续回调两次，用相同初始版本发起状态处理。",
            "重复查单": "让两次主动查询都返回相同结果，保留两次处理使用的初始版本。",
            "并发请求": "让两条并发请求同时读取同一版本，再一起放行，等待两边都完成。",
        }[cause]
        yield Example(
            f"{cause}的状态迁移和版本核对", "idempotency", PAYMENT_SETUP,
            {"场景": cause, "支付单": "同一笔甲", "初始版本": 3, "触发次数": 2},
            ["准备一笔可向前迁移的支付单，固定两次输入的目标状态完全相同。" + arrange,
             "按支付单号回查每次尝试使用的状态机版本和更新结果，核对乐观锁条件、成功迁移记录及最终状态。"],
            raw, "以支付单号和状态机版本号控制更新，相同目标状态只向前迁移一次，不能出现回退。",
        )


def _currency(raw, scope, unit):
    other = "欧元" if unit == "人民币" else "人民币"
    yield Example(
        f"{scope}的{unit}与非{unit}对照", "boundary", PAYMENT_SETUP,
        {"适用业务": scope, "范围内": unit, "范围外": other, "仅改变": "币种"},
        [f"选定同一已确认适用的入口，固定账号、可用渠道和金额，用{unit}核对可选币种与受理条件。",
         f"还原原始数据，仅换成{other}再核对。分别记录入口和服务对币种的支持结果，排除余额等无关原因。"],
        raw, f"{unit}在此入口的币种支持范围内，{other}在范围外。只比较币种资格。",
    )
    if "跨境" in scope:
        yield Example(
            "确认跨境入口和结算范围", "boundary", PAYMENT_SETUP,
            {"待区分": ["跨境支付", "结算"], "币种": unit},
            ["列出现有测试环境中支付与结算的入口，记录渠道、地区和可选币种。",
             "把支付币种与结算币种分开列给业务核实，再确定适用路径。"],
            raw, question=f"哪些跨境{unit}支付路径属于本期？结算币种也仅限{unit}吗，换算规则由哪里提供？",
        )


def payment_flow_examples(raw: str) -> Iterator[Example]:
    if not (claim := payment_rule(raw)):
        return
    kind, parts = claim
    if kind == "currency":
        yield from _currency(raw, *parts)
    elif kind == "order":
        yield from _order(raw, *parts)
    elif kind == "show":
        yield from _show(raw, *parts)
    elif kind == "create":
        actor, state = parts
        yield Example(
            f"{actor}创建支付单并置为{state}", "state_transition", PAYMENT_SETUP,
            {"支付方式": "方式甲", "订单": "待支付的合成订单", "操作": "确认支付"},
            ["选中可用的方式甲并确认支付。暂停后续处理，保留本次请求与返回标识。",
             f"在{actor}按关联订单回查支付单创建事件和首个状态，核对选择的支付方式，另记后续状态。"],
            raw, f"确认支付后由{actor}创建支付单，支付单初始状态为{state}。",
        )
    elif kind == "lost":
        actor, obj = parts
        yield Example(
            f"{actor}未收到回调时的主动查单", "recovery", PAYMENT_SETUP,
            {"模拟渠道": "查询已有确定结果", "回调": "约定时间内未收到", "本地结果": "待确认的演练记录"},
            ["留住回调，模拟渠道查询结果与本地记录不同。取得约定的等待时间并推进时钟。",
             "按相同请求回查主动查单的发起时刻、渠道原始返回和本地变更记录，独立核对更新依据。"],
            raw, f"{actor}未在约定时间内收到回调时应主动查单，按渠道查询结果更新{obj}状态。",
            "约定时间从何时起算、具体为多久，渠道结果未知时怎样处理？",
        )
    elif kind == "paid":
        yield from _paid(raw, *parts)
    elif kind == "reconcile":
        yield from _reconcile(raw, *parts)
    elif kind == "guard":
        obj, actor = parts
        yield Example(
            f"外部系统不能直接修改{obj}状态", "permission", PAYMENT_SETUP,
            {"操作方": "模拟外部系统", "对象": obj, "意图": "直接修改状态"},
            [f"保留{obj}的原始状态和版本。用模拟外部系统在已有测试入口尝试直接修改，不经{actor}的业务动作。",
             f"按对象标识独立回查状态和变更日志，对照由{actor}维护的记录，若无此入口则记录接口范围。"],
            raw, f"{obj}状态由{actor}维护，外部系统不得直接修改，本次尝试不能改变该状态。",
        )
    elif kind == "log":
        yield from _log(raw, parts)
    elif kind == "relation":
        parent, child = parts
        yield Example(
            f"{parent}与多笔{child}的归属", "positive", PAYMENT_SETUP,
            {parent: ["甲", "乙"], child: ["甲一", "甲二", "乙一"]},
            [f"按已允许的流程，为{parent}甲准备两笔{child}，另为乙准备一笔，分别保留标识。",
             f"按{parent}分别回查子记录，再从每笔{child}反查归属，逐一对照数量和标识。"],
            raw, f"一笔{parent}可关联多笔{child}，每笔{child}应归属对应的{parent}，甲乙不能串用。",
        )
    elif kind == "multiple":
        yield from _multiple(raw)
    elif kind == "reuse":
        yield from _reuse(raw, parts)
    elif kind == "key":
        yield from _key(raw, *parts)
    elif kind == "race":
        yield from _race(raw, parts)
    elif kind == "one":
        for n in (2, 4):
            yield Example(
                f"{n} 个并发请求共享一次渠道下单", "idempotency", PAYMENT_SETUP,
                {"请求数": n, "订单": "同一订单", "渠道响应": "延迟返回同一模拟凭证"},
                [f"把 {n} 个相同请求在同一时刻放行。让模拟渠道暂停响应，记录实际进入的下单请求数。",
                 "放行渠道结果。按请求标识逐份核对返回的凭证标记，独立回查渠道下单总次数。"],
                raw, f"{n} 个并发请求只有一个进入渠道下单，其余请求返回同一预支付凭证。",
                "哪些业务标识和请求范围用于判定并发同一笔下单？",
            )
