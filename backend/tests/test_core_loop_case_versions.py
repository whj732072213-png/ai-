"""Case history must preserve functional fields and typed API values after edits and rollbacks."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.routes import router
from app.core.db import Base, get_db
from app.models import ReviewRecord, TestCase, TestCaseVersion, TestPoint


ORIGINAL_CONTENT = {
    "preconditions": ["原始前置 A"],
    "steps": ["原始步骤 A"],
    "test_data": {"sample": "A"},
    "expected_result": "原始预期 A",
    "module_name": "原始模块 A",
}
EDITED_CONTENT = {
    "preconditions": ["修改前置 B"],
    "steps": ["修改步骤 B"],
    "test_data": {"sample": "B"},
    "expected_result": "修改预期 B",
    "module_name": "修改模块 B",
}


@pytest.fixture
def version_case():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    with factory() as db:
        point = TestPoint(title="合成功能测试点", fingerprint="core-loop-versions")
        db.add(point)
        db.flush()
        case = TestCase(
            test_point_id=point.id, name="合成功能用例", case_type="functional",
            status="approved", review_reason="人工确认", locked=True, version=1,
            **ORIGINAL_CONTENT,
        )
        db.add(case)
        db.flush()
        case_id = case.id
        db.add(TestCaseVersion(
            case_id=case_id, version=1, change_source="ai",
            snapshot={
                "name": case.name, "request": {}, "assertions": [], "level": case.level,
                "status": case.status, "review_reason": case.review_reason,
                "case_type": "functional", "version": 1, **ORIGINAL_CONTENT,
            },
        ))
        db.commit()

    def override_db():
        with factory() as db:
            yield db

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, factory, case_id
    engine.dispose()


@pytest.mark.parametrize("field", ORIGINAL_CONTENT)
def test_version_diff_exposes_functional_content_changes(version_case, field):
    client, _, case_id = version_case
    path = f"/api/testcases/{case_id}"
    assert client.patch(path, json={field: EDITED_CONTENT[field]}).status_code == 200
    response = client.get(path + "/versions/diff", params={"from_version": 1, "to_version": 2})
    assert response.status_code == 200
    assert response.json()["changes"].get(field) == {
        "from": ORIGINAL_CONTENT[field], "to": EDITED_CONTENT[field],
    }


def test_rollback_created_version_preserves_content_for_later_rollback(version_case):
    client, factory, case_id = version_case
    path = f"/api/testcases/{case_id}"
    edited = client.patch(path, json=EDITED_CONTENT)
    assert edited.status_code == 200
    assert edited.json()["status"] == "draft"
    assert client.post(path + "/rollback", json={"version": 1}).status_code == 200
    assert client.patch(path, json={"steps": ["再次修改 C"], "expected_result": "再次修改 C"}).status_code == 200
    rolled_back = client.post(path + "/rollback", json={"version": 3})
    assert rolled_back.status_code == 200
    body = client.get(path).json()
    assert {field: body[field] for field in ORIGINAL_CONTENT} == ORIGINAL_CONTENT
    assert body["version"] == 5
    assert body["status"] == "approved"
    assert body["review_reason"] == "人工确认"
    assert body["locked"] is True
    assert body["manual_edited"] is True
    versions = client.get(path + "/versions").json()
    assert [row["version"] for row in versions] == [1, 2, 3, 4, 5]
    for row in (versions[2], versions[4]):
        assert row["change_source"] == "rollback"
        assert {field: row["snapshot"][field] for field in ORIGINAL_CONTENT} == ORIGINAL_CONTENT
        assert row["snapshot"]["case_type"] == "functional"
    with factory() as db:
        records = db.query(ReviewRecord).filter_by(target_type="test_case", target_id=case_id).all()
        assert [record.action for record in records] == ["update", "rollback", "update", "rollback"]


def test_legacy_snapshot_keeps_functional_fields_it_did_not_record(version_case):
    client, factory, case_id = version_case
    path = f"/api/testcases/{case_id}"
    with factory() as db:
        version = db.query(TestCaseVersion).filter_by(case_id=case_id, version=1).one()
        version.snapshot = {"name": "旧版名称", "status": "draft", "version": 1}
        db.commit()
    assert client.patch(path, json=EDITED_CONTENT).status_code == 200
    assert client.post(path + "/rollback", json={"version": 1}).status_code == 200
    body = client.get(path).json()
    assert body["name"] == "旧版名称"
    assert body["status"] == "draft"
    assert {field: body[field] for field in EDITED_CONTENT} == EDITED_CONTENT


def test_rollback_snapshot_keeps_explicit_empty_functional_values(version_case):
    client, factory, case_id = version_case
    path = f"/api/testcases/{case_id}"
    empty_content = {"preconditions": [], "steps": [], "test_data": {}, "expected_result": "", "module_name": ""}
    with factory() as db:
        version = db.query(TestCaseVersion).filter_by(case_id=case_id, version=1).one()
        version.snapshot = {**version.snapshot, **empty_content}
        db.commit()
    assert client.patch(path, json=EDITED_CONTENT).status_code == 200
    assert client.post(path + "/rollback", json={"version": 1}).status_code == 200
    snapshot = client.get(path + "/versions").json()[-1]["snapshot"]
    assert {field: snapshot.get(field) for field in empty_content} == empty_content


def _api_json(field, value):
    if field == "request":
        return {"method": "POST", "path": "/synthetic", "body": {"values": [value]}}
    return [{"type": "jsonpath", "path": "$.result", "expect": {"values": [value]}}]


def _seed_api_json(factory, case_id, field, current, original):
    from app.casegen.versions import snapshot

    with factory() as db:
        case = db.get(TestCase, case_id)
        case.case_type = "api"
        case.request = {"method": "GET", "path": "/synthetic"}
        case.assertions = [{"type": "status_code", "expect": 200}]
        setattr(case, field, _api_json(field, current))
        version = db.query(TestCaseVersion).filter_by(case_id=case_id, version=1).one()
        version.snapshot = {**snapshot(case), field: _api_json(field, original)}
        db.commit()


def _api_value(field, data):
    if field == "request":
        return data[field]["body"]["values"][0]
    return data[field][0]["expect"]["values"][0]


def _check_value(field, data, expected):
    actual = _api_value(field, data)
    assert type(actual) is type(expected) and actual == expected


@pytest.mark.parametrize("field", ["request", "assertions"])
@pytest.mark.parametrize("before,after", [(1, True), (False, 0), (0, False), (True, 1)])
def test_api_edit_distinguishes_json_boolean_and_number(version_case, field, before, after):
    client, factory, cid = version_case
    _seed_api_json(factory, cid, field, before, before)
    path = f"/api/testcases/{cid}"
    changed = {field: _api_json(field, after)}
    response = client.patch(path, json=changed)
    assert response.status_code == 200
    result = client.get(path).json()
    assert result["version"] == 2 and result["status"] == "draft" and result["locked"]
    _check_value(field, result, after)
    versions = client.get(path + "/versions").json()
    _check_value(field, versions[0]["snapshot"], before)
    _check_value(field, versions[1]["snapshot"], after)
    assert versions[1]["change_source"] == "manual"
    delta = client.get(path + "/versions/diff?from_version=1&to_version=2").json()["changes"][field]
    _check_value(field, {field: delta["from"]}, before)
    _check_value(field, {field: delta["to"]}, after)
    assert client.patch(path, json=changed).json()["version"] == 2
    assert len(client.get(path + "/versions").json()) == 2
    with factory() as db:
        assert db.query(ReviewRecord).filter_by(target_type="test_case", target_id=cid, action="update").count()


@pytest.mark.parametrize("field", ["request", "assertions"])
def test_api_rollback_keeps_snapshot_and_saved_type_in_sync(version_case, field):
    client, factory, cid = version_case
    _seed_api_json(factory, cid, field, False, 0)
    path = f"/api/testcases/{cid}"
    assert _api_value(field, client.get(path).json()) is False
    assert client.post(path + "/rollback", json={"version": 1}).status_code == 200
    current = client.get(path).json()
    value = _api_value(field, current)
    assert type(value) is int and value == 0
    versions = client.get(path + "/versions").json()
    _check_value(field, versions[-1]["snapshot"], value)
    assert versions[-1]["change_source"] == "rollback"
    assert current["version"] == versions[-1]["version"] == 2


def test_api_rollback_checks_the_revision_the_user_saw(version_case):
    client, factory, cid = version_case
    _seed_api_json(factory, cid, "assertions", 1, 1)
    path = f"/api/testcases/{cid}"
    opened = client.get(path).json()
    assert client.patch(path, json={"assertions": _api_json("assertions", True)}).json()["version"] == 2
    newer = client.get(path).json()
    assert newer["review_revision"] != opened["review_revision"]
    attempt = client.post(path + "/rollback", json={"version": 1, "expected_revision": opened["review_revision"]})
    assert attempt.status_code == 409
    _check_value("assertions", client.get(path).json(), True)
    assert len(client.get(path + "/versions").json()) == 2
    with factory() as db:
        assert not db.query(ReviewRecord).filter_by(target_id=cid, action="rollback").count()
    saved = client.post(path + "/rollback", json={"version": 1, "expected_revision": newer["review_revision"]})
    assert saved.status_code == 200 and saved.json()["version"] == 3
    _check_value("assertions", client.get(path).json(), 1)
    assert client.post(path + "/rollback", json={"version": 2, "expected_revision": newer["review_revision"]}).status_code == 409
    with factory() as db:
        assert db.query(ReviewRecord).filter_by(target_id=cid, action="rollback").count() == 1
