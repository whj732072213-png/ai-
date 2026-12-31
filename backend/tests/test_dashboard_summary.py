"""方案 60 F1a：工作台只读聚合端点 GET /api/dashboard/summary + E2E stats 复用回归。

覆盖（plan §5.1 / §7 / task-5）：
- 响应形状/空库/不变量/generated_at/window_days（不含 AI/任务/最近操作/执行 feed）；
- 资产：approved 一律排除 stale（内含 approved+stale 直接造数）、stale_total 闭合、只计非软删；
- 质疑点：5 kind + general 单列、pending=Σby_kind、by_kind_scope/by_scope/general_by_scope、
  actionable=Σon_needs_review、stale 优先分域、排除已删需求、open 定义与 /clarifications/summary 同口径；
- 质疑点「涉及需求数」口径（by_kind_requirements / *_actionable / general_requirements*）：
  与 `GET /api/requirements?clarification_kind=` 筛选 total 逐项 parity、同需求多条只计 1、历史 kind NULL 按 general、已删需求排除；
- 执行：30 天窗口边界、started_at 空排除并计数、cancelled/interrupted 入分母且单列、
  API completed=passed、E2E failed=error 合并、项级分母、rate 4 位小数与 0→null、两域合并；
- 与 /api/e2e/runs/stats 同源一致（含项目筛选 -1/0/N）；
- projects：字段齐全、与 /projects 同源、归档排除、id desc、latest_web_run/latest_api_execution；
- e2e 资产块与 unassigned_runs（全量非窗口）；
- errors：5 个 source 独立降级（失败源 null + errors），其余源照常；E2E 统计失败连带 e2e/executions；
- /api/e2e/runs 列表 suite_name 为纯加性字段。
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.dashboard import service as dashboard_service
from app.main import app
from app.models import (
    Clarification,
    Document,
    E2EEnvironment,
    E2ERun,
    E2EScenario,
    E2ESuite,
    Execution,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

KINDS = ("inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible")
SCOPES = ("on_needs_review", "on_draft", "on_approved", "on_stale")
TOP_KEYS = {"generated_at", "window_days", "assets", "clarifications", "e2e", "executions", "projects", "errors"}
ASSET_STATE_KEYS = {
    "total",
    "draft",
    "draft_stale",
    "needs_review",
    "needs_review_stale",
    "approved",
    "approved_stale",
    "rejected",
    "rejected_stale",
    "stale_total",
}


@pytest.fixture()
def client():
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
    yield TestClient(app), session_factory
    app.dependency_overrides.clear()


# ---------------------------------------------------------------- seed helpers


def _ago(**kwargs) -> datetime:
    return datetime.utcnow() - timedelta(**kwargs)


def _project(factory, name, *, status="active", builtin=False) -> int:
    db = factory()
    project = Project(name=name, status=status, is_builtin=builtin)
    db.add(project)
    db.commit()
    db.refresh(project)
    pid = project.id
    db.close()
    return pid


def _doc(factory, project_id, *, deleted=False) -> int:
    db = factory()
    doc = Document(
        name=f"文档-{uuid.uuid4().hex[:6]}",
        fmt="markdown",
        content_hash=f"h-{uuid.uuid4().hex}",
        raw="# PRD",
        project_id=project_id,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    did = doc.id
    db.close()
    return did


def _req(factory, project_id, document_id, *, status="draft", stale=False, deleted=False) -> int:
    db = factory()
    req = Requirement(
        project_id=project_id,
        document_id=document_id,
        title=f"需求-{uuid.uuid4().hex[:6]}",
        description="",
        review_status=status,
        stale=stale,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    rid = req.id
    db.close()
    return rid


def _point(factory, project_id, *, status="draft", stale=False, deleted=False) -> int:
    db = factory()
    point = TestPoint(
        project_id=project_id,
        title=f"测试点-{uuid.uuid4().hex[:6]}",
        review_status=status,
        stale=stale,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(point)
    db.commit()
    db.refresh(point)
    pid = point.id
    db.close()
    return pid


def _case(
    factory,
    project_id,
    point_id,
    *,
    status="draft",
    stale=False,
    case_type="functional",
    deleted=False,
) -> int:
    db = factory()
    case = TestCase(
        test_point_id=point_id,
        project_id=project_id,
        name=f"用例-{uuid.uuid4().hex[:6]}",
        status=status,
        stale=stale,
        case_type=case_type,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    cid = case.id
    db.close()
    return cid


def _clar(factory, requirement_id, *, kind="general", status="open") -> int:
    db = factory()
    item = Clarification(requirement_id=requirement_id, question="q", reason="", kind=kind, status=status)
    db.add(item)
    db.commit()
    db.refresh(item)
    cid = item.id
    db.close()
    return cid


def _env(factory, *, project_id=None, deleted=False) -> int:
    db = factory()
    item = E2EEnvironment(
        name=f"环境-{uuid.uuid4().hex[:6]}",
        code=f"env-{uuid.uuid4().hex[:8]}",
        base_url="http://127.0.0.1:8100",
        project_id=project_id,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    eid = item.id
    db.close()
    return eid


def _scenario(factory, *, project_id=None, status="draft", deleted=False) -> int:
    db = factory()
    item = E2EScenario(
        project_id=project_id,
        name=f"场景-{uuid.uuid4().hex[:6]}",
        code=f"sc-{uuid.uuid4().hex[:8]}",
        steps=[{"action": "navigate", "url": "/"}],
        review_status=status,
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    sid = item.id
    db.close()
    return sid


def _suite(factory, *, project_id=None, name="套件", deleted=False) -> int:
    db = factory()
    item = E2ESuite(
        project_id=project_id,
        name=name,
        scenario_refs=[],
        deleted_at=_ago(days=1) if deleted else None,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    sid = item.id
    db.close()
    return sid


def _run(
    factory,
    *,
    project_id=None,
    suite_id=None,
    status="passed",
    started_at="__now__",
    passed_count=0,
    failed_count=0,
    error_count=0,
    blocked_count=0,
    skipped_count=0,
    scenario_snapshot=None,
    error_summary="",
) -> int:
    db = factory()
    if started_at == "__now__":
        started_at = _ago(days=1)
    item = E2ERun(
        project_id=project_id,
        suite_id=suite_id,
        environment_id=None,
        status=status,
        started_at=started_at,
        passed_count=passed_count,
        failed_count=failed_count,
        error_count=error_count,
        blocked_count=blocked_count,
        skipped_count=skipped_count,
        scenario_snapshot=scenario_snapshot or [],
        error_summary=error_summary,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    rid = item.id
    db.close()
    return rid


def _execution(
    factory,
    *,
    project_id=None,
    status="completed",
    started_at="__now__",
    passed=0,
    failed=0,
    skipped_stale=0,
    skipped_conflict=0,
    environment_id=None,
) -> int:
    db = factory()
    if started_at == "__now__":
        started_at = _ago(days=1)
    item = Execution(
        name=f"exec-{uuid.uuid4().hex[:6]}",
        status=status,
        started_at=started_at,
        project_id=project_id,
        environment_id=environment_id,
        passed=passed,
        failed=failed,
        skipped_stale=skipped_stale,
        skipped_conflict=skipped_conflict,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    eid = item.id
    db.close()
    return eid


def _get_summary(client) -> dict:
    response = client.get("/api/dashboard/summary")
    assert response.status_code == 200, response.text
    return response.json()


def _requirements_total(client, **params) -> int:
    """需求页列表筛选 total（目标页实际请求参数；size=1 只取 total）。"""
    params.setdefault("size", 1)
    response = client.get("/api/requirements", params=params)
    assert response.status_code == 200, response.text
    return response.json()["total"]


# ---------------------------------------------------------------- 空库 / 形状


def test_empty_library_shape_and_zeros(client):
    c, _factory = client
    data = _get_summary(c)

    assert set(data.keys()) == TOP_KEYS
    assert data["window_days"] == 30
    assert data["errors"] == []
    generated = datetime.fromisoformat(data["generated_at"])
    assert generated.tzinfo is not None and generated.utcoffset() == timedelta(0)

    assert data["assets"] == {
        "projects": {"total": 0, "active": 0},
        "documents": {"total": 0},
        "requirements": {key: 0 for key in ASSET_STATE_KEYS},
        "testpoints": {key: 0 for key in ASSET_STATE_KEYS},
        "testcases": {**{key: 0 for key in ASSET_STATE_KEYS}, "approved_api": 0},
    }
    assert data["clarifications"] == {
        "pending": 0,
        "by_kind": {kind: 0 for kind in KINDS},
        "by_kind_scope": {kind: {scope: 0 for scope in SCOPES} for kind in KINDS},
        "general_open": 0,
        "general_by_scope": {scope: 0 for scope in SCOPES},
        "actionable": 0,
        "by_scope": {scope: 0 for scope in SCOPES},
        "by_kind_requirements": {kind: 0 for kind in KINDS},
        "by_kind_requirements_actionable": {kind: 0 for kind in KINDS},
        "general_requirements": 0,
        "general_requirements_actionable": 0,
        "by_scope_requirements": {scope: 0 for scope in SCOPES},
    }
    assert data["e2e"] == {
        "pending_review": 0,
        "scenarios_active": 0,
        "suites": 0,
        "environments": 0,
        "unassigned_runs": 0,
    }
    assert data["executions"] == {
        "api": {
            "runs": 0,
            "terminal_runs": 0,
            "completed_runs": 0,
            "failed_runs": 0,
            "cancelled_runs": 0,
            "items_passed": 0,
            "items_failed": 0,
            "skipped": 0,
        },
        "web": {
            "runs": 0,
            "terminal_runs": 0,
            "passed_runs": 0,
            "failed_runs": 0,
            "error_runs": 0,
            "cancelled_runs": 0,
            "interrupted_runs": 0,
            "items_passed": 0,
            "items_failed": 0,
            "skipped": 0,
        },
        "run_level": {
            "runs": 0,
            "terminal": 0,
            "passed": 0,
            "failed": 0,
            "cancelled": 0,
            "interrupted": 0,
            "rate": None,
            "denominator": "terminal_runs",
        },
        "item_level": {"passed": 0, "failed": 0, "rate": None, "denominator": "passed+failed"},
        "excluded_no_started_at": 0,
        # 方案 71：全量异常判定（空库 → 无未解决、无已覆盖、无最近失败/通过）
        "anomalies": {
            "web": {
                "unresolved": [],
                "covered_failed_ids": [],
                "latest_failed": None,
                "latest_passed": None,
            },
            "api": {
                "unresolved": [],
                "covered_failed_ids": [],
                "latest_failed": None,
                "latest_passed": None,
            },
        },
    }
    assert data["projects"] == []

    # 响应不含动态数据（AI 配置/调用日志、任务、最近操作、执行动态 feed）
    for forbidden in ("jobs", "ai", "recent_actions", "review_records", "feed", "execution_feed", "recent"):
        assert forbidden not in data


def test_summary_is_read_only(client):
    """方案 60 §5.1：端点纯只读、无副作用——请求期间不得执行任何写语句。"""
    from sqlalchemy import event

    c, factory = client
    project = _project(factory, "只读项目")
    doc = _doc(factory, project)
    req = _req(factory, project, doc, status="needs_review")
    _clar(factory, req, kind="duplicate")
    _run(factory, project_id=project, status="passed", started_at=_ago(days=1))
    _execution(factory, project_id=project, status="completed", started_at=_ago(days=1))
    engine = factory.kw["bind"]
    statements: list[str] = []

    def _capture(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", _capture)
    try:
        data = _get_summary(c)
    finally:
        event.remove(engine, "before_cursor_execute", _capture)

    assert data["errors"] == []
    assert statements, "summary 应实际查询数据库（不得返回硬编码空壳）"
    write_prefixes = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "PRAGMA")
    writes = [stmt for stmt in statements if stmt.lstrip().upper().startswith(write_prefixes)]
    assert writes == [], f"只读端点不应执行写语句: {writes}"


# ---------------------------------------------------------------- assets


def test_assets_approved_excludes_stale_and_counts_close(client):
    c, factory = client
    active_project = _project(factory, "活跃项目")
    _project(factory, "归档项目", status="archived")
    doc = _doc(factory, active_project)
    _doc(factory, active_project, deleted=True)

    # 需求：approved 含 stale 直接造数（resplit 可产生 approved+stale，不得计入「已通过」）
    for status, stale, count in (
        ("approved", False, 2),
        ("approved", True, 1),
        ("draft", False, 3),
        ("draft", True, 1),
        ("needs_review", False, 2),
        ("needs_review", True, 1),
        ("rejected", False, 1),
        ("rejected", True, 1),
    ):
        for _ in range(count):
            _req(factory, active_project, doc, status=status, stale=stale)
    _req(factory, active_project, doc, status="approved", stale=False, deleted=True)  # 软删不计

    # 测试点：含历史 generated 状态（归入 draft 桶，保证 total 闭合）
    for status, stale in (
        ("approved", False),
        ("approved", True),
        ("draft", False),
        ("generated", False),
        ("needs_review", False),
        ("needs_review", True),
        ("rejected", False),
    ):
        _point(factory, active_project, status=status, stale=stale)
    _point(factory, active_project, status="draft", deleted=True)

    # 用例：approved_api 需同时满足 approved + 非 stale + case_type=api
    point = _point(factory, active_project, status="approved")
    for status, stale, case_type in (
        ("approved", False, "api"),
        ("approved", True, "api"),
        ("approved", False, "functional"),
        ("draft", False, "functional"),
        ("needs_review", False, "functional"),
        ("needs_review", True, "functional"),
        ("rejected", False, "api"),
    ):
        _case(factory, active_project, point, status=status, stale=stale, case_type=case_type)
    _case(factory, active_project, point, status="approved", case_type="api", deleted=True)

    assets = _get_summary(c)["assets"]

    assert assets["projects"] == {"total": 2, "active": 1}
    assert assets["documents"] == {"total": 1}

    req = assets["requirements"]
    assert req == {
        "total": 12,
        "draft": 3,
        "draft_stale": 1,
        "needs_review": 2,
        "needs_review_stale": 1,
        "approved": 2,
        "approved_stale": 1,
        "rejected": 1,
        "rejected_stale": 1,
        "stale_total": 4,
    }
    # 状态账闭合：total = 8 个互斥状态桶之和；stale_total = 4 个 stale 桶之和
    state_keys = [key for key in ASSET_STATE_KEYS if key not in ("total", "stale_total")]
    assert req["total"] == sum(req[key] for key in state_keys)
    assert req["stale_total"] == sum(req[key] for key in state_keys if key.endswith("_stale"))

    tp = assets["testpoints"]
    assert tp == {
        "total": 8,
        "draft": 2,  # draft 1 + 历史 generated 1
        "draft_stale": 0,
        "needs_review": 1,
        "needs_review_stale": 1,
        "approved": 2,  # 含下方承载用例的 approved 测试点
        "approved_stale": 1,
        "rejected": 1,
        "rejected_stale": 0,
        "stale_total": 2,
    }
    assert tp["total"] == sum(tp[key] for key in state_keys)
    assert tp["stale_total"] == sum(tp[key] for key in state_keys if key.endswith("_stale"))

    tc = assets["testcases"]
    assert tc == {
        "total": 7,
        "draft": 1,
        "draft_stale": 0,
        "needs_review": 1,
        "needs_review_stale": 1,
        "approved": 2,
        "approved_stale": 1,
        "rejected": 1,
        "rejected_stale": 0,
        "stale_total": 2,
        "approved_api": 1,
    }
    assert tc["total"] == sum(tc[key] for key in state_keys)
    assert tc["stale_total"] == sum(tc[key] for key in state_keys if key.endswith("_stale"))
    assert tc["approved"] < tc["approved"] + tc["approved_stale"]  # 防回归：approved 不得包含 stale


# ---------------------------------------------------------------- clarifications


def test_clarifications_general_split_scopes_and_deleted_exclusion(client):
    c, factory = client
    project = _project(factory, "质疑点项目")
    doc = _doc(factory, project)

    rd = _req(factory, project, doc, status="draft")
    rds = _req(factory, project, doc, status="draft", stale=True)
    rn = _req(factory, project, doc, status="needs_review")
    rns = _req(factory, project, doc, status="needs_review", stale=True)
    ra = _req(factory, project, doc, status="approved")
    ras = _req(factory, project, doc, status="approved", stale=True)
    rr = _req(factory, project, doc, status="rejected")
    rdel = _req(factory, project, doc, status="needs_review", deleted=True)

    # 5 kind（open）
    _clar(factory, rd, kind="inconsistency")  # on_draft
    _clar(factory, ra, kind="inconsistency")  # on_approved
    _clar(factory, rns, kind="inconsistency")  # on_stale（stale 优先于 needs_review）
    _clar(factory, rn, kind="inconsistency", status="resolved")  # 非 open，排除
    _clar(factory, rn, kind="duplicate")  # on_needs_review
    _clar(factory, rds, kind="duplicate")  # on_stale
    _clar(factory, rdel, kind="duplicate")  # 已删需求，排除
    _clar(factory, ras, kind="ambiguity")  # on_stale（approved+stale → on_stale）
    _clar(factory, rr, kind="ambiguity")  # else → on_draft
    _clar(factory, rn, kind="incomplete")  # on_needs_review
    _clar(factory, rd, kind="incomplete", status="open")  # on_draft
    _clar(factory, ra, kind="incomplete", status="closed")  # 非 open，排除
    # general（单列，不进 by_kind）
    _clar(factory, rn, kind="general")  # on_needs_review
    _clar(factory, rd, kind="general")  # on_draft
    _clar(factory, rns, kind="general")  # on_stale
    _clar(factory, ra, kind="general")  # on_approved
    _clar(factory, rdel, kind="general")  # 已删需求，排除
    _clar(factory, rn, kind="general", status="resolved")  # 非 open，排除
    # 未知 kind：不计入 5 kind / general 任何口径
    _clar(factory, rd, kind="other-kind")

    data = _get_summary(c)
    clar = data["clarifications"]

    assert clar["by_kind"] == {
        "inconsistency": 3,
        "duplicate": 2,
        "ambiguity": 2,
        "incomplete": 2,
        "infeasible": 0,
    }
    assert clar["pending"] == 9
    assert clar["pending"] == sum(clar["by_kind"].values())
    assert clar["by_kind_scope"] == {
        "inconsistency": {"on_needs_review": 0, "on_draft": 1, "on_approved": 1, "on_stale": 1},
        "duplicate": {"on_needs_review": 1, "on_draft": 0, "on_approved": 0, "on_stale": 1},
        "ambiguity": {"on_needs_review": 0, "on_draft": 1, "on_approved": 0, "on_stale": 1},
        "incomplete": {"on_needs_review": 1, "on_draft": 1, "on_approved": 0, "on_stale": 0},
        "infeasible": {"on_needs_review": 0, "on_draft": 0, "on_approved": 0, "on_stale": 0},
    }
    assert clar["general_open"] == 4
    assert clar["general_by_scope"] == {
        "on_needs_review": 1,
        "on_draft": 1,
        "on_approved": 1,
        "on_stale": 1,
    }
    assert clar["actionable"] == 2
    assert clar["by_scope"] == {"on_needs_review": 2, "on_draft": 3, "on_approved": 1, "on_stale": 3}

    # 不变量：pending=Σby_kind；by_kind_scope 合计=pending；general_by_scope 合计=general_open；
    # by_scope=5 kind 聚合；actionable=Σ on_needs_review（不含 general）。
    assert sum(sum(scopes.values()) for scopes in clar["by_kind_scope"].values()) == clar["pending"]
    assert sum(clar["general_by_scope"].values()) == clar["general_open"]
    for scope in SCOPES:
        assert clar["by_scope"][scope] == sum(clar["by_kind_scope"][kind][scope] for kind in KINDS)
    assert clar["actionable"] == sum(clar["by_kind_scope"][kind]["on_needs_review"] for kind in KINDS)
    # general 独立于 by_kind：pending 不含 general（9），general_open=4；二者合计 = 全部有效 open（不含未知 kind）
    assert clar["pending"] + clar["general_open"] == 13
    assert "general" not in clar["by_kind"]

    # 与现有 /api/clarifications/summary 同口径（pending / by_kind 一致）
    legacy = c.get("/api/clarifications/summary").json()
    assert legacy["pending"] == clar["pending"]
    assert {kind: legacy["by_kind"].get(kind, 0) for kind in KINDS} == clar["by_kind"]

    # 需求数口径（与上面的质疑点条数口径并列、不混用）：
    # inconsistency: rd/ra/rns=3；duplicate: rn/rds=2（rn 可处理）；ambiguity: ras/rr=2；
    # incomplete: rn/rd=2（rn 可处理）；general: rn/rd/rns/ra=4（rn 可处理）；已删需求 rdel 不计。
    assert clar["by_kind_requirements"] == {
        "inconsistency": 3,
        "duplicate": 2,
        "ambiguity": 2,
        "incomplete": 2,
        "infeasible": 0,
    }
    assert clar["by_kind_requirements_actionable"] == {
        "inconsistency": 0,
        "duplicate": 1,
        "ambiguity": 0,
        "incomplete": 1,
        "infeasible": 0,
    }
    assert clar["general_requirements"] == 4
    assert clar["general_requirements_actionable"] == 1
    # 分域需求数（存在任一开放质疑点的去重需求数）：rn；rr+rd；ra；rns+rds+ras
    assert clar["by_scope_requirements"] == {
        "on_needs_review": 1,
        "on_draft": 2,
        "on_approved": 1,
        "on_stale": 3,
    }
    # 与需求页筛选同口径：有开放质疑点（clarification_status=open）的已通过生效需求数 = by_scope_requirements.on_approved
    assert (
        _requirements_total(c, review_status="approved", stale="false", clarification_status="open")
        == clar["by_scope_requirements"]["on_approved"]
    )
    # 不混用：general 不进 by_kind_requirements；需求数 ≤ 条数（同需求可含多条质疑点）
    assert set(clar["by_kind_requirements"]) == set(KINDS)
    assert set(clar["by_kind_requirements_actionable"]) == set(KINDS)
    for kind in KINDS:
        assert clar["by_kind_requirements"][kind] <= clar["by_kind"][kind]
        assert clar["by_kind_requirements_actionable"][kind] <= clar["by_kind_scope"][kind]["on_needs_review"]


def test_general_open_excludes_deleted_requirements(client):
    """对齐 plan §2/§7 的 general 对账：排除已删需求后 general_open=227（原始 232 − 5），
    且 general 不进 by_kind / pending；resolved/closed 不算 open。"""
    c, factory = client
    project = _project(factory, "general 项目")
    doc = _doc(factory, project)
    active_req = _req(factory, project, doc, status="draft")
    deleted_req = _req(factory, project, doc, status="needs_review", deleted=True)

    db = factory()
    db.add_all(
        [
            # 227 条挂在活跃草稿需求上（与生产 general_open=227 对账）
            *[
                Clarification(requirement_id=active_req, question="q", reason="", kind="general", status="open")
                for _ in range(227)
            ],
            # 5 条挂在已删需求上：排除（232 − 5 = 227）
            *[
                Clarification(requirement_id=deleted_req, question="q", reason="", kind="general", status="open")
                for _ in range(5)
            ],
            # 非 open：排除
            *[
                Clarification(requirement_id=active_req, question="q", reason="", kind="general", status="resolved")
                for _ in range(3)
            ],
            Clarification(requirement_id=active_req, question="q", reason="", kind="general", status="closed"),
            # 5 kind 不受 general 影响
            *[
                Clarification(requirement_id=active_req, question="q", reason="", kind="duplicate", status="open")
                for _ in range(2)
            ],
        ]
    )
    db.commit()
    db.close()

    clar = _get_summary(c)["clarifications"]
    assert clar["general_open"] == 227
    assert clar["general_by_scope"] == {
        "on_needs_review": 0,
        "on_draft": 227,
        "on_approved": 0,
        "on_stale": 0,
    }
    assert clar["pending"] == 2  # 仅 5 kind；general 不进 pending/by_kind
    assert clar["by_kind"] == {
        "inconsistency": 0,
        "duplicate": 2,
        "ambiguity": 0,
        "incomplete": 0,
        "infeasible": 0,
    }
    assert clar["pending"] == sum(clar["by_kind"].values())
    assert clar["actionable"] == 0
    assert clar["by_scope"] == {"on_needs_review": 0, "on_draft": 2, "on_approved": 0, "on_stale": 0}

    # 需求数口径：227 条 general 挂在同一草稿需求上 → general_requirements=1（不是 227），
    # 该需求是草稿 → actionable=0；2 条 duplicate 也在同一草稿需求 → 1 条需求；已删需求不计。
    assert clar["by_kind_requirements"] == {
        "inconsistency": 0,
        "duplicate": 1,
        "ambiguity": 0,
        "incomplete": 0,
        "infeasible": 0,
    }
    assert clar["by_kind_requirements_actionable"] == {kind: 0 for kind in KINDS}
    assert clar["general_requirements"] == 1
    assert clar["general_requirements_actionable"] == 0


def test_kind_requirement_counts_parity_with_requirements_endpoint(client):
    """首页「涉及需求数」必须与需求页 `clarification_kind` 筛选 total 逐项一致（验收：目标页条数=首页口径）。

    目标页「全部」视图实际请求不带 review_status（URL 的 review_status=all 由前端映射为不发该参数）；
    「可处理」视图请求 `review_status=needs_review&stale=false`。两种请求逐项与 summary 比对。
    """
    c, factory = client
    project = _project(factory, "需求数口径项目")
    doc = _doc(factory, project)

    r_nr_dup = _req(factory, project, doc, status="needs_review")
    r_nr_inc = _req(factory, project, doc, status="needs_review")
    r_draft_inc = _req(factory, project, doc, status="draft")
    r_stale_nr = _req(factory, project, doc, status="needs_review", stale=True)
    r_approved = _req(factory, project, doc, status="approved")
    r_rejected = _req(factory, project, doc, status="rejected")
    r_resolved_only = _req(factory, project, doc, status="needs_review")
    r_deleted = _req(factory, project, doc, status="needs_review", deleted=True)
    _req(factory, project, doc, status="draft")  # 无质疑点：不计任何口径

    # 同一需求多条同 kind（duplicate ×2）→ 条数 2、需求数 1（distinct）
    _clar(factory, r_nr_dup, kind="duplicate")
    _clar(factory, r_nr_dup, kind="duplicate")
    _clar(factory, r_nr_dup, kind="general")
    _clar(factory, r_nr_inc, kind="inconsistency")
    _clar(factory, r_nr_inc, kind="incomplete")
    _clar(factory, r_draft_inc, kind="inconsistency")
    _clar(factory, r_draft_inc, kind="ambiguity")
    _clar(factory, r_draft_inc, kind="duplicate")
    _clar(factory, r_stale_nr, kind="duplicate")
    _clar(factory, r_approved, kind="ambiguity")
    _clar(factory, r_approved, kind="general")
    _clar(factory, r_rejected, kind="incomplete")
    _clar(factory, r_resolved_only, kind="ambiguity", status="resolved")
    _clar(factory, r_resolved_only, kind="ambiguity", status="closed")
    _clar(factory, r_deleted, kind="duplicate")
    _clar(factory, r_deleted, kind="general")

    clar = _get_summary(c)["clarifications"]

    assert clar["by_kind_requirements"] == {
        "inconsistency": 2,
        "duplicate": 3,
        "ambiguity": 2,
        "incomplete": 2,
        "infeasible": 0,
    }
    assert clar["by_kind_requirements_actionable"] == {
        "inconsistency": 1,
        "duplicate": 1,
        "ambiguity": 0,
        "incomplete": 1,
        "infeasible": 0,
    }
    assert clar["general_requirements"] == 2
    assert clar["general_requirements_actionable"] == 1

    # 不混用：条数口径 vs 需求数口径（duplicate：条数 4 / 可处理条数 2；需求 3 / 可处理需求 1）
    assert clar["by_kind"]["duplicate"] == 4
    assert clar["by_kind_scope"]["duplicate"]["on_needs_review"] == 2
    assert clar["actionable"] == 4
    assert clar["general_open"] == 2
    assert set(clar["by_kind_requirements"]) == set(KINDS)
    assert "general" not in clar["by_kind_requirements"]

    # parity：与 GET /api/requirements 逐项一致（含 general、含已删需求排除）
    for kind in (*KINDS, "general"):
        if kind == "general":
            expect_all = clar["general_requirements"]
            expect_actionable = clar["general_requirements_actionable"]
        else:
            expect_all = clar["by_kind_requirements"][kind]
            expect_actionable = clar["by_kind_requirements_actionable"][kind]
        # 目标页「全部」视图：不带 review_status（project_id=0=全部项目）
        assert _requirements_total(c, clarification_kind=kind) == expect_all, kind
        assert _requirements_total(c, clarification_kind=kind, project_id=0) == expect_all, kind
        # 目标页「可处理」视图：review_status=needs_review&stale=false
        assert (
            _requirements_total(
                c, clarification_kind=kind, review_status="needs_review", stale="false"
            )
            == expect_actionable
        ), kind

    # 已删需求不计（端点同样排除）：duplicate 的 needs_review 需求 = r_nr_dup + r_stale_nr = 2
    assert _requirements_total(c, clarification_kind="duplicate", review_status="needs_review") == 2
    # resolved/closed 不算 open
    assert _requirements_total(c, clarification_kind="ambiguity") == 2


def _make_clarification_kind_nullable(engine) -> None:
    """生产迁移 0011 中 clarification.kind 可空（历史行 kind NULL 按 general 展示）；
    ORM `create_all` 生成的列为 NOT NULL，测试里重建为可空列以覆盖「历史 NULL」口径。"""
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE clarification"))
        conn.execute(
            text(
                """
                CREATE TABLE clarification (
                    id INTEGER NOT NULL PRIMARY KEY,
                    requirement_id INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    kind VARCHAR(32),
                    status VARCHAR(32) NOT NULL,
                    created_at DATETIME NOT NULL
                )
                """
            )
        )
        conn.execute(text("CREATE INDEX ix_clarification_requirement_id ON clarification (requirement_id)"))


def _add_null_kind_clarification(factory, requirement_id, *, status="open") -> None:
    """历史行：kind 为 NULL（ORM 会应用 default='general'，必须用原生 SQL 造 NULL）。"""
    db = factory()
    db.execute(
        text(
            "INSERT INTO clarification (requirement_id, question, reason, kind, status, created_at) "
            "VALUES (:rid, 'q', '', NULL, :status, :now)"
        ),
        {"rid": requirement_id, "status": status, "now": datetime.utcnow()},
    )
    db.commit()
    db.close()


def test_historical_null_kind_counts_as_general_and_parity(client):
    """历史 kind NULL 的 open 质疑点：general 需求数/筛选匹配（general OR NULL），不进 5 kind；
    同一需求同时有 general 与 NULL 时只计 1 条需求；既有条数口径（general_open/pending）不变。"""
    c, factory = client
    _make_clarification_kind_nullable(factory.kw["bind"])

    project = _project(factory, "历史 NULL kind 项目")
    doc = _doc(factory, project)
    r_null_only = _req(factory, project, doc, status="draft")
    r_general = _req(factory, project, doc, status="needs_review")
    r_both = _req(factory, project, doc, status="needs_review")
    r_dup = _req(factory, project, doc, status="needs_review")
    r_deleted = _req(factory, project, doc, status="needs_review", deleted=True)

    _add_null_kind_clarification(factory, r_null_only)  # 历史 NULL → 按 general 匹配
    _clar(factory, r_general, kind="general")
    _add_null_kind_clarification(factory, r_both)
    _clar(factory, r_both, kind="general")  # 同需求 general + NULL → 需求只计 1
    _clar(factory, r_dup, kind="duplicate")
    _add_null_kind_clarification(factory, r_deleted)  # 已删需求：排除

    clar = _get_summary(c)["clarifications"]

    # general 需求数：r_null_only + r_general + r_both = 3（r_deleted 排除；r_both 去重后只算 1）
    assert clar["general_requirements"] == 3
    assert clar["general_requirements_actionable"] == 2  # r_general + r_both；r_null_only 为草稿
    assert clar["by_kind_requirements"] == {
        "inconsistency": 0,
        "duplicate": 1,
        "ambiguity": 0,
        "incomplete": 0,
        "infeasible": 0,
    }
    assert clar["by_kind_requirements_actionable"] == {
        "inconsistency": 0,
        "duplicate": 1,
        "ambiguity": 0,
        "incomplete": 0,
        "infeasible": 0,
    }
    # 既有条数口径不变：general_open 只数 kind='general' 的 open（r_general + r_both = 2，历史 NULL 不计）；
    # pending 只数 5 kind（duplicate 1）。
    assert clar["general_open"] == 2
    assert clar["pending"] == 1

    # parity：需求页 general 筛选匹配 general OR NULL；5 kind 逐项一致
    assert _requirements_total(c, clarification_kind="general") == 3
    assert _requirements_total(c, clarification_kind="general", review_status="needs_review", stale="false") == 2
    for kind in KINDS:
        assert _requirements_total(c, clarification_kind=kind) == clar["by_kind_requirements"][kind], kind
        assert (
            _requirements_total(c, clarification_kind=kind, review_status="needs_review", stale="false")
            == clar["by_kind_requirements_actionable"][kind]
        ), kind


# ---------------------------------------------------------------- e2e 资产块


def test_e2e_asset_block_and_unassigned_runs(client):
    c, factory = client
    project = _project(factory, "E2E 项目")
    _scenario(factory, project_id=project, status="draft")
    _scenario(factory, project_id=project, status="approved")
    _scenario(factory, project_id=project, status="draft", deleted=True)
    _scenario(factory, project_id=project, status="approved", deleted=True)
    _suite(factory, project_id=project, name="套件A")
    _suite(factory, project_id=project, name="套件B", deleted=True)
    _env(factory, project_id=project)
    _env(factory, project_id=project, deleted=True)

    # 未归属 run：全量计数（含 40 天前历史），不按 30 天窗口隐藏
    _run(factory, status="failed", started_at=_ago(days=1))
    _run(factory, status="passed", started_at=_ago(days=40))
    _run(factory, project_id=project, status="passed", started_at=_ago(days=2))

    data = _get_summary(c)
    assert data["e2e"] == {
        "pending_review": 1,
        "scenarios_active": 2,
        "suites": 1,
        "environments": 1,
        "unassigned_runs": 2,
    }
    # 窗口统计仍只看 30 天内：未归属 1 条（40 天前那条不计） + 归属 1 条
    assert data["executions"]["web"]["runs"] == 2
    stats = c.get("/api/e2e/runs/stats").json()
    assert stats["pending_review"] == data["e2e"]["pending_review"]


# ---------------------------------------------------------------- 执行口径


def test_executions_run_and_item_level_mixed_domains(client):
    c, factory = client
    now = datetime.utcnow()

    _run(factory, status="passed", started_at=now - timedelta(days=1), passed_count=3)
    _run(factory, status="passed", started_at=now - timedelta(days=2), passed_count=2)
    _run(factory, status="failed", started_at=now - timedelta(days=3), passed_count=1, failed_count=2)
    _run(factory, status="error", started_at=now - timedelta(days=4), error_count=1)
    _run(factory, status="cancelled", started_at=now - timedelta(days=5), blocked_count=1, skipped_count=1)
    _run(factory, status="interrupted", started_at=now - timedelta(days=6))
    _run(factory, status="running", started_at=now - timedelta(days=7))
    _run(factory, status="queued", started_at=now - timedelta(days=8))
    _run(
        factory,
        status="passed",
        started_at=now - timedelta(days=30) + timedelta(minutes=5),  # 窗口内边界
        passed_count=1,
    )
    _run(
        factory,
        status="failed",
        started_at=now - timedelta(days=30) - timedelta(minutes=5),  # 窗口外边界
        failed_count=1,
    )
    _run(factory, status="passed", started_at=None, passed_count=9)  # started_at 空：排除并计数
    _run(factory, status="passed", started_at=now - timedelta(days=40), passed_count=7)  # 窗口外

    _execution(factory, status="completed", started_at=now - timedelta(days=1), passed=4)
    _execution(factory, status="completed", started_at=now - timedelta(days=2), passed=2, skipped_stale=1)
    _execution(
        factory,
        status="failed",
        started_at=now - timedelta(days=3),
        passed=1,
        failed=3,
        skipped_stale=2,
        skipped_conflict=1,
    )
    _execution(factory, status="cancelled", started_at=now - timedelta(days=4))
    _execution(factory, status="running", started_at=now - timedelta(days=5))
    _execution(
        factory,
        status="completed",
        started_at=now - timedelta(days=30) + timedelta(minutes=5),  # 窗口内边界
        passed=1,
    )
    _execution(
        factory,
        status="completed",
        started_at=now - timedelta(days=30) - timedelta(minutes=5),  # 窗口外边界
        passed=5,
    )
    _execution(factory, status="completed", started_at=None, passed=6)  # started_at 空：排除并计数
    _execution(factory, status="completed", started_at=now - timedelta(days=40), passed=6)  # 窗口外

    executions = _get_summary(c)["executions"]

    web = {
        "runs": 9,  # 窗口内 9 条（含 running/queued；边界内 1；空 started_at/窗口外不计）
        "terminal_runs": 7,
        "passed_runs": 3,
        "failed_runs": 2,  # E2E failed(1) + error(1)
        "error_runs": 1,
        "cancelled_runs": 1,
        "interrupted_runs": 1,
        "items_passed": 7,
        "items_failed": 3,
        "skipped": 2,  # blocked 1 + skipped 1
    }
    api = {
        "runs": 6,
        "terminal_runs": 5,
        "completed_runs": 3,
        "failed_runs": 1,
        "cancelled_runs": 1,
        "items_passed": 8,
        "items_failed": 3,
        "skipped": 4,  # skipped_stale 3 + skipped_conflict 1
    }
    run_level = {
        "runs": 15,
        "terminal": 12,
        "passed": 6,
        "failed": 3,
        "cancelled": 2,
        "interrupted": 1,
        "rate": 0.5,
        "denominator": "terminal_runs",
    }
    item_level = {
        "passed": 15,
        "failed": 6,
        "rate": 0.7143,  # 15 / 21
        "denominator": "passed+failed",
    }

    assert executions["web"] == web
    assert executions["api"] == api
    assert executions["run_level"] == run_level
    assert executions["item_level"] == item_level
    assert executions["excluded_no_started_at"] == 2  # E2E 1 + 接口 1

    # 口径不变量：
    # 1) cancelled/interrupted 入分母并单列，不并入「存在失败」
    assert run_level["terminal"] == (
        run_level["passed"] + run_level["failed"] + run_level["cancelled"] + run_level["interrupted"]
    )
    assert run_level["failed"] == web["failed_runs"] + api["failed_runs"]
    assert run_level["cancelled"] == web["cancelled_runs"] + api["cancelled_runs"]
    # 2) 接口 completed = passed 分子
    assert api["terminal_runs"] == api["completed_runs"] + api["failed_runs"] + api["cancelled_runs"]
    # 3) web 终态 = passed + failed + error + cancelled + interrupted
    assert web["terminal_runs"] == (
        web["passed_runs"] + web["failed_runs"] + web["cancelled_runs"] + web["interrupted_runs"]
    )
    # 4) 项级分母不含 skipped（skipped 不进 passed+failed）
    assert item_level["passed"] == web["items_passed"] + api["items_passed"]
    assert item_level["failed"] == web["items_failed"] + api["items_failed"]
    assert item_level["rate"] == round(
        item_level["passed"] / (item_level["passed"] + item_level["failed"]), 4
    )
    # 5) 只有 running 等非终态不进分母（runs 含 running/queued）
    assert web["runs"] - web["terminal_runs"] == 2
    assert api["runs"] - api["terminal_runs"] == 1

    # 与 /api/e2e/runs/stats 的 Web 域 run 级数字一致（同源同实现）
    stats = c.get("/api/e2e/runs/stats").json()
    assert stats["runs_30d"] == web["runs"]
    assert stats["terminal_30d"] == web["terminal_runs"]
    assert stats["passed_30d"] == web["passed_runs"]
    assert stats["pass_rate_30d"] == round(web["passed_runs"] / web["terminal_runs"], 4)


def test_stats_endpoint_consistent_with_summary_and_project_filter(client):
    c, factory = client
    now = datetime.utcnow()
    project_a = _project(factory, "项目A")
    project_b = _project(factory, "项目B")
    _scenario(factory, project_id=project_a, status="draft")
    _scenario(factory, project_id=project_b, status="draft")
    _scenario(factory, project_id=project_a, status="draft", deleted=True)  # 软删不计

    # 项目 A：passed/failed/error/cancelled/interrupted/running 各 1 + 窗口外 + 空 started_at
    _run(factory, project_id=project_a, status="passed", started_at=now - timedelta(days=1), passed_count=2)
    _run(factory, project_id=project_a, status="failed", started_at=now - timedelta(days=2), failed_count=1)
    _run(factory, project_id=project_a, status="error", started_at=now - timedelta(days=3), error_count=1)
    _run(factory, project_id=project_a, status="cancelled", started_at=now - timedelta(days=4))
    _run(factory, project_id=project_a, status="interrupted", started_at=now - timedelta(days=5))
    _run(factory, project_id=project_a, status="running", started_at=now - timedelta(days=6))
    _run(factory, project_id=project_a, status="passed", started_at=now - timedelta(days=40))
    _run(factory, project_id=project_a, status="passed", started_at=None)
    # 项目 B：2 条 passed
    _run(factory, project_id=project_b, status="passed", started_at=now - timedelta(days=1))
    _run(factory, project_id=project_b, status="passed", started_at=now - timedelta(days=2))
    # 未归属：1 条 failed
    _run(factory, status="failed", started_at=now - timedelta(days=1))

    summary = _get_summary(c)
    execs = summary["executions"]

    # 无接口执行时：run_level 与 /api/e2e/runs/stats（全部项目）逐字段一致
    stats_all = c.get("/api/e2e/runs/stats").json()
    assert set(stats_all.keys()) == {
        "project_id",
        "pending_review",
        "runs_30d",
        "terminal_30d",
        "passed_30d",
        "pass_rate_30d",
    }
    assert stats_all["project_id"] == 0
    assert stats_all["pending_review"] == 2 == summary["e2e"]["pending_review"]
    assert stats_all["runs_30d"] == 9 == execs["run_level"]["runs"] == execs["web"]["runs"]
    assert stats_all["terminal_30d"] == 8 == execs["run_level"]["terminal"] == execs["web"]["terminal_runs"]
    assert stats_all["passed_30d"] == 3 == execs["run_level"]["passed"] == execs["web"]["passed_runs"]
    assert stats_all["pass_rate_30d"] == 0.375 == execs["run_level"]["rate"] == round(3 / 8, 4)
    assert execs["web"]["failed_runs"] == 3  # failed 2（项目 A + 未归属）+ error 1
    assert execs["web"]["error_runs"] == 1
    assert execs["web"]["cancelled_runs"] == 1
    assert execs["web"]["interrupted_runs"] == 1
    assert execs["web"]["terminal_runs"] == (
        execs["web"]["passed_runs"]
        + execs["web"]["failed_runs"]
        + execs["web"]["cancelled_runs"]
        + execs["web"]["interrupted_runs"]
    )
    assert execs["api"]["runs"] == 0
    assert execs["excluded_no_started_at"] == 1
    assert summary["e2e"]["unassigned_runs"] == 1

    # 项目筛选语义保留：0=全部、N=该项目、-1=未归属
    stats_a = c.get("/api/e2e/runs/stats", params={"project_id": project_a}).json()
    assert stats_a["project_id"] == project_a
    assert stats_a["pending_review"] == 1
    assert (stats_a["runs_30d"], stats_a["terminal_30d"], stats_a["passed_30d"], stats_a["pass_rate_30d"]) == (
        6,
        5,
        1,
        0.2,
    )
    stats_b = c.get("/api/e2e/runs/stats", params={"project_id": project_b}).json()
    assert (stats_b["runs_30d"], stats_b["terminal_30d"], stats_b["passed_30d"], stats_b["pass_rate_30d"]) == (
        2,
        2,
        2,
        1.0,
    )
    stats_unassigned = c.get("/api/e2e/runs/stats", params={"project_id": -1}).json()
    assert stats_unassigned["project_id"] == -1
    assert (
        stats_unassigned["runs_30d"],
        stats_unassigned["terminal_30d"],
        stats_unassigned["passed_30d"],
        stats_unassigned["pass_rate_30d"],
    ) == (1, 1, 0, 0.0)


def test_rate_rounding_four_decimals(client):
    c, factory = client
    now = datetime.utcnow()
    _run(factory, status="passed", started_at=now - timedelta(days=1), passed_count=1)
    _run(factory, status="passed", started_at=now - timedelta(days=2), passed_count=1)
    _run(factory, status="failed", started_at=now - timedelta(days=3), failed_count=1)

    executions = _get_summary(c)["executions"]
    assert executions["run_level"]["rate"] == 0.6667  # 2/3 → 4 位小数
    assert executions["web"]["runs"] == 3
    assert executions["web"]["terminal_runs"] == 3
    # 项级：passed 2 / (passed 2 + failed 1) = 2/3
    assert executions["item_level"] == {
        "passed": 2,
        "failed": 1,
        "rate": 0.6667,
        "denominator": "passed+failed",
    }


def test_running_only_has_null_rates(client):
    c, factory = client
    now = datetime.utcnow()
    _run(factory, status="running", started_at=now - timedelta(minutes=10))
    _execution(factory, status="running", started_at=now - timedelta(minutes=5))

    executions = _get_summary(c)["executions"]
    assert executions["web"]["runs"] == 1
    assert executions["web"]["terminal_runs"] == 0
    assert executions["api"]["runs"] == 1
    assert executions["api"]["terminal_runs"] == 0
    assert executions["run_level"] == {
        "runs": 2,
        "terminal": 0,
        "passed": 0,
        "failed": 0,
        "cancelled": 0,
        "interrupted": 0,
        "rate": None,
        "denominator": "terminal_runs",
    }
    assert executions["item_level"] == {
        "passed": 0,
        "failed": 0,
        "rate": None,
        "denominator": "passed+failed",
    }


def test_execution_anomalies_all_time_grouping_covered_and_latest(client):
    """方案 71：全量异常判定——套件/单场景/接口项目分组、当前未解决、历史已覆盖（仅后续通过）、历史未覆盖、最新失败/通过。"""
    c, factory = client
    now = datetime.utcnow()
    project = _project(factory, "异常项目")
    suite_cover = _suite(factory, project_id=project, name="覆盖套件")
    suite_cancel = _suite(factory, project_id=project, name="取消套件")
    suite_current = _suite(factory, project_id=project, name="当前失败套件")
    suite_error = _suite(factory, project_id=project, name="异常套件")
    suite_old = _suite(factory, project_id=project, name="旧套件")
    suite_old_cover = _suite(factory, project_id=project, name="旧覆盖套件")

    # 套件 A：失败后被同套件后续通过覆盖（当前不未解决）
    _run(factory, project_id=project, suite_id=suite_cover, status="failed", started_at=now - timedelta(days=10), failed_count=2)
    covered_a = _run(factory, project_id=project, suite_id=suite_cover, status="failed", started_at=now - timedelta(days=5), failed_count=1)
    cover_pass = _run(factory, project_id=project, suite_id=suite_cover, status="passed", started_at=now - timedelta(days=2), passed_count=3)
    # 套件 B：两次失败后被取消（无后续通过 → 均不算已覆盖；最新终态非失败 → 非当前未解决）
    _run(factory, project_id=project, suite_id=suite_cancel, status="failed", started_at=now - timedelta(days=8), failed_count=1)
    _run(factory, project_id=project, suite_id=suite_cancel, status="failed", started_at=now - timedelta(days=6), failed_count=1)
    _run(factory, project_id=project, suite_id=suite_cancel, status="cancelled", started_at=now - timedelta(days=4))
    # 套件 C：连续失败（组内最新失败=当前未解决；更早失败未被通过覆盖，不得标「已覆盖」）
    _run(factory, project_id=project, suite_id=suite_current, status="failed", started_at=now - timedelta(days=9), failed_count=1)
    current_c = _run(factory, project_id=project, suite_id=suite_current, status="failed", started_at=now - timedelta(days=3), failed_count=2, error_count=1)
    # 套件 D：最新一次 error → 当前未解决，且是全量最新失败
    latest_error = _run(factory, project_id=project, suite_id=suite_error, status="error", started_at=now - timedelta(days=1), error_count=1)
    # 套件 E：40 天前失败后 39 天前通过 → 覆盖（不受 30 天窗口影响）
    _run(factory, project_id=project, suite_id=suite_old_cover, status="failed", started_at=now - timedelta(days=40), failed_count=1)
    _run(factory, project_id=project, suite_id=suite_old_cover, status="passed", started_at=now - timedelta(days=39), passed_count=1)
    # 套件 F：45 天前失败且无后续 → 仍属当前未解决（全量口径，不按 30 天窗口丢弃）
    old_failed = _run(factory, project_id=project, suite_id=suite_old, status="failed", started_at=now - timedelta(days=45), failed_count=1)

    # 无套件单场景：同场景后续通过 → 覆盖；不同场景失败 → 各自当前未解决；无场景快照 → 按 run 自身
    _run(factory, status="failed", started_at=now - timedelta(days=12), failed_count=1, scenario_snapshot=[{"scenario_id": 101}])
    _run(factory, status="passed", started_at=now - timedelta(days=11), passed_count=1, scenario_snapshot=[{"scenario_id": 101}])
    scenario_failed = _run(factory, status="failed", started_at=now - timedelta(days=10), failed_count=1, scenario_snapshot=[{"scenario_id": 102}])
    plain_failed = _run(factory, status="failed", started_at=now - timedelta(days=13), failed_count=1)

    # 接口执行：项目 P1 失败后被「completed 且无失败用例」覆盖；项目 P2 最新失败=当前未解决；项目 P3 失败后 completed 有用例失败（不算通过、不覆盖）
    p1 = _project(factory, "接口项目1")
    p2 = _project(factory, "接口项目2")
    p3 = _project(factory, "接口项目3")
    api_failed_covered = _execution(factory, project_id=p1, status="failed", started_at=now - timedelta(days=5), passed=1, failed=2)
    _execution(factory, project_id=p1, status="completed", started_at=now - timedelta(days=3), passed=2, failed=1)
    api_latest_pass = _execution(factory, project_id=p1, status="completed", started_at=now - timedelta(days=1), passed=3, failed=0)
    api_current = _execution(factory, project_id=p2, status="failed", started_at=now - timedelta(days=2), passed=0, failed=1)
    api_failed_not_covered = _execution(factory, project_id=p3, status="failed", started_at=now - timedelta(days=6), passed=1, failed=1)
    _execution(factory, project_id=p3, status="completed", started_at=now - timedelta(days=4), passed=1, failed=1)

    anomalies = _get_summary(c)["executions"]["anomalies"]
    web = anomalies["web"]
    api = anomalies["api"]

    # 当前未解决：套件 C/D/F + 单场景 102 + 无快照 run；不含套件 A/B/E、单场景 101
    unresolved_ids = [item["id"] for item in web["unresolved"]]
    assert unresolved_ids == [latest_error, current_c, scenario_failed, plain_failed, old_failed]
    assert [item["started_at"] for item in web["unresolved"]] == sorted(
        [item["started_at"] for item in web["unresolved"]], reverse=True
    )
    first = web["unresolved"][0]
    assert first["status"] == "error"
    assert first["suite_name"] == "异常套件" and first["project_name"] == "异常项目"
    assert first["error_count"] == 1 and first["failed_count"] == 0
    current_entry = next(item for item in web["unresolved"] if item["id"] == current_c)
    assert current_entry["failed_count"] == 2 and current_entry["error_count"] == 1  # 原始计数，不合并

    # 历史已覆盖：套件 A 的 covered_a、单场景 101 的失败、套件 E 的失败；套件 B/C 的旧失败未覆盖
    covered = set(web["covered_failed_ids"])
    assert covered_a in covered
    assert old_failed not in covered
    assert current_c not in covered
    assert all(old not in covered for old in (current_c, scenario_failed, plain_failed, old_failed))

    # 最新失败/通过（全量，按 started_at、id）
    assert web["latest_failed"]["id"] == latest_error
    assert web["latest_failed"]["covered"] is False
    assert web["latest_failed"]["suite_name"] == "异常套件"
    # 最近通过按 started_at 而非 id：覆盖套件 -2d 的通过晚于单场景 -11d 的通过
    assert web["latest_passed"]["id"] == cover_pass
    assert web["latest_passed"]["suite_name"] == "覆盖套件"

    # 接口：P2 当前未解决；P1 失败被后续干净通过覆盖；P3 completed 有失败不覆盖、也不算最近成功
    assert [item["id"] for item in api["unresolved"]] == [api_current]
    assert api["unresolved"][0]["project_name"] == "接口项目2"
    assert api_failed_covered in set(api["covered_failed_ids"])
    assert api_failed_not_covered not in set(api["covered_failed_ids"])
    assert api["latest_failed"]["id"] == api_current and api["latest_failed"]["covered"] is False
    assert api["latest_passed"]["id"] == api_latest_pass
    # completed 有用例失败不进入「当前未解决」，也不进入「最近成功」
    assert api_latest_pass not in {item["id"] for item in api["unresolved"]}


def test_anomalies_not_limited_by_feed_size_50(client):
    """方案 71：总 run 超过 50 条后，旧套件的当前未解决异常仍必须被识别（不得因列表 50 条截断而消失）。"""
    c, factory = client
    now = datetime.utcnow()
    project = _project(factory, "边界项目")
    old_suite = _suite(factory, project_id=project, name="旧未解决套件")
    old_failed = _run(factory, project_id=project, suite_id=old_suite, status="failed", started_at=now - timedelta(days=20), failed_count=1)
    new_suite = _suite(factory, project_id=project, name="新通过套件")
    for index in range(60):
        _run(factory, project_id=project, suite_id=new_suite, status="passed", started_at=now - timedelta(hours=index + 1), passed_count=1)

    anomalies = _get_summary(c)["executions"]["anomalies"]
    assert [item["id"] for item in anomalies["web"]["unresolved"]] == [old_failed]
    assert anomalies["web"]["latest_passed"]["suite_name"] == "新通过套件"
    assert anomalies["web"]["latest_failed"]["id"] == old_failed
    assert anomalies["web"]["latest_failed"]["covered"] is False
    assert old_failed not in set(anomalies["web"]["covered_failed_ids"])


# ---------------------------------------------------------------- projects


def test_projects_array_fields_same_source_as_projects_endpoint(client):
    c, factory = client
    project_old = _project(factory, "项目-旧")
    project_new = _project(factory, "项目-新")
    archived = _project(factory, "项目-归档", status="archived")
    _doc(factory, archived)  # 归档项目资产不进入 projects 数组

    doc = _doc(factory, project_new)
    _req(factory, project_new, doc, status="needs_review")  # 待复核（非失效）
    _req(factory, project_new, doc, status="needs_review", stale=True)  # 失效待复核
    _req(factory, project_new, doc, status="draft")
    _req(factory, project_new, doc, status="approved")
    _req(factory, project_new, doc, status="needs_review", deleted=True)  # 软删不计
    _point(factory, project_new, status="needs_review")
    _point(factory, project_new, status="needs_review", stale=True)
    _point(factory, project_new, status="draft")
    point = _point(factory, project_new, status="approved")
    _case(factory, project_new, point, status="needs_review")
    _case(factory, project_new, point, status="needs_review", stale=True)
    _case(factory, project_new, point, status="draft")
    _scenario(factory, project_id=project_new, status="draft")
    _scenario(factory, project_id=project_new, status="approved")
    _scenario(factory, project_id=project_new, status="draft", deleted=True)
    suite = _suite(factory, project_id=project_new, name="项目套件")
    _suite(factory, project_id=project_new, name="已删套件", deleted=True)

    web_started_old = _ago(days=5)
    web_started_latest = _ago(days=1)
    _run(factory, project_id=project_new, suite_id=suite, status="passed", started_at=web_started_old)
    latest_run = _run(factory, project_id=project_new, suite_id=suite, status="failed", started_at=web_started_latest)
    _run(factory, status="passed", started_at=_ago(hours=1))  # 未归属：不进项目行
    api_started_old = _ago(days=4)
    api_started_latest = _ago(hours=2)
    _execution(factory, project_id=project_new, status="completed", started_at=api_started_old, passed=1)
    latest_exec = _execution(factory, project_id=project_new, status="failed", started_at=api_started_latest, failed=1)
    _execution(factory, status="completed", started_at=_ago(hours=1))  # 未归属

    summary = _get_summary(c)
    rows = summary["projects"]
    assert [row["id"] for row in rows] == [project_new, project_old]  # 非归档 + id desc
    assert archived not in {row["id"] for row in rows}
    assert summary["assets"]["projects"] == {"total": 3, "active": 2}

    row_new = rows[0]
    assert row_new == {
        "id": project_new,
        "name": "项目-新",
        "status": "active",
        "documents": 1,
        "requirements": 4,
        "requirements_needs_review": 1,  # stale 的待复核不计入
        "requirements_stale": 1,
        "testpoints": 4,
        "testpoints_needs_review": 1,
        "testcases": 3,
        "testcases_needs_review": 1,
        "e2e_scenarios": 2,
        "e2e_scenarios_draft": 1,
        "e2e_suites": 1,
        "e2e_runs": 2,
        "executions": 2,
        "latest_web_run": {
            "id": latest_run,
            "status": "failed",
            "started_at": web_started_latest.replace(tzinfo=timezone.utc).isoformat(),
            "passed_count": 0,
            "failed_count": 0,
            "error_count": 0,
        },
        "latest_api_execution": {
            "id": latest_exec,
            "status": "failed",
            "started_at": api_started_latest.replace(tzinfo=timezone.utc).isoformat(),
            "passed": 0,
            "failed": 1,
        },
    }

    row_old = rows[1]
    assert row_old["id"] == project_old
    assert row_old["name"] == "项目-旧"
    assert row_old["status"] == "active"
    for key in (
        "documents",
        "requirements",
        "requirements_needs_review",
        "requirements_stale",
        "testpoints",
        "testpoints_needs_review",
        "testcases",
        "testcases_needs_review",
        "e2e_scenarios",
        "e2e_scenarios_draft",
        "e2e_suites",
        "e2e_runs",
        "executions",
    ):
        assert row_old[key] == 0, key
    assert row_old["latest_web_run"] is None
    assert row_old["latest_api_execution"] is None

    # 与 /projects（_project_brief + count provider）同源：总数与 E2E/执行计数逐项一致
    briefs = {item["id"]: item for item in c.get("/api/projects").json()["items"]}
    assert set(briefs.keys()) == {project_new, project_old}
    for row in rows:
        brief = briefs[row["id"]]
        for key in (
            "documents",
            "requirements",
            "testpoints",
            "testcases",
            "e2e_scenarios",
            "e2e_suites",
            "e2e_runs",
            "executions",
        ):
            assert row[key] == brief[key], key

    # 与 /projects/{id}/stats 同源
    stats = c.get(f"/api/projects/{project_new}/stats").json()
    for key in (
        "documents",
        "requirements",
        "testpoints",
        "testcases",
        "e2e_scenarios",
        "e2e_suites",
        "e2e_runs",
        "executions",
    ):
        assert row_new[key] == stats[key], key


# ---------------------------------------------------------------- /e2e/runs suite_name


RUN_LEGACY_KEYS = {
    "id",
    "project_id",
    "project_name",
    "project_status",
    "suite_id",
    "environment_id",
    "status",
    "trigger_type",
    "execution_mode",
    "config_snapshot",
    "total_count",
    "passed_count",
    "failed_count",
    "error_count",
    "blocked_count",
    "skipped_count",
    "runner_pid",
    "chromium_pid",
    "error_summary",
    "cancel_requested_at",
    "started_at",
    "finished_at",
    "duration_ms",
    "residue",
}


def test_run_list_includes_suite_name_additive(client):
    c, factory = client
    project = _project(factory, "套件项目")
    suite = _suite(factory, project_id=project, name="冒烟套件")
    deleted_suite = _suite(factory, project_id=project, name="历史已删套件", deleted=True)
    run_with_suite = _run(factory, project_id=project, suite_id=suite, status="passed", started_at=_ago(days=1))
    run_deleted_suite = _run(
        factory, project_id=project, suite_id=deleted_suite, status="failed", started_at=_ago(days=2)
    )
    run_without_suite = _run(factory, project_id=project, suite_id=None, status="passed", started_at=_ago(days=3))

    payload = c.get("/api/e2e/runs", params={"project_id": project}).json()
    assert payload["total"] == 3
    assert payload["page"] == 1
    assert payload["size"] == 20
    items = {item["id"]: item for item in payload["items"]}
    assert items[run_with_suite]["suite_name"] == "冒烟套件"
    # 历史 run 的套件即使已软删，名称仍可读（与已归档项目名保留一致）
    assert items[run_deleted_suite]["suite_name"] == "历史已删套件"
    assert items[run_without_suite]["suite_name"] is None

    # 加性：仅多 suite_name 一个键，其它既有字段/过滤行为不变
    for item in payload["items"]:
        assert set(item.keys()) == RUN_LEGACY_KEYS | {"suite_name"}
    assert items[run_with_suite]["project_name"] == "套件项目"
    assert items[run_with_suite]["project_status"] == "active"
    assert items[run_with_suite]["suite_id"] == suite
    assert items[run_with_suite]["residue"] is False
    assert c.get("/api/e2e/runs", params={"project_id": project, "status": "failed"}).json()["total"] == 1
    assert c.get("/api/e2e/runs").json()["total"] == 3


# ---------------------------------------------------------------- errors 独立降级


ERROR_CASES = [
    ("assets", "build_assets"),
    ("clarifications", "build_clarifications"),
    ("e2e", "build_e2e"),
    ("executions", "build_executions"),
    ("projects", "build_projects"),
]


@pytest.mark.parametrize("source,builder_name", ERROR_CASES)
def test_errors_isolated_per_source(client, monkeypatch, source, builder_name):
    c, factory = client
    _project(factory, "错误源项目")
    _scenario(factory, status="draft")
    _run(factory, status="passed", started_at=_ago(days=1))

    def boom(_db):
        raise RuntimeError(f"boom-{source}")

    monkeypatch.setattr(dashboard_service, builder_name, boom)

    response = c.get("/api/dashboard/summary")
    assert response.status_code == 200, response.text
    data = response.json()

    assert set(data.keys()) == TOP_KEYS
    assert data[source] is None, f"失败源 {source} 必须为 null，不得伪装成 0/空数组"
    assert data["errors"] == [{"source": source, "message": f"boom-{source}"}]
    # 其余源照常返回（不是 0 / 空数组占位）
    for other in ("assets", "clarifications", "e2e", "executions", "projects"):
        if other == source:
            continue
        assert data[other] is not None, f"{other} 不应受 {source} 失败影响"
    if source != "assets":
        assert data["assets"]["requirements"]["total"] == 0
    if source != "e2e":
        assert data["e2e"]["pending_review"] == 1
        assert data["e2e"]["scenarios_active"] == 1
    if source != "executions":
        assert data["executions"]["web"]["runs"] == 1
        assert data["executions"]["run_level"]["passed"] == 1
    if source != "projects":
        assert len(data["projects"]) == 1
        assert data["projects"][0]["name"] == "错误源项目"


def test_e2e_stats_dependency_failure_marks_e2e_and_executions(client, monkeypatch):
    """E2E 统计实现同时被 e2e（pending_review）与 executions（web/run_level）复用：
    它失败时两个源都显式降级并各自记错，assets/clarifications/projects 仍正常返回。"""
    c, factory = client
    _project(factory, "依赖失败项目1")
    project2 = _project(factory, "依赖失败项目2")
    _project(factory, "依赖失败项目3")
    _req(factory, project2, _doc(factory, project2))

    def boom(*_args, **_kwargs):
        raise RuntimeError("e2e stats down")

    monkeypatch.setattr(dashboard_service, "compute_e2e_run_stats", boom)

    response = c.get("/api/dashboard/summary")
    assert response.status_code == 200, response.text
    data = response.json()

    assert data["e2e"] is None
    assert data["executions"] is None
    assert data["errors"] == [
        {"source": "e2e", "message": "e2e stats down"},
        {"source": "executions", "message": "e2e stats down"},
    ]
    assert data["assets"]["projects"]["total"] == 3
    assert data["assets"]["requirements"]["total"] == 1
    assert data["clarifications"]["pending"] == 0
    assert len(data["projects"]) == 3
