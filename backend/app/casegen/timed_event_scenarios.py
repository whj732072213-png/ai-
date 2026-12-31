"""区分业务计时、调度耗时和处理结果。精确截止时刻、过期后权限均需有明确依据。"""
from app.casegen.scenario import Example
from app.requirement.decision_terms import SECONDS


def deadline_cases(raw, parts):
    value, unit, action, alarm, blocked = parts
    seconds = int(value) * SECONDS[unit]
    setup = (f"隔离环境确认{action}的适用记录、计时起点、时区和告警接收人。启用模拟时钟及独立账本，"
             "每个时点重建一笔记录，不用页面倒计时代替服务端时间。")
    for elapsed in dict.fromkeys([seconds-1, seconds, seconds+1, seconds+min(60,seconds)]):
        data = {"经过秒数": elapsed, "时限秒数": seconds}
        if elapsed < seconds:
            data["处理"] = f"完成{action}"
            steps = [f"触发{action}并记下起点。让模拟依赖正常返回，取得完成时间和处理记录。",
                     f"在一组对照数据中于第 {elapsed} 秒完成，按同一标识对照{action}凭据和超时告警记录。"]
            outcome = f"正常流程应在 {value} {unit}内完成{action}。第 {elapsed} 秒完成的对照记录尚未超时。"
            question = ""
        else:
            data["处理"] = f"暂缓{action}"
            steps = [f"暂缓{action}，从已确认的起点推进至第 {elapsed} 秒，确认仍未完成。单独运行此刻的到期判定。",
                     f"查相同标识的告警记录、实际接收结果、订单状态、退款单和退款流水。放开后再查延迟动作，排除其他触发。"]
            outcome = (f"已超过 {value} {unit}且未完成{action}，应有{alarm}，不应仅因本次超时自动{blocked}。"
                       if elapsed > seconds else "")
            question = ("告警派发和延迟动作观察到何时？" if outcome else
                        f"刚好 {value} {unit} 是否算超时？{action}与到期判定同时发生时看哪个时间？")
        yield Example(("待确认 · " if not outcome else "") + f"{action}时限 · 经过 {elapsed} 秒",
                      "boundary", setup, data, steps, raw, outcome, question)


def close_cases(raw, parts):
    event, value, unit, payment, close = parts
    limit = int(value) * SECONDS[unit]
    setup = "使用隔离时钟、模拟支付渠道和可控关单任务。固定同一商品，记录每单的创建、支付和状态变化时间。"
    for elapsed, paid in [(limit-1,False), (limit,False), (limit+1,False), (limit+1,True)]:
        label = ("限时内已" if paid else "未") + payment
        payment_step = f"第 {limit-1} 秒完成模拟{payment}，确认结果已入账" if paid else f"保持未{payment}"
        data = {"起点":event, "经过秒数":elapsed, "付款状态":label}
        question = ""
        if paid or elapsed < limit:
            outcome = f"本单{'已在期限内付款' if paid else '仍在支付期限内'}，不得因这条未{payment}超时条件自动{close}。"
        elif elapsed == limit:
            outcome = ""
            question = f"恰好 {value} {unit} 时先处理支付还是关单？以哪个时间判断{payment}完成？"
        else:
            outcome = f"{event}后 {value} {unit}内未{payment}，应自动{close}。按到期条件和任务处理结果分别判断。"
            question = "到期后关单任务的调度与处理时限如何确定？"
        yield Example(
            ("待确认 · " if not outcome else "") + f"{label} · {event}后 {elapsed} 秒的关单处理",
            "boundary", setup, data,
            [f"从{event}时刻开始计时，{payment_step}。第 {elapsed} 秒触发一次到期扫描。",
             "等该次处理结束，按单号核对关单任务、最终状态、关单原因和支付流水。扫描启动时刻与完成时刻单列。"],
            raw, outcome, question,
        )


def appeal_cases(raw, parts):
    event, value, unit, role, action, resource = parts
    seconds = int(value) * SECONDS[unit]
    setup = (f"准备已{event}的独立订单，保留真实{event}时间及原占用已释放的快照。用对应{role}账号，"
             "另留同款商品的对照订单。")
    for elapsed in (seconds-1,seconds,seconds+1):
        outcome = question = ""
        if elapsed < seconds:
            outcome = (f"{event}后 {value} {unit}内允许{role}{action}，能查到本次受理记录，"
                       f"不得恢复原有{resource}。受理不代表处理通过。")
        else:
            question = f"{'刚好到达' if elapsed==seconds else '超过'} {value} {unit} 时是否仍允许{role}{action}？"
        yield Example(
            ("待确认 · " if not outcome else "") + f"{event}后 {elapsed} 秒 · {role}{action}",
            "boundary", setup, {"起点":event, "经过秒数":elapsed, "角色":role},
            [f"从{event}记录时间重新计时，推进 {elapsed} 秒，以{role}身份提交{action}，记录单号和受理结果。",
             f"按原单回查{action}记录、可售量与逐笔占用明细，待异步处理结束再核对原资源和对照单。"],
            raw,outcome,question,
        )
