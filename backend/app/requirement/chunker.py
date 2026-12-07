import hashlib
import re
from dataclasses import dataclass, field

CONTEXT_TAIL_CHARS = 200
# 超大表格保护：超过行数或字符阈值时按行切分，每段重复表头，避免单块超长吞没上下文。
# docs/plans/16 标定后收紧：10 行 × ~4 列 ≈ 40 单元格 → 规划产出 ≈ 16 条 × 1.75 安全系数 ≈ 28，
# 略高于 25 条预算线但远低于实测 provider 上限（26,499 tokens）；字符上限 ≈ 10 行 × ~80 字符/行。
MAX_TABLE_ROWS = 10
MAX_TABLE_CHARS = 800
# 单元格预算（docs/plans/16 P2-① 补强）：宽表（多列）按单元格数切分，
# 36 格 → 规划产出 ≈ 14.4 条 × 1.75 安全系数 ≈ 25，与单块产出预算线对齐。
MAX_TABLE_CELLS = 36
# 小表格并入相邻段落块：避免 PRD 里大量小表格各自独立成块导致块碎、分析变慢。
SMALL_TABLE_MERGE_CHARS = 400

# docs/plans/16 产出预算驱动的动态分块（docx ordered 路径）：
# - 输入预算 DOCX_INPUT_CAP_CHARS：单块字符上限（实测 max_in 仅 1,649 tokens，输入侧远未到瓶颈）
# - 输出预算 OUTPUT_BUDGET_REQS：单块预计产出 ≤25 条（实测 max_out 26,499 tokens 疑似 provider 上限）
# - EST_SAFETY：预估安全系数（2026-12-03 job27 标定：est×1.75 覆盖 17/17 块实际产出）
DOCX_INPUT_CAP_CHARS = 12_000
OUTPUT_BUDGET_REQS = 25
EST_SAFETY = 1.75
EST_LIMIT = OUTPUT_BUDGET_REQS / EST_SAFETY  # ≈ 14.3 条


@dataclass
class Chunk:
    index: int
    section: str
    page: int | None
    paragraph_start: int | None
    paragraph_end: int | None
    text: str
    prev_tail: str = field(default="")
    # docs/plans/31 P0-2：证据源原子条目列表（仅 HTML 分块写入）。
    # None → 证据校验回退 chunk.text（其余格式零行为变化）；
    # 非 None → _quote_ok 逐条目匹配，拒绝跨控件拼接引文；不落库、无迁移。
    evidence_text: list[str] | None = field(default=None)


_LIST_ITEM_RE = re.compile(
    r"^\s*(?:[-•·▪*]|(?:\d+|[一二三四五六七八九十百]+)[.、．)]|[（(]?\d+[)）]|[①②③④⑤⑥⑦⑧⑨⑩])\s*"
)


def chunk_fingerprint(text: str) -> str:
    """块文本内容指纹：检查点/缓存按内容寻址，防止分块逻辑演进后同 index 不同内容被错误复用。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def estimate_output_potential(text: str) -> int:
    """确定性预估一段文本可拆出的需求条数（无 LLM，docs/plans/16 Q1）。

    依据（初始系数，待 docs/plans/16 标定实验校准）：
    - 表格数据行 ≈ 1.0 条/行（Markdown 前两行是表头+分隔行，不计入）；
    - 列表条目 ≈ 0.7 条/项（编号/符号开头的行）；
    - 散文段落：max(段数×0.3, 总字符/500)——字符项是保守下限：
      900 字符散文即使只数出 1 段，实际可拆点也多（生产实测 75 字符/条），
      纯段数系数会把长段落低估到 est=1 而漏掉 too_coarse 触发。
    只用于 too_coarse/too_fine 质量门相对判定（切块预算改用 estimate_planned_output）。
    """
    text = text or ""
    if not text.strip():
        return 0
    rows = 0
    items = 0
    paras = 0
    prose_chars = 0
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("|"):
            rows += 1
        elif _LIST_ITEM_RE.match(s):
            items += 1
        else:
            paras += 1
            prose_chars += len(s)
    rows = max(0, rows - 2)  # 表头 + 分隔行
    prose_component = max(paras * 0.3, prose_chars / 500.0)
    est = 1.0 * rows + 0.7 * items + prose_component
    return max(1, int(round(est)))


_SENTENCE_RE = re.compile(r"[。！？；]")


def estimate_planned_output(text: str) -> int:
    """打包用产出预估（docs/plans/16 Q1 标定结果，2026-12-03 job27 实证）。

    est = 0.4×表格单元格数 + 2.7×列表条目数 + 0.9×句数
    - 标定数据：doc6 v2 的 17 块 × 实际产出 632 条（检查点全量标签）；
    - 拟合质量：相对 MAE 29%（验收线 ≤30%）；
    - 上包络：est × EST_SAFETY(1.75) 覆盖 17/17 块实际产出。

    与 estimate_output_potential 的区别：本函数用于「切块预算」（需要上偏安全），
    后者用于 too_coarse/too_fine 质量门（需要贴近真实中位，语义与既有回归测试绑定，不改动）。
    """
    text = text or ""
    if not text.strip():
        return 0
    cells = 0
    items = 0
    sentences = len(_SENTENCE_RE.findall(text))
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("|"):
            cells += len([c for c in s.split("|") if c.strip()])
        elif _LIST_ITEM_RE.match(s):
            items += 1
    est = 0.4 * cells + 2.7 * items + 0.9 * sentences
    return max(1, int(round(est)))


_GLOSSARY_HINTS = ("术语", "缩略语", "缩写")


def build_document_outline(parsed: dict, doc_type: str, *, max_chars: int = 800) -> str:
    """确定性生成文档全局大纲（零 LLM，docs/plans/16 Q3）：
    docx/markdown 的章节树 + 术语/缩略语表（表题含关键词的表），供抽取 user 提示
    注入「仅作上下文理解」段。其余格式返回空串（不注入）。超预算时优先保留章节树。
    """
    if not parsed or not max_chars:
        return ""
    headings: list[str] = []
    glossary_parts: list[str] = []
    if doc_type == "docx":
        ordered = parsed.get("ordered_blocks")
        if ordered:
            pending_caption = ""
            for block in ordered:
                if block.get("type") == "table":
                    cap = pending_caption
                    pending_caption = ""
                    if cap and any(key in cap for key in _GLOSSARY_HINTS):
                        md = _table_to_markdown((block.get("rows") or [])[:7])
                        glossary_parts.append(f"{cap}：{md}")
                elif block.get("type") == "paragraph":
                    style = (block.get("style") or "").lower()
                    text = (block.get("text") or "").strip()
                    if not text:
                        continue
                    if style.startswith("heading"):
                        compact = re.sub(r"\s+", "", text)
                        if compact not in {"目录", "目錄"} and compact.lower() not in {"toc", "contents"}:
                            headings.append(text)
                    elif style.startswith("tablecaption"):
                        pending_caption = text
        else:
            for para in parsed.get("paragraphs") or []:
                if (para.get("style") or "").lower().startswith("heading"):
                    headings.append((para.get("text") or "").strip())
    elif doc_type == "markdown":
        headings = [(s.get("title") or "").strip() for s in parsed.get("sections") or []]
    elif doc_type == "html":
        headings = [" > ".join(s.get("heading_path") or []) for s in parsed.get("sections") or []]
        headings = [h for h in headings if h]
        if not headings:
            title = (parsed.get("title") or "").strip()
            headings = [title] if title else []
    elif doc_type == "html_zip":
        headings = [(p.get("title") or "").strip() for p in parsed.get("pages") or []]
        headings = [h for h in headings if h]
    else:
        return ""
    headings = [h for h in headings if h]
    if not headings and not glossary_parts:
        return ""
    pieces = []
    if headings:
        pieces.append("文档章节：" + "；".join(headings))
    if glossary_parts:
        pieces.append("术语表：\n" + "\n".join(glossary_parts))
    text = "\n".join(pieces)
    if len(text) <= max_chars:
        return text
    # 预算截断：章节树优先；章节内按「；」整段截断
    if pieces and len(pieces[0]) <= max_chars:
        return pieces[0]
    return pieces[0][:max_chars].rsplit("；", 1)[0] + "；…"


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
    max_cells: int = MAX_TABLE_CELLS,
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
        # 三重限制：行数（含重复表头）、Markdown 序列化字符数、单元格数（宽表保护）
        over_rows = len(candidate_rows) > max_rows
        over_chars = len(candidate_md) > max_chars
        over_cells = sum(
            len([c for c in line.split("|") if c.strip()])
            for line in candidate_md.splitlines()
            if line.strip().startswith("|")
        ) > max_cells
        if (over_rows or over_chars or over_cells) and len(current_rows) > 1:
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


def _split_atom_by_budget(text: str, limit: float) -> list[str]:
    """单原子超产出预算时按句边界切分（docs/plans/16 P2-① 补强）：
    散文长段 est 可能远超 EST_LIMIT（如 12K 字符上限内的密集段落），
    切成多段让打包循环可重新定界。含表格的原子不切（避免破坏 Markdown 行）。"""
    if "\n|" in text or text.lstrip().startswith("|"):
        return [text]
    if estimate_planned_output(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[。！？；])", text)
    pieces: list[str] = []
    buf = ""
    for sent in sentences:
        if buf and estimate_planned_output(buf + sent) > limit:
            pieces.append(buf.strip())
            buf = sent
        else:
            buf += sent
    if buf.strip():
        pieces.append(buf.strip())
    if len(pieces) <= 1:
        # 无句边界：按行重试（列表条目等，行间独立可切）；仍切不开则原样返回
        lines = text.splitlines()
        pieces2: list[str] = []
        buf2 = ""
        for line in lines:
            candidate = f"{buf2}\n{line}".strip() if buf2 else line
            if buf2 and estimate_planned_output(candidate) > limit:
                pieces2.append(buf2.strip())
                buf2 = line
            else:
                buf2 = candidate
        if buf2.strip():
            pieces2.append(buf2.strip())
        if len(pieces2) <= 1:
            return [text]  # 单行且无句边界：允许单原子超限
        return pieces2
    return pieces


def _docx_ordered(ordered: list[dict], max_chars: int) -> list[Chunk]:
    """按正文顺序组装 docx 分块。

    关键约束：
    - 只分析正文：标题页/目录/封面信息表不进入需求抽取；
    - 表题（TableCaption）必须与紧随其后的表格同块，避免模型只看到“表X”标题
      就得出“表内容缺失”的错误结论；
    - 产出预算定界（docs/plans/16 第 2 步）：不再「每章节必切」；小章节/小表组按
      「预计产出 ≤ EST_LIMIT」合并为一块，跨章节合并时正文前补章节标题，
      chunk.section 记首节。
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

    # 产出预算组装（docs/plans/16 第 2 步）：小章节/小表组合并到一块，直到
    # 预计产出或输入字符超预算；单原子超限（大表格段）允许独立成块。
    chunks: list[Chunk] = []
    parts: list[str] = []
    first_section = ""
    length = 0
    est = 0

    def flush_chunk() -> None:
        nonlocal parts, length, est
        if parts:
            chunks.append(Chunk(len(chunks), first_section, None, None, None, "\n\n".join(parts)))
            parts = []
            length = 0
            est = 0

    for text, atom_section in atoms:
        for sub_text in _split_atom_by_budget(text, EST_LIMIT):
            atom_est = estimate_planned_output(sub_text)
            if not parts:
                first_section = atom_section
                parts.append(sub_text)
                length = len(sub_text)
                est = atom_est
                continue
            content = f"{atom_section}\n{sub_text}" if atom_section != first_section else sub_text
            if length + len(content) + 2 > max_chars or est + atom_est > EST_LIMIT:
                flush_chunk()
                first_section = atom_section
                parts.append(sub_text)
                length = len(sub_text)
                est = atom_est
                continue
            parts.append(content)
            length += len(content) + 2
            est += atom_est
    flush_chunk()
    return chunks


def _docx(parsed: dict, max_chars: int) -> list[Chunk]:
    ordered = parsed.get("ordered_blocks")
    if ordered:
        # 有序路径按产出预算 + 输入预算常量定界，忽略调用方 max_chars（docs/plans/16）
        return _docx_ordered(ordered, DOCX_INPUT_CAP_CHARS)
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


def _html(parsed: dict, max_chars: int) -> list[Chunk]:
    """docs/plans/31：按页面/标题路径（section）切块；块文本=模型上下文，
    evidence_text=该节证据原子条目列表（跨块共享该节条目，校验按条目逐条匹配）。"""
    chunks: list[Chunk] = []
    title = (parsed.get("title") or "").strip()
    for section in parsed.get("sections") or []:
        path = section.get("heading_path") or []
        section_name = " > ".join(path) if path else title
        text = (section.get("text") or "").strip()
        if not text:
            continue
        evidence = [entry for entry in (section.get("evidence_text") or []) if entry]
        for block in _split_blocks(text, max_chars):
            # 注意：保留空列表语义（区别于 None）——HTML 家族按原子条目校验，不得回退 chunk.text
            chunks.append(
                Chunk(len(chunks), section_name, None, None, None, block, evidence_text=evidence)
            )
    return chunks


def chunk_document(parsed: dict, doc_type: str, *, max_chars: int = 1200, min_chars: int = 200) -> list[Chunk]:
    if doc_type == "markdown":
        chunks = _markdown(parsed, max_chars)
    elif doc_type == "pdf":
        chunks = _pdf(parsed, max_chars)
    elif doc_type == "docx":
        chunks = _docx(parsed, max_chars)
    elif doc_type == "spreadsheet":
        chunks = _spreadsheet(parsed, max_chars)
    elif doc_type == "html":
        chunks = _html(parsed, max_chars)
    elif doc_type == "html_zip":
        chunks = _html(parsed, max_chars)
    else:
        chunks = _text(parsed, max_chars)
    chunks = [chunk for chunk in chunks if chunk.text.strip()]
    for index in range(1, len(chunks)):
        chunks[index].prev_tail = chunks[index - 1].text[-CONTEXT_TAIL_CHARS:]
    return chunks
