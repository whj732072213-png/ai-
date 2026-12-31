"""按完整表头解释 Markdown 权限表。角色不明、矩阵损坏都不降级成孤立的行。"""
import re
from typing import NamedTuple

from app.requirement.analysis_reuse import pure_line
from app.requirement.source_scope import scoped_lines


class Cell(NamedTuple):
    role: str
    operation: str
    allow: bool
    row: int
    column: int


_VERB = re.compile(
    r"(?:创建|新建|修改|编辑|发布|重新发布|归档|撤销|导出|导入|提交|读取|查看|审批|删除|恢复|下载|上传|查询|作废)[\w]{0,12}"
)
_READ_STATE = re.compile(r"(?:草稿|已发布|已归档|已删除|待审核|已提交|已撤销)")
_UNSAFE = re.compile(r"否则|不允许|例外|仅限|待确认|除外|不能|待定|禁止|仅可|必须|可以|尚未|不得|暂时|未定|计划|下期")


def operations(label: str) -> list[str]:
    terms = label.split("/")
    if len(terms) > 5 or _UNSAFE.search(label):
        return []
    result = []
    for term in terms:
        if result and result[0].startswith("读取") and _READ_STATE.fullmatch(term):
            term = "读取" + term
        if not _VERB.fullmatch(term):
            return []
        result.append(term)
    if len(result) == 2 and result[0] in ("创建", "新建") and result[1].startswith("修改"):
        result[0] += result[1][2:]
    return result


@pure_line
def matrix(raw: str) -> tuple[Cell, ...]:
    if not raw.startswith("|") or len(raw) > 1000 or "\n" not in raw:
        return ()
    lines = raw.splitlines()
    if len(lines) < 3 or not all(line.strip().startswith("|") and line.strip().endswith("|") for line in lines):
        return ()
    header, sep, *rows = [[v.strip() for v in line.strip()[1:-1].split("|")] for line in lines]
    roles = header[1:]
    if (not roles or not header or header[0] not in ("操作", "权限", "操作/角色", "功能")
            or len(roles) > 10 or len({r.casefold() for r in roles}) != len(roles)
            or any(not re.fullmatch(r"\w{2,20}", r) or _UNSAFE.search(r) for r in roles)
            or not all(len(r) == len(header) for r in [sep, *rows])
            or not all(re.fullmatch(r":?-{3,}:?", h) for h in sep)):
        return ()
    seen = set()
    result = []
    for number, (label, *values) in enumerate(rows, 3):
        actions = operations(label)
        if not actions or any(v not in ("允许", "禁止") for v in values):
            return ()
        for operation in actions:
            if operation in seen:
                return ()
            seen.add(operation)
            for col, (role, value) in enumerate(zip(roles, values), 2):
                result.append(Cell(role, operation, value == "允许", number, col))
                if len(result) > 80:
                    return ()
    return tuple(result)


def _table(text, rows):
    kind, _, pos = rows[0]
    last = rows[-1]
    table = text[pos:last[2]+len(last[1])]
    if kind in (None, "rules") and not matrix(table):
        kind = "unclear"
    return kind, table, pos


def outline_blocks(text):
    """保留精确偏移与换行。只拼接同一范围下相邻的表格行。"""
    buffer = []
    for row in scoped_lines(text):
        kind, line, offset = row
        pipe = line.startswith("|")
        if buffer:
            last, value, pos = buffer[-1]
            if not pipe or last != kind or not re.fullmatch(r"[ \t]*\r?\n[ \t]*", text[pos+len(value):offset]):
                yield _table(text, buffer)
                buffer = []
        if pipe:
            buffer.append(row)
        else:
            yield row
    if buffer:
        yield _table(text, buffer)


# 识别章节与人物引言，只在纯组织信息上使用。带限定的句子留给正常的范围复核。
_STORY = re.compile(r"^#{1,6}\s+(?:(?:[A-Za-z]{1,8}[- ]?)?\d{1,5}\s*[·.、:\-：]\s*)?[\w「」·（）() \-]{2,48}$")
_LABEL = re.compile(r"(?:需求说明书|故事主线|权限矩阵|权限表|业务故事|数据校验规则|验收故事)|^#{1,6}\s+[A-Za-z]{1,8}[- ]?\d+\s*[·.、:\-：]")
_BOUND = re.compile(r"允许|禁止|拒绝|不可|待确认|暂不|不允许|需[要由]|支持|限制|必须|仅|只[能有可]|生效|应当|执行|不[能可得]|自动|须|例外|不得|待定|未定|更改为|误删|每[当次人篇]|如果|除非")
_INTRO = re.compile(r".{1,70}(?:访问.{1,12}前台|点击「.{1,10}」|写一篇草稿|审稿通过后发布.{1,10}|由.{1,10}归档|重新上架|设置.{1,8}层级|建立.{1,8}档案)[：:]")
_ACCIDENT = re.compile(r"(?P<role>[\w]{2,12})误删(?:了)?(?:一[篇份条个])?[\w]{1,10}[，,].{1,14}恢复[：:]?")


def structure_kind(line: str, text: str, offset: int):
    if line in ("---", "***", "___"):
        return "context"
    if line.startswith(">"):
        start = text.rfind("\n\n", 0, offset) + 2
        first = text[max(0, start if start > 1 else 0):].lstrip().split("\n", 1)[0]
        if re.match(r">\s*(?:需求背景|业务背景|背景)[：:]", first):
            return "context"
    if _STORY.fullmatch(line) and _LABEL.search(line) and not _BOUND.search(line.replace("误删恢复", "")):
        return "context"
    if re.fullmatch(r"#{1,6}\s+(?:上传附件|附件上传|文件上传|上传文件|上传材料|材料上传)", line):
        return "context"
    if _ACCIDENT.fullmatch(line):
        return "unclear"
    tail = text[offset+len(line):offset+len(line)+34]
    if re.match(r"\s*\n[ \t]*(?:\d+[、.)）]|[-*] )", tail) and _INTRO.fullmatch(line):
        if not _BOUND.search(line.replace("需要在系统中", "")):
            return "context"
    return None


def active_accidents(source: str):
    for kind, line, _ in scoped_lines(source):
        if kind in (None, "rules") and (m := _ACCIDENT.fullmatch(line)):
            yield m["role"], line



_PERMISSIONS = re.compile(r"^[ \t]*\|\s*(?:操作|权限|操作/角色|功能)\s*\|", re.M)
_TABLE = re.compile(r"(?m)^[ \t]*\|[^\n]*(?:\n[ \t]*\|[^\n]*)*")
_LIMITED = re.compile(
    r"旧版|上[个一]版本|背景|现行|原有|仅|只(?:限|在|对|供|用于|允许|有|能)|假设|历史|原方案|示例|例外|"
    r"不适用|不纳入|本期不|待定|待[讨确澄]|未定|未确认|下期|下[一个]版本|拟定|暂不|海外专用|试行|参考|草案"
)


def whole_matrix(raw: str, start: int, end: int) -> bool:
    """旧证据和人工重分类也需要表头、列顺序、行全集及当前适用条件。"""
    if "|" not in raw or not _PERMISSIONS.search(raw):
        return True
    for block in _TABLE.finditer(raw):
        if block.start() >= end:
            break
        if block.end() <= start or not _PERMISSIONS.match(block[0].lstrip()):
            continue
        if start <= block.start() and end >= block.end() and (start < block.start() or end > block.end()):
            # 整份证据仍由调用方逐项核对。
            continue
        if block[0].strip() != raw[start:end] or not matrix(raw[start:end]):
            return False
        previous = raw[:start].rstrip().splitlines()
        if previous and _LIMITED.search(previous[-1]) and not previous[-1].endswith("。"):
            return False
        for line in reversed(previous):
            if line.lstrip().startswith("#"):
                if _LIMITED.search(line):
                    return False
                break
    return True


def table_conflicts(rows):
    """只比较相同角色、相同动作、无额外条件的完整句。不能用局部关键词撤销授权。"""
    claims = []
    for row in rows:
        if cells := matrix(row.description):
            claims.extend((row.id, cell) for cell in cells)
    if not claims:
        return
    for row in rows:
        if matrix(row.description):
            continue
        text = re.sub(r"^\d{1,3}[、.)）]\s+", "", row.description.strip())
        text = re.sub(r"\s+", "", text).removesuffix("。")
        opposed = {}
        for rid, (role, op, allowed, _, _) in claims:
            opposite = ("禁止", "不能", "不可", "不允许", "不得", "无权") if allowed else ("可以", "可", "允许", "有权")
            if any(text in (role+p+op,p+role+op) for p in opposite):
                opposed.setdefault(rid, []).append(role+" · "+op)
        for rid, conflicts in opposed.items():
            yield dict(requirement_ids=[rid, row.id],question="正文与权限表对「"+"、".join(conflicts)+"」结论相反，请确认角色范围和最终授权。")
