import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class LLMHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        messages = payload.get("messages") or []
        system = messages[0]["content"] if messages else ""
        if "架构师" in system:
            content = json.dumps(
                {
                    "points": [
                        {
                            "title": "登录成功后令牌应可用于后续鉴权",
                            "description": "业务正向组合：登录拿 token 再访问用户信息",
                            "priority": "P0",
                            "category": "business",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        else:
            content = json.dumps(
                {
                    "cases": [
                        {
                            "name": "登录业务组合用例",
                            "level": "P2",
                            "type": "business",
                            "request": {
                                "method": "POST",
                                "path": "/login",
                                "headers": {"Content-Type": "application/json"},
                                "query": {},
                                "body": {"username": "bizuser", "password": "secret1", "role": "admin"},
                            },
                            "assertions": [{"type": "status_code", "expect": [200, 201], "path": None}],
                            "preconditions": [],
                        }
                    ]
                },
                ensure_ascii=False,
            )
        response = {
            "id": "mock",
            "object": "chat.completion",
            "created": 0,
            "model": "mock-model",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 22, "total_tokens": 33},
        }
        body = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), LLMHandler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()

    os.environ["ATP_LLM_BASE_URL"] = f"http://127.0.0.1:{port}/v1"
    os.environ["ATP_LLM_API_KEY"] = "test-key"
    os.environ["ATP_LLM_MODEL"] = "mock-model"
    os.environ["ATP_DATABASE_URL"] = "sqlite:///./storage/llm_e2e.db"

    import pathlib

    from app.casegen.service import generate_cases_and_store
    from app.core.db import SessionLocal, init_db
    from app.models import LlmCallLog
    from app.parsers.openapi import parse_document
    from app.testpoint.service import generate_and_store

    init_db()
    db = SessionLocal()
    try:
        raw = pathlib.Path("tests/fixtures/sample_openapi.yaml").read_text(encoding="utf-8")
        document, _ = parse_document(db, "sample", raw)
        first = generate_and_store(db, document, use_schemathesis=False, use_llm=True)
        second = generate_and_store(db, document, use_schemathesis=False, use_llm=True)
        cases = generate_cases_and_store(db, document, use_llm=True)
        print("first_points", first)
        print("second_points(cached)", second)
        print("cases", cases)

        logs = db.query(LlmCallLog).all()
        summary = [(log.status, log.cache_hit, log.tokens_in, log.tokens_out, log.cost) for log in logs]
        print("llm_logs", summary)
        assert first["llm"] == 2, first
        assert any(log.status == "ok" and not log.cache_hit for log in logs), "expect real calls logged"
        assert any(log.cache_hit for log in logs), "expect cache hit logged"
        assert cases["draft"] >= 1, cases
        print("LLM_E2E_OK")
    finally:
        db.close()
        server.shutdown()


if __name__ == "__main__":
    main()
