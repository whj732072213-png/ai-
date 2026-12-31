"""只在各自成立且分组唯一时分开并列要求。外部取证始终使用原始区间。"""
import re
from typing import NamedTuple

from app.requirement.appearance_scope import independent_appearance
from app.requirement.calculation_rules import formula
from app.requirement.contract_intent import deferred
from app.requirement.decision_conflicts import decision_conflicts
from app.requirement.explicit_contracts import contract_dimensions, explicit_contract, pending_qualification
from app.requirement.source_scope import SCOPE_LIMIT, mask_quotes
from app.requirement.staffing import unresolved_policies


class Span(NamedTuple):
    start: int
    end: int
    quote: str


_QUOTES = {"“": "”", "「": "」", "‘": "’", "『": "』", '"': '"', "'": "'"}
_PAIRS = {"（": "）", "(": ")", "【": "】", "[": "]", "{": "}", "《": "》", **_QUOTES}
_CLOSE = frozenset(_PAIRS.values())
_INTRO = re.compile(r"^(?:\d+[.、）)]\s*|[-*•]\s+)?(?:若|如果|仅当|只有|当[^，；;]{1,100}时|在.+情况下|除非|针对|对于|仅限)")
_REFERENCE = re.compile(r"^(?:\d+[.、）)]\s*|[-*•]\s+)?(?:超过阈值|以上|上述|否则|例外|但|另有|其余方式)")
_GROUP_GUARD = re.compile(
    r"^(?:并非|并不是|不是要求|不再?要求|未要求|未确定|未明确|禁止以下|下期|下一?个?版本|旧版|"
    r"示例|举例|样例|反例|假设|建议|计划|仅在|仅供|以下为|暂时?不|不支持以下|以下.{0,8}不适用)"
)
_WRAP = re.compile(r"(?<=[；;])[ \t]*\r?\n[ \t]*")


def _outside(text: str, delimiters: str) -> list[Span]:
    """不把引文、括号内的分隔符当作边界。残缺的引文或分隔符不产生片段。"""
    parts = []
    start = 0
    stack = []
    for i, ch in enumerate(text):
        if stack and ch == _PAIRS[stack[-1]]:
            stack.pop()
        elif stack and stack[-1] in _QUOTES:
            continue
        elif ch in _PAIRS:
            stack.append(ch)
        elif ch in _CLOSE:
            return []
        elif not stack and ch in delimiters:
            if not (quote := text[start:i].strip()):
                return []
            offset = text.index(quote, start, i)
            parts.append(Span(offset, offset + len(quote), quote))
            start = i + 1
    if stack or not parts or not (quote := text[start:].strip()):
        return []
    offset = text.index(quote, start)
    parts.append(Span(offset, offset + len(quote), quote))
    return parts


def semicolon_spans(text: str) -> list[Span]:
    return _outside(text, "；;")


# 逗号比句号弱。只考察自带业务对象的下一句，不切开清单、承接动作或时间顺序。
_TOPIC = (r"(?:[\u4e00-\u9fff]{0,6}(?:订单|工单|申请|发票|合同|报销单|表单|报表|档案|清单|记录|"
          r"员工编号|工号|编码|编号|库存|额度|余额|数量|金额|名额|附件|文件|接口|权限)|"
          r"(?:单次|每次)(?:最多|上传)|(?:同一|每个)(?:公司|企业|仓库|部门|租户)|请假期间)")
_PARALLEL = re.compile(r"[,，][ \t]*(?:(?:另外|此外|同时)[ \t]*[,，]?[ \t]*)?(?="+_TOPIC+r")")
_JOIN = re.compile(r"(?:另外|此外|同时)(?:[ \t]*[,，])?[ \t]*")
_FOLLOW = re.compile(r"^(?:再|接着|然后|随后|并|且|还需|而|该|其|此|本次|上述|完成后|之后|从而|否则|但|"
                     r"即|包括|如|若|当|仅|这|除|必须|需|应|不得|禁止|不允许|请(?!假)|保留|超过|不足|退回|驳回|"
                     r"第[零一二三四五六七八九十0-9]|只退|普通员工|普通用户|另一|另外|剩余|其余|提示|[0-9])")
_TOPIC_START = re.compile(_TOPIC)


def _parallel_tokens(text: str) -> list[Span]:
    parts = _outside(text, "；;，,")
    if not 2 <= len(parts) <= 24 or _INTRO.match(text) or _GROUP_GUARD.match(text):
        return []
    # 连接词在证据之外，原文和每个子句的偏移量保持不变。
    starts = [0]
    ends = []
    for idx, part in enumerate(parts[1:], 1):
        start = part.start
        if part.quote in ("同时", "此外", "另外"):
            continue
        if joiner := _JOIN.match(part.quote):
            start += joiner.end()
        body = text[start:part.end]
        if not _TOPIC_START.match(body) or _FOLLOW.match(body):
            continue
        previous = idx - 1
        if parts[previous].quote in ("同时", "此外", "另外"):
            previous -= 1
        if previous < 0:
            return []
        starts.append(start)
        ends.append(parts[previous].end)
    if len(starts) < 2 or len(starts) > 10:
        return []
    ends.append(len(text))
    return [Span(a, b, text[a:b]) for a, b in zip(starts, ends, strict=True)]


def independent_parts(raw: str) -> tuple[Span, ...]:
    """所有组必须独立、完整且分组唯一，优先保留已有的整句和分号约定。"""
    if len(raw) > 8192:
        return ()
    strong = "；" in raw or ";" in raw
    possible = len(raw) <= 1000 and _PARALLEL.search(raw)
    if not strong and not possible:
        return ()
    text = raw.rstrip().removesuffix("。")
    if text.endswith(("；", ";")):
        text = text[:-1].rstrip()
    if explicit_contract(text) or formula(text):
        return ()
    if strong and (result := _unique_groups(text, semicolon_spans(text))):
        return result
    return _unique_groups(text, _parallel_tokens(text)) if possible else ()


def _unique_groups(text: str, tokens: list[Span]) -> tuple[Span, ...]:
    n = len(tokens)
    if not 2 <= n <= 24:
        return ()
    # 只向后扩展已到达的边界。每个位置保留唯一一条路径，None 表示多解。
    paths: dict[int, tuple[Span, ...] | None] = {0: ()}
    for i, token in enumerate(tokens):
        if i not in paths or _REFERENCE.match(token.quote):
            continue
        for j in range(i + 1, n + 1):
            start, end = token.start, tokens[j - 1].end
            if end - start > 1000:
                break
            part = text[start:end]
            if j < n and _INTRO.match(part):
                continue
            # “本轮调整…，同时将…”仅在两项有独立目标、后一项完整且可判定时拆开。
            # 第一项的视觉目标未写清时仍留待确认。普通逗号不能解除后续约束。
            visual = (i == 0 and j == 1 and n == 2
                      and re.fullmatch(r"[，,][ \t]*(?:同时|另外|此外)[ \t]*[，,]?[ \t]*", text[end:tokens[1].start])
                      and independent_appearance(part))
            if not (visual or explicit_contract(part) or formula(part)):
                continue
            prefix = paths[i]
            paths[j] = None if j in paths or prefix is None else (*prefix, Span(start, end, part))
    result = paths.get(n)
    # 同组多道算式沿用既有的逐式计算和核对方式，不改变已审公式组的依据。
    if result and len(result) >= 2 and any(not formula(s.quote) for s in result):
        return result
    return ()


def unresolved_group(text: str) -> bool:
    """只知道“超过阈值”或仅当某条件成立时，不把两段擅自解释为相互独立。"""
    if not ("；" in text or ";" in text):
        return False
    parts = semicolon_spans(text.rstrip().rstrip("；;"))
    if not parts or explicit_contract(text):
        return False
    return (any(pending_qualification(a.quote, b.quote) for a, b in zip(parts, parts[1:]))
            or any(p.quote.startswith("超过阈值") for p in parts)
            or parts[0].quote.startswith("仅当") and explicit_contract(parts[0].quote))


def shared_scope(text: str) -> bool:
    """只用于多段文字。范围、否定或引用关系未解除时不能单独使用后一项。"""
    if not ("；" in text or ";" in text):
        return False
    if _INTRO.match(text) or _GROUP_GUARD.match(text) or unresolved_group(text):
        return True
    return any(SCOPE_LIMIT.fullmatch(p.quote) or deferred(p.quote) for p in semicolon_spans(text)[1:])


def detached_contract(before: str, quote: str, after: str) -> bool:
    """旧引文从一组中间开始时，也须防止越过外层引号、前提或尾随条件。"""
    if ("；" not in before and ";" not in before and "；" not in after and ";" not in after):
        return False
    if not (explicit_contract(quote) or formula(quote)):
        return False
    left = re.split("[。！？?!\n]", _WRAP.sub(" ", mask_quotes(before)))[-1]
    right = re.split("[。！？?!\n]", _WRAP.sub(" ", mask_quotes(after)), maxsplit=1)[0].rstrip()
    if right.endswith(("；", ";")):
        right = right[:-1]
    if not re.search("[；;]", left + right):
        return False
    full = left + quote + right
    if shared_scope(full.strip()):
        return True
    if left.rstrip().endswith(("；", ";")) or right.lstrip().startswith(("；", ";")):
        spans = semicolon_spans(full)
        # 引号或括号里的“分号”不是独立条款的起止位置。
        return (not spans or left.rstrip().endswith(("；", ";")) and not any(p.start == len(left) for p in spans)
                or right.lstrip().startswith(("；", ";")) and not any(p.end == len(left) + len(quote) for p in spans))
    return False


def _settings_clauses(text: str):
    """仅用于整段引文复核。引号内不分句，连续分号的原有分组优先。"""
    if parts := independent_parts(text):
        yield from (part.quote for part in parts)
        return
    if "。" not in text.rstrip("。") and "\n" not in text:
        return
    start = 0
    for marker in re.finditer(r"[。\n]+", mask_quotes(text) + "。"):
        sentence = text[start:marker.start()].strip()
        start = marker.end()
        if parts := independent_parts(sentence):
            yield from (part.quote for part in parts)
        elif sentence:
            yield sentence.rstrip("；;").rstrip()


def conflicting_settings(text: str) -> bool:
    """整组沿用旧版证据时，同样不能用一组内的相反约定作判定。"""
    if not re.search(r"[。；;\n]", text.rstrip("。")) and not _PARALLEL.search(text):
        return False
    if unresolved_policies(text):
        return True
    seen = {}
    quotes = list(_settings_clauses(text))
    if any(decision_conflicts(enumerate(quotes))):
        return True
    for quote in quotes:
        if rule := formula(quote):
            key = ("formula", rule.result)
            if seen.setdefault(key, rule.signature) != rule.signature:
                return True
        for key, value in contract_dimensions(quote):
            if seen.setdefault(key, value) != value:
                return True
    return False
