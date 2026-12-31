"""在演练时钟下逐项查证时间、状态和次数。业务端点未定义时只追问。"""
from collections.abc import Iterator
from datetime import date, timedelta

from app.casegen.scenario import Example
from app.requirement.application_claims import number
from app.requirement.temporal_claims import paired_window, seconds, temporal


def _window(raw, event, literal, unit, modal, action, *, late=False, paired=False):
    limit = seconds(literal, unit)
    mode = "允许" if modal in ("可", "允许", "可以") else "不得"
    setup = (f"隔离环境准备三条相互独立的合成记录，固定时区、操作人和其他条件。模拟「{event}」，"
             "以业务记录中的事件时刻为零点，禁用真实支付、退款及对外通知。使用能逐秒推进的测试时钟。")
    for delta, offset in [(-1, "前 1 秒"), (0, "恰好到达"), (1, "后 1 秒")]:
        if paired and (delta > 0) != late:
            continue
        sec = limit + delta
        outcome = question = ""
        if late and delta > 0:
            outcome = f"{event}超过 {literal} {unit}后，{mode}{action}。核对实际受理结果。"
        elif late:
            question = f"本条只适用于超过 {literal} {unit} 后。经过 {sec} 秒时，是否允许{action}？"
        elif delta < 0:
            outcome = f"在{event}后 {literal} {unit}内，{mode}{action}。核对该动作的受理结果，后续处理另查。"
        elif delta == 0:
            question = f"{event}后 {literal} {unit}内是否包含恰好等于 {sec} 秒的时刻？按发起时间还是受理时间判定？"
        else:
            question = f"超过 {literal} {unit} 后是否仍允许{action}？请核实超时条件和例外。"
        yield Example(
            f"{action}的 {literal} {unit}时限 · {offset}", "boundary", setup,
            {"起算事件": event, "距事件秒数": sec, "动作": action},
            [f"取独立样本，确认{event}的业务时间，推进隔离时钟至该时间后 {sec} 秒。记录实际时差。",
             f"尝试{action}，记录请求与受理时间，按标识回查业务明细和结果，排除重试影响。"],
            raw, outcome, question,
        )


def _close(raw, origin, literal, unit, pending, obj, verb):
    limit = seconds(literal, unit)
    payment = pending in ("支付", "付款")
    action = "支付" if payment else pending
    setup = (f"隔离环境准备四条独立的{obj}，其余条件相同，使用模拟{action}和可控时钟。核实业务计时起点，"
             f"禁用其他{verb}渠道，保存初始状态、时区和编号。")
    start = f"记录{origin}的实际时刻，以此为起点" if origin else "从已核实的起点"
    question = ("" if origin else f"{literal} {unit}从哪个业务事件起算？") + "超时检查周期和允许延迟是多少？"
    points = [(-1, False, "差 1 秒"), (0, False, "恰好等于"), (1, False, "刚超过"), (1, True, f"已{action}对照")]
    for delta, done, title in points:
        state = ("已" if done else "未") + pending
        sec = limit + delta
        data = {action + "状态": state, "经过秒数": sec, "业务对象": obj}
        if origin:
            data["计时起点"] = origin
        condition = f"提前模拟完成{pending}，核实回执属于该{obj}。" if done else f"保持未{pending}。"
        difference = ("少 1 秒", "恰好等于", "多 1 秒")[delta+1]
        if done:
            outcome = f"该{obj}已{pending}，不符合本条未{pending}自动{verb}条件。另查实际状态变化的触发来源。"
        elif delta <= 0:
            outcome = f"未达到「超过 {literal} {unit}」条件，不能因本条规则自动{verb}该{obj}。"
        else:
            outcome = f"超过 {literal} {unit} 仍未{pending}，该{obj}应自动{verb}。按任务记录核实触发依据和处理延迟。"
        yield Example(
            f"{obj}自动{verb} · {literal} {unit} · {title}", "boundary", setup,
            data,
            [f"{start}推进隔离时钟。{condition}在经过 {sec} 秒时核对{obj}状态。"
             f"对照 {literal} {unit}的阈值，本次时差应为「{difference}」。",
             f"保持当前时刻完成该轮超时扫描。按编号回查{state}的{obj}和自动{verb}记录，对照状态与时间戳。"],
            raw, outcome, question if not done and delta > 0 else "",
        )


def _notify(raw, event, channel):
    yield Example(
        f"{event}后的{channel}自动发送", "positive",
        f"将{channel}通道切换至隔离的模拟接收端，清空本次演练记录。准备一条未触发的独立对照，使用虚构账号。",
        {"事件": event, "通知通道": channel, "触发方式": "自动"},
        [f"触发一次「{event}」，记录业务编号和时间。保持对照不动，不手动补发{channel}通知。",
         f"按标识回查{channel}发送任务与模拟接收记录。分别记录发出时间、实际收件方和送达结果。"],
        raw, f"{event}后应自动发送关联的{channel}通知。核对触发事件和发送明细，收件结果独立记录。",
        "收件方如何确定？发送时限、送达要求和失败后的处理方式是什么？",
    )


def _count(raw, action, literal):
    n = int(number(literal))
    label = (action or "目标操作") + "失败"
    setup = ("在隔离环境使用独立测试账号和可控的模拟失败结果。确认本轮失败类型、计数主体和初始计数，"
             "每个场景重置计数，保留另一账号对照。")
    for i in [n-1, n]:
        yield Example(
            f"连续{label} {i} 次后的登录要求", "boundary", setup,
            {"连续失败次数": i, "结果": label, "初始计数": 0},
            [f"对同一测试账号连续模拟{label} {i} 次。记录每次结果，确认没有成功操作和自动重试混入。",
             "在原会话继续使用受登录限制的功能，回查会话状态、处理记录和重新登录要求。"],
            raw, (f"连续{label} {n} 次后需要重新登录。核实原会话不能直接继续受限操作。" if i == n
                  else f"未达到连续{label} {n} 次的阈值，不能因这一条要求重新登录。"),
            "哪些失败计入次数？按哪个主体和时间范围统计？" if i == n else "",
        )
    yield Example(
        f"待确认 · 成功打断连续{label}", "recovery", setup,
        {"连续失败次数": 1, "先失败次数": n-1, "中间成功次数": 1, "结尾失败次数": 1},
        [f"连续模拟{label} {n-1} 次，插入一次同类成功操作，再模拟一次{label}。",
         "回查逐次结果、计数记录和会话状态，核对成功操作前后的失败是否仍连续计算。"],
        raw, question="中途一次成功后如何重置计数？再次失败时的重新登录要求是什么？",
    )


def _schedule(raw, literal, unit, action, times):
    period, count = seconds(literal, unit), int(number(times))
    data = {"周期秒数": period, "每周期次数": count, "连续观察周期": 2, "来源": "自动"}
    steps = [f"推进演练时钟，连续观察两个完整的 {literal or '1'} {unit}周期。逐笔记录自动{action}的触发时间和任务标识。",
             f"按已确认的周期边界归组，分别回查每组{action}的独立调度次数与执行结果。区分重试和新的调度。"]
    outcome = f"每个完整周期应自动{action} {count} 次。逐周期核对漏发和多发，不能只看两次合计。"
    if action == "同步":
        data["源版本"] = [1, 2, 3]
        steps.insert(0, "确认同步对象和字段。两端初始为版本1，首轮取数前更新为版本2，第二轮取数前更新为版本3。")
        steps.append("按对象和任务独立保存每轮处理结束时的接收快照，比对源字段与版本。仍在处理时先记录进度。")
        outcome += "接收端每轮完成后应依次读到版本2、版本3，补跑不能代替当轮核对。"
    yield Example(
        f"自动{action}的连续两个周期", "boundary",
        "隔离环境固定调度时区、起算点、有效时段和任务标识。使用可控时钟和模拟接收端，停用手动触发。",
        data, steps, raw, outcome,
        "周期从何时起算？临界时刻的任务归入哪一周期，如何处理延迟和补跑？",
    )


def workday_example(count: int) -> dict:
    """合成日历，次工作日起算。业务日历与起算点仍由使用方核实。"""
    if not 0 < count <= 999:
        raise ValueError("演练工作日数量超出范围")
    start, holiday = date(2026, 6, 5), date(2026, 6, 8)
    day = start
    remaining = count
    while remaining:
        day += timedelta(days=1)
        if day.weekday() < 5 and day != holiday:
            remaining -= 1
    return {"起始日": start.isoformat(), "模拟休息日": [holiday.isoformat()],
            "次工作日起算示例": day.isoformat(), "期限工作日": count}


def _due(raw, event, role, literal, action):
    count = int(number(literal))
    calendar = workday_example(count)
    start, day = calendar["起始日"], calendar["次工作日起算示例"]
    yield Example(
        f"{role}完成{action}的工作日时限", "boundary",
        "使用可独立配置的演练日历，周末休息，另将紧随的周一设为模拟休息日。先确认真实计日口径，示例日期只供复算。",
        {**calendar, "角色": role},
        [f"将{event}设在 {start}（周五）。用日历逐日标记工作日，按次工作日起算的演练口径复算至 {day}。",
         f"按已确认的实际日历，在期限内以{role}身份完成{action}，回查完成记录和业务时间，逐日复算实际耗时。"],
        raw, f"{event}后由{role}在 {count} 个工作日内完成{action}。用适用的工作日历核对实际用时。",
        "起始日是否计入工作日？以哪份日历和时区为准，截止时刻如何确定，超期后如何处理？",
    )
    yield Example(
        f"待确认 · {role}{action}的工作日截止边界", "boundary",
        "先核实起算日期、日历、时区和业务截止时刻。未确定时只保留问题。在隔离环境准备三份仍可处理的独立记录。",
        {"角色": role, "期限工作日": count, "距截止秒数": [-1, 0, 1]},
        [f"依据{event}后的 {count} 个工作日计算截止时刻。以{role}身份分别在提前 1 秒、恰好截止、超过 1 秒尝试{action}。",
         "对照三份独立记录的发起与处理时间，从业务清单回查受理结果、状态变化和超期标记。"],
        raw, question=f"恰好截止时完成{action}是否仍算按时？超期是否仍允许操作，按哪个业务时间判定？",
    )


def _slot(raw, resource, event, literal, unit):
    limit = seconds(literal, unit)
    yield Example(
        f"{resource}{event}取消后回查原时段", "boundary",
        "在隔离环境使用可控时钟。用两份独立记录占用同一资源的相邻时段，暂停其他写入，保留原始明细。",
        {"资源": resource, "取消时段": "09:00–10:00", "对照时段": "10:00–11:00", "时限秒数": limit},
        [f"核对{resource}编号与相邻两笔{event}，仅取消第一笔，保存回执和取消生效的时间戳。",
         f"分别在经过 {limit-1}、{limit} 和 {limit+1} 秒时按编号回查原时段的占用明细，"
         "核对实际释放时刻。对照相邻时段，排除查错时段或资源。"],
        raw, f"{resource}{event}取消后，在 {literal} {unit}内释放该笔对应的时段。以实际释放记录为准。",
        f"恰好第 {limit} 秒释放是否计为按时？以哪个时间戳起算？",
    )


def _release(raw, obj, literal, unit, resource, exception):
    interval = seconds(literal, unit)
    setup = f"在隔离环境创建占用 2 单位{resource}的{obj}。保存占用明细与初始可用量，固定测试时钟，暂停其他占用变化。"
    start = f"取消{obj}，记录业务编号与取消时刻，在经过 {interval-1}、{interval} 和 {interval+1} 秒时分别采集明细。"
    read = f"按{obj}编号独立回查{resource}的释放任务、占用关系和可用量，记录自动触发和实际释放时间。"
    yield Example(
        f"{obj}取消后自动释放{resource}", "boundary", setup,
        {"占用量": 2, "时限秒数": interval, "冻结状态": "未冻结"},
        ["先确认样本未冻结。" + start, read],
        raw, f"适用本条的{obj}取消后应在 {literal} {unit}内自动释放对应的{resource}。核对释放量与原占用。",
        f"恰好第 {interval} 秒释放是否算按时？计时以业务记录的哪个时间戳为准？",
    )
    if exception:
        yield Example(
            f"待确认 · {exception}的{resource}处理", "boundary", setup,
            {"占用量": 2, "观察秒数": interval, "例外": exception},
            [f"改用{exception}，先核实冻结状态，保持冻结。" + start, read],
            raw, question=f"{exception}不适用上述时限，是否仍释放{resource}？如需释放，由谁在何时触发？",
        )


def _withdraw(raw, obj, state, role, active):
    setup = f"隔离环境准备两条有效的{obj}，分别由甲乙提交。保留提交前状态，暂停后续审批。"
    start = f"以{role}甲提交自己的{obj}，保存编号和回执时间。"
    yield Example(
        f"{obj}提交后的初始状态", "state_transition", setup,
        {"角色": role, "提交者": "甲", "对照": "乙"},
        [start, f"另开窗口按编号重查同一{obj}的当前状态和首次状态变化时间，核对归属。"],
        raw, f"{obj}提交后进入{state}状态。按本条编号和时间核对记录。",
    )
    yield Example(
        f"{role}{active}撤回已提交的{obj}", "permission", setup,
        {"角色": role, "撤回人": "甲", "操作前状态": state + "状态"},
        [start, f"确认已进入{state}状态，以原{role}身份尝试{active}撤回。按编号回查撤回结果，另查乙的记录。"],
        raw, f"{role}可{active}撤回自己的{obj}，确认撤回已生效。", "撤回后状态是什么？能否重新提交？",
    )


def _staff(raw, trigger, modal, reviewer, action):
    waived = modal in ("无需", "无须", "不需要", "不必")
    duty = "无需" if waived else "需要"
    yield Example(
        f"{trigger}后{reviewer}{action}环节的要求", "state_transition",
        f"隔离环境配置演练提交账号和对应的{reviewer}，固定流程版本。保存原流程、业务编号和待办初值。",
        {"触发": trigger, "审批角色": reviewer, "操作": action},
        [f"在已核对的流程版本完成「{trigger}」，保留回执。先不让{reviewer}处理，核对流转条件。",
         f"按业务编号回查节点、待办和处理记录，确认是否必须由{reviewer}{action}才能继续，另记其他环节。"],
        raw, f"{trigger}后{duty}{reviewer}{action}。仅核对这一环节是否为必经条件，后续结论另查。",
    )


_FACTORIES = {
    "close": _close, "notify": _notify, "count": _count, "schedule": _schedule,
    "due": _due, "slot": _slot, "release": _release, "withdraw": _withdraw, "staff": _staff,
}


def temporal_examples(raw: str) -> Iterator[Example]:
    if claim := temporal(raw):
        if claim.kind in ("window", "after"):
            yield from _window(raw, *claim.parts, late=claim.kind == "after")
        else:
            yield from _FACTORIES[claim.kind](raw, *claim.parts)


def paired_window_examples(raw: str, source: str) -> Iterator[Example]:
    if claim := paired_window(raw, source):
        yield from _window(raw, *claim.parts, late=claim.kind == "after", paired=True)
