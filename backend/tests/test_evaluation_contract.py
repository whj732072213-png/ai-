"""A2-3A：评测中心核心 10 接口契约/行为/变异测试（与 A1/A2 契约测试同构）。

覆盖：
- 10 接口响应字段清单/类型/可空/嵌套/动态字段；空数据、历史记录、不同评测类型与指标组合；
- 同步/后台启动、失败、LLM 全不可用/部分降级、样本筛选分页、复核、prior_review、复测与 comparison；
- 公共核心承接：字段删除/类型/可空/必填性/枚举字面量/联合/嵌套/数组/$ref/API 返回/宽泛索引变异；
- 后端 live 兼容新增通过、基线字段漂移失败、错误定位；不真实调用 LLM、不写正式 DB/storage。

Golden/旧新响应兼容与浏览器回归见证据目录与 scripts 验证脚本；既有 P1 单列报告不修。
"""
from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core import runtime_env
from app.core.db import Base, get_db
from app.core.llm_client import LLMUnavailableError
from app.evaluation import service as evaluation_service
from app.main import app
from app.models import (
    ApiSpec,
    BusinessRule,
    Document,
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)
from app.schemas import EvaluationJudgeFinding, EvaluationJudgeResult

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
EVAL_CHECKER = FRONTEND_DIR / "scripts" / "check-evaluation-contract.mjs"
EVAL_CONTRACT = FRONTEND_DIR / "scripts" / "contracts" / "evaluations.openapi.json"
EVAL_SOURCE = FRONTEND_DIR / "src" / "api" / "evaluations.ts"
PACKAGE_JSON = FRONTEND_DIR / "package.json"

RUN_KEYS = [
    "id", "project_id", "name", "target_type", "source_type", "source_ref", "dataset_id", "dataset_version",
    "status", "config_snapshot", "context_frozen", "total_samples", "scope_total", "scope_truncated",
    "calibration_eligible", "completed_samples", "failed_samples", "skipped_samples", "metric_summary",
    "error_message", "created_at", "started_at", "finished_at", "progress",
]
REPORT_EXTRA_KEYS = [
    "issue_distribution", "not_applicable_reasons", "skipped_reasons", "sample_counts", "review_counts",
    "review_summary", "asset_status", "top_failed_issues", "quality_conclusion", "scope", "degraded",
    "degraded_message", "judge_calibration", "comparison", "regression_summary",
]
SAMPLE_KEYS = [
    "id", "run_id", "target_ref", "target_snapshot", "rule_results", "reference_results", "judge_results",
    "overall_status", "issue_codes", "human_review_status", "human_review_note", "human_review_minutes",
]
SAMPLE_LIST_KEYS = SAMPLE_KEYS + ["prior_review", "prior_review_compatible"]
SAMPLE_DETAIL_KEYS = SAMPLE_LIST_KEYS + ["evidence_context"]


class _DummyThread:
    created: list["_DummyThread"] = []

    def __init__(self, target=None, args=(), kwargs=None, **kw):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.started = False
        _DummyThread.created.append(self)

    def start(self):
        self.started = True


@pytest.fixture()
def env(monkeypatch):
    _DummyThread.created.clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    def _forbid(*_a, **_k):
        raise AssertionError("测试禁止真实 LLM 调用或后台执行线程")

    monkeypatch.setattr(evaluation_service, "threading", SimpleNamespace(Thread=_DummyThread))
    monkeypatch.setattr(evaluation_service, "run_evaluation", _forbid)
    monkeypatch.setattr(evaluation_service, "call_structured", _forbid)
    monkeypatch.setattr(evaluation_service, "llm_signature", lambda: {"model": "test-model", "prompt_version": "v1"})
    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), factory, monkeypatch
    finally:
        app.dependency_overrides.clear()


def _seed(factory, *, name="评测契约项目"):
    with factory() as db:
        project = Project(name=f"{name}-{id(factory)}")
        db.add(project)
        db.flush()
        doc = Document(
            project_id=project.id, name="评测依据.md", doc_type="markdown",
            raw="员工入职需主管审批。审批通过后才能创建员工账号。", content_hash="hash-a2-3a", version=1,
        )
        db.add(doc)
        db.flush()
        requirement = Requirement(
            project_id=project.id, document_id=doc.id, title="员工入职审批",
            description="审批通过后创建账号。", reasoning_type="explicit", review_status="draft",
            priority="P1", fingerprint=f"fp-{id(factory)}",
        )
        db.add(requirement)
        db.flush()
        rule = BusinessRule(
            requirement_id=requirement.id, name="审批通过后才能创建账号",
            description="审批通过后创建账号", is_explicit=True, needs_confirmation=False, stale=False,
        )
        db.add(rule)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=requirement.id, title="审批通过后创建账号",
            source="requirement", review_status="draft", priority="P1", expected_behavior="创建成功",
            rule_refs=[{"rule_id": rule.id, "name": rule.name, "explicit": True}],
            fingerprint=f"tp-{id(factory)}",
        )
        db.add(point)
        db.flush()
        cases = {
            "good": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="正常入职审批", steps=["打开页面", "提交申请", "审批通过"],
                expected_result="审批状态变为已提交并生成员工账号记录", case_type="functional", status="approved",
            ),
            "bad": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="缺少预期结果", steps=[], expected_result="",
                case_type="functional", status="approved",
            ),
            "vague": TestCase(
                project_id=project.id, requirement_id=requirement.id, test_point_id=point.id,
                name="预期模糊", steps=["打开"], expected_result="成功",
                case_type="functional", status="approved",
            ),
        }
        db.add_all(cases.values())
        db.commit()
        return {
            "project": project.id,
            "document": doc.id,
            "requirement": requirement.id,
            "rule": rule.id,
            "point": point.id,
            "cases": {name: case.id for name, case in cases.items()},
        }


def _seed_api(factory, project_id: int):
    with factory() as db:
        doc = db.query(Document).filter_by(project_id=project_id).first()
        spec = ApiSpec(
            document_id=doc.id, method="get", path="/v1/leave", operation_id="op-v1-leave",
            spec_hash="spec-a2-3a", params_schema={"type": "object", "properties": {}},
            request_body_schema=None,
            response_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
            security={},
        )
        db.add(spec)
        db.flush()
        point = TestPoint(
            project_id=project_id, api_spec_id=spec.id, requirement_id=None, title="接口点-入职审批",
            source="rule", review_status="draft", priority="P1", expected_behavior="返回 200",
            fingerprint=f"api-tp-{id(factory)}",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=project_id, test_point_id=point.id, name="接口入职审批", case_type="api",
            request={"method": "GET", "path": "/v1/leave", "path_params": {}, "query": {}, "headers": {}, "body": None},
            assertions=[{"type": "status_code", "expect": 200, "path": None}], status="approved",
        )
        db.add(case)
        db.commit()
        return {"spec": spec.id, "point": point.id, "case": case.id}


def _create(client, pid, case_ids, **extra):
    body = {
        "project_id": pid,
        "source_type": "manual_selection",
        "case_ids": case_ids,
        "name": "A2-3A 契约任务",
    }
    body.update(extra)
    created = client.post("/api/evaluations/runs", json=body)
    assert created.status_code == 200, created.text
    return created.json()


def _execute(client, run_id, wait=True):
    return client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true" if wait else "false"})


def _run(client, pid, case_ids, **extra):
    run = _create(client, pid, case_ids, **extra)
    executed = _execute(client, run["id"])
    assert executed.status_code == 200, executed.text
    assert executed.json() == {"ok": True, "run_id": run["id"], "status": "completed"}
    return run["id"], client.get(f"/api/evaluations/runs/{run['id']}").json()


def _assert_keys(payload: dict, keys: list[str], label: str) -> None:
    assert list(payload.keys()) == keys, f"{label} 键集合/顺序不符：{list(payload.keys())} != {keys}"


def _node() -> str:
    return runtime_env.require_node_toolchain()


def _run_checker(tmp_path, *, contract: Path | None = None, source: Path | None = None, openapi: dict | None = None):
    cmd = [_node(), str(EVAL_CHECKER)]
    if contract is not None:
        cmd += ["--contract", str(contract)]
    if source is not None:
        cmd += ["--source", str(source)]
    if openapi is not None:
        spec_path = tmp_path / "live.openapi.json"
        spec_path.write_text(json.dumps(openapi, ensure_ascii=False), encoding="utf-8")
        cmd += ["--openapi", str(spec_path)]
    return subprocess.run(cmd, cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60)


def _output(result: subprocess.CompletedProcess) -> str:
    return f"{result.stdout}\n{result.stderr}".strip()


# ---------------------------------------------------------------------------
# 响应契约：字段清单/嵌套/动态/空/历史
# ---------------------------------------------------------------------------


def test_core_endpoints_response_contract(env):
    client, factory, _ = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]

    created = _create(client, pid, [cases["good"], cases["bad"], cases["vague"]])
    _assert_keys(created, RUN_KEYS, "create run")
    run_id = created["id"]

    runs = client.get("/api/evaluations/runs", params={"page": 1, "size": 20})
    assert runs.status_code == 200, runs.text
    page = runs.json()
    _assert_keys(page, ["items", "total", "page", "size"], "runs page")
    assert page["total"] == 1 and page["page"] == 1 and page["size"] == 20
    _assert_keys(page["items"][0], RUN_KEYS, "runs item")

    detail = client.get(f"/api/evaluations/runs/{run_id}")
    assert detail.status_code == 200
    _assert_keys(detail.json(), RUN_KEYS, "run detail")
    assert detail.json()["status"] == "pending"
    assert detail.json()["context_frozen"] is True
    assert detail.json()["config_snapshot"]["metrics"]["structure_completeness"] is True

    # pending 报告（尚未执行）也保持完整 39 键；不能把完成/未完成混淆
    pending_report = client.get(f"/api/evaluations/runs/{run_id}/report")
    assert pending_report.status_code == 200
    report = pending_report.json()
    _assert_keys(report, RUN_KEYS + REPORT_EXTRA_KEYS, "pending report")
    assert report["quality_conclusion"]["code"] == "pending"
    assert report["quality_conclusion"]["label"] == "评测尚未执行"
    assert report["scope"] == {"matched": 3, "evaluated": 0, "truncated": False, "limit": 200}
    assert report["comparison"] is None
    assert report["degraded"] is False and report["degraded_message"] == ""

    # 同步执行成功 → completed，报告质量结论区分执行状态与实际质量（3 条含失败/待复核，不是通过）
    executed = _execute(client, run_id)
    assert executed.status_code == 200, executed.text
    assert executed.json() == {"ok": True, "run_id": run_id, "status": "completed"}
    executed_report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    _assert_keys(executed_report, RUN_KEYS + REPORT_EXTRA_KEYS, "executed report")
    assert executed_report["status"] == "completed"
    assert executed_report["quality_conclusion"]["code"] == "issues_found"
    assert executed_report["quality_conclusion"]["severity"] == "warning"
    assert "发现问题样本" in executed_report["quality_conclusion"]["label"]
    assert executed_report["sample_counts"]["failed"] >= 1
    assert executed_report["sample_counts"]["needs_review"] >= 1
    assert executed_report["sample_counts"]["passed"] >= 1
    assert executed_report["top_failed_issues"]
    assert set(executed_report["scope"]) == {"matched", "evaluated", "truncated", "limit"}
    assert executed_report["scope"]["evaluated"] == 3

    # 嵌套报告对象字段
    _assert_keys(executed_report["quality_conclusion"], ["code", "severity", "label", "text"], "quality_conclusion")
    _assert_keys(executed_report["review_summary"], ["pending", "reviewed", "confirmed_issues", "confirmed_clean", "needs_info", "ai_signals", "unreviewed_unknown"], "review_summary")
    _assert_keys(executed_report["regression_summary"], ["total", "confirmed", "draft", "dismissed", "last_status"], "regression_summary")
    _assert_keys(executed_report["judge_calibration"], ["reviewed", "eligible", "comparable", "unavailable", "excluded", "agree", "disagree", "target", "agreement_rate", "calibrated", "counts", "groups", "note"], "judge_calibration")
    assert executed_report["issue_distribution"]
    assert executed_report["sample_counts"]["passed"] >= 1
    assert executed_report["asset_status"]

    # 样本列表/详情/复核响应形状
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"size": 50})
    assert samples.status_code == 200, samples.text
    sample_page = samples.json()
    _assert_keys(sample_page, ["items", "total", "page", "size"], "samples page")
    assert sample_page["total"] == 3
    for item in sample_page["items"]:
        _assert_keys(item, SAMPLE_LIST_KEYS, "sample list item")
        assert "evidence_context" not in item
        if item["prior_review"]:
            _assert_keys(item["prior_review"], ["run_id", "status", "note"], "prior_review")

    failed_sample = next(item for item in sample_page["items"] if item["overall_status"] == "failed")
    sample_detail = client.get(f"/api/evaluations/runs/{run_id}/samples/{failed_sample['id']}")
    assert sample_detail.status_code == 200
    detail_payload = sample_detail.json()
    _assert_keys(detail_payload, SAMPLE_DETAIL_KEYS, "sample detail")
    evidence = detail_payload["evidence_context"]
    _assert_keys(evidence, ["frozen", "note", "documents", "requirements", "specs", "rules", "reference"], "evidence_context")
    assert evidence["frozen"] is True
    assert evidence["requirements"] and evidence["documents"] and evidence["rules"]
    _assert_keys(evidence["documents"][0], ["id", "name", "version", "content_hash", "excerpt", "excerpt_only"], "evidence document")
    _assert_keys(evidence["requirements"][0], ["id", "title", "description", "document_id", "document_version_id"], "evidence requirement")
    _assert_keys(evidence["rules"][0], ["id", "requirement_id", "name", "description"], "evidence rule")
    assert evidence["reference"] is None

    review = client.patch(
        f"/api/evaluations/runs/{run_id}/samples/{failed_sample['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "缺少预期结果，确认问题", "duration_minutes": 3},
    )
    assert review.status_code == 200, review.text
    _assert_keys(review.json(), SAMPLE_KEYS, "review response")
    assert review.json()["human_review_status"] == "confirmed_issue"
    assert review.json()["human_review_note"] == "缺少预期结果，确认问题"
    assert review.json()["human_review_minutes"] == 3
    detail_after = client.get(f"/api/evaluations/runs/{run_id}/samples/{failed_sample['id']}").json()
    _assert_keys(detail_after, SAMPLE_DETAIL_KEYS, "sample detail after review")
    assert detail_after["human_review_status"] == "confirmed_issue"
    refreshed = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    assert refreshed["review_counts"] == {"confirmed_issue": 1}
    assert refreshed["review_summary"]["reviewed"] == 1
    # 复核不改变样本规则结论/质量结论/正式资产
    assert detail_after["overall_status"] == "failed"
    assert refreshed["quality_conclusion"]["code"] == "issues_found"


def test_empty_overview_runs_and_error_contract(env):
    client, factory, _ = env
    overview = client.get("/api/evaluations/overview")
    assert overview.status_code == 200
    _assert_keys(overview.json(), ["total_runs", "total_samples", "latest_run"], "overview")
    assert overview.json() == {"total_runs": 0, "total_samples": 0, "latest_run": None}
    runs = client.get("/api/evaluations/runs").json()
    assert runs == {"items": [], "total": 0, "page": 1, "size": 20}

    for url in (
        "/api/evaluations/runs/999999",
        "/api/evaluations/runs/999999/report",
        "/api/evaluations/runs/999999/samples",
        "/api/evaluations/runs/999999/samples/1",
    ):
        resp = client.get(url)
        assert resp.status_code == 404, (url, resp.status_code, resp.text)
        _assert_keys(resp.json(), ["detail"], f"404 {url}")
        assert isinstance(resp.json()["detail"], str) and resp.json()["detail"]

    missing_review = client.patch(
        "/api/evaluations/runs/999999/samples/1/review", json={"human_review_status": "confirmed_issue"}
    )
    assert missing_review.status_code == 404 and isinstance(missing_review.json()["detail"], str)
    missing_execute = client.post("/api/evaluations/runs/999999/execute", params={"wait": "true"})
    assert missing_execute.status_code == 404 and isinstance(missing_execute.json()["detail"], str)
    missing_recheck = client.post("/api/evaluations/runs/999999/recheck", json={"dry_run": True})
    assert missing_recheck.status_code == 404 and isinstance(missing_recheck.json()["detail"], str)

    invalid = client.post("/api/evaluations/runs", json={"project_id": 999999, "source_type": "manual_selection", "case_ids": [1]})
    assert invalid.status_code == 400 and isinstance(invalid.json()["detail"], str)
    seeded = _seed(factory)
    _run(client, seeded["project"], [seeded["cases"]["good"]])
    bad_filter = client.get("/api/evaluations/runs/1/samples", params={"review_filter": "bogus"})
    assert bad_filter.status_code == 422 and isinstance(bad_filter.json()["detail"], list)


def test_historical_nullable_fields_and_extra_dynamic_preserved(env):
    client, factory, _ = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]
    run_id, _ = _run(client, pid, [cases["good"]])

    with factory() as db:
        run = db.get(EvaluationRun, run_id)
        run.source_type = None
        run.source_ref = None
        run.dataset_id = None
        run.dataset_version = None
        run.started_at = None
        run.finished_at = None
        run.config_snapshot = {**(run.config_snapshot or {}), "future_config_key": {"nested": ["保留"]}}
        run.metric_summary = {**(run.metric_summary or {}), "future_metric": {"value": 12.5, "mode": "dynamic"}}
        sample = db.query(EvaluationSampleResult).filter_by(run_id=run_id).first()
        sample.target_ref = None
        sample.rule_results = {**(sample.rule_results or {}), "future_rule": {"status": "passed", "meta": {"k": 1}}}
        sample.judge_results = {**(sample.judge_results or {}), "future_judge_key": "keep"}
        db.commit()
        sample_id = sample.id

    detail = client.get(f"/api/evaluations/runs/{run_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["source_type"] is None and detail.json()["started_at"] is None
    assert detail.json()["config_snapshot"]["future_config_key"] == {"nested": ["保留"]}
    assert detail.json()["metric_summary"]["future_metric"] == {"value": 12.5, "mode": "dynamic"}

    report = client.get(f"/api/evaluations/runs/{run_id}/report")
    assert report.status_code == 200, report.text
    assert report.json()["metric_summary"]["future_metric"] == {"value": 12.5, "mode": "dynamic"}
    assert report.json()["config_snapshot"]["future_config_key"] == {"nested": ["保留"]}

    samples = client.get(f"/api/evaluations/runs/{run_id}/samples").json()
    item = samples["items"][0]
    # target_ref 为空的历史页：prior 两键可缺省（exclude_unset），不注入默认键
    assert "prior_review" not in item and "prior_review_compatible" not in item
    assert item["target_ref"] is None
    assert item["rule_results"]["future_rule"] == {"status": "passed", "meta": {"k": 1}}
    assert item["judge_results"]["future_judge_key"] == "keep"

    detail_sample = client.get(f"/api/evaluations/runs/{run_id}/samples/{sample_id}").json()
    assert detail_sample["target_ref"] is None
    assert "prior_review" not in detail_sample and "prior_review_compatible" not in detail_sample
    assert detail_sample["evidence_context"]["frozen"] is True

    # Pydantic extra="allow"：顶层未来兼容字段不经 response_model 过滤
    from app.schemas.evaluations import EvaluationRunSummary

    payload = {key: detail.json()[key] for key in RUN_KEYS}
    payload["future_top_level"] = {"keep": True}
    # 迁移可空列在模型中必须可空（真实历史 NULL 行不因 response_model 变 500；ORM 测试表为 NOT NULL，
    # 端到端 NULL 行由 preexisting-p1-repro / 真实迁移库探针与兼容性/复核覆盖）。
    for nullable_key in ("target_type", "source_type", "status", "total_samples", "completed_samples",
                         "failed_samples", "skipped_samples", "created_at", "started_at", "finished_at"):
        payload[nullable_key] = None
    model = EvaluationRunSummary.model_validate(payload)
    dumped = model.model_dump()
    assert dumped["future_top_level"] == {"keep": True}
    assert dumped["config_snapshot"]["future_config_key"] == {"nested": ["保留"]}
    for nullable_key in ("target_type", "source_type", "status", "total_samples", "completed_samples",
                         "failed_samples", "skipped_samples", "created_at", "started_at", "finished_at"):
        assert dumped[nullable_key] is None


def test_different_target_types_metrics_and_evidence(env):
    client, factory, _ = env
    seeded = _seed(factory)
    pid = seeded["project"]
    api_seeded = _seed_api(factory, pid)

    # functional（默认 5 指标 + reference_match/judge 约定）
    fn_run, _ = _run(client, pid, [seeded["cases"]["good"]])
    fn_report = client.get(f"/api/evaluations/runs/{fn_run}/report").json()
    assert "structure_completeness" in fn_report["metric_summary"]
    assert "duplicate_detection" in fn_report["metric_summary"]
    assert fn_report["quality_conclusion"]["code"] == "no_issues"
    assert fn_report["degraded"] is False

    # api：显式指标 + 三维追溯；指标差异保留
    api_run, _ = _run(
        client, pid, [api_seeded["case"]],
        target_type="api_testcase",
        metrics={"contract_conformance": True, "request_completeness": True, "association": True, "traceability": True},
    )
    api_report = client.get(f"/api/evaluations/runs/{api_run}/report").json()
    assert api_report["config_snapshot"]["metrics"]["contract_conformance"] is True
    assert "contract_conformance" in api_report["metric_summary"]
    assert "duplicate_detection" not in api_report["metric_summary"]
    api_sample = client.get(f"/api/evaluations/runs/{api_run}/samples").json()["items"][0]
    api_detail = client.get(f"/api/evaluations/runs/{api_run}/samples/{api_sample['id']}").json()
    assert api_detail["evidence_context"]["frozen"] is True
    assert api_detail["evidence_context"]["specs"], "接口链冻结证据应包含 ApiSpec"
    _assert_keys(api_detail["evidence_context"]["specs"][0], ["id", "document_id", "method", "path", "operation_id", "params_schema", "request_body_schema", "response_schema", "responses", "security"], "evidence spec")

    # requirement：独立指标集 + 证据快照（文档/需求/规则），judge/calibration 被忽略
    req_run, _ = _run(
        client, pid, [seeded["requirement"]],
        target_type="requirement", metrics={"structure": True, "evidence_traceable": True, "state_consistency": True, "duplicate": True},
        judge={"enabled": True}, calibration_eligible=True,
    )
    req_detail = client.get(f"/api/evaluations/runs/{req_run}").json()
    assert req_detail["target_type"] == "requirement"
    assert set(req_detail["config_snapshot"]["metrics"]) == {"structure", "evidence_traceable", "state_consistency", "duplicate"}
    assert req_detail["config_snapshot"]["judge"] == {"enabled": False}
    assert req_detail["calibration_eligible"] is False
    req_sample = client.get(f"/api/evaluations/runs/{req_run}/samples").json()["items"][0]
    req_evidence = client.get(f"/api/evaluations/runs/{req_run}/samples/{req_sample['id']}").json()["evidence_context"]
    assert req_evidence["frozen"] is True and req_evidence["requirements"] and req_evidence["documents"] and req_evidence["rules"]

    # testpoint：独立指标集 + 证据冻结
    tp_run, _ = _run(
        client, pid, [seeded["point"]],
        target_type="testpoint", metrics={"structure": True, "association": True, "expected_verifiable": True, "duplicate": True},
    )
    tp_report = client.get(f"/api/evaluations/runs/{tp_run}/report").json()
    assert set(tp_report["config_snapshot"]["metrics"]) == {"structure", "association", "expected_verifiable", "duplicate"}
    assert "structure" in tp_report["metric_summary"]
    tp_sample = client.get(f"/api/evaluations/runs/{tp_run}/samples").json()["items"][0]
    tp_evidence = client.get(f"/api/evaluations/runs/{tp_run}/samples/{tp_sample['id']}").json()["evidence_context"]
    assert tp_evidence["frozen"] is True


def test_historical_calibration_target_and_dynamic_reference_and_nonfrozen(env, monkeypatch):
    """历史边界（独立复核 P1-1/P2-2/P2-4）：

    - target_type=NULL 的校准分组（迁移可空列）旧 JSON 为 null：report 必须 200 且保真，不得 500；
    - evidence_context.reference 是动态历史对象：非标准已知键类型/键顺序/扩展键原样透传；
    - 无 source_context 的历史样本：frozen=false 空证据，200；
    - overall_status=NULL 的 sample_counts None 键按旧 JSON 形状归一为 "null"（P1-3 兼容）。
    """
    from app.api.routes import _normalize_sample_counts

    client, factory, _ = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]
    run_id, _ = _run(client, pid, [cases["bad"]])
    sample_id = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"][0]["id"]

    # 1) 校准分组 target_type=None：旧代码输出 null；新响应模型必须接受而非 500。
    calibration = {
        "reviewed": 1,
        "eligible": 1,
        "comparable": 1,
        "unavailable": 0,
        "excluded": 0,
        "agree": 1,
        "disagree": 0,
        "target": 20,
        "agreement_rate": 100.0,
        "calibrated": False,
        "counts": {"confirmed_issue": 1},
        "groups": [
            {
                "project_id": pid,
                "target_type": None,
                "model": "legacy-model",
                "prompt_version": "legacy-v1",
                "comparable": 1,
                "agree": 1,
                "disagree": 0,
                "agreement_rate": 100.0,
                "calibrated": False,
            }
        ],
        "note": "历史 target_type=NULL 的校准分组（迁移可空列）",
    }
    monkeypatch.setattr(evaluation_service, "judge_calibration_status", lambda *a, **k: calibration)
    report_resp = client.get(f"/api/evaluations/runs/{run_id}/report")
    assert report_resp.status_code == 200, report_resp.text
    report = report_resp.json()
    group = report["judge_calibration"]["groups"][0]
    _assert_keys(
        group,
        ["project_id", "target_type", "model", "prompt_version", "comparable", "agree", "disagree", "agreement_rate", "calibrated"],
        "legacy calibration group",
    )
    assert group["target_type"] is None
    assert report["judge_calibration"]["note"] == calibration["note"]
    # canonical JSON 保持旧形状（null）
    assert '"target_type":null' in json.dumps(group, ensure_ascii=False).replace(" ", "")

    # 2) 动态历史参考快照：非标准已知键类型 + 扩展键 + 原键顺序均原样透传（不得 500/重排/过滤）。
    legacy_reference = {
        "case_id": 7,
        "name": "历史参考",
        "steps": [{"action": "click", "target": "保存"}],
        "expected_result": "保存成功",
        "version": "v2",
        "future_key": {"keep": True},
    }
    with factory() as db:
        run = db.get(EvaluationRun, run_id)
        # SQLAlchemy JSON 列不追踪嵌套原地修改：深拷贝后整体替换，确保 references 真正落库。
        context = copy.deepcopy((run.config_snapshot or {}).get("source_context"))
        assert isinstance(context, dict)
        context["references"] = {"7": legacy_reference}
        run.config_snapshot = {**(run.config_snapshot or {}), "source_context": context}
        sample = db.get(EvaluationSampleResult, sample_id)
        sample.target_snapshot = {**(sample.target_snapshot or {}), "case_id": 7}
        db.commit()
    detail_resp = client.get(f"/api/evaluations/runs/{run_id}/samples/{sample_id}")
    assert detail_resp.status_code == 200, detail_resp.text
    reference = detail_resp.json()["evidence_context"]["reference"]
    assert reference == legacy_reference
    assert list(reference.keys()) == list(legacy_reference.keys())

    # 3) 无冻结依据的历史样本：frozen=false + 空证据 + reference=null，200（不拿当前资产冒充历史证据）。
    with factory() as db:
        run = db.get(EvaluationRun, run_id)
        run.config_snapshot = {k: v for k, v in (run.config_snapshot or {}).items() if k != "source_context"}
        db.commit()
    unfrozen_resp = client.get(f"/api/evaluations/runs/{run_id}/samples/{sample_id}")
    assert unfrozen_resp.status_code == 200, unfrozen_resp.text
    evidence = unfrozen_resp.json()["evidence_context"]
    _assert_keys(evidence, ["frozen", "note", "documents", "requirements", "specs", "rules", "reference"], "unfrozen evidence")
    assert evidence["frozen"] is False and "历史记录未保存依据快照" in evidence["note"]
    assert evidence["documents"] == [] and evidence["requirements"] == []
    assert evidence["specs"] == [] and evidence["rules"] == [] and evidence["reference"] is None

    # 4) overall_status=NULL 的历史 sample_counts None 键：旧 JSON 形状为 "null"（顺序保持），不 500。
    assert _normalize_sample_counts({None: 1, "passed": 2}) == {"null": 1, "passed": 2}
    assert list(_normalize_sample_counts({None: 1, "passed": 2}).keys()) == ["null", "passed"]


# ---------------------------------------------------------------------------
# 执行分支：后台/失败/降级/复核前后/复测
# ---------------------------------------------------------------------------


def test_execute_background_stub_and_failure_contract(env):
    client, factory, monkeypatch = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]

    pending = _create(client, pid, [cases["good"]])
    background = _execute(client, pending["id"], wait=False)
    assert background.status_code == 200, background.text
    assert background.json() == {"ok": True, "run_id": pending["id"], "status": "running"}
    assert len(_DummyThread.created) == 1 and _DummyThread.created[0].started is True
    # 后台任务未真实执行（stub）：不能假装完成
    assert client.get(f"/api/evaluations/runs/{pending['id']}").json()["status"] == "running"
    # 已完成任务再启动 → 409；detail 字符串
    completed = _run(client, pid, [cases["good"]])[0]
    conflict = _execute(client, completed, wait=True)
    assert conflict.status_code == 409
    _assert_keys(conflict.json(), ["detail"], "409 execute")
    assert "任务已完成；重跑请新建任务" in conflict.json()["detail"]

    # 同步执行失败 → 500 + failed 报告 execution_failed；失败不等于质量良好
    original_execute_samples = evaluation_service._execute_samples

    def boom(db, run):
        raise RuntimeError("合成指标执行失败")

    monkeypatch.setattr(evaluation_service, "_execute_samples", boom)
    failed = _create(client, pid, [cases["good"]])
    failed_exec = _execute(client, failed["id"], wait=True)
    assert failed_exec.status_code == 500, failed_exec.text
    _assert_keys(failed_exec.json(), ["detail"], "500 execute")
    assert "合成指标执行失败" in failed_exec.json()["detail"]
    failed_report = client.get(f"/api/evaluations/runs/{failed['id']}/report").json()
    _assert_keys(failed_report, RUN_KEYS + REPORT_EXTRA_KEYS, "failed report")
    assert failed_report["status"] == "failed"
    assert failed_report["quality_conclusion"]["code"] == "execution_failed"
    assert failed_report["quality_conclusion"]["severity"] == "error"
    assert "执行失败不等于质量良好" in failed_report["quality_conclusion"]["text"]
    assert failed_report["error_message"] == "合成指标执行失败"

    # 失败任务允许重跑：恢复执行后重跑成功，旧失败报告被新结果替换
    monkeypatch.setattr(evaluation_service, "_execute_samples", original_execute_samples)
    rerun = _execute(client, failed["id"], wait=True)
    assert rerun.status_code == 200, rerun.text
    rerun_report = client.get(f"/api/evaluations/runs/{failed['id']}/report").json()
    assert rerun_report["status"] == "completed"
    assert rerun_report["error_message"] == ""
    assert rerun_report["quality_conclusion"]["code"] == "no_issues"


def test_llm_unavailable_and_partial_degradation(env):
    client, factory, monkeypatch = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]
    calls = {"n": 0}

    def partial(system, user, schema, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            # 从本次目标快照文本中取逐字引用，确保首条走 ok（而非 invalid_evidence）；第二条模拟不可用。
            quote = "提交申请" if "提交申请" in user else "缺少预期结果"
            return EvaluationJudgeResult(
                findings=[EvaluationJudgeFinding(issue="预期结果不明确", severity="high", quote=quote)]
            ), None
        raise LLMUnavailableError("测试合成：AI 不可用")

    monkeypatch.setattr(evaluation_service, "call_structured", partial)
    run_id, _ = _run(client, pid, [cases["good"], cases["bad"]], judge={"enabled": True})
    report = client.get(f"/api/evaluations/runs/{run_id}/report").json()
    _assert_keys(report, RUN_KEYS + REPORT_EXTRA_KEYS, "degraded report")
    assert report["degraded"] is True
    assert "1 条样本评审不可用" in report["degraded_message"]
    assert "仅含规则检查结论" in report["degraded_message"]
    # 校准池只统计已人工复核的样本（本用例未复核）：不可用计数为 0、无分组、说明明确无对照；
    # 降级本身由 degraded/degraded_message 与 judge_results.status 表达，不混入校准口径。
    assert report["judge_calibration"]["reviewed"] == 0
    assert report["judge_calibration"]["unavailable"] == 0
    assert report["judge_calibration"]["groups"] == []
    assert "暂无人工复核样本" in report["judge_calibration"]["note"]
    assert report["review_summary"]["ai_signals"] >= 1
    # 规则结果与质量结论仍由确定性规则决定，不因 LLM 不可用而改变
    assert report["quality_conclusion"]["code"] == "issues_found"
    samples = client.get(f"/api/evaluations/runs/{run_id}/samples").json()["items"]
    statuses = {item["judge_results"].get("status") for item in samples}
    assert statuses == {"ok", "unavailable"}
    assert all(item["rule_results"] for item in samples)
    ok_item = next(item for item in samples if item["judge_results"]["status"] == "ok")
    assert ok_item["judge_results"]["findings"][0]["quote"] in ("提交申请", "缺少预期结果")
    assert ok_item["judge_results"]["signature"] == {"model": "test-model", "prompt_version": "v1"}

    # 全部不可用：degraded 计数=2；规则结果仍完整；报告不伪装通过
    def all_unavailable(system, user, schema, **_kwargs):
        raise LLMUnavailableError("测试合成：AI 完全不可用")

    monkeypatch.setattr(evaluation_service, "call_structured", all_unavailable)
    run2, _ = _run(client, pid, [cases["good"], cases["bad"]], judge={"enabled": True})
    report2 = client.get(f"/api/evaluations/runs/{run2}/report").json()
    assert report2["degraded"] is True and "2 条样本评审不可用" in report2["degraded_message"]
    assert report2["judge_calibration"]["reviewed"] == 0
    samples2 = client.get(f"/api/evaluations/runs/{run2}/samples").json()["items"]
    assert all(item["judge_results"]["status"] == "unavailable" for item in samples2)
    assert all(item["rule_results"] for item in samples2)

    # 未开启 judge：不产生 LLM 调用、不标记 degraded
    run3, _ = _run(client, pid, [cases["good"]])
    report3 = client.get(f"/api/evaluations/runs/{run3}/report").json()
    assert report3["degraded"] is False and report3["degraded_message"] == ""
    assert all(item["judge_results"] == {} for item in client.get(f"/api/evaluations/runs/{run3}/samples").json()["items"])


def test_sample_filters_pagination_prior_review_and_asset_immutability(env):
    client, factory, _ = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]
    with factory() as db:
        before_assets = {
            "case": [(c.id, c.name, c.expected_result, c.status) for c in db.query(TestCase).order_by(TestCase.id).all()],
            "point": [(p.id, p.title, p.review_status) for p in db.query(TestPoint).order_by(TestPoint.id).all()],
            "req": [(r.id, r.title, r.review_status) for r in db.query(Requirement).order_by(Requirement.id).all()],
        }

    first_run, _ = _run(client, pid, [cases["good"], cases["bad"], cases["vague"]])
    first_samples = client.get(f"/api/evaluations/runs/{first_run}/samples").json()["items"]
    failed = next(item for item in first_samples if item["overall_status"] == "failed")
    client.patch(
        f"/api/evaluations/runs/{first_run}/samples/{failed['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "首轮确认", "duration_minutes": 2},
    )

    # 分页/筛选：pending 只含待复核，failed 只含失败；total 与页大小正确
    page1 = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"page": 1, "size": 1}).json()
    assert page1["total"] == 3 and page1["page"] == 1 and page1["size"] == 1 and len(page1["items"]) == 1
    page2 = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"page": 2, "size": 1}).json()
    assert len(page2["items"]) == 1 and page2["items"][0]["id"] != page1["items"][0]["id"]
    failed_filtered = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"overall_status": "failed"}).json()
    assert failed_filtered["total"] >= 1 and all(i["overall_status"] == "failed" for i in failed_filtered["items"])
    pending_only = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"review_filter": "pending"}).json()
    assert all(i["human_review_status"] in (None, "needs_info") for i in pending_only["items"])
    reviewed_only = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"review_filter": "reviewed"}).json()
    assert reviewed_only["total"] == 1 and reviewed_only["items"][0]["human_review_status"] == "confirmed_issue"
    unreviewed_only = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"review_filter": "unreviewed"}).json()
    assert all(not i["human_review_status"] for i in unreviewed_only["items"])
    # issue 过滤：命中失败样本问题码，total 与分页前一致
    issue_code = failed["issue_codes"][0]
    by_issue = client.get(f"/api/evaluations/runs/{first_run}/samples", params={"issue": issue_code, "size": 1}).json()
    assert by_issue["total"] >= 1 and issue_code in by_issue["items"][0]["issue_codes"]
    # 非法 review_filter → 422
    assert client.get(f"/api/evaluations/runs/{first_run}/samples", params={"review_filter": "nope"}).status_code == 422

    # 第二轮同目标：prior_review 展示历史结论；兼容则预填线索；不改写第一轮
    second_run, _ = _run(client, pid, [cases["good"], cases["bad"], cases["vague"]])
    second_samples = client.get(f"/api/evaluations/runs/{second_run}/samples").json()["items"]
    bad2 = next(item for item in second_samples if item["overall_status"] == "failed")
    prior = bad2.get("prior_review")
    assert prior is not None, "同项目同目标第二轮应带 prior_review"
    assert prior["run_id"] == first_run
    assert prior["status"] == "confirmed_issue"
    assert prior["note"] == "首轮确认"
    assert isinstance(bad2.get("prior_review_compatible"), bool)
    # 第二轮独立改判不串写第一轮
    client.patch(
        f"/api/evaluations/runs/{second_run}/samples/{bad2['id']}/review",
        json={"human_review_status": "needs_info", "note": "仍待确认"},
    )
    first_after = client.get(f"/api/evaluations/runs/{first_run}/samples/{failed['id']}").json()
    second_after = client.get(f"/api/evaluations/runs/{second_run}/samples/{bad2['id']}").json()
    assert first_after["human_review_status"] == "confirmed_issue" and first_after["human_review_note"] == "首轮确认"
    assert second_after["human_review_status"] == "needs_info"

    # 复核只记录评测结论；正式需求/测试点/用例不变
    with factory() as db:
        after_assets = {
            "case": [(c.id, c.name, c.expected_result, c.status) for c in db.query(TestCase).order_by(TestCase.id).all()],
            "point": [(p.id, p.title, p.review_status) for p in db.query(TestPoint).order_by(TestPoint.id).all()],
            "req": [(r.id, r.title, r.review_status) for r in db.query(Requirement).order_by(Requirement.id).all()],
        }
    assert before_assets == after_assets


def test_recheck_preview_create_comparison_and_errors(env):
    client, factory, _ = env
    seeded = _seed(factory)
    pid, cases = seeded["project"], seeded["cases"]
    baseline_run, _ = _run(client, pid, [cases["bad"], cases["good"]])
    baseline_report_before = client.get(f"/api/evaluations/runs/{baseline_run}/report").json()

    preview = client.post(f"/api/evaluations/runs/{baseline_run}/recheck", json={"dry_run": True})
    assert preview.status_code == 200, preview.text
    _assert_keys(preview.json(), ["baseline_run_id", "target_count", "changed_count", "fingerprint", "judge_enabled", "note"], "recheck preview")
    assert preview.json()["baseline_run_id"] == baseline_run
    assert preview.json()["target_count"] == 2
    assert preview.json()["judge_enabled"] is False

    with factory() as db:
        case = db.get(TestCase, cases["bad"])
        case.expected_result = "审批通过后账号创建成功"
        case.steps = ["打开页面", "提交申请", "审批通过"]
        case.version += 1
        db.commit()

    preview2 = client.post(f"/api/evaluations/runs/{baseline_run}/recheck", json={"dry_run": True}).json()
    assert preview2["changed_count"] == 1
    assert preview2["fingerprint"] != preview.json()["fingerprint"]
    stale = client.post(
        f"/api/evaluations/runs/{baseline_run}/recheck",
        json={"dry_run": False, "expected_fingerprint": preview.json()["fingerprint"]},
    )
    assert stale.status_code == 409 and isinstance(stale.json()["detail"], str)

    created = client.post(
        f"/api/evaluations/runs/{baseline_run}/recheck",
        json={"dry_run": False, "expected_fingerprint": preview2["fingerprint"]},
    )
    assert created.status_code == 200, created.text
    _assert_keys(created.json(), RUN_KEYS, "recheck run brief")
    new_run = created.json()
    assert new_run["source_type"] == "recheck" and new_run["source_ref"] == f"run:{baseline_run}"
    assert new_run["status"] == "pending" and new_run["context_frozen"] is True
    executed = _execute(client, new_run["id"])
    assert executed.status_code == 200, executed.text
    report = client.get(f"/api/evaluations/runs/{new_run['id']}/report").json()
    _assert_keys(report, RUN_KEYS + REPORT_EXTRA_KEYS, "recheck report")
    comparison = report["comparison"]
    assert comparison is not None
    assert comparison["baseline_run_id"] == baseline_run
    assert comparison["comparable"] is True
    assert comparison["improved"] >= 1
    assert comparison["context_changed"] in (True, False)
    _assert_keys(comparison["items"][0], ["target_ref", "sample_id", "title", "before", "after", "change", "resolved_issues", "new_issues", "content_changed"], "comparison item")
    assert any(item["content_changed"] for item in comparison["items"])
    # 历史原报告不被复测/修复改动
    baseline_report_after = client.get(f"/api/evaluations/runs/{baseline_run}/report").json()
    assert baseline_report_after["quality_conclusion"] == baseline_report_before["quality_conclusion"]
    assert baseline_report_after["scope"] == baseline_report_before["scope"]
    assert baseline_report_after["comparison"] is None

    # 错误分支与 422
    bad_dry = client.post(f"/api/evaluations/runs/{baseline_run}/recheck", json={"dry_run": "maybe"})
    assert bad_dry.status_code == 422 and isinstance(bad_dry.json()["detail"], list)


# ---------------------------------------------------------------------------
# 公共核心/检查器：baseline、live 兼容新增、变异与错误定位
# ---------------------------------------------------------------------------


@pytest.mark.node_contract
def test_checker_default_live_and_compatible_addition(tmp_path):
    default = _run_checker(tmp_path)
    assert default.returncode == 0, _output(default)
    assert "评测契约检查通过" in default.stdout and "未提供 --openapi" in default.stdout
    # 概览可按项目返回待办报告数、样本数、续审报告及该报告剩余数。
    assert "已比对基线依赖字段：324 个" in default.stdout

    from app.main import app as main_app

    live = copy.deepcopy(main_app.openapi())
    real = _run_checker(tmp_path, openapi=live)
    assert real.returncode == 0, _output(real)
    assert "live OpenAPI 基线字段/响应引用核对通过" in real.stdout

    incomplete = copy.deepcopy(live)
    incomplete["components"]["schemas"]["EvaluationOverview"]["properties"].pop("resume_run")
    missing = _run_checker(tmp_path, openapi=incomplete)
    assert missing.returncode != 0 and "EvaluationOverview.resume_run" in _output(missing)

    # 后端兼容新增字段（live 额外字段）允许，且不上门禁失败
    compatible = copy.deepcopy(live)
    compatible["components"]["schemas"]["EvaluationRunSummary"]["properties"]["future_compatible_field"] = {"type": "string"}
    ok = _run_checker(tmp_path, openapi=compatible)
    assert ok.returncode == 0, _output(ok)

    # live 删除基线字段/改类型 → 失败并定位
    removed = copy.deepcopy(live)
    removed["components"]["schemas"]["EvaluationRunSummary"]["properties"].pop("name")
    removed["components"]["schemas"]["EvaluationRunSummary"]["required"].remove("name")
    bad_removed = _run_checker(tmp_path, openapi=removed)
    assert bad_removed.returncode == 1, _output(bad_removed)
    assert "EvaluationRunSummary.name" in _output(bad_removed)

    changed = copy.deepcopy(live)
    changed["components"]["schemas"]["EvaluationRunSummary"]["properties"]["name"] = {"type": "integer"}
    bad_changed = _run_checker(tmp_path, openapi=changed)
    assert bad_changed.returncode == 1 and "EvaluationRunSummary.name" in _output(bad_changed)

    # live 非联合 200 被包成联合/增加额外分支：必须失败（P2-1 严格度补充）
    wrapped = copy.deepcopy(live)
    wrapped["paths"]["/api/evaluations/overview"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = {
        "anyOf": [
            {"$ref": "#/components/schemas/EvaluationOverview"},
            {"$ref": "#/components/schemas/EvaluationError"},
        ]
    }
    bad_wrapped = _run_checker(tmp_path, openapi=wrapped)
    assert bad_wrapped.returncode == 1, _output(bad_wrapped)
    assert "GET /api/evaluations/overview 200 响应出现未契约化分支" in _output(bad_wrapped)


def _artifact() -> dict:
    return json.loads(EVAL_CONTRACT.read_text(encoding="utf-8"))


def _source() -> str:
    return EVAL_SOURCE.read_text(encoding="utf-8")


def _replace_once(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, f"变异锚点不唯一：{old[:70]!r} ({text.count(old)})"
    return text.replace(old, new, 1)


def _contract_edit(fn):
    def apply():
        spec = _artifact()
        fn(spec)
        return spec
    return apply


def _source_edit(fn):
    def apply():
        return fn(_source())
    return apply


def _mutation_cases():
    def c_type(spec):
        spec["components"]["schemas"]["EvaluationRunSummary"]["properties"]["name"] = {"type": "integer"}

    def c_nullability(spec):
        spec["components"]["schemas"]["EvaluationRunSummary"]["properties"]["source_type"] = {"type": "string"}

    def c_requiredness(spec):
        spec["components"]["schemas"]["EvaluationRunSummary"]["required"].remove("name")

    def c_enum(spec):
        spec["components"]["schemas"]["EvaluationExecuteResponse"]["properties"]["status"]["enum"] = ["completed"]

    def c_union_remove(spec):
        schema = spec["paths"]["/api/evaluations/runs/{run_id}/recheck"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
        schema["anyOf"] = [b for b in schema["anyOf"] if not b["$ref"].endswith("/EvaluationRecheckPreview")]
        assert schema["anyOf"]

    def c_union_add(spec):
        schema = spec["paths"]["/api/evaluations/runs/{run_id}/recheck"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
        schema["anyOf"].append({"$ref": "#/components/schemas/EvaluationError"})

    def c_nested(spec):
        spec["components"]["schemas"]["EvaluationEvidenceContext"]["properties"]["frozen"] = {"type": "string"}

    def c_array(spec):
        spec["components"]["schemas"]["EvaluationEvidenceContext"]["properties"]["documents"]["items"] = {
            "$ref": "#/components/schemas/EvaluationEvidenceRequirement"
        }

    def c_ref(spec):
        spec["components"]["schemas"]["EvaluationRunSummary"] = {"$ref": "#/components/schemas/MissingEvaluation"}

    def c_extra_operation(spec):
        spec["paths"]["/api/evaluations/not-in-contract"] = {"get": copy.deepcopy(spec["paths"]["/api/evaluations/overview"]["get"])}

    def c_extra_branch(spec):
        spec["paths"]["/api/evaluations/overview"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = {
            "anyOf": [
                {"$ref": "#/components/schemas/EvaluationOverview"},
                {"$ref": "#/components/schemas/EvaluationError"},
            ]
        }

    def s_removed():
        return _replace_once(_source(), "export interface EvaluationRunSummary {\n  id: number;\n  project_id: number | null;\n  name: string;\n", "export interface EvaluationRunSummary {\n  id: number;\n  project_id: number | null;\n")

    def s_type():
        return _replace_once(_source(), "export interface EvaluationScope {\n  matched: number | null;\n  evaluated: number;", "export interface EvaluationScope {\n  matched: number | null;\n  evaluated: string;")

    def s_nullability():
        return _replace_once(_source(), "export interface EvaluationScope {\n  matched: number | null;", "export interface EvaluationScope {\n  matched: number;")

    def s_requiredness():
        return _replace_once(_source(), "export interface EvaluationRunPage {\n  items: EvaluationRunSummary[];", "export interface EvaluationRunPage {\n  items?: EvaluationRunSummary[];")

    def s_enum():
        return _replace_once(_source(), '  status: "completed" | "running";', '  status: "completed";')

    def s_union_alias():
        return _replace_once(_source(), "export type EvaluationRecheckResponse = EvaluationRecheckPreview | EvaluationRunSummary;", "export type EvaluationRecheckResponse = EvaluationRecheckPreview;")

    def s_nested():
        return _replace_once(_source(), "export interface EvaluationEvidenceContext {\n  frozen: boolean;", "export interface EvaluationEvidenceContext {\n  frozen: string;")

    def s_array():
        return _replace_once(_source(), "  documents: EvaluationEvidenceDocument[];", "  documents: EvaluationEvidenceRequirement[];")

    def s_api_return():
        return _replace_once(_source(), "export function getEvaluationReport(id: number): Promise<EvaluationRunReport> {", "export function getEvaluationReport(id: number): Promise<EvaluationRunSummary> {")

    def s_index():
        return _replace_once(_source(), "export interface EvaluationRunSummary {\n", "export interface EvaluationRunSummary {\n  [key: string]: unknown;\n")

    def s_extra():
        return _replace_once(_source(), "  truncated: boolean;\n  limit: number;\n}", "  truncated: boolean;\n  limit: number;\n  future_ui_hint?: string;\n}")

    # ---- N2 / A2-3B 变异（datasets/batches/sampling/regressions） ----
    def c_dataset_required(spec):
        spec["components"]["schemas"]["EvaluationDatasetListItem"]["required"].remove("sample_count")

    def c_batch_array_shape(spec):
        spec["paths"]["/api/evaluations/batches"]["get"]["responses"]["200"]["content"]["application/json"]["schema"] = {
            "$ref": "#/components/schemas/EvaluationBatch"
        }

    def c_regression_violation_type(spec):
        spec["components"]["schemas"]["EvaluationRegressionCheckViolation"]["properties"]["violations"]["items"] = {"type": "integer"}

    def c_sampling_items_type(spec):
        spec["components"]["schemas"]["EvaluationSamplingPlan"]["properties"]["items"] = {
            "type": "array", "items": {"type": "string"}
        }

    def s_batch_array_return():
        return _replace_once(_source(), "export function listEvaluationBatches(projectId?: number, targetType?: string): Promise<EvaluationBatch[]> {", "export function listEvaluationBatches(projectId?: number, targetType?: string): Promise<EvaluationBatch> {")

    def s_dataset_sample_count_optional():
        return _replace_once(_source(), "  sample_count: number;\n  matched_count?", "  sample_count?: number;\n  matched_count?")

    def s_dataset_match_type():
        return _replace_once(_source(), "  matched_count?: number | null;", "  matched_count?: string | null;")

    def s_comparison_note_type():
        return _replace_once(_source(), "  comparison_note?: string;", "  comparison_note?: boolean;")

    def s_rule_available_type():
        return _replace_once(_source(), "  match_available?: boolean | null;", "  match_available?: number | null;")

    def s_dataset_created_at_nullable():
        return _replace_once(_source(), "export interface EvaluationDataset {\n  id: number;\n  project_id: number | null;\n  name: string;\n  description: string;\n  target_type: string | null;\n  version: number | null;\n  status: string | null;\n  created_at: string | null;\n}", "export interface EvaluationDataset {\n  id: number;\n  project_id: number | null;\n  name: string;\n  description: string;\n  target_type: string | null;\n  version: number | null;\n  status: string | null;\n  created_at: string;\n}")

    def s_regression_missing_golden_required():
        return _replace_once(_source(), "  missing_golden?: EvaluationRegressionMissingGolden | null;", "  missing_golden: EvaluationRegressionMissingGolden | null;")

    return [
        ("baseline-type", "contract", c_type, "EvaluationRunSummary.name"),
        ("baseline-nullability", "contract", c_nullability, "EvaluationRunSummary.source_type"),
        ("baseline-requiredness", "contract", c_requiredness, "EvaluationRunSummary.name"),
        ("baseline-enum", "contract", c_enum, "EvaluationExecuteResponse.status"),
        ("baseline-union-removed", "contract", c_union_remove, "缺少联合分支 EvaluationRecheckPreview"),
        ("baseline-union-unexpected", "contract", c_union_add, "出现未契约化联合分支 EvaluationError"),
        ("baseline-nested", "contract", c_nested, "EvaluationEvidenceContext.frozen"),
        ("baseline-array-member", "contract", c_array, "EvaluationEvidenceContext.documents"),
        ("baseline-ref", "contract", c_ref, "无法解析 $ref：#/components/schemas/MissingEvaluation"),
        ("baseline-extra-operation", "contract", c_extra_operation, "包含契约外路径：/api/evaluations/not-in-contract"),
        ("baseline-extra-branch", "contract", c_extra_branch, "GET /api/evaluations/overview 200 响应出现未契约化分支"),
        ("frontend-field-removed", "source", s_removed, "EvaluationRunSummary.name"),
        ("frontend-type-changed", "source", s_type, "EvaluationScope.evaluated"),
        ("frontend-nullability-changed", "source", s_nullability, "EvaluationScope.matched"),
        ("frontend-requiredness-changed", "source", s_requiredness, "EvaluationRunPage.items"),
        ("frontend-enum-changed", "source", s_enum, "EvaluationExecuteResponse.status"),
        ("frontend-union-alias-changed", "source", s_union_alias, "EvaluationRecheckResponse"),
        ("frontend-nested-changed", "source", s_nested, "EvaluationEvidenceContext.frozen"),
        ("frontend-array-member-changed", "source", s_array, "EvaluationEvidenceContext.documents"),
        ("frontend-api-return-changed", "source", s_api_return, "getEvaluationReport"),
        ("frontend-index-signature", "source", s_index, "EvaluationRunSummary 含索引签名"),
        ("frontend-extra-field", "source", s_extra, "EvaluationScope.future_ui_hint"),
        ("n2-dataset-required", "contract", c_dataset_required, "EvaluationDatasetListItem.sample_count"),
        ("n2-batch-array-shape", "contract", c_batch_array_shape, "GET /api/evaluations/batches 200 响应出现未契约化分支"),
        ("n2-regression-violation-type", "contract", c_regression_violation_type, "EvaluationRegressionCheckViolation.violations"),
        ("n2-sampling-items-type", "contract", c_sampling_items_type, "EvaluationSamplingPlan.items"),
        ("n2-batch-array-return", "source", s_batch_array_return, "listEvaluationBatches"),
        ("dataset-availability-type", "source", s_dataset_match_type, "EvaluationDatasetListItem.matched_count"),
        ("dataset-sample-availability", "source", s_comparison_note_type, "EvaluationDatasetSample.comparison_note"),
        ("rule-availability-type", "source", s_rule_available_type, "EvaluationRegressionConstraint.match_available"),
        ("n2-dataset-sample-count-optional", "source", s_dataset_sample_count_optional, "EvaluationDatasetListItem.sample_count"),
        ("n2-dataset-created-at-nullability", "source", s_dataset_created_at_nullable, "EvaluationDataset.created_at"),
        ("n2-missing-golden-required", "source", s_regression_missing_golden_required, "EvaluationRegressionCheckViolation.missing_golden"),
    ]


@pytest.mark.node_contract
@pytest.mark.parametrize("label,kind,edit,expected", _mutation_cases(), ids=[m[0] for m in _mutation_cases()])
def test_checker_mutations_detect_drift_with_location(tmp_path, label, kind, edit, expected):
    if kind == "contract":
        contract_path = tmp_path / "contract.json"
        spec = _artifact()
        edit(spec)
        contract_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        result = _run_checker(tmp_path, contract=contract_path)
    else:
        source_path = tmp_path / "evaluations.ts"
        source_path.write_text(edit(), encoding="utf-8")
        result = _run_checker(tmp_path, source=source_path)
    assert result.returncode == 1, f"{label}: {_output(result)}"
    assert expected in _output(result), f"{label} 缺少定位 {expected!r}:\n{_output(result)}"


@pytest.mark.node_contract
def test_checker_cli_error_exit2_and_help(tmp_path):
    bad_source = tmp_path / "bad.ts"
    bad_source.write_text("export interface EvaluationRunSummary {\n", encoding="utf-8")
    syntax = _run_checker(tmp_path, source=bad_source)
    assert syntax.returncode == 2 and "前端源码存在语法错误" in _output(syntax)
    unknown = subprocess.run(
        [_node(), str(EVAL_CHECKER), "--bogus"], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
    )
    assert unknown.returncode == 2 and "错误：未知参数：--bogus" in unknown.stderr
    help_proc = subprocess.run(
        [_node(), str(EVAL_CHECKER), "--help"], cwd=str(FRONTEND_DIR), capture_output=True, text=True, timeout=60
    )
    assert help_proc.returncode == 0 and "check-evaluation-contract.mjs" in help_proc.stdout


def test_evaluation_gate_and_contracts_entry_registration():
    pkg = json.loads(PACKAGE_JSON.read_text(encoding="utf-8"))
    scripts = pkg["scripts"]
    assert scripts["check:evaluation-contract"] == "node scripts/check-evaluation-contract.mjs"
    build = scripts["build"]
    assert build.index("npm run check:execution-contract") < build.index("npm run check:evaluation-contract") < build.index("vue-tsc --noEmit")
    assert "vite build" in build
    # 契约专项入口纳入已有 Golden/核心与本批评测契约（不缩水）
    quality_source = (REPO_ROOT / "scripts" / "quality-check.py").read_text(encoding="utf-8")
    for name in (
        "tests/test_jobs_contract.py",
        "tests/test_project_contract.py",
        "tests/test_execution_contract.py",
        "tests/test_contract_core_golden.py",
        "tests/test_contract_core.py",
        "tests/test_evaluation_contract.py",
    ):
        assert name in quality_source, f"--contracts-only 未纳入 {name}"


def test_evaluation_checker_is_thin_config_and_flow():
    """评测检查器只保留域配置+薄流程；解析/比较/联合校验必须来自公共核心，不复制实现。"""
    checker = EVAL_CHECKER.read_text(encoding="utf-8")
    assert "./contracts/lib/" in checker
    for imported in (
        "parseContractCli",
        "loadOpenApiInputs",
        "validateResponseRefs",
        "validateUnionAlias",
        "validateExactApiReturns",
        "validateAliasOrUnionApiReturn",
        "compareBaselineSchemaToFrontend",
        "compareBaselineObjectToLive",
        "findInterface",
        "parseInterfaceFields",
        "parseTypeScriptSource",
    ):
        assert imported in checker, f"评测检查器未复用核心 {imported}"
    for forbidden in (
        "function parseInterfaceFields",
        "function expectedFromSchema",
        "function compareFieldToExpected",
        "function compareBaselineSchemaToFrontend",
        "function schemaFingerprint",
        "function resolveRef",
        "function validateResponseRefs",
        "createSourceFile(",
        "transpileModule(",
    ):
        assert forbidden not in checker, f"评测检查器复制了核心实现：{forbidden}"
    # 域配置（40 组/22 操作/联合/顶层数组 API 返回）仍清晰保留在薄检查器内。
    assert "const SCHEMA_PAIRS" in checker and "const EXPECTED_RESPONSE_REFS" in checker
    assert "const EXPECTED_UNION_REFS" in checker and "const EXACT_API_RETURNS" in checker
    assert checker.count("EvaluationRecheckPreview") >= 3
