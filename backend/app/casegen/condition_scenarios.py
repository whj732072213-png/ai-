"""沿用比较运算，逐笔复核金额与业务记录。缺少反向约束时保留实测输入和追问。"""
from app.casegen.boundary_scenarios import comparison_samples
from app.casegen.scenario import Example
from app.casegen.scoped_count_scenarios import count_examples
from app.requirement.condition_matrix import Fee, Route, Stock, condition_matrix


def _fee(raw, rule):
    field, op, bound, unit = rule.term
    name = rule.name
    setup = f"隔离账本中固定币种、客户及商品，关闭其他优惠。先核对{name}的生效配置与试算明细，每组用独立订单。"
    payable = None
    for value, _, waived in comparison_samples(op, bound, unit):
        amount = f"{value:.2f}"
        data = {field: amount}
        outcome = question = ""
        if waived:
            data[name + "笔数"] = 0
            outcome = f"{field} {amount} 元免收{name}。本单该项实收为 0，商品款和其他费用均不得用于抵消该项收费。"
        elif rule.priced:
            payable = amount
            if rule.once:
                data[name + "笔数"] = 1
            outcome = f"{field} {amount} 元应收{name}" + ("，本单计收 1 笔。" if rule.once else "。")
            question = f"{name}的费率、基数和舍入如何确定？"
        else:
            question = f"{field} {amount} 元不在这条免收条件内。此时是否收取{name}，如何计算？"
        yield Example(
            ("待确认 · " if not outcome else "") + f"{field} {amount} 元的{name}", "boundary", setup, data,
            [f"将{field}设为 {amount} 元，保存订单标识、试算结果和{name}明细。完成模拟结算。",
             f"按订单标识在独立账本回查{name}的有效流水笔数和实收合计，核对该单收费项及付款总额。"],
            raw, outcome, question,
        )
    if not rule.once or payable is None:
        return
    yield Example(
        f"同单重复和同额异单分别核对{name}", "recovery", setup,
        {"甲单提交次数": 2, "乙单提交次数": 1, "两单" + field: payable},
        [f"准备{field}均为 {payable} 元的两单。甲单提交结算后暂缓模拟回执，原单重试一次。乙单正常提交一次。",
         f"放行回执。分别按两个订单标识核对{name}的生效明细和模拟收款流水，再查是否有额外扣款。"],
        raw, f"两单各收 1 笔{name}。甲单不重复收取，乙单不能因金额相同漏收。请求次数与实际收费笔数分开。",
    )


def _route(raw, rule):
    counter, op, bound, unit = rule.term
    state, exempt, action = rule.state, rule.exempt, rule.action
    setup = f"隔离环境准备可修改{counter}和{state}的独立记录。除这条分派规则外关闭其他触发来源，记录初始任务清单。"
    for value, _, hit in comparison_samples(op, bound, unit):
        n = int(value)
        for protected in (False, True):
            state_value = exempt if protected else f"选取非 {exempt} 的有效状态"
            label = f"{counter}={n}、{state}" + ("=" if protected else "≠") + exempt
            outcome = question = ""
            if protected and rule.protected:
                outcome = f"{label} 时不得{action}，核对业务状态与任务明细中均无本次分派。"
            elif hit and not protected:
                outcome = f"{label} 应{action}，按来源确认任务确实进入对应处理队列。"
            else:
                question = f"{label} 未命中完整触发条件。此时是否由其他规则决定{action}？"
            yield Example(
                ("待确认 · " if not outcome else "") + label + " 的分派结果", "boundary", setup,
                {counter: n, state: state_value},
                [f"设定 {counter}={n}，{state} 取「{state_value}」。重读实际输入后触发一次分派判断，保留处理标识。",
                 "处理结束后按标识回查本条记录、规则轨迹和目标任务队列，核对实际去向与触发来源。"],
                raw, outcome, question,
            )


def _stock(raw, rule):
    check = f"{rule.field}为 {rule.quantity}"
    setup = f"隔离环境固定{check}，使用具备基本操作权限的账号。记录初始库存、订阅和订单快照，排除无关限制。"
    for action, allowed in rule.actions:
        subscription = action.startswith("订阅") or action.endswith("提醒")
        target = ("订阅记录" if subscription else "购物车明细" if action == "加入购物车" else
                  "报名记录" if action == "报名" else "订单" if action in ("下单", "购买") else "预约记录")
        if allowed:
            steps = [f"重新读取{rule.field}确为 {rule.quantity}，以有效资料尝试{action}，记录结果及业务标识。",
                     f"离开当前页面，独立按账号及对象重查{target}、操作轨迹与库存占用。"]
            outcome = f"{check} 时允许{action}。其他条件满足时能查到本次{target}。" + (
                "本项只核对订阅，实际通知的时机另查。" if subscription else "")
        else:
            steps = [f"保留操作前的旧页面，在另一窗口确认{check}。分别从刷新后的入口和旧页尝试{action}。",
                     f"按账号和对象独立查询{target}与库存占用明细，核对是否出现拦截后仍然写入的结果。"]
            outcome = f"{check} 时禁止{action}，不得生成本次{target}。"
        yield Example(f"{check} · {action}", "positive" if allowed else "negative", setup,
                      {rule.field: rule.quantity, "操作": action}, steps, raw, outcome)


def condition_examples(raw):
    item = condition_matrix(raw)
    if isinstance(item, Fee):
        yield from _fee(raw, item)
    elif isinstance(item, Route):
        yield from _route(raw, item)
    elif isinstance(item, Stock):
        yield from _stock(raw, item)
    elif item is not None:
        yield from count_examples(raw, item)
