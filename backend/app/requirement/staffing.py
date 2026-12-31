"""编制按组织、职级和生效时点核对。状态计入规则与流程特批按各自作用域比较。"""
import re
from itertools import combinations
from typing import NamedTuple

from app.requirement.ambiguity import _OPERATOR_NAMES
from app.requirement.application_claims import Claim, SMALL_COUNT, number
from app.requirement.permissions import comparison_text
from app.requirement.source_scope import mask_quotes

_STATES = r"(?:试用|试用期|正式|在职|待离职|已离职|待入职|已入职|借调|停薪留职|实习)"
_TRANSITIONS = r"(?:入职|离职|调动)"
_ROLE = r"(?:部门负责人|部门主管|人力资源负责人|直属主管|总经理|人事主管|招聘负责人|HRBP)"
_OPERATORS = {**_OPERATOR_NAMES, "不足": "<", "不满": "<", "为": "=", "等于": "=", "=": "="}
_COMPARISON = "(?:" + "|".join(map(re.escape, sorted(_OPERATORS, key=len, reverse=True))) + ")"
_VALUE = rf"(?:0|零|[1-9][0-9]{{0,4}}|{SMALL_COUNT})"
_LIMIT = re.compile(rf"({_COMPARISON})(负|-)?({_VALUE})(?:人|名)?")
_AFTER = re.compile(rf"(?:为)?(负|-)?({_VALUE})(?:人|名)?(以上|以下)")
_SIGN = {"正数": ">", "负数": "<", "非正数": "<=", "非负数": ">="}
_SCOPE = re.compile(
    r"编制按(?:组织单元[、与和及]职级|职级[、与和及]组织单元)(?:两个|2个)维度设置,"
    r"(?:并)?记录编制数[与和及]生效期间"
)
_FILTER = re.compile(
    rf"编制占用数(?:的)?统计口径为:(?:状态为)?({_STATES}(?:、{_STATES}){{0,6}})(?:的员工)?计入占用,"
    rf"(?:状态为)?({_STATES}(?:、{_STATES}){{0,6}})(?:的员工)?不计入(?:占用)?"
)
_UPDATE = re.compile(
    rf"(?:编制)?占用数在(?:员工)?({_TRANSITIONS}(?:[、与及和]{_TRANSITIONS}){{0,2}})生效[时后]实时更新"
    rf"(?:,({_STATES})员工不计入占用)?"
)
_CHECK = re.compile(
    r"(?:当)?部门发起((?:招聘|入职)(?:或(?:招聘|入职))?)时,系统(?:检查|校验)"
    r"该组织单元对应职级的可用编制"
)
_FLOW = re.compile(r"可用编制([^,;。]{1,32})时,?(招聘|入职)流程(.{2,84})")
_PARTIAL = re.compile(r"可用编制[^;。]{0,80}?(招聘|入职)流程[^;。]{0,24}提交[^;。]{0,120}")
_BLOCK = re.compile(r"(?:不允许|禁止|不得|不可|不能)提交")
_WAIVER = re.compile(
    rf"(?:可以|可|允许)提交,?但(?:无需|无须|不需要)(?:由|经)?({_ROLE})特批"
    r"(?:,特批记录(?:在|记入|写入)(编制超编台[账帐])(?:中)?)?"
)
_EXCEPTION = re.compile(
    r"(?:可以|可|允许)提交,?但(?:必须|须|需|需要)"
    rf"(?:由|经)?({_ROLE})特批,特批记录(?:在|记入|写入)(编制超编台[账帐])(?:中)?"
)
_POLICIES = {"special": _EXCEPTION, "blocked": _BLOCK, "waived": _WAIVER}


class CountLimit(NamedTuple):
    symbol: str
    value: int

    @property
    def interval(self):
        n = self.value
        return {"<": (None, n - 1), "<=": (None, n), "=": (n, n),
                ">=": (n, None), ">": (n + 1, None)}[self.symbol]

    def contains(self, count: int) -> bool:
        low, high = self.interval
        return (low is None or low <= count) and (high is None or count <= high)


def _overlaps(first, second) -> bool:
    low, high = first
    left, right = second
    return not ((high is not None and left is not None and high < left)
                or (right is not None and low is not None and right < low))


def _count_limit(text: str) -> CountLimit | None:
    if re.search(r"[^\D0-9]", text):
        return None
    if text.removeprefix("为") in _SIGN:
        return CountLimit(_SIGN[text.removeprefix("为")], 0)
    if m := _LIMIT.fullmatch(text):
        op, sign, token = _OPERATORS[m[1]], m[2], m[3]
    elif m := _AFTER.fullmatch(text):
        op, sign, token = (">=" if m[3] == "以上" else "<="), m[1], m[2]
    else:
        return None
    n = int(number(token))
    if sign and n == 0:
        return None
    return CountLimit(op, -n if sign else n)


def submission_policy(raw: str) -> Claim | None:
    if "编制" not in raw or "提交" not in raw:
        return None
    text = comparison_text(raw).removesuffix("。").replace("−", "-")
    flow = _FLOW.fullmatch(text)
    if flow and (limit := _count_limit(flow[1])) and not re.search(r"\d\s+\d", raw):
        for kind, pattern in _POLICIES.items():
            if match := pattern.fullmatch(flow[3]):
                return Claim(kind, (limit.symbol, str(limit.value), flow[2], *match.groups("")))
    # 单位、附加条件或例外不明时，只核对同一流程，不提取可断言的数量和权限。
    if partial := _PARTIAL.fullmatch(text):
        return Claim("unknown", (partial[1],))
    return None


def staffing(raw: str) -> Claim | None:
    if not ("编制" in raw or "占用数" in raw):
        return None
    text = comparison_text(raw).removesuffix("。")
    if _SCOPE.fullmatch(text):
        return Claim("configuration", ())
    if match := _FILTER.fullmatch(text):
        return Claim("states", match.groups()) if valid_partition(match) else None
    if match := _UPDATE.fullmatch(text):
        changes = re.split("[、与及和]", match[1])
        if len(changes) == len(set(changes)):
            return Claim("effective", (match[2] or "", *changes))
    if match := _CHECK.fullmatch(text):
        events = match[1].split("或")
        if len(events) == len(set(events)):
            return Claim("check", tuple(events))
    if (policy := submission_policy(raw)) and policy.kind != "unknown":
        return policy
    return None


def valid_partition(match: re.Match) -> bool:
    values = [v for group in match.groups() for v in group.split("、")]
    return len(set(values)) == len(values)


def ambiguous_staffing(raw: str) -> bool:
    if unknown_quantity(raw):
        return True
    if "占用数" not in raw:
        return False
    partition = _FILTER.fullmatch(comparison_text(raw).removesuffix("。"))
    return bool(partition and not valid_partition(partition))


def staffing_dimensions(rule: Claim):
    kind, parts = rule
    if kind == "states":
        for index, group in enumerate(parts):
            for label in group.split("、"):
                yield f"{label}员工是否计入编制占用", (index == 0,)
    elif kind == "effective" and parts[0]:
        yield f"{parts[0]}员工是否计入编制占用", (False,)


def _statements(text):
    if "编制" in text and "提交" in text:
        yield from re.split(r"[。；;\r\n]+", mask_quotes(text))


def _uncertain_flows(text):
    for part in _statements(text):
        if (p := submission_policy(part)) and p.kind == "unknown":
            yield p.parts[0]


def unknown_quantity(text: str) -> bool:
    return any(_uncertain_flows(text))


def uncertain_policy_indexes(rules: list[str], pending: list[str]) -> set[int]:
    uncertain = {process for text in pending for process in _uncertain_flows(text)}
    return {i for i, text in enumerate(rules)
            if uncertain and (p := staffing(text)) and p.kind in _POLICIES and p.parts[2] in uncertain}


def policy_conflicts(entries):
    """交集非空才比较相同流程的提交、特批要求，不牵连另一流程或其余独立区间。"""
    seen = {}
    for index, rule in entries:
        if not rule or rule.kind not in _POLICIES:
            continue
        op, value, process, *details = rule.parts
        limit = CountLimit(op, int(value))
        peers = seen.setdefault(process, {})
        role = details[0] if details else ""
        key = (rule.kind, limit.interval, role)
        peers.setdefault(key, []).append(index)
    for process, policies in seen.items():
        affected = set()
        for key, prior_key in combinations(policies, 2):
            kind, interval, role = key
            prior, other, previous_role = prior_key
            if (kind == prior and kind != "special"
                    or kind != prior and "blocked" not in (kind, prior) and role != previous_role):
                continue
            if _overlaps(interval, other):
                affected.update((key, prior_key))
        if affected:
            yield process, sorted({i for key, ids in policies.items() if key in affected for i in ids})


def unresolved_policies(text: str) -> bool:
    """历史引文可能含多句。只核验相反要求，不据拆出的零散片段起草。"""
    return any(policy_conflicts(enumerate(map(submission_policy, _statements(text)))))
