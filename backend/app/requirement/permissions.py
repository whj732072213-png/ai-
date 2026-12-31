"""只匹配明示的同条件相反权限。保留数量、例外、角色、操作阶段等限制。"""
import re
from collections import defaultdict
from decimal import Decimal
from unicodedata import normalize

from app.requirement.access_claims import ownership_checks
from app.requirement.analysis_reuse import pure_line

_ROLE = re.compile(r"经销商|代理商|游客|管理员|运营人员|商家|供应商|用户|[BC]端")


def roles_in(text: str) -> tuple[str, ...]:
    return tuple(sorted(set(_ROLE.findall(text or ""))))


_DENY = ("不允许", "不可以", "不支持", "禁止", "不得", "不可", "不能", "无权")
_MARKER = re.compile("|".join(_DENY) + r"|允许|可以|支持|有权|准许|可(?!能|用|见|靠|选|疑)")
_UNCERTAIN = re.compile(r"是否|待确认|待定|另行规定|现状|历史|旧版|原来|曾经|存在.{0,8}风险|[?？]")


def permissions(text):
    # 逗号后的续行仍是同一前提。按独立行切开会把不同订单状态误报为冲突。
    normalized = re.sub(r",[ \t]*\r?\n[ \t]*", ",", normalize("NFKC", text or ""))
    for part in re.split(r"[。；;\n]", normalized):
        clause = re.sub(r"\s+", "", part)
        if checks := ownership_checks(clause):
            yield from checks
            continue
        matches = list(_MARKER.finditer(clause))
        if len(matches) != 1 or _UNCERTAIN.search(clause):
            continue
        match = matches[0]
        before, after = clause[: match.start()], clause[match.end() :]
        if not after or before.endswith(("不", "并非", "取消")):
            continue
        # 中文条件中的停顿逗号可有可无，保留数字分隔符、操作对象和金额边界。
        before = re.sub(r"(?<=[一-鿿]),(?=[一-鿿]|$)", "", before)
        yield (before, after), match.group() not in _DENY


def opposite_expected(expected: str, description: str) -> bool:
    actual = set(permissions(expected))
    return any((scope, not allowed) in actual for scope, allowed in permissions(description))


def permission_conflicts(requirements, rules_by_requirement):
    groups = defaultdict(lambda: {True: set(), False: set()})
    for req in requirements:
        context = (
            getattr(req, "module_name", ""),
            tuple(str(c) for c in getattr(req, "preconditions", None) or []),
        )
        title_roles = roles_in(req.title)
        statements = [req.description or req.title]
        statements.extend(rule.description or rule.name for rule in rules_by_requirement.get(req.id, []))
        for statement in statements:
            for scope, allowed in permissions(statement):
                heading = () if roles_in(statement) else title_roles
                groups[context, heading, scope][allowed].add(req.id)
    for (context, heading, (before, after)), sides in groups.items():
        if sides[True] and sides[False]:
            conditions = "、".join(str(item) for item in context[1])
            prefix = "，".join(x for x in (context[0], *heading, conditions) if x)
            yield {
                "kind": "inconsistency",
                "requirement_ids": sorted(sides[True] | sides[False]),
                "question": f"{'【'+prefix+'】' if prefix else ''}{before}是否允许{after}？请确认适用条件和优先级。",
                "reason": "允许方需求 " + str(sorted(sides[True])) + "，禁止方需求 " + str(sorted(sides[False])),
                "severity": "high",
            }


def lacks_permission_outcome(expected: str, description: str) -> bool:
    """明确权限规则的弱提示。既无动作片段，也没有可辨认的受理或拒绝结果才提示。"""
    if not expected or re.search(r"允许|拒绝|禁止|拦截|无权|权限|可见|隐藏|只读|禁用|不可|受理|403|401|成功提交", expected):
        return False
    actions = [action for (_, action), _ in permissions(description)]
    # Decimal precision describes a value format, not an actor's permission.
    if len(actions) != 1 or re.fullmatch(r"[0-9零一二三四五六七八九十]+位小数", actions[0]):
        return False
    fragments = re.findall(r"(?=([\u4e00-\u9fff]{2}))", actions[0])
    return bool(fragments) and not any(token in expected for token in fragments)


# 短需求中的排他授权只用于发起追问，不能推断另一角色的权限。
# 将“谁能做”和“这个人只能做什么”分开。无情态词时只认明示操作。
_EXCLUSIVE = re.compile(r"^(?:仅允许|只允许|仅限|只能由|仅由|只准|只有|仅)(?:由)?")
_GRANT = re.compile(r"(?:也|均|都|同样)?(?:才可以|才能|才可|可以|允许|有权|准许|可(?!能)|能)")
_ROLE_ACTION = re.compile(r"查询|查看|访问|导出|下载|审批|审核|发起|办理|提交|修改|退款|确认|删除|撤销|撤回|领取|核销|编辑|发布")
_SCOPE_WORD = re.compile(r"如果|除外|(?:生效|通过|审核|开航|失败)[前后]|状态|[和或与、]|条件|满足|情况|期间|不得|拒绝|禁止|不允许|不支持|不能|不可|方可$|[在当时只仅不]$")


def _grant_parts(clause: str):
    exclusive = _EXCLUSIVE.match(clause)
    body = clause[exclusive.end():] if exclusive else clause
    mark = _GRANT.search(body)
    if mark:
        actor, action = body[:mark.start()], body[mark.end():]
    elif exclusive and (operation := _ROLE_ACTION.search(body)):
        actor, action = body[:operation.start()], body[operation.start():]
    else:
        return None
    actor = actor.removeprefix("任何").removeprefix("所有")
    if (not 1 < len(actor) <= 22 or not 1 < len(action) <= 60
            or _SCOPE_WORD.search(actor) or _UNCERTAIN.search(clause)
            or not re.fullmatch(r"[\w·]+", actor)):
        return None
    return actor, action, bool(exclusive), bool(mark and mark[0].startswith(("也", "均", "都", "同样")))


_VIEW_ONLY = re.compile(
    r"([\w·]{2,22}?)(?:只能|仅能|只允许|仅允许)(?:查看|查询|浏览)([\w·]{1,40}),"
    r"(?:不得|禁止|不允许|不可|不能)(下载|导出|修改|删除|编辑)"
)
TIME_WINDOW = re.compile(
    r"([\w·]{2,32}?)(后超过|超过|后)?(\d{1,7}(?:\.\d{1,4})?)(秒钟?|分钟|小时|天)(内|后),?"
    r"(允许|可以|可|不得|不允许|不可|不能|禁止)([\w·]{2,30})"
)
FIXED_SECONDS = {"小时": 3600, "分钟": 60, "秒钟": 1, "秒": 1}
_LIST_MARK = re.compile(r"^\s*(?:[-*•▪]\s+|\d{1,3}(?:[、)]|\.(?!\d))|\(\d{1,3}\))\s*")


@pure_line
def comparison_text(text: str) -> str:
    """仅产生比较键，保留原文、引文和位置。小数点、数量与角色限定不能删。"""
    value = _LIST_MARK.sub("", normalize("NFKC", text))
    return re.sub(r"\s+", "", value)


def _access_key(action: str) -> str:
    # 只比较明确的所属关系。不能全局去掉“的”，也不合并部门、岗位或不同操作。
    return re.sub(r"^((?:下载|导出|修改|删除|编辑)(?:本部门|本公司|本人|本店|所在部门))的(?=[\w·]+$)", r"\1", action)


def _scoped_permissions(rows):
    """限定同一事件、动作和主体。只换算固定时长，不假定一个业务日等于 24 小时。"""
    limited, grants, windows = defaultdict(set), defaultdict(set), defaultdict(list)
    for row in rows:
        text = comparison_text(row.description)
        if view := _VIEW_ONLY.fullmatch(text):
            actor, obj, verb = view.groups()
            if not _SCOPE_WORD.search(actor+obj):
                limited[actor, _access_key(verb+obj)].add(row.id)
        for (actor, action), allowed in permissions(text):
            if allowed:
                grants[actor, _access_key(action)].add(row.id)
        if timing := TIME_WINDOW.fullmatch(text):
            event, after, number, unit, relation, modal, verb = timing.groups()
            if relation == "内" and after != "后":
                continue
            value = Decimal(number) * FIXED_SECONDS.get(unit, 1)
            if value > 0:
                key = (event, "秒" if unit in FIXED_SECONDS else unit, verb)
                windows[key].append((relation, value, modal not in _DENY, row.id))

    for key in sorted(limited.keys() & grants.keys()):
        actor, action = key
        yield {"requirement_ids": sorted(limited[key] | grants[key]),
               "question": f"{actor}可以{action}吗？请核对只读限制和操作授权。"}
    for (event, unit, verb), rules in windows.items():
        # 同为“内”或同为“后”的区间必相交。首尾仅相接时不擅自推断边界是否计入。
        disputed = set()
        for i, (side, a, allowed, left) in enumerate(rules):
            for other, b, permitted, right in rules[i + 1:]:
                if allowed == permitted:
                    continue
                if side == other or (a > b if side == "内" else b > a):
                    disputed.update((left, right))
        if disputed:
            yield {"requirement_ids": sorted(disputed),
                   "question": f"{event}后的时间范围有重叠。请明确何时允许或禁止{verb}，以及边界是否包含在内。"}


def exclusive_permission_conflicts(rows):
    """只比较相同操作、相同对象与相同前提，保留两边原句待人工核定。"""
    yield from _scoped_permissions(rows)
    grants = defaultdict(dict)
    denied = defaultdict(set)
    for row in rows:
        text = comparison_text(row.description)
        for clause in re.split(r"[;]", text):
            condition = ""
            for part in clause.split(","):
                for (actor, action), allowed in permissions(part):
                    if not allowed:
                        denied[condition, actor, action].add(row.id)
                grant = _grant_parts(part)
                if not grant:
                    condition += part + ","
                    continue
                actor, action, only, extra = grant
                grants[condition, action].setdefault((actor, only, extra), set()).add(row.id)
    for (condition, action), group in grants.items():
        if not any(only for _, only, _ in group):
            continue
        disputed = set()
        roles = set()
        for (actor, only, _), ids in group.items():
            if not only:
                continue
            if opposite_ids := denied.get((condition, actor, action)):
                disputed.update(ids | opposite_ids)
                roles.add(actor)
            for (other, exclusive, additional), others in group.items():
                opposite = other == "非" + actor or actor == "非" + other
                # “财务主管”可以是“财务”的子集，不从不同名称推断互斥。
                if not opposite and (not (exclusive or additional) or actor in other or other in actor):
                    continue
                disputed.update(ids | others)
                roles.update((actor, other))
        if disputed:
            label = "、".join(sorted(roles))
            yield {
                "requirement_ids": sorted(disputed),
                "question": f"{condition}谁可以「{action}」？请核实「{label}」的授权范围、排他条件和例外。",
            }
