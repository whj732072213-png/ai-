import io
import re


def _safe_cell(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def extract_pdf(data: bytes) -> dict:
    import pdfplumber

    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for index, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            tables = page.extract_tables() or []
            pages.append({"page": index, "text": text, "tables": tables})
    return {
        "page_count": len(pages),
        "pages": pages,
        "text": "\n".join(page["text"] for page in pages),
    }


def extract_docx(data: bytes) -> dict:
    import docx
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    paragraphs = []
    sections = []
    for paragraph in document.paragraphs:
        style = paragraph.style.name if paragraph.style else ""
        paragraphs.append({"text": paragraph.text, "style": style})
        if style.lower().startswith("heading"):
            match = re.search(r"(\d+)", style)
            level = int(match.group(1)) if match else 1
            sections.append({"level": level, "title": paragraph.text.strip()})
    tables = [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables]
    # 按正文原始顺序重建段落与表格序列（document.paragraphs 不含表格内段落，tables 与正文顺序无法对应）。
    # 表格单元格：换行替换为空格；合并单元格（水平/垂直）只取首次出现的 tc，后续重复位置填空串保持列对齐。
    ordered_blocks = []
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            style = paragraph.style.name if paragraph.style else ""
            ordered_blocks.append({"type": "paragraph", "text": paragraph.text, "style": style})
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            seen = set()
            rows = []
            for row in table.rows:
                cells = []
                for cell in row.cells:
                    # 合并单元格（水平/垂直）会多次返回同一 tc；lxml 代理对象 id 不稳定（GC 重建），
                    # 用 XML 结构路径做稳定去重键，重复位置填空串保持列对齐。
                    key = cell._tc.getroottree().getpath(cell._tc)
                    if key in seen:
                        cells.append("")
                    else:
                        seen.add(key)
                        cells.append((cell.text or "").replace("\n", " ").strip())
                rows.append(cells)
            ordered_blocks.append({"type": "table", "rows": rows})
    return {
        "paragraphs": paragraphs,
        "sections": sections,
        "tables": tables,
        "ordered_blocks": ordered_blocks,
        "text": "\n".join(paragraph["text"] for paragraph in paragraphs),
    }


def extract_xlsx(data: bytes) -> dict:
    import openpyxl

    workbook = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    sheets = []
    for worksheet in workbook.worksheets:
        rows = [[_safe_cell(cell) for cell in row] for row in worksheet.iter_rows(values_only=True)]
        sheets.append({"name": worksheet.title, "rows": rows})
    return {"sheet_count": len(sheets), "sheets": sheets}


def extract_markdown(text: str) -> dict:
    sections = []
    current = None
    for line in text.splitlines():
        if line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            current = {"level": level, "title": line.lstrip("#").strip(), "content": []}
            sections.append(current)
        elif current is not None:
            current["content"].append(line)
        else:
            sections.append({"level": 0, "title": "", "content": [line]})
    return {"sections": sections, "line_count": len(text.splitlines()), "text": text}


def extract_text(text: str) -> dict:
    return {"line_count": len(text.splitlines()), "text": text}


IMAGE_OCR_PROMPT = (
    "请识别这张图片中的全部文字与结构，用 Markdown 输出。"
    "如果包含表格，请还原为 Markdown 表格；如果是流程图/界面截图，请描述其结构与字段。"
    "只输出识别结果，不要臆造图片中不存在的内容。"
)


def extract_image(data: bytes, mime: str = "image/png") -> dict:
    from app.core.llm_client import call_vision

    text = call_vision(IMAGE_OCR_PROMPT, data, mime=mime, max_tokens=3000)
    if not (text or "").strip():
        raise RuntimeError("图片未识别出内容（可能是纯图形，或当前模型不支持视觉）")
    return {"text": text, "recognized": True, "chars": len(text), "line_count": len(text.splitlines())}


def extract_legacy_doc(data: bytes) -> dict:
    import os
    import subprocess
    import tempfile

    handle, path = tempfile.mkstemp(suffix=".doc")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        try:
            completed = subprocess.run(
                ["textutil", "-convert", "txt", "-stdout", path],
                capture_output=True,
                timeout=60,
            )
        except FileNotFoundError as exc:
            raise RuntimeError("当前系统不支持 .doc 转换，请先另存为 .docx 后上传") from exc
        if completed.returncode != 0 or not completed.stdout.strip():
            raise RuntimeError("旧版 .doc 转换失败，请另存为 .docx 后上传")
        text = completed.stdout.decode("utf-8", "replace")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    return {"text": text, "line_count": len(text.splitlines())}


def _split_top_level(body: str) -> list[str]:
    parts = []
    depth = 0
    current = ""
    quote: str | None = None
    prev = ""
    for char in body:
        if quote is not None:
            current += char
            if char == quote and prev != "\\":
                quote = None
        elif char in ("'", '"', "`"):
            quote = char
            current += char
        elif char == "(":
            depth += 1
            current += char
        elif char == ")":
            depth -= 1
            current += char
        elif char == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
        prev = char
    if current.strip():
        parts.append(current)
    return parts


def _parse_column(part: str) -> dict | None:
    part = part.strip()
    if not part:
        return None
    upper = part.upper()
    if upper.startswith(("PRIMARY KEY", "UNIQUE", "KEY ", "INDEX ", "CONSTRAINT", "FOREIGN KEY", "CHECK")):
        return None
    tokens = part.split()
    if len(tokens) < 2:
        return None
    name = tokens[0].strip('`"[]')
    rest = " ".join(tokens[1:])
    type_match = re.match(r"([A-Za-z]+(?:\([^)]*\))?(?:\s+UNSIGNED)?)", rest)
    column_type = type_match.group(1) if type_match else rest.split()[0]
    default_match = re.search(r"DEFAULT\s+('([^']*)'|\S+)", rest, re.IGNORECASE)
    comment_match = re.search(r"COMMENT\s+'([^']*)'", rest, re.IGNORECASE)
    return {
        "name": name,
        "type": column_type,
        "nullable": "NOT NULL" not in rest.upper(),
        "default": default_match.group(1) if default_match else None,
        "comment": comment_match.group(1) if comment_match else "",
        "primary_key": "PRIMARY KEY" in upper,
    }


def extract_sql(text: str) -> dict:
    tables = []
    errors = []
    pattern = re.compile(
        # 表尾允许任意表选项（ENGINE/CHARSET/...）直到分号，兼容 mysqldump 标准导出格式；
        # 表尾不含括号，避免在 VARCHAR(64) 这类列定义的右括号处误截断
        r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?\s*\((.*?)\)[^;()]*?;",
        re.IGNORECASE | re.DOTALL,
    )
    for match in pattern.finditer(text):
        name = match.group(1)
        body = match.group(2)
        columns = []
        constraints = []
        try:
            for part in _split_top_level(body):
                column = _parse_column(part)
                if column:
                    columns.append(column)
                elif part.strip():
                    constraints.append(part.strip())
            tables.append({"name": name, "columns": columns, "constraints": constraints})
        except Exception as exc:  # noqa: BLE001
            errors.append(f"表 {name} 解析失败: {exc}")
    if not tables and "CREATE TABLE" in text.upper():
        errors.append("检测到 CREATE TABLE 但未能解析，可能是语法不受支持")
    return {"tables": tables, "table_count": len(tables), "errors": errors, "text": text}
