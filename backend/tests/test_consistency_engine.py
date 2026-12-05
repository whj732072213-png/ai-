"""v1.2 阶段 2b：候选召回 / LLM 精审 / 归并 / 一致性分析端点与覆盖口径（docs/plans/21 §9 T2-2~T2-5）。"""
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.consistency import candidates as candidate_engine
from app.consistency import facts as fact_engine
from app.consistency import judge as judge_engine
from app.consistency import merge as merge_engine
from app.consistency import service as consistency_service
from app.core import jobs as job_governance
from app.core.config import settings
from app.core.db import Base, get_db
from app.main import app
from app.models import AiJob, Clarification, Document, IssueCandidate, Requirement, RequirementEmbedding


def _session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def _mk_requirement(db, rid, document_id=1, title="需求", description="", module="模块"):
    requirement = Requirement(
        id=rid,
        project_id=1,
        document_id=document_id,
        module_name=module,
        title=title,
        description=description,
        review_status="draft",
        reasoning_type="explicit",
        fingerprint=f"fp-{rid}",
    )
    db.add(requirement)
    db.commit()
    return requirement


def _mk_document(db, doc_id=1, name="prd.md"):
    document = Document(id=doc_id, name=name, fmt="markdown", doc_type="markdown", content_hash=f"h{doc_id}", raw="x", project_id=1)
    db.add(document)
    db.commit()
    return document


# ---------------------------------------------------------------------------
# T2-2 候选召回
# ---------------------------------------------------------------------------


def test_rule_and_term_recall_dedupe_and_order():
    db = _session_factory()()
    _mk_document(db)
    r1 = _mk_requirement(db, 1, description="订单金额不超过5000元需主管审批")
    r2 = _mk_requirement(db, 2, description="订单金额不超过50000元需总监审批")
    r3 = _mk_requirement(db, 3, description="订单金额上限8000元")
    for rid in (1, 2, 3):
        requirement = db.get(Requirement, rid)
        fact_engine.extract_facts(db, requirement)
    db.commit()

    stats = candidate_engine.recall_candidates(db, 1, [r1, r2, r3], {"status": "unavailable", "model": ""})
    db.commit()
    rows = db.query(IssueCandidate).all()
    types = {row.candidate_type for row in rows}
    assert "fact_conflict" in types
    assert stats["total_candidates"] >= 1
    assert stats["requirements_in_candidates"] >= 2
    # A<B 规范排序
    for row in rows:
        assert row.requirement_a_id < row.requirement_b_id
    # 同一对不重复（跨路径去重 + 唯一约束）
    keys = [(r.requirement_a_id, r.requirement_b_id, r.candidate_type) for r in rows]
    assert len(keys) == len(set(keys))
    db.close()


def test_semantic_recall_respects_threshold_and_topk(monkeypatch):
    from app.core.config import settings as _settings

    db = _session_factory()()
    _mk_document(db)
    reqs = [_mk_requirement(db, rid, description=f"语义描述{rid}") for rid in range(1, 7)]
    for rid, vector in {
        1: [1.0, 0.0, 0.0],
        2: [0.99, 0.0, 0.0],
        3: [0.5, 0.5, 0.0],
        4: [0.98, 0.0, 0.0],
        5: [0.97, 0.0, 0.0],
        6: [0.0, 0.0, 1.0],
    }.items():
        db.add(
            RequirementEmbedding(
                requirement_id=rid, model="emb", text_hash=f"t{rid}", vector=vector,
                dimension=3, embedding_version=settings.embedding_version,
            )
        )
    db.commit()
    monkeypatch.setattr(_settings, "candidate_top_k", 2)

    stats = candidate_engine.recall_candidates(db, 1, reqs, {"status": "ok", "model": "emb"})
    db.commit()
    semantic = db.query(IssueCandidate).filter(IssueCandidate.candidate_type == "semantic").all()
    assert semantic, "高相似度需求对应产生语义候选"
    assert stats["semantic_pairs"] == len(semantic)
    # top_k 截断：与需求 1 相似的需求 2/4/5 均 ≥0.85，但 1 只保留 top 2 个伙伴
    partners_of_1 = {c.requirement_b_id for c in semantic if c.requirement_a_id == 1}
    assert len(partners_of_1) <= 2
    # 语义阈值过滤：req3 (cos≈0.707)、req6 (0) 不产生候选
    involved = {r.requirement_a_id for r in semantic} | {r.requirement_b_id for r in semantic}
    assert 3 not in involved and 6 not in involved
    db.close()


# ---------------------------------------------------------------------------
# T2-3 LLM 精审
# ---------------------------------------------------------------------------


def _seed_candidates(db, pairs):
    for a, b in pairs:
        db.add(
            IssueCandidate(
                document_id=1, requirement_a_id=min(a, b), requirement_b_id=max(a, b),
                candidate_type="fact_conflict", candidate_fingerprint=f"fp-{a}-{b}",
                status="pending", score=1.0,
            )
        )
    db.commit()


def test_judge_validates_refs_and_accepts_all_results(monkeypatch):
    from app.consistency.judge import JudgeBatchResult, JudgeJudgment

    db = _session_factory()()
    _mk_document(db)
    _mk_requirement(db, 1, description="阈值5000元")
    _mk_requirement(db, 2, description="阈值50000元")
    _mk_requirement(db, 3, description="无关")
    _mk_requirement(db, 4, description="无关2")
    _seed_candidates(db, [(1, 2), (3, 4)])
    db.commit()

    def fake_call(system, user, schema, **kwargs):
        return JudgeBatchResult(
            judgments=[
                JudgeJudgment(key="1-2", result="issue", kind="inconsistency", requirement_ids=[1, 2], confidence=0.9, short_reason="阈值不一致"),
                JudgeJudgment(key="3-4", result="not_issue", kind="inconsistency", requirement_ids=[3, 4], confidence=0.8, short_reason="适用条件不同"),
                JudgeJudgment(key="3-4", result="issue", kind="ambiguity", requirement_ids=[3, 999], confidence=0.9, short_reason="非法引用"),
            ]
        ), False

    monkeypatch.setattr("app.consistency.judge.call_structured", fake_call)
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"model": "m"})
    stats = judge_engine.judge_candidates(db, 1)
    db.commit()
    assert stats["judged"] == 2
    assert stats["issues"] == 1
    assert stats["not_issues"] == 1
    assert stats["invalid"] == 1  # requirement_ids 引用不存在的 999 → 丢弃
    row = db.query(IssueCandidate).filter(IssueCandidate.requirement_a_id == 3, IssueCandidate.requirement_b_id == 4).first()
    assert row.judge_result["result"] == "not_issue"
    db.close()


def test_judge_candidate_budget_keeps_pending(monkeypatch):
    from app.consistency.judge import JudgeBatchResult
    from app.core.config import settings as _settings

    db = _session_factory()()
    _mk_document(db)
    for rid in range(1, 7):
        _mk_requirement(db, rid, description=f"阈值{rid}")
    _seed_candidates(db, [(1, 2), (2, 3), (3, 4), (4, 5), (5, 6)])
    db.commit()
    from app.consistency.judge import JudgeJudgment

    def fake_call(system, user, schema, **kwargs):
        # 只给预算内第一个候选结论，第二个无结论 → 仍为 pending
        return JudgeBatchResult(judgments=[JudgeJudgment(key="1-2", result="not_issue", kind="inconsistency", requirement_ids=[1, 2], confidence=0.8, short_reason="口径不同")]), False

    monkeypatch.setattr(_settings, "consistency_max_candidates", 2)
    monkeypatch.setattr("app.consistency.judge.call_structured", fake_call)
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"model": "m"})
    stats = judge_engine.judge_candidates(db, 1)
    db.commit()
    assert stats["candidates_total"] == 5
    assert stats["judged"] == 1  # 预算内 2 个中 1 个有结论
    assert stats["pending"] == 4  # 预算外 3 个 + 无结论 1 个，全部待处理不丢弃
    pending = db.query(IssueCandidate).filter(IssueCandidate.status == "pending").count()
    assert pending == 4
    db.close()


def test_merge_persists_and_is_idempotent(monkeypatch):
    db = _session_factory()()
    _mk_document(db)
    r1 = _mk_requirement(db, 1, description="阈值5000元")
    r2 = _mk_requirement(db, 2, description="阈值50000元")
    _seed_candidates(db, [(1, 2)])
    db.query(IssueCandidate).update(
        {
            "status": "judged",
            "judge_result": {
                "key": "1-2", "result": "issue", "kind": "inconsistency", "requirement_ids": [1, 2],
                "evidence_ids": [], "severity": "high", "confidence": 0.9,
                "short_reason": "同一字段出现两个不同阈值", "suggested_question": "以哪个阈值为准？",
            },
        },
        synchronize_session=False,
    )
    db.commit()
    first = merge_engine.merge_and_persist(db, 1, [r1, r2])
    assert first["issues_found"] == 1
    assert first["clarifications_inserted"] == 2  # 逐需求两行
    second = merge_engine.merge_and_persist(db, 1, [r1, r2])
    assert second["clarifications_inserted"] == 0  # 幂等
    assert db.query(Clarification).count() == 2
    db.close()


# ---------------------------------------------------------------------------
# T2-5 端点 / 全流程 / 覆盖口径（无 400 上限）
# ---------------------------------------------------------------------------


def _client(session_factory) -> TestClient:
    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


def test_consistency_endpoint_async_and_wait(monkeypatch):
    from app.consistency.judge import JudgeBatchResult

    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    _mk_requirement(db, 1, document_id=document.id, description="订单金额不超过5000元")
    _mk_requirement(db, 2, document_id=document.id, description="订单金额不超过50000元")
    db.close()

    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "", "model": "m"})
    monkeypatch.setattr("app.consistency.judge.call_structured", lambda *a, **k: (JudgeBatchResult(judgments=[]), False))
    started = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.type, args))

    monkeypatch.setattr("app.core.jobs.start_background_thread", fake_start)
    client = _client(session_factory)
    try:
        resp = client.post(f"/api/documents/{document.id}/consistency-review")
        assert resp.status_code == 200
        body = resp.json()
        assert body["type"] == "consistency_review"
        assert isinstance(body["job_id"], int)
        assert started and started[0][0] == "consistency_review"

        # 同步路径（mock 精审为空判定 → 确定性规则仍产出澄清）
        sync = client.post(f"/api/documents/{document.id}/consistency-review", params={"wait": "true"})
        assert sync.status_code == 200
        data = sync.json()
        assert data["coverage"]["total_requirements"] == 2
        assert data["deterministic"] >= 1  # 5000 vs 50000 阈值冲突
    finally:
        app.dependency_overrides.clear()


def test_consistency_covers_all_requirements_no_400_cap(monkeypatch):
    """阶段 2 准出：全部需求进入候选发现流程（废除只审前 400 条的隐式上限）。"""
    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    # 400 条独字段需求（互不成对）+ 10 条共享字段需求（10 个不同值 → 45 对候选）
    for rid in range(1, 401):
        _mk_requirement(db, rid, document_id=document.id, description=f"字段{rid}数值为{rid}天")
    for rid in range(401, 411):
        _mk_requirement(db, rid, document_id=document.id, description=f"公共阈值为{rid}天")
    db.close()

    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "", "model": "m"})
    monkeypatch.setattr("app.consistency.judge.call_structured", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("should not be called")))

    db = session_factory()
    document = db.get(Document, document.id)
    result = consistency_service.run_consistency(db, document, use_llm=False)
    assert result["coverage"]["total_requirements"] == 410  # >400：全部进入流程
    assert result["facts"]["processed"] == 410
    assert result["coverage"]["candidates_total"] == 45  # C(10,2)
    assert result["coverage"]["judged"] == 0 and result["coverage"]["pending"] == 45
    db.close()


def test_consistency_job_cancel_and_heartbeat(monkeypatch):
    from app.consistency.judge import JudgeBatchResult

    session_factory = _session_factory()
    db = session_factory()
    document = _mk_document(db)
    _mk_requirement(db, 1, document_id=document.id, description="待确认口径")
    job = job_governance.create_job(
        db, job_type="consistency_review", params={"document_id": document.id},
        resource_type="document", resource_id=document.id, input_fingerprint="fp-c",
    )[0]
    job.cancel_requested_at = datetime.utcnow()
    db.commit()
    job_id, document_id = job.id, document.id
    db.close()

    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "", "model": "m"})
    monkeypatch.setattr("app.consistency.judge.call_structured", lambda *a, **k: (JudgeBatchResult(judgments=[]), False))
    consistency_service.run_consistency_job(job_id, document_id)

    db = session_factory()
    finished = db.get(AiJob, job_id)
    assert finished.status == "cancelled"
    db.close()
