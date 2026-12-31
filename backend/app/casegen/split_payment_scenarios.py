"""从支付单、渠道单和余额账本独立回查组合支付的先后顺序和流向。"""
from collections.abc import Iterator

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.split_payment import split_payment


def _available(raw, due=10000):
    for balance in (0, 1, due-1, due, due+1):
        valid = 0 < balance < due
        yield Example(
            f"组合支付准入 · 余额 {balance} 分", "boundary", PAYMENT_SETUP,
            {"应付分": due, "余额分": balance, "符合余额条件": valid},
            [f"准备应付 {due} 分的订单，账户余额设为 {balance} 分，保持其他支付条件一致，重新进入收银台。",
             "尝试选择组合支付，回查本次准入判定采用的应付金额和余额，分别核对两个严格不等式。"],
            raw, "该笔订单满足组合支付的余额条件。" if valid else "余额不在严格区间内，组合支付不可用。",
        )


def _debit(raw):
    due = 10000
    for balance in (1, 2500, due-1):
        channel = due-balance
        data = {"应付分": due, "余额分": balance, "渠道实付分": channel, "所选渠道": "渠道甲"}
        submit = (f"准备余额 {balance} 分和应付 {due} 分的订单。选择余额与渠道甲组合支付，"
                  "模拟渠道成功，保留逐笔请求与扣款事件顺序。")
        yield Example(
            f"组合扣减顺序 · 余额 {balance} 分", "positive", PAYMENT_SETUP, data,
            [submit, "回查余额扣减记录和渠道甲扣款请求，按发生顺序排列，独立用应付减去余额复算渠道金额。"],
            raw, f"先扣减余额 {balance} 分，剩余 {channel} 分由所选渠道甲支付。",
        )
        if balance == 2500:
            yield Example(
                "组合支付 · 支付单的两笔记录", "positive", PAYMENT_SETUP, data,
                [submit, "按同一支付单回查余额与渠道明细，逐笔对照来源，再加总核对原应付。"],
                raw, f"支付单分别记录余额 {balance} 分和渠道实付 {channel} 分，合计 {due} 分。",
            )
            yield Example(
                "组合支付 · 渠道单的实付记录", "positive", PAYMENT_SETUP, data,
                [submit, "按支付单关联回查渠道甲的渠道单，对照余额流水、订单应付和实际渠道扣款。"],
                raw, f"渠道单仅记录渠道实付 {channel} 分，不计入余额扣减。",
            )


def _reverse(raw):
    channel, wallet = 7500, 2500
    for prev_channel, prev_wallet, amount in (
        (0, 0, channel-1), (0, 0, channel), (0, 0, channel+1), (0, 0, channel+wallet),
        (1000, 0, channel-1000+1), (channel, 0, 100), (channel, 300, 2200),
    ):
        refund = min(channel-prev_channel, amount)
        rest = amount-refund
        if not refund:
            outcome = f"渠道部分已退完，本次退渠道 0 分，退余额 {rest} 分。"
        elif not rest:
            outcome = f"本次优先退渠道 {refund} 分，退余额 0 分。"
        else:
            outcome = f"先退渠道 {refund} 分，渠道部分退完后再退余额 {rest} 分。"
        yield Example(
            f"逆序退款 · 已退 {prev_channel+prev_wallet} 分后再退 {amount} 分", "boundary", PAYMENT_SETUP,
            {"原渠道实付分": channel, "原余额实付分": wallet, "渠道已退分": prev_channel, "余额已退分": prev_wallet,
             "本次退款分": amount, "本次退渠道分": refund, "本次退余额分": rest},
            [f"以余额 {wallet} 分、渠道 {channel} 分完成组合支付。准备渠道已退 {prev_channel} 分、余额已退 "
             f"{prev_wallet} 分的成功流水。按两种来源分别扣除已退，再发起 {amount} 分退款。",
             "逐步模拟各笔退款完成，回查渠道和余额的退款顺序与金额。核对本次合计，并逐项检查累计值未超原实付。"],
            raw, outcome,
        )


def _failed(raw):
    failed = {"渠道退款": "失败", "退款金额分": 300}
    for status in ("未提交", "审核中", "未通过", "已通过"):
        approved = status == "已通过"
        yield Example(
            f"渠道退款失败 · 财务审核{status}", "recovery" if approved else "negative", PAYMENT_SETUP,
            {**failed, "财务审核": status},
            [f"模拟渠道应退 300 分但失败，保持渠道未退回。将该笔财务审核置为“{status}”，再尝试转余额。",
             "回查财务审核记录、退款路径变更与余额账本，按同一笔退款核对批准时刻与转余额的先后顺序。"],
            raw, "本笔财务审核已通过，满足转余额的审核前提。" if approved else
            "渠道退款未完成且未取得财务批准，不得直接退至余额。",
        )
    yield Example(
        "渠道失败后重试完成", "recovery", PAYMENT_SETUP,
        {**failed, "渠道退款": "重试完成", "财务审核": "未提交"},
        ["模拟渠道退款 300 分失败后通过同一渠道完成退款，保留前后回执，不提交转余额审核。",
         "回查退款路径、渠道退款实收与余额流水，按渠道应退金额核对本次去向。"],
        raw, "本笔 300 分已通过渠道退回，不再将同一款项转至余额。",
    )
    yield Example(
        "渠道恢复与财务批准同时到达", "recovery", PAYMENT_SETUP,
        {**failed, "渠道退款": "恢复回执待处理", "财务审核": "批准事件待处理"},
        ["暂停模拟渠道回执和财务审核通知，在同一屏障释放两个事件，保存各自处理顺序。",
         "按同一退款标识回查生效路径、余额账本和渠道结果，记录是否发生重复退款。"],
        raw, question="渠道恢复与财务批准同时到达时优先哪条路径，重复入账如何防止和冲正？",
    )


def split_payment_examples(raw: str) -> Iterator[Example]:
    if rule := split_payment(raw):
        yield from {"available": _available, "debit": _debit, "reverse": _reverse, "failed": _failed}[rule.kind](raw)
