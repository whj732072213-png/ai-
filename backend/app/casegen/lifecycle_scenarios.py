"""从可验证的授权和版本变化生成操作与反向观测，区分入口、实际数据和副作用。"""
from app.casegen.scenario import Example
from app.requirement.lifecycle_policies import lifecycle


def _revoke(raw, actor, event, permission):
    setup = (f"确认业务时区。准备两名原有{permission}权限的{actor}，仅甲发生{event}，乙作对照。"
             f"使用隔离时钟，记录事件生效日期。若无法登录，仍需独立核实授权记录。")
    for delta, point in [(-1,"前一秒"),(0,"当刻"),(1,"后一秒")]:
        yield Example(
            f"{event}次日零点{point} · {permission}权限", "boundary", setup,
            {"相对秒数":delta, "权限":permission, "事件":event},
            [f"保留甲的旧页面，推进到{event}次日零点{point}。比对甲乙的授权明细、撤权时间和角色来源。",
             f"分别从旧页与新会话尝试{permission}，独立回查操作记录和业务结果。区分账号停用、权限撤销和入口隐藏。"],
            raw, (f"在其他授权条件不变时，次日零点前不能提前按此规则撤销{permission}权。" if delta < 0 else
                  f"次日零点起应撤销甲的{permission}权，旧页面也不能凭失效授权完成{permission}。"),
            "零点以哪个时区和哪一项生效日期计算？" if delta == 0 else "",
        )


def _owner(raw, record, excluded):
    setup = f"准备甲乙各一条{record}及与甲有管理关系的{excluded}，使用不同有效账号。保存各记录的虚构识别字段。"
    for actor in ("本人", excluded, "无关同事"):
        allowed = actor == "本人"
        yield Example(
            f"{record} · {actor}核对本人范围", "positive" if allowed else "negative", setup,
            {"查阅人":actor,"目标":"甲的"+record,"对照":"乙的"+record},
            [f"以{actor if not allowed else '甲本人'}的账号打开列表，搜索甲的记录并打开已保存的详情入口，记录实际内容。",
             f"检查返回数据、条数、摘要和详情是否包含甲的识别字段。切换账号再查，排查前一会话的缓存残留。"],
            raw, (f"本人在满足登录条件时可读自己的{record}，不能读到他人的记录。" if allowed else
                  f"{actor}不可见甲的{record}，列表和详情均不得返回其内容。"),
        )


def _red(raw, old, new):
    setup = f"在隔离开票环境完成一次冲红，分别保留{old}和{new}的号码、原始金额、状态与关联。另备未冲红对照。"
    yield Example(
        f"冲红后{old}只读", "negative", setup, {"目标":old, "状态":"已冲红"},
        [f"保留冲红前的旧编辑页。冲红后分别从详情和旧页面尝试修改同一字段并提交。",
         f"按票号重开{old}，核对字段、当前版本与变更记录，再查关联{new}以排除修改错对象。"],
        raw, f"冲红后{old}只读，不能保存新的修改。只读范围不能推到{new}。",
    )
    yield Example(
        f"冲红后下载{new}原件", "positive", setup, {"目标":new, "关联":old},
        [f"从{new}详情选择下载，等待文件完成。在独立查看器打开并检查内容是否可读。",
         f"核对文件内的票号、金额与关联来源，排除空文件、错误页面或误下载{old}。"],
        raw, f"{new}可以下载，文件内容对应本次{new}。下载不代表允许修改。",
    )


def _issue(raw, actor, action):
    for role, allowed in [(actor, True), ("非"+actor,False)]:
        yield Example(
            f"{role}尝试{action}", "positive" if allowed else "negative",
            "准备满足开票业务条件的独立单据，两名账号除开票角色外其他权限与范围相同。使用模拟开票服务。",
            {"开票角色":role, "动作":action},
            [f"以{role}身份核对{action}入口，尝试提交，保留请求和受理状态。另从已打开的旧页面核对限制。",
             "回查开票任务、实际执行角色和模拟服务的票号清单，区分受理、出票与文件下载。"],
            raw, (f"其他条件满足时，{actor}可以{action}，有对应受理记录。" if allowed else
                  f"{role}不得{action}，本次操作没有新增有效开票任务，也没有生成新票。"),
        )


def _billing(raw, first, verb, old, new, second, kept, excluded, record):
    dimension = first[:2]
    setup = (f"选取同一计费年度、同一费率和满足其他条件的{record}。准备变更前样本与逐月账单，"
             "另备不在适用范围的对照。隔离试算，不触发真实扣款。")
    for name, month in [(first,int(new)),(second,int(kept))]:
        months = sorted({v for m in (int(old),int(new),int(kept)) for v in (m-1,m,m+1) if 1<=v<=12})
        yield Example(
            f"{name}已生效{record}的{verb}首月", "boundary", setup,
            {dimension:name, record+"状态":"已生效","起始月":month,"核对月份":months},
            [f"使用已生效的{name}{record}，按样本逐月试算。按{record}标识回查第一笔生效的{verb}月份和账单明细。",
             f"重开配置，对比新旧月度账单和本期应收，核对跨月误计、沿用旧月或提前计费。"],
            raw, f"{name}应从 {month} 月开始{verb}。按实际账单归属月判断，不能只看配置值。",
            "首月金额按整月还是按天计算？历史账单是否重算？" if name==first else "",
        )
    yield Example(
        f"{excluded}{record}不随{first}调整", "negative", setup,
        {dimension:first,record+"状态":excluded,"基线":"变更前原记录"},
        [f"选取同一{dimension}中{excluded}的{record}，保存调整前配置和账单，执行本次调整后再次试算。",
         "核对调整范围、变更日志与原有计费结果，确认没有套用新月份。"],
        raw,f"{excluded}的{record}不在本次调整范围内，不能由本次变更改写原有计费口径。",
    )


def _release(raw, client, new, day, item, old, notice):
    setup = f"准备{client} {new}、{old} 两个真实构建和同一账号，保留旧提示样本。在 {day} 及前后一天各放一条可区分的{item}。"
    for version in (old,new):
        yield Example(
            f"{client} {version} 查看 {day} 的{item}", "boundary",setup,
            {"客户端版本":version, "业务日期":day,"对象":item},
            [f"核实实际运行版本是 {version}，清理前一版本缓存。选择 {day}，进入{item}页，记录提示及显示内容。",
             f"按业务日期和标识对照{item}明细，排除跨日误选。切回另一版本重新核对文字与可见数据。"],
            raw, (f"从 {new} 起支持查看 {day} 当日的{item}，内容对应当日记录。" if version==new else
                  f"{old} 仍显示{notice}，以对应版本留存的提示为准。不推断其他旧版本的表现。"),
            "如何确定业务日时区？" if version==new else "旧提示以哪份原文或版本快照为准？",
        )


def _notification(raw, yes, typ, no, other):
    on, off = yes+typ,no+other
    setup = f"确认本期{on}的触发条件，隔离两种发送通道。准备授权测试收件人，保存模拟接收箱及发件任务初值。"
    for channel, active in [(on,True),(off,False)]:
        yield Example(
            f"本次提醒 · {channel}的实际投递", "positive" if active else "negative",setup, {"渠道":channel,"事件":"同一业务触发"},
            [f"触发一笔符合条件的提醒，保留事件和接收人标识。按事件回查{channel}发件队列与来源模块。",
             "等本次处理完成，在模拟接收端按收件人及事件回查实际内容，区分既有通知与本期新增行为。"],
            raw, (f"本期支持{on}，满足已确认触发条件时接收端有对应记录。" if active else
                  f"本功能本期不做{off}，不能因这次触发而新增对应发送。"),
            "本期提醒由哪个事件触发，收件人和观察时限如何确定？" if active else "",
        )


def _state(raw, state, record, verb, action):
    permitted = verb in ("允许","可","可以")
    target = state + record
    yield Example(
        f"{target}的{action}权限", "positive" if permitted else "negative",
        f"准备{target}及同类型对照。固定有基础权限的账号、原记录标识和版本，保存操作前列表与详情。",
        {"状态":state, "对象":record, "操作":action},
        [f"核对{record}已是「{state}」。从当前入口尝试{action}，并从状态变更前保留的旧页面核对限制。",
         f"离开操作页，按原编号回查{record}列表、详情、状态和操作历史，排查只有入口变化、实际结果相反的情况。"],
        raw, (f"{target}允许{action}，其他条件满足时能查到相应处理结果。" if permitted else
              f"{target}不得{action}，原记录不应因本次尝试发生相应变更。"),
        "删除后是逻辑删除还是物理删除，哪些清单仍可回查？" if action=="删除" and permitted else "",
    )


def _cancel(raw, event, wording, action):
    target = {"发起退款":"退款单和退款流水","扣款":"扣款流水","提交申请":"申请单",
              "发起支付":"支付单和支付流水","发起申请":"申请单","提交订单":"订单记录"}[action]
    setup = f"准备满足{event}条件的隔离记录。保存订单和{target}初值，隔离真实支付。"
    yield Example(
        f"{event}后提示的原文", "positive",setup, {"触发":event,"提示原文":wording},
        [f"完成{event}，等待提示显示，保留页面文字及动作顺序，暂不点击任何选项。",
         "逐字对照提示内容、标点与触发时机，区分提示里的提问和需求方未定的问题。"],
        raw, f"{event}后显示“{wording}”提示。",
    )
    yield Example(
        f"提示框点取消不应{action}", "negative",setup, {"触发":event,"选择":"取消"},
        [f"完成{event}并等提示显示，记录业务标识。只点击提示框的取消，刷新并重新进入原记录。",
         f"按标识独立查询{target}和后台任务，核对处理完成后有没有额外请求或延迟发生的动作。"],
        raw, f"点击取消不得{action}。本次选择不能产生新的{target}。", "选择确认、直接关闭或返回时分别应怎样处理？",
    )


def _literal(raw, name, tag, symbol, literal):
    value = tag+symbol+literal
    for view in ("列表","导出"):
        detail = ("从列表复制实际可见文本，按记录标识回查原始字段。" if view == "列表" else
                  "下载导出文件重新打开，按同一标识取单元格的真实内容，检查显示与原值。")
        yield Example(
            f"{view}保留{name}的特殊字符", "positive",
            "隔离环境准备包含尖括号、连接符与数字文本的样本，以及只有一个字符差异的对照。不使用真实个人资料。",
            {name:value, "对照":value+"乙", "核对位置":view},
            [f"按原样保存两条{name}，重开录入页确认原始名称，保留记录编号。"+detail,
             "逐字符比对尖括号、连接符和数字文本，检查是否被吞掉、错当标记或转换成实体字符串。"],
            raw, f"{view}的{name}与原名逐字一致，样本应完整保留「{value}」。",
        )


def _search(raw, scope, identifier, key, a, b):
    value = "A" + a+b + "72"
    yield Example(
        f"{scope}{identifier}按含 {a} 和 {b} 的{key}搜索", "positive",
        f"在{scope}{identifier}为三条记录分别准备原始样本、少一个符号和替换一个符号的对照，记录各自编号。",
        {scope:identifier, key:value, "对照":[value.replace(a,""),value.replace(b,"X")]},
        [f"在{scope}{identifier}的搜索框输入完整{key}「{value}」。提交后重开结果页，确认查询值未被截断。",
         "按原始编号核对命中记录及详情，记录对照项是否也命中，留存输入和返回内容。"],
        raw, f"{scope}{identifier}按含 {a} 和 {b} 的{key}搜索，应找到样本原记录，符号不应截断后续字符。",
        "搜索采用精确还是模糊匹配？对照项是否应命中？",
    )


def _baseline(raw, scope):
    yield Example(
        f"其他{scope}保持原有行为", "boundary",
        f"确认同一改动在受影响{scope}的入口及其他{scope}的原版本依据。缺基线时仅记录新表现，暂不判定。",
        {"对照对象":"其他"+scope,"输入":"旧版本已核实样本"},
        [f"在未纳入变更的其他{scope}保存旧版本的输入、账号权限与结果，再以相同条件在新版本操作。",
         "按同一业务编号重查结果范围、数据和错误提示，与旧版本逐项核对。"],
        raw, f"其他{scope}在相同条件下与已核实的基线一致，本次变更不应改变原行为。",
        f"其他{scope}采用哪个版本的哪些样本作为基线？",
    )


_RULES = {
    "revoke":_revoke, "owner":_owner, "red_letter":_red, "issue":_issue, "billing":_billing, "release":_release,
    "notification":_notification, "lifecycle":_state, "cancel":_cancel, "literal":_literal,
    "search":_search, "baseline":_baseline,
}


def lifecycle_examples(raw):
    if rule := lifecycle(raw):
        yield from _RULES[rule.kind](raw, *rule.fields)
