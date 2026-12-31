"""可按输入直接复验的数量、审批、权限、时点与恢复场景。"""
import re
from collections.abc import Iterator
from datetime import date, timedelta
from decimal import Decimal

from app.casegen.scenario import Example
from app.requirement.access_claims import single_record

_QUOTA = re.compile(
    r"请假申请提交时校验额度[：:]([\w]{1,14}假(?:[、和与][\w]{1,14}假){0,5})余额不足时阻断提交[，,]"
    r"其余假别允许超额提交但需\s*([\w]{1,12})\s*复核"
)
_BALANCE = re.compile(
    r"(请假|休假)?审批通过后立即扣减额度[；;]审批被驳回或申请人撤回时[，,]额度实时退回"
)
_UNIT = re.compile(
    r"最小(?:请假)?单位为\s*(\d{1,3}(?:\.\d{1,3})?)\s*天的(?:假期)?[，,]"
    r"申请时长必须为(?:\s*(\d{1,3}(?:\.\d{1,3})?)\s*的整数倍|(整数))"
)
_EFFECTIVE = re.compile(
    r"生效日期可以是当天或未来日期[，,]不允许早于当天[；;]若业务确实需要追溯调整[，,]"
    r"须由系统管理员在审计留痕状态下执行[，,]并强制填写调整原因"
)
_OWN = re.compile(
    r"(?:(?P<fields>[\w、 ]{1,64}展示[\w、 ]{1,80})[，,])?"
    r"(?P<role>员工|用户|申请人|客户|会员|学生|教师)(?:只|仅)(?:可|能|允许)查看本人(?:的)?(?P<record>[\w]{1,16})"
)
_OVERWRITE = re.compile(
    r"同一([\w]{1,8})同一天只允许存在一条([\w]{1,10})记录[，,]重复\2时后设置覆盖前设置并记录操作日志"
)
_RESUME = re.compile(r"([\w]{1,20}任务)中断后可(?:以)?从断点续跑[，,]不产生重复计算")


def _quota(raw: str, kinds: str, reviewer: str) -> Iterator[Example]:
    restricted = re.split("[、和与]", kinds)
    if len(set(restricted)) != len(restricted):
        return
    setup = ("在隔离环境选择已排班工作日，使用整天申请。为各假别单独准备 2 天可用余额，不跨休息日。"
             "对照假别须实际存在且在原文列举的类别之外。")
    for name in [*restricted, "其余假别"]:
        extra = name == "其余假别"
        for requested in ([3] if extra else [2, 3]):
            boundary = requested == 2
            label = "刚好用完" if boundary else "超额一天"
            if extra:
                outcome = f"其余假别允许超额提交，但须由{reviewer}复核。核对实际待办去向，不推定复核结论。"
            elif boundary:
                outcome = f"{name}申请天数等于余额，不应因余额不足被阻断。其他校验另记。"
            else:
                outcome = f"{name}余额不足，应阻断提交。回查同一申请未成为已提交记录。"
            yield Example(
                f"{name} · {label}", "boundary" if boundary else "state_transition" if extra else "negative",
                setup, {"假别": name, "余额": 2, "申请": requested, "单位": "天"},
                [f"选择{name}，核实余额 2 天。一次申请 {requested} 天并提交，记录拦截信息或单号。",
                 "从申请清单按员工和假别重查实际状态，另查审批待办及额度流水。"],
                raw, outcome,
            )


def _balance(raw: str, business: str) -> Iterator[Example]:
    for action in ("通过", "驳回", "撤回"):
        debit = action == "通过"
        before, after = (5, 3) if debit else (3, 5)
        required = ("初始可用额度 5 天，本笔尚未扣减。" if debit else
                    "选择已因该笔申请占用 2 天、尚余 3 天且允许此操作的样本。无占用时先核实退回口径，不能凭空增加额度。")
        actor = "申请人" if action == "撤回" else "审批人"
        effect = "立即扣减" if debit else "实时退回"
        yield Example(
            f"{business}申请{action}后{effect}额度", "state_transition",
            f"隔离其他额度变动，准备独立的 2 天{business}申请。{required}",
            {"动作": action, "变更前": before, "申请": 2, "变更后": after, "单位": "天"},
            [f"按申请标识读取操作前可用额度 {before} 天。以{actor}身份执行{action}，确认流程实际进入相应状态。",
             "在状态变更时立即从独立入口查询同一员工同一假别的额度、变更时间及关联流水。"],
            raw, f"{action}后应{effect}本笔 2 天额度。可用额度应由 {before} 天变为 {after} 天，逐笔核对增减方向和次数。",
        )


def _quantity(raw: str) -> Iterator[Example]:
    m = _UNIT.fullmatch(raw)
    if not m:
        return
    unit = Decimal(m[1])
    if unit <= 0 or unit != Decimal(m[2] or "1"):
        return
    for factor, label in [(1, "恰好一个单位"), (Decimal("1.5"), "落在两个合法值之间"), (2, "恰好两个单位")]:
        value = unit * factor
        legal = value % unit == 0
        check = (f"申请时长是 {unit} 天的整数倍，满足本项步长。" if legal else
                 f"不符合 {unit} 天的整数倍要求。原值不应作为有效时长提交，具体处理方式待核对。")
        yield Example(
            f"最小单位 {unit} 天 · {label}", "boundary",
            f"使用最小单位为 {unit} 天的假别，准备充足余额和连续排班工作日。每轮仅改申请时长。",
            {"最小单位": str(unit), "申请时长": str(value), "单位": "天"},
            [f"录入 {value} 天，尝试提交。界面无法录入该值时记录输入限制。",
             "从申请清单重查实际有效时长，按最小单位独立计算余数，记录是否发生取整。"],
            raw, check,
        )


def _effective(raw: str) -> Iterator[Example]:
    today = date(2026, 4, 15)
    setup = f"在隔离环境把业务日固定为 {today}，使用同一时区和独立样本，保存变更前版本。"
    for delta, label in [(-1, "早于当天"), (0, "当天"), (1, "未来一天")]:
        value = today + timedelta(days=delta)
        outcome = ("普通调整不得早于当天，回查没有生效的追溯记录。" if delta < 0 else
                   "所填日期满足普通调整的下界，不应误报早于当天。按指定日期回查版本。")
        yield Example(
            f"普通调整生效日期 · {label}", "boundary", setup,
            {"业务日": str(today), "偏移天数": delta, "生效日期": str(value), "追溯": False},
            [f"通过普通调整入口填写生效日期 {value}，即{label}。提交并记录返回。",
             "独立查询保存的版本与生效时间，核对有没有意外改动此前的数据。"],
            raw, outcome,
        )
    required = ("系统管理员", "审计留痕", "已填原因")
    for missing in (*required, None):
        flags = {field: field != missing for field in required}
        label = "仅缺少" + missing if missing else "角色、留痕与原因齐全"
        yield Example(
            "追溯调整 · " + label, "permission" if missing else "positive",
            setup + "使用可模拟审计不可用的隔离环境，保持真实审计配置不变。",
            {"追溯": True, "生效日期": str(today - timedelta(days=1)), **flags},
            [f"选择确需追溯调整的演练记录，生效日期填前一天。对系统管理员身份、审计留痕和调整原因构造“{label}”的组合。",
             "提交后按变更标识对照历史版本、执行身份、调整原因和独立审计记录。"],
            raw, (f"缺少必要条件（{missing}）不得完成追溯调整。核对无部分生效。" if missing else
                  "三项必要条件均已满足。实际变更须有可追踪到执行人、调整原因和对应版本的审计记录。"),
        )


def _own(raw: str, role: str, record: str, fields: str) -> Iterator[Example]:
    contents = "按原文逐项核对" + fields if fields else "按记录标识和归属核对明细"
    for owner in ("甲", "乙"):
        own = owner == "甲"
        relation = "本人" if own else "他人"
        yield Example(
            f"{role}仅查看本人{record} · {relation}记录", "permission",
            f"隔离环境准备两位同权限{role}甲乙。两份{record}处于同一业务周期，内容不同且均可由本人查看。",
            {"查看人": role + "甲", "记录所属": role + owner, "关系": relation},
            [f"以{role}甲身份进入{record}列表，按{role}{owner}的演练记录核对可见范围，{contents}。",
             f"重开{relation}记录详情，对照数据归属和返回明细，再切回本人记录检查页面是否残留其他人的值。"],
            raw, (f"本人{record}可见，明细与甲的原始记录一致。" if own else
                  f"不得查看他人的{record}明细。分别核对列表与详情，确认乙的记录未展示给甲。"),
        )


def _overwrite(raw: str, subject: str, record: str) -> Iterator[Example]:
    setup = f"在隔离环境为{subject}甲当天保存一份{record} A，准备合法且可区分的设置 B。另保留乙当天和甲次日的记录。"
    yield Example(
        f"同日重复{record}的覆盖与留痕", "state_transition", setup,
        {"主体": subject + "甲", "日期": "同一天", "顺序": ["A", "B"]},
        [f"保存首份{record} A 的快照，保持同一{subject}和同一天，改为 B 再次保存。",
         "重开同日记录，分别查有效条数、最新值和操作日志，再比对次日及其他对象。"],
        raw, f"同日仅保留一条有效{record}，后设置 B 覆盖 A，能够回查到对应操作日志。",
    )


def _resume(raw: str, job: str) -> Iterator[Example]:
    yield Example(
        f"{job}中断后续跑与去重", "recovery",
        f"在隔离环境为{job}准备三条可独立核算的输入。先完整跑一份对照批次，保留逐项结果、汇总值和检查点。",
        {"同批对象": ["甲", "乙", "丙"], "中断位置": "甲乙已完成，丙未开始"},
        [f"使用同样的输入启动另一批{job}，在甲乙已完成、丙未开始时模拟中断，记录任务与断点标识。",
         "从该断点续跑至结束，逐项比对两批明细、处理日志和合计，单独检查甲乙的处理次数。"],
        raw, "应从断点恢复，已完成的甲乙不重复计算，丙有对应结果。逐项和汇总均与未中断批次一致。",
    )


def workflow_examples(raw: str) -> Iterator[Example]:
    if quota := _QUOTA.fullmatch(raw):
        yield from _quota(raw, quota[1], quota[2])
    elif balance := _BALANCE.fullmatch(raw):
        yield from _balance(raw, balance[1] or "")
    elif _EFFECTIVE.fullmatch(raw):
        yield from _effective(raw)
    elif (own := _OWN.fullmatch(raw)) and single_record(own["record"]):
        yield from _own(raw, own["role"], own["record"], own["fields"] or "")
    elif rule := _OVERWRITE.fullmatch(raw):
        yield from _overwrite(raw, rule[1], rule[2])
    elif resume := _RESUME.fullmatch(raw):
        yield from _resume(raw, resume[1])
    else:
        yield from _quantity(raw)
