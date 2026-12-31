"""不等价票、对调退订对象和他单对照。票款按合成初态算，不从真实订单取数。"""
from collections.abc import Iterator
from decimal import Decimal

from app.casegen.scenario import Example
from app.fixtures.recipes import CATALOG
from app.requirement.partial_claims import partial_claim, release_form


def _approval(quote: str, form: str) -> Iterator[Example]:
    setup = ("隔离环境用模拟退单服务。目标订单只占甲池一个名额，同房型另一订单占乙池。"
             "固定总量，停止其他库存变更，保留审批和占用编号。")
    yield Example(
        "按审批单核对退单流转和名额归还的库存池", "state_transition", setup,
        {"甲池原可售": 2, "乙池原可售": 5, "目标占用": "甲池 1 个", "退订范围": "整单"},
        [f"核对目标订单原占用，审批通过该笔全退申请。不手动催办，按审批号回查对应{form}的执行记录。",
         "记录审批和释放事件，按占用编号回查甲池释放明细。分别刷新两池可售数，核对另一单的占用。",
         "独立复算甲池 2 + 1 = 3。即使总数正确，若乙池多出名额而甲池没变，也记为归还错池。"],
        quote, f"审批通过后自动执行对应{form}，同步释放目标订单的原占用。甲池由 2 增至 3，乙池仍为 5。"
    )
    yield Example(
        "待确认 · 同房仍有人时名额怎么算", "boundary",
        "隔离环境另备同住两人的一笔订单，使用模拟端。先保留乘客、票、房间及库存池占用明细。",
        {"申请": "仅一人", "同行": "一人仍住", "记录": "审批前后各一次"},
        ["只对其中一人提交退单审批。若不支持部分退订，记录入口与限制，暂停判定。",
         "通过审批后逐人回读票和占用明细，记录房间、池可售的实际变化。单独记录退单执行与资金结果。"],
        quote, question="是否支持部分退订？同房仍有人时，按人数、床位还是整间房释放？"
    )


def _submit(rule, target: str) -> str:
    steps = f"只选 {target} 办理退订，保存申请号与票号。"
    if rule.trigger:
        steps += f"停在待审时记录原状态与时间，再模拟{rule.trigger}，保留审批号和处理时点。"
    return steps + "确认退订处理完成，未完成先查原因。"


def _amounts(quote, rule, setup, labels, control):
    # 对调对象后重算，不能把原价、总价或总价除以人数当成应退额。
    high = rule.deduction or Decimal(0)
    base = Decimal(120) + (high if high >= 120 else 0)
    values = rule.prices or tuple(base + i*55 for i in range(len(labels)))
    fares = dict(zip(labels, values, strict=True))
    total = sum(values)
    fee = rule.deduction if rule.deduction is not None else Decimal("12.50") if rule.fee else Decimal(0)
    fee_note = (f"每张退票按约定扣除{rule.fee} {fee:.2f} 元。" if rule.deduction is not None else
                f"演练设每张退票已发生{rule.fee} {fee:.2f} 元，从明细独立回读，实际按发生额替换。" if rule.fee else "")
    setup += "各票按独立票价付清。" + fee_note + "隔离其他优惠及费用，确认结算完成条件。"
    options = [[rule.person]] if rule.person else [labels[:rule.take]]
    if not rule.person and not rule.fixed_position:
        options.append(labels[-rule.take:])
    for tickets in options:
        retain = [t for t in labels if t not in tickets]
        target = "、".join(tickets)
        gross = sum(fares[t] for t in tickets)
        net = gross - fee * len(tickets)
        calculation = " + ".join(f"{fares[t]:.2f}" for t in tickets)
        if rule.fee:
            calculation += f" − {len(tickets)} × {fee:.2f}（{rule.fee}）"
        calculation += f" = {net:.2f} 元" if len(tickets)>1 or rule.fee else " 元"
        data = {"退订票": target, "保留票": retain, "他单票": control,
                "票款（元）": {key: f"{v:.2f}" for key, v in fares.items()}, "整单（元）": f"{total:.2f}"}
        if rule.fee:
            data[f"每人{rule.fee}（元）"] = f"{fee:.2f}"
        yield Example(
            f"仅退 {target} 的票款，按原票复算 {net:.2f} 元", "positive", setup, data,
            [f"从原支付明细核对整单实付 {total:.2f} 元。" + _submit(rule, target),
             f"待约定的结算完成，按票号和申请号回查模拟退款流水。独立复算 {calculation}，"
             "逐张核对退款明细，排查串票、退整单和按人数均摊。" + ("对照审批与出款时点。" if rule.trigger else ""),
             f"逐张回读 {'、'.join(retain)} 的退款记录，应无本次出款。另查他单 {control} 识别串单。"],
            quote, f"只退 {target} 的票款 {calculation}，{'、'.join(retain)} 的退款合计 0.00 元。"
        )


def partial_examples(quote: str) -> Iterator[Example]:
    if form := release_form(quote):
        yield from _approval(quote, form)
        return
    rule = partial_claim(quote)
    if not rule:
        return
    # 只取现有隔离样本的标识，不继承审批、扣款、库存释放的演练约定。
    recipe = CATALOG["partial" if rule.size == 2 else f"partial_{rule.size}"]
    *party, other = recipe.initial
    refs = ["甲", "乙"] if rule.person else [t["ticket_ref"] for t in party]
    targets = [rule.person] if rule.person else refs[:rule.take]
    target, control = "、".join(targets), other["ticket_ref"]
    retain = [t for t in refs if t not in targets]
    setup = (f"在隔离环境准备订单 {party[0]['order_ref']}，{rule.size} 人各有一张有效票。"
             f"另存他单 {other['order_ref']} 的 {control} 作对照。每项从原始副本开始。")
    if rule.refund or rule.replay or rule.refusal:
        setup += "仅使用模拟退款。"
    if rule.fixed_position:
        setup += f"按原订单顺序标记 {'、'.join(refs)}，最后一人固定为 {refs[-1]}。"
    if rule.room or rule.last:
        setup += f"本单乘客同住一间{rule.room or rule.last}。"
    data = {"退订票": target, "保留票": retain, "他单票": control}
    if rule.refusal:
        peer = retain[0]
        yield Example(
            f"{rule.trigger}只释放 {target} 的{rule.keep}", "state_transition", setup,
            {**data, "处理": rule.trigger},
            [f"分别保存两人{rule.keep}的原编号。只提交 {target} 的退订，保留申请号，模拟{rule.trigger}。",
             f"按申请号查释放记录，重开两人的占用明细，用原编号检查有没有串人或整单释放。"],
            quote, f"{rule.trigger}后只释放 {target} 的{rule.keep}，{peer} 原{rule.keep}仍保留。"
        )
        yield Example(
            f"{target} 退款被拒绝后核对 {peer} 的{rule.refusal}", "negative", setup,
            {**data, "处理": "退款被拒绝"},
            [f"记录 {peer} 的{rule.refusal}。申请退订 {target}，模拟该人的退款被拒绝并保存回执。",
             f"按原订单独立回查 {peer} 的资格明细。与操作前的资格和适用对象逐项对照。"],
            quote, f"{target} 的退款被拒绝时，{peer} 的{rule.refusal}保持原值。"
        )
        return
    if rule.trigger:
        setup += f"分别保留申请和{rule.trigger}的回执，仅在{rule.trigger}后判定。"
    action = _submit(rule, target)
    if resource := rule.keep:
        unchanged = "仍然有效" if resource in ("预订", "预定", "船票", "车票") else "仍由原乘客占用"
        peers = "（" + "、".join(retain) + "）" if rule.original_channel else ""
        assignment = {ticket: f"R{i:02}" for i, ticket in enumerate(refs, 1)}
        yield Example(
            f"退 {target} 后逐人核对其余 {len(retain)} 人的{resource}", "state_transition", setup,
            {**data, resource+"原编号": assignment},
            [f"按票号逐一记录原{resource}编号和有效状态，确认所有人都有独立的{resource}记录。",
             action, f"重开订单，逐张核对 {'、'.join(retain)} 与原{resource}的关联和状态。"
             f"检查是否误退整单、漏留一人或只保留了数量。另查他单 {control}。"],
            quote, f"{target} 已取消。其余 {len(retain)} 人{peers}的{resource}{unchanged}，按原编号逐人核对。"
        )
    if rule.last:
        yield Example(
            f"最后一人也取消时回查整间{rule.last}", "state_transition", setup, data,
            [action, f"核实 {retain[0]} 的{rule.keep}仍有效，再办理该人的取消。记录两次处理的先后次序。",
             "分别按两次申请回读原房间的占用和释放记录，核对整间释放的实际时点。"],
            quote, f"仅退第一人时仍保留另一人的{rule.keep}。最后一人也取消后应释放整间{rule.last}。"
        )
    if rule.refund == "fare":
        checks = list(_amounts(quote, rule, setup, refs, control))
        yield from checks
        # 重提必须与第一次核对同一组票、费用和金额。零笔出款不能证明防重有效。
        first = checks[0]
        setup, data = first.setup, first.data
        if rule.original_channel:
            price = data["票款（元）"][target]
            peer = retain[0]
            yield Example(
                f"{target} 的 {price} 元是否回到原支付渠道", "positive",
                setup + "准备原支付渠道和同一付款人的另一收款渠道，保存原交易对应的支付工具和收款方标识。",
                {"退订票": target, "保留票": retain, "应退（元）": price, "原支付渠道": "渠道一", "其他收款渠道": "渠道二"},
                [action, f"用 {target} 的票关联原支付交易，从模拟渠道独立回查实际退款去向、金额和收款标识。",
                 f"分别核对渠道一、渠道二和 {peer} 的明细。总额相等也要排除转入其他账户或仅回写平台退款状态。"],
                quote, f"{target} 的 {price} 元退回原支付渠道一及原付款账户。其他渠道及 {peer} 票下本次退款为 0.00 元。",
            )
        before = f"先按票号核实首次已结算并有实际模拟出款。{first.outcome}保存流水号与累计金额。首次少退、错退或未退时暂停防重判定。"
        after = "待处理结束，逐笔对比出款次数与累计金额，检查是否先重复出款再冲正。"
        question = "重复申请如何识别，怎样核实是否重复退款？"
    elif rule.refund == "recipient":
        before = "先核实首次模拟出款确实到了指定游客，保存实际金额及流水。尚未出款时暂停防重判定。"
        after = "按收款人回查本次出款次数与累计金额，不能只看页面提示。"
        question = "怎样识别同一申请，重复提交时如何处理已付的款项？"
        yield Example(
            "取消一人后独立核对退款对象", "positive", setup,
            {**data, "对象": "每人使用不同模拟收款标识"},
            [action, "按退票申请回读退款对象，关联原游客和模拟收款明细，核对另外人员未收到这笔款。"],
            quote, f"退款对象仅为 {target} 对应的被取消游客。", "应退金额及退款路径如何确定？"
        )
    elif rule.refund == "none":
        before = "按首次申请和原支付记录查有无模拟出款，零笔也要记录。"
        after = "观察期结束后回查两次请求。票款应始终没有出款，先退后冲也记为异常。"
        question = "重复申请如何处理？核实未出款的观察期多长？"
        yield Example(
            "取消成功与不退票款分开核对", "negative", setup, data,
            [action, "核实约定的出款观察期已结束。按本次申请和原支付明细回查模拟账本，排除正在处理的记录和先退后冲。"],
            quote, f"不能退还 {target} 的票款。未到观察期末不能判定通过。"
        )
    elif rule.replay:
        before = "先确认首次退订是否应退、应退多少。核实该笔模拟出款已完成并保存流水，否则本项受阻。"
        after = "核对两次请求涉及的出款次数与累计金额。"
        question = ""
    else:
        before = f"保存首次取消记录和其余乘客的{rule.keep}明细。"
        after = f"按票号对比两次处理后的取消次数、其余乘客的{rule.keep}编号及状态。"
        question = "怎样识别重复提交？是否会对保留的乘客产生影响？"
    outcome = ""
    if rule.replay:
        outcome = ("两次申请均不得退还票款，无实际出款。" if rule.refund == "none" else
                   "首次应退的款项已正确结算。同一笔退订不得重复退款，再次提交后累计出款金额不增加。")
    yield Example(
        f"{'' if rule.replay else '待确认 · '}{rule.size} 人订单重复提交同一笔退订", "idempotency", setup, data,
        [action, before, f"从原页面重复提交同一申请。按原票 {target} 核对两次响应、处理记录和订单状态。", after],
        quote, outcome, "部分退订后应显示什么订单状态？" + ("" if rule.replay else question)
    )
