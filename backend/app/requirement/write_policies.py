"""带有状态限制的修改和混合批次导入。只把同一对象的完整相邻约束放在一起。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import compact


class RecordEdit(NamedTuple):
    record: str
    event: str
    field: str
    submit: str = ""
    actor: str = ""
    after_allowed: bool = False


class ReviewedEdit(NamedTuple):
    event: str
    field: str
    owner: str
    review: str


class RowImport(NamedTuple):
    collection: str
    key: str
    atomic: bool
    show_lines: bool | None = None
    reject_all: bool = False
    stopped: bool = False


# 对象和字段可变化。否定、推断、范围、例外以及第二个并列操作不能被解析成名称。
_NAME = r"[\u4e00-\u9fffA-Za-z]{2,14}"
_UNSAFE = re.compile(
    r"未|否|不|禁止|不可|无需|不得|应当|必须|允许|不能|仅|只|限|已经|除|如果|若|当|但|可能|暂|计划|拟|当前|"
    r"原有|历史|旧版|上版|下期|示例|例如|假设|建议|也可|或者|并|同时|以及|重复|跳过|无效|以后|以往|仍|之前"
)
_EVENT = r"发货|出库|关闭|确认|审核|审批|签署|签收|派单|开票|出票|生效|提交|支付|付款|锁定|发车|发布|归档|结算"
_BEFORE = re.compile(rf"({_NAME})({_EVENT})(?:之前|前)(?:允许|可以|可)(修改|变更|更改)({_NAME})")
_AFTER = re.compile(rf"(?:{_NAME})?(?:{_EVENT})(?:之后|后)(?:禁止|不可|不允许|不得|不能|可|允许|仍)")
_EDIT = re.compile(
    _BEFORE.pattern + r"(?:,(?:\1)?|[。;]\1)\2(?:之后|后)(?:禁止|不可|不允许|不得|不能)\3(?:\4)?"
    rf"(?:,即使({_NAME})已打开(?:展示|显示)旧状态的编辑页(?:面)?,(保存|提交)时(?:也|仍)?必须(?:拒绝|拦截))?"
)
_CONTINUE = re.compile(
    _BEFORE.pattern + r"[,。;]\1\2(?:之后|后)(?:仍可|仍然可以|仍允许|可继续|可以继续|允许继续)\3\4"
)
_REVIEW = re.compile(
    rf"仅在({_EVENT})前(?:允许|可以|可)修改({_NAME}),(?:已)?({_EVENT})后申请修改(由|无需)"
    rf"(客服|主管|仓管员|管理员|财务|店长|经理)(复核|审核|审批)(?:,但({_NAME})免审)?"
)
_STALE = re.compile(
    rf"(?:提交|编辑|详情|修改)?页(?:面)?打开后,?(?:若|如果|当)({_NAME})(?:已变为|变为|变成|变更为)(?:已)?({_EVENT}),"
    r"(保存|提交)时(?:也|仍)?(?:必须|要|需|应)(?:拦截|阻止|拒绝)"
)
_IMPORT = rf"(?:批量)?导入({_NAME})时,?"
_OTHER_ROWS = r"(?:其他|其余)有效(?:行|记录)(?:照常|继续|正常|仍然|仍)?(?:导入|写入|入库)"
_ROW = re.compile(
    _IMPORT + rf"({_NAME})重复的(?:数据)?(?:行|记录)(?:不入库|不写入|跳过|不导入)," + _OTHER_ROWS
)
_ATOMIC = re.compile(
    _IMPORT + rf"({_NAME})重复(?:时|则)(?:整批|全部)回滚,(?:其他|其余)有效行也不(?:入库|写入|导入)"
)
_TRIGGER = _IMPORT + rf"只要有(?:一|1)(?:个|条|行)重复(?:的)?({_NAME}),(?:就)?"
_REJECT = re.compile(_TRIGGER + r"整批拒绝,所有(?:行|记录)都不得写入")
_SKIP = re.compile(_TRIGGER + r"只拒绝重复(?:行|记录)," + _OTHER_ROWS)
# “停止”只说明后续动作。前面已校验的记录是否保留，必须有独立依据。
_STOP = _IMPORT + rf"(?:出现|发现|遇到)重复的?({_NAME}?)(?:就|即|时)(?:停止|中止|终止)整批导入"
_STOP_ONLY = re.compile(_STOP)
_STOP_WITH_EFFECT = re.compile(
    _STOP + r",(?:已经|已)(?:校验|验证)通过的(?:记录|数据|行)"
    r"((?:也|同样)(?:不保存|不写入|不入库|不得保存|不得写入|不得入库)|(?:仍|仍然|继续)(?:保存|写入|入库))"
)
_LINES = re.compile(
    r"(?:页面|(?:导入)?结果)(?:中)?(必须|需要|需|应当|应|不得|禁止)?(?:列出|显示|展示)(?:失败行号|被跳过的行号)"
)
_OPEN_PAGE = re.compile(r"^(?:提交|编辑|详情|修改)?页(?:面)?打开后")
_REPORT = re.compile(r"^(?:页面|(?:导入)?结果)(?:中)?.{0,20}行号")


def _valid(*names):
    return all(not _UNSAFE.search(name) for name in names)


def _single_key(name, key):
    # 比较词或数量不能被吸收到判重字段，不能把“累计三次”理解成“一次即停”。
    return _valid(name, key) and not re.search(
        r"和|与|或|且|已|时|则|就|即|免|可|需|为|的$|达|超|满|累计|连续|以上|以下|大于|小于|等于|至少|至多|"
        r"在|之后|之前|再|才|经|按|[一二三四五六七八九十百两多](?:次|条|个|行|笔|组)", key
    )


def incomplete_stop(raw: str):
    if len(raw) <= 125 and "整批导入" in raw and (partial := _STOP_ONLY.fullmatch(compact(raw))):
        if _single_key(*partial.groups()):
            return partial.groups()
    return None


def _row_import(text: str) -> RowImport | None:
    if match := _STOP_WITH_EFFECT.fullmatch(text):
        name, key, effect = match.groups()
        if _single_key(name, key):
            return RowImport(name, key, atomic="不" in effect, stopped=True)
        return None
    parts = re.split(r"[。;]|,(?=页面|(?:导入)?结果)", text, maxsplit=1)
    for pattern in (_ROW, _ATOMIC, _REJECT, _SKIP):
        if not (match := pattern.fullmatch(parts[0])):
            continue
        collection, key = match.groups()
        if not _valid(collection, key):
            return None
        show = None
        if len(parts) == 2:
            tail = _LINES.fullmatch(parts[1])
            if not tail or ("被跳过" in parts[1] and pattern in (_REJECT, _ATOMIC)):
                return None
            show = tail[1] not in ("不得", "禁止")
        return RowImport(collection, key, pattern in (_ATOMIC, _REJECT), show, pattern is _REJECT)
    return None


@pure_line
def write_policy(raw: str) -> RecordEdit | ReviewedEdit | RowImport | None:
    if len(raw) > 260 or "\n\n" in raw or not any(v in raw for v in ("修改", "变更", "更改", "导入")):
        return None
    text = compact(raw)
    if text.startswith(("导入", "批量导入")):
        return _row_import(text)
    if match := _REVIEW.fullmatch(text):
        event, field, later, request, owner, review, exempt = match.groups()
        if _valid(field) and event == later and request == "由" and not exempt:
            return ReviewedEdit(event, field, owner, review)
        return None
    if match := _CONTINUE.fullmatch(text):
        if _valid(match[1], match[4]):
            return RecordEdit(match[1], match[2], match[4], after_allowed=True)
        return None
    parts = re.split(r"[。;](?=(?:提交|编辑|详情|修改)?页)", text, maxsplit=1)
    if match := _EDIT.fullmatch(parts[0]):
        record, event, _, field, actor, submit = match.groups("")
        if not _valid(record, field, actor):
            return None
        if len(parts) == 1:
            return RecordEdit(record, event, field, submit, actor)
        if not submit and (tail := _STALE.fullmatch(parts[1])) and (record, event) == tail.groups()[:2]:
            return RecordEdit(record, event, field, tail[3])
    return None


def review_reference(text: str):
    """遇到阶段未衔接、免审或例外，只给问题和人工对照，不能当成已明确的处理结果。"""
    if partial := incomplete_stop(text):
        name, key = partial
        return (
            f"准备四行{name}，按实际判重规则只让第三行的{key}重复，另备全有效对照批次。",
            ("在隔离环境先导入全有效批次，恢复初态后导入含重复值的批次，保留行标记和处理顺序。",
             "核实何时停止，分开回查前两行、重复行和最后一行的写入结果。"),
            f"发现重复的{key}停止整批导入后，前面已校验通过的记录应保留还是一起撤销？",
        )
    if not (match := _REVIEW.fullmatch(text)):
        return None
    event, field, later, request, owner, review, exempt = match.groups("")
    if not _valid(field, exempt):
        return None
    if event != later:
        sample = f"对照{event}前、{later}后，以及两个节点之间允许到达的状态。"
        ask = f"{event}和{later}之间可以直接修改{field}、提交申请还是必须等待？以哪个节点为准？"
    elif exempt:
        sample = f"在{event}后准备{exempt}和非{exempt}各一笔，保持申请内容相同。"
        ask = f"怎样识别{exempt}，免审后是否仍要提交申请，{field}何时生效？"
    elif request == "无需":
        sample = f"对照{event}前后两笔记录，保持操作人、权限和修改内容相同。"
        ask = f"{event}后无需{owner}{review}，{field}是提交即生效，还是另有处理步骤？"
    else:
        return None
    return (
        sample,
        (f"在隔离环境记下每笔编号和{field}原值，逐一尝试修改，记录可用入口和实际回执。",
         f"按编号另开窗口查询申请和处理记录，对照{field}生效值及时间，标出差异。"),
        ask,
    )


def linked_write(first: str, second: str):
    """疑问、相反处理和例外留待核对。后句不能给不同对象的前句补条件。"""
    if len(first) + len(second) > 260:
        return None
    tail = compact(second)
    if _AFTER.match(tail) and _BEFORE.fullmatch(compact(first)):
        return "paired" if write_policy(first + "。" + second) else "uncertain"
    item = write_policy(first)
    if (isinstance(item, RecordEdit) and _OPEN_PAGE.match(tail)
            or isinstance(item, RowImport) and _REPORT.match(tail)):
        return "paired" if write_policy(first + "。" + second) else "uncertain"
    return None


def write_dimensions(item):
    if isinstance(item, RecordEdit):
        yield f"{item.record}{item.event}后能否修改{item.field}", (item.after_allowed,)
    elif isinstance(item, RowImport):
        scope = f"导入{item.collection}时{item.key}重复"
        yield scope + "对其他有效行的影响", (item.atomic,)
        if item.stopped or not item.atomic:
            yield scope + "时是否停止整批导入", (item.stopped,)
        if item.show_lines is not None:
            yield scope + "时的失败行号", (item.show_lines,)
