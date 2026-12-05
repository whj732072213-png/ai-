"""单条需求按需细拆（resplit）：替代原「拆解粒度反馈 → 文档级重新分析」路径。

覆盖：预览不落库、提交落库+下游失效+审计、锁定保护、无证据拒绝、
不可再拆、LLM 降级、指纹冲突过滤、幂等替换历史子需求、异步 job 接线。
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.ingest.service import ingest_document
from app.main import app
from app.models import BusinessRule, Document, DocumentVersion, Evidence, Requirement, ReviewRecord, TestCase, TestPoint
from app.requirement import service as requirement_service
from app.requirement.extractor import (
    ExtractedEvidence,
    ExtractedRequirement,
    ExtractedRule,
    RequirementExtractionResult,
)

PRD = "# 员工管理\n\n员工提交入职申请，主管审批通过后创建账号。\n\n金额超过 5000 元需总监审批。\n"

QUOTE_1 = "员工提交入职申请"
QUOTE_2 = "主管审批通过后创建账号"
QUOTE_3 = "金额超过 5000 元需总监审批"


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


def _seed(env, *, with_evidence: bool = True, locked: bool = False, with_downstream: bool = False):
    client, session_factory = env
    with session_factory() as db:
        document, _ = ingest_document(db, "prd.md", PRD)
        version = (
            db.query(DocumentVersion).filter(DocumentVersion.document_id == document.id).order_by(DocumentVersion.id.desc()).first()
        )
        requirement = Requirement(
            project_id=document.project_id,
            document_id=document.id,
            document_version_id=version.id,
            module_name="模块",
            title="员工入职审批",
            description="员工提交入职申请，主管审批通过后创建账号。",
            review_status="draft",
            reasoning_type="explicit",
            fingerprint="fp-resplit-src",
            locked=locked,
        )
        db.add(requirement)
        db.flush()
        if with_evidence:
            for quote in (QUOTE_1, QUOTE_2):
                db.add(
                    Evidence(
                        project_id=document.project_id,
                        document_id=document.id,
                        document_version_id=version.id,
                        target_type="requirement",
                        target_id=requirement.id,
                        section="员工管理",
                        quote=quote,
                    )
                )
        db.add(
            BusinessRule(
                requirement_id=requirement.id, name="主管审批通过后创建账号", description="审批通过后创建",
                rule_type="state", is_explicit=True, fingerprint="fp-resplit-rule",
            )
        )
        if with_downstream:
            point = TestPoint(requirement_id=requirement.id, title="测试点", category="positive")
            db.add(point)
            db.flush()
            db.add(TestCase(test_point_id=point.id, name="用例"))
        db.commit()
        return client, document.id, requirement.id


def _candidates(*titles):
    items = []
    quotes = [QUOTE_1, QUOTE_2, QUOTE_3]
    for index, title in enumerate(titles):
        quote = quotes[index % len(quotes)]
        items.append(
            ExtractedRequirement(
                module_name="模块",
                title=title,
                description=f"{title} 的描述。",
                reasoning_type="explicit",
                confidence=0.9,
                evidence=[ExtractedEvidence(quote=quote, section="员工管理")],
                rules=[
                    ExtractedRule(
                        name=f"{title}规则", description="规则描述", rule_type="business",
                        is_explicit=True, reasoning_type="explicit",
                        evidence=[ExtractedEvidence(quote=quote)],
                    )
                ],
            )
        )
    return RequirementExtractionResult(requirements=items)


# ---------------------------------------------------------------- 预览

def test_resplit_preview_returns_candidates_without_persisting(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates("子需求A", "子需求B"), None))
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["dry_run"] is True
    assert len(body["candidates"]) == 2
    assert body["downstream"]["rules"] == 1
    assert body["source"]["chunk_index"] is not None
    with session_factory() as db:
        assert db.query(Requirement).count() == 1, "预览不得落库"
        assert db.get(Requirement, requirement_id).stale is False


# ---------------------------------------------------------------- 提交

def test_resplit_commit_creates_children_and_stales_downstream(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env, with_downstream=True)

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates("子需求A", "子需求B"), None))
    response = client.post(
        f"/api/requirements/{requirement_id}/resplit?wait=true", json={"dry_run": False, "note": "人工确认太粗"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["dry_run"] is False
    assert len(body["created"]) == 2
    assert body["staled"]["rules"] == 1 and body["staled"]["testpoints"] == 1 and body["staled"]["cases"] == 1

    with session_factory() as db:
        source = db.get(Requirement, requirement_id)
        assert source.stale is True
        assert (source.meta or {}).get("split_into") == body["created"]
        children = db.query(Requirement).filter(Requirement.meta.isnot(None)).all()
        children = [row for row in children if (row.meta or {}).get("split_from") == requirement_id]
        assert len(children) == 2
        for child in children:
            assert child.review_status == "needs_review", "拆分产物必须待复核"
            quotes = [
                ev.quote
                for ev in db.query(Evidence).filter(Evidence.target_type == "requirement", Evidence.target_id == child.id).all()
            ]
            assert quotes, "子需求必须落证据引文"
        rule = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement_id).first()
        assert rule.stale is True
        point = db.query(TestPoint).filter(TestPoint.requirement_id == requirement_id).first()
        assert point.stale is True
        case = db.query(TestCase).filter(TestCase.test_point_id == point.id).first()
        assert case.stale is True
        record = (
            db.query(ReviewRecord)
            .filter(ReviewRecord.target_type == "requirement", ReviewRecord.target_id == requirement_id, ReviewRecord.action == "resplit")
            .first()
        )
        assert record is not None, "拆分必须写审计记录"


# ---------------------------------------------------------------- 保护与拒绝

def test_resplit_refuses_locked_requirement(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env, locked=True)
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False and "受保护" in body["error"]


def test_resplit_refuses_without_evidence(env):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env, with_evidence=False)
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False and "证据" in body["error"]


def test_resplit_no_split_returns_message(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (RequirementExtractionResult(requirements=[]), None))
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False and "已足够细" in body["error"]


def test_resplit_llm_unavailable_degrades(env, monkeypatch):
    from app.core.llm_client import LLMUnavailableError

    client, session_factory = env
    client, document_id, requirement_id = _seed(env)

    def fail(*args, **kwargs):
        raise LLMUnavailableError("no key")

    monkeypatch.setattr(requirement_service, "call_structured", fail)
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False and body.get("degraded") is True


# ---------------------------------------------------------------- 过滤与幂等

def test_resplit_filters_candidates_conflicting_with_existing(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    with session_factory() as db:
        document = db.get(Document, document_id)
        db.add(
            Requirement(
                project_id=document.project_id, document_id=document.id, module_name="模块",
                title="子需求A", description="已存在", fingerprint=requirement_service._requirement_fp(document.id, "模块", "子需求A"),
            )
        )
        db.commit()
    monkeypatch.setattr(
        requirement_service, "call_structured", lambda *a, **k: (_candidates("子需求A", "子需求B", "子需求C"), None)
    )
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": True})
    body = response.json()
    assert body["ok"] is True
    assert [item["title"] for item in body["candidates"]] == ["子需求B", "子需求C"], "与存量需求指纹冲突的候选必须被过滤"


def test_resplit_rerun_replaces_previous_children(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates("子需求A", "子需求B"), None))
    first = client.post(f"/api/requirements/{requirement_id}/resplit?wait=true", json={"dry_run": False})
    assert first.json()["ok"] is True

    monkeypatch.setattr(requirement_service, "call_structured", lambda *a, **k: (_candidates("子需求C", "子需求D"), None))
    second = client.post(f"/api/requirements/{requirement_id}/resplit?wait=true", json={"dry_run": False})
    body = second.json()
    assert body["ok"] is True and body["replaced_children"] == 2

    with session_factory() as db:
        rows = db.query(Requirement).filter(Requirement.meta.isnot(None)).all()
        children = [row for row in rows if (row.meta or {}).get("split_from") == requirement_id]
        alive = [row for row in children if row.deleted_at is None]
        removed = [row for row in children if row.deleted_at is not None]
        assert len(alive) == 2 and {row.title for row in alive} == {"子需求C", "子需求D"}
        assert len(removed) == 2, "上一轮子需求必须软删"


# ---------------------------------------------------------------- 异步接线

def test_resplit_commit_defaults_to_async_job(env, monkeypatch):
    client, session_factory = env
    client, document_id, requirement_id = _seed(env)
    monkeypatch.setattr(requirement_service, "run_resplit_job", lambda *a, **k: None)
    response = client.post(f"/api/requirements/{requirement_id}/resplit", json={"dry_run": False})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["job_id"], "默认异步必须返回 job_id"
    with session_factory() as db:
        from app.models import AiJob

        job = db.get(AiJob, body["job_id"])
        assert job is not None and job.type == "requirement_resplit"
