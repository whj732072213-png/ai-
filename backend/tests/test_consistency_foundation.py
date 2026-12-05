"""v1.2 阶段 2a：Embedding 增量刷新 + Fact 确定性抽取（docs/plans/21 §9 T2-0/T2-1）。"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.consistency import embed as embed_support
from app.consistency import facts as fact_engine
from app.core.config import settings
from app.core.db import Base
from app.models import Fact, Requirement, RequirementEmbedding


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


# ---------------------------------------------------------------------------
# T2-0 Embedding
# ---------------------------------------------------------------------------


def test_refresh_embeddings_unavailable_without_model(monkeypatch):
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": ""})
    db = _session_factory()()
    req = _mk_requirement(db, 1)
    status = embed_support.refresh_embeddings(db, [req])
    assert status["status"] == "unavailable"
    assert "not configured" in status["error"]
    assert db.query(RequirementEmbedding).count() == 0
    db.close()


def test_refresh_embeddings_batches_metadata_and_incremental(monkeypatch):
    from app.core.config import settings as _settings

    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "emb-x"})
    calls = []

    def fake_embed(texts, model=None):
        calls.append(len(texts))
        return [[0.1 * (i + 1), 0.2, 0.3] for i in range(len(texts))]

    monkeypatch.setattr("app.core.llm_client.embed_texts", fake_embed)
    monkeypatch.setattr(_settings, "embedding_batch_size", 2)

    db = _session_factory()()
    reqs = [_mk_requirement(db, rid, description=f"描述{rid}") for rid in range(1, 6)]
    status = embed_support.refresh_embeddings(db, reqs)
    db.commit()
    assert status["status"] == "ok"
    assert status["embedded"] == 5
    assert status["dimension"] == 3
    assert len(calls) == 3  # 5 条 / 批量 2 = 3 次
    rows = db.query(RequirementEmbedding).all()
    assert len(rows) == 5
    assert all(row.model == "emb-x" and row.dimension == 3 and row.embedding_version == settings.embedding_version for row in rows)
    assert all(bool(row.vector) for row in rows)

    # 增量：内容未变 → 全部跳过（零调用、不重复计费）
    status2 = embed_support.refresh_embeddings(db, reqs)
    assert status2["embedded"] == 0
    assert status2["skipped"] == 5
    assert len(calls) == 3

    # force 重算
    status3 = embed_support.refresh_embeddings(db, reqs, force=True)
    assert status3["embedded"] == 5
    assert len(calls) == 6

    # 内容变化 → 只重算变化的
    reqs[0].description = "改过的描述"
    db.commit()
    status4 = embed_support.refresh_embeddings(db, reqs)
    assert status4["embedded"] == 1
    assert status4["skipped"] == 4
    db.close()


def test_refresh_embeddings_model_switch_recomputes(monkeypatch):
    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "emb-a"})
    monkeypatch.setattr("app.core.llm_client.embed_texts", lambda texts, model=None: [[0.5, 0.5] for _ in texts])
    db = _session_factory()()
    req = _mk_requirement(db, 1, description="内容")
    assert embed_support.refresh_embeddings(db, [req])["embedded"] == 1
    db.commit()

    monkeypatch.setattr("app.core.llm_client._resolve_config", lambda: {"embedding_model": "emb-b"})
    status = embed_support.refresh_embeddings(db, [req])
    assert status["embedded"] == 1  # 模型切换：旧向量不复用，必须重算
    rows = db.query(RequirementEmbedding).all()
    assert len(rows) == 1 and rows[0].model == "emb-b"
    db.close()


# ---------------------------------------------------------------------------
# T2-1 Fact 抽取
# ---------------------------------------------------------------------------


def test_facts_numeric_rounding_and_evidence(monkeypatch):
    from app.models import Evidence

    db = _session_factory()()
    requirement = _mk_requirement(
        db,
        1,
        title="大额提现",
        description="订单金额不超过5000元需主管审批，每日累计提现金额上限20000元；金额按四舍五入保留两位小数。",
        module="资金管理",
    )
    evidence = Evidence(
        project_id=1,
        document_id=1,
        target_type="requirement",
        target_id=requirement.id,
        quote="订单金额不超过5000元需主管审批",
    )
    db.add(evidence)
    db.commit()

    inserted = fact_engine.extract_facts(db, requirement)
    facts = db.query(Fact).filter(Fact.requirement_id == requirement.id).all()
    assert inserted >= 3
    thresholds = [f for f in facts if f.rule_type == "threshold"]
    assert any(f.value == "5000.0" and f.unit == "元" and f.operator for f in thresholds)
    assert any(f.value == "20000.0" and f.unit == "元" for f in thresholds)
    roundings = [f for f in facts if f.rule_type == "rounding"]
    assert any(f.value == "四舍五入" for f in roundings)
    # 证据关联：包含“5000元”的 quote 被关联到对应事实
    linked = [f for f in thresholds if f.value == "5000.0" and f.source_evidence_id == evidence.id]
    assert linked
    # 指纹稳定：重抽同内容 → 同指纹
    fact_engine.extract_facts(db, requirement)
    again = db.query(Fact).filter(Fact.requirement_id == requirement.id).all()
    assert {f.fingerprint for f in facts} == {f.fingerprint for f in again}
    db.close()


def test_facts_replace_keeps_count_stable_on_rerun():
    db = _session_factory()()
    requirement = _mk_requirement(db, 1, description="转账金额不超过1000元；按向下取整处理。")
    first = fact_engine.extract_facts(db, requirement)
    db.commit()
    second = fact_engine.extract_facts(db, requirement)
    db.commit()
    assert first == second
    assert db.query(Fact).filter(Fact.requirement_id == requirement.id).count() == first
    db.close()


def test_facts_no_context_no_crash():
    """无中文上下文的数值（field=None）不崩溃、事实仍落库（值+单位保留）。"""
    db = _session_factory()()
    requirement = _mk_requirement(db, 1, description="12345天")
    inserted = fact_engine.extract_facts(db, requirement)
    assert inserted >= 1
    facts = db.query(Fact).filter(Fact.requirement_id == requirement.id).all()
    assert any(f.value == "12345.0" and f.unit == "天" for f in facts)
    db.close()


def test_facts_extract_from_business_rules():
    """业务规则里的数值口径也进事实（rule_id 与业务实体=规则名落库）。"""
    from app.models import BusinessRule

    db = _session_factory()()
    requirement = _mk_requirement(db, 1, description="提现流程描述")
    rule = BusinessRule(
        project_id=1, requirement_id=requirement.id, name="提现限额",
        description="单笔提现金额不超过20000元，每日累计不超过50000元",
        is_explicit=True, fingerprint="fp-rule-1",
    )
    db.add(rule)
    db.commit()
    inserted = fact_engine.extract_facts(db, requirement, rules=[rule])
    facts = db.query(Fact).filter(Fact.requirement_id == requirement.id).all()
    assert inserted >= 2
    rule_facts = [f for f in facts if f.rule_id == rule.id]
    assert len(rule_facts) >= 2
    assert all(f.business_entity == "提现限额" for f in rule_facts)
    assert any(f.value == "20000.0" and f.unit == "元" for f in rule_facts)
    db.close()
