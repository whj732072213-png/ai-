#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方案 72：重建沙箱跟练项目（项目 7「新手跟练-员工管理」）的 Web E2E fixture。

清空 E2E 模块后，手册第 2 章跟练需要一条真实可执行的公开示例数据：
  环境「本地示例站」（Mock 4173）/ 场景「员工新增冒烟」/ 套件「员工管理回归链」/ 一次运行。
只写沙箱（默认 http://127.0.0.1:8100），只创建/更新上述对象，不动设计资产与其他项目。

用法：
  backend/.venv/bin/python scripts/seed-guide-e2e-fixture.py --run
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

BASE = os.environ.get("ATP_BASE_URL", "http://127.0.0.1:8100").rstrip("/")
ROOT = Path(__file__).resolve().parents[1]
OUT = Path(
    os.environ.get(
        "ATP_GUIDE_E2E_OUT",
        str(ROOT / "docs" / "test-reports" / "review" / "20261215-workbench-impact-web-e2e-rebuild" / "web-e2e" / "sandbox"),
    )
)
OUT.mkdir(parents=True, exist_ok=True)
PROJECT_NAME = "新手跟练-员工管理"
ENV_NAME = "本地示例站"
ENV_CODE = "demo-local"
SCENARIO_NAME = "员工新增冒烟"
SCENARIO_CODE = "demo-employee-create"
SUITE_NAME = "员工管理回归链"
MOCK = os.environ.get("ATP_MOCK_URL", "http://127.0.0.1:4173").rstrip("/")
WAIT_TIMEOUT = int(os.environ.get("ATP_GUIDE_WAIT_TIMEOUT", "600"))
TERMINAL = {"passed", "failed", "error", "cancelled", "interrupted"}

STEPS = [
    {"action": "navigate", "url": "/form"},
    {"action": "fill", "target": {"type": "label", "name": "员工姓名"}, "value": "走查用户"},
    {"action": "click", "target": {"type": "role", "role": "button", "name": "保存"}},
    {"action": "assert_text", "target": {"type": "css", "name": "#toast"}, "expected": "保存成功"},
]
CLEANUP = [{"action": "navigate", "url": "/list"}]


def req(method: str, path: str, payload=None, timeout: int = 60):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return response.status, (json.loads(body) if body else None)
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body)
        except Exception:
            parsed = {"detail": body[:400]}
        return error.code, parsed


def get(path: str):
    status, data = req("GET", path)
    if status >= 300:
        raise RuntimeError(f"GET {path} -> {status}: {str(data)[:300]}")
    return data


def items(path: str):
    data = get(path)
    return data.get("items", []) if isinstance(data, dict) else data


def main(argv) -> int:
    run = "--run" in argv
    projects = items("/api/projects?page=1&size=500")
    project = next((p for p in projects if p.get("name") == PROJECT_NAME), None)
    if not project:
        raise RuntimeError(f"找不到项目「{PROJECT_NAME}」")
    project_id = int(project["id"])

    envs = items(f"/api/e2e/environments?project_id={project_id}&page=1&size=500")
    env = next((e for e in envs if e.get("code") == ENV_CODE), None)
    env_payload = {
        "name": ENV_NAME,
        "code": ENV_CODE,
        "base_url": MOCK,
        "allow_origins": [MOCK],
        "project_id": project_id,
        "isolated": True,
        "auth_mode": "none",
        "enabled": True,
    }
    if env:
        status, env_data = req("PUT", f"/api/e2e/environments/{env['id']}", env_payload)
    else:
        status, env_data = req("POST", "/api/e2e/environments", env_payload)
    if status >= 300:
        raise RuntimeError(f"保存环境失败：{status} {env_data}")

    scenarios = items(f"/api/e2e/scenarios?project_id={project_id}&page=1&size=500")
    scenario = next((s for s in scenarios if s.get("code") == SCENARIO_CODE), None)
    scenario_payload = {
        "name": SCENARIO_NAME,
        "code": SCENARIO_CODE,
        "module": "跟练",
        "project_id": project_id,
        "description": "跟练用：打开示例站表单、填写员工姓名、保存并验证成功提示。",
        "priority": "P1",
        "preconditions": [],
        "steps": STEPS,
        "cleanup_steps": CLEANUP,
        "source": "manual",
        "requires_write": True,
        "enabled": True,
        "schema_version": "1.0",
        "suggested_mode": "smoke",
    }
    if scenario:
        status, scenario_data = req("PUT", f"/api/e2e/scenarios/{scenario['id']}", scenario_payload)
    else:
        status, scenario_data = req("POST", "/api/e2e/scenarios", scenario_payload)
    if status >= 300:
        raise RuntimeError(f"保存场景失败：{status} {scenario_data}")
    scenario_id = int(scenario_data["id"])
    status, review = req(
        "POST",
        "/api/e2e/scenarios/bulk-review",
        {"ids": [scenario_id], "action": "approve", "reason": "跟练 fixture", "reviewer": "ui"},
    )
    if status >= 300:
        raise RuntimeError(f"审核场景失败：{status} {review}")

    suites = items(f"/api/e2e/suites?project_id={project_id}&page=1&size=500")
    suite = next((s for s in suites if s.get("name") == SUITE_NAME), None)
    suite_payload = {
        "name": SUITE_NAME,
        "description": "跟练 fixture：员工新增冒烟。",
        "project_id": project_id,
        "setup_refs": [],
        "scenario_refs": [{"scenario_id": scenario_id}],
        "teardown_refs": [],
        "config": {},
        "enabled": True,
    }
    if suite:
        status, suite_data = req("PUT", f"/api/e2e/suites/{suite['id']}", suite_payload)
    else:
        status, suite_data = req("POST", "/api/e2e/suites", suite_payload)
    if status >= 300:
        raise RuntimeError(f"保存套件失败：{status} {suite_data}")

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base": BASE,
        "project_id": project_id,
        "environment_id": int(env_data["id"]),
        "scenario_id": scenario_id,
        "suite_id": int(suite_data["id"]),
        "review": review,
    }
    if run:
        status, created = req(
            "POST",
            "/api/e2e/runs",
            {"suite_id": result["suite_id"], "environment_id": result["environment_id"], "config": {"headless": True}, "execution_mode": "smoke"},
        )
        if status >= 300:
            raise RuntimeError(f"创建执行失败：{status} {created}")
        run_id = int(created["run_id"])
        started = time.time()
        detail = None
        while time.time() - started < WAIT_TIMEOUT:
            detail = get(f"/api/e2e/runs/{run_id}")
            if detail.get("status") in TERMINAL:
                break
            time.sleep(1.5)
        if not detail or detail.get("status") not in TERMINAL:
            raise TimeoutError(f"跟练 run #{run_id} 未终态")
        result["run"] = {
            "id": run_id,
            "status": detail.get("status"),
            "total": detail.get("total_count"),
            "passed": detail.get("passed_count"),
            "failed": detail.get("failed_count"),
            "duration_ms": detail.get("duration_ms"),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    path = OUT / f"guide-fixture-{datetime.now().strftime('%H%M%S')}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("evidence:", path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
