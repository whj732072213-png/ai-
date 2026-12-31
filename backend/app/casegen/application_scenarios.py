"""按原文保留提交者、审批者和准入条件。通过某一前置门槛不承诺后续操作一定成功。"""
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal
import re

from app.requirement.source_scope import scoped_lines

from app.casegen.scenario import Example
from app.casegen.boundary_scenarios import comparison_samples
from app.requirement.application_claims import application, number, paired_amount


def _sample(field: str, i: int):
    if field.endswith("日期"):
        return (date(2026, 6, 8) + timedelta(days=i)).isoformat()
    if field.endswith(("编号", "工号", "货号", "单号")):
        return f"QA-{i:03d}"
    if field.endswith(("数量", "件数", "人数")):
        return 2
    return f"演练{field}甲"


def _form(raw, actor, record, fields, reviewer, verb):
    setup = f"在隔离环境准备{actor}甲与该记录对应的{reviewer}。保存提交前的清单和一条未操作的同类对照。"
    names = fields.split("、")
    # 仅处理由字段名生成的测试数据。不要制造姓名等键值对，也不修改用户提供的文本。
    local = [key for key in names if key.endswith((
        "姓名", "手机号", "身份证", "身份证号", "电话", "电话号码", "证件号", "银行卡号",
        "订单号", "票号", "验证码", "密码", "令牌", "密钥", "口令",
    ))]
    values = {key: _sample(key, i) for i, key in enumerate(names, 1) if key not in local}
    data = {"身份": actor, "填写": values}
    if local:
        data = {"身份": actor, "填写": names, "现场合成": local, "演练值": values}
        setup += "在隔离环境现场合成" + "、".join(local) + "，不使用真人信息，不在准备单留值。"
    yield Example(
        f"{record}提交字段逐项回查", "positive", setup + "按实际类型替换不适用的演练值。",
        data,
        [f"以{actor}甲身份新建{record}，逐项填写{fields}，保存输入副本后提交，记录业务编号。",
         f"换窗口按编号重开{record}，逐项比对输入和读回的内容，另查对照记录。"],
        raw,f"同一{record}应能填写并提交{fields}。记录读回差异，未声明的格式和校验策略单独核实。",
    )
    yield Example(
        f"{record}提交后的{reviewer}{verb}", "state_transition",setup,
        {"提交人":actor, "处理人":reviewer,"业务对象":record},
        [f"用已填好{fields}的{record}，以{actor}身份提交，保留回执时间和申请编号。",
         f"换到{reviewer}的演练账号，从待办或审批明细查询同一申请，完成一次{verb}，回查处理人和时间。"],
        raw,f"{record}提交后由{reviewer}{verb}。核实提交在先、{verb}在后，处理记录属于本次申请。",
    )


def _gate(raw, gate, action):
    setup = f"在隔离环境固定{action}的其他条件。准备同一类型的三条独立样本，记录{gate}节点状态和业务标识。"
    for status in ("待处理","已驳回","已通过"):
        allowed = status == "已通过"
        yield Example(
            f"{gate}{status}时尝试{action}", "positive" if allowed else "negative",setup,
            {"环节":gate, "环节状态":status, "操作":action},
            [f"把本条样本的{gate}设为{status}，从流程明细核对状态。保持其他条件不变，尝试{action}。",
             f"从业务清单按标识独立回查操作是否生效，对比{gate}完成时间和实际操作时间。"],
            raw, (f"{gate}通过后符合这项必要条件。记录{action}的实际结果，其他限制另行核对。"
                  if allowed else f"{gate}未通过，不能完成{action}。确认有效清单没有因这次操作发生相应变化。"),
        )


def _stop(raw, gate, action):
    setup = f"建立两条处于{gate}环节的演练申请，保留流程和关联对象初值。仅操作其中一条。"
    start = f"在隔离环境将第一条申请的{gate}结果设为驳回，保存回执、处理时间和编号。"
    yield Example(
        f"{gate}驳回后的流程终止", "state_transition",setup,{"动作":"驳回","核对":"流程实例"},
        [start,"换窗口按编号重开，核对流程状态、后续节点与待办，和另一条未处理申请对照。"],
        raw,f"{gate}驳回后，该申请的流程结束。核对是否仍有能推进同一实例的待办。",
    )
    yield Example(
        f"{gate}驳回后检查是否仍会{action}", "negative",setup,{"动作":"驳回","核对":action},
        [start,f"从{action}对应的业务清单按来源申请号回查，核对驳回前后新增和变更的记录。"],
        raw,f"该申请驳回后不{action}。核实查到的记录与本次操作的关联，排除既有数据。",
    )


def _inactive(raw, gate, record):
    for status in ("待处理","已驳回"):
        set_state = (f"让{gate}任务进入审批人的待办，保持未处理，记录待办编号。"
                     if status=="待处理" else f"让审批人驳回本次{gate}申请，保留驳回回执。")
        yield Example(
            f"{record}在{gate}{status}时的效力", "negative",
            f"准备一条已到{gate}环节的{record}，其他前置条件有效。保留申请编号及当前生效清单。",
            {"对象":record,"环节":gate,"状态":status},
            [set_state + "在审批明细中独立确认尚未通过。",
             f"在预计业务生效时间后，按{record}编号查询有效清单及受影响明细，和申请前比较。"],
            raw,f"{gate}{status}，该{record}不生效。不得仅凭申请已保存判为生效。",
        )


def _one(raw, subject, item):
    actor = subject.lstrip("个名位") or subject
    setup = f"准备同一{actor}的两个独立窗口和另一个{actor}作对照，确认有效{item}初始数量为 0。每项使用新样本。"
    yield Example(
        f"同一{actor}重复提交有效{item}", "idempotency",setup,
        {"对象":actor,"提交次数":2, "有效记录初值":0},
        [f"为同一{actor}先提交一份有效{item}，查到后不撤回，再从第二个窗口提交同样的{item}。",
         f"保存两次回执，从有效清单和历史记录分别回查{item}的数量与归属。"],
        raw,f"第二次重复提交应被拒绝，同一{actor}仍只有一份有效{item}。核实第一次的有效记录仍对应原申请。",
    )
    yield Example(
        f"同一{actor}两窗口同时提交{item}", "idempotency",setup,{"对象":actor, "窗口数":2},
        [f"两个窗口均读取同一{actor}尚无有效{item}的状态，再同时提交两次，分别保留标识、时间和结果。",
         "两次处理完成后按归属者独立查询，按申请标识去重，核对有效记录数量及拒绝记录。"],
        raw,f"同一{actor}最多一份有效{item}，重复提交应被拒绝。记录两次都失败的具体原因，不指定哪个窗口先成功。",
    )


    yield Example(
        f"另一{actor}的首次{item}不占用原名额", "positive", setup,
        {"首次提交":"甲","对照提交":"乙","两人各有有效记录上限":1},
        [f"甲有一份有效{item}后，保持该记录不动。换到乙的独立账号，确认乙没有有效记录，再提交乙自己的{item}。",
         "按归属标识分别回读两人的有效记录及拒绝原因，核对甲的原记录、乙的受理结果和实际计数。"],
        raw, f"另一{actor}乙的首次提交不能因甲的既有{item}被判重复，甲、乙各自最多一份有效{item}。",
    )


def _lead(raw, subject, amount, action):
    count = int(number(amount))
    start = date(2026, 7, 23)
    for delta in (count, count-1):
        submit = start-timedelta(days=delta)
        yield Example(
            f"{subject}提前 {delta} 天{action}", "boundary",
            "先固定业务时区与工作日历，使用可控时钟和两份独立记录。以下按日历日期差演练，执行前核对业务日口径。",
            {"开始日":start.isoformat(),"提交日":submit.isoformat(),"提前日数":delta},
            [f"设{subject}开始日为 {start}，在 {submit} 同一时刻{action}，记录提交回执。",
             f"从申请详情独立回查提交日与开始日，计算日期差并核对提前 {count} 天的要求，查看后续状态。"],
            raw, f"{subject}按提前 {count} 天办理，在已核对的日历口径下满足本项提前量。" if delta==count else "",
            "" if delta==count else f"提前不足 {count} 天时如何处理？按自然日、工作日还是整段时长计算，是否有例外？",
        )


def _calendar(raw, subject, minimum):
    low = Decimal("0.5") if minimum in ("半","0.5") else Decimal(1)
    setup = "在隔离日历准备连续两个休息日，确认没有调班和既有申请。按整日演练，另取相同业务的工作日对照。"
    yield Example(
        f"{subject}自然日跨周末计数", "boundary",setup,
        {"起日":"2026-07-11","末日":"2026-07-12","完整自然日":2},
        [f"{subject}选择周末的两个完整自然日，即 2026-07-11 周六和 2026-07-12 周日，核对起止时刻后提交试算。",
         "从日历逐日列出覆盖日期，再回查试算天数。用连续两个完整工作日对照。"],
        raw,f"两整日按 2 个自然日计算，不能只因是周末剔除。另核对{subject}起止时刻。",
    )
    for value in (low/2,low):
        yield Example(
            f"{subject}时长 {value} 天与最小单位", "boundary",
            "准备同一工作日的独立样本，固定排班和剩余额度，隔离其他校验条件。",{"时长":str(value), "最小单位":str(low)},
            [f"在同一工作日尝试提交 {value} 天的{subject}记录，核对输入控件和提交回执。",
             f"从独立清单回查实际计入的天数，比对最小单位 {low} 天和原始输入。"],
            raw,(f"{value} 天小于最小单位，不能按该值直接计入。另行记录实际处理方式。"
                 if value<low else f"{value} 天恰为最小单位，满足该项粒度要求。"),
        )


def _calendar_sample(subject, value):
    """用受控日历造一个可以独立复算的日期范围。不从缺失的业务口径推断公司日历。"""
    if not Decimal("0.5") <= value <= 14 or value % Decimal("0.5"):
        return {}, []
    first = date(2026, 7, 10)
    portions = ["1"] * int(value)
    if value % 1:
        portions.append("0.5")
    last = first + timedelta(days=len(portions) - 1)
    finish = "末日选上半天，之前均为整日" if value % 1 else "全部选整日"
    summary = " + ".join(portions)
    return (
        {"起日": str(first), "末日": str(last), "逐日天数": portions},
        [f"使用无调班的隔离日历，设周末为休息日。{subject}从 {first} 周五到 {last}，{finish}。"
         f"逐日复算 {summary} = {value} 天，保存试算结果，按已核对的提前量提交。"],
    )


def _review(raw, field, op, literal, unit, reviewer, action, *, exempt=False, half_day=False):
    bound = number(literal)
    setup = f"固定{field}的适用范围和流程版本，准备可由{reviewer}处理的独立样本。用业务允许的精度设置演练值。"
    samples = list(comparison_samples(op, bound, unit, step=Decimal("0.5") if half_day else None))
    if half_day:
        setup += f"同一章节明确{field}以半天为最小单位。按半天选取紧邻两侧的有效样本，固定自然日历。"
    if not any(hit for _, _, hit in samples):
        # 仅负值命中的规则没有可确认的非负样本，不能用两条未命中的对照代表已覆盖。
        return
    for value, label, applies in samples:
        outcome = f"没有命中本条触发条件。记录是否仍有{reviewer}{action}，其他审批依据另查。"
        if applies:
            outcome = (f"符合免审条件，无需{reviewer}{action}。不能把该节点设为继续流转的必要步骤。" if exempt else
                       f"符合本条条件，应由{reviewer}{action}。核对同一笔记录的处理节点和人员。")
        interval, steps = _calendar_sample(field, value) if half_day else ({}, [])
        if interval:
            steps.append(f"用该申请编号查审批规则实际使用的天数，对照试算和手算的 {value} 天，检查是否误扣休息日。")
            outcome += f"本条按 {value} 个自然日比较，审批取值应与试算一致。"
        else:
            steps.append(f"将{field}设为 {value} {unit}（{label}），提交并记录业务编号和实际参与比较的数值。")
        steps.append(f"按编号重开审批明细，逐项核对{reviewer}的{action}节点、适用依据与流转状态。" +
                     ("先不处理该节点，核对继续流转的实际限制。" if exempt and applies else ""))
        yield Example(
            f"{field} {value} {unit} · {label}时的{reviewer}{action}", "boundary", setup,
            {"输入": str(value), "比较": op, "适用此条件": applies, "单位": unit, "阈值": str(bound),
             "处理人": reviewer, **interval},
            steps, raw, outcome,
        )


_FACTORIES = {"form":_form, "gate":_gate, "stop":_stop, "inactive":_inactive, "one":_one,
              "lead":_lead, "calendar":_calendar, "review":_review}


def application_examples(raw: str) -> Iterator[Example]:
    if not (claim := application(raw)):
        return
    if claim.kind == "exempt":
        yield from _review(raw, *claim.parts, exempt=True)
    else:
        yield from _FACTORIES[claim.kind](raw, *claim.parts)


def _chapter(raw, source):
    if not source or source.count(raw) != 1 or "最小" not in source:
        return
    anchor = source.index(raw)
    start, end = 0, len(source)
    for heading in re.finditer(r"(?m)^[ \t]*#{1,6}[ \t]+[^\n]+$", source):
        if heading.start() > anchor:
            end = heading.start()
            break
        start = heading.end()
    for kind, line, position in scoped_lines(source):
        if start <= position < end:
            for sentence in line.split("。"):
                if sentence.strip():
                    yield kind, sentence.strip()


def _uses_half_day(raw, source, subject):
    """只有当前章节唯一、同对象的原文能改变用例精度。"""
    active = False
    found = []
    for kind, sentence in _chapter(raw, source):
        if raw == sentence:
            active = kind in (None, "rules")
        if ("工作日" in sentence and subject in sentence
                or re.search(r"周末|节假日|调班|休息日|除外|例外", sentence)):
            return False
        if subject not in sentence or "最小" not in sentence:
            continue
        cal = application(sentence)
        if (kind not in (None, "rules") or not cal or cal.kind != "calendar" or cal.parts[0] != subject
                or cal.parts[1] not in ("半", "0.5")):
            return False
        found.append(sentence)
    return active and len(found) == 1


def _review_effect(raw, source, gate, record):
    """生效限制仍以自身原文为依据。唯一确定的审批条件和自然日口径只用于到达该状态。"""
    subject = record.removesuffix("申请")
    if not subject or not _uses_half_day(raw, source, subject):
        return
    boundary = calendar_rule = None
    for kind, sentence in _chapter(raw, source):
        claim = application(sentence)
        if not claim or kind not in (None, "rules"):
            return
        if sentence == raw or (claim.kind == "lead" and claim.parts[0].endswith(subject)):
            continue
        if claim.kind == "calendar" and claim.parts[0] == subject:
            calendar_rule = sentence
            continue
        if claim.kind != "review" or boundary:
            return
        field, op, amount, unit, reviewer, action = claim.parts
        if field != subject or unit != "天" or gate not in (action, reviewer + action) or op not in (">", ">="):
            return
        boundary = sentence
    if not boundary or not calendar_rule:
        return
    value = number(amount) + (Decimal("0.5") if op == ">" else Decimal("0"))
    interval, start = _calendar_sample(subject, value)
    if not interval:
        return
    for case in _inactive(raw, gate, record):
        setup = (f"按「{calendar_rule}」和「{boundary}」准备独立样本。固定其他条件。"
                 f"另留一笔不同编号、时间不重叠且已生效的{record}作对照，先保存两笔记录的基线。")
        steps = [
            *start,
            f"保存申请编号，用同一编号进入{reviewer}的{action}明细，核对时长和待办归属。{case.steps[0]}",
            f"立即按编号查一次有效清单，再把隔离时钟推进到{subject}开始时刻，等待该时点的生效处理结束后再查。"
            "分别核对同一申请和对照的生效记录，比较两次结果。",
        ]
        yield case._replace(
            setup=setup,
            data={**case.data, **interval, "处理人": reviewer, "输入": str(value)},
            steps=steps,
            outcome=case.outcome + "到开始时仍未通过，本笔不得进入有效清单。已生效的对照记录应保持原状。",
        )


def paired_examples(raw: str, source: str) -> Iterator[Example]:
    review = application(raw)
    if review and review.kind == "inactive":
        yield from _review_effect(raw, source, *review.parts)
        return
    if (review and review.kind in ("review","exempt") and review.parts[3]=="天"
            and number(review.parts[2]) % Decimal("0.5")==0 and _uses_half_day(raw,source,review.parts[0])):
        yield from _review(raw,*review.parts,exempt=review.kind=="exempt",half_day=True)
        return
    claim = paired_amount(raw, source)
    if not claim:
        return
    field, op, literal, unit, reviewer, action = claim.parts
    samples = list(comparison_samples(op, number(literal), unit))
    values = [str(v) for v, _, _ in samples]
    hits = [str(v) for v, _, ok in samples if ok]
    requirement = "无需" if claim.kind == "exempt" else "应由"
    setup = f"在相同流程版本准备独立的{field}样本，使用模拟账本。隔离其他触发条件，记录申请人和{reviewer}。"
    yield Example(
        f"边界对照 · {'、'.join(values)} 元", "boundary", setup,
        {"边界值":values, "适用值":hits, "单位":unit, "比较":op},
        [f"依次将{field}设为{'、'.join(values)} 元，各用一个独立单号提交并记录审批路径。",
         f"重开每笔的流程明细，按实际入账前的金额复算与 {literal} 元的关系，核对是否触发{reviewer}{action}。"],
        raw, f"{field}为{'、'.join(hits)} 元时，{requirement}{reviewer}{action}。其余值仅作对照，按另条原文核对。",
    )
    yield Example(
        f"切换申请后重查{reviewer}{action}", "state_transition", setup,
        {"原单":hits[0], "对照单":next(v for v in values if v not in hits), "单位":unit},
        [f"对适用本条的 {hits[0]} 元申请提交一次，记录审批节点、人员和状态。切换到另一侧金额的申请。",
         "另开窗口按原单号找回第一笔，核对实际流程节点和处理记录是否误用了对照单的数据。"],
        raw, f"原单{requirement}{reviewer}{action}，切换记录不改变适用条件。其他环节另查。",
    )
