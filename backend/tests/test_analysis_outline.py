"""docs/plans/16 Q3：全局大纲确定性注入（开关默认关）相关测试。"""
from app.requirement.chunker import Chunk, build_document_outline, chunk_fingerprint
from app.requirement.extractor import RequirementExtractionResult, extract_from_chunk


def test_outline_docx_headings_and_glossary():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "1　文档说明", "style": "Heading 1"},
            {"type": "paragraph", "text": "表1　术语说明", "style": "TableCaption"},
            {"type": "table", "rows": [["术语", "说明"], ["单号", "支付单唯一标识"], ["渠道", "支付方式"]]},
            {"type": "paragraph", "text": "2　业务背景", "style": "Heading 1"},
            {"type": "paragraph", "text": "正文说明。", "style": "Normal"},
        ]
    }
    outline = build_document_outline(parsed, "docx")
    assert "文档章节：1　文档说明；2　业务背景" in outline
    assert "表1　术语说明" in outline
    assert "| 单号 | 支付单唯一标识 |" in outline


def test_outline_docx_toc_heading_skipped():
    parsed = {
        "ordered_blocks": [
            {"type": "paragraph", "text": "目　　录", "style": "Heading 1"},
            {"type": "paragraph", "text": "1　正文", "style": "Heading 1"},
        ]
    }
    outline = build_document_outline(parsed, "docx")
    assert "目录" not in outline
    assert "1　正文" in outline


def test_outline_markdown_sections():
    parsed = {"sections": [{"title": "模块A", "content": []}, {"title": "模块B", "content": []}]}
    assert build_document_outline(parsed, "markdown") == "文档章节：模块A；模块B"


def test_outline_other_types_empty():
    assert build_document_outline({"pages": []}, "pdf") == ""
    assert build_document_outline({}, "docx") == ""


def test_outline_budget_truncation_keeps_sections():
    parsed = {"sections": [{"title": "第" + str(i) + "章　这是一个很长的章节标题" + str(i)} for i in range(1, 50)]}
    outline = build_document_outline(parsed, "markdown", max_chars=100)
    assert len(outline) <= 100
    assert outline.endswith("…")
    assert outline.startswith("文档章节：")


def test_extract_outline_injected_and_cache_key(monkeypatch):
    captured = {}

    def fake(system, user, schema, **kwargs):
        captured["user"] = user
        captured["operation_id"] = kwargs.get("operation_id", "")
        return RequirementExtractionResult(), True

    monkeypatch.setattr("app.requirement.extractor.call_structured", fake)
    chunk = Chunk(index=3, section="s", page=None, paragraph_start=None, paragraph_end=None, text="需求文本。")
    outline = "文档章节：A；B"
    extract_from_chunk(chunk, outline=outline)
    assert "文档全局大纲（仅用于理解上下文，不得作为需求或证据来源）" in captured["user"]
    assert outline in captured["user"]
    assert captured["operation_id"].endswith("_o" + chunk_fingerprint(outline))

    extract_from_chunk(chunk, outline="")
    assert "_o" not in captured["operation_id"]


def test_analyze_outline_toggle_invalidates_checkpoints(monkeypatch):
    """大纲口径切换（开/关）后，旧检查点整体失效并全量重抽（docs/plans/16 Q3 守卫）。"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import app.models  # noqa: F401
    from app.core.config import settings
    from app.core.db import Base
    from app.core.prompt import get_prompt_version
    from app.ingest.service import ingest_document
    from app.models import AiJob
    from app.requirement.extractor import ExtractedRequirement, RequirementExtractionResult
    from app.requirement.service import analyze_document

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = Session()
    document, _ = ingest_document(db, "prd.md", "# 模块A\n\n模块A的业务描述。")
    job = AiJob(type="requirement_analysis", status="running", params={"document_id": document.id}, prompt_version=get_prompt_version())
    db.add(job)
    db.commit()
    db.refresh(job)

    calls = {"n": 0, "outlines": []}

    def fake(chunk, **kwargs):
        calls["n"] += 1
        calls["outlines"].append(kwargs.get("outline", ""))
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(title="需求" + str(calls["n"]), description="描述。", reasoning_type="explicit")
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)

    monkeypatch.setattr(settings, "analysis_outline_enabled", True)
    analyze_document(db, document, job_id=job.id)
    first = calls["n"]
    assert first >= 1
    assert all(o for o in calls["outlines"])

    monkeypatch.setattr(settings, "analysis_outline_enabled", False)
    analyze_document(db, document, job_id=job.id)
    assert calls["n"] == first * 2
    assert calls["outlines"][-first:] == [""] * first

    monkeypatch.setattr(settings, "analysis_outline_enabled", True)
    analyze_document(db, document, job_id=job.id)
    assert calls["n"] == first * 3
