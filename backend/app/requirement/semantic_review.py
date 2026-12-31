"""Plan 102: deterministic, conservative business-expectation review.

Pure functions. No model calls or writes. A compatible-looking sentence is not
necessarily a verified rule: kind, evidence link, and verdict are independent.
Unsupported or ambiguous inputs stay unverified, never become implicit passes.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import NamedTuple
import re
import json
from unicodedata import normalize

from app.requirement import contract_intent, observable
from app.requirement.access_claims import access
from app.requirement.business_controls import control, not_decided, retired_statement
from app.requirement.analysis_reuse import pure_line
from app.requirement.application_claims import application
from app.requirement.calculation_rules import formula, formula_parts, unclear_calculation
from app.requirement.closing_contracts import linked_closing, recovery_tail
from app.requirement.decisions import branch_tail, decision
from app.requirement.decision_terms import integer_range
from app.requirement.execution_review import input_blockers
from app.requirement.ambiguity import changed_limit, _cn_to_float
from app.requirement.payment_terms import PAYMENT
from app.requirement.permissions import opposite_expected, roles_in
from app.requirement.temporal_claims import temporal
from app.requirement.event_effects import event_effect
from app.requirement.partial_claims import completes_partial
from app.requirement.lifecycle_policies import linked_lifecycle
from app.requirement.review_trials import review_policy
from app.requirement.write_policies import linked_write, write_policy
from app.requirement.event_policies import linked_event
from app.requirement.condition_matrix import pair_status
from app.requirement.explicit_contracts import pending_qualification, contract_setting, explicit_contract, mask_contract_labels
from app.requirement.independent_clauses import conflicting_settings, detached_contract, independent_parts
from app.requirement.permission_tables import whole_matrix
from app.requirement.source_scope import (
    CONSEQUENCE, EXAMPLES, NEXT_VERSION, SCOPE_LIMIT, SCOPE_QUESTION, continued, inside_quoted_text,
    mask_status, paragraph_layout, restricted_ranges,
)

POLICY_VERSION = 2
_EXAMPLE = re.compile(r"^(?:" + "|".join(EXAMPLES) + ")[：:]")
_CURRENT = re.compile(r"现状|现有系统|旧系统|曾经|^过去(?!\d|[零一二三四五六七八九十几两])|上(?:一|个)版本|仍(?:然)?(?:允许|可|支持)|(?:当前|目前)(?!(?:订单|账户|业务)?(?:状态)?(?:应当|应禁止|必须|须))|原来|旧版|历史上|存在.{0,12}风险|目前.*(?:仍然|仍允许)")
_INFERRED = re.compile(
    rf"建议|推测|假设|可考虑|推断|预计|猜测|(?:下期|{NEXT_VERSION}|未来考虑)|计划(?:进入|转为|设为|开放|上线|支持|新增|接入)|"
    r"^(?:[-*•]\s*|\d{1,3}[、.)]\s*)?(?:拟(?:在|于|每|将|定|增加|支持)|希望|打算|"
    r"(?:用户|客户|客服)(?:反馈|表示|反映|提到)|计划\s*(?:每|在|于|连续|取消|支付|付款|退款|申请|提交|审核|调整|改为))"
)
_UNCLEAR = re.compile(r"待确认|待定|待明确|未明确|未说明|是否|另行规定|[?？]")
_CONDITIONAL = re.compile(r"特批|例外|除外|除非|仅在|如果|当.*时|但|否则|审批|授权")
_OBSERVABLE = re.compile(
    r"^(?:审批|审核)通过(?:时|后)[，,]?释放(?:该|本)?订单(?:该)?(?:实际)?占用的库存池名额$|"
    r"^取消成功后\s*释放名额$|"
    r"^(?:支付|付款)后\s*\d{1,7}(?:\.\d{1,4})?\s*(?:秒钟?|分钟|小时|天)内可(?:取消|撤销)(?:订单)?$|"
    r"^提交(?:成功)?后\s*发送通知$|"
    r"(?:审批|审核|申请)(?:通过|成功)后(?:立即|实时)?扣减(?:额度|余额)|"
    r"(?:驳回|撤回|取消)(?:时|后)[，,]?(?:额度|余额)(?:实时|立即)?退回|"
    r"中断后可(?:以)?从断点(?:续跑|恢复)|(?:进入|转为|设为)待核对状态|"
    r"状态由[^，,；;。]{1,16}转为[^，,；;。]{1,16}[，,]系统按|"
    r"保存后作为.{1,16}快照|仅对.{1,20}生效|根据(?:审核|审批)结论点击|"
    r"仅可(?:查询|查看|导出)|填写必填|(?:手动|必须)必选|仅支持.{0,16}(?:查看|查询|导出)|默认(?:保留在|留在|归属|归还给)"
)
# 只把“历史”作为数据对象处理，历史版本、问题说明和历史上发生的行为仍不入选。
_HISTORICAL_DATA = re.compile(
    r"(?:[\w ]{1,20}生效后,历史[\w ]{1,18}记录保留,查询时按时间点返回当时的[\w ]{1,18}|"
    r"[\w ]{1,18}变更不影响已[\w ]{1,12}完成的历史[\w ]{1,18}数据)$"
)
_TARGET = re.compile(r"需(?:批量|同步|手动|自动)|扣除|不退款|先(?:支)?付定金|付全款|生成订单|手动同步|禁止|不得|不支持|不允许|不可|不能|无法|不超过|不少于|允许|有权|准许|可以|必须|应当|应|实现|杜绝|改造后|自动|每|至少|最多|须|才能|只能|拒绝|大于|小于|不低于|不得低于|不高于|状态(?:为|变为|保持)")
_CLAUSE = re.compile(r"[^。；;\n]+")
_TRANSITION = re.compile(r"(?=改造后|优化后|调整后|计划改为|今后|未来(?!日期)|新规则[：:])")
_NEG = re.compile(r"不允许|不支持|不可以|不得|禁止|不能|不可|无权|无法")
_POS = re.compile(r"允许|支持|可以|有权|准许|可(?!能|用|见|靠|选|疑)")
_PERIOD = re.compile(r"每(?P<n>[0-9零一二两三四五六七八九十百]+(?:\.[0-9]+)?)?(?P<u>小时|分钟|秒|天|日)(?P<count>[0-9零一二两三四五六七八九十百]+)?次?")
_TAIL = re.compile(r"[。；;，,\s]+")
_TIME_UNITS = {"小时": 3600, "分钟": 60, "秒": 1, "天": 86400, "日": 86400}


def _normalized(text: str) -> str:
    return normalize("NFKC", text or "").strip()


def _compact(text: str) -> str:
    return _TAIL.sub("", _normalized(text))


# “当前租户”限定对象，“当前仍可”陈述现状。仅在分类副本上消歧，证据保留原词。
_SUBJECT = re.compile(
    r"当前(?=(?:选中|选定|所选)(?:的)?(?!仍)|(?:航次|航段|船舶|游轮|仓库|房型|客户|用户|操作员|租户|登录人|处理人|负责人|审批人|订单|记录|行|页面?|项目|账号|账户|选中项|门店|部门|组织|工单|合同|班次)(?!仍)|(?:版本|系统)(?:须|需要|应当|必须|不得))"
)

# 仅用于判断语义，不改证据文字和偏移。“当前仍可”与“自动带出当前船舶”有不同含义。
_SELECTED_OBJECT = re.compile(
    r"(?<=[将由按对])当前(?=(?:审批)?(?:节点|环节|终端)(?:的|能力|[，,]|$))|"
    r"(?<=用户)当前(?=终端能力)|(?<=记录)当前(?=(?:审批)?(?:节点|环节|终端)的)|"
    r"(?<=确认)当前(?=(?:审批)?(?:节点|环节|终端)的)|(?<=展示)当前(?=价格)|"
    r"(?<=订单)当前(?=(?:实际)?占用的(?:库存池|资源池|名额|房间|床位))|"
    r"(?<=仅对)当前(?=(?:选中|选定|所选)(?:的)?[\u4e00-\u9fff]{1,10}(?:即时|立即)?生效)|"
    r"(?<=维护)当前(?=(?:选中|选定|所选)(?:的)?[\u4e00-\u9fff]{1,12}的)|"
    r"(?<=自动带出)当前(?=[\u4e00-\u9fff]{1,8}(?:$|[，,；;。]))"
)
_FIELD_TIP = re.compile(r"[（(]建议(?:标明|标注|注明)[^，,()（）]{1,8}(?:便于|方便)(?:识别|辨识|区分|辨认)[，,]如[^()（）]{1,100}[）)]")


_DIRECT_CONSTRAINT = re.compile(r"只能|仅(?:可|能|限|允许)|必须|须|不得|禁止|不可|不允许|应当|强制")


def classification_text(text: str, *, outline: bool = False) -> str:
    text = mask_contract_labels(text)
    # 只对完整的当前要求消歧。现状描述、旧要求和附带例外不改分类，偏移与引文保留。
    if text.startswith("当前") and integer_range(text):
        text = "本期" + text[2:]
    # 两侧动作、人数和比较关系均对齐时，“仍可”表示另一侧获准，不单指历史行为。
    if "仍" in text:
        if "人数" in text and (rule := decision(text)) and rule.capacity_gate:
            text = text.replace("仍", "则")
        elif "补充" in text and (effect := event_effect(text)) and effect.kind == "annotation":
            text = text.replace("仍", "还")
    # 评审允许列出候选陈述。进入验证链时只对含明确约束的业务对象消歧。
    if outline or (_DIRECT_CONSTRAINT.search(text) and not re.search(r"仍|曾|现状|下期|原本|旧版|目前|过去|未来|计划", text)):
        text = _SUBJECT.sub("该", text)
    text = _SELECTED_OBJECT.sub("该", text)
    if "必填" in text and not re.search(r"例外|绕过|不允许|禁止|权限|无需|允许|是否|待定|变更", text):
        text = _FIELD_TIP.sub("◇", text)
    return contract_intent.mask_boolean_names(mask_status(text))


_VALIDATION = re.compile(
    r"[\u4e00-\u9fff]{2,18}(?:必须|需要|需)(?:校验|完成|满足)([两二三四五六七八九2-9])(?:项(?:内容|条件)?|件事|个条件)[：:]([^。\n]+)"
)
_SEPARATOR = re.compile(r"。[ \t]*(?:\r?\n[ \t]*)?")
_FAILURE = re.compile(r"任一(?:校验|条件)(?:不通过|不满足|失败)(?:则|时[，,]?(?:系统)?)(?:阻断|拒绝)[^。；;\n]{1,48}")


def _validation_bounds(text: str) -> tuple[int, int | None]:
    """返回已核实清单的结束位置及其失败后果的起点，两者均按原文计。"""
    head = _VALIDATION.match(text)
    if not head:
        return 0, None
    fields = re.split(r"[；;]", head[2])
    if len(fields) != _cn_to_float(head[1]) or not all(
        re.search(r"不早于|不晚于|存在|已配置且生效|未重复|^[\w ]{1,32}下无[\w ]{1,32}$", field) for field in fields
    ):
        return 0, None
    if needs_clarification(head[0]) or re.search(r"无需|暂不|不需|下期|未来|计划|可能|例如|旧系统|暂定|未定", head[0]):
        return 0, None
    sep = _SEPARATOR.match(text, head.end())
    tail = _FAILURE.match(text, sep.end()) if sep else None
    # “任一条件不满足时”依赖刚核实的整份清单。单独审核后半句会把它误作孤立分支。
    if tail and not needs_clarification(text[:tail.end()]):
        return tail.end(), tail.start()
    return head.end(), None


def validation_span(text: str) -> int:
    """列举的谓语受前面的“需校验 N 项”约束。孤立的“已配置”不能据此变为目标。"""
    return _validation_bounds(text)[0]


_NODES = re.compile(
    r"([\w ]{1,18}流程)(?:包含|包括)([\w 、]{3,160}?)([两二三四五六七八九十2-9]|10)个必经节点[，,]"
    r"任一节点未完成(?:不得|不能|禁止)([\w ]{1,12})"
)


class NodeRule(NamedTuple):
    flow: str
    nodes: list[str]
    action: str


def mandatory_nodes(text: str) -> NodeRule | None:
    """清单必须与声明的数量一致，重名也不能当成不同节点。"""
    m = _NODES.fullmatch(text.strip().rstrip("。"))
    if not m:
        return None
    nodes = [name.strip() for name in m[2].split("、")]
    valid = all(nodes) and len(set(nodes)) == len(nodes) == _cn_to_float(m[3])
    return NodeRule(m[1], nodes if valid else [], m[4])


_EXCEPTION = re.compile(
    r"(?:[-*•·▪]|\d+[、.)])?(?:例外:)?(?:但|其中)?[\w·、()]{1,64}"
    r"(?:除外|不受(?:此|该|上述)限制|(?:仍然?|不|也)?(?:计入|占用?)"
    r"(?:上述|该|本次|申请|提交|每日|当日)?(?:次数|名额|限额|配额))$"
)


def exception_candidate(text: str) -> bool:
    """Include questions when checking whether the previous quote would be incomplete."""
    line = re.sub(r"\s+", "", _normalized(text)).rstrip("?")
    return bool(_EXCEPTION.fullmatch(line))


def explicit_exception(text: str) -> bool:
    """A short, explicit qualifier may extend a target. Never promote a question."""
    return bool(exception_candidate(text) and not needs_clarification(text)
                and not re.search(r"暂定|可能|假定|预计|下期|例如|不除外|能否|或许|未定|不确定", text))


def classify_clauses(text: str) -> list[dict]:
    """Preserve exact offsets and treat mixed/unknown clauses conservatively."""
    if not isinstance(text, str):
        return []
    if parts := independent_parts(text):
        return [dict(kind="clarify" if needs_clarification(p.quote) else "target",
                     start=p.start, end=p.end, quote=p.quote) for p in parts]
    if (formula(text) or explicit_contract(text)) and not needs_clarification(text):
        quote = text.strip().removesuffix("。")
        start = text.index(quote)
        return [dict(kind="target", start=start, end=start+len(quote), quote=quote)]
    result = []
    validation_end, failure_start = _validation_bounds(text)
    for match in _CLAUSE.finditer(text):
        raw = match.group()
        boundaries = {0, len(raw), *(m.start() for m in _TRANSITION.finditer(raw))}
        if duty := contract_intent.duty_start(raw.strip()):
            boundaries.add(len(raw) - len(raw.lstrip()) + duty)
        offsets = sorted(boundaries)
        for a, b in zip(offsets, offsets[1:]):
            segment = raw[a:b]
            quote = segment.strip(" ，,\t")
            if not quote:
                continue
            start = match.start() + a + segment.index(quote)
            # 仅完整落在已核验后果上的子句沿用清单上下文。位置和引文仍指向子句本身。
            bound_failure = start == failure_start and start + len(quote) == validation_end
            value = classification_text(_normalized(text[:validation_end] if bound_failure else quote))
            kinds = []
            if _UNCLEAR.search(value) or not_decided(value) or retired_statement(quote) or contract_intent.unresolved(value):
                kinds.append("clarify")
            if _CURRENT.search(value) or _EXAMPLE.search(value) or contract_intent.overview(value):
                kinds.append("current")
            if _INFERRED.search(value):
                kinds.append("inferred")
            following = result and result[-1]["kind"] == "target" and explicit_exception(value)
            history = _HISTORICAL_DATA.fullmatch(value) or observable.recheck(observable.compact(value))
            wrapped = continued(segment.strip()) and bool(re.match(r"[ \t]*\r?\n[ \t]*\S", text[match.end():]))
            if not kinds and (following or wrapped or history or start < validation_end or _TARGET.search(value)
                              or _OBSERVABLE.search(value) or observable.explicit_result(value) or application(value) or formula(value)
                              or re.search(r"(?:无须|无需|不需要|不必|不用|需).{0,15}(?:审批|审核|复核)|免审$", value)
                              or _permission(value) or access(value) or temporal(value) or contract_intent.explicit_action(value)):
                kinds.append("target")
            kind = kinds[0] if len(kinds) == 1 else "clarify"
            # A conjunction around contrasting clauses without an explicit new-state
            # marker cannot prove which branch is target.
            if kind == "target" and not history and re.search(r"现状|旧版|历史|目前(?!应当|必须|禁止|不得)", value):
                kind = "clarify"
            result.append({"kind": kind, "start": start, "end": start+len(quote), "quote": quote})
    return result


def _number(text):
    if not text:
        return Decimal(1)
    try:
        return Decimal(text)
    except InvalidOperation:
        number = _cn_to_float(text)
        return Decimal(str(number)) if number is not None else None


def _period(text: str):
    value = _compact(text).replace("每半小时", "每30分钟")
    matches = list(_PERIOD.finditer(value))
    if len(matches) != 1 or re.search(r"整点|工作日|内完成|以内|窗口|最多|至少", value):
        return None
    match = matches[0]
    interval, count = _number(match["n"]), _number(match["count"])
    if interval is None or count is None or interval <= 0 or count <= 0:
        return None
    action = value[:match.start()] + value[match.end():]
    trailing = re.search(r"([0-9零一二两三四五六七八九十百]+)次$", action)
    if trailing:
        if match["count"]:
            return None
        count = _number(trailing.group(1))
        if count is None or count <= 0:
            return None
        action = action[:trailing.start()]
    if not action or not re.search(r"同步|刷新|轮询|检查|发送|执行|更新|清理|统计|备份", action):
        return None
    return (action, interval * _TIME_UNITS[match["u"]], count, "calendar" if match["u"] in ("天","日") else "interval")


def _permission(text: str):
    value = _compact(text)
    if not value or _CONDITIONAL.search(value):
        return None
    roles = tuple(sorted(set(roles_in(value)) | set(re.findall(r"客服|财务人员|审核员|外部访客|访客|员工",value))))
    # Resolve overlapping role literals (外部访客 versus 访客).
    roles=tuple(role for role in roles if not any(role!=other and role in other for other in roles))
    if len(roles) != 1:
        return None
    # Strip one denial before looking for affirmative markers, avoiding the
    # "允许" substring of "不允许". Compound permissions require review.
    neg = list(_NEG.finditer(value))
    remainder = _NEG.sub("", value)
    pos = list(_POS.finditer(remainder))
    if len(neg) + len(pos) != 1:
        return None
    action = _POS.sub("", remainder).replace(roles[0], "", 1)
    # Narrow synonym normalization; do not conflate processing a request with
    # initiating it or receiving funds.
    action = action.replace("主动发起", "主动")
    action = re.sub(r"主动退(尾款|定金)$", r"主动\1退款", action)
    if len(action)<2 or action in ("操作","处理","执行","使用"):
        return None
    if "退款" in action and "主动" in action:
        # Product, actor, action, initiation mode and remaining scope all matter.
        products = tuple(re.findall(r"尾款|定金|期票|门票|订单", action))
        rest = re.sub(r"尾款|定金|期票|门票|订单|主动|退款", "", action)
        if len(products) == 1 and not rest:
            return (roles[0], products[0], "主动退款"), not bool(neg)
    return (roles[0], action), not bool(neg)


@pure_line
def needs_clarification(text: str) -> bool:
    value = classification_text(_normalized(text))
    return (any(marker.search(value) for marker in (_CURRENT, _INFERRED, _UNCLEAR, _EXAMPLE))
            or not_decided(value) or retired_statement(text) or contract_intent.unresolved(value) or contract_intent.overview(value))


def quote_preserves_scope(raw: str, quote: str, *, restricted: list[tuple[int, int]] | None = None) -> bool:
    """Uniqueness alone is insufficient. Do not detach a negation, actor,
    condition or exception, even for manually reclassified evidence.
    """
    start = raw.find(quote) if quote else -1
    if start < 0 or raw.find(quote, start + 1) >= 0:
        return False
    end = start + len(quote)
    layout = paragraph_layout(raw)
    # 只在原文中定位引用。不能由整理后的文字“造出”原文中不存在的新引文。
    if layout != raw:
        if raw[start:end] != layout[start:end]:
            return False
        raw = layout
    if not whole_matrix(raw, start, end):
        return False
    if restricted is None:
        restricted = restricted_ranges(raw)
    if any(a < end and start < b for a, b in restricted) or inside_quoted_text(raw, start, end):
        return False
    if continued(quote) or CONSEQUENCE.match(quote) or recovery_tail(quote) or branch_tail(quote):
        return False
    before = raw[max(0, start - 320):start]
    if "\n" in before and not before.rsplit("\n", 1)[1].strip():
        prior = re.split(r"[。；;！？?\n]", before.rstrip())[-1]
        if continued(prior) or continued(re.split(r"[：:]", prior.rstrip("：:"))[-1]):
            return False
    # 同一组分支的后半句也不能独立授权。只看紧邻的完整句，不跨章节。
    prior_statement = re.search(r"(?:^|[。；;\n])([^。；;\n]{1,220})[。；;][ \t]*(?:\r?\n[ \t]*)?$", before)
    if prior_statement and (linked_event(prior_statement[1], quote) or pair_status(prior_statement[1], quote)
                            or linked_lifecycle(prior_statement[1], quote) or linked_write(prior_statement[1], quote)):
        return False
    prior_clause = re.search(r"(?:^|[。；;\n])([^，,。；;\n]{1,90})[，,][ \t]*$", before)
    if prior_clause and linked_write(prior_clause[1], quote):
        return False
    # A historical citation ending before an explicit exception no longer
    # proves the unrestricted rule. Do not mutate the saved quote or verdict.
    suffix = raw[end:end+180]
    # 不让历史单据截取完整决策的前半句。空段、章节与下一条列表不能提供后件。
    tail = re.match(r"^[^\S\r\n]*[。，,；;]?[^\S\r\n]*(?:\r?\n[^\S\r\n]*)?([^\s。；;][^。；;\r\n]*)", suffix)
    if tail and (completes_partial(quote, tail[1]) or pending_qualification(quote, tail[1])):
        return False
    if (tail and not re.match(r"[-*•·▪]|\d", tail[1]) and branch_tail(tail[1])
            and decision(quote, include_single_review=True)):
        return False
    if detached_contract(raw[max(0, start - 8192):start], quote, raw[end:end + 8192]):
        return False
    if contract_intent.incomplete_fields(quote, suffix) or contract_intent.deferred(suffix):
        return False
    qualifier = re.match(r"^(?:[。；;\s]+)(?:(?:待确认|待澄清|待讨论)[：:]\s*)?([^。；;\n]+)", suffix)
    if qualifier and (exception_candidate(qualifier[1]) or SCOPE_QUESTION.fullmatch(qualifier[1].strip())
                      or SCOPE_LIMIT.fullmatch(qualifier[1].strip()) or CONSEQUENCE.match(qualifier[1].strip())
                      or linked_closing(quote, qualifier[1])):
        return False
    # Bound the surrounding scan. Keep text offsets in the original document.
    left = re.split(r"[。；;！!?？\n]", raw[max(0, start-240):start])[-1].rstrip(" \t*")
    right = re.split(r"[。；;！!\n]", raw[end:end+240])[0].lstrip(" \t*")
    if quote.rstrip().endswith(("。", "；", ";", "！", "!")):
        right = ""
    if re.fullmatch(r"\s*(?:[-*]|\d+[.、)）])", left):
        left = ""
    # 同一条带条件的操作约定不能只截取停办、旧单处理或写入结果。
    if left.endswith(("，", ",")) or right.startswith(("，", ",")):
        statement = left + quote + right
        if control(statement) or write_policy(statement) or review_policy(statement):
            return False
    # 历史引文也只能沿当前完整句认可的边界拆开。连接词本身不能解除条件。
    if right.startswith(("，", ",")):
        following = re.match(r"^[^。！？!?\n]{0,1000}[。\n][ \t]*(?:\r?\n[ \t]*)?([^。；;\n]+)", raw[end:end+1200])
        if following:
            scope = following[1].strip()
            if SCOPE_LIMIT.fullmatch(scope) or SCOPE_QUESTION.fullmatch(scope) or exception_candidate(scope):
                return False
    if re.search(r"[,，][ \t]*(?:同时|另外|此外)[ \t]*[,，]?$", left) or (
            left.endswith(("，", ",")) and re.search(r"(?:未确认|除非|仅当|仅在|不做|如果)", left)):
        start_line = max(raw.rfind(c, max(0, start-1001), start) for c in "。！？?!\n") + 1
        line = re.split("[。！？?!\n]", raw[start_line:start_line+1001], maxsplit=1)[0]
        if len(line) > 1000:
            return False
        if not any(start_line + p.start == start and p.quote == quote for p in independent_parts(line)):
            return False
        left = ""
    if left and left[-1] not in "，,、：:（(【[「“|" and not _TRANSITION.match(quote):
        return False
    if right and right[0] not in "，,、）)】]」”|":
        return False
    previous = re.split("[，,、：:]", left.rstrip("，,、：:"))[-1].strip()
    qualifier = r"^(?:若|如果|只有|除非|仅当|仅限|当.+时|禁止|不得|不允许)|(?:时|情况下|前提下|通过后|除外|仅限|不支持|不允许|禁止)$"
    if (previous and not _TRANSITION.match(quote)
            and (needs_clarification(previous) or re.search(qualifier, previous))):
        return False
    exception = (r"^[，,、）)]*\s*(?:但|除非|除.+外|仅限|前提|例外|否则|需先|还是|"
                 r"存在.{0,12}风险|(?:实际)?以.{1,30}为准|每.{1,8}仅)")
    return not re.search(exception, right)


def _impossible_amount(value: str) -> bool:
    # Compare a conjunction only when a single named amount and two
    # hard bounds are present. A range with both ends inclusive can be a point.
    bounds = re.fullmatch(
        r"(?:退款金额|余额|定金|尾款|金额)(?:必须|应)?"
        r"(大于|不少于|不低于)(\d+(?:\.\d+)?)(元|分)"
        r"(?:[，,]?且|[，,]但?)"
        r"(?:必须|应)?(小于|不得高于|不高于|不超过)(\d+(?:\.\d+)?)(元|分)", value)
    if not bounds:
        return False
    lower = Decimal(bounds[2]) * (100 if bounds[3] == "元" else 1)
    upper = Decimal(bounds[5]) * (100 if bounds[6] == "元" else 1)
    return lower > upper or (lower == upper and (bounds[1] == "大于" or bounds[4] == "小于"))


def _ambiguous_claim(text: str) -> bool:
    """A verbatim copy of a contradiction cannot establish a valid target."""
    if conflicting_settings(text):
        return True
    if observable.invalid_calendar(text) or ((nodes := mandatory_nodes(text)) and not nodes.nodes):
        return True
    value = re.sub(r"\s+", "", _normalized(text)).strip("。；;")
    if (re.search(r"每[^。；;]*?(?:[-−]\d+(?:\.\d+)?|\d+\.\d+)次", value)
            or _impossible_amount(value)):
        return True
    parts = re.split(r"[，,；;。]|同时|并且", value)
    if len(parts) < 2:
        return False
    seen = {}
    for part in parts:
        claim = part.lstrip("且也")
        if not claim or _CONDITIONAL.search(claim):
            continue
        permission = _permission(claim)
        period = _period(claim)
        state = re.fullmatch(r"(.+?(?:成功|通过|完成|驳回)后)(?:系统)?状态(?:变为|为|保持)(.+)", claim)
        payment = PAYMENT.fullmatch(claim)
        if permission:
            key, result = ("permission", permission[0]), permission[1]
        elif period:
            key, result = ("period", period[0]), period[1:]
        elif state:
            key, result = ("state", state[1]), state[2]
        elif payment:
            key, result = ("payment", payment[1]), payment[3]
        else:
            continue
        if seen.setdefault(key, result) != result:
            return True
    return False


def _manual_ranges(requirement, evidence, clauses):
    """按同一版本的原文区间对照人工意见。分组变化时不扩大授权或漏掉旧限制。"""
    meta = (requirement.meta or {}).get("semantic_review") or {}
    overrides = meta.get("manual_classifications") or {}
    if not overrides:
        return
    if not isinstance(overrides, dict):
        yield 0, len(evidence.quote), "clarify"
        return
    prefix = f"{evidence.id}:"
    scoped = [(key[len(prefix):], value) for key, value in overrides.items()
              if isinstance(key, str) and key.startswith(prefix)]
    if not scoped:
        return
    snapshots = meta.get("source_classifications") or []
    if not isinstance(snapshots, list):
        yield 0, len(evidence.quote), "clarify"
        return
    saved = [row for row in snapshots
             if isinstance(row, dict) and row.get("evidence_id") == evidence.id]
    previous = saved[0].get("clauses") if len(saved) == 1 else None
    original = clauses if not saved else previous if isinstance(previous, list) else []
    positions = {str(row["start"]): row for row in original
                 if isinstance(row, dict) and type(row.get("start")) is int}
    fingerprint = digest(evidence.quote)
    for key, edit in scoped:
        old = positions.get(key, {})
        start, end = old.get("start"), old.get("end")
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(evidence.quote):
            # 已有人工记录却找不到原始区间时，不推断它属于哪一段。
            yield 0, len(evidence.quote), "clarify"
            continue
        valid = (isinstance(edit, dict) and edit.get("document_version_id") == requirement.document_version_id
                 and edit.get("evidence_id") == evidence.id and edit.get("clause_start") == start
                 and edit.get("evidence_digest") == fingerprint
                 and edit.get("kind") in ("target", "current", "inferred", "clarify")
                 and evidence.quote[start:end] == old.get("quote"))
        yield start, end, edit["kind"] if valid else "clarify"


def audited_clauses(requirement, evidence):
    clauses = classify_clauses(evidence.quote)
    if not clauses:
        return
    decisions = list(_manual_ranges(requirement, evidence, clauses))
    for clause in clauses:
        a, b = clause["start"], clause["end"]
        matches = {kind if (a, b) == (start, end) or kind in ("current", "inferred") else "clarify"
                   for start, end, kind in decisions if start < b and a < end}
        if not matches:
            yield clause, None
        elif len(matches) == 1:
            yield clause, matches.pop()
        else:
            yield clause, "clarify"


def evidence_kind(requirement, evidence) -> str:
    """Manual edits are scoped to one unchanged clause of this version."""
    kinds = {edit or clause["kind"] for clause, edit in audited_clauses(requirement, evidence)}
    if len(kinds) == 1 and kinds <= {"current", "target", "inferred", "clarify"}:
        return kinds.pop()
    return "clarify"


def evidence_index(rows):
    return {row["evidence_id"]: (digest(row["quote"]), row["scope_digest"])
            for row in rows if row.get("kind") == "target" and row.get("scope_digest")}


def linked_context(row):
    context = {"evidence_verified": True, "scope_digest": row.get("scope_digest")}
    if "kind" in row:
        context["evidence_kind"] = row["kind"]
    return context


def _denied_refund_outcome(permission, outcome):
    """Accept a refused attempt only with the same role/product and no application."""
    if not permission or permission[1] or len(permission[0]) != 3:
        return False
    role, product, action = permission[0]
    if action != "主动退款":
        return False
    actor, item = re.escape(role), re.escape(product)
    attempt = rf"{actor}(?:端)?(?:主动退{item}|主动(?:发起)?{item}退款|{item}主动退款)"
    no_entry = rf"{actor}(?:端)?不提供{item}主动退款入口或点击退款时"
    return bool(re.fullmatch(
        rf"(?:{attempt}|{no_entry})被(?:系统)?(?:拒绝|拦截)(?:系统)?不(?:生成|创建)退款(?:单|申请)(?:也?不进入退款流程)?",
        outcome))


def _conversion_matches(expected, actual, context):
    """Require the trigger, old and new states together. Extra effects remain unverified."""
    if not re.fullmatch(r"(?:特殊情况)?\(?航次被征用\)?(?:时|需|时需)?批量转换订单[:：]?取消旧订单[、并]?生成新订单", expected):
        return False
    description = _compact(context.get("description", ""))
    scope = r"(?:针对)?(?:被征用的航次|航次被征用)(?:时|后)?(?:执行)?[「“]?批量转换订单[」”]?(?:操作)?"
    if not re.fullmatch(scope + r"(?:系统对涉及订单统一取消旧订单并生成新订单)?", description):
        return False
    return bool(re.fullmatch(
        r"(?:批量转换成功)?(?:受影响的)?旧订单(?:状态变为)?已取消(?:同时|并)?(?:为对应业务)?生成新订单(?:返回转换成功结果)?",
        actual))


def assess_expectation(source: str, evidence: str, candidate: str, context: dict | None = None) -> dict:
    """Assess one independently scoped source / candidate pair.

    The caller must verify project/document/rule revision and provide a current
    exact quote. Context can explicitly mark linkage invalid or ambiguous.
    Never infer a verified link from a title.
    """
    context = context or {}
    result = {"policy_version": POLICY_VERSION, "kind": "clarify", "link": "unverified",
              "verdict": "uncertain", "eligible": False, "findings": []}
    def finding(code, reason, verdict="uncertain"):
        result["verdict"] = verdict
        result["findings"].append({"code": code, "reason": reason})
        return result
    if not all(isinstance(s, str) and s.strip() for s in (source, evidence, candidate)):
        return finding("SCOPE_UNCLEAR", "缺少规则、原文证据或可观察预期")
    if (context.get("link_valid", True) is not True
            or (source.count(evidence) != 1 and context.get("evidence_verified") is not True)):
        return finding("SOURCE_UNVERIFIED", "原文证据未唯一定位或范围已变更")
    # 未经过上游定位时，短引文即使只出现一次，也可能来自明确排除的章节。
    # 上游已核验的 source 可能是提取后的规则描述，不能将它当作文档再定位。
    if source != evidence and context.get("evidence_verified") is not True and not quote_preserves_scope(source, evidence):
        return finding("SOURCE_UNVERIFIED", "引文与上下文的适用范围不一致，请按完整原文核对")
    result["link"] = "verified"
    result["evidence_digest"] = digest(evidence)
    result["scope_digest"] = context.get("scope_digest")
    clauses = classify_clauses(evidence)
    kinds = {c["kind"] for c in clauses}
    if "evidence_kind" in context:
        kinds = {context["evidence_kind"]}
    if len(kinds) != 1:
        return finding("SOURCE_KIND_UNCLEAR", "证据包含多类语义，需拆分子句")
    kind = kinds.pop()
    result["kind"] = kind
    if kind == "current":
        return finding("CURRENT_BEHAVIOR_AS_EXPECTED", "证据描述现状问题而非期望行为")
    if kind != "target":
        return finding("SOURCE_KIND_UNCLEAR", "证据未明确为目标要求")
    actual, expected = _compact(candidate), _compact(evidence)
    if context.get("evidence_verified") and _compact(source) != expected:
        # The extraction itself can be wrong even if the point copies the quote.
        if needs_clarification(source) or assess_expectation(evidence, evidence, source)["verdict"] == "conflict":
            return finding("RULE_SOURCE_CONFLICT", "提取规则与原文冲突或尚未确认，请先核实规则")
    for text in dict.fromkeys((source, evidence, candidate)):
        # 需在压缩标点之前判断，分号可能区分多个算式或附带取整约定。
        if unclear_calculation(text):
            return finding("SCOPE_UNCLEAR", "请确认公式的完整条件、字段和取整方式")
        if _ambiguous_claim(text):
            return finding("SCOPE_UNCLEAR", "同一条件下存在矛盾或次数无效，请拆分核实后再确认")
        if re.search(r"\d[,\s]+\d", _normalized(text)):
            return finding("SCOPE_UNCLEAR", "数值中包含分隔符，需确认实际数值")
        compact = _compact(text)
        if re.search(r"(?:不得|不允许|不能|不可|禁止|并非)不|并非禁止|并非不得", compact):
            return finding("SCOPE_UNCLEAR", "双重否定需确认实际权限方向")
        if re.search(r"每(?:0+(?:\.0+)?|零)(?:小时|分钟|秒|天|日)|(?:零|(?<![\d.])0+)次", compact):
            return finding("SCOPE_UNCLEAR", "周期和次数应大于零")
        if re.search(r"(?<!不)(?<!禁止)(?<!不进行)自动核销", compact) and re.search(r"(?:禁止|不|不进行)自动核销", compact):
            return finding("SCOPE_UNCLEAR", "同一句包含相反的触发方式，请拆分核实")
    # 完整清单的项数和失败策略依赖原分隔符。其他候选继续压缩标点以复核被拆开的未决词。
    check = classification_text(_normalized(candidate))
    if needs_clarification(check if explicit_contract(candidate) else _compact(check)):
        return finding("SCOPE_UNCLEAR", "候选预期含尚未确认的条件")
    if evidence != candidate and (setting := contract_setting(evidence)):
        if (edited := contract_setting(candidate)) and edited[0] == setting[0] and edited[1] != setting[1]:
            return finding("CONTRACT_SETTING_CONFLICT", f"{setting[0]}与原文不同", "conflict")
        if expected != actual or edited != setting:
            return finding("SCOPE_UNCLEAR", "请核对完整的条件、取值和原样提示")
    if ("=" in expected or "=" in actual) and actual != expected:
        formulas = [f for part in formula_parts(evidence) if (f := formula(part))]
        if formulas:
            proposed_formulas = [f for part in formula_parts(candidate) if (f := formula(part))]
            if any(f.result == other.result and f.signature != other.signature
                   for f in formulas for other in proposed_formulas):
                return finding("CALCULATION_CHANGED", "算式中的字段、运算顺序、系数或取整方式不一致", "conflict")
            return finding("SCOPE_UNCLEAR", "请逐项核实完整计算公式、适用范围和舍入口径")
    # Short channel-specific terms are sufficient only for a complete
    # clause. Preserve advance-payment timing and never compare across roles.
    required, proposed = PAYMENT.fullmatch(expected), PAYMENT.fullmatch(actual)
    if required and proposed and required[1] == proposed[1]:
        if required[3] != proposed[3]:
            return finding("PAYMENT_CONFLICT", "同一端的全款与定金要求相反", "conflict")
        if required[2] == proposed[2]:
            result.update(verdict="consistent", eligible=True)
            return result
        return finding("SCOPE_UNCLEAR", "是否需要先支付的条件不同")
    # Compare explicitly scoped monetary limits in integer fen/Decimal, not
    # string differences or binary floats. Other units remain as-is.
    from app.requirement.ambiguity import _direct_limits
    def normalized_limits(text):
        result = {}
        # Normalize unambiguous comparator variants; preserve field and all
        # scope tokens, and use Decimal from the shared direct-limit parser.
        canonical=text.replace("不得低于","不低于").replace("不得高于","不高于").replace("必须大于","大于").replace("必须小于","小于")
        for field, op, value, unit in _direct_limits(canonical):
            if unit in ("元","分") and re.search(r"金额|退款|费用|价|余额|尾款|定金", field):
                value, unit = (value * 100 if unit == "元" else value), "fen"
            result.setdefault(field,set()).add((op,value,unit))
        return result
    left,right=normalized_limits(evidence),normalized_limits(candidate)
    common=set(left)&set(right)
    if common and any(left[k]!=right[k] for k in common):
        return finding("LIMIT_MISMATCH", "数值、单位或边界与原规则不一致", "conflict")
    if (left and left==right and len(list(_CLAUSE.finditer(evidence)))==1 and len(list(_CLAUSE.finditer(candidate)))==1
            and not _CONDITIONAL.search(evidence) and not _CONDITIONAL.search(candidate)):
        result.update(verdict="consistent",eligible=True)
        return result
    if changed_limit(candidate, evidence):
        return finding("LIMIT_MISMATCH", "数值、单位或边界与原规则不一致", "conflict")
    if opposite_expected(candidate, evidence):
        return finding("ROLE_ACTION_REVERSED", "权限方向与原规则相反", "conflict")
    source_permission, candidate_permission = _permission(evidence), _permission(candidate)
    if _denied_refund_outcome(source_permission, actual) or _conversion_matches(expected, actual, context):
        result.update(verdict="consistent", eligible=True)
        return result
    if source_permission and candidate_permission and source_permission[0] == candidate_permission[0]:
        if source_permission[1] != candidate_permission[1]:
            return finding("ROLE_ACTION_REVERSED", "同角色、动作与对象的权限方向相反", "conflict")
        result.update(verdict="consistent", eligible=True)
        return result
    p1,p2 = _period(evidence),_period(candidate)
    if p1 and p2 and p1[0] != p2[0]:
        if any(mode in p1[0] and p1[0].replace(mode, other, 1) == p2[0]
               for mode, other in (("自动", "手动"), ("手动", "自动"))):
            return finding("TRIGGER_MISMATCH", "同一定时任务的触发方式不同", "conflict")
    if p1 and p2 and p1[0] == p2[0]:
        if p1[1:3]!=p2[1:3]:
            return finding("PERIOD_MISMATCH", "同动作的周期或次数不同", "conflict")
        if p1[3]!=p2[3]:
            return finding("SCOPE_UNCLEAR","日历调度与固定间隔未必等价，需确认时区和起算点")
        result.update(verdict="consistent", eligible=True)
        return result
    # State/trigger comparisons use a fully matched, shared event/action
    # signature; never infer equivalence from a single keyword.
    event_mode=re.compile(r"^(.+?(?:成功|通过|完成|驳回)后)(?:系统)?(自动|仅人工|人工|不自动|禁止自动)(.+)$")
    a,b=event_mode.fullmatch(expected),event_mode.fullmatch(actual)
    if a and b and a.group(1)==b.group(1) and a.group(3)==b.group(3):
        if a.group(2) == b.group(2):
            result.update(verdict="consistent", eligible=True)
            return result
        if a.group(2)=="自动" and b.group(2) in ("仅人工","不自动","禁止自动"):
            return finding("TRIGGER_MISMATCH","同一事件与动作的自动触发被取消","conflict")
        if a.group(2)=="仅人工" and b.group(2)=="自动":
            return finding("TRIGGER_MISMATCH","同一事件要求人工触发却改成自动","conflict")
    state_pattern=re.compile(r"^(.+?(?:成功|通过|完成|驳回)后)(?:系统)?状态(?:变为|为|保持)([^；。]+)$")
    a,b=state_pattern.fullmatch(expected),state_pattern.fullmatch(actual)
    if a and b and a.group(1)==b.group(1) and a.group(2) and b.group(2):
        # Enumerated, incompatible states in a single lifecycle. Do not
        # compare arbitrary free text or multi-stage chains.
        states={"已提交","草稿","待审批","已审批","已驳回","已完成","未完成","已取消","已支付","未支付","已核销","未核销","已退款","未退款"}
        if a.group(2) in states and b.group(2) in states:
            if a.group(2) == b.group(2):
                if "保持" in expected and "变为" in actual or "变为" in expected and "保持" in actual:
                    return finding("SCOPE_UNCLEAR", "保持状态与改变状态的前置条件不同")
                result.update(verdict="consistent", eligible=True)
                return result
            return finding("STATE_CONFLICT","同一事件后的目标状态不同","conflict")
    conditional_event=re.compile(r"^(.+?)(通过|成功|完成)后才能(.+)$")
    other_event=re.compile(r"^(.+?)(驳回|失败|未完成)后(?:仍然|仍)?(.+)$")
    a,b=conditional_event.fullmatch(expected),other_event.fullmatch(actual)
    opposite={"通过":"驳回","成功":"失败","完成":"未完成"}
    if a and b and a.group(1)==b.group(1) and b.group(2)==opposite[a.group(2)] and a.group(3)==b.group(3):
        return finding("STATE_CONFLICT","必需的前置状态与候选的实际触发条件相反","conflict")
    if re.fullmatch(r"(?:应|必须)?(?:保持)?未核销(?:状态)?",expected) and re.fullmatch(r"(?:已核销(?:成功)?|核销成功)",actual):
        return finding("STATE_CONFLICT","候选与明确要求的未核销状态相反","conflict")
    # Scope the action to the redeemed ticket. Risk language elsewhere in
    # the quote, queries of other tickets and extra payouts prove no state.
    redemption = re.search(r"(?:^|[，,。；;])(?:实现|要求)?(?:渠道)?期票兑换(?:成功)?后(?:系统)?自动核销(?:同一票号)?(?:[，,。；;]|$)", evidence)
    if redemption and not _CONDITIONAL.search(evidence) and not _CONDITIONAL.search(candidate):
        tail = re.sub(r"^(?:期票)?兑换(?:成功)?后(?:系统)?", "", actual)
        if tail != actual and re.match(r"(?:保持|仍然?|状态(?:为|保持))未核销", tail):
            return finding("STATE_CONFLICT", "兑换后应核销却保留未核销状态", "conflict")
        if re.fullmatch(r"(?:系统)?(?:(?:只需|仅)(?:人工|手动)核销)?(?:不进行|不|禁止)自动核销", tail):
            return finding("TRIGGER_MISMATCH", "自动触发被取消或替换为人工核销", "conflict")
        if re.fullmatch(r"(?:系统)?自动核销的票号与(?:期票)?兑换成功的票号(?:一致|相同)", actual):
            result.update(verdict="consistent", eligible=True)
            return result
    if actual == expected and not re.fullmatch(r"(?:系统|操作|处理|执行|测试|结果|行为|必须|应)?(?:符合预期|正常|成功|每小时一次|每天一次)",actual) and len(actual)>=6:
        result.update(verdict="consistent", eligible=True)
        return result
    return finding("SCOPE_UNCLEAR", "缺少正面一致依据，需核实角色、条件、状态或触发方式")


def digest(text: str) -> str:
    return sha256((text or "").encode("utf-8")).hexdigest()


def input_digest(obj):
    """The title is presentation only. Bind fields which can change the scenario."""
    get = obj.get if isinstance(obj, dict) else lambda key: getattr(obj, key, None)
    return digest(json.dumps([get("description") or "", get("preconditions") or [],
                              get("steps") or [], get("test_data") or {}], sort_keys=True, ensure_ascii=False))


def execution_blocker(case) -> str:
    """用于已关联原文的功能用例。人工修订可重验原句，不能沿用与输入不符的自动判定。"""
    get = case.get if isinstance(case, dict) else lambda key: getattr(case, key, None)
    if get("case_type") != "functional":
        return ""
    metadata = (get("meta") or {}).get("semantic_review") or {}
    issues = input_blockers(case)
    steps = get("steps")
    if (isinstance(steps, list) and any(isinstance(step, str) and normalize("NFKC", step).lstrip().startswith("本项判定 ")
                                       for step in steps)
            and (not isinstance(metadata, dict) or metadata.get("local_input_digest") != input_digest(case))):
        issues.append("「本项判定」与初始演练不匹配。请恢复原输入，或去掉这行自动判定后重新核对步骤和预期")
    return "。".join(issues)


def semantic_rule_eligible(point, rule_id: int, *, current_rule=None, current_evidence=None, approving=False) -> bool:
    """Shared gate. Historical records stay on historical coverage contract;
    strict callers should additionally require the semantic_review key."""
    get = point.get if isinstance(point, dict) else lambda key, default=None: getattr(point, key, default)
    if get("stale") or get("deleted_at") or (not approving and get("review_status", get("status")) in ("needs_review", "rejected")):
        return False
    extras = get("extra") or get("meta") or {}
    if "semantic_review" not in extras:
        return True
    if execution_blocker(point):
        return False
    metadata = extras.get("semantic_review")
    if not isinstance(metadata, dict) or metadata.get("policy_version") != POLICY_VERSION:
        return False
    expected = get("expected_behavior") or get("expected_result") or ""
    if metadata.get("expected_digest") != digest(expected) or metadata.get("input_digest") != input_digest(point):
        return False
    checks = metadata.get("checks") or []
    if (type(rule_id) is not int or not isinstance(checks, list) or len(checks) != 1
            or any(not isinstance(c, dict) or c.get("eligible") is not True
                   or c.get("policy_version") != POLICY_VERSION or c.get("kind") != "target"
                   or c.get("link") != "verified" or c.get("verdict") != "consistent"
                   or type(c.get("rule_id")) is not int or type(c.get("evidence_id")) is not int
                   or not c.get("evidence_digest") or c.get("findings") for c in checks)):
        return False
    matching = [c for c in checks if c.get("rule_id") == rule_id]
    if len(matching)!=1:
        return False
    check=matching[0]
    if current_evidence is not None and check.get("evidence_id") not in current_evidence:
        return False
    if isinstance(current_evidence, dict) and current_evidence[check["evidence_id"]] != (
            check["evidence_digest"], check.get("scope_digest")):
        return False
    if current_rule is not None:
        if (check.get("analysis_revision") != current_rule.analysis_revision
                or check.get("source_digest") != digest(current_rule.description)
                or current_rule.project_id != get("project_id")
                or current_rule.requirement_id != get("requirement_id")
                or current_rule.review_status in ("needs_review", "rejected") or not current_rule.is_explicit
                or getattr(current_rule,"stale",False)
                or getattr(current_rule,"superseded_by",None) is not None
                or getattr(current_rule,"needs_confirmation",False)):
            return False
    return True
