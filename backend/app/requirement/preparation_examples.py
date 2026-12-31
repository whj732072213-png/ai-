"""评审时的对照样本。先屏蔽文案，再按动作或同一句的条件组合生成设计。

新增一个方向只扩展对应的领域函数。Observation 统一承载观察、数据、问题和自测，
合并、去重及字段长度控制由 preparation.design 负责。
"""
import re
from collections.abc import Iterator

from app.requirement import preparation_checks as prompts
from app.requirement.preparation_checks import (
    Observation, active_parts, compare_payments, display_only, exchange, excluded,
    name_length_limit, price_difference, restricted, retry_blocked, sync_actions,
)


def counterexamples(lines: list[str], *, review_state: bool) -> Iterator[Observation]:
    active = [s for s in lines if not (excluded(s) or display_only(s))]
    parts = active_parts(active)
    positive = [p for p in parts if not restricted(p)]
    yield from _payments(lines, parts, positive)
    yield from _allocation(active, positive)
    yield from _processing(lines, active, review_state)
    yield from _delivery(lines, parts)
    yield from _recovery(active)
    yield from _limits(active)
    yield from _conditions(active, positive)


def _together(parts, subject, action):
    return any(re.search(subject, p) and re.search(action, p) for p in parts)


def _payments(lines, parts, positive):
    if price_difference(lines):
        yield Observation(
            "改签价差 · 同价、略高、略低",
            "如按分计价，用原价 100 元，对照同价、调高 0.01 元和调低 0.01 元。分别核对新票价格、应补金额及实收流水，低价分支独立查有无退款流水。",
            "原价相同的三份隔离订单，替代价格示例为 99.99、100.00、100.01 元。若币种精度不同，改用最小计价单位。",
            "同价是否生成零元支付单？改签为低价时差额如何记账，是否影响后续应收？",
            "对照同价、正差价和负差价，按同一改签单关联应收与实际收退流水。",
        )
        yield Observation(
            "补差已扣，回执迟到后重试改签",
            "暂停模拟支付回执，重开订单并重试，再恢复原回执。按原单、改签单及支付流水逐一核对扣款次数和最终有效票。",
            "保留补差成功但平台暂未收到回执的模拟流水，准备可暂停并恢复的回执。",
            "回执未到时允许重试还是等待？用哪个标识识别已经扣款的改签？",
            "核实原回执迟到不会多扣或多出票。用支付明细对照改签状态。",
        )
    if compare_payments(parts):
        yield Observation(
            "保留相同总价，切换下单身份后核对首款",
            "按原文两类付款条件各建一单。若支持代办，提交前切换身份。重开后对照首款、欠款与付款明细，核对旧身份下的试算有没有被沿用。",
            "两笔等额模拟订单，分别保留全款和分阶段支付的试算结果。",
            "按下单人、订单归属还是实际付款人确定首款？换身份后是否重新计价？",
            "按订单核对应付、首款与欠款，检查缓存的试算结果与实际结算身份一致。",
        )
    if any("尾款" in p and "退款" in p and restricted(p) and re.search("主动|发起|自行|自助", p) for p in parts):
        yield Observation(
            "尾款与定金分别核对，切换发起方",
            "如有定金单，先打开其详情再切到尾款单。用受限身份复查旧入口与提交结果，另以代办作待确认对照，检查实际出款方和笔数。",
            "保留尾款单、付款阶段不同的对照单和不同发起方的测试权限。",
            prompts.BALANCE_SCOPE,
            "按实际发起人、代办身份和付款阶段分别回查申请记录，不用入口是否显示代替判断。",
        )
    if any(prompts.penalty_charge(p) and re.search("超时|逾期|到期", p) for p in positive):
        yield Observation(
            "到期前已完成，计费任务延后执行",
            "用同一到期时间，分别模拟到期前已完成、到期后才完成和一直未完成。延后再重跑任务，逐单比对完成时间、档位、计费明细和扣收次数。",
            "准备可回拨的测试时钟，保留完成事件时间与任务执行时间。",
            prompts.DUE_TIME,
            "重跑到期任务，核对每笔计费使用的完成时间和实际扣收次数。",
        )


def _allocation(active, positive):
    if any(map(prompts.transfer_batch, active)):
        yield Observation(
            "旧单已取消，新单生成前中断",
            "同批只中断其中一笔，再重试整批。按旧单逐个查新单、所属人和有效状态，找出无对应新单、重复生成和归属错位。",
            "用两笔不同归属的旧单，记录新旧标识对应表和每次重试结果。",
            prompts.TRANSFER_RETRY,
            "逐条核对新旧单关系和中断恢复结果，避免只核总数。",
        )
    if _together(positive, "定金|预付|实收|金额|账款|应收|费用|收入", "汇总|分组统计|合计金额"):
        yield Observation(
            "两笔等额实收与同一笔重复上报",
            "在同一分组放入两笔时间相同、金额相同、标识不同的记录，再重放第一笔。按标识重算各组明细，比较漏计和重复计入。",
            "准备等额但标识不同的明细与同标识重复事件，留存各组初始合计。",
            "去重依据是交易标识还是单据标识？同一单据分次收取如何计入？",
            "区分独立等额明细与同一笔重放，核对分组及总计。",
        )
    if _together(positive, "对调|调换|互换", "库存|占用|房型|舱|仓位"):
        yield Observation(
            "两笔占用对调，总量保持相同",
            "用归属不同的两笔记录交换位置。按各自编号回查新旧占用、归属和变更明细，排除总量相同但归属没换或只换一侧。",
            "两笔不同归属、数量相同的占用记录及原位置清单。",
            "对调只完成一侧时应撤回还是继续？何时允许再次操作？",
            "总量相同时单独核对双方的新归属及原占用是否解除。",
        )
    if any(
        re.search("配额|库存池|容量|物理房量|总量", s) and re.search("超配|总和|之和|合计|上限", s)
        and not name_length_limit(s) and not retry_blocked(s) and not re.search("禁止修改|不支持修改|不得修改|只显示|仅展示|不调整", s)
        for s in active
    ):
        yield Observation(
            "两处同时提交，争用最后一份配额",
            "两个窗口先读同一剩余量，各增加一份再同时提交。重开两处配置，核对已分配合计、剩余量和失败窗口的原值。",
            "同一总容量下仅剩一份，两个可独立操作的分项和两个隔离窗口。",
            prompts.QUOTA_WRITE,
            "并发保存后重新计算剩余量，确认合计约束在最终写入时仍有效。",
        )


def _processing(lines, active, review_state):
    if any(re.search("核销|签到|签收|点名", s) and re.search("经办人|操作人|处理人|操作员|签收人", s)
           and not restricted(s) for s in active):
        yield Observation(
            "切换筛选后再操作同名记录",
            "在两个账号中打开同一条记录，第一人操作后切换筛选。第二人从旧页重复提交，按编号核对经办人、时间、次数及同名记录有无误改。",
            "准备同名不同编号的记录，保留两位测试经办人的操作时间。",
            prompts.OPERATOR_HISTORY,
            "切换列表后按编号核对经办人和事件类型，防止同名对象被串改。",
        )
    if review_state or any(
        re.search("审批|审核", s) and re.search("入口|按钮|待审|已驳回", s)
        and not re.search("文案|只改|按钮名|无需审批|无需审核|不调整|不涉及", s)
        for s in lines
    ):
        yield Observation(
            "一个窗口先处理，旧页再提交",
            "分别模拟已通过和已驳回，返回列表并从未刷新的旧页再次操作。回查当前状态、审批次数和新增待办，区分只能查看与仍可办理。",
            "为通过和驳回各准备一份待处理单据，保留操作前打开的旧页。",
            "状态已变化时，旧页提交如何处理？已办结和仍在流转时有何区别，原处理记录是否保留？",
            "同一申请在旧页重提后核对实际审批次数及历史记录。",
        )
    if prompts.releases(active):
        yield Observation(
            "重复通知到达后只查原池是否多释放",
            "保留同类型两个池，订单只占其中一个。模拟同一处理通知重复到达，对比原池释放次数、另一池余量和退款单状态，独立回查实际流水。",
            "准备两组同类型池及单笔占用记录，冻结另一池作为对照。",
            prompts.release_question(lines),
            "按原占用标识回查释放与实际出款，防止重复或错池释放。",
        )


def _delivery(lines, parts):
    sync = sync_actions(parts)
    if any("手动" in s for s in sync) and any(re.search(r"每(?:隔)?(?:1|一)?小时.{0,6}自动同步", s) for s in sync):
        yield Observation(
            "首次手动同步选在非整点",
            "例如在 09:17 手动触发，分别于 10:00 和 10:17 回查模拟接收端。对比事件标识、触发来源及入库次数，周期起点待确认。",
            "设置隔离时钟并保留首次手动、整点及满一小时的接收记录。",
            "每小时按整点执行，还是从首次手动成功后计满一小时？手动失败会启动周期吗？",
            "把整点与满一小时分开回查，记录手动失败或重试后自动任务的起算点。",
        )
    if exchange(lines):
        yield Observation(
            "同一订单另一张票先返回，原回执迟到",
            "同一订单分别兑换甲乙两张票。先仅返回乙票回执，再补发甲票，最后送达迟到的甲票原回执。分别按票核对触发来源、核销时间和次数。",
            "在同一订单准备两张不同标识的测试票，模拟错序、补发和原回执迟到。",
            prompts.TICKET_REPLAY,
            "逐票查核销记录。另一张票成功不能代替本票的完成证据。",
        )


def _recovery(active):
    for line in active:
        if re.search(r"仅(?:支持|限)?线下改签|只(?:支持|能)?线下改签", line):
            yield Observation(
                "对照线下与线上改签入口",
                "同一初态分别从线下和线上尝试。核对线下办理人的记录、线上受限结果及有无额外变更，若有差价另查处理明细。",
                "同价与不同价的可改签测试单，分别保留渠道和经办人。",
                "线下由谁办理？更换渠道后原请求还可以继续吗？",
                "按请求来源核对改签渠道与处理结果，检查受限渠道没有改动原单。",
            )
        if re.search(r"(?:禁止|关闭|不再|不得|不允许|无需|停止|暂停|不能)(?:系统|自动|再次)?重试", line):
            yield Observation(
                "首次请求异常后观察实际请求次数",
                "模拟首次请求超时或失败，跨过原重试周期，逐次查发出时间、触发方和请求次数。单独核对迟到响应有没有再次触发请求。",
                "准备一次可延迟应答的模拟调用，记录原调度周期和请求标识。",
                "已排队的旧任务如何处理？人工重提和系统重试怎样区分？",
                "对照发送记录与模拟接收次数，核对受限条件下的额外请求。",
            )
        if "重试" in line and re.search(r"\d+\s*(?:小时|分钟|秒)", line) and re.search(r"\d+\s*次", line):
            yield Observation(
                "交叉验证重试窗口和剩余次数",
                "分别构造时间未到但次数耗尽、时间已过但仍有次数、两项都满足。回查每次请求的起算时间、实际发送次数和计次记录。",
                "使用测试时钟分别修改剩余时间和已重试次数，初始请求单独留证。",
                "首次请求是否计次？重试失败后是否重新计算窗口？",
                "按同一请求逐次核对时限和计次，检查两个限制是否独立生效。",
            )
        if re.search(r"(?:失败|异常|超时).{0,12}(?:转入|进入|改为|转交)人工", line):
            yield Observation(
                "失败转人工后再送一次相同事件",
                "对比正常完成、第一次失败和重复失败。查人工队列入队次数、任务归属与原状态，核对恢复后剩余待办。",
                "准备成功与失败两类模拟事件，记录同一业务的处理标识。",
                "已转人工后原操作又成功，谁负责撤回待办？",
                "核对入队记录和原事件的对应关系，检查同一失败是否重复分派。",
            )
        if re.search(r"(?:未交|未提供|未提交|未归还)(?:清)?(?:工牌|材料|凭证|证件|身份证明|设备|文件|附件)", line):
            yield Observation(
                "材料未交、补交与登记未生效",
                "同一申请仅切换材料状态。分别在未交、补交后尚未登记、登记完成时尝试原操作，核对提交结果与后续流程记录。",
                "准备同类申请及交接材料的三种登记状态，保留交接时间。",
                "补交以实际收件还是登记确认为准？补齐后是否还需要其他条件？",
                "按申请与交接记录核对阻断原因，补齐后重提不应重复建单。",
            )
        if re.search(r"双人(?:审批|审核|复核)|两人(?:分别|同时)?(?:审批|审核|复核)", line) and not restricted(line):
            yield Observation(
                "一人重复办理与两人分别办理",
                "保持申请不变，对照一人处理、同一人再处理和两人分别处理。查不同审核人数量、最终状态与下游动作发生时间。",
                "两个可区分的测试审核人和两份相同初态的申请。",
                "两人需按顺序处理吗？一人驳回后另一人能否继续？",
                "按审核人标识排除同一人重复计次，核对双人条件与后续动作。",
            )


def _limits(active):
    """只在两个约束都能单独突破时给出算例，避免举出同时超出两项的例子。"""
    for line in active:
        match = re.search(
            r"(?:各自|分别|每(?:项|组|池|区)|单(?:项|组|池|区))(?:均|都)?(?:不能超过|不得超过|不超过|最多|≤|<=)\s*"
            r"(\d{1,6})\s*(间|件|张|次|人|条|个)[，,；;]\s*(?:合计|总计|总量)(?:不能超过|不得超过|不超过|最多|≤|<=)\s*"
            r"(\d{1,6})\s*\2", line,
        )
        if match and not re.search(r"不含|例外|或者|除外|不包括|至少|下限", line):
            part, total = int(match[1]), int(match[3])
            if part + 1 < total < 2 * part:
                yield Observation(
                    "分别突破分项和合计上限",
                    f"其余分项置零。按{match[2]}计，{part} + {total-part} 恰好满额，{part} + {total-part+1} 仅合计超限，"
                    f"{part+1} + {total-part-2} 仅首项超限。逐组回读保存结果与剩余量。",
                    "保留两个可以独立编辑的分项和原始合计，记录每组提交前的值。",
                    "一项超限时其他分项能否保存？被拒后如何恢复未提交值？",
                    "分别检查单项和总量，核对保存失败后原配置是否完好。",
                )


def _conditions(active, positive):
    for part in positive:
        match = re.search(r"(?:需(?:要)?|必须|应当|要求)(?:填写|填入|提供|录入)([\u4e00-\u9fa5A-Za-z]{2,15})$", part)
        if match and not re.search("无需|不需要|非必填|选填|是否|提示", part):
            field = match[1]
            yield Observation(
                f"「{field}」未填、填写后清空、正常填写",
                f"其余字段固定。对照从未填过、填过再清空和填写有效值三种情况，提交后重开核对「{field}」、提示与实际记录数。",
                f"使用相同初态的三份记录，只改「{field}」，保留提交前的值。",
                f"「{field}」仅有空格或历史记录缺值时如何处理？保存草稿与提交要求相同吗？",
                f"分别核对未填和清空后的「{field}」，回查有无复用旧值。",
            )
    for s in active:
        both = re.search(r"(?:仅当|只有|仅在|当)([^，,。；;且]{2,25})且([^，,。；;且]{2,25}?)时[，,]?\s*(?:才|方|须|可|则|允许)", s)
        if not both:
            both = re.search(r"(?:必须|须|需)处于([^，,。；;且]{2,22})且([^，,。；;且]{2,22}?)状态", s)
        if both and not re.search(r"[或◇]|以及", both[0]):
            first, second = both.groups()
            yield Observation(
                f"同时满足与只缺一个前提 · {first} / {second}",
                f"固定同一对象。分别构造两项都满足、只缺「{first}」、只缺「{second}」及两项都不满足，逐次回查操作记录与最终状态。",
                f"为「{first}」和「{second}」各保留成立与不成立两种状态的证据。",
                "哪一刻重新校验两项前提？打开页面后其中一项失效时如何处理？",
                "用四组组合验证两个条件，检查提交前发生状态变化时的实际写入。",
            )


def retained_inventory(line: str) -> bool:
    return bool(re.search(
        r"未分配[^，；,;]{0,12}房量[^不无禁，；,;]{0,5}默认(?:保留在|归属|留在|归还给)船方", line
    ))


def sale_toggle(raw: str, line: str) -> bool:
    return ("开放销售" in raw and "开关" in line and "房型" in line and "配额" in line
            and "实时生效" in line and re.search("修改|调整", line)
            and not re.search("仅查|只读|禁止|不允许|不支持|不再|无需|暂不", line))


def scope_examples(original: list[str], lines: list[str]) -> Iterator[Observation]:
    """同名对象、上下文切换及保存后的下游可见性。取决于原句是否明确这些联动。"""
    for raw, line in zip(original, lines):
        if excluded(line) or re.search("无需|不允许|不支持|不再|暂不", line):
            continue
        if retained_inventory(line):
            yield Observation(
                "从船方回查未分配进池的房量",
                "让同一房型留一间未分配，重开后独立合计各池间数，再从船方核对剩余房量。减少一个池的配额后复查，另查其他房型。",
                "在演练环境保留同一房型的物理房量、各池与船方初值，另取一个未改房型作对照。",
                "船方保留量在哪个页面核实？修改配额后何时可见？",
                "按房型复算物理房量减去各池合计，分别核对船方余量与其他房型。",
            )
        if sale_toggle(raw, line):
            yield Observation(
                "分别修改房型配额和开放销售开关",
                "先保持配额不变，只切换开放销售。保存后立即重开核对实时生效结果，再仅改配额，确认开关及其他房型不受影响。",
                "准备同一航次的两个房型和各池初值，记录开关状态与可售量。",
                "已打开的销售页如何同步开关变化？已占用的房量如何处理？",
                "分别保存开关与配额，回查当前房型、其他房型及即时可售状态。",
            )
        if ("航线" in line and "生效时间" in line and "不得重叠" in line
                and "开航日期" in line and re.search("命中|匹配", line)):
            yield Observation(
                "同一航线的方案日期相交、相邻和错开",
                "保留同一航线的两个方案，分别设置相隔一天、交界同一天和重叠一天。核对保存限制与原值，再按不同开航日期生成演练航次，复查命中方案及其他航线。",
                "同一航线两个不同行程方案，保留相邻日期和另一航线相同区间的对照。",
                "生效首尾日期是否包含当天？未命中任何方案时能否生成航次？",
                "对照同一航线区间重叠时的保存结果、边界日命中的方案和其他航线的独立性。",
            )
        if ("船舶" in line and "全部船舶" in raw and "船舱名称" in raw and "必填" in line
                and re.search("自动带出|自动带入", line) and re.search("手动必选|手选|手动选择", line)):
            yield Observation(
                "单船与全部船舶切换，检查默认值和必填项",
                "选定甲船时打开新增弹窗，核对自动带出甲船。切到全部船舶再打开，检查没有沿用甲船，未手选时保存应受阻。手选乙船后将船舱名称留空再试，补全后保存并核对实际归属。",
                "准备两艘不同编号的演练船和全部船舶视图，保留各自船舱清单。",
                "弹窗打开后切船或取消重开时，哪些字段清空、哪些重新带出？",
                "对照单船与全部船舶的默认值、手选限制和名称必填，按船舶回查新增记录。",
            )
        if ("航段" in line and "航次" in line and "票价" in line and "快照" in line and "模板" in line
                and "不受" in line and "保存" in line):
            yield Observation(
                "只调一个航段的票价，再改同一模板",
                "记录同一航次两个航段的票价，只修改其中一个并保存。先核实另一个航段和其他航次没变，再修改模板并重开，按票种核对原航次价格快照未被模板覆盖。",
                "同模板下两个演练航次，每个航次准备两段不同票价，保留模板与各航段快照。",
                "重新套用模板或新增航段时，哪部分仍沿用已保存的票价？",
                "按航次、航段和票种逐项比对价格快照，模板修改后再查一次。",
            )
        if ("航次" in line and "仅" in line and re.search("选中|选定|所选", line)
                and "分销端" in line and "代客下单" in line and "余房" in line and "报价" in line):
            yield Observation(
                "只改选中航次，分别核对两个下单入口",
                "只保存甲航次的配额变动，在分销端及代客下单分别重查甲、乙的余房与报价。还原后只改报价再试，核对即时可见的值，检查其他航次不受影响。",
                "同一房型两个航次，设成不同的余房和报价。分别在分销与代客入口保留修改前的读数。",
                "两个入口已有打开的页面是否需要刷新？即时生效从哪个事件起算？",
                "分别修改配额和报价，双入口对照所选航次和未改航次保存前后的值。",
            )


def approval_amount(raw: str, line: str) -> bool:
    return bool("必填" in line and re.search(r"必填的?\s*[「“‘\"『]?(?:最终)?(?:核准|审批|审核)?退款(?:金额|额)", raw)
            and re.search(r"自动(?:计算|核算|试算)", line)
            and re.search(r"申请(?:金额|额).{0,8}(?:差异|差额)", line))


def refund_review(original: list[str], lines: list[str]) -> Iterator[Observation]:
    """引号内允许出现表单字段和按钮，触发操作与限制必须来自引号外。"""
    for raw, line in zip(original, lines):
        if excluded(line) or re.search("字段名|仅展示|只展示|仅显示|只显示|暂不|不支持|不允许|禁止", line):
            continue
        if ("整单" in line and "部分" in line and "豁免" in line and "人工调整" in line
                and "核准退款" in line and "扣费" in line and "自动" in line):
            yield Observation(
                "整单和部分退款分别复算，再核对豁免权限",
                "各取一张整单、部分退款的演练单，按已确认的计费规则复算扣费和应退金额。仅在已确认允许豁免的场景人工调整，重开核对调整前后金额与未退项。条件未定时只记录问题。",
                "准备模拟计费明细、已确认的豁免范围、两类申请和未退项快照。",
                "允许豁免的场景和调整上限是什么？扣费与核准金额由谁确认？",
                "逐笔复算整单和部分退款的扣费与应退，核对豁免条件、人工调整和未退项。",
            )
        if approval_amount(raw, line):
            yield Observation(
                "核准金额留空、与申请额相同、与申请额不同",
                "先留空核准金额，检查是否阻止提交且未写入审核结果。再用与申请额相同和不同的两笔核准金额，独立复算差额，核对系统自动计算与差异提示。切回相同值检查旧提示是否残留。",
                "准备相同申请额的两张模拟退款单，分别让核准金额等于、低于申请额，记录扣费依据和金额精度。",
                "核准金额能否高于申请额？扣费调整后的精度、舍入和差异提示如何处理？",
                "核准金额留空应阻止提交。独立复算核准金额与申请额的差异，检查相等、不同和改回相等时的提示。",
            )
        if (re.search("点击|选择|执行", line) and re.search("审核|审批|结论|处理", line)
                and re.search(r"驳回.{0,4}退款|拒绝.{0,4}退款", raw) and re.search(r"(?:同意|通过).{0,4}退款", raw)):
            yield Observation(
                "分开核对驳回和同意退款的结果",
                "在隔离账本中对两份同条件申请分别操作。驳回后核对拒绝状态、无出款及无待执行退款，同意后核对核准金额、退款记录与实际出款，区分审核通过和到账。重复送达同一结果，检查是否重复出款。",
                "同意和驳回各用一份待审核申请，保存原支付与隔离账本快照，用模拟回执对账。",
                "审核通过何时触发出款？驳回后能否重提，回执未到时以哪个记录为准？",
                "驳回后查无出款。同意后的实际出款与核准金额逐笔核对，检查回执重放未重复出款。",
            )


def read_refunds(views: list[str]) -> Observation:
    scope = "航次" if any("航次" in part for part in views) else "数据范围"
    action = "导出" if any(re.search(r"导出|下载", part) for part in views) else "查询"
    return Observation(
        f"按{scope}{action}退款记录，切换后复查",
        f"分别{action}有记录和空结果的{scope}，与原清单逐项比较，检查跨{scope}串数据和切换后残留。核对受限角色是否出现办理入口，确认{action}没有额外写入或账务变化。",
        f"两组不同{scope}的脱敏退款记录和一组空结果。记录原始条数、归属与操作前状态。",
        f"谁能{action}哪些{scope}？切换条件或账号后如何处理原结果和已打开的详情？",
        f"按{scope}对照{action}结果和原清单，核对空结果、办理入口和额外写入。",
    )


def forms(original: list[str], lines: list[str]) -> Iterator[Observation]:
    """表单字段和操作名常被引号包围。只在正文确有操作时读取对应状态名。"""
    lines_raw = [(raw, line) for raw, line in zip(original, lines) if not excluded(line)]
    usable = [line for _, line in lines_raw]
    if any("草稿" in raw and re.search("状态|保存", line) for raw, line in lines_raw) and any(
        "发布" in raw and re.search("二次确认|再次确认", line) and not restricted(line) for raw, line in lines_raw
    ):
        yield Observation(
            "草稿预览、取消发布与确认发布",
            "从草稿预览后先取消二次确认，重新打开核对状态并用外部视角查可见性。再确认发布，对比同一条内容和首次可见时间。若可下架，再查列表与原链接。",
            "同一草稿保留编辑端、预览页和无编辑权限的外部查看页。",
            "预览链接能否分享？取消、发布和下架后，外部列表与原链接何时更新？",
            "在二次确认前、取消后和确认后各查一次外部可见状态，记录缓存刷新时间。",
        )
    for line in usable:
        if re.search("日期|查询范围", line) and "个月" in line and "点击" in line:
            yield Observation(
                "月末起算，逐日选中与未选日期对照",
                "从月末和普通工作日分别查询。比较跨月同日、月底无同日和再多一天时的结果。只点击两个不相邻日期，再取消一个，重开核对选中与未选日期下的关联项。",
                "准备跨二月的日期范围和相邻日期各自不同的可选项。",
                "月份按自然月还是固定天数计算？末月没有同一天时取哪一天？结束日是否计入？",
                "回读每个日期实际保存的关联项，核对取消选中是否仍提交旧选择。",
            )
        if "靠前" in line and "置顶" in line and any("结束日期" in x and "留空" in x for x in usable):
            yield Observation(
                "同值排序、置顶与结束日期留空",
                "先给两条记录相同排序号，另设一条排序号更大的置顶记录。切换置顶后刷新并翻页。分别留空和填写结束日期，跨过该时间后复查三条记录的顺序与可见性。",
                "三条内容不同的样本，两条同值，一条置顶。准备可调整的测试时钟。",
                "同值按什么顺序展示？置顶与排序号谁优先？填写结束日期后再清空是否恢复长期展示？",
                "对照排序号、置顶开关和实际展示期，核对同值翻页无重复遗漏。",
            )
        if re.search("带入|带出|回填", line) and "余额" in line and re.search("授信|价格|费率", line) and not restricted(line):
            yield Observation(
                "切换归属，重新试算价格与可用余额",
                "选择甲后换成乙，再切回甲。比较每次带入的价格、授信与余额及最终单据归属。另设余额不足的对照，只在隔离账本回查预占与释放。",
                "两位客户使用不同价格方案、授信及余额，记录试算前的账户快照。",
                "价格与授信分别在哪个时点锁定？切换客户后此前的试算和预占如何处理？",
                "将最终归属、试算明细与实际占用逐笔核对，检查没有沿用前一客户的数据。",
            )
        if "导出" in line and re.search("同步|更新|最新", line) and not sync_actions(active_parts([line])) and not restricted(line):
            yield Observation(
                "保留旧文件再导出，对照修改行和未修改行",
                "在同一筛选范围先导出旧文件，只修正一行并保存，再导出。按编号比较新旧文件、列表与未改行。若有待补全计数，再保存同一行检查是否多减。",
                "准备已补全、待补全与不在筛选范围内的脱敏记录，保留修改前计数和旧文件。",
                "导出取当前页还是全部筛选结果？保存后何时能拿到新内容，重复保存是否重复计数？",
                "用导出文件逐行比对列表，核实更新范围、重复保存后的计数和同名对象归属。",
            )
        if re.search("单[个张项件]|部分|单独", line) and re.search("退订|退票|取消", line) and "释放" in line and not restricted(line):
            yield Observation(
                "部分退订，只回查该项的库存归属",
                "在同单多项中仅退其中一项。逐项核对申请、审核结果和原库存占用。再送达相同结果，查未退项的有效性、可用量与释放次数。",
                "同一订单下至少两项，分别保留资源标识和原归属，另留一笔其他订单作对照。",
                "单项从何时释放？部分成功后再撤销、重复申请或整单取消，未退项和库存怎样处理？",
                "核对每项释放前后的占用和归属。重复送达同一结果后按资源标识复查，不能只看总库存。",
            )
        if "清点" in line and re.search("完毕|完成|全部", line) and sync_actions(active_parts([line])):
            yield Observation(
                "清点还差最后一人、全部完成与重复确认",
                "仅留最后一人未清点，尝试确认并查有无实际发送。补齐后连续确认两次，按同批标识分别对照接收端状态与签收记录，检查缺项和重复。",
                "同一批准备未完成和已完成的逐人清单，并保留模拟接收记录。",
                "人员临时变更如何重新计数？状态与签收记录只有一项到达时可否重发？",
                "确认前复查剩余人数，确认后按同一批次分开核对状态和签收记录。",
            )


def recheck(line):
    """让按原句核对的场景补上与主路径不同的回查，避免仅重复原文。"""
    if excluded(line) or re.search("仅展示|只显示", line):
        return ""
    if "对外" in line and "不可见" in line and re.search("保存|状态",line):
        return "保存后退出编辑，重新进入核对当前状态。退出原账号再按内容标题搜索，检查外部能否直接打开。"
    if "二次确认" in line and "对外展示" in line:
        return "记录确认前的内容版本。一个窗口预览时在另一个窗口修改，再从预览窗口确认，核对最终展示的是哪一版。"
    if "已发布" in line and "撤回" in line:
        return "撤回后刷新已打开的外部页面，再从列表尝试编辑。核对外部缓存和内部记录是否同步更新。"
    if "须处于" in line and "且" in line and "状态" in line:
        return "打开编辑页后在另一窗口使其中一项失效，再回到原页保存。核对受限提示、实际写入与仍满足条件的对照记录。"
    if "释放" in line and "退订" in line and "审核" in line:
        return "同单两项分别通过和驳回，保留审核前的占用编号。按每次审批时间逐项回查释放量，确认驳回项和同行人的占用变化。"
    if "带入" in line and "余额" in line:
        return "试算后在另一窗口变更可用余额，再提交原页面。对照最终采用的价格、资金来源和预占时间。仅使用模拟账户。"
    if re.search("超配|配额|库存池", line) and retry_blocked(line):
        return "记录超配时的分项值、提示和保存结果。按原文核实操作限制，重开核对原值和其他对象。"
    if retained_inventory(line):
        return "把一个池的配额调回初值，分别核对本房型已分配合计、船方未分配余量以及其他房型的原值。"
    if "房型" in line and re.search("物理房量|物理容量", line) and re.search("之和|合计|总和", line):
        return "记录超配时各池提交前后的值。只调低最后一项再保存，重开核对合计、物理容量和未操作的其他房型。"
    if "超配" in line and re.search("调减|重试|重新", line):
        return "记录超配时的分项值和保存结果，仅调低超出的分项后重新保存。重开核对合计、物理容量、原分项和提示是否随结果更新。"
    if re.search("审批|审核", line) and re.search("入口|按钮", line):
        return "在列表与详情分别检查可办理和只读状态的界面入口。切换筛选顺序，核对按钮跟随单据状态，避免按行号复用。"
    if display_only(line):
        return ""
    if re.search(r"(?:不再|关闭|停止|禁止|暂停|取消|不)(?:由系统)?自动核销", line):
        return "固定同一笔触发事件，分别查系统触发次数和人工办理记录。核对停用自动处理后有无旧任务继续触发。"
    if "退款失败" in line and "重试" in line:
        return "区分支付失败、退款失败和处理中。仅在原文允许的条件下人工重试，分别回查原支付和退款流水，检查是否重复出款。"
    if price_difference([line]):
        return "使用隔离订单，在补差确认前退出再重开。按原订单查原票有效状态、未完成的改签和支付记录，核对退出后能否继续。"
    if exchange([line]):
        return "仅兑换同批中的一张票，另一张保持未兑换。核对系统触发记录指向已兑换的票，未兑换票不能因同批处理被算作已完成。"
    if compare_payments(active_parts([line])):
        return "针对全款与分段付款，分别保留一次未完成的支付。重新打开待付订单，查看剩余应付、首笔到账和补付入口。"
    if re.search("尾款", line) and restricted(line) and "退款" in line:
        return "用受限身份从订单详情和历史记录尝试同一尾款操作。核对被限制的申请有无创建、排队或实际出款，不能仅看页面按钮。"
    if "违约金" in line and re.search("阶梯|分档", line):
        return "取得两档的分界后，固定相同基数，在交界前、交界时和交界后分别复算违约金。等值归属未确认前记录两种候选金额。"
    if re.search("批量|批转", line) and re.search("换单|转换订单|新订单", line) and not restricted(line):
        return "同一批次只选中部分订单。对照选中项的新旧单对应关系、取消时间和归属，另查未选单及不在适用范围内的订单。"
    if re.search("汇总|分组统计", line) and re.search("定金|金额|实收|预付", line):
        return "只撤销其中一组的一笔收款，分开回查该组明细、其他组和总额。对尚未确认是否扣减的项目，记录两种计算结果。"
    if re.search("库存|占用", line) and re.search("改房型|换房|对调|调拨", line) and not restricted(line):
        if re.search(r"(?:换房|改房型|对调)(?:已完成|成功后)|已(?:经)?完成(?:换房|改房型|对调)", line):
            return "用已完成变更的订单，按占用编号对照原位置、现位置与变更明细，保留变更后的有效占用作为下一步的基线。"
        return "目标位置已满时再次发起变更。按原占用编号回查原位置是否提前释放、目标位置是否多占及失败记录能否追溯。"
    if re.search(r"(?:填|为|输入)\s*0(?![\d.])", line) and "小数" in line:
        return "同批先填非零值，再将其中一条改为 0。重开并重新计算，核对零值记录、未修改记录与合计，排查空值回填或沿用旧价。"
    if re.search("审批通过|审核通过", line) and "释放" in line and "库存" in line and not restricted(line):
        return "同一初态分别保留待处理、通过与驳回记录。查每笔实际执行时间、库存变动与执行单状态，核实有无提前释放。"
    if re.search("签到|核销|签收", line) and re.search("经办人|操作人|签收人", line):
        return "用同一编号在操作前后切换待处理、已处理和全部列表，核对所属列表、处理时间与经办人是否一致。"
    if sync_actions(active_parts([line])) and "手动" in line and "自动" in line:
        return "手动后只更改一条来源数据。对照下一轮模拟接收记录的新旧值、未变化记录和到达顺序，检查旧消息晚到是否回写。"
    return ""
