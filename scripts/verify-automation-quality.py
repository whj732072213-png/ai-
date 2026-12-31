"""用一次性 SQLite 和本机动态端口验收自动化、执行与质量。仅写合成数据。"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[1]
DIST = Path(os.getenv("ATP_BROWSER_TEST_DIST", ROOT / "frontend/dist")).resolve()
sys.path.insert(0, str(ROOT / "backend"))


def web_sample(db, base=None):
    from app.models import E2EEnvironment, E2EScenario, E2ESuite
    env = E2EEnvironment(project_id=101, name="订单沙箱", code="demo", base_url=base or "http://127.0.0.1:1",
                         allow_origins=[base] if base else [], isolated=True)
    db.add(env)
    db.flush()
    scenes = []
    for code, name in (("prepare", "检查测试账号"), ("main", "检查订单内容"), ("cleanup", "核实测试数据回收")):
        row = E2EScenario(project_id=101, code=code, name=name, steps=[
            {"action": "navigate", "url": "/demo"},
            {"action": "assert_text", "target": {"type": "css", "name": "#status"}, "expected": "就绪"},
        ], review_status="draft" if code != "cleanup" else "approved")
        db.add(row)
        db.flush()
        scenes.append({"scenario_id": row.id, "version": 1})
    suite = E2ESuite(project_id=101, name="提交订单与回查", setup_refs=scenes[:1],
                     scenario_refs=[scenes[1], scenes[0]], teardown_refs=scenes[2:])
    db.add(suite)
    db.flush()
    return {"suite": suite.id, "env": env.id, "scenes": [ref["scenario_id"] for ref in scenes]}


def quality_sample(db):
    from app.models import Document, Requirement
    from app.quality.service import run_quality_check

    doc = Document(project_id=101, name="售后规则", fmt="text", raw="核对订单退款", doc_type="prd", content_hash="c"*64)
    db.add(doc)
    db.flush()
    for i in range(31):
        db.add(Requirement(project_id=101, document_id=doc.id, title=f"订单退款核对 {i+1}", module_name="售后",
                           description="", reasoning_type="explicit", fingerprint=f"sample-qa-{i+1}"))
    db.commit()
    primary = run_quality_check(db, project_id=101, scope="requirement")["check_id"]
    latest = run_quality_check(db, project_id=101, scope="test_case")["check_id"]
    return dict(report=primary, latest=latest)


def coverage_sample(db):
    from app.models import Document, Requirement, TestPoint, TestCase
    values = {}
    for key, pid, cid, title in (
        ("late", 101, 60, "退款清单跨页核对"),
        ("repeated", 101, 2, "退款清单重复回查"),
        ("missing", 101, None, "退款清单待设计"),
        ("fresh", 102, 61, "物流单信息回查"),
    ):
        doc = Document(project_id=pid, name=title, fmt="text", raw=title, doc_type="prd", content_hash=key*4)
        db.add(doc)
        db.flush()
        req = Requirement(project_id=pid, document_id=doc.id, title=title, module_name="退款清单",
                          description=title, review_status="approved", reasoning_type="explicit", fingerprint="q-"+key)
        db.add(req)
        db.flush()
        values[key] = req.id
        if not cid:
            continue
        point = TestPoint(title=title, project_id=pid, requirement_id=req.id, review_status="approved")
        db.add(point)
        db.flush()
        case = db.get(TestCase, cid)
        if case is None:
            case = TestCase(id=cid, project_id=pid, name=title, status="approved", case_type="api",
                            request={"method":"GET", "path":"/shipping"})
            db.add(case)
        case.test_point_id = point.id
        case.requirement_id = req.id
        db.flush()
    return values


def api_sample(db, base=None):
    from datetime import datetime, timedelta
    from app.models import TestCase, TestPoint, Environment, Execution, ExecutionResult
    from app.runner.input_contract import target_id
    from app.runner.assertion_diagnostics import KEY, envelope
    env = Environment(name="本机接口沙箱", project_id=101, base_url=base or "http://127.0.0.1:1", allow_hosts=["127.0.0.1"],
                      static_token="SECRET-ISOLATED", isolation_tag="isolated")
    point = TestPoint(title="创建后回查订单", project_id=101, review_status="approved")
    db.add_all([env, point])
    db.flush()
    for cid in range(1, 61):
        req = {"method": "GET", "path": f"/orders/verify-{cid}"}
        if cid == 1:
            req.update(method="POST", path="/orders", extract=[{"name": "order_id", "path": "$.id"}])
        if cid == 2:
            req.update(path="/orders/{{order_id}}")
        name = {1: "创建订单", 2: "回查订单编号", 3: "核对订单状态"}.get(cid, f"核实订单明细 {cid}")
        assertions = [{"type": "status_code", "expect": 200}]
        if cid == 60:
            assertions = [{"type": "jsonpath", "path": "$.count", "expect": 1}]
        elif cid in (1, 2, 3):
            assertions.append({"type": "jsonpath", "path": "$.state", "expect": "created" if cid==1 else "confirmed"})
        db.add(TestCase(id=cid, project_id=101, test_point_id=point.id, name=name,
                        status="approved", module_name="订单管理", request=req, assertions=assertions))
    db.flush()
    ids = list(range(1, 61))
    chain = [1, 2, 2, 3]
    for rid, cases, failures, errors in ((1, ids, (3, 60), ()), (2, ids, (5, 60), ()),
                                         (3, chain, (), ()), (4, chain, (3,), (4,))):
        now = datetime(2026, 1, 1) + timedelta(days=rid)
        db.add(Execution(id=rid, environment_id=env.id, project_id=101, status="completed", case_ids=cases,
                         name="订单业务链" if rid >= 3 else "订单明细回归",
                         execution_mode="sequence" if rid >= 3 else "independent",
                         passed=len(cases)-len(failures)-len(errors), failed=len(failures)+len(errors),
                         started_at=now, finished_at=now + timedelta(minutes=1), total=len(cases)))
        db.flush()
        for index, cid in enumerate(cases, 1):
            response = {"status_code": 200}
            if cid == 60 and index in failures:
                item = dict(assertion=1, kind="jsonpath", operator="equals", field="响应字段",
                            reason="VALUE_MISMATCH", expected={"state": "hidden"}, actual={"state": "hidden"})
                response[KEY] = {**envelope([item], 1), "http_status": 200}
            db.add(ExecutionResult(execution_id=rid, case_id=cid,
                                   status="failed" if index in failures else "error" if index in errors else "passed",
                                   error_message="订单状态未达到预期" if index in failures else "",
                                   request_snapshot={"case_version": 1, "target_id": target_id(env.base_url),
                                                     **({"outcome_code": "NO_OUTCOME"} if rid == 1 and cid == 10 else {})},
                                   response_snapshot=response))
        db.flush()
    return {"env": env.id, "point": point.id}


def delivery_sample(db, base):
    from app.models import Environment, Project, TestPoint, TestCase, E2EEnvironment, E2EScenario, E2ESuite
    from app.reports.worksheet import WorksheetIn, create_worksheet

    db.add(Project(id=103, name="票务复核"))
    db.flush()
    env = Environment(project_id=103, name="票务接口", base_url=base, allow_hosts=["127.0.0.1"], timeout=3,
                      isolation_tag="isolated")
    site = E2EEnvironment(project_id=103, name="票务网页", code="test", base_url=base,
                          allow_origins=[base], isolated=True)
    point = TestPoint(title="单次核销计数", project_id=103, review_status="approved")
    scene = E2EScenario(project_id=103, code="receipt", name="页面仅展示一条记录", steps=[
        {"action":"navigate", "url":"/receipts"},
        {"action":"assert_count", "target":{"type":"css","name":".receipt"}, "expected":1},
    ], review_status="approved")
    db.add_all([point,env,site,scene])
    db.flush()
    case = TestCase(project_id=103, test_point_id=point.id, name="核销次数为一", status="approved", case_type="api",
                    level="P1", version=1, request={"method":"GET","path":"/receipt"},
                    assertions=[{"type":"jsonpath","path":"$.count","expect":1}])
    suite = E2ESuite(project_id=103, name="核销凭证", scenario_refs=[{"scenario_id":scene.id,"version":1}])
    db.add_all([case,suite])
    db.flush()
    sheet = create_worksheet(WorksheetIn(project_id=103, title="柜台验票", environment="票务联调", build="RC-12",
        owner="值班测试", preparation="使用合成票据", cleanup="只读核对，无需回收",
        items=[{"label":"柜台核销记录","expected":"一条有效记录"}]), db=db)
    return dict(sheet=sheet["id"], suite=suite.id, env=env.id, case=case.id, scene=scene.id)


def triage_sample(db, base):
    from copy import deepcopy
    from app.models import E2EEnvironment, E2EScenario, E2EScenarioVersion, Project

    db.add(Project(id=104, name="柜台操作"))
    db.flush()
    env = E2EEnvironment(
        project_id=104, name="柜台隔离站点", code="test", base_url=base, allow_origins=[base], isolated=True
    )
    target = {"type": "test_id", "name": "", "role": "", "value": "save-receipt"}
    steps = [
        {"action": "navigate", "url": "/repair"},
        {"action": "click", "target": target},
        {
            "action": "assert_text",
            "target": {"type": "css", "name": "#status"},
            "expected": "已保存",
            "exact": True,
        },
    ]
    cleanup = [{"action": "navigate", "url": "/reset"}]
    scene = E2EScenario(
        project_id=104,
        name="柜台保存凭证",
        code="save",
        steps=steps,
        cleanup_steps=cleanup,
        review_status="approved",
        requires_write=True,
    )
    db.add_all([env, scene])
    db.flush()
    db.add(
        E2EScenarioVersion(scenario_id=scene.id, version=1, snapshot={"steps": steps}, change_source="manual")
    )
    return dict(env=env.id, scene=scene.id, ids=[], steps=deepcopy(steps), cleanup=cleanup)


def verify_repair_stage(origin, seed, hits, *, saved=False):
    """只在临时验收库模拟人工审核。识别原件、生成草稿、复测分开验证。"""
    import httpx
    from app.core.db import SessionLocal
    from app.models import E2ERun, E2EStepResult

    scene = seed["scene"]
    body = {
        "environment_id": seed["env"],
        "scenario_ids": [scene],
        "config": {"headless": True, "timeout_ms": 1500, "navigation_timeout_ms": 5000},
    }
    assert origin.startswith("http://127.0.0.1:")
    with httpx.Client(base_url=origin + "/api/e2e/", trust_env=False, timeout=15) as http:
        if saved:
            denied = http.post("runs", json=body)
            assert denied.status_code in (400, 409), denied.text
            with SessionLocal() as db:
                assert db.query(E2ERun).filter_by(project_id=104).count() == 2
            approval = http.post(
                f"scenarios/{scene}/approve",
                json={"expected_version": 2, "reason": "临时验收专用，已单独核对原断言、替换目标和清理"},
            )
            assert (
                approval.status_code == 200 and approval.json()["review_status"] == "approved"
            ), approval.text
        before = len(hits)
        created = http.post("runs", json=body)
        assert created.status_code == 200, created.text
        rid = created.json()["run_id"]
        until = time.monotonic() + 45
        while time.monotonic() < until:
            status = http.get(f"runs/{rid}/status").json()["status"]
            if status not in {"queued", "preparing", "running"}:
                break
            time.sleep(0.15)
    with SessionLocal() as db:
        states = db.query(E2EStepResult).filter_by(run_id=rid, scenario_id=scene).all()
        summary = [(s.step_index, s.action, s.status, s.error_code) for s in states]
        assert status == ("passed" if saved else "failed"), (status, summary)
        assert any(s.action == "cleanup:navigate" and s.status == "passed" for s in states), summary
        assert sorted(hits[before:]) == sorted(["/repair", "POST /activity", "/reset"]), hits[before:]
        if not saved:
            (failure,) = [s for s in states if s.step_index == 1 and s.action == "click"]
            assert failure.status == "failed" and failure.error_code == "E2E_001", summary
            seed["ids"].append(dict(id=rid, result=failure.id))
        else:
            assert any(
                s.step_index == 2 and s.action == "assert_text" and s.status == "passed" for s in states
            ), summary
            assert db.query(E2ERun).filter_by(project_id=104, status="failed").count() == 2
            assert db.get(E2ERun, rid).scenario_snapshot[0]["version"] == 2
        print("隔离复测" if saved else "原始失败", rid, summary, flush=True)


def request_edit_sample(db):
    """在隔离样本上模拟已通过的旧请求，字段有意包含同形字符串和省略的默认值。"""
    from app.casegen.versions import snapshot
    from app.models import TestCase, TestCaseVersion

    case = db.get(TestCase, 59)
    assert case.project_id == 101 and case.version == 1
    case.locked = True
    case.request = {
        "method": "POST", "path": "/orders/59", "path_template": "/orders/{id}",
        "path_params": {"id": {"value": "59", "required": True}},
        "query": {"code": "123", "visible": "false", "filters": '{"zone":1}'},
        "headers": {"X-Sample": "old"},
        "body": '{"ticket":false}',
        "variables": [{"name": "code", "type": "value", "value": "0"}],
        "extract": [{"name": "receipt", "path": "$.id"}],
    }
    case.assertions = [{"type":"jsonpath", "path":"$.confirmed", "expect":1}]
    db.add(TestCaseVersion(case_id=case.id, version=1, change_source="manual",
                           snapshot=snapshot(case), reason="本机演练的初始配置"))
    return case.id


def local_tickets():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    hits = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, value, status=200):
            raw = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            hits.append("POST " + self.path)
            if self.path.split("?", 1)[0] == "/orders/59":
                return self.reply({"id":"59", "confirmed":1})
            if self.path == "/orders":
                return self.reply({"id":"demo-"+str(hits.count("POST /orders")),"state":"created"})
            self.send_response(204 if self.path == "/activity" else 405)
            self.end_headers()

        def do_GET(self):
            if self.path.startswith("/orders/"):
                hits.append(self.path)
                if self.path == "/orders/verify-3" and hits.count(self.path) == 1:
                    return self.reply({"state":"pending"},409)
                return self.reply({"count":1,"state":"confirmed"})
            if self.path not in ("/receipt", "/receipts", "/repair", "/reset", "/demo"):
                self.send_error(404)
                return
            hits.append(self.path)
            api = self.path == "/receipt"
            raw = b'{"count":1,"other":"DO-NOT-EXPORT"}' if api else b'<div class="receipt">OK</div>'
            if self.path == "/demo":
                raw = '<meta charset="utf-8"><title>订单沙箱</title><div id="status">就绪</div>'.encode()
            if self.path == "/repair":
                raw = (
                    b'<meta charset="utf-8"><div id="status">Ready</div>'
                    b'<button data-testid="save-receipt-now">Save</button><button data-testid="remove">Delete</button>'
                    b'<input type="password" data-testid="save-receipt-hidden">'
                    b'<script>fetch("/activity",{method:"POST"}).catch(()=>{});'
                    b'document.querySelector("button").onclick=()=>{document.getElementById("status").textContent='
                    b'"\\u5df2\\u4fdd\\u5b58"}</script>'
                )
            self.send_response(200)
            self.send_header("Content-Type", "application/json" if api else "text/html")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    target = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    return target, hits


def verify(temp, out):
    os.chdir(temp)
    for key in list(os.environ):
        if key.startswith("ATP_"):
            del os.environ[key]
    os.environ.update(ATP_DATABASE_URL=f"sqlite:///{temp / 'isolated.db'}", ATP_SECRET_KEY="synthetic-only",
                      ATP_BROWSER_TEST_DIST=str(DIST), ATP_LLM_BASE_URL="http://127.0.0.1:1", ATP_LLM_API_KEY="",
                      ATP_ALLURE_RESULTS_DIR=str(temp / "allure"), ATP_E2E_RUNS_ROOT=str(temp / "runs"),
                      PLAYWRIGHT_BROWSERS_PATH=str(ROOT / "e2e-runner/.pw-browsers"))
    import uvicorn
    from app.core.db import SessionLocal, init_db, engine
    from app.main import app
    from app.models import E2ERun, E2EScenario, Project, ReviewRecord
    assert Path(engine.url.database).resolve() == temp / "isolated.db"
    init_db()
    web = len(sys.argv)==1 or "web" in sys.argv[1:]
    delivery = len(sys.argv)==1 or "delivery" in sys.argv[1:]
    triage = len(sys.argv)==1 or "triage" in sys.argv[1:]
    chain = len(sys.argv)==1 or "chain" in sys.argv[1:]
    guard = len(sys.argv)==1 or "guard" in sys.argv[1:]
    request_edit = len(sys.argv)==1 or "request-edit" in sys.argv[1:]
    if delivery or triage or chain or web:
        tickets, hits = local_tickets()
        base = f"http://127.0.0.1:{tickets.server_port}"
    with SessionLocal() as db:
        db.add_all([Project(id=101, name="订单中心"), Project(id=102, name="物流服务")])
        db.flush()
        sample = {"web": web_sample(db, base if web else None),
                  "api": api_sample(db, base if chain else None), "quality": quality_sample(db)}
        if len(sys.argv) == 1 or "coverage" in sys.argv[1:]:
            sample["coverage"] = coverage_sample(db)
        if delivery or triage:
            if delivery:
                sample["delivery"] = delivery_sample(db, base)
            if triage:
                sample["triage"] = triage_sample(db,base)
        db.commit()

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            until = time.monotonic() + 15
            while thread.is_alive() and not server.started and time.monotonic() < until:
                time.sleep(0.05)
            assert server.started
            if triage:
                for _ in range(2):
                    verify_repair_stage(origin, sample["triage"], hits)
                hits.clear()  # 以下阶段只允许两次复核打开 /repair，禁止页面自行发送 /activity
            verify_ui = ["node", ROOT / "e2e-runner/scripts/verify-automation-quality.mjs", origin,
                         json.dumps(sample), out]
            main_flows = [arg for arg in sys.argv[1:] if arg not in ("chain", "guard", "request-edit")]
            if len(sys.argv)==1 or main_flows:
                subprocess.run([*verify_ui, *main_flows], check=True, timeout=300)
            with SessionLocal() as db:
                from app.models import Execution
                assert db.query(Execution).filter_by(project_id=101).count() == 4, "预览未获执行确认，不应生成新记录"
                assert db.query(Execution).count() == 4 + int(delivery)
                assert db.query(E2ERun).count() == int(delivery)+2*int(triage)
                if delivery or triage:
                    assert sorted(hits) == sorted(["/receipt","/receipts"]*int(delivery)+["/repair"]*(2*int(triage))), hits
                if triage:
                    from app.models import E2EScenarioVersion
                    seed=sample["triage"]
                    scene=db.get(E2EScenario,seed["scene"])
                    assert scene.current_version==2 and scene.review_status=="draft"
                    assert scene.cleanup_steps==seed["cleanup"] and scene.requires_write
                    assert scene.steps==[seed["steps"][0], {"action":"click","target":{
                        "type":"test_id","value":"save-receipt-now"}},seed["steps"][2]]
                    assert db.query(E2EScenarioVersion).filter_by(scenario_id=scene.id).count()==2
                    assert db.query(E2ERun).filter_by(project_id=104,status="failed").count()==2
                    assert db.query(ReviewRecord).filter_by(action="link_defect").count()==2
                    assert db.query(ReviewRecord).filter_by(action="unlink_defect").count()==1
                if delivery:
                    assert db.query(Execution).filter_by(project_id=103).one().passed == 1
                    assert db.query(E2ERun).filter_by(project_id=103).one().status == "passed"
                if web:
                    assert db.query(E2ERun).filter_by(project_id=101).count() == 0
                    assert db.query(E2EScenario).filter_by(project_id=101, review_status="approved").count() == 3
                    assert db.query(E2EScenario).filter_by(review_status="approved").count() == 3 + int(delivery)
                    assert db.query(ReviewRecord).filter_by(target_type="e2e_scenario", action="approve").count() == 2
            if chain:
                hits.clear()
                subprocess.run([*verify_ui, "chain"], check=True, timeout=160)
                expected = []
                for i in (1, 2, 3):
                    expected.extend(["POST /orders", f"/orders/demo-{i}", f"/orders/demo-{i}", "/orders/verify-3"])
                assert hits == expected, hits
                with SessionLocal() as db:
                    history = db.query(Execution).filter_by(project_id=101).order_by(Execution.id).all()
                    assert len(history)==7
                    for run, passed in zip(history[-3:],(3,4,4)):
                        assert run.execution_mode=="sequence" and run.case_ids==[1,2,2,3]
                        assert [row.case_id for row in run.results]==run.case_ids
                        assert (run.status, run.total, run.passed, run.failed)==("completed", 4, passed, 4-passed), (
                            run.id, run.status, run.total, run.passed, run.failed)
                print("真实接口顺序", hits, flush=True)
            if guard:
                from app.models import TestCase
                # 用一条未记录 expect 的旧配置复现。重新审核和检查只发生在临时库。
                with SessionLocal() as db:
                    case = db.get(TestCase, 2)
                    case.assertions = [case.assertions[0], {"type":"jsonpath", "path":"$.state"}]
                    before = db.query(Execution).count()
                    db.commit()
                subprocess.run([*verify_ui,"guard"], check=True, timeout=140)
                with SessionLocal() as db:
                    case = db.get(TestCase,2)
                    assert case.version == 2 and case.status == "approved"
                    assert case.assertions[-1]["expect"] == "confirmed"
                    assert before == db.query(Execution).count()
            if request_edit:
                from app.models import TestCase, TestCaseVersion
                with SessionLocal() as db:
                    request_edit_sample(db)
                    before = db.query(Execution).count()
                    db.commit()
                subprocess.run([*verify_ui,"request-edit"], check=True, timeout=120)
                with SessionLocal() as db:
                    case = db.get(TestCase,59)
                    assert db.query(Execution).count()==before
                    assert case.status=="draft" and case.version==8
                    restored = db.query(TestCaseVersion).filter_by(case_id=59,version=6).one().snapshot
                    assert restored["request"]["body"] == '{"ticket":false}'
                    encoded = db.query(TestCaseVersion).filter_by(case_id=59,version=7).one().snapshot
                    assert encoded["request"]["body"]=="false" and encoded["request"]["body_format"]=="json"
                    assert case.request["body"]=="false" and "body_format" not in case.request
                    assert type(case.assertions[0]["expect"]) is int and case.assertions[0]["expect"]==1
                    assert case.request["query"]["visible"]=="false"
                    assert case.request["headers"]["X-Sample"]=="new"
                    assert case.request["query"]["code"]=="123"
                    assert case.request["variables"][0]["value"]=="0"
                    assert isinstance(case.request["body"], str)
                    version = db.query(TestCaseVersion).filter_by(case_id=59,version=4).one()
                    assert version.snapshot["assertions"][0]["expect"] is True
                    assert version.snapshot["request"]["query"]["visible"] is False
                    saved = db.query(TestCaseVersion).filter_by(case_id=59,version=5).one()
                    assert saved.snapshot["request"]["headers"]["X-Sample"]=="parallel"
                    assert db.query(ReviewRecord).filter_by(target_type="test_case", target_id=59, action="rollback").count()==1
            if triage:
                verify_repair_stage(origin, sample["triage"], hits, saved=True)
            if web:
                from app.models import E2EStepResult
                hits.clear()
                subprocess.run([*verify_ui, "web-live"], check=True, timeout=130)
                with SessionLocal() as db:
                    run=db.query(E2ERun).filter_by(project_id=101).one()
                    assert (run.status, run.total_count, run.passed_count)==("passed", 4, 4)
                    assert run.execution_mode=="regression" and run.suite_id==sample["web"]["suite"]
                    rows=db.query(E2EStepResult).filter_by(run_id=run.id,action="scenario:result").order_by(E2EStepResult.id)
                    first,main,last=sample["web"]["scenes"]
                    phases=[(row.scenario_id,row.phase,row.status) for row in rows]
                    assert phases==[(first,"setup","passed"),(main,"main","passed"),(first,"main","passed"),
                                    (last,"teardown","passed")],phases
                    assert hits==["/demo"]*4,hits
                    print("真实套件", run.id, phases, flush=True)
        finally:
            server.should_exit = True
            thread.join(10)
            engine.dispose()
            if delivery or triage or chain or web:
                tickets.shutdown()
                tickets.server_close()


if __name__ == "__main__":
    groups = "web api tracking quality coverage delivery triage chain guard request-edit help".split()
    if any(name not in groups for name in sys.argv[1:]):
        print("用法: verify-automation-quality.py [" + " ".join(groups) + "]")
        print("不指定分组时全部执行。仅使用本机合成数据和临时库。")
        raise SystemExit(0 if sys.argv[1:] in (["-h"], ["--help"]) else 2)
    assert (DIST / "index.html").is_file(), "请先完成前端构建"
    if not __debug__:
        raise SystemExit("请启用 Python 断言")
    with tempfile.TemporaryDirectory(prefix="atp-quality-") as scratch:
        folder = Path(scratch).resolve()
        output = Path(os.getenv("ATP_QUALITY_OUTPUT", folder / "screens")).resolve()
        output.mkdir(parents=True, exist_ok=False)
        verify(folder, output)
