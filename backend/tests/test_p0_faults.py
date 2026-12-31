"""Exercise the real subprocess and evidence projection against a disposable ticket service."""
import json
import threading
from collections import Counter
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

from app.models import Document, Environment, ExecutionResult, Requirement, TestPoint
from app.reports import candidate
from app.reports.service import coverage
from app.runner import service
from tests.test_p0_evidence import add_case
from tests.test_phase3_execution_contract import environment, factory


class _TrialHandler(BaseHTTPRequestHandler):
    """Only this execution environment may read or change the synthetic ticket."""

    def parse_request(self):
        if not super().parse_request():
            return False
        if self.headers.get("Authorization") != f"Bearer {self.server.trial_id}":
            self.send_error(403)
            return False
        return True

    def log_message(self, *args):
        pass


def _unrelated_client(server, method, path):
    """Another local client, even one requesting a real route, cannot touch this run."""
    client = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
    try:
        client.request(method, path)
        response = client.getresponse()
        response.read()
        assert response.status == 403
    finally:
        client.close()


def test_ticket_faults_and_recovery(factory):
    correct = {"used":True, "refunds":0, "charges":1, "stock":8, "other_order":"unchanged", "completed":3}
    faults = dict(used=False, refunds=1, charges=2, stock=9, other_order="overwritten", completed=2)
    broken = False
    hits = []

    class Target(_TrialHandler):
        def do_GET(self):
            hits.append(self.path)
            key = self.path.lstrip("/")
            body = json.dumps({**correct, **({key:faults[key]} if broken else {})}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    server.trial_id = uuid4().hex
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        env_id = environment(factory, 1)
        with factory() as db:
            env = db.get(Environment, env_id)
            env.base_url = f"http://127.0.0.1:{server.server_port}"
            env.static_token = server.trial_id
            db.add(Document(id=1, project_id=1, name="ticket", fmt="markdown", content_hash="trial", raw="#"))
            db.add(Requirement(id=1, project_id=1, document_id=1, title="reconcile", review_status="approved"))
            db.add(TestPoint(id=1, project_id=1, requirement_id=1, title="result", review_status="approved"))
            ids = [add_case(db, name=key, request={"path":"/"+key, "method":"GET"}, assertions=[
                {"type":"status_code","expect":200},{"type":"jsonpath","path":"$."+key,"expect":value}
            ]).id for key,value in correct.items()]
            db.commit()
            scope = candidate.Scope(project_id=1, environment_id=env_id, case_ids=ids, owner="local", build="RC1")
            plan = candidate.freeze(db, scope)
            def verify(plan):
                return candidate.assess(db, candidate.Assessment(
                    plan=plan, observed_build=plan.build, reviewer="local", cleanup_confirmed=True))
            def run(active):
                launch = candidate.Launch(plan=active, observed_build=active.build)
                preview = service.preview_execution(db, environment_id=env_id, case_ids=ids, launch=launch)
                return service.run_execution(db, environment_id=env_id, case_ids=ids, launch=launch,
                    expected_selection_digest=preview["selection_digest"])
            assert verify(plan)["state"] == "insufficient"
            _unrelated_client(server, "GET", "/used")
            assert hits == []
            for broken, expected in [(False,"passed"), (True,"blocked"), (False,"needs_review")]:
                outcome = run(plan)
                assert outcome["passed"] == (0 if broken else 6)
                assert outcome["failed"] == (6 if broken else 0)
                assert verify(plan)["state"] == expected
                report = coverage(db, project_id=1)["items"][0]
                assert report["coverage_state"] == ("failed" if broken else expected)
            assert len(hits) == 18
            assert Counter(hits) == {"/" + key: 3 for key in correct}
            assert all(row.request_snapshot["case_version"] == 1 for row in db.query(ExecutionResult))
            plan2 = candidate.freeze(db, scope.model_copy(update={"build":"RC2"}))
            assert verify(plan2)["passed"] == 0
            run(plan2)
            assert verify(plan2)["state"] == "passed"
            assert not verify(plan2)["release_authorized"]
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def test_two_ticket_revisions_reuse_cases_but_not_execution_evidence(factory):
    """Synthetic pending acknowledgements. No assumptions about real deadlines or refund policy."""
    state = {}
    calls = []

    class Ticket(_TrialHandler):
        def handle_ticket(self):
            calls.append((self.command, self.path))
            tid, fault = state["ticket"], state["fault"]
            op = self.path.split("/")[-1]
            if self.path == "/redeem":
                answer = {"accepted": True, "ticket": tid}
            elif self.path != f"/tickets/{tid}/{op}":
                self.send_error(404)
                return
            elif op == "refund":
                state["refunds"] += int(fault == "refund")
                answer = {"received": True}
            elif op == "ledger":
                answer = {"refunds": state["refunds"]}
            elif op == "callback":
                state["callbacks"] += 1
                if fault != "lost" and (fault == "duplicate" or not state["uses"]):
                    state["uses"] += 1
                answer = {"received": True}
            elif op == "status":
                answer = {"used": bool(state["uses"]), "uses": state["uses"]}
            else:
                self.send_error(404)
                return
            if op != "redeem":
                answer["ticket"] = "wrong-ticket" if fault == "wrong" and op == "status" else tid
            payload = json.dumps(answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = handle_ticket

    server = ThreadingHTTPServer(("127.0.0.1", 0), Ticket)
    server.trial_id = uuid4().hex
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        env_id = environment(factory, 1)
        with factory() as db:
            env = db.get(Environment, env_id)
            env.base_url = f"http://127.0.0.1:{server.server_port}"
            env.static_token = server.trial_id
            env.isolation_tag = "isolated"
            db.add(Document(id=1, project_id=1, name="synthetic", fmt="markdown", content_hash="v1", raw="#"))
            db.add(Requirement(id=1, project_id=1, document_id=1, title="ticket", review_status="approved"))
            db.add(TestPoint(id=1, project_id=1, requirement_id=1, title="identity", review_status="approved"))

            def step(name, method, action, **expect):
                request = dict(method=method)
                if action == "redeem":
                    request.update(path="/redeem", extract=[{"name": "ticket", "path": "$.ticket"}])
                else:
                    request.update(path_template="/tickets/{id}/" + action, path_params={"id": {"value": "{{ticket}}"}})
                    expect.update(ticket="{{ticket}}")
                checks = [{"type": "status_code", "expect": 200}]
                checks += [dict(type="jsonpath", path="$." + key, expect=value) for key, value in expect.items()]
                return add_case(db, name=name, request=request, assertions=checks).id

            ids = [
                step("exchange", "POST", "redeem", accepted=True),
                step("pending", "GET", "status", used=False, uses=0),
                step("apply", "POST", "refund", received=True),
                step("check ledger", "GET", "ledger", refunds=0),
                step("ack", "POST", "callback", received=True),
                step("confirm", "GET", "status", used=True, uses=1),
            ]

            def freeze(build):
                db.commit()
                plan = candidate.freeze(db, candidate.Scope(project_id=1, environment_id=env_id,
                                        case_ids=ids, owner="synthetic", build=build))
                assert verify(plan)["passed"] == 0
                return plan

            def verify(plan):
                report = candidate.assess(db, candidate.Assessment(plan=plan, observed_build=plan.build,
                                          cleanup_confirmed=not state, reviewer="simulation"))
                assert report["release_authorized"] is False
                return report

            def run(plan, fault, expected, fail_at=None):
                calls.clear()
                state.update(ticket=f"sim-{plan.build}-{fault}", fault=fault, uses=0, refunds=0, callbacks=0)
                args = dict(environment_id=env_id, case_ids=plan.case_ids, execution_mode="sequence",
                            launch=candidate.Launch(plan=plan, observed_build=plan.build))
                digest = service.preview_execution(db, **args)["selection_digest"]
                if fault == "ok":
                    _unrelated_client(server, "GET", "/json/version")
                    _unrelated_client(server, "POST", f"/tickets/{state['ticket']}/callback")
                    assert not calls and state["callbacks"] == state["uses"] == 0
                outcome = service.run_execution(db, **args, expected_selection_digest=digest)
                assert outcome["status"] == "completed"
                assert len(calls) == (fail_at or len(plan.case_ids))
                assert all(path.startswith(f"/tickets/{state['ticket']}/") for _, path in calls[1:])
                root = f"/tickets/{state['ticket']}/"
                sequence = [("POST", "/redeem"), ("GET", root + "status"), ("POST", root + "refund"),
                            ("GET", root + "ledger"), ("POST", root + "callback"), ("GET", root + "status")]
                if plan.build == "RC2":
                    sequence += sequence[-2:]
                assert calls == sequence[:fail_at]
                if fail_at:
                    assert outcome["passed"] == fail_at - 1
                else:
                    assert state["uses"] == 1 and state["refunds"] == 0
                    assert state["callbacks"] == (2 if plan.build == "RC2" else 1)
                    assert verify(plan)["state"] == "insufficient"  # cleanup still pending
                if fault == "duplicate":
                    assert state["uses"] == 2 and state["callbacks"] == 2
                if fault == "refund":
                    assert state["refunds"] == 1
                state.clear()
                report = verify(plan)
                assert report["state"] == expected, report["reasons"]
                if fail_at:
                    assert report["items"][fail_at - 1]["status"] == "blocked"
                    assert all(i["status"] == "insufficient" for i in report["items"][fail_at:])
                return outcome["execution_id"]

            first = freeze("RC1")
            run(first, "ok", "passed")
            run(first, "wrong", "blocked", 2)
            run(first, "refund", "blocked", 4)
            run(first, "lost", "blocked", 6)
            last = run(first, "fixed", "needs_review")
            # Second change is a simulated risk, not an approved channel rule.
            ids += [step("repeat ack", "POST", "callback", received=True),
                    step("check idempotence", "GET", "status", used=True, uses=1)]
            second = freeze("RC2")
            assert second.inputs[:6] == first.inputs
            run(second, "ok", "passed")
            failed = run(second, "duplicate", "blocked", 8)
            run(second, "fixed", "needs_review")
            assert verify(second)["items"][-1]["failure_id"] == failed
            assert all(item["execution_id"] == last for item in verify(first)["items"])
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
