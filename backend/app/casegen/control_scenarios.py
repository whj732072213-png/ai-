"""在同一业务编号上对照原状态、动作、独立回查和未操作样本。"""
from itertools import product

from app.casegen.scenario import Example
from app.requirement.business_controls import allows_return, control


def _benefit(raw, order, benefit, whole, condition):
    setup = (f"在隔离环境建立有两条不同明细的{order}，用一张{benefit}完成抵扣。"
             "记下原券编号、归属、可用状态和核销记录，保留另一张同面额券作对照。")
    for scope, sent in product(("部分", "整单"), (False, True)):
        stage = ("已" if sent else "未") + condition[-2:]
        allowed = scope=="整单" and not sent
        data = {"取消范围": scope, "已出库或发货": sent, "操作前": stage, "原券": "券甲", "对照": "券乙"}
        yield Example(
            f"{stage}、{scope}取消时核对{benefit}", "boundary" if allowed else "negative", setup, data,
            [f"从履约明细核对{stage}。"+("只取消第一条明细，保留第二条。" if scope=="部分" else "一次取消全部明细。")
             +"先核实取消已生效，若不支持该组合，记录受阻原因。",
             f"按{order}编号和原券编号分别回查券包、可用额度、冲销和新发记录。"
             "比对券甲、券乙，检查发了另一张券或只改了页面数量的情况。"],
            raw, "" if allowed else f"不满足「{whole}且{condition}」，本次不退回已使用的{benefit}，不得因取消而恢复抵扣额度。",
            f"「{whole}且{condition}」是否是已用券不返还的例外？若返还，退原券还是补发，如何计算有效期？" if allowed else "",
        )


def _report(raw, scope, role, action, period, report):
    outside = "其他" + scope[1:]
    previous = {"当月":"上月","本月":"上月","当日":"上一日","当天":"上一日","本季度":"上季度",
                "本周":"上周","上月":"当月","上周":"本周"}[period]
    setup = (f"在隔离环境为{scope}和{outside}各准备一名{role}，另准备{scope}普通人员。"
             f"固定业务时区。每个范围分别放入{period}、{previous}可区分的{report}记录，保留行标识。")
    for actor in (scope+role, outside+role, scope+"普通人员"):
        own = actor==scope+role
        yield Example(
            f"{actor}{action}{scope}{period}{report}", "positive" if own else "negative", setup,
            {"操作人":actor, "选择范围":scope, "目标期间":period, "对照期间":previous, "对照范围":outside},
            [f"用{actor}的独立会话选中相同的目标范围与{period}，尝试{action}{report}。保存受理结果与任务标识。",
             "检查任务列表和实际文件，按行标识对照来源。若入口不可见，核实已有任务能否继续下载该范围的数据。"],
            raw, (f"{scope}{role}符合这项角色条件。核对实际取得的{period}{report}文件，不应混入"
                  f"{outside}的记录，也不应混入{previous}的记录。" if own else
                  f"{actor}不符合限定，不得通过本次{action}取得{scope}{period}{report}文件。"),
        )


def _correction(raw, entity, passed, field, manager, returned, edit):
    setup = (f"在隔离环境准备可{edit}{entity}的{manager}和无此角色的普通人员。"
             f"保留两条{entity}，记录{field}原值甲、对照记录和操作时间。每次用新副本。")
    for status, actor, permitted in [(passed+"通过", manager, False), (returned+"退回", manager, True),
                                      (returned+"退回", "普通人员", False)]:
        yield Example(
            f"{status}后{actor}尝试{edit}{field}", "state_transition" if permitted else "negative", setup,
            {"操作人":actor,"状态":status,"原值":"甲","拟改值":"乙"},
            [f"以{actor}打开{entity}保留旧页，另一窗口将同一笔处理为{status}，记下生效时间。",
             f"回旧页尝试把{field}改为乙并保存，再从新会话重开尝试同一操作。按编号核对持久值、变更记录与对照项。"],
            raw, (f"{status}后{manager}可{edit}{field}。成功保存后重开应为乙。" if permitted else
                  f"{status}后{actor}对{field}只读，旧页和新页均不能把原值甲改为乙。"),
        )


def _suspended(raw, policy):
    period, action, original, subject, _, handback = policy.parts
    window = period + "期间"
    setup = (f"在隔离环境准备正常情况下可以继续{action}的账号。{period}前保留两件已{original}、"
             f"符合{handback}条件的{subject}，分别记为甲、乙。另备可供{action}的丙。记下各编号和原始记录。")
    yield Example(
        f"{window}尝试新{action}", "negative", setup, {"期间": period, "目标": "丙", "允许新办": False},
        [f"确认进入{window}，用上述账号选丙发起新{action}，尝试完成提交。记录入口状态和操作时间。",
         f"另开窗口按账号和丙的编号回查{action}记录，核对操作前后的明细。"],
        raw, f"{window}不能发起新{action}。本次操作不能产生丙的新{action}记录。")
    allowed = allows_return(policy)
    outcome = (f"甲可正常{handback}，原单能查到本次{handback}结果，不能因{period}被拒绝。" if allowed
               else f"甲也不得{handback}，原单仍为已{original}且未{handback}，不能记为成功。")
    yield Example(
        f"{window}对已{original}的{subject}办理{handback}", "positive" if allowed else "negative", setup,
        {"期间": period, "目标": "甲", "对照": "乙", "允许" + handback: allowed},
        [f"确认仍在{window}，从{period}前的原单对甲办理{handback}，保留回执或受阻记录，不操作乙。",
         f"在另一窗口按原单编号重查甲、乙的{handback}记录与当前状态，逐笔对照操作时间和原始记录。"],
        raw, outcome + "未操作的乙保持原状。")


def _closed(raw, branch, state, action, paid, work):
    setup = (f"在隔离环境确认{branch}状态可控，营业时预先准备两笔符合退款条件的{paid}订单。"
             "保存编号和资金明细，另一笔不操作。关闭前先验证账号资格。")
    yield Example(
        f"{branch}{state}后尝试{action}", "negative", setup, {"闭店状态":state,"操作":action},
        [f"核实{branch}进入{state}，使用具备正常资格的账号尝试{action}，保留时间和请求标识。",
         "按账号、店铺编号和操作时间回查订单明细与占用记录，和操作前的订单清单比对。"],
        raw, f"{state}时不得{action}，不能因本次操作创建新订单。")
    yield Example(
        f"{branch}{state}后对{paid}订单{work}", "positive", setup, {"闭店状态":state,"原单状态":paid,"操作":work},
        [f"保持{branch}{state}，按编号打开第一笔{paid}订单，通过原单尝试{work}，记录处理依据和标识。",
         "从退款明细回查关联的原订单编号、受理结果和进度，对比未操作的另一笔。"],
        raw, f"{paid}订单仍允许{work}，不得仅因{state}被拦。核对业务受理记录，其他退款条件另查。")


def _appearance(raw, button, change, validation, limit):
    setup = f"准备变更前基线和本版的同一配置、等价账号与可清理的数据。在隔离环境核对{button}。"
    yield Example(
        f"{button}改{change}后复核{validation}","negative",setup,{"对照组":["有效","无效","未填"]},
        [f"在基线版本对三组输入分别触发{validation}，逐次重置并留存校验结果和是否完成后续操作。",
         f"本版用相同条件点击{button}，核对校验触发时机、放行及拦截结果，回查是否真正进入下一步。"],
        raw,f"{validation}与已核实基线一致，原应拦截的输入不可因改动被放行。")
    yield Example(
        f"{limit}在原临界点前后复查","boundary",setup,{"临界值":"读取原规则的实际值 N","次数":["N−1","N","N+1"]},
        [f"从基线配置取得{limit}及计数范围。固定相同时间条件，逐次操作到临界点前、恰到临界点和超过一次。",
         "重置后在本版重做。逐次对比计数、是否拦截和影响的账号范围，未取得基线时先暂停判定。"],
        raw,f"{limit}前后处理与原基线一致，不自行指定次数与时间窗口。")
    yield Example(
        f"核对{button}{change}的验收依据","positive",setup,{"对照":"同主题、同状态"},
        [f"对照基线，记录{button}各状态下改动前后的{change}。","按同一环境对照设计稿，列出差异及缺失的标注。"],
        raw,question=f"{button}应采用什么{change}？普通、悬停和不可用状态分别以哪版设计稿为准？")


def _reject(raw, action, record):
    setup = f"在隔离环境提交两份不同的{record}，记录业务编号、可改字段甲及通知记录。只对第一份作驳回处理。"
    yield Example(
        f"{action}驳回后查通知关联","state_transition",setup,{"处理":"驳回","对照":"未处理"},
        [f"由{action}人员驳回第一份，保存同一记录的事件标识、处理时间和原因。",
         "按业务标识回查通知记录，核对内容指向本次驳回。与未处理的第二份和历史通知分开核对。"],
        raw,f"{action}驳回会发出本次驳回通知，通知必须与本笔处理事件关联，排除历史通知和其他记录。",
        "通知发给谁，通过什么渠道送达？")
    yield Example(
        f"驳回后修改并重开{record}","state_transition",setup,{"修改前":"甲","修改后":"乙"},
        [f"以原经办人打开刚被驳回的{record}，将可改字段从甲改为乙并保存。",
         "按原编号换窗口重开，核对值和归属。排查只开放输入框、未保存或误建新记录的情况。"],
        raw,f"驳回后原{record}仍可修改，保存成功后应回读到乙，原记录不能被关闭到无法修改。")


def _active(raw, actor, item, finish):
    actor=actor.lstrip("个位名")
    setup = f"在隔离环境准备两名{actor}甲、乙，其他条件相同。分别记录历史{item}与当前生效清单，按归属和业务编号核对。"
    yield Example(
        f"{finish}前同一{actor}再次发起{item}","negative",setup,{"归属":"甲","原单":"生效中","重试":1},
        [f"让甲有一条生效中的{item}，记下编号。尚未{finish}时，换窗口以甲再提交一份。",
         "记录结果并重开清单，按甲和业务编号查新增、原单生效状态以及挂起的办理任务。"],
        raw,f"{finish}前不可重新发起，不应新增第二笔有效{item}，原有效记录仍可按编号核对。")
    yield Example(
        f"{finish}后再发起，区分历史和当前","state_transition",setup,{"归属":"甲","原单":"已"+finish},
        [f"完成原单{finish}，从明细确认生效记录已结束。用同一身份重新发起{item}。",
         "分别回查历史编号和新申请的状态。记录其他限制，按当前有效记录去重计数。"],
        raw,f"{finish}后满足重提的这项前提，历史记录不占当前生效名额。甲最多一份有效{item}。")
    yield Example(
        f"甲的生效记录会不会误占乙的名额","positive",setup,{"原单归属":"甲","新提交":"乙"},
        [f"保留甲的一份生效{item}。确认乙没有有效记录，以乙提交同类型申请。",
         "按两人的归属分别核对拒绝原因、申请标识和生效数量，重开甲原单比对。"],
        raw,f"另一{actor}甲的记录不占乙的名额。不能以甲已有生效{item}为由认定乙重复。")
    yield Example(
        f"两窗口竞争最后一个生效名额","idempotency",setup,{"归属":"甲","窗口数":2,"初始生效数":0},
        ["在两个独立窗口均读到甲尚无生效记录，再同时提交两笔申请。分别记录回执。",
         "推动已受理记录至业务终态，按归属回查同一时间段内生效的不同编号，包含短暂重叠。"],
        raw,f"同一{actor}同时最多一条生效中的{item}。只测是否同时生效，不指定哪一笔获准。")


def _charge(raw, event, pay, operator, refund):
    setup = (f"在隔离环境准备两笔可区分的交易，用模拟收款和退款服务。只让第一笔{event}失败，"
             "确保失败事件和原交易可回查，保留另一笔交易的资金明细。")
    yield Example(
        f"{event}失败后独立核对{pay}权限","positive",setup,{"前置结果":"失败","模拟支付":"允许受理"},
        [f"让模拟端返回{event}失败。在其他收款条件满足时，按原业务入口尝试{pay}。",
         "按业务标识核对实际受理结果、支付请求和渠道账本。若未实际出款，区分规则阻拦、未触发和渠道拒绝。"],
        raw,f"{event}失败时允许{pay}，不能仅因这个失败而拦截。没有实际扣账不能直接判错。")
    yield Example(
        f"已{pay}后由{operator}办理{refund}","state_transition",setup,
        {"前置结果":"失败","支付结果":"已扣账","办理人":operator},
        [f"从模拟账本确认失败交易已实际{pay}，保存原交易号和实收金额。未扣账时更换样本。",
         f"用{operator}身份就该笔原交易手工发起{refund}。查办理记录和渠道回执，逐笔比对原款项、退回对象和对照订单。"],
        raw,f"失败且已{pay}的交易由{operator}人工{refund}，退回记录应关联本笔原交易。须回查模拟账本的实际入账结果。",
        "退款金额、办理时限和到账的确认依据是什么？")


def _initial(raw, verb, entity, state):
    obj = entity or "记录"
    yield Example(
        f"{verb}{obj}时核对默认状态","positive",f"在隔离环境准备可{verb}{obj}的演练账号和一条已有{obj}作为对照。",
        {"设置状态":"未手工指定","预期初值":state},
        [f"不手工指定状态，{verb}一条{obj}，记录初次保存结果和业务编号，不启动后续处理。",
         "在另一窗口按编号重开，核对当前状态、首条状态历史以及对照记录。"],
        raw,f"新{obj}首次保存后状态为{state}状态。以首次落库对应的记录为准，不能仅核对控件占位文字。")


def _export(raw, gate, record, action):
    setup = (f"在隔离环境用具备{action}权限的演练账号，建立三份可区分的{record}。"
             f"记录每份{gate}状态和业务编号，清除上一次下载文件。")
    for state in ("待处理", "已驳回", "已通过"):
        allowed = state=="已通过"
        yield Example(
            f"{gate}{state}的{record}能否{action}","positive" if allowed else "negative",setup,
            {"记录类型":record,"环节":gate,"状态":state},
            [f"将本笔{record}置为{gate}{state}，在列表及先前打开的旧详情页尝试{action}，记录受理结果和任务。",
             "混选不同状态再试，下载实际生成的文件或核对打印内容，按业务编号逐行交叉核对。查有无历史文件干扰。"],
            raw, (f"{gate}通过满足这一项前提。其他条件满足且{action}成功时，核对目标{record}及编号，不得混入未通过项。"
                  if allowed else f"{gate}未通过，本笔{record}不能被{action}，混选也不能把它带入结果。"),
        )


def _omit(raw, action, file, field):
    yield Example(
        f"检查{action}{file}的正文和隐藏内容","negative",
        f"使用隔离环境，准备两条可{action}且{field}有不同合成标记的记录。原始值仅在现场核对，禁止使用真实个人信息。",
        {"来源":"两条合成记录","检查区域":["可见数据","隐藏列","隐藏工作表","备注与附加数据"]},
        [f"确认两条源记录的{field}非空，{action}并打开实际文件。先按非敏感标识核实两条目标记录都在，空文件不能算通过。",
         f"查找原{field}的合成标记和可还原形式。按文件格式核查正文、隐藏行列、工作表、备注和其他附带数据。"],
        raw,f"实际文件中不得出现{field}值。放入隐藏列、其他附加区域也算泄露。",
        f"仅保留空的{field}列或部分遮盖是否允许？")


_FACTORIES = {
    "return_benefit": _benefit, "report_scope": _report, "correction": _correction,
    "closed": _closed,
    "appearance": _appearance, "reject_edit": _reject, "active": _active, "failure_charge": _charge,
    "initial": _initial, "state_export": _export, "omit_field": _omit,
}


def control_examples(raw: str):
    if rule := control(raw):
        if rule.kind == "suspended":
            yield from _suspended(raw, rule)
        else:
            yield from _FACTORIES[rule.kind](raw,*rule.parts)
