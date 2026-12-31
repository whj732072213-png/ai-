"""B2 后端端点：单条复核 / 单条恢复 / 批量恢复 / 冲突确认（D2/D6/D13/D3）。

覆盖：
- 单条复核 stale → 409；approve/reject 状态机（TestCase 用 status，Requirement/TestPoint 用 review_status）
- 单条恢复：系统原因恢复清 stale 三列、不动保护字段；upstream_invalid 需上游追溯（上游失效 → 409）
- 批量恢复：严格子集分类（system 恢复 / manual/protected/unverified 跳过 / not_found）
- 冲突确认：单个确认、全部确认 cleared、重复确认 409
"""
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.api.routes import router  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import Document, Requirement, ReviewRecord, TestCase, TestPoint


def _setup():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    db = session_factory()
    doc = Document(name="d", content_hash="h", raw="", doc_type="prd", fmt="markdown")
    db.add(doc)
    db.flush()
    req = Requirement(document_id=doc.id, title="需求A")
    db.add(req)
    db.flush()
    point = TestPoint(requirement_id=req.id, title="点A", source="rule")
    db.add(point)
    db.flush()
    case = TestCase(test_point_id=point.id, name="用例A")
    db.add(case)
    db.commit()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app), session_factory, req.id, point.id, case.id


def _finish():
    app.dependency_overrides.clear()


def _set_stale(db, obj, reason):
    obj.stale = True
    obj.stale_reason = reason
    obj.stale_at = datetime.utcnow()
    db.commit()


def test_manual_review_stale_returns_409():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    _set_stale(db, db.get(Requirement, req_id), "absent_in_reanalysis")
    db.close()

    response = client.post(f"/api/requirements/{req_id}/manual-review", json={"action": "approve"})
    assert response.status_code == 409
    _finish()


def test_manual_review_requirement_approve_ok():
    """DEF-1 回归（39 号自测报告）：需求单条复核的 before/after 含 datetime，
    ReviewRecord JSON 列序列化不得 500。"""
    client, session_factory, req_id, _, _ = _setup()
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post(
        f"/api/requirements/{req_id}/manual-review",
        json={"action": "approve", "reason": "ok", "reviewer": "alice"},
    )
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"
    db = session_factory()
    rec = db.query(ReviewRecord).filter(
        ReviewRecord.target_type == "requirement", ReviewRecord.action == "approve"
    ).one()
    assert rec.before["created_at"] is not None  # datetime 已安全序列化落库
    assert rec.before["stale_at"] is None
    db.close()
    _finish()


def test_manual_review_point_approve_locks():
    client, session_factory, _, point_id, _ = _setup()
    response = client.post(f"/api/testpoints/{point_id}/manual-review", json={"action": "approve", "reason": "ok", "reviewer": "alice"})
    assert response.status_code == 200
    assert response.json()["review_status"] == "approved"
    assert response.json()["locked"] is True
    db = session_factory()
    assert db.get(TestPoint, point_id).review_status == "approved"
    assert db.query(ReviewRecord).filter(ReviewRecord.target_type == "test_point", ReviewRecord.action == "approve").count() == 1
    db.close()
    _finish()


def test_manual_review_case_reject():
    client, session_factory, _, _, case_id = _setup()
    response = client.post(f"/api/testcases/{case_id}/manual-review", json={"action": "reject"})
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    _finish()


def test_single_restore_system_reason_clears_stale():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    req = db.get(Requirement, req_id)
    req.locked = True  # 保护字段：恢复不得清除
    _set_stale(db, req, "absent_in_reanalysis")
    db.close()

    response = client.post(f"/api/requirements/{req_id}/restore", json={"confirm": True, "reason": "人工核实后恢复"})
    assert response.status_code == 200
    assert response.json()["restored"] is True
    db = session_factory()
    fresh = db.get(Requirement, req_id)
    assert fresh.stale is False
    assert fresh.stale_reason is None
    assert fresh.stale_at is None
    assert fresh.locked is True, "恢复不清 locked（B5.2）"
    db.close()
    _finish()


def test_single_restore_requires_confirm_and_reason():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    _set_stale(db, db.get(Requirement, req_id), "absent_in_reanalysis")
    db.close()

    assert client.post(f"/api/requirements/{req_id}/restore", json={"confirm": False}).status_code == 400
    assert client.post(f"/api/requirements/{req_id}/restore", json={"confirm": True, "reason": ""}).status_code == 400
    _finish()


def test_single_restore_upstream_invalid_blocked_by_manual_upstream():
    client, session_factory, _, point_id, case_id = _setup()
    db = session_factory()
    _set_stale(db, db.get(TestPoint, point_id), "requirement_merged")  # 上游点人为失效
    _set_stale(db, db.get(TestCase, case_id), "upstream_invalid")      # 用例下游失效
    db.close()

    response = client.post(f"/api/testcases/{case_id}/restore", json={"confirm": True, "reason": "尝试恢复"})
    assert response.status_code == 409
    _finish()


def test_bulk_restore_classifies():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    doc = db.get(Requirement, req_id).document_id
    r1 = Requirement(document_id=doc, title="系统失效")
    r2 = Requirement(document_id=doc, title="人为合并失效")
    r3 = Requirement(document_id=doc, title="受保护无原因")
    db.add_all([r1, r2, r3])
    db.flush()
    r1.stale, r1.stale_reason = True, "absent_in_reanalysis"
    r2.stale, r2.stale_reason = True, "requirement_merged"
    r3.stale, r3.stale_reason = True, None
    r3.locked = True
    db.commit()
    ids = [r1.id, r2.id, r3.id, 99999]
    db.close()

    response = client.post(
        "/api/requirements/bulk-restore",
        json={"ids": ids, "confirm": True, "reason": "批量恢复", "dry_run": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["restored"] == 1
    assert body["skipped_manual"] == 1
    assert body["skipped_protected"] == 1
    assert body["not_found"] == 1

    real = client.post(
        "/api/requirements/bulk-restore",
        json={"ids": ids, "confirm": True, "reason": "批量恢复", "dry_run": False},
    )
    assert real.status_code == 200
    assert real.json()["restored"] == 1
    db = session_factory()
    assert db.get(Requirement, r1.id).stale is False
    assert db.get(Requirement, r2.id).stale is True  # 人为失效不批量恢复
    db.close()
    _finish()


def test_conflict_ack_single_and_cleared():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    req = db.get(Requirement, req_id)
    req.meta = {"conflicts": [{"id": "cf_a", "source_type": "absent_in_reanalysis", "source_id": 1, "acked": False, "reason": "r", "at": "x"}]}
    db.commit()
    db.close()

    response = client.post(f"/api/requirements/{req_id}/conflict-ack", json={"conflict_id": "cf_a", "confirm": True, "reason": "接受"})
    assert response.status_code == 200
    body = response.json()
    assert body["acked"] is True and body["cleared"] is True
    db = session_factory()
    conflicts = (db.get(Requirement, req_id).meta or {}).get("conflicts")
    assert conflicts[0]["acked"] is True
    db.close()
    _finish()


def test_conflict_ack_multiple_not_cleared_and_idempotent_409():
    client, session_factory, req_id, _, _ = _setup()
    db = session_factory()
    req = db.get(Requirement, req_id)
    req.meta = {"conflicts": [
        {"id": "cf_a", "source_type": "absent_in_reanalysis", "source_id": 1, "acked": False, "reason": "r", "at": "x"},
        {"id": "cf_b", "source_type": "requirement_merged", "source_id": 2, "acked": False, "reason": "r", "at": "x"},
    ]}
    db.commit()
    db.close()

    first = client.post(f"/api/requirements/{req_id}/conflict-ack", json={"conflict_id": "cf_a", "confirm": True})
    assert first.status_code == 200
    assert first.json()["cleared"] is False, "仍有一个未确认冲突"

    second = client.post(f"/api/requirements/{req_id}/conflict-ack", json={"conflict_id": "cf_a", "confirm": True})
    assert second.status_code == 409, "已确认冲突重复确认 → 409"
    _finish()
