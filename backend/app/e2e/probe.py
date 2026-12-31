"""页面探测与单定位器验证（方案 58 · 迭代 2A）。

只读：打开页面、采集元素、验证定位器；不点击/不填写/不执行场景。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

from sqlalchemy.orm import Session

from app.core.config import BACKEND_ROOT
from app.core.runtime_env import NODE_MIN_VERSION, NODE_RULE
from app.e2e import case_draft as case_draft_service
from app.e2e.validation import web_origin
from app.e2e.runner_manager import (
    BROWSERS_PATH,
    RUNNER_DIR,
    build_runner_env,
    check_node_version,
    kill_tree,
)
from app.models import E2EEnvironment, E2ELocatorCheck, E2EScenario

PROBE_TIMEOUT_SECONDS = 90
PROBE_ROOT = BACKEND_ROOT / "storage" / "e2e-probes"
MAX_ELEMENTS = 200
MAX_SCREENSHOT_BYTES = 3 * 1024 * 1024


class ProbeError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _allowed_origins(env: E2EEnvironment) -> list[str]:
    origins = []
    for value in [env.base_url, *(env.allow_origins or [])]:
        origin = web_origin(value or "")
        if origin and origin not in origins:
            origins.append(origin)
    return origins


def _target_url(scenario: E2EScenario, env: E2EEnvironment, requested: str | None) -> str:
    url = (requested or "").strip()
    if not url:
        for step in scenario.steps or []:
            if isinstance(step, dict) and step.get("action") == "navigate" and step.get("url"):
                url = str(step["url"])
                break
    url = url or "/"
    if url.startswith("${base_url}"):
        url = url[len("${base_url}"):] or "/"
    if url.startswith("/"):
        resolved = urljoin(env.base_url.rstrip("/") + "/", url.lstrip("/"))
    else:
        resolved = url
    origin = web_origin(resolved)
    if origin is None:
        raise ProbeError("探测 URL 格式非法（只支持 http/https）", 400)
    if origin not in _allowed_origins(env):
        raise ProbeError(f"探测 URL 不在环境允许域名内：{origin}", 400)
    return resolved


def build_locators(scenario: E2EScenario) -> list[dict]:
    locators: list[dict] = []
    for phase, steps in (("main", scenario.steps or []), ("cleanup", scenario.cleanup_steps or [])):
        for index, step in enumerate(steps):
            if not isinstance(step, dict):
                continue
            target = step.get("target")
            if not isinstance(target, dict) or not target.get("type"):
                continue
            locators.append(
                {
                    "phase": phase,
                    "index": index,
                    "action": str(step.get("action") or ""),
                    "target": target,
                    "scope": step.get("scope"),
                    "match": step.get("match") or "unique",
                }
            )
    return locators[:100]


def _probe_dir(scenario_id: int) -> Path:
    directory = PROBE_ROOT / f"scenario-{scenario_id}-{uuid.uuid4().hex[:8]}"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def run_probe(scenario: E2EScenario, env: E2EEnvironment, requested_url: str | None = None, *,
              locators: list[dict] | None = None, work_dir: Path | None = None) -> dict:
    """同步执行 probe CLI（≤90s），返回原始 result（含 check 列表与截图路径）。"""
    node = shutil.which("node")
    if not node:
        raise ProbeError(
            f"未找到 node 可执行文件（需要 Node ≥{NODE_MIN_VERSION}；{NODE_RULE}）", 502
        )
    version_error = check_node_version(node)
    if version_error:
        raise ProbeError(f"E2E Runner 无法启动：{version_error}", 502)
    if not (RUNNER_DIR / "src" / "probe.mjs").exists():
        raise ProbeError("E2E Runner 缺少 probe.mjs", 502)
    directory = work_dir or _probe_dir(scenario.id)
    task_file = directory / "task.json"
    result_file = directory / "result.json"
    url = _target_url(scenario, env, requested_url)
    if locators is None:
        locators = build_locators(scenario)
    task = {
        "baseUrl": env.base_url,
        "allowOrigins": _allowed_origins(env),
        "artifactDir": "" if work_dir else str(directory),
        "probe": {"url": url, "locators": locators, "includeInventory": True, **({"repairReview": True} if work_dir else {})},
        "config": {
            "headless": True,
            "timeoutMs": 5000,
            "navigationTimeoutMs": 10000,
            "viewport": {"width": 1440, "height": 900},
        },
    }
    task_file.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
    env_vars = build_runner_env()
    env_vars["PLAYWRIGHT_BROWSERS_PATH"] = str(BROWSERS_PATH)
    cmd = [
        node,
        str(RUNNER_DIR / "src" / "probe.mjs"),
        "--task-file",
        str(task_file),
        "--result-file",
        str(result_file),
    ]
    proc = subprocess.Popen(
        cmd,
        cwd=str(RUNNER_DIR),
        env=env_vars,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=PROBE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        kill_tree(proc.pid)
        raise ProbeError(f"页面探测超时（>{PROBE_TIMEOUT_SECONDS}s）", 502) from None
    if not result_file.exists():
        detail = (stderr or stdout or "").strip()[-500:]
        raise ProbeError(f"探测进程未产出结果（exit={proc.returncode}）：{detail}", 502)
    try:
        result = json.loads(result_file.read_text(encoding="utf-8"))
    except Exception as error:  # noqa: BLE001
        raise ProbeError(f"探测结果解析失败：{error}", 502) from error
    result["_directory"] = str(directory)
    result["_target_url"] = url
    return result


def _screenshot_data_url(result: dict) -> str:
    path = result.get("screenshot_path") or ""
    if not path:
        return ""
    try:
        file = Path(path)
        if not file.exists() or file.stat().st_size > MAX_SCREENSHOT_BYTES:
            return ""
        return "data:image/png;base64," + base64.b64encode(file.read_bytes()).decode("ascii")
    except OSError:
        return ""


def persist_checks(db: Session, scenario: E2EScenario, result: dict) -> list[E2ELocatorCheck]:
    page = result.get("page") or {}
    rows: list[E2ELocatorCheck] = []
    for check in result.get("checks") or []:
        row = E2ELocatorCheck(
            project_id=scenario.project_id,
            scenario_id=scenario.id,
            phase=str(check.get("phase") or "main")[:16],
            step_index=int(check.get("index") or 0),
            action=str(check.get("action") or "")[:32],
            locator=check.get("locator") or {},
            status=str(check.get("status") or "")[:16],
            match_count=int(check.get("match_count") or 0),
            page_url=str(page.get("url") or "")[:512],
            page_title=str(page.get("title") or "")[:255],
            screenshot_path=str(result.get("screenshot_path") or "")[:512],
            dom_excerpt=str(result.get("dom_excerpt") or "")[:8000],
            detail={
                "visible": bool(check.get("visible")),
                "text": str(check.get("text") or "")[:300],
                "error": check.get("error"),
                "scope": check.get("scope"),
                "scope_status": check.get("scope_status"),
                "match": check.get("match"),
            },
            checked_by="ui",
        )
        db.add(row)
        rows.append(row)
    return rows


def apply_verification(scenario: E2EScenario, result: dict) -> None:
    """探测成功后更新 verification.locator/navigation；断言仍由人工/执行验证。"""
    if not (case_draft_service.is_ai_scenario(scenario) or scenario.source_meta):
        return
    meta = dict(scenario.source_meta or {})
    verification = case_draft_service.verification_map(scenario)
    checks = result.get("checks") or []
    target_checks = [item for item in checks if item.get("status")]
    if target_checks and all(item.get("status") == "verified" for item in target_checks):
        verification["locator"] = {"state": "verified", "ack_required": False, "policy": "browser_probe", "updated_at": _now_iso()}
    elif target_checks:
        verification["locator"] = {"state": "unverified", "ack_required": True, "policy": "browser_probe_failed", "updated_at": _now_iso()}
        notes = list(meta.get("risk_notes") or [])
        failed = [item for item in target_checks if item.get("status") != "verified"]
        note = f"定位器验证未通过 {len(failed)} 个（not_found/multiple/low_confidence），请修改后重试"
        if note not in notes:
            notes.append(note)
        meta["risk_notes"] = notes[:10]
        # 已审核场景的定位器被真实探测判失败：退回草稿，避免“已通过”继续执行坏定位器
        if scenario.review_status == "approved":
            scenario.review_status = "draft"
    page_url = str((result.get("page") or {}).get("url") or "")
    target_url = str(result.get("_target_url") or "")
    if page_url and (not target_url or page_url.rstrip("/") == target_url.rstrip("/")):
        verification["navigation"] = {"state": "verified", "ack_required": False, "policy": "browser_probe", "updated_at": _now_iso()}
    elif page_url:
        verification["navigation"] = {"state": "unverified", "ack_required": True, "policy": "browser_probe_redirect", "updated_at": _now_iso()}
    meta["verification"] = verification
    meta["probe"] = {
        "checked_at": _now_iso(),
        "page_url": str((result.get("page") or {}).get("url") or "")[:512],
        "page_title": str((result.get("page") or {}).get("title") or "")[:255],
        "element_count": int((result.get("page") or {}).get("element_count") or 0),
        "status": str(result.get("status") or ""),
        "checks": len(checks),
    }
    scenario.source_meta = meta


def probe_scenario(db: Session, scenario: E2EScenario, env: E2EEnvironment, requested_url: str | None = None) -> dict:
    result = run_probe(scenario, env, requested_url)
    rows = persist_checks(db, scenario, result)
    if result.get("status") != "ERROR":
        apply_verification(scenario, result)
    db.commit()
    for row in rows:
        db.refresh(row)
    return {
        "scenario_id": scenario.id,
        "status": result.get("status") or "ERROR",
        "page": result.get("page") or {},
        "checks": result.get("checks") or [],
        "summary": {
            "total": len(result.get("checks") or []),
            "verified": sum(1 for item in (result.get("checks") or []) if item.get("status") == "verified"),
            "not_found": sum(1 for item in (result.get("checks") or []) if item.get("status") == "not_found"),
            "multiple": sum(1 for item in (result.get("checks") or []) if item.get("status") == "multiple"),
            "low_confidence": sum(1 for item in (result.get("checks") or []) if item.get("status") == "low_confidence"),
        },
        "screenshot_data_url": _screenshot_data_url(result),
        "dom_excerpt": str(result.get("dom_excerpt") or "")[:4000],
        "error": result.get("error"),
        "checked_at": _now_iso(),
    }
