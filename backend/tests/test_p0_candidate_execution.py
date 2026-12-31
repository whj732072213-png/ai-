"""Only RC-13 receives the request. Rolling back must never credit RC-12."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection
from app.models import Document, Environment, Requirement, TestPoint, Execution
from app.reports import candidate
from app.runner import service
from tests.test_p0_evidence import add_case
from tests.test_phase3_execution_contract import environment, factory


def test_candidate_attribution_observation(factory):
    state = {"deployed": "RC-12"}
    checked = []

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path in ("/version", "/ticket")
            if self.path == "/ticket":
                checked.append(state["deployed"])
            body = json.dumps(dict(build=state["deployed"], used=True)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = threading.Thread(target=s.serve_forever, daemon=True)
    thread.start()

    def version():
        c = HTTPConnection("127.0.0.1", s.server_port, timeout=3)
        try:
            c.request("GET", "/version")
            return json.loads(c.getresponse().read())["build"]
        finally:
            c.close()

    try:
        env = environment(factory, 1)
        with factory() as db:
            db.get(Environment, env).base_url = f"http://127.0.0.1:{s.server_port}"
            db.add(
                Document(
                    id=1,
                    project_id=1,
                    name="ticket",
                    fmt="markdown",
                    content_hash="trial",
                    raw="#",
                )
            )
            db.add(
                Requirement(
                    id=1, project_id=1, document_id=1, title="redeem", review_status="approved"
                )
            )
            db.add(
                TestPoint(
                    id=1,
                    project_id=1,
                    requirement_id=1,
                    title="check",
                    review_status="approved",
                )
            )
            ids = [
                add_case(
                    db,
                    name="ticket",
                    request={"path": "/ticket", "method": "GET"},
                    assertions=[
                        {"type": "status_code", "expect": 200},
                        {"type": "jsonpath", "path": "$.used", "expect": True},
                    ],
                ).id
            ]
            db.commit()

            def freeze():
                p = candidate.freeze(
                    db,
                    candidate.Scope(
                        project_id=1,
                        environment_id=env,
                        case_ids=ids,
                        owner="local",
                        build=version(),
                    ),
                )
                return p

            def review(p):
                actual = version()
                r = candidate.assess(
                    db,
                    candidate.Assessment(
                        plan=p, observed_build=actual, reviewer="local", cleanup_confirmed=True
                    ),
                )
                assert not r["release_authorized"]
                return r

            original = freeze()
            state["deployed"] = "RC-13"
            newer = freeze()
            launch = candidate.Launch(plan=newer, observed_build=version())
            pv = service.preview_execution(db, environment_id=env, case_ids=ids, launch=launch)
            assert pv["candidate_plan_id"] == newer.plan_id
            run = service.run_execution(
                db,
                environment_id=env,
                case_ids=ids,
                launch=launch,
                expected_selection_digest=pv["selection_digest"],
            )
            assert (
                run["passed"] == 1 and checked == ["RC-13"] and db.query(Execution).count() == 1
            )
            report = review(newer)
            assert report["state"] == "passed"
            observed = report["items"][0]["observation"]
            assert (observed["source"], observed["build"], observed["plan_id"]) == ("manual", "RC-13", newer.plan_id)
            assert newer.frozen_at <= observed["observed_at"] <= report["verified_at"]
            assert review(original)["state"] == "insufficient"
            state["deployed"] = "RC-12"
            old = review(original)
            assert review(freeze())["state"] == "insufficient"
            assert old["state"] == "insufficient", "RC-12 never received a ticket request"
            assert old["items"][0]["execution_id"] is None
    finally:
        s.shutdown()
        s.server_close()
        thread.join(5)


def test_revoked_upstream_or_changed_binding_after_collection_never_dispatches(factory, monkeypatch):
    from tests.test_phase3_execution_contract import load
    from app.runner import input_contract

    env = environment(factory, 1)
    with factory() as db:
        db.add(TestPoint(id=1, project_id=1, title="scope", review_status="approved"))
        case = add_case(db, requirement_id=None)
        db.commit()
        plan = candidate.freeze(db, candidate.Scope(project_id=1, environment_id=env, case_ids=[case.id],
                                                     build="rc-1", owner="test"))
        kwargs = dict(environment_id=env, case_ids=[case.id],
                      launch=candidate.Launch(plan=plan, observed_build="rc-1"))
        digest = service.preview_execution(db, **kwargs)["selection_digest"]
        run, *_ = service._prepare_execution(db, **kwargs, expected_selection_digest=digest)
        try:
            engine, data = load(factory, monkeypatch, run.id)
            assert not data.load_errors
            sent = []
            monkeypatch.setattr(engine, "execute_case", lambda *args, **kw: sent.append(1))
            point = db.get(TestPoint, 1)
            for status, binding in [("draft", run.candidate_binding), ("approved", None)]:
                point.review_status = status
                run.candidate_binding = binding
                db.commit()
                result = engine._execute_prepared_case(data, data.cases[0])
                assert result["status"] == "error" and "未发送" in result["error_message"]
                assert not sent
        finally:
            input_contract.forget(run.id)


def test_version_probe_blocks_rollback_and_never_leaks(factory):
    import pytest
    from fastapi import HTTPException
    from app.models import ExecutionResult

    calls = []
    state = dict(build="rc1", flip=False)

    class Target(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/version":
                assert not self.headers.get("Authorization")
            elif state["flip"]:
                state["build"] = "private-value"
            calls.append(self.path)
            body = json.dumps(dict(version=state["build"], used=True)).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Target)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = environment(factory, 1)
        with factory() as db:
            db.get(Environment, env).base_url = f"http://127.0.0.1:{server.server_port}"
            db.add(TestPoint(id=1, project_id=1, title="scope", review_status="approved"))
            business = add_case(db, name="business", requirement_id=None,
                                request={"path": "/ticket", "method": "GET"})
            probe = add_case(db, name="probe", requirement_id=None, request={"path": "/version", "method": "GET"},
                             assertions=[{"type": "status_code", "expect": 200},
                                         {"type": "jsonpath", "path": "version", "expect": "rc1"}])
            db.commit()
            ids = [business.id, probe.id]
            scope = candidate.Scope(project_id=1, environment_id=env, case_ids=ids, probe_case_id=probe.id,
                                    owner="tester", build="rc1")

            def run(plan, selection):
                kw = dict(launch=candidate.Launch(plan=plan, observed_build="rc1"), case_ids=selection,
                          environment_id=env)
                old = calls.copy()
                digest = service.preview_execution(db, **kw)["selection_digest"]
                assert old == calls
                service.run_execution(db, **kw, expected_selection_digest=digest)
                db.expire_all()
                return candidate.assess(db, candidate.Assessment(plan=plan, observed_build="rc1",
                                                                  reviewer="tester", cleanup_confirmed=True))

            p = candidate.freeze(db, scope)
            assert not calls
            ok = run(p, ids)
            assert ok["state"] == "passed" and not ok["release_authorized"]
            assert calls[:3] == ["/version", "/ticket", "/version"]
            assert ok["items"][0]["build_checks"]["after"]["status"] == "matched"
            first = db.query(ExecutionResult).filter_by(case_id=business.id).one()
            snapshot = first.request_snapshot
            first.request_snapshot = {k: v for k, v in snapshot.items() if k != "build_probe"}
            db.commit()
            assert candidate.assess(db, candidate.Assessment(plan=p, observed_build="rc1",
                                    reviewer="tester", cleanup_confirmed=True))["state"] == "insufficient"
            first.request_snapshot = snapshot
            db.commit()
            calls.clear()
            state["flip"] = True
            bad = run(p, [business.id])
            assert calls == ["/version", "/ticket", "/version"]
            assert bad["state"] == "insufficient" and bad["passed"] == 0
            assert bad["items"][0]["build_checks"]["after"]["status"] == "mismatch"
            latest = db.query(ExecutionResult).order_by(ExecutionResult.id.desc()).first()
            assert "private-value" not in str([bad, latest.request_snapshot, latest.error_message])
            state.update(build="rc1", flip=False)
            with pytest.raises(HTTPException, match="重新冻结"):
                run(p, ids)
            calls.clear()
            for value, label in [(None, "unavailable"), ("other", "mismatch")]:
                state["build"] = value
                bad = run(candidate.freeze(db, scope), ids)
                assert bad["state"] == "insufficient" and calls == ["/version"]
                assert bad["items"][0]["build_checks"]["before"]["status"] == label
                calls.clear()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def test_probe_strict_source_and_bounded_reply(monkeypatch):
    from types import SimpleNamespace
    import pytest
    from app.runner import build_probe

    target = SimpleNamespace(base_url="http://127.0.0.1:9999", allow_hosts=["127.0.0.1"],
                             timeout=10, max_response_bytes=100000)
    get = {"path": "/info", "method": "GET"}
    check = {"type": "jsonpath", "path": "$.version", "expect": "v1"}
    status = {"type": "status_code", "expect": 200}
    case = SimpleNamespace(request=get, assertions=[check, status])
    assert build_probe.source(case, "v1", target.base_url) == ("/info", "version")
    case.request = get | dict(path_template="/info", headers={}, query={}, path_params={}, body=None)
    assert build_probe.source(case, "v1", target.base_url) == ("/info", "version")
    for patch in [{"path": p} for p in ("/../info", "//info", "/{{ticket}}", "/info?x", "https://example.invalid")] + [
        {"method": "POST"}, {"headers": {"Authorization": "dummy"}}, {"query": {"x": "y"}}, {"extract": [{"name": "foo"}]}, {"path_template": "/different"},
    ]:
        case.request = get | patch
        with pytest.raises(ValueError):
            build_probe.source(case, "v1", target.base_url)
    case.request = get
    for checks in [[status], [check], [check, check], [status, check | {"expect": "v2"}],
                   [status, check | {"path": "$.token"}], [status, check, check]]:
        case.assertions = checks
        with pytest.raises(ValueError):
            build_probe.source(case, "v1", target.base_url)

    def respond(method, url, **kw):
        assert method == "GET" and url == target.base_url + "/info"
        assert kw["limit"] == 65536 and kw["timeout"] == 3 and not kw["follow_redirects"]
        return code, {}, body, oversized

    monkeypatch.setattr(build_probe, "_request_with_limit", respond)
    for code, body, oversized in [(200, b'{"version":"bad","version":"v1"}', False), (200, b"oops", False),
                                  (200, b'{"version":"v1"}', True), (302, b'{"version":"v1"}', False),
                                  (500, b'{"version":"v1"}', False), (200, b'{"version":1}', False),
                                  (200, b'{"version": " "}', False)]:
        assert build_probe.check(target, "/info", "version", "v1")["status"] == "unavailable"
    code, body, oversized = 200, b'{"version":"v1"}', False
    assert build_probe.check(target, "/info", "version", "v1")["status"] == "matched"


def test_probe_subset_rechecks_approval_at_dispatch(factory, monkeypatch):
    import pytest
    from fastapi import HTTPException
    from tests.test_phase3_execution_contract import load
    from app.runner import input_contract, build_probe

    env = environment(factory, 1)
    with factory() as db:
        point = TestPoint(id=1, project_id=1, title="version", review_status="approved")
        db.add_all([point, TestPoint(id=2, project_id=1, title="ticket", review_status="approved")])
        c = add_case(db, test_point_id=2, requirement_id=None, request={"method": "GET", "path": "/ticket"})
        probe = add_case(db, requirement_id=None, request={"method": "GET", "path": "/info"},
                         assertions=[{"type": "status_code", "expect": 200},
                                     {"type": "jsonpath", "path": "$.build", "expect": "rc1"}])
        db.commit()
        scope = candidate.Scope(project_id=1, environment_id=env, case_ids=[c.id], probe_case_id=probe.id,
                                owner="tester", build="rc1")
        with pytest.raises(HTTPException, match="清单内"):
            candidate.freeze(db, scope)
        plan = candidate.freeze(db, scope.model_copy(update={"case_ids": [c.id, probe.id]}))
        kw = dict(environment_id=env, case_ids=[c.id], launch=candidate.Launch(plan=plan, observed_build="rc1"))
        digest = service.preview_execution(db, **kw)["selection_digest"]
        run, *_ = service._prepare_execution(db, **kw, expected_selection_digest=digest)
        try:
            engine, data = load(factory, monkeypatch, run.id)
            point.review_status = "draft"
            db.commit()
            monkeypatch.setattr(engine, "execute_case", lambda *a, **k: pytest.fail("unexpected business request"))
            monkeypatch.setattr(build_probe, "check", lambda *a, **k: pytest.fail("unexpected probe request"))
            result = engine._execute_prepared_case(data, data.cases[0])
            assert result["status"] == "error" and "未发送" in result["error_message"]
        finally:
            input_contract.forget(run.id)
