"""Verify API assertion fixes and document cross-project execution risk with real loopback HTTP and real pytest subprocess.

Synthetic database, requests and credentials only. All runtime writes are temporary.
Run using the repository's Python virtualenv; no production .env or service is read.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
if (ROOT / "backend" / ".env").exists():
    raise SystemExit("请在不含 .env 的独立检出中运行；拒绝读取生产配置")
EVIDENCE = ROOT / "docs/test-reports/review/20261216-stage12"
EVIDENCE.mkdir(parents=True, exist_ok=True)

class Target(BaseHTTPRequestHandler):
    writes = []
    requests = []
    def log_message(self, *args):
        pass
    def do_GET(self):
        type(self).requests.append({"method": "GET", "path": self.path})
        data = b'{"token":"AUDIT_SYNTHETIC_SECRET_123"}' if self.path == "/token" else b""
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)
    def do_POST(self):
        type(self).writes.append(self.path)
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

with tempfile.TemporaryDirectory(prefix="autotest-api-runtime-audit-") as temporary:
    os.chdir(temporary)
    for key in list(os.environ):
        if key.startswith("ATP_"):
            del os.environ[key]
    os.environ["ATP_DATABASE_URL"] = f"sqlite:///{temporary}/audit.db"
    os.environ["ATP_ALLURE_RESULTS_DIR"] = f"{temporary}/allure"
    sys.path.insert(0, str(ROOT / "backend"))
    from fastapi.testclient import TestClient
    from app.core.db import Base, SessionLocal, engine
    from app.main import app
    from app.models import Environment, Project, TestCase, TestPoint
    Base.metadata.create_all(engine)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with SessionLocal() as db:
            projects = [Project(name="synthetic A"), Project(name="synthetic B")]
            db.add_all(projects)
            db.flush()
            env = Environment(name="A environment", project_id=projects[0].id,
                              base_url=f"http://127.0.0.1:{server.server_port}", allow_hosts=["127.0.0.1"])
            db.add(env)
            ids = {}
            fixtures = [
                ("empty_schema", projects[0].id, "GET", "/empty", [{"type":"json_schema","expect":{"type":"object","required":["id"]}}]),
                ("token_failure", projects[0].id, "GET", "/token", [{"type":"jsonpath","path":"$.token","expect":"different"}]),
                ("foreign_project_write", projects[1].id, "POST", "/belongs-to-B", [{"type":"status_code","expect":200}]),
            ]
            for name, project_id, method, path, assertions in fixtures:
                point = TestPoint(title=name, project_id=project_id, review_status="approved")
                db.add(point)
                db.flush()
                case = TestCase(test_point_id=point.id, project_id=project_id, name=name,
                                request={"method":method,"path":path}, assertions=assertions,
                                status="approved", case_type="api")
                db.add(case)
                db.flush()
                ids[name] = case.id
            db.commit()
            env_id, project_a, project_b = env.id, projects[0].id, projects[1].id
        client = TestClient(app)
        response = client.post("/api/executions", json={"environment_id":env_id,"wait":True})
        assert response.status_code == 200, response.text
        execution_id = response.json()["execution_id"]
        detail = client.get(f"/api/executions/{execution_id}").json()
        results = {r["case_id"]:r for r in detail["results"]}
        schema = results[ids["empty_schema"]]
        leak = results[ids["token_failure"]]
        foreign = results[ids["foreign_project_write"]]
        report = {
            "execution":detail["execution"],
            "empty_200_schema":{"case_id":ids["empty_schema"],"status":schema["status"],"response":schema["response_snapshot"]},
            "leak":{"error_message":leak["error_message"],"response_snapshot":leak["response_snapshot"]},
            "cross_project":{"environment_project":project_a,"foreign_case_project":project_b,
                             "foreign_case_status":foreign["status"],"actual_posts_to_A_target":Target.writes},
            "target_requests":Target.requests,
        }
        (EVIDENCE / "api-runtime-fixed.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
        print(json.dumps(report,ensure_ascii=False,indent=2))
        assert schema["status"] == "failed", "empty JSON falsely passed"
        assert leak["response_snapshot"]["body"]["token"] == "***"
        assert "AUDIT_SYNTHETIC_SECRET_123" not in leak["error_message"], "credential leak"
        assert foreign["status"] == "passed" and Target.writes == ["/belongs-to-B"], "documented cross-project behavior changed; review policy"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
        engine.dispose()
