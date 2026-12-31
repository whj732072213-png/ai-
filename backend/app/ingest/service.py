from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.cache import sha256, sha256_bytes
from app.core.db import release_content_hash
from app.ingest import detect, extractors, word_material
from app.models import Document, DocumentVersion
from app.parsers.docx_api import looks_like_interface, parse_docx_interface
from app.parsers.markdown_api import parse_markdown_document
from app.parsers.openapi import parse_document


def _to_text(data) -> str:
    if isinstance(data, (bytes, bytearray)):
        return bytes(data).decode("utf-8", "replace")
    return str(data)


def _to_bytes(data) -> bytes:
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    return str(data).encode("utf-8")


def _extract_docx_checked(data: bytes) -> dict:
    """解析 docx，并把「损坏/非 zip/结构非法」等异常统一转为 ValueError（上传层转 400）。

    python-docx 对非 zip 抛 PackageNotFoundError、对损坏 zip 抛 BadZipFile/KeyError 等，
    全部属于「不是有效 docx」这一用户可理解的失败，而不是服务器内部错误。
    """
    try:
        return extractors.extract_docx(data)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("文件损坏或不是有效的 docx，请重新导出后上传") from exc


def _ensure_has_content(doc_type: str, parsed: dict, text: str) -> None:
    """DEF-015：文本类文档无有效内容时拒绝，避免 0 分块静默成功。"""
    if doc_type in {"markdown", "text", "doc"}:
        if not (text or "").strip():
            raise ValueError("文件为空或无可解析内容")
        return
    if doc_type == "docx":
        if not (parsed.get("text") or "").strip() and not parsed.get("tables"):
            raise ValueError("文件为空或无可解析内容")
        return


def _extract(doc_type: str, filename: str, data, text: str):
    if doc_type == "pdf":
        parsed = extractors.extract_pdf(_to_bytes(data))
        diagnosis = {"page_count": parsed["page_count"], "empty": not parsed["text"].strip()}
        return parsed, diagnosis, {"page_count": parsed["page_count"]}, parsed["text"]
    if doc_type == "docx":
        parsed = _extract_docx_checked(_to_bytes(data))
        if ordered := word_material.ordered_text(parsed):
            parsed = {**parsed, "text": ordered, "body_format": word_material.FORMAT}
        diagnosis = {"paragraphs": len(parsed["paragraphs"]), "tables": len(parsed["tables"])}
        _ensure_has_content(doc_type, parsed, parsed["text"])
        return parsed, diagnosis, diagnosis, parsed["text"]
    if doc_type == "spreadsheet":
        parsed = extractors.extract_xlsx(_to_bytes(data))
        names = [sheet["name"] for sheet in parsed["sheets"]]
        diagnosis = {"sheet_count": parsed["sheet_count"], "sheets": names}
        raw_text = "\n".join(
            str(cell)
            for sheet in parsed["sheets"]
            for row in sheet["rows"]
            for cell in row
            if cell is not None
        )
        return parsed, diagnosis, diagnosis, raw_text
    if doc_type == "db_schema":
        parsed = extractors.extract_sql(text)
        diagnosis = {
            "table_count": parsed["table_count"],
            "tables": [table["name"] for table in parsed["tables"]],
            "parse_errors": parsed["errors"],
        }
        return parsed, diagnosis, {"table_count": parsed["table_count"]}, text
    if doc_type == "image":
        from pathlib import Path

        mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
        }.get(Path(filename).suffix.lower(), "image/png")
        parsed = extractors.extract_image(_to_bytes(data), mime=mime)
        diagnosis = {"recognized": True, "chars": parsed["chars"]}
        return parsed, diagnosis, diagnosis, parsed["text"]
    if doc_type == "doc":
        parsed = extractors.extract_legacy_doc(_to_bytes(data))
        diagnosis = {"legacy_doc": True, "line_count": parsed["line_count"]}
        _ensure_has_content(doc_type, parsed, parsed["text"])
        return parsed, diagnosis, diagnosis, parsed["text"]
    if doc_type == "markdown":
        parsed = extractors.extract_markdown(text)
        diagnosis = {"line_count": parsed["line_count"], "section_count": len(parsed["sections"])}
        _ensure_has_content(doc_type, parsed, text)
        return parsed, diagnosis, diagnosis, text
    if doc_type == "html":
        # docs/plans/31：静态解析（bytes→字符集探测链；str=已解码源码，重解析路径禁止再编码）；
        # raw 存解码后的原始源码（与 text/markdown 家族一致），parsed 存解析投影。
        parsed = extractors.extract_html(data)
        source = parsed.pop("source")
        diagnosis = dict(parsed.get("diagnosis") or {})
        # P0-4：空内容检查看解析投影（可见文字+可识别控件），不把源码/脚本当有效内容。
        if not (diagnosis.get("visible_text_chars") or diagnosis.get("control_count")):
            raise ValueError("文件为空或无可解析内容（无可见文字与可识别控件）")
        return parsed, diagnosis, diagnosis, source
    if doc_type == "html_zip":
        # docs/plans/31 阶段 B：内存解压、防穿越/压缩炸弹、按 index.html 构建页面清单；
        # raw 存页面源码清单 JSON（str 重解析路径不变），parsed 与 html 同构（chunker 复用）。
        parsed = extractors.extract_html_zip(data)
        source = parsed.pop("source")
        diagnosis = dict(parsed.get("diagnosis") or {})
        if not (diagnosis.get("page_count") or diagnosis.get("control_count")):
            raise ValueError("压缩包内无有效 HTML 页面（无可见文字与可识别控件）")
        return parsed, diagnosis, diagnosis, source
    parsed = extractors.extract_text(text)
    diagnosis = {"line_count": parsed["line_count"]}
    _ensure_has_content(doc_type, parsed, text)
    return parsed, diagnosis, diagnosis, text


def ingest_document(
    db: Session,
    filename: str,
    data,
    project_id: int | None = None,
    doc_type_hint: str | None = None,
) -> tuple[Document, bool]:
    """兼容已有业务调用。上传路由额外读取命中的具体版本。"""
    document, matched = ingest_with_match(db, filename, data, project_id, doc_type_hint)
    return document, matched is not None


def _current_match(result: tuple[Document, bool]) -> tuple[Document, int | None]:
    document, hit = result
    return document, (document.version or 1) if hit else None


def ingest_with_match(
    db: Session,
    filename: str,
    data,
    project_id: int | None = None,
    doc_type_hint: str | None = None,
) -> tuple[Document, int | None]:
    """返回生效文档及本次输入命中的历史版号。新建或新增版本时不返回匹配号。"""
    text = _to_text(data)
    doc_type = detect.detect_doc_type(filename, text)

    if doc_type == "openapi":
        return _current_match(parse_document(db, filename, text, project_id=project_id, scope_unassigned=True))
    if doc_type == "docx":
        # Word 接口文档：显式选择接口类型，或按“请求方式/请求路径/总览表”自动识别。
        parsed_docx = _extract_docx_checked(_to_bytes(data))
        if doc_type_hint == "api" or looks_like_interface(parsed_docx):
            return _current_match(parse_docx_interface(
                db, filename, _to_bytes(data), project_id=project_id, parsed=parsed_docx
            ))
    if doc_type_hint == "api" and doc_type in {"markdown", "text"}:
        return _current_match(parse_markdown_document(db, filename, text, project_id=project_id))

    is_binary = isinstance(data, (bytes, bytearray))
    content_hash = sha256_bytes(_to_bytes(data)) if is_binary else sha256(text)
    size_bytes = len(_to_bytes(data)) if is_binary else len(text.encode("utf-8"))

    existing_query = select(Document).where(
        Document.content_hash == content_hash, Document.deleted_at.is_(None)
    )
    existing_query = existing_query.where(Document.project_id == project_id)
    existing = db.execute(existing_query).scalars().first()
    if existing is not None:
        return existing, existing.version or 1
    version_query = select(DocumentVersion).join(
        Document, DocumentVersion.document_id == Document.id
    ).where(DocumentVersion.content_hash == content_hash, Document.deleted_at.is_(None))
    version_query = version_query.where(Document.project_id == project_id)
    existing_version = db.execute(version_query.order_by(DocumentVersion.id.desc())).scalars().first()
    if existing_version is not None:
        document = db.get(Document, existing_version.document_id)
        if document is not None and document.deleted_at is None:
            return document, existing_version.version
    release_content_hash(db, content_hash)

    parsed, diagnosis, meta, raw_text = _extract(doc_type, filename, data, text)

    # 同名文档只在当前项目内复用为“新版本”，绝不跨项目复用/移动。
    logical_query = select(Document).where(
        Document.name == filename,
        Document.doc_type == doc_type,
        Document.deleted_at.is_(None),
    )
    if project_id is None:
        logical_query = logical_query.where(Document.project_id.is_(None))
    else:
        logical_query = logical_query.where(Document.project_id == project_id)
    logical = db.execute(logical_query.order_by(Document.id.desc())).scalars().first()

    if logical is None:
        logical = Document(
            name=filename,
            fmt=doc_type,
            content_hash=content_hash,
            raw=raw_text,
            diagnosis_report=diagnosis,
            doc_type=doc_type,
            source_filename=filename,
            size_bytes=size_bytes,
            meta=meta,
            version=1,
            project_id=project_id,
        )
        db.add(logical)
        db.flush()
        version = 1
    else:
        # 以实际版本表的最大版本 +1 为准，避免逻辑 version 与历史行不一致造成重复版本号。
        max_version = (
            db.query(func.max(DocumentVersion.version))
            .filter(DocumentVersion.document_id == logical.id)
            .scalar()
            or 0
        )
        version = max(logical.version or 1, max_version) + 1
        logical.fmt = doc_type
        logical.content_hash = content_hash
        logical.raw = raw_text
        logical.diagnosis_report = diagnosis
        logical.size_bytes = size_bytes
        logical.meta = meta
        logical.version = version
        # project_id 不在此处改写：文档归属项目创建后不可因上传而迁移。

    db.add(
        DocumentVersion(
            document_id=logical.id,
            version=version,
            content_hash=content_hash,
            raw=raw_text,
            parsed=parsed,
            diagnosis=diagnosis,
        )
    )
    db.commit()
    db.refresh(logical)
    return logical, None


def add_review_snapshot(db: Session, project_id: int, title: str, text: str) -> tuple[Document, DocumentVersion]:
    """单项评审的原文须独立留存。调用方在同一事务负责去重、绑定需求和提交。"""
    parsed, diagnosis, meta, raw = _extract("text", "", text, text)
    content_hash = sha256(raw)
    doc = Document(project_id=project_id, name=title, fmt="text", doc_type="text", raw=raw,
                   size_bytes=len(raw.encode()), content_hash=content_hash, diagnosis_report=diagnosis,
                   meta={**meta, "review_snapshot": True}, version=1)
    db.add(doc)
    db.flush()
    doc.name = doc.source_filename = f"{title} · 评审原文 {doc.id}.txt"
    version = DocumentVersion(document_id=doc.id, version=1, content_hash=content_hash,
                              raw=raw, parsed=parsed, diagnosis=diagnosis)
    db.add(version)
    db.flush()
    return doc, version
