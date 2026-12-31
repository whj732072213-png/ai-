from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.functional import FunctionalCase, FunctionalCaseResult
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import BusinessRule, Requirement, TestCase, TestPoint
from app.requirement.extractor import ExtractedEvidence, ExtractedRequirement, RequirementExtractionResult

LONG_TEXT = "# 长块\n\n" + "模块的业务描述包含字段与规则。" * 120


def _make_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), Session()


def test_p0_end_to_end_analyze_fine_retry_and_case_coverage(monkeypatch):
    client, db = _make_client(monkeypatch)
    try:
        # 文档
        document, _ = ingest_document(db, "prd.md", LONG_TEXT)
        doc_id = document.id

        # 需求分析：第一轮粗（空），细化重抽返回 3 条细需求
        def fake_extract(chunk, *, fine_grained=False, **kwargs):
            if fine_grained:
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
            return RequirementExtractionResult(requirements=[])

        monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake_extract)
        response = client.post(f"/api/documents/{doc_id}/analyze", json={"wait": True})
        assert response.status_code == 200, response.text
        stats = response.json()["stats"]
        assert stats["fine_retried"] >= 1
        assert stats["requirements_inserted"] == 3
        assert db.query(Requirement).count() == 3

        # 测试点 + 规则
        requirement = db.query(Requirement).first()
        db.add(
            BusinessRule(
                requirement_id=requirement.id,
                name="规则A",
                description="规则描述",
                is_explicit=True,
                fingerprint="rule-e2e",
            )
        )
        point = TestPoint(
            requirement_id=requirement.id,
            title="测试点A",
            description="描述",
            source="requirement",
            category="positive",
            priority="P1",
            expected_behavior="行为",
            review_status="draft",
            fingerprint="pt-e2e",
        )
        db.add(point)
        db.commit()
        point_id = point.id

        # 功能用例生成：并发 + 覆盖检测（mock 覆盖完整）
        def fake_cases(*args, **kwargs):
            return (
                FunctionalCaseResult(
                    cases=[
                        FunctionalCase(
                            title="正常流程用例",
                            steps=["提交测试申请步骤", "检查处理结果"],
                            expected_result="提交后申请状态为待审批，并返回申请编号",
                            covered_rules=["规则A"],
                        )
                    ]
                ),
                False,
            )

        monkeypatch.setattr("app.casegen.functional.call_structured", fake_cases)
        response = client.post("/api/testpoints/generate-cases", json={"test_point_ids": [point_id], "wait": True})
        assert response.status_code == 200, response.text
        stats = response.json()["stats"]
        assert stats["inserted"] == 1
        assert stats["rules_covered"] == 1 and stats["rules_total"] == 1
        assert stats["uncovered_rules"] == []
        case = db.query(TestCase).first()
        assert case is not None
        assert case.status == "draft"
    finally:
        db.close()
        app.dependency_overrides.pop(get_db, None)
