"""A2 第一组：项目接口契约加固（列表 / 详情 / 归档预览与确认）。

覆盖：
- 隔离 SQLite + 真实 FastAPI 的行为基线（完整字段清单、分页/搜索/排序、错误语义）；
- 归档预览不写库、确认归档软删与 affected 精确计数、内置项目保护、其他项目不受影响、
  历史执行记录保留、E2E 配置例外；
- project_assets 动态统计 provider / 归档 hook 新增字段不被 response_model 过滤；
- OpenAPI 成功/错误响应契约；
- 跨端检查（基线工件 + live OpenAPI + 前端 TS）及前端构建门禁注册；
- 删除/改类型/新增兼容字段的变异验证。

全部测试使用内存 SQLite；不在正式库执行归档或任何写操作。
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import project_assets
from app.core.runtime_env import require_node_toolchain
from app.core.db import Base, get_db
from app.main import app
from app.models import (
    Document,
    E2EEnvironment,
    E2ERun,
    E2EScenario,
    E2ESourceConfig,
    E2ESuite,
    Environment,
    Execution,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
PROJECTS_TS = FRONTEND_DIR / "src" / "api" / "projects.ts"
PROJECT_CHECKER = FRONTEND_DIR / "scripts" / "check-project-contract.mjs"
PROJECT_CONTRACT = FRONTEND_DIR / "scripts" / "contracts" / "projects.openapi.json"
PACKAGE_JSON = FRONTEND_DIR / "package.json"

PROJECT_CORE_FIELDS = {
    "id": "integer",
    "name": "string",
    "description": "string",
    "system_url": "string",
    "status": "string",
    "is_builtin": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime",
}
PROJECT_STATS_FIELDS = {
    "documents": "integer",
    "requirements": "integer",
    "testpoints": "integer",
    "testcases": "integer",
    "environments": "integer",
    "executions": "integer",
    "e2e_environments": "integer",
    "e2e_scenarios": "integer",
    "e2e_suites": "integer",
    "e2e_runs": "integer",
}
PROJECT_BRIEF_FIELDS = {**PROJECT_CORE_FIELDS, **PROJECT_STATS_FIELDS}
ARCHIVE_AFFECTED_FIELDS = {
    "documents": "integer",
    "requirements": "integer",
    "testpoints": "integer",
    "testcases": "integer",
    "environments": "integer",
    "e2e_environments": "integer",
    "e2e_scenarios": "integer",
    "e2e_suites": "integer",
}
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$")
BUILTIN_ARCHIVE_DETAIL = "内置项目「自动化测试平台（自身）」不可归档"


@pytest.fixture
def api():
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
    client = TestClient(app)
    try:
        yield client, session_factory
    finally:
        app.dependency_overrides.clear()


def _assert_kind(field: str, kind: str, value) -> None:
    if kind == "integer":
        assert type(value) is int, f"{field}: 期望 integer，实际 {type(value)} ({value!r})"
    elif kind == "string":
        assert type(value) is str, f"{field}: 期望 string，实际 {type(value)} ({value!r})"
    elif kind == "boolean":
        assert type(value) is bool, f"{field}: 期望 boolean，实际 {type(value)} ({value!r})"
    elif kind == "datetime":
        assert isinstance(value, str), f"{field}: 期望 datetime 字符串"
        assert DATETIME_RE.match(value), f"{field}: 非 UTC 无时区 ISO 日期: {value!r}"
        parsed = datetime.fromisoformat(value)
        assert parsed.tzinfo is None
    else:  # pragma: no cover
        raise AssertionError(kind)


def _assert_fields(payload: dict, fields: dict, *, exact: bool = False) -> dict:
    assert isinstance(payload, dict)
    for field, kind in fields.items():
        assert field in payload, f"缺少字段 {field}: {sorted(payload)}"
        _assert_kind(field, kind, payload[field])
    if exact:
        assert set(payload) == set(fields), f"字段集合漂移: {sorted(payload)} vs {sorted(fields)}"
    return payload


def _assert_project_brief(payload: dict, *, exact: bool = False) -> dict:
    _assert_fields(payload, PROJECT_BRIEF_FIELDS, exact=exact)
    assert payload["id"] > 0
    return payload


def _assert_affected(payload: dict, *, exact: bool = False) -> dict:
    _assert_fields(payload, ARCHIVE_AFFECTED_FIELDS, exact=exact)
    return payload


def _assert_preview(payload: dict) -> dict:
    assert set(payload) == {"deleted", "requires_confirm", "affected"}, payload
    assert payload["deleted"] is False
    assert payload["requires_confirm"] is True
    _assert_affected(payload["affected"])
    return payload


def _assert_confirmed(payload: dict) -> dict:
    assert set(payload) == {"deleted", "affected"}, payload
    assert payload["deleted"] is True
    _assert_affected(payload["affected"])
    return payload


def _add_project(session_factory, name: str, **overrides) -> int:
    db = session_factory()
    try:
        project = Project(name=name, **overrides)
        db.add(project)
        db.commit()
        return project.id
    finally:
        db.close()


def _make_assets(
    session_factory,
    project_id: int,
    prefix: str,
    *,
    documents: int = 2,
    requirements: int = 2,
    testpoints: int = 2,
    testcases: int = 2,
    environments: int = 1,
    executions: int = 1,
    e2e_environments: int = 1,
    e2e_scenarios: int = 1,
    e2e_suites: int = 1,
    e2e_runs: int = 1,
    source_configs: int = 1,
) -> dict:
    db = session_factory()
    ids: dict = {
        "documents": [],
        "requirements": [],
        "testpoints": [],
        "testcases": [],
        "environments": [],
        "executions": [],
        "e2e_environments": [],
        "e2e_scenarios": [],
        "e2e_suites": [],
        "e2e_runs": [],
        "source_configs": [],
    }
    try:
        docs = []
        for i in range(documents):
            doc = Document(
                name=f"{prefix}-doc{i}.md",
                fmt="markdown",
                content_hash=f"{prefix}-doc-hash-{i}",
                raw=f"# {prefix} {i}\n\n内容",
                project_id=project_id,
            )
            db.add(doc)
            docs.append(doc)
        db.flush()
        reqs = []
        for i in range(requirements):
            doc = docs[i % len(docs)]
            req = Requirement(
                project_id=project_id,
                document_id=doc.id,
                title=f"{prefix}-需求{i}",
                description=f"{prefix} 需求描述 {i}",
                fingerprint=f"{prefix}-req-fp-{i}",
            )
            db.add(req)
            reqs.append(req)
        db.flush()
        tps = []
        for i in range(testpoints):
            req = reqs[i % len(reqs)]
            tp = TestPoint(
                project_id=project_id,
                requirement_id=req.id,
                title=f"{prefix}-测试点{i}",
                description=f"{prefix} 测试点描述 {i}",
            )
            db.add(tp)
            tps.append(tp)
        db.flush()
        tcs = []
        for i in range(testcases):
            tp = tps[i % len(tps)]
            tc = TestCase(
                project_id=project_id,
                test_point_id=tp.id,
                requirement_id=tp.requirement_id,
                name=f"{prefix}-用例{i}",
                case_type="api",
            )
            db.add(tc)
            tcs.append(tc)
        envs = []
        for i in range(environments):
            env = Environment(name=f"{prefix}-env{i}", base_url="http://127.0.0.1:8100", project_id=project_id)
            db.add(env)
            envs.append(env)
        db.flush()
        execs = []
        for i in range(executions):
            ex = Execution(
                project_id=project_id,
                environment_id=envs[i % len(envs)].id if envs else None,
                name=f"{prefix}-exec{i}",
                status="completed",
                total=1,
                passed=1,
                started_at=datetime(2026, 1, 2, 3, 4, 5),
                finished_at=datetime(2026, 1, 2, 3, 4, 6),
            )
            db.add(ex)
            execs.append(ex)
        e2e_envs = []
        for i in range(e2e_environments):
            e2e_env = E2EEnvironment(
                name=f"{prefix}-e2e-env{i}",
                code=f"{prefix}-e2e-env{i}",
                base_url="http://127.0.0.1:8100",
                project_id=project_id,
            )
            db.add(e2e_env)
            e2e_envs.append(e2e_env)
        db.flush()
        scenarios = []
        for i in range(e2e_scenarios):
            sc = E2EScenario(
                name=f"{prefix}-e2e-sc{i}",
                code=f"{prefix}-e2e-sc{i}",
                steps=[{"action": "navigate", "url": "/"}],
                project_id=project_id,
            )
            db.add(sc)
            scenarios.append(sc)
        suites = []
        for i in range(e2e_suites):
            suite = E2ESuite(name=f"{prefix}-e2e-suite{i}", project_id=project_id, scenario_refs=[])
            db.add(suite)
            suites.append(suite)
        db.flush()
        runs = []
        for i in range(e2e_runs):
            run = E2ERun(
                project_id=project_id,
                environment_id=e2e_envs[i % len(e2e_envs)].id if e2e_envs else None,
                suite_id=suites[i % len(suites)].id if suites else None,
                status="passed",
                total_count=1,
                passed_count=1,
            )
            db.add(run)
            runs.append(run)
        configs = []
        for i in range(source_configs):
            cfg = E2ESourceConfig(
                project_id=project_id,
                repo_root="/tmp/fake-repo",
                routes_file="src/router.ts",
            )
            db.add(cfg)
            configs.append(cfg)
        db.commit()
        ids["documents"] = [r.id for r in docs]
        ids["requirements"] = [r.id for r in reqs]
        ids["testpoints"] = [r.id for r in tps]
        ids["testcases"] = [r.id for r in tcs]
        ids["environments"] = [r.id for r in envs]
        ids["executions"] = [r.id for r in execs]
        ids["e2e_environments"] = [r.id for r in e2e_envs]
        ids["e2e_scenarios"] = [r.id for r in scenarios]
        ids["e2e_suites"] = [r.id for r in suites]
        ids["e2e_runs"] = [r.id for r in runs]
        ids["source_configs"] = [r.id for r in configs]
        return ids
    finally:
        db.close()


def _snapshot(session_factory, project_ids: list[int]) -> dict:
    """归档测试用状态快照：项目/资产软删/执行记录/源码配置。"""
    db = session_factory()
    try:
        projects = [(p.id, p.name, p.status, p.updated_at) for p in db.query(Project).filter(Project.id.in_(project_ids)).order_by(Project.id).all()]
        docs = [(r.id, r.project_id, r.deleted_at) for r in db.query(Document).filter(Document.project_id.in_(project_ids)).order_by(Document.id).all()]
        reqs = [(r.id, r.project_id, r.deleted_at) for r in db.query(Requirement).filter(Requirement.project_id.in_(project_ids)).order_by(Requirement.id).all()]
        tps = [(r.id, r.project_id, r.deleted_at) for r in db.query(TestPoint).filter(TestPoint.project_id.in_(project_ids)).order_by(TestPoint.id).all()]
        tcs = [(r.id, r.project_id, r.deleted_at) for r in db.query(TestCase).filter(TestCase.project_id.in_(project_ids)).order_by(TestCase.id).all()]
        envs = [(r.id, r.project_id, r.deleted_at) for r in db.query(Environment).filter(Environment.project_id.in_(project_ids)).order_by(Environment.id).all()]
        execs = [(r.id, r.project_id, r.status, r.started_at, r.finished_at) for r in db.query(Execution).filter(Execution.project_id.in_(project_ids)).order_by(Execution.id).all()]
        e2e_envs = [(r.id, r.project_id, r.deleted_at) for r in db.query(E2EEnvironment).filter(E2EEnvironment.project_id.in_(project_ids)).order_by(E2EEnvironment.id).all()]
        e2e_scs = [(r.id, r.project_id, r.deleted_at) for r in db.query(E2EScenario).filter(E2EScenario.project_id.in_(project_ids)).order_by(E2EScenario.id).all()]
        e2e_suites = [(r.id, r.project_id, r.deleted_at) for r in db.query(E2ESuite).filter(E2ESuite.project_id.in_(project_ids)).order_by(E2ESuite.id).all()]
        e2e_runs = [(r.id, r.project_id, r.status, r.total_count, r.passed_count) for r in db.query(E2ERun).filter(E2ERun.project_id.in_(project_ids)).order_by(E2ERun.id).all()]
        configs = [(r.id, r.project_id) for r in db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id.in_(project_ids)).order_by(E2ESourceConfig.id).all()]
        return {
            "projects": projects,
            "documents": docs,
            "requirements": reqs,
            "testpoints": tps,
            "testcases": tcs,
            "environments": envs,
            "executions": execs,
            "e2e_environments": e2e_envs,
            "e2e_scenarios": e2e_scs,
            "e2e_suites": e2e_suites,
            "e2e_runs": e2e_runs,
            "source_configs": configs,
        }
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. 行为基线：字段清单、类型、日期、分页、错误
# ---------------------------------------------------------------------------


def test_project_list_and_detail_full_field_manifest(api):
    client, session_factory = api
    # 固定日期，校验日期格式/值不被 response_model 改写。
    pid = _add_project(
        session_factory,
        "契约项目",
        description="项目说明",
        system_url="https://example.test",
        created_at=datetime(2025, 1, 2, 3, 4, 5, 123456),
        updated_at=datetime(2025, 1, 2, 3, 4, 6, 654321),
    )
    _make_assets(
        session_factory,
        pid,
        "契约",
        documents=2,
        requirements=2,
        testpoints=2,
        testcases=2,
        environments=0,
        executions=0,
        e2e_environments=0,
        e2e_scenarios=0,
        e2e_suites=0,
        e2e_runs=0,
        source_configs=0,
    )

    listed = client.get("/api/projects")
    assert listed.status_code == 200
    page = listed.json()
    assert set(page) == {"items", "total", "page", "size"}
    assert page["total"] == 1 and page["page"] == 1 and page["size"] == 20
    row = _assert_project_brief(page["items"][0], exact=False)
    assert row["id"] == pid
    assert row["name"] == "契约项目"
    assert row["description"] == "项目说明"
    assert row["system_url"] == "https://example.test"
    assert row["status"] == "active"
    assert row["is_builtin"] is False
    assert row["created_at"] == "2025-01-02T03:04:05.123456"
    assert row["updated_at"] == "2025-01-02T03:04:06.654321"
    assert row["documents"] == 2 and row["requirements"] == 2
    assert row["testpoints"] == 2 and row["testcases"] == 2
    assert row["environments"] == 0 and row["executions"] == 0
    assert row["e2e_environments"] == 0 and row["e2e_scenarios"] == 0
    assert row["e2e_suites"] == 0 and row["e2e_runs"] == 0

    detail = client.get(f"/api/projects/{pid}")
    assert detail.status_code == 200
    body = _assert_project_brief(detail.json())
    assert body == row, "详情与列表项应保持一致"
    assert set(body) == set(PROJECT_BRIEF_FIELDS)


def test_project_list_empty_pagination_keyword_and_order(api):
    client, session_factory = api
    empty = client.get("/api/projects")
    assert empty.status_code == 200
    assert empty.json() == {"items": [], "total": 0, "page": 1, "size": 20}

    ids = [_add_project(session_factory, f"分页项目-{i}") for i in range(3)]
    extra_id = _add_project(session_factory, "另一个名称")
    rows = client.get("/api/projects", params={"page": 1, "size": 2}).json()
    assert rows["total"] == 4 and rows["page"] == 1 and rows["size"] == 2
    assert len(rows["items"]) == 2 and rows["items"][0]["id"] > rows["items"][1]["id"]
    second = client.get("/api/projects", params={"page": 2, "size": 2}).json()
    assert second["total"] == 4 and len(second["items"]) == 2
    assert [r["id"] for r in rows["items"] + second["items"]] == sorted(ids + [extra_id], reverse=True)

    keyword = client.get("/api/projects", params={"keyword": "分页项目"}).json()
    assert keyword["total"] == 3
    assert all("分页项目" in item["name"] for item in keyword["items"])
    assert all(_assert_project_brief(item) for item in keyword["items"])

    # _paginate 既有夹取语义：page 0→1，size 0→1。
    clamped = client.get("/api/projects", params={"page": 0, "size": 0}).json()
    assert clamped["page"] == 1 and clamped["size"] == 1 and len(clamped["items"]) == 1


def test_project_error_contract_and_builtin_protection(api):
    client, session_factory = api
    missing = client.get("/api/projects/999999")
    assert missing.status_code == 404 and missing.json() == {"detail": "project not found"}
    delete_missing = client.delete("/api/projects/999999")
    assert delete_missing.status_code == 404 and delete_missing.json() == {"detail": "project not found"}

    assert client.get("/api/projects/not-an-int").status_code == 422
    assert client.delete("/api/projects/not-an-int").status_code == 422
    assert client.get("/api/projects", params={"page": "abc"}).status_code == 422
    assert client.get("/api/projects", params={"size": "abc"}).status_code == 422
    assert client.delete(f"/api/projects/{_add_project(session_factory, '确认参数')}", params={"confirm": "maybe"}).status_code == 422

    builtin = _add_project(session_factory, "自动化测试平台（自身）", is_builtin=True)
    for params in ({}, {"confirm": "false"}, {"confirm": "true"}):
        response = client.delete(f"/api/projects/{builtin}", params=params)
        assert response.status_code == 400
        assert response.json() == {"detail": BUILTIN_ARCHIVE_DETAIL}
    detail = client.get(f"/api/projects/{builtin}")
    assert detail.status_code == 200 and detail.json()["is_builtin"] is True
    assert detail.json()["status"] == "active"
    # 内置项目仍在列表中（ProjectFilter 需要展示/置顶内置项目）；归档失败不改变状态。
    listed = {item["id"]: item for item in client.get("/api/projects").json()["items"]}
    assert builtin in listed and listed[builtin]["is_builtin"] is True


# ---------------------------------------------------------------------------
# 2. 归档预览 / 确认：不写库、计数、软删、执行历史保留、影响隔离
# ---------------------------------------------------------------------------


def test_archive_preview_confirm_counts_history_and_isolation(api):
    client, session_factory = api
    a = _add_project(session_factory, "归档项目A")
    b = _add_project(session_factory, "对照项目B")
    ids_a = _make_assets(
        session_factory,
        a,
        "A",
        documents=2,
        requirements=2,
        testpoints=2,
        testcases=2,
        environments=1,
        executions=1,
        e2e_environments=1,
        e2e_scenarios=1,
        e2e_suites=1,
        e2e_runs=1,
        source_configs=1,
    )
    ids_b = _make_assets(session_factory, b, "B", documents=1, requirements=0, testpoints=0, testcases=0, environments=0, executions=0, e2e_environments=0, e2e_scenarios=0, e2e_suites=0, e2e_runs=0, source_configs=0)

    expected_affected = {
        "documents": 2,
        "requirements": 2,
        "testpoints": 2,
        "testcases": 2,
        "environments": 1,
        "e2e_environments": 1,
        "e2e_scenarios": 1,
        "e2e_suites": 1,
    }
    before_preview = _snapshot(session_factory, [a, b])

    preview_resp = client.delete(f"/api/projects/{a}")
    assert preview_resp.status_code == 200
    preview = _assert_preview(preview_resp.json())
    assert preview["affected"] == expected_affected
    assert set(preview["affected"]) == set(ARCHIVE_AFFECTED_FIELDS)

    # 预览不写库：项目、资产、执行、E2E 配置全部与调用前一致。
    assert _snapshot(session_factory, [a, b]) == before_preview
    listed_after_preview = client.get("/api/projects").json()["items"]
    assert any(item["id"] == a for item in listed_after_preview)
    assert client.get(f"/api/projects/{a}").json()["status"] == "active"

    confirm_resp = client.delete(f"/api/projects/{a}", params={"confirm": "true"})
    assert confirm_resp.status_code == 200
    confirmed = _assert_confirmed(confirm_resp.json())
    assert confirmed["affected"] == expected_affected

    after = _snapshot(session_factory, [a, b])
    project_a = next(row for row in after["projects"] if row[0] == a)
    assert project_a[2] == "archived"
    # A 的业务资产整链软删；执行记录/运行历史保留；E2E 源码配置按既有例外清除。
    for key in ("documents", "requirements", "testpoints", "testcases", "environments", "e2e_environments", "e2e_scenarios", "e2e_suites"):
        assert all(row[2] is not None for row in after[key] if row[1] == a), f"A 的 {key} 应软删"
    assert [row for row in after["executions"] if row[1] == a] == [row for row in before_preview["executions"] if row[1] == a]
    assert [row for row in after["e2e_runs"] if row[1] == a] == [row for row in before_preview["e2e_runs"] if row[1] == a]
    assert [row for row in after["source_configs"] if row[1] == a] == []
    assert len(ids_a["executions"]) == 1 and len(ids_a["e2e_runs"]) == 1
    # 历史执行详情仍可读取（项目归档不改写执行记录/归属快照）。
    exec_detail = client.get(f"/api/executions/{ids_a['executions'][0]}")
    assert exec_detail.status_code == 200
    assert exec_detail.json()["execution"]["id"] == ids_a["executions"][0]
    assert exec_detail.json()["execution"]["status"] == "completed"
    # 其他项目 B 完全不受影响。
    for key in ("documents", "requirements", "testpoints", "testcases", "environments", "e2e_environments", "e2e_scenarios", "e2e_suites"):
        assert [row for row in after[key] if row[1] == b] == [row for row in before_preview[key] if row[1] == b], f"B 的 {key} 被影响"
    assert [row for row in after["projects"] if row[0] == b] == [row for row in before_preview["projects"] if row[0] == b]
    assert [row for row in after["executions"] if row[1] == b] == [row for row in before_preview["executions"] if row[1] == b]
    assert [row for row in after["e2e_runs"] if row[1] == b] == [row for row in before_preview["e2e_runs"] if row[1] == b]
    assert [row for row in after["source_configs"] if row[1] == b] == [row for row in before_preview["source_configs"] if row[1] == b]

    # 列表排除已归档项目；详情保留既有可读行为（status=archived）。
    listed = client.get("/api/projects").json()["items"]
    assert all(item["id"] != a for item in listed)
    assert any(item["id"] == b for item in listed)
    archived_detail = client.get(f"/api/projects/{a}")
    assert archived_detail.status_code == 200
    assert archived_detail.json()["status"] == "archived"
    assert _assert_project_brief(archived_detail.json())["documents"] == 0  # 统计按软删过滤
    assert any(item["id"] == b for item in client.get("/api/projects", params={"keyword": "对照项目B"}).json()["items"])


def test_archived_project_rearchive_and_confirm_variants(api):
    """既有行为：已归档项目可再次预览/确认（计数归零）；confirm=0/1 变体语义保持。"""
    client, session_factory = api
    pid = _add_project(session_factory, "重归档项目")
    _make_assets(session_factory, pid, "R", documents=1, requirements=0, testpoints=0, testcases=0, environments=0, executions=0, e2e_environments=0, e2e_scenarios=0, e2e_suites=0, e2e_runs=0, source_configs=0)
    first = client.delete(f"/api/projects/{pid}", params={"confirm": "1"})
    assert first.status_code == 200
    first_body = _assert_confirmed(first.json())
    assert first_body["affected"]["documents"] == 1

    preview_again = client.delete(f"/api/projects/{pid}", params={"confirm": "0"})
    assert preview_again.status_code == 200
    again_body = _assert_preview(preview_again.json())
    assert again_body["affected"]["documents"] == 0
    assert again_body["affected"] == {key: 0 for key in ARCHIVE_AFFECTED_FIELDS}

    confirm_again = client.delete(f"/api/projects/{pid}", params={"confirm": "true"})
    assert confirm_again.status_code == 200
    assert _assert_confirmed(confirm_again.json())["affected"] == {key: 0 for key in ARCHIVE_AFFECTED_FIELDS}
    assert client.get(f"/api/projects/{pid}").json()["status"] == "archived"


def test_archive_dynamic_count_provider_and_hook_are_not_filtered(api, monkeypatch):
    client, session_factory = api
    pid = _add_project(session_factory, "动态扩展项目")

    # 模拟未来模块注册新的项目统计贡献（动态键）。
    provider_calls: list[int] = []

    def fake_provider(db, project_id: int):
        provider_calls.append(project_id)
        return {"performance_runs": 3, "future_metric": 5}

    monkeypatch.setitem(project_assets._COUNT_PROVIDERS, "fake_performance", fake_provider)

    detail = client.get(f"/api/projects/{pid}")
    assert detail.status_code == 200
    body = _assert_project_brief(detail.json())
    assert body["performance_runs"] == 3
    assert body["future_metric"] == 5
    assert _assert_project_brief(client.get("/api/projects").json()["items"][0])["performance_runs"] == 3

    # 模拟未来模块注册新的归档钩子（动态 affected 键）；预览与确认都应保留且不误写。
    hook_calls: list[bool] = []

    def fake_hook(db, project_id, now, apply):
        hook_calls.append(bool(apply))
        return {"performance_runs": 2, "future_metric": 7}

    monkeypatch.setitem(project_assets._ARCHIVE_HOOKS, "fake_performance", fake_hook)
    preview = client.delete(f"/api/projects/{pid}")
    assert preview.status_code == 200
    preview_body = _assert_preview(preview.json())
    assert preview_body["affected"]["performance_runs"] == 2
    assert preview_body["affected"]["future_metric"] == 7
    assert preview_body["affected"]["documents"] == 0
    assert hook_calls == [False]

    confirmed = client.delete(f"/api/projects/{pid}", params={"confirm": "true"})
    assert confirmed.status_code == 200
    confirmed_body = _assert_confirmed(confirmed.json())
    assert confirmed_body["affected"]["performance_runs"] == 2
    assert confirmed_body["affected"]["future_metric"] == 7
    # 既有实现：确认归档内部也会先调用一次 preview hook 再 apply；只要求预览阶段全为 False、
    # 最终 apply 为 True，不改变既有调用顺序。
    assert hook_calls[0] is False and hook_calls[-1] is True
    assert all(call is False for call in hook_calls[:-1])


# ---------------------------------------------------------------------------
# 3. 响应模型 / OpenAPI
# ---------------------------------------------------------------------------


def test_project_response_models_reject_drift_and_allow_extras():
    from app.schemas.projects import (
        ProjectArchiveAffected,
        ProjectArchiveConfirmed,
        ProjectArchivePreview,
        ProjectArchiveResponse,
        ProjectBrief,
        ProjectError,
        ProjectPage,
    )

    assert set(ProjectBrief.model_fields) == set(PROJECT_BRIEF_FIELDS)
    assert all(field.is_required() for field in ProjectBrief.model_fields.values())
    assert set(ProjectPage.model_fields) == {"items", "total", "page", "size"}
    assert set(ProjectArchiveAffected.model_fields) == set(ARCHIVE_AFFECTED_FIELDS)
    assert set(ProjectArchivePreview.model_fields) == {"deleted", "requires_confirm", "affected"}
    assert set(ProjectArchiveConfirmed.model_fields) == {"deleted", "affected"}
    assert set(ProjectError.model_fields) == {"detail"}

    payload = {
        "id": 1,
        "name": "P",
        "description": "",
        "system_url": "",
        "status": "active",
        "is_builtin": False,
        "created_at": "2025-01-02T03:04:05.123456",
        "updated_at": "2025-01-02T03:04:06.654321",
        **{key: 0 for key in PROJECT_STATS_FIELDS},
    }
    parsed = ProjectBrief.model_validate({**payload, "performance_runs": 9})
    assert parsed.model_dump()["performance_runs"] == 9
    assert ProjectBrief.model_json_schema().get("additionalProperties") is True
    with pytest.raises(ValidationError):
        ProjectBrief.model_validate({k: v for k, v in payload.items() if k != "documents"})
    with pytest.raises(ValidationError):
        ProjectBrief.model_validate({**payload, "documents": "2"})
    with pytest.raises(ValidationError):
        ProjectBrief.model_validate({**payload, "created_at": ["not-a-date"]})
    with pytest.raises(ValidationError):
        ProjectBrief.model_validate({**payload, "is_builtin": "false"})

    affected_payload = {**{key: 0 for key in ARCHIVE_AFFECTED_FIELDS}, "performance_runs": 2}
    affected = ProjectArchiveAffected.model_validate(affected_payload)
    assert affected.model_dump()["performance_runs"] == 2
    assert ProjectArchiveAffected.model_json_schema().get("additionalProperties") is True
    with pytest.raises(ValidationError):
        ProjectArchiveAffected.model_validate({k: v for k, v in affected_payload.items() if k != "documents"})

    preview = ProjectArchiveResponse.__args__[0]  # type: ignore[attr-defined]
    confirmed = ProjectArchiveResponse.__args__[1]  # type: ignore[attr-defined]
    assert preview is ProjectArchivePreview and confirmed is ProjectArchiveConfirmed
    assert preview.model_validate({"deleted": False, "requires_confirm": True, "affected": affected_payload}).deleted is False
    assert confirmed.model_validate({"deleted": True, "affected": affected_payload}).deleted is True
    with pytest.raises(ValidationError):
        preview.model_validate({"deleted": True, "requires_confirm": True, "affected": affected_payload})
    with pytest.raises(ValidationError):
        confirmed.model_validate({"deleted": False, "affected": affected_payload})
    assert ProjectError.model_validate({"detail": "project not found"}).detail == "project not found"


def test_project_openapi_exposes_contracts():
    spec = app.openapi()
    schemas = spec["components"]["schemas"]

    brief = schemas["ProjectBrief"]
    assert set(brief["required"]) == set(PROJECT_BRIEF_FIELDS)
    assert set(PROJECT_BRIEF_FIELDS).issubset(brief["properties"])
    assert brief.get("additionalProperties") is True

    def openapi_kind(schema: dict) -> str:
        if "anyOf" in schema:
            parts = schema["anyOf"]
            nullable = any(part.get("type") == "null" for part in parts)
            non_null = [part for part in parts if part.get("type") != "null"]
            assert len(non_null) == 1, schema
            inner = non_null[0]
            if inner.get("type") == "string" and inner.get("format") == "date-time":
                return "nullable_datetime" if nullable else "datetime"
            if inner.get("type") == "string":
                return "nullable_string" if nullable else "string"
            raise AssertionError(schema)
        if schema.get("type") == "string" and schema.get("format") == "date-time":
            return "datetime"
        mapping = {"integer": "integer", "string": "string", "boolean": "boolean", "object": "object"}
        kind = mapping.get(schema.get("type"))
        assert kind is not None, schema
        return kind

    for field, expected in PROJECT_BRIEF_FIELDS.items():
        assert openapi_kind(brief["properties"][field]) == expected, field

    page = schemas["ProjectPage"]
    assert set(page["required"]) == {"items", "total", "page", "size"}
    items_schema = page["properties"]["items"]
    assert items_schema["type"] == "array"
    assert items_schema["items"] == {"$ref": "#/components/schemas/ProjectBrief"}
    assert openapi_kind(page["properties"]["total"]) == "integer"
    assert openapi_kind(page["properties"]["page"]) == "integer"
    assert openapi_kind(page["properties"]["size"]) == "integer"
    assert page.get("additionalProperties") is True

    affected = schemas["ProjectArchiveAffected"]
    assert set(affected["required"]) == set(ARCHIVE_AFFECTED_FIELDS)
    assert set(ARCHIVE_AFFECTED_FIELDS).issubset(affected["properties"])
    for field in ARCHIVE_AFFECTED_FIELDS:
        assert openapi_kind(affected["properties"][field]) == "integer"
    assert affected.get("additionalProperties") is True

    preview = schemas["ProjectArchivePreview"]
    confirmed = schemas["ProjectArchiveConfirmed"]
    for schema, required, literal in [
        (preview, {"deleted", "requires_confirm", "affected"}, False),
        (confirmed, {"deleted", "affected"}, True),
    ]:
        assert set(schema["required"]) == required
        deleted = schema["properties"]["deleted"]
        assert deleted.get("const") is literal or deleted.get("enum") == [literal], deleted
        assert schema["properties"]["affected"] == {"$ref": "#/components/schemas/ProjectArchiveAffected"}
        assert schema.get("additionalProperties") is True
    requires = preview["properties"]["requires_confirm"]
    assert requires.get("const") is True or requires.get("enum") == [True], requires

    error = schemas["ProjectError"]
    assert error["required"] == ["detail"] and error["properties"]["detail"]["type"] == "string"

    paths = spec["paths"]

    def ok_schema(path: str, method: str):
        return paths[path][method]["responses"]["200"]["content"]["application/json"]["schema"]

    def error_refs(path: str, method: str):
        responses = paths[path][method]["responses"]
        return {
            code: responses[code]["content"]["application/json"]["schema"].get("$ref")
            for code in ("400", "404")
            if code in responses
        }

    assert ok_schema("/api/projects", "get") == {"$ref": "#/components/schemas/ProjectPage"}
    assert ok_schema("/api/projects/{project_id}", "get") == {"$ref": "#/components/schemas/ProjectBrief"}
    delete_ok = ok_schema("/api/projects/{project_id}", "delete")
    assert "anyOf" in delete_ok or "oneOf" in delete_ok, delete_ok
    branches = delete_ok.get("anyOf") or delete_ok.get("oneOf")
    assert {b.get("$ref") for b in branches} == {
        "#/components/schemas/ProjectArchivePreview",
        "#/components/schemas/ProjectArchiveConfirmed",
    }
    assert error_refs("/api/projects/{project_id}", "get") == {"404": "#/components/schemas/ProjectError"}
    assert error_refs("/api/projects/{project_id}", "delete") == {
        "400": "#/components/schemas/ProjectError",
        "404": "#/components/schemas/ProjectError",
    }
    for path, method in [("/api/projects", "get"), ("/api/projects/{project_id}", "get"), ("/api/projects/{project_id}", "delete")]:
        assert "422" in paths[path][method]["responses"]


# ---------------------------------------------------------------------------
# 4. 跨端契约检查（基线工件 + live OpenAPI + 前端 TS）与构建门禁
# ---------------------------------------------------------------------------


def _node() -> str:
    # 显式运行环境前置：Node 缺失/低于 20.11/不在支持范围时给出当前版本、解析路径、最低要求与解决办法。
    return require_node_toolchain()


def _run_project_check(
    tmp_path: Path,
    *,
    openapi: dict | None = None,
    source: Path | None = None,
    contract: Path | None = None,
    name: str = "project",
) -> subprocess.CompletedProcess:
    assert PROJECT_CHECKER.is_file(), f"缺少项目契约检查脚本: {PROJECT_CHECKER}"
    assert PROJECT_CONTRACT.is_file(), f"缺少项目契约基线工件: {PROJECT_CONTRACT}"
    cmd = [
        _node(),
        str(PROJECT_CHECKER),
        "--contract",
        str(contract or PROJECT_CONTRACT),
        "--source",
        str(source or PROJECTS_TS),
    ]
    if openapi is not None:
        spec_file = tmp_path / f"{name}.openapi.json"
        spec_file.write_text(json.dumps(openapi, ensure_ascii=False), encoding="utf-8")
        cmd += ["--openapi", str(spec_file)]
    return subprocess.run(cmd, cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60)


def _check_output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout}\n{result.stderr}".strip()


@pytest.mark.node_contract
def test_project_cross_end_checker_accepts_live_openapi(tmp_path):
    result = _run_project_check(tmp_path, openapi=app.openapi(), name="real")
    assert result.returncode == 0, _check_output(result)
    out = _check_output(result)
    assert "ProjectBrief" in out and "ProjectArchivePreview" in out


@pytest.mark.node_contract
def test_project_cross_end_checker_detects_removed_backend_field(tmp_path):
    spec = copy.deepcopy(app.openapi())
    brief = spec["components"]["schemas"]["ProjectBrief"]
    brief["properties"].pop("documents")
    brief["required"].remove("documents")
    result = _run_project_check(tmp_path, openapi=spec, name="removed")
    assert result.returncode == 1, _check_output(result)
    assert "documents" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_detects_backend_type_change(tmp_path):
    spec = copy.deepcopy(app.openapi())
    spec["components"]["schemas"]["ProjectBrief"]["properties"]["documents"] = {"type": "string"}
    result = _run_project_check(tmp_path, openapi=spec, name="type")
    assert result.returncode == 1, _check_output(result)
    assert "documents" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_detects_archive_branch_drift(tmp_path):
    spec = copy.deepcopy(app.openapi())
    preview = spec["components"]["schemas"]["ProjectArchivePreview"]
    preview["properties"].pop("requires_confirm")
    preview["required"].remove("requires_confirm")
    result = _run_project_check(tmp_path, openapi=spec, name="archive")
    assert result.returncode == 1, _check_output(result)
    assert "requires_confirm" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_detects_page_and_affected_drift(tmp_path):
    spec = copy.deepcopy(app.openapi())
    spec["components"]["schemas"]["ProjectPage"]["properties"]["total"] = {"type": "string"}
    result = _run_project_check(tmp_path, openapi=spec, name="page-drift")
    assert result.returncode == 1, _check_output(result)
    assert "total" in _check_output(result)

    spec2 = copy.deepcopy(app.openapi())
    affected = spec2["components"]["schemas"]["ProjectArchiveAffected"]
    affected["properties"].pop("documents")
    affected["required"].remove("documents")
    result2 = _run_project_check(tmp_path, openapi=spec2, name="affected-drift")
    assert result2.returncode == 1, _check_output(result2)
    assert "documents" in _check_output(result2)


@pytest.mark.node_contract
def test_project_cross_end_checker_allows_compatible_backend_field(tmp_path):
    spec = copy.deepcopy(app.openapi())
    brief = spec["components"]["schemas"]["ProjectBrief"]
    brief["properties"]["future_compatible_field"] = {"type": "string"}
    brief["required"].append("future_compatible_field")
    result = _run_project_check(tmp_path, openapi=spec, name="additive")
    assert result.returncode == 0, _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_rejects_frontend_dependency_removed(tmp_path):
    source = PROJECTS_TS.read_text(encoding="utf-8")
    mutated = re.sub(r"^\s*documents:\s*number;\s*$", "", source, count=1, flags=re.MULTILINE)
    assert mutated != source
    path = tmp_path / "projects.ts"
    path.write_text(mutated, encoding="utf-8")
    result = _run_project_check(tmp_path, source=path, name="fe-removed")
    assert result.returncode == 1, _check_output(result)
    assert "documents" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_rejects_frontend_dependency_type_change(tmp_path):
    source = PROJECTS_TS.read_text(encoding="utf-8")
    mutated = re.sub(r"^(\s*documents:\s*)number;", r"\1string;", source, count=1, flags=re.MULTILINE)
    assert mutated != source
    path = tmp_path / "projects.ts"
    path.write_text(mutated, encoding="utf-8")
    result = _run_project_check(tmp_path, source=path, name="fe-type")
    assert result.returncode == 1, _check_output(result)
    assert "documents" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_rejects_frontend_archive_type_drift(tmp_path):
    source = PROJECTS_TS.read_text(encoding="utf-8")
    mutated = source.replace("requires_confirm: true;", "requires_confirm: false;", 1)
    assert mutated != source
    path = tmp_path / "projects.ts"
    path.write_text(mutated, encoding="utf-8")
    result = _run_project_check(tmp_path, source=path, name="fe-archive")
    assert result.returncode == 1, _check_output(result)
    assert "requires_confirm" in _check_output(result)


@pytest.mark.node_contract
def test_project_cross_end_checker_rejects_frontend_union_and_api_return_drift(tmp_path):
    source = PROJECTS_TS.read_text(encoding="utf-8")

    extra_member = source.replace(
        "export type ProjectArchiveResponse = ProjectArchivePreview | ProjectArchiveConfirmed;",
        "export type ProjectArchiveResponse = ProjectArchivePreview | ProjectArchiveConfirmed | string;",
        1,
    )
    assert extra_member != source
    p1 = tmp_path / "projects-union.ts"
    p1.write_text(extra_member, encoding="utf-8")
    r1 = _run_project_check(tmp_path, source=p1, name="fe-union-extra")
    assert r1.returncode == 1, _check_output(r1)
    assert "ProjectArchiveResponse" in _check_output(r1)

    delete_return = source.replace(
        "export function deleteProject(id: number, confirm = false): Promise<ProjectArchiveResponse> {",
        "export function deleteProject(id: number, confirm = false): Promise<ProjectArchivePreview> {",
        1,
    )
    assert delete_return != source
    p2 = tmp_path / "projects-delete.ts"
    p2.write_text(delete_return, encoding="utf-8")
    r2 = _run_project_check(tmp_path, source=p2, name="fe-delete-return")
    assert r2.returncode == 1, _check_output(r2)
    assert "deleteProject" in _check_output(r2)

    assert source.count("): Promise<ProjectPage> {") == 1
    list_return = source.replace(
        "): Promise<ProjectPage> {",
        "): Promise<Project> {",
        1,
    )
    assert list_return != source
    p3 = tmp_path / "projects-list.ts"
    p3.write_text(list_return, encoding="utf-8")
    r3 = _run_project_check(tmp_path, source=p3, name="fe-list-return")
    assert r3.returncode == 1, _check_output(r3)
    assert "listProjects" in _check_output(r3)


def test_project_contract_check_is_in_frontend_build_gate():
    package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = package["scripts"]
    assert scripts.get("check:project-contract") == "node scripts/check-project-contract.mjs"
    assert "npm run check:project-contract" in scripts["build"]
