"""编号/章节追溯（docs/plans/11 方案 A1 · DEF-012）。

从分块文本**确定性**提取业务规则/异常编号（R-/E-/S-）与关联章节引用，
并按表格行把「编号/关联章节」映射到规则名，最终以 `Requirement.meta` 承载。

设计约束（渐进式改造）：
- 不改数据模型：只复用 `Requirement.meta` JSON，不加列、不加表；
- 不依赖 LLM：纯正则 + 表格行匹配，与证据逐字校验同属硬校验层；
- 只对新分析生效：历史行 meta 无这些键时由读取方标「待回溯」，不做批量回填。
"""
from __future__ import annotations

import re
from typing import Any, Sequence

# 规则/异常编号：R-01 / E-22 / S-3（含中英文连字符、em/en dash；前后不得紧跟字母数字，避免 PR-01 误命中）
RULE_CODE_RE = re.compile(r"(?<![A-Za-z0-9])([RES])[-\u2014\u2013\uff0d]?(\d{1,3})(?![0-9])")
_RULE_CODE_FULL = re.compile(r"^[RES][-\u2014\u2013\uff0d]?\d{1,3}$")

# 章节引用：第N章 / N.N.N / 表N（含 表A.1、表A-1 形式）
CHAPTER_RE = re.compile(r"第[一二三四五六七八九十百零〇两0-9]{1,6}章")
TABLE_RE = re.compile(
    r"表\s*(?:"
    r"[A-Za-z]{0,3}(?:[-\u2014\u2013\uff0d]?\d{1,2}(?:\.\d{1,2})?|\.\d{1,2})"
    r"|[A-Za-z]{0,3}[一二三四五六七八九十]{1,3}"
    r")"
)
SECTION_NUM_RE = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2}){1,3})(?![\d.])")

# 归一化（表格单元格匹配用）：去空白与标点、小写，与 quality.base.normalize_for_dup 同口径
_NORM_RE = re.compile(r"[\s\W_]+", re.UNICODE)

# 模糊兜底阈值：单元格与规则名非连续包含时，用字符二元组 Dice 重叠判同（LLM 轻微改写场景）
_BIGRAM_FALLBACK = 0.6


def _norm(text: str | None) -> str:
    return _NORM_RE.sub("", str(text or "")).lower()


def _bigrams(text: str) -> set[str]:
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _bigram_overlap(a: str, b: str) -> float:
    ba, bb = _bigrams(a), _bigrams(b)
    if not ba or not bb:
        return 0.0
    return 2 * len(ba & bb) / (len(ba) + len(bb))


def iter_rule_codes(text: str) -> list[str]:
    """提取文本中全部规则/异常编号，统一为大写紧凑形式（如 R-01）。"""
    found: list[str] = []
    for match in RULE_CODE_RE.finditer(text or ""):
        code = f"{match.group(1).upper()}-{match.group(2)}"
        if code not in found:
            found.append(code)
    return found


def iter_chapter_refs(text: str) -> list[str]:
    """提取章节/表格引用（第N章、表N、N.N.N 编号）。"""
    found: list[str] = []
    for match in CHAPTER_RE.finditer(text or ""):
        if match.group(0) not in found:
            found.append(match.group(0))
    for match in TABLE_RE.finditer(text or ""):
        if match.group(0) not in found:
            found.append(match.group(0))
    for match in SECTION_NUM_RE.finditer(text or ""):
        if match.group(1) not in found:
            found.append(match.group(1))
    return found


def _table_rows(text: str) -> list[list[str]]:
    """解析 Markdown 表格行（chunker._table_to_markdown 的输出格式）。"""
    rows: list[list[str]] = []
    for line in (text or "").splitlines():
        if "|" not in line:
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells:
            continue
        # 分隔行（|---|---|）跳过
        if all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells if cell):
            continue
        rows.append(cells)
    return rows


def _cell_code(cells: list[str]) -> str | None:
    for cell in cells:
        if _RULE_CODE_FULL.match(cell):
            digits = re.search(r"\d{1,3}", cell)
            code = f"{cell[0].upper()}-{digits.group(0)}" if digits else None
            return code
    return None


def _cell_section_ref(cells: list[str], code: str | None) -> str | None:
    candidates: list[str] = []
    for cell in cells:
        if code is not None and _norm(cell) == _norm(code):
            continue
        if CHAPTER_RE.search(cell) or TABLE_RE.search(cell) or SECTION_NUM_RE.search(cell):
            candidates.append(cell)
    # 优先取最后一个匹配列（关联章节通常在最右列）
    return candidates[-1] if candidates else None


def match_rule_trace(chunk_text: str, rules: Sequence[Any]) -> dict[str, dict]:
    """把规则名匹配到表格行，返回 {规则名: {code, section_ref}}。

    匹配口径：表格某单元格与规则名归一化后互相包含（长度≥4 时），
    避免 LLM 轻微改写规则名导致全部失配；不要求行内必须有编号列。
    """
    matched: dict[str, dict] = {}
    rows = _table_rows(chunk_text)
    for rule in rules:
        name = getattr(rule, "name", "") or ""
        key = _norm(name)
        if len(key) < 2:
            continue
        best: dict | None = None
        for row in rows:
            if best is not None:
                break
            for cell in row:
                cell_key = _norm(cell)
                if not cell_key:
                    continue
                hit = cell_key == key or (
                    len(key) >= 4
                    and len(cell_key) >= 4
                    and (cell_key in key or key in cell_key or _bigram_overlap(cell_key, key) >= _BIGRAM_FALLBACK)
                )
                if not hit:
                    continue
                code = _cell_code(row)
                section_ref = _cell_section_ref(row, code)
                if code or section_ref:
                    best = {"code": code, "section_ref": section_ref}
                    break
        if best is not None:
            matched[name] = best
    return matched


def build_trace_meta(chunk_text: str, rules: Sequence[Any]) -> dict:
    """生成 Requirement.meta 承载的追溯结构（仅非空键，供 _persist_requirement 合并）。"""
    meta: dict = {}
    codes = iter_rule_codes(chunk_text)
    if codes:
        meta["rule_codes"] = codes
    sections = iter_chapter_refs(chunk_text)
    if sections:
        meta["sections"] = sections
    rule_trace: list[dict] = []
    matched = match_rule_trace(chunk_text, rules)
    for rule in rules:
        name = getattr(rule, "name", "") or ""
        item = matched.get(name)
        if item and (item.get("code") or item.get("section_ref")):
            rule_trace.append({"name": name, "code": item.get("code"), "section_ref": item.get("section_ref")})
    if rule_trace:
        meta["rule_trace"] = rule_trace
    return meta
