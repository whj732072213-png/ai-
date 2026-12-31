"""用成对记录单独改变权限、所属和资源量，避免把必要条件写成必然成功。"""
import re
from collections.abc import Iterator
from itertools import product

from app.casegen.scenario import Example
from app.requirement.access_claims import Access, access, personal_action, role_read, single_record, submission_pair
from app.requirement.observable import compact

_RESOURCES = {"库存": "件", "余额": "元", "名额": "个"}
_SHORT = re.compile(
    r"当?((?:可用|账户|剩余|可售)?(库存|余额|名额))不足时,?(?:系统(?:应|必须)?)?"
    r"(?:拒绝|禁止|不得|不允许)(下单|提交订单|提现|支付|报名|预约|预订|扣款|付款)(?:,并保留原始(\2))?"
)
_KEY = re.compile(
    r"(注册|创建|录入|提交|新增)时,(\w{0,12}(编号|单号|编码|工号|账号|订单号))必须唯一,重复(?:\2|\3)拒绝提交"
)
_BOTH = re.compile(
    r"(?:功能权限决定能做什么,数据范围决定能看到谁的数据,两者|功能权限[与和]数据范围)"
    r"(?:必须|须)同时满足才(?:能|允许|可)(操作|查看|下载|导出|编辑|修改|提交)"
)


def _readback(verb: str, record: str) -> str:
    if verb in ("下载", "导出"):
        return f"核对能否取得文件。有文件时打开本次生成的副本，按标识比对其中的{record}和归属，排除旧文件。"
    if verb in ("查看", "查询", "访问"):
        return f"换窗口按标识查询同一条{record}，核对返回的明细、归属和重新进入后的可见内容。"
    return "用独立查询账号按业务标识回查操作记录和原对象，核对提交回执与实际生效的变化。"


def _scope(raw: str, a: Access, denied: str = "") -> Iterator[Example]:
    unit = a.scope
    setup = (f"在隔离环境给{a.actor}甲配置本{unit}的权限。分别为甲乙两个归属各建一份合成{a.record}，"
             f"标记为样本A和样本B。由数据准备人事先核实两份都存在、状态一致且没有额外共享授权。")
    for own in (True, False):
        scope = f"本{unit}" if own else ("他人" if unit == "人" else f"其他{unit}")
        target = "样本A" if own else "样本B"
        action = f"{a.verb}{scope}的{a.record}"
        yield Example(
            f"{a.actor}{action}", "permission", setup,
            {"角色": a.actor + "甲", "记录归属": unit + ("甲" if own else "乙"), "范围": scope, "标识": target},
            [f"使用{a.actor}甲，从产品提供的入口尝试{action}（{target}），记录结果并对照样本A。",
             _readback(a.verb, a.record), "切换账号后检查是否遗留上一次看到的数据，将这一现象另记。"],
            raw, f"{a.actor}{'可以' if own else '不得'}{action}。核对实际取得的数据范围。",
        )
    if denied:
        yield Example(
            f"{denied}尝试{a.verb}本{unit}的{a.record}", "permission",
            setup + f"为{unit}甲准备一个仅具有{denied}身份的对照账号。",
            {"角色": denied, "记录归属": unit + "甲", "范围": "本" + unit, "标识": "样本A"},
            [f"先由{a.actor}甲核实样本A。使用独立会话切换为{denied}，从同一业务入口尝试{a.verb}样本A。",
             _readback(a.verb, a.record), "对照标识和本次时间，排除前一会话的缓存结果。"],
            raw, f"{denied}不得{a.verb}{a.record}，本次不能取得样本A的内容。",
        )


def _submissions(raw, author: Access, leader: Access, exclusive: bool) -> Iterator[Example]:
    unit, verb, record = leader.scope, author.verb, author.record
    setup = (f"在隔离环境让甲乙同属一个{unit}，丙属于其他{unit}，丁为甲乙所在{unit}的{leader.actor}。"
             f"由甲乙丙分别提交同种、同状态的合成{record}，事先核实三笔标识、提交人和归属，排除附加授权。")
    checks = [(author.actor, "甲", "甲", "本人提交", True),
              (author.actor, "甲", "乙", f"同{unit}他人提交", False),
              (author.actor, "甲", "丙", f"其他{unit}人员提交", False),
              (leader.actor, "丁", "乙", f"本{unit}人员提交", True)]
    if exclusive:
        checks.append((leader.actor, "丁", "丙", f"其他{unit}人员提交", False))
    for role, actor, owner, scope, allowed in checks:
        question = (f"{role}是否能{verb}其他{unit}的{leader.record}？" if actor == "丁" and not exclusive else "")
        yield Example(
            f"{role}{verb}{scope}的{record}", "permission", setup,
            {"角色": role, "登录人": actor, "提交人": owner, "记录归属": scope, "对象": record},
            [f"用独立会话登录{role}{actor}的账号，按标识尝试{verb}{owner}提交的{record}，保留实际返回。",
             _readback(verb, record)],
            raw, f"{role}{'允许' if allowed else '不得'}{verb}{scope}的{record}。", question,
        )


def _personal(raw: str, a: Access) -> Iterator[Example]:
    if a.condition:
        yield Example(
            f"{a.record}{a.condition}后尝试{a.verb}", "permission",
            "隔离环境使用合成凭证和模拟业务记录。固定持有人，停用真实结算，事先核实其他办理条件。",
            {"凭证": a.record, "凭证状态": a.condition, "角色": a.actor, "动作": a.verb},
            [f"记录{a.record}编号，确认{a.condition}已生效。由原{a.actor}使用同一凭证尝试{a.verb}。",
             "保留本次反馈，按原凭证标识回查新增明细，区分此前已办业务与这次尝试。"],
            raw, f"{a.record}{a.condition}后，{a.actor}不得使用该凭证{a.verb}。本次操作不生效。",
        )
        return
    for person in ("甲", "乙"):
        own = person == "甲"
        result = (f"{a.actor}本人符合{a.verb}的身份要求，其他条件另核对。" if own else
                  f"乙并非该笔{a.record}的{a.actor}本人，不得代甲{a.verb}。")
        yield Example(
            f"{a.record} · {'本人' if own else '同角色他人'}尝试{a.verb}", "permission",
            "在隔离环境使用角色相同的甲乙两个账号。每次恢复甲的独立记录到其他条件均满足的状态，关闭额外授权。",
            {a.actor: "甲", "操作者": person, "同一角色": a.actor},
            [f"核实{a.record}的{a.actor}为甲，记录单号与当前状态。由{person}尝试{a.verb}这一笔。",
             "按单号回查操作者、处理记录与状态变化，核实本次身份判断，排除操作了自己的其他记录。"],
            raw, result, f"哪些状态允许本人{a.verb}，是否还有时间限制？" if own else "",
        )


def _permission(raw: str, a: Access) -> Example:
    identity = a.actor or "已具备其他权限的测试人员"
    subject = f"{a.condition}，" if a.condition else a.actor
    action = a.verb + a.record
    setup = (f"隔离环境准备{identity}的账号和两条不同标识的合成记录，其他条件均满足。"
             "禁用真实资金和对外发送通道。保存原始清单及初始状态，保留一条不操作的对照。")
    mode = "允许" if a.allowed else "不得"
    check = "核实该操作可用，后续处理结论分开核对。" if a.allowed else "核实该操作没有生效。"
    return Example(
        f"{subject}{mode}{action}", "permission", setup,
        {"操作人": identity, "操作": action, "操作对象": "样本A", "对照": "样本B",
         **({"适用条件": a.condition} if a.condition else {})},
        [f"以{identity}身份选样本A，" + (f"先核实「{a.condition}」这一条件已满足，" if a.condition else "")
         + f"尝试{action}，保存标识和受理结果。", _readback(a.verb, a.record)],
        raw, f"{subject}{mode}{action}。{check}",
    )


def _shortage(raw: str, resource: str, name: str, action: str, keep: str) -> Iterator[Example]:
    unit = _RESOURCES[name]
    setup = f"在隔离环境设置{resource}为 2 {unit}，关闭其他占用和真实结算。核实其他条件满足，保存原始明细。"
    data = {"资源": resource, "可用量": 2, "请求量": 3, "单位": unit}
    attempt = f"确认{resource}不足（需 3 {unit}，仅有 2 {unit}），尝试{action}一次，记录操作标识和结果。"
    yield Example(
        f"{resource}不足时尝试{action}", "negative", setup, data,
        [attempt, f"按本次标识独立查询受理结果和生效清单，核对有无{action}成功的记录。"],
        raw, f"{resource}不足时应拒绝{action}，本次{action}不能生效。",
    )
    if keep:
        yield Example(
            f"{action}被拒后复核原始{keep}", "negative", setup, dict(data),
            [attempt, f"待处理结束，从同一资源明细独立读回{resource}，对比前后数量、关联流水和初始值。"],
            raw, f"原始{keep}应保持不变，回查值仍为 2 {unit}。",
        )


def _unique(raw: str, trigger: str, field: str) -> Iterator[Example]:
    setup = (f"隔离环境准备两份可独立{trigger}的有效输入，仅{field}相同。按实际格式替换演练编号，"
             "用查询账号确认初始无记录。保留每笔请求的独立标识。")
    yield Example(
        f"{trigger}时重复{field}的再次提交", "negative", setup, {field: "QA-101", "提交方式": "先后"},
        [f"先{trigger}第一份并确认生效，再按相同{field}提交第二份，记录两次回执。",
         f"按{field}查询有效记录并回查两笔提交明细，定位第二笔的结果和原记录。"],
        raw, f"{field}重复时应拒绝第二次提交，不能新增第二条同编号的有效记录。",
    )
    yield Example(
        f"{field}并发提交的唯一性", "idempotency", setup, {field: "QA-102", "提交方式": "同时", "独立会话": 2},
        [f"在两个独立会话填入同一未占用的{field}，在同一时刻同时提交，保留两次请求时间和回执。",
         f"核实两次处理确有重叠，待两次处理结束，按{field}回查有效记录数，对照两个请求标识。"],
        raw, f"{field}必须唯一，最多只有一条有效记录。无有效记录时另查输入和受理结果，不能据此判通过。",
    )


def _both(raw: str, action: str) -> Iterator[Example]:
    setup = "在隔离环境选取一个受控功能及一条合成业务记录，核实该角色无额外授权。固定其他条件，每组重新登录。"
    for ability, scope in product((True, False), repeat=2):
        settings = f"{'有' if ability else '无'}功能权限、数据范围{'内' if scope else '外'}"
        yield Example(
            f"{settings}尝试{action}", "permission", setup,
            {"功能权限": ability, "数据范围": scope, "目标": "样本A"},
            [f"为角色甲设置{settings}的条件。另用管理账号核实功能授权和样本A所属范围。",
             f"以甲的账号重新登录，尝试对样本A执行「{action}」。记录返回信息，按样本标识独立回查实际结果。"],
            raw, (f"两项必要条件均满足，记录{action}的实际结果，其他限制另查。" if ability and scope else
                  f"两项条件未同时满足，不得对样本A执行「{action}」。"),
        )


def access_examples(raw: str) -> Iterator[Example]:
    text = compact(raw)
    if action := personal_action(raw):
        yield from _personal(raw, action)
    elif claims := submission_pair(raw):
        yield from _submissions(raw, *claims)
    elif pair := role_read(raw):
        yield from _scope(raw, *pair)
    elif claim := access(text):
        if claim.scope:
            yield from _scope(raw, claim)
        else:
            yield _permission(raw, claim)
    elif rule := _SHORT.fullmatch(text):
        yield from _shortage(raw, *rule.groups())
    elif match := _KEY.fullmatch(text):
        if single_record(match[2]) and not re.search(r"无|未|不|仅|除|假设|可能|建议", match[2]):
            yield from _unique(raw, match[1], match[2])
    elif both := _BOTH.fullmatch(text):
        yield from _both(raw, both[1])
