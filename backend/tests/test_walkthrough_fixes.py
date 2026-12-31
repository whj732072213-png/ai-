"""docs/reviews/2026-12-06 核心场景浏览器走查问题清单修复回归测试。

覆盖：
- P0-1：Schemathesis 点纳入 stale 清理口径（重生成置 stale / 受保护保留 / 指纹复活）
- P0-2：接口 LLM 部分失败任务落 partial_succeeded，不再被成功提示掩盖
- P1-1：文档完整重分析差异收尾（缺席旧需求+下游失效；部分失败/子集/受保护不误伤；指纹复活）
- P1-2：执行创建返回服务端动态超时 timeout_seconds（详情/列表同源）
- P1-3：执行并发闸（超限 429 不创建空转执行；完成/终态后释放）
- P2-1：生成任务规划阶段进度回调（0 完成时也可见阶段）
- P2-2：后端同文档生成任务互斥（跨类型 409 / 同类型同参复用 / 同类型异参 409）
- P2-4：执行启动/详情披露 stale 跳过数
- P2-6：casegen dry-run 批内同指纹去重（与正式写入统计口径一致）
"""

import pathlib
import threading
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.config import settings
from app.core.db import Base, get_db
from app.main import app
from app.models import AiJob, BusinessRule, Execution, ExecutionResult, Requirement, TestCase, TestPoint
from app.parsers.openapi import parse_document
from app.runner import service as runner_service

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


# ================================================================ P0-1

def _fake_schemathesis(api, spec_dict=None, max_examples=None, enabled=None):
    """确定性假 fuzz 生成器：指纹随 spec 版本变化，模拟两轮契约变化。"""
    version = (spec_dict or {}).get("info", {}).get("version", "v0")
    return [
        {
            "api_spec_id": api.id,
            "title": f"{api.method.upper()} {api.path} fuzz v={version}",
            "description": "fake schemathesis point",
            "source": "schemathesis",
            "sources": ["schemathesis"],
            "priority": "P3",
            "category": "fuzz",
            "review_status": "draft",
            "extra": {
                "request": {"method": api.method, "path_template": api.path, "query": {"schema_version": version}},
                "assertions": [],
            },
        }
    ]


def test_schemathesis_points_stale_protected_and_revive(monkeypatch):
    from app.testpoint import service as testpoint_service

    monkeypatch.setattr(testpoint_service.schemathesis_gen, "generate_points", _fake_schemathesis)
    db = _session()
    document, _ = parse_document(db, "sample", RAW)

    first = testpoint_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)
    assert first["schemathesis"] > 0
    round1 = db.query(TestPoint).filter(TestPoint.source == "schemathesis").all()
    assert round1 and all(not point.stale for point in round1)

    protected = round1[0]
    protected.review_status = "approved"
    protected.locked = True
    db.commit()

    # 契约变化：版本 1.0.0 → 1.0.1，fuzz 指纹全部变化
    document.raw = RAW.replace("version: 1.0.0", "version: 1.0.1")
    db.commit()
    second = testpoint_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)
    assert second["to_stale"] >= 1, "契约变化后本轮未再生成的旧 fuzz 点必须置 stale"
    db.expire_all()
    for point in round1:
        fresh = db.get(TestPoint, point.id)
        if point.id == protected.id:
            assert fresh.stale is False, "approved 受保护 fuzz 点不得被置 stale"
        else:
            assert fresh.stale is True, "未受保护旧 fuzz 点必须置 stale"
    # 受保护点不覆盖、不失效，且第二轮新指纹点正常新增（契约变化后旧指纹不重现，
    # 故不产生「同指纹受保护跳过」；受保护资产保持原样即为验收口径）
    assert second["to_insert"] >= 1

    # 契约回退：旧指纹重新出现 → 复活
    document.raw = RAW
    db.commit()
    third = testpoint_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)
    db.expire_all()
    for point in round1:
        fresh = db.get(TestPoint, point.id)
        if point.id == protected.id:
            assert fresh.stale is False
        else:
            assert fresh.stale is False, "同指纹重新出现必须复活"
    assert third["to_skip_same"] >= 1


# ================================================================ P0-2

def test_finalize_generation_job_partial_llm_status():
    from app.testpoint.service import finalize_generation_job

    job = AiJob(status="running")
    stats = {"llm_status": "partial", "to_insert": 3, "llm_errors": ["GET /login: LLM timeout"]}
    finalize_generation_job(job, stats)
    assert job.status == "partial_succeeded", "部分接口 LLM 失败不得伪装成普通成功"
    assert job.progress == 100
    assert "部分接口" in (job.error or "")

    ok = AiJob(status="running")
    finalize_generation_job(ok, {"llm_status": "ok", "to_insert": 1})
    assert ok.status == "succeeded"

    degraded = AiJob(status="running")
    finalize_generation_job(degraded, {"llm_status": "unavailable", "to_insert": 2})
    assert degraded.status == "succeeded", "规则/fuzz 有产出时 LLM 全不可用仍降级成功"


# ================================================================ P1-1

PRD = """# 员工管理

员工入职需要提交申请，并由主管审批。审批通过后才能创建员工账号。

# 部门管理

支持新增部门与调整部门负责人。
"""


def _req(title: str, module: str = "员工管理", quote: str = "审批通过后才能创建员工账号"):
    from app.requirement.extractor import (
        ExtractedEvidence,
        ExtractedRequirement,
        ExtractedRule,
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
                reasoning_type="explicit",
                rules=[
                    ExtractedRule(
                        name=f"{title}规则",
                        description="规则描述",
                        rule_type="state",
                        is_explicit=True,
                        needs_confirmation=False,
                        reasoning_type="explicit",
                        evidence=[ExtractedEvidence(quote=quote, section=module)],
                    )
                ],
                evidence=[ExtractedEvidence(quote=quote, section=module)],
            )
        ]
    )


def _analyze(db, monkeypatch, results, doc):
    from app.requirement.service import analyze_document

    def fake(chunk, *args, **kwargs):
        for needle, result in results.items():
            if needle in chunk.text:
                return result
        raise RuntimeError(f"unexpected chunk: {chunk.text[:40]}")

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", fake)
    return analyze_document(db, doc)


def _ingest(db):
    from app.ingest.service import ingest_document

    return ingest_document(db, "prd.md", PRD)[0]


def test_stale_interface_point_cascades_to_its_cases(monkeypatch):
    """P0-03：测试点因契约变化失效时，未保护用例同步失效；受保护用例只写冲突。"""
    from app.testpoint import service as testpoint_service

    monkeypatch.setattr(testpoint_service.schemathesis_gen, "generate_points", _fake_schemathesis)
    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    testpoint_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)
    points = db.query(TestPoint).filter(TestPoint.source == "schemathesis").order_by(TestPoint.id).all()
    assert len(points) >= 2
    draft_point, protected_case_point = points[0], points[1]
    draft_case = TestCase(test_point_id=draft_point.id, name="旧草稿用例", status="draft")
    approved_case = TestCase(test_point_id=protected_case_point.id, name="旧已审核用例", status="approved")
    db.add_all([draft_case, approved_case])
    db.commit()

    document.raw = RAW.replace("version: 1.0.0", "version: 1.0.1")
    db.commit()
    stats = testpoint_service.generate_and_store(db, document, use_schemathesis=True, use_llm=False)

    db.expire_all()
    stale_case = db.get(TestCase, draft_case.id)
    assert stale_case.stale is True, "测试点失效后未保护用例必须同步失效"
    assert stale_case.stale_reason == "not_regenerated"
    protected = db.get(TestCase, approved_case.id)
    assert protected.stale is not True, "受保护用例不得被自动失效"
    conflicts = (protected.meta or {}).get("conflicts") or []
    assert any(c.get("source_type") == "not_regenerated" and not c.get("acked") for c in conflicts)
    assert stats["stale_cases"] >= 1 and stats["conflict_cases"] >= 1


def test_absent_requirements_staled_after_full_reanalysis(monkeypatch):
    db = _session()
    document = _ingest(db)

    _analyze(
        db, monkeypatch,
        {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")},
        document,
    )
    assert db.query(Requirement).count() == 2
    first_id = db.query(Requirement).filter(Requirement.title == "旧需求一").first().id
    first_point = TestPoint(requirement_id=first_id, title="旧测试点", source="rule", review_status="draft")
    db.add(first_point)
    db.flush()
    db.add(TestCase(test_point_id=first_point.id, name="旧用例", status="draft"))
    db.commit()

    # 第二轮：需求一消失、需求二保留
    stats = _analyze(
        db, monkeypatch,
        {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")},
        document,
    )
    assert stats["chunks_failed"] == 0
    assert stats["absent_staled"] == 1
    db.expire_all()
    gone = db.get(Requirement, first_id)
    assert gone is not None and gone.stale is True, "缺席旧需求必须置 stale"
    assert gone.stale_reason == "absent_in_reanalysis"  # B19：写列替代 meta.stale_reason
    kept = db.query(Requirement).filter(Requirement.title == "旧需求二").first()
    assert kept.stale is False
    assert db.get(TestPoint, first_point.id).stale is True, "下游测试点按规则失效"
    assert db.query(TestCase).filter(TestCase.test_point_id == first_point.id).first().stale is True


def test_zero_output_does_not_stale_existing_requirements(monkeypatch):
    """P0-02：成功块零产出（模型空响应）时必须跳过缺席收尾，不能整批失效旧需求。"""
    from app.requirement.extractor import RequirementExtractionResult

    db = _session()
    document = _ingest(db)
    _analyze(
        db, monkeypatch,
        {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")},
        document,
    )
    before = db.query(Requirement).order_by(Requirement.id).all()
    assert len(before) == 2

    empty = RequirementExtractionResult(requirements=[])
    stats = _analyze(db, monkeypatch, {"员工入职需要提交申请": empty, "支持新增部门": empty}, document)

    assert stats["chunks_failed"] == 0
    assert stats["absent_staled"] == 0, "零产出时不得触发缺席收尾"
    assert any(item.get("kind") == "absent_close_skipped" for item in stats.get("quality_warnings", []))
    db.expire_all()
    for requirement in before:
        assert db.get(Requirement, requirement.id).stale is not True, "空响应不得让存量需求失效"


def test_absent_requirement_protected_skipped(monkeypatch):
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("受保护需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    target = db.query(Requirement).filter(Requirement.title == "受保护需求").first()
    target.review_status = "approved"
    target.locked = True
    db.commit()

    stats = _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    assert stats["absent_protected_skipped"] == 1
    db.expire_all()
    fresh = db.get(Requirement, target.id)
    assert fresh.stale is False and fresh.title == "受保护需求", "受保护需求不被失效、不被覆盖"


def test_absent_close_writes_action_level_audit(monkeypatch):
    """D10：缺席收尾写动作级审计（action=stale，after 含 stale_assets 明细）。"""
    from app.models import ReviewRecord

    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)

    rec = db.query(ReviewRecord).filter(ReviewRecord.action == "stale", ReviewRecord.target_type == "document").first()
    assert rec is not None, "缺席收尾必须写动作级审计"
    assert (rec.after or {}).get("reason") == "absent_in_reanalysis"
    assert "requirements" in (rec.after or {}).get("stale_assets", {})


def test_absent_requirement_protected_writes_conflict(monkeypatch):
    """B10/R15：受保护需求缺席不失效，写 absent_in_reanalysis 冲突（v3.2 B10）。"""
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("受保护需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    target = db.query(Requirement).filter(Requirement.title == "受保护需求").first()
    target.review_status = "approved"
    target.locked = True
    db.commit()

    stats = _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    assert stats["absent_protected_skipped"] == 1
    db.expire_all()
    fresh = db.get(Requirement, target.id)
    assert fresh.stale is False and fresh.title == "受保护需求"
    conflicts = (fresh.meta or {}).get("conflicts") or []
    assert any(c.get("source_type") == "absent_in_reanalysis" and not c.get("acked") for c in conflicts), "受保护需求缺席必须写未确认冲突"


def test_absent_requirement_protected_downstream_writes_conflict(monkeypatch):
    """R12-R14：缺席需求下游受保护点/用例不失效，写 absent_in_reanalysis 冲突。"""
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    first = db.query(Requirement).filter(Requirement.title == "旧需求一").first()
    point = TestPoint(requirement_id=first.id, title="受保护测试点", source="rule", review_status="approved")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="受保护用例", status="approved")
    db.add(case)
    db.commit()

    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    db.expire_all()
    point_fresh = db.get(TestPoint, point.id)
    case_fresh = db.get(TestCase, case.id)
    assert point_fresh.stale is not True, "受保护下游点不得失效"
    assert case_fresh.stale is not True, "受保护下游用例不得失效"
    point_conflicts = (point_fresh.extra or {}).get("conflicts") or []
    assert any(c.get("source_type") == "absent_in_reanalysis" and not c.get("acked") for c in point_conflicts)
    case_conflicts = (case_fresh.meta or {}).get("conflicts") or []
    assert any(c.get("source_type") == "absent_in_reanalysis" and not c.get("acked") for c in case_conflicts)


def test_partial_failure_blocks_absent_stale(monkeypatch):
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    target = db.query(Requirement).filter(Requirement.title == "旧需求一").first()
    target_id = target.id

    def failing(chunk, *args, **kwargs):
        if "部门管理" in chunk.text:
            raise RuntimeError("mock 分块失败")
        return _req("完全不同需求")

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", failing)
    from app.requirement.service import analyze_document

    stats = analyze_document(db, document)
    assert stats["chunks_failed"] >= 1
    db.expire_all()
    fresh = db.get(Requirement, target_id)
    assert fresh.stale is False, "部分失败不得触发全局 stale 收尾"


def test_retry_subset_blocks_absent_stale(monkeypatch):
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("旧需求一"), "支持新增部门": _req("旧需求二", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    target = db.query(Requirement).filter(Requirement.title == "旧需求一").first()
    target_id = target.id

    stats = _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("子集新需求")}, document)
    # 上面是完整跑，先恢复两条旧需求再验证 retry 子集
    db.expire_all()
    assert db.get(Requirement, target_id) is not None

    from app.requirement.service import analyze_document

    monkeypatch.setattr("app.requirement.service.extract_from_chunk", lambda chunk, *a, **k: _req("子集新需求"))
    analyze_document(db, document, retry_chunk_indexes=[0])
    db.expire_all()
    fresh = db.get(Requirement, target_id)
    assert fresh.stale is False, "只分析部分块不得触发全局 stale 收尾"


def test_absent_requirement_revives_by_fingerprint(monkeypatch):
    db = _session()
    document = _ingest(db)
    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("可复活需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    target = db.query(Requirement).filter(Requirement.title == "可复活需求").first()
    target_id = target.id

    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("新需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    db.expire_all()
    assert db.get(Requirement, target_id).stale is True

    _analyze(db, monkeypatch, {"员工入职需要提交申请": _req("可复活需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")}, document)
    db.expire_all()
    assert db.get(Requirement, target_id).stale is False, "稳定指纹重新出现必须复活"


def test_manual_stale_requirement_not_revived_by_reanalysis(monkeypatch):
    """D2：人为失效（合并）需求禁止自动复活，写 revive_blocked 审计（v3.2 B9.2）。"""
    from app.models import ReviewRecord

    db = _session()
    document = _ingest(db)

    _analyze(
        db, monkeypatch,
        {"员工入职需要提交申请": _req("合并源需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")},
        document,
    )
    target = db.query(Requirement).filter(Requirement.title == "合并源需求").first()
    target_id = target.id
    # 模拟 merge 的人为失效标记：meta.superseded_by + stale=True
    target.meta = {**target.meta, "superseded_by": 999}
    target.stale = True
    db.commit()

    # 第二轮指纹复现：人为失效必须保持失效，不复活
    _analyze(
        db, monkeypatch,
        {"员工入职需要提交申请": _req("合并源需求"), "支持新增部门": _req("部门需求", module="部门管理", quote="支持新增部门与调整部门负责人")},
        document,
    )
    db.expire_all()
    refreshed = db.get(Requirement, target_id)
    assert refreshed.stale is True, "人为失效（合并）需求禁止自动复活"
    assert (refreshed.meta or {}).get("superseded_by") == 999

    rec = db.query(ReviewRecord).filter(
        ReviewRecord.target_type == "requirement",
        ReviewRecord.target_id == target_id,
        ReviewRecord.action == "revive_blocked",
    ).first()
    assert rec is not None, "必须写 revive_blocked 审计"


# ================================================================ P2-1

def test_point_generation_plan_progress_cb(monkeypatch):
    from app.testpoint import service as testpoint_service

    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    calls: list[tuple] = []
    monkeypatch.setattr(
        testpoint_service,
        "collect_points",
        lambda api, spec_dict, use_schemathesis=True, use_llm=True: ([], {"called": True, "status": "ok", "error": ""}),
    )
    testpoint_service.generate_and_store(
        db,
        document,
        use_schemathesis=False,
        use_llm=False,
        plan_progress_cb=lambda done, total: calls.append(("plan", done, total)),
        progress_cb=lambda done, total: calls.append(("gen", done, total)),
    )
    total = len(document.specs)
    assert total >= 1
    assert calls, "规划阶段必须产生进度回调"
    assert calls[0] == ("plan", 0, total), "首个 LLM 调用前必须先发布 planned=0/total（0/0 空窗修复）"
    assert ("plan", total, total) in calls
    assert calls[-1] == ("gen", total, total)


def test_case_generation_plan_progress_cb(monkeypatch):
    from app.casegen import service as casegen_service

    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    point = TestPoint(api_spec_id=document.specs[0].id, title="p", source="rule", review_status="draft")
    db.add(point)
    db.commit()
    calls: list[tuple] = []
    monkeypatch.setattr(casegen_service, "generate_for_point", lambda point, api, use_llm=True, status_out=None: [])
    casegen_service.generate_cases_and_store(
        db, document, use_llm=False, plan_progress_cb=lambda done, total: calls.append(("plan", done, total))
    )
    assert calls and calls[0] == ("plan", 0, 1), "首个 LLM 调用前必须先发布 planned=0/total"


# ================================================================ P2-6

def test_casegen_dry_run_dedupes_same_fingerprint_batch(monkeypatch):
    from app.casegen import service as casegen_service

    db = _session()
    document, _ = parse_document(db, "sample", RAW)
    point = TestPoint(api_spec_id=document.specs[0].id, title="p", source="rule", review_status="draft")
    db.add(point)
    db.commit()

    def fake_rows(point, api, use_llm=True, status_out=None):
        return [
            {"test_point_id": point.id, "name": "同指纹用例", "request": {"method": "GET"}, "assertions": [], "level": "P1"},
            {"test_point_id": point.id, "name": "同指纹用例", "request": {"method": "GET"}, "assertions": [], "level": "P1"},
        ]

    monkeypatch.setattr(casegen_service, "generate_for_point", fake_rows)
    preview = casegen_service.generate_cases_and_store(db, document, use_llm=False, dry_run=True)
    assert preview["to_insert"] == 1, "dry-run 不得重复统计同指纹候选"
    assert preview["to_skip_same"] == 1
    assert db.query(TestCase).count() == 0

    real = casegen_service.generate_cases_and_store(db, document, use_llm=False)
    assert real["to_insert"] == 1, "正式写入只保存一条用例"
    assert real["to_skip_same"] == 1
    assert db.query(TestCase).filter(TestCase.test_point_id == point.id).count() == 1
    # 口径一致：预览新增/跳过与正式落库一致
    assert preview["to_insert"] == real["to_insert"]
    assert preview["to_skip_same"] == real["to_skip_same"]


# ================================================================ P1-2 / P1-3 / P2-4（HTTP 层）

@pytest.fixture()
def client(monkeypatch, tmp_path):
    # Background execution and polling must use independent connections.
    # StaticPool shares a single DBAPI transaction, so a poller's close can
    # roll back the worker's flushed result before the worker commits it.
    from app.core.db import configure_sqlite_engine
    engine = create_engine(f"sqlite:///{tmp_path / 'walkthrough.db'}", connect_args={"check_same_thread": False})
    configure_sqlite_engine(engine)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override

    class FakeProcess:
        def __init__(self, execution_id):
            with session_factory() as db:
                execution = db.get(Execution, execution_id)
                for case in db.query(TestCase).filter(TestCase.id.in_(execution.case_ids or [])).all():
                    db.add(
                        ExecutionResult(
                            execution_id=execution_id,
                            case_id=case.id,
                            status="passed",
                            duration_ms=12,
                            error_message="",
                            request_snapshot={},
                            response_snapshot={"status_code": 200},
                            level=case.level,
                            source=case.source_ref,
                        )
                    )
                db.commit()
            self.returncode = 0
            self.pid = 4242

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            return "pytest ok", ""

        def wait(self, timeout=None):
            return self.returncode

    def fake_popen(command, cwd, env, stdout, stderr, text, start_new_session):
        return FakeProcess(int(env["ATP_RUN_EXECUTION_ID"]))

    monkeypatch.setattr(runner_service.subprocess, "Popen", fake_popen)
    # 后台线程内部默认用 SessionLocal；测试内改指到本 fixture 的测试库，避免触碰真实存储库
    monkeypatch.setattr("app.core.db.SessionLocal", session_factory)
    with runner_service._EXECUTION_LOCK:
        existing_workers = set(runner_service._EXECUTION_THREADS.values())
    try:
        yield TestClient(app), session_factory
    finally:
        # The final action in some tests starts another asynchronous run.
        # Finish it before monkeypatch restores SessionLocal/Popen for others.
        with runner_service._EXECUTION_LOCK:
            workers = [worker for worker in runner_service._EXECUTION_THREADS.values() if worker not in existing_workers]
        for worker in workers:
            if worker is not threading.current_thread() and worker.is_alive():
                worker.join(timeout=5)
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def _insert_approved_case(session_factory, level="P1", stale=False, point_kwargs=None):
    with session_factory() as db:
        point = TestPoint(title="登录接口正向", source="rule", review_status="approved", locked=True, stale=stale, **(point_kwargs or {}))
        db.add(point)
        db.flush()
        case = TestCase(
            test_point_id=point.id,
            name="POST /login 成功",
            request={"method": "POST", "path": "/login"},
            assertions=[{"type": "status_code", "expect": 200}],
            level=level,
            status="approved",
            locked=True,
            case_type="api",
            stale=stale,
        )
        db.add(case)
        db.commit()
        return case.id


def test_execution_returns_server_timeout_and_skipped_stale(client):
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    _insert_approved_case(session_factory, stale=True)
    env = test_client.post(
        "/api/environments",
        json={"name": "慢环境", "allow_writes": True, "base_url": "http://127.0.0.1:9009", "allow_hosts": ["127.0.0.1"], "timeout": 60},
    ).json()

    response = test_client.post("/api/executions", json={"environment_id": env["id"], "statuses": ["approved"], "wait": False})
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "running"
    assert body["skipped_stale"] == 1, "启动响应必须披露失效跳过数"
    assert body["timeout_seconds"] == runner_service._execution_timeout(1, 60), "前端应使用服务端动态超时"

    detail = test_client.get(f"/api/executions/{body['execution_id']}").json()["execution"]
    assert detail["timeout_seconds"] == body["timeout_seconds"]
    assert detail["skipped_stale"] == 1
    listed = test_client.get("/api/executions", params={"page": 1, "size": 10}).json()
    item = next(row for row in listed["items"] if row["id"] == body["execution_id"])
    assert item["timeout_seconds"] == body["timeout_seconds"]


def test_execution_skips_conflicted_cases(client):
    """D3 §4.2.4：存在未解决冲突的用例不参与执行，披露 skipped_conflict。"""
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    env = test_client.post("/api/environments", json={
        "name": "isolated", "base_url": "http://127.0.0.1:9009", "allow_writes": True,
    }).json()
    with session_factory() as db:
        point = TestPoint(title="冲突点", source="rule", review_status="approved", locked=True)
        db.add(point)
        db.flush()
        case = TestCase(
            test_point_id=point.id,
            name="冲突用例",
            request={"method": "POST", "path": "/x"},
            assertions=[{"type": "status_code", "expect": 200}],
            level="P1",
            status="approved",
            locked=True,
            case_type="api",
            meta={"conflicts": [{"id": "cf_x", "source_type": "upstream_invalid", "source_id": 1, "acked": False, "reason": "r", "at": "x"}]},
        )
        db.add(case)
        db.commit()

    response = test_client.post("/api/executions", json={"environment_id": env["id"], "statuses": ["approved"], "wait": False})
    assert response.status_code == 200
    body = response.json()
    assert body["skipped_conflict"] == 1, "启动响应必须披露冲突跳过数"
    assert body["skipped_stale"] == 0
    assert body["total"] == 1, "只有非冲突用例参与执行"


def test_execution_concurrency_gate_returns_429(client):
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    with session_factory() as db:
        execution = Execution(status="running", total=1, case_ids=[], started_at=datetime.utcnow())
        db.add(execution)
        db.commit()
        seed_id = execution.id

    stop = threading.Event()
    holder = threading.Thread(target=lambda: stop.wait(30), daemon=True)
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_THREADS[seed_id] = holder
    holder.start()
    try:
        response = test_client.post("/api/executions", json={"environment_id": None, "statuses": ["approved"], "wait": False})
        assert response.status_code == 429
        assert "并发" in response.json()["detail"]
        with session_factory() as db:
            assert db.query(Execution).count() == 1, "超限时不得创建空转执行"
    finally:
        stop.set()
        holder.join(timeout=5)
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_THREADS.pop(seed_id, None)


def test_execution_gate_releases_after_completion(client):
    test_client, session_factory = client
    _insert_approved_case(session_factory)
    env = test_client.post("/api/environments", json={
        "name": "isolated", "base_url": "http://127.0.0.1:9009", "allow_writes": True,
    }).json()
    first = test_client.post("/api/executions", json={"environment_id": env["id"], "statuses": ["approved"], "wait": False}).json()
    detail = {}
    for _ in range(100):
        detail = test_client.get(f"/api/executions/{first['execution_id']}").json()["execution"]
        if detail["status"] != "running":
            break
        time.sleep(0.05)
    assert detail["status"] == "completed"
    second = test_client.post("/api/executions", json={"environment_id": env["id"], "statuses": ["approved"], "wait": False})
    assert second.status_code == 200, "前序执行完成后并发额度必须释放"


# ================================================================ P2-2（HTTP 层）

def _client_with_dummy_thread(monkeypatch, captured):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = parse_document(db, "sample", RAW)
    document_id = document.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured.append((target, args, kwargs or {}))

        def start(self):
            pass

    monkeypatch.setattr("app.api.routes.threading.Thread", DummyThread)
    monkeypatch.setattr("app.core.jobs.start_background_thread", lambda job, target, args=(), kwargs=None: captured.append((target, args, kwargs or {})))
    return TestClient(app), document_id


def test_document_generation_same_type_replay_and_conflict(monkeypatch):
    captured = []
    client, document_id = _client_with_dummy_thread(monkeypatch, captured)
    first = client.post("/api/testpoints/generate", json={"document_id": document_id, "use_llm": False, "wait": False})
    assert first.status_code == 200
    job_id = first.json()["job_id"]

    replay = client.post("/api/testpoints/generate", json={"document_id": document_id, "use_llm": False, "wait": False})
    assert replay.status_code == 200
    assert replay.json()["job_id"] == job_id, "同类型同参数重放继续走幂等复用"
    assert replay.json()["reused"] is True

    conflict = client.post("/api/testpoints/generate", json={"document_id": document_id, "use_llm": True, "wait": False})
    assert conflict.status_code == 409, "同类型不同参数且旧任务活跃时明确拒绝"
    assert len(captured) == 1, "被拒绝的请求不得启动后台线程"
    app.dependency_overrides.clear()


def test_document_generation_cross_type_conflict(monkeypatch):
    captured = []
    client, document_id = _client_with_dummy_thread(monkeypatch, captured)
    points = client.post(
        f"/api/documents/{document_id}/points",
        json={"use_schemathesis": False, "use_llm": False, "wait": False},
    )
    assert points.status_code == 200

    cases = client.post(f"/api/documents/{document_id}/cases", json={"use_llm": False, "wait": False})
    assert cases.status_code == 409
    assert "互斥" in cases.json()["detail"]
    assert len(captured) == 1
    app.dependency_overrides.clear()
