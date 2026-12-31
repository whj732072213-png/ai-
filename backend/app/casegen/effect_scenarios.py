"""按同一请求、记录或订单回查各项结果。界面提示和实际发生的动作分别判定。"""
from collections.abc import Iterator

from app.casegen.log_scenarios import immutable_log
from app.casegen.payment_flow_scenarios import PAYMENT_SETUP
from app.casegen.scenario import Example
from app.requirement.event_effects import event_effect


_SETUP = ("在隔离环境使用合成记录，关闭对外通知。各次操作从独立初态开始，"
          "先核对样本与对照的标识，保留操作前明细。按字段格式替换演练值。")


def _failure(raw, trigger, verb, tip):
    evidence = {
        "扣款": "余额、支付渠道及账本流水", "扣费": "余额与费用流水", "扣减余额": "账户余额和逐笔变动",
        "扣减库存": "库存快照和出入库明细", "出票": "票号和出票记录", "发货": "发货单和物流记录",
        "核销优惠券": "券状态和核销记录",
    }.get(verb, "业务订单和建单记录")
    setup = PAYMENT_SETUP if verb in ("扣款", "扣费", "扣减余额") else _SETUP + "使用模拟下游。"
    start = f"只让模拟依赖触发「{trigger}」。提交一次，核实确实命中该分支，记录请求和订单标识。"
    yield Example(
        f"{trigger} · 核对未{verb}", "negative", setup,
        {"触发条件": trigger, "样本订单": "QA-101", "观察对象": evidence},
        [f"先保存{evidence}。" + start,
         f"待本次异步处理结束，按标识回查{evidence}。核实是否先{verb}后冲正或撤销，不能只看最终结果。"],
        raw, f"{trigger}时不得发生{verb}，本次实际{verb}笔数为 0。发生后又撤销仍需记录为异常。",
    )
    compare = "逐字对照提示内容及空格标点" if tip.startswith("“") else "核对提示含义，不限定逐字文案"
    yield Example(
        f"{trigger} · 核对失败提示", "negative", setup,
        {"触发条件": trigger, "样本订单": "QA-102", "观察对象": "用户看到的反馈"},
        [start, f"保留本次界面提示和返回明细，排除上次遗留消息。{compare}。"],
        raw, f"用户收到明确表达「{tip}」的提示。",
    )


def _manual(raw, record, action, actor, operation="确认"):
    trigger = record + "超时"
    setup = _SETUP + f"确认{record}超时判定的起点与阈值，使用模拟时钟和可查的任务日志。"
    yield Example(
        f"{trigger} · 禁止自动{action}", "boundary", setup,
        {"触发条件": trigger, "人工操作": "未进行", "时点": ["超时前", "判定超时后"]},
        [f"保存{record}在临界点前的状态。推进模拟时钟，核实超时任务已处理本条记录，不做人工操作。",
         f"按{record}标识回查任务记录及状态历史，核实是否发生过自动{action}，排除状态后来又被改回的情况。"],
        raw, f"{trigger}后不得自动{action}，超时任务没有触发该操作。",
        "超时从哪个事件起算，具体时限和等值时的判定是什么？",
    )
    yield Example(
        f"{trigger} · 回查人工{operation}人", "permission", setup,
        {"触发条件": trigger, "操作角色": actor, "演练身份": "甲"},
        [f"将另一份{record}推进至已超时。确认任务已经处理且尚无人处理，使用{actor}甲执行人工{operation}。",
         f"按同一业务标识回查实际{operation}结果，核实操作人的角色、所选记录及操作时间。"],
        raw, f"{trigger}后须由{actor}手动{operation}，操作记录与本次处理人一致。",
        f"人工{operation}后应进入哪个状态？",
    )


def _pair(field: str):
    if field.endswith("金额") or field == "单价":
        return "120.00", "135.00"
    if field == "数量":
        return "2", "3"
    if field == "税率":
        return "6%", "9%"
    if field == "税号":
        return "有效演练税号甲", "有效演练税号乙"
    return "演练甲", "演练乙"


def _edit(raw, trigger, field, mode, speed, returned=False) -> Example:
    before, replacement = _pair(field)
    allowed = mode == "允许"
    if allowed:
        result = f"{trigger}后允许修改{field}，保存后回查到新值「{replacement}」。"
    elif returned:
        result = f"{trigger}后禁止修改{field}，重开仍保留原值。"
    elif mode == "禁止":
        result = f"{trigger}后不得锁定{field}，核对该动作没有增加锁定限制。"
    else:
        result = f"{trigger}后{speed}锁定{field}，新页与旧页的修改都不得生效，回查仍为原值「{before}」。"
    stale = mode == "必须" and not returned
    extra = ([f"另备单据 B，先在可编辑时打开旧页。新窗口完成「{trigger}」，核实生效后只在旧页尝试保存「{replacement}」。"
              f"第三个窗口回查 B 的{field}和状态。无法保留旧页时标明此项受阻。"] if stale else [])
    return Example(
        f"{trigger}后核对{field}" + ("的锁定与旧页保存" if stale else "的可编辑性"), "state_transition", _SETUP + "确认账号有正常编辑权限，样本未被其他规则锁定。",
        {"触发条件": trigger, "字段": field, "原值": before, "拟改值": replacement},
        [f"准备{field}为「{before}」的记录，触发「{trigger}」并核实状态。{speed}查看字段锁定情况，保留该时点的页面状态。",
         f"用正常编辑入口尝试仅把{field}改为「{replacement}」，记录能否编辑和保存。重开同一记录回查持久值，对照操作前快照。", *extra],
        raw, result,
    )


def _lock(raw, trigger, record, field, mode, speed, returned, edit):
    yield _edit(raw, trigger, field, mode, speed)
    if returned:
        yield _edit(raw, record + returned, field, edit, "", returned=True)


def _generate(raw, event, mode, field):
    yield Example(
        f"{event} · 回查{field}", "state_transition", _SETUP,
        {"触发条件": event, "输入标记": "QA-201", "未触发对照": "QA-202"},
        [f"记录两条样本的初始{field}，只对 QA-201 完成「{event}」，保留成功回执和独立请求标识。",
         f"按请求标识与输入标记回查对应记录，核实{field}的实际值和产生时点，对照 QA-202，避免串用其他记录。"],
        raw, (f"{event}后必须生成{field}，其值非空且归属于本次记录。" if mode == "必须"
              else f"{event}后不得为本次记录生成{field}。"),
    )


def _identity(raw, event, mode, role, field):
    target, control = ("演练甲", "演练乙") if field == "姓名" else ("QA-301", "QA-302")
    yield Example(
        f"{event} · 按身份回查{role}的{field}", "positive" if mode == "必须" else "negative", _SETUP,
        {"触发条件": event, "目标身份": role, "记录字段": field, "目标值": target, "对照值": control},
        [f"准备{field}分别为 {target} 和 {control} 的两人。指定前者为本次{role}，后者只作对照，核实「{event}」。",
         f"按业务标识回查本次记录，将实际写入的{field}与独立人员清单逐一比对，检查是否混入对照身份。"],
        raw, (f"本次记录中{role}的{field}为甲的 {target}，不能串用对照人员乙的值。" if mode == "必须"
              else f"本次不得记录{role}的{field}。"),
    )


def _returned(raw, record, event, original, field, message):
    trigger = record + event
    start = f"留存{record}的{original}{field}及独立记录标识，按正常流程触发{event}，核实已生效。"
    yield Example(
        f"{trigger} · 核对{original}{field}", "state_transition", _SETUP,
        {"触发条件": trigger, "原值": "QA-401", "对照": "QA-402"},
        [start, f"按独立记录标识重新查询，回查{field}并与操作前快照逐字比对，排除对照记录。"],
        raw, f"{trigger}后保留{original}{field} QA-401，回查值与操作前相同。",
    )
    yield Example(
        f"{trigger} · 核对下一步提示", "recovery", _SETUP,
        {"触发条件": trigger, "样本标记": "QA-403"},
        [start, "沿用户操作路径查看完整提示，核对提示对应的单据与所指引的下一步，留存界面反馈。"],
        raw, f"{trigger}后给出「{message}」的操作提示。",
    )


def _resubmit(raw, record, policy):
    first = (f"选取允许撤回的{record}，先记下业务关联标记和当前流程实例标识。"
             "按正常入口撤回，确认已生效。")
    second = f"按关联标记找回{record}，修改一项允许更改的内容并重新提交，记录本次回执。"
    setup = _SETUP + "选择可编辑且允许两组演练值的字段，预先确认可撤回的时机。"
    yield Example(
        f"{record}撤回后的状态", "state_transition", setup, {"操作": "撤回", "对象": record},
        [first, "从详情重新读取状态，对照独立回执，排除读到另一个同名样本。"],
        raw, f"撤回生效后，{record}状态为草稿。",
    )
    yield Example(
        f"{record}修改后重新提交", "positive", setup, {"改前": "样本甲", "改后": "样本乙"},
        [first, second, "在重新提交的版本中回查被修改的字段，核对改前与改后内容。"],
        raw, f"{record}可修改后重新提交，本次提交的内容为改后的样本乙。",
    )
    expectation = "与原流程实例标识不同" if policy == "新建" else "与原流程为同一实例"
    yield Example(
        f"{record}重新提交 · 核对流程实例", "state_transition", setup,
        {"原流程实例": "取撤回前的实际实例标识", "比对对象": "本次提交关联的流程实例"},
        [first, second, "按本次回执回查流程实例标识，对照撤回前的记录。不能用单号、页面顺序和节点编号代替。"],
        raw, f"{record}重新提交关联的流程实例{expectation}。",
    )


def _delegate(raw, history):
    for reviewer, agent in (("甲", "乙"), ("乙", "甲")):
        yield Example(
            f"{history}双人标注 · {agent}代理{reviewer}", "positive",
            _SETUP + "使用两套独立有效的代理关系，分开演练，避免互相代理同时生效。",
            {"审批人": reviewer, "代理人": agent},
            [f"确认审批人{reviewer}的授权有效，由代理人{agent}处理一条合成待办。保留授权记录、操作回执和节点编号。",
             f"按实例和节点回查{history}，对照授权与实际操作者，检查两个人员及对应身份。"],
            raw, f"同一笔{history}同时标明审批人{reviewer}与代理人{agent}，身份对应无误。",
        )


def _journal(raw, trigger, log):
    yield Example(
        f"{trigger} · 核对{log}写入次数", "positive", _SETUP,
        {"触发条件": trigger, "事件次数": 1, "对照": "历史记录乙"},
        [f"保留原有{log}和一笔同类历史事件。仅对样本甲触发一次{trigger}，记录业务标识和时间。",
         f"待本次处理结束，按甲的标识和本次事件回查全部{log}，排除历史记录与其他事件，核对新增条数。"],
        raw, f"本次{trigger}对应恰好一条新增的{log}。",
    )
    yield from immutable_log(raw, trigger, log, _SETUP + f"先用两笔{trigger}产生对应的{log}。")


def _field_scope(raw, record, state, mode, field):
    old, new = _pair(field)
    setup = _SETUP + f"准备两份{state}的{record}，同一身份演练，排除其他校验限制。"
    observed = "原值" if mode == "禁止" else "新值"
    yield Example(
        f"{state}的{record} · {mode}修改{field}", "permission", setup,
        {"状态": state, "字段": field, "原值": old, "新值": new},
        [f"按标识确认{record}处于{state}，仅尝试把{field}从「{old}」改为「{new}」，保留回执。",
         f"重开该笔{record}，回查{field}的保存值及变更轨迹，核对本次尝试是否生效。"],
        raw, f"{state}的{record}{mode}修改{field}，回查时应为{observed}。",
    )
    yield Example(
        f"{state}的{record} · 逐项对照其他字段权限", "permission", setup,
        {"排除字段": field, "对照依据": "相同身份、相同状态的已确认权限基线"},
        [f"列出除{field}外的字段，取得同身份和状态的权限基线，缺少依据的项目留待确认。",
         "对各项分别检查可见、可改等已定义权限。逐项恢复样本并回查实际结果，与原权限逐一比对。"],
        raw, f"其他字段的权限与已确认的基线一致，不能把{field}的规则扩展到整张单据。",
        "其他字段的权限基线以哪一份规则或历史版本为准？",
    )


def _state_action(raw, record, state, mode, action):
    setup = PAYMENT_SETUP if action.endswith(("支付", "付款", "退款")) else _SETUP
    effect = "本次尝试不得生效" if mode == "禁止" else "可发起相应业务操作，后续处理结果另行记录"
    yield Example(
        f"{record}{state} · 尝试{action}", "permission", setup,
        {"状态": state, "动作": action, "业务对象": record},
        [f"按标识确认{record}为{state}，保留已有操作记录，使用正常业务入口尝试{action}一次。",
         f"保留操作反馈，按同一{record}回查处理轨迹和模拟下游记录，区分历史请求和这次尝试。"],
        raw, f"{record}{state}时{mode}{action}，{effect}。",
    )


def _annotation(raw, state, record, verb, field):
    yield from _state_action(raw, record, state, "禁止", verb)
    yield Example(
        f"{record}{state} · 补充{field}", "permission", _SETUP,
        {"状态": state, "字段": field, "补充内容": "演练补充甲"},
        [f"另取一笔{state}的{record}，保存编号和原内容。仅在{field}补充「演练补充甲」并保存。",
         f"重新打开原{record}，按编号回查{field}，逐字核对本次补充内容。"],
        raw, f"{record}{state}后仍允许补充{field}，回查可以看到本次补充的内容。",
    )


def _payment_retry(raw, event, record, action):
    start = f"保存{record}的标识和原状态。模拟渠道返回一次{event}，记录实际失败原因和本次请求标识。"
    for title, step, result in (
        ("原状态", f"待本次处理结束，重新打开同一{record}，回查状态并与失败前的快照比对。",
         f"{event}后{record}状态与失败前一致。"),
        ("失败原因", "保留用户实际看到的提示，按本次返回逐项核实原因，排除其他尝试留下的旧提示。",
         f"向用户显示这次{event}的失败原因。"),
        ("人工再次发起", f"用同一笔业务再次发起{action}。按回执区分人工操作和自动重试，回查新请求是否获准发起。",
         f"{event}后允许再次发起{action}，本次发起后的渠道结果另行记录。"),
    ):
        yield Example(
            f"{event} · {title}", "recovery", PAYMENT_SETUP,
            {"触发条件": event, "核对单据": record, "观察项": title},
            [start, step], raw, result,
        )


def _once(raw, record, verb, resource):
    setup = _SETUP + f"使用模拟{resource}台账。固定其他条件，准备两笔内容相同、标识不同的有效{record}甲和乙。"
    for method in ("先后", "并发"):
        operation = "提交甲，首次生效后再提交同一笔甲" if method == "先后" else "由两个独立会话同时各提交一次甲"
        yield Example(
            f"{record}{method}重复提交 · 核对{resource}{verb}次数", "boundary", setup,
            {"业务对象": record, "提交方式": method, "资源": resource, "甲提交次数": 2, "乙提交次数": 1},
            [f"留存初始台账。单独提交对照乙。{operation}。逐次保存回执和实际业务标识。",
             f"待处理结束，按甲的标识回查{resource}明细，排除乙，逐笔核对{verb}动作和后续冲回，不能只看净变化。"],
            raw, f"同一{record}重复提交只{verb}一次{resource}，按生效动作次数核对，另行记录该次的实际数量。",
            "重复请求返回什么结果，如何识别重复提交？",
        )


def _withdrawal(raw, actor, review, before, after):
    setup = _SETUP + f"由同一{actor}准备两条独立流程，分别停在指定阶段。"
    for stage, mode in ((f"{review}人处理前", before), (f"{review}通过后", after)):
        yield Example(
            f"{actor}撤回 · {stage}", "permission", setup,
            {"操作者": actor, "阶段": stage},
            [f"保留处理轨迹及流程标识，确认仍处于{stage}，由{actor}尝试撤回一次。",
             "按原流程标识回查撤回操作与节点历史，核实该次撤回是否获准，排除阶段已切换的样本。"],
            raw, f"{actor}在{stage}{mode}撤回。",
            f"{review}已开始、仍在处理中的申请是否允许撤回？" if stage.endswith("前") else "",
        )


_EXAMPLES = {
    "field_scope": _field_scope, "state_action": _state_action, "journal": _journal,
    "payment_retry": _payment_retry, "once": _once, "withdrawal": _withdrawal, "annotation": _annotation,
    "resubmit": _resubmit, "delegate": _delegate,
    "failure": _failure, "manual": _manual, "lock": _lock,
    "generate": _generate, "identity": _identity, "return": _returned,
}


def effect_examples(raw: str) -> Iterator[Example]:
    if rule := event_effect(raw):
        if rule.kind == "editable":
            yield _edit(raw, *rule.parts, "允许", "")
        elif rule.kind == "both":
            event, identifier, actor, field = rule.parts
            yield from _generate(raw, event, "必须", identifier)
            yield from _identity(raw, event, "必须", actor, field)
        else:
            yield from _EXAMPLES[rule.kind](raw, *rule.parts)
