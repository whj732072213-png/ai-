"""表格行直采与覆盖度自检（docs/plans/16 Q4 裁决后用途）。

裁决结论（2026-12-03 人工判分）：直采不并入主链（LLM 对真实可测点覆盖 100%，
直采误报 5.1~5.7% 且颗粒度劣于 LLM）；本模块保留，改用途为「表格覆盖度自检器」：
跑一遍文档表格，输出「哪些表格行没有被任何需求覆盖」的清单。

口径规范（docs/plans/16 §8）：覆盖判定用**单元格级匹配**，禁止整行子串匹配
（整行 ⊆ 证据 的系统性低估 LLM，是试点报告 36% 伪影的根因）。
"""
import argparse
import json
import re


_METADATA_CAPTION_HINTS = ("修订", "版本记录", "编写", "评审", "密级", "文档说明", "封面")
# 注意：「创建」不在表题提示词内——业务表「创建支付单字段说明」会被误排除（doc6 表14 实证）。
_METADATA_KEY_HINTS = ("文档版本", "所属产品", "编写人", "评审人", "创建日期", "密级")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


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
    return


def extract_table_candidates(parsed: dict, doc_type: str) -> list[dict]:
    """表格行 → 候选需求（确定性直采，保留作自检器的基础数据源，不落库）。"""
    candidates: list[dict] = []
    for caption, section, rows in _iter_tables(parsed, doc_type):
        if len(rows or []) < 2:
            continue
        header = rows[0]
        for row in rows[1:]:
            key = (row[0] or "").strip()
            if not key:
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


def is_metadata_row(caption: str, row_key: str) -> bool:
    """元数据表/行判定：表题含修订/版本记录/编写/评审/密级等，或首列属元数据词表。"""
    if caption and any(hint in caption for hint in _METADATA_CAPTION_HINTS):
        return True
    return any(hint in row_key for hint in _METADATA_KEY_HINTS)


def table_coverage_report(
    parsed: dict,
    doc_type: str,
    requirement_texts: list[dict],
) -> dict:
    """覆盖度自检：输出「哪些表格行没有被任何需求覆盖」。

    requirement_texts: [{"title": str, "description": str, "evidence_quotes": [str]}]
    判定：行内「首列单元格」或「任一 ≥4 字符单元格」规范化空白后完整出现在
    任一需求的 quote 或 description 中即视为覆盖（单元格级，禁整行匹配）。
    """
    candidates = extract_table_candidates(parsed, doc_type)
    haystacks: list[str] = []
    for item in requirement_texts:
        haystacks.append(_norm(item.get("title") or ""))
        haystacks.append(_norm(item.get("description") or ""))
        for q in item.get("evidence_quotes") or []:
            haystacks.append(_norm(q))
    excluded: list[str] = []
    uncovered: list[dict] = []
    covered = 0
    checkable = 0
    for cand in candidates:
        if is_metadata_row(cand["source_table"], cand["row_key"]):
            excluded.append(cand["row_key"])
            continue
        checkable += 1
        lines = cand["evidence_quote"].splitlines()
        row_line = lines[-1] if lines else ""
        cells = [_norm(c) for c in row_line.split("|") if _norm(c)]
        key_cell = _norm(cand["row_key"])
        probes = [key_cell] + [c for c in cells if len(c) >= 4 and c != key_cell]
        if any(p and p in h for p in probes for h in haystacks):
            covered += 1
        else:
            uncovered.append(
                {
                    "row_key": cand["row_key"],
                    "source_table": cand["source_table"],
                    "quote": cand["evidence_quote"],
                }
            )
    return {
        "rows_total": len(candidates),
        "rows_excluded": len(excluded),
        "excluded_keys": excluded,
        "rows_checkable": checkable,
        "rows_covered": covered,
        "rows_uncovered": len(uncovered),
        "uncovered": uncovered,
    }


def _main() -> None:
    """CLI：python -m app.requirement.table_rows --document-id 6 [--output path.json]"""
    parser = argparse.ArgumentParser(description="表格覆盖度自检（零 LLM、只读）")
    parser.add_argument("--document-id", type=int, required=True)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    import sqlite3

    from app.core.config import settings

    db_path = settings.database_url.replace("sqlite:///", "")
    db = sqlite3.connect(db_path)
    db.row_factory = sqlite3.Row
    doc = db.execute("SELECT id, doc_type FROM document WHERE id=?", (args.document_id,)).fetchone()
    if doc is None:
        raise SystemExit(f"document {args.document_id} not found")
    dv = db.execute(
        "SELECT parsed FROM document_version WHERE document_id=? ORDER BY version DESC LIMIT 1",
        (args.document_id,),
    ).fetchone()
    reqs = db.execute(
        "SELECT id, title, description FROM requirement WHERE document_id=? AND deleted_at IS NULL",
        (args.document_id,),
    ).fetchall()
    quotes: dict[int, list[str]] = {}
    for r in db.execute(
        "SELECT target_id, quote FROM evidence WHERE target_type='requirement' AND target_id IN (SELECT id FROM requirement WHERE document_id=?)",
        (args.document_id,),
    ).fetchall():
        quotes.setdefault(r["target_id"], []).append(r["quote"] or "")
    report = table_coverage_report(
        json.loads(dv["parsed"]),
        doc["doc_type"],
        [
            {"title": r["title"], "description": r["description"], "evidence_quotes": quotes.get(r["id"], [])}
            for r in reqs
        ],
    )
    print(
        json.dumps(
            {
                "rows_total": report["rows_total"],
                "rows_excluded": report["rows_excluded"],
                "rows_checkable": report["rows_checkable"],
                "rows_covered": report["rows_covered"],
                "rows_uncovered": report["rows_uncovered"],
                "uncovered_preview": [u["row_key"] for u in report["uncovered"][:10]],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.output:
        from pathlib import Path

        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("report written:", args.output)


if __name__ == "__main__":
    _main()
