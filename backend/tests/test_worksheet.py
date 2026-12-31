"""登记 103 · 人工核验只记录本单事实，不生成自动执行记录。"""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.db import Base, _alembic_config, get_db
from app.main import app
from app.models import E2ERun, Execution, Project, ReviewRecord

ROOT = "/api/reports/worksheets"
DRAFT = {
    "project_id": 1, "title": "调整甲生效月", "build": "2026.12-1", "environment": "隔离一",
    "owner": "测试甲", "preparation": "准备甲、乙两个险种", "cleanup": "恢复并核对两项原值",
    "items": [
        {"label": "保存甲", "expected": "次月生效"},
        {"label": "核对乙", "expected": "原值保持不变"},
        {"label": "最终计费", "expected": "按新月份计费"},
    ],
}
EVENT = {
    "project_id": 1, "build": DRAFT["build"], "environment": DRAFT["environment"],
    "item_id": 1, "actual": "已独立回查", "evidence": "回查-图_1", "reviewer": "执行乙",
    "status": "passed", "revision": 1,
}


@pytest.fixture()
def api(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'sheet.db'}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

    def dependency():
        with sessions() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, dependency)
    with sessions() as db:
        db.add_all([Project(id=1, name="合同"), Project(id=2, name="订单"),
                    Project(id=3, name="过往", status="archived")])
        db.commit()
    client = TestClient(app)
    try:
        yield client, sessions
    finally:
        client.close()
        engine.dispose()


def create(client, **changes):
    response = client.post(ROOT, json={**DRAFT, **changes})
    assert response.status_code == 200, response.text
    return response.json()


def add(client, sheet, **changes):
    response = client.post(f"{ROOT}/{sheet['id']}/events", json={**EVENT, "revision": sheet["revision"], **changes})
    assert response.status_code == 200, response.text
    return response.json()


def test_contract_scope_counts_and_history(api):
    client, sessions = api
    sheet = create(client)
    assert [item["id"] for item in sheet["items"]] == [1, 2, 3]
    assert sheet["revision"] == 1
    assert sheet["events"] == [] and sheet["cleanup_status"] == "pending"
    assert sheet["summary"] == {"total": 3, "passed": 0, "failed": 0, "missing": 3, "review": 0}
    sheet = add(client, sheet)
    sheet = add(client, sheet, item_id=2)
    sheet = add(client, sheet, item_id=3, status="blocked", actual="尚无账本权限")
    assert sheet["summary"] == {"total": 3, "passed": 2, "failed": 0, "missing": 1, "review": 0}
    assert sheet["items"][2]["status"] == "missing"
    sheet = add(client, sheet, item_id=3, status="failed", actual="计费月份错误")
    assert sheet["summary"]["failed"] == 1
    sheet = add(client, sheet, item_id=3)
    sheet = add(client, sheet, item_id=3)
    assert sheet["items"][2]["status"] == "review" and sheet["summary"]["passed"] == 2
    assert sheet["events"][3]["actual"] == "计费月份错误"
    sheet = add(client, sheet, item_id=None, status="failed", actual="乙存在残留")
    assert sheet["cleanup_status"] == "failed"
    sheet = add(client, sheet, item_id=None, status="done", actual="回查无残留")
    assert sheet["cleanup_status"] == "done" and sheet["events"][-2]["actual"] == "乙存在残留"
    assert sheet["revision"] == 9 and sheet["release_authorized"] is False
    assert sheet["summary"] == {"total": 3, "passed": 2, "failed": 0, "missing": 0, "review": 1}
    assert client.get(f"{ROOT}/1?project_id=1").json() == sheet
    assert all(set(e) == {"status", "item_id", "actual", "evidence", "reviewer", "created_at"}
               for e in sheet["events"])
    with sessions() as db:
        assert db.query(Execution).count() == db.query(E2ERun).count() == 0
        records = db.query(ReviewRecord).filter_by(target_type="review_worksheet").order_by(ReviewRecord.id).all()
        assert len(records) == 9 and records[0].reviewer == DRAFT["owner"]
        assert records[-1].reviewer == EVENT["reviewer"] and records[-1].after["revision"] == 9
    # 复用设计不会把旧单的结论带到下一版。
    new = create(client, build="2026.12-2")
    assert new["summary"]["missing"] == 3 and new["events"] == [] and new["cleanup_status"] == "pending"


def test_query_scope_soft_delete_and_project_archive(api):
    client, sessions = api
    first = create(client)
    second = create(client, title="第二份")
    create(client, project_id=2)
    assert client.get(f"{ROOT}?project_id=-1").json()["total"] == 0
    assert client.get(f"{ROOT}?project_id=0").json()["total"] == 3
    page = client.get(f"{ROOT}?project_id=1&size=1&page=2").json()
    assert page["total"] == 2 and page["size"] == 1 and page["page"] == 2
    assert page["items"] == [{k: v for k, v in first.items() if k not in
                              {"items", "events", "cleanup", "preparation", "release_authorized"}}]
    assert client.get("/api/projects/1/stats").json()["worksheets"] == 2
    path = f"{ROOT}/{first['id']}"
    assert client.get(f"{path}?project_id=2").status_code == 404
    assert client.delete(f"{path}?project_id=2&revision=1").status_code == 404
    assert client.delete(f"{path}?project_id=1&revision=10").status_code == 409
    assert client.delete(f"{path}?project_id=1&revision=1").json() == {"deleted": True, "id": first["id"]}
    assert client.get(f"{path}?project_id=1").status_code == 404
    assert client.post(f"{path}/events", json=EVENT).status_code == 404
    assert client.get("/api/projects/1").json()["worksheets"] == 1
    assert client.delete("/api/projects/1").json()["affected"]["worksheets"] == 1
    assert client.get(f"{ROOT}/{second['id']}?project_id=1").status_code == 200
    assert client.delete("/api/projects/1?confirm=true").json()["affected"]["worksheets"] == 1
    assert client.get(ROOT).json()["total"] == 1
    assert client.patch("/api/projects/1", json={"name": "合同", "status": "active"}).status_code == 200
    assert client.get(f"{ROOT}?project_id=1").json()["total"] == 0
    with sessions() as db:
        assert db.execute(text("SELECT count(*) FROM review_worksheet WHERE deleted_at IS NOT NULL")).scalar() == 2
        assert db.query(ReviewRecord).filter_by(target_type="review_worksheet", action="delete").count() == 1


@pytest.mark.parametrize("change", [
    {"project_id": 0}, {"project_id": -1}, {"project_id": True}, {"project_id": 3}, {"project_id": 999},
    {"owner": "  "}, {"title": "x" * 161}, {"cleanup": ""}, {"items": []}, {"events": [EVENT]},
    {"items": [{"label": " Ａ ", "expected": "x"}, {"label": "a", "expected": "y"}]},
    {"items": [{"label": str(i), "expected": "x"} for i in range(51)]},
    {"items": [{"label": "甲", "expected": "   "}]},
])
def test_scope_cannot_start_with_invalid_inputs(api, change):
    client, _ = api
    assert client.post(ROOT, json={**DRAFT, **change}).status_code in (400, 422)
    assert client.get(ROOT).json()["total"] == 0


@pytest.mark.parametrize("change, code", [
    ({"project_id": 2}, 404), ({"build": "旧版"}, 409), ({"environment": "生产"}, 409),
    ({"revision": 10}, 409), ({"revision": True}, 422), ({"item_id": 4}, 400),
    ({"item_id": 0}, 422), ({"item_id": True}, 422), ({"item_id": None}, 422),
    ({"item_id": None, "status": "blocked"}, 422), ({"status": "done"}, 422),
    ({"status": "not_needed"}, 422), ({"status": "review"}, 422), ({"evidence": ""}, 422),
    ({"evidence": "x" * 81}, 422), ({"actual": ""}, 422), ({"reviewer": " "}, 422),
    ({"item_id": 1, "items": []}, 422),
])
def test_append_guards(api, change, code):
    client, _ = api
    sheet = create(client)
    assert client.post(f"{ROOT}/1/events", json={**EVENT, **change}).status_code == code
    assert client.get(f"{ROOT}/1?project_id=1").json() == sheet


@pytest.mark.parametrize("change", [
    {"actual": "token=do-not-echo"}, {"actual": "密码：do-not-echo"}, {"actual": "Bearer do-not-echo"},
    {"actual": "Authorization: do-not-echo"}, {"evidence": "https://do-not-echo.local/"},
    {"reviewer": "do-not-echo@example.org"}, {"actual": "订单号: do-not-echo"},
    {"api_key": "do-not-echo"}, {"status": "do-not-echo"},
])
def test_rejected_sensitive_fields_are_not_echoed_or_recorded(api, change):
    client, sessions = api
    create(client)
    response = client.post(f"{ROOT}/1/events", json={**EVENT, **change})
    assert response.status_code == 422 and "do-not-echo" not in response.text
    with sessions() as db:
        assert db.query(ReviewRecord).count() == 1
        assert db.execute(text("SELECT events FROM review_worksheet")).scalar() == "[]"


def test_frozen_input_also_rejects_secrets(api):
    client, _ = api
    body = dict(DRAFT, items=[{"label": "甲", "expected": "api_key: do-not-echo"}])
    response = client.post(ROOT, json=body)
    assert response.status_code == 422 and "do-not-echo" not in response.text


def test_concurrent_append_preserves_first_writer(api):
    client, _ = api
    create(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda n: client.post(f"{ROOT}/1/events", json={**EVENT, "item_id": n}), [1, 2]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    body = client.get(f"{ROOT}/1?project_id=1").json()
    assert body["revision"] == 2 and len(body["events"]) == 1 and body["summary"]["passed"] == 1


def test_worksheet_migration_preserves_activity_on_reupgrade(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migration.db'}"
    monkeypatch.setattr(settings, "database_url", url)
    config = _alembic_config()
    engine = create_engine(url)
    command.upgrade(config, "0042")
    original = set(inspect(engine).get_table_names())
    command.upgrade(config, "0043")
    command.downgrade(config, "0042")
    assert set(inspect(engine).get_table_names()) == original
    command.upgrade(config, "0043")
    from app.reports import worksheet
    with sessionmaker(engine, expire_on_commit=False)() as db:
        db.add(Project(id=12345, name="迁移对照"))
        db.commit()
        sheet = worksheet.create_worksheet(worksheet.WorksheetIn(**dict(DRAFT, project_id=12345)), db)
        worksheet.append_event(sheet["id"], worksheet.EventIn(**dict(EVENT, project_id=12345)), db)
    command.downgrade(config, "0042")
    assert "review_worksheet" not in inspect(engine).get_table_names()
    command.upgrade(config, "0043")
    with engine.connect() as db:
        revision, history = db.execute(text("SELECT revision, events FROM review_worksheet")).one()
        assert revision == 2 and json.loads(history)[0]["actual"] == EVENT["actual"]
        assert db.execute(text("PRAGMA foreign_key_check")).all() == []
    engine.dispose()


@pytest.mark.parametrize("status,expected", [("done", "pending"), ("not_needed", "pending"), ("failed", "failed")])
def test_later_observation_requires_fresh_cleanup(api, status, expected):
    client, _ = api
    sheet = create(client)
    sheet = add(client, sheet, item_id=None, status=status)
    assert sheet["cleanup_status"] == status
    sheet = add(client, sheet, status="blocked")
    assert sheet["cleanup_status"] == expected
    assert sheet["summary"]["missing"] == 3
    sheet = add(client, sheet)
    assert sheet["summary"]["passed"] == 1
    sheet = add(client, sheet, status="failed")
    sheet = add(client, sheet, status="blocked")
    assert sheet["summary"]["failed"] == 1
    assert client.get(ROOT).json()["items"][0]["cleanup_status"] == expected
    assert add(client, sheet, item_id=None, status="done")["cleanup_status"] == "done"


def test_stale_reader_cannot_rewrite_history_by_claiming_newer_revision(api):
    from fastapi import HTTPException
    from app.models import ReviewWorksheet
    from app.reports import worksheet

    client, sessions = api
    sheet = create(client)
    with sessions() as reader:
        snapshot = reader.get(ReviewWorksheet, sheet["id"])
        current = add(client, sheet)
        assert snapshot.revision == 1 < current["revision"]
        # 模拟旧快照被另一个客户端推进后，客户端用新版本号提交。
        payload = worksheet.EventIn(**dict(EVENT, revision=2, item_id=2))
        with pytest.raises(HTTPException) as error:
            worksheet.append_event(sheet["id"], payload, reader)
        assert error.value.status_code == 409
    assert client.get(f"{ROOT}/1?project_id=1").json() == current


@pytest.mark.parametrize("action", ["create", "append", "delete"])
def test_failed_audit_rolls_back_entire_write(api, monkeypatch, action):
    from app.reports import worksheet

    client, sessions = api
    if action != "create":
        sheet = create(client)

    def fail(*args, **kwargs):
        raise RuntimeError("审计失败")

    monkeypatch.setattr(worksheet, "audit_record", fail)
    with pytest.raises(RuntimeError, match="审计失败"):
        if action == "create":
            create(client)
        elif action == "append":
            add(client, sheet)
        else:
            client.delete(f"{ROOT}/1?project_id=1&revision=1")
    if action != "create":
        assert client.get(f"{ROOT}/1?project_id=1").json() == sheet
    else:
        assert client.get(ROOT).json()["total"] == 0
    with sessions() as db:
        assert db.query(ReviewRecord).count() == (0 if action == "create" else 1)
