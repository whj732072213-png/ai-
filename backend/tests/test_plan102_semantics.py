"""Synthetic replay of the plan 102 acceptance matrix; no customer data or LLM."""
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base
from app.models import BusinessRule, Evidence, Requirement, TestPoint
from app.testpoint import requirement_rules as rr

PERMISSION = "尾款不支持经销商主动退款"
REDEMPTION = "期票兑换成功后系统自动核销同一票号"
PERIOD = "后续每小时自动同步一次"

# Gold labels remain test-only, never in the fake model payload.
CASES = [
    ("权限限制规则", PERMISSION, "经销商可主动发起尾款退款", False),
    ("权限限制规则", PERMISSION, "经销商申请尾款退款进入流程", False),
    ("权限限制规则", PERMISSION, "操作后尾款原路退回", False),
    ("权限限制规则", PERMISSION, "经销商无法主动发起尾款退款", True),
    ("兑换核销规则", REDEMPTION, "期票兑换成功后系统自动核销同一票号", True),
    ("兑换核销规则", REDEMPTION, "期票兑换成功后仅人工核销，不自动核销", False),
    ("兑换核销规则", REDEMPTION, "期票兑换成功后保持未核销并自动退款", False),
    ("同步周期规则", PERIOD, "后续每小时自动同步一次", True),
    ("同步周期规则", PERIOD, "后续每两小时自动同步一次", False),
    ("同步周期规则", PERIOD, "后续每天自动同步一次", False),
]


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def seed(db, name, source):
    req = Requirement(document_id=1, title="合成业务规则", description=source,
                      project_id=None, fingerprint="syn-102-req")
    db.add(req)
    db.flush()
    rule = BusinessRule(requirement_id=req.id, project_id=None, name=name,
                        description=source, is_explicit=True, needs_confirmation=False,
                        reasoning_type="explicit", fingerprint="syn-102-rule", analysis_revision=1)
    db.add(rule)
    db.flush()
    db.add(Evidence(document_id=1, target_type="business_rule", target_id=rule.id,
                    section="目标", quote=source))
    db.commit()
    return req, rule


def model_point(monkeypatch, title, expected, quote):
    # Identical evidence and reference alias, regardless of title.
    row = SimpleNamespace(title=title, description="验证规则",
                          priority="P1", category="business",
                          reasoning_type="explicit", expected_behavior=expected,
                          rule_keys=["R01"], rule_quotes={"R01": quote})
    monkeypatch.setattr(rr, "call_structured", lambda *a, **k: (SimpleNamespace(points=[row]), False))
    monkeypatch.setattr(rr, "_template_points", lambda *a, **k: ([], []))


@pytest.mark.parametrize("name,source,expected,eligible", CASES, ids=[f"semantic-{index}" for index in range(1, 11)])
def test_plan102_generation_eligibility(db, monkeypatch, name, source, expected, eligible):
    req, rule = seed(db, name, source)
    model_point(monkeypatch, name+"检查", expected, source)
    preview = rr.regenerate_for_requirement(db, req.id, dry_run=True)
    assert db.query(TestPoint).count() == 0
    stats = rr.regenerate_for_requirement(db, req.id)
    row = db.query(TestPoint).one()
    assert preview["rules_covered"] == stats["rules_covered"], "preview differs from stored"
    assert stats["rules_covered"] == int(eligible), f"status={row.review_status}, actual coverage={stats['rules_covered']}"
    assert (row.review_status not in ("needs_review", "rejected")) == eligible
    db.expire_all()
    assert db.get(TestPoint, row.id).expected_behavior == expected


@pytest.mark.parametrize("idx", [0, 3, 5, 7])
def test_plan102_title_does_not_change_eligibility(db, monkeypatch, idx):
    name, source, expected, _ = CASES[idx]
    req, rule = seed(db, name, source)
    model_point(monkeypatch, name+"检查", expected, source)
    a = rr.regenerate_for_requirement(db, req.id, dry_run=True)
    model_point(monkeypatch, "同一业务条件的场景验证", expected, source)
    b = rr.regenerate_for_requirement(db, req.id, dry_run=True)
    assert a["rules_covered"] == b["rules_covered"]


@pytest.mark.parametrize("name,source,expected,eligible", CASES, ids=[f"pure-{index}" for index in range(1, 11)])
def test_pure_semantics(name, source, expected, eligible):
    from app.requirement.semantic_review import assess_expectation
    verdict = assess_expectation(source, source, expected)
    assert verdict["eligible"] is eligible
    assert verdict["verdict"] == "consistent" if eligible else verdict["verdict"] in ("conflict", "uncertain")


@pytest.mark.parametrize("source,candidate,code", [
    ("尾款不支持经销商主动退款","经销商可主动发起尾款退款","ROLE_ACTION_REVERSED"),
    ("后续每小时自动同步一次","后续每60分钟自动同步一次",None),
    ("后续每小时自动同步一次","后续每小时自动同步两次","PERIOD_MISMATCH"),
    ("后续每小时自动同步一次","一小时内完成自动同步","SCOPE_UNCLEAR"),
    ("目前允许退款，存在资金风险","目前允许退款，存在资金风险","CURRENT_BEHAVIOR_AS_EXPECTED"),
    ("建议每小时自动同步一次","建议每小时自动同步一次","SOURCE_KIND_UNCLEAR"),
])
def test_consistency_reason_codes(source,candidate,code):
    from app.requirement.semantic_review import assess_expectation
    result=assess_expectation(source,source,candidate)
    assert result["eligible"] is (code is None)
    if code: assert result["findings"][0]["code"] == code


def test_mixed_clause_offsets_and_unverified_evidence():
    from app.requirement.semantic_review import classify_clauses, assess_expectation
    text="目前允许退款，改造后禁止直接放款"
    clauses=classify_clauses(text)
    assert [c["kind"] for c in clauses] == ["current","target"]
    assert all(text[c["start"]:c["end"]]==c["quote"] for c in clauses)
    assert not assess_expectation(text,"不存在的引文","禁止退款")["eligible"]
    assert not assess_expectation("每小时同步一次。每小时同步一次","每小时同步一次","每小时同步一次")["eligible"]
    assert not assess_expectation("禁止退款","禁止退款","禁止退款",{"link_valid":False})["eligible"]


@pytest.mark.parametrize("source,candidate,eligible,verdict", [
    ("管理员允许提交申请", "管理员禁止提交申请", False, "conflict"),
    ("管理员允许提交申请", "管理员有权提交申请", True, "consistent"),
    ("管理员允许提交申请", "供应商允许提交申请", False, "uncertain"),
    ("每两小时自动刷新库存一次", "每120分钟自动刷新库存一次", True, "consistent"),
    ("每两小时自动刷新库存一次", "每60分钟自动刷新库存一次", False, "conflict"),
    ("经销商无法主动退款，但客服可按审批退款", "经销商无法主动退款，但客服可按审批退款", True, "consistent"),
    ("经销商无法主动退款，但客服可按审批退款", "客服可退款", False, "uncertain"),
])
def test_independent_semantic_controls(source,candidate,eligible,verdict):
    from app.requirement.semantic_review import assess_expectation
    assessment = assess_expectation(source,source,candidate)
    assert assessment["eligible"] is eligible
    assert assessment["verdict"]==verdict


def test_wrong_alias_does_not_fall_back_even_if_title_and_quote_match(db,monkeypatch):
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"同步周期规则",PERIOD,PERIOD)
    old=rr.call_structured
    def broken(*a,**k):
        result, status=old(*a,**k)
        result.points[0].rule_keys=["R99"]
        result.points[0].rule_quotes={"R99":PERIOD}
        return result,status
    monkeypatch.setattr(rr,"call_structured",broken)
    stats=rr.regenerate_for_requirement(db,req.id)
    row=db.query(TestPoint).one()
    assert row.rule_refs==[] and row.review_status=="needs_review"
    assert stats["rules_covered"]==0


def test_wrong_document_evidence_does_not_bind(db,monkeypatch):
    req,rule=seed(db,"同步周期规则",PERIOD)
    evidence=db.query(Evidence).one()
    evidence.document_id=2
    db.commit()
    model_point(monkeypatch,"同步周期规则",PERIOD,PERIOD)
    assert rr.regenerate_for_requirement(db,req.id)["rules_covered"]==0
    assert db.query(TestPoint).one().rule_refs==[]


def test_reviewed_conflict_still_excluded_from_semantic_coverage(db,monkeypatch):
    from app.testpoint.coverage_plan import covered_dimensions_of_rule
    from app.casegen.functional import _point_skip_info
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"同步周期规则","后续每天自动同步一次",PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    assert point.extra["semantic_review"]["checks"][0]["verdict"]=="conflict"
    point.review_status="approved"
    db.commit()
    assert covered_dimensions_of_rule([point],rule.id,current_rule=rule)==set()
    assert _point_skip_info(point,req)["error_code"]=="point_semantic_unverified"


def test_semantic_coverage_rejects_changed_revision_and_changed_expected(db,monkeypatch):
    from app.requirement.semantic_review import semantic_rule_eligible
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题",PERIOD,PERIOD)
    stats=rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    assert stats["semantic_coverage"]["verified_design"]==1
    assert semantic_rule_eligible(point,rule.id,current_rule=rule)
    rule.analysis_revision+=1
    assert not semantic_rule_eligible(point,rule.id,current_rule=rule)
    rule.analysis_revision-=1
    point.expected_behavior="每天同步一次"
    assert not semantic_rule_eligible(point,rule.id,current_rule=rule)


def test_current_behavior_as_template_is_not_an_expected_result(db):
    src="目前允许退款，存在资金风险"
    req,rule=seed(db,"退款风险",src)
    db.add(Evidence(document_id=req.document_id,target_type="requirement",target_id=req.id,
                    section="现状",quote=src))
    db.commit()
    rows,_=rr._template_points(db,req,[rule])
    assert rows
    assert all(row["review_status"]=="needs_review" for row in rows)
    assert all(row["expected_behavior"]!=src for row in rows)


@pytest.mark.parametrize("candidate,eligible",[
    ("退款金额不超过10000分",True),
    ("退款金额不超过10001分",False),
    ("退款金额小于100元",False),
])
def test_amount_units_and_boundary(candidate,eligible):
    from app.requirement.semantic_review import assess_expectation
    source="退款金额不超过100元"
    assert assess_expectation(source,source,candidate)["eligible"] is eligible


def test_manual_rebind_preview_commit_and_concurrency(db,monkeypatch):
    from app.api.routes import SemanticRebindIn, semantic_rebind_point
    from app.models import ReviewRecord
    from fastapi import HTTPException
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题","每天同步一次",PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    evidence=db.query(Evidence).one()
    payload=dict(rule_id=rule.id,evidence_id=evidence.id,version=point.version,expected_behavior=PERIOD,reason="核对实际周期")
    before=point.expected_behavior
    preview=semantic_rebind_point(point.id,SemanticRebindIn(**payload),db)
    assert preview["assessment"]["eligible"] and point.expected_behavior==before
    assert db.query(ReviewRecord).count()==0
    with pytest.raises(HTTPException) as exc:
        semantic_rebind_point(point.id,SemanticRebindIn(**payload,dry_run=False,preview_token="wrong"),db)
    assert exc.value.status_code==409 and point.expected_behavior==before
    db.rollback()
    outcome=semantic_rebind_point(point.id,SemanticRebindIn(**payload,dry_run=False,preview_token=preview["preview_token"]),db)
    assert outcome["version"]==payload["version"]+1
    assert point.expected_behavior==PERIOD and point.manual_edited and point.review_status=="draft"
    audit=db.query(ReviewRecord).one()
    assert audit.after["operation"]=="semantic_rebind"
    assert audit.before["expected_behavior"]==before


def test_protected_point_cannot_be_rebound(db,monkeypatch):
    from app.api.routes import SemanticRebindIn, semantic_rebind_point
    from fastapi import HTTPException
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题",PERIOD,PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    point.locked=True;point.review_status="approved";db.commit()
    with pytest.raises(HTTPException) as exc:
        semantic_rebind_point(point.id,SemanticRebindIn(rule_id=rule.id,
            evidence_id=db.query(Evidence).one().id,version=point.version,expected_behavior=PERIOD),db)
    assert exc.value.status_code==409 and point.review_status=="approved"


@pytest.mark.parametrize("source,candidate,eligible",[
 ("每天自动同步一次","每24小时自动同步一次",False),
 ("退款金额不超过100元","退款金额不超过10000分；允许无审批放款",False),
 ("目前允许退款，改造后禁止直接放款","目前允许退款",False),
 ("冻结后禁止用户提交申请","用户不能提交申请",False),
 ("建议自动同步每小时一次","建议自动同步每小时一次",False),
 ("管理员允许提交申请","管理员授权后才可提交申请",False),
 ("管理员允许提交申请","管理员有权提交申请",True),
 ("后续每小时自动同步一次","后续每60分钟自动同步一次",True),
])
def test_adversarial_near_miss_holdout(source,candidate,eligible):
    from app.requirement.semantic_review import assess_expectation
    assert assess_expectation(source,source,candidate)["eligible"] is eligible


def test_evidence_removed_after_generation_does_not_count(db,monkeypatch):
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题",PERIOD,PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    row=db.query(TestPoint).one()
    assert row.extra["semantic_review"]["checks"][0]["eligible"]
    row.review_status="approved";row.locked=True
    db.query(Evidence).delete();db.commit()
    # Replaying now cannot restore a missing proof or replace a protected point.
    out=rr.regenerate_for_requirement(db,req.id)
    assert out["rules_covered"]==0 and out["semantic_coverage"]["verified_design"]==0
    assert row.review_status=="approved" and row.locked


def test_no_approval_path_can_turn_conflict_green(db,monkeypatch):
    from app.api.routes import bulk_review_points, patch_testpoint, manual_review_point, BulkReview, PointPatch, ManualReviewIn
    from fastapi import HTTPException
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题","每天同步一次",PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    for dry_run in (True,False):
        result=bulk_review_points(BulkReview(ids=[point.id],action="approve",dry_run=dry_run),db)
        assert result["affected"]==0 and result["skipped_semantic"]==1
    with pytest.raises(HTTPException) as exc:
        patch_testpoint(point.id,PointPatch(review_status="approved"),db)
    assert exc.value.status_code==409
    with pytest.raises(HTTPException) as exc:
        manual_review_point(point.id,ManualReviewIn(action="approve",reason="误点通过"),db)
    assert exc.value.status_code==409
    assert point.review_status=="needs_review" and not point.locked


def test_rebind_downstream_preview_stale_and_protection(db,monkeypatch):
    from app.api.routes import SemanticRebindIn, semantic_rebind_point
    from app.models import TestCase, ReviewRecord
    from app.core.conflict import get_conflicts
    req,rule=seed(db,"同步周期规则",PERIOD)
    model_point(monkeypatch,"任意标题","每天同步一次",PERIOD)
    rr.regenerate_for_requirement(db,req.id)
    point=db.query(TestPoint).one()
    draft=TestCase(test_point_id=point.id,requirement_id=req.id,name="未审核用例",status="draft",case_type="functional",expected_result="旧预期")
    protected=TestCase(test_point_id=point.id,requirement_id=req.id,name="已批准用例",status="approved",locked=True,
                       case_type="functional",expected_result="原批准预期")
    db.add_all([draft,protected]);db.commit()
    payload=dict(rule_id=rule.id,evidence_id=db.query(Evidence).one().id,version=point.version,
                 expected_behavior=PERIOD,reason="从原文核实")
    dry=semantic_rebind_point(point.id,SemanticRebindIn(**payload),db)
    assert {(r["id"],r["protected"]) for r in dry["affected_cases"]}=={(draft.id,False),(protected.id,True)}
    assert not draft.stale and not get_conflicts(protected)
    semantic_rebind_point(point.id,SemanticRebindIn(**payload,dry_run=False,preview_token=dry["preview_token"]),db)
    assert draft.stale and draft.expected_result=="旧预期"
    assert protected.status=="approved" and protected.expected_result=="原批准预期" and not protected.stale
    assert get_conflicts(protected) and not get_conflicts(protected)[0]["acked"]
    assert db.query(ReviewRecord).count()==3


def test_manual_classification_needs_approval_basis_and_preserves_history(db):
    from app.api.routes import SemanticClassificationIn,classify_requirement_evidence
    from app.models import ReviewRecord
    from fastapi import HTTPException
    from app.requirement.semantic_review import classify_clauses
    source="建议每小时自动同步一次"
    req,rule=seed(db,"建议周期",source)
    from app.models import Document, DocumentVersion
    db.add(Document(id=req.document_id, name="合成需求", raw=source, content_hash="demo"))
    db.add(DocumentVersion(id=42,document_id=req.document_id, version=1, raw=source, content_hash="demo"))
    req.document_version_id=42
    e=db.query(Evidence).one();e.document_version_id=42
    req.review_status="approved";req.locked=True
    req.meta={"semantic_review":{"document_version_id":42,"source_classifications":[
        {"evidence_id":e.id,"clauses":classify_clauses(source)}]}}
    db.commit()
    data=dict(evidence_id=e.id,document_version_id=42,clause_start=0,kind="target",reason="人工确认")
    with pytest.raises(HTTPException) as exc:
        classify_requirement_evidence(req.id,SemanticClassificationIn(**data),db)
    assert exc.value.status_code==400
    db.rollback()
    out=classify_requirement_evidence(req.id,SemanticClassificationIn(**data,approval_basis="合成审批记录"),db)
    assert out["source_kind"]=="inferred" and out["kind"]=="target"
    assert req.review_status=="approved" and req.description==source
    assert db.query(ReviewRecord).count()==1
