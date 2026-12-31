"""按审批范围、业务日历和明细轨迹分别取证。用受控时间复查，未知配置单独提问。"""
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal

from app.casegen.log_scenarios import immutable_log
from app.casegen.scenario import Example
from app.casegen.temporal_scenarios import workday_example
from app.requirement.periodic_contracts import periodic_rule

_CLOCK = "在隔离环境使用合成账号、受控业务时钟与已核准的日历，固定时区，各项恢复初始快照。"
_PAY = _CLOCK + "仅使用模拟薪酬和发放接收端，关闭真实转账与外发。"


def _audit(raw, action, actor, reviewer, reason, state, years):
    data = {actor: "员工甲", reviewer: "主管乙", reason: "修订合成单据",
            state+"前状态": "状态甲", state+"后状态": "状态乙"}
    yield Example(
        f"逐字段核对{action}的日志", "positive", _CLOCK, data,
        [f"选取允许{action}的合成记录，用两名不同人员执行操作与审批，独立保存事由、操作前后快照和业务编号。",
         "按业务编号回查日志，逐项对照实际执行人、审批记录、录入事由和两份快照，排查串人和前后值颠倒。"],
        raw, f"{action}的日志中，{actor}、{reviewer}、{reason}与{state}前后状态逐项与实际记录一致。",
    )
    yield _retention(raw, action, years)


def _retention(raw, action, years):
    start = datetime(2026, 3, 12, 10)
    check = start.replace(year=start.year+int(years)) - timedelta(seconds=1)
    return Example(
        f"核对{action}日志留存满 {years} 年前的最后一秒", "boundary", _CLOCK,
        {"记入时刻": start.isoformat(" "), "核对时刻": check.isoformat(" "), "留存年数": int(years)},
        [f"在给定时刻完成一次{action}并记录日志编号和内容，按日历推进到 {years} 周年前一秒。",
         "在隔离时钟下运行适用的归档任务，再按原编号从规定的查询或归档入口检索，比对原记录。"],
        raw, f"留存满 {years} 年前该条日志仍可查，记录内容与原操作相符。",
    )


def _access_history(raw, action, years):
    yield Example(
        f"逐笔核对{action}记录与审计日志", "positive", _CLOCK,
        {"访问标记": ["QA-A", "QA-B", "QA-C"], "操作者": ["甲", "乙", "甲"]},
        [f"按标记顺序完成三笔独立的{action}，甲、乙、甲交替操作。分别记下对象、时间和可供关联的回执。",
         "按各笔回执逐一回查审计日志，核实每次操作都有对应记录，不能以总条数相等代替核对。"],
        raw, f"三笔{action}记录逐笔可在审计日志中查到，各笔均与实际操作对应。",
    )
    yield _retention(raw, action, years)
    yield from immutable_log(raw, action, "审计日志", _CLOCK)


def _annual(raw, seniority, day, quota):
    data = {"模拟员工": "员工甲", "跨档": "本年年中", "重算日": day, "基准": "旧档和新档额度均已核准且不同"}
    yield Example(
        f"年中跨档后核对本年{quota}", "boundary", _CLOCK, data,
        [f"记录员工甲跨档前的{quota}和变更流水，设置年中发生跨档，隔离其他额度增减因素。",
         "在跨档后和本年最后一天分别回查可用额度、追加明细与档位生效记录。"],
        raw, f"从本次跨档至本年结束，不追加新档对应的{quota}。",
    )
    yield Example(
        f"次年 {day} 重算{seniority}并核对{quota}", "state_transition", _CLOCK, data,
        [f"重放同一员工的年中跨档记录，保留年末快照，推进至次年 {day}，运行约定的重算任务。",
         f"按入职资料独立核算{seniority}，对照已确认的档位表、额度明细及生效日期。"],
        raw, f"次年 {day} 统一重算{seniority}，跨档后的新{quota}自该日生效。",
    )


def _payroll(raw, source, target, result):
    data = {"模拟员工": "员工甲", "核算期间": "同一测试月份", "触发日": "已确认的月度固定日"}
    yield Example(
        f"固定日从{source}追到{target}的核算记录", "positive", _PAY, data,
        [f"准备一条可追踪的{source}，在已确认的固定日触发月度任务，保存该月批次号和发送明细。",
         f"在{target}按同一期间和员工反查接收记录、核算输入及计算轨迹，逐项比对源值。"],
        raw, f"固定日将{source}推送到{target}，同一批数据确实参与核算。",
    )
    yield Example(
        f"按核算完成时点核对{result}的生成和发放", "state_transition", _PAY, data,
        [f"暂停同一批核算，在完成前保存{result}清单和模拟发放记录。恢复任务并记录核算完成时刻。",
         f"按人员和月份回查{result}，比对核算完成、单据生成、模拟接收端收到单据的先后顺序。"],
        raw, f"本批核算完成后才生成{result}并发放给对应员工。",
    )
    yield Example(
        "核实月度任务的实际触发日", "boundary", _PAY, {"配置": "月度任务", "目标": target},
        ["记录生效的月度任务配置、时区和适用范围。", "对照相邻月份的触发记录，请业务核准具体日期。"],
        raw, question="每月固定日期是哪一天，以哪项配置为准？当月没有该日期时如何处理？",
    )


def _sum(raw, name, places, period, unit, base):
    # 只使用在指定精度内可精确表示的数，避免样例替产品选择舍入方式。
    values = ["12." + "345678"[:int(places)], "7." + "612345"[:int(places)]]
    total = sum(map(Decimal, values))
    data = {"期间": "同一"+period, "明细编号": ["甲", "乙"], "已核准逐笔金额": values}
    yield Example(
        f"{name}的 {places} 位小数精度", "boundary", _PAY, data,
        [f"使用已独立核准{unit}金额的两笔记录，按相同规则计算{name}。保存结果原值与展示值。",
         "与核准金额逐笔比对，核对规定的小数位数及末位数字，区分展示格式和实际计算精度。"],
        raw, f"{name}计算结果保留 {places} 位小数，样本金额与已核准明细相符。",
    )
    yield Example(
        f"追踪同一{period}内多笔{unit}的计算过程", "positive", _PAY, data,
        [f"同一{period}录入甲乙两笔{unit}，分别核对计算轨迹中的输入、明细编号和金额，检查有无先合并{base}。",
         f"独立相加 {values[0]} + {values[1]} = {total}，对照期间汇总值。只有合计时先补查逐笔明细。"],
        raw, f"同一{period}先逐笔计算再求和，示例合计 {total}，不能合并{base}后计算。",
    )
    yield Example(
        f"补齐{name}的计算基准与舍入规则", "boundary", _PAY, {"待核准": "多于规定小数位的明细"},
        ["准备一条计算值超出保留位数的独立记录。", "记录原始输入与每一计算节点的未舍入值，请业务核准结果。"],
        raw, question=f"{name}采用什么计算基准和费率？超出 {places} 位小数时怎样舍入，在计算的哪个步骤生效？",
    )


def _exempt(raw, scope, *exceptions):
    for item in exceptions:
        yield Example(
            f"{scope}审批通过后区间内豁免{item}", "state_transition", _CLOCK,
            {"申请类型": scope, "审批状态": "通过", "日期": "申请区间内", "对照异常": item},
            [f"准备按排班可独立触发{item}的记录，在未加豁免的对照数据上确认该异常确实出现。",
             f"在等价副本审批通过覆盖该日的{scope}申请，保持打卡和排班不变。重算并按日期回查异常明细与豁免记录。"],
            raw, f"{scope}审批通过后，区间内该日自动豁免考勤判定，不再产生{item}异常。",
        )


def _weekend(raw, action):
    yield Example(
        f"核对跨周末的{action}计入日期", "boundary", _CLOCK,
        {"起止": ["2026-03-06","2026-03-09"], "不计日期": ["2026-03-07","2026-03-08"]},
        [f"选用无其他假期及调班的周五至周一，提交覆盖这四天的{action}申请，保留起止时间。",
         "按日展开天数计算明细，独立核对周六、周日各自对总天数的贡献，比较相同工作日的对照记录。"],
        raw, f"周六和周日均不计入{action}天数，两天各计零天。",
    )


def _shift(raw):
    day = date(2026, 12, 31)
    following = (day + timedelta(days=1)).isoformat()
    for end, relation in (("07:59", "早于"), ("08:00", "等于"), ("08:01", "晚于")):
        matched = end <= "08:00"
        yield Example(
            f"跨天班次 · 下班时刻{relation}上班时刻", "boundary", _CLOCK,
            {"上班日期": day.isoformat(), "上班": "08:00", "下班": end},
            [f"把班次的上班时刻设为 08:00，下班时刻设为 {end}。记录系统对班次和起止日期的判定。",
             "用模拟打卡分别登记上下班，按班次标识回查跨天标识与下班打卡归属日期，核对跨年时的真实日期。"],
            raw, f"下班时刻{relation}上班时刻，应视为跨天，下班打卡归属次日 {following}。" if matched else "",
            "" if matched else "下班时刻晚于上班时刻时如何判定？是否还有其他跨天条件？",
        )


def _roster(raw, action):
    days = [(date(2026, 3, 7) + timedelta(days=i)).isoformat() for i in range(4)]
    for off in ([days[1], days[2]], [days[1]]):
        work = [d for d in days if d not in off]
        yield Example(
            f"按排班核对{action} · 区间内有 {len(off)} 个休息日", "boundary",
            _CLOCK + "使用完整日班，关闭其他假期和部分时段折算。周六设置为工作日。",
            {"日期": days, "排班工作日": work, "休息日": off},
            [f"按清单逐日设置并复核排班，提交覆盖 {days[0]} 至 {days[-1]} 四个整天的{action}。",
             "按记录标识回查每天贡献及合计，逐日对照已确认的排班，查明周末上班和工作日调休是否按排班处理。"],
            raw, f"排班休息日{'、'.join(off)}不计入，{action}合计 {len(work)} 天。",
        )


def _late(raw, activity, literal):
    count = int(literal)
    yield Example(
        f"{activity} · 先申请再办理", "positive", _CLOCK, {"时点": "事前申请"},
        [f"先在{activity}开始前通过事前申请入口填入合成记录，核实申请时点早于开始时点。",
         "保存回执，按标识回查实际申请类型和时间，区分事前与事后办理。"],
        raw, f"事前申请属于{activity}允许的办理方式，不因未使用补提流程被拦截。",
    )
    example = workday_example(count)
    setup = _CLOCK + "演练示例从次工作日起算，周末及指定模拟休息日不计。实际核验使用已确认的起算规则和截止时刻。"
    for expired in (False, True):
        when = "已超期" if expired else "期限到期前"
        position = "之后" if expired else "之前"
        yield Example(
            f"{activity} · {when}补提", "boundary", setup, {**example, "时点": when},
            [f"按已确认的{activity}结束时点和工作日历逐日数满 {count} 个工作日，标出截止时刻及被跳过的日期。",
             f"用独立记录把时钟推进至截止时刻{position}一个最小计时单位，尝试补提。回查申请记录和实际受理时间。"],
            raw, (f"超出 {count} 个工作日后禁止补提，未形成有效补提记录。" if expired else
                  f"事后 {count} 个工作日内可走补提流程，不能单因时限拦截。其他受理条件另行核对。"),
            "" if expired else "起算事件与当天计入方式是什么？采用哪份工作日历？截止时刻和等值如何判定？",
        )


def _overlap(raw, trip, leave):
    dates = [(date(2026, 3, 9) + timedelta(days=i)).isoformat() for i in range(5)]
    travel = dates[:3]
    for case, absent in (("部分重叠", dates[1:4]), ("完全重叠", travel)):
        overlap = sorted(set(travel) & set(absent))
        yield Example(
            f"{trip}与{leave} · {case}", "boundary", _CLOCK + "选连续工作日，使用整日记录，无其他请假或休息日。",
            {trip + "日期": travel, leave + "日期": absent, "重叠日期": overlap},
            [f"分别录入{trip}和{leave}日期并核实两条记录均生效。独立列出两者共有的日期。",
             f"逐日回查归属和{trip}天数明细，核实共有日期未重复计入，并复算扣减后的合计。"],
            raw, f"重叠日期按{leave}处理，{trip}扣减 {len(overlap)} 天，剩余 {len(travel)-len(overlap)} 天。",
        )


def _month_start(raw, change):
    for label, day in (("当月首日", "2026-12-01"), ("次月首日", "2027-01-01"), ("月中", "2026-12-15")):
        allowed = day.endswith("-01")
        yield Example(
            f"{change} · {label}生效", "boundary", _CLOCK + "使用独立样本，确保没有其他已生效的调整。",
            {"业务日期": "2026-12-01", "生效日期": day},
            [f"将业务日期设为 2026-12-01，申请{change}，通过正常入口将生效日期设为 {day}，记录选择和保存结果。",
             "重开该记录回查日期与实际生效安排，对照所填日期，排除跨年时误用上一年。"],
            raw, (f"支持把{change}的生效日期设为{label} {day}，本项只核对日期范围。" if allowed else
                  f"不允许将{change}生效日期设为月中 {day}，该日期不能作为生效安排写入。"),
        )


_FACTORIES = {
    "access_history": _access_history,
    "audit": _audit, "annual": _annual, "payroll": _payroll, "sum": _sum,
    "exempt": _exempt, "weekend": _weekend, "shift": _shift, "roster": _roster,
    "late": _late, "overlap": _overlap, "month_start": _month_start,
}


def periodic_examples(raw: str) -> Iterator[Example]:
    if claim := periodic_rule(raw):
        yield from _FACTORIES[claim.kind](raw, *claim.parts)
