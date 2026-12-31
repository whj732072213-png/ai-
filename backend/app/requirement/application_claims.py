"""可直接核对的提交、审批与时间声明。只读完整句，在分类副本提取参数。"""
import re
from decimal import Decimal
from typing import NamedTuple

from app.requirement.ambiguity import _OPERATOR_NAMES, _cn_to_float
from app.requirement.observable import compact
from app.requirement.source_scope import scoped_lines

SMALL_COUNT = r"(?:[1-9]\d{0,2}|[一二两三四五六七八九]|[一二三四五六七八九]?十[一二三四五六七八九]?)"
# “经理”“经办人”等职务的首字不是介词。复用同一分界以便单句和组合规则对照。
REVIEW_BY = r"(?:经由|经过|由|经(?!理|办|销|营|纪|管|济|贸|费))"
_APPLICATION_OPS = {**_OPERATOR_NAMES, "达到": ">="}
_OP = "|".join(map(re.escape, sorted(_APPLICATION_OPS, key=len, reverse=True)))
_FORBIDDEN = re.compile(r"不|并非|并未|禁止|无需|未必|假如|建议|拟定|示例|举例|计划|仅当|只有|除非|如果|或|同时|并且|以下|以上")
_FORM = re.compile(
    r"(\w{1,12})提交(\w{1,16}申请),填写(\w{1,12}(?:、\w{1,12}){1,7}),提交后由(\w{1,12})(审批|审核|复核)"
)
_GATE = re.compile(r"(\w{0,10}(?:审批|审核|复核))通过后,?才(?:能|可|可以)(提交|(?:创建|生成|开通|发布|启用|办理|发放|支付|发起|导出|提交)\w{1,18})")
_STOP = re.compile(r"(\w{0,10}(?:审批|审核|复核))驳回(?:则|后|时),?流程结束,不((?:创建|生成|开通|发布|启用|发放)\w{1,14})")
_ONE = re.compile(r"每(人|位\w{1,8}|名\w{1,8}|个\w{1,8})(?:只能|只允许)提交(?:一|1)次有效(\w{0,12}申请),重复提交(?:会|将)?(?:被|予以)拒绝")
_INACTIVE = re.compile(r"未经(\w{0,12}(?:审批|审核|复核))通过的(\w{1,12}申请)不生效")
_LEAD = re.compile(rf"(\w{{0,10}}(?:请假|休假|预约|调休|调班|出差))(?:需要|需|须|必须)提前({SMALL_COUNT})天提交(\w{{0,10}}申请)")
_CALENDAR = re.compile(r"(\w{1,12})天数(?:以|按)自然日计算,最小(?:\1)?单位为(半|0\.5|一|1)天")
_REVIEW = re.compile(
    rf"([^\W\d_]{{1,18}}?)({_OP})(\d{{1,10}}(?:\.\d{{1,4}})?|{SMALL_COUNT})(元|天|小时|件|份|张|人|次|条|笔|个)"
    rf"(?:时|的)?,?(必须|需要|需|应当|须|无需|无须|不需要|不必){REVIEW_BY}?(\w{{1,15}}?)(二次|再次|首次)?(审批|复核|审核)"
)
_PATTERNS = {
    "form": _FORM, "gate": _GATE, "stop": _STOP, "one": _ONE, "inactive": _INACTIVE,
    "lead": _LEAD, "calendar": _CALENDAR, "review": _REVIEW,
}


class Claim(NamedTuple):
    kind: str
    parts: tuple[str, ...]


def number(text: str) -> Decimal:
    """仅在已匹配的小整数或十进制数上调用。中文数词只允许常用的两位以内写法。"""
    return Decimal(text) if text.isascii() else Decimal(int(_cn_to_float(text)))


def application(raw: str) -> Claim | None:
    text = compact(raw)
    for kind, pattern in _PATTERNS.items():
        m = pattern.fullmatch(text)
        if not m:
            continue
        parts = m.groups("")
        if kind == "review":
            field, comparison, value, unit, duty, role, stage, action = parts
            if (_FORBIDDEN.search(field + role) or role in ("二次", "再次", "首次") or role.endswith("经")
                    or (unit not in ("元", "天", "小时") and "." in value)):
                return None
            if comparison == "达到" and (unit != "天" or re.search(r"未|没有|没能|预计|可能|预期|希望|一旦|直至", field)):
                return None
            if duty in ("无需", "无须", "不需要", "不必"):
                kind = "exempt"
            return Claim(kind, (field, _APPLICATION_OPS[comparison], value, unit, role, stage+action))
        if any(_FORBIDDEN.search(part) for part in parts):
            return None
        if kind == "form" and len(set(parts[2].split("、"))) != len(parts[2].split("、")):
            return None
        return Claim(kind, parts)
    return None


def paired_amount(raw: str, source: str) -> Claim | None:
    """只有对象、金额、审批人与环节一致且比较区间正好互补，才按对照组组织边界。"""
    if not source or "元" not in raw or not re.search("无需|无须|不需要|不必", source):
        return None
    current = application(raw)
    if not current or current.kind not in ("review", "exempt"):
        return None
    field, op, literal, unit, role, action = current.parts
    if unit != "元":
        return None
    inverse = {"<": ">=", "<=": ">", ">": "<=", ">=": "<"}[op]
    other = "review" if current.kind == "exempt" else "exempt"
    for scope, line, _ in scoped_lines(source):
        if scope not in (None, "rules"):
            continue
        for clause in line.split("。"):
            if clause != raw and (claim := application(clause)) and claim.kind == other:
                obj, sign, amount, currency, actor, task = claim.parts
                if ((obj, sign, currency, actor, task) == (field, inverse, unit, role, action)
                        and number(literal) == number(amount) and number(amount) > 0):
                    return current
    return None
