"""通过改变月份、主体、身份和时段，检查相同操作应如何计数。"""
from app.casegen.scenario import Example
from app.requirement.scoped_counts import Confirmations, Monthly, Reservation, Uploads


def _monthly(raw: str, rule: Monthly):
    actor, action, cap, unit, item = rule
    identity = "领取人" if actor == "人" else actor
    setup = (f"在隔离环境准备两名{identity}甲、乙，固定业务时区、资格和充足的{item}余量。"
             "以有效领取明细计数。各项独立恢复，跨月前核实本业务月界。")
    for current in (cap, cap + 1):
        within = current <= cap
        outcome = (
            f"第 {current} {unit}仍在本月上限内，不得因本项限额被拦。"
            if within
            else f"第 {current} {unit}已超限，不得新增有效{item}。本月已领的 {cap} {unit}保留。"
        )
        yield Example(
            f"{item}本月第 {current} {unit}与领取上限",
            "boundary",
            setup,
            {"本月已领": current - 1, "本次序号": current, "限额内": within},
            [
                f"本月甲已{action} {current - 1} {unit}{item}，再次{action} 1 {unit}，保存业务标识。",
                "换窗口按甲和当前业务月查询有效明细，比较操作前后的数量与归属。",
            ],
            raw,
            outcome,
        )
    yield Example(
        f"{item}上月领满后跨月再领",
        "state_transition",
        setup,
        {"上月已领": cap, "本月已领": 0, "本月首次": 1},
        [
            f"甲在上月最后一个有效时段已领满 {cap} {unit}{item}。保留上月明细，" f"推进到本月首个可办理时刻，再{action} 1 {unit}。",
            "独立回读两个月的明细和本月已用额度，逐笔核对入账月份。",
        ],
        raw,
        "上月明细不能占用本月额度。甲本月首次领取不能因上月已领满被拒。",
    )
    yield Example(
        f"{item}本月不同领取人分别计数",
        "positive",
        setup,
        {"甲已领": cap, "乙已领": 0},
        [f"确认甲已领满，保持同一月份，换乙首次{action} 1 {unit}{item}。", "从甲、乙的独立明细回读领取结果与已用额度，遇到拦截时核对实际命中的条件。"],
        raw,
        "甲的已用额度不计入乙名下，乙不能因甲已领满被此限额拦截。",
    )


def _people(raw: str, rule: Confirmations):
    task, role, action = rule
    setup = (f"在隔离环境准备可做{task}的独立记录，由两名符合要求的{role}甲和乙操作。"
             "核实人员标识，保留初始状态和另一笔未操作的对照。每组从零开始。")
    for people in (["甲", "甲"], ["甲", "乙"], ["甲", "甲", "乙"]):
        count = len(set(people))
        repeat = "甲再次操作时用同一人员的另一个会话。" if people.count("甲") > 1 else ""
        order = " → ".join(people)
        outcome = f"同一人只计一次，有效人数为 1，不能据此完成{task}。" if count == 1 else f"有效人数为 2，满足{task}的双人必要条件。其他条件单独核对。"
        yield Example(
            f"{task}按身份计数 · {order}",
            "idempotency" if people.count("甲") > 1 else "positive",
            setup,
            {"确认人顺序": people, "有效人数": count, "角色": role},
            [
                f"在同一业务编号上按 {order} 逐次尝试{action}，每次保留处理人、回执和当前状态。{repeat}",
                f"按编号回读{action}明细，按人员标识去重并与生效人数对照。核对{task}发生时刻及对照记录。",
            ],
            raw,
            outcome,
        )


def _reservation(raw: str, rule: Reservation):
    actor, item = rule
    setup = f"在隔离环境为同一{actor}准备两个可用的{item}甲、乙。固定同一天和时区，确认没有其他占用，保持其他规则均满足。各项重置。"
    slot = {"时段": "10:00–11:00", "对象": actor}
    yield Example(
        f"同一{actor}同一时段更换{item}",
        "negative",
        setup,
        {**slot, "预约顺序": ["甲", "乙"]},
        [
            f"10:00 至 11:00 先预约{item}甲，查到有效记录后再为相同时段预约乙，保留两次结果。",
            f"按{actor}和时段查有效预约，再从两个{item}的占用清单复核，排除提示失败却写入。",
        ],
        raw,
        f"同一{actor}同一时段不能同时有两个有效{item}预约。记录第二次处理方式，核实最终保留的预约编号。",
    )
    yield Example(
        f"{item}取消后立即复订",
        "state_transition",
        setup,
        {**slot, "对照时段": "14:00–15:00", "再次预约": "取消成功后首个请求"},
        [
            f"预约{item}甲 10:00 至 11:00，另留一笔 14:00 至 15:00 的对照预约。仅取消前一笔。",
            "收到取消成功回执后不等刷新，首个写请求就重新预约原时段的同一资源，记录时间和标识。",
            "对照取消、重订的不同编号，从占用明细复核旧预约、重订结果和另一时段的记录。",
        ],
        raw,
        "取消成功后应立即释放原时段，重订不得被旧预约占用拦截。对照预约保持原状。",
    )
    yield Example(
        f"另一时段预约不同{item}",
        "positive",
        setup,
        {**slot, "另一时段": "14:00–15:00"},
        [f"同一{actor}已有上午的{item}甲预约，选择另一时段 14:00 至 15:00 预约乙。", "回查两个互不相交时段的记录，核对实际命中的限制依据。"],
        raw,
        "不能把同一时段的限制扩大到另一时段，其他预约资格另核实。",
    )


def _uploads(raw: str, rule: Uploads):
    limits, unit, item = rule
    common = min(cap for _, cap in limits) + 1
    for role, cap in limits:
        setup = f"准备{role}的隔离账号和新的空白记录。固定相同{item}规格，使用不同标识的有效小文件。确认适用的计数范围和存量为零，各取值分别重置。"
        for value in sorted({cap, cap + 1, common}):
            within = value <= cap
            outcome = (
                f"{role}上传 {value} {unit}{item}仍在上限内，不应命中此数量限制。"
                if within
                else f"{role}上传 {value} {unit}{item}超过上限，保存后不可多于 {cap} {unit}。记录具体处理方式。"
            )
            yield Example(
                f"{role}上传 {value} {unit}{item}与上限 {cap} 比较",
                "boundary",
                setup,
                {"身份": role, "数量": value, "上限": cap, "限额内": within},
                [
                    f"以{role}身份打开空白记录，上传 {value} {unit}{item}，保存每个文件的结果和业务编号。",
                    "重新进入该记录，按编号回查最终关联的文件标识和实际数量，和上传前比对。",
                ],
                raw,
                outcome,
            )


def count_examples(raw, rule):
    for cls, factory in (
        (Monthly, _monthly),
        (Confirmations, _people),
        (Reservation, _reservation),
        (Uploads, _uploads),
    ):
        if isinstance(rule, cls):
            yield from factory(raw, rule)
            return
