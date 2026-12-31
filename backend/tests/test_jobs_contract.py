"""A1：任务接口（/api/jobs 试点）响应契约与行为测试。

本文件把「后端响应定义 → OpenAPI → 前端消费」串成可执行校验链：

1. 行为基线：在隔离 SQLite + 真实 FastAPI 应用下记录并固定成功/错误/历史状态响应；
   使用完整字段清单核对类型与可空性，允许未来兼容新增字段，不做脆弱的完整 JSON 快照。
2. 契约来源：`_job_brief` 返回 Pydantic `JobBrief`，四个试点路由声明 `response_model`
   与 404/409 错误模型；OpenAPI 暴露 JobBrief / JobRetryResponse / JobError。
3. 跨端：导出真实 OpenAPI，调用 `frontend/scripts/check-job-contract.mjs` 解析真实
   `frontend/src/api/jobs.ts`（TypeScript 类型），校验字段/必填性/类型/可空性。
4. 变异：删除必需字段、改变字段类型或可空性时校验必须失败；新增兼容字段必须通过。
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api import routes as routes_mod
from app.core import jobs as job_governance
from app.core.runtime_env import require_node_toolchain
from app.core.db import Base, get_db
from app.main import app
from app.models import AiJob, Document

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
JOBS_TS = FRONTEND_DIR / "src" / "api" / "jobs.ts"
CONTRACT_CHECKER = FRONTEND_DIR / "scripts" / "check-job-contract.mjs"

# 完整字段清单：字段 -> 期望的响应类型分类。新增兼容字段不属于失败；缺字段/错类型/错可空性必须失败。
JOB_BRIEF_FIELDS = {
    "id": "integer",
    "type": "string",
    "status": "string",
    "status_norm": "string",
    "stage": "nullable_string",
    "progress": "integer",
    "params": "object",
    "result": "object",
    "prompt_version": "string",
    "error": "string",
    "error_code": "nullable_string",
    "retry_count": "integer",
    "heartbeat_at": "nullable_datetime",
    "cancel_requested_at": "nullable_datetime",
    "created_at": "datetime",
    "updated_at": "nullable_datetime",
    "is_stalled": "boolean",
    "finished_at": "nullable_datetime",
}

DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$")


def _session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
def api():
    session_factory = _session_factory()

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


def _job_kwargs(**overrides):
    base = {
        "type": "point_gen",
        "status": "succeeded",
        "params": {"document_id": 1},
        "result": {"stage": "done"},
        "prompt_version": "prompt-v-test",
        "error": "",
        "progress": 100,
        "created_at": datetime(2025, 1, 2, 3, 4, 5, 123456),
        "updated_at": datetime(2025, 1, 2, 3, 4, 6, 654321),
        "finished_at": datetime(2025, 1, 2, 3, 4, 7),
        "heartbeat_at": None,
        "cancel_requested_at": None,
        "retry_count": 0,
        "error_code": None,
        "current_stage": None,
    }
    base.update(overrides)
    return base


def _add_job(session_factory, **overrides) -> int:
    db = session_factory()
    job = AiJob(**_job_kwargs(**overrides))
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()
    return job_id


def _assert_datetime_string(value: str) -> None:
    assert isinstance(value, str), value
    assert DATETIME_RE.match(value), f"日期必须是 UTC 无时区 ISO 字符串: {value!r}"
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is None


def _assert_kind(field: str, kind: str, value) -> None:
    if kind == "nullable_string":
        assert value is None or type(value) is str, f"{field}: 期望 string|null，实际 {type(value)}"
    elif kind == "nullable_datetime":
        assert value is None or isinstance(value, str), f"{field}: 期望 datetime|null"
        if value is not None:
            _assert_datetime_string(value)
    elif kind == "datetime":
        assert isinstance(value, str), f"{field}: 期望 datetime"
        _assert_datetime_string(value)
    elif kind == "integer":
        assert type(value) is int, f"{field}: 期望 integer，实际 {type(value)}"
    elif kind == "string":
        assert type(value) is str, f"{field}: 期望 string，实际 {type(value)}"
    elif kind == "object":
        assert type(value) is dict, f"{field}: 期望 object，实际 {type(value)}"
    elif kind == "boolean":
        assert type(value) is bool, f"{field}: 期望 boolean，实际 {type(value)}"
    else:  # pragma: no cover - 防止清单写错
        raise AssertionError(f"未知类型分类: {kind}")


def _assert_job_brief(payload: dict) -> dict:
    """完整字段清单兼容核对：必含字段逐一校验，额外兼容字段允许存在。"""
    assert isinstance(payload, dict)
    for field, kind in JOB_BRIEF_FIELDS.items():
        assert field in payload, f"响应缺少字段 {field}: {sorted(payload)}"
        _assert_kind(field, kind, payload[field])
    return payload


def _job_payload_for_model() -> dict:
    return {
        "id": 1,
        "type": "point_gen",
        "status": "succeeded",
        "status_norm": "completed",
        "stage": "done",
        "progress": 100,
        "params": {"document_id": 1},
        "result": {"stage": "done", "dynamic_key": [1, 2]},
        "prompt_version": "prompt-v-test",
        "error": "",
        "error_code": None,
        "retry_count": 0,
        "heartbeat_at": None,
        "cancel_requested_at": None,
        "created_at": "2025-01-02T03:04:05.123456",
        "updated_at": "2025-01-02T03:04:06.654321",
        "is_stalled": False,
        "finished_at": "2025-01-02T03:04:07",
    }


# ---------------------------------------------------------------------------
# 行为基线：真实成功响应、历史数据与可选字段
# ---------------------------------------------------------------------------


def test_job_brief_full_field_manifest_preserves_prompt_version_and_dynamic_fields(api):
    client, session_factory = api
    job_id = _add_job(
        session_factory,
        params={"document_id": 7, "nested": {"x": [1, 2]}, "flag": True},
        result={"stage": "reviewing", "done": 3, "total": 10, "future_dynamic": {"k": "v"}},
        prompt_version="2026-12-17.1",
        error_code="llm_partial",
        retry_count=2,
        heartbeat_at=datetime(2025, 2, 3, 4, 5, 6, 789012),
        cancel_requested_at=datetime(2025, 2, 3, 4, 5, 7, 890123),
        current_stage="starting",
    )

    response = client.get(f"/api/jobs/{job_id}")
    assert response.status_code == 200
    body = _assert_job_brief(response.json())

    assert body["id"] == job_id
    assert body["type"] == "point_gen"
    assert body["status"] == "succeeded"
    assert body["status_norm"] == "completed"
    # result.stage 优先于 current_stage（历史数据兜底）。
    assert body["stage"] == "reviewing"
    assert body["progress"] == 100
    assert body["params"] == {"document_id": 7, "nested": {"x": [1, 2]}, "flag": True}
    assert body["result"] == {"stage": "reviewing", "done": 3, "total": 10, "future_dynamic": {"k": "v"}}
    # 关键兼容点：prompt_version 曾不在前端类型中，但后端一直返回，不能被 response_model 过滤。
    assert body["prompt_version"] == "2026-12-17.1"
    assert body["error"] == ""
    assert body["error_code"] == "llm_partial"
    assert body["retry_count"] == 2
    assert body["heartbeat_at"] == "2025-02-03T04:05:06.789012"
    assert body["cancel_requested_at"] == "2025-02-03T04:05:07.890123"
    assert body["created_at"] == "2025-01-02T03:04:05.123456"
    assert body["updated_at"] == "2025-01-02T03:04:06.654321"
    assert body["finished_at"] == "2025-01-02T03:04:07"
    assert body["is_stalled"] is False


def test_historical_statuses_and_status_norm_semantics(api):
    client, session_factory = api
    old = datetime(2025, 1, 2, 3, 4, 5)
    statuses = [
        ("queued", "pending", None),
        ("succeeded", "completed", old),
        ("partial_succeeded", "partial_success", old),
        ("failed", "failed", old),
        ("cancelled", "cancelled", old),
        ("completed", "completed", old),
        ("mystery_legacy", "mystery_legacy", old),
        ("stalled", "stalled", old),
    ]
    ids = {}
    for status, _, finished_at in statuses:
        ids[status] = _add_job(
            session_factory,
            status=status,
            finished_at=finished_at,
            params={"document_id": 1},
            result={},
            current_stage="legacy_stage",
        )

    response = client.get("/api/jobs?limit=50")
    assert response.status_code == 200
    rows = response.json()
    assert len(rows) == len(statuses)
    by_status = {row["status"]: _assert_job_brief(row) for row in rows}
    for raw, expected_norm, _ in statuses:
        row = by_status[raw]
        assert row["status"] == raw  # 旧值原样保留
        assert row["status_norm"] == expected_norm
        assert row["is_stalled"] is False
        assert row["stage"] == "legacy_stage"  # result 无 stage 时回退 current_stage

    # 运行中且心跳超时（本进程无线程）→ 旧 status 保持 running，is_stalled=true；不是 status_norm=stalled。
    stale_id = _add_job(
        session_factory,
        status="running",
        result={},
        current_stage=None,
        heartbeat_at=datetime.utcnow() - timedelta(minutes=30),
        updated_at=datetime.utcnow() - timedelta(minutes=30),
        finished_at=None,
    )
    stale = client.get(f"/api/jobs/{stale_id}").json()
    _assert_job_brief(stale)
    assert stale["status"] == "running"
    assert stale["status_norm"] == "running"
    assert stale["is_stalled"] is True
    assert stale["stage"] is None

    fresh_id = _add_job(
        session_factory,
        status="running",
        heartbeat_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        finished_at=None,
    )
    fresh = client.get(f"/api/jobs/{fresh_id}").json()
    _assert_job_brief(fresh)
    assert fresh["status_norm"] == "running"
    assert fresh["is_stalled"] is False


def test_optional_nullable_fields_and_null_retry_count(api):
    client, session_factory = api
    job_id = _add_job(
        session_factory,
        status="queued",
        params={"document_id": 3},
        result={},
        prompt_version="",
        error="",
        progress=0,
        retry_count=None,
        error_code=None,
        heartbeat_at=None,
        cancel_requested_at=None,
        finished_at=None,
        current_stage=None,
    )
    # 模拟历史行的 updated_at=NULL（SQLAlchemy 默认值会填充，需显式置空以覆盖可空分支）。
    db = session_factory()
    db.execute(text("UPDATE ai_job SET updated_at = NULL WHERE id = :id"), {"id": job_id})
    db.commit()
    db.close()

    response = client.get(f"/api/jobs/{job_id}")
    assert response.status_code == 200
    body = _assert_job_brief(response.json())
    assert body["status"] == "queued"
    assert body["status_norm"] == "pending"
    assert body["stage"] is None
    assert body["prompt_version"] == ""
    assert body["error"] == ""
    assert body["error_code"] is None
    assert body["retry_count"] == 0  # 历史 NULL 归一为 0
    assert body["heartbeat_at"] is None
    assert body["cancel_requested_at"] is None
    assert body["updated_at"] is None
    assert body["finished_at"] is None
    assert body["params"] == {"document_id": 3}
    assert body["result"] == {}


def test_list_jobs_empty_returns_array(api):
    client, _session_factory = api
    response = client.get("/api/jobs")
    assert response.status_code == 200
    assert response.json() == []


def test_list_jobs_order_and_limit_clamping(api):
    client, session_factory = api
    ids = [_add_job(session_factory, params={"document_id": i}) for i in range(3)]
    assert ids == sorted(ids)

    rows = client.get("/api/jobs").json()
    assert [row["id"] for row in rows] == list(reversed(ids))
    assert [_assert_job_brief(row)["id"] for row in rows] == list(reversed(ids))

    assert [row["id"] for row in client.get("/api/jobs?limit=2").json()] == list(reversed(ids))[:2]
    assert len(client.get("/api/jobs?limit=0").json()) == 1
    assert len(client.get("/api/jobs?limit=-5").json()) == 1
    assert len(client.get("/api/jobs?limit=999").json()) == 3


def test_list_jobs_upper_limit_and_default_limit(api):
    client, session_factory = api
    db = session_factory()
    db.add_all(
        [
            AiJob(type="point_gen", status="succeeded", params={"i": i}, result={}, prompt_version="", error="")
            for i in range(201)
        ]
    )
    db.commit()
    db.close()

    default_rows = client.get("/api/jobs").json()
    assert len(default_rows) == 20
    clamped_rows = client.get("/api/jobs?limit=999").json()
    assert len(clamped_rows) == 200
    assert clamped_rows[0]["id"] > clamped_rows[-1]["id"]
    assert all(_assert_job_brief(row) for row in clamped_rows[:2])


# ---------------------------------------------------------------------------
# 错误响应与非允许状态操作
# ---------------------------------------------------------------------------


def test_not_found_and_validation_error_contract(api):
    client, _session_factory = api

    for method, path in [
        ("get", "/api/jobs/999999"),
        ("post", "/api/jobs/999999/cancel"),
        ("post", "/api/jobs/999999/retry"),
    ]:
        response = getattr(client, method)(path)
        assert response.status_code == 404
        assert response.json() == {"detail": "job not found"}

    bad_path = client.get("/api/jobs/not-an-int")
    assert bad_path.status_code == 422
    assert isinstance(bad_path.json().get("detail"), list)
    assert bad_path.json()["detail"][0]["loc"] == ["path", "job_id"]

    bad_limit = client.get("/api/jobs?limit=abc")
    assert bad_limit.status_code == 422
    assert isinstance(bad_limit.json().get("detail"), list)
    assert bad_limit.json()["detail"][0]["loc"] == ["query", "limit"]


def test_cancel_endpoint_states_idempotency_and_response_contract(api):
    client, session_factory = api
    now = datetime.utcnow()
    job_id = _add_job(
        session_factory,
        status="running",
        heartbeat_at=now,
        updated_at=now,
        finished_at=None,
        prompt_version="cancel-v1",
    )

    first = client.post(f"/api/jobs/{job_id}/cancel")
    assert first.status_code == 200
    first_body = _assert_job_brief(first.json())
    assert first_body["id"] == job_id
    assert first_body["status"] == "running"
    assert first_body["status_norm"] == "running"
    assert first_body["prompt_version"] == "cancel-v1"
    assert first_body["cancel_requested_at"] is not None
    assert first_body["finished_at"] is None

    # 取消是设置协作标志：重复请求保持已记录时间，不报错、不改终态。
    second = client.post(f"/api/jobs/{job_id}/cancel")
    assert second.status_code == 200
    assert _assert_job_brief(second.json())["cancel_requested_at"] == first_body["cancel_requested_at"]

    db = session_factory()
    running = db.get(AiJob, job_id)
    running.status = "failed"
    running.finished_at = datetime.utcnow()
    db.commit()
    db.close()

    conflict = client.post(f"/api/jobs/{job_id}/cancel")
    assert conflict.status_code == 409
    assert conflict.json() == {"detail": "任务不在运行中（status=failed），无法取消"}


@pytest.mark.parametrize(
    "status,expected",
    [
        ("succeeded", "任务不在运行中（status=succeeded），无法取消"),
        ("partial_succeeded", "任务不在运行中（status=partial_succeeded），无法取消"),
        ("cancelled", "任务不在运行中（status=cancelled），无法取消"),
        ("queued", "任务不在运行中（status=queued），无法取消"),
        ("stalled", "任务不在运行中（status=stalled），无法取消"),
    ],
)
def test_cancel_rejects_non_running_statuses(api, status, expected):
    client, session_factory = api
    job_id = _add_job(session_factory, status=status, finished_at=datetime(2025, 1, 2, 3, 4, 5))
    response = client.post(f"/api/jobs/{job_id}/cancel")
    assert response.status_code == 409
    assert response.json() == {"detail": expected}


def test_retry_created_and_reused_response_contract(api, monkeypatch):
    client, session_factory = api
    started: list[tuple[int, object]] = []

    def fake_start(job, target, args=(), kwargs=None):
        started.append((job.id, target))

    monkeypatch.setattr(job_governance, "start_background_thread", fake_start)

    old_id = _add_job(
        session_factory,
        type="point_gen",
        status="failed",
        params={"document_id": 5, "use_llm": False},
        resource_type="document",
        resource_id=5,
        input_fingerprint="fp-retry-contract",
        config_snapshot={"note": "snapshot"},
        prompt_version="retry-prompt-v1",
        retry_count=0,
        error="boom",
        error_code="llm_failed",
        finished_at=datetime(2025, 1, 2, 3, 4, 5),
    )

    created = client.post(f"/api/jobs/{old_id}/retry")
    assert created.status_code == 200
    body = created.json()
    # 新建重试保持历史响应键集合：不凭空新增 reused=false。
    assert set(body) == {"job_id", "status", "retry_of"}
    assert body["status"] == "running"
    assert body["retry_of"] == old_id
    assert isinstance(body["job_id"], int) and body["job_id"] != old_id
    assert [job_id for job_id, _ in started] == [body["job_id"]]

    db = session_factory()
    new_job = db.get(AiJob, body["job_id"])
    assert new_job.retry_count == 1
    assert new_job.status == "running"
    assert new_job.type == "point_gen"
    assert new_job.params == {"document_id": 5, "use_llm": False}
    assert new_job.resource_type == "document" and new_job.resource_id == 5
    assert new_job.input_fingerprint == "fp-retry-contract"
    assert new_job.config_snapshot == {"note": "snapshot"}
    assert new_job.prompt_version == "retry-prompt-v1"
    assert new_job.error == "" and new_job.error_code is None
    db.close()

    # 幂等复用活跃重试：沿用既有语义，返回 reused=true 与同一 job_id，不重复启动线程。
    reused = client.post(f"/api/jobs/{old_id}/retry")
    assert reused.status_code == 200
    reused_body = reused.json()
    assert reused_body == {"job_id": body["job_id"], "status": "running", "retry_of": old_id, "reused": True}
    assert [job_id for job_id, _ in started] == [body["job_id"]]


def test_retry_guards_running_succeeded_limit_and_missing(api, monkeypatch):
    client, session_factory = api
    started: list[int] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append(job.id),
    )

    running_id = _add_job(
        session_factory,
        status="running",
        heartbeat_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
        finished_at=None,
    )
    running = client.post(f"/api/jobs/{running_id}/retry")
    assert running.status_code == 409
    assert running.json() == {"detail": "任务仍在运行，无法重试"}

    succeeded_id = _add_job(session_factory, status="succeeded", finished_at=datetime(2025, 1, 2, 3, 4, 5))
    succeeded = client.post(f"/api/jobs/{succeeded_id}/retry")
    assert succeeded.status_code == 409
    assert succeeded.json() == {"detail": "当前状态（succeeded）不支持重试"}

    queued_id = _add_job(session_factory, status="queued", finished_at=None)
    queued = client.post(f"/api/jobs/{queued_id}/retry")
    assert queued.status_code == 409
    assert queued.json() == {"detail": "当前状态（queued）不支持重试"}

    maxed_id = _add_job(
        session_factory,
        status="failed",
        retry_count=settings_max_retries(),
        finished_at=datetime(2025, 1, 2, 3, 4, 5),
    )
    maxed = client.post(f"/api/jobs/{maxed_id}/retry")
    assert maxed.status_code == 409
    assert maxed.json() == {"detail": f"已达最大重试次数（{settings_max_retries()}）"}

    assert started == []

    missing = client.post("/api/jobs/999999/retry")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "job not found"}


def settings_max_retries() -> int:
    from app.core.config import settings

    return settings.job_max_retries


def test_retry_accepts_cancelled_and_partial_succeeded(api, monkeypatch):
    client, session_factory = api
    started: list[int] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append(job.id),
    )
    for status in ("cancelled", "partial_succeeded"):
        old_id = _add_job(
            session_factory,
            status=status,
            retry_count=0,
            finished_at=datetime(2025, 1, 2, 3, 4, 5),
            type="consistency_review",
            params={"document_id": 8},
        )
        response = client.post(f"/api/jobs/{old_id}/retry")
        assert response.status_code == 200, (status, response.text)
        body = response.json()
        assert set(body) == {"job_id", "status", "retry_of"}
        assert body["retry_of"] == old_id and body["status"] == "running"
        db = session_factory()
        assert db.get(AiJob, body["job_id"]).retry_count == 1
        db.close()
    assert len(started) == 2


def test_retry_stalled_running_job_marks_old_failed_then_creates_retry(api, monkeypatch):
    client, session_factory = api
    started: list[int] = []
    monkeypatch.setattr(
        job_governance,
        "start_background_thread",
        lambda job, target, args=(), kwargs=None: started.append(job.id),
    )
    stale_id = _add_job(
        session_factory,
        type="ambiguity_review",
        status="running",
        params={"document_id": 6},
        result={},
        retry_count=0,
        heartbeat_at=datetime.utcnow() - timedelta(minutes=30),
        updated_at=datetime.utcnow() - timedelta(minutes=30),
        finished_at=None,
    )
    assert client.get(f"/api/jobs/{stale_id}").json()["is_stalled"] is True

    response = client.post(f"/api/jobs/{stale_id}/retry")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"job_id", "status", "retry_of"}
    assert body["retry_of"] == stale_id

    db = session_factory()
    old = db.get(AiJob, stale_id)
    assert old.status == "failed"
    assert old.error_code == "stalled"
    assert "中断" in old.error
    assert old.finished_at is not None
    new_job = db.get(AiJob, body["job_id"])
    assert new_job.status == "running" and new_job.retry_count == 1
    db.close()
    assert started == [body["job_id"]]


# ---------------------------------------------------------------------------
# 后端契约定义 / OpenAPI / response_model 行为
# ---------------------------------------------------------------------------


def test_job_contract_models_reject_drift_and_allow_additive_fields():
    from app.schemas.jobs import JobBrief, JobError, JobRetryResponse

    payload = _job_payload_for_model()
    assert set(JobBrief.model_fields) == set(JOB_BRIEF_FIELDS)
    assert all(field.is_required() for field in JobBrief.model_fields.values())

    parsed = JobBrief.model_validate(payload)
    assert parsed.model_dump()["prompt_version"] == "prompt-v-test"
    assert parsed.model_dump()["params"] == {"document_id": 1}

    # 删除必需字段必须失败（避免 response_model 漏字段后仍静默通过）。
    for missing in ("prompt_version", "progress", "status_norm", "is_stalled"):
        broken = copy.deepcopy(payload)
        broken.pop(missing)
        with pytest.raises(ValidationError):
            JobBrief.model_validate(broken)

    # 改变字段类型或破坏可空性必须失败。
    for field, value in [
        ("progress", "100"),
        ("prompt_version", 123),
        ("stage", 123),
        ("is_stalled", "false"),
        ("params", ["not", "an", "object"]),
    ]:
        broken = copy.deepcopy(payload)
        broken[field] = value
        with pytest.raises(ValidationError, match=field):
            JobBrief.model_validate(broken)

    # 合理新增兼容字段：允许并保留，不无故失败。
    additive = {**payload, "future_compatible_field": {"enabled": True}}
    parsed_additive = JobBrief.model_validate(additive)
    assert parsed_additive.model_dump()["future_compatible_field"] == {"enabled": True}
    assert JobBrief.model_json_schema().get("additionalProperties") is True

    retry = JobRetryResponse.model_validate({"job_id": 2, "status": "running", "retry_of": 1})
    assert retry.reused is False
    assert set(JobRetryResponse.model_fields) == {"job_id", "status", "retry_of", "reused"}
    assert JobRetryResponse.model_fields["reused"].is_required() is False
    assert JobRetryResponse.model_validate({"job_id": 2, "status": "running", "retry_of": 1, "reused": True}).reused is True
    assert JobRetryResponse.model_validate(
        {"job_id": 2, "status": "running", "retry_of": 1, "future": 1}
    ).model_dump()["future"] == 1

    error = JobError.model_validate({"detail": "job not found"})
    assert error.detail == "job not found"
    assert JobError.model_fields["detail"].is_required() is True


def test_job_brief_returns_model_and_response_model_preserves_additive_fields(api, monkeypatch):
    client, session_factory = api
    from app.schemas.jobs import JobBrief

    job_id = _add_job(session_factory, prompt_version="model-source-v1")
    db = session_factory()
    model = routes_mod._job_brief(db.get(AiJob, job_id))
    db.close()
    assert isinstance(model, JobBrief)
    assert model.prompt_version == "model-source-v1"

    original = routes_mod._job_brief

    def with_future_field(job):
        brief = original(job)
        data = brief.model_dump() if hasattr(brief, "model_dump") else dict(brief)
        data["future_compatible_field"] = {"enabled": True}
        return data

    monkeypatch.setattr(routes_mod, "_job_brief", with_future_field)
    response = client.get(f"/api/jobs/{job_id}")
    assert response.status_code == 200
    body = _assert_job_brief(response.json())
    assert body["prompt_version"] == "model-source-v1"
    assert body["future_compatible_field"] == {"enabled": True}


def test_openapi_exposes_job_response_contracts():
    spec = app.openapi()
    schemas = spec["components"]["schemas"]

    brief = schemas["JobBrief"]
    assert set(brief["required"]) == set(JOB_BRIEF_FIELDS)
    assert set(JOB_BRIEF_FIELDS).issubset(brief["properties"])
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
            raise AssertionError(f"未覆盖的 anyOf 契约: {schema}")
        if schema.get("type") == "string" and schema.get("format") == "date-time":
            return "datetime"
        mapping = {
            "integer": "integer",
            "string": "string",
            "boolean": "boolean",
            "object": "object",
        }
        kind = mapping.get(schema.get("type"))
        assert kind is not None, schema
        return kind

    for field, expected in JOB_BRIEF_FIELDS.items():
        assert openapi_kind(brief["properties"][field]) == expected, field

    retry = schemas["JobRetryResponse"]
    assert set(retry["required"]) == {"job_id", "status", "retry_of"}
    assert retry["properties"]["job_id"]["type"] == "integer"
    assert retry["properties"]["status"]["type"] == "string"
    assert retry["properties"]["retry_of"]["type"] == "integer"
    assert retry["properties"]["reused"]["type"] == "boolean"
    assert "reused" not in retry["required"]
    assert retry.get("additionalProperties") is True

    error = schemas["JobError"]
    assert error["required"] == ["detail"]
    assert error["properties"]["detail"]["type"] == "string"

    paths = spec["paths"]

    def ok_schema(path: str, method: str) -> dict:
        return paths[path][method]["responses"]["200"]["content"]["application/json"]["schema"]

    def error_refs(path: str, method: str) -> dict:
        responses = paths[path][method]["responses"]
        return {
            code: responses[code]["content"]["application/json"]["schema"].get("$ref")
            for code in ("404", "409")
            if code in responses
        }

    list_schema = ok_schema("/api/jobs", "get")
    assert list_schema["type"] == "array"
    assert list_schema["items"] == {"$ref": "#/components/schemas/JobBrief"}
    assert ok_schema("/api/jobs/{job_id}", "get") == {"$ref": "#/components/schemas/JobBrief"}
    assert ok_schema("/api/jobs/{job_id}/cancel", "post") == {"$ref": "#/components/schemas/JobBrief"}
    assert ok_schema("/api/jobs/{job_id}/retry", "post") == {"$ref": "#/components/schemas/JobRetryResponse"}

    # 错误响应也进入 OpenAPI；422 仍由 FastAPI 自动生成。
    assert error_refs("/api/jobs/{job_id}", "get") == {"404": "#/components/schemas/JobError"}
    assert error_refs("/api/jobs/{job_id}/cancel", "post") == {
        "404": "#/components/schemas/JobError",
        "409": "#/components/schemas/JobError",
    }
    assert error_refs("/api/jobs/{job_id}/retry", "post") == {
        "404": "#/components/schemas/JobError",
        "409": "#/components/schemas/JobError",
    }
    for path, method in [
        ("/api/jobs", "get"),
        ("/api/jobs/{job_id}", "get"),
        ("/api/jobs/{job_id}/cancel", "post"),
        ("/api/jobs/{job_id}/retry", "post"),
    ]:
        assert "422" in paths[path][method]["responses"], (path, method)


def test_analyze_status_job_brief_reuse_unchanged(api):
    """_job_brief 的另一调用点：文档分析状态里的 job 仍返回完整契约与相同序列化。"""
    client, session_factory = api
    db = session_factory()
    document = Document(name="prd.md", fmt="markdown", content_hash="hash-a1", raw="需求正文", doc_type="md")
    db.add(document)
    db.commit()
    doc_id = document.id
    now = datetime.utcnow()
    job = AiJob(
        type="requirement_analysis",
        status="running",
        params={"document_id": doc_id},
        result={"stage": "extracting", "done": 1, "total": 3},
        prompt_version="analysis-v1",
        error="",
        progress=33,
        heartbeat_at=now,
        updated_at=now,
        created_at=datetime(2025, 1, 2, 3, 4, 5, 123456),
        finished_at=None,
    )
    db.add(job)
    db.commit()
    job_id = job.id
    db.close()

    response = client.get(f"/api/documents/{doc_id}/analyze/status")
    assert response.status_code == 200
    body = response.json()
    assert body["is_stalled"] is False
    assert body["checkpoints"] == {"total": 0, "succeeded": 0, "failed": 0}
    brief = _assert_job_brief(body["job"])
    assert brief["id"] == job_id
    assert brief["prompt_version"] == "analysis-v1"
    assert brief["stage"] == "extracting"
    assert brief["created_at"] == "2025-01-02T03:04:05.123456"


# ---------------------------------------------------------------------------
# 跨端校验链：Pydantic → OpenAPI → 真实 frontend/src/api/jobs.ts
# ---------------------------------------------------------------------------


def _node() -> str:
    # 显式运行环境前置：Node 缺失/低于 20.11/不在支持范围时给出当前版本、解析路径、最低要求与解决办法。
    return require_node_toolchain()


def _run_contract_check(openapi: dict, tmp_path: Path, name: str) -> subprocess.CompletedProcess:
    assert CONTRACT_CHECKER.is_file(), f"缺少跨端校验脚本: {CONTRACT_CHECKER}"
    spec_file = tmp_path / f"{name}.openapi.json"
    spec_file.write_text(json.dumps(openapi, ensure_ascii=False), encoding="utf-8")
    return subprocess.run(
        [_node(), str(CONTRACT_CHECKER), "--openapi", str(spec_file), "--source", str(JOBS_TS)],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        timeout=60,
    )


def _check_output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout}\n{result.stderr}".strip()


def _ts_interface_fields(source: str, name: str) -> set[str]:
    match = re.search(rf"export\s+interface\s+{re.escape(name)}\s*\{{(?P<body>.*?)\n\}}", source, re.DOTALL)
    assert match, f"frontend/src/api/jobs.ts 缺少 export interface {name}"
    body = re.sub(r"/\*.*?\*/", "", match.group("body"), flags=re.DOTALL)
    body = re.sub(r"//[^\n]*", "", body)
    return set(re.findall(r"^\s*([A-Za-z_$][\w$]*)\s*\??\s*:", body, re.MULTILINE))


def test_frontend_job_interface_declares_all_pilot_fields():
    """前端单方面删字段也必须被发现；允许后端未来新增兼容字段而不要求前端立即声明。"""
    source = JOBS_TS.read_text(encoding="utf-8")
    missing = set(JOB_BRIEF_FIELDS) - _ts_interface_fields(source, "Job")
    assert not missing, f"前端 Job 接口缺少试点契约必需字段: {sorted(missing)}"
    # reused 是可选字段，Node 跨端规则允许后端可选新增；这里补基线声明，防止前端静默删掉。
    retry_fields = _ts_interface_fields(source, "JobRetryResponse")
    missing_retry = {"job_id", "status", "retry_of", "reused"} - retry_fields
    assert not missing_retry, f"前端 JobRetryResponse 缺少试点契约字段: {sorted(missing_retry)}"


@pytest.mark.node_contract
def test_cross_end_contract_checker_accepts_real_openapi(tmp_path):
    result = _run_contract_check(app.openapi(), tmp_path, "real")
    assert result.returncode == 0, _check_output(result)
    output = _check_output(result)
    assert "JobBrief" in output and "JobRetryResponse" in output


@pytest.mark.node_contract
def test_cross_end_contract_checker_detects_removed_required_field(tmp_path):
    spec = copy.deepcopy(app.openapi())
    brief = spec["components"]["schemas"]["JobBrief"]
    brief["properties"].pop("prompt_version")
    brief["required"].remove("prompt_version")
    result = _run_contract_check(spec, tmp_path, "removed-field")
    assert result.returncode == 1, _check_output(result)
    assert "prompt_version" in _check_output(result)


@pytest.mark.node_contract
def test_cross_end_contract_checker_detects_requiredness_change(tmp_path):
    spec = copy.deepcopy(app.openapi())
    brief = spec["components"]["schemas"]["JobBrief"]
    brief["required"].remove("prompt_version")
    result = _run_contract_check(spec, tmp_path, "optional-field")
    assert result.returncode == 1, _check_output(result)
    assert "prompt_version" in _check_output(result)


@pytest.mark.node_contract
def test_cross_end_contract_checker_detects_type_change(tmp_path):
    spec = copy.deepcopy(app.openapi())
    spec["components"]["schemas"]["JobBrief"]["properties"]["progress"] = {"type": "string"}
    result = _run_contract_check(spec, tmp_path, "type-change")
    assert result.returncode == 1, _check_output(result)
    output = _check_output(result)
    assert "progress" in output


@pytest.mark.node_contract
def test_cross_end_contract_checker_detects_nullability_change(tmp_path):
    spec = copy.deepcopy(app.openapi())
    spec["components"]["schemas"]["JobBrief"]["properties"]["stage"] = {"type": "string"}
    result = _run_contract_check(spec, tmp_path, "nullability-change")
    assert result.returncode == 1, _check_output(result)
    assert "stage" in _check_output(result)


@pytest.mark.node_contract
def test_cross_end_contract_checker_allows_additive_backend_field(tmp_path):
    spec = copy.deepcopy(app.openapi())
    brief = spec["components"]["schemas"]["JobBrief"]
    brief["properties"]["future_compatible_field"] = {"type": "string"}
    brief["required"].append("future_compatible_field")
    result = _run_contract_check(spec, tmp_path, "additive-field")
    assert result.returncode == 0, _check_output(result)
