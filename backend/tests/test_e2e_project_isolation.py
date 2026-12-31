"""Web E2E 项目划分（docs/plans/43 P 主线 + P-INF · 44 号方向 A）业务流测试。

覆盖：列表过滤语义（0/-1/N）、项目存在性校验、项目内 code 唯一、AI 草稿/候选导入归属继承、
套件保存跨项目校验、归档联动（含内置项目保护、暗复活通道修复）、存量归属工具幂等、
run 项目名渲染、智能发现禁扫门禁。
"""
import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.main import app
from app.models import (
    Document,
    E2EEnvironment,
    E2ERun,
    E2EScenario,
    E2ESourceScan,
    E2ESuite,
    Project,
    Requirement,
)

VALID_STEPS = [
    {"action": "navigate", "url": "/login"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "登录"}},
    {"action": "assert_text", "target": {"type": "text", "name": "登录成功"}, "expected": "登录成功"},
]

CANDIDATE = {
    "name": "项目列表 · 刷新",
    "page_route": "/projects",
    "api": {"method": "GET", "path": "/api/projects", "backend_match": True, "backend_line": 1},
    "source_refs": [{"file": "frontend/src/views/ProjectsView.vue", "line": 10, "kind": "event"}],
    "uncertainty": ["按钮文案需人工校对"],
    "requires_review": False,
    "suggested_steps": [
        {"action": "navigate", "url": "/projects"},
        {"action": "click", "target": {"type": "role", "role": "button", "name": "刷新"}},
    ],
    "imported_scenario_id": None,
}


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


def _project(session_factory, name, *, status="active", builtin=False):
    db = session_factory()
    project = Project(name=name, status=status, is_builtin=builtin)
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    return pid


def _env(session_factory, code, project_id=None):
    db = session_factory()
    env = E2EEnvironment(name=f"环境-{code}", code=code, base_url="http://127.0.0.1:8100", project_id=project_id)
    db.add(env)
    db.commit()
    db.refresh(env)
    eid = env.id
    db.close()
    return eid


def _scenario(session_factory, code, project_id=None, steps=None):
    db = session_factory()
    scenario = E2EScenario(name=f"场景-{code}", code=code, steps=steps or VALID_STEPS, project_id=project_id)
    db.add(scenario)
    db.commit()
    db.refresh(scenario)
    sid = scenario.id
    db.close()
    return sid


# ---------------------------------------------------------------- 列表过滤语义（P1.5）


def test_list_project_filter_semantics():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    b = _project(session_factory, "项目B")
    _env(session_factory, "env-a", a)
    _env(session_factory, "env-b", b)
    _env(session_factory, "env-none")

    assert client.get("/api/e2e/environments").json()["total"] == 3
    assert client.get("/api/e2e/environments", params={"project_id": 0}).json()["total"] == 3
    assert client.get("/api/e2e/environments", params={"project_id": -1}).json()["total"] == 1
    assert client.get("/api/e2e/environments", params={"project_id": a}).json()["total"] == 1
    assert client.get("/api/e2e/environments", params={"project_id": b}).json()["total"] == 1
    _finish()


def test_run_list_includes_project_name_and_status():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    db = session_factory()
    db.add(E2ERun(project_id=a, status="passed", total_count=1, passed_count=1))
    db.commit()
    db.close()

    items = client.get("/api/e2e/runs").json()["items"]
    assert items[0]["project_name"] == "项目A"
    assert items[0]["project_status"] == "active"
    # 归档项目也出现在渲染中（P1.6）
    db = session_factory()
    project = db.get(Project, a)
    project.status = "archived"
    db.commit()
    db.close()
    assert client.get("/api/e2e/runs").json()["items"][0]["project_status"] == "archived"
    _finish()


# ---------------------------------------------------------------- 项目存在性校验（P2.4）


def test_create_rejects_missing_and_archived_project():
    client, session_factory = _setup()
    assert client.post("/api/e2e/environments", json={
        "name": "x", "code": "env-x", "base_url": "http://127.0.0.1:8100", "project_id": 9999,
    }).status_code == 400

    archived = _project(session_factory, "已归档项目")
    db = session_factory()
    project = db.get(Project, archived)
    project.status = "archived"
    db.commit()
    db.close()
    assert client.post("/api/e2e/scenarios", json={
        "name": "x", "code": "sc-x", "steps": VALID_STEPS, "cleanup_steps": [], "project_id": archived,
    }).status_code == 400
    _finish()


# ---------------------------------------------------------------- 项目内 code 唯一（P6/R6）


def test_code_unique_within_project_only():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    b = _project(session_factory, "项目B")

    assert client.post("/api/e2e/environments", json={
        "name": "e1", "code": "same-code", "base_url": "http://127.0.0.1:8100", "project_id": a,
    }).status_code == 200
    # 跨项目允许同名
    assert client.post("/api/e2e/environments", json={
        "name": "e2", "code": "same-code", "base_url": "http://127.0.0.1:8100", "project_id": b,
    }).status_code == 200
    # 同项目重名拒绝
    assert client.post("/api/e2e/environments", json={
        "name": "e3", "code": "same-code", "base_url": "http://127.0.0.1:8100", "project_id": a,
    }).status_code == 400
    # 未归属重名（NULL 兜底口径）拒绝
    assert client.post("/api/e2e/environments", json={
        "name": "e4", "code": "none-code", "base_url": "http://127.0.0.1:8100",
    }).status_code == 200
    assert client.post("/api/e2e/environments", json={
        "name": "e5", "code": "none-code", "base_url": "http://127.0.0.1:8100",
    }).status_code == 400
    _finish()


# ---------------------------------------------------------------- AI 草稿归属继承（P3.1/P3.2）


def _seed_requirement(session_factory, project_id):
    db = session_factory()
    doc = Document(name="需求文档", project_id=project_id, doc_type="text", content_hash="hash-1", raw="原始内容")
    db.add(doc)
    db.commit()
    db.refresh(doc)
    req = Requirement(
        project_id=project_id,
        document_id=doc.id,
        title="登录需求",
        description="用户可登录",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    rid = req.id
    db.close()
    return rid


def test_ai_draft_returns_project_id(monkeypatch):
    from app.e2e import ai as ai_module
    from app.api import e2e as e2e_module

    monkeypatch.setattr(ai_module, "generate_draft", lambda req, rules: {
        "steps": [], "name": "draft", "module": "", "description": "", "priority": "P1",
        "cleanup_steps": [], "requires_write": False, "uncertainties": [], "degraded": True, "source": "ai",
    })
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    rid = _seed_requirement(session_factory, a)

    result = client.post("/api/e2e/ai/generate-draft", json={"requirement_id": rid}).json()
    assert result["project_id"] == a
    _finish()


def test_chain_draft_rejects_cross_project_env(monkeypatch):
    from app.e2e import ai as ai_module

    monkeypatch.setattr(
        ai_module,
        "generate_chain_draft",
        lambda req, rules, login_env: {"setup": None, "main": {"steps": []}, "teardown": None},
    )
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    b = _project(session_factory, "项目B")
    rid = _seed_requirement(session_factory, a)
    env_b = _env(session_factory, "env-b", b)

    resp = client.post("/api/e2e/ai/generate-chain-draft", json={"requirement_id": rid, "environment_id": env_b})
    assert resp.status_code == 400
    assert "不一致" in resp.json()["detail"]
    _finish()


# ---------------------------------------------------------------- 智能发现禁扫与候选归属（P0/R7 · P3.3）


def test_source_scan_builtin_gate(monkeypatch):
    from app.api import e2e as e2e_module

    monkeypatch.setattr(e2e_module, "scan_source", lambda: {"commit": "abc123", "files": [], "candidates": [CANDIDATE], "warnings": []})
    client, session_factory = _setup()
    builtin = _project(session_factory, "自动化测试平台（自身）", builtin=True)
    normal = _project(session_factory, "示例-商城")

    # 非平台自身项目且未配置源码：禁止扫描（43 号 P0 禁扫门禁 + 0030 多目标引导）
    resp = client.post("/api/e2e/source/scan", json={"project_id": normal})
    assert resp.status_code == 400
    assert "未配置源码自动发现" in resp.json()["detail"]

    # 平台自身项目：扫描成功且归属该项目（零回归）
    ok = client.post("/api/e2e/source/scan", json={"project_id": builtin})
    assert ok.status_code == 200
    assert ok.json()["project_id"] == builtin

    # 候选列表按项目过滤
    assert client.get("/api/e2e/source/candidates", params={"project_id": builtin}).json()["project_id"] == builtin
    _finish()


def test_candidate_import_inherits_scan_project():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    db = session_factory()
    scan = E2ESourceScan(project_id=a, commit="abc123", files=[], candidates=[dict(CANDIDATE)])
    db.add(scan)
    db.commit()
    db.refresh(scan)
    scan_id = scan.id
    db.close()

    imported = client.post("/api/e2e/source/candidates/import", json={"scan_id": scan_id, "candidate_index": 0})
    assert imported.status_code == 200
    assert imported.json()["project_id"] == a
    _finish()


# ---------------------------------------------------------------- 套件保存校验（P4.1）


def test_suite_save_validates_refs_and_project():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    b = _project(session_factory, "项目B")
    scenario_a = _scenario(session_factory, "sc-a", a)
    scenario_b = _scenario(session_factory, "sc-b", b)

    # 引用不存在场景
    resp = client.post("/api/e2e/suites", json={
        "name": "坏链", "project_id": a, "scenario_refs": [{"scenario_id": 9999, "version": 1}],
    })
    assert resp.status_code == 400
    assert "不存在" in str(resp.json()["detail"])

    # 跨项目引用
    resp = client.post("/api/e2e/suites", json={
        "name": "跨项目链", "project_id": a, "scenario_refs": [{"scenario_id": scenario_b, "version": 1}],
    })
    assert resp.status_code == 400
    assert "不一致" in str(resp.json()["detail"])

    # 同项目引用成功
    ok = client.post("/api/e2e/suites", json={
        "name": "正常链", "project_id": a, "scenario_refs": [{"scenario_id": scenario_a, "version": 1}],
    })
    assert ok.status_code == 200
    _finish()


# ---------------------------------------------------------------- 归档联动与内置项目保护（P5 · INF2）


def test_project_archive_cascades_e2e_and_keeps_runs():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    env_id = _env(session_factory, "env-a", a)
    scenario_id = _scenario(session_factory, "sc-a", a)
    db = session_factory()
    db.add(E2ESuite(name="链A", project_id=a, scenario_refs=[{"scenario_id": scenario_id, "version": 1}]))
    db.add(E2ERun(project_id=a, environment_id=env_id, status="passed", total_count=1, passed_count=1))
    db.commit()
    db.close()

    # 预检（不落库）含 E2E 资产计数
    preview = client.delete(f"/api/projects/{a}").json()
    assert preview["requires_confirm"] is True
    assert preview["affected"].get("e2e_environments") == 1
    assert preview["affected"].get("e2e_scenarios") == 1
    assert preview["affected"].get("e2e_suites") == 1

    # 确认归档：环境/场景/链软删、执行记录保留
    done = client.delete(f"/api/projects/{a}", params={"confirm": "true"}).json()
    assert done["deleted"] is True
    db = session_factory()
    assert db.get(E2EEnvironment, env_id).deleted_at is not None
    assert db.get(E2EScenario, scenario_id).deleted_at is not None
    suite = db.query(E2ESuite).filter(E2ESuite.project_id == a).first()
    assert suite.deleted_at is not None
    runs = db.query(E2ERun).filter(E2ERun.project_id == a).all()
    assert len(runs) == 1
    db.close()
    _finish()


def test_builtin_project_protected():
    client, session_factory = _setup()
    builtin = _project(session_factory, "自动化测试平台（自身）", builtin=True)

    assert client.delete(f"/api/projects/{builtin}", params={"confirm": "true"}).status_code == 400
    rename = client.patch(f"/api/projects/{builtin}", json={"name": "改名了"})
    assert rename.status_code == 400
    archive = client.patch(f"/api/projects/{builtin}", json={"name": "自动化测试平台（自身）", "status": "archived"})
    assert archive.status_code == 400
    _finish()


def test_update_project_does_not_resurrect_archived():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    assert client.delete(f"/api/projects/{a}", params={"confirm": "true"}).json()["deleted"] is True

    # 编辑（不提交 status）不得把 archived 复活为 active（44 号复核主表 #4）
    updated = client.patch(f"/api/projects/{a}", json={"name": "项目A", "description": "补充说明"})
    assert updated.status_code == 200
    assert updated.json()["status"] == "archived"

    # 显式提交 status=active 才允许恢复
    revived = client.patch(f"/api/projects/{a}", json={"name": "项目A", "status": "active"})
    assert revived.status_code == 200
    assert revived.json()["status"] == "active"
    _finish()


def test_project_brief_includes_e2e_counts_and_builtin():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    _env(session_factory, "env-a", a)
    _scenario(session_factory, "sc-a", a)

    brief = client.get("/api/projects").json()["items"]
    row = next(item for item in brief if item["id"] == a)
    assert row["e2e_environments"] == 1
    assert row["e2e_scenarios"] == 1
    assert "e2e_suites" in row and "e2e_runs" in row
    assert row["is_builtin"] is False
    _finish()


# ---------------------------------------------------------------- 存量归属工具（P6.2）


def test_ownership_assign_idempotent():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    _env(session_factory, "env-none")
    _scenario(session_factory, "sc-none")

    first = client.post("/api/e2e/ownership/assign", json={"project_id": a, "types": ["environments", "scenarios"]})
    assert first.status_code == 200
    assert first.json()["assigned"] == {"environments": 1, "scenarios": 1}

    second = client.post("/api/e2e/ownership/assign", json={"project_id": a, "types": ["environments", "scenarios"]})
    assert second.json()["assigned"] == {"environments": 0, "scenarios": 0}

    # 归属后可被项目筛选命中
    assert client.get("/api/e2e/scenarios", params={"project_id": a}).json()["total"] == 1
    assert client.get("/api/e2e/scenarios", params={"project_id": -1}).json()["total"] == 0
    _finish()


def test_keyword_search_and_run_stats():
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    _env(session_factory, "hr-env", a)
    _env(session_factory, "mall-env", a)

    # keyword 搜索（P11）
    assert client.get("/api/e2e/environments", params={"project_id": a, "keyword": "hr"}).json()["total"] == 1

    # 项目复盘最小统计（P10）：待审核 + 近 30 天通过率
    db = session_factory()
    draft = E2EScenario(name="草稿", code="sc-draft", steps=VALID_STEPS, project_id=a, review_status="draft")
    db.add(draft)
    for status in ("passed", "passed", "failed"):
        db.add(E2ERun(project_id=a, status=status, total_count=1, passed_count=1, started_at=datetime.now(timezone.utc)))
    db.commit()
    db.close()

    stats = client.get("/api/e2e/runs/stats", params={"project_id": a}).json()
    assert stats["pending_review"] == 1
    assert stats["terminal_30d"] == 3
    assert stats["passed_30d"] == 2
    assert stats["pass_rate_30d"] == round(2 / 3, 4)
    # 全部项目口径
    assert client.get("/api/e2e/runs/stats", params={"project_id": 0}).json()["terminal_30d"] == 3
    _finish()


# ---------------------------------------------------------------- 执行归属（P4.3 文案 / retry 继承）


def test_cross_project_run_message_names_parties(monkeypatch):
    from app.e2e import service as service_module

    monkeypatch.setattr(service_module, "launch_runner", lambda run_id: None)
    client, session_factory = _setup()
    a = _project(session_factory, "项目A")
    b = _project(session_factory, "项目B")
    env_a = _env(session_factory, "env-a", a)
    env_b = _env(session_factory, "env-b", b)
    db = session_factory()
    # 同项目成功对照含登录点击，明确隔离；跨项目拒绝样本及其断言保持不变。
    db.get(E2EEnvironment, env_a).isolated = True
    scenario_a = E2EScenario(
        name="场景A", code="sc-a-run", steps=VALID_STEPS, project_id=a,
        review_status="approved", enabled=True,
    )
    db.add(scenario_a)
    db.commit()
    db.refresh(scenario_a)
    db.add(E2ESuite(name="链A", project_id=a, scenario_refs=[{"scenario_id": scenario_a.id, "version": 1}]))
    db.commit()
    db.close()

    # 套件属于 A、环境属于 B → 400 且文案指明冲突双方
    suites = client.get("/api/e2e/suites", params={"project_id": a}).json()["items"]
    resp = client.post("/api/e2e/runs", json={"suite_id": suites[0]["id"], "environment_id": env_b})
    assert resp.status_code == 400
    detail = resp.json()["detail"]
    assert "套件" in detail and "环境" in detail and "项目A" in detail and "项目B" in detail

    # retry 继承归属：单场景试运行创建 run 后重试，project_id 与原 run 一致
    ok = client.post("/api/e2e/runs", json={"scenario_ids": [scenario_a.id], "environment_id": env_a})
    assert ok.status_code == 200
    run_id = ok.json()["run_id"]
    retry = client.post(f"/api/e2e/runs/{run_id}/retry")
    # 原任务可能仍处于 queued（worker 未跑），retry 要求原任务非活跃 → 409 属预期；
    # 先把原任务置为终态再验证继承。
    db = session_factory()
    run = db.get(E2ERun, run_id)
    run.status = "passed"
    db.commit()
    db.close()
    retry = client.post(f"/api/e2e/runs/{run_id}/retry")
    assert retry.status_code == 200
    db = session_factory()
    new_run = db.get(E2ERun, retry.json()["run_id"])
    assert new_run.project_id == a
    db.close()
    _finish()
