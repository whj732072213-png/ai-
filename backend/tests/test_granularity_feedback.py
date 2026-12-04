"""docs/plans/17 阶段四：拆分粒度人工反馈 + 生成产物 Prompt 版本追溯。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import BusinessRule, Clarification, Document, Requirement, ReviewRecord, TestPoint
from app.requirement import service as requirement_service
from app.testpoint import requirement_rules

PRD = "# 员工管理\n\n员工提交入职申请，主管审批通过后创建账号。\n\n金额超过 5000 元需总监审批。\n"


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def _seed(env):
    client, session_factory = env
    with session_factory() as db:
        document, _ = ingest_document(db, "prd.md", PRD)
        requirement = Requirement(
            project_id=document.project_id, document_id=document.id, module_name="模块", title="需求A",
            description="审批通过后创建账号，金额不超过 5000 元。", review_status="draft",
            reasoning_type="explicit", fingerprint="fp-g",
        )
        db.add(requirement)
        db.flush()
        rule = BusinessRule(
            requirement_id=requirement.id, name="审批通过后创建账号", description="审批通过后创建",
            rule_type="state", is_explicit=True, fingerprint="fp-g-rule",
        )
        db.add(rule)
        db.commit()
        return client, document.id, requirement.id


# ---------------------------------------------------------------- 粒度反馈端点

def test_granularity_feedback_too_coarse_persists(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    response = client.post(
        f"/api/requirements/{requirement_id}/granularity-feedback",
        json={"feedback": "too_coarse", "note": "一条需求混了多个业务点"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    with session_factory() as db:
        requirement = db.get(Requirement, requirement_id)
        assert (requirement.meta or {}).get("granularity_feedback") == "too_coarse"
        clarification = (
            db.query(Clarification)
            .filter(Clarification.requirement_id == requirement_id, Clarification.kind == "granularity")
            .first()
        )
        assert clarification is not None
        assert "拆得过粗" in clarification.question or "过粗" in clarification.question
        record = (
            db.query(ReviewRecord)
            .filter(ReviewRecord.target_type == "requirement", ReviewRecord.target_id == requirement_id, ReviewRecord.action == "granularity_feedback")
            .first()
        )
        assert record is not None, "粒度反馈必须写审计记录"


def test_granularity_feedback_idempotent(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    first = client.post(f"/api/requirements/{requirement_id}/granularity-feedback", json={"feedback": "too_coarse"})
    second = client.post(f"/api/requirements/{requirement_id}/granularity-feedback", json={"feedback": "too_coarse"})
    assert first.status_code == 200 and second.status_code == 200
    with session_factory() as db:
        count = (
            db.query(Clarification)
            .filter(Clarification.requirement_id == requirement_id, Clarification.kind == "granularity")
            .count()
        )
        assert count == 1


def test_granularity_feedback_invalid_value_rejected(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    response = client.post(f"/api/requirements/{requirement_id}/granularity-feedback", json={"feedback": "bogus"})
    assert response.status_code == 422


# ---------------------------------------------------------------- 反馈驱动重新分析粒度

def test_too_coarse_feedback_forces_fine_grained_extraction(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    client.post(f"/api/requirements/{requirement_id}/granularity-feedback", json={"feedback": "too_coarse"})

    captured = {"fine": []}
    from app.requirement.extractor import RequirementExtractionResult

    def fake_extract(chunk, *, fine_grained=False, **kwargs):
        captured["fine"].append(fine_grained)
        return RequirementExtractionResult(requirements=[])

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake_extract)
    with session_factory() as db:
        document = db.get(Document, document_id)
        requirement_service.analyze_document(db, document)
    assert captured["fine"], "存在「拆得太粗」反馈的文档重新分析必须走细粒度抽取"
    assert all(captured["fine"]), "细粒度抽取应覆盖全部块"


def test_too_fine_feedback_injected_into_testpoint_prompt(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    client.post(f"/api/requirements/{requirement_id}/granularity-feedback", json={"feedback": "too_fine"})

    captured = {"hint": ""}

    def fake_llm_points(requirement, rules, coverage_hint=""):
        captured["hint"] = coverage_hint
        return [], {"status": "ok", "error": ""}

    monkeypatch.setattr(requirement_rules, "_llm_points", fake_llm_points)
    with session_factory() as db:
        requirement = db.get(Requirement, requirement_id)
        rules = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement_id).all()
        requirement_rules.regenerate_for_requirement(db, requirement_id, use_llm=True)
    assert "拆得过细" in captured["hint"] or "精炼" in captured["hint"], "拆得太细的反馈必须注入测试点生成提示"


# ---------------------------------------------------------------- Prompt 版本追溯

def test_requirement_analysis_records_prompt_version(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult

    def fake_extract(chunk, **kwargs):
        return RequirementExtractionResult(
            requirements=[
                ExtractedRequirement(
                    module_name="模块",
                    title="新需求",
                    description="描述。",
                    reasoning_type="explicit",
                    confidence=0.9,
                    evidence=[ExtractedEvidence(quote=chunk.text[:8], section="")],
                )
            ]
        )

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake_extract)
    with session_factory() as db:
        document = db.get(Document, document_id)
        requirement_service.analyze_document(db, document)
    with session_factory() as db:
        requirement = (
            db.query(Requirement).filter(Requirement.document_id == document_id, Requirement.title == "新需求").first()
        )
        assert requirement is not None
        assert (requirement.meta or {}).get("prompt_version") == settings.prompt_version


def test_testpoint_prompt_version_backfilled(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    with session_factory() as db:
        requirement = db.get(Requirement, requirement_id)
        rules = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement_id).all()
        requirement_rules.regenerate_for_requirement(db, requirement_id, use_llm=False)
    with session_factory() as db:
        points = db.query(TestPoint).filter(TestPoint.requirement_id == requirement_id).all()
        assert points, "应生成模板测试点"
        assert all(point.prompt_version == settings.prompt_version for point in points), "测试点必须回填 Prompt 版本"