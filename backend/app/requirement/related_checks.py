"""跨原句的核对建议。只将一条可追溯原句用作判定，配对条件用于构造对照。"""
import re
from collections.abc import Iterator, Sequence
from typing import NamedTuple
from unicodedata import normalize

from app.requirement.preparation_checks import (
    DUE_TIME, TICKET_REFUND, Observation, comparison_parts, display_only, excluded, penalty_charge, restricted,
)

# 原文明确指定测试对象时，不能仅凭业务动作给两个不同对象搭桥。
# 前后缀用相同的“甲/乙”表示法。不同维度（例如票和订单）不能互相替代。
_DIMENSION = r"订单|航次|审批单|申请单|工单|票号|房间|库存池"
_SUBJECT = re.compile(rf"({_DIMENSION})\s*(编号|号|ID|No\.)?\s*(为|是|[:=#])?\s*", re.I)
_TAG = re.compile(r"[甲乙丙丁]|[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*")
_BRACKETS = {"(": ")", "[": "]", "【": "】"}
_QUOTES = {"「": "」", "『": "』", "“": "”", "‘": "’", '"': '"', "'": "'", **_BRACKETS}
_MORE = re.compile(
    r"""\s*(?:(?:、|,|/|以及|和|与|及|或)\s*)?(?:["'「『“‘A-Za-z0-9甲乙丙丁]|[\[(【]\s*[A-Za-z0-9甲乙丙丁])"""
)
_PREFIX = re.compile(rf"([甲乙丙丁])(?:的)?({_DIMENSION})")


def object_ids(text: str) -> dict[str, set[str]]:
    """未提编号时没有对应键。写了编号却读不全时保留空集合，不能把前缀当成完整编号。"""
    text = normalize("NFKC", text)
    ids: dict[str, set[str]] = {}
    uncertain = set()
    for match in _SUBJECT.finditer(text):
        dim, label, marker = match.groups()
        start = match.end()
        opener = text[start:start+1]
        if opener in _QUOTES:
            end = text.find(_QUOTES[opener], start+1, start+130)
            if end < 0:
                uncertain.add(dim)
                continue
            value = text[start+1:end].strip()
            end += 1
            # “订单（已付款）”描述状态。“订单（HX01）”才标出具体订单。
            if opener in _BRACKETS and not _TAG.fullmatch(value):
                if label or marker or re.search("[A-Za-z0-9]", value):
                    uncertain.add(dim)
                continue
        elif token := _TAG.match(text, start):
            value, end = token.group(), token.end()
        else:
            if marker in (":", "#", "=") or (label and (
                marker or opener == "<" or text.startswith(("未填", "不详", "未知", "待填", "待定", "未指明"), start)
            )):
                uncertain.add(dim)
            continue
        if (not value or len(value) > 128 or re.search(r"[、,|]|未指明|未知|待填|不详|待确认", value)
                or _MORE.match(text, end)
                or re.match(r"[/@#%+_.*:\\=|-]", text[end:end+1])):
            uncertain.add(dim)
            continue
        ids.setdefault(dim, set()).add(value)
    for value, dim in _PREFIX.findall(text):
        ids.setdefault(dim, set()).add(value)
    for dim in uncertain:
        ids[dim] = set()
    return ids


def incompatible(left: str, right: str, *, require_match: bool = False) -> bool:
    a, b = object_ids(left), object_ids(right)
    if any(len(ids) != 1 for ids in (*a.values(), *b.values())):
        return True
    if require_match and a.keys() - b.keys():
        return True
    return any(a[key] != b[key] for key in a.keys() & b.keys())


def sample_ids(data) -> str:
    """样本只能阻止对象错配，不能提供业务动词、结论或额外答复。"""
    if not isinstance(data, dict):
        return ""
    text = " ".join(f"{k} {v}" for k, v in data.items() if isinstance(v, (str, int)))
    return " ".join(f"{key}:「{tag}」" for key, tags in object_ids(text).items() for tag in sorted(tags or {""}))


_NOT_ACTION = re.compile(
    r"示例|举例|待确认|是否|[?？]|仅展示|只显示|仅查看|仅查询|仅导出|不涉及|不调整|仅改名|不做|无需执行|"
    r"(?:只|仅)(?:列出|展示|核对|查阅|显示)|"
    r"(?:^|[，,])(?:系统)?(?:自动)?(?:列出|查阅|查询|导出|展示|查看|显示).{0,36}(?:明细|历史|结果|记录|流水)|"
    r"(?:不|不予|尚未|暂缓|延后再决定是否)(?:同步|自动|立即)?(?:释放|归还|换房|升舱|退票|核销|更新占用)"
)


def topics(raw: str) -> set[str]:
    # 这里只处理已分类的目标句。动作必须属于同一句，不从标题、提问或示例补条件。
    from app.requirement.preparation import _EXAMPLE, _mask

    text = _EXAMPLE.sub("◇", _mask(raw))
    if excluded(text) or _NOT_ACTION.search(text):
        return set()
    found = set()
    if re.search(r"尾款", text) and re.search(r"经销商|代理商", text) and re.search(r"主动退|自行退", text) and restricted(text):
        found.add("balance")
    if "房型" in text and re.search("库存池|配额", text) and re.search("物理房量|物理容量", text) and re.search("超配|之和|合计", text):
        found.add("quota")
    if restricted(text):
        return found
    # 无类型的入口只是核对线索。明确标成其他业务的申请单不能引出退款或代办。
    if (re.search(r"(?:^|[，,的]|退款|退票|退单|订单|尾款|待审批|待审核)\s*申请单", text)
            and re.search("待审批|待审核", raw) and re.search("显示|可见", text) and re.search("操作列|按钮|入口", text)):
        found.add("review")
    if display_only(text):
        return found
    if re.search("改房型|换房|升舱|调换房型", text) and re.search("库存|占用", text):
        found.add("move")
    if "退票" in text and re.search("释放|归还", text) and re.search("库存池|房量", text):
        found.add("release")
    if "期票" in text and "兑换" in text and "自动核销" in text and "退款" in text:
        found.add("voucher")
    if "接站" in raw and "核销" in text and re.search("经办人|操作人|签到", text):
        found.add("checkin")
    if "航次" in text and re.search("批量转换|换单|批量更换", text) and "订单" in text:
        found.add("transfer")
    if "实名" in text and "同步" in text and re.search("开航|航次", text):
        found.add("roster")
    if "定金" in text and "全款" in text and re.search("下单|订单", text):
        found.add("payment")
    if "定金" in text and re.search("超时|逾期|到期", text) and "违约金" in text and penalty_charge(text):
        found.add("penalty")
    return found


class Check(NamedTuple):
    anchor: str
    companion: str
    reason: str
    title: str
    kind: str
    setup: str
    steps: tuple[str, ...]
    question: str

    def observation(self) -> Observation:
        return Observation(self.title, "".join(self.steps), self.setup, self.question, self.reason)


# 这是受控试验，不建立外键，不把操作手册里没有承诺的补偿、权限或时间写成规则。
CHECKS = (
    Check("release", "move", "换房改变实际占用。按订单核对退票时仍有效的占用记录。",
          "换房后部分退票与整单全退分别查库存", "state_transition",
          "在隔离环境准备两个同房型库存池、两人同住的订单及同房型他单。保存换房前后的占用编号。", (
              "完成换房，分别回查原池的解除记录和新池的有效占用，核实订单归属。",
              "一份样本仅给一人退票，同房另一人继续出行。用独立样本办理整单全退，分别保留审批与受理结果。",
              "按订单和票逐笔对照原池、新池与他单的人数、床位、整间房及实际出款。核实是否错放、重复释放或影响留住者。",
          ), "换房后按哪个时点的占用记录计算？同房仍有人时，按人数、床位还是整间房释放？"),
    Check("voucher", "checkin", "接站登记与期票核销各查自己的记录，不能共用结果。",
          "接站已登记，期票回执仍未到", "negative",
          "在隔离环境准备同单两张期票、接站登记和可暂停回执的模拟渠道，保留退款账本初值。", (
              "甲票兑换后暂停其核销回执，让乙票先完成核销。单独为甲办理接站登记。",
              "按甲票申请退款，核对期票状态、接站时间、申请结果与实际出款，检查是否误用了乙票或接站记录。",
              "恢复甲票回执后再重发一次。按票号比对核销笔数、退款状态与模拟账本，缺少渠道证据时保留未验证。",
          ), TICKET_REFUND),
    Check("roster", "transfer", "换单影响名单归属。按游客、航次和名单版本核对接收结果。",
          "批量换单中断后旧名单回执迟到", "recovery",
          "在隔离环境准备两笔不同游客的旧单，保留名单版本，使用测试时钟和模拟接收端。", (
              "在开航日手动同步旧名单，暂存旧批次回执。批量换单时令其中一笔旧单取消后新单生成失败。",
              "按旧单核对新单和游客归属，记录已成功项。按确认的恢复方式补齐失败项，触发下一次同步。",
              "先返回新批次结果，再放出迟到的旧回执。按游客和航次比对接收端最终名单、丢失项、重复项与本地记录。",
          ), "换单尚未完成时哪些游客进入下一批实名名单？以哪个版本核对迟到回执？"),
    Check("balance", "review", "发起退款的权限与审批入口分开核对。先确认是否适用于同一类申请单。",
          "经销商主动退尾款与代办审批分开核对", "permission",
          "在隔离环境准备两笔已付尾款和一笔定金，记录经销商、代办人、审批人及模拟账本。", (
              "经销商尝试主动退尾款，核对受理结果和退款流水。保留其先前打开的申请页面。",
              "仅当代办已获授权时，另用一单核对代办与审批。否则记录待确认，不把审批按钮当作发起权限。",
              "回到旧页尝试提交，按发起人、审批人和款项分别回查有效申请与实际出款。定金权限另核对。",
          ), "代办是否适用此审批流程？代办人、实际申请人和审批人的权限分别是什么？"),
    Check("penalty", "payment", "定金超时与首款阶段有关。区分到账、完成下单与任务执行。",
          "定金到期时交错处理下单与扣收", "boundary",
          "在隔离环境准备定金单、全款对照单、可控制的到期任务和模拟账本。使用已确认的费率表。", (
              "固定到期时刻，准备定金单到期前已完成、恰好到期完成、到期后仍未完成三种状态，另设全款单。",
              "延迟完成通知，先执行到期任务，补发通知后重复执行。保留完成、到账和任务处理时间。",
              "按订单核对计费档位、扣收次数与实际账本，区分全款与定金，费率或边界未知时不判金额通过。",
          ), DUE_TIME),
    Check("quota", "move", "库存池配额与实际占用分别计数。保存后核对同房型合计及换房记录。",
          "调整配额与换房并发后重开核对", "recovery",
          "在隔离环境准备同房型两个池及另一房型，保留各池配额、可售数、物理容量和订单占用。", (
              "只留一份可分配配额，两窗口并发给不同池各加一份，同时保留一笔换房前后的占用明细。",
              "从第三处重开，分别加总配额和有效占用，核对合计、超配提示、部分写入和其他房型原值。",
              "只修正失败项并按允许的方式重试。核对最新配额和订单归属，检查是否重复调配或覆盖已成功的改动。",
          ), "调低配额遇到已有占用时是否允许保存？换房与调配冲突时按哪个版本重试？"),
)


def combinations(quotes: Sequence[str]) -> Iterator[tuple[Check, str]]:
    by_topic = {}
    for quote in quotes:
        # 同一条证据中分号两侧各有已知动作时，可以对照，但仍需核实整条证据的对象。
        parts = [topics(part) for part in comparison_parts(quote)]
        if not all(parts):
            continue
        for i, actions in enumerate(parts):
            for topic in actions:
                by_topic.setdefault(topic, []).append((quote, i))
    for check in CHECKS:
        anchors, peers = by_topic.get(check.anchor, []), by_topic.get(check.companion, [])
        if len(anchors) == len(peers) == 1 and anchors[0] != peers[0]:
            anchor, peer = anchors[0][0], peers[0][0]
            if not incompatible(anchor, peer):
                yield check, anchor


def for_source(source: str, *, verified: Sequence[str] | None = None) -> tuple[tuple[Check, str], ...] | None:
    """仅在可能组成跨句对照时重新核实原句，不能用草稿里的场景或答复作为依据。"""
    from app.requirement.preparation_rules import supported_quotes

    if (not source or not re.search(r"[。\n；;].*\S", source.strip())
            or not re.search("换房|改房型|升舱|调换房型|接站|实名|尾款|违约金", source)):
        return None
    return tuple(combinations(verified if verified is not None else supported_quotes(source)))


# 同时出现时要排除错误归属的两种“核销”，不作为跨需求复用的候选。
_LINKS = [
    (c.anchor, c.companion, c.reason) for c in CHECKS if c.companion != "checkin"
] + [
    ("release", "review", "对照审批入口与通过后的退票处理。先确认单据类型，区分旧页重提和消息重放。"),
]


# 这些词只是 topics 的必要条件。新增主题没有登记时不做 SQL 粗筛。
_REQUIRED_TERMS = {
    "move": ("换房", "改房型", "升舱", "调换房型"), "release": ("释放", "归还"),
    "review": ("申请单",), "balance": ("尾款",), "quota": ("房型",),
    "transfer": ("航次",), "roster": ("实名",), "payment": ("定金",), "penalty": ("定金",),
}


def candidate_terms(wanted: set[str]) -> list[str]:
    if wanted - _REQUIRED_TERMS.keys():
        return []
    return sorted({term for key in wanted for term in _REQUIRED_TERMS[key]})


def comparisons(quotes: list[str]) -> list[tuple[str, str, str]]:
    candidates = []
    for quote in quotes:
        active = topics(quote)
        for left, right, reason in _LINKS:
            if (left in active) != (right in active):
                candidates.append((right if left in active else left, quote, reason))
    return candidates


def partial_replay(quotes: list[str], lines: list[str]) -> Iterator[Observation]:
    """只用正向动作构造额外风险检查。迟到回执、另一笔订单等示例不变成引文。"""
    # 看动作时屏蔽引号内的文案，对照编号时必须取未屏蔽的原句。
    active = [(raw, s) for raw, s in zip(quotes, lines)
              if not (excluded(s) or restricted(s) or _NOT_ACTION.search(s) or display_only(s))]
    moves = [raw for raw, s in active if re.search("换房|改房型|升舱", s) and re.search("占用|库存", s)]
    returns = [raw for raw, s in active if re.search(r"部分退票|只给.{1,8}退票|仅退一|只退一|只退1", s)]
    pairs = [(m, r) for m in moves for r in returns if not incompatible(m, r)]
    if len(pairs) != 1:
        return
    yield next(c for c in CHECKS if c.anchor == "release" and c.companion == "move").observation()
    if any("超时" in s and re.search("退票|受理", s) and not incompatible("。".join(pairs[0]), raw)
           for raw, s in active):
        yield Observation(
            "首次请求超时，重试后原回执迟到",
            "保留首次退票单请求，模拟超时后重试。先回传重试结果再放出迟到的成功回执。按同一审批明细核对退票单、库存净变动和实际出款，另查同单其他票。",
            "隔离的退票受理端与可延迟回执的模拟账本，保留每次请求编号及原审批明细。",
            "超时后怎样判断原请求已经受理？重试和迟到回执按什么标识归并？",
            "响应超时不能直接当作业务失败。无法独立核对受理结果与出款时保留未验证。",
        )
