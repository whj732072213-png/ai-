"""表格行确定性直采（docs/16 Q4 试点）。

把表格数据行直接转成候选需求，不走 LLM：
- 每行 → 1 条候选（首列为空的行视为说明行，跳过）；
- 证据 quote = 该行 Markdown 原文（逐字取自解析内容，天然满足 _quote_ok 不变量）；
- 产出为「候选」（review_status=needs_review、reasoning_type=inferred 语义），
  是否并入主链路由试点数据（30 行人工判分）裁决，本模块不落库、不改主链路。
"""


def _table_md(rows: list[list]) -> str:
    width = max((len(row) for row in rows), default=0)
    if width == 0:
        return ""

    def fmt(row) -> str:
        cells = ["" if c in (None, "") else str(c).replace("\n", " ") for c in row]
        cells += [""] * (width - len(cells))
        return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"

    return "\n".join([fmt(rows[0]), "| " + " | ".join(["---"] * width) + " |"] + [fmt(r) for r in rows[1:]])


def _iter_tables(parsed: dict, doc_type: str):
    """遍历各格式的表格：产出 (caption, section, rows)。"""
    if doc_type == "docx":
        ordered = parsed.get("ordered_blocks")
        if ordered:
            section = ""
            pending_caption = ""
            for block in ordered:
                if block.get("type") == "table":
                    rows = block.get("rows") or []
                    yield pending_caption, section, rows
                    pending_caption = ""
                elif block.get("type") == "paragraph":
                    style = (block.get("style") or "").lower()
                    text = (block.get("text") or "").strip()
                    if style.startswith("heading"):
                        section = text
                    elif style.startswith("tablecaption"):
                        pending_caption = text
            return
        for table in parsed.get("tables") or []:
            yield "", "", table
        return
    if doc_type == "pdf":
        for page in parsed.get("pages") or []:
            for table in page.get("tables") or []:
                yield "", f"第{page.get('page')}页", table
        return
    # markdown/spreadsheet/text 等不在试点范围
    return


def extract_table_candidates(parsed: dict, doc_type: str) -> list[dict]:
    """表格行 → 候选需求（确定性直采，不落库）。"""
    candidates: list[dict] = []
    for caption, section, rows in _iter_tables(parsed, doc_type):
        if len(rows or []) < 2:
            continue
        header = rows[0]
        for row in rows[1:]:
            key = (row[0] or "").strip()
            if not key:
                # 首列为空：说明行/续行，跳过（试点规则，判分数据会覆盖此类场景）
                continue
            md = _table_md([header, row])
            if not md:
                continue
            candidates.append(
                {
                    "title": f"{caption or section or '表格'}：{key}",
                    "description": md,
                    "evidence_quote": md,
                    "evidence_section": section or "",
                    "source_table": caption or "",
                    "row_key": key,
                }
            )
    return candidates
