"""把可确认行列关系的 Word 表格保留在正文原位。历史版本从不重新解释或补写。"""
import re

# 只有在原版结构、段落和单元格三者能相互核对时，才生成带表格的文本。
FORMAT = "ordered-permissions-v1"


def _permission_table(rows):
    from app.requirement.permission_tables import matrix
    if not isinstance(rows, list) or not 2 <= len(rows) <= 81 or not isinstance(rows[0], list):
        return
    width = len(rows[0])
    if not 2 <= width <= 11:
        return
    lines = []
    for cells in rows:
        if (not isinstance(cells, list) or len(cells) != width
                or any(not isinstance(s, str) or not s or re.search(r"[\r\n|]", s) for s in cells)):
            return
        lines.append("| " + " | ".join(cells) + " |")
    lines.insert(1, "| " + " | ".join(["---"] * width) + " |")
    text = "\n".join(lines)
    return text if matrix(text) else None


def ordered_text(parsed):
    if not isinstance(parsed, dict) or parsed.get("unrepresented_body"):
        return
    blocks = parsed.get("ordered_blocks")
    if not isinstance(blocks, list) or not parsed.get("tables") or not all(isinstance(b, dict) for b in blocks):
        return
    paragraphs = [b for b in blocks if b.get("type")=="paragraph"]
    if [{"text":p.get("text"), "style":p.get("style")} for p in paragraphs] != parsed.get("paragraphs"):
        return
    if [b.get("rows") for b in blocks if b.get("type")=="table"] != parsed["tables"]:
        return
    titled = bool(blocks and blocks[0].get("style")=="Title")
    lines = []
    for block in blocks:
        if block.get("type") == "table":
            table = _permission_table(block.get("rows"))
            if not table:
                return
            if lines and lines[-1].endswith("|"):
                lines.append("")
            lines.append(table)
        elif block.get("type") == "paragraph":
            text, style = block.get("text"), block.get("style")
            if not isinstance(text, str) or not isinstance(style, str):
                return
            # 转写标题层次，防止把“历史版本”“本期不做”等标题下的表格当成当前授权。
            heading = re.fullmatch(r"Heading ([1-6])", style, re.I)
            depth = min(6, int(heading[1]) + int(titled)) if heading else int(style == "Title")
            lines.append("#" * depth + " " + text if depth and text and not text.startswith("#") else text)
        else:
            return
    return "\n".join(lines)


def intact(parsed, raw):
    """仅对按此格式完整写入的新版本开放本机起草。核对使用的是入库时的同一份原文。"""
    return bool(isinstance(parsed, dict) and parsed.get("body_format") == FORMAT
                and raw and raw == parsed.get("text") == ordered_text(parsed))
