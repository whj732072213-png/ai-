"""以整数分和退款单关联记录为准。将确认的约束和未说明的资金处理分别交付。"""
from collections.abc import Iterator

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.casegen.temporal_scenarios import workday_example
from app.requirement.refund_amounts import refund_amount


def _selection(raw):
    for selected in (["甲"], ["甲", "丙"]):
        names = "、".join(selected)
        yield Example(
            f"部分退款选择商品 · {names}", "positive", PAYMENT_SETUP,
            {"订单商品": ["甲", "乙", "丙"], "所选商品": selected, "对照商品": "乙"},
            [f"准备含甲、乙、丙三件不同商品的订单。按商品发起部分退款，只勾选{names}并提交。",
             "按关联标识回查退款单商品明细，对照原订单和未选的乙商品，逐个核对商品标识。"],
            raw, f"部分退款可选中{names}，关联商品范围与所选项一致，不包含乙。",
        )


def _amount(raw: str, tolerance: int):
    cap = 10000
    for requested in sorted({-1, 0, 1, cap-1, cap, cap+1, cap+tolerance}):
        valid = 0 < requested <= cap
        yield Example(
            f"退款金额 · 手工申请 {requested} 分", "boundary", PAYMENT_SETUP,
            {"可退金额分": cap, "申请金额分": requested, "差额来源": "人工输入", "满足金额约束": valid},
            [f"准备可退 {cap} 分的订单，关闭舍入模拟。手工输入 {requested} 分发起退款，保留原始请求。",
             "回查本次金额校验及采用的可退金额快照，分别核对正数与上限条件。排除其他审批环节影响。"],
            raw, f"申请 {requested} 分{'符合' if valid else '不符合'}金额约束，必须大于 0 分且不超过 {cap} 分。",
        )
    if not tolerance:
        return
    for diff in (-tolerance, tolerance, tolerance+1):
        amount = cap + diff
        within = abs(diff) == tolerance
        yield Example(
            f"有舍入凭据 · 差额 {diff:+d} 分", "boundary", PAYMENT_SETUP,
            {"可退金额分": cap, "申请金额分": amount, "差额来源": "已核实舍入",
             "舍入误差": f"{abs(diff)} 分", "约定误差分": tolerance},
            [f"在金额校验前注入已核实的舍入计算记录。可退 {cap} 分，申请 {amount} 分，保留舍入前后记录。",
             "提交退款校验，独立相减并取绝对值，核对业务使用的金额、舍入依据和等值判断。"],
            raw, (f"舍入差额为 {tolerance} 分，申请金额视为等于可退金额。"
                  if within else f"舍入差额超过 {tolerance} 分，不能用该容差认定与可退金额相等。"),
        )
    yield Example(
        "差额相同但缺舍入凭据", "negative", PAYMENT_SETUP,
        {"可退金额分": cap, "申请金额分": cap+tolerance, "差额来源": "未核实", "舍入凭据": None},
        ["仅保留差额，移除舍入依据。提交同一可退上限的退款校验，记录是否要求补充资料。",
         "与有完整凭据的快照对照，回查等值判断、拟入账值及余额变化，暂停真实付款。"],
        raw, question="凭哪些凭据判断差额来自舍入？依据不全时如何处理，认定相等后按申请还是可退金额入账？",
    )


def _last(raw: str, limit: int):
    paid = (limit+2)*100
    for seq in (limit, limit+1):
        previous = seq-1
        extra = seq > limit
        yield Example(
            f"同一订单部分退款 · 第 {seq} 次", "negative" if extra else "boundary", PAYMENT_SETUP,
            {"实付分": paid, "已完成次数": previous, "累计已退分": previous*100, "申请序号": seq,
             "申请金额分": 100, "动作": "继续部分退款"},
            [f"准备实付 {paid} 分的订单，已有 {previous} 次成功部分退款，每次 100 分。回查次数及剩余可退金额。",
             f"对同一订单申请第 {seq} 次部分退款 100 分，核对次数校验结果和关联记录。排除余额不足的影响。"],
            raw, (f"已经达到 {limit} 次上限，不得继续部分退款。"
                  if extra else f"第 {seq} 次处于允许的次数范围内，不应因超过 {limit} 次被拦截。"),
        )
    yield Example(
        f"第 {limit} 次部分退款完成后仍余 200 分", "state_transition", PAYMENT_SETUP,
        {"实付分": paid, "已完成次数": limit, "累计已退分": limit*100, "剩余分": 200, "动作": "剩余款处理"},
        [f"为同一订单完成 {limit} 次部分退款，每次 100 分。以实付 {paid} 分减去成功退款合计，核对剩余 200 分。",
         "分别尝试对余款发起部分退款和全额退款收尾，核对可用路径、历史流水和本次处理范围。"],
        raw, f"完成 {limit} 次部分退款后仍有余款，剩余金额只能通过全额退款收尾。",
    )
    yield Example(
        "部分退款失败后再次计次", "recovery", PAYMENT_SETUP,
        {"已完成次数": limit-1, "失败次数": 1, "实付分": paid, "动作": "失败后重新申请"},
        [f"准备已完成 {limit-1} 次部分退款的订单，再模拟一次退款失败，保存各笔状态。",
         "重新申请部分退款，回查限次校验引用的退款记录，比较申请次数与成功次数。"],
        raw, question="失败、撤销和处理中记录分别是否计入部分退款次数？",
    )


def _wallet(raw: str, days: int, reasons: tuple[str, ...]):
    confirmed = {"渠道结论": "已确认不支持原路退回"}
    for reason in reasons or ("该笔渠道不支持原路退回",):
        yield Example(
            f"退回余额 · {reason}", "recovery", PAYMENT_SETUP,
            {**confirmed, "原因": reason, "审核": "财务已通过"},
            [f"为该笔支付准备渠道回执，确认因“{reason}”不支持原路退回，发起退款并完成财务审核。",
             "按退款单回查原支付渠道、实际退款方式、详情页及原因记录，核对与渠道回执的对应关系。"],
            raw, "转为余额退款，退款详情注明方式变更及原因，所列原因与该笔回执一致。",
        )
    yield Example(
        "余额退款 · 财务审核未通过", "negative", PAYMENT_SETUP,
        {**confirmed, "审核": "未通过", "退款金额分": 900},
        ["对已确认不支持原路退回的退款提交转余额申请。保留未通过的财务审核记录。",
         "推进模拟时间并回查余额账本，把同一退款单的入账事件与审核状态对照。"],
        raw, "财务审核未通过，不得将该笔退款计入余额。",
    )
    calendar = workday_example(days)
    yield Example(
        f"余额退款 · 财务审核后 {days} 个工作日", "boundary", PAYMENT_SETUP,
        {**confirmed, **calendar, "审核": "财务已通过", "日历假设": "周一至周五，排除模拟休息日"},
        [f"模拟财务于 {calendar['起始日']} 审核通过，保存时间。核实日历，演练按次工作日起算，"
         f"排除模拟休息日，独立算到 {calendar['次工作日起算示例']}。",
         "按确认后的业务日历推进到期限末及下一工作日，回查同笔余额账本首次入账时刻，核对是否超期。"],
        raw, f"该笔余额退款在财务审核后 {days} 个工作日内到账。",
        "以哪个地区的工作日历和时区为准，审核当日是否计入，起算时刻及到期时刻如何确定？",
    )
    yield Example(
        "原路退款失败但渠道能力未知", "recovery", PAYMENT_SETUP,
        {"渠道结论": "请求超时，尚未确认不支持", "审核": "未申请"},
        ["模拟一次原路退款请求超时，不提供渠道不支持的结论，保存请求和查询记录。",
         "回查原退款状态、余额路径和审核入口，核对是否需要先向渠道确认。"],
        raw, question="一次渠道失败需经过哪些状态查询和重试才能认定不支持原路退回？",
    )


def _all_items(raw: str, clause: str):
    yield Example(
        "最后一件商品完成退款", "state_transition", PAYMENT_SETUP,
        {"商品甲": "退款成功", "商品乙": "处理中", "下一事件": "乙退款成功"},
        ["在两件商品的订单中完成甲的退款，保留乙退款处理中的快照和订单退款类型。",
         "模拟最后一件商品乙退款完成，按各商品流水确认全部成功，再回查订单类型和变更来源。"],
        raw, "所有商品均已完成退款后，订单自动转为全额退款。",
    )
    yield Example(
        f"全额退款后的券规则 · 第 {clause} 条", "state_transition", PAYMENT_SETUP,
        {"优惠券": "已使用", "商品状态": "全部已退款", "引用条款": clause},
        ["用含优惠券的订单完成最后一件商品退款，记录订单、原券规则及券流水。",
         f"回查全额退款转换后的券包变化，取得第 {clause} 条生效版本后逐项比对。"],
        raw, question=f"第 {clause} 条针对该券的返还条件、金额、有效期和例外分别是什么？",
    )


def _coupon(raw):
    for remaining in (4999, 5000, 5001):
        relation = "低于" if remaining < 5000 else "等于" if remaining == 5000 else "高于"
        yield Example(
            f"部分退款 · 剩余商品金额{relation}用券门槛", "boundary", PAYMENT_SETUP,
            {"门槛分": 5000, "剩余商品金额分": remaining, "对照": relation, "原商品金额分": 8000,
             "退回商品金额分": 8000-remaining, "已用优惠券面额分": 500},
            [f"使用门槛 5000 分的优惠券，准备商品合计 8000 分的订单。仅退一件，保留商品合计 {remaining} 分。",
             "部分退款完成后回查用券记录、券包及账本，核对优惠券返还记录和任何追回、补发的优惠差额。"],
            raw, "剩余商品金额低于门槛，券包不返还优惠券。账本不追回已享优惠，也不返还优惠。"
            if remaining < 5000 else "部分退款不返还优惠券。",
        )


def _discount(raw, reference):
    data = {"所退商品": "甲", "对照商品": "乙", "甲原价分": 1000, "已知优惠分": 120, "实付分": 880}
    yield Example(
        "部分退款同步扣减所退商品优惠", "positive", PAYMENT_SETUP, data,
        ["准备甲乙两件商品的订单，先核对甲的优惠明细与实付，再只对甲发起退款，保留退款前后快照。",
         "按退款单号比对甲的优惠扣减记录、用户到账流水与退款构成，排查优惠是否另行入账。分开留存乙的明细。"],
        raw, "甲对应的优惠同步扣减，用户不收到优惠部分。具体扣减算法需依据引用条款复算。",
    )
    yield Example(
        f"核实第 {reference} 条的优惠分配依据", "boundary", PAYMENT_SETUP, data,
        ["取同一订单的优惠分摊记录，标出扣减前的份额、计价单位和适用规则版本。",
         "取得引用条款后据此复算，逐件对照退款后的优惠明细与差额。"],
        raw, question=f"请提供第 {reference} 条的有效版本，如何分配各件优惠、处理精度和差额？",
    )


def refund_amount_examples(raw: str) -> Iterator[Example]:
    if not (rule := refund_amount(raw)):
        return
    kind, parts = rule
    if kind == "discount":
        yield from _discount(raw, parts[0])
    elif kind == "selection":
        yield from _selection(raw)
    elif kind == "amount":
        yield from _amount(raw, int(parts[0]) if parts else 0)
    elif kind == "last":
        yield from _last(raw, int(parts[0]))
    elif kind == "wallet":
        yield from _wallet(raw, int(parts[0]), parts[1:])
    elif kind == "auto":
        yield from _all_items(raw, parts[0])
    elif kind == "coupon":
        yield from _coupon(raw)
