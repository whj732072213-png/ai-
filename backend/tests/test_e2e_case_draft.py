"""方案 57 迭代 1：功能用例 → E2E 场景草稿、来源链、ack 门禁、级联与执行防御。"""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e import case_draft
from app.main import app
from app.models import (
    Document,
    E2EEnvironment,
    E2EScenario,
    E2ESuite,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), factory


def _seed(factory, *, case_status="approved", expected="员工列表显示", steps=None, project_name="HR"):
    db = factory()
    project = Project(name=project_name)
    db.add(project)
    db.flush()
    document = Document(name="PRD", fmt="markdown", content_hash=f"h-{project.id}", raw="# PRD", project_id=project.id)
    db.add(document)
    db.flush()
    requirement = Requirement(
        project_id=project.id,
        document_id=document.id,
        module_name="员工管理",
        title="查看员工列表",
        description="打开员工列表并查看详情",
        review_status="approved",
        priority="P1",
    )
    db.add(requirement)
    db.flush()
    point = TestPoint(
        project_id=project.id,
        requirement_id=requirement.id,
        module_name="员工管理",
        title="员工列表可查看",
        expected_behavior="列表展示员工数据",
        review_status="approved",
    )
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id,
        name="查看员工列表",
        case_type="functional",
        status=case_status,
        steps=steps or ["打开员工列表", "点击「查看」"],
        expected_result=expected,
        project_id=project.id,
        requirement_id=requirement.id,
        module_name="员工管理",
        version=1,
    )
    db.add(case)
    db.commit()
    ids = {"project": project.id, "requirement": requirement.id, "point": point.id, "case": case.id}
    db.close()
    return ids


def _draft():
    return case_draft.CaseDraft(
        name="查看员工列表草稿",
        module="员工管理",
        description="打开列表并验证",
        priority="P1",
        steps=[
            case_draft.CaseDraftStep(action="navigate", url="/employees"),
            case_draft.CaseDraftStep(action="click", target={"type": "text", "name": "查看"}),
            case_draft.CaseDraftStep(action="assert_text", target={"type": "text", "name": "员工列表显示"}, expected="员工列表显示"),
        ],
        cleanup_steps=[],
        uncertainties=["定位器需人工校对"],
        risk_notes=[],
    )


def _patch_llm(monkeypatch, draft=None):
    def fake(*args, **kwargs):
        return draft or _draft(), False

    monkeypatch.setattr(case_draft, "call_structured", fake)


def test_preview_returns_source_and_verification(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["source"]["test_case_id"] == ids["case"]
    assert data["source"]["source_type"] == "testcase_ai"
    assert data["source_meta"]["source_snapshot"]["test_case_status"] == "approved"
    assert data["verification"]["assertion"]["state"] == "unverified"
    assert data["degraded"] is False
    db = factory()
    assert db.query(E2EScenario).count() == 0
    db.close()
    app.dependency_overrides.clear()


def test_preview_rejects_unapproved_and_api_case(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, case_status="draft")
    _patch_llm(monkeypatch)
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "TESTCASE_NOT_APPROVED"

    db = factory()
    case = db.get(TestCase, ids["case"])
    case.status = "approved"
    case.case_type = "api"
    db.commit()
    db.close()
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "TESTCASE_NOT_FUNCTIONAL"
    app.dependency_overrides.clear()


def test_preview_no_assertion_does_not_append_placeholder(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, expected="")
    _patch_llm(monkeypatch, case_draft.CaseDraft(
        name="无断言",
        steps=[case_draft.CaseDraftStep(action="navigate", url="/employees")],
    ))
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["verification"]["assertion"]["state"] == "incomplete"
    assert all(step["action"] != "assert_text" for step in data["steps"])
    app.dependency_overrides.clear()


def test_preview_rejects_external_url(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch, case_draft.CaseDraft(
        name="外链",
        steps=[case_draft.CaseDraftStep(action="navigate", url="https://evil.example/x")],
    ))
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["navigation_unverified"] is True
    assert data["verification"]["navigation"]["ack_required"] is True
    app.dependency_overrides.clear()


def test_preview_blocks_external_url_when_environment_disallows(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    env = E2EEnvironment(name="env", code="env-1", base_url="http://127.0.0.1:8100", project_id=ids["project"])
    db.add(env)
    db.commit()
    env_id = env.id
    db.close()
    _patch_llm(monkeypatch, case_draft.CaseDraft(
        name="外链",
        steps=[case_draft.CaseDraftStep(action="navigate", url="https://evil.example/x")],
    ))
    response = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"], "environment_id": env_id})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "NAVIGATION_ORIGIN_NOT_ALLOWED"
    app.dependency_overrides.clear()


def test_import_creates_draft_with_source_link(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    response = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={
            "items": [{
                "test_case_id": ids["case"],
                "expected_version": 1,
                "expected_content_hash": preview["source"]["test_case_hash"],
            }],
            "wait": True,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "succeeded"
    assert data["result"]["created"] == 1
    db = factory()
    scenario = db.query(E2EScenario).one()
    assert scenario.review_status == "draft"
    assert scenario.source_type == "testcase_ai"
    assert scenario.source_test_case_id == ids["case"]
    assert scenario.source_meta["verification"]["assertion"]["state"] == "unverified"
    db.close()
    app.dependency_overrides.clear()


def test_import_rejects_changed_case_version(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    db = factory()
    case = db.get(TestCase, ids["case"])
    case.steps = ["打开员工列表（已改）"]
    case.version = 2
    db.commit()
    db.close()
    response = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}]},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "SOURCE_CHANGED"
    app.dependency_overrides.clear()


def test_import_rejects_mixed_projects(monkeypatch):
    client, factory = _setup()
    ids1 = _seed(factory, project_name="A")
    ids2 = _seed(factory, project_name="B")
    _patch_llm(monkeypatch)
    db = factory()
    hashes = []
    for case_id in (ids1["case"], ids2["case"]):
        case = db.get(TestCase, case_id)
        hashes.append(case_draft.case_content_hash(case))
    db.close()
    response = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [
            {"test_case_id": ids1["case"], "expected_version": 1, "expected_content_hash": hashes[0]},
            {"test_case_id": ids2["case"], "expected_version": 1, "expected_content_hash": hashes[1]},
        ]},
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "MIXED_PROJECTS"
    app.dependency_overrides.clear()


def _approve(client, scenario_id, acks=None, reason="人工确认"):
    return client.post(f"/api/e2e/scenarios/{scenario_id}/approve", json={"reason": reason, "acks": acks or {}})


def test_approve_requires_acks_and_sets_acknowledged(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    imported = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    ).json()
    scenario_id = imported["result"]["created_items"][0]["scenario_id"]

    blocked = _approve(client, scenario_id)
    assert blocked.status_code == 400
    assert blocked.json()["detail"]["code"] == "APPROVE_GATE_FAILED"

    ok = _approve(client, scenario_id, {"locators": True, "assertions": True, "source_chain": True})
    assert ok.status_code == 200, ok.text
    data = ok.json()
    assert data["review_status"] == "approved"
    assert data["verification"]["locator"]["state"] == "acknowledged"
    assert data["verification"]["assertion"]["state"] == "acknowledged"
    assert data["verification"]["locator"]["state"] != "verified"
    app.dependency_overrides.clear()


def test_approve_blocks_write_without_cleanup(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory, steps=["打开员工列表", "点击「删除」"], expected="已删除")
    _patch_llm(monkeypatch, case_draft.CaseDraft(
        name="删除",
        steps=[
            case_draft.CaseDraftStep(action="navigate", url="/employees"),
            case_draft.CaseDraftStep(action="click", target={"type": "text", "name": "删除"}),
            case_draft.CaseDraftStep(action="assert_text", target={"type": "text", "name": "已删除"}, expected="已删除"),
        ],
        cleanup_steps=[],
    ))
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    assert preview["requires_write"] is True
    assert preview["verification"]["cleanup"]["state"] == "incomplete"
    imported = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    ).json()
    scenario_id = imported["result"]["created_items"][0]["scenario_id"]
    blocked = _approve(client, scenario_id, {"locators": True, "assertions": True, "cleanup": True, "source_chain": True})
    assert blocked.status_code == 400
    detail = blocked.json()["detail"]
    if isinstance(detail, dict):
        assert detail.get("code") in ("QUALITY_INCOMPLETE", "APPROVE_GATE_FAILED")
    app.dependency_overrides.clear()


def test_legacy_ai_requires_explicit_ack():
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    scenario = E2EScenario(
        project_id=ids["project"],
        name="旧 AI 草稿",
        code="AI-1-120000",
        module="员工管理",
        steps=[
            {"action": "navigate", "url": "/employees"},
            {"action": "assert_text", "target": {"type": "text", "name": "员工管理"}, "expected": "员工管理"},
        ],
        cleanup_steps=[],
        source="manual",
        source_type=None,
        source_meta=None,
        requirement_id=ids["requirement"],
        review_status="draft",
        requires_write=False,
    )
    db.add(scenario)
    db.commit()
    scenario_id = scenario.id
    db.close()
    detail = client.get(f"/api/e2e/scenarios/{scenario_id}").json()
    assert detail["legacy_ai_unverified"] is True
    blocked = _approve(client, scenario_id, {"locators": True, "assertions": True})
    assert blocked.status_code == 400
    codes = [item["code"] for item in blocked.json()["detail"]["errors"]]
    assert "LEGACY_AI_ACK_REQUIRED" in codes
    ok = _approve(client, scenario_id, {"locators": True, "assertions": True, "legacy_unverified": True, "source_chain": True})
    assert ok.status_code == 200, ok.text
    assert ok.json()["verification"]["locator"]["state"] == "acknowledged"
    app.dependency_overrides.clear()


def test_case_delete_cascades_scenario_and_blocks_on_suite():
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    scenario = E2EScenario(
        project_id=ids["project"],
        name="来源场景",
        code="AI-C-1",
        module="员工管理",
        steps=[{"action": "navigate", "url": "/employees"}],
        cleanup_steps=[],
        source="ai",
        source_type="testcase_ai",
        source_test_case_id=ids["case"],
        source_test_point_id=ids["point"],
        source_case_version=1,
        source_meta={"meta_version": 2, "verification": {}},
        review_status="draft",
        requires_write=False,
        requirement_id=ids["requirement"],
    )
    db.add(scenario)
    db.commit()
    scenario_id = scenario.id
    suite = E2ESuite(project_id=ids["project"], name="套件", scenario_refs=[{"scenario_id": scenario_id, "version": 1}])
    db.add(suite)
    db.commit()
    db.close()

    blocked = client.delete(f"/api/testcases/{ids['case']}?confirm=true")
    assert blocked.status_code == 409
    db = factory()
    assert db.get(TestCase, ids["case"]).deleted_at is None
    assert db.get(E2EScenario, scenario_id).deleted_at is None
    db.close()

    db = factory()
    db.query(E2ESuite).delete()
    db.commit()
    db.close()
    ok = client.delete(f"/api/testcases/{ids['case']}?confirm=true")
    assert ok.status_code == 200, ok.text
    db = factory()
    assert db.get(TestCase, ids["case"]).deleted_at is not None
    assert db.get(E2EScenario, scenario_id).deleted_at is not None
    db.close()
    app.dependency_overrides.clear()


def test_execution_source_errors_after_upstream_change(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    imported = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    ).json()
    scenario_id = imported["result"]["created_items"][0]["scenario_id"]
    assert _approve(client, scenario_id, {"locators": True, "assertions": True, "source_chain": True}).status_code == 200
    db = factory()
    requirement = db.get(Requirement, ids["requirement"])
    requirement.review_status = "draft"
    db.commit()
    scenario = db.get(E2EScenario, scenario_id)
    errors = case_draft.execution_source_errors(db, scenario)
    assert any("来源链状态已变化" in item for item in errors)
    db.close()
    app.dependency_overrides.clear()


def test_preview_requirement_draft_requires_source_chain_ack_and_reconfirm(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    requirement = db.get(Requirement, ids["requirement"])
    requirement.review_status = "draft"
    db.commit()
    db.close()
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    assert any("来源需求/测试点未审核" in note for note in preview["risk_notes"])
    imported = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    ).json()
    scenario_id = imported["result"]["created_items"][0]["scenario_id"]

    blocked = _approve(client, scenario_id, {"locators": True, "assertions": True})
    assert blocked.status_code == 400
    assert any(item["code"] == "SOURCE_CHAIN_ACK_REQUIRED" for item in blocked.json()["detail"]["errors"])
    ok = _approve(client, scenario_id, {"locators": True, "assertions": True, "source_chain": True})
    assert ok.status_code == 200, ok.text

    db = factory()
    requirement = db.get(Requirement, ids["requirement"])
    requirement.review_status = "needs_review"
    db.commit()
    scenario = db.get(E2EScenario, scenario_id)
    assert any("来源链状态已变化" in item for item in case_draft.execution_source_errors(db, scenario))
    db.close()

    reconfirm = _approve(client, scenario_id, {"locators": True, "assertions": True, "source_chain": True})
    assert reconfirm.status_code == 200, reconfirm.text
    db = factory()
    scenario = db.get(E2EScenario, scenario_id)
    assert case_draft.execution_source_errors(db, scenario) == []
    db.close()
    app.dependency_overrides.clear()


def test_preview_base_url_env_normalizes_and_requires_env(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    env = E2EEnvironment(name="env", code="env-2", base_url="http://127.0.0.1:8100/app", project_id=ids["project"])
    db.add(env)
    db.commit()
    env_id = env.id
    db.close()
    _patch_llm(monkeypatch, case_draft.CaseDraft(
        name="变量 URL",
        steps=[case_draft.CaseDraftStep(action="navigate", url="${base_url}/employees")],
    ))
    no_env = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]})
    assert no_env.status_code == 400
    assert no_env.json()["detail"]["code"] == "ENVIRONMENT_REQUIRED_FOR_VARIABLE_URL"
    with_env = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"], "environment_id": env_id})
    assert with_env.status_code == 200, with_env.text
    assert with_env.json()["steps"][0]["url"] == "/app/employees"
    app.dependency_overrides.clear()


def test_duplicate_import_is_skipped(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    item = {"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}
    first = client.post("/api/e2e/ai/testcase-drafts/import", json={"items": [item], "wait": True}).json()
    assert first["result"]["created"] == 1
    second = client.post("/api/e2e/ai/testcase-drafts/import", json={"items": [item], "wait": True}).json()
    assert second["result"]["created"] == 0
    assert second["result"]["skipped"] == 1
    db = factory()
    assert db.query(E2EScenario).count() == 1
    db.close()
    app.dependency_overrides.clear()


def test_execution_snapshot_freezes_source(monkeypatch):
    from app.e2e.service import _executable_snapshot

    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    imported = client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    ).json()
    scenario_id = imported["result"]["created_items"][0]["scenario_id"]
    assert _approve(client, scenario_id, {"locators": True, "assertions": True, "source_chain": True}).status_code == 200
    db = factory()
    # 来源快照夹具含点击交互，使用隔离环境；此处验证来源冻结而非隔离拒绝。
    env = E2EEnvironment(name="env", code="env-3", base_url="http://127.0.0.1:8100", project_id=ids["project"], isolated=True)
    db.add(env)
    db.commit()
    scenario = db.get(E2EScenario, scenario_id)
    executable, skipped = _executable_snapshot(db, [scenario], env, strict=True)
    assert skipped == []
    assert executable[0]["source"]["test_case"]["id"] == ids["case"]
    assert executable[0]["verification"]["assertion"]["state"] == "acknowledged"
    db.close()
    app.dependency_overrides.clear()


def test_testpoint_and_requirement_delete_block_on_any_suite_phase():
    client, factory = _setup()
    ids = _seed(factory)
    db = factory()
    scenario = E2EScenario(
        project_id=ids["project"],
        name="来源场景-阶段",
        code="AI-C-2",
        module="员工管理",
        steps=[{"action": "navigate", "url": "/employees"}],
        cleanup_steps=[],
        source="ai",
        source_type="testcase_ai",
        source_test_case_id=ids["case"],
        source_test_point_id=ids["point"],
        source_case_version=1,
        source_meta={"meta_version": 2, "verification": {}},
        review_status="draft",
        requires_write=False,
        requirement_id=ids["requirement"],
    )
    db.add(scenario)
    db.commit()
    scenario_id = scenario.id
    suite = E2ESuite(project_id=ids["project"], name="前置套件", scenario_refs=[], setup_refs=[{"scenario_id": scenario_id, "version": 1}])
    db.add(suite)
    db.commit()
    db.close()

    blocked = client.delete(f"/api/testpoints/{ids['point']}?confirm=true")
    assert blocked.status_code == 409
    db = factory()
    assert db.get(TestPoint, ids["point"]).deleted_at is None
    assert db.get(E2EScenario, scenario_id).deleted_at is None
    db.query(E2ESuite).delete()
    db.commit()
    db.close()

    db = factory()
    suite = E2ESuite(project_id=ids["project"], name="清理套件", scenario_refs=[], teardown_refs=[{"scenario_id": scenario_id, "version": 1}])
    db.add(suite)
    db.commit()
    db.close()
    blocked2 = client.delete(f"/api/requirements/{ids['requirement']}?confirm=true")
    assert blocked2.status_code == 409
    db = factory()
    assert db.get(Requirement, ids["requirement"]).deleted_at is None
    db.query(E2ESuite).delete()
    db.commit()
    db.close()
    ok = client.delete(f"/api/requirements/{ids['requirement']}?confirm=true")
    assert ok.status_code == 200, ok.text
    db = factory()
    assert db.get(E2EScenario, scenario_id).deleted_at is not None
    db.close()
    app.dependency_overrides.clear()


def test_testcase_detail_lists_generated_scenarios(monkeypatch):
    client, factory = _setup()
    ids = _seed(factory)
    _patch_llm(monkeypatch)
    preview = client.post("/api/e2e/ai/testcase-draft", json={"test_case_id": ids["case"]}).json()
    client.post(
        "/api/e2e/ai/testcase-drafts/import",
        json={"items": [{"test_case_id": ids["case"], "expected_version": 1, "expected_content_hash": preview["source"]["test_case_hash"]}], "wait": True},
    )
    detail = client.get(f"/api/testcases/{ids['case']}").json()
    assert detail["content_hash"]
    assert len(detail["e2e_scenarios"]) == 1
    assert detail["e2e_scenarios"][0]["source_type"] == "testcase_ai"
    app.dependency_overrides.clear()
