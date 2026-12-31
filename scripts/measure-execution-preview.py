"""在一次性的合成项目上测量预演。--before 指向旧版源码目录，默认按 ABBA、BAAB 各一轮组交错。

每组使用全新的进程和同一份临时 SQLite 数据的独立副本。一轮预热不计时。
每次校验完整 JSON 和预演确认摘要。没有为测量而启动执行、跳过诊断或裁剪响应。
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
REQUEST = {"environment_id": 1, "levels": ["P2"]}


def isolated(root, work):
    os.chdir(work)
    for key in list(os.environ):
        if key.startswith("ATP_"):
            del os.environ[key]
    target = work / "sample.db"
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{target}", ATP_SECRET_KEY="synthetic-only",
                      ATP_LLM_BASE_URL="http://127.0.0.1:1", ATP_LLM_API_KEY="",
                      ATP_ALLURE_RESULTS_DIR=str(work / "allure"), ATP_E2E_RUNS_ROOT=str(work / "runs"))
    sys.path.insert(0, str(root / "backend"))
    from app.core.db import engine
    if Path(engine.url.database).resolve() != target:
        raise RuntimeError("预演测试只能连接隔离数据库")
    return engine


def create_sample(work):
    engine = isolated(ROOT, work)
    from app.core.db import SessionLocal, init_db
    from app import models  # noqa: F401

    init_db()
    with SessionLocal() as db:
        runpy.run_path(str(ROOT / "scripts/verify-automation-usability.py"))["seed"](db)
    engine.dispose()


class Timings:
    """嵌套阶段只计独占耗时。例如取数时把 SQLite 执行和 fetch 从行装载耗时中扣除。"""
    def __init__(self):
        self.times = {}
        self.reads = 0
        self.active = None

    @contextlib.contextmanager
    def stage(self, name):
        previous = self.active
        self.active = name
        start = perf_counter_ns()
        try:
            yield
        finally:
            elapsed = perf_counter_ns() - start
            self.times[name] = self.times.get(name, 0) + elapsed
            if previous:
                self.times[previous] = self.times.get(previous, 0) - elapsed
            self.active = previous

    def wrap(self, source, method, key):
        original = getattr(source, method)

        def measured(*args, **kwargs):
            with self.stage(key):
                return original(*args, **kwargs)

        setattr(source, method, measured)


def measure(root, work, rounds, key):
    engine = isolated(root, work)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from pydantic import TypeAdapter
    from sqlalchemy import event
    from app.api import routes
    from app.core.db import SessionLocal
    from app.models import Execution
    from app.runner import service
    from app.schemas.executions import ExecutionPreview

    # 仅本地对照进程共享新生成的临时值，以便逐字节比较不同进程返回的 selection_digest。
    service._PREVIEW_KEY = key
    stats = Timings()

    class Cursor(sqlite3.Cursor):
        def execute(self, sql, *args):
            if sql.lstrip().upper().startswith("SELECT"):
                stats.reads += 1
            with stats.stage("sqlite"):
                return super().execute(sql, *args)

    for method in ("fetchone", "fetchall", "fetchmany"):
        stats.wrap(Cursor, method, "sqlite")

    class Connection(sqlite3.Connection):
        def cursor(self, factory=Cursor):
            return super().cursor(factory)

    @event.listens_for(engine, "do_connect")
    def install_cursor(dialect, connection_record, args, kwargs):
        kwargs["factory"] = Connection

    stats.wrap(service, "_read_selection_rows", "load_rows")
    stats.wrap(service, "_selection", "policy_and_digest")
    stats.wrap(service, "preview_execution", "diagnostics_and_list")
    adapter = TypeAdapter(ExecutionPreview)
    payload = routes.RunIn(**REQUEST)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    # 用真实 FastAPI 响应交叉校验分段测量的内容。预热不进入样本。
    check = client.post("/api/executions/preview?include_diagnostics=true", json=REQUEST)
    check.raise_for_status()
    expected = check.content
    body = check.json()
    assert body["case_ids"] == list(range(61, 5001)) == [row["id"] for row in body["cases"]]
    assert body["total"] == 4940 and all(row["outcome_warning"] for row in body["cases"])
    assert body["write_positions"] == [] and body["skipped_stale"] == body["skipped_conflict"] == 0
    assert body["selection_digest"] and "NOT-A-REAL-SECRET" not in check.text
    samples = []
    for _ in range(rounds):
        with SessionLocal() as db:
            stats.times.clear()
            stats.reads = 0
            start = perf_counter_ns()
            with stats.stage("route"):
                data = routes.preview_execution(payload, db, include_diagnostics=True)
            with stats.stage("validate"):
                model = adapter.validate_python(data)
            with stats.stage("serialize"):
                raw = adapter.dump_json(model, exclude_unset=True)
            elapsed = perf_counter_ns() - start
            assert raw == expected
            assert stats.reads > 0 and stats.times["sqlite"] > 0
            samples.append({**{k: round(v / 1e6, 3) for k, v in stats.times.items()},
                            "total": round(elapsed / 1e6, 3), "reads": stats.reads, "bytes": len(raw)})
    with SessionLocal() as db:
        assert not db.query(Execution).filter(Execution.status == "running").count()
    client.close()
    engine.dispose()
    return {"cases": body["total"], "response_sha256": hashlib.sha256(expected).hexdigest(), "samples": samples}

def benchmark(output, before, rounds):
    roots = {"B": ROOT}
    if before:
        roots["A"] = before
    order = "ABBABAAB" if before else "B"
    key = secrets.token_hex(32)
    report = {"order":order, "rounds":rounds, "units":"ms", "request":REQUEST, "blocks":[]}
    with tempfile.TemporaryDirectory(prefix="atp-preview-") as folder:
        sample = Path(folder).resolve()
        create_sample(sample)
        report["sqlite_sha256"] = hashlib.sha256((sample / "sample.db").read_bytes()).hexdigest()
        for n, label in enumerate(order):
            root = roots[label]
            work = sample / str(n)
            work.mkdir()
            shutil.copy2(sample / "sample.db", work / "sample.db")
            source = root / "backend/app/runner/service.py"
            start_load = os.getloadavg()
            cmd = [sys.executable, "-I", str(Path(__file__).resolve()), "--worker", str(root), str(work), "--rounds", str(rounds)]
            result = subprocess.run(cmd, text=True, input=key, check=True, stdout=subprocess.PIPE, timeout=180)
            block = json.loads(result.stdout)
            if report["blocks"] and report["blocks"][0]["response_sha256"] != block["response_sha256"]:
                raise ValueError("预演完整输出不一致，请先核对清单和诊断")
            block.update(label=label, load=start_load, service_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            report["blocks"].append(block)
            print(n + 1, label, block["samples"][0], flush=True)
        report["median"] = {}
        for label in roots:
            values = [s for b in report["blocks"] if b["label"] == label for s in b["samples"]]
            medians = {k:round(statistics.median(row[k] for row in values),3) for k in values[0]}
            report["median"][label] = medians
            print("median", label, medians)
        with output.open("x", encoding="utf-8") as file:
            json.dump(report,file,indent=2)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path)
    cli.add_argument("--before", type=Path)
    cli.add_argument("--rounds", type=int, choices=range(1, 11), default=3)
    cli.add_argument("--worker", type=Path, nargs=2, help=argparse.SUPPRESS)
    opts = cli.parse_args()
    if opts.worker:
        print(json.dumps(measure(*opts.worker, opts.rounds, sys.stdin.read())))
    elif opts.output and not opts.output.exists():
        benchmark(opts.output.resolve(), opts.before.resolve() if opts.before else None, opts.rounds)
    else:
        cli.error("请用 --output 指定新的 JSON 文件")
