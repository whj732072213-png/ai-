"""未付款关单。到期、扫描和处置清单分别解释，失败条件须能回到同组动作。"""
import re
from typing import NamedTuple

from app.requirement.application_claims import SMALL_COUNT
from app.requirement.payment_flow import payment_text
from app.requirement.service_contracts import count


class Effect(NamedTuple):
    key: str
    quote: str


class Closing(NamedTuple):
    kind: str
    minutes: int = 0
    choices: tuple[int, ...] = ()
    actions: tuple[Effect, ...] = ()
    recovery: str = ""
    retries: int = 0


_DURATION = rf"{SMALL_COUNT}(?:分钟|小时)"
_DEADLINE = re.compile(
    rf"订单(?:创建|生成)后({_DURATION})(?:仍)?(?:未完成支付|未支付)(?:时|则)?自动关闭(?:订单)?"
    rf"(?:,该时长由(?:运营)?后台配置,可选值为({_DURATION}(?:、{_DURATION}){{1,9}}),按业务线(?:维度)?配置)?"
)
_SCAN = re.compile(rf"关单任务(?:由定时任务)?每({SMALL_COUNT})?(分钟|小时)扫描(?:一|1)次到期订单")
_GROUP = re.compile(rf"关单(?:动作|操作)(?:包含|包括)({SMALL_COUNT})步")
_RECOVERY = re.compile(
    rf"({SMALL_COUNT})步(?:动作|操作)(?:需|须|必须)保证最终一致(?:性)?,任一(?:步骤|动作)失败(?:时)?进入重试队列,"
    rf"重试({SMALL_COUNT})次仍失败时告警"
)
_TAIL = re.compile(r"(?:[。；;\n]\s*)([\d零一二两三四五六七八九十 ]{1,8}步(?:动作|操作)[^。；;\n]+)$")
_STEPS = {
    "order": re.compile(r"关闭订单并将状态(?:置|设)为已关闭"),
    "stock": re.compile(r"释放(?:已)?锁定的库存"),
    "coupon": re.compile(r"退回未使用的优惠券并恢复其可用状态"),
    "payment": re.compile(r"关闭该订单下所有未完成的支付单"),
    "channel": re.compile(r"向渠道关闭已生成但未支付的预支付单"),
}


def _minutes(value):
    n = count(value[:-2])
    return n * 60 if value.endswith("小时") else n


def recovery_tail(raw: str) -> bool:
    return bool(re.match(r"^[\d零一二两三四五六七八九十 ]{1,8}步(?:动作|操作).*(?:重试|一致|告警)", raw.strip()))


def linked_closing(head: str, tail: str) -> bool:
    return bool("关单" in head and re.match(r"关单(?:动作|操作)(?:包含|包括)", payment_text(head))
                and recovery_tail(tail))


def _effects(raw: str) -> Closing | None:
    text = raw.strip().removesuffix("。")
    recovery = ""
    if tail := _TAIL.search(text):
        recovery = tail[1].strip()
        text = text[:tail.start()].strip()
    prefix = re.split("[：:]", text, maxsplit=1)
    if len(prefix) != 2 or not (head := _GROUP.fullmatch(payment_text(prefix[0]))):
        return None
    expected = count(head[1])
    parts = re.split("[；;]", prefix[1])
    if not 2 <= expected <= len(_STEPS) or len(parts) != expected:
        return None
    effects = {}
    for part in parts:
        value = payment_text(part)
        key = next((name for name, pattern in _STEPS.items() if pattern.fullmatch(value)), None)
        if key is None or key in effects:
            return None
        effects[key] = Effect(key, part.strip())
    retries = 0
    if recovery:
        policy = _RECOVERY.fullmatch(payment_text(recovery))
        if not policy or count(policy[1]) != expected:
            return None
        retries = count(policy[2])
    return Closing("effects", actions=tuple(effects.values()), recovery=recovery, retries=retries)


def closing(raw: str) -> Closing | None:
    if not ("关单" in raw or "自动关闭" in raw):
        return None
    text = payment_text(raw)
    if not text:
        return None
    if m := _DEADLINE.fullmatch(text):
        minutes = _minutes(m[1])
        options = tuple(map(_minutes, m[2].split("、"))) if m[2] else ()
        if options and (minutes not in options or len(set(options)) != len(options)):
            return None
        return Closing("due", minutes, options)
    if m := _SCAN.fullmatch(text):
        return Closing("scan", _minutes((m[1] or "1") + m[2]))
    if "关单" in text:
        return _effects(raw)
    return None


def incomplete_closing(raw: str) -> bool:
    if recovery_tail(raw):
        return True
    if "关单" not in raw and "自动关闭" not in raw:
        return False
    text = payment_text(raw)
    looks_like_list = text.startswith(("关单动作包含", "关单动作包括", "关单操作包含", "关单操作包括"))
    has_deadline = re.match(
        r"^订单(?:创建|生成)后[^,;。]{0,26}(?:分钟|小时)(?:仍)?(?:未完成支付|未支付)(?:时|则)?自动关闭", text
    )
    return bool(looks_like_list or has_deadline) and closing(raw) is None


def closing_setting(rule: Closing) -> tuple[str, tuple]:
    if rule.kind == "scan":
        return "关单任务的扫描周期", (rule.minutes,)
    if rule.kind == "due":
        return "未支付关单的时长及可选范围", (rule.minutes, tuple(sorted(rule.choices)))
    return "关单处置和重试次数", (tuple(sorted(action.key for action in rule.actions)), rule.retries)


def closing_dimensions(rule: Closing):
    """仅相同的已声明维度能互相冲突。未写配置项或重试次数不视为零。"""
    if rule.kind == "due":
        yield "未支付关单时长", (rule.minutes,)
        if rule.choices:
            yield "未支付关单的可选时长", tuple(sorted(rule.choices))
    elif rule.kind == "effects":
        yield "关单处置清单", tuple(sorted(a.key for a in rule.actions))
        if rule.recovery:
            yield "关单失败后的重试次数", (rule.retries,)
    else:
        yield closing_setting(rule)
