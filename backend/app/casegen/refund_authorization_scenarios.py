"""以独立审核记录、渠道收件记录和权益流水区分退款发起、准入与成功。"""
from collections.abc import Iterator
from decimal import Decimal
from itertools import product

from app.casegen.boundary_scenarios import comparison_samples
from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.refund_authorization import refund_authorization
from app.requirement.service_contracts import count


def _entries(raw, entries):
    for desk in entries:
        if desk == "客服工作台":
            yield Example(
                "客服按订单号发起退款", "positive", PAYMENT_SETUP,
                {"入口": desk, "目标订单": "甲", "同额对照订单": "乙"},
                ["在客服工作台按甲的订单号查询并发起退款，保留目标标识和入口。",
                 "回查退款请求、关联订单及发起渠道，对照同额的乙单以核对关联关系。"],
                raw, "客服工作台可按订单号为甲发起退款，退款请求应关联该笔订单。",
            )
        elif desk == "商家后台":
            for own in (True, False):
                shop = "本店铺" if own else "其他店铺"
                yield Example(
                    f"商家后台发起退款 · {shop}", "permission", PAYMENT_SETUP,
                    {"入口": desk, "账号归属": "甲店", "订单店铺": shop, "目标": "甲店" if own else "乙店"},
                    [f"以甲店商家身份检查{shop}的退款发起入口，在隔离环境选择该笔订单并尝试提交。",
                     "回查生成的退款请求与店铺归属，记录是否出现跨店关联，区分入口可见与发起成功。"],
                    raw, "商家后台仅限本店订单，本例属于本店，可发起退款。" if own
                    else "商家只能为本店订单发起退款，不得为乙店生成有效退款请求。",
                )
        else:
            for operation, orders in [("批量", ["甲", "乙"]), ("人工补退", ["丙"])]:
                yield Example(
                    f"运营后台 · {operation}", "positive", PAYMENT_SETUP,
                    {"入口": desk, "操作": operation, "订单": orders},
                    [f"选取满足{operation}前提的订单，进入运营后台提交{operation}操作，记录选中的订单及申请标识。",
                     "按订单逐笔回查退款申请、关联范围和操作入口，核对有无漏单、串单或多发。"],
                    raw, f"运营后台支持{operation}发起退款，本次应可按所选订单发起申请。",
                    "批量操作部分失败时如何反馈和重提？" if len(orders) > 1 else "人工补退的准入范围和次数限制是什么？",
                )


def _finance(raw, op, literal, permission):
    bound = Decimal(literal)
    if permission:
        yield Example(
            "财务角色的退款审核权限", "permission", PAYMENT_SETUP,
            {"角色": "财务人员", "对象": "待审核退款申请"},
            ["给模拟账号配置财务人员角色，记录已生效的权限，以该身份打开一笔待审核申请。",
             "提交审核意见，从审批历史回查处理人、角色和意见，区分查看与实际审核。"],
            raw, "财务人员拥有退款审核权限，可以对该申请执行审核。其他角色的权限范围另核。",
        )
    samples = list(comparison_samples(op, bound, "元"))
    for value, name, hit in samples:
        if value == 0:
            yield Example(
                "零金额对照的受理条件", "boundary", PAYMENT_SETUP,
                {"单笔退款元": str(value), "阈值元": literal},
                ["保持其余字段合规，尝试将本次申请金额置零。", "回查受理反馈和审核节点，保留是否进入金额比较的依据。"],
                raw, question="零金额申请能否受理，在哪一步校验，是否进入审核？",
            )
            continue
        result = ("必须由财务二次审核，审核通过前不得向渠道发起退款。" if hit else
                  "未达到本条财务二审的触发条件，其他审核依据另核。")
        yield Example(
            f"财务二审 · {name} · {value} 元", "boundary", PAYMENT_SETUP,
            {"单笔退款元": str(value), "阈值元": literal, "比较": op, "触发财务二次审核": hit},
            [f"选取可退金额充足的订单，仅改变单笔退款金额为 {value} 元。提交申请，保留金额明细和审批轨迹。",
             "按实际入审金额与阈值逐分比较，回查财务节点及其触发依据，对照模拟渠道收到的请求。"],
            raw, f"{value} 元{result}",
        )
    hit_amount = str(samples[-1][0])
    for status in ("待审核", "驳回", "通过"):
        result = ("该笔业务向渠道发起退款的时刻不能早于财务二审通过时刻。" if status == "通过" else
                  f"财务二审仍为{status}，尚未通过，不得向渠道发起本笔退款。")
        yield Example(
            f"财务二审与渠道发起顺序 · {status}", "state_transition", PAYMENT_SETUP,
            {"单笔退款元": hit_amount, "二审结果": status},
            [f"提交 {hit_amount} 元的退款，完成前置审核，将财务二审置于{status}。保存节点和业务时间。",
             "在模拟渠道按同一请求标识回查收件记录，按时间排入审核历史，检查有无先送达再补审。"],
            raw, result,
        )


def _audit(raw, kind, parts):
    refund = kind == "log"
    topic = "退款请求" if refund else "资金相关操作"
    fields = list(parts[:-1])
    sample = {"操作人": "模拟用户甲", "操作入口": "演练入口甲", "退款原因": "演练退货", "退款金额": "26.40",
              "请求来源IP": "192.0.2.15", "操作时间": "模拟日 10:00", "请求来源": "模拟客户端甲"}
    data = ({"请求字段": {k: sample[k] for k in fields}} if refund else {"资金动作": ["模拟收款", "模拟退款"]})
    start = f"在隔离账本执行演练中的{topic}，保留原请求、操作者和处理时间。"
    yield Example(
        f"{topic}的日志完整性", "positive", PAYMENT_SETUP,
        {"核对": "记录", "原文要求字段": fields, **data},
        [start, "按操作标识独立回查日志，对照原始记录逐项核对归属、缺失和错绑。只留脱敏比对结果。"],
        raw, "每笔退款请求必须写入日志，记录" + "、".join(fields) + "。" if refund
        else "每项资金相关操作均应写入审计日志，逐笔核对有无遗漏。",
    )
    for op in ("修改", "删除"):
        yield Example(
            f"{topic}日志的{op}保护", "permission", PAYMENT_SETUP,
            {"核对": op, "对象": topic, "日志": "隔离环境合成记录"},
            [start + "核实已生成日志并保留脱敏只读快照。",
             f"仅在隔离演练界面检查{op}操作，按原标识重新回查日志，逐项对照内容与存在性。不接触真实记录。"],
            raw, f"{topic}的日志不可{op if op == '删除' else parts[-1]}，原记录应保持完整。",
        )


def _definition(raw):
    paid = Decimal("82.50")
    for value, name in [(paid - Decimal("0.01"), "少一分"), (paid, "等额"), (paid + Decimal("0.01"), "多一分")]:
        match = value == paid
        yield Example(
            f"按实付金额识别全额退款 · {name}", "boundary", PAYMENT_SETUP,
            {"订单原价元": "100.00", "订单实付元": str(paid), "退款金额元": str(value)},
            ["以没有其他退款的订单为对照，独立回查实付金额，记录原价与实际收款的差额。",
             f"把 {value} 元作为分类输入，逐分比较本次退款与订单实付，核对类型判定，另记金额校验。"],
            raw, f"{value} 元与实付金额一致，符合全额退款定义。" if match
            else f"{value} 元不等于实付金额，不符合本条的全额退款定义。",
        )


def _eligibility(raw, allowed):
    for state, active in product((*allowed, "待支付", "已关闭"), (False, True)):
        ok = state in allowed and not active
        label = "已有处理中退款" if active else "无处理中退款"
        missing = []
        if state not in allowed:
            missing.append("订单状态不在允许范围")
        if active:
            missing.append("存在处理中的退款单")
        yield Example(
            f"全额退款准入 · {state} · {label}", "positive" if ok else "negative", PAYMENT_SETUP,
            {"订单状态": state, "存在处理中退款单": active, "满足本条条件": ok},
            [f"设置订单为{state}，准备{label}的记录，保留退款单列表。发起全额退款请求。",
             "按同一订单回查两项校验依据和结果，记录其他前置条件的影响。单独观察后续处理。"],
            raw, "订单状态和处理中的退款单检查均满足，本条校验通过。" if ok
            else "、".join(missing) + "，不满足本条全额退款校验。",
        )


def _applied(raw, assets):
    start = "模拟全额退款成功事件，留存原订单、支付单和已实际发放的权益明细。"
    for key, lookup, verdict in [
        ("支付单状态", "按支付标识回查支付单及状态变更历史，不用订单标识代替。",
         "支付单状态应置为已全额退款。"),
        ("订单标识", "按原订单回查退款标识与对应退款单，分开记录订单的其他字段。",
         "订单应附加全额退款标识。"),
    ]:
        yield Example(f"全额退款成功 · {key}", "state_transition", PAYMENT_SETUP,
                      {"核对": key, "事件": "全额退款成功"}, [start, lookup], raw, verdict)
    for asset in assets:
        value = {"积分": 23, "成长值": 7}[asset]
        yield Example(
            f"全额退款成功 · {asset}扣回", "state_transition", PAYMENT_SETUP,
            {"核对": asset, "事件": "全额退款成功", "已发放": value},
            [f"预先为本单发放 {value} 个单位的{asset}，保证当前可用数量足够。"+start,
             f"回查{asset}的发放与扣回流水，核对时间、用户、来源订单和净变动。"],
            raw, f"本单实际发放的 {value} 个单位{asset}应同步扣回。",
        )


def _coupon(raw, days):
    for label in ("退款可返", "退款不返"):
        eligible = label == "退款可返"
        yield Example(
            f"全额退款用券 · {label}", "state_transition", PAYMENT_SETUP,
            {"券标注": label, "原面额元": "25.00", "退款金额元": "75.00", "原剩余有效天数": days+1},
            [f"用一张标注“{label}”的 25.00 元券完成支付，保存券规则、实际使用记录和到期时间。发起全额退款。",
             "退款完成后，回查券包、券流水和退款详情。核对是否返还、面额、有效期和不返还说明。"],
            raw, (f"该券按原面额 25.00 元返还，有效期重置为 {days} 天。" if eligible
                  else "该券不返还，仅在退款详情中说明。"),
            "重置有效期以哪个事件起算，采用哪个时区和截止时刻？" if eligible else "",
        )


def refund_authorization_examples(raw: str) -> Iterator[Example]:
    if not (rule := refund_authorization(raw)):
        return
    kind, parts = rule
    if kind == "entries":
        yield from _entries(raw, parts)
    elif kind == "review":
        yield from _finance(raw, *parts)
    elif kind in ("log", "audit"):
        yield from _audit(raw, kind, parts)
    elif kind == "definition":
        yield from _definition(raw)
    elif kind == "eligibility":
        yield from _eligibility(raw, parts)
    elif kind == "settled":
        yield from _applied(raw, parts)
    elif kind == "coupon":
        yield from _coupon(raw, count(parts[0]))
