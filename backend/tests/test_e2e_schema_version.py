"""0033（49 号 1a）：场景 DSL 版本（schema_version）创建/更新/快照语义。"""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app

VALID_STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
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


def test_create_defaults_to_1_0():
    client, _ = _setup()
    created = client.post("/api/e2e/scenarios", json={"name": "版本默认", "code": "sv-default", "steps": VALID_STEPS})
    assert created.status_code == 200
    assert created.json()["schema_version"] == "1.0"
    _finish()


def test_create_unsupported_version_rejected():
    client, _ = _setup()
    created = client.post(
        "/api/e2e/scenarios", json={"name": "非法版本", "code": "sv-bad", "steps": VALID_STEPS, "schema_version": "9.9"}
    )
    assert created.status_code == 400
    assert "DSL 版本不支持" in created.json()["detail"]
    _finish()


def test_update_cannot_change_schema_version():
    client, _ = _setup()
    created = client.post("/api/e2e/scenarios", json={"name": "版本锁定", "code": "sv-lock", "steps": VALID_STEPS})
    scenario_id = created.json()["id"]
    updated = client.put(
        f"/api/e2e/scenarios/{scenario_id}",
        json={"name": "版本锁定", "code": "sv-lock", "steps": VALID_STEPS, "schema_version": "9.9"},
    )
    assert updated.status_code == 200
    assert updated.json()["schema_version"] == "1.0"
    _finish()


def test_version_history_snapshot_includes_schema_version():
    client, _ = _setup()
    created = client.post("/api/e2e/scenarios", json={"name": "快照含版本", "code": "sv-snap", "steps": VALID_STEPS})
    history = client.get(f"/api/e2e/scenarios/{created.json()['id']}/history")
    assert history.status_code == 200
    assert history.json()["items"][0]["snapshot"]["schema_version"] == "1.0"
    _finish()


# ---------------------------------------------------------------- 0035 建议模式元数据

def test_scenario_suggested_mode_create_validate_and_update():
    client, _ = _setup()
    created = client.post(
        "/api/e2e/scenarios",
        json={"name": "建议模式", "code": "sm-regression", "steps": VALID_STEPS, "suggested_mode": "regression"},
    )
    assert created.status_code == 200
    assert created.json()["suggested_mode"] == "regression"

    bad = client.post(
        "/api/e2e/scenarios",
        json={"name": "非法模式", "code": "sm-bad", "steps": VALID_STEPS, "suggested_mode": "full"},
    )
    assert bad.status_code == 400
    assert "suggested_mode 不支持" in bad.json()["detail"]

    cleared = client.put(
        f"/api/e2e/scenarios/{created.json()['id']}",
        json={"name": "建议模式", "code": "sm-regression", "steps": VALID_STEPS, "suggested_mode": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["suggested_mode"] is None

    defaulted = client.post("/api/e2e/scenarios", json={"name": "默认模式", "code": "sm-default", "steps": VALID_STEPS})
    assert defaulted.json()["suggested_mode"] is None
    _finish()
