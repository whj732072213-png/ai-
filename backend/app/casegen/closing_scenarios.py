"""按同一订单独立观察各项关单结果。首调、重试和最终状态分开记录。"""
from collections.abc import Iterator

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.closing_contracts import Closing, closing


def _due(raw: str, rule: Closing):
    for minutes in rule.choices or (rule.minutes,):
        seconds = minutes * 60
        config = {"原文分钟": rule.minutes}
        prepare = f"固定关单时长为 {minutes} 分钟。"
        if rule.choices:
            config["配置分钟"] = minutes
            prepare = f"在运营后台按业务线甲配置 {minutes} 分钟，回查已生效的值。"
        for delta, name in ((-1, "到期前一秒"), (0, "刚好到期"), (1, "过期一秒")):
            offset = seconds + delta
            verdict = (f"距创建尚未满 {minutes} 分钟，不触发这条未支付关闭条件。" if delta < 0 else
                       f"距创建已满 {minutes} 分钟且未完成支付，符合自动关闭条件。应在处理到期订单后查到关闭结果。")
            yield Example(
                f"未支付订单 · {minutes} 分钟 · {name}", "boundary", PAYMENT_SETUP,
                {**config, "支付状态": "未完成支付", "距创建秒": offset, "订单": "甲"},
                [prepare + "新建订单甲并保留服务器创建时刻，维持未支付，冻结其他关闭条件。",
                 f"将模拟时钟推进至创建后 {offset} 秒，回查到期判断和关单日志。继续运行处理任务，分别记录命中与实际关闭时刻。"],
                raw, verdict,
            )
    if rule.choices:
        short, long = min(rule.choices), max(rule.choices)
        yield Example(
            "两条业务线的关单时长分别生效", "state_transition", PAYMENT_SETUP,
            {"业务线甲分钟": short, "业务线乙分钟": long, "距创建秒": short * 60 + 1},
            [f"在后台为业务线甲配置 {short} 分钟、乙配置 {long} 分钟，同一时刻各建一笔订单并保持未支付。",
             f"将时钟推进至创建后 {short * 60 + 1} 秒，按业务线逐一回查生效配置、到期清单和关单处理结果。"],
            raw, "业务线甲已达到自动关闭条件，业务线乙尚未达到该条件，配置应分别生效。",
        )
        other = long + 1
        yield Example(
            "关单时长的可选范围", "negative", PAYMENT_SETUP,
            {"可选分钟": list(rule.choices), "非候选分钟": other},
            ["在运营后台读取该业务线的全部候选项，独立换算为分钟，逐一核对缺失和重复。",
             f"检查 {other} 分钟是否被列为可选值，另记直接输入和保存时的反馈。"],
            raw, f"可选分钟数为{'、'.join(map(str, rule.choices))}，{other} 分钟不在可选范围。",
        )
    yield Example(
        "关单前已完成支付的对照", "state_transition", PAYMENT_SETUP,
        {"关单时长分钟": rule.minutes, "支付状态": "已完成支付", "完成支付秒": rule.minutes * 60 - 1},
        ["按原文时长创建订单，控制支付成功在到期前一秒完成，确认系统已记录支付结果。",
         "推进模拟时钟并触发到期扫描，回查关单原因、订单与支付单状态，核对是否误命中未支付分支。"],
        raw, "已完成支付的订单不符合这条未支付自动关闭条件。",
    )
    yield Example(
        "支付成功与到期判断同时到达", "boundary", PAYMENT_SETUP,
        {"同刻事件": ["支付成功", "关单判断"], "距创建秒": rule.minutes * 60},
        ["按原文时长准备两笔订单，在同一到期时间分别先释放支付回执和先释放关单任务。",
         "逐笔回查两种顺序下的终态、资金和事件时间线，记录差异。"],
        raw, question="支付与关单同时发生时以哪个时间和状态为准，晚到的成功回执如何处理？",
    )


def _scan(raw: str, period: int):
    seconds = period * 60
    yield Example(
        "连续三个扫描周期与到期订单范围", "positive", PAYMENT_SETUP,
        {"扫描间隔秒": seconds, "采样秒": [n * seconds for n in range(4)], "订单": ["已到期", "未到期"]},
        ["准备已到期与未到期订单。记录关单任务第一次扫描的启动时刻，以它为相对零点，保留后续三次调度轨迹。",
         "从任务日志独立计算相邻启动间隔，逐次回查到期订单的匹配结果，分开记录调度延迟和处理耗时。"],
        raw, f"应每 {seconds} 秒扫描一次到期订单。扫描周期用于核对调度频率。",
        "任务允许多大调度偏差，扫描后多久必须完成关单？",
    )


def _observations():
    return {
        "order": (
            {"订单": "甲", "初态": "待支付"}, "从订单详情及状态历史回查原订单，区分关闭与删除。",
            "订单应关闭，状态为已关闭。"),
        "stock": (
            {"甲锁定件数": 2, "乙锁定件数": 1}, "对同一商品的两笔订单逐项回查锁定记录、释放明细与库存变化。",
            "本订单锁定的 2 件库存应释放。对照乙单独立核对释放归属。"),
        "coupon": (
            {"优惠券": "本单已占用且未使用，仍在有效期内"}, "从用户券包和占用记录回查原券，核对退回归属和可用状态。",
            "应退回未使用的优惠券并恢复其可用状态。"),
        "payment": (
            {"本订单未完成支付单数": 2, "本单初态": ["初始化", "支付中"], "其他订单支付单数": 1},
            "按原订单回查全部未完成支付单及其关闭历史，逐笔与另一订单对照。",
            "本订单下两笔未完成的支付单均应关闭。"),
        "channel": (
            {"渠道": "模拟渠道甲", "预支付单": "已生成，未支付"}, "从模拟渠道回查预支付单、关单请求标识及目标单据，排除仅更新本地的情况。",
            "应向渠道关闭本单已生成但未支付的预支付单。"),
    }


def _effects(raw: str, rule: Closing):
    observations = _observations()
    for action in rule.actions:
        data, lookup, verdict = observations[action.key]
        yield Example(
            f"关单结果 · {action.quote}", "state_transition", PAYMENT_SETUP,
            {"本次关单": "甲", **data},
            ["为待关订单甲准备所列演练数据，记录各关联对象初态。触发关单，保留任务标识。", lookup],
            action.quote, verdict,
        )
    if not rule.recovery:
        return
    for action in rule.actions:
        values, lookup, verdict = observations[action.key]
        retries = rule.retries
        data = {"故障动作": action.quote, "总尝试次数": retries + 1, **values}
        fail = f"为同一订单仅在“{action.quote}”处模拟失败，触发关单，核实首次失败是否进入重试队列。"
        yield Example(
            f"关单重试耗尽 · {action.quote}", "negative", PAYMENT_SETUP,
            {**data, "重试次数": retries},
            [fail, f"保持该处失败，逐次放行 {retries} 次重试，分开计数首调与重试，核对队列、告警事件和故障动作。", lookup],
            rule.recovery, f"该步骤失败应进入重试队列，重试 {retries} 次仍失败时应告警。",
            "各次重试间隔、告警接收方和耗尽后的人工处置方式是什么？" if action is rule.actions[0] else "",
        )
        yield Example(
            f"末次重试恢复 · {action.quote}", "recovery", PAYMENT_SETUP,
            {**data, "恢复于第几次重试": retries},
            [fail, f"从第 {retries} 次重试开始恢复该动作。{lookup}",
             "对照清单，逐项重新核对同一关单任务的所有最终结果和可能的重复变更，记录恢复时长。"],
            rule.recovery, "恢复后各动作的结果应最终一致。" + verdict,
            "最终一致的等待期限、重复执行保护和超期处理是什么？" if action is rule.actions[0] else "",
        )


def closing_examples(raw: str) -> Iterator[Example]:
    if not (rule := closing(raw)):
        return
    if rule.kind == "due":
        yield from _due(raw, rule)
    elif rule.kind == "scan":
        yield from _scan(raw, rule.minutes)
    else:
        yield from _effects(raw, rule)
