from pathlib import Path

import yaml

OPENAPI_EXT = {".yaml", ".yml", ".json"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def _sniff_openapi(text: str) -> bool:
    try:
        data = yaml.safe_load(text)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    return "openapi" in data or "swagger" in data or ("paths" in data and "info" in data)


def detect_doc_type(filename: str, text: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in OPENAPI_EXT:
        return "openapi" if _sniff_openapi(text) else "text"
    if ext == ".sql":
        return "db_schema"
    if ext in {".md", ".markdown"}:
        return "markdown"
    if ext in IMAGE_EXT:
        return "image"
    if ext == ".pdf":
        return "pdf"
    if ext == ".docx":
        return "docx"
    if ext == ".doc":
        return "doc"
    if ext in {".xlsx", ".xlsm"}:
        return "spreadsheet"
    if ext in {".html", ".htm"}:
        return "html"
    if ext == ".zip":
        return "html_zip"
    if ext == ".txt":
        return "text"
    return "text"
