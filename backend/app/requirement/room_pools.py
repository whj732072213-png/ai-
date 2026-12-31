"""只识别同一房型的多池求和与明确的保存阻断，保留原句用于取证。"""
import re
from typing import NamedTuple

from app.requirement.source_scope import compact


class PoolBlock(NamedTuple):
    warning: bool
    retry: bool


_SUM = re.compile(
    r"(?:若|当|如果)?同一(?:个)?房型(?:下|的|在)?(?:分配到|分配至)?"
    r"(?:各个?|所有|全部|多个)(?:库存)?池(?:中)?(?:分配|投放)?的?(?:房间数|间数|配额|投放量)?"
    r"(?:之和|总和|合计)(?:超过|超出|大于|>)了?(?:该房型的?)?物理(?:房量|容量)(?:时)?"
)
_STOP = r"(?:无法|不能|不允许|禁止|阻止|拒绝|不可|不得)保存"
_NOTICE = r"(?:提示(?:超配|「超配」|“超配”)|显示超配提示)"
_JOIN = r",?(?:并且|并|且)?"
_BLOCK = re.compile(
    r"(?:保存(?:「航次库存配置」(?:或「维护库存池配额」)?|「维护库存池配额」)?时,?)?(?:则)?(?:系统)?"
    rf"(?:{_NOTICE}{_JOIN}{_STOP}|{_STOP}(?:{_JOIN}{_NOTICE})?)"
)
_RETRY = re.compile(
    r"(?:检查并)?(?:调减|调低|下调|减少)(?:各|各个|单个)?(?:库存)?池?配额"
    r"(?:,确保「已分配合计(?:≤|<=)物理容量」)?后(?:重新|再次)(?:点击)?保存"
)


def pool_block(raw: str) -> PoolBlock | None:
    """兼容故障表的“现象 | 原因 | 纠正”和一句话的“条件，结果”。不跨句借用动作。"""
    if "房型" not in raw or "保存" not in raw or "池" not in raw or "\n" in raw:
        return None
    text = compact(raw)
    if "|" in text:
        fields = text.split("|")
        if len(fields) not in (2, 3) or not _SUM.fullmatch(fields[1]):
            return None
        action, retry = fields[0], fields[2] if len(fields) == 3 else ""
    else:
        match = _SUM.match(text)
        if not match:
            return None
        tail = text[match.end():].removeprefix(",")
        response = _BLOCK.match(tail)
        if not response:
            return None
        action = response[0]
        suffix = tail[response.end():]
        if suffix and suffix[0] not in ",;":
            return None
        retry = suffix[1:]
    if not _BLOCK.fullmatch(action) or (retry and not _RETRY.fullmatch(retry)):
        return None
    return PoolBlock("超配" in action, bool(retry))
