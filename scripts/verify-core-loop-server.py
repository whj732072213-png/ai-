"""Synthetic-only core workflow server; no real LLM or production configuration.

Run in an isolated checkout without backend/.env using a clean environment.
The model responses are deterministic fixtures; HTTP, jobs, storage and Runner are real.
"""
import os
from pathlib import Path
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
assert not (ROOT / "backend/.env").exists(), "Use the isolated worktree"
assert ROOT != Path("/Users/wanghongjian/Documents/autotest-platform")
os.chdir(ROOT / "backend")
for key in list(os.environ):
    if key.startswith("ATP_"):
        del os.environ[key]
os.environ.update(ATP_DATABASE_URL=f"sqlite:///{ROOT}/backend/storage/core-loop.db",
                  ATP_E2E_RUNS_ROOT=str(ROOT / "backend/storage/core-loop-runs"),
                  ATP_SECRET_KEY="synthetic-core-loop-key")
sys.path.insert(0, str(ROOT / "backend"))
from app.requirement import extractor
from app.testpoint import requirement_rules
from app.casegen import functional
from app.e2e import case_draft
from app.main import app
import uvicorn

RULE = "状态标识始终可见"
QUOTE = "打开只读状态页后，页面显示 CORE-READY 标识。"
STEPS = ["打开只读状态页面 /", "检查页面显示 CORE-READY 标识"]


def synthetic_model(system, user, schema, **kwargs):
    if schema.__name__ == "RequirementExtractionResult":
        value = {"requirements": [{"module_name": "只读状态", "title": "读取只读状态页面",
          "description": QUOTE, "priority": "P1", "confidence": 1, "reasoning_type": "explicit",
          "rules": [{"name": RULE, "description": QUOTE, "rule_type": "business", "is_explicit": True,
                     "needs_confirmation": False, "reasoning_type": "explicit", "evidence": [{"quote": QUOTE}]}],
          "evidence": [{"quote": QUOTE}], "clarifications": []}]}
    elif schema.__name__ == "RequirementPointList":
        value = {"points": [{"title": RULE + "的页面检查", "description": QUOTE,
                   "priority": "P1", "category": "business", "reasoning_type": "explicit",
                   "expected_behavior": "页面显示 CORE-READY 标识"}]}
    elif schema.__name__ == "FunctionalCaseResult":
        value = {"cases": [{"title": "只读状态页面显示标识", "preconditions": ["只读目标服务可访问"],
                  "steps": STEPS, "test_data": {}, "expected_result": "页面显示 CORE-READY 标识",
                  "covered_rules": [RULE], "priority": "P1"}]}
    elif schema.__name__ == "CaseDraft":
        value = {"name": "只读状态页面场景", "description": QUOTE, "module": "只读状态", "steps": [
            {"action": "navigate", "url": "/"},
            {"action": "assert_text", "target": {"type": "css", "name": "#status"}, "expected": "CORE-READY"},
        ]}
    else:
        raise AssertionError("Unexpected synthetic model schema: " + schema.__name__)
    return schema.model_validate(value), False


for module in (extractor, requirement_rules, functional, case_draft):
    module.call_structured = synthetic_model


@app.get('/__core_loop_fixture')
def fixture_identity():
    return {'fixture': 'autotest-core-loop-v1', 'synthetic': True, 'target_port': 8128}

app.router.routes.insert(0, app.router.routes.pop())  # 身份端点优先于 SPA fallback；仅本验收进程存在。


class Target(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        content = b'<!doctype html><html><body><h1>Core workflow sandbox</h1><div id="status">CORE-READY</div></body></html>'
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    # 拒绝复用已配置模型的沙箱，防止复跑时意外调用真实模型。
    from sqlalchemy import inspect, text
    from app.core.db import engine
    if inspect(engine).has_table('ai_model_config'):
        with engine.connect() as connection:
            assert connection.execute(text('SELECT COUNT(*) FROM ai_model_config')).scalar() == 0
    target = ThreadingHTTPServer(("127.0.0.1", 8128), Target)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=8127)
    finally:
        target.shutdown()
