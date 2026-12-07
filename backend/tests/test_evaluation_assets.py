"""docs/plans/29 阶段 1：评测对象通用化回归测试（需求/测试点链接入评测中心）。"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import BusinessRule, Document, EvaluationRun, Project, Requirement, TestPoint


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


def _seed(client, session_factory):
    project = client.post("/api/projects", json={"name": "评测通用化项目"}).json()
    project_id = project["id"]
    db = session_factory()
    document = Document(name="prd.md", project_id=project_id, doc_type="markdown", raw="员工入职需主管审批。审批通过后才能创建员工账号。", content_hash="h1", version=1)
    db.add(document)
    db.flush()
    req_ok = Requirement(
        document_id=document.id, project_id=project_id, title="员工入职审批", description="审批通过后创建账号。",
        reasoning_type="explicit", review_status="draft", priority="P1", fingerprint="fp-1",
    )
    req_weak = Requirement(
        document_id=document.id, project_id=project_id, title="弱需求", description="",
        reasoning_type="inferred", review_status="draft", priority="P2", fingerprint="fp-2",
    )
    db.add_all([req_ok, req_weak])
    db.flush()
    rule = BusinessRule(requirement_id=req_ok.id, name="审批通过后才能创建账号", is_explicit=True, needs_confirmation=False, stale=False)
    db.add(rule)
    db.flush()
    point_ok = TestPoint(
        project_id=project_id, requirement_id=req_ok.id, title="审批通过后创建账号", source="requirement",
        review_status="draft", priority="P1", expected_behavior="创建成功",
        rule_refs=[{"rule_id": rule.id, "name": rule.name, "explicit": True}], fingerprint="tp-1",
    )
    point_bad = TestPoint(
        project_id=project_id, requirement_id=req_weak.id, title="坏关联点", source="requirement",
        review_status="draft", priority="P2", expected_behavior="视情况处理",
        rule_refs=[{"rule_id": 999999, "name": "不存在的规则", "explicit": True}], fingerprint="tp-2",
    )
    db.add_all([point_ok, point_bad])
    db.commit()
    ids = {"project": project_id, "document": document.id, "req_ok": req_ok.id, "req_weak": req_weak.id, "point_ok": point_ok.id, "point_bad": point_bad.id}
    db.close()
    return ids


def test_requirement_chain_evaluation(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)

    run = test_client.post("/api/evaluations/runs", json={
        "project_id": ids["project"],
        "target_type": "requirement",
        "source_type": "document",
        "source_ref": f"doc:{ids['document']}",
    }).json()
    assert run.get("id"), run
    executed = test_client.post(f"/api/evaluations/runs/{run['id']}/execute", params={"wait": True})
    assert executed.status_code == 200
    detail = test_client.get(f"/api/evaluations/runs/{run['id']}").json()
    assert detail["status"] == "completed"
    summary = detail["metric_summary"] or {}
    # 结构：req_weak 缺描述 → failed
    assert summary["structure"]["numerator"] == 1 and summary["structure"]["denominator"] == 2
    # 状态一致性：inferred + draft → failed（req_weak）
    assert summary["state_consistency"]["numerator"] == 1
    # 证据可追溯：两条都无证据 → needs_review
    assert summary["evidence_traceable"]["denominator"] == 2

    samples = test_client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 20}).json()
    assert len(samples["items"]) == 2
    by_ref = {item["target_ref"]: item for item in samples["items"]}
    assert "state_inconsistent" in by_ref[f"requirement:{ids['req_weak']}"]["issue_codes"]
    assert "title_or_description_empty" in by_ref[f"requirement:{ids['req_weak']}"]["issue_codes"]


def test_testpoint_chain_evaluation(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)

    run = test_client.post("/api/evaluations/runs", json={
        "project_id": ids["project"],
        "target_type": "testpoint",
        "source_type": "manual_selection",
        "case_ids": [ids["point_ok"], ids["point_bad"]],
    }).json()
    executed = test_client.post(f"/api/evaluations/runs/{run['id']}/execute", params={"wait": True})
    assert executed.status_code == 200
    detail = test_client.get(f"/api/evaluations/runs/{run['id']}").json()
    assert detail["status"] == "completed"
    summary = detail["metric_summary"] or {}
    # 关联：point_bad 的 rule_id 999999 不属于该需求 → failed
    assert summary["association"]["numerator"] == 1
    assert summary["association"]["denominator"] == 2
    # 预期可判定：point_bad「视情况处理」→ needs_review
    assert summary["expected_verifiable"]["denominator"] == 2

    samples = test_client.get(f"/api/evaluations/runs/{run['id']}/samples", params={"page": 1, "size": 20}).json()
    by_ref = {item["target_ref"]: item for item in samples["items"]}
    bad = by_ref[f"testpoint:{ids['point_bad']}"]
    assert "rule_refs_invalid" in bad["issue_codes"]
    assert "vague_expected" in bad["issue_codes"]


def test_asset_run_rejects_unsupported_sources(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)
    response = test_client.post("/api/evaluations/runs", json={
        "project_id": ids["project"],
        "target_type": "requirement",
        "source_type": "generation_batch",
    })
    assert response.status_code == 400
    assert "批次" in response.json()["detail"]


def test_asset_run_requires_metric(client):
    test_client, session_factory = client
    ids = _seed(test_client, session_factory)
    response = test_client.post("/api/evaluations/runs", json={
        "project_id": ids["project"],
        "target_type": "requirement",
        "source_type": "document",
        "source_ref": f"doc:{ids['document']}",
        "metrics": {"structure": False, "evidence_traceable": False, "state_consistency": False, "duplicate": False},
    })
    assert response.status_code == 400
    assert "至少开启一项" in response.json()["detail"]
