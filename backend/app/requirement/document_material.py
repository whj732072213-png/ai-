"""同一项目、同一版本的文档正文。在本机预览和提交事务内分别核对。"""
from fastapi import HTTPException

from app.core.cache import sha256
from app.core.project_assets import validate_project_ref
from app.ingest import word_material
from app.models import Document, DocumentVersion
from app.reports.worksheet import _Fields
from app.requirement.document_sections import section_text

TEXT_FORMATS = {"text", "markdown", "doc", "docx", "pdf"}


def read_material(db, pid, origin):
    validate_project_ref(db, pid)
    doc = db.query(Document).filter_by(
        id=origin.document_id, project_id=pid, deleted_at=None,
    ).populate_existing().one_or_none()
    if not doc:
        raise HTTPException(404, "本项目中未找到这份文档，请核对项目与版本。")
    if doc.doc_type not in TEXT_FORMATS or (doc.meta or {}).get("review_snapshot"):
        raise HTTPException(422, "请使用原始需求文档，或从已存准备单打开评审原文。")
    version = db.query(DocumentVersion).filter_by(
        document_id=doc.id, version=origin.version,
    ).populate_existing().one_or_none()
    if (not version or doc.version != origin.version or doc.raw != version.raw
            or not doc.content_hash or doc.content_hash != version.content_hash):
        headers = {"X-Document-Version": str(doc.version)} if version and doc.version > origin.version else None
        raise HTTPException(409, "文档版本或正文已变化，请回到文档中心核对最新版再起草。", headers=headers)
    if not _word_verifiable(doc, version):
        raise HTTPException(422, "这份 Word 有无法完整核对的表格或修订。请保留相关段落和表格一起粘贴，或上传已展开的操作与角色权限表。")
    raw = version.raw or ""
    if not raw or not any(char.isalnum() for char in raw):
        raise HTTPException(422, "没有提取到可读的文字，请复制原文并粘贴起草。")
    if len(raw) > 6000:
        raise HTTPException(422, f"提取到 {len(raw)} 字，超过单次 6000 字。请按业务章节粘贴，保留条件和例外。")
    try:
        _Fields.safe_text(raw)
    except ValueError:
        raise HTTPException(422, "正文可能含有个人信息、业务单号、链接或凭据，请脱敏后粘贴起草。") from None
    return doc, version


def _word_verifiable(doc, version):
    if doc.doc_type != "docx":
        return True
    parsed = version.parsed or {}
    if not isinstance(parsed, dict) or parsed.get("unrepresented_body"):
        return False
    if parsed.get("tables") or parsed.get("body_format"):
        return word_material.intact(parsed, version.raw)
    return parsed.get("text") == version.raw


def permission_changes(db, doc, version):
    """仅对相邻、正文完全相同、可唯一定位的单表按角色和操作对照。变更不作为新版证据。"""
    from app.requirement.permission_tables import matrix
    from app.requirement.preparation_rules import review_source

    if (doc.doc_type != "docx" or version.version <= 1
            or len((version.parsed or {}).get("tables") or []) != 1):
        return []
    previous = db.query(DocumentVersion).filter_by(document_id=doc.id, version=version.version - 1).one_or_none()
    if (not previous or not previous.content_hash or not previous.raw or len(previous.raw) > 6000
            or not word_material.intact(previous.parsed, previous.raw)
            or len(previous.parsed["tables"]) != 1):
        return []
    try:
        _Fields.safe_text(previous.raw)
    except ValueError:
        return []

    def index(source):
        review = review_source(source)
        tables = [q for q in review.eligible if matrix(q)]
        if review.conflicts or len(tables) != 1 or source.count(tables[0]) != 1:
            return None, {}
        quote = tables[0]
        return (source.partition(quote)[::2],
                {(c.role,c.operation): "允许" if c.allow else "禁止" for c in matrix(quote)})

    context, old = index(previous.raw)
    current, new = index(version.raw)
    if not old or context != current or old.keys() != new.keys():
        return []
    return [dict(role=role,operation=action,before=old[role,action],after=value)
            for (role,action),value in new.items() if old[role,action] != value]


def matches_source(doc, version, info):
    """二进制原文件的散列与提取文字的散列各自校验，粘贴快照仍要求二者相同。"""
    if not doc or not version or not doc.raw or doc.content_hash != version.content_hash:
        return False
    digest = sha256(doc.raw)
    text = section_text(doc.raw, info)
    if not text or info.get("snapshot_hash") != sha256(text):
        return False
    if "document_origin" not in info:
        return bool((doc.meta or {}).get("review_snapshot")) and digest == version.content_hash
    return (
        doc.doc_type in TEXT_FORMATS and _word_verifiable(doc, version) and not (doc.meta or {}).get("review_snapshot")
        and info["document_origin"] == {"document_id": doc.id, "version": version.version}
        and version.content_hash == info.get("file_hash") and bool(version.content_hash)
        and info.get("mode") == "new" and not info.get("source_id")
    )
