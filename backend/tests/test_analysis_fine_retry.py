import io

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.core.llm_client import LLMGenerationError
from app.ingest.service import ingest_document
from app.models import Requirement
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult
from app.requirement.service import analyze_document

LONG_TEXT = "# 长块\n\n" + "模块的业务描述包含字段与规则。" * 120


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _fine(chunk):
    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                title=f"业务点{i}",
                description="详细描述。" * 30,
                reasoning_type="explicit",
                confidence=0.9,
                evidence=[ExtractedEvidence(quote=chunk.text[:12], section="")],
            )
            for i in range(1, 4)
        ]
    )


def test_too_coarse_triggers_fine_retry_and_replaces(monkeypatch):
    calls = {"coarse": 0, "fine": 0}

    def fake(chunk, *, fine_grained=False, **kwargs):
        if fine_grained:
            calls["fine"] += 1
            return _fine(chunk)
        calls["coarse"] += 1
        return RequirementExtractionResult(requirements=[])

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", LONG_TEXT)
    stats = analyze_document(db, document)
    assert calls["coarse"] >= 1
    assert calls["fine"] >= 1
    assert stats["fine_retried"] >= 1
    assert db.query(Requirement).count() == 3
    coarse_warnings = [w for w in stats["quality_warnings"] if w["kind"] == "too_coarse"]
    assert coarse_warnings == []


def test_fine_retry_failure_keeps_original(monkeypatch):
    def fake(chunk, *, fine_grained=False, **kwargs):
        if fine_grained:
            raise LLMGenerationError("fine failed")
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    title="原需求",
                    description="短",
                    reasoning_type="explicit",
                    confidence=0.9,
                    evidence=[ExtractedEvidence(quote=chunk.text[:10], section="")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", LONG_TEXT)
    stats = analyze_document(db, document)
    assert stats["fine_retried"] == 0
    assert db.query(Requirement).count() == 1
    coarse_warnings = [w for w in stats["quality_warnings"] if w["kind"] == "too_coarse"]
    assert len(coarse_warnings) >= 1
    assert any("细化重抽失败" in item for item in stats["errors"])


def test_non_coarse_chunk_no_fine_retry(monkeypatch):
    fine_calls = []

    def fake(chunk, *, fine_grained=False, **kwargs):
        if fine_grained:
            fine_calls.append(chunk.index)
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    title="需求",
                    description="详细描述。" * 30,
                    reasoning_type="explicit",
                    confidence=0.9,
                    evidence=[ExtractedEvidence(quote=chunk.text[:10], section="")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", "短文档内容。")
    stats = analyze_document(db, document)
    assert fine_calls == []
    assert stats["fine_retried"] == 0


def test_long_chunk_many_short_requirements_not_coarse(monkeypatch):
    # 「逐条拆细」语义：长块拆出多条但每条描述短，不应判 too_coarse（不再依赖首条描述长度）
    def fake(chunk, *, fine_grained=False, **kwargs):
        assert not fine_grained, "不应触发细化重抽"
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    title=f"业务点{i}",
                    description="短描述",
                    reasoning_type="explicit",
                    confidence=0.9,
                    evidence=[ExtractedEvidence(quote=chunk.text[:10], section="")],
                )
                for i in range(1, 6)
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    document, _ = ingest_document(db, "prd.md", LONG_TEXT)
    stats = analyze_document(db, document)
    assert stats["fine_retried"] == 0
    assert not any(w["kind"] == "too_coarse" for w in stats["quality_warnings"])


def test_table_chunk_fine_retry_extracts_field_rules(monkeypatch):
    from docx import Document as DocxDocument

    def fake(chunk, *, fine_grained=False, **kwargs):
        if fine_grained:
            return RequirementExtractionResult(
                requirements=[
                    ExtractedRequirement(
                        title="字段规则",
                        description="表格字段规则描述内容。" * 20,
                        reasoning_type="explicit",
                        confidence=0.9,
                        evidence=[ExtractedEvidence(quote="字段", section="")],
                    )
                ]
            )
        return RequirementExtractionResult(requirements=[])

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    db = _session()
    doc = DocxDocument()
    table = doc.add_table(rows=0, cols=2)
    for i in range(40):
        row = table.add_row()
        row.cells[0].text = f"字段{i}"
        row.cells[1].text = f"说明内容{i}" * 20
    buffer = io.BytesIO()
    doc.save(buffer)
    document, _ = ingest_document(db, "x.docx", buffer.getvalue())
    stats = analyze_document(db, document)
    assert stats["fine_retried"] >= 1
    assert db.query(Requirement).count() >= 1
