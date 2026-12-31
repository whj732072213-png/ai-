#!/usr/bin/env python3
"""A2-3A 新旧响应兼容性验证（旧快照 7b5769f ↔ 新代码；生产库副本只读 + 同种子隔离场景）。

三层验证（绝不写正式 DB/storage、不调用真实 LLM）：
1) 生产库副本只读：把正式库通过 SQLite backup 复制到临时目录（只读源）；旧/新代码各自对副本
   GET 概览/列表/全部任务详情/报告/样本列表/样本详情，比较响应是否完全一致（历史评测报告兼容）。
2) 同种子隔离场景：旧/新代码各建独立临时 DB，以相同顺序播种并调用 10 个核心接口的
   成功/失败/后台/降级/复核/复测/错误分支；时间字段归一后逐项比较。
3) 生产库只读保护：运行前后校验正式库 sha256/mtime/size 与 storage 文件数不变；脚本只读正式库、
   仅写临时目录；完成后清理临时目录（证据输出目录除外）。

用法（仓库根目录）：
    backend/.venv/bin/python scripts/verify-evaluation-contract-compat.py \
        --output-dir docs/test-reports/review/20261217-a2-3a-evaluations/compat

    # 单独对新旧输出做比较（不重跑）
    backend/.venv/bin/python scripts/verify-evaluation-contract-compat.py --compare-only \
        --old /tmp/old.json --new /tmp/new.json

旧快照来源：`git archive <ref> backend` 到临时目录；旧/新代码均用当前 backend/.venv 解释器与既有依赖
（不新增依赖、不改仓库工作区）。比较为解析后 JSON 的语义+字段集合一致；另报告字段顺序差异。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
PROD_DB = BACKEND / "storage" / "autotest.db"
STORAGE = BACKEND / "storage"
DEFAULT_OLD_REF = "7b5769f"
NORMALIZED_TIME = "<DATETIME>"


# ---------------------------------------------------------------------------
# 产物比较（纯标准库；不导入 app）
# ---------------------------------------------------------------------------


def _normalize(value: Any) -> Any:
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key.endswith("_at") and isinstance(item, str):
                out[key] = NORMALIZED_TIME
            else:
                out[key] = _normalize(item)
        return out
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    return value


def _key_order(value: Any, path: str = "$") -> list[str]:
    out: list[str] = []
    if isinstance(value, dict):
        out.append(f"{path}:{','.join(value.keys())}")
        for key, item in value.items():
            out.extend(_key_order(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            out.extend(_key_order(item, f"{path}[{index}]"))
    return out


def _diff(old: Any, new: Any, path: str = "$", out: list[dict] | None = None) -> list[dict]:
    out = [] if out is None else out
    if type(old) is not type(new):
        out.append({"path": path, "kind": "type", "old": old, "new": new})
        return out
    if isinstance(old, dict):
        for key in sorted(set(old) | set(new)):
            if key not in old:
                out.append({"path": f"{path}.{key}", "kind": "missing-in-old", "old": None, "new": new[key]})
            elif key not in new:
                out.append({"path": f"{path}.{key}", "kind": "missing-in-new", "old": old[key], "new": None})
            else:
                _diff(old[key], new[key], f"{path}.{key}", out)
        return out
    if isinstance(old, list):
        if len(old) != len(new):
            out.append({"path": path, "kind": "length", "old": len(old), "new": len(new)})
        for index, (a, b) in enumerate(zip(old, new)):
            _diff(a, b, f"{path}[{index}]", out)
        return out
    if old != new:
        out.append({"path": path, "kind": "value", "old": old, "new": new})
    return out


def _compare_payloads(old: dict, new: dict, *, label: str) -> dict:
    old_entries = {item["label"]: item for item in old["entries"]}
    new_entries = {item["label"]: item for item in new["entries"]}
    only_old = sorted(set(old_entries) - set(new_entries))
    only_new = sorted(set(new_entries) - set(old_entries))
    diffs: list[dict] = []
    order_diffs: list[dict] = []
    identical_raw = 0
    identical_normalized = 0
    for name in sorted(set(old_entries) & set(new_entries)):
        a, b = old_entries[name], new_entries[name]
        if a["status"] != b["status"]:
            diffs.append({"label": name, "path": "$.status", "kind": "status", "old": a["status"], "new": b["status"]})
            continue
        if a["body"] == b["body"]:
            identical_raw += 1
            identical_normalized += 1
            continue
        norm_a, norm_b = _normalize(a["body"]), _normalize(b["body"])
        if norm_a == norm_b:
            identical_normalized += 1
        else:
            for diff in _diff(norm_a, norm_b):
                diffs.append({"label": name, **diff})
        if _key_order(a["body"]) != _key_order(b["body"]):
            order_diffs.append({"label": name, "old": _key_order(a["body"]), "new": _key_order(b["body"])})
    return {
        "label": label,
        "endpoint_count": len(set(old_entries) | set(new_entries)),
        "identical_raw": identical_raw,
        "identical_normalized": identical_normalized,
        "only_old": only_old,
        "only_new": only_new,
        "diffs": diffs,
        "key_order_diffs": order_diffs,
        "ok": not only_old and not only_new and not diffs,
    }


# ---------------------------------------------------------------------------
# Probe：在目标代码快照内运行（旧/新均可）；仅标准库顶层，app 延迟导入
# ---------------------------------------------------------------------------


def _probe_scenario() -> list[dict[str, Any]]:
    from types import SimpleNamespace

    from fastapi.testclient import TestClient
    from sqlalchemy import text

    from app.core.db import Base, SessionLocal, engine
    from app.core.llm_client import LLMUnavailableError
    from app.evaluation import service as evaluation_service
    from app.main import app
    from app.models import (
        ApiSpec, BusinessRule, Document, EvaluationRun, Project, Requirement, TestCase, TestPoint,
    )
    from app.schemas import EvaluationJudgeFinding, EvaluationJudgeResult

    Base.metadata.create_all(engine)
    client = TestClient(app)
    entries: list[dict[str, Any]] = []

    def record(label: str, response) -> None:
        try:
            body = response.json()
        except Exception:
            body = {"_text": response.text[:1000]}
        entries.append({"label": label, "status": response.status_code, "body": body})

    def get(label: str, url: str, **kwargs) -> None:
        record(label, client.get(url, **kwargs))

    def post(label: str, url: str, **kwargs) -> None:
        record(label, client.post(url, **kwargs))

    def patch(label: str, url: str, **kwargs) -> None:
        record(label, client.patch(url, **kwargs))

    # 固定 15:00 零值之外的确定性：时间字段统一由比较器归一；LLM 签名固定。
    evaluation_service.llm_signature = lambda: {"model": "compat-model", "prompt_version": "v1"}

    def forbid_llm(*_a, **_k):
        raise AssertionError("probe 不得调用真实 LLM")

    evaluation_service.call_structured = forbid_llm

    # 种子：项目 A（功能/接口/需求/测试点 + 复核/复测）、项目 B（空）
    with SessionLocal() as db:
        project = Project(name="A2-3A 兼容项目")
        project_b = Project(name="A2-3A 兼容空项目")
        db.add_all([project, project_b])
        db.flush()
        doc = Document(
            project_id=project.id, name="评测依据.md", doc_type="markdown",
            raw="员工入职需主管审批。审批通过后才能创建员工账号。", content_hash="compat-doc-hash", version=1,
        )
        db.add(doc)
        db.flush()
        req = Requirement(
            project_id=project.id, document_id=doc.id, title="员工入职审批",
            description="审批通过后创建账号。", reasoning_type="explicit", review_status="draft",
            priority="P1", fingerprint="compat-fp-req",
        )
        db.add(req)
        db.flush()
        rule = BusinessRule(
            requirement_id=req.id, name="审批通过后才能创建账号", description="审批通过后创建账号",
            is_explicit=True, needs_confirmation=False, stale=False,
        )
        db.add(rule)
        db.flush()
        point = TestPoint(
            project_id=project.id, requirement_id=req.id, title="审批通过后创建账号",
            source="requirement", review_status="draft", priority="P1", expected_behavior="创建成功",
            rule_refs=[{"rule_id": rule.id, "name": rule.name, "explicit": True}],
            fingerprint="compat-fp-tp",
        )
        db.add(point)
        db.flush()
        good = TestCase(
            project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="正常入职审批",
            steps=["打开页面", "提交申请", "审批通过"], expected_result="审批状态变为已提交并生成员工账号记录",
            case_type="functional", status="approved",
        )
        bad = TestCase(
            project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="缺少预期结果",
            steps=[], expected_result="", case_type="functional", status="approved",
        )
        vague = TestCase(
            project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="预期模糊",
            steps=["打开"], expected_result="成功", case_type="functional", status="approved",
        )
        db.add_all([good, bad, vague])
        db.flush()
        spec = ApiSpec(
            document_id=doc.id, method="get", path="/v1/leave", operation_id="op-v1-leave",
            spec_hash="compat-spec-hash", params_schema={"type": "object", "properties": {}},
            request_body_schema=None,
            response_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
            responses={"200": {"schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}}}},
            security={},
        )
        db.add(spec)
        db.flush()
        api_point = TestPoint(
            project_id=project.id, api_spec_id=spec.id, requirement_id=None, title="接口点-入职审批",
            source="rule", review_status="draft", priority="P1", expected_behavior="返回 200",
            fingerprint="compat-fp-api-tp",
        )
        db.add(api_point)
        db.flush()
        api_case = TestCase(
            project_id=project.id, test_point_id=api_point.id, name="接口入职审批", case_type="api",
            request={"method": "GET", "path": "/v1/leave", "path_params": {}, "query": {}, "headers": {}, "body": None},
            assertions=[{"type": "status_code", "expect": 200, "path": None}], status="approved",
        )
        db.add(api_case)
        db.commit()
        ids = {
            "project": project.id, "project_b": project_b.id, "document": doc.id, "requirement": req.id,
            "point": point.id, "good": good.id, "bad": bad.id, "vague": vague.id, "api_case": api_case.id,
        }

    def create_run(name: str, pid: int, case_ids: list[int], **extra) -> dict:
        body = {"project_id": pid, "source_type": "manual_selection", "case_ids": case_ids, "name": name}
        body.update(extra)
        response = client.post("/api/evaluations/runs", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    def execute(run_id: int, wait: bool = True):
        return client.post(f"/api/evaluations/runs/{run_id}/execute", params={"wait": "true" if wait else "false"})

    # 1) 功能全量：含通过/失败/待复核；复核一条；再跑一轮验证 prior_review。
    fn = create_run("兼容-功能全量", ids["project"], [ids["good"], ids["bad"], ids["vague"]])
    record("execute_functional_wait", execute(fn["id"]))
    fn_samples = client.get(f"/api/evaluations/runs/{fn['id']}/samples").json()["items"]
    failed = next(item for item in fn_samples if item["overall_status"] == "failed")
    patch(
        "review_confirmed_issue",
        f"/api/evaluations/runs/{fn['id']}/samples/{failed['id']}/review",
        json={"human_review_status": "confirmed_issue", "note": "缺少预期结果，确认问题", "duration_minutes": 3},
    )
    get("samples_functional", f"/api/evaluations/runs/{fn['id']}/samples", params={"page": 1, "size": 20})
    get("samples_functional_page1_size1", f"/api/evaluations/runs/{fn['id']}/samples", params={"page": 1, "size": 1})
    get("samples_functional_failed", f"/api/evaluations/runs/{fn['id']}/samples", params={"overall_status": "failed"})
    get("samples_functional_review_pending", f"/api/evaluations/runs/{fn['id']}/samples", params={"review_filter": "pending"})
    get("samples_functional_review_reviewed", f"/api/evaluations/runs/{fn['id']}/samples", params={"review_filter": "reviewed"})
    get("samples_functional_issue", f"/api/evaluations/runs/{fn['id']}/samples", params={"issue": "empty_expected"})
    fn2 = create_run("兼容-功能全量-第二轮", ids["project"], [ids["good"], ids["bad"], ids["vague"]])
    record("execute_functional2_wait", execute(fn2["id"]))
    get("samples_functional2_prior", f"/api/evaluations/runs/{fn2['id']}/samples")

    # 2) 需求/测试点/接口链（证据快照、spec、指标差异）
    req_run = create_run(
        "兼容-需求链", ids["project"], [ids["requirement"]], target_type="requirement",
        metrics={"structure": True, "evidence_traceable": True, "state_consistency": True, "duplicate": True},
    )
    record("execute_requirement_wait", execute(req_run["id"]))
    tp_run = create_run(
        "兼容-测试点链", ids["project"], [ids["point"]], target_type="testpoint",
        metrics={"structure": True, "association": True, "expected_verifiable": True, "duplicate": True},
    )
    record("execute_testpoint_wait", execute(tp_run["id"]))
    api_run = create_run(
        "兼容-接口链", ids["project"], [ids["api_case"]], target_type="api_testcase",
        metrics={"contract_conformance": True, "request_completeness": True, "association": True, "traceability": True},
    )
    record("execute_api_wait", execute(api_run["id"]))

    # 3) LLM 部分降级（第一条 ok；第二条不可用）
    calls = {"n": 0}

    def partial(system, user, schema, **_kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            quote = "提交申请" if "提交申请" in user else "缺少预期结果"
            return EvaluationJudgeResult(findings=[EvaluationJudgeFinding(issue="预期结果不明确", severity="high", quote=quote)]), None
        raise LLMUnavailableError("兼容场景合成：AI 不可用")

    evaluation_service.call_structured = partial
    judge_run = create_run("兼容-LLM降级", ids["project"], [ids["good"], ids["bad"]], judge={"enabled": True})
    record("execute_judge_wait", execute(judge_run["id"]))
    get("samples_judge", f"/api/evaluations/runs/{judge_run['id']}/samples")
    evaluation_service.call_structured = forbid_llm

    # 4) 后台启动（stub 线程；不真实执行）→ running 报告；随后另建任务同步执行
    class _DummyThread:
        def __init__(self, *args, **kwargs):
            self.started = False

        def start(self):
            self.started = True

    original_threading = evaluation_service.threading
    evaluation_service.threading = SimpleNamespace(Thread=_DummyThread)
    try:
        bg = create_run("兼容-后台任务", ids["project"], [ids["good"]])
        record("execute_background", execute(bg["id"], wait=False))
        get("run_detail_background", f"/api/evaluations/runs/{bg['id']}")
        get("report_background", f"/api/evaluations/runs/{bg['id']}/report")
    finally:
        evaluation_service.threading = original_threading

    # 5) 执行失败（500）与失败报告；失败任务不伪装通过
    original_execute_samples = evaluation_service._execute_samples

    def boom(db, run):
        raise RuntimeError("兼容场景合成失败")

    evaluation_service._execute_samples = boom
    failed_run = create_run("兼容-执行失败", ids["project"], [ids["good"]])
    record("execute_failed_wait", execute(failed_run["id"]))
    get("run_detail_failed", f"/api/evaluations/runs/{failed_run['id']}")
    get("report_failed", f"/api/evaluations/runs/{failed_run['id']}/report")
    evaluation_service._execute_samples = original_execute_samples

    # 6) 复测：基线（失败样本）→ 预览 → 修复用例 → 预览变化 → 创建/执行/对比；旧报告不变；指纹漂移 409
    baseline = create_run("兼容-复测基线", ids["project"], [ids["bad"]])
    record("execute_recheck_baseline", execute(baseline["id"]))
    baseline_report_before = client.get(f"/api/evaluations/runs/{baseline['id']}/report").json()
    post("recheck_preview_before_fix", f"/api/evaluations/runs/{baseline['id']}/recheck", json={"dry_run": True})
    with SessionLocal() as db:
        case = db.get(TestCase, ids["bad"])
        case.expected_result = "审批通过后账号创建成功"
        case.steps = ["打开页面", "提交申请", "审批通过"]
        case.version += 1
        db.commit()
    preview = client.post(f"/api/evaluations/runs/{baseline['id']}/recheck", json={"dry_run": True})
    record("recheck_preview_after_fix", preview)
    recheck_run = client.post(
        f"/api/evaluations/runs/{baseline['id']}/recheck",
        json={"dry_run": False, "expected_fingerprint": preview.json().get("fingerprint")},
    )
    record("recheck_create", recheck_run)
    assert recheck_run.status_code == 200, recheck_run.text
    recheck_id = recheck_run.json()["id"]
    record("execute_recheck_wait", execute(recheck_id))
    get("report_recheck", f"/api/evaluations/runs/{recheck_id}/report")
    get("samples_recheck", f"/api/evaluations/runs/{recheck_id}/samples")
    get("report_baseline_after_recheck", f"/api/evaluations/runs/{baseline['id']}/report")
    record(
        "recheck_stale_fingerprint",
        client.post(
            f"/api/evaluations/runs/{baseline['id']}/recheck",
            json={"dry_run": False, "expected_fingerprint": "stale-fingerprint"},
        ),
    )
    # 预览再次调用，保证输出一致（不创建任务）
    post("recheck_preview_final", f"/api/evaluations/runs/{baseline['id']}/recheck", json={"dry_run": True})

    # 7) 历史零样本任务（直接落库；status=completed/total_samples=0）→ no_samples 报告
    with SessionLocal() as db:
        empty_run = EvaluationRun(
            project_id=ids["project"], name="兼容-零样本历史任务", target_type="functional_testcase",
            source_type="manual_selection", source_ref=None, status="completed", total_samples=0,
            config_snapshot={}, metric_summary={}, error_message="",
            scope_total=0, scope_truncated=False, calibration_eligible=False,
            completed_samples=0, failed_samples=0, skipped_samples=0,
        )
        db.add(empty_run)
        db.commit()
        empty_id = empty_run.id

    # 8) 所有 10 接口的常规读取/详情/错误/422
    get("overview_all", "/api/evaluations/overview")
    get("overview_project_a", "/api/evaluations/overview", params={"project_id": ids["project"]})
    get("overview_empty_project_b", "/api/evaluations/overview", params={"project_id": ids["project_b"]})
    get("runs_all", "/api/evaluations/runs", params={"page": 1, "size": 100})
    get("runs_empty_project_b", "/api/evaluations/runs", params={"project_id": ids["project_b"]})
    get("runs_page1_size2", "/api/evaluations/runs", params={"page": 1, "size": 2})
    for label, run_id in (
        ("fn", fn["id"]), ("fn2", fn2["id"]), ("req", req_run["id"]), ("tp", tp_run["id"]),
        ("api", api_run["id"]), ("judge", judge_run["id"]), ("bg", bg["id"]), ("failed", failed_run["id"]),
        ("baseline", baseline["id"]), ("recheck", recheck_id), ("empty", empty_id),
    ):
        get(f"run_detail_{label}_final", f"/api/evaluations/runs/{run_id}")
        get(f"report_{label}_final", f"/api/evaluations/runs/{run_id}/report")
        get(f"samples_{label}_final", f"/api/evaluations/runs/{run_id}/samples", params={"size": 50})
        samples_payload = client.get(f"/api/evaluations/runs/{run_id}/samples", params={"size": 50}).json()
        for item in samples_payload.get("items", []):
            get(f"sample_detail_{label}_{item['id']}", f"/api/evaluations/runs/{run_id}/samples/{item['id']}")

    # 明确错误分支
    get("error_run_404", "/api/evaluations/runs/999999")
    get("error_report_404", "/api/evaluations/runs/999999/report")
    get("error_samples_404", "/api/evaluations/runs/999999/samples")
    get("error_sample_404", "/api/evaluations/runs/999999/samples/1")
    patch("error_review_404", "/api/evaluations/runs/999999/samples/1/review", json={"human_review_status": "confirmed_issue"})
    post("error_execute_404", "/api/evaluations/runs/999999/execute", params={"wait": "true"})
    post("error_recheck_404", "/api/evaluations/runs/999999/recheck", json={"dry_run": True})
    post(
        "error_create_400",
        "/api/evaluations/runs",
        json={"project_id": 999999, "source_type": "manual_selection", "case_ids": [1]},
    )
    post("error_execute_completed_409", f"/api/evaluations/runs/{fn['id']}/execute", params={"wait": "true"})
    post("error_execute_running_409", f"/api/evaluations/runs/{bg['id']}/execute", params={"wait": "true"})
    get("error_review_filter_422", f"/api/evaluations/runs/{fn['id']}/samples", params={"review_filter": "bogus"})
    post("error_recheck_dry_run_422", f"/api/evaluations/runs/{baseline['id']}/recheck", json={"dry_run": "maybe"})
    return entries


def _probe_prod() -> list[dict[str, Any]]:
    from fastapi.testclient import TestClient

    from app.main import app

    client = TestClient(app)
    entries: list[dict[str, Any]] = []

    def record(label: str, response) -> None:
        entries.append({"label": label, "status": response.status_code, "body": response.json()})

    def get(label: str, url: str, **kwargs) -> None:
        record(label, client.get(url, **kwargs))

    get("overview", "/api/evaluations/overview")
    runs_resp = client.get("/api/evaluations/runs", params={"page": 1, "size": 500})
    record("runs", runs_resp)
    for run in runs_resp.json().get("items", []):
        rid = run["id"]
        get(f"run_detail_{rid}", f"/api/evaluations/runs/{rid}")
        get(f"report_{rid}", f"/api/evaluations/runs/{rid}/report")
        samples_resp = client.get(f"/api/evaluations/runs/{rid}/samples", params={"page": 1, "size": 500})
        record(f"samples_{rid}", samples_resp)
        for item in samples_resp.json().get("items", []):
            get(f"sample_detail_{rid}_{item['id']}", f"/api/evaluations/runs/{rid}/samples/{item['id']}")
    return entries


def probe_main(args: argparse.Namespace) -> int:
    entries = _probe_prod() if args.mode == "prod" else _probe_scenario()
    payload = {
        "mode": args.mode,
        "backend": str(Path(sys.modules["app"].__file__).resolve().parents[1]),
        "entries": entries,
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"probe={args.mode} entries={len(entries)} backend={payload['backend']} output={args.output}")
    return 0


# ---------------------------------------------------------------------------
# 编排：旧快照、生产副本、运行 probe、比较、证据、只读保护
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _storage_snapshot() -> dict:
    return {
        "db_sha256": _sha256(PROD_DB),
        "db_size": PROD_DB.stat().st_size,
        "db_mtime": PROD_DB.stat().st_mtime,
        "file_count": sum(1 for path in STORAGE.rglob("*") if path.is_file()),
    }


def _copy_sqlite(src: Path, dst: Path) -> None:
    source = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(str(dst))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


def _run_probe(python: str, backend_dir: Path, mode: str, output: Path, db_path: Path, runtime_root: Path) -> None:
    env = os.environ.copy()
    env.update(
        {
            "ATP_DATABASE_URL": f"sqlite:///{db_path}",
            "ATP_ALLURE_RESULTS_DIR": str(runtime_root / "allure"),
            "ATP_E2E_RUNS_ROOT": str(runtime_root / "e2e-runs"),
            "ATP_LLM_API_KEY": "",
            "ATP_LLM_BASE_URL": "http://127.0.0.1:9/v1",
            "ATP_ALLOW_PRIVATE_NETWORKS": "false",
            "ATP_SECRET_KEY": "synthetic-a2-3a-compat",
            "PYTHONPATH": str(backend_dir),
        }
    )
    cmd = [python, str(Path(__file__).resolve()), "--probe", "--mode", mode, "--output", str(output)]
    proc = subprocess.run(cmd, cwd=str(backend_dir), env=env, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise SystemExit(f"probe 失败（{mode}, {backend_dir}）：\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    print(proc.stdout.strip())


def _prepare_old_snapshot(work: Path, ref: str) -> Path:
    old_dir = work / "legacy"
    old_dir.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        ["git", "archive", ref, "backend"], cwd=str(ROOT), capture_output=True, timeout=120
    )
    if proc.returncode != 0:
        raise SystemExit(f"无法导出旧快照 {ref}：{proc.stderr.decode('utf-8', 'replace')}")
    tar = subprocess.run(["tar", "-x", "-C", str(old_dir)], input=proc.stdout, capture_output=True, timeout=120)
    if tar.returncode != 0:
        raise SystemExit(f"解包旧快照失败：{tar.stderr.decode('utf-8', 'replace')}")
    backend_dir = old_dir / "backend"
    assert (backend_dir / "app" / "main.py").is_file(), f"旧快照缺少 backend/app/main.py：{backend_dir}"
    return backend_dir


def _write_evidence(out: Path, scenario: dict, prod: dict, meta: dict) -> None:
    out.mkdir(parents=True, exist_ok=True)
    summary = {
        "meta": meta,
        "scenario": {key: value for key, value in scenario.items() if key not in ("old_entries", "new_entries")},
        "production_copy": {key: value for key, value in prod.items() if key not in ("old_entries", "new_entries")},
    }
    (out / "compat-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run_main(args: argparse.Namespace) -> int:
    out = Path(args.output_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    before = _storage_snapshot()
    work = Path(tempfile.mkdtemp(prefix="a2-3a-compat-"))
    try:
        python = str(BACKEND / ".venv" / "bin" / "python")
        old_backend = _prepare_old_snapshot(work, args.old_ref)
        new_backend = BACKEND

        # 生产库副本：只读源 backup 到两份副本
        prod_a, prod_b = work / "prod-old.db", work / "prod-new.db"
        _copy_sqlite(PROD_DB, prod_a)
        _copy_sqlite(PROD_DB, prod_b)
        old_prod_out, new_prod_out = work / "prod-old.json", work / "prod-new.json"
        _run_probe(python, old_backend, "prod", old_prod_out, prod_a, work / "run-old-prod")
        _run_probe(python, new_backend, "prod", new_prod_out, prod_b, work / "run-new-prod")
        old_prod = json.loads(old_prod_out.read_text(encoding="utf-8"))
        new_prod = json.loads(new_prod_out.read_text(encoding="utf-8"))
        prod_result = _compare_payloads(old_prod, new_prod, label="production_copy")
        prod_result["old_entries"] = old_prod["entries"]
        prod_result["new_entries"] = new_prod["entries"]
        (out / "prod-old.json").write_text(old_prod_out.read_text(encoding="utf-8"), encoding="utf-8")
        (out / "prod-new.json").write_text(new_prod_out.read_text(encoding="utf-8"), encoding="utf-8")

        # 同种子隔离场景：旧/新各自独立 DB
        old_db, new_db = work / "scenario-old.db", work / "scenario-new.db"
        old_out, new_out = work / "scenario-old.json", work / "scenario-new.json"
        _run_probe(python, old_backend, "scenario", old_out, old_db, work / "run-old")
        _run_probe(python, new_backend, "scenario", new_out, new_db, work / "run-new")
        old_scn = json.loads(old_out.read_text(encoding="utf-8"))
        new_scn = json.loads(new_out.read_text(encoding="utf-8"))
        scn_result = _compare_payloads(old_scn, new_scn, label="isolated_scenario")
        scn_result["old_entries"] = old_scn["entries"]
        scn_result["new_entries"] = new_scn["entries"]
        (out / "scenario-old.json").write_text(old_out.read_text(encoding="utf-8"), encoding="utf-8")
        (out / "scenario-new.json").write_text(new_out.read_text(encoding="utf-8"), encoding="utf-8")

        after = _storage_snapshot()
        meta = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "old_ref": args.old_ref,
            "old_commit": subprocess.run(["git", "rev-parse", args.old_ref], cwd=str(ROOT), capture_output=True, text=True).stdout.strip(),
            "current_commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip(),
            "prod_db_before": before,
            "prod_db_after": after,
            "prod_db_unchanged": before == after,
            "note": "生产库副本只读（SQLite backup 到临时目录）；旧/新代码均只读副本；正式 DB/storage 未被写入；时间字段归一后比较，另报告字段顺序差异。",
        }
        _write_evidence(out, scn_result, prod_result, meta)

        print(f"生产库副本只读比较（{prod_result['endpoint_count']} 项）：{'PASS' if prod_result['ok'] else 'FAIL'}；raw 相同 {prod_result['identical_raw']}，归一后相同 {prod_result['identical_normalized']}")
        print(f"同种子隔离场景比较（{scn_result['endpoint_count']} 项）：{'PASS' if scn_result['ok'] else 'FAIL'}；raw 相同 {scn_result['identical_raw']}，归一后相同 {scn_result['identical_normalized']}")
        print(f"字段顺序差异：生产库 {len(prod_result['key_order_diffs'])} 项；场景 {len(scn_result['key_order_diffs'])} 项")
        print(f"正式库只读保护：{'PASS' if meta['prod_db_unchanged'] else 'FAIL'}（sha256/mtime/size/storage 文件数前后一致）")
        if not (prod_result["ok"] and scn_result["ok"] and meta["prod_db_unchanged"]):
            print("存在差异，详见 compat-summary.json / prod-old-new / scenario-old-new")
            return 1
        print(f"证据目录：{out}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def compare_only_main(args: argparse.Namespace) -> int:
    old = json.loads(Path(args.old).read_text(encoding="utf-8"))
    new = json.loads(Path(args.new).read_text(encoding="utf-8"))
    result = _compare_payloads(old, new, label="manual")
    print(json.dumps({k: v for k, v in result.items() if k not in ("old_entries", "new_entries")}, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A2-3A 新旧响应兼容性验证（生产库副本只读 + 同种子隔离场景）")
    parser.add_argument("--probe", action="store_true", help="内部模式：在目标代码快照中运行并输出响应 JSON")
    parser.add_argument("--mode", choices=["scenario", "prod"], default="scenario")
    parser.add_argument("--output", help="probe 输出路径")
    parser.add_argument("--output-dir", default=str(ROOT / "docs" / "test-reports" / "review" / "20261217-a2-3a-evaluations" / "compat"))
    parser.add_argument("--old-ref", default=DEFAULT_OLD_REF)
    parser.add_argument("--compare-only", action="store_true")
    parser.add_argument("--old")
    parser.add_argument("--new")
    args = parser.parse_args(argv)
    if args.probe:
        if not args.output:
            parser.error("--probe 需要 --output")
        return probe_main(args)
    if args.compare_only:
        if not (args.old and args.new):
            parser.error("--compare-only 需要 --old 与 --new")
        return compare_only_main(args)
    return run_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
