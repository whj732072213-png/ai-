"""退一项的同单对照。人数只选合成样本，不能据此认定业务人数上限。"""
from dataclasses import replace
import re
from unicodedata import normalize

from app.fixtures.samples import BASIC


def _party(count: int):
    # 旧的 partial 保留原编号、摘要和三行数据，旧记录和已复制的命令仍可回放。
    original = BASIC["partial"]
    target, companion, control = original.initial
    peers = tuple(
        dict(companion, role=f"同行未退 {index}", ticket_ref=f"TB{index}")
        for index in range(1, count)
    )
    return replace(
        original,
        name=f"同单 {count} 张退 1 张 · 他单对照 1 张",
        initial=(target, *peers, control),
        steps=(original.steps[0], f"只释放申请票一次，同单其余 {count - 1} 张和他单 1 张保持占用"),
    )


# 固定目录，原文的数字不能直接决定生成几行，也不向样本写入原文中的业务值。
PARTIES = {f"partial_{n}": _party(n) for n in range(3, 11)}
_NUMBERS = {word: i for i, word in enumerate("零一二三四五六七八九十")} | {"两": 2}
_NUMBERS.update({str(i): i for i in range(1, 11)})
_DIGITS = r"\d零〇一二三四五六七八九十百千万两几"
_AMOUNT = re.compile(rf"(?<![{_DIGITS}.])([{_DIGITS}]+)(?:名|位|人|张|个床位)")
_GROUP = re.compile(r"(?:同行|同单|同一订单|同一笔订单|一单|订单内)(?:中|内|共|有|为){0,3}$")
_TARGET = re.compile(r"(?:退订|取消|退票|退)(?:其中|了)?$")
_ACTION = re.compile(r"(?:游客|乘客|旅客|船票|票)?(?:临时|申请|需要|要|办理)?(?:取消|退订|退票)")
_UNCLEAR = re.compile(
    rf"至少|至多|最多|不少于|不超过|以上|以下|[{_DIGITS}](?:到|至|或|[~～-])[{_DIGITS}]|"
    r"一半|多人|多张|全部退|整单退|全单退|均退|全退|按比例|批量"
)


def _compact(text: str):
    return re.sub(r"\s+", "", normalize("NFKC", text))


def partial_recipe(rule: str, source: str) -> str | None:
    """已核对退订释放动作，只在同一条规则能分清总数和申请数时扩大样本。"""
    text = _compact(rule)
    whole = _compact(source) or text
    matches = list(_AMOUNT.finditer(text))
    # 其他片段可能才是总数或补充条件。不能把不同段的数量拼到本条规则上。
    if _AMOUNT.findall(whole) != [m[1] for m in matches]:
        return None
    if _UNCLEAR.search(text):
        return None
    if not matches:
        return "partial"
    if len(matches) > 2:
        return None
    group = None
    single = False
    for m in matches:
        before, after = text[:m.start()], text[m.end():]
        n = _NUMBERS.get(m[1])
        if _GROUP.search(before) or after.startswith("同行"):
            if group is not None or not n:
                return None
            group = n
        elif n == 1 and not single and (_TARGET.search(before) or _ACTION.match(after)):
            single = True
        else:
            return None
    if not single and not re.search(r"单张(?:船)?票|单个床位", text):
        return None
    if group is None or group == 2:
        return "partial"
    key = f"partial_{group}"
    return key if key in PARTIES else None
