"""登记 103 · 用实际接口子进程验证业务断言、失败清理边界及人工证据隔离。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.main import app
from app.models import Environment, Execution, ExecutionResult, TestCase, TestPoint
from tests.test_phase3_execution_contract import environment, factory  # noqa: F401


@pytest.fixture()
def channel():
    """本机模拟渠道。第二次兑换时仅将放出金额由 0 改成 1 分，所有响应均为 200。"""
    calls, ledger = [], {}

    class Channel(BaseHTTPRequestHandler):
        def reply(self, payload):
            calls.append((self.command, self.path))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def do_POST(self):
            number = 1 + sum(method == "POST" for method, _ in calls)
            key = f"sample-{number}"
            ledger[key] = 1 if number == 2 else 0
            self.reply({"accepted": True, "ticketId": key})

        def do_GET(self):
            key = self.path.split("/")[-1]
            self.reply({"ticketId": key, "present": key in ledger, "releasedFen": ledger.get(key)})

        def do_DELETE(self):
            key = self.path.split("/")[-1]
            self.reply({"ticketId": key, "removed": ledger.pop(key, None) is not None})

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Channel) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", calls, ledger
        finally:
            server.shutdown()
            thread.join(5)


def _seed(factory, url):
    env_id = environment(factory, project_id=1)
    path = {"path_template": "/ledger/{ticket}", "path_params": {"ticket": {"value": "{{ref}}"}}}
    steps = [
        ({"method": "POST", "path": "/exchange", "extract": [{"name": "ref", "path": "$.ticketId"}]},
         {"accepted": True}),
        ({"method": "GET", **path}, {"ticketId": "{{ref}}", "present": True, "releasedFen": 0}),
        ({"method": "DELETE", **path}, {"ticketId": "{{ref}}", "removed": True}),
        ({"method": "GET", **path}, {"ticketId": "{{ref}}", "present": False}),
    ]
    with factory() as db:
        env = db.get(Environment, env_id)
        env.base_url, env.static_token = url, ""
        point = TestPoint(project_id=1, review_status="approved", title="同票独立流水回查")
        db.add(point)
        db.flush()
        cases = []
        for index, (request, expected) in enumerate(steps):
            assertions = [{"type": "status_code", "expect": 200}]
            assertions += [{"type": "jsonpath", "path": f"$.{field}", "expect": value}
                           for field, value in expected.items()]
            cases.append(TestCase(project_id=1, test_point_id=point.id, name=f"步骤 {index+1}",
                                  status="approved", case_type="api", request=request, assertions=assertions))
        db.add_all(cases)
        db.commit()
        return {"environment_id": env_id, "case_ids": [c.id for c in cases], "execution_mode": "sequence"}


def test_chain_failed_read_blocks_tail_and_manual_note_does_not_clear_failure(factory, channel, monkeypatch):
    url, calls, ledger = channel
    scope = _seed(factory, url)
    ids = scope["case_ids"]

    def session():
        with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, session)
    client = TestClient(app)

    def post(path, body, expected=200):
        response = client.post(f"/api/{path}", json=body)
        assert response.status_code == expected, response.text
        return response.json()

    # 写入环境需显式声明隔离，后续步骤不得在没有提取变量时单独发出。
    post("executions/preview", scope, 400)
    with factory() as db:
        db.get(Environment, scope["environment_id"]).isolation_tag = "isolated"
        db.commit()
    post("executions/preview", {**scope, "case_ids": ids[1:]}, 400)
    plan = post("reports/candidate/freeze", {
        "project_id": 1, "environment_id": scope["environment_id"], "case_ids": ids,
        "build": "demo-1", "owner": "测试",
    })
    scope["candidate"] = {"plan": plan, "observed_build": "demo-1"}
    preview = post("executions/preview?include_diagnostics=true", scope)
    assert preview["case_ids"] == ids and preview["total"] == 4
    assert not any(item.get("outcome_warning") for item in preview["cases"])
    post("executions", {**scope, "case_ids": ids[:2], "expected_selection_digest": preview["selection_digest"]}, 409)
    assert calls == []
    with factory() as db:
        assert db.query(Execution).count() == 0

    def run():
        confirmed = post("executions/preview", scope)
        result = post("executions", {**scope, "expected_selection_digest": confirmed["selection_digest"]})
        assert result["status"] == "completed"
        return result

    def assess(clean):
        report = post("reports/candidate/assess", {**scope["candidate"], "cleanup_confirmed": clean, "reviewer": "复核"})
        assert report["release_authorized"] is False
        return report

    assert run()["passed"] == 4
    assert calls == [("POST", "/exchange"), ("GET", "/ledger/sample-1"),
                     ("DELETE", "/ledger/sample-1"), ("GET", "/ledger/sample-1")]
    assert ledger == {}
    assert assess(False)["state"] == "insufficient"
    assert assess(True)["state"] == "passed"

    failed = run()
    assert failed["passed"] == 1 and failed["failed"] == 3
    assert calls[4:] == [("POST", "/exchange"), ("GET", "/ledger/sample-2")]
    assert ledger == {"sample-2": 1}
    with factory() as db:
        rows = db.query(ExecutionResult).filter_by(execution_id=failed["execution_id"]).order_by(ExecutionResult.id).all()
        assert [row.status for row in rows] == ["passed", "failed", "error", "error"]
        assert rows[1].response_snapshot["status_code"] == 200
        assert all("未发送请求" in row.error_message for row in rows[2:])
    assert assess(False)["state"] == "blocked"

    # 单独登记失败残留，不触发任何外部动作。人工操作完成后再独立回查。
    manual = {"project_id": 1, "build": "demo-1", "environment": "本地模拟渠道"}
    sheet = post("reports/worksheets", {**manual, "title": "同票回查", "owner": "测试",
                 "preparation": "准备隔离票", "cleanup": "移除模拟记录并回查",
                 "items": [{"label": "待核销", "expected": "账本未放款"}]})
    event_path = f"reports/worksheets/{sheet['id']}/events"
    event = {**manual, "item_id": None, "reviewer": "复核", "evidence": "清理-1"}
    dirty = post(event_path, {**event, "revision": 1, "status": "failed", "actual": "存在残留"})
    assert dirty["cleanup_status"] == "failed" and len(calls) == 6
    with httpx.Client(base_url=url, trust_env=False) as operator:
        assert operator.delete("/ledger/sample-2").json()["removed"] is True
        assert operator.get("/ledger/sample-2").json()["present"] is False
    clean = post(event_path, {**event, "revision": 2, "status": "done", "actual": "独立回查无残留"})
    assert clean["cleanup_status"] == "done" and clean["summary"]["missing"] == 1
    assert ledger == {} and len(calls) == 8 and assess(True)["state"] == "blocked"

    assert run()["passed"] == 4
    assert len(calls) == 12 and ledger == {}
    retry = assess(True)
    assert retry["state"] == "needs_review"
    assert retry["items"][1]["failure_id"] == failed["execution_id"]
    client.close()
