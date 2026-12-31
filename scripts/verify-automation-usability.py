"""在一次性本地库上走查大项目。--measure-only 从旧构建读取基线，不放宽正式回归。"""
from argparse import ArgumentParser
from contextvars import ContextVar
from datetime import datetime, timedelta
from pathlib import Path
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def seed(db):
    from app.models import (
        Document, E2EEnvironment, E2ERun, E2EScenario, E2ESuite, Environment, Project, Requirement, TestCase, TestPoint,
    )

    source = runpy.run_path(str(ROOT / "scripts/verify-automation-quality.py"))
    db.add_all([Project(id=101, name="订单中心"), Project(id=102, name="新项目"), Project(id=103, name="独立项目")])
    db.flush()
    source["web_sample"](db)
    source["api_sample"](db)
    db.bulk_insert_mappings(Environment, [
        dict(id=i, name=f"演练接口站点 {i}", project_id=101, base_url=f"http://127.0.0.1:1/qa/{i}",
             allow_hosts=["127.0.0.1"], isolation_tag="test", static_token="NOT-A-REAL-SECRET")
        for i in range(2, 361)
    ])
    db.add(Environment(id=361, name="独立接口站点", project_id=103, base_url="http://127.0.0.1:1/demo"))
    db.add(Document(id=1, project_id=101, name="交易规则", fmt="text", raw="演练", doc_type="prd", content_hash="b"*64))
    db.flush()
    db.bulk_insert_mappings(Requirement, [
        dict(id=i, project_id=101, document_id=1, title=f"第 {i} 个退款条件", module_name="售后", description="规则说明" * 100,
             fingerprint=f"rule-{i}") for i in range(1, 701)
    ])
    db.get(E2EScenario, 1).current_version = 3
    db.get(E2ESuite, 1).scenario_refs = [{"scenario_id": 2, "version": 1}, {"scenario_id": 1, "version": 1, "note": "保留原注释"}]
    db.flush()
    db.bulk_insert_mappings(TestPoint, [
        dict(id=i, title=f"订单验证 {i}", project_id=101, review_status="approved") for i in range(2, 5001)
    ])
    db.bulk_insert_mappings(TestCase, [
        dict(id=i, name=f"订单状态回查 {i}", module_name="订单管理", project_id=101, test_point_id=i,
             status="approved", case_type="api", level="P2", request={"method": "GET", "path": f"/orders/verify-{i}"},
             assertions=[{"type": "status_code", "expect": 200}]) for i in range(61, 5001)
    ])
    steps = [{"action": "navigate", "url": "/orders"}] + [
        {"action": "assert_text", "target": {"type": "css", "name": f"#orders .state-{i}"}, "expected": "已发货"}
        for i in range(1, 12)
    ]
    db.bulk_insert_mappings(E2EScenario, [
        dict(id=i, project_id=101, name="核对付款状态" if i in (4, 1200) else f"核对订单 {i}", code=f"order-{i:05d}",
             steps=steps, source_test_case_id=i, source_test_point_id=i, module=f"订单分组 {i % 9}",
             enabled=i != 1198, review_status="approved" if i != 1199 else "draft") for i in range(4, 1201)
    ])
    db.get(E2EScenario, 1200).requirement_id = 1
    db.add(E2EScenario(id=1201, project_id=103, name="其他项目的付款", code="order-01200", steps=steps))
    db.bulk_insert_mappings(E2ESuite, [
        dict(id=i, project_id=101, name=f"订单回归 {i}", scenario_refs=[dict(scenario_id=i+3, version=1)])
        for i in range(2, 241)
    ])
    db.bulk_insert_mappings(E2EEnvironment, [
        dict(id=i, project_id=101, name=f"隔离回归环境 {i}", code=f"qa-{i}", isolated=True,
             base_url="http://127.0.0.1:1") for i in range(2, 241)
    ])
    db.flush()
    db.bulk_insert_mappings(E2ERun, [
        dict(id=i, project_id=101, suite_id=1 if i != 3 else 3, environment_id=1,
             started_at=datetime(2026, 12, 25, 6, 15) + timedelta(hours=i), duration_ms=1470+(i%7)*220,
             status="passed" if i % 3 == 0 else "failed", total_count=1, passed_count=int(i % 3 == 0),
             failed_count=int(i % 3 != 0), scenario_snapshot=[{"scenario_id": j, "steps": steps} for j in range(4, 44)],
             error_summary="订单金额校验失败" if i % 3 else "") for i in range(1, 45)
    ])
    db.commit()


def instrument(app, engine):
    from sqlalchemy import event

    bucket = ContextVar("counts", default=None)

    @event.listens_for(engine, "before_cursor_execute")
    def count_reads(conn, cursor, statement, parameters, context, executemany):
        counts = bucket.get()
        if counts is not None and statement.lstrip().upper().startswith("SELECT"):
            counts[0] += 1

    @app.middleware("http")
    async def timing(request, call_next):
        counts = [0]
        token = bucket.set(counts)
        start = time.perf_counter()
        try:
            response = await call_next(request)
            response.headers["X-Test-Reads"] = str(counts[0])
            response.headers["X-Test-Ms"] = str(round((time.perf_counter() - start) * 1000, 1))
            return response
        finally:
            bucket.reset(token)


def verify(args, temp, dist, out):
    os.chdir(temp)
    for key in list(os.environ):
        if key.startswith("ATP_"):
            del os.environ[key]
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{temp / 'isolated.db'}", ATP_SECRET_KEY="synthetic-only",
                      ATP_BROWSER_TEST_DIST=str(dist), ATP_LLM_BASE_URL="http://127.0.0.1:1", ATP_LLM_API_KEY="",
                      ATP_ALLURE_RESULTS_DIR=str(temp / "allure"), ATP_E2E_RUNS_ROOT=str(temp / "runs"),
                      PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "e2e-runner/.pw-browsers"))
    import uvicorn
    from app.core.db import SessionLocal, init_db, engine
    from app.main import app
    from app.e2e import ai

    def synthetic_draft(system, user, schema, *, spec_hash, **kw):
        rid = int(spec_hash.split("-req-")[1].split("-")[0])
        main = ai.E2EScenarioDraft(
            name=f"来自需求{rid}", module="售后", description="本地生成演练",
            steps=[
                ai.E2EDraftStep(action="navigate", url=f"/returns/{rid}"),
                ai.E2EDraftStep(action="assert_text", target={"type": "text", "name": "退款"}, expected="退款"),
            ], uncertainties=["校对地址"],
        )
        if schema is ai.E2EChainDraft:
            return ai.E2EChainDraft(main=main, uncertainties=main.uncertainties), False
        return main, False

    ai.call_structured = synthetic_draft
    assert Path(engine.url.database).resolve() == temp / "isolated.db"
    init_db()
    with SessionLocal() as db:
        seed(db)
    instrument(app, engine)
    tickets = None
    first = not args.measure_only and (not args.groups or "first-scenario" in args.groups)
    correction = not args.measure_only and (not args.groups or "correction" in args.groups)
    baseline = args.measure_only and "correction" in args.groups
    positions = not args.measure_only and (not args.groups or "failure-positions" in args.groups)
    guards = not args.measure_only and (not args.groups or "correction-guards" in args.groups)
    retry = not args.measure_only and (not args.groups or "retry-checks" in args.groups)
    if first or correction or baseline or positions or guards or retry:
        tickets, hits = runpy.run_path(str(ROOT / "scripts/verify-automation-quality.py"))["local_tickets"]()
        os.environ["ATP_LOCAL_SCENARIO_SITE"] = f"http://127.0.0.1:{tickets.server_port}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            start = time.monotonic()
            while not server.started:
                if not thread.is_alive() or time.monotonic() - start > 15:
                    raise RuntimeError("临时服务启动失败")
                time.sleep(0.05)
            subprocess.run(["node", str(ROOT / "e2e-runner/scripts/verify-automation-usability.mjs"),
                            origin, str(out), str(args.rounds), "measure" if args.measure_only else "verify",
                            *args.groups], cwd=ROOT / "e2e-runner", check=True, timeout=600)
            if tickets:
                expected = int(first) + 4 * int(correction or baseline)
                visits = ["/demo"] * expected + (["/demo", "/receipts", "/demo"] if positions else []) + ["/demo"] * (int(guards) + 5 * int(retry))
                assert hits == visits, f"核对和修改不得访问目标站点，实际为 {hits}"
        finally:
            if tickets:
                tickets.shutdown()
                tickets.server_close()
            server.should_exit = True
            thread.join(10)
            engine.dispose()


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--dist", type=Path, default=ROOT / "frontend/dist")
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("groups", nargs="*")
    arguments = parser.parse_args()
    output = arguments.output.resolve()
    assert (arguments.dist / "index.html").is_file(), "请先构建前端"
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="atp-usability-") as work:
        verify(arguments, Path(work).resolve(), arguments.dist.resolve(), output)
