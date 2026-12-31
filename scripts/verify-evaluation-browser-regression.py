#!/usr/bin/env python3
"""A2-3A 评测核心浏览器交互回归编排（隔离临时 DB/端口/目录；绝不写正式 DB/storage、不调真实 LLM）。

流程：
1) 校验正式 DB/storage 只读快照（sha256/size/mtime/文件数）；
2) 在系统临时目录创建空 SQLite + 临时 Allure/E2E 目录，选非 8000/8100 的空闲 loopback 端口；
3) 用显式 ATP_* 环境变量启动 uvicorn（覆盖 backend/.env；ATP_LLM_API_KEY 置空，judge 关闭）；
4) 空库由 lifespan 迁移到 head；通过内部 `--seed-runtime` 子进程播种项目/需求/规则/测试点/用例，
   并用真实 HTTP 创建/执行主任务与历史任务、创建待执行任务、落库失败任务；
5) 运行 Playwright 脚本 `e2e-runner/scripts/evaluation-contract-browser.mjs`（任务列表/报告/样本详情/
   复核/历史复核预填/失败报告语义），保存截图、result.json、server.log；
6) 核对正式 DB/storage 未变；清理临时运行目录（证据目录保留）。

用法（仓库根目录）：
    backend/.venv/bin/python scripts/verify-evaluation-browser-regression.py
    backend/.venv/bin/python scripts/verify-evaluation-browser-regression.py --output /tmp/eval-browser-out
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
E2E_RUNNER = ROOT / "e2e-runner"
STORAGE = BACKEND / "storage"
PROD_DB = STORAGE / "autotest.db"
BROWSER_SCRIPT = E2E_RUNNER / "scripts" / "evaluation-contract-browser.mjs"
DEFAULT_OUT = ROOT / "docs" / "test-reports" / "review" / "20261217-a2-3a-evaluations" / "browser"
FORBIDDEN_PORTS = {8000, 8100}
PROJECT_NAME = "A2-3A 浏览器回归项目"
MAIN_NAME = "A2-3A 浏览器回归任务"
HISTORY_NAME = "A2-3A 浏览器回归-历史复核"
FAILED_NAME = "A2-3A 浏览器回归-执行失败"
PENDING_NAME = "A2-3A 浏览器回归-待执行"


# ---------------------------------------------------------------------------
# 内部：在临时运行库中播种并创建任务（独立子进程；不接触正式环境）
# ---------------------------------------------------------------------------


def _http_json(method: str, url: str, payload: dict | None = None, timeout: float = 30.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def seed_runtime(db_path: Path, base_url: str, meta_path: Path) -> int:
    os.environ["ATP_DATABASE_URL"] = f"sqlite:///{db_path}"
    os.environ["ATP_LLM_API_KEY"] = ""
    os.environ["ATP_LLM_BASE_URL"] = "http://127.0.0.1:9/v1"
    os.environ["ATP_ALLOW_PRIVATE_NETWORKS"] = "false"
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from app.core.db import SessionLocal
    from app.models import BusinessRule, Document, EvaluationRun, Project, Requirement, TestCase, TestPoint

    with SessionLocal() as db:
        project = Project(name=PROJECT_NAME)
        empty_project = Project(name="A2-3A 浏览器回归空项目")
        db.add_all([project, empty_project])
        db.flush()
        doc = Document(
            project_id=project.id, name="评测依据.md", doc_type="markdown",
            raw="员工入职需主管审批。审批通过后才能创建员工账号。", content_hash="browser-doc-hash", version=1,
        )
        db.add(doc)
        db.flush()
        req = Requirement(
            project_id=project.id, document_id=doc.id, title="员工入职审批",
            description="审批通过后创建账号。", reasoning_type="explicit", review_status="draft",
            priority="P1", fingerprint="browser-fp-req",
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
            fingerprint="browser-fp-tp",
        )
        db.add(point)
        db.flush()
        good = TestCase(
            project_id=project.id, requirement_id=req.id, test_point_id=point.id, name="正常入职审批",
            steps=["打开页面", "提交申请", "审批通过"],
            expected_result="审批状态变为已提交并生成员工账号记录", case_type="functional", status="approved",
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
        db.commit()
        ids = {"project": project.id, "empty_project": empty_project.id, "good": good.id, "bad": bad.id, "vague": vague.id}

    def create_run(name: str, case_ids: list[int], execute: bool = True) -> int:
        status, body = _http_json(
            "POST", f"{base_url}/api/evaluations/runs",
            {"project_id": ids["project"], "source_type": "manual_selection", "case_ids": case_ids, "name": name},
        )
        assert status == 200, body
        run_id = body["id"]
        if execute:
            status, executed = _http_json("POST", f"{base_url}/api/evaluations/runs/{run_id}/execute?wait=true")
            assert status == 200, executed
        return run_id

    main_run = create_run(MAIN_NAME, [ids["good"], ids["bad"], ids["vague"]])
    history_run = create_run(HISTORY_NAME, [ids["good"], ids["bad"], ids["vague"]])
    pending_run = create_run(PENDING_NAME, [ids["good"]], execute=False)

    # 失败任务：直接落库，避免真实执行异常；报告据此给出 execution_failed / 执行失败不等于质量良好。
    with SessionLocal() as db:
        failed = EvaluationRun(
            project_id=ids["project"], name=FAILED_NAME, target_type="functional_testcase",
            source_type="manual_selection", source_ref=None, status="failed",
            config_snapshot={"judge": {"enabled": False}}, metric_summary={},
            error_message="浏览器回归合成执行失败", total_samples=0, completed_samples=0,
            failed_samples=0, skipped_samples=0, scope_total=0, scope_truncated=False,
            calibration_eligible=False,
        )
        db.add(failed)
        db.commit()
        failed_run = failed.id

    meta = {
        **ids,
        "main_run": main_run,
        "history_run": history_run,
        "pending_run": pending_run,
        "failed_run": failed_run,
        "main_name": MAIN_NAME,
        "history_name": HISTORY_NAME,
        "pending_name": PENDING_NAME,
        "failed_name": FAILED_NAME,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"seed: project={ids['project']} main_run={main_run} history_run={history_run} pending_run={pending_run} failed_run={failed_run}")
    return 0


# ---------------------------------------------------------------------------
# 编排
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _storage_snapshot() -> dict:
    exists = PROD_DB.is_file()
    return {
        "db_sha256": _sha256(PROD_DB) if exists else None,
        "db_size": PROD_DB.stat().st_size if exists else None,
        "db_mtime": PROD_DB.stat().st_mtime if exists else None,
        "file_count": sum(1 for path in STORAGE.rglob("*") if path.is_file()),
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    if port in FORBIDDEN_PORTS:
        return _free_port()
    return port


def _wait_health(base_url: str, proc: subprocess.Popen, timeout: float = 45.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(f"{base_url}/health", timeout=2) as response:
                if response.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(0.3)
    return False


def _runtime_env(db_path: Path, runtime: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "ATP_DATABASE_URL": f"sqlite:///{db_path}",
            "ATP_ALLURE_RESULTS_DIR": str(runtime / "allure"),
            "ATP_E2E_RUNS_ROOT": str(runtime / "e2e-runs"),
            "ATP_LLM_API_KEY": "",
            "ATP_LLM_BASE_URL": "http://127.0.0.1:9/v1",
            "ATP_ALLOW_PRIVATE_NETWORKS": "false",
            "ATP_SECRET_KEY": "synthetic-a2-3a-browser",
            "PYTHONPATH": str(BACKEND),
        }
    )
    return env


def run_main(args: argparse.Namespace) -> int:
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)
    # 每次独立存证，防止误删同目录图片或将旧的通过结果当作本次证据。
    if any(out.iterdir()):
        out = Path(tempfile.mkdtemp(prefix="run-", dir=out))
    print(f"本次浏览器证据目录 {out}")

    before = _storage_snapshot()
    runtime = Path(tempfile.mkdtemp(prefix="a2-3a-eval-browser-"))
    assert runtime.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()), "临时运行目录必须在系统临时目录"
    db_path = runtime / "browser.db"
    assert not db_path.resolve().is_relative_to(STORAGE.resolve()), "临时 DB 不得位于正式 storage"
    port = _free_port()
    assert port not in FORBIDDEN_PORTS, "浏览器回归不得使用正式/沙箱端口 8000/8100"
    base_url = f"http://127.0.0.1:{port}"
    env = _runtime_env(db_path, runtime)
    build_dir = (ROOT / "frontend" / (os.getenv("ATP_BUILD_OUT_DIR") or "dist")).resolve()
    dist_index = build_dir / "index.html"
    if not dist_index.is_file():
        raise SystemExit("缺少 frontend/dist/index.html；请先 cd frontend && npm run build")
    dist_html = dist_index.read_text(encoding="utf-8")
    dist_match = re.search(r"assets/index-[A-Za-z0-9_-]+\.js", dist_html)
    if not dist_match:
        raise SystemExit("frontend/dist/index.html 未找到入口脚本；请重新构建")
    dist_entry = dist_match.group(0)
    dist_entry_path = build_dir / dist_entry
    dist_entry_sha = _sha256(dist_entry_path)
    env["ATP_BROWSER_TEST_DIST"] = str(build_dir)
    server_log = runtime / "server.log"
    server_proc: subprocess.Popen | None = None
    node_exit = 1
    try:
        backend_python = str(BACKEND / ".venv" / "bin" / "python")
        node = shutil.which("node")
        if not node:
            raise SystemExit("未找到 node（请先满足运行环境）")
        if not BROWSER_SCRIPT.is_file():
            raise SystemExit(f"缺少浏览器脚本：{BROWSER_SCRIPT}")
        if not (E2E_RUNNER / ".pw-browsers").is_dir():
            raise SystemExit(f"缺少 Playwright 浏览器目录：{E2E_RUNNER / '.pw-browsers'}")

        with server_log.open("w", encoding="utf-8") as log_handle:
            server_proc = subprocess.Popen(
                [backend_python, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                cwd=str(BACKEND), env=env, stdout=log_handle, stderr=subprocess.STDOUT,
            )
        if not _wait_health(base_url, server_proc):
            log_tail = server_log.read_text(encoding="utf-8", errors="replace")[-3000:] if server_log.exists() else ""
            raise SystemExit(f"临时后端启动失败（port={port}）：\n{log_tail}")
        print(f"临时后端就绪：{base_url}（PID {server_proc.pid}；临时 DB {db_path}）")

        # 独立运行时也校验服务实际提供的入口与当前 dist 一致，避免“测到旧构建”。
        with urllib.request.urlopen(f"{base_url}/", timeout=10) as response:
            served_html = response.read().decode("utf-8", errors="replace")
        served_match = re.search(r"assets/index-[A-Za-z0-9_-]+\.js", served_html)
        served_entry = served_match.group(0) if served_match else None
        if served_entry != dist_entry:
            raise SystemExit(f"服务入口与当前 dist 不一致（served={served_entry}, dist={dist_entry}）；请重新 build 后再运行")
        with urllib.request.urlopen(f"{base_url}/{dist_entry}", timeout=10) as response:
            served_sha = hashlib.sha256(response.read()).hexdigest()
        if served_sha != dist_entry_sha:
            raise SystemExit("服务提供的入口脚本与 dist 内容不一致；请重新 build 后再运行")
        print(f"dist 一致性校验通过：{dist_entry}（SHA {dist_entry_sha[:12]}…）")

        seed_meta = runtime / "seed-meta.json"
        seed = subprocess.run(
            [backend_python, str(Path(__file__).resolve()), "--seed-runtime", "--db", str(db_path), "--base", base_url, "--meta", str(seed_meta)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120,
        )
        if seed.returncode != 0:
            raise SystemExit(f"播种失败：\nSTDOUT:\n{seed.stdout}\nSTDERR:\n{seed.stderr}")
        print(seed.stdout.strip())
        meta = json.loads(seed_meta.read_text(encoding="utf-8"))
        (out / "seed.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        node_env = os.environ.copy()
        node_env["PLAYWRIGHT_BROWSERS_PATH"] = str(E2E_RUNNER / ".pw-browsers")
        node_proc = subprocess.run(
            [
                node, str(BROWSER_SCRIPT), base_url, str(out), str(meta["project"]),
                str(meta["main_run"]), str(meta["history_run"]),
            ],
            cwd=str(E2E_RUNNER), env=node_env, capture_output=True, text=True, timeout=240,
        )
        node_exit = node_proc.returncode
        (out / "browser-node.log").write_text(
            f"$ node {BROWSER_SCRIPT} {base_url} {out} {meta['project']} {meta['main_run']} {meta['history_run']}\n\n"
            f"--- stdout ---\n{node_proc.stdout}\n--- stderr ---\n{node_proc.stderr}\n",
            encoding="utf-8",
        )
        # 只打印关键行，完整输出在 browser-node.log
        for line in (node_proc.stdout + node_proc.stderr).splitlines():
            if line.startswith(("PASS:", "FAIL:", "SUMMARY:")):
                print(line)
        if node_proc.returncode != 0 and node_proc.stderr:
            print(node_proc.stderr[-2000:])

        after = _storage_snapshot()
        unchanged = before == after
        result_path = out / "result.json"
        node_result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        summary = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "base_url": base_url,
            "port": port,
            "runtime_dir": str(runtime),
            "runtime_cleaned": None,  # 由 finally 清理后回填真实值
            "dist_entry": dist_entry,
            "dist_entry_sha256": dist_entry_sha,
            "served_entry": served_entry,
            "dist_freshness_verified": True,
            "seed": meta,
            "node_exit": node_exit,
            "browser_checks_total": node_result.get("checks_total"),
            "browser_checks_failed": node_result.get("checks_failed"),
            "screenshots": node_result.get("screenshots", []),
            "console_errors": node_result.get("consoleErrors", []),
            "page_errors": node_result.get("pageErrors", []),
            "formal_db_before": before,
            "formal_db_after": after,
            "formal_db_unchanged": unchanged,
            "isolation": {
                "database": str(db_path),
                "port": port,
                "llm_key": "",
                "llm_base_url": "http://127.0.0.1:9/v1",
                "judge_enabled": False,
                "note": "仅使用临时 DB/端口/目录；服务器以显式 ATP_* 覆盖 backend/.env；未复制生产库。",
            },
            "note": "浏览器回归通过真实后端与真实 UI 交互验证；不 mock 业务接口、不调用真实 LLM；证据截图与 result.json 保存在本目录。",
        }
        (out / "browser-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if server_log.exists():
            shutil.copy2(server_log, out / "server.log")

        print(f"正式库只读保护：{'PASS' if unchanged else 'FAIL'}（sha256/mtime/size/storage 文件数前后一致）")
        print(f"浏览器结果：node_exit={node_exit}，checks={node_result.get('checks_total')}，failed={node_result.get('checks_failed')}，截图 {len(node_result.get('screenshots', []))} 张")
        if not unchanged or node_exit != 0 or not node_result.get("checks_total") or node_result.get("checks_failed") != 0:
            print("浏览器回归未通过；详见 browser-summary.json / browser-node.log / failure.png")
            return 1
        print(f"浏览器回归通过；证据目录：{out}")
        return 0
    finally:
        if server_proc is not None and server_proc.poll() is None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server_proc.kill()
                server_proc.wait(timeout=5)
        shutil.rmtree(runtime, ignore_errors=True)
        # 回填真实清理结果（仅在本脚本写过的 browser-summary.json 上更新；避免“未清理”虚假标记）。
        summary_path = out / "browser-summary.json"
        if summary_path.is_file():
            try:
                summary_data = json.loads(summary_path.read_text(encoding="utf-8"))
                summary_data["runtime_cleaned"] = not runtime.exists()
                summary_path.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except Exception:
                pass
        if _storage_snapshot() != before:
            raise SystemExit("浏览器回归后 storage 快照变化，请核查隔离设置")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="A2-3A 评测核心浏览器交互回归（隔离临时环境）")
    parser.add_argument("--output", default=os.environ.get("ATP_EVAL_BROWSER_OUTPUT") or str(DEFAULT_OUT), help="证据输出目录（默认 docs/test-reports/review/20261217-a2-3a-evaluations/browser）")
    parser.add_argument("--seed-runtime", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--db", help=argparse.SUPPRESS)
    parser.add_argument("--base", help=argparse.SUPPRESS)
    parser.add_argument("--meta", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.seed_runtime:
        if not (args.db and args.base and args.meta):
            parser.error("--seed-runtime 需要 --db/--base/--meta")
        return seed_runtime(Path(args.db), args.base, Path(args.meta))
    return run_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
