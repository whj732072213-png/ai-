import re
from dataclasses import dataclass, field

CONTEXT_TAIL_CHARS = 120
# 超大表格保护：超过行数或字符阈值时按行切分，每段重复表头，避免单块超长吞没上下文。
MAX_TABLE_ROWS = 50
MAX_TABLE_CHARS = 4000
# 小表格并入相邻段落块：避免 PRD 里大量小表格各自独立成块导致块碎、分析变慢。
SMALL_TABLE_MERGE_CHARS = 400


@dataclass
class Chunk:
    index: int
    section: str
    page: int | None
    paragraph_start: int | None
    paragraph_end: int | None
    text: str
    prev_tail: str = field(default="")


_SENTENCE_SEPARATORS = ("。", "！", "？", "；")
_WEAK_SEPARATORS = ("，", "、", "\n")


def _sentence_cut(text: str, max_chars: int) -> str:
    window = text[:max_chars]
    best = -1
    for separator in _SENTENCE_SEPARATORS:
        position = window.rfind(separator)
        if position > best:
            best = position
    if best < max_chars // 2:
        for separator in _WEAK_SEPARATORS:
            position = window.rfind(separator)
            if position > best:
                best = position
    if best < 0:
        return window
    return window[: best + 1]


def _split_long_paragraph(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for line in paragraph.splitlines():
        candidate = f"{current}\n{line}" if current else line
        if current and len(candidate) > max_chars:
            if current.strip():
                pieces.append(current.strip())
            current = line
            while len(current) > max_chars:
                cut = _sentence_cut(current, max_chars)
                if not cut:
                    break
                pieces.append(cut)
                current = current[len(cut) :]
        else:
            current = candidate
    if current.strip():
        while len(current) > max_chars:
            cut = _sentence_cut(current, max_chars)
            if not cut:
                break
            pieces.append(cut)
            current = current[len(cut) :]
        if current.strip():
            pieces.append(current.strip())
    return [piece for piece in pieces if piece]


def _split_blocks(text: str, max_chars: int) -> list[str]:
    paragraphs = [item.strip() for item in re.split(r"\n\s*\n", text or "") if item.strip()]
    if not paragraphs and (text or "").strip():
        paragraphs = [text.strip()]
    blocks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        pieces = _split_long_paragraph(paragraph, max_chars)
        for piece in pieces:
            if current and len(current) + len(piece) + 2 > max_chars:
                blocks.append(current)
                current = piece
            else:
                current = f"{current}\n\n{piece}".strip() if current else piece
    if current:
        blocks.append(current)
    return blocks


def _table_to_markdown(rows: list[list]) -> str:
    if not rows:
        return ""
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return ""

    def _fmt(row) -> str:
        cells = ["" if cell in (None, "") else str(cell).replace("\n", " ") for cell in row]
        cells += [""] * (width - len(cells))
        return "| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |"

    lines = [_fmt(rows[0]), "| " + " | ".join(["---"] * width) + " |"]
    lines += [_fmt(row) for row in rows[1:]]
    return "\n".join(lines)


def _table_chunks(
    rows: list[list],
    *,
    max_rows: int = MAX_TABLE_ROWS,
    max_chars: int = MAX_TABLE_CHARS,
) -> list[str]:
    if not rows:
        return []
    header = rows[:1]
    body = rows[1:]
    if not body:
        # 只有表头、没有数据行
        return [_table_to_markdown(rows)]
    chunks: list[str] = []
    current_rows: list[list] = [header[0]]
    current_md = _table_to_markdown(current_rows)
    for row in body:
        candidate_rows = current_rows + [row]
        candidate_md = _table_to_markdown(candidate_rows)
        # 双重限制：行数（含重复表头）与 Markdown 序列化后的字符数
        over_rows = len(candidate_rows) > max_rows
        over_chars = len(candidate_md) > max_chars
        if (over_rows or over_chars) and len(current_rows) > 1:
            # 当前 Chunk 已有数据行才切分输出；随后新 Chunk 重新带上表头
            chunks.append(current_md)
            current_rows = [header[0]]
            candidate_rows = current_rows + [row]
            candidate_md = _table_to_markdown(candidate_rows)
            # 单行超长：单独一行允许整体超限，不截断内容
        current_rows = candidate_rows
        current_md = candidate_md
    if current_rows:
        chunks.append(current_md)
    return chunks


def _markdown(parsed: dict, max_chars: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for section in parsed.get("sections") or []:
        title = section.get("title") or ""
        content = "\n".join(section.get("content") or [])
        text = f"{title}\n{content}".strip()
        if not text:
            continue
        for block in _split_blocks(text, max_chars):
            chunks.append(Chunk(len(chunks), title, None, None, None, block))
    return chunks


def _pdf(parsed: dict, max_chars: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for page in parsed.get("pages") or []:
        text = (page.get("text") or "").strip()
        tables = page.get("tables") or []
        if not text and not tables:
            # 纯表格页 text 为空但 tables 有内容，不能被跳过
            continue
        section = f"第{page.get('page')}页"
        for block in _split_blocks(text, max_chars):
            chunks.append(Chunk(len(chunks), section, page.get("page"), None, None, block))
        for table in tables:
            for table_md in _table_chunks(table):
                chunks.append(Chunk(len(chunks), section, page.get("page"), None, None, table_md))
    return chunks


def _docx_ordered(ordered: list[dict], max_chars: int) -> list[Chunk]:
    """按正文顺序组装 docx 分块。

    关键约束：
    - 只分析正文：标题页/目录/封面信息表不进入需求抽取；
    - 表题（TableCaption）必须与紧随其后的表格同块，避免模型只看到“表X”标题
      就得出“表内容缺失”的错误结论；
    - 章节切换时强制分块，避免一个块跨多个章节却只带块首章节的 section。
    """
    atoms: list[tuple[str, str]] = []  # (text, section)
    section = ""
    text_buf = ""
    pending_caption = ""

    def flush_text() -> None:
        nonlocal text_buf
        if text_buf.strip():
            for piece in _split_blocks(text_buf, max_chars):
                atoms.append((piece, section))
        text_buf = ""

    def append_table(rows: list[list], caption: str) -> None:
        table_mds = _table_chunks(rows)
        if not table_mds:
            if caption:
                atoms.append((caption, section))
            return
        for table_md in table_mds:
            content = f"{caption}\n\n{table_md}" if caption else table_md
            atoms.append((content, section))

    has_heading = any(
        block.get("type") == "paragraph" and (block.get("style") or "").lower().startswith("heading")
        for block in ordered
    )
    started = not has_heading  # 无标题的文档不做“跳过封面”处理，避免误删正文

    for block in ordered:
        if block.get("type") == "table":
            if not started:
                continue
            flush_text()
            append_table(block.get("rows") or [], pending_caption)
            pending_caption = ""
            continue
        style = (block.get("style") or "").lower()
        text = (block.get("text") or "").strip()
        if not text:
            continue
        compact = re.sub(r"\s+", "", text)
        if style.startswith("heading"):
            if compact in {"目录", "目錄"} or compact.lower() in {"toc", "contents"}:
                continue
            started = True
            flush_text()
            section = text
            pending_caption = ""
            continue
        if not started:
            # 首个正文标题前：标题页/副标题/目录/封面信息表一律跳过
            continue
        if style.startswith("toc") or compact in {"目录", "目錄"}:
            continue
        if style.startswith("tablecaption"):
            flush_text()
            pending_caption = text
            continue
        if text:
            text_buf = f"{text_buf}\n{text}".strip() if text_buf else text
    flush_text()
    if pending_caption:
        atoms.append((pending_caption, section))

    # 原子贪婪组装：超长或章节变化时 flush，保证 section 与内容对应
    chunks: list[Chunk] = []
    current_parts: list[str] = []
    current_section = ""
    current_len = 0

    def flush_chunk() -> None:
        nonlocal current_parts, current_section, current_len
        if current_parts:
            chunks.append(Chunk(len(chunks), current_section, None, None, None, "\n\n".join(current_parts)))
            current_parts = []
            current_len = 0

    for text, atom_section in atoms:
        if current_parts and atom_section != current_section:
            flush_chunk()
        if current_parts and current_len + len(text) + 2 > max_chars:
            flush_chunk()
        if not current_parts:
            current_section = atom_section
        current_parts.append(text)
        current_len += len(text) + 2
    flush_chunk()
    return chunks


def _docx(parsed: dict, max_chars: int) -> list[Chunk]:
    ordered = parsed.get("ordered_blocks")
    if ordered:
        return _docx_ordered(ordered, max_chars)
    # 历史 parsed 数据无 ordered_blocks：走旧逻辑（表格不进 chunk）
    chunks: list[Chunk] = []
    paragraphs = parsed.get("paragraphs") or []
    section = ""
    buffer: list[str] = []
    start = 0
    for index, paragraph in enumerate(paragraphs):
        style = (paragraph.get("style") or "").lower()
        text = paragraph.get("text") or ""
        if style.startswith("heading"):
            if buffer:
                block = "\n".join(buffer).strip()
                if block:
                    for piece in _split_blocks(block, max_chars):
                        chunks.append(Chunk(len(chunks), section, None, start, index - 1, piece))
                buffer = []
            section = text.strip()
            start = index
            continue
        if text.strip():
            buffer.append(text)
    if buffer:
        block = "\n".join(buffer).strip()
        if block:
            for piece in _split_blocks(block, max_chars):
                chunks.append(Chunk(len(chunks), section, None, start, len(paragraphs) - 1, piece))
    return chunks


def _spreadsheet(parsed: dict, max_chars: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for sheet in parsed.get("sheets") or []:
        lines = []
        for row in sheet.get("rows") or []:
            # 保留空单元格位置：None/空串用空串占位，避免后续列左移错位
            cells = ["" if cell in (None, "") else str(cell) for cell in row]
            lines.append(" | ".join(cells))
        text = "\n".join(lines)
        if not text.strip():
            continue
        for block in _split_blocks(text, max_chars):
            chunks.append(Chunk(len(chunks), sheet.get("name") or "", None, None, None, block))
    return chunks


def _text(parsed: dict, max_chars: int) -> list[Chunk]:
    text = parsed.get("text") or ""
    return [Chunk(index, "", None, None, None, block) for index, block in enumerate(_split_blocks(text, max_chars))]


def chunk_document(parsed: dict, doc_type: str, *, max_chars: int = 1200, min_chars: int = 200) -> list[Chunk]:
    if doc_type == "markdown":
        chunks = _markdown(parsed, max_chars)
    elif doc_type == "pdf":
        chunks = _pdf(parsed, max_chars)
    elif doc_type == "docx":
        chunks = _docx(parsed, max_chars)
    elif doc_type == "spreadsheet":
        chunks = _spreadsheet(parsed, max_chars)
    else:
        chunks = _text(parsed, max_chars)
    chunks = [chunk for chunk in chunks if chunk.text.strip()]
    for index in range(1, len(chunks)):
        chunks[index].prev_tail = chunks[index - 1].text[-CONTEXT_TAIL_CHARS:]
    return chunks
