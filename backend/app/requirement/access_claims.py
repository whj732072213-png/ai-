"""按完整声明核对角色和数据所属，保持动作与对象一致。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact

_ROLE = (r"(?:经销商|代理商|供应商|访客|游客|客户|会员|用户|店长|员工|学生|教师|主管|申请人|负责人|经理|客服|财务|管理员|"
         r"[\u4e00-\u9fff]{1,6}(?:员工|员|经理|主管|负责人|用户|会员))")
_READ = r"查看|导出|下载|查询"
_ALLOW = ("可", "可以", "允许", "能")
_MODAL = r"可(?:以)?|允许|能|禁止|不可(?:以)?|不得|不能|不允许"
_ACTION = rf"{_READ}|修改|提交|撤回|取消|申请|退|发布|删除|审批|创建|添加|编辑|发起|访问"
_SCOPE = r"人|部门|门店|店|租户|组织|机构|公司|团队"
_ONLY = re.compile(rf"({_ROLE})(?:仅|只)(?:可(?:以)?|能|允许)({_READ})本({_SCOPE})的?(\w{{1,16}})")
_BELONGS = re.compile(rf"(本(?:{_SCOPE})|其他(?:{_SCOPE})|他人)的?(\w{{1,16}})")
_DIRECT = re.compile(rf"({_ROLE})({_MODAL})((?:主动)?(?:{_ACTION}))(\w{{1,18}})")
_WHEN = re.compile(rf"((?:若|如果|当)\w{{2,20}}),({_MODAL})((?:主动)?(?:{_ACTION}))(\w{{1,18}})")
_JOINED = re.compile(r"且|并|或|和|与|后|然后|同时|但|否则|若|仅|只|时|前|才|多个|除外|不含|除非|无需|不得|禁止|允许|能否|不支持|是否")
_CHANGE = re.compile(rf"(?:{_ACTION})(?!单|款|人|表|书|号|记录|日志|明细|状态|日期|时间)")
_BAD_ROLE = re.compile(r"不|未|无|非|禁止|允许|已|由|可|应|条件|假设|示例|所有|必要|必须|仅|只|任一|当|在|针对")
_ROLE_SCOPE = r"(企业|公司|部门|门店|组织|租户|机构|团队|学校|仓库)"
_DENY = r"(?:不得|不可(?:以)?|不能|不允许|禁止|无权)"
_FILE = r"((?:人事|员工|工资|业绩|采购|报销|客户|销售|财务|业务|项目|订单|患者|学生|考勤|薪资)?(?:档案|记录|报表|数据|清单|明细|名单|资料|文件|合同|订单|工资条))"
_SUPERVISOR = rf"本{_ROLE_SCOPE}的?(主管|经理|负责人|管理员|店长)"
_FILE_ACTION = rf"({_READ})"
_ORDINARY = r"(普通(?:员工|人员|用户|店员|成员|职员))"
_FILE_FIRST = re.compile(
    rf"{_FILE}的?{_FILE_ACTION}(?:权限)?(?:仅限|仅允许|只能由|仅由){_SUPERVISOR}(?:\2)?"
    rf"[,;]{_ORDINARY}{_DENY}\2(?:\1)?"
)
_FILE_BEFORE_ROLE = re.compile(
    rf"{_FILE}(?:仅限|仅允许|只能由|仅由){_SUPERVISOR}{_FILE_ACTION}"
    rf"[,;]{_ORDINARY}{_DENY}\4(?:\1)?"
)
_ACTOR_FIRST = re.compile(
    rf"(?:只有|仅允许|仅限|只允许|仅){_SUPERVISOR}(?:才(?:可(?:以)?|能)|可(?:以)?|能)?{_FILE_ACTION}{_FILE}"
    rf"[,;]{_ORDINARY}{_DENY}\3(?:\4)?"
)
_SUBMITTER = r"(?:普通员工|普通店员|普通成员|员工|店员|申请人|提交人|业务员|销售员)"
_LEADER = r"(?:主管|经理|负责人|店长|部门主管|团队负责人|部门经理)"
_DOCUMENT = r"(?:(?:出差|请假|调休|加班|报销|采购|付款|借款|用车|休假|离职)?申请单?|报销单|采购单|订单|工单)"
_TEAM = r"(?:部门|团队|公司|门店|机构|组织)"
_LIMIT = r"(?:只|仅)(?:能|可(?:以)?|允许)"
_SUBMISSION_PAIR = re.compile(
    rf"({_SUBMITTER}){_LIMIT}(查看|查询)本人提交的({_DOCUMENT}),"
    rf"({_LEADER})({_LIMIT}|可(?:以)?|允许|能)\2本({_TEAM})的?({_DOCUMENT})"
)
_SUBMISSION_VIEW = re.compile(
    rf"({_SUBMITTER}|{_LEADER})({_MODAL})(查看|查询)"
    rf"((?:本人|他人|其他人)提交的|(?:本|其他){_TEAM}的?)({_DOCUMENT})"
)
_OWNER = re.compile(
    r"((?:值班|请假|调休|加班|出差|采购|报销|借款|离职|用车|付款)?申请单?)"
    r"(?:只能由|仅能由|仅允许|只允许)(提交人|申请人)本人(撤回|撤销)"
)
_SUSPENDED = re.compile(
    r"(借书证|借阅证|会员卡|借阅卡|读者证|积分卡)(挂失|失效|冻结|停用)后,?"
    r"(持证人|持卡人)(?:禁止|不可|不能|不允许|不得)继续(借书|借阅|兑换积分|使用积分|消费)"
)


class Access(NamedTuple):
    actor: str
    verb: str
    record: str
    allowed: bool
    scope: str = ""
    condition: str = ""


def single_record(record: str) -> bool:
    """一个操作的一个对象。动作名可以是名词的一部分，例如退款明细。"""
    return record == "申请" or not (
        _JOINED.search(record) or _CHANGE.search(record) or re.search(r"不(?:能|可|再)|之外|以内|限制|用于|即可", record)
    )


def role_read(raw: str) -> tuple[Access, str] | None:
    if "本" not in raw or len(raw) > 160:
        return None
    text = compact(raw)
    if m := _FILE_FIRST.fullmatch(text):
        record, verb, scope, actor, denied = m.groups()
    elif m := _FILE_BEFORE_ROLE.fullmatch(text):
        record, scope, actor, verb, denied = m.groups()
    elif m := _ACTOR_FIRST.fullmatch(text):
        scope, actor, verb, record, denied = m.groups()
    else:
        return None
    return Access(actor, verb, record, True, scope=scope), denied


@pure_line
def submission_pair(raw: str) -> tuple[Access, Access, bool] | None:
    """员工的“只能”不传递给主管。允许后半句省略申请类型，但不能换成另一类型。"""
    if len(raw) > 150 or "本人提交" not in raw:
        return None
    if m := _SUBMISSION_PAIR.fullmatch(compact(raw)):
        actor, verb, record, leader, mode, scope, other = m.groups()
        if record == other or (other in ("申请", "申请单") and record.endswith(other)):
            return (Access(actor, verb, record, True, scope="人"),
                    Access(leader, verb, other, True, scope=scope), mode not in _ALLOW)
    return None


@pure_line
def personal_action(raw: str) -> Access | None:
    if len(raw) > 120:
        return None
    if "本人" in raw and (m := _OWNER.fullmatch(compact(raw))):
        return Access(m[2], m[3], m[1], True, scope="本人")
    if "继续" in raw and (m := _SUSPENDED.fullmatch(compact(raw))):
        if m[1].endswith("证") == (m[3] == "持证人"):
            return Access(m[3], m[4], m[1], False, condition=m[2])
    return None


def access(raw: str) -> Access | None:
    text = compact(raw)
    if m := _ONLY.fullmatch(text):
        actor, verb, scope, record = m.groups()
        claim = Access(actor, verb, record, True, scope=scope)
    elif m := _DIRECT.fullmatch(text):
        actor, modal, verb, record = m.groups()
        claim = Access(actor, verb, record, modal in _ALLOW)
    elif m := _WHEN.fullmatch(text):
        condition, modal, verb, record = m.groups()
        if _JOINED.search(condition.removesuffix("时").removeprefix("若")) or re.search(r"若非|假设|如果.+如果|示例|例如|建议|需要|暂定", condition):
            return None
        claim = Access("", verb, record, modal in _ALLOW, condition=condition)
    else:
        return None
    if claim.actor and (_BAD_ROLE.search(claim.actor) or _JOINED.search(claim.actor)):
        return None
    return claim if single_record(claim.record) else None


def ownership_checks(text: str) -> list[tuple[tuple[str, str], bool]]:
    """只有排他限制才展开另一侧。显式的归属可省略“的”，不丢角色和具体动作。"""
    if claims := submission_pair(text):
        author, leader, exclusive = claims
        result = [((author.actor, author.verb + who + "提交的" + author.record), own)
                  for who, own in (("本人", True), ("他人", False))]
        for record in dict.fromkeys((leader.record, author.record)):
            result.append(((leader.actor, leader.verb + "本" + leader.scope + record), True))
            if exclusive:
                result.append(((leader.actor, leader.verb + "其他" + leader.scope + record), False))
        return result
    if len(text) <= 150 and (m := _SUBMISSION_VIEW.fullmatch(compact(text))):
        actor, mode, verb, scope, record = m.groups()
        key = scope.replace("其他人", "他人") if scope.endswith("提交的") else scope.removesuffix("的")
        return [((actor, verb + key + record), mode in _ALLOW)]
    pair = role_read(text)
    a = pair[0] if pair else access(text)
    if not a or a.condition:
        return []
    if a.scope:
        result = [((a.actor, a.verb + prefix + a.scope + a.record), inside)
                  for prefix, inside in (("本", True), ("其他", False))]
        if pair:
            result.append(((pair[1], a.verb + a.record), False))
        return result
    if match := _BELONGS.fullmatch(a.record):
        scope, record = match.groups()
        return [((a.actor, a.verb + ("其他人" if scope == "他人" else scope) + record), a.allowed)]
    return []
