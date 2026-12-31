"""复核报告 R1/R2/R3/R5/R8 修复回归测试（阶段 1 · 分层复核与降级统一，产品拍板口径）。

- R2：inferred 需求默认进入待复核（未经人工确认不算已审核）
- R3：explicit→inferred 降级保留旧内容 + touched + 质量告警（重分析不丢需求）
- R1a：需求测试点任务降级映射（LLM 失败无产出→failed；有模板产出→partial_succeeded）
- R1b：接口用例链 LLM 状态信号与 finalize 降级映射（全挂 0 产出→failed；部分→partial_succeeded）
- R5：LLM 测试点规则关联精确化（完整名唯一命中才挂接；短名/子串/多同名→空关联）
- R8a：预期结果缺失的 LLM 点必须待复核
- R8b：上游需求 unknown/未解决冲突 → 用例 must needs_review（不得为可直接使用草稿）
- 需求列表 reasoning_type 分层队列筛选
"""

import pathlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.models import AiJob, BusinessRule, Clarification, Requirement, TestCase, TestPoint
from app.parsers.openapi import parse_document

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


# ================================================================ R2 / R3

def _req(title: str, reasoning: str = "explicit", module: str = "员工管理"):
    from app.requirement.extractor import (
        ExtractedEvidence,
        ExtractedRequirement,
        RequirementExtractionResult,
    )

    return RequirementExtractionResult(
        requirements=[
            ExtractedRequirement(
                module_name=module,
                title=title,
                description=f"{title} 的描述。",
                priority="P1",
                confidence=0.9,
                reasoning_type=reasoning,
                evidence=[ExtractedEvidence(quote="审批通过后才能创建员工账号", section=module)]
                if reasoning == "explicit"
                else [],
            )
        ]
    )


PRD = "# 员工管理\n\n员工入职需要提交申请，并由主管审批。审批通过后才能创建员工账号。\n"


def _ingest(db):
    from app.ingest.service import ingest_document

    return ingest_document(db, "prd.md", PRD)[0]


def test_inferred_requirement_defaults_needs_review(monkeypatch):
    from app.requirement.service import analyze_document

    db = _session()
    document = _ingest(db)
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, *a, **k: _req("推断需求", "inferred"))
    analyze_document(db, document)
    requirement = db.query(Requirement).filter(Requirement.title == "推断需求").first()
    assert requirement.review_status == "needs_review", "inferred 需求必须默认待复核，未经确认不算已审核"


def test_explicit_keeps_draft(monkeypatch):
    from app.requirement.service import analyze_document

    db = _session()
    document = _ingest(db)
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, *a, **k: _req("明确需求", "explicit"))
    analyze_document(db, document)
    requirement = db.query(Requirement).filter(Requirement.title == "明确需求").first()
    assert requirement.review_status == "draft", "明确来自原文的 explicit 仍按现有流程落 draft"


def test_explicit_degraded_keeps_requirement(monkeypatch):
    from app.requirement.service import analyze_document

    db = _session()
    document = _ingest(db)
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, *a, **k: _req("稳定需求", "explicit"))
    analyze_document(db, document)
    target = db.query(Requirement).filter(Requirement.title == "稳定需求").first()
    target_id = target.id
    assert target.review_status == "draft"

    # 第二轮：同一指纹但降级为 inferred（无证据）→ 不得静默丢需求、不得被差异收尾置 stale
    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, *a, **k: _req("稳定需求", "inferred"))
    stats = analyze_document(db, document)
    assert stats.get("requirements_skipped_degraded", 0) >= 1
    assert any(w.get("kind") == "explicit_degraded" for w in stats.get("quality_warnings") or [])
    db.expire_all()
    fresh = db.get(Requirement, target_id)
    assert fresh is not None and fresh.stale is False, "降级不得导致需求被差异收尾置失效"
    assert fresh.reasoning_type == "explicit", "保留上一轮明确依据内容"


# ================================================================ R1a

def test_requirement_testpoint_finalize_degradation_mapping():
    from app.testpoint.requirement_rules import finalize_requirement_testpoint_job

    failed = AiJob(status="running")
    finalize_requirement_testpoint_job(failed, {"inserted": 0, "updated": 0, "llm": {"status": "unavailable", "error": "no key"}})
    assert failed.status == "failed"

    degraded = AiJob(status="running")
    finalize_requirement_testpoint_job(degraded, {"inserted": 2, "updated": 0, "llm": {"status": "unavailable", "error": "no key"}})
    assert degraded.status == "partial_succeeded"
    assert "模板" in (degraded.error or "")

    ok = AiJob(status="running")
    finalize_requirement_testpoint_job(ok, {"inserted": 3, "updated": 0, "llm": {"status": "ok", "error": ""}})
    assert ok.status == "succeeded"


# ================================================================ R5 / R8a

def _llm_result(points):
    from app.schemas import RequirementPointList

    return RequirementPointList(points=points)


def test_llm_title_only_never_creates_verified_rule_refs(monkeypatch):
    from app.requirement.extractor import ExtractedRequirement, RequirementExtractionResult

    db = _session()
    document = _ingest(db)
    requirement = Requirement(
        document_id=document.id, project_id=document.project_id, title="需求A", description="desc",
        reasoning_type="explicit", review_status="draft", fingerprint="fp-A",
    )
    db.add(requirement)
    db.flush()
    long_rule = BusinessRule(requirement_id=requirement.id, name="审批通过后才能创建账号", is_explicit=True, needs_confirmation=False)
    short_rule = BusinessRule(requirement_id=requirement.id, name="权限", is_explicit=True, needs_confirmation=False)
    dup_a = BusinessRule(requirement_id=requirement.id, name="重复规则", is_explicit=True, needs_confirmation=False)
    dup_b = BusinessRule(requirement_id=requirement.id, name="重复规则", is_explicit=True, needs_confirmation=False)
    db.add_all([long_rule, short_rule, dup_a, dup_b])
    db.commit()

    from app.testpoint import requirement_rules

    monkeypatch.setattr(
        requirement_rules,
        "call_structured",
        lambda *a, **k: (
            _llm_result(
                [
                    {"title": "审批通过后才能创建账号的正向流程", "reasoning_type": "explicit", "expected_behavior": "创建成功"},
                    {"title": "权限校验场景", "reasoning_type": "explicit", "expected_behavior": ""},  # 短名规则不挂 + 预期缺失
                    {"title": "与重复规则相关的检查", "reasoning_type": "explicit", "expected_behavior": "通过"},  # 多同名规则不挂
                ]
            ),
            {},
        ),
    )
    points, llm_status = requirement_rules._llm_points(requirement, [long_rule, short_rule, dup_a, dup_b])
    assert llm_status["status"] == "ok"
    by_title = {p["title"]: p for p in points}
    assert by_title["审批通过后才能创建账号的正向流程"]["rule_refs"] == []
    assert by_title["审批通过后才能创建账号的正向流程"]["review_status"] == "needs_review"
    assert by_title["权限校验场景"]["rule_refs"] == [], "短规则名/子串匹配不得首命中错挂"
    assert by_title["与重复规则相关的检查"]["rule_refs"] == [], "多同名规则歧义时保持空关联"
    assert by_title["权限校验场景"]["review_status"] == "needs_review", "预期结果缺失必须待复核"
    assert by_title["权限校验场景"]["review_reason"] == "预期结果缺失，需人工补充"


# ================================================================ R1b / R8b

def _doc_and_point(db, requirement=None):
    document, _ = parse_document(db, "sample", RAW)
    spec = document.specs[0]
    point = TestPoint(
        api_spec_id=spec.id,
        project_id=document.project_id,
        requirement_id=requirement.id if requirement is not None else None,
        title="登录点",
        source="llm",
        review_status="draft",
        priority="P1",
        extra={"request": {"method": "POST", "path": "/login"}},
    )
    db.add(point)
    db.commit()
    return document, point


def test_casegen_llm_all_failed_zero_output_finalize_failed(monkeypatch):
    from app.casegen import service as casegen_service

    db = _session()
    document, _ = _doc_and_point(db)

    def fake(point, api, use_llm=True, status_out=None):
        if status_out is not None:
            status_out.update({"called": True, "status": "unavailable", "error": "no key"})
        return []

    monkeypatch.setattr(casegen_service, "generate_for_point", fake)
    stats = casegen_service.generate_cases_and_store(db, document, use_llm=True)
    assert stats["llm_status"] == "unavailable"
    assert stats["llm_errors"]
    assert stats["llm_skipped"] == 1
    job = AiJob(status="running")
    casegen_service.finalize_generation_job(job, stats)
    assert job.status == "failed", "LLM 全挂且 0 产出不得报成功"


def test_casegen_llm_partial_marks_partial_succeeded(monkeypatch):
    from app.casegen import service as casegen_service

    db = _session()
    document, point = _doc_and_point(db)
    second = TestPoint(
        api_spec_id=document.specs[0].id,
        project_id=document.project_id,
        title="结构化点",
        source="rule",
        review_status="draft",
        priority="P1",
        extra={"request": {"method": "GET", "path": "/health"}, "assertions": [{"type": "status_code", "expect": 200}]},
    )
    db.add(second)
    db.commit()

    def fake(p, api, use_llm=True, status_out=None):
        if p.id == point.id:
            if status_out is not None:
                status_out.update({"called": True, "status": "unavailable", "error": "no key"})
            return []
        if status_out is not None:
            status_out.update({"called": False, "status": "skipped", "error": ""})
        return [
            {
                "test_point_id": p.id,
                "name": "GET /health 成功",
                "request": {"method": "GET", "path": "/health"},
                "assertions": [{"type": "status_code", "expect": 200}],
                "level": "P1",
                "status": "draft",
            }
        ]

    monkeypatch.setattr(casegen_service, "generate_for_point", fake)
    stats = casegen_service.generate_cases_and_store(db, document, use_llm=True)
    assert stats["llm_status"] == "unavailable", "全部 LLM 调用失败记为 unavailable（结构化点仍产出）"
    assert stats["llm_errors"]
    job = AiJob(status="running")
    casegen_service.finalize_generation_job(job, stats)
    assert job.status == "partial_succeeded", "有结构化产出但 LLM 全挂必须可见降级"


def test_upstream_unknown_or_conflict_gates_cases_needs_review(monkeypatch):
    from app.casegen import service as casegen_service

    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    unknown_req = Requirement(
        document_id=document.id, project_id=document.project_id, title="未知需求", description="x",
        reasoning_type="unknown", review_status="needs_review", fingerprint="fp-unknown",
    )
    conflict_req = Requirement(
        document_id=document.id, project_id=document.project_id, title="冲突需求", description="x",
        reasoning_type="explicit", review_status="draft", fingerprint="fp-conflict",
    )
    db.add_all([unknown_req, conflict_req])
    db.flush()
    db.add(Clarification(requirement_id=conflict_req.id, kind="inconsistency", question="互相矛盾", status="open"))
    db.commit()

    spec = document.specs[0]
    point = TestPoint(
        api_spec_id=spec.id,
        project_id=document.project_id,
        requirement_id=unknown_req.id,
        title="登录点",
        source="llm",
        review_status="draft",
        priority="P1",
        extra={"request": {"method": "POST", "path": "/login"}},
    )
    point2 = TestPoint(
        api_spec_id=spec.id,
        project_id=document.project_id,
        requirement_id=conflict_req.id,
        title="冲突点",
        source="llm",
        review_status="draft",
        priority="P1",
        extra={"request": {"method": "GET", "path": "/health"}, "assertions": [{"type": "status_code", "expect": 200}]},
    )
    db.add_all([point, point2])
    db.commit()

    def fake(p, api, use_llm=True, status_out=None):
        if status_out is not None:
            status_out.update({"called": False, "status": "skipped", "error": ""})
        return [
            {
                "test_point_id": p.id,
                "name": f"{p.title} 成功",
                "request": {"method": "GET", "path": "/health"},
                "assertions": [{"type": "status_code", "expect": 200}],
                "level": "P1",
                "status": "draft",
            }
        ]

    monkeypatch.setattr(casegen_service, "generate_for_point", fake)
    casegen_service.generate_cases_and_store(db, document, use_llm=True)
    cases = db.query(TestCase).order_by(TestCase.id).all()
    assert len(cases) == 2
    for case in cases:
        assert case.status == "needs_review", "上游需求未确认/有冲突时用例不得为可直接使用草稿"
        assert case.review_reason == "upstream_uncertain"
        assert case.quality_issues


# ================================================================ 分层队列筛选

def test_list_requirements_reasoning_type_filter():
    from app.requirement.service import list_requirements

    db = _session()
    document = _ingest(db)
    db.add_all(
        [
            Requirement(
                document_id=document.id, project_id=document.project_id, title="推断需求A",
                reasoning_type="inferred", review_status="needs_review", fingerprint="fp-i1",
            ),
            Requirement(
                document_id=document.id, project_id=document.project_id, title="未知需求B",
                reasoning_type="unknown", review_status="needs_review", fingerprint="fp-u1",
            ),
            Requirement(
                document_id=document.id, project_id=document.project_id, title="明确需求C",
                reasoning_type="explicit", review_status="draft", fingerprint="fp-e1",
            ),
        ]
    )
    db.commit()

    items, total = list_requirements(db, review_status="needs_review", reasoning_type="inferred")
    assert total == 1 and items[0].title == "推断需求A"
    items_explicit, total_explicit = list_requirements(db, reasoning_type="explicit")
    assert total_explicit == 1 and items_explicit[0].title == "明确需求C"
    items_unknown, total_unknown = list_requirements(db, reasoning_type="unknown")
    assert total_unknown == 1 and items_unknown[0].title == "未知需求B"
