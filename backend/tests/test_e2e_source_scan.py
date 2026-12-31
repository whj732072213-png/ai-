"""源码辅助的受控探索（WP4）：真实仓库扫描 → 候选路径 → Draft 场景导入（34 §6）。"""
import subprocess

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.e2e import source_scanner
from app.e2e.validation import validate_scenario_steps
from app.main import app
from app.models import E2EScenario, Project


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    # 43 号 P0 禁扫门禁：扫描只允许内置项目「平台自身」——测试库种入内置项目
    db = session_factory()
    builtin = Project(name="自动化测试平台（自身）", is_builtin=True)
    db.add(builtin)
    db.commit()
    db.refresh(builtin)
    builtin_id = builtin.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, builtin_id


def _finish():
    app.dependency_overrides.clear()


def _scan(client, builtin_id):
    return client.post("/api/e2e/source/scan", json={"project_id": builtin_id})


def _head_commit() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()


def _restore_candidate(candidates):
    matches = [c for c in candidates if str(c.get("api", {}).get("path", "")).endswith("/restore")]
    assert matches, "应扫描出「恢复」链路候选（RequirementsView → restoreRequirement → POST /requirements/{id}/restore）"
    return matches[0]


def test_scan_finds_restore_chain_with_provenance():
    client, _, builtin_id = _setup()
    response = _scan(client, builtin_id)
    assert response.status_code == 200
    data = response.json()
    assert data["commit"] == _head_commit()
    assert data["file_count"] > 5
    assert data["candidate_count"] > 0

    candidates = client.get("/api/e2e/source/candidates", params={"scan_id": data["scan_id"]}).json()["candidates"]
    restore = _restore_candidate(candidates)
    assert restore["api"]["method"] == "POST"
    assert restore["api"]["backend_match"] is True  # 前端调用与后端注册精确匹配（参数名归一）
    assert restore["requires_review"] is True  # 写操作候选强制人工审核
    assert restore["imported_scenario_id"] is None
    assert len(restore["source_refs"]) >= 3  # event/handler/api_def/backend_route 带 file:line
    assert any(ref["kind"] == "backend_route" for ref in restore["source_refs"])
    assert restore["uncertainty"]  # 不确定性显式标注
    _finish()


def test_all_candidates_have_valid_steps():
    client, _, builtin_id = _setup()
    scan = _scan(client, builtin_id).json()
    candidates = client.get("/api/e2e/source/candidates", params={"scan_id": scan["scan_id"]}).json()["candidates"]
    assert len(candidates) >= 5
    for candidate in candidates:
        assert validate_scenario_steps(candidate["suggested_steps"]) == [], f"候选步骤非法: {candidate['name']}"
    _finish()


def test_import_candidate_creates_draft_and_gate_holds():
    client, session_factory, builtin_id = _setup()
    scan = _scan(client, builtin_id).json()
    candidates = client.get("/api/e2e/source/candidates", params={"scan_id": scan["scan_id"]}).json()["candidates"]
    index = candidates.index(_restore_candidate(candidates))

    imported = client.post("/api/e2e/source/candidates/import", json={"scan_id": scan["scan_id"], "candidate_index": index})
    assert imported.status_code == 200
    scenario = imported.json()
    assert scenario["review_status"] == "draft"  # 永不自动 Approved
    assert scenario["source"] == "ai"
    assert scenario["requires_write"] is True
    assert len(scenario["steps"]) == 2
    assert scenario["description"]  # 带来源证据

    # 完整性门禁兜底：无断言的 AI 候选不能直接审核通过（人工补断言后才行）
    approve = client.post(f"/api/e2e/scenarios/{scenario['id']}/approve", json={})
    assert approve.status_code == 400

    # 重复导入 → 409
    again = client.post("/api/e2e/source/candidates/import", json={"scan_id": scan["scan_id"], "candidate_index": index})
    assert again.status_code == 409

    db = session_factory()
    assert db.query(E2EScenario).filter(E2EScenario.deleted_at.is_(None)).count() == 1
    db.close()
    _finish()


def test_import_rejects_bad_index_and_missing_scan():
    client, _, builtin_id = _setup()
    assert client.post("/api/e2e/source/candidates/import", json={"scan_id": 999, "candidate_index": 0}).status_code == 404
    scan = _scan(client, builtin_id).json()
    assert client.post("/api/e2e/source/candidates/import", json={"scan_id": scan["scan_id"], "candidate_index": 9999}).status_code == 400
    _finish()


def test_candidates_404_without_scan():
    client, _, builtin_id = _setup()
    assert client.get("/api/e2e/source/candidates").status_code == 404
    _finish()


def test_scan_finds_e2e_module_chain():
    """P2-07：E2E 的 export const API + 独立 e2e.py 路由必须被识别并精确匹配。"""
    client, _, builtin_id = _setup()
    scan = _scan(client, builtin_id).json()
    candidates = client.get("/api/e2e/source/candidates", params={"scan_id": scan["scan_id"]}).json()["candidates"]
    env = [c for c in candidates if c["api"]["method"] == "POST" and c["api"]["path"] == "/e2e/environments"]
    assert env, "应扫描出「新建环境」链路"
    assert env[0]["api"]["backend_match"] is True
    assert env[0]["api"]["backend_line"]
    assert any(ref["kind"] == "backend_route" for ref in env[0]["source_refs"])
    assert env[0]["requires_review"] is True
    _finish()


def test_api_parser_supports_export_const_and_ignores_comments(tmp_path, monkeypatch):
    api_dir = tmp_path / "api"
    api_dir.mkdir()
    (api_dir / "demo.ts").write_text(
        "// export const commented = () => http.post('/fake')\n"
        "export const listDemo = (params) =>\n"
        "  get<{ items: string[] }>('/demo', params);\n"
        "export const createDemo = (data: { x: number }) =>\n"
        "  http.post('/demo', data);\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(source_scanner, "API_DIR", api_dir)
    monkeypatch.setattr(source_scanner, "REPO_ROOT", tmp_path)
    functions = source_scanner._parse_api_functions()
    assert functions["demo.listDemo"]["method"] == "GET"
    assert functions["demo.listDemo"]["path"] == "/demo"
    assert functions["demo.createDemo"]["method"] == "POST"
    assert "demo.commented" not in functions
