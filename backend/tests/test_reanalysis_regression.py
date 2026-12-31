"""用合成的登记回执验证跨版本分析与下游资产保护。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app import models as m
from app.core.db import Base
from app.core.conflict import obj_has_unresolved
from app.requirement import extractor, service
from app.ingest.service import ingest_document

FIRST = "登记成功时立即发送回执"
SECOND = "用户可以查询历史记录"
LATER = "登记成功后可异步处理，五分钟内发送回执"


def payload(name, text):
    return dict(
        module_name="合成登记",
        title=name,
        description=text,
        confidence=1,
        reasoning_type="explicit",
        evidence=[dict(quote=text)],
        rules=[
            dict(
                name=name + "的业务规则",
                description=text,
                rule_type="business",
                reasoning_type="explicit",
                is_explicit=True,
                needs_confirmation=False,
                evidence=[dict(quote=text)],
            )
        ],
    )


@pytest.fixture
def trial(monkeypatch):
    db_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(db_engine)
    db = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)()

    def analyze(text=FIRST, mode="normal", retry=None):
        raw = (
            text
            + "。"
            + SECOND
            + "。"
            + ("版本二。" if mode in ("weak", "drop", "absent", "paraphrase", "invalid_rule") else "")
        )
        doc, _ = ingest_document(db, "合成登记.txt", raw)
        a, b = payload("回执发送", text), payload("历史查询", SECOND)
        if mode == "paraphrase":
            a["description"] = "回执随登记成功即时送达"
            a["rules"][0]["description"] = a["description"]
        if mode == "invalid_rule":
            a["rules"][0]["evidence"] = [dict(quote="凭空编造的引文")]
        if mode == "notes":
            a["clarifications"] = ["回执延迟时怎么处理？", "回执延迟时怎么处理？"]
        if mode == "weak":
            a.update(reasoning_type="inferred", evidence=[dict(quote="错误引文")])
        if mode == "drop":
            a["rules"] = []
        rows = [b] if mode == "absent" else [a, b]

        def local(system, user, schema, **kwargs):
            assert schema.__name__ == "RequirementExtractionResult"
            return schema.model_validate(dict(requirements=rows)), False

        monkeypatch.setattr(extractor, "call_structured", local)
        result = service.analyze_document(db, doc, use_cache=False, retry_chunk_indexes=retry)
        assert result["chunks_succeeded"] == 1 and not result["errors"]
        db.expire_all()
        return result

    try:
        analyze()
        r = db.query(m.Requirement).filter_by(title="回执发送").one()
        rule = db.query(m.BusinessRule).filter_by(requirement_id=r.id).one()
        t = m.TestPoint(
            requirement_id=r.id,
            title="回查登记状态",
            expected_behavior=FIRST,
            source="llm",
            review_status="draft",
            rule_refs=[],
        )
        db.add(t)
        db.flush()
        case = m.TestCase(
            test_point_id=t.id,
            requirement_id=r.id,
            case_type="functional",
            name="回执时效",
            expected_result=FIRST,
            status="needs_review",
            rule_refs=[dict(rule_id=rule.id, name=rule.name, explicit=True)],
        )
        db.add(case)
        db.commit()
        yield db, analyze, r, rule, t, case
    finally:
        db.close()
        db_engine.dispose()


def test_same_protected_requirement_is_not_absent(trial):
    db, analyze, r, rule, t, c = trial
    r.locked, r.review_status = True, "approved"
    db.commit()
    stats = analyze()
    assert stats["skipped_protected"] == 1 and r.description == FIRST
    assert not obj_has_unresolved(r), "模型照原样返回已审核需求，不能把它当成缺席"


def test_really_absent_protected_requirement_keeps_conflict(trial):
    db, analyze, r, rule, t, c = trial
    r.locked, r.review_status = True, "approved"
    db.commit()
    analyze(mode="absent")
    assert not r.stale and obj_has_unresolved(r)


def test_evidence_downgrade_preserves_rules(trial):
    db, analyze, r, rule, t, c = trial
    stats = analyze(mode="weak")
    assert stats["requirements_skipped_degraded"] == 1 and r.description == FIRST
    assert not rule.stale, "保留有依据的旧需求时，不能仅因证据降级清除其有效规则"


def test_direct_rule_reference_counts_for_invalidation(trial):
    db, analyze, r, rule, t, c = trial
    analyze(mode="drop")
    assert rule.stale and not t.rule_refs and c.rule_refs[0]["rule_id"] == rule.id
    assert c.stale or obj_has_unresolved(c), "用例直接引用已失效规则，不能只沿着点的关联查找"


def test_changed_timing_requires_review_marker(trial):
    db, analyze, r, rule, t, c = trial
    analyze(text=LATER)
    assert r.description == LATER and rule.description == LATER
    assert c.stale or obj_has_unresolved(c) or c.expected_result != FIRST, "同名规则改变时必须让旧断言可被识别"


def test_unchanged_draft_avoids_false_markers(trial):
    db, analyze, r, rule, t, c = trial
    analyze()
    assert all(not x.stale and not obj_has_unresolved(x) for x in (r, t, c))
    assert not rule.stale


def test_protected_change_blocks_linked_execution_until_review(trial):
    from app.runner import service as runner

    db, analyze, r, rule, t, c = trial
    r.locked, r.review_status = True, "approved"
    linked = m.TestCase(test_point_id=t.id, name="已核准的回执检查", case_type="api", status="approved")
    standalone = m.TestPoint(title="独立接口", source="rule")
    db.add(standalone)
    db.flush()
    other = m.TestCase(test_point_id=standalone.id, name="独立用例", case_type="api", status="approved")
    db.add_all([linked, other])
    db.commit()
    assert runner.preview_execution(db, case_ids=[linked.id])["total"] == 1
    analyze(text=LATER)
    assert r.description == FIRST and not r.stale and obj_has_unresolved(r)
    assert r.meta["conflicts"][0]["source_type"] != "absent_in_reanalysis"
    with pytest.raises(runner.ExecutionPolicyError):
        runner.preview_execution(db, case_ids=[linked.id])
    preview = runner.preview_execution(db)
    assert preview["case_ids"] == [other.id] and preview["skipped_conflict"] == 1
    assert linked.status == "approved" and not linked.stale


def test_protected_case_direct_reference_is_flagged_not_overwritten(trial):
    db, analyze, r, rule, t, c = trial
    c.status, c.locked = "approved", True
    db.commit()
    analyze(text=LATER)
    assert not c.stale and obj_has_unresolved(c) and c.expected_result == FIRST
    assert c.status == "approved" and c.version == 1


def test_change_avoids_other_rule_and_soft_deleted_cases(trial):
    db, analyze, r, rule, t, c = trial
    from datetime import datetime

    other = m.TestCase(
        test_point_id=t.id, requirement_id=r.id, name="其他规则", status="draft", rule_refs=[dict(rule_id=999)]
    )
    deleted = m.TestCase(
        test_point_id=t.id,
        requirement_id=r.id,
        name="已删除",
        rule_refs=c.rule_refs,
        deleted_at=datetime.utcnow(),
    )
    db.add_all([other, deleted])
    db.commit()
    analyze(text=LATER)
    assert c.stale
    assert not other.stale and not deleted.stale


def test_partial_retry_cannot_infer_rule_removal(trial):
    db, analyze, r, rule, t, c = trial
    analyze(mode="drop", retry=[0])
    assert not rule.stale and not c.stale


def test_rephrased_summary_with_same_evidence_does_not_invalidate(trial):
    db, analyze, r, rule, t, c = trial
    analyze(mode="paraphrase")
    assert rule.description != FIRST
    assert not c.stale and not t.stale and not obj_has_unresolved(c)


def test_corrupt_rule_quote_cannot_destroy_trusted_evidence(trial):
    db, analyze, r, rule, t, c = trial
    result = analyze(mode="invalid_rule")
    assert any(w["kind"] == "rule_evidence_degraded" for w in result["quality_warnings"])
    assert not rule.stale and rule.is_explicit and not rule.needs_confirmation
    assert db.query(m.Evidence).filter_by(target_type="business_rule", target_id=rule.id).one().quote == FIRST


def test_changed_boundary_operator_is_significant(trial):
    db, analyze, r, rule, t, c = trial
    analyze("处理时间 > 300 秒时报警")
    t.stale = c.stale = False
    db.commit()
    analyze("处理时间 >= 300 秒时报警")
    assert c.stale and not rule.stale


def test_cleared_conflict_does_not_return_on_replay_but_next_change_reopens(trial):
    from app.api import routes

    db, analyze, r, rule, t, c = trial
    r.locked = True
    db.commit()
    analyze(text=LATER)
    ident = r.meta["conflicts"][0]["id"]
    routes.conflict_ack_requirement(r.id, routes.ConflictAckIn(confirm=True, conflict_id=ident), db)
    analyze(text=LATER)
    assert not obj_has_unresolved(r)
    analyze(text="登记成功后十分钟内发送回执")
    assert obj_has_unresolved(r) and len(r.meta["conflicts"]) == 2


def test_model_notes_can_be_read_without_creating_duplicate_tasks(trial):
    from app.api import routes

    db, analyze, r, rule, t, c = trial
    analyze(mode="notes")
    detail = routes.get_requirement(r.id, db)
    assert detail["requirement"]["analysis_notes"] == ["回执延迟时怎么处理？"]
    assert not detail["clarifications"]


@pytest.mark.parametrize("before,after", [("可退款", "不可退款"), ("1小时内核销", "11小时内核销")])
def test_old_quote_nested_inside_new_quote(trial, before, after):
    db, analyze, r, rule, t, c = trial
    analyze(before)
    c.stale = t.stale = False
    db.commit()
    analyze(after)
    assert c.stale, "看似仍然存在的短引文不能掩盖新版本的否定词或数量变化"
