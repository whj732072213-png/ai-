import pathlib

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.service import generate_cases_and_store
from app.core.db import Base, get_db
from app.main import app
from app.models import TestCase, TestCaseVersion
from app.parsers.openapi import parse_document
from app.testpoint.service import generate_and_store

RAW = pathlib.Path(__file__).parent.joinpath("fixtures/sample_openapi.yaml").read_text(encoding="utf-8")


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    document, _ = parse_document(db, "sample", RAW)
    generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    generate_cases_and_store(db, document, use_llm=False)
    case = db.query(TestCase).first()
    original_name = case.name
    case_id = case.id
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, case_id, original_name


def test_versions_diff_and_rollback():
    client, session_factory, case_id, original_name = _setup()

    assert client.patch(f"/api/testcases/{case_id}", json={"name": "EDIT-A", "level": "P0"}).status_code == 200
    assert client.patch(f"/api/testcases/{case_id}", json={"name": "EDIT-B"}).status_code == 200

    versions = client.get(f"/api/testcases/{case_id}/versions")
    assert versions.status_code == 200
    numbers = [item["version"] for item in versions.json()]
    assert numbers == [1, 2, 3]

    diff = client.get(f"/api/testcases/{case_id}/versions/diff?from_version=1&to_version=3")
    assert diff.status_code == 200
    assert diff.json()["changes"]["name"] == {"from": original_name, "to": "EDIT-B"}

    rollback = client.post(f"/api/testcases/{case_id}/rollback", json={"version": 1, "reviewer": "dave"})
    assert rollback.status_code == 200
    assert rollback.json()["version"] == 4

    db = session_factory()
    case = db.get(TestCase, case_id)
    assert case.name == original_name
    assert case.manual_edited is True
    assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id).count() == 4
    db.close()

    records = client.get(f"/api/review-records?target_type=test_case&target_id={case_id}")
    assert any(item["action"] == "rollback" for item in records.json())
    app.dependency_overrides.clear()


def test_functional_case_rollback_restores_content():
    """V1.0.0 真实文档验收发现（§5.2 回滚）：功能用例回滚必须恢复步骤/前置/预期等业务内容。"""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    from app.models import TestPoint

    point = TestPoint(project_id=1, title="功能点", source="requirement", fingerprint="fp-rollback-fn")
    db.add(point)
    db.flush()
    case = TestCase(
        project_id=1,
        test_point_id=point.id,
        name="功能用例回滚",
        case_type="functional",
        preconditions=["前置A"],
        steps=["步骤一", "步骤二"],
        test_data={"k": "v"},
        expected_result="原始预期结果",
        module_name="模块X",
        status="approved",
        version=1,
    )
    db.add(case)
    db.flush()
    db.add(
        TestCaseVersion(
            case_id=case.id,
            version=1,
            snapshot={
                "name": case.name,
                "request": case.request,
                "assertions": case.assertions,
                "level": case.level,
                "status": case.status,
                "review_reason": case.review_reason,
                "case_type": case.case_type,
                "preconditions": case.preconditions,
                "steps": case.steps,
                "test_data": case.test_data,
                "expected_result": case.expected_result,
                "module_name": case.module_name,
                "version": 1,
            },
            change_source="ai",
        )
    )
    case_id = case.id
    db.commit()
    db.close()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        edited = client.patch(
            f"/api/testcases/{case_id}",
            json={"expected_result": "改过的预期", "steps": ["新步骤"], "reviewer": "dave"},
        )
        assert edited.status_code == 200

        rollback = client.post(f"/api/testcases/{case_id}/rollback", json={"version": 1, "reviewer": "dave"})
        assert rollback.status_code == 200
        body = client.get(f"/api/testcases/{case_id}").json()
        assert body["expected_result"] == "原始预期结果", "回滚必须恢复功能用例预期结果"
        assert body["steps"] == ["步骤一", "步骤二"], "回滚必须恢复功能用例步骤"
        assert body["preconditions"] == ["前置A"], "回滚必须恢复前置条件"
        assert body["module_name"] == "模块X", "回滚必须恢复模块名"
        assert body["status"] == "approved", "回滚必须恢复审核状态"
        assert body["version"] == 3
    finally:
        app.dependency_overrides.clear()
