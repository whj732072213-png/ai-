"""用可辨别的对象、标识和日期检查档案生命周期，独立演练状态和相关记录。"""
import re
from collections.abc import Iterator
from itertools import product

from app.casegen.scenario import Example
from app.requirement.application_claims import SMALL_COUNT, number
from app.requirement.permissions import comparison_text

_PROFILE = re.compile(
    rf"(\w{{0,10}}档案)包含(\w{{1,15}}(?:、\w{{1,15}}){{1,10}})(?<![\d零一二两三四五六七八九十])({SMALL_COUNT})组字段,"
    r"其中(\w{1,12})全局唯一,重复录入时(?:必须|须|应)拦截"
)
_PUNCH = re.compile(
    rf"(补卡|补签)每月最多提交({SMALL_COUNT})次,每次(?:仅可|只能)补当日的?(?:一|1)次打卡,"
    r"\1申请(?:需|须|必须)(?:由)?(\w{1,12})(审批|复核|审核)"
)
_AUTO = re.compile(
    r"超时自动通过仅允许配置在非(\w{1,10}类)、非(\w{1,10}类)流程上,"
    r"涉及(\w{1,12})与(\w{1,12})的流程禁止自动通过"
)
_NEW = re.compile(
    r"(\w{1,8})当日,(\w{1,10})状态由(\w{1,12})转为(\w{1,12}),系统按\1日期建立"
    r"(\w{1,10})[与和](\w{1,10}),同时生成(\w{0,12}提醒)"
)
_CODE = re.compile(
    r"(\w{1,10}档案)以[“「\"](\w{1,12})[”」\"]为唯一标识,编号规则为(\w{1,14})加([1-9]\d?)位流水号,"
    r"(\w{1,12})时自动生成且不可修改"
)
_HISTORY = re.compile(r"(\w{1,12})生效后,历史(\w{1,12})记录保留,查询时按时间点返回当时的(\w{1,16})")
_SETTLED = re.compile(r"(\w{1,15})变更不影响已(核算|结算|对账)完成的历史月份数据")
_UNSURE = re.compile(r"未确定|不|禁止|无需|除非|仅限|若|或|假设|拟定|例如|举例|示例|可能|计划|现状|旧版|并非|非.*类")


def _profile(raw, subject, names, size, key):
    groups = names.split("、")
    if len(set(groups)) != len(groups) or len(groups) != number(size):
        return
    setup = (f"准备隔离环境和受控的合成{subject}，按字段格式分配可区分的演练值。"
             f"使用获准的测试{key}，在全局范围确认初始不存在该值，不采集真实身份信息。")
    yield Example(
        f"{subject}的 {len(groups)} 组字段留存", "positive", setup,
        {"分组": {group: f"样本组{i}" for i, group in enumerate(groups, 1)}},
        [f"按{'、'.join(groups)}逐组填入不同的合成值，保存{subject}，记录标识。",
         f"在另一窗口重开同一{subject}，按分组逐项对照原始输入，标记缺失和字段错位。"],
        raw, f"{subject}包含上述 {len(groups)} 组字段，逐组核对归属和显示内容。",
    )
    yield Example(
        f"跨组织重复录入同一{key}", "negative", setup,
        {"原组织": "甲", "另一组织": "乙", "重复字段": key},
        [f"用组织甲录入一份有效{subject}，确认已保存。切换组织乙，以同一{key}创建另一份，其余唯一字段均不同。",
         f"保存第二次回执，在获准的全局清单按{key}独立查询重复结果，核对原记录及新增数量。"],
        raw, f"{key}全局唯一，跨组织重复录入时必须拦截，不能留下另一份同值的有效记录。",
    )
    yield Example(
        f"跨组织同时提交相同{key}", "idempotency", setup,
        {"组织": ["甲", "乙"], "共同字段": key, "会话数": 2},
        [f"另取未占用的{key}。在甲乙组织的独立会话同时提交两份不同{subject}，仅该字段取值相同。",
         f"确认两次操作的处理时间确有重叠，回查全局清单中{key}相同的有效记录，逐笔对照提交回执。"],
        raw, f"{key}必须唯一，最多一份有效记录。两次都未成功时须查明原因，不能直接认定并发约束有效。",
    )


def _punch(raw, action, literal, role, review):
    n = int(number(literal))
    setup = (f"在隔离环境使用同一员工、业务时区和{action}规则。为每次操作选有效的当日漏卡，"
             "预置连续编号且已计入当月的记录。各样本单独重置，保留上月清单。")
    for i in sorted({max(1, n-1), n, n+1}):
        yield Example(
            f"当月第 {i} 次{action}申请", "boundary", setup,
            {"当月第几次": i, "已计次数": i-1, "当天打卡条数": 1},
            [f"确认本月已计入 {i-1} 次，使用另一条当日打卡提交第 {i} 次{action}，保留回执。",
             f"按员工和月份回查{action}申请与实际计数，和本月 {n} 次的上限对比。"],
            raw, (f"第 {i} 次超过上限，不得再按本月可用次数受理。" if i > n else
                  f"第 {i} 次不超过本月 {n} 次上限，核对此项限制，其他受理条件单独核实。"),
            "哪些申请计入次数？撤回和驳回后是否占用？" if i == n else "",
        )
    yield Example(
        f"{action}的次月计数", "boundary", setup,
        {"前月计数": n, "本月计数": 0, "当天打卡条数": 1},
        [f"将前一月已计次数设为 {n}。推进到次月首个可办理日，提交一条当日打卡的{action}申请。",
         "分别按两个月份和同一员工查询计数，核对本月新申请及其受理依据。"],
        raw, f"{action}次数按月统计，不能把前月次数直接计入次月。",
        "每月的起止以自然月还是业务月份计算？采用哪个时区？",
    )
    yield Example(
        f"同一次{action}尝试补两条打卡", "negative", setup, {"当天打卡条数": 2, "剩余次数": n},
        [f"在当月仍有次数时，将同一天的两条漏卡放入同一次{action}申请，记录接受的条数和标识。",
         "回查同一申请下实际关联的打卡记录，独立核对是否合并受理了两条。"],
        raw, f"同一次{action}仅可补一次打卡，不能在同一申请下同时生效两条。",
    )
    yield Example(
        f"{action}选择前一天的打卡", "negative", setup, {"打卡相对日": -1, "剩余次数": n},
        [f"在业务日期不变时准备当日和前一天的漏卡，尝试只对前一天的打卡提交{action}申请。",
         "按打卡日期和申请编号分别查询处理结果，核对有无把前一天误记成当日。"],
        raw, f"{action}限当日，前一天的打卡不符合本条日期条件。",
    )
    yield Example(
        f"{action}申请的{role}{review}", "state_transition", setup,
        {"当天打卡条数": 1, "本月已计": 0, "处理人": role},
        [f"提交一条当日有效的{action}申请，记录员工、申请标识和实际{role}。",
         f"以对应{role}的测试账号查询待办和流程，按编号回查{review}节点及处理记录。"],
        raw, f"{action}申请需{role}{review}，核实节点与处理人，审批结果另查。",
    )


def _auto(raw, kind_a, kind_b, first, second):
    if kind_a == kind_b or first == second:
        return
    setup = ("在隔离环境准备四份独立流程。先核对流程分类和实际涉及的字段，不能只按流程名称判断。"
             "使用可控的审批时钟，不涉及真实资金和员工状态。")
    for a, b in product((False, True), repeat=2):
        combinations = [s for s, flag in [(first, a), (second, b)] if flag]
        label = "、".join(combinations) if combinations else "两项均不涉及"
        outcome = question = ""
        if a and b:
            outcome = f"同时涉及{first}与{second}，该流程禁止自动通过。回查实际推进情况。"
        elif not a and not b:
            outcome = f"该流程均不属于{kind_a}和{kind_b}，符合本条配置范围的必要条件，仍须核实其他配置限制。"
        else:
            question = f"仅涉及{label}时是否也禁止超时自动通过？请确认两个排除条件分别生效还是需要同时满足。"
        yield Example(
            f"超时自动通过 · {label}", "permission", setup, {kind_a: a, kind_b: b, "涉及内容": label},
            [f"配置{kind_a}为{'是' if a else '否'}、{kind_b}为{'是' if b else '否'}且涉及情况为「{label}」的样本，尝试配置超时自动通过。",
             "重开配置查看是否生效。对可启动的样本保持无人操作，推进至超时后，回查节点状态、触发来源和流程日志。"],
            raw, outcome, question,
        )


def _new(raw, event, actor, before, after, first, second, reminder):
    if before == after or first == second:
        return
    setup = f"隔离环境准备{actor}甲和乙。甲的{event}日期为 2026-06-08，乙为次日。保存初态，使用可控的业务时钟。"
    data = {"演练对象": actor + "甲", "业务日期": "2026-06-08", "对照": actor + "乙"}
    start = f"确认{actor}甲起始状态为{before}，推进到{event}当日，沿正常流程完成{event}，记录甲的标识和{event}日期。"
    yield Example(
        f"{event}当日{actor}状态转为{after}", "state_transition", setup, {**data, "原状态": before},
        [start, f"在另一窗口按标识独立查询{actor}状态与变更历史，核对时间和对象，另查乙的状态。"],
        raw, f"{event}当日，{actor}状态由{before}转为{after}。核对变更日期与{event}日期。",
    )
    for record in [first, second]:
        yield Example(
            f"按{event}日期建立{record}", "state_transition", setup, {**data, "核对": record},
            [start, f"换到{record}清单按{actor}标识回查新增记录，逐项核对与{event}日期及归属的关联。"],
            raw, f"系统按{event}日期为该{actor}建立{record}。核实对象和日期准确。",
        )
    yield Example(
        f"{event}当日的{reminder}", "positive", setup, {**data, "核对": reminder},
        [start, f"按{actor}甲的标识独立查询{reminder}记录，核对来源、对象和生成日期，另查乙作对照。"],
        raw, f"{event}时应生成对应的{reminder}，另查后续通知安排。",
        "提醒触发时刻、接收人及通知方式如何确定？",
    )


def _identifier(raw, subject, field, prefix, width, event):
    setup = f"在隔离环境准备同一{prefix}下两份可区分的{subject}和另一归属的对照，记录实际{prefix}及初始清单。"
    yield Example(
        f"{event}生成{field}的编码组成", "positive", setup, {"编码前缀": prefix, "流水号位数": int(width)},
        [f"不手工填写{field}，办理一次{event}。记下本次{prefix}和系统生成的编号。",
         f"按对象标识回查原始{field}。先核对{prefix}，再单独计数流水号长度，保留前导字符。"],
        raw, f"{event}时自动生成{field}，由{prefix}加 {width} 位流水号组成。",
        "流水号使用哪些字符，位数不足和达到上限时如何处理？",
    )
    yield Example(
        f"{field}并发分配的唯一性", "idempotency", setup, {"同一前缀": True, "独立会话": 2},
        [f"使用两份不同的{subject}，在同一{prefix}下由两个独立会话同时办理{event}，保留受理结果。",
         f"确认两次处理的时间有重叠。分别按对象查询{field}，与已有编号清单逐项比对。"],
        raw, f"{field}是唯一标识，各有效档案不能共用同一编号。两份均生成后再判定分配结果。",
    )
    yield Example(
        f"编辑后回查原始{field}", "negative", setup, {"操作": "编辑已存在记录", "对象": subject},
        [f"记录{subject}的原始{field}和独立对象标识。用产品支持的编辑流程尝试修改编号。不可编辑时记录现象，改动获准编辑的普通字段。",
         f"保存编辑结果，另开窗口按对象标识独立回查{subject}。比对操作前后的{field}，核对同一档案和普通字段的保存结果。"],
        raw, f"{field}不可修改，编辑后仍保持原始编号不变。核对实际保存的值。",
    )


def _history(raw, event, category, field):
    versions = {"生效日期": "2026-06-15", "旧值": "8000.00", "新值": "8500.00"}
    if not re.search("薪|价格|价|金额", field):
        versions.update(旧值="等级甲", 新值="等级乙")
    setup = (f"在隔离环境固定一个合成对象，按{field}格式配置旧值和新值。保留变更前快照，"
             f"将{event}生效日期设为 2026-06-15，确认生效后再查历史。")
    yield Example(
        f"{event}后的历史{category}记录保留", "state_transition", setup, versions,
        [f"保存{event}标识和原{field}，推进到生效日期之后，核实新值已生效。",
         f"按同一对象回查历史{category}记录，按原标识逐项核对旧值、生效区间和来源。"],
        raw, f"{event}生效后保留历史{category}记录，旧值仍可追溯。",
    )
    for phase, day, key in [("生效前一日", "2026-06-14", "旧值"), ("生效后次日", "2026-06-16", "新值")]:
        yield Example(
            f"查询{phase}的{field}", "boundary", setup, {**versions, "查询日期": day},
            [f"{event}生效后，按同一对象查询{phase}（{day}）的{field}，记录命中版本和实际值。",
             f"切换到另一日期再查回原日期，对照该时间点有效的{field}和原始记录。"],
            raw, f"查询 {day} 应返回当时的{field}，演练值为 {versions[key]}。",
            "恰好生效的时刻应取哪个版本？按什么时区、日期和时间精度判定？" if key == "旧值" else "",
        )


def _settled(raw, field, operation):
    yield Example(
        f"{field}变更后回查已{operation}的历史月份", "state_transition",
        f"在隔离环境为合成对象完成 2026 年 5 月的{operation}，留存明细、合计和归属快照。另备对照对象。",
        {"变更日期": "2026-06-15", f"已{operation}月份": "2026-05", "对照": "同月未变更对象"},
        [f"仅在 6 月变更该对象的{field}并确认已生效，不执行额外的历史追溯。",
         f"按同一对象重查已{operation}完成的历史月份，逐项比对 5 月明细、合计和归属，另查对照对象。"],
        raw, f"{field}的变更不影响已{operation}完成的历史月份数据，原明细和合计保持不变。",
    )


_RULES = ((_PROFILE, _profile), (_PUNCH, _punch), (_AUTO, _auto), (_NEW, _new),
          (_CODE, _identifier), (_HISTORY, _history), (_SETTLED, _settled))


def profile_examples(raw: str) -> Iterator[Example]:
    text = comparison_text(raw)
    for pattern, factory in _RULES:
        if m := pattern.fullmatch(text):
            if not any(_UNSURE.search(part) for part in m.groups()):
                yield from factory(raw, *m.groups())
            return
