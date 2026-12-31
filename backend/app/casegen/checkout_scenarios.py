"""收银界面按端、账号和支付单隔离。请求量、时长与金额只充当演练输入。"""
from collections.abc import Iterator

from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.checkout_contracts import checkout
from app.requirement.service_contracts import count


def _more(raw, limit, text):
    for n in (limit - 1, limit, limit + 1):
        effect = (f"超出部分应收纳到“{text}”，主区域最多展示 {limit} 种。"
                  if n > limit else f"数量未超出 {limit} 种的展示上限。")
        yield Example(
            f"终端支持 {n} 种支付方式", "boundary", PAYMENT_SETUP,
            {"当前终端": "甲", "候选方式数": n, "上限": limit},
            [f"为同一用户在终端甲配置 {n} 种可用方式，另备仅终端乙支持的方式作对照。",
             f"打开收银台，独立计数主区域条目并检查“{text}”。与终端能力清单逐一比对，核对缺项和重复。"],
            raw, "按当前终端能力展示可用方式，不能混入仅乙端可用的方式。" + effect,
            "哪些方式应优先保留在主区域，按什么顺序展示？" if n > limit else "",
        )


def _default(raw, days):
    before = days - 1
    for name, delta in [("近期成功", before), ("窗口边界", days), ("超过窗口", days + 1)]:
        in_window = delta < days
        success, failure = ("12:00", "13:00") if delta == days else ("10:00", "11:00")
        endpoint = "甲和核对时钟使用同一时刻，正好相隔指定天数。" if delta == days else ""
        yield Example(
            f"默认支付方式 · {name}", "boundary", PAYMENT_SETUP,
            {"距今自然日": delta, "核对时刻": "今天 12:00", "成功方式": f"甲 {success}",
             "较早成功": "乙 09:00", "随后失败": f"丙 {failure}", "其他用户": "丁今天 11:30 成功"},
            [f"固定时区和核对时刻，在 {delta} 天前按给定时间录入乙成功、甲成功和丙失败。另加其他用户丁今天的成功记录。" + endpoint,
             "使用相同终端打开收银台，独立回查当前用户的成功时间线，比对默认置顶项和主列表顺序。"],
            raw, f"甲是在 {days} 天内本用户最近一次支付成功的方式，应默认置顶。" if in_window else "",
            (f"最近 {days} 天按自然日还是滚动时间计算，等值端点是否算在窗口内？" if delta == days
             else "" if in_window else "有历史记录但窗口内没有成功记录时，默认方式如何选取？"),
        )
    yield Example(
        "无历史记录的终端默认方式", "positive", PAYMENT_SETUP,
        {"用户": "无历史记录", "甲端默认": "方式甲", "乙端默认": "方式乙"},
        ["在运营后台配置两个终端的不同默认方式，确保它们在各自终端可用。新用户分别进入两端收银台。",
         "回查两端各自生效的配置，对照首项和当前默认方式，记录跨端切换后回读结果。"],
        raw, "无历史记录时按运营后台为该端配置的默认方式置顶，甲端为方式甲，乙端为方式乙。",
    )


def _ranking(raw, weight, code):
    values = [{"编码": "C", "权重": 8}, {"编码": "B", "权重": 3}, {"编码": "A", "权重": 8}]
    for i, order in enumerate((values, list(reversed(values))), 1):
        # 稳定排序，先按次键，再按主键，能分别改变两个方向。
        secondary = sorted(order, key=lambda r: r["编码"], reverse=code == "降序")
        expected = [r["编码"] for r in sorted(secondary, key=lambda r: r["权重"], reverse=weight == "降序")]
        yield Example(
            f"其余方式的同权重排序 · 顺序 {i}", "positive", PAYMENT_SETUP,
            {"原顺序": order, "独立排序": expected, "同权重": ["A", "C"]},
            ["固定默认项及终端，其他方式均可用。按原顺序配置三项，确保同时可见，记录后台实际生效的权重与编码。",
             "重新进入收银台，先排除默认项，按权重分组，同权重的组再按编码独立排序，逐位核对实际顺序。"],
            raw, f"其余方式按权重{weight}，同权重按编码{code}，本组顺序应为{'、'.join(expected)}。",
        )


def _availability(raw, kind, parts):
    if kind == "disabled":
        yield Example(
            "不可用方式的位置与交互", "permission", PAYMENT_SETUP,
            {"原顺序": ["甲不可用", "乙可用", "丙不可用", "丁可用"]},
            ["在同一终端准备交错排列的四种方式，打开收银台，逐项记录可用性、位置和按钮外观。",
             "尝试用鼠标和键盘选择甲、丙，再选择乙作对照。独立回查选中值和请求记录。"],
            raw, "甲、丙不可用，应排在可用的乙、丁之后，置灰且不可点击。两组内部次序另核。",
        )
    elif kind == "fields":
        yield Example(
            "各支付方式分别显示对应字段", "positive", PAYMENT_SETUP,
            {"支付方式": ["甲", "乙"], "优惠": "均有不同可用优惠", "字段": list(parts)},
            ["设定两种图标和名称可区分的方式，各配不同可用优惠。记录对应的后台配置和当前可用性。",
             "在收银台逐行回查展示内容并对照各项来源，切换顺序后检查错绑和残留。"],
            raw, f"本组各方式均应展示{'、'.join(parts)}，内容须与本方式对应。",
        )
    elif kind == "offer":
        direct, minimum, cut = map(int, parts) if parts else (10, 100, 20)
        amount = max(direct, minimum, cut) + 1
        strongest = f"立减 {direct} 元" if direct > cut else f"满减 {cut} 元"
        discount = [f"立减 {direct} 元", f"满 {minimum} 减 {cut}"]
        for name, available, outcome in [
            ("无可用优惠", [], "无可用优惠时不展示优惠文案。"),
            ("多项可用优惠", discount,
             f"两项均可用时只展示优惠力度最大的一个，本例应展示{strongest}的优惠。" if direct != cut else ""),
        ]:
            yield Example(
                name + "的记录", "positive", PAYMENT_SETUP,
                {"订单金额元": f"{amount}.00", "状态": name, "可用优惠": available,
                 **({"立减元": direct, "门槛元": minimum, "满减元": cut} if available else {})},
                [f"只设置演练数据中列出的可用优惠，另加一项已过期的 {amount} 元优惠。保留同一方式的优惠配置。",
                 "按订单金额逐项复算实际可减金额，回查显示的文案、数字和对应项，排除取了已失效优惠。"],
                raw, outcome, "多项优惠力度相同时怎样选择，显示文案的数字格式是否固定？" if available else "",
            )
    elif kind == "disabled_reason":
        yield Example(
            "不可用原因与置灰同时出现", "negative", PAYMENT_SETUP,
            {"方式": "甲", "状态变化": ["可用", "不可用"]},
            ["保持其他条件不变，将甲切换为不可用，记录重新加载和交互过程。",
             "逐帧回查出现置灰与展示原因文案的时刻，核对该原因是否属于当前方式。"],
            raw, "不可用方式置灰时须同时显示原因文案，不得仅置灰。",
        )
    elif kind == "reasons":
        for label in (*parts, "其他演练原因"):
            yield Example(
                f"原因文案枚举 · {label}", "positive" if label in parts else "negative", PAYMENT_SETUP,
                {"候选文案": label, "限定项数": len(parts)},
                ["使用模拟展示输入，仅将候选原因文案作为测试值，保留显示前原值。",
                 "对照限定清单逐字回查实际显示内容，记录空白、替换和额外文案，单列触发条件。"],
                raw, f"“{label}”属于限定文案。" if label in parts else "该候选不在限定范围，不能作为合法的原因文案。",
                "各原因分别对应哪些条件，同时命中时如何选择？" if label == parts[0] else "",
            )
    elif kind == "empty":
        yield Example(
            "支付方式全部不可用的空态和返回路径", "negative", PAYMENT_SETUP,
            {"支付方式": ["甲不可用", "乙不可用"], "状态": "全部不可用"},
            ["保留当前订单标识，确认本终端全部支付方式都不可用。进入收银台，记录页面和原始提示。",
             "核对页面是否空白，再通过保留的返回入口回查订单详情与原单标识。"],
            raw, f"收银台须显示“{parts[0]}”，保留返回订单详情的入口，不得展示空白页面。",
        )


def _cents(raw):
    for value in (0, 1, 99999, 100000, 100001, 123456789):
        formatted = f"{value // 100:,}.{value % 100:02}"
        yield Example(
            f"{value} 分的运算和元展示", "boundary", PAYMENT_SETUP,
            {"金额分": value, "输入分项": [value//3, value - value//3]},
            ["用分项的整数分相加得到目标金额，从计算明细检查参与运算的数据类型和原始精度。",
             "独立按 100 分换算成元，比对展示字符串、千位逗号和两位小数，回查展示前金额。"],
            raw, f"按整数分运算合计 {value} 分，展示层换算为 {formatted} 元。",
        )


def _zero(raw, label):
    data = {"应付金额元": "0.00", "订单金额元": "80.00", "抵扣元": "80.00"}
    start = f"在模拟账本确认应付为零，进入收银台并单击“{label}”，保留交互和请求标识。"
    for name, step, outcome in [
        ("收银入口", "查看点击前的支付方式清单和可操作按钮，复核隐藏项能否被激活。",
         f"零元时不展示任何支付方式，直接展示“{label}”按钮。"),
        ("零元接口", "在模拟端回查由本次点击触发的接口和结果，对照订单标识与金额。",
         "点击后调用零元支付接口完成支付。"),
        ("订单状态", "独立查询订单状态和变更历史，保留支付单作为关联对照。", "本次订单直接置为已支付。"),
        ("支付单与渠道", "按订单标识回查支付单并读取原始渠道字段，分开记录两个状态。",
         "支付单记录为支付成功，渠道字段标记为内部结算。"),
    ]:
        yield Example(f"应付为零 · {name}", "positive", PAYMENT_SETUP, {**data, "核对": name},
                      [start, step], raw, outcome)
    yield Example(
        "仅留一分应付的对照", "boundary", PAYMENT_SETUP,
        {"订单金额元": "80.00", "抵扣元": "79.99", "应付金额元": "0.01"},
        ["仅把抵扣改为 79.99 元，独立复算得到应付一分，进入收银台。", "回查按钮、可用方式和模拟端实际调用，和零元路径对照。"],
        raw, question="有一分应付时可使用哪些渠道，是否受最低金额限制？",
    )


def _timer(raw, kind, parts):
    if kind == "end":
        yield Example(
            "归零后再次操作支付入口", "state_transition", PAYMENT_SETUP,
            {"剩余秒": 0, "操作": "旧页面再次支付"},
            ["以模拟时钟从剩余 1 秒推进到 0，记录页面状态与支付按钮变化。保留旧页面。",
             "再次尝试支付，回查提示、重新下单引导和控件状态，独立记录后台订单状态。"],
            raw, "页面立即显示订单已关闭，支付按钮不可点击。再次操作时应提示订单已关闭并引导重新下单。",
        )
        return
    op, n, message = parts
    limit = count(n)
    for left in (limit+1, limit, limit-1):
        active = left < limit or left == limit and op == "不超过"
        yield Example(
            f"倒计时提醒剩余 {left} 秒", "boundary", PAYMENT_SETUP,
            {"剩余秒": left, "条件": op, "阈值秒": limit},
            [f"用模拟时钟在截止前 {left} 秒冻结页面，保存服务端时间与倒计时快照。",
             "对照截止时刻重算剩余秒数，回查文字颜色和完整提示，逐字检查空格与标点。"],
            raw, f"剩余 {left} 秒" + (f"满足条件，倒计时使用提示色并展示“{message}”。" if active
                                    else "尚未达到这条提醒条件，其他提示另记。"),
        )


def _eligibility(raw, table):
    samples = [
        ("订单不存在", "订单", "无对应记录"), ("其他用户", "订单归属", "用户乙"),
        ("订单状态", "状态", "已支付"), ("已超时", "支付窗口", "已超过 1 秒"),
        ("金额少一分", "请求金额元", "99.99"), ("金额多一分", "请求金额元", "100.01"),
        ("方式不可用", "支付方式", f"{table}已判定为不可用"),
    ]
    for label, field, value in samples:
        data = {"用户": "用户甲", "订单": "已存在", "订单归属": "用户甲", "状态": "待支付", "支付窗口": "尚未到期",
                "应付金额元": "100.00", "请求金额元": "100.00", "支付方式": f"{table}已判定为可用"}
        data[field] = value
        if label == "订单不存在":
            # 不存在时归属和状态均无从读取。保持客户端请求不变，不伪造该单的属性。
            for key in ("订单归属", "状态", "支付窗口", "应付金额元"):
                del data[key]
        yield Example(
            f"支付单创建校验 · {label}", "negative", PAYMENT_SETUP,
            {**data, "单一变化": label},
            [f"恢复合法基线，仅把{field}改为{value}。以用户甲请求创建支付单，保存校验明细和实际错误码。",
             "按请求标识回查支付单、创建事件及关联记录，与基线快照比对，区分未创建和创建后取消。"],
            raw, f"{label}时校验不通过，须返回对应错误码且不生成支付单。",
        )
    yield Example(
        "创建校验全通过时的基线和错误码映射", "positive", PAYMENT_SETUP,
        {"用户与归属": "用户甲", "订单": "已有待支付订单，未超时", "应付与请求金额元": "100.00",
         "支付方式": f"{table}已判定为可用"},
        ["按相同请求和应付金额构造全部校验通过的对照，保留原始报文与校验结果。",
         "取得映射后对照每项失败样本的错误码与建单记录，另记多项同时失败的顺序。"],
        raw, question=f"{table}的判定明细和对应错误码是什么，全部校验通过后还有哪些创建条件？",
    )


def _identifier(raw, letter, n):
    data = {"首字母": letter, "时间格式": "yyyyMMddHHmmss", "随机位数": n}
    yield Example(
        "支付单号按前缀、时间和数字段拆分", "positive", PAYMENT_SETUP,
        data,
        [f"在可控时钟下生成一笔模拟支付单，记下生成时刻。将编号拆为首字母、14 位时间戳、末尾 {n} 位。",
         "独立解析年月日和时分秒，检查日期值、各段长度及末段字符集。仅留脱敏分段记录。"],
        raw, f"支付单号以 {letter} 开头，随后为 14 位 yyyyMMddHHmmss 时间戳和 {n} 位随机数字。",
        "时间戳使用哪个业务时区？",
    )
    yield Example(
        "同秒并发编号的重复检查", "idempotency", PAYMENT_SETUP,
        {**data, "并发样本数": 8, "后续跨秒样本数": 2},
        ["同一秒内为八笔不同合法订单并发创建支付单。时钟推进一秒后再生成两笔，保留样本来源。",
         "在隔离库对全部编号做精确去重并和已有编号交叉核对，检查重复值及对应记录。抽样不能证明整体随机性。"],
        raw, "编号要求全局唯一，本次样本不得重复。未发现碰撞仅说明当前样本未重复。",
    )


def checkout_examples(raw: str) -> Iterator[Example]:
    if not (rule := checkout(raw)):
        return
    kind, parts = rule
    if kind == "more":
        yield from _more(raw, count(parts[0]), parts[1])
    elif kind == "default":
        yield from _default(raw, count(parts[0]))
    elif kind == "ranking":
        yield from _ranking(raw, *parts)
    elif kind == "cents":
        yield from _cents(raw)
    elif kind == "detail":
        yield Example(
            "优惠明细收起和逐项展开", "positive", PAYMENT_SETUP,
            {"项目": list(parts), "演练抵扣元": [f"{i+1}.00" for i in range(len(parts))]},
            ["按项目顺序设置不同的抵扣金额，打开页面，保存初始显示情况。",
             "单击优惠明细，回查实际展开的各项名称、金额和来源，逐项对照输入。"],
            raw, f"优惠明细默认收起，点击后展开，逐项展示{'、'.join(parts)}。",
        )
    elif kind == "zero":
        yield from _zero(raw, *parts)
    elif kind in ("reminder", "end"):
        yield from _timer(raw, kind, parts)
    elif kind == "eligibility":
        yield from _eligibility(raw, *parts)
    elif kind == "identifier":
        yield from _identifier(raw, parts[0], count(parts[1]))
    else:
        yield from _availability(raw, kind, parts)
