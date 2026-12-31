"""E2E AI 失败分析（WP6）：结构化分析落库、不改原始结果、无 key/调用失败优雅降级。"""
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e import ai
from app.main import app
from app.models import E2EEnvironment, E2ERun, E2EScenario, E2EStepResult, E2ESuite


def _setup(monkeypatch):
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


def _seed_failed_run(session_factory) -> int:
    db = session_factory()
    env = E2EEnvironment(name="e", code="sb", base_url="http://127.0.0.1:8100", allow_origins=["http://127.0.0.1:8100"])
    db.add(env)
    db.flush()
    scenario = E2EScenario(name="s", code="s1", steps=[{"action": "navigate", "url": "/x"}], review_status="approved")
    db.add(scenario)
    db.flush()
    suite = E2ESuite(name="su", scenario_refs=[{"scenario_id": scenario.id, "version": 1}])
    db.add(suite)
    db.flush()
    run = E2ERun(suite_id=suite.id, environment_id=env.id, status="failed", error_summary="场景失败", total_count=1, failed_count=1)
    db.add(run)
    db.flush()
    db.add(E2EStepResult(run_id=run.id, scenario_id=scenario.id, step_index=0, action="assert_text", status="failed", error_code="E2E_006", error_message="文本断言失败"))
    db.commit()
    run_id = run.id
    db.close()
    return run_id


def test_analysis_stored_and_status_unchanged(monkeypatch):
    captured = {}

    def fake_call(system, user, schema, **kwargs):
        captured["system"] = system
        captured["user"] = user
        return schema(failure_category="BUSINESS_LOGIC", confidence=0.9, summary="状态未变化", possible_causes=["事件未触发"], evidence=["点击完成"], recommendation="检查事件处理"), False

    monkeypatch.setattr(ai, "call_structured", fake_call)
    client, session_factory = _setup(monkeypatch)
    run_id = _seed_failed_run(session_factory)

    response = client.post(f"/api/e2e/runs/{run_id}/analyze-failure")
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is False
    assert data["analysis"]["failure_category"] == "BUSINESS_LOGIC"
    assert data["status"] == "failed"  # 原始结果不被分析改变
    assert "E2E_006" in captured["user"]  # 上下文含步骤错误码
    assert "凭证" not in captured["user"]

    db = session_factory()
    run = db.get(E2ERun, run_id)
    assert run.analysis["failure_category"] == "BUSINESS_LOGIC"
    assert run.status == "failed"
    db.close()
    _finish()


def test_analysis_degrades_gracefully_without_llm(monkeypatch):
    def boom(system, user, schema, **kwargs):
        raise RuntimeError("LLM 不可用")

    monkeypatch.setattr(ai, "call_structured", boom)
    client, session_factory = _setup(monkeypatch)
    run_id = _seed_failed_run(session_factory)

    response = client.post(f"/api/e2e/runs/{run_id}/analyze-failure")
    assert response.status_code == 200
    data = response.json()
    assert data["degraded"] is True
    assert "AI 分析不可用" in data["analysis"]["summary"]

    db = session_factory()
    run = db.get(E2ERun, run_id)
    assert run.status == "failed"  # 降级不影响原始结果
    assert run.analysis is None  # 降级不落库
    db.close()
    _finish()


def test_analysis_rejected_for_non_failed_runs(monkeypatch):
    client, session_factory = _setup(monkeypatch)
    db = session_factory()
    run = E2ERun(status="passed")
    db.add(run)
    db.commit()
    run_id = run.id
    db.close()
    assert client.post(f"/api/e2e/runs/{run_id}/analyze-failure").status_code == 400
    _finish()
