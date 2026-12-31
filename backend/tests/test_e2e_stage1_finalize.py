"""规划第 2 轮·阶段一收尾（docs/plans/47 遗留）后端回归：

U4 场景就绪度预警 / T4a assert_hidden / T3 同套件执行趋势 / T2 场景批量审核 / T4b hover。
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import E2ERun, E2EScenario, E2ESuite, Project, ReviewRecord

VALID_STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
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


@pytest.fixture
def client():
    test_client, session_factory = _setup()
    yield test_client, session_factory
    _finish()


def _scenario(factory, code, steps=None, cleanup=None, review_status="draft", requires_write=None, project_id=None):
    db = factory()
    scenario = E2EScenario(
        project_id=project_id,
        name=code,
        code=code,
        steps=steps if steps is not None else VALID_STEPS,
        cleanup_steps=cleanup or [],
        review_status=review_status,
        requires_write=requires_write,
    )
    db.add(scenario)
    db.commit()
    db.refresh(scenario)
    sid = scenario.id
    db.close()
    return sid


def _suite(factory):
    db = factory()
    suite = E2ESuite(name="链A", scenario_refs=[])
    db.add(suite)
    db.commit()
    db.refresh(suite)
    sid = suite.id
    db.close()
    return sid


def _run(factory, suite_id, status, passed=0, failed=0, error=0, skipped=0, duration=1000):
    db = factory()
    run = E2ERun(
        suite_id=suite_id,
        status=status,
        passed_count=passed,
        failed_count=failed,
        error_count=error,
        skipped_count=skipped,
        duration_ms=duration,
        started_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    rid = run.id
    db.close()
    return rid


# ---------------------------------------------------------------- U4 就绪度


def test_readiness_ready(client):
    c, f = client
    _scenario(f, "ready-1")
    rows = c.get("/api/e2e/scenarios").json()["items"]
    row = next(r for r in rows if r["code"] == "ready-1")
    assert row["readiness"]["ready"] is True
    assert row["readiness"]["reasons"] == []


def test_readiness_missing_assertion_and_cleanup(client):
    c, f = client
    steps = [
        {"action": "navigate", "url": "/x"},
        {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
    ]
    _scenario(f, "bad-1", steps=steps)
    rows = c.get("/api/e2e/scenarios").json()["items"]
    row = next(r for r in rows if r["code"] == "bad-1")
    assert row["readiness"]["ready"] is False
    assert any("缺少断言" in reason for reason in row["readiness"]["reasons"])
    assert any("清理" in reason for reason in row["readiness"]["reasons"])


def test_readiness_incomplete_steps(client):
    c, f = client
    steps = VALID_STEPS + [{"action": "click"}]  # click 缺 target → 待完善
    _scenario(f, "bad-2", steps=steps)
    rows = c.get("/api/e2e/scenarios").json()["items"]
    row = next(r for r in rows if r["code"] == "bad-2")
    assert row["readiness"]["ready"] is False
    assert any("步待完善" in reason for reason in row["readiness"]["reasons"])


# ---------------------------------------------------------------- T4a/T4b 动作


def test_assert_hidden_accepted_and_rejects_expected(client):
    c, f = client
    steps = VALID_STEPS + [{"action": "assert_hidden", "target": {"type": "text", "name": "加载中"}}]
    resp = c.post("/api/e2e/scenarios", json={"name": "s1", "code": "s1", "steps": steps})
    assert resp.status_code == 200, resp.text
    bad = c.post(
        "/api/e2e/scenarios",
        json={
            "name": "s2",
            "code": "s2",
            "steps": [{"action": "assert_hidden", "target": {"type": "text", "name": "x"}, "expected": "y"}],
        },
    )
    assert bad.status_code == 400
    assert any("assert_hidden 不接受 expected" in e for e in bad.json()["detail"]["errors"])


def test_hover_accepted_and_hidden_counts_as_assertion(client):
    c, f = client
    steps = VALID_STEPS + [{"action": "hover", "target": {"type": "role", "role": "menuitem", "name": "更多"}}, {"action": "hover", "target": {"type": "text", "name": "菜单"}, "match": "nth", "index": 0}]
    resp = c.post("/api/e2e/scenarios", json={"name": "h1", "code": "h1", "steps": steps})
    assert resp.status_code == 200, resp.text
    # assert_hidden 计入断言完整性门禁：仅 reverse 断言即可 approve
    resp2 = c.post(
        "/api/e2e/scenarios",
        json={
            "name": "h2",
            "code": "h2",
            "steps": [
                {"action": "navigate", "url": "/x"},
                {"action": "assert_hidden", "target": {"type": "text", "name": "错误提示"}},
            ],
        },
    )
    assert resp2.status_code == 200
    assert c.post(f"/api/e2e/scenarios/{resp2.json()['id']}/approve", json={"reason": "ok"}).status_code == 200


# ---------------------------------------------------------------- T3 执行趋势


def test_suite_trend(client):
    c, f = client
    sid = _suite(f)
    _run(f, sid, "passed", passed=2, duration=1000)
    _run(f, sid, "failed", failed=1, duration=2000)
    _run(f, sid, "passed", passed=1, duration=3000)
    _run(f, sid, "running", duration=4000)  # 非终态不计入
    data = c.get(f"/api/e2e/suites/{sid}/trend").json()
    assert data["summary"]["runs"] == 3
    assert data["summary"]["pass_rate"] == round(2 / 3, 4)
    assert data["summary"]["avg_duration_ms"] == 2000
    assert [item["status"] for item in data["items"]] == ["passed", "failed", "passed"]
    assert data["items"][0]["mode"] == "smoke"
    assert c.get("/api/e2e/suites/99999/trend").status_code == 404


# ---------------------------------------------------------------- T2 批量审核


def test_bulk_review_dry_run_and_execute(client):
    c, f = client
    good = _scenario(f, "good-1")
    no_assert = _scenario(f, "noassert-1", steps=[{"action": "navigate", "url": "/x"}])
    approved = _scenario(f, "approved-1", review_status="approved")
    resp = c.post(
        "/api/e2e/scenarios/bulk-review",
        json={"ids": [good, no_assert, approved, 99999], "action": "approve", "dry_run": True},
    )
    data = resp.json()
    assert data["affected"] == [good]
    assert {item["id"] for item in data["skipped"]} == {no_assert, approved, 99999}
    skipped = {item["id"]: item["reason"] for item in data["skipped"]}
    assert "断言" in skipped[no_assert]
    assert "已通过" in skipped[approved]
    db = f()
    assert db.get(E2EScenario, good).review_status == "draft"  # 预演不落库
    db.close()

    resp = c.post(
        "/api/e2e/scenarios/bulk-review",
        json={"ids": [good, no_assert], "action": "approve", "reason": "批量审核", "reviewer": "alice"},
    )
    assert resp.json()["affected"] == [good]
    db = f()
    assert db.get(E2EScenario, good).review_status == "approved"
    assert db.get(E2EScenario, no_assert).review_status == "draft"
    recs = db.query(ReviewRecord).filter(ReviewRecord.target_type == "e2e_scenario", ReviewRecord.action == "approve").all()
    assert len(recs) == 1 and recs[0].reviewer == "alice"
    db.close()


def test_bulk_review_reject_skips_draft(client):
    c, f = client
    approved = _scenario(f, "app-2", review_status="approved")
    draft = _scenario(f, "draft-2")
    resp = c.post("/api/e2e/scenarios/bulk-review", json={"ids": [approved, draft], "action": "reject"})
    assert resp.json()["affected"] == [approved]
    assert {item["id"] for item in resp.json()["skipped"]} == {draft}


def test_bulk_review_argument_guards(client):
    c, f = client
    assert c.post("/api/e2e/scenarios/bulk-review", json={"ids": [1], "action": "nuke"}).status_code == 400
    assert c.post("/api/e2e/scenarios/bulk-review", json={"ids": [], "action": "approve"}).status_code == 400
    assert c.post("/api/e2e/scenarios/bulk-review", json={"ids": list(range(300)), "action": "approve"}).status_code == 400


def test_step_validation_is_applied_to_saved_cleanup_and_all_review_paths(client):
    c, factory = client
    click = {"action": "click", "target": {"type": "text", "name": "查看"}}
    bad = [{**click, "match": "nth", "index": False}]
    payload = {"name": "数字检查", "code": "number", "steps": VALID_STEPS, "cleanup_steps": bad}
    check = c.post("/api/e2e/scenarios/validate", json=payload).json()
    assert not check["valid"] and any("清理第 1 步" in msg for msg in check["errors"])
    create = c.post("/api/e2e/scenarios", json=payload)
    assert create.status_code == 400 and "清理第 1 步" in create.text
    original = _scenario(factory, "before", steps=VALID_STEPS, cleanup=[])
    update = c.put(f"/api/e2e/scenarios/{original}", json={"name": "before", "code": "before", "cleanup_steps": bad})
    assert update.status_code == 400 and "清理第 1 步" in update.text
    assert c.get(f"/api/e2e/scenarios/{original}").json()["cleanup_steps"] == []
    old = _scenario(factory, "old", steps=VALID_STEPS, cleanup=bad)
    loc = f"/api/e2e/scenarios/{old}"
    assert c.get(loc).json()["cleanup_steps"][0]["index"] is False
    assert c.post(loc + "/approve", json={}).status_code == 400
    for dry in (True, False):
        bulk = c.post("/api/e2e/scenarios/bulk-review", json={"ids": [old], "action": "approve", "dry_run": dry})
        assert bulk.status_code == 200 and bulk.json()["affected"] == []
        assert "清理第 1 步" in bulk.json()["skipped"][0]["reason"]
    assert c.get(loc).json()["review_status"] == "draft"
    good = _scenario(factory, "optional", steps=[*VALID_STEPS, {"action": "check_all_visible"}], cleanup=VALID_STEPS)
    readiness = {r["id"]: r["readiness"] for r in c.get("/api/e2e/scenarios").json()["items"]}
    assert any("清理第 1 步" in msg for msg in readiness[old]["reasons"])
    assert readiness[good]["ready"] is True
