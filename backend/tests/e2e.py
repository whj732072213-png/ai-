import json
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from app.casegen.exporter import export_pytest
from app.casegen.service import generate_cases_and_store
from app.core.db import SessionLocal, init_db
from app.models import Environment, TestCase, TestPoint
from app.parsers.openapi import parse_document
from app.runner.service import run_execution
from app.testpoint.service import generate_and_store


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            if urlparse(self.path).path != "/login":
                return self._send(404, {"code": 404})
            try:
                data = json.loads(raw or b"{}")
            except Exception:
                return self._send(422, {"code": 1})
            if not isinstance(data, dict):
                return self._send(422, {"code": 1})
            username = data.get("username")
            password = data.get("password")
            role = data.get("role")
            if not (isinstance(username, str) and 3 <= len(username) <= 20):
                return self._send(422, {"code": 1})
            if not (isinstance(password, str) and len(password) >= 6):
                return self._send(422, {"code": 1})
            if role is not None and role not in ("admin", "user"):
                return self._send(422, {"code": 1})
            return self._send(200, {"code": 0, "token": "demo-token"})
        except Exception:
            self._send(400, {"code": 400})

    def do_GET(self):
        try:
            path = urlparse(self.path).path
            if not path.startswith("/users/"):
                return self._send(404, {"code": 404})
            if self.headers.get("Authorization") != "Bearer demo-token":
                return self._send(401, {"code": 401})
            segment = path.split("/")[2]
            try:
                user_id = int(segment)
            except ValueError:
                return self._send(422, {"code": 1})
            if user_id < 1:
                return self._send(422, {"code": 1})
            return self._send(200, {"id": user_id, "name": "demo", "email": "demo@test"})
        except Exception:
            self._send(400, {"code": 400})


def main():
    init_db()
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"
    db = SessionLocal()
    try:
        raw = pathlib.Path("tests/fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
        document, hit = parse_document(db, "sample", raw)
        print("parse", {"document_id": document.id, "cache_hit": hit, "specs": len(document.specs)})
        print("points", generate_and_store(db, document, use_schemathesis=True, use_llm=True))
        print("cases", generate_cases_and_store(db, document, use_llm=True))

        spec_ids = [api.id for api in document.specs]
        point_ids = [point.id for point in db.query(TestPoint).filter(TestPoint.api_spec_id.in_(spec_ids)).all()]
        db.query(TestPoint).filter(TestPoint.api_spec_id.in_(spec_ids)).update(
            {TestPoint.review_status: "approved"}, synchronize_session=False
        )
        db.query(TestCase).filter(TestCase.test_point_id.in_(point_ids), TestCase.status == "draft").update(
            {TestCase.status: "approved"}, synchronize_session=False
        )

        environment = Environment(
            name="e2e",
            base_url=base_url,
            static_token="demo-token",
            allow_hosts=["127.0.0.1"],
            timeout=30,
            max_response_bytes=2000000,
        )
        db.add(environment)
        db.commit()
        db.refresh(environment)

        summary = run_execution(db, environment_id=environment.id, levels=["P1"], statuses=("approved",))
        print("run", summary)
        exported = export_pytest(db, output="storage/exported_tests.py", environment_id=environment.id, statuses=("approved",))
        print("export", exported)

        assert summary["passed"] > 0, summary
        assert summary["failed"] == 0, summary
        print("E2E_OK")
    finally:
        db.close()
        server.shutdown()


if __name__ == "__main__":
    main()
