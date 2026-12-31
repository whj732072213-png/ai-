"""P0 新能力的 API 契约测试。

覆盖批次 D+ 的 merge / review 端点、失效（stale）字段下发、
失效需求生成拦截、批量审核预演、执行与导出过滤失效资产、质疑点汇总。
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import BusinessRule, Clarification, Requirement, TestCase, TestPoint


@pytest.fixture()
def client():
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
        app.dependency_overrides.pop(get_db, None)


def _seed(db, *, stale=False, superseded_by=None, review_status="draft", project_id=1):
    requirement = Requirement(
        document_id=1,
        document_version_id=1,
        project_id=project_id,
        title="员工请假申请",
        description="员工提交请假申请。",
        fingerprint=f"req-{project_id}-{id(db)}",
        stale=stale,
        meta={"superseded_by": superseded_by} if superseded_by else {},
        review_status=review_status,
    )
    db.add(requirement)
    db.flush()
    rule = BusinessRule(
        requirement_id=requirement.id,
        name="超过三天HR二次审批",
        description="超过三天需 HR 二次审批",
        rule_type="state",
        is_explicit=True,
        needs_confirmation=False,
        fingerprint=f"rule-{requirement.id}",
    )
    db.add(rule)
    db.flush()
    point = TestPoint(
        requirement_id=requirement.id,
        project_id=project_id,
        title="审批点",
        description="d",
        source="requirement",
        fingerprint=f"tp-{requirement.id}",
    )
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id,
        requirement_id=requirement.id,
        project_id=project_id,
        name="审批用例",
        case_type="api",
        status="approved",
        request={"method": "GET", "path": "/x"},
        assertions=[{"type": "status_code", "expect": 200}],
        fingerprint=f"tc-{requirement.id}",
    )
    db.add(case)
    db.commit()
    return requirement.id, rule.id, point.id, case.id


# --------------------------------------------------------------------------
# merge / review 端点契约
# --------------------------------------------------------------------------


def test_merge_requirement_api_contract(client):
    api, session_factory = client
    db = session_factory()
    source_id, _, _, _ = _seed(db)
    target_id, _, _, _ = _seed(db)
    db.close()

    resp = api.post(f"/api/requirements/{source_id}/merge", json={"target_id": target_id})
    assert resp.status_code == 200
    body = resp.json()
    assert body["merged"] is True
    assert body["source_id"] == source_id
    assert body["target_id"] == target_id

    db = session_factory()
    source = db.get(Requirement, source_id)
    assert source.stale is True
    assert source.meta.get("superseded_by") == target_id
    db.close()


def test_merge_rejects_cross_project(client):
    api, session_factory = client
    db = session_factory()
    source_id, _, _, _ = _seed(db, project_id=1)
    target_id, _, _, _ = _seed(db, project_id=2)
    db.close()

    resp = api.post(f"/api/requirements/{source_id}/merge", json={"target_id": target_id})
    assert resp.status_code == 200
    assert resp.json()["merged"] is False
    assert "同一项目" in resp.json()["error"]


def test_review_requirement_api_contract(client, monkeypatch):
    from app.schemas import RequirementReviewFinding, RequirementReviewResult

    api, session_factory = client
    db = session_factory()
    requirement_id, _, _, _ = _seed(db)
    db.close()

    fake = RequirementReviewResult(
        findings=[
            RequirementReviewFinding(
                kind="ambiguity", question="天数按工作日还是自然日？", reason="未说明口径", severity="high"
            ),
            RequirementReviewFinding(kind="incomplete", question="缺驳回分支", reason="描述不完整", severity="medium"),
        ]
    )
    monkeypatch.setattr("app.core.llm_client.call_structured", lambda *a, **k: (fake, False))
    monkeypatch.setattr(
        "app.core.llm_client._resolve_config",
        lambda: {"api_key": "k", "base_url": "https://x/v1", "model": "m", "temperature": 0},
    )

    resp = api.post(f"/api/requirements/{requirement_id}/review", params={"wait": "true"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["inserted"] == 2
    assert body.get("degraded") is not True

    clar = api.get(f"/api/requirements/{requirement_id}/clarifications").json()
    kinds = {item["kind"] for item in clar}
    assert {"ambiguity", "incomplete"} <= kinds
    assert all(item["reason"] for item in clar)


def test_review_requirement_degraded_when_llm_unavailable(client, monkeypatch):
    """模型不可用时必须显式标记降级，不能让用户以为「0 条 = 需求没问题」。"""
    api, session_factory = client
    db = session_factory()
    requirement_id, _, _, _ = _seed(db)
    db.close()

    def boom(*a, **k):
        raise RuntimeError("no key")

    from app.core.llm_client import LLMUnavailableError

    def raise_unavailable(*a, **k):
        raise LLMUnavailableError("LLM API key not configured")

    monkeypatch.setattr("app.core.llm_client.call_structured", raise_unavailable)

    resp = api.post(f"/api/requirements/{requirement_id}/review", params={"wait": "true"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["degraded"] is True
    assert body["degraded_message"]
    assert body["llm"]["status"] == "unavailable"


def test_clarification_summary_endpoint(client):
    api, session_factory = client
    db = session_factory()
    requirement_id, _, _, _ = _seed(db)
    db.add(Clarification(requirement_id=requirement_id, question="待处理问题", reason="r", kind="ambiguity", status="open"))
    db.add(Clarification(requirement_id=requirement_id, question="已解决", reason="r", kind="incomplete", status="resolved"))
    db.commit()
    db.close()

    body = api.get("/api/clarifications/summary").json()
    assert body["pending"] == 1
    assert body["by_kind"].get("ambiguity") == 1


# --------------------------------------------------------------------------
# 失效字段下发
# --------------------------------------------------------------------------


def test_requirement_list_exposes_stale_and_clarification_count(client):
    api, session_factory = client
    db = session_factory()
    requirement_id, _, _, _ = _seed(db, stale=True, superseded_by=42)
    db.add(Clarification(requirement_id=requirement_id, question="待澄清", reason="r", kind="ambiguity", status="open"))
    db.commit()
    db.close()

    items = api.get("/api/requirements", params={"size": 50}).json()["items"]
    row = next(item for item in items if item["id"] == requirement_id)
    assert row["stale"] is True
    assert row["superseded_by"] == 42
    assert row["pending_clarification_count"] == 1


def test_testcase_and_testpoint_lists_expose_stale_and_reason(client):
    api, session_factory = client
    db = session_factory()
    _, _, point_id, case_id = _seed(db)
    db.get(TestCase, case_id).stale = True
    db.get(TestPoint, point_id).review_reason = "规则「X」尚未人工确认"
    db.commit()
    db.close()

    cases = api.get("/api/testcases", params={"size": 50}).json()["items"]
    case = next(item for item in cases if item["id"] == case_id)
    assert case["stale"] is True

    points = api.get("/api/testpoints", params={"size": 50}).json()["items"]
    point = next(item for item in points if item["id"] == point_id)
    assert point["review_reason"] == "规则「X」尚未人工确认"


# --------------------------------------------------------------------------
# 失效需求的拦截与过滤
# --------------------------------------------------------------------------


def test_stale_requirement_testpoint_generation_returns_409(client):
    api, session_factory = client
    db = session_factory()
    requirement_id, _, _, _ = _seed(db, stale=True, superseded_by=99)
    db.close()

    resp = api.post(f"/api/requirements/{requirement_id}/testpoints/generate", json={"dry_run": False})
    assert resp.status_code == 409
    assert "失效" in resp.json()["detail"]
    assert "#99" in resp.json()["detail"]


def test_execution_skips_stale_cases(client, monkeypatch):
    from app.runner import service as runner_service

    api, session_factory = client
    db = session_factory()
    # No environment now selects only unassigned assets; this test isolates
    # stale filtering while retaining its original assertions.
    _, _, point_id, case_id = _seed(db, project_id=None)
    db.get(TestCase, case_id).stale = True
    db.commit()
    db.close()

    captured = {}

    class FakeProcess:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(command, **kwargs):
        captured["command"] = command
        return FakeProcess()

    monkeypatch.setattr(runner_service.subprocess, "run", fake_run)
    summary = runner_service.run_execution(db_session := session_factory(), statuses=("approved",))
    db_session.close()

    assert summary["total"] == 0
    assert summary["skipped_stale"] == 1


def test_export_skips_stale_cases(client):
    from pathlib import Path

    from app.casegen.excel_export import export_cases_excel
    from app.casegen.exporter import export_pytest

    api, session_factory = client
    db = session_factory()
    _, _, _, case_id = _seed(db)
    db.get(TestCase, case_id).stale = True
    db.commit()
    db.close()

    db = session_factory()
    pytest_output = Path("storage/exported_stale.py")
    excel_output = Path("storage/exports/stale.xlsx")
    try:
        result = export_pytest(db, output=str(pytest_output), statuses=("approved",))
        assert result["cases"] == 0
        assert result["skipped_stale"] == 1

        excel = export_cases_excel(db, output=str(excel_output), statuses=("approved",), case_type="api")
        assert excel["count"] == 0
        assert excel["skipped_stale"] == 1
    finally:
        # 导出路径必须落在 storage 内（安全约束），测试结束后自行清理产物
        db.close()
        pytest_output.unlink(missing_ok=True)
        excel_output.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# 批量审核预演
# --------------------------------------------------------------------------


def test_bulk_review_dry_run_reports_needs_review_and_stale(client):
    api, session_factory = client
    db = session_factory()
    requirement_id, _, point_id, case_id = _seed(db, review_status="needs_review")
    db.get(TestPoint, point_id).review_status = "needs_review"
    db.get(TestPoint, point_id).stale = True
    db.get(TestCase, case_id).status = "needs_review"
    db.commit()
    db.close()

    req_preview = api.post(
        "/api/requirements/bulk-review",
        json={"ids": [requirement_id], "action": "approve", "dry_run": True},
    ).json()
    assert req_preview["dry_run"] is True
    assert req_preview["needs_review"] == 1

    point_preview = api.post(
        "/api/testpoints/bulk-review",
        json={"ids": [point_id], "action": "approve", "dry_run": True},
    ).json()
    assert point_preview["needs_review"] == 1
    assert point_preview["stale"] == 1

    case_preview = api.post(
        "/api/testcases/bulk-review",
        json={"ids": [case_id], "action": "approve", "dry_run": True},
    ).json()
    assert case_preview["needs_review"] == 1

    # 预演不得真的改状态
    db = session_factory()
    assert db.get(Requirement, requirement_id).review_status == "needs_review"
    assert db.get(TestPoint, point_id).review_status == "needs_review"
    db.close()
