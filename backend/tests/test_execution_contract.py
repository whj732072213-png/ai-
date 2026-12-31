"""A2 第二组：接口执行契约加固（列表 / 预演 / 创建 / 详情 / 取消）。

全部使用内存 SQLite + 模拟子进程/受控线程；禁止真实子进程、真实网络、正式库写入。
覆盖：
- 五端点真实响应字段清单/类型/可空性/日期/键顺序/错误语义；
- 同步（含零用例）与后台创建不同结构；independent/sequence；预演只读与摘要校验；
- 精确选例、跨项目、未审核/删除/失效/冲突、部分跳过、并发 429、超时、取消/重复取消/终态保护；
- 历史空值行、脱敏快照动态键完整保留；
- OpenAPI 契约、模型漂移、跨端检查器（复用 A2 第一组核心）与构建门禁注册、变异验证。
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import threading
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.core.runtime_env import require_node_toolchain
from app.main import app
from app.models import Environment, Execution, ExecutionResult, Project, TestCase, TestPoint
from app.runner import service as runner_service

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
EXECUTIONS_TS = FRONTEND_DIR / "src" / "api" / "executions.ts"
EXECUTION_CHECKER = FRONTEND_DIR / "scripts" / "check-execution-contract.mjs"
EXECUTION_CONTRACT = FRONTEND_DIR / "scripts" / "contracts" / "executions.openapi.json"
PACKAGE_JSON = FRONTEND_DIR / "package.json"
DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$")

EXECUTION_MODE_VALUES = ("independent", "sequence")
SELECTION_MODE_VALUES = ("explicit", "filtered")
SYNC_STATUS_VALUES = ("completed", "failed", "cancelled")

SUMMARY_FIELDS = [
    ("id", "int", False),
    ("name", "str", False),
    ("environment_id", "int", True),
    ("environment_name", "str", False),
    ("project_id", "int", True),
    ("project_name", "str", False),
    ("project_status", "str", False),
    ("status", "str", False),
    ("total", "int", False),
    ("passed", "int", False),
    ("failed", "int", False),
    ("started_at", "datetime", True),
    ("finished_at", "datetime", True),
    ("allure_dir", "str", False),
    ("execution_mode", ("enum", EXECUTION_MODE_VALUES), False),
    ("error_code", "str", False),
    ("error_summary", "str", False),
    ("timeout_seconds", "int", True),
    ("skipped_stale", "int", True),
    ("skipped_conflict", "int", True),
]

BRIEF_FIELDS = [
    ("id", "int", False),
    ("status", "str", False),
    ("total", "int", False),
    ("passed", "int", False),
    ("failed", "int", False),
    ("allure_dir", "str", False),
    ("execution_mode", ("enum", EXECUTION_MODE_VALUES), False),
    ("case_ids", ("array", "int"), False),
    ("error_code", "str", False),
    ("return_code", "int", True),
    ("error_summary", "str", False),
    ("timeout_seconds", "int", True),
    ("skipped_stale", "int", True),
    ("skipped_conflict", "int", True),
    ("project_id", "int", True),
    ("project_name", "str", False),
]

RESULT_FIELDS = [
    ("case_id", "int", True),
    ("status", "str", False),
    ("level", "str", False),
    ("source", "str", False),
    ("duration_ms", "int", False),
    ("error_message", "str", False),
    ("request_snapshot", "map", False),
    ("response_snapshot", "map", False),
]

PREVIEW_FIELDS = [
    ("execution_mode", ("enum", EXECUTION_MODE_VALUES), False),
    ("project_id", "int", True),
    ("total", "int", False),
    ("skipped_stale", "int", False),
    ("skipped_conflict", "int", False),
    ("selection_digest", "str", False),
    ("selection_mode", ("enum", SELECTION_MODE_VALUES), False),
    ("case_ids", ("array", "int"), False),
    ("cases", ("array", "preview_case"), False),
    ("project_name", "str", False),
    ("environment_name", "str", False),
    ("base_url", "str", False),
]

PREVIEW_CASE_FIELDS = [
    ("id", "int", False),
    ("version", "int", True),
    ("name", "str", False),
    ("level", "str", False),
]

SYNC_REQUIRED = [
    ("execution_id", "int", False),
    ("total", "int", False),
    ("passed", "int", False),
    ("failed", "int", False),
    ("allure_dir", "str", False),
    ("returncode", "int", False),
    ("stdout", "str", False),
    ("skipped_stale", "int", False),
    ("skipped_conflict", "int", False),
    ("timeout_seconds", "int", False),
]
SYNC_ORDER = [
    "execution_id",
    "status",
    "total",
    "passed",
    "failed",
    "allure_dir",
    "error_code",
    "returncode",
    "stdout",
    "skipped_stale",
    "skipped_conflict",
    "timeout_seconds",
]
SYNC_ZERO_ORDER = [
    "execution_id",
    "total",
    "passed",
    "failed",
    "allure_dir",
    "returncode",
    "stdout",
    "skipped_stale",
    "skipped_conflict",
    "timeout_seconds",
]
BACKGROUND_ORDER = ["execution_id", "status", "total", "skipped_stale", "skipped_conflict", "timeout_seconds"]
CANCEL_ORDER = ["cancelled", "execution_id", "status"]


# ---------------------------------------------------------------------------
# 夹具与通用断言
# ---------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch, tmp_path):
    # 执行契约测试使用内存 DB，执行 ID 从 1 开始；必须把一次性 input-contract 产物
    # 隔离到 pytest 临时目录，避免写到正式 storage/allure-results/exec-1 等目录。
    monkeypatch.setattr(runner_service.settings, "allure_results_dir", str(tmp_path / "allure-results"))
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
    with runner_service._EXECUTION_LOCK:
        before_threads = set(runner_service._EXECUTION_THREADS)
        before_processes = set(runner_service._EXECUTION_PROCESSES)

    def forbidden_popen(*args, **kwargs):  # pragma: no cover - 防止测试误执行真实子进程
        raise AssertionError("测试不得启动真实执行子进程；请安装 FakeProcess")

    monkeypatch.setattr(runner_service.subprocess, "Popen", forbidden_popen)
    client = TestClient(app)
    try:
        yield client, session_factory
    finally:
        app.dependency_overrides.clear()
        with runner_service._EXECUTION_LOCK:
            for key in set(runner_service._EXECUTION_THREADS) - before_threads:
                runner_service._EXECUTION_THREADS.pop(key, None)
            for key in set(runner_service._EXECUTION_PROCESSES) - before_processes:
                runner_service._EXECUTION_PROCESSES.pop(key, None)


def _check_kind(label: str, kind, value, nullable: bool = False) -> None:
    if value is None:
        assert nullable, f"{label}：基线非空却返回 null"
        return
    if kind == "int":
        assert type(value) is int, f"{label}: 期望 int，实际 {type(value)} ({value!r})"
    elif kind == "str":
        assert type(value) is str, f"{label}: 期望 str，实际 {type(value)} ({value!r})"
    elif kind == "bool":
        assert type(value) is bool, f"{label}: 期望 bool，实际 {type(value)} ({value!r})"
    elif kind == "datetime":
        assert isinstance(value, str) and DATETIME_RE.match(value), f"{label}: 非 UTC 无时区 ISO 日期 {value!r}"
        assert datetime.fromisoformat(value).tzinfo is None
    elif kind == "map":
        assert isinstance(value, dict), f"{label}: 期望动态对象，实际 {type(value)}"
    elif isinstance(kind, tuple) and kind[0] == "enum":
        assert value in kind[1], f"{label}: {value!r} 不在 {kind[1]}"
    elif isinstance(kind, tuple) and kind[0] == "array":
        assert isinstance(value, list), f"{label}: 期望数组，实际 {type(value)}"
        for i, item in enumerate(value):
            if kind[1] == "preview_case":
                _assert_fields(item, PREVIEW_CASE_FIELDS, exact=True, label=f"{label}[{i}]")
            else:
                _check_kind(f"{label}[{i}]", kind[1], item)
    else:  # pragma: no cover
        raise AssertionError(f"未知校验类型 {kind}")


def _assert_fields(payload: dict, spec, *, exact: bool = True, order: bool = True, label: str = "") -> dict:
    assert isinstance(payload, dict), f"{label}: 响应不是对象"
    names = [item[0] for item in spec]
    if exact:
        assert set(payload) == set(names), f"{label}: 键集合不一致 {sorted(payload)} vs {sorted(names)}"
        if order:
            assert list(payload) == names, f"{label}: 键顺序不一致 {list(payload)} vs {names}"
    for field, kind, nullable in spec:
        assert field in payload, f"{label}.{field}: 缺少字段"
        _check_kind(f"{label}.{field}", kind, payload[field], nullable)
    return payload


def _assert_summary(payload: dict) -> dict:
    return _assert_fields(payload, SUMMARY_FIELDS, exact=True, label="ExecutionSummary")


def _assert_brief(payload: dict) -> dict:
    return _assert_fields(payload, BRIEF_FIELDS, exact=True, label="ExecutionBrief")


def _assert_result(payload: dict) -> dict:
    return _assert_fields(payload, RESULT_FIELDS, exact=True, label="ExecutionResult")


def _assert_detail(payload: dict) -> dict:
    assert list(payload) == ["execution", "total_results", "results"], payload
    _assert_brief(payload["execution"])
    assert type(payload["total_results"]) is int
    assert isinstance(payload["results"], list)
    for row in payload["results"]:
        _assert_result(row)
    return payload


def _assert_preview(payload: dict) -> dict:
    return _assert_fields(payload, PREVIEW_FIELDS, exact=True, label="ExecutionPreview")


def _assert_sync(payload: dict) -> dict:
    assert set(payload) == set(SYNC_ORDER), f"同步响应键集合漂移: {sorted(payload)}"
    assert list(payload) == SYNC_ORDER, f"同步响应键顺序漂移: {list(payload)}"
    for field, kind, nullable in SYNC_REQUIRED:
        _check_kind(f"ExecutionSyncResponse.{field}", kind, payload[field], nullable)
    assert payload["status"] in SYNC_STATUS_VALUES
    assert type(payload["error_code"]) is str
    return payload


def _assert_sync_zero(payload: dict) -> dict:
    assert list(payload) == SYNC_ZERO_ORDER, f"同步零用例键/顺序漂移: {list(payload)}"
    for field, kind, nullable in SYNC_REQUIRED:
        _check_kind(f"ExecutionSyncResponse.{field}", kind, payload[field], nullable)
    assert "status" not in payload and "error_code" not in payload
    assert payload["total"] == 0 and payload["passed"] == 0 and payload["failed"] == 0
    assert payload["returncode"] == 0 and payload["stdout"] == "no cases matched"
    assert payload["allure_dir"] == ""
    return payload


def _assert_background(payload: dict) -> dict:
    assert list(payload) == BACKGROUND_ORDER, f"后台响应键/顺序漂移: {list(payload)}"
    assert payload["execution_id"] > 0
    assert payload["status"] == "running"
    for field in ("total", "skipped_stale", "skipped_conflict", "timeout_seconds"):
        assert type(payload[field]) is int, (field, payload[field])
    return payload


def _assert_cancel(payload: dict) -> dict:
    assert list(payload) == CANCEL_ORDER, payload
    assert payload["cancelled"] is True and payload["status"] == "cancelled"
    assert type(payload["execution_id"]) is int
    return payload


def _add_project(session_factory, name: str, **overrides) -> Project:
    with session_factory() as db:
        project = Project(name=name, **overrides)
        db.add(project)
        db.commit()
        db.refresh(project)
        return project


def _add_environment(session_factory, name: str, project_id=None, **overrides) -> Environment:
    defaults = {"base_url": "http://127.0.0.1:9999", "timeout": 30.0}
    defaults.update(overrides)
    with session_factory() as db:
        env = Environment(name=name, project_id=project_id, **defaults)
        db.add(env)
        db.commit()
        db.refresh(env)
        return env


def _add_case(session_factory, point_id: int, name: str, *, project_id=None, level="P1", status="approved",
              stale=False, deleted=False, conflict=False, version=1, case_type="api") -> TestCase:
    with session_factory() as db:
        case = TestCase(
            test_point_id=point_id,
            name=name,
            project_id=project_id,
            level=level,
            status=status,
            stale=stale,
            deleted_at=datetime(2026, 1, 1) if deleted else None,
            case_type=case_type,
            version=version,
            request={"method": "GET", "path": "/x"},
            assertions=[{"type": "status_code", "expect": 200}],
            meta={"conflicts": [{"id": "cf-1", "source_type": "upstream_invalid", "source_id": 1, "acked": False, "reason": "r", "at": "x"}]} if conflict else {},
        )
        db.add(case)
        db.commit()
        db.refresh(case)
        return case


def _seed_world(session_factory, *, with_executions=True) -> dict:
    project_a = _add_project(session_factory, "执行契约A")
    project_b = _add_project(session_factory, "执行契约B")
    env_a = _add_environment(session_factory, "执行契约A环境", project_a.id, static_token="synthetic-execution-secret")
    env_b = _add_environment(session_factory, "执行契约B环境", project_b.id, base_url="http://127.0.0.1:9998")
    with session_factory() as db:
        point = TestPoint(title="执行契约测试点", source="rule", review_status="approved", locked=True)
        db.add(point)
        db.commit()
        point_id = point.id
    c1 = _add_case(session_factory, point_id, "A通过P1", project_id=project_a.id, level="P1", version=1)
    c2 = _add_case(session_factory, point_id, "A通过P2", project_id=project_a.id, level="P2", version=2)
    c3 = _add_case(session_factory, point_id, "A失效", project_id=project_a.id, stale=True)
    c4 = _add_case(session_factory, point_id, "A冲突", project_id=project_a.id, conflict=True)
    c5 = _add_case(session_factory, point_id, "A草稿", project_id=project_a.id, status="draft")
    c6 = _add_case(session_factory, point_id, "A删除", project_id=project_a.id, deleted=True)
    c7 = _add_case(session_factory, point_id, "B用例", project_id=project_b.id)
    c8 = _add_case(session_factory, point_id, "无归属", project_id=None)
    ids = {
        "project_a": project_a.id,
        "project_b": project_b.id,
        "env_a": env_a.id,
        "env_b": env_b.id,
        "point": point_id,
        "c1": c1.id,
        "c2": c2.id,
        "c3": c3.id,
        "c4": c4.id,
        "c5": c5.id,
        "c6": c6.id,
        "c7": c7.id,
        "c8": c8.id,
    }
    if with_executions:
        with session_factory() as db:
            ex_done = Execution(
                environment_id=env_a.id,
                project_id=project_a.id,
                name="历史正常",
                status="completed",
                execution_mode="independent",
                total=2,
                passed=1,
                failed=1,
                started_at=datetime(2026, 1, 2, 3, 0, 0),
                finished_at=datetime(2026, 1, 2, 3, 1, 0),
                case_ids=[c1.id, c2.id],
                allure_dir="/tmp/allure-exec-1",
                error_code="",
                return_code=0,
                error_summary="",
                timeout_seconds=600,
                skipped_stale=1,
                skipped_conflict=2,
            )
            ex_hist = Execution(
                environment_id=None,
                project_id=None,
                name="历史空值",
                status="failed",
                execution_mode="sequence",
                total=0,
                passed=0,
                failed=0,
                started_at=None,
                finished_at=None,
                case_ids=[],
                allure_dir="",
                error_code="stalled",
                return_code=None,
                error_summary="任务可能已中断",
                timeout_seconds=None,
                skipped_stale=None,
                skipped_conflict=None,
            )
            db.add_all([ex_done, ex_hist])
            db.flush()
            db.add_all(
                [
                    ExecutionResult(
                        execution_id=ex_done.id,
                        case_id=c1.id,
                        status="passed",
                        level="P1",
                        source="rule",
                        duration_ms=12,
                        error_message="",
                        request_snapshot={"method": "GET", "url": "http://127.0.0.1:9999/x", "headers": {"Authorization": "***"}, "nested": {"a": [1, 2], "ok": True}},
                        response_snapshot={"status_code": 200, "body": {"token": "***", "items": [1, "x"]}},
                    ),
                    ExecutionResult(
                        execution_id=ex_done.id,
                        case_id=c2.id,
                        status="failed",
                        level="P2",
                        source="rule",
                        duration_ms=34,
                        error_message="断言失败",
                        request_snapshot={},
                        response_snapshot={},
                    ),
                ]
            )
            db.commit()
            ids.update({"ex_done": ex_done.id, "ex_hist": ex_hist.id})
    return ids


def _install_fake_popen(monkeypatch, session_factory, *, returncode=0, stderr="", stdout="pytest ok", statuses=None):
    """安装按 execution 行写结果的 FakeProcess；绝不启动真实子进程。"""
    calls = []

    class FakeProcess:
        def __init__(self, execution_id):
            self.execution_id = execution_id
            self.returncode = returncode
            self.pid = 4242
            if returncode in (0, 1):
                with session_factory() as db:
                    execution = db.get(Execution, execution_id)
                    cases = db.query(TestCase).filter(TestCase.id.in_(execution.case_ids or [])).order_by(TestCase.id).all()
                    for index, case in enumerate(cases):
                        status = (statuses or ["passed"] * len(cases))[index]
                        db.add(
                            ExecutionResult(
                                execution_id=execution_id,
                                case_id=case.id,
                                status=status,
                                level=case.level,
                                source=case.source_ref,
                                duration_ms=5 + index,
                                error_message="" if status == "passed" else "模拟失败",
                                request_snapshot={"method": "GET", "url": f"http://127.0.0.1:9999/x/{case.id}", "headers": {"Authorization": "***"}},
                                response_snapshot={"status_code": 200 if status == "passed" else 500, "body": {"token": "***"}},
                            )
                        )
                    db.commit()

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            calls.append((self.execution_id, timeout))
            return stdout, stderr

        def wait(self, timeout=None):
            return self.returncode

    def fake_popen(command, cwd, env, stdout, stderr, text, start_new_session):
        return FakeProcess(int(env["ATP_RUN_EXECUTION_ID"]))

    monkeypatch.setattr(runner_service.subprocess, "Popen", fake_popen)
    return calls


def _install_dummy_thread(monkeypatch):
    captured = {}

    class DummyThread:
        def __init__(self, target, args, daemon=False, kwargs=None):
            captured["target"] = target
            captured["args"] = args

        def start(self):
            captured["started"] = True

        def is_alive(self):
            # 模拟后台线程仍在运行，避免读取详情时被既有僵尸兜底误判为 stalled。
            return True

    monkeypatch.setattr(runner_service.threading, "Thread", DummyThread)
    return captured


# ---------------------------------------------------------------------------
# 1. 列表/详情：字段清单、历史兼容、筛选与分页
# ---------------------------------------------------------------------------


def test_execution_list_and_detail_full_field_manifest(env):
    client, session_factory = env
    ids = _seed_world(session_factory)

    listed = client.get("/api/executions")
    assert listed.status_code == 200
    page = listed.json()
    assert list(page) == ["items", "total", "page", "size"]
    assert page["total"] == 2 and page["page"] == 1 and page["size"] == 20
    assert [item["id"] for item in page["items"]] == [ids["ex_hist"], ids["ex_done"]]
    summary = next(item for item in page["items"] if item["id"] == ids["ex_done"])
    _assert_summary(summary)
    assert summary["name"] == "历史正常"
    assert summary["environment_id"] == ids["env_a"] and summary["environment_name"] == "执行契约A环境"
    assert summary["project_id"] == ids["project_a"] and summary["project_name"] == "执行契约A"
    assert summary["project_status"] == "active"
    assert summary["execution_mode"] == "independent"
    assert summary["started_at"] == "2026-01-02T03:00:00"
    assert summary["finished_at"] == "2026-01-02T03:01:00"
    assert summary["timeout_seconds"] == 600 and summary["skipped_stale"] == 1 and summary["skipped_conflict"] == 2
    hist = next(item for item in page["items"] if item["id"] == ids["ex_hist"])
    _assert_summary(hist)
    assert hist["environment_id"] is None and hist["project_id"] is None
    assert hist["environment_name"] == "" and hist["project_name"] == "" and hist["project_status"] == ""
    assert hist["started_at"] is None and hist["finished_at"] is None
    assert hist["timeout_seconds"] is None and hist["skipped_stale"] is None and hist["skipped_conflict"] is None
    assert hist["execution_mode"] == "sequence"

    detail_resp = client.get(f"/api/executions/{ids['ex_done']}")
    assert detail_resp.status_code == 200
    detail = _assert_detail(detail_resp.json())
    execution = detail["execution"]
    assert execution["id"] == ids["ex_done"]
    assert execution["status"] == "completed" and execution["total"] == 2
    assert execution["case_ids"] == [ids["c1"], ids["c2"]]
    assert execution["execution_mode"] == "independent"
    assert execution["return_code"] == 0 and execution["error_code"] == ""
    assert execution["project_id"] == ids["project_a"] and execution["project_name"] == "执行契约A"
    assert detail["total_results"] == 2
    snap = detail["results"][0]
    _assert_result(snap)
    assert snap["request_snapshot"]["headers"]["Authorization"] == "***"
    assert snap["request_snapshot"]["nested"] == {"a": [1, 2], "ok": True}
    assert snap["response_snapshot"]["body"]["token"] == "***"
    assert detail["results"][1]["status"] == "failed" and detail["results"][1]["error_message"] == "断言失败"

    hist_detail = client.get(f"/api/executions/{ids['ex_hist']}")
    assert hist_detail.status_code == 200
    hist_body = _assert_detail(hist_detail.json())
    assert hist_body["execution"]["case_ids"] == []
    assert hist_body["execution"]["return_code"] is None
    assert hist_body["execution"]["timeout_seconds"] is None
    assert hist_body["execution"]["project_id"] is None and hist_body["execution"]["project_name"] == ""
    assert hist_body["total_results"] == 0 and hist_body["results"] == []


def test_execution_list_filters_pagination_and_archived_project(env):
    client, session_factory = env
    ids = _seed_world(session_factory)
    # B 项目归档 + B 执行记录：列表保留历史项目名并标注 archived。
    with session_factory() as db:
        db.get(Project, ids["project_b"]).status = "archived"
        ex_b = Execution(
            environment_id=ids["env_b"], project_id=ids["project_b"], name="归档项目执行",
            status="failed", execution_mode="sequence", total=1, passed=0, failed=1,
            started_at=datetime(2026, 1, 3, 0, 0, 0), finished_at=datetime(2026, 1, 3, 0, 0, 5),
            case_ids=[ids["c7"]], error_code="subprocess_failed", error_summary="B 项目失败摘要",
        )
        db.add(ex_b)
        db.commit()
        ex_b_id = ex_b.id

    page1 = client.get("/api/executions", params={"page": 1, "size": 2}).json()
    assert page1["total"] == 3 and page1["page"] == 1 and page1["size"] == 2
    assert [row["id"] for row in page1["items"]] == [ex_b_id, ids["ex_hist"]]
    page2 = client.get("/api/executions", params={"page": 2, "size": 2}).json()
    assert [row["id"] for row in page2["items"]] == [ids["ex_done"]]

    by_project = client.get("/api/executions", params={"project_id": ids["project_a"]}).json()
    assert [row["id"] for row in by_project["items"]] == [ids["ex_done"]]
    unassigned = client.get("/api/executions", params={"project_id": -1}).json()
    assert [row["id"] for row in unassigned["items"]] == [ids["ex_hist"]]
    archived_rows = client.get("/api/executions", params={"project_id": ids["project_b"]}).json()
    assert len(archived_rows["items"]) == 1
    archived = _assert_summary(archived_rows["items"][0])
    assert archived["project_status"] == "archived" and archived["project_name"] == "执行契约B"
    all_rows = client.get("/api/executions", params={"project_id": 0}).json()
    assert all_rows["total"] == 3

    by_keyword = client.get("/api/executions", params={"keyword": "历史正常"}).json()
    assert [row["id"] for row in by_keyword["items"]] == [ids["ex_done"]]
    by_error = client.get("/api/executions", params={"keyword": "B 项目失败摘要"}).json()
    assert [row["id"] for row in by_error["items"]] == [ex_b_id]

    clamped = client.get("/api/executions", params={"page": 0, "size": 0}).json()
    assert clamped["page"] == 1 and clamped["size"] == 1 and len(clamped["items"]) == 1
    empty = client.get("/api/executions", params={"project_id": 999999}).json()
    assert empty == {"items": [], "total": 0, "page": 1, "size": 20}


# ---------------------------------------------------------------------------
# 2. 预演：模式、精确选例、只读、错误与摘要
# ---------------------------------------------------------------------------


def test_execution_preview_modes_order_and_read_only(env):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)

    filtered = client.post("/api/executions/preview", json={"environment_id": ids["env_a"]})
    assert filtered.status_code == 200
    body = _assert_preview(filtered.json())
    assert body["execution_mode"] == "independent" and body["selection_mode"] == "filtered"
    assert body["project_id"] == ids["project_a"]
    assert body["project_name"] == "执行契约A" and body["environment_name"] == "执行契约A环境"
    assert body["base_url"] == "http://127.0.0.1:9999"
    assert body["total"] == 2 and body["case_ids"] == [ids["c1"], ids["c2"]]
    assert [case["id"] for case in body["cases"]] == [ids["c1"], ids["c2"]]
    assert body["skipped_stale"] == 1 and body["skipped_conflict"] == 1
    assert len(body["selection_digest"]) == 64
    assert "synthetic-execution-secret" not in filtered.text and "static_token" not in filtered.text

    explicit = client.post("/api/executions/preview", json={"environment_id": ids["env_a"], "case_ids": [ids["c2"], ids["c1"]]}).json()
    _assert_preview(explicit)
    assert explicit["selection_mode"] == "explicit" and explicit["case_ids"] == [ids["c1"], ids["c2"]]
    assert explicit["skipped_stale"] == 0 and explicit["skipped_conflict"] == 0

    sequence = client.post(
        "/api/executions/preview",
        json={"environment_id": ids["env_a"], "case_ids": [ids["c2"], ids["c1"]], "execution_mode": "sequence"},
    ).json()
    _assert_preview(sequence)
    assert sequence["execution_mode"] == "sequence" and sequence["selection_mode"] == "explicit"
    assert sequence["case_ids"] == [ids["c2"], ids["c1"]]
    assert [case["id"] for case in sequence["cases"]] == [ids["c2"], ids["c1"]]
    assert sequence["selection_digest"] != explicit["selection_digest"]

    no_env = client.post("/api/executions/preview", json={}).json()
    _assert_preview(no_env)
    assert no_env["project_id"] is None and no_env["project_name"] == "未归属"
    assert no_env["environment_name"] == "未选择环境" and no_env["base_url"] == ""
    assert no_env["case_ids"] == [ids["c8"]] and no_env["total"] == 1

    # 预演只读：不创建执行记录、不改用例版本/状态。
    with session_factory() as db:
        assert db.query(Execution).count() == 0
        assert db.get(TestCase, ids["c1"]).version == 1
        assert db.get(TestCase, ids["c2"]).version == 2


def test_execution_preview_nullable_version_history(env):
    """历史 TestCase.version 列可空：预演可返回 null，不因 response_model 500。"""
    client, session_factory = env
    project = _add_project(session_factory, "空版本项目")
    env_row = _add_environment(session_factory, "空版本环境", project.id)
    with session_factory() as db:
        point = TestPoint(title="空版本点")
        db.add(point)
        db.commit()
        point_id = point.id
    case = _add_case(session_factory, point_id, "历史空版本用例", project_id=project.id, version=None)
    # SQLAlchemy 列默认值会把插入时的 None 填成 1；用 SQL 显式模拟迁移前遗留 NULL。
    with session_factory() as db:
        db.execute(text("UPDATE test_case SET version = NULL WHERE id = :id"), {"id": case.id})
        db.commit()
    response = client.post("/api/executions/preview", json={"environment_id": env_row.id})
    assert response.status_code == 200, response.text
    body = _assert_preview(response.json())
    assert body["case_ids"] == [case.id]
    assert body["cases"] == [{"id": case.id, "version": None, "name": "历史空版本用例", "level": "P1"}]


def test_execution_request_validation_422_body(env):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    for endpoint in ("/api/executions/preview", "/api/executions"):
        bad = client.post(endpoint, json={"environment_id": ids["env_a"], "case_ids": [0]})
        assert bad.status_code == 422, bad.text
        assert isinstance(bad.json().get("detail"), list)
        bad2 = client.post(endpoint, json={"environment_id": {"bad": 1}})
        assert bad2.status_code == 422
    with session_factory() as db:
        assert db.query(Execution).count() == 0


def test_execution_preview_contract_errors_and_selection_guards(env):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)

    unauthorized = client.post("/api/executions/preview", json={"environment_id": ids["env_a"], "statuses": ["draft"]})
    assert unauthorized.status_code == 400 and unauthorized.json() == {"detail": "接口执行仅支持已通过（approved）用例，请先完成审核"}

    cross = client.post("/api/executions/preview", json={"environment_id": ids["env_a"], "case_ids": [ids["c1"], ids["c7"]]})
    assert cross.status_code == 400
    detail = cross.json()["detail"]
    assert detail["message"] == "选定用例不可执行，整批未启动，请修改选择后重新预演"
    assert any("与执行环境不属于同一项目" in item for item in detail["errors"])

    # 未审核 / 已删除 / 已失效 / 未解决冲突：整批阻断并逐条说明。
    invalid = client.post(
        "/api/executions/preview",
        json={"environment_id": ids["env_a"], "case_ids": [ids["c1"], ids["c5"], ids["c6"], ids["c3"], ids["c4"]]},
    )
    assert invalid.status_code == 400
    errors = invalid.json()["detail"]["errors"]
    joined = " | ".join(errors)
    for phrase in ("尚未审核通过", "不存在或已删除", "已失效", "存在未解决冲突"):
        assert phrase in joined, (phrase, errors)

    mixed = client.post(
        "/api/executions/preview",
        json={"environment_id": ids["env_a"], "case_ids": [ids["c1"]], "levels": ["P1"]},
    )
    assert mixed.status_code == 400 and "精确选例不能同时使用优先级筛选" in mixed.json()["detail"]

    seq_no_env = client.post("/api/executions/preview", json={"case_ids": [ids["c1"]], "execution_mode": "sequence"})
    assert seq_no_env.status_code == 400 and seq_no_env.json() == {"detail": "顺序业务链需明确选择步骤及执行环境"}

    # 无环境时精确选例：未归属用例可执行，A 项目用例跨项目阻断（项目 None 的归属语义）。
    unassigned_exact = client.post("/api/executions/preview", json={"case_ids": [ids["c8"]]})
    assert unassigned_exact.status_code == 200
    assert unassigned_exact.json()["case_ids"] == [ids["c8"]]
    cross_unassigned = client.post("/api/executions/preview", json={"case_ids": [ids["c1"]]})
    assert cross_unassigned.status_code == 400 and "与执行环境不属于同一项目" in " ".join(cross_unassigned.json()["detail"]["errors"])

    with session_factory() as db:
        assert db.query(Execution).count() == 0


def test_execution_preview_digest_rejects_changed_scope(env):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    preview = client.post("/api/executions/preview", json={"environment_id": ids["env_a"]}).json()
    with session_factory() as db:
        db.get(TestCase, ids["c1"]).version = 9
        db.commit()
    changed = client.post(
        "/api/executions",
        json={"environment_id": ids["env_a"], "expected_selection_digest": preview["selection_digest"], "wait": False},
    )
    assert changed.status_code == 409
    assert changed.json() == {"detail": "执行范围已变化，请重新预览并确认后再执行"}
    with session_factory() as db:
        assert db.query(Execution).count() == 0

    # 环境字段变化同样使旧摘要失效（且错误不泄露环境 secret）。
    preview2 = client.post("/api/executions/preview", json={"environment_id": ids["env_a"]}).json()
    with session_factory() as db:
        db.get(Environment, ids["env_a"]).static_token = "synthetic-replaced-secret"
        db.commit()
    changed_env = client.post(
        "/api/executions",
        json={"environment_id": ids["env_a"], "expected_selection_digest": preview2["selection_digest"], "wait": False},
    )
    assert changed_env.status_code == 409
    assert "synthetic-replaced-secret" not in changed_env.text and "synthetic-execution-secret" not in changed_env.text
    with session_factory() as db:
        assert db.query(Execution).count() == 0


# ---------------------------------------------------------------------------
# 3. 创建：同步 / 零用例 / 后台 / 失败与脱敏 / 错误形状 / 并发
# ---------------------------------------------------------------------------


def test_execution_sync_success_and_detail_contract(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    calls = _install_fake_popen(monkeypatch, session_factory)

    response = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"]})
    assert response.status_code == 200
    body = _assert_sync(response.json())
    assert body["status"] == "completed" and body["total"] == 2 and body["passed"] == 2 and body["failed"] == 0
    assert body["error_code"] == "" and body["returncode"] == 0 and body["stdout"] == "status=completed"
    assert body["skipped_stale"] == 1 and body["skipped_conflict"] == 1
    assert body["timeout_seconds"] == 600
    assert len(calls) == 1 and calls[0][1] == 600

    detail = _assert_detail(client.get(f"/api/executions/{body['execution_id']}").json())
    assert detail["execution"]["status"] == "completed" and detail["execution"]["execution_mode"] == "independent"
    assert detail["execution"]["case_ids"] == [ids["c1"], ids["c2"]]
    assert detail["total_results"] == 2 and {row["status"] for row in detail["results"]} == {"passed"}


def test_execution_sync_zero_case_structure(env):
    client, session_factory = env
    # 空库：没有 approved 用例，同步创建返回零用例结构（无 status/error_code）。
    zero = client.post("/api/executions", json={"environment_id": None, "statuses": ["approved"]})
    assert zero.status_code == 200
    zero_body = _assert_sync_zero(zero.json())
    assert zero_body["execution_id"] > 0
    detail = _assert_detail(client.get(f"/api/executions/{zero_body['execution_id']}").json())
    assert detail["execution"]["status"] == "completed" and detail["execution"]["total"] == 0
    assert detail["execution"]["case_ids"] == [] and detail["results"] == []

    # 有环境但只有草稿用例：同样是零用例同步结构。
    project = _add_project(session_factory, "零用例项目")
    env_row = _add_environment(session_factory, "零用例环境", project.id)
    with session_factory() as db:
        point = TestPoint(title="零用例点")
        db.add(point)
        db.commit()
        point_id = point.id
    _add_case(session_factory, point_id, "草稿", project_id=project.id, status="draft")
    zero_env = client.post("/api/executions", json={"environment_id": env_row.id, "statuses": ["approved"]})
    assert zero_env.status_code == 200
    assert _assert_sync_zero(zero_env.json())["skipped_stale"] == 0


def test_execution_sync_partial_skip_structure(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    _install_fake_popen(monkeypatch, session_factory)
    partial = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"]})
    assert partial.status_code == 200
    partial_body = _assert_sync(partial.json())
    assert partial_body["status"] == "completed"
    assert partial_body["total"] == 2 and partial_body["passed"] == 2 and partial_body["failed"] == 0
    assert partial_body["skipped_stale"] == 1 and partial_body["skipped_conflict"] == 1


def test_execution_background_create_contract(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    captured = _install_dummy_thread(monkeypatch)

    response = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"], "wait": False})
    assert response.status_code == 200
    body = _assert_background(response.json())
    assert body["total"] == 2 and body["skipped_stale"] == 1 and body["skipped_conflict"] == 1
    assert body["timeout_seconds"] == 600
    assert captured["started"] is True and captured["target"] is runner_service.run_execution_background
    assert captured["args"] == (body["execution_id"], None, 30.0)

    with session_factory() as db:
        execution = db.get(Execution, body["execution_id"])
        assert execution is not None and execution.status == "running"
        assert execution.execution_mode == "independent"
        assert execution.case_ids == [ids["c1"], ids["c2"]]
        assert execution.project_id == ids["project_a"]

    detail = _assert_detail(client.get(f"/api/executions/{body['execution_id']}").json())
    # DummyThread.is_alive() 模拟线程仍在运行：既有僵尸兜底不应误判，详情保持 running。
    assert detail["execution"]["status"] == "running" and detail["execution"]["error_code"] == ""
    assert detail["execution"]["case_ids"] == [ids["c1"], ids["c2"]]


def test_execution_background_zero_case_contract(env, monkeypatch):
    client, session_factory = env
    captured = _install_dummy_thread(monkeypatch)
    response = client.post("/api/executions", json={"environment_id": None, "statuses": ["approved"], "wait": False})
    assert response.status_code == 200
    body = _assert_background(response.json())
    assert body["total"] == 0 and body["skipped_stale"] == 0 and body["skipped_conflict"] == 0
    assert captured["started"] is True and captured["args"] == (body["execution_id"], None, None)
    with session_factory() as db:
        row = db.get(Execution, body["execution_id"])
        assert row is not None and row.status == "running" and row.total == 0


def test_execution_sync_failure_redacts_output_and_preserves_error_fields(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)
    _install_fake_popen(
        monkeypatch,
        session_factory,
        returncode=2,
        stdout="pytest stdout",
        stderr="Authorization: Bearer top-secret-token\nboom",
    )
    response = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"]})
    assert response.status_code == 200
    body = _assert_sync(response.json())
    assert body["status"] == "failed" and body["error_code"] == "subprocess_failed"
    assert body["returncode"] == 2 and body["stdout"] == "status=failed"
    assert "top-secret-token" not in response.text

    detail_resp = client.get(f"/api/executions/{body['execution_id']}")
    detail = _assert_detail(detail_resp.json())
    assert detail["execution"]["error_code"] == "subprocess_failed"
    assert detail["execution"]["return_code"] == 2
    summary = detail["execution"]["error_summary"]
    assert summary and "top-secret-token" not in summary
    assert "***" in summary or "Authorization" in summary
    assert "top-secret-token" not in detail_resp.text


def test_execution_sync_timeout_contract(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)

    class TimeoutProcess:
        def __init__(self):
            self.returncode = None
            self.pid = 4243

        def poll(self):
            return self.returncode

        def communicate(self, timeout=None):
            raise runner_service.subprocess.TimeoutExpired(["pytest"], timeout)

        def wait(self, timeout=None):
            return -9

    monkeypatch.setattr(runner_service.subprocess, "Popen", lambda *a, **k: TimeoutProcess())
    monkeypatch.setattr(runner_service.os, "killpg", lambda *a, **k: None)
    response = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"]})
    assert response.status_code == 200
    body = _assert_sync(response.json())
    assert body["status"] == "failed" and body["error_code"] == "timeout"
    detail = _assert_detail(client.get(f"/api/executions/{body['execution_id']}").json())
    assert "执行超时" in detail["execution"]["error_summary"]


def test_execution_create_error_shapes_and_concurrency_gate(env, monkeypatch):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=False)

    missing = client.post("/api/executions", json={"environment_id": 999999, "statuses": ["approved"]})
    assert missing.status_code == 400 and missing.json() == {"detail": "执行环境不存在或已删除，请重新选择环境"}

    explicit_bad = client.post(
        "/api/executions",
        json={"environment_id": ids["env_a"], "case_ids": [ids["c3"], ids["c7"]], "statuses": ["approved"]},
    )
    assert explicit_bad.status_code == 400
    assert set(explicit_bad.json()["detail"]) == {"message", "errors"}
    assert any("已失效" in item for item in explicit_bad.json()["detail"]["errors"])
    with session_factory() as db:
        assert db.query(Execution).count() == 0

    # 并发闸：seed running + 活跃线程；创建 429 且不新增执行行。
    with session_factory() as db:
        running = Execution(
            environment_id=ids["env_a"], project_id=ids["project_a"], name="占位运行", status="running",
            total=1, case_ids=[], started_at=datetime.utcnow(),
        )
        db.add(running)
        db.commit()
        running_id = running.id
    stop = threading.Event()
    holder = threading.Thread(target=lambda: stop.wait(30), daemon=True)
    holder.start()
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_THREADS[running_id] = holder
    try:
        limited = client.post("/api/executions", json={"environment_id": ids["env_a"], "statuses": ["approved"], "wait": False})
        assert limited.status_code == 429
        assert limited.json() == {"detail": "执行并发已达上限（1），请等待当前执行结束后再发起"}
        with session_factory() as db:
            assert db.query(Execution).count() == 1
    finally:
        stop.set()
        holder.join(timeout=5)
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_THREADS.pop(running_id, None)


# ---------------------------------------------------------------------------
# 4. 取消、重复取消与终态保护
# ---------------------------------------------------------------------------


def test_execution_cancel_contract_repeat_and_terminal_protection(env):
    client, session_factory = env
    ids = _seed_world(session_factory, with_executions=True)
    with session_factory() as db:
        running = Execution(
            environment_id=ids["env_a"], project_id=ids["project_a"], name="运行中", status="running",
            execution_mode="sequence", total=1, case_ids=[ids["c1"]], started_at=datetime.utcnow(),
        )
        db.add(running)
        db.commit()
        running_id = running.id
    stop = threading.Event()
    holder = threading.Thread(target=lambda: stop.wait(30), daemon=True)
    holder.start()
    with runner_service._EXECUTION_LOCK:
        runner_service._EXECUTION_THREADS[running_id] = holder
    try:
        cancelled = client.post(f"/api/executions/{running_id}/cancel")
        assert cancelled.status_code == 200
        _assert_cancel(cancelled.json())
        repeat = client.post(f"/api/executions/{running_id}/cancel")
        assert repeat.status_code == 409 and repeat.json() == {"detail": "执行已结束（cancelled），无需取消"}
        missing = client.post("/api/executions/999999/cancel")
        assert missing.status_code == 409 and missing.json() == {"detail": "execution not found"}
        terminal = client.post(f"/api/executions/{ids['ex_done']}/cancel")
        assert terminal.status_code == 409 and terminal.json() == {"detail": "执行已结束（completed），无需取消"}
        assert client.post("/api/executions/not-an-int/cancel").status_code == 422
        detail = _assert_detail(client.get(f"/api/executions/{running_id}").json())
        assert detail["execution"]["status"] == "cancelled"
        assert detail["execution"]["error_code"] == "cancelled" and detail["execution"]["error_summary"] == "用户取消执行"
    finally:
        stop.set()
        holder.join(timeout=5)
        with runner_service._EXECUTION_LOCK:
            runner_service._EXECUTION_THREADS.pop(running_id, None)


# ---------------------------------------------------------------------------
# 5. 详情分页/筛选/错误
# ---------------------------------------------------------------------------


def test_execution_detail_result_pagination_filters_and_errors(env):
    client, session_factory = env
    ids = _seed_world(session_factory)
    with session_factory() as db:
        db.add(
            ExecutionResult(
                execution_id=ids["ex_done"], case_id=None, status="skipped", level="P3", source="rule",
                duration_ms=0, error_message="跳过", request_snapshot={}, response_snapshot={},
            )
        )
        db.commit()

    page1 = _assert_detail(client.get(f"/api/executions/{ids['ex_done']}", params={"page": 1, "size": 2}).json())
    assert page1["total_results"] == 3 and len(page1["results"]) == 2
    page2 = _assert_detail(client.get(f"/api/executions/{ids['ex_done']}", params={"page": 2, "size": 2}).json())
    assert page2["total_results"] == 3 and len(page2["results"]) == 1
    assert page2["results"][0]["case_id"] is None and page2["results"][0]["status"] == "skipped"
    filtered = _assert_detail(client.get(f"/api/executions/{ids['ex_done']}", params={"status": "failed"}).json())
    assert filtered["total_results"] == 1 and filtered["results"][0]["status"] == "failed"
    one = _assert_detail(client.get(f"/api/executions/{ids['ex_done']}", params={"size": 1}).json())
    assert one["total_results"] == 3 and len(one["results"]) == 1

    bad_status = client.get(f"/api/executions/{ids['ex_done']}", params={"status": "bogus"})
    assert bad_status.status_code == 400 and bad_status.json() == {"detail": "status 仅支持 passed/failed/error/skipped"}
    missing = client.get("/api/executions/999999")
    assert missing.status_code == 404 and missing.json() == {"detail": "execution not found"}
    assert client.get("/api/executions/not-an-int").status_code == 422
    assert client.get(f"/api/executions/{ids['ex_done']}", params={"page": "x"}).status_code == 422


# ---------------------------------------------------------------------------
# 6. 模型与 OpenAPI
# ---------------------------------------------------------------------------


def test_execution_response_models_drift_guards_and_extras():
    from app.schemas.executions import (
        ExecutionBackgroundResponse,
        ExecutionBrief,
        ExecutionCancelResponse,
        ExecutionCreateResponse,
        ExecutionDetail,
        ExecutionPage,
        ExecutionPolicyError,
        ExecutionPolicyErrorDetail,
        ExecutionPreview,
        ExecutionPreviewCase,
        ExecutionResult,
        ExecutionSimpleError,
        ExecutionSummary,
        ExecutionSyncResponse,
    )

    assert set(ExecutionSummary.model_fields) == {name for name, _, _ in SUMMARY_FIELDS} | {"outcome_warning"}
    assert {name for name, field in ExecutionSummary.model_fields.items() if field.is_required()} == {name for name, _, _ in SUMMARY_FIELDS}
    assert set(ExecutionBrief.model_fields) == {name for name, _, _ in BRIEF_FIELDS} | {"candidate", "outcome_warning"}
    assert {name for name, field in ExecutionBrief.model_fields.items() if field.is_required()} == {name for name, _, _ in BRIEF_FIELDS}
    assert set(ExecutionResult.model_fields) == {name for name, _, _ in RESULT_FIELDS} | {"result_id"}
    assert {name for name, field in ExecutionResult.model_fields.items() if field.is_required()} == {name for name, _, _ in RESULT_FIELDS}
    assert set(ExecutionDetail.model_fields) == {"execution", "total_results", "results","first_failure"}
    assert not ExecutionDetail.model_fields["first_failure"].is_required()
    assert set(ExecutionPage.model_fields) == {"items", "total", "page", "size"}
    assert set(ExecutionPreviewCase.model_fields) == {name for name, _, _ in PREVIEW_CASE_FIELDS} | {"outcome_warning", "assertion_error"}
    assert not ExecutionPreviewCase.model_fields["assertion_error"].is_required()
    assert {k for k, f in ExecutionPreviewCase.model_fields.items() if f.is_required()} == {name for name, _, _ in PREVIEW_CASE_FIELDS}
    for schema in (ExecutionSummary, ExecutionBrief, ExecutionPreviewCase):
        assert not schema.model_fields["outcome_warning"].is_required()
    optional = {"candidate_plan_id", "environment_id", "allow_writes", "write_positions"}
    assert set(ExecutionPreview.model_fields) == {name for name, _, _ in PREVIEW_FIELDS} | optional
    assert all(not ExecutionPreview.model_fields[name].is_required() for name in optional)
    assert set(ExecutionSyncResponse.model_fields) == set(SYNC_ORDER)
    assert set(ExecutionBackgroundResponse.model_fields) == set(BACKGROUND_ORDER)
    assert set(ExecutionCancelResponse.model_fields) == set(CANCEL_ORDER)
    assert set(ExecutionPolicyErrorDetail.model_fields) == {"message", "errors"}
    assert set(ExecutionPolicyError.model_fields) == {"detail"}
    assert set(ExecutionSimpleError.model_fields) == {"detail"}

    summary_payload = {
        "id": 1, "name": "n", "environment_id": None, "environment_name": "", "project_id": None,
        "project_name": "", "project_status": "", "status": "completed", "total": 0, "passed": 0,
        "failed": 0, "started_at": None, "finished_at": None, "allure_dir": "", "execution_mode": "independent",
        "error_code": "", "error_summary": "", "timeout_seconds": None, "skipped_stale": None, "skipped_conflict": None,
    }
    parsed = ExecutionSummary.model_validate({**summary_payload, "future_metric": 7})
    assert parsed.model_dump()["future_metric"] == 7
    with pytest.raises(ValidationError):
        ExecutionSummary.model_validate({k: v for k, v in summary_payload.items() if k != "started_at"})
    with pytest.raises(ValidationError):
        ExecutionSummary.model_validate({**summary_payload, "execution_mode": "batch"})
    with pytest.raises(ValidationError):
        ExecutionSummary.model_validate({**summary_payload, "total": "2"})
    with pytest.raises(ValidationError):
        ExecutionSummary.model_validate({**summary_payload, "error_code": None})
    assert ExecutionSummary.model_json_schema()["additionalProperties"] is True

    sync = {
        "execution_id": 1, "status": "completed", "total": 1, "passed": 1, "failed": 0, "allure_dir": "/tmp",
        "error_code": "", "returncode": 0, "stdout": "status=completed", "skipped_stale": 0, "skipped_conflict": 0,
        "timeout_seconds": 600,
    }
    parsed_sync = ExecutionSyncResponse.model_validate(sync)
    assert set(parsed_sync.model_dump()) == set(SYNC_ORDER)
    zero = {k: v for k, v in sync.items() if k not in {"status", "error_code"}}
    parsed_zero = ExecutionSyncResponse.model_validate(zero)
    assert parsed_zero.model_fields_set == set(SYNC_ZERO_ORDER)
    assert "status" not in parsed_zero.model_dump(exclude_unset=True) and "error_code" not in parsed_zero.model_dump(exclude_unset=True)
    with pytest.raises(ValidationError):
        ExecutionSyncResponse.model_validate({**sync, "status": "running"})
    with pytest.raises(ValidationError):
        ExecutionSyncResponse.model_validate({k: v for k, v in sync.items() if k != "passed"})
    assert ExecutionSyncResponse.model_json_schema()["required"] == [name for name, _, _ in SYNC_REQUIRED]

    bg = {"execution_id": 2, "status": "running", "total": 0, "skipped_stale": 0, "skipped_conflict": 0, "timeout_seconds": 600}
    assert ExecutionBackgroundResponse.model_validate(bg).status == "running"
    with pytest.raises(ValidationError):
        ExecutionBackgroundResponse.model_validate({**bg, "status": "completed"})
    assert ExecutionCreateResponse.__args__ == (ExecutionSyncResponse, ExecutionBackgroundResponse)  # type: ignore[attr-defined]

    cancel = ExecutionCancelResponse.model_validate({"cancelled": True, "execution_id": 1, "status": "cancelled"})
    assert cancel.cancelled is True
    with pytest.raises(ValidationError):
        ExecutionCancelResponse.model_validate({"cancelled": False, "execution_id": 1, "status": "cancelled"})
    with pytest.raises(ValidationError):
        ExecutionCancelResponse.model_validate({"cancelled": True, "execution_id": 1, "status": "failed"})
    assert ExecutionPolicyError.model_validate({"detail": "x"}).detail == "x"
    assert ExecutionPolicyError.model_validate({"detail": {"message": "m", "errors": ["e"]}}).detail.message == "m"  # type: ignore[union-attr]
    assert ExecutionSimpleError.model_validate({"detail": "execution not found"}).detail == "execution not found"


@pytest.mark.parametrize("present", [False, True])
def test_route_contract_uses_index_at_startup_even_during_rebuild(tmp_path, monkeypatch, present):
    from runpy import run_path

    # Load a separate app without replacing the API instance used by other tests.
    monkeypatch.setenv("ATP_BROWSER_TEST_DIST", str(tmp_path))
    index = tmp_path / "index.html"
    if present:
        index.write_text("first", encoding="utf-8")
    module = run_path(str(REPO_ROOT / "backend" / "app" / "main.py"))
    if present:
        index.rename(tmp_path / "previous.html")
    else:
        index.write_text("later", encoding="utf-8")
    assert index.exists() != present
    assert module["SPA_AT_STARTUP"] is present
    paths = module["app"].openapi()["paths"]
    spa = {"/", "/{full_path}"} if present else set()
    assert {p for p in paths if not p.startswith("/api/") and p != "/health"} == spa
    assert all(set(paths[p]) == {"get"} for p in spa)
    assert {p for p in paths if p.startswith("/api/")} == {p for p in app.openapi()["paths"] if p.startswith("/api/")}


def test_execution_openapi_exposes_contracts():
    spec = app.openapi()
    schemas = spec["components"]["schemas"]
    for name in (
        "ExecutionSummary", "ExecutionPage", "ExecutionBrief", "ExecutionResult", "ExecutionDetail",
        "ExecutionPreviewCase", "ExecutionPreview", "ExecutionSyncResponse", "ExecutionBackgroundResponse",
        "ExecutionCancelResponse", "ExecutionSimpleError", "ExecutionPolicyError", "ExecutionPolicyErrorDetail",
    ):
        assert name in schemas, f"OpenAPI 缺少 schema {name}"
    assert set(schemas["ExecutionSummary"]["required"]) == {name for name, _, _ in SUMMARY_FIELDS}
    assert schemas["ExecutionSummary"]["additionalProperties"] is True
    assert set(schemas["ExecutionBrief"]["required"]) == {name for name, _, _ in BRIEF_FIELDS}
    assert set(schemas["ExecutionPreview"]["required"]) == {name for name, _, _ in PREVIEW_FIELDS}
    assert schemas["ExecutionDetail"]["properties"]["execution"] == {"$ref": "#/components/schemas/ExecutionBrief"}
    assert schemas["ExecutionDetail"]["properties"]["results"]["items"] == {"$ref": "#/components/schemas/ExecutionResult"}
    assert set(schemas["ExecutionSyncResponse"]["required"]) == {name for name, _, _ in SYNC_REQUIRED}
    assert schemas["ExecutionSyncResponse"]["properties"]["status"]["enum"] == list(SYNC_STATUS_VALUES)
    assert schemas["ExecutionSyncResponse"]["properties"]["status"].get("default") == "completed"
    assert schemas["ExecutionSyncResponse"]["properties"]["error_code"].get("default") == ""
    assert set(schemas["ExecutionBackgroundResponse"]["required"]) == set(BACKGROUND_ORDER)
    assert schemas["ExecutionBackgroundResponse"]["properties"]["status"]["const"] == "running"
    assert schemas["ExecutionCancelResponse"]["properties"]["cancelled"]["const"] is True
    assert schemas["ExecutionCancelResponse"]["properties"]["status"]["const"] == "cancelled"
    assert schemas["ExecutionPolicyErrorDetail"]["properties"]["errors"]["items"] == {"type": "string"}
    assert schemas["ExecutionPolicyError"]["properties"]["detail"].get("anyOf")

    def ok_schema(path: str, method: str):
        return spec["paths"][path][method]["responses"]["200"]["content"]["application/json"]["schema"]

    def ref_of(path: str, method: str, code: str):
        return spec["paths"][path][method]["responses"][code]["content"]["application/json"]["schema"].get("$ref")

    assert ok_schema("/api/executions", "get") == {"$ref": "#/components/schemas/ExecutionPage"}
    assert ok_schema("/api/executions/preview", "post") == {"$ref": "#/components/schemas/ExecutionPreview"}
    assert ok_schema("/api/executions/{execution_id}", "get") == {"$ref": "#/components/schemas/ExecutionDetail"}
    assert ok_schema("/api/executions/{execution_id}/cancel", "post") == {"$ref": "#/components/schemas/ExecutionCancelResponse"}
    create_ok = ok_schema("/api/executions", "post")
    branches = create_ok.get("anyOf") or create_ok.get("oneOf")
    assert {b.get("$ref") for b in branches} == {
        "#/components/schemas/ExecutionSyncResponse",
        "#/components/schemas/ExecutionBackgroundResponse",
    }
    assert ref_of("/api/executions/preview", "post", "409") == "#/components/schemas/ExecutionSimpleError"
    assert ref_of("/api/executions/preview", "post", "400") == "#/components/schemas/ExecutionPolicyError"
    assert ref_of("/api/executions", "post", "400") == "#/components/schemas/ExecutionPolicyError"
    assert ref_of("/api/executions", "post", "409") == "#/components/schemas/ExecutionSimpleError"
    assert ref_of("/api/executions", "post", "429") == "#/components/schemas/ExecutionSimpleError"
    assert ref_of("/api/executions/{execution_id}", "get", "400") == "#/components/schemas/ExecutionSimpleError"
    assert ref_of("/api/executions/{execution_id}", "get", "404") == "#/components/schemas/ExecutionSimpleError"
    assert ref_of("/api/executions/{execution_id}/cancel", "post", "409") == "#/components/schemas/ExecutionSimpleError"
    for path, method in [
        ("/api/executions", "get"), ("/api/executions", "post"), ("/api/executions/preview", "post"),
        ("/api/executions/{execution_id}", "get"), ("/api/executions/{execution_id}/cancel", "post"),
    ]:
        assert "422" in spec["paths"][path][method]["responses"], (path, method)
    # 构建可能恰在测试期间完成。按应用注册路由时的文件状态核对。
    from app.main import SPA_AT_STARTUP
    spa = {"/", "/{full_path}"} if SPA_AT_STARTUP else set()
    paths = spec["paths"]
    assert {p for p in paths if not p.startswith("/api/") and p != "/health"} == spa
    assert all(set(paths[p]) == {"get"} for p in spa)
    backend = {p: v for p, v in paths.items() if p not in spa}
    # 登记 104 逐一核对准备单入口和请求模型。下方旧路径、方法及模型断言原样保留。
    for suffix, operations in {
        "/preview": {"post": "PreparationPreview"},
        "/document-preview": {"post": "DocumentRequest"},
        "/modules": {"post": "ModuleRequest"},
        "/sources": {"get": None},
        "": {"post": "PreparationCreate"},
        "/{rid}": {"get": None, "put": "PreparationEdit"},
        # 112 从原准备单预演再采纳，不能把任一路径、方法或请求模型默默丢掉。
        "/{rid}/impact": {"get": None, "post": "ImpactApply"},
    }.items():
        entry = backend.pop("/api/requirements/preparation" + suffix)
        assert set(entry) == set(operations)
        for method, body in operations.items():
            assert set(entry[method]["responses"]) == {"200", "422"}
            if body:
                assert entry[method]["requestBody"]["content"]["application/json"]["schema"]["$ref"] == f"#/components/schemas/{body}"
    assert set(schemas["DocumentRequest"]["required"]) == {"project_id", "document_id", "version"}
    assert set(schemas["ModuleRequest"]["required"]) == {"project_id", "text", "modules"}
    assert set(schemas["ModuleRequest"]["properties"]) == {"project_id", "text", "modules", "document_origin"}
    sections = schemas["ModuleRequest"]["properties"]["modules"]
    assert (sections["minItems"], sections["maxItems"]) == (2, 16)
    assert sections["items"]["$ref"] == "#/components/schemas/ModuleHint"
    # 113 作用域、动作请求及只读数据出口精确匹配，旧合同继续校验。
    for suffix, methods, body in [
        ("", {"get", "post"}, "FixtureStart"),
        ("/plans/{rid}", {"get"}, None),
        ("/{bid}", {"get"}, None),
        ("/{bid}/data", {"get"}, None),
        ("/{bid}/actions", {"post"}, "FixtureAction"),
    ]:
        entry = backend.pop("/api/fixtures" + suffix)
        assert set(entry) == methods
        for method in methods:
            assert set(entry[method]["responses"]) == {"200", "422"}
        if body:
            assert entry["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"] == f"#/components/schemas/{body}"
    # 登记 103 单独验证新入口，避免改变历史模型引用或掩盖原有路由的增减。
    for suffix, methods, body in [
        ("failures/inspect", {"post"}, "FailureQuestion"),
        ("failures/link", {"post"}, "FailureLink"),
        ("failures/locators", {"post"}, "LocatorQuestion"),
        ("failures/preview", {"post"}, "LocatorPreview"),
        ("delivery/scope", {"post"}, "DeliveryRequest"),
        ("delivery/web", {"post"}, "DeliveryLaunch"),
        ("delivery/assess", {"post"}, "DeliveryAssessment"),
        ("designs", {"post"}, "DesignSearch"),
        # 登记 116。读取设计进度不写记录，起草仅限指定项目下的本地原文。
        ("requirements/{requirement_id}/design-progress", {"get"}, None),
        ("requirements/{requirement_id}/draft-next", {"post"}, "DraftNext"),
        ("requirements/{requirement_id}/draft-cases", {"post"}, "DraftCases"),
        ("worksheets", {"get", "post"}, "WorksheetIn"),
        ("worksheets/{worksheet_id}", {"get", "delete"}, None),
        ("worksheets/{worksheet_id}/events", {"post"}, "EventIn"),
        ("impact/options", {"get"}, None),
        ("impact", {"post"}, "ImpactScope"),
        ("impact/advice", {"post"}, "AdviceRequest"),
        # 114 按本机重查的范围登记最小计划，并单独核对回执和轨迹。
        ("impact/ci/history", {"post"}, "CiCheck"),
        ("impact/ci/plan", {"post"}, "CiExport"),
        ("impact/ci/receipt", {"post"}, "CiImport"),
        ("impact/confirm", {"post"}, "ImpactConfirmation"),
    ]:
        entry = backend.pop(f"/api/reports/{suffix}")
        if suffix.endswith("/design-progress"):
            parameters = entry["get"]["parameters"]
            params = {p["name"]: p for p in parameters}
            assert len(params) == len(parameters)
            assert set(params) == {"project_id", "requirement_id", "point_id", "case_id", "collect",
                                   "batch_no", "batch_snapshot"}
            assert {key for key, p in params.items() if p["required"]} == {"project_id", "requirement_id"}
            assert params["collect"]["schema"]["default"] is False
            # 124 旧请求无需传批次。进度页和建单必须对同一批号、快照应用同一约束。
            for name, field, expected in (
                ("batch_no", "number", {"type": "integer", "minimum": 1, "maximum": 2**31 - 1}),
                ("batch_snapshot", "snapshot", {"type": "string", "pattern": r"^[0-9a-f]{64}$"}),
            ):
                param = params[name]
                assert param["in"] == "query" and param["required"] is False
                assert param["schema"].get("default") is None
                alternatives = param["schema"]["anyOf"]
                assert len(alternatives) == 2 and {"type": "null"} in alternatives and expected in alternatives
                model = schemas["CollectionRef"]
                assert field in model["required"]
                assert {k: v for k, v in model["properties"][field].items() if k != "title"} == expected
            sheet = schemas["WorksheetIn"]
            assert "collection" not in sheet["required"]
            assert {"$ref": "#/components/schemas/CollectionRef"} in sheet["properties"]["collection"]["anyOf"]
        if body == "DraftCases":
            assert set(schemas[body]["required"]) == set(schemas[body]["properties"]) == {"project_id","point_ids"}
            ids = schemas[body]["properties"]["point_ids"]
            assert ids["minItems"] == 2 and ids["maxItems"] == 50 and ids["items"]["type"] == "integer"
        if body == "DraftNext":
            assert set(schemas[body]["properties"]) == {"project_id","point_id"}
            assert schemas[body]["required"] == ["project_id"]
        assert set(entry) == methods
        for method in methods:
            assert set(entry[method]["responses"]) == {"200", "422"}
        if body:
            assert entry["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"] == f"#/components/schemas/{body}"
    # 登记 93 新增两条报告入口。逐条验证并扣除，旧的执行契约及基线保持原样。
    for name, model in (("freeze", "Scope"), ("assess", "Assessment")):
        spec = backend.pop(f"/api/reports/candidate/{name}")
        assert set(spec) == {"post"}
        assert spec["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"] == f"#/components/schemas/{model}"
        assert set(spec["post"]["responses"]) == {"200", "422"}
    # AI 评测候选浏览是独立只读入口，验证后再和既有执行契约比对。
    candidates = backend.pop("/api/evaluations/candidates")
    assert set(candidates) == {"get"}
    assert set(candidates["get"]["responses"]) == {"200", "400", "422"}
    assert candidates["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/EvaluationCandidatePage"
    environment_page = backend.pop("/api/environments/page")
    assert set(environment_page) == {"get"}
    assert {p["name"] for p in environment_page["get"]["parameters"]} == {"id", "project_id", "keyword", "page", "size"}
    assert environment_page["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/ApiEnvironmentPage"
    # 登记 125。四类候选和单场景预检只读。保持旧套件预检的必填字段不变。
    for resource, model in [("environments", "Environment"), ("suites", "Suite"),
                            ("scenarios", "Scenario"), ("requirements", "Requirement")]:
        entry = backend.pop(f"/api/e2e/{resource}/choices")
        assert set(entry) == {"get"}
        params = {p["name"] for p in entry["get"]["parameters"]}
        assert {"project_id", "keyword", "ids", "page", "size", "enabled_only"} <= params
        response = entry["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert response["$ref"] == f"#/components/schemas/E2E{model}ChoicePage"
    draft = backend.pop("/api/e2e/ai/import-draft")
    assert set(draft) == {"post"}
    assert draft["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/DraftImportIn"
    assert draft["post"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/E2EDraftSaved"
    trial = backend.pop("/api/e2e/scenarios/{scenario_id}/preflight")
    assert set(trial) == {"get"}
    assert {p["name"] for p in trial["get"]["parameters"] if p["required"]} == {"scenario_id", "environment_id"}
    assert trial["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/E2ETrialPreflight"
    # 登记 125。单独核对重跑预检的端点、路径参数和返回模型，保留历史基线。
    retry = backend.pop("/api/e2e/runs/{run_id}/retry-preflight")
    assert set(retry) == {"get"}
    params = retry["get"]["parameters"]
    assert [(p["name"], p["in"], p["required"], p["schema"]["type"]) for p in params] == [
        ("run_id", "path", True, "integer")
    ]
    assert "requestBody" not in retry["get"]
    assert set(retry["get"]["responses"]) == {"200", "422"}
    assert retry["get"]["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/E2ERetryPreflight"
    }
    # 登记 118 的只读预检先独立核对，保留原始契约基线。
    preflight = backend.pop("/api/e2e/runs/preflight")
    assert set(preflight) == {"get"}
    assert {p["name"] for p in preflight["get"]["parameters"] if p["required"]} == {"suite_id", "environment_id"}
    assert preflight["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/E2EPreflight"
    position = backend.pop("/api/executions/{execution_id}/results/{result_id}/position")
    assert set(position) == {"get"}
    assert {p["name"] for p in position["get"]["parameters"] if p["required"]} == {"project_id", "execution_id", "result_id"}
    assert position["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == "#/components/schemas/ExecutionResultPosition"
    for path, model in (("/api/e2e/ownership/preview", "E2EOwnershipPreview"),
                        ("/api/environments/ownership/preview", "ApiOwnershipPreview"),
                        ("/api/executions/choices", "ExecutionChoices"),
                        ("/api/executions/{execution_id}/review", "ExecutionReview")):
        item = backend.pop(path)
        assert set(item) == {"get"}
        assert item["get"]["responses"]["200"]["content"]["application/json"]["schema"]["$ref"] == f"#/components/schemas/{model}"
    assert len(backend) == 150 and sum(len(v) for v in backend.values()) == 180


# ---------------------------------------------------------------------------
# 7. 跨端检查器（复用 A2 第一组核心）与构建门禁
# ---------------------------------------------------------------------------


def _node() -> str:
    # 显式运行环境前置：Node 缺失/低于 20.11/不在支持范围时给出当前版本、解析路径、最低要求与解决办法。
    return require_node_toolchain()


def _run_execution_check(tmp_path: Path, *, openapi: dict | None = None, source: Path | None = None, name: str = "execution") -> subprocess.CompletedProcess:
    assert EXECUTION_CHECKER.is_file(), f"缺少执行契约检查脚本: {EXECUTION_CHECKER}"
    assert EXECUTION_CONTRACT.is_file(), f"缺少执行契约基线工件: {EXECUTION_CONTRACT}"
    cmd = [_node(), str(EXECUTION_CHECKER), "--contract", str(EXECUTION_CONTRACT), "--source", str(source or EXECUTIONS_TS)]
    if openapi is not None:
        spec_file = tmp_path / f"{name}.openapi.json"
        spec_file.write_text(json.dumps(openapi, ensure_ascii=False), encoding="utf-8")
        cmd += ["--openapi", str(spec_file)]
    return subprocess.run(cmd, cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60)


def _check_output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout}\n{result.stderr}".strip()


def _remove_schema_prop(spec: dict, schema: str, field: str) -> None:
    target = spec["components"]["schemas"][schema]
    target["properties"].pop(field)
    if field in target.get("required", []):
        target["required"].remove(field)


def _backend_mutators():
    def remove_summary_started(spec):
        _remove_schema_prop(spec, "ExecutionSummary", "started_at")

    def summary_type_drift(spec):
        spec["components"]["schemas"]["ExecutionSummary"]["properties"]["total"] = {"type": "string"}

    def summary_required_to_optional(spec):
        spec["components"]["schemas"]["ExecutionSummary"]["required"].remove("error_code")

    def sync_optional_to_required(spec):
        spec["components"]["schemas"]["ExecutionSyncResponse"]["required"].append("status")

    def summary_nullability_drift(spec):
        spec["components"]["schemas"]["ExecutionSummary"]["properties"]["started_at"] = {"type": "string", "format": "date-time"}

    def mode_enum_drift(spec):
        spec["components"]["schemas"]["ExecutionSummary"]["properties"]["execution_mode"]["enum"] = ["independent", "batch"]

    def create_union_branch_removed(spec):
        union_schema = spec["paths"]["/api/executions"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
        union_schema["anyOf"] = [b for b in union_schema["anyOf"] if b.get("$ref") != "#/components/schemas/ExecutionBackgroundResponse"]

    def create_union_extra_branch(spec):
        spec["paths"]["/api/executions"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]["anyOf"].append(
            {"$ref": "#/components/schemas/ExecutionCancelResponse"}
        )

    def brief_remove_case_ids(spec):
        _remove_schema_prop(spec, "ExecutionBrief", "case_ids")

    def result_snapshot_type_drift(spec):
        spec["components"]["schemas"]["ExecutionResult"]["properties"]["request_snapshot"] = {"type": "string"}

    def result_snapshot_closed_absent(spec):
        spec["components"]["schemas"]["ExecutionResult"]["properties"]["request_snapshot"] = {"type": "object"}

    def result_snapshot_closed_false(spec):
        spec["components"]["schemas"]["ExecutionResult"]["properties"]["request_snapshot"] = {
            "type": "object",
            "additionalProperties": False,
        }

    def detail_remove_required_total(spec):
        spec["components"]["schemas"]["ExecutionDetail"]["required"].remove("total_results")

    def create_remove_409(spec):
        spec["paths"]["/api/executions"]["post"]["responses"].pop("409")

    def preview_400_wrong_ref(spec):
        spec["paths"]["/api/executions/preview"]["post"]["responses"]["400"]["content"]["application/json"]["schema"] = {
            "$ref": "#/components/schemas/ExecutionSimpleError"
        }

    def summary_additional_properties_removed(spec):
        spec["components"]["schemas"]["ExecutionSummary"].pop("additionalProperties")

    return [
        ("summary-remove-started_at", remove_summary_started, "started_at"),
        ("summary-type-total", summary_type_drift, "total"),
        ("summary-required-to-optional", summary_required_to_optional, "error_code"),
        ("sync-optional-to-required", sync_optional_to_required, "status"),
        ("summary-nullability", summary_nullability_drift, "started_at"),
        ("mode-enum", mode_enum_drift, "execution_mode"),
        ("create-union-removed", create_union_branch_removed, "ExecutionBackgroundResponse"),
        ("create-union-extra", create_union_extra_branch, "ExecutionCancelResponse"),
        ("brief-remove-case_ids", brief_remove_case_ids, "case_ids"),
        ("result-snapshot-type", result_snapshot_type_drift, "request_snapshot"),
        ("result-snapshot-closed-absent", result_snapshot_closed_absent, "request_snapshot"),
        ("result-snapshot-closed-false", result_snapshot_closed_false, "request_snapshot"),
        ("detail-remove-total_results", detail_remove_required_total, "total_results"),
        ("create-remove-409", create_remove_409, "409"),
        ("preview-400-ref", preview_400_wrong_ref, "ExecutionPolicyError"),
        ("summary-additionalProperties", summary_additional_properties_removed, "additionalProperties"),
    ]


@pytest.mark.parametrize("label,mutate,expected", _backend_mutators(), ids=lambda value: value if isinstance(value, str) else "")
@pytest.mark.node_contract
def test_execution_backend_live_drift_is_detected(tmp_path, label, mutate, expected):
    spec = copy.deepcopy(app.openapi())
    mutate(spec)
    result = _run_execution_check(tmp_path, openapi=spec, name=label)
    assert result.returncode == 1, f"{label}: {_check_output(result)}"
    assert expected in _check_output(result), f"{label}: 输出未包含 {expected}: {_check_output(result)}"


@pytest.mark.node_contract
def test_execution_checker_accepts_live_openapi_and_compatible_addition(tmp_path):
    real = _run_execution_check(tmp_path, openapi=app.openapi(), name="real")
    assert real.returncode == 0, _check_output(real)
    out = _check_output(real)
    assert "ExecutionSummary" in out and "ExecutionCreateResponse" in out

    spec = copy.deepcopy(app.openapi())
    summary = spec["components"]["schemas"]["ExecutionSummary"]
    summary["properties"]["future_field"] = {"type": "string"}
    summary["required"].append("future_field")
    result = spec["components"]["schemas"]["ExecutionResult"]
    result["properties"]["future_meta"] = {"type": "object", "additionalProperties": True}
    extra = _run_execution_check(tmp_path, openapi=spec, name="compatible")
    assert extra.returncode == 0, _check_output(extra)


def _frontend_mutators():
    def field_removed(text):
        return re.sub(r"^\s*started_at:\s*string \| null;\s*$", "", text, count=1, flags=re.MULTILINE)

    def field_type_changed(text):
        return re.sub(r"^(\s*selection_digest:\s*)string;", r"\1number;", text, count=1, flags=re.MULTILINE)

    def nullability_drift(text):
        return re.sub(r"^(\s*started_at:\s*)string \| null;", r"\1string;", text, count=1, flags=re.MULTILINE)

    def required_to_optional(text):
        return text.replace(
            "  error_code: string;\n  error_summary: string;",
            "  error_code?: string;\n  error_summary: string;",
            1,
        )

    def optional_to_required(text):
        return re.sub(r"^(\s*status\?:)", r"  status:", text, count=1, flags=re.MULTILINE)

    def mode_union_drift(text):
        return re.sub(r'execution_mode:\s*"independent"\s*\|\s*"sequence";', 'execution_mode: "independent" | "batch";', text, count=1)

    def selection_union_drift(text):
        return re.sub(r'selection_mode:\s*"explicit"\s*\|\s*"filtered";', 'selection_mode: "explicit";', text, count=1)

    def alias_branch_removed(text):
        return text.replace(
            "export type ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse;",
            "export type ExecutionCreateResponse = ExecutionSyncResponse;",
            1,
        )

    def alias_extra_member(text):
        return text.replace(
            "export type ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse;",
            "export type ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse | string;",
            1,
        )

    def create_return_drift(text):
        return text.replace("): Promise<ExecutionCreateResponse> {", "): Promise<ExecutionSyncResponse> {", 1)

    def list_return_drift(text):
        return text.replace("): Promise<ExecutionPage> {", "): Promise<ExecutionSummary> {", 1)

    def get_return_drift(text):
        return text.replace("): Promise<ExecutionDetail> {", "): Promise<ExecutionSummary> {", 1)

    def cancel_return_drift(text):
        return text.replace("): Promise<ExecutionCancelResponse> {", "): Promise<ExecutionSyncResponse> {", 1)

    def snapshot_type_drift(text):
        return text.replace("request_snapshot: Record<string, unknown>;", "request_snapshot: string[];", 1)

    def cases_element_drift(text):
        return text.replace("cases: ExecutionPreviewCase[];", "cases: ExecutionSummary[];", 1)

    def version_nullability_drift(text):
        return text.replace("version: number | null;", "version: number;", 1)

    return [
        ("field-removed", field_removed, "started_at"),
        ("field-type-changed", field_type_changed, "selection_digest"),
        ("nullability-drift", nullability_drift, "started_at"),
        ("required-to-optional", required_to_optional, "error_code"),
        ("optional-to-required", optional_to_required, "status"),
        ("mode-union-drift", mode_union_drift, "execution_mode"),
        ("selection-union-drift", selection_union_drift, "selection_mode"),
        ("alias-branch-removed", alias_branch_removed, "ExecutionCreateResponse"),
        ("alias-extra-member", alias_extra_member, "ExecutionCreateResponse"),
        ("create-return-drift", create_return_drift, "createExecution"),
        ("list-return-drift", list_return_drift, "listExecutions"),
        ("get-return-drift", get_return_drift, "getExecution"),
        ("cancel-return-drift", cancel_return_drift, "cancelExecution"),
        ("snapshot-type-drift", snapshot_type_drift, "request_snapshot"),
        ("cases-element-drift", cases_element_drift, "cases"),
        ("version-nullability-drift", version_nullability_drift, "version"),
    ]


@pytest.mark.parametrize("label,mutate,expected", _frontend_mutators(), ids=lambda value: value if isinstance(value, str) else "")
@pytest.mark.node_contract
def test_execution_frontend_contract_drift_is_detected(tmp_path, label, mutate, expected):
    assert EXECUTIONS_TS.is_file(), f"缺少前端执行类型文件: {EXECUTIONS_TS}"
    source = EXECUTIONS_TS.read_text(encoding="utf-8")
    mutated = mutate(source)
    assert mutated != source, f"{label}: 前端变异未生效（源码格式与预期不一致）"
    path = tmp_path / f"executions-{label}.ts"
    path.write_text(mutated, encoding="utf-8")
    result = _run_execution_check(tmp_path, source=path, name=label)
    assert result.returncode == 1, f"{label}: {_check_output(result)}"
    assert expected in _check_output(result), f"{label}: 输出未包含 {expected}: {_check_output(result)}"


def test_execution_contract_check_is_in_frontend_build_gate():
    package = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = package["scripts"]
    assert scripts.get("check:execution-contract") == "node scripts/check-execution-contract.mjs"
    assert "npm run check:execution-contract" in scripts["build"]
    # 构建顺序：项目契约之后、vue-tsc 之前。
    build = scripts["build"]
    assert build.index("check:project-contract") < build.index("check:execution-contract") < build.index("vue-tsc")


def test_plan102_first_failure_uses_persisted_result_id_not_current_case(env,monkeypatch):
    client, factory=env
    ids=_seed_world(factory)
    ex_id=ids["ex_done"]
    diagnostics={"version":1,"step":2,"failed_total":1,"items":[{"assertion":1,"kind":"jsonpath",
        "field":"退款金额","unit":"fen","operator":"equals","reason":"VALUE_MISMATCH",
        "expected":{"state":"visible","type":"integer","value":0},
        "actual":{"state":"visible","type":"integer","value":1},"delta":1}]}
    with factory() as db:
        failed=db.query(ExecutionResult).filter_by(execution_id=ex_id,status="failed").one()
        failed.response_snapshot={"status_code":200,"assertion_diagnostics_v1":diagnostics}
        result_id=failed.id
        case=db.get(TestCase,failed.case_id)
        case.assertions=[{"type":"jsonpath","path":"$.paid","expect":99}]
        db.commit()
    monkeypatch.setattr(runner_service,"run_execution",lambda *a,**k: (_ for _ in ()).throw(AssertionError("历史报告不能触发重放")))
    old=client.get(f"/api/executions/{ex_id}").json()
    assert "first_failure" not in old and "result_id" not in old["results"][0]
    first=client.get(f"/api/executions/{ex_id}",params={"page":1,"size":1,"status":"passed","include_diagnostics":True}).json()
    assert first["first_failure"]["result_id"]==result_id and first["first_failure"]["page"]==2
    assert first["first_failure"]["diagnostics"]==diagnostics
    dest=client.get(f"/api/executions/{ex_id}",params={"page":2,"size":1,"include_diagnostics":True}).json()
    assert dest["results"][0]["result_id"]==result_id
    assert dest["results"][0]["response_snapshot"]["assertion_diagnostics_v1"]==diagnostics


def test_outcome_warnings_opt_in_and_frozen_before_case_edit(env):
    client, factory = env
    ids = _seed_world(factory)
    eid = ids["ex_done"]
    args = {"environment_id":ids["env_a"], "case_ids":[ids["c1"]]}
    with factory() as db:
        case = db.get(TestCase,ids["c1"])
        case.assertions = [{"type":"jsonpath","path":"$.accepted","expect":True}]
        result = db.query(ExecutionResult).filter_by(execution_id=eid,case_id=case.id).one()
        result.request_snapshot = {"outcome_code":"RECEIPT_ONLY"}
        second = db.query(ExecutionResult).filter_by(execution_id=eid, case_id=ids["c2"]).one()
        second.request_snapshot = {"outcome_code":"TOTALS_ONLY"}
        db.commit()
    url = "/api/executions"
    preview = client.post(url+"/preview",json=args).json()
    detail = client.post(url+"/preview?include_diagnostics=true",json=args).json()
    assert preview["selection_digest"] == detail["selection_digest"]
    assert "outcome_warning" not in preview["cases"][0]
    assert "受理" in detail["cases"][0]["outcome_warning"]
    with factory() as db:
        db.get(TestCase,ids["c1"]).assertions = [{"type":"jsonpath","path":"$.used","expect":True}]
        db.commit()
    for diag in (False, True):
        rows = client.get(url,params={"include_diagnostics":diag}).json()["items"]
        listed = next(x for x in rows if x["id"]==eid)
        filtered = client.get(f"{url}/{eid}", params={"status":"failed","include_diagnostics":diag}).json()["execution"]
        for record in (listed,filtered):
            assert ("outcome_warning" in record) is diag
            if diag:
                assert "受理" in record["outcome_warning"] and "归属" in record["outcome_warning"]


def test_unknown_saved_evidence_code_stays_visible_without_echoing_it(env):
    client, factory = env
    ids = _seed_world(factory)
    eid = ids["ex_done"]
    with factory() as db:
        result = db.query(ExecutionResult).filter_by(execution_id=eid, case_id=ids["c1"]).one()
        result.request_snapshot = {"outcome_code": "FUTURE_CODE_PRIVATE"}
        db.commit()
    page = client.get("/api/executions", params={"include_diagnostics":True}).json()
    listed = next(row for row in page["items"] if row["id"] == eid)
    filtered = client.get(f"/api/executions/{eid}", params={"status":"failed", "include_diagnostics":True}).json()["execution"]
    for row in [listed, filtered]:
        assert "无法识别" in row["outcome_warning"]
        assert "FUTURE_CODE_PRIVATE" not in row["outcome_warning"]
    detail = client.get(f"/api/executions/{eid}", params={"include_diagnostics":True}).json()
    assert "FUTURE_CODE_PRIVATE" not in str(detail)
