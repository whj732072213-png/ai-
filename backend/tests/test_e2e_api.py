"""Web E2E 冒烟模块后端 API（WP2a）：环境/场景/套件 CRUD + 审核/版本/软删/加密（docs/plans/34 §9.1）。"""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e.validation import compute_requires_write, validate_scenario_steps
from app.main import app
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EScenarioVersion, E2ESuite, ReviewRecord

VALID_STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "fill", "target": {"type": "label", "name": "用户名"}, "value": "tester"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]

WRITE_STEPS = [
    {"action": "navigate", "url": "/form"},
    {"action": "fill", "target": {"type": "label", "name": "员工姓名"}, "value": "E2E测试"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
    {"action": "assert_text", "target": {"type": "text", "name": "保存成功"}, "expected": "保存成功"},
]


def _setup():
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
    return TestClient(app), session_factory


def _finish():
    app.dependency_overrides.clear()


def _create_env(client, code="hr-test", base_url="http://127.0.0.1:8100", **kwargs):
    payload = {"name": "HR 测试环境", "code": code, "base_url": base_url, **kwargs}
    return client.post("/api/e2e/environments", json=payload)


def _create_scenario(client, code="smoke-restore", steps=None, **kwargs):
    payload = {"name": "失效需求恢复冒烟", "code": code, "steps": steps or VALID_STEPS, **kwargs}
    return client.post("/api/e2e/scenarios", json=payload)


# ---------------------------------------------------------------- 环境管理


def test_env_create_and_password_masking():
    client, session_factory = _setup()
    response = _create_env(client, auth_mode="form", auth_username="tester", auth_password="secret-123")
    assert response.status_code == 200
    data = response.json()
    assert data["has_password"] is True
    assert "password_encrypted" not in data["auth_config"]
    assert "secret-123" not in str(data)

    # 列表、创建和详情各自走正式响应模型，重新读取也必须保留掩码。
    detail = client.get(f"/api/e2e/environments/{data['id']}")
    assert detail.status_code == 200
    assert detail.json() == data
    assert client.get("/api/e2e/environments").json()["items"] == [data]

    db = session_factory()
    env = db.query(E2EEnvironment).first()
    assert env.auth_config["password_encrypted"] != "secret-123"  # 加密落库
    assert env.auth_config["password_encrypted"].startswith("gAAAA")
    db.close()
    _finish()


def test_env_create_rejects_metadata_url():
    client, _ = _setup()
    response = _create_env(client, code="evil", base_url="http://169.254.169.254/latest/meta-data")
    assert response.status_code == 400
    assert "网络目标校验失败" in response.json()["detail"]["message"]
    _finish()


def test_env_create_duplicate_code_400():
    client, _ = _setup()
    assert _create_env(client).status_code == 200
    assert _create_env(client).status_code == 400
    _finish()


def test_env_soft_delete_and_recreate_same_code():
    client, session_factory = _setup()
    created = _create_env(client).json()
    assert client.delete(f"/api/e2e/environments/{created['id']}").status_code == 200
    assert client.get(f"/api/e2e/environments/{created['id']}").status_code == 404
    assert client.get("/api/e2e/environments").json()["total"] == 0
    # 软删后允许同名重建（部分唯一索引只约束活跃行）
    assert _create_env(client).status_code == 200
    db = session_factory()
    assert db.query(E2EEnvironment).count() == 2
    db.close()
    _finish()


def test_env_delete_blocked_by_active_run():
    client, session_factory = _setup()
    created = _create_env(client).json()
    db = session_factory()
    db.add(E2ERun(environment_id=created["id"], status="running"))
    db.commit()
    db.close()
    assert client.delete(f"/api/e2e/environments/{created['id']}").status_code == 409
    _finish()


def test_env_update_keeps_password_when_empty():
    client, session_factory = _setup()
    created = _create_env(client, auth_mode="form", auth_password="secret-123").json()
    update = {"name": "改名", "code": "hr-test", "base_url": "http://127.0.0.1:8100", "auth_mode": "form", "auth_password": ""}
    response = client.put(f"/api/e2e/environments/{created['id']}", json=update)
    assert response.status_code == 200
    db = session_factory()
    env = db.get(E2EEnvironment, created["id"])
    assert env.auth_config["password_encrypted"].startswith("gAAAA")  # 凭证未被清空
    db.close()
    _finish()


# ---------------------------------------------------------------- 场景校验与审核


def test_scenario_create_rejects_invalid_step():
    client, _ = _setup()
    bad = [{"action": "click", "target": {"type": "role", "name": "缺少 role"}}]
    response = _create_scenario(client, steps=bad)
    assert response.status_code == 400
    assert response.json()["detail"]["errors"]
    _finish()


def test_scenario_create_computes_requires_write():
    client, _ = _setup()
    response = _create_scenario(client, code="smoke-write", steps=WRITE_STEPS, cleanup_steps=[{"action": "navigate", "url": "/list"}])
    assert response.status_code == 200
    assert response.json()["requires_write"] is True
    response2 = _create_scenario(client, code="smoke-read", steps=VALID_STEPS)
    assert response2.json()["requires_write"] is False
    _finish()


def test_scenario_approve_requires_assertion():
    client, _ = _setup()
    no_assert = [{"action": "navigate", "url": "/login"}, {"action": "reload"}]
    created = _create_scenario(client, code="no-assert", steps=no_assert).json()
    assert client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": ""}).status_code == 400
    _finish()


def test_scenario_approve_requires_cleanup_for_write():
    client, _ = _setup()
    created = _create_scenario(client, code="write-no-cleanup", steps=WRITE_STEPS).json()
    response = client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": ""})
    assert response.status_code == 400
    assert any("清理步骤" in error for error in response.json()["detail"]["errors"])
    _finish()


def test_scenario_approve_writes_review_record():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    response = client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": "人工确认"})
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"
    db = session_factory()
    record = db.query(ReviewRecord).filter(ReviewRecord.target_type == "e2e_scenario", ReviewRecord.action == "approve").first()
    assert record is not None
    assert record.reason == "人工确认"
    db.close()
    _finish()


def test_scenario_edit_approved_bumps_version_and_resets_draft():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={})
    payload = {"name": "失效需求恢复冒烟 v2", "code": "smoke-restore", "steps": VALID_STEPS}
    response = client.put(f"/api/e2e/scenarios/{created['id']}", json=payload)
    assert response.status_code == 200
    assert response.json()["review_status"] == "draft"
    assert response.json()["current_version"] == 2

    db = session_factory()
    versions = db.query(E2EScenarioVersion).filter(E2EScenarioVersion.scenario_id == created["id"]).all()
    assert [item.version for item in versions] == [1, 2]
    db.close()
    _finish()


def test_scenario_edit_draft_no_version_bump():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    payload = {"name": "改名", "code": "smoke-restore", "steps": VALID_STEPS}
    assert client.put(f"/api/e2e/scenarios/{created['id']}", json=payload).json()["current_version"] == 1
    db = session_factory()
    assert db.query(E2EScenarioVersion).count() == 1
    db.close()
    _finish()


def test_scenario_reject_and_reapprove():
    client, _ = _setup()
    created = _create_scenario(client).json()
    assert client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={}).json()["review_status"] == "approved"
    assert client.post(f"/api/e2e/scenarios/{created['id']}/reject", json={"reason": "断言需补充"}).json()["review_status"] == "draft"
    assert client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={}).json()["review_status"] == "approved"
    assert client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={}).status_code == 409
    _finish()


def test_scenario_clone():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    cloned = client.post(f"/api/e2e/scenarios/{created['id']}/clone").json()
    assert cloned["id"] != created["id"]
    assert cloned["review_status"] == "draft"
    assert cloned["steps"] == created["steps"]
    db = session_factory()
    assert db.query(E2EScenario).filter(E2EScenario.deleted_at.is_(None)).count() == 2
    db.close()
    _finish()


def test_scenario_history_endpoint():
    client, _ = _setup()
    created = _create_scenario(client).json()
    client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={})
    client.put(f"/api/e2e/scenarios/{created['id']}", json={"name": "v2", "code": "smoke-restore", "steps": VALID_STEPS})
    history = client.get(f"/api/e2e/scenarios/{created['id']}/history").json()
    assert history["current_version"] == 2
    assert [item["version"] for item in history["items"]] == [2, 1]
    _finish()


def test_scenario_delete_blocked_by_suite_ref():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    client.post("/api/e2e/suites", json={"name": "冒烟套件", "scenario_refs": [{"scenario_id": created["id"], "version": 1}]})
    response = client.delete(f"/api/e2e/scenarios/{created['id']}")
    assert response.status_code == 409
    assert "被套件" in response.json()["detail"]
    _finish()


def test_scenario_soft_delete_filters_list():
    client, session_factory = _setup()
    created = _create_scenario(client).json()
    assert client.delete(f"/api/e2e/scenarios/{created['id']}").status_code == 200
    assert client.get(f"/api/e2e/scenarios/{created['id']}").status_code == 404
    assert client.get("/api/e2e/scenarios").json()["total"] == 0
    db = session_factory()
    assert db.query(E2EScenario).count() == 1  # 软删行仍在
    db.close()
    _finish()


def test_scenario_validate_endpoint():
    client, _ = _setup()
    response = client.post("/api/e2e/scenarios/validate", json={"steps": WRITE_STEPS, "cleanup_steps": []})
    data = response.json()
    assert data["requires_write"] is True
    assert data["valid"] is False  # 写操作无清理步骤
    ok = client.post("/api/e2e/scenarios/validate", json={"steps": VALID_STEPS, "cleanup_steps": []})
    assert ok.json()["valid"] is True
    _finish()


# ---------------------------------------------------------------- 套件管理


def test_validate_extract_rules():
    client, _ = _setup()
    good = [
        {"action": "navigate", "url": "/list"},
        {"action": "assert_text", "target": {"type": "text", "name": "员工列表"}, "expected": "员工列表",
         "extract": {"from": "text", "as": "list_title"}},
    ]
    assert client.post("/api/e2e/scenarios/validate", json={"steps": good, "cleanup_steps": []}).json()["valid"] is True
    bad_cases = [
        [{"action": "click", "target": {"type": "role", "role": "button", "name": "保存"},
          "extract": {"from": "text", "as": "x"}}],
        [{"action": "assert_text", "target": {"type": "text", "name": "x"}, "expected": "x",
          "extract": {"from": "url", "as": "x"}}],
        [{"action": "assert_count", "target": {"type": "role", "role": "button", "name": "x"}, "expected": 1,
          "extract": {"from": "count", "as": "1bad"}}],
    ]
    for steps in bad_cases:
        result = client.post("/api/e2e/scenarios/validate", json={"steps": steps, "cleanup_steps": []}).json()
        assert result["valid"] is False
        assert any("extract" in error for error in result["errors"])
    _finish()


def test_suite_crud_roundtrip_and_audit():
    client, session_factory = _setup()
    # 43 号 P4.1：保存套件时校验引用场景存在/未删/同项目——先造一个真实场景再引用
    scenario = client.post(
        "/api/e2e/scenarios",
        json={"name": "引用目标场景", "code": "ref-target", "steps": VALID_STEPS, "cleanup_steps": []},
    ).json()
    scenario_id = scenario["id"]
    created = client.post("/api/e2e/suites", json={"name": "HR 核心冒烟", "scenario_refs": []})
    assert created.status_code == 200
    suite_id = created.json()["id"]

    updated = client.put(f"/api/e2e/suites/{suite_id}", json={"name": "HR 核心冒烟 v2", "scenario_refs": [{"scenario_id": scenario_id, "version": 1}]})
    assert updated.status_code == 200
    assert updated.json()["scenario_refs"][0]["scenario_id"] == scenario_id

    assert client.get(f"/api/e2e/suites/{suite_id}").json()["name"] == "HR 核心冒烟 v2"
    assert client.delete(f"/api/e2e/suites/{suite_id}").status_code == 200
    assert client.get(f"/api/e2e/suites/{suite_id}").status_code == 404

    db = session_factory()
    actions = [record.action for record in db.query(ReviewRecord).filter(ReviewRecord.target_type == "e2e_suite").all()]
    assert "create" in actions and "edit" in actions and "delete" in actions
    db.close()
    _finish()


def test_suite_delete_blocked_by_active_run():
    client, session_factory = _setup()
    created = client.post("/api/e2e/suites", json={"name": "套件"}).json()
    db = session_factory()
    db.add(E2ERun(suite_id=created["id"], status="preparing"))
    db.commit()
    db.close()
    assert client.delete(f"/api/e2e/suites/{created['id']}").status_code == 409
    _finish()


# ---------------------------------------------------------------- 校验纯函数


def test_validation_pure_functions():
    assert validate_scenario_steps([]) == ["场景必须包含至少一个步骤"]
    assert validate_scenario_steps([{"action": "eval"}])
    assert compute_requires_write(VALID_STEPS) is False
    assert compute_requires_write(WRITE_STEPS) is True
    assert compute_requires_write([{"action": "click", "target": {"type": "role", "role": "button", "name": "禁用"}}]) is True
