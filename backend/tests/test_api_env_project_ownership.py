"""接口环境/接口执行项目归属（docs/plans/44 方向 C · 迁移 0031）业务流测试。

覆盖：环境创建带项目+列表筛选语义（0/-1/N）+项目名渲染、项目存在性/归档校验、
环境软删与同名重建、运行中执行拒绝删除、执行归属快照（取自环境）+列表筛选、
缺失/已删环境拒绝执行、项目归档→环境软删/执行保留、未归属批量归属幂等、项目卡计数。
"""
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.main import app
from app.models import Environment, Execution, Project, TestCase, TestPoint

APPROVED_API_CASE = {"request": {"method": "GET", "path": "/ping"}, "assertions": [{"type": "status_code", "expect": 200}]}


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


def _project(session_factory, name, *, status="active"):
    db = session_factory()
    project = Project(name=name, status=status)
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    return pid


def _approved_case(session_factory):
    db = session_factory()
    point = TestPoint(title="接口正向", source="rule", review_status="approved", locked=True)
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id,
        name="GET /ping 成功",
        request=APPROVED_API_CASE["request"],
        assertions=APPROVED_API_CASE["assertions"],
        level="P1",
        status="approved",
        locked=True,
        case_type="api",
    )
    db.add(case)
    db.commit()
    case_id = case.id
    db.close()
    return case_id


def _env(client, name, *, project_id=None, base_url="http://127.0.0.1:9009"):
    return client.post(
        "/api/environments",
        json={"name": name, "base_url": base_url, "allow_hosts": ["127.0.0.1"], "project_id": project_id},
    )


def test_environment_project_ownership_and_list_filter(client):
    test_client, session_factory = client
    pid_a = _project(session_factory, "项目A")
    pid_b = _project(session_factory, "项目B")
    env_a = _env(test_client, "环境A", project_id=pid_a).json()
    env_unassigned = _env(test_client, "环境U").json()
    _env(test_client, "环境B", project_id=pid_b)

    assert env_a["project_id"] == pid_a
    assert env_a["project_name"] == "项目A"
    assert env_unassigned["project_id"] is None

    # 筛选语义：N=项目、-1=未归属、0/缺省=全部
    only_a = test_client.get("/api/environments", params={"project_id": pid_a}).json()
    assert [row["id"] for row in only_a] == [env_a["id"]]
    unassigned = test_client.get("/api/environments", params={"project_id": -1}).json()
    assert [row["id"] for row in unassigned] == [env_unassigned["id"]]
    all_rows = test_client.get("/api/environments").json()
    assert len(all_rows) == 3

    # keyword 搜索
    hit = test_client.get("/api/environments", params={"keyword": "环境B"}).json()
    assert len(hit) == 1 and hit[0]["name"] == "环境B"


def test_environment_create_validates_project(client):
    test_client, session_factory = client
    bad = _env(test_client, "无主环境", project_id=9999)
    assert bad.status_code == 400

    pid = _project(session_factory, "已归档项目", status="archived")
    archived = _env(test_client, "归档写入", project_id=pid)
    assert archived.status_code == 400
    assert "已归档" in archived.json()["detail"]

    ok = _env(test_client, "正常环境", project_id=_project(session_factory, "正常项目"))
    assert ok.status_code == 200


def test_environment_edit_can_change_and_clear_project(client):
    test_client, session_factory = client
    pid = _project(session_factory, "归属项目")
    created = _env(test_client, "可归属环境").json()
    assert created["project_id"] is None

    moved = test_client.post(
        "/api/environments", json={"id": created["id"], "name": created["name"], "base_url": "http://127.0.0.1:9009", "project_id": pid}
    )
    assert moved.status_code == 200 and moved.json()["project_id"] == pid

    cleared = test_client.post(
        "/api/environments", json={"id": created["id"], "name": created["name"], "base_url": "http://127.0.0.1:9009", "project_id": None}
    )
    assert cleared.status_code == 200 and cleared.json()["project_id"] is None


def test_environment_soft_delete_and_same_name_recreate(client):
    test_client, session_factory = client
    created = _env(test_client, "软删环境").json()
    assert test_client.delete(f"/api/environments/{created['id']}").status_code == 200
    # 软删行不再出现在列表，且可同名重建（部分唯一索引只约束活跃行）
    assert test_client.get("/api/environments").json() == []
    recreated = _env(test_client, "软删环境")
    assert recreated.status_code == 200
    assert recreated.json()["id"] != created["id"]

    # 编辑软删环境 → 404；删除已删 → 404
    assert (
        test_client.post(
            "/api/environments",
            json={"id": created["id"], "name": "软删环境", "base_url": "http://127.0.0.1:9009"},
        ).status_code
        == 404
    )
    assert test_client.delete(f"/api/environments/{created['id']}").status_code == 404


def test_environment_delete_blocked_while_execution_running(client):
    test_client, session_factory = client
    created = _env(test_client, "运行占用环境").json()
    db = session_factory()
    db.add(Execution(environment_id=created["id"], status="running", project_id=created.get("project_id")))
    db.commit()
    db.close()

    blocked = test_client.delete(f"/api/environments/{created['id']}")
    assert blocked.status_code == 409
    assert "正在被执行" in blocked.json()["detail"]

    db = session_factory()
    db.query(Execution).filter(Execution.environment_id == created["id"]).update({"status": "completed"})
    db.commit()
    db.close()
    assert test_client.delete(f"/api/environments/{created['id']}").status_code == 200


def test_execution_snapshot_project_and_list_filter(client):
    test_client, session_factory = client
    pid = _project(session_factory, "执行归属项目")
    _approved_case(session_factory)
    env = _env(test_client, "归属环境", project_id=pid).json()

    response = test_client.post(
        "/api/executions", json={"environment_id": env["id"], "statuses": ["approved"], "wait": False}
    )
    assert response.status_code == 200
    execution_id = response.json()["execution_id"]

    listed = test_client.get("/api/executions", params={"page": 1, "size": 10}).json()
    row = next(item for item in listed["items"] if item["id"] == execution_id)
    assert row["project_id"] == pid
    assert row["project_name"] == "执行归属项目"

    # 筛选语义
    by_project = test_client.get("/api/executions", params={"page": 1, "size": 10, "project_id": pid}).json()
    assert execution_id in {item["id"] for item in by_project["items"]}
    unassigned = test_client.get("/api/executions", params={"page": 1, "size": 10, "project_id": -1}).json()
    assert execution_id not in {item["id"] for item in unassigned["items"]}

    detail = test_client.get(f"/api/executions/{execution_id}").json()["execution"]
    assert detail["project_id"] == pid
    assert detail["project_name"] == "执行归属项目"


def test_execution_creation_rejects_missing_or_deleted_env(client):
    test_client, session_factory = client
    missing = test_client.post("/api/executions", json={"environment_id": 9999, "wait": False})
    assert missing.status_code == 400

    deleted = _env(test_client, "已删环境").json()
    test_client.delete(f"/api/environments/{deleted['id']}")
    stale = test_client.post("/api/executions", json={"environment_id": deleted["id"], "wait": False})
    assert stale.status_code == 400


def test_archive_project_soft_deletes_env_and_keeps_executions(client):
    test_client, session_factory = client
    pid = _project(session_factory, "待归档项目")
    env = _env(test_client, "归档环境", project_id=pid).json()
    db = session_factory()
    db.add(Execution(environment_id=env["id"], status="completed", project_id=pid))
    db.commit()
    db.close()

    result = test_client.delete(f"/api/projects/{pid}", params={"confirm": True})
    assert result.status_code == 200
    assert result.json()["affected"]["environments"] == 1

    # 环境软删、执行保留
    assert test_client.get("/api/environments", params={"project_id": pid}).json() == []
    with session_factory() as db:
        assert db.query(Environment).filter(Environment.project_id == pid).count() == 1
        assert db.query(Execution).filter(Execution.project_id == pid).count() == 1
        assert db.query(Execution).filter(Execution.project_id == pid).first().status == "completed"


def test_ownership_assign_idempotent(client):
    test_client, session_factory = client
    pid = _project(session_factory, "归属目标")
    _env(test_client, "待归属1")
    _env(test_client, "待归属2")

    first = test_client.post("/api/environments/ownership/assign", json={"project_id": pid})
    assert first.status_code == 200 and first.json()["assigned"] == 2
    second = test_client.post("/api/environments/ownership/assign", json={"project_id": pid})
    assert second.json()["assigned"] == 0

    unassigned = test_client.get("/api/environments", params={"project_id": -1}).json()
    assert unassigned == []
    archived = _project(session_factory, "归档目标", status="archived")
    rejected = test_client.post("/api/environments/ownership/assign", json={"project_id": archived})
    assert rejected.status_code == 400


def test_project_brief_includes_api_counts(client):
    test_client, session_factory = client
    pid = _project(session_factory, "计数项目")
    env = _env(test_client, "计数环境", project_id=pid).json()
    db = session_factory()
    db.add(Execution(environment_id=env["id"], status="completed", project_id=pid))
    db.commit()
    db.close()

    brief = test_client.get(f"/api/projects/{pid}").json()
    assert brief["environments"] == 1
    assert brief["executions"] == 1
    stats = test_client.get(f"/api/projects/{pid}/stats").json()
    assert stats["environments"] == 1 and stats["executions"] == 1
