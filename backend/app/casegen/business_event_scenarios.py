"""业务动作、回执与最终账本分别核验。重复、乱序和部分成功按对象回查。"""
from itertools import product

from app.casegen.scenario import Example
from app.casegen.timed_event_scenarios import appeal_cases, close_cases, deadline_cases
from app.requirement.event_policies import event_policy


def _agency(raw, p):
    role, fee, *gate = p
    setup = f"在隔离环境准备已付{fee}的订单，记录申请和账本初值。分别使用本人发起和代办入口，确认角色不重叠。"
    yield Example(
        f"{role}直接发起{fee}退款", "negative", setup,
        {"发起人":role, "款项":fee, "方式":"直接"},
        [f"以{role}身份查看并尝试发起{fee}退款，另用规则生效前保留的旧页面再试一次。",
         "按原支付标识回查申请发起人、受理状态、渠道请求和退款流水，分清直接发起与代办。"],
        raw, f"{role}不得直接发起{fee}退款。本次尝试未形成生效申请，关联账本中也没有由该尝试引起的实际出款。",
    )
    if not gate:
        return
    event, approver, review, agent = gate
    for occurred, approved in product((True,False),repeat=2):
        event_state = f"{event}已发生" if occurred else f"未发生{event}"
        review_state = f"{approver}{review}" + ("通过" if approved else "未通过")
        allowed = occurred and approved
        yield Example(
            f"{agent}代办{fee}退款 · {event_state}、{review_state}",
            "positive" if allowed else "negative", setup,
            {"代办人":agent,"审批方":approver, event:occurred,"审批通过":approved, "款项":fee},
            [f"准备{event_state}、{review_state}的订单，核实事件凭据和审批记录，排除其他豁免。以{agent}身份尝试代办。",
             f"重开{fee}退款单，核对实际经办人、代办依据、受理记录和退款流水。另查{role}能否借此直接发起。"],
            raw, f"{event_state}、{review_state}时，" + (
                f"{agent}满足条件，允许代办{fee}退款。能受理代办不代表已经出款。" if allowed else
                f"{agent}不满足全部条件，不得代办{fee}退款，不能由此次代办放款。"),
        )


def _unchanged(raw, p):
    name = "".join(p)
    yield Example(
        f"{name}沿用原规则", "boundary",
        f"先取得已生效的{name}规则与旧版核实记录。没有旧版依据时先补证，不能反推金额或授权。",
        {"规则":name,"对照":["原先允许","原先受限"]},
        [f"各选一笔原先允许和受限的{name}业务，保持金额、角色、状态、时间点一致，在隔离的新旧版本分别操作。",
         "按同一输入逐笔比较受理结果、生效规则、金额、订单状态和最终账本，分开核对新增流程。"],
        raw, f"{name}规则不变，控制其他条件后新旧判定应一致。",
        f"以哪版{name}规则及哪些已核实样本为对照？",
    )


def _refund(raw, p):
    benefit, action, item, expense = p
    token = f"同时另查{benefit}的发放、使用和退回记录。" if benefit else ""
    for returned, kept in (("甲","乙"),("乙","甲")):
        data = {"退货商品":returned,"甲原价":"65.00","甲实付":"54.00","乙原价":"48.00","乙实付":"41.00",expense:"6.00"}
        refund = data[returned+"实付"]
        data["应退款"] = refund
        yield Example(
            f"{action} · 只退{item}{returned}的实付", "positive",
            f"两组各用一笔独立订单。甲乙均有优惠，账本中{expense}单列，合计实付 101.00 元。先核实逐件分摊和可退资格。",
            data,
            [f"只申请退{item}{returned}，保留{item}{kept}。保存原价、实付明细、{expense}与退款试算。完成模拟退款。",
             f"按订单和商品分别从独立账本核对退款流水、剩余实收和保留项。{token}"],
            raw, f"本次只退{item}{returned}实付 {refund} 元，{expense}与{item}{kept}的实付不在退款内。" +
            (f"{benefit}的退回与资金退款分别判断。" if benefit else ""),
            f"发生{action}时，{benefit}按什么条件处理？" if benefit else "",
        )


def _original(raw, p):
    yield Example(
        f"{p[0]}后核对原支付路径", "positive",
        "使用已确认适用的单一支付渠道和虚构付款账户。另备不同收款账户，关闭实际对外转账。",
        {"原交易":"甲渠道的账户甲","对照":"乙渠道和同渠道的账户乙"},
        [f"独立记录原支付渠道、交易号和账户，发起符合条件的{p[0]}，跟踪到处理终态。",
         "在模拟渠道查询原交易的退款关联，核对实际入账账户。重查其他渠道、账户和平台余额有无错入。"],
        raw, f"{p[0]}应按原路退回，退款记录可关联原支付交易及账户。到账时间和特殊渠道另行核实。",
        "原渠道不可用或组合支付时如何退回？",
    )


def _receipt(raw, p):
    object_name, key, callback, *distinct = p
    setup = f"使用隔离的模拟渠道和独立账本，确认同一{object_name}、{key}和回执的对应关系，初始未入账。"
    for parallel in (False, True):
        how = "并发到达" if parallel else "处理完成后重放"
        yield Example(
            f"同一{key}的成功{callback} · {how}", "recovery", setup,
            {"同单重复次数":2, "送达方式":how, "单笔金额":"86.40"},
            [f"保持{object_name}甲及{key}甲不变，将同一成功{callback}重复投递两次，安排{how}。核对两次实际接收轨迹。",
             f"处理结束后按{object_name}和{key}独立回查入账记录、金额和余额，区分收件次数和有效账目，排查先多记后冲正。"],
            raw, f"同一{object_name}同一{key}的成功{callback}只产生 1 笔有效入账，合计 86.40 元。",
        )
    if distinct:
        yield Example(
            f"同额不同{object_name}分别入账", "positive", setup,
            {"不同订单数" if object_name=="订单" else "不同交易数":2,"甲金额":"86.40","乙金额":"86.40"},
            [f"为两个不同{object_name}各准备独立{key}，金额都为 86.40 元。分别投递成功{callback}。",
             f"按各自的{object_name}、{key}和收款主体重读账本，交叉查错绑、漏记或重复入账。"],
            raw, f"不同{object_name}分别入账 1 笔，应各为 86.40 元。金额相同不能合并。",
        )
    yield Example(
        f"待确认 · 同一{object_name}收到不同{key}", "recovery", setup,
        {"对象":"同一"+object_name, "标识":"两笔不同"+key},
        [f"同一{object_name}使用不同{key}送达两次成功{callback}，保存双方受理证据。",
         "按两笔交易分别回查支付、入账和后续退款明细。"],
        raw, question=f"同一{object_name}不同{key}都成功时，如何选择有效记录并处理多收款？",
    )


def _sequence(raw, p):
    event = p[0]
    setup = f"固定同一交易与金额，排除其他支付，使用可按顺序送达{event}的模拟渠道。先记录订单与账本初值。"
    yield Example(
        f"失败{event}后再成功的入账笔数", "recovery", setup, {"回调顺序":["失败","成功"]},
        [f"先投递失败{event}并等处理结束，保存处理记录与账本，再对同一交易送达成功{event}。",
         "分别回查两次处理后的订单状态和有效入账笔数，按交易号与独立账本对照，确认没有多记或漏记。"],
        raw, "先失败后成功，本交易最终只入账 1 笔，金额与成功交易一致。",
    )
    if len(p) > 1:
        _, _, obj, state = p
        yield Example(
            f"成功之后迟到的失败{event}不能回退{obj}状态", "recovery", setup, {"回调顺序":["成功","失败"]},
            [f"暂缓同一交易较早的失败{event}。让成功{event}先处理完成，保存{obj}状态、账目和处理时间。",
             f"放行迟到的失败{event}并确认已处理，独立回查{obj}状态、状态变更轨迹及账本，对照成功后的快照。"],
            raw, f"成功后的失败{event}不得将{obj}改回{state}。核对状态变更记录，不能只检查刷新后的最终值。",
        )


def _batch(raw, p):
    action, paid, used, target = p[:4]
    samples = {k:a+paid+"、"+b+used for k,(a,b) in zip("甲乙丙丁", product(("已","未"), repeat=2), strict=True)}
    yield Example(
        f"同批{action}的{paid}与{used}组合", "boundary",
        f"在隔离环境准备同批四个独立{target}，保留原始业务标识、票号和订单快照。排除其他限制。",
        {"同批样本":samples},
        [f"核对四组组合后统一发起批量{action}，保存批次号、筛选记录、逐项处理结果及跳过原因。",
         "按原始标识逐笔回查旧订单、现有票与新票关联，再比对批次外对照，不能仅数返回条数。"],
        raw, f"只有乙已{paid}且未{used}，符合本条范围。已{used}的甲丙、未{paid}的丙丁均不得被{action}。"
        f"符合范围不保证处理成功。", f"如果未{paid}且已{used}的组合无法构造，应如何核对这条状态限制？",
    )


def _retry(raw, p):
    action = p[0]
    ref = {"出票":"票号","扣款":"扣款流水","发货":"运单号","退款":"退款流水","发券":"领券记录","入账":"入账凭证"}[action]
    yield Example(
        f"部分失败只重试失败项，成功项不重复{action}", "recovery",
        "隔离环境准备三笔都能处理的业务，使用可控失败点和可独立查询的下游记录。保存初始快照。",
        {"首次成功":["甲","丙"],"首次失败":["乙"],"重试范围":["乙"]},
        [f"首次批量{action}时仅让乙失败，确认甲丙成功并留存各自的{ref}。解除故障，仅选择乙重试。",
         f"确认实际重试范围。处理结束后按原标识逐笔核对操作日志、{ref}和下游结果，排查甲丙是否被再次处理。"],
        raw, f"允许仅重试失败的乙。成功的甲、丙均不得重复{action}，原{ref}可按原始标识独立核对。",
        "重试再次失败时允许几次，如何处理部分成功但回执丢失的记录？",
    )


_FACTORIES = {
    "deadline":deadline_cases, "closing":close_cases, "appeal":appeal_cases, "agency":_agency,
    "unchanged":_unchanged, "refund":_refund, "original":_original, "receipt":_receipt,
    "sequence":_sequence, "batch":_batch, "retry":_retry,
}


def business_event_examples(raw):
    if rule := event_policy(raw):
        yield from _FACTORIES[rule.kind](raw, rule.parts)
