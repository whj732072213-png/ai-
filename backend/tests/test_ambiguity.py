from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import Clarification, Document, Requirement
from app.requirement import ambiguity


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _req(rid, title, description=""):
    return SimpleNamespace(id=rid, title=title, description=description)


def test_numeric_threshold_conflict_detected():
    reqs = [
        _req(1, "大额审核", "订单金额超过5000元需主管审批"),
        _req(2, "大额审核边界", "订单金额超过50000元需总监审批"),
    ]
    findings = ambiguity.detect_numeric_conflicts(reqs)
    kinds = {item["kind"] for item in findings}
    assert "inconsistency" in kinds
    inconsistent = [item for item in findings if item["kind"] == "inconsistency"][0]
    assert set(inconsistent["requirement_ids"]) == {1, 2}


def test_numeric_conflict_same_value_no_finding():
    reqs = [
        _req(1, "大额审核", "订单金额超过5000元需主管审批"),
        _req(2, "大额审核重复", "订单金额超过5000元需主管审批"),
    ]
    assert ambiguity.detect_numeric_conflicts(reqs) == []


def test_rounding_conflict_detected():
    reqs = [
        _req(1, "实发金额", "实发工资四舍五入到分"),
        _req(2, "实发金额口径", "实发工资向下取整到分"),
    ]
    findings = ambiguity.detect_rounding_conflicts(reqs)
    assert len(findings) == 1
    assert findings[0]["kind"] == "ambiguity"


def test_unresolved_markers_detected():
    reqs = [
        _req(1, "审批时效", "审批时效另行规定"),
    ]
    findings = ambiguity.detect_unresolved_markers(reqs)
    assert len(findings) == 1
    assert findings[0]["kind"] == "incomplete"
    assert findings[0]["requirement_ids"] == [1]


def test_unresolved_markers_no_false_positive():
    reqs = [
        _req(1, "正常审批", "审批通过后创建账号"),
    ]
    assert ambiguity.detect_unresolved_markers(reqs) == []


def _mk_document(db):
    document = Document(name="prd.md", fmt="markdown", doc_type="markdown", content_hash="hash-1", raw="内容", project_id=1)
    db.add(document)
    db.flush()
    return document


def _mk_requirement(db, document, title, description):
    requirement = Requirement(
        project_id=1,
        document_id=document.id,
        module_name="模块",
        title=title,
        description=description,
        review_status="draft",
        reasoning_type="explicit",
        fingerprint=f"fp-{title}",
    )
    db.add(requirement)
    db.flush()
    return requirement


def test_detect_document_ambiguities_persists_clarification():
    db = _session()
    document = _mk_document(db)
    r1 = _mk_requirement(db, document, "大额审核", "订单金额超过5000元需主管审批")
    r2 = _mk_requirement(db, document, "大额审核边界", "订单金额超过50000元需总监审批")
    db.commit()

    stats = ambiguity.detect_document_ambiguities(db, document, [r1, r2])
    db.commit()
    assert stats["deterministic"] >= 1
    assert stats["inserted"] >= 1

    clarifications = db.query(Clarification).all()
    kinds = {item.kind for item in clarifications}
    assert "inconsistency" in kinds


def test_detect_document_ambiguities_idempotent():
    db = _session()
    document = _mk_document(db)
    r1 = _mk_requirement(db, document, "大额审核", "订单金额超过5000元需主管审批")
    r2 = _mk_requirement(db, document, "大额审核边界", "订单金额超过50000元需总监审批")
    db.commit()

    first = ambiguity.detect_document_ambiguities(db, document, [r1, r2])
    db.commit()
    second = ambiguity.detect_document_ambiguities(db, document, [r1, r2])
    db.commit()
    assert second["inserted"] == 0
    assert db.query(Clarification).filter(Clarification.kind == "inconsistency").count() == first["inserted"]


def test_review_document_ambiguities_with_llm(monkeypatch):
    from app.requirement.ambiguity import DocumentAmbiguityFinding, DocumentAmbiguityResult

    db = _session()
    document = _mk_document(db)
    r1 = _mk_requirement(db, document, "审批流", "审批通过后进入下一环节")
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        result = DocumentAmbiguityResult(
            findings=[
                DocumentAmbiguityFinding(
                    kind="ambiguity",
                    requirement_ids=[r1.id],
                    question="审批通过后是否自动流转存在歧义",
                    reason="缺少触发条件",
                    severity="medium",
                )
            ]
        )
        return result, False

    monkeypatch.setattr("app.requirement.ambiguity.call_structured", fake_call)
    result = ambiguity.review_document_ambiguities(db, document)
    assert result["ok"] is True
    assert result["degraded"] is False
    assert result["llm"]["status"] == "ok"
    assert result["inserted"] >= 1
    assert any(item["kind"] == "ambiguity" for item in result["findings"])


def test_review_document_ambiguities_degraded_without_llm(monkeypatch):
    from app.core.llm_client import LLMUnavailableError

    db = _session()
    document = _mk_document(db)
    r1 = _mk_requirement(db, document, "审批流", "审批通过后进入下一环节")
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        raise LLMUnavailableError("no key")

    monkeypatch.setattr("app.requirement.ambiguity.call_structured", fake_call)
    result = ambiguity.review_document_ambiguities(db, document)
    assert result["degraded"] is True
    assert result["llm"]["status"] == "unavailable"
