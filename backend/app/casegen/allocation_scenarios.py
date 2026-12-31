"""分摊演练从可核对的步骤输入开始。分值可逐项手算，未给出的算法保留为问题。"""
from collections.abc import Iterator

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.allocation import allocation
from app.requirement.calculation_rules import AmountRatio, amount_ratio


def _cents(raw):
    data = {"金额分": [10, 20, 1], "合计分": 31}
    yield Example(
        "全链路金额 · 逐段存储单位", "positive", PAYMENT_SETUP, data,
        ["用 10、20、1 分三笔金额合成同一订单，完成模拟计价与支付，保留每段输入和输出。",
         "按关联标识回查各段金额存储值、字段类型与单位，和 31 分的手算合计比对。"],
        raw, "订单各段以分为单位存储金额，三项合计记录为 31 分。",
    )
    yield Example(
        "全链路金额 · 中间计算类型", "positive", PAYMENT_SETUP, data,
        ["开启隔离计算跟踪，输入 10、20、1 分并求和，保留每次运算的操作数、中间值、类型及返回值。",
         "逐步回查运算记录与类型转换，确认计算单位和实际参与计算的数据类型，单独比对最终 31 分。"],
        raw, "金额运算全程以分为单位，浮点数不参与计算。",
        "如环境只能观察格式化金额，需提供何种计算跟踪证据才能核对中间类型？",
    )


def _total(raw, symbol):
    yield Example(
        f"订单总优惠 · 核对 {symbol} 的单位与值", "positive", PAYMENT_SETUP,
        {"订单": "甲", "唯一已确认优惠分": 125, "总优惠分": 125, "另单优惠分": 201},
        ["为甲准备唯一一项已确认生效的 125 分优惠，另单使用 201 分优惠。触发甲的优惠计算。",
         f"回查甲的生效优惠和订单总优惠 {symbol}，核对所属订单、单位与整数分值。"],
        raw, f"甲的订单总优惠 {symbol} 以分为单位，值为 125 分。",
        "总优惠由哪些项目构成？多券和其他优惠同时出现时如何确定各项是否计入？",
    )


def _share_samples():
    # 非整除样本中每项均会与四舍五入不同。只核对尾差处理前的结果。
    for amounts, discount in (([15, 45], 12), ([26, 41, 33], 11)):
        total = sum(amounts)
        shares = [discount * amount // total for amount in amounts]
        yield amounts, discount, total, shares, sum(shares) == discount


def _initial(raw, symbol):
    for amounts, discount, total, shares, whole in _share_samples():
        kind = "整除" if whole else "有余数"
        values = "、".join(map(str, shares))
        yield Example(
            f"商品优惠初分摊 · {kind}", "positive" if whole else "boundary",
            "隔离计价环境，使用同一计量单位的模拟输入，可读取每件商品初分摊计算明细。",
            {"商品金额": amounts, "商品总额": total, symbol: discount, "初分摊值": shares},
            [f"按给定顺序逐件录入商品金额，核实商品总额为 {total}，设置 {symbol} 为 {discount}，触发优惠分摊。",
             f"逐件用 {discount} 乘该商品金额，再除以 {total} 取整数商。按商品标识回查尾差处理前的初分摊值。"],
            raw, f"每件均向下取整，按输入顺序初分摊值依次为 {values}，合计 {sum(shares)}。",
            "" if whole else f"请核对 {symbol} 的取值来源、金额单位及尾差如何处理。初分摊后的差额由哪条规则承接？",
        )


def _per_item(raw: str, ratio: AmountRatio):
    metric, pool, item, total_field = ratio.result, ratio.pool, ratio.item, ratio.denominator
    setup = (f"隔离计价环境，同一订单每种商品各一件，无其他费用。按{item}和{total_field}取值，"
             "只为手算把各项统一换成分，保留逐件明细与尾差处理前的计算记录。")
    # 刻意让小数部分跨过 0.5 分，区分逐项向下取整、四舍五入、先汇总再取整。
    for label, weights, amount in (
        ("恰好整除", [1200, 2800], 500),
        ("逐项舍去不足一分", [2600, 4100, 3300], 1111),
        ("单项不足一分", [10, 990], 7),
    ):
        total = sum(weights)
        shares = [amount * n // total for n in weights]
        subtotal = sum(shares)
        delta = amount - subtotal
        details = "、".join(f"{key} {n} 分" for key, n in zip("甲乙丙", shares))
        values = "、".join(f"{key} {n} 分" for key, n in zip("甲乙丙", weights))
        data = {"演练单位": "分", item: weights, total_field: total, pool: amount,
                "逐件取整结果": shares, "尾差分": delta}
        control = ""
        if "实付" in item:
            # 甲单独减价，确保误用原价权重时能从明细上看出差异。
            data["对照原价分"] = [weights[0] + 500, *weights[1:]]
            control = "甲原价比实付多 500 分，其余原价等于实付。"
        yield Example(
            f"逐件计算{metric} · {label}", "boundary" if delta else "positive", setup,
            data,
            [f"按{item}录入{values}。{control}先核实{total_field}为 {total} 分，设置{pool}为 {amount} 分，再触发分摊。",
             f"逐件复算 {amount} × {item}（分）÷ {total}，只在最后一步取整数商。"
             f"例如甲的结果为 {amount * weights[0]} ÷ {total}，取 {shares[0]} 分。",
             "按商品标识回查尾差处理前的明细，逐项比对后加总，再与待分摊总额作差。"],
            raw, f"{metric}逐件向下取整到分，{details}。合计 {subtotal} 分（{subtotal//100}.{subtotal%100:02d} 元），"
            f"与总额相差 {delta} 分。",
            (f"{metric}逐项取整后的尾差由谁承担？如有补偿，按什么顺序分配？" if delta else
             f"另用隔离副本模拟两件均为 0 分。{total_field}为 0 时应怎样处理？"
             "仅观察能否进入分摊并回查明细，分母为零不代入公式、不判对错。"),
        )


def _remainder(raw, symbol):
    # 两笔同价互换行序。故意让编码最小的商品不是全单金额最大的，验证两级排序。
    for n, (amounts, parts) in enumerate((
        ((3500, 2000, 1000), (54, 31, 15)),
        ((3500, 3500, 1000), (43, 43, 13)),
    )):
        source = [{"商品编码": code, "金额分": amount, "初分摊分": part}
                  for code, amount, part in zip(("C03", "B02", "A01"), amounts, parts, strict=True)]
        total = 101
        diff = total - sum(parts)
        code = min(source, key=lambda row: (-row["金额分"], row["商品编码"]))["商品编码"]
        after = {row["商品编码"]: row["初分摊分"] + (diff if row["商品编码"] == code else 0) for row in source}
        for reverse in ((False, True) if n else (False,)):
            mode = "最高金额并列" if n else "单件金额最大"
            rule = "金额并列最大且商品编码最小" if n else "金额最大"
            yield Example(
                f"尾差归属 · {mode} · {'反序' if reverse else '原序'}", "boundary", PAYMENT_SETUP,
                {"商品明细": source[::-1] if reverse else source, "总优惠分": total, "尾差分": diff,
                 "承接编码": code, "计入后分摊分": after, "金额对照": mode},
                [f"在初分摊完成后按所列顺序注入明细，取 {symbol} 为 {total} 分。先加总初分摊分，再用总优惠减去该合计。",
                 "只运行尾差分配步骤，按金额与商品编码回查各条分摊值，和事先手算的各商品结果、总和核对。"],
                raw, f"尾差 {diff} 分全部计入{rule}的 {code}。其他商品分摊值不变，合计 {total} 分。",
                "初分摊采用哪个基数和取整方式？明细合计高于总优惠时，尾差如何处理？" if not n else "",
            )


def _validation(raw, symbol):
    for parts in ([41, 84], [41, 83], [41, 85]):
        total = 125
        diff = sum(parts) - total
        name = f"{len(parts)} 件 · {'相等' if not diff else '少 1 分' if diff < 0 else '多 1 分'}"
        data = {"总优惠分": total, "分摊分": parts, "差额分": diff}
        arrange = (f"准备 {symbol} 为 {total} 分的订单，在校验前注入明细分摊值 "
                   f"{'、'.join(map(str, parts))} 分，独立加总为 {sum(parts)} 分，触发分摊校验。")
        if not diff:
            yield Example(
                f"分摊合计校验 · {name}", "positive", PAYMENT_SETUP, data,
                [arrange, "按订单回查商品明细、汇总字段与总优惠，确认逐项加总和校验依据一致。"],
                raw, f"各商品分摊合计应与总优惠相等，均为 {total} 分。",
            )
            continue
        for log in (True, False):
            yield Example(
                f"分摊不等 · {name} · {'告警' if log else '支付阻断'}", "negative", PAYMENT_SETUP, data,
                [arrange, "按关联标识回查告警日志，排除上一次校验的告警。" if log else
                 "尝试继续支付，回查流程节点、模拟渠道收件记录，核对本次校验后的支付动作。"],
                raw, "本次分摊合计与总优惠不相等，应记录告警日志。" if log else
                "本次分摊合计与总优惠不相等，流程阻断，不得继续支付。",
            )


def _conservation(raw, references):
    question = ""
    if references:
        first, second = references
        question = (f"规则编号 {first} 重复，是否缺少另一条引用？请核实应付金额与优惠明细口径。"
                    if first == second else f"请补充 {first} 和 {second} 的适用版本、应付金额与优惠明细口径。")
    for prices, total in (([931], 31), ([1200, 801], 125), ([500, 500, 350], 101)):
        yield Example(
            f"整单分摊核算 · {len(prices)} 件商品优惠 {total} 分", "positive", PAYMENT_SETUP,
            {"商品原价分": prices, "总优惠分": total},
            [f"按所列单价各选一件商品。核实该订单生效总优惠为 {total} 分后，触发计价和商品优惠分摊。",
             "按订单回查每件商品实际分摊的优惠，核对商品标识和件数，独立逐笔加总，与分摊前总优惠比较。"],
            raw, f"实际分摊合计与该订单总优惠相等，均为 {total} 分。",
            question if len(prices) == 1 else "",
        )


def _minimum(raw):
    for part in (99, 100, 101):
        yield Example(
            f"商品分摊后下限 · 拟分摊 {part} 分", "boundary", PAYMENT_SETUP,
            {"金额分": 100, "分摊分": part, "试算余额分": 100-part},
            [f"选金额 100 分的单件商品，注入拟分摊优惠 {part} 分。独立用 100 减去 {part}。",
             "执行金额校验，按商品回查计算结果与最终写入值，核对 0 分下限。"],
            raw, (f"试算值 {100-part} 分满足最低 0 分的要求。" if part <= 100 else
                  "试算出现负数，最终商品金额不得低于 0 分。"),
        )


def _excess(raw, reference):
    yield Example(
        "优惠分摊超出单件金额 · 截断并转移差额", "boundary", PAYMENT_SETUP,
        {"金额分": 100, "拟分摊分": 102, "超出分": 2, "其他商品可分摊分": [200, 300]},
        ["在向下取整步骤之后注入异常明细，金额 100 分的商品拟分摊 102 分，另两件有足够空间。触发重新分配。",
         "按商品回查截断前后分摊记录。将另两件的增量相加，与 102 减去 100 的超出部分对照。"],
        raw, "该商品分摊值取 100 分，超出 2 分重新分配到其他商品。",
        f"第 {reference} 条规定的分配顺序是什么？其他商品均无剩余空间时如何处置？",
    )


def _item(raw):
    for price, share in ((1200, 0), (1200, 151), (1300, 151)):
        paid = price-share
        yield Example(
            f"单件退款 · 原价 {price} 分扣减 {share} 分", "boundary" if not share else "positive", PAYMENT_SETUP,
            {"原价分": price, "分摊优惠分": share, "其他商品分摊分": 27, "应退分": paid},
            [f"准备两件商品，甲原价 {price} 分、分摊优惠 {share} 分，乙分摊 27 分。仅为甲发起部分退款。",
             f"回查甲的订单实付和退款试算明细，用 {price} 减去 {share}，核对乙的优惠未混入甲的退款。"],
            raw, f"甲的退款金额按该商品实付计算，应为 {paid} 分。",
        )


def _cost(raw):
    for owner in ("用户", "平台"):
        yield Example(
            f"部分退款 · {owner}优惠流水", "state_transition", PAYMENT_SETUP,
            {"原优惠分": 150, "待退商品分摊分": 100, "保留商品分摊分": 50, "账本归属": owner},
            ["为使用 150 分优惠的订单保存原抵扣和成本流水。仅对分摊 100 分的商品完成部分退款。",
             ("按订单回查用户券包、补偿记录和退款资金流水，分开核对退款本身与额外优惠补偿。" if owner == "用户"
              else "按原优惠标识回查平台优惠成本流水，对比退款前后每次计入的金额与来源。")],
            raw, "用户不因部分退款额外获得优惠补偿。" if owner == "用户" else "平台不因部分退款重复承担优惠成本。",
        )


def _compensation(raw, subject):
    # 起始份额来自预先核准的中间记录。这里仅独立复算差额，不指定实际的取整算法。
    shares, total = [2, 4, 3], 11
    delta = total - sum(shares)
    yield Example(
        f"{subject}补偿前后核对总额", "boundary", PAYMENT_SETUP,
        {"已核准比例": "26∶41∶33", "应分摊总额分": total, "已核准初分摊分": shares, "补偿前差额分": delta},
        [f"在{subject}适用范围内取已核准比例和初分摊明细的样本。核对三项份额与比例依据，确认初分摊合计 {sum(shares)} 分。",
         f"独立复算差额 {total} − {sum(shares)} = {delta} 分。执行尾差补偿，逐项比较变化并重新加总。"],
        raw, f"对这组已核准的比例分摊记录，补偿的净变化为 {delta} 分，补偿后合计与应分摊总额 {total} 分一致。",
    )
    yield Example(
        f"补齐{subject}的计算依据", "boundary", PAYMENT_SETUP,
        {"所需依据": ["分摊基数", "取整规则", "尾差接收项"]},
        ["选一组比例不等且存在差额的明细，保留原值和补偿前后的逐项记录。",
         "请业务给出独立算例，标明每一步取值、取整和补偿对象，再逐项复算。"],
        raw, question=f"{subject}的比例基数是什么？精度和取整方式如何规定，尾差由哪一项承担，同值如何处理？",
    )


def allocation_examples(raw: str) -> Iterator[Example]:
    if ratio := amount_ratio(raw):
        if ratio.supported:
            yield from _per_item(raw, ratio)
        return
    if not (rule := allocation(raw)):
        return
    kind, parts = rule
    if kind == "compensation":
        yield from _compensation(raw, parts[0])
    elif kind == "cents":
        yield from _cents(raw)
    elif kind == "total":
        yield from _total(raw, parts[0])
    elif kind == "initial":
        yield from _initial(raw, parts[0])
    elif kind == "remainder":
        yield from _remainder(raw, parts[0])
    elif kind == "validate":
        yield from _validation(raw, parts[0])
    elif kind in ("accept", "balance"):
        yield from _conservation(raw, parts)
    elif kind == "minimum":
        yield from _minimum(raw)
    elif kind == "excess":
        yield from _excess(raw, parts[0])
    elif kind == "item":
        yield from _item(raw)
    elif kind == "cost":
        yield from _cost(raw)
