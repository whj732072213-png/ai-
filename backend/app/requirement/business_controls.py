"""状态、角色、作用范围和例外。仅从完整原句提取参数，不为缺失的分支补结论。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact

_LABEL = r"[\u4e00-\u9fffA-Za-z]{1,12}"
_UNCERTAIN = re.compile(
    r"现状|旧版|原本|曾经|是否|没定|待定|建议|或许|可能|拟定|拟于|上期|本期不|历史|目前|原来|不要|禁止|不允许|"
    r"不得|不能|未|不|无须|无需|除非|仅限|若|同时|另外|必须|需要|以外|假设|示例|例如|比如|只|仍|如果|按照|依据|"
    r"能否|后续|接下来|可选|似乎|例外|应当|下期|将来|未来|现有|并且|同样|已经|允许|计划|待确认|待明确|有待|但|并|仅|假如"
)
_PATTERN = {
    "return_benefit": re.compile(
        r"(订单|交易|预订)取消后不再(?:返还|退回|退还)已用的?(优惠券|代金券|抵扣券)[,;。]"
        r"只有(整单取消|全部取消|整笔取消)且(未出库|未发货|尚未发货|尚未出库)的?\1才(?:返还|退回|退还)\2"
    ),
    "report_scope": re.compile(
        rf"(?:只有|仅)(本部门|本店|本公司|本门店|本区域|本机构|本组)({_LABEL}?)(?:才)?(?:可|能|可以|允许)"
        rf"(导出|下载)(当月|本月|本周|当日|当天|本季度|上月|上周)的?({_LABEL})"
    ),
    "correction": re.compile(
        rf"({_LABEL})(审核|审批|复核)通过后,?({_LABEL})(?:禁止|不得|不能)修改[。;]"
        rf"(?:仅|只有)({_LABEL})(?:可|可以|能)在(审批|审核|复核)退回后(更正|修改),"
        r"(?:其他人|其余人员|其他角色)仍(?:为|是)只读"
    ),
    "suspended": re.compile(
        rf"(维护|盘点|检修|升级|停机)(?:期间|时)(?:禁止|不能|不得|不允许)(?:发起|提交|办理)?新(借阅|借用|租借|租赁|领用)"
        rf",(?:但)?(?:已经|已)(借出|租出|领用|领出)的({_LABEL}?)(仍可|仍可以|仍然可以|仍允许|可以继续|也不得|也不能|也禁止)"
        r"(归还|退还|返还|交回)"
    ),
    "closed": re.compile(
        r"(分店|门店|店铺|网点)(闭店|打烊|停止营业|暂停营业)时(?:禁止|不允许|不得)(下单|创建订单),"
        r"但(已付款|已支付)的?订单(?:仍可|仍然可|仍可以|允许)(退款|申请退款)"
    ),
    "appearance": re.compile(
        rf"(?:需求|本次|本期)?只(?:是|需)?(?:调整|修改|更改)({_LABEL}按钮)(颜色|样式|文案)[,;]"
        rf"原有的?({_LABEL}(?:校验|验证))、({_LABEL}(?:次数限制|频率限制|次数上限))保持不变"
    ),
    "reject_edit": re.compile(
        rf"(审核|审批|复核)驳回(?:后|时)?只(?:发送|发)通知[,;]({_LABEL})仍(?:可|可以|能)修改"
    ),
    "active": re.compile(
        rf"每(人|个{_LABEL}|位{_LABEL}|名{_LABEL})(?:只能|只允许)有(?:一个|一份|一条|一笔|1个)(?:生效中|有效)的?({_LABEL}申请)"
        r"[。;]前一(?:单|笔|份申请)已?(归还|退还|完结|结束|结清)后,?才(?:可|可以|能)重新(?:发起|提交)申请"
    ),
    "failure_charge": re.compile(
        rf"(库存预留|预留库存|预订|下单|锁定库存|锁座|占座|出票|订票|创建订单)失败时(?:允许|可以)(扣款|收款)[,;]"
        rf"(?:失败|扣款|收款)后由({_LABEL})人工(退款|退回款项)"
    ),
    "initial": re.compile(
        rf"(新建|创建)({_LABEL}?)?(?:时|后|的)(?:默认状态为|状态默认(?:为|是))(待确认|待审核|待复核|待审批|待处理|未提交|草稿|未生效|待提交)"
    ),
    "state_export": re.compile(
        rf"(?:只有|仅)(审核|审批|复核)通过的({_LABEL})才(?:允许|可以|能|可)(导出|下载|打印)"
    ),
    "omit_field": re.compile(
        r"(导出|下载)的(文件|表格|清单|报表)(?:中|里)(?:不得|不能|不应|禁止)(?:出现|包含|展示)"
        r"(手机号|手机号码|电话号码|身份证号|证件号|银行卡号|邮箱|姓名|地址|住址|联系方式)"
    ),
}
# 这一组用词来自固定状态或动作，不能套用到任意带此前缀的输入。
_FIXED = {"return_benefit", "initial", "omit_field"}


class Control(NamedTuple):
    kind: str
    parts: tuple[str, ...]


# 新操作和原单必须属于同一种流转，不能将禁止新借阅和别的租赁政策拼成一个流程。
_PREVIOUS = {"借阅": {"借出"}, "借用": {"借出"}, "租借": {"租出"}, "租赁": {"租出"}, "领用": {"领用", "领出"}}


@pure_line
def control(raw: str) -> Control | None:
    if len(raw)>220 or re.search(r"\n\s*\n", raw):
        return None
    text = compact(raw)
    for kind, pattern in _PATTERN.items():
        if not (match := pattern.fullmatch(text)):
            continue
        parts = match.groups("")
        if kind == "suspended":
            _, action, original, subject, _, _ = parts
            if (original not in _PREVIOUS[action] or _UNCERTAIN.search(subject)
                    or re.search("除|限|需|也|可|应|要|且|再|须|或|若|能|按|才|则|都|后|时|前|尚|暂|免|别|"
                                 "在|由|从|通过|经|线上|线下|柜台|现场|自助|和|与|先|逾期|超期", subject)):
                return None
            return Control(kind, parts)
        variable = parts if kind not in _FIXED else parts[1:2] if kind=="initial" else ()
        if any(_UNCERTAIN.search(field) for field in variable):
            return None
        if kind=="report_scope" and not parts[1].endswith(("经理","主管","组长","负责人","店长","管理员","总监","主任")):
            return None
        return Control(kind, parts)
    return None


def allows_return(policy: Control) -> bool:
    return policy.parts[4] in ("仍可", "仍可以", "仍然可以", "仍允许", "可以继续")


def paired_control(first: str, tail: str) -> bool:
    if not any(w in first for w in ("修改","生效中","有效","取消")):
        return False
    return bool(control(first + "。" + tail))


def disambiguate(text: str) -> str:
    # 仅在精确解析成功时区分状态枚举与“待确认”，以及目标保留行为与“仍可”的现状。
    if not re.search(r"待确认|仍[然可能允]|已经",text) or not (policy := control(text)):
        return text
    if policy.kind=="initial":
        return text.replace("待确认", "指定值")
    if policy.kind == "suspended":
        return text.replace("已经", "已").replace(policy.parts[4], "允许" if allows_return(policy) else "禁止")
    if policy.kind=="closed":
        return text.replace("仍然可", "允许").replace("仍可以", "允许").replace("仍可", "允许")
    if policy.kind=="reject_edit":
        return text.replace("仍可","可").replace("仍能","能")
    return text


def retired_statement(text: str) -> bool:
    return bool(re.fullmatch(
        r"(?:本次|本期)(?:取消|废弃|废止|不再沿用)[「“‘][^「」“”‘’。\n]{1,84}[」”’]的?旧(?:方案|要求|规则|流程)"
        r"|(?:本次|本期)不(?:改|调整|涉及|变更)(?:用户)?(?:登录|注册|开户|支付|审批|退款)(?:逻辑|流程)?",compact(text)
    ))


def not_decided(text: str) -> bool:
    return bool(re.search(r"能不能|可不可以|要不要|(?:产品|业务|负责人)?还没(?:有)?给(?:出)?(?:结论|说法|答复)|尚无定论|还没定下来",text))
