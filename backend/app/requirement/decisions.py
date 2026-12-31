"""可还原的条件与动作。限定词、否定词和分支必须通过完整匹配，缺失的反面保持未知。"""
import re
from typing import NamedTuple

from app.requirement.application_claims import REVIEW_BY, SMALL_COUNT, application
from app.requirement.decision_terms import INVERSE, Term, integer_range, plain, quantity, terms
from app.requirement.permissions import comparison_text


class Effect(NamedTuple):
    kind: str
    action: str
    actor: str = ""
    state: str = ""
    wording: str = ""


class Decision(NamedTuple):
    event: str
    logic: str
    criteria: tuple[Term, ...]
    match: Effect | None
    fallback: Effect | None

    @property
    def capacity_gate(self) -> bool:
        return bool(self.match and self.match.wording in ("停止", "暂停") and self.fallback)


_SUBMISSION = re.compile(r"([\w]{1,9})(提交|发起)([\w]{1,14})时,")
_TRANSFER = re.compile(r"先(?:交由?|由|送交)([\w]{1,12}?)(审核|复核|审批)")
_HEADER = re.compile(
    r"((?:[\w]{1,10}(?:申请|请求|订单|工单))?(?:提交|发起)后(?:先)?(?:执行|进行)自动(?:审核|审批)(?:规则)?):"
)
_ELSE = r"(?:否则|(?:任一(?:项|条件)?)?(?:未|不)满足(?:上述条件|以上条件|条件)?时|其余情况(?:下)?|其他情况(?:下)?)"
_OTHER = re.compile(rf"[,;。]{_ELSE},?")
_WRAPPED = re.compile(rf"(?<![；;。，,])\n(?={_ELSE})")
_ORPHAN = re.compile("^" + _ELSE)
_GAP = re.compile(r"[ \t]*(?:[。;；][ \t]*)?(?:\r?\n[ \t]*)?")
_NECESSARY = re.compile(r"(?:只有|仅当)(.{1,140}?)(?:时)?,?才(?:可|可以|能|允许)(自动通过|自动放行)")
_CAPACITY = re.compile(
    rf"(?P<condition>(?P<action>报名|预约|登记|预订|入场)人数(?P<relation>达到|超过)(?:[1-9]\d{{0,5}}|{SMALL_COUNT})人)"
    r"时,?(?P<stop>停止|暂停)(?P=action),"
    r"(?:未(?P=relation)时|否则),?仍(?:可|可以|允许)(?P=action)"
)
_REVIEW = re.compile(
    rf"(必须|须|需要|需|应当|应|无需|无须|不必|不用|不需要)?({REVIEW_BY})?"
    r"([\w]{0,14}?)(二次|再次|首次)?(审核|复核|审批)"
)
_PERMISSION = re.compile(
    r"(不允许|不可以|禁止|拒绝|不可|不能|不得|可以|可|允许)"
    r"((?:直接)?(?:提交|发货|出库|下单|支付|退款|领取|导出|申请|创建|撤销|办理|保存|发布|通过|提现|转账|使用)[\w]{0,10})"
)
_STATUS = re.compile(
    r"(自动(?:审核|审批)?通过(?:并且?|,)?)?(?:直接)?(?:进入|转入|转为|变为|状态(?:置为|变为|更新为))"
    r"([\w]{2,12}?)(?:状态)?((?:并)?等待人工(?:处理|审核|审批))?"
)
_MANUAL = re.compile(r"(?:转入?|进入|需要|需|由|等待|待)人工(审批|审核|处理|复核)")
_REVISED_AMOUNT = re.compile(r"(?:将|把)(.{2,42}?)(?:改为|调整为|变更为|改成)(.{2,28})")
_PREFIX = re.compile(r"^(?:如果|当|若)")
# 只以动作开头作为分界候选。条件内的“时”、处理人名称和“进入”仍需完整核对。
_ACTION = re.compile(r"[,]|时|则|可|允许|禁止|拒绝|不得|不能|不允许|不可以|需|须|必须|应|无须|无需|不必|不需要|"
                     r"不用|自动|先交|先由|先送交|直接|进入|转|状态|由|应当|免审|系统|等待|待人工|经")
_BRANCH = re.compile(r"^(?:时|的)?(?:,)?(?:则)?(?:系统)?")
_RISK = re.compile(r"示例|举例|例如|即使|可能|计划|建议|除外|除非|不一定|以外|例外|请确认|待确认|"
                   r"是否|仅限|视情况|不再|拟定|暂定|[\?？]|\d[\s,，]+\d|\n[ \t\r]*\n")
_CUE = re.compile(r"否则|未满足时|不满足时|同时满足|全部满足|任一项?满足|均满足")


def effect(text: str) -> Effect | None:
    text = _BRANCH.sub("", text)
    if (m := _TRANSFER.fullmatch(text)) and plain(m[1]):
        return Effect("review", m[2], m[1], wording="先交")
    if text in ("免审", "无需审批", "不用审批", "无需审核"):
        return Effect("exempt", "审核" if "审核" in text else "审批")
    if (m := _REVIEW.fullmatch(text)) and (m[1] or m[2]):
        duty, by, role, phase, verb = m.groups("")
        if ((role and not plain(role)) or (by and not role)
                or re.search(r"谁|何人|哪位|哪个|哪些|何种|某个|某位|待定|未知", role)
                or role in ("二次", "首次", "再次", "人工") or role.endswith(("经", "由"))):
            return None
        exempt = duty in {"无需", "无须", "不必", "不用", "不需要"}
        return Effect("exempt" if exempt else "review", phase + verb, role)
    if text in ("直接通过", "自动通过", "自动审核通过", "自动审批通过", "自动放行"):
        return Effect("auto", text)
    if m := _MANUAL.fullmatch(text):
        return Effect("manual", "人工" + m[1])
    if (m := _PERMISSION.fullmatch(text)) and plain(m[2]):
        return Effect("allow" if m[1] in ("可以", "可", "允许") else "deny", m[2], wording=m[1])
    if m := _STATUS.fullmatch(text):
        automatic, state, human = m.groups("")
        if (not plain(state) or re.search("自动|直接|等待|进入|系统|转入|转为|必须|并|立即|然后|同时|再|后|仍|已由", state)
                or automatic and human):
            return None
        return Effect("state", "自动通过" if automatic else human, state=state)
    return None


def _split_action(text: str):
    for m in _ACTION.finditer(text):
        if m.start() < 2:
            continue
        if outcome := effect(text[m.start():]):
            yield text[:m.start()].removesuffix("的"), outcome


def _complement(text: str, term: Term):
    if not term.unit:
        return None
    for head, result in _split_action(text):
        other = quantity(head) or quantity(term.field + head)
        if other and other == term._replace(op=INVERSE[term.op]):
            return result
    return None


def branch_tail(text: str) -> bool:
    return bool(has_branch_marker(text) and _ORPHAN.match(comparison_text(text)))


def has_branch_marker(text: str) -> bool:
    return bool(re.search(r"否则|满足|其他情况|其余情况", text))


def neighboring(gap: str) -> bool:
    return bool(gap and _GAP.fullmatch(gap))


def _related(a: Effect, b: Effect):
    if a == b:
        return False
    if {a.kind, b.kind} & {"allow", "deny"}:
        if a.kind in ("allow", "deny") and b.kind in ("allow", "deny"):
            return a.action.removeprefix("直接") == b.action.removeprefix("直接")
        return False
    if {a.kind, b.kind} == {"review", "exempt"} and a.actor and b.actor:
        return (a.actor, a.action) == (b.actor, b.action)
    return True


def decision(raw: str, *, include_single_review=False) -> Decision | None:
    if not 5 <= len(raw) <= 480 or not _ACTION.search(raw) or _RISK.search(raw):
        return None
    if "\n" in raw:
        raw = _WRAPPED.sub(",", re.sub(r"[ \t]*\r?\n[ \t]*", "\n", raw))
    text = comparison_text(raw).removesuffix("。")
    if re.search(r"\d,\d", text):
        return None
    if m := _NECESSARY.fullmatch(text):
        if parsed := terms(m[1]):
            return Decision("", *parsed, None, Effect("necessary", m[2]))
        return None
    event = ""
    if m := _HEADER.match(text):
        if not plain(m[1].split("提交")[0].split("发起")[0]):
            return None
        event, text = m[1], text[m.end():]
    elif (m := _SUBMISSION.match(text)) and plain(m[1]) and plain(m[3]):
        event, text = m[0][:-2], text[m.end():]
    text = _PREFIX.sub("", text)
    if "人数" in text and (m := _CAPACITY.fullmatch(text)):
        # 两端必须指同一操作，省略的第二个阈值仅在“未达到 / 未超过”与首句成对时沿用。
        term = quantity(m["condition"])
        if term and term.value > 0:
            return Decision(event, "all", (term,), Effect("deny", m["action"], wording=m["stop"]),
                            Effect("allow", m["action"], wording="仍可"))
        return None
    parts = _OTHER.split(text)
    if len(parts) > 2 or len(parts) == 2 and not parts[1]:
        return None
    body = parts[0]
    fallback = effect(parts[1]) if len(parts) == 2 else None
    if not fallback and len(parts) == 2:
        return None
    if (not include_single_review and not event and not fallback
            and (existing := application(raw)) and existing.kind in ("review", "exempt")):
        return None
    # “将…改为…”中，将不是金额字段的一部分。仅处理两支对同一角色和动作有明确相反要求的改动。
    if fallback and (revision := _REVISED_AMOUNT.fullmatch(body)):
        term, result = quantity(revision[1]), effect(revision[2])
        if (term and term.unit == "元" and term.field.endswith(("金额", "费用", "价款", "总价", "余额", "额度"))
                and not re.search(r"前述|上述|历史|原有|既有|某些|部分|指定|特定|相应|其他|另行|上一|该笔|此笔", term.field)
                and result and {result.kind, fallback.kind} == {"review", "exempt"}
                and result.actor and (result.actor, result.action) == (fallback.actor, fallback.action)):
            return Decision(event, "all", (term,), result, fallback)
        return None
    for conditions, result in _split_action(body):
        if parsed := terms(conditions):
            logic, criteria = parsed
            if fallback and not _related(result, fallback) or not fallback and not any(t.unit for t in criteria):
                return None
            return Decision(event, logic, criteria, result, fallback)
    # 同一句的两道数值条件只在单位、对象、阈值和等号归属完全互补时合并。
    if not fallback:
        for marker in re.finditer("[,;]", body):
            for condition, result in _split_action(body[:marker.start()]):
                term = quantity(condition)
                if not term or not (other := _complement(body[marker.end():], term)):
                    continue
                # “直接提交”与“先复核”只适用于同一提交事件和互补的两道条件。
                review, submit = (result, other) if result.kind == "review" else (other, result)
                referral = ("提交" in event and review.kind == "review" and review.wording == "先交"
                            and submit.kind == "allow" and submit.action == "直接提交")
                if referral or _related(result, other):
                    return Decision(event, "all", (term,), result, other)
    return None


def unclear_decision(raw: str) -> bool:
    """缺少单位、条件列表不全或存在未解析的例外时，不能把前半句送审。"""
    if branch_tail(raw):
        return True
    if len(raw) > 480 or not _CUE.search(raw):
        return False
    text = comparison_text(raw).removesuffix("。")
    if not re.search(r"[\d阈值]|额度|名单", text) or not re.search(
            r"审批|复核|审核|允许提交|禁止提交|自动通过|自动放行|免审", text):
        return False
    if "。" in text or re.search(r"[;](?!否则|(?:不|未)满足时|其他情况|其余情况|任一)", text):
        return False
    return integer_range(raw) is None and decision(raw) is None
