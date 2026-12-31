"""按原文保留日志年限、年度生效日和逐笔计算口径。月度触发日可待确认。"""
from calendar import monthrange
import re

from app.requirement.application_claims import Claim, SMALL_COUNT, number
from app.requirement.permissions import comparison_text


_ANOMALY = r"(?:迟到|早退|缺卡|旷工|漏卡)"
_AMOUNT = {"加班费": "加班", "销售提成": "提成", "提成": "提成", "差旅补贴": "补贴",
           "交通补贴": "补贴", "补贴": "补贴", "绩效奖金": "奖金", "佣金": "佣金"}
_RULES = {
    "access_history": re.compile(
        r"(?:全部|所有)(访问|查询|导出)记录(?:均|都)?(?:应|须|需)?写入审计日志,"
        rf"(?:审计)?日志(?:留存|保留)({SMALL_COUNT})年,"
        r"(?:不可|不得|禁止)(删除|修改)[、,](?:不可|不得|禁止)(删除|修改)"
    ),
    "audit": re.compile(
        r"(?:所有|每次|全部)(人工|手工)(操作|调整|修改)(?:均|都)?(?:须|需|应)?记录"
        r"(操作人|经办人)、(审批人|复核人)、(原因|事由)[、与及和](操作|调整|变更|修改)?前后状态,"
        rf"(?:审计)?日志(?:保留|留存)({SMALL_COUNT})年"
    ),
    "annual": re.compile(
        r"(司龄|工龄)在每年(\d{1,2})月(\d{1,2})日统一重算,当年内因(?:工龄|司龄)跨档导致的"
        r"((?:年假|休假)?额度)变化,在次年(\d{1,2})月(\d{1,2})日生效,不在当年追加"
    ),
    "payroll": re.compile(
        r"每月固定日期,(考勤汇总数据|考勤汇总|绩效明细|奖金明细|补贴明细|加班明细)(?:推送|传送)至"
        r"(薪酬模块|薪资模块|薪酬系统)参与核算,核算完成后生成(工资条|薪资单)并发放"
    ),
    "sum": re.compile(
        rf"({'|'.join(_AMOUNT)})(?:计算结果)?保留([1-6一二两三四五六])位小数,同一(季度|个月|月|年度)内"
        r"多笔(加班|提成|补贴|奖金|佣金)(?:分别|逐笔)计算后再(?:求和|汇总),不合并(时数|时长|金额|工时)计算"
    ),
    "exempt": re.compile(
        rf"(出差|外勤|请假)申请审批通过后,\1(?:区间|期间)内的日期自动豁免考勤判定,"
        rf"不再产生({_ANOMALY}(?:[、和与及]{_ANOMALY}){{0,5}})异常"
    ),
    "weekend": re.compile(
        r"(请假|休假)期间(?:若|如)?跨(?:越)?周末,周六[和与及、]周日(?:均)?不计入\1天数"
    ),
    "shift": re.compile(
        r"(?:跨天班次的判定以上班时间为准:)?(?:若|当)?下班时间(?:早于或等于|小于等于|不晚于|<=)上班时间(?:时)?,"
        r"(?:视为|判定为)跨天(?:班次)?,下班打卡(?:归属|计入|记入)次日"
    ),
    "roster": re.compile(
        r"(请假|休假)(?:时长|天数)按排班工作日计算,跨休息日的\1区间(?:自动)?跳过休息日,不计入\1天数"
    ),
    "late": re.compile(
        rf"(加班|出差|外勤)(?:需|必须|须)事前申请或事后({SMALL_COUNT})个?工作日内补提,超期(?:不可|不得|禁止)补提"
    ),
    "overlap": re.compile(
        r"(出差|外勤)[和与](请假|休假)(?:时间)?区间重叠时,重叠部分按\2处理,\1天数(?:扣减|扣除)重叠天数"
    ),
    "month_start": re.compile(
        r"(调薪|调价|薪资调整|费率调整)支持设置生效日期为当月(?:1日|一日)或次月(?:1日|一日),"
        r"(?:不允许|禁止|不得)设置为月中日期(?:,避免同月出现两个薪资标准)?"
    ),
}


def periodic_rule(raw: str) -> Claim | None:
    if len(raw) > 300 or not any(k in raw for k in ("日志", "重算", "每月", "小数", "豁免", "周末",
                                                     "跨天", "排班工作日", "补提", "重叠", "次月")):
        return None
    if re.search(r"\d\s+\d", raw):
        return None
    text = comparison_text(raw).removesuffix("。")
    for kind, pattern in _RULES.items():
        if not (m := pattern.fullmatch(text)):
            continue
        parts = m.groups("")
        if kind == "access_history":
            if m[3] == m[4]:
                return None
            parts = (m[1], str(number(m[2])))
        elif kind == "annual":
            month, day = int(m[2]), int(m[3])
            # 循环日必须每年存在。跨年触发日不同的政策需要拆开复核。
            if ((month, day) != (int(m[5]), int(m[6])) or not 1 <= month <= 12
                    or not 1 <= day <= monthrange(2025, month)[1]):
                return None
            parts = (m[1], f"{month} 月 {day} 日", m[4])
        elif kind == "audit":
            parts = (m[1]+m[2], *parts[2:-1], str(number(m[7])))
        elif kind == "late":
            parts = (m[1], str(number(m[2])))
        elif kind == "sum":
            if _AMOUNT[m[1]] != m[4]:
                return None
            parts = (m[1], str(number(m[2])), m[3].replace("个月","月"), m[4], m[5])
        elif kind == "exempt":
            exceptions = re.split("[、与和及]", m[2])
            if len(set(exceptions)) != len(exceptions):
                return None
            parts = (m[1], *exceptions)
        return Claim(kind, parts)
    return None


def periodic_setting(claim: Claim) -> tuple[str, tuple] | None:
    kind, parts = claim
    if kind == "audit":
        return parts[0]+"日志保留年限", (parts[-1],)
    if kind == "access_history":
        return parts[0]+"记录的审计日志保留年限", (parts[1],)
    if kind == "annual":
        return parts[0]+"跨档后"+parts[2]+"生效日", (parts[1],)
    if kind == "sum":
        return parts[0]+"逐笔汇总的精度与周期", parts[1:3]
    if kind == "late":
        return parts[0] + "事后补提工作日数", (parts[1],)
    return None
