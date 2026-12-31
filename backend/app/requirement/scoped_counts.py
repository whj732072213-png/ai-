"""明确计数对象、范围与重置事件后再使用数量。不同维度不能套用同一个限额。"""
import re
from typing import NamedTuple

from app.requirement.application_claims import SMALL_COUNT, number


class Monthly(NamedTuple):
    actor: str
    action: str
    limit: int
    unit: str
    item: str


class Confirmations(NamedTuple):
    task: str
    role: str
    action: str


class Reservation(NamedTuple):
    actor: str
    item: str


class Uploads(NamedTuple):
    limits: tuple[tuple[str, int], ...]
    unit: str
    item: str


CountRule = Monthly | Confirmations | Reservation | Uploads
_ACTOR = r"人|员工|用户|会员|客户|学生|教师|学员|居民|读者"
_MONTH = re.compile(
    rf"每(?:个|名|位)?({_ACTOR})每(?:个)?月(?:最多|至多)(?:可)?(领取|领用|申领)({SMALL_COUNT})(张|份|个)"
    r"([\u4e00-\u9fff]{1,8}(?:券|票|卡|名额|礼包))"
)
_RESET = re.compile(
    r"(?:上月|上个月)(?:已|已经)?(领用|领取|申领|领)过?的([\u4e00-\u9fff]{2,10})"
    r"(?:不计入|不占用|不算入)(?:本月|当月)(?:的)?(?:限额|额度|数量)"
)
_CONFIRM = re.compile(
    r"([\u4e00-\u9fff]{1,8}(?:作废|放行|生效|支付|发放|解锁|退款|撤销|出库|发布|盖章))"
    r"(?:需|必须|需要|须)由(?:两|二|2)名不同的?([\u4e00-\u9fff]{2,9})分别(确认|复核|审核|审批)"
)
_ONCE = re.compile(r"同一(?:个人|人|名人员)(?:多次|重复)(确认|复核|审核|审批)(?:只|仅)(?:计|算)(?:一|1)次")
_BOOK = re.compile(
    rf"同一(?:位|个|名)?({_ACTOR})(?:在)?同一(?:个)?时段(?:只能|仅能|只允许|仅允许)"
    r"(?:预订|预约)(?:1|一)(?:个|间|处)(会议室|工位|座位|教室|诊室|场地|球场|车位|自习室|房间)"
)
_RELEASE = re.compile(r"(?:预约|预订)?取消(?:成功)?后,?(?:该|原|此)时段(?:立即|马上)释放")
_ROLE = r"(?:普通|高级|企业|机构|个人|正式|实习|签约|付费|免费|钻石|金卡|银卡|试用|认证|注册|新|老)(?:会员|员工|用户|客户|商户|租户)"
_UPLOAD = re.compile(rf"({_ROLE})(?:最多|至多)(?:可以|可)?上传({SMALL_COUNT})(个|张|件|份)(附件|文件|图片|照片|材料|凭证|文档)")
_BLOCK = re.compile(r"不|无须|无需|之前|上次|原本|之后|未|暂|示例|目前|过去|现状|计划|只|仅|已|建议|是否|可能|用于|并|仍|但")


def associated_count(first: str, second: str) -> bool:
    """这里只判断两句有没有关联。实际授权仍须完整匹配计数和范围。"""
    return bool(
        _MONTH.fullmatch(first)
        and second.startswith(("上月", "上个月"))
        or _CONFIRM.fullmatch(first)
        and second.startswith("同一")
        or _BOOK.fullmatch(first)
        and _RELEASE.fullmatch(second)
    )


def counted_rule(text: str) -> CountRule | None:
    if "上传" in text and ("最多" in text or "至多" in text):
        rows = re.split("[,;]", text)
        roles = {}
        unit = item = ""
        for row in rows:
            if not (m := _UPLOAD.fullmatch(row)) or m[1] in roles:
                return None
            if roles and (unit, item) != (m[3], m[4]):
                return None
            unit, item = m[3], m[4]
            if unit == "张" and item not in ("照片", "图片", "凭证"):
                return None
            roles[m[1]] = int(number(m[2]))
        return Uploads(tuple(roles.items()), unit, item)
    pieces = re.split("[。;]", text, maxsplit=1)
    if len(pieces) != 2:
        return None
    first, second = pieces
    if (m := _MONTH.fullmatch(first)) and (reset := _RESET.fullmatch(second)):
        if _BLOCK.search(m[5]) or m[5] != reset[2] or reset[1] not in ("领", m[2]):
            return None
        return Monthly(m[1], m[2], int(number(m[3])), m[4], m[5])
    if (m := _CONFIRM.fullmatch(first)) and (repeat := _ONCE.fullmatch(second)):
        if m[3] != repeat[1] or _BLOCK.search(m[1] + m[2]):
            return None
        return Confirmations(*m.groups())
    if (m := _BOOK.fullmatch(first)) and _RELEASE.fullmatch(second):
        return Reservation(*m.groups())
    return None
