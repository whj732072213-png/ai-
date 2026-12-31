#!/usr/bin/env python3
"""N1-1 浏览器显示验证编排：隔离临时 DB/端口，构造历史 overall_status=NULL 报告，验证前端显示「结果不完整」。

不写正式 DB/storage、不重启正式服务、不调用真实 LLM；只读页面。证据输出到
docs/test-reports/review/20261217-night-hardening/N1-browser/。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
E2E_RUNNER = ROOT / "e2e-runner"
STORAGE = BACKEND / "storage"
PROD_DB = STORAGE / "autotest.db"
NODE_SCRIPT = E2E_RUNNER / "scripts" / "evaluation-p1-unknown-browser.mjs"
DEFAULT_OUT = ROOT / "docs" / "test-reports" / "review" / "20261217-night-hardening" / "N1-browser"

# 复用既有浏览器编排的隔离辅助（同目录脚本；无模块级副作用）。
_spec = importlib.util.spec_from_file_location(
    "eval_browser_orchestrator", ROOT / "scripts" / "verify-evaluation-browser-regression.py"
)
_orch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_orch)


def _post_json(url: str, payload: dict):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST", headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def _seed_unknown_run(db_path: Path, base_url: str) -> dict:
    """真实 HTTP 创建项目；直接向迁移 schema 临时库写入 completed run + 1 条 overall_status=NULL 样本。"""
    status, project = _post_json(f"{base_url}/api/projects", {"name": "N1 未知状态浏览器验证"})
    assert status == 200, project
    project_id = project["id"]
    con = sqlite3.connect(str(db_path))
    try:
        cur = con.execute(
            "INSERT INTO evaluation_run (project_id, name, target_type, source_type, status, config_snapshot, target_snapshot, "
            "total_samples, completed_samples, failed_samples, skipped_samples, metric_summary, error_message, scope_total, scope_truncated, calibration_eligible) "
            "VALUES (?, 'N1 历史未知状态报告', 'functional_testcase', 'manual_selection', 'completed', '{}', '[]', 1, 1, 0, 0, '{}', '', 1, 0, 0)",
            (project_id,),
        )
        run_id = cur.lastrowid
        con.execute(
            "INSERT INTO evaluation_sample_result (run_id, target_ref, target_snapshot, rule_results, reference_results, judge_results, "
            "overall_status, issue_codes, human_review_status, human_review_note) VALUES (?, 'case:1', '{}', '{}', '{}', '{}', NULL, '[]', NULL, '')",
            (run_id,),
        )
        con.commit()
        return {"project_id": project_id, "run_id": run_id}
    finally:
        con.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="N1-1 历史未知状态报告浏览器显示验证（隔离临时环境）")
    parser.add_argument("--output", default=str(DEFAULT_OUT))
    args = parser.parse_args()
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    for name in ("result.json", "summary.json", "server.log", "node.log"):
        (out / name).unlink(missing_ok=True)

    before = _orch._storage_snapshot()
    runtime = Path(tempfile.mkdtemp(prefix="atp-n1-p1-browser-"))
    db_path = runtime / "n1-browser.db"
    port = _orch._free_port()
    assert port not in _orch.FORBIDDEN_PORTS
    base_url = f"http://127.0.0.1:{port}"
    env = _orch._runtime_env(db_path, runtime)
    server_log = runtime / "server.log"
    server_proc = None
    try:
        backend_python = str(BACKEND / ".venv" / "bin" / "python")
        node = shutil.which("node")
        if not node:
            raise SystemExit("未找到 node")
        dist_index = ROOT / "frontend" / "dist" / "index.html"
        dist_entry = re.search(r"assets/index-[A-Za-z0-9_-]+\.js", dist_index.read_text(encoding="utf-8")).group(0)
        with server_log.open("w", encoding="utf-8") as log_handle:
            server_proc = subprocess.Popen(
                [backend_python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=str(BACKEND), env=env, stdout=log_handle, stderr=subprocess.STDOUT,
            )
        if not _orch._wait_health(base_url, server_proc):
            tail = server_log.read_text(encoding="utf-8", errors="replace")[-2500:] if server_log.exists() else ""
            raise SystemExit(f"临时后端启动失败：\n{tail}")
        seed = _seed_unknown_run(db_path, base_url)
        node_env = os.environ.copy()
        node_env["PLAYWRIGHT_BROWSERS_PATH"] = str(E2E_RUNNER / ".pw-browsers")
        proc = subprocess.run(
            [node, str(NODE_SCRIPT), base_url, str(out), str(seed["project_id"]), str(seed["run_id"])],
            cwd=str(E2E_RUNNER), env=node_env, capture_output=True, text=True, timeout=180,
        )
        (out / "node.log").write_text(proc.stdout + "\n--- stderr ---\n" + proc.stderr, encoding="utf-8")
        for line in (proc.stdout + proc.stderr).splitlines():
            if line.startswith(("PASS:", "FAIL:", "SUMMARY:")):
                print(line)
        after = _orch._storage_snapshot()
        result = json.loads((out / "result.json").read_text(encoding="utf-8")) if (out / "result.json").exists() else {}
        summary = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "base_url": base_url, "port": port, "runtime": str(runtime), "seed": seed,
            "served_dist_entry": dist_entry, "node_exit": proc.returncode,
            "checks_total": result.get("checks_total"), "checks_failed": result.get("checks_failed"),
            "formal_db_before": before, "formal_db_after": after, "formal_db_unchanged": before == after,
            "isolation": {"database": str(db_path), "llm_key": "", "note": "临时 DB/端口/目录；只读页面；不写正式数据/不调真实模型。"},
        }
        (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if server_log.exists():
            shutil.copy2(server_log, out / "server.log")
        print(f"正式库只读保护：{'PASS' if summary['formal_db_unchanged'] else 'FAIL'}；node_exit={proc.returncode}")
        return 0 if proc.returncode == 0 and summary["formal_db_unchanged"] else 1
    finally:
        if server_proc is not None and server_proc.poll() is None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server_proc.kill()
        shutil.rmtree(runtime, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
