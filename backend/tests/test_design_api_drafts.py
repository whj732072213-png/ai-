"""首轮接口设计合并为一个可恢复进度的后台任务。"""
import json

import pytest
from app.api import routes
from app.core import db as core_db
from app.models import AiJob, ApiSpec, Document, Execution, TestCase, TestPoint
from tests.test_preparation import api


@pytest.fixture
def first_upload(api, monkeypatch):
    c, sessions = api
    operations = [
        ("/orders/{id}", "get", "order"), ("/orders/{id}", "post", "save"),
        ("/attachments/{id}", "get", "attachment"), ("/orders/next/{id}", "get", "next"),
    ]
    spec = {"openapi": "3.0.3", "info": {"title":"订单练习", "version":"1"}, "paths":{}}
    for path, method, name in operations:
        spec["paths"].setdefault(path, {})[method] = {
            "operationId":name, "summary":name, "parameters":[{"in":"path", "name":"id", "required":True,
                                                             "schema":{"type":"integer","minimum":1}}],
            "responses":{"200":{"description":"ok"}, "404":{"description":"missing"}},
        }
    res = c.post("/api/documents/upload", files={"file":("orders.json", json.dumps(spec).encode())},
                 data={"project_id":"11"}).json()
    assert res["specs"] == 4
    did = res["document_id"]
    monkeypatch.setattr(core_db, "SessionLocal", sessions)
    monkeypatch.setattr(routes, "_spawn_runner", lambda *_: None)
    return c, sessions, did


def start(c, did, status=200, **overrides):
    data = dict(use_llm=False, use_schemathesis=False, wait=False, prefix="/orders/", method="GET",
                limit=1, include_cases=True, expected_version=1, expected_project_id=11)
    data.update(overrides)
    res = c.post(f"/api/documents/{did}/points", json=data)
    assert res.status_code == status, res.text
    return res.json()


def run(sessions, ident):
    with sessions() as db:
        target, args, kwargs = routes._runner_spec(db.get(AiJob, ident))
    target(*args, **kwargs)
    with sessions() as db:
        return db.get(AiJob, ident)


def test_single_claim_same_scope_both_stages(first_upload):
    c, sessions, did = first_upload
    ident = start(c, did)["job_id"]
    replay = start(c, did)
    assert replay["job_id"] == ident and replay["reused"]
    start(c, did, 409, include_cases=False)
    job = run(sessions, ident)
    assert job.status == "succeeded", job.error
    assert job.result["specs"] == 1 and job.result["to_insert"] > 1
    assert job.result["cases"]["to_insert"] > 0
    with sessions() as db:
        points = db.query(TestPoint).all()
        cases = db.query(TestCase).all()
        spec = db.query(ApiSpec).filter(ApiSpec.document_id==did, ApiSpec.path.startswith("/orders/"),
                                        ApiSpec.method.ilike("get")).order_by(ApiSpec.id).first()
        assert {p.api_spec_id for p in points} == {spec.id}
        assert {case.test_point_id for case in cases} == {p.id for p in points}
        assert all(case.project_id == 11 and case.status != "approved" for case in cases)
        assert not db.query(Execution).count()
        assert db.query(AiJob).count() == 1
    start(c, did, 409)
    # Existing separate steps still accept manual requests.
    cases = c.post(f"/api/documents/{did}/cases", json=dict(use_llm=False, dry_run=True, expected_version=1))
    assert cases.status_code == 200 and cases.json()["to_skip_same"] > 0


def test_pause_on_mismatched_inputs_or_replaced_version(first_upload):
    c, sessions, did = first_upload
    for args in [{"expected_version":2}, {"expected_project_id":12}]:
        start(c, did, 409, **args)
        r = c.post(f"/api/documents/{did}/cases", json={"use_llm":False,**args})
        assert r.status_code == 409
    for args in [{"wait":True}, {"dry_run":True}, {"expected_version":None}, {"expected_project_id":None}]:
        start(c, did, 422, **args)
    with sessions() as db:
        assert not db.query(AiJob).count()
    ident = start(c, did)["job_id"]
    with sessions() as db:
        db.get(Document, did).version = 2
        db.commit()
    job = run(sessions, ident)
    assert job.status == "failed" and "版本" in job.error
    with sessions() as db:
        assert not db.query(TestPoint).count() and not db.query(TestCase).count()


@pytest.mark.parametrize("change", ["version", "cancel", "failure", "none", "separate"])
def test_between_steps_never_widens_scope(first_upload, monkeypatch, change):
    from app.testpoint import service
    from app.casegen import service as cases
    from datetime import datetime
    c, sessions, did = first_upload
    orig = service.generate_and_store

    def after(db, doc, **kw):
        stats = orig(db, doc, **kw)
        with sessions() as second:
            if change == "version":
                second.get(Document, did).version = 2
            if change == "cancel":
                second.get(AiJob, kw["job_id"]).cancel_requested_at = datetime.utcnow()
            second.commit()
        return stats

    def fail(*a, **kw):
        if change != "failure":
            pytest.fail("没有有效范围时不应启动第二阶段")
        raise ValueError("模拟用例生成异常")

    monkeypatch.setattr(service, "generate_and_store", after)
    monkeypatch.setattr(cases, "generate_cases_and_store", fail)
    ident = start(c, did, prefix="/empty/" if change=="none" else "/orders/", include_cases=change!="separate")["job_id"]
    job = run(sessions, ident)
    if change=="separate":
        assert job.status == "succeeded" and "cases" not in job.result
    elif change=="cancel":
        assert job.status == "cancelled"
    else:
        assert job.status == "partial_succeeded" and job.result["cases_paused"]
    with sessions() as db:
        assert bool(db.query(TestPoint).count()) == (change!="none")
        assert not db.query(TestCase).count() and not db.query(Execution).count()
