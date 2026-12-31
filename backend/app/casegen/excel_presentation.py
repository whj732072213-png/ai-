"""测试设计工作簿的版式与批注，不改变已审用例、预期原文和执行记录。"""
from math import ceil
from unicodedata import east_asian_width

from openpyxl.comments import Comment
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Alignment, Font, PatternFill


def _fill(color):
    return PatternFill("solid", fgColor=color)


def _note(text):
    note = Comment(text, "测试设计")
    note.width = 360
    note.height = min(350, max(96, (text.count("\n") + 2 + len(text)//24)*19))
    return note


def _summary(coverage, checks):
    lines = ["此列保留已审用例的预期结果。原文与演练样本分开核对。"]
    if coverage and checks:
        lines.append(f"本次文件涉及 {coverage['requirements']} 份可核对准备单。")
        if coverage["eligible"]:
            lines.append(f"原句覆盖 {coverage['covered']}/{coverage['eligible']}，原文待核对 {coverage['pending']} 处。")
        lines.append(f"明确检查 {checks['covered']}/{checks['planned']}" if checks["planned"] else "尚无明确检查")
        if checks["exploratory"]:
            lines.append(f"待确认探索 {checks['exploratory']} 项，本次文件匹配 {checks['exploratory_reviewed']} 项。")
        lines.append(f"未拆解 {checks['unmapped']} 处，未匹配用例 {checks['unmatched_cases']} 条。")
        if coverage.get("unanswered_questions"):
            lines.append(f"准备单尚有 {coverage['unanswered_questions']} 项问题待答。")
        if coverage.get("unverified_sheets"):
            lines.append(f"另有 {coverage['unverified_sheets']} 份准备单的答复无法核实。")
        lines.append("逐行查看批注。浅黄色标出待确认、未匹配或上游待核对的内容。")
    return "\n".join(lines)


def setup_sheet(sheet, columns, total, coverage, checks):
    sheet.freeze_panes = "C2"
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 85
    sheet.auto_filter.ref = f"A1:O{total+1}"
    sheet.row_dimensions[1].height = 31
    sheet.print_title_rows = "1:1"
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 2
    sheet.page_setup.fitToHeight = 0
    sheet.oddFooter.center.text = "用例设计    &P / &N"
    for i, (title, width) in enumerate(columns, 1):
        cell = sheet.cell(row=1, column=i, value=title)
        cell.font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
        cell.fill = _fill("194E70" if i not in range(9,13) else "0A6967")
        cell.alignment = Alignment(vertical="center", horizontal="left", indent=1)
        sheet.column_dimensions[cell.column_letter].width = width
    sheet["J1"].comment = _note("请逐项操作并独立回查。蓝色加粗为有原文依据的本项判定，橙色加粗为待确认问题。")
    sheet["K1"].comment = _note("按 JSON 写入演练数据。0、false、空字符串、空值和缺少字段含义不同。")
    sheet["L1"].comment = _note(_summary(coverage, checks))
    sheet["M1"].comment = _note("此列记录用例的审核状态。approved 表示用例已审，实测结果需另行记录。")


def _lines(text, width):
    return sum(max(1,ceil(sum(2 if east_asian_width(c) in "WFA" else 1 for c in line) / (width-4)))
               for line in text.split("\n"))


def _description(note):
    lines = [f"原文第 {note['line']} 行" if note["line"] else "原文行号待核实"]
    if "exploratory" not in note:
        lines.append("未匹配当前独立检查。请比对原文、输入和步骤，补充可观察的判定。")
    else:
        lines.append("待确认探索。此项预期需要业务确认。" if note["exploratory"] else "已匹配明确检查。")
        if note["outcome"]:
            lines.append("本项判定　" + note["outcome"])
        if note["question"]:
            lines.append("待确认　" + note["question"])
    return "\n".join(lines)


_FONT = Font(name="微软雅黑", size=10, color="20354A")
_CODE = Font(name="微软雅黑", size=10, color="174D76", bold=True)
_WRAP = Alignment(wrap_text=True, vertical="top", horizontal="left")
_NORMAL, _STRIPE, _ALERT = _fill("FFFFFF"), _fill("F1F6FA"), _fill("FFF2CD")


def _steps(text, note):
    """保留步骤原值。只突出同版原文、同一案例与输入均已复核的判定，不按前缀猜测。"""
    if not note or "exploratory" not in note:
        return text
    marks = {}
    if note.get("outcome"):
        marks["本项判定　" + note["outcome"]] = "0B527A"
    if note.get("question"):
        marks["待确认　" + note["question"]] = "A0430B"
    pieces = []
    for line in text.split("\n"):
        if pieces:
            pieces.append("\n")
        if line in marks:
            font = InlineFont(rFont="微软雅黑", b=True, sz=10, color=marks[line])
            pieces.append(TextBlock(font, line))
        else:
            pieces.append(line)
    return CellRichText(pieces) if any(isinstance(s, TextBlock) for s in pieces) else text


def format_row(sheet, index, values, columns, note, pending):
    background = _NORMAL if index%2 == 0 else _STRIPE
    max_lines = 1
    for column, (text, (_, width)) in enumerate(zip(values, columns, strict=True), 1):
        cell = sheet.cell(row=index, column=column, value=_steps(text, note) if column == 10 else text)
        # Excel 错误字面量及类似公式的文本也只作为普通文本写入。
        cell.data_type = "s"
        cell.font = _CODE if column == 1 else _FONT
        cell.alignment = _WRAP
        cell.fill = background
        max_lines = max(max_lines, _lines(text, width))
    sheet.row_dimensions[index].height = min(405, max(45, 14+max_lines*16))
    if note:
        expected = sheet.cell(row=index,column=12)
        expected.comment = _note(_description(note))
        if note.get("exploratory", True) or note.get("question"):
            expected.fill = _ALERT
    if pending:
        status = sheet.cell(row=index,column=13)
        status.comment = _note(pending)
        status.fill = _ALERT
