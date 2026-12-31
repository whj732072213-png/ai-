"""通用评测创建入口的范围回归。每例只用新建的内存 SQLite，不启动后台任务。"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.db import Base, get_db
from app.main import app
from app.models import ApiSpec, Document, EvaluationRun, Project, Requirement, TestCase, TestPoint

RUNS = "/api/evaluations/runs"
CASES = ("functional_testcase", "api_testcase")


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override_db():
        with sessions() as scope:
            yield scope

    monkeypatch.setitem(app.dependency_overrides, get_db, override_db)
    client = TestClient(app)
    try:
        with sessions() as db:
            db.add_all([Project(id=1, name="甲"), Project(id=2, name="乙")])
            db.flush()
            for did in (1, 2):
                db.add(Document(id=did, project_id=1, name=f"资料{did}", content_hash=f"h{did}", raw="正文"))
                db.flush()
                db.add(Requirement(id=did, document_id=did, project_id=1, title=f"需求{did}"))
                db.add(ApiSpec(id=did, document_id=did, spec_hash=f"s{did}", method="GET",
                               path=f"/items/{did}", operation_id=f"op{did}"))
                db.flush()
                for kind, pid in (("functional", did), ("api", did + 10)):
                    rid = did if kind == "functional" else None
                    db.add(TestPoint(id=pid, title=f"点{pid}", project_id=1, requirement_id=rid,
                                     api_spec_id=did if kind == "api" else None))
                    db.flush()
                    db.add(TestCase(id=pid, name=f"用例{pid}", project_id=1, case_type=kind,
                                    test_point_id=pid, requirement_id=rid))
            db.commit()
            yield client, db
    finally:
        client.close()
        engine.dispose()


def post(client, target, source="document", ref="doc:2", limit=200):
    return client.post(RUNS, json={
        "project_id": 1, "target_type": target, "source_type": source,
        "source_ref": ref, "sample_limit": limit,
    })


def rejected(response, db):
    assert response.status_code == 400, response.text
    assert response.json()["detail"]
    assert db.query(EvaluationRun).count() == 0


@pytest.mark.parametrize("target,case_id", [(CASES[0], 2), (CASES[1], 12)])
@pytest.mark.parametrize("limit", [200, 1])
def test_document_scoped_before_limit(env, target, case_id, limit):
    client, db = env
    response = post(client, target, limit=limit)
    assert response.status_code == 200, response.text
    result = response.json()
    run = db.get(EvaluationRun, result["id"])
    # 故意把非目标文档排在最前面。只比总数会漏掉 limit=1 的串文档问题。
    assert [s["case_id"] for s in run.target_snapshot] == [case_id]
    assert run.total_samples == result["total_samples"] == 1
    assert result["scope_total"] == 1 and result["scope_truncated"] is False
    assert run.source_ref == "doc:2"
    assert run.target_snapshot[0]["api_spec_id"] == (2 if target == CASES[1] else None)
    execution = client.post(f"{RUNS}/{run.id}/execute", params={"wait": True})
    assert execution.status_code == 200, execution.text
    samples = client.get(f"{RUNS}/{run.id}/samples").json()
    assert samples["total"] == 1
    assert [row["target_ref"] for row in samples["items"]] == [f"case:{case_id}"]
    report = client.get(f"{RUNS}/{run.id}/report").json()
    assert report["status"] == "completed"
    assert report["total_samples"] == report["completed_samples"] == 1


@pytest.mark.parametrize("target", CASES)
@pytest.mark.parametrize("ref", [None, "", "doc:0", "doc:999", "requirement:2", "doc:1:2", "doc:9223372036854775808"])
def test_invalid_document_ref_rejected(env, target, ref):
    client, db = env
    rejected(post(client, target, ref=ref), db)


@pytest.mark.parametrize("target,case_id", [(CASES[0], 2), (CASES[1], 12)])
@pytest.mark.parametrize("model,attribute,value", [
    (Document, "project_id", 2), (Document, "project_id", None), (Document, "deleted_at", datetime(2026, 1, 1)),
    (TestPoint, "project_id", 2), (TestPoint, "project_id", None), (TestPoint, "deleted_at", datetime(2026, 1, 1)),
    (TestPoint, "stale", True), (TestCase, "project_id", 2), (TestCase, "project_id", None),
    (TestCase, "deleted_at", datetime(2026, 1, 1)), (TestCase, "stale", True),
])
def test_invalid_chain_never_falls_back_to_other_document(env, target, case_id, model, attribute, value):
    client, db = env
    row = db.get(model, 2 if model is Document else case_id)
    setattr(row, attribute, value)
    db.commit()
    rejected(post(client, target), db)


@pytest.mark.parametrize("model,attribute,value", [
    (Requirement, "project_id", 2), (Requirement, "project_id", None),
    (Requirement, "deleted_at", datetime(2026, 1, 1)), (Requirement, "stale", True),
    (TestCase, "requirement_id", 1), (TestCase, "requirement_id", None),
    (TestPoint, "requirement_id", 1), (TestPoint, "requirement_id", None),
])
def test_functional_requires_consistent_requirement(env, model, attribute, value):
    client, db = env
    setattr(db.get(model, 2), attribute, value)
    db.commit()
    rejected(post(client, CASES[0]), db)


@pytest.mark.parametrize("spec_id", [None, 1])
def test_api_requires_spec_from_selected_document(env, spec_id):
    client, db = env
    db.get(TestPoint, 12).api_spec_id = spec_id
    db.commit()
    rejected(post(client, CASES[1]), db)


@pytest.mark.parametrize("target", (*CASES, "requirement", "testpoint"))
@pytest.mark.parametrize("source", ["auto", "sampling"])
def test_generic_creation_cannot_impersonate_system_source(env, target, source):
    client, db = env
    rejected(post(client, target, source=source), db)


@pytest.mark.parametrize("target,case_id", [(CASES[0], 1), (CASES[1], 11)])
def test_existing_manual_selection_stays_available(env, target, case_id):
    client, db = env
    result = client.post(RUNS, json={
        "project_id": 1, "target_type": target, "source_type": "manual_selection", "case_ids": [case_id]
    })
    assert result.status_code == 200, result.text
    assert [s["case_id"] for s in db.get(EvaluationRun, result.json()["id"]).target_snapshot] == [case_id]

@pytest.mark.parametrize("target,case_id", [(CASES[0], 2), (CASES[1], 12)])
def test_scope_counts_only_matching_candidates_before_truncation(env, target, case_id):
    client, db = env
    original = db.get(TestCase, case_id)
    db.add(TestCase(id=21, name="同文档另一条", project_id=1, case_type=original.case_type,
                    test_point_id=original.test_point_id, requirement_id=original.requirement_id))
    db.commit()
    result = post(client, target, ref="document:2", limit=1).json()
    assert result["scope_total"] == 2 and result["scope_truncated"] is True
    assert [s["case_id"] for s in db.get(EvaluationRun, result["id"]).target_snapshot] == [case_id]


@pytest.mark.parametrize("status", [None, "legacy"])
def test_unknown_run_with_passing_samples_is_incomplete(status):
    from app.evaluation.service import _quality_conclusion
    run = EvaluationRun(status=status)
    assert _quality_conclusion(run, {"passed": 2})["code"] == "incomplete_results"
    assert _quality_conclusion(run, {"failed": 1})["code"] == "issues_found"


@pytest.mark.parametrize("target", ["requirement", "testpoint"])
@pytest.mark.parametrize("ref", ["requirement:2", "doc:9223372036854775808"])
def test_invalid_asset_document_refs(env, target, ref):
    client, db = env
    rejected(post(client, target, ref=ref), db)


def regression(client, chain, note, *, did=2, kind="must_include", case_type=None):
    url = "/api/evaluations/regressions"
    response = client.post(url, json=dict(project_id=1, document_id=did, chain=chain,
                                         note=note, kind=kind, case_type=case_type))
    assert response.status_code == 200, response.text
    confirmed = client.patch(f"{url}/{response.json()['id']}", json={"status": "confirmed"})
    assert confirmed.status_code == 200
    return client.post(f"{url}/check", params={"project_id": 1}).json()


@pytest.mark.parametrize("chain,note", [("requirement", "需求1"), ("testpoint", "点12"), ("testcase", "用例12")])
@pytest.mark.parametrize("kind", ["must_not", "must_include"])
def test_empty_regression_document_never_borrows_other_assets(env, chain, note, kind):
    client, db = env
    db.add(Document(id=3, project_id=1, name="空", content_hash="empty", raw="正文"))
    db.commit()
    result = regression(client, chain, note, did=3, kind=kind)
    assert result == dict(checked=1, skipped=1, passed=0, failed=0, incomplete=0, violations=[])


@pytest.mark.parametrize("chain,note,expected", [
    ("testcase", "用例", ["case:2", "case:12"]),
    ("testpoint", "点", ["testpoint:2", "testpoint:12"]),
    ("requirement", "需求", ["requirement:2"]),
])
def test_regression_returns_only_document_violations(env, chain, note, expected):
    client, db = env
    result = regression(client, chain, note, kind="must_not")
    assert result["failed"] == 1
    assert result["violations"][0]["violations"] == expected


@pytest.mark.parametrize("case_type,model,key,field,value", [
    ("functional", Requirement, 2, "stale", True),
    ("functional", TestCase, 2, "requirement_id", 1),
    ("functional", TestPoint, 2, "project_id", 2),
    ("functional", TestPoint, 2, "stale", True),
    ("api", ApiSpec, 2, "document_id", 1),
    ("api", TestPoint, 12, "deleted_at", datetime(2026, 1, 1)),
])
def test_regression_requires_consistent_active_chain(env, case_type, model, key, field, value):
    client, db = env
    setattr(db.get(model, key), field, value)
    db.commit()
    result = regression(client, "testcase", "用例", case_type=case_type)
    assert result["skipped"] == 1 and result["passed"] == 0


def test_archived_source_cannot_validate_existing_regression(env):
    client, db = env
    assert regression(client, "testcase", "用例2")["passed"] == 1
    db.get(Document, 2).deleted_at = datetime(2026, 1, 1)
    db.commit()
    url = "/api/evaluations/regressions"
    assert client.post(url+"/check", params={"project_id": 1}).json()["skipped"] == 1
    assert client.post(url, json=dict(project_id=1, document_id=2, note="旧文档")).status_code == 400


def test_regression_finds_last_requirement_after_2000(env):
    client, db = env
    db.add_all(Requirement(id=i, project_id=1, document_id=2, title=f"批次第{i}项")
               for i in range(3, 2004))
    db.commit()
    result = regression(client, "requirement", "批次第2003项", kind="must_not")
    assert result["failed"] == 1
    assert result["violations"][0]["violations"] == ["requirement:2003"]
