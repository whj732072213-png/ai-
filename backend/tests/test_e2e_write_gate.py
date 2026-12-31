"""R1 P1-02 写操作门禁回归：服务端最终裁定 + 启发式覆盖 + 审核/执行重验。"""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e.validation import compute_requires_write
from app.main import app
from app.models import E2EEnvironment, E2EScenario, E2ESuite

VALID_STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]
WRITE_STEPS = [
    {"action": "navigate", "url": "/form"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
    {"action": "assert_text", "target": {"type": "text", "name": "保存成功"}, "expected": "保存成功"},
]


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


def _finish():
    app.dependency_overrides.clear()


def _create_scenario(client, code, steps, **kwargs):
    payload = {"name": "门禁用例", "code": code, "steps": steps, **kwargs}
    return client.post("/api/e2e/scenarios", json=payload)


def test_compute_write_rules_cover_css_testid_nav_and_fill():
    assert compute_requires_write([{"action": "click", "target": {"type": "css", "name": "#submit"}}]) is True
    assert compute_requires_write([{"action": "click", "target": {"type": "test_id", "value": "submit-btn"}}]) is True
    assert compute_requires_write([{"action": "click", "target": {"type": "role", "role": "button", "name": "删除"}}]) is True
    assert compute_requires_write([{"action": "click", "target": {"type": "role", "role": "button", "name": "Save"}}]) is True
    assert compute_requires_write([{"action": "click", "target": {"type": "role", "role": "link", "name": "需求管理"}}]) is False
    assert compute_requires_write([{"action": "click", "target": {"type": "css", "name": "#nav-home"}}]) is False
    assert compute_requires_write([{"action": "fill", "target": {"type": "label", "name": "备注"}, "value": "x"}]) is False


def test_client_false_cannot_downgrade_server_detection():
    client, _ = _setup()
    created = _create_scenario(client, "false-downgrade", WRITE_STEPS, requires_write=False, cleanup_steps=[])
    assert created.status_code == 200
    assert created.json()["requires_write"] is True  # 客户端 false 被忽略

    updated = client.put(
        f"/api/e2e/scenarios/{created.json()['id']}",
        json={"name": "门禁用例", "code": "false-downgrade", "steps": WRITE_STEPS, "requires_write": False},
    )
    assert updated.status_code == 200
    assert updated.json()["requires_write"] is True

    validated = client.post("/api/e2e/scenarios/validate", json={"steps": WRITE_STEPS, "requires_write": False})
    assert validated.json()["requires_write"] is True
    _finish()


def test_client_true_can_raise_readonly():
    client, _ = _setup()
    created = _create_scenario(client, "explicit-true", VALID_STEPS, requires_write=True, cleanup_steps=[{"action": "navigate", "url": "/list"}])
    assert created.status_code == 200
    assert created.json()["requires_write"] is True
    _finish()


def test_nav_menu_and_fill_are_not_write():
    client, _ = _setup()
    steps = [
        {"action": "navigate", "url": "/login"},
        {"action": "fill", "target": {"type": "label", "name": "用户名"}, "value": "tester"},
        {"action": "click", "target": {"type": "role", "role": "link", "name": "需求管理"}},
        {"action": "assert_text", "target": {"type": "text", "name": "需求列表"}, "expected": "需求列表"},
    ]
    created = _create_scenario(client, "readonly-nav", steps)
    assert created.json()["requires_write"] is False
    _finish()


def test_approve_rejects_historical_false_with_write_steps():
    client, factory = _setup()
    db = factory()
    scenario = E2EScenario(
        name="历史只读但含保存",
        code="history-false-write",
        steps=WRITE_STEPS,
        cleanup_steps=[],
        requires_write=False,
        review_status="draft",
    )
    db.add(scenario)
    db.commit()
    scenario_id = scenario.id
    db.close()

    response = client.post(f"/api/e2e/scenarios/{scenario_id}/approve", json={"reason": ""})
    assert response.status_code == 400
    assert "写操作" in str(response.json()["detail"])

    # 重新保存（不传显式 false）→ 服务端升为写；补清理后可审核
    updated = client.put(
        f"/api/e2e/scenarios/{scenario_id}",
        json={
            "name": "历史只读但含保存",
            "code": "history-false-write",
            "steps": WRITE_STEPS,
            "cleanup_steps": [{"action": "navigate", "url": "/list"}],
        },
    )
    assert updated.json()["requires_write"] is True
    assert client.post(f"/api/e2e/scenarios/{scenario_id}/approve", json={"reason": ""}).status_code == 200
    _finish()


def test_edit_steps_cannot_downgrade_imported_write_scenario():
    """P0-04：源码扫描/AI 导入的写场景（True）不能因保存 steps 被启发式覆盖成 False。"""
    client, _ = _setup()
    created = _create_scenario(client, "imported-write", VALID_STEPS, requires_write=True, cleanup_steps=[])
    assert created.status_code == 200
    assert created.json()["requires_write"] is True

    # 前端保存时只提交 steps，不提交 requires_write；启发式对这套步骤判定为只读。
    updated = client.put(
        f"/api/e2e/scenarios/{created.json()['id']}",
        json={"name": "改名后的写场景", "code": "imported-write", "steps": VALID_STEPS},
    )
    assert updated.status_code == 200
    assert updated.json()["requires_write"] is True, "编辑保存不得把历史写操作判定降级"
    _finish()


def test_cleanup_write_operations_raise_requires_write():
    client, _ = _setup()
    steps = VALID_STEPS  # 主体只读
    cleanup = [{"action": "click", "target": {"type": "role", "role": "button", "name": "删除"}}]
    created = _create_scenario(client, "cleanup-write", steps, cleanup_steps=cleanup)
    assert created.status_code == 200
    assert created.json()["requires_write"] is True  # 清理里的删除同样计入写操作

    # 客户端 false 不能降级清理写操作
    downgrade = _create_scenario(client, "cleanup-write-false", steps, cleanup_steps=cleanup, requires_write=False)
    assert downgrade.json()["requires_write"] is True

    # navigate 型清理不误判
    read = _create_scenario(client, "cleanup-read", steps, cleanup_steps=[{"action": "navigate", "url": "/list"}])
    assert read.json()["requires_write"] is False
    _finish()


def test_approve_rejects_historical_readonly_with_write_cleanup():
    client, factory = _setup()
    db = factory()
    scenario = E2EScenario(
        name="只读主体写清理",
        code="read-cleanup-write",
        steps=VALID_STEPS,
        cleanup_steps=[{"action": "click", "target": {"type": "role", "role": "button", "name": "删除"}}],
        requires_write=False,
        review_status="draft",
    )
    db.add(scenario)
    db.commit()
    scenario_id = scenario.id
    db.close()
    response = client.post(f"/api/e2e/scenarios/{scenario_id}/approve", json={"reason": ""})
    assert response.status_code == 400
    assert "写操作" in str(response.json()["detail"])
    _finish()


def test_execute_rejects_readonly_with_write_cleanup():
    client, factory = _setup()
    db = factory()
    env = E2EEnvironment(name="只读环境", code="readonly-env", base_url="http://127.0.0.1:9000", isolated=True, enabled=True)
    scenario = E2EScenario(
        name="只读主体写清理",
        code="read-cleanup-write-run",
        steps=VALID_STEPS,
        cleanup_steps=[{"action": "click", "target": {"type": "role", "role": "button", "name": "删除"}}],
        requires_write=False,
        review_status="approved",
        enabled=True,
    )
    db.add_all([env, scenario])
    db.flush()
    suite = E2ESuite(name="历史套件", scenario_refs=[{"scenario_id": scenario.id, "version": 1}], enabled=True)
    db.add(suite)
    db.commit()
    env_id, suite_id = env.id, suite.id
    db.close()
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    assert "重新保存并审核" in response.json()["detail"]
    _finish()


def test_execute_rejects_historical_false_with_write_steps():
    client, factory = _setup()
    db = factory()
    env = E2EEnvironment(name="生产只读", code="prod", base_url="http://127.0.0.1:9000", isolated=True, enabled=True)
    scenario = E2EScenario(
        name="历史只读但含保存",
        code="history-false-write-run",
        steps=WRITE_STEPS,
        cleanup_steps=[{"action": "navigate", "url": "/list"}],
        requires_write=False,
        review_status="approved",
        enabled=True,
    )
    db.add_all([env, scenario])
    db.flush()
    suite = E2ESuite(name="历史套件", scenario_refs=[{"scenario_id": scenario.id, "version": 1}], enabled=True)
    db.add(suite)
    db.commit()
    env_id, suite_id = env.id, suite.id
    db.close()

    # 即使环境是 isolated，也必须先重新审核（A 方案：拒绝不符合当前规则的场景）
    response = client.post("/api/e2e/runs", json={"suite_id": suite_id, "environment_id": env_id})
    assert response.status_code == 400
    assert "重新保存并审核" in response.json()["detail"]
    _finish()
