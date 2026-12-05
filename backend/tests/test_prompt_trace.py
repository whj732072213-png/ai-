"""生成产物 Prompt 版本追溯（需求链 meta 承载，测试点/用例各有列）。"""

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
from app.models import BusinessRule, Document, Requirement, TestPoint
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
