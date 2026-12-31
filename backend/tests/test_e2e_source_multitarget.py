"""智能发现多目标化（0030 · docs/plans/40 方案 B）业务流测试。

覆盖：配置 CRUD 与校验（仓库根/路由文件/越界/内置项目/归档项目）、
按配置扫描第三方源码并产出候选、候选导入继承项目、归档清理配置、扫描警告。
"""
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.e2e import source_scanner
from app.main import app
from app.models import E2ESourceConfig, Project

ROUTES_TS = """export const routes = [
  {
    path: "/demo",
    name: "演示",
    component: () => import("@/views/DemoView.vue"),
  },
];
"""

DEMO_VIEW = """<template>
  <div>
    <button @click="load">刷新</button>
  </div>
</template>
<script setup lang="ts">
import { listDemo } from "@/api/demo";
async function load() {
  await listDemo();
}
</script>
"""

DEMO_API = """import http from "./http";
export const listDemo = (params) =>
  http.get("/demo", params);
"""

BACKEND_ROUTES = """from fastapi import APIRouter
router = APIRouter()


@router.get("/demo")
def demo():
    return {}
"""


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


def _fixture_repo(tmp_path: Path) -> Path:
    """最小 Vue3 结构仓库：routes.ts + 视图 + api + 后端路由注册。"""
    repo = tmp_path / "shop-repo"
    (repo / "frontend" / "src" / "router").mkdir(parents=True)
    (repo / "frontend" / "src" / "views").mkdir(parents=True)
    (repo / "frontend" / "src" / "api").mkdir(parents=True)
    (repo / "backend" / "app").mkdir(parents=True)
    (repo / "frontend" / "src" / "router" / "routes.ts").write_text(ROUTES_TS, encoding="utf-8")
    (repo / "frontend" / "src" / "views" / "DemoView.vue").write_text(DEMO_VIEW, encoding="utf-8")
    (repo / "frontend" / "src" / "api" / "demo.ts").write_text(DEMO_API, encoding="utf-8")
    (repo / "backend" / "app" / "routes.py").write_text(BACKEND_ROUTES, encoding="utf-8")
    return repo


def _config_payload(project_id: int, repo: Path) -> dict:
    return {
        "project_id": project_id,
        "repo_root": str(repo),
        "routes_file": "frontend/src/router/routes.ts",
        "views_dir": "frontend/src/views",
        "api_dir": "frontend/src/api",
        "backend_route_files": [{"file": "backend/app/routes.py", "prefix": "/api"}],
    }


# ---------------------------------------------------------------- 配置 CRUD 与校验


def test_config_validation_rules(tmp_path):
    client, session_factory = _setup()
    normal = _project(session_factory, "商城")
    builtin = _project(session_factory, "自动化测试平台（自身）", builtin=True)
    repo = _fixture_repo(tmp_path)

    # 内置项目不允许配置（使用平台默认布局）
    resp = client.put("/api/e2e/source/config", json=_config_payload(builtin, repo))
    assert resp.status_code == 400
    assert "内置项目" in resp.json()["detail"]

    # 仓库根不存在
    bad = _config_payload(normal, repo)
    bad["repo_root"] = str(tmp_path / "not-exist")
    assert client.put("/api/e2e/source/config", json=bad).status_code == 400

    # 路由文件不存在
    bad = _config_payload(normal, repo)
    bad["routes_file"] = "frontend/src/router/nope.ts"
    assert client.put("/api/e2e/source/config", json=bad).status_code == 400

    # 路由文件必填
    bad = _config_payload(normal, repo)
    bad["routes_file"] = "  "
    assert client.put("/api/e2e/source/config", json=bad).status_code == 400

    # 越界路径拒绝（../ 逃出仓库根）
    bad = _config_payload(normal, repo)
    bad["backend_route_files"] = [{"file": "../secret.txt", "prefix": "/api"}]
    assert client.put("/api/e2e/source/config", json=bad).status_code == 400

    # 项目不存在
    assert client.put("/api/e2e/source/config", json=_config_payload(99999, repo)).status_code == 404

    # 归档项目拒绝
    archived = _project(session_factory, "已归档")
    db = session_factory()
    row = db.get(Project, archived)
    row.status = "archived"
    db.commit()
    db.close()
    assert client.put("/api/e2e/source/config", json=_config_payload(archived, repo)).status_code == 400

    # 未配置时 GET 404
    assert client.get("/api/e2e/source/config", params={"project_id": normal}).status_code == 404

    # 正常保存 + 更新
    ok = client.put("/api/e2e/source/config", json=_config_payload(normal, repo))
    assert ok.status_code == 200
    config_id = ok.json()["id"]
    assert ok.json()["project_id"] == normal
    got = client.get("/api/e2e/source/config", params={"project_id": normal})
    assert got.status_code == 200 and got.json()["id"] == config_id

    updated = dict(_config_payload(normal, repo), views_dir="")
    again = client.put("/api/e2e/source/config", json=updated)
    assert again.status_code == 200 and again.json()["id"] == config_id  # 存在即更新
    assert again.json()["views_dir"] == ""
    _finish()


# ---------------------------------------------------------------- 按配置扫描 → 候选 → 导入


def test_scan_configured_project_end_to_end(tmp_path):
    client, session_factory = _setup()
    normal = _project(session_factory, "商城")
    repo = _fixture_repo(tmp_path)

    assert client.put("/api/e2e/source/config", json=_config_payload(normal, repo)).status_code == 200

    scan = client.post("/api/e2e/source/scan", json={"project_id": normal})
    assert scan.status_code == 200
    data = scan.json()
    assert data["project_id"] == normal
    assert data["candidate_count"] == 1
    assert data["warnings"] == []

    candidates = client.get("/api/e2e/source/candidates", params={"project_id": normal}).json()
    assert candidates["project_id"] == normal
    assert candidates["warnings"] == []
    candidate = candidates["candidates"][0]
    assert candidate["name"] == "演示 · load"
    assert candidate["api"]["method"] == "GET" and candidate["api"]["path"] == "/demo"
    assert candidate["api"]["backend_match"] is True  # 配置的后端路由文件精确匹配

    # 候选导入继承项目归属（P3.3）
    imported = client.post("/api/e2e/source/candidates/import", json={"scan_id": data["scan_id"], "candidate_index": 0})
    assert imported.status_code == 200
    assert imported.json()["project_id"] == normal
    _finish()


def test_scan_configured_project_without_backend_file(tmp_path):
    """后端路由文件缺失：扫描仍产出候选，但 backend_match=False 并带警告。"""
    client, session_factory = _setup()
    normal = _project(session_factory, "商城")
    repo = _fixture_repo(tmp_path)
    payload = _config_payload(normal, repo)
    payload["backend_route_files"] = []  # 不配后端文件

    assert client.put("/api/e2e/source/config", json=payload).status_code == 200
    scan = client.post("/api/e2e/source/scan", json={"project_id": normal}).json()
    assert scan["candidate_count"] == 1
    candidates = client.get("/api/e2e/source/candidates", params={"project_id": normal}).json()
    assert candidates["candidates"][0]["api"]["backend_match"] is False
    _finish()


def test_archive_deletes_source_config(tmp_path):
    client, session_factory = _setup()
    normal = _project(session_factory, "商城")
    repo = _fixture_repo(tmp_path)
    assert client.put("/api/e2e/source/config", json=_config_payload(normal, repo)).status_code == 200

    assert client.delete(f"/api/projects/{normal}", params={"confirm": "true"}).json()["deleted"] is True
    db = session_factory()
    assert db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id == normal).count() == 0
    db.close()
    _finish()


# ---------------------------------------------------------------- 扫描器单元：结构与警告


def test_scan_source_warns_on_missing_layout(tmp_path):
    """路由文件缺失 → 0 候选 + 结构警告（不抛异常，候选永远只是草稿素材）。"""
    repo = tmp_path / "empty-repo"
    repo.mkdir()
    (repo / "frontend").mkdir()
    result = source_scanner.scan_source(
        repo_root=repo,
        routes_file="frontend/src/router/routes.ts",
        views_dir="frontend/src/views",
        api_dir="frontend/src/api",
        backend_route_files=[],
    )
    assert result["candidates"] == []
    assert any("路由文件不存在" in item for item in result["warnings"])


def test_scan_source_blocks_path_escape(tmp_path):
    """越界路径被安全拒绝：扫描器只读仓库根内文件。"""
    repo = _fixture_repo(tmp_path)
    result = source_scanner.scan_source(
        repo_root=repo,
        routes_file="../other/routes.ts",
        views_dir=None,
        api_dir=None,
        backend_route_files=[],
    )
    assert any("超出仓库根" in item for item in result["warnings"])
    assert result["candidates"] == []
