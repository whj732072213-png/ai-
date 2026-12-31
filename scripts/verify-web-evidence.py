"""用本机临时订单、数据库、浏览器和真实执行器核对报告。只向本机临时服务写入。

在仓库根目录完成前端构建后，运行 backend/.venv/bin/python scripts/verify-web-evidence.py。
设置 ATP_WEB_EVIDENCE_OUTPUT 可将截图保留在一个新目录，默认清除全部临时数据。
"""
import shutil
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os, socket, subprocess as sp, time, sys, json, threading, urllib.request as url
from pathlib import Path

root = Path(__file__).resolve().parents[1]
dist = (root / "frontend" / (os.getenv("ATP_BUILD_OUT_DIR") or "dist")).resolve()


def verify(out):
    assert (dist / "index.html").is_file()
    os.environ.update(
        ATP_DATABASE_URL="sqlite:///" + str(out / "test.db"),
        ATP_LLM_API_KEY="",
        ATP_LLM_BASE_URL="http://127.0.0.1:9/v1",
        ATP_ALLURE_RESULTS_DIR=str(out / "allure"),
        ATP_BROWSER_TEST_DIST=str(dist),
        ATP_SECRET_KEY="synthetic-only",
        ATP_E2E_RUNS_ROOT=str(out / "runs"),
        PLAYWRIGHT_BROWSERS_PATH=str(root / "e2e-runner/.pw-browsers"),
    )
    sys.path.insert(0, str(root / "backend"))
    from app.core.db import SessionLocal, engine
    from app.models import E2EEnvironment, E2EScenario, E2EStepResult, E2ESuite, Project

    assert Path(engine.url.database) == out / "test.db"
    changes = []

    class Orders(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path not in ("/form", "/list"):
                return self.send_error(404)
            action = "create" if self.path == "/form" else "remove"
            html = (
                '<!doctype html><meta charset="utf-8"><form action="/'
                + action
                + '" method="post"><button id="'
                + action
                + '">'
                + action
                + "</button></form>"
                + '<p class="order">DEMO</p>' * (changes.count("/create") - changes.count("/remove"))
            )
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def do_POST(self):
            if self.path not in ("/create", "/remove"):
                return self.send_error(404)
            changes.append(self.path)
            self.send_response(303)
            self.send_header("Location", "/list")
            self.end_headers()

    # Each run shares a counter so duplicate creates/deletes remain visible after cleanup.
    server = ThreadingHTTPServer(("127.0.0.1", 0), Orders)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:" + str(server.server_port)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    api = "http://127.0.0.1:" + str(port)

    def req(endpoint, data=None):
        try:
            with url.urlopen(
                url.Request(
                    api + endpoint,
                    data=json.dumps(data).encode() if data else None,
                    headers={"Content-Type": "application/json"},
                ),
                timeout=5,
            ) as resp:
                return json.load(resp)
        except url.HTTPError as e:
            print(e.read().decode()[:500])
            raise

    def nav(path):
        return {"action": "navigate", "url": path}

    def click(target):
        return {"action": "click", "target": {"type": "css", "name": target}}

    def count(n):
        return {"action": "assert_count", "target": {"type": "css", "name": ".order"}, "expected": n}

    with (out / "log").open("w") as log:
        proc = sp.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=root / "backend",
            stdout=log,
            stderr=sp.STDOUT,
        )
    try:
        deadline = time.monotonic() + 20
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                if req("/health")["status"] == "ok":
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError("sandbox startup failed: " + (out / "log").read_text()[-900:])
        assert url.urlopen(api + "/").read() == (dist / "index.html").read_bytes()
        with SessionLocal() as db:
            project = Project(name="隔离订单回归")
            db.add(project)
            db.flush()
            pid = project.id
            env = E2EEnvironment(
                project_id=pid,
                name="本机演练环境",
                code="qa",
                base_url=base,
                allow_origins=[base],
                isolated=True,
                enabled=True,
            )
            db.add(env)
            db.commit()
            cases = []
            for i, (n, m, status, residue) in enumerate(
                [
                    (1, 0, "passed", False),
                    (2, 0, "failed", False),
                    (1, 1, "passed", True),
                    (1, 0, "passed", False),
                ],
                1,
            ):
                actions = [nav("/form"), click("#create"), count(n), {"action": "reload"}, count(1)]
                if i == 4:
                    # No second write is allowed when the list is already populated.
                    actions.append(
                        {
                            **click("#create"),
                            "when": {
                                "condition": "count_eq",
                                "target": {"type": "css", "name": ".order"},
                                "count": 0,
                            },
                        }
                    )
                scenario = E2EScenario(
                    project_id=pid,
                    name=["下单后独立回查", "订单数量不符", "清理后的数量不符", "条件跳过点击"][i - 1],
                    code="demo" + str(i),
                    steps=actions,
                    cleanup_steps=[nav("/list"), click("#remove"), count(m)],
                    requires_write=True,
                    review_status="approved",
                    enabled=True,
                )
                db.add(scenario)
                db.commit()
                rid = req(
                    "/api/e2e/runs",
                    {"environment_id": env.id, "scenario_ids": [scenario.id], "config": {"headless": True}},
                )["run_id"]
                path = "/api/e2e/runs/" + str(rid)
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    if req(path + "/status")["status"] in (
                        "passed",
                        "failed",
                        "error",
                        "interrupted",
                        "cancelled",
                    ):
                        break
                    time.sleep(0.15)
                else:
                    raise TimeoutError("unfinished")
                detail = req(path)
                steps = req(path + "/steps")["items"]
                checks = [
                    (
                        s["action"],
                        s["status"],
                        (s.get("actual") or {}).get("expected"),
                        (s.get("actual") or {}).get("observed"),
                    )
                    for s in steps
                    if "assert_count" in s["action"]
                ]
                print(
                    i,
                    detail["status"],
                    detail["residue"],
                    checks,
                    "writes",
                    len(changes),
                    "remaining",
                    url.urlopen(base + "/list").read().count(b'class="order"'),
                    flush=True,
                )
                assert (status, residue) == (detail["status"], detail["residue"]), detail.get("error_summary")
                assert (
                    changes == ["/create", "/remove"] * i
                    and b'class="order"' not in url.urlopen(base + "/list").read()
                )
                assert checks == [("assert_count", "failed" if n == 2 else "passed", n, 1)] + (
                    [("assert_count", "passed", 1, 1)]
                    if n == 1
                    else [("assert_count", "not_executed", None, None)]
                ) + [("cleanup:assert_count", "failed" if m == 1 else "passed", m, 0)]
                assert steps[-1]["action"] == "cleanup:result" and steps[-1]["status"] == (
                    "failed" if residue else "passed"
                )
                row = next(
                    item
                    for item in req("/api/e2e/runs?include_evidence=true&project_id=" + str(pid))["items"]
                    if item["id"] == rid
                )
                assert (
                    row["evidence_warning"]
                    == detail["evidence_warning"]
                    == req(path + "/status")["summary"]["evidence_warning"]
                )
                assert bool(row["evidence_warning"]) == (i in (3, 4))
                if i == 4:
                    assert "跳过" in row["evidence_warning"]
                    assert [(x["step_index"], x["action"]) for x in steps if x["status"] == "skipped"] == [
                        (5, "click")
                    ]
                if i == 1:
                    # Corrupt only this temporary database, then verify the same row after restoration.
                    for action, bad in (("assert_count", {"operator": "equals", "expected": 1, "observed": 2}),
                                        ("cleanup:assert_count", None)):
                        record = db.query(E2EStepResult).filter_by(run_id=rid, action=action).order_by(E2EStepResult.id).first()
                        original = record.actual
                        for value, suspect in ((bad, True), (original, False)):
                            record.actual = value
                            db.commit()
                            listing = req("/api/e2e/runs?include_evidence=true&project_id=" + str(pid))
                            saved = next(r for r in listing["items"] if r["id"] == rid)
                            poll = req(path + "/status")
                            views = [saved, req(path), {**poll["summary"], "status": poll["status"]}]
                            assert all(bool(v["evidence_warning"]) == suspect and v["status"] == "passed" for v in views)
                            assert all(v["residue"] == (suspect and action.startswith("cleanup:")) for v in views)
                    print("Saved count mismatch and missing cleanup measurement detected and restored", flush=True)
                cases.append([rid, scenario.id])
            suite = E2ESuite(
                project_id=pid,
                name="下单与清理",
                scenario_refs=[{"scenario_id": cases[0][1], "version": 1}],
            )
            db.add(suite)
            db.commit()
            suite_id = suite.id
            sp.run(
                [
                    "node",
                    str(root / "e2e-runner/scripts/verify-web-evidence.mjs"),
                    api,
                    str(pid),
                    json.dumps(cases),
                    str(out),
                ],
                check=True,
                timeout=180,
            )
            # Only one manual scenario run, one suite run and its retry may add orders.
            runs = req("/api/e2e/runs?include_evidence=true&project_id=" + str(pid))
            assert runs["total"] == len(cases) + 3
            created = sorted((row for row in runs["items"] if row["id"] > cases[-1][0]), key=lambda r: r["id"])
            assert [row["suite_id"] for row in created] == [None, suite_id, suite_id]
            for row in created:
                assert row["status"] == "passed" and not row["residue"] and not row["evidence_warning"]
                steps = req(f"/api/e2e/runs/{row['id']}/steps")["items"]
                assert steps[-1]["action"] == "cleanup:result" and steps[-1]["status"] == "passed"
            assert changes == ["/create", "/remove"] * (len(cases) + 3)
            assert b'class="order"' not in url.urlopen(base + "/list").read()
            print("UI runs", [row["id"] for row in created], "writes", len(changes), "remaining 0", flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait()
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("请启用 Python 断言")
    with tempfile.TemporaryDirectory(prefix="atp-web-evidence-") as temp:
        work = Path(temp)
        verify(work)
        if destination := os.getenv("ATP_WEB_EVIDENCE_OUTPUT"):
            output = Path(destination)
            output.mkdir(parents=True, exist_ok=False)
            for screenshot in work.glob("*.png"):
                shutil.copy2(screenshot, output / screenshot.name)
