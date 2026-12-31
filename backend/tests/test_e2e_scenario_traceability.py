"""Web 场景需求追溯（docs/plans/45 P0-T1 · 47 号严格规则 · 迁移 0032）生命周期测试。

覆盖评审 §5.1 的 16 类：同项目成功、跨项目拒绝、单边未归属拒绝（双向）、双方未归属允许、
需求不存在/软删拒绝、软删后历史关联可读（requirement_deleted）、需求改项目反向守卫、
场景改项目拒绝且不部分更新、清空/克隆/审核回退、AI 草稿与链导入后端口径、反向查询隔离。
"""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from datetime import datetime

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.e2e import ensure_requirement_project_change_legal
from app.core.db import Base, get_db
from app.main import app
from app.models import Document, E2EScenario, E2ESuite, Project, Requirement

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


def _project(session_factory, name):
    db = session_factory()
    project = Project(name=name)
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    return pid


def _requirement(session_factory, project_id, title):
    db = session_factory()
    document = Document(name=f"文档-{title}", project_id=project_id, content_hash=f"hash-{title}", raw="{}")
    db.add(document)
    db.flush()
    requirement = Requirement(document_id=document.id, project_id=project_id, title=title)
    db.add(requirement)
    db.commit()
    db.refresh(requirement)
    rid = requirement.id
    db.close()
    return rid


def _scenario(client, code, project_id=None, requirement_id=None, **kwargs):
    payload = {"name": f"场景-{code}", "code": code, "steps": VALID_STEPS, "project_id": project_id, **kwargs}
    if requirement_id is not None:
        payload["requirement_id"] = requirement_id
    return client.post("/api/e2e/scenarios", json=payload)


# ---------------------------------------------------------------- 1-5 严格归属规则


def test_link_same_project_ok_and_reverse_query(client):
    test_client, session_factory = client
    pid = _project(session_factory, "追溯项目")
    rid = _requirement(session_factory, pid, "登录成功提示")
    other_rid = _requirement(session_factory, pid, "无关需求")

    created = _scenario(test_client, "trace-ok", project_id=pid, requirement_id=rid)
    assert created.status_code == 200
    body = created.json()
    assert body["requirement_id"] == rid

    listed = test_client.get("/api/e2e/scenarios", params={"project_id": pid}).json()
    row = next(item for item in listed["items"] if item["id"] == body["id"])
    assert row["requirement_title"] == "登录成功提示"
    assert row["requirement_deleted"] is False

    # 反向查询隔离：只返回该需求的场景，不含其他需求
    only = test_client.get("/api/e2e/scenarios", params={"requirement_id": rid}).json()
    assert [item["id"] for item in only["items"]] == [body["id"]]
    assert test_client.get("/api/e2e/scenarios", params={"requirement_id": other_rid}).json()["total"] == 0


def test_link_cross_project_rejected(client):
    test_client, session_factory = client
    pid_a = _project(session_factory, "场景项目")
    pid_b = _project(session_factory, "需求项目")
    rid = _requirement(session_factory, pid_b, "跨项目需求")
    created = _scenario(test_client, "trace-cross", project_id=pid_a, requirement_id=rid)
    assert created.status_code == 400
    assert "不一致" in created.json()["detail"]


def test_link_one_side_unassigned_rejected(client):
    """严格规则：仅一方有归属必须拒绝（双向）。"""
    test_client, session_factory = client
    pid = _project(session_factory, "单边项目")
    # 场景有项目、需求无项目 → 拒绝
    unassigned_rid = _requirement(session_factory, None, "未归属需求")
    rejected_a = _scenario(test_client, "trace-a-null", project_id=pid, requirement_id=unassigned_rid)
    assert rejected_a.status_code == 400
    assert "还没有归属项目" in rejected_a.json()["detail"]
    # 场景无项目、需求有项目 → 拒绝
    assigned_rid = _requirement(session_factory, pid, "有项目需求")
    rejected_b = _scenario(test_client, "trace-null-a", project_id=None, requirement_id=assigned_rid)
    assert rejected_b.status_code == 400
    assert "先把场景归属" in rejected_b.json()["detail"]


def test_link_both_unassigned_allowed(client):
    test_client, session_factory = client
    rid = _requirement(session_factory, None, "双未归属需求")
    created = _scenario(test_client, "trace-null-null", project_id=None, requirement_id=rid)
    assert created.status_code == 200
    assert created.json()["requirement_id"] == rid


# ---------------------------------------------------------------- 6-8 软删与历史关联


def test_link_missing_or_deleted_requirement_rejected(client):
    test_client, session_factory = client
    pid = _project(session_factory, "缺失需求项目")
    assert _scenario(test_client, "trace-missing", project_id=pid, requirement_id=9999).status_code == 400
    rid = _requirement(session_factory, pid, "将被软删的需求")
    db = session_factory()
    db.query(Requirement).filter(Requirement.id == rid).update({"deleted_at": datetime.utcnow()})
    db.commit()
    db.close()
    rejected = _scenario(test_client, "trace-deleted", project_id=pid, requirement_id=rid)
    assert rejected.status_code == 400
    assert "已删除" in rejected.json()["detail"]


def test_linked_requirement_soft_deleted_keeps_history(client):
    """软删已关联需求：场景保留 requirement_id，列表可读原标题 + requirement_deleted 标记。"""
    test_client, session_factory = client
    pid = _project(session_factory, "软删历史项目")
    rid = _requirement(session_factory, pid, "历史需求")
    created = _scenario(test_client, "trace-history", project_id=pid, requirement_id=rid).json()

    db = session_factory()
    db.query(Requirement).filter(Requirement.id == rid).update({"deleted_at": datetime.utcnow()})
    db.commit()
    db.close()

    listed = test_client.get("/api/e2e/scenarios", params={"project_id": pid}).json()
    row = next(item for item in listed["items"] if item["id"] == created["id"])
    assert row["requirement_id"] == rid
    assert row["requirement_title"] == "历史需求"
    assert row["requirement_deleted"] is True


# ---------------------------------------------------------------- 9 需求改项目反向守卫


def test_requirement_project_change_guard(client):
    """未来防护：需求改项目会破坏场景关联时拒绝（当前无运行期入口，守卫直接单测）。"""
    _, session_factory = client
    pid_a = _project(session_factory, "守卫项目A")
    pid_b = _project(session_factory, "守卫项目B")
    rid = _requirement(session_factory, pid_a, "守卫需求")
    db = session_factory()
    db.add(
        E2EScenario(
            project_id=pid_a, name="守卫场景", code="guard-scenario", steps=VALID_STEPS, requirement_id=rid
        )
    )
    db.commit()
    db.close()

    db = session_factory()
    with pytest.raises(HTTPException) as exc:
        ensure_requirement_project_change_legal(db, rid, pid_b)
    db.close()
    assert exc.value.status_code == 400
    assert "1 个 Web 场景" in exc.value.detail

    # 改到同项目/未归属 → 放行
    db = session_factory()
    ensure_requirement_project_change_legal(db, rid, pid_a)
    ensure_requirement_project_change_legal(db, rid, None)
    db.close()


# ---------------------------------------------------------------- 10-13 更新/清空/克隆/审核


def test_scenario_project_change_makes_link_illegal_no_partial_update(client):
    test_client, session_factory = client
    pid_a = _project(session_factory, "迁移前项目")
    pid_b = _project(session_factory, "迁移后项目")
    rid = _requirement(session_factory, pid_a, "不可跨项目需求")
    created = _scenario(test_client, "trace-move", project_id=pid_a, requirement_id=rid).json()

    moved = test_client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"project_id": pid_b, "name": created["name"], "code": created["code"], "steps": VALID_STEPS},
    )
    assert moved.status_code == 400
    # 不产生部分更新：原归属与关联保持
    with session_factory() as db:
        scenario = db.get(E2EScenario, created["id"])
        assert scenario.project_id == pid_a
        assert scenario.requirement_id == rid


def test_scenario_update_clear_and_relink(client):
    test_client, session_factory = client
    pid = _project(session_factory, "清空关联项目")
    rid = _requirement(session_factory, pid, "清空关联需求")
    created = _scenario(test_client, "trace-clear", project_id=pid, requirement_id=rid).json()

    cleared = test_client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": created["name"], "code": created["code"], "steps": VALID_STEPS, "requirement_id": None},
    )
    assert cleared.status_code == 200
    assert cleared.json()["requirement_id"] is None

    relinked = test_client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": created["name"], "code": created["code"], "steps": VALID_STEPS, "requirement_id": rid},
    )
    assert relinked.json()["requirement_id"] == rid


def test_scenario_clone_inherits_requirement(client):
    test_client, session_factory = client
    pid = _project(session_factory, "克隆关联项目")
    rid = _requirement(session_factory, pid, "克隆继承需求")
    created = _scenario(test_client, "trace-clone", project_id=pid, requirement_id=rid).json()
    cloned = test_client.post(f"/api/e2e/scenarios/{created['id']}/clone")
    assert cloned.status_code == 200
    assert cloned.json()["requirement_id"] == rid


def test_approved_scenario_requirement_change_returns_draft(client):
    """审核语义（R-08）：已通过场景改关联（换绑/置空）必须回 Draft 并版本 +1。"""
    test_client, session_factory = client
    pid = _project(session_factory, "审核回退项目")
    rid_a = _requirement(session_factory, pid, "需求A")
    rid_b = _requirement(session_factory, pid, "需求B")
    created = _scenario(test_client, "trace-approve", project_id=pid, requirement_id=rid_a).json()
    approved = test_client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": "通过"})
    assert approved.json()["review_status"] == "approved"
    version_before = approved.json()["current_version"]

    rebound = test_client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": created["name"], "code": created["code"], "steps": VALID_STEPS, "requirement_id": rid_b},
    )
    assert rebound.status_code == 200
    assert rebound.json()["review_status"] == "draft"
    assert rebound.json()["current_version"] == version_before + 1

    # 置空同样回 Draft（重新过一遍审核后再测）
    test_client.post(f"/api/e2e/scenarios/{created['id']}/approve", json={"reason": "再通过"})
    cleared = test_client.put(
        f"/api/e2e/scenarios/{created['id']}",
        json={"name": created["name"], "code": created["code"], "steps": VALID_STEPS, "requirement_id": None},
    )
    assert cleared.json()["review_status"] == "draft"


# ---------------------------------------------------------------- 14-15 AI 导入后端口径


def test_ai_draft_import_links_source_requirement(client):
    """前端 AI 草稿导入传 requirement_id 的后端口径：source=ai 创建即关联。"""
    test_client, session_factory = client
    pid = _project(session_factory, "AI导入项目")
    rid = _requirement(session_factory, pid, "AI草稿需求")
    created = _scenario(test_client, "trace-ai-draft", project_id=pid, requirement_id=rid, source="ai")
    assert created.status_code == 200
    assert created.json()["requirement_id"] == rid


def test_chain_import_scenarios_all_linked(client):
    """业务链导入后端口径：3 个场景关联同一需求，套件同项目可创建，反向查询全部命中。"""
    test_client, session_factory = client
    pid = _project(session_factory, "链导入项目")
    rid = _requirement(session_factory, pid, "链来源需求")
    ids = []
    for key in ("setup", "main", "teardown"):
        created = _scenario(test_client, f"chain-{key}", project_id=pid, requirement_id=rid, source="ai")
        assert created.status_code == 200
        ids.append(created.json()["id"])

    suite = test_client.post(
        "/api/e2e/suites",
        json={
            "name": "链草稿",
            "project_id": pid,
            "setup_refs": [{"scenario_id": ids[0], "version": 1}],
            "scenario_refs": [{"scenario_id": ids[1], "version": 1}],
            "teardown_refs": [{"scenario_id": ids[2], "version": 1}],
            "config": {"flow": {"reuse_session": True}},
            "enabled": True,
        },
    )
    assert suite.status_code == 200

    only = test_client.get("/api/e2e/scenarios", params={"requirement_id": rid}).json()
    assert {item["id"] for item in only["items"]} == set(ids)
