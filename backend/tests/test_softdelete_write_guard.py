"""软删除资产不可变：删除后的测试点/用例不能被 PATCH、批量审核、回滚修改。"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import Document, Project, TestCase, TestCaseVersion, TestPoint


@pytest.fixture()
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app), session_factory
    finally:
        app.dependency_overrides.clear()


def _make_chain(session_factory):
    """建项目+测试点+用例，返回 (point_id, case_id)。"""
    with session_factory() as db:
        project = Project(name="软删写保护项目")
        db.add(project)
        db.flush()
        document = Document(
            project_id=project.id,
            name="prd.md",
            doc_type="markdown",
            content_hash="softdelete-guard",
            raw="",
        )
        db.add(document)
        db.flush()
        point = TestPoint(
            project_id=project.id,
            title="原始测试点",
            source="requirement",
            review_status="draft",
        )
        db.add(point)
        db.flush()
        case = TestCase(
            project_id=project.id,
            test_point_id=point.id,
            name="原始用例",
            case_type="functional",
            status="draft",
        )
        db.add(case)
        db.flush()
        db.commit()
        return point.id, case.id


def _soft_delete_point(client, point_id):
    response = client.delete(f"/api/testpoints/{point_id}", params={"confirm": True})
    assert response.status_code == 200, response.text


def _soft_delete_case(client, case_id):
    response = client.delete(f"/api/testcases/{case_id}", params={"confirm": True})
    assert response.status_code == 200, response.text


def test_patch_deleted_testpoint_rejected(env):
    client, session_factory = env
    point_id, _ = _make_chain(session_factory)
    _soft_delete_point(client, point_id)

    response = client.patch(f"/api/testpoints/{point_id}", json={"title": "被篡改"})
    assert response.status_code == 404

    with session_factory() as db:
        point = db.get(TestPoint, point_id)
        assert point.title == "原始测试点"
        assert point.manual_edited is not True


def test_patch_deleted_testcase_rejected(env):
    client, session_factory = env
    _, case_id = _make_chain(session_factory)
    _soft_delete_case(client, case_id)

    response = client.patch(f"/api/testcases/{case_id}", json={"name": "被篡改"})
    assert response.status_code == 404

    with session_factory() as db:
        case = db.get(TestCase, case_id)
        assert case.name == "原始用例"
        assert case.version in (None, 1)
        assert db.query(TestCaseVersion).filter(TestCaseVersion.case_id == case_id).count() == 0


def test_bulk_review_deleted_testpoint_ignored(env):
    client, session_factory = env
    point_id, _ = _make_chain(session_factory)
    _soft_delete_point(client, point_id)

    response = client.post(
        "/api/testpoints/bulk-review",
        json={"ids": [point_id], "action": "approve", "dry_run": False},
    )
    assert response.status_code == 200
    assert response.json()["affected"] == 0

    with session_factory() as db:
        point = db.get(TestPoint, point_id)
        assert point.review_status == "draft"
        assert point.locked is not True


def test_bulk_review_deleted_testcase_ignored(env):
    client, session_factory = env
    _, case_id = _make_chain(session_factory)
    _soft_delete_case(client, case_id)

    response = client.post(
        "/api/testcases/bulk-review",
        json={"ids": [case_id], "action": "approve", "dry_run": False},
    )
    assert response.status_code == 200
    assert response.json()["affected"] == 0

    with session_factory() as db:
        case = db.get(TestCase, case_id)
        assert case.status == "draft"
        assert case.locked is not True


def test_bulk_review_non_dry_run_counts_snapshot(env):
    """非预演 bulk-review 的 needs_review 计数应反映变更前状态。"""
    client, session_factory = env
    point_id, _ = _make_chain(session_factory)
    with session_factory() as db:
        point = db.get(TestPoint, point_id)
        point.review_status = "needs_review"
        db.commit()

    response = client.post(
        "/api/testpoints/bulk-review",
        json={"ids": [point_id], "action": "approve", "dry_run": False},
    )
    assert response.status_code == 200
    assert response.json()["needs_review"] == 1
    assert response.json()["affected"] == 1


def test_rollback_deleted_testcase_rejected(env):
    client, session_factory = env
    _, case_id = _make_chain(session_factory)
    with session_factory() as db:
        case = db.get(TestCase, case_id)
        case.version = 1
        db.add(
            TestCaseVersion(
                case_id=case_id,
                version=1,
                snapshot={"name": "历史版本名", "request": None, "assertions": None, "level": "P1"},
                change_source="manual",
                reason="seed",
            )
        )
        db.commit()
    _soft_delete_case(client, case_id)

    response = client.post(f"/api/testcases/{case_id}/rollback", json={"version": 1})
    assert response.status_code == 404

    with session_factory() as db:
        case = db.get(TestCase, case_id)
        assert case.name == "原始用例"
        assert case.version == 1
