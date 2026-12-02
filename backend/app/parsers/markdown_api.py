import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.cache import sha256
from app.core.db import release_content_hash
from app.models import ApiSpec, Document, DocumentVersion

HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"}

ROW_RE = re.compile(r"^\s*\|\s*([A-Za-z/]+)\s*\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$")


def _operation_id(method: str, path: str) -> str:
    slug = path.strip("/").replace("/", "_").replace("{", "").replace("}", "")
    return f"{method.lower()}_{slug or 'root'}"[:200]


def parse_operations(text: str) -> list[dict]:
    results: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for line in (text or "").splitlines():
        match = ROW_RE.match(line)
        if not match:
            continue
        methods_raw, path_raw, desc = match.group(1), match.group(2), match.group(3)
        methods = [part.strip().upper() for part in methods_raw.split("/") if part.strip().upper() in HTTP_METHODS]
        path = path_raw.strip().strip("`").strip()
        if not methods or not path.startswith("/"):
            continue
        if path.lower().startswith("/{module}") or "{module}" in path.lower():
            continue
        if any(token in path for token in ("方法", "路径")):
            continue
        for method in methods:
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            results.append(
                {
                    "method": method.lower(),
                    "path": path,
                    "operation_id": _operation_id(method, path),
                    "summary": desc.strip()[:500],
                }
            )
    return results


def parse_markdown_document(
    db: Session, name: str, raw: str, project_id: int | None = None
) -> tuple[Document, bool]:
    content_hash = sha256(f"api:{raw}")
    existing_query = select(Document).where(
        Document.content_hash == content_hash, Document.deleted_at.is_(None)
    )
    if project_id is not None:
        existing_query = existing_query.where(Document.project_id == project_id)
    existing = db.execute(existing_query).scalars().first()
    if existing is not None:
        return existing, True

    release_content_hash(db, content_hash)
    operations = parse_operations(raw)
    diagnosis = {"operation_count": len(operations), "source": "markdown_table"}
    document = Document(
        name=name,
        fmt="markdown",
        content_hash=content_hash,
        raw=raw,
        diagnosis_report=diagnosis,
        doc_type="api_markdown",
        source_filename=name,
        size_bytes=len(raw.encode("utf-8")),
        meta={"operation_count": len(operations)},
        version=1,
        project_id=project_id,
    )
    db.add(document)
    db.flush()

    for op in operations:
        db.add(
            ApiSpec(
                document_id=document.id,
                spec_hash=sha256(f"{content_hash}:{op['method']}:{op['path']}"),
                method=op["method"],
                path=op["path"],
                operation_id=op["operation_id"],
                summary=op["summary"],
                params_schema={},
                request_body_schema={
                    "required": False,
                    "schema": {},
                    "content_type": "",
                    "content_types": [],
                },
                response_schema={},
                auth_required=True,
                spec_missing={"issues": ["Markdown 接口清单：缺少参数/响应 schema"]},
                responses={},
                security={"required": False, "schemes": {}},
                request_content_types=[],
                param_styles={},
                parse_issues=["缺少 schema，仅按基础接口生成规则点"],
            )
        )

    db.add(
        DocumentVersion(
            document_id=document.id,
            version=1,
            content_hash=content_hash,
            raw=raw,
            parsed={
                "doc_type": "api_markdown",
                "specs": [
                    {"method": op["method"], "path": op["path"], "operation_id": op["operation_id"]}
                    for op in operations
                ],
            },
            diagnosis=diagnosis,
        )
    )
    db.commit()
    db.refresh(document)
    return document, False
