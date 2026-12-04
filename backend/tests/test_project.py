from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import DocumentVersion


def _client():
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
    return TestClient(app), session_factory


def test_project_crud_and_isolation():
    client, _ = _client()
    created = client.post("/api/projects", json={"name": "人资 SaaS", "description": "demo", "system_url": "https://demo"})
    assert created.status_code == 200
    project_id = created.json()["id"]

    duplicate = client.post("/api/projects", json={"name": "人资 SaaS"})
    assert duplicate.status_code == 400

    listed = client.get("/api/projects")
    assert listed.status_code == 200
    assert any(item["id"] == project_id for item in listed.json()["items"])

    patched = client.patch(f"/api/projects/{project_id}", json={"name": "人资 SaaS v2", "description": "x", "system_url": ""})
    assert patched.status_code == 200
    assert patched.json()["name"] == "人资 SaaS v2"

    stats = client.get(f"/api/projects/{project_id}/stats")
    assert stats.status_code == 200
    assert stats.json()["documents"] == 0
    app.dependency_overrides.clear()


def test_document_upload_list_delete_and_reparse():
    client, factory = _client()
    project_id = client.post("/api/projects", json={"name": "文档项目"}).json()["id"]

    upload = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", "# 员工管理\n员工入职需审批。", "text/markdown")},
        data={"project_id": str(project_id)},
    )
    assert upload.status_code == 200
    body = upload.json()
    assert body["doc_type"] == "markdown"
    document_id = body["document_id"]

    documents = client.get(f"/api/projects/{project_id}/documents")
    assert documents.status_code == 200
    assert any(item["id"] == document_id for item in documents.json())

    reparse = client.post(f"/api/documents/{document_id}/reparse")
    assert reparse.status_code == 200
    assert reparse.json()["reparsed"] is True
    # docs/plans/16 第 2 步：reparse 不再原地覆盖同版本 parsed，而是新建版本行
    assert reparse.json()["version"] == 2
    session = factory()
    versions = (
        session.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version)
        .all()
    )
    assert [v.version for v in versions] == [1, 2]
    session.close()

    dry = client.delete(f"/api/documents/{document_id}")
    assert dry.status_code == 200
    assert dry.json()["requires_confirm"] is True

    deleted = client.delete(f"/api/documents/{document_id}?confirm=true")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True

    documents = client.get(f"/api/projects/{project_id}/documents").json()
    assert all(item["id"] != document_id for item in documents)
    app.dependency_overrides.clear()


def test_delete_project_archives_and_hides():
    client, _ = _client()
    project_id = client.post("/api/projects", json={"name": "待删除项目"}).json()["id"]

    dry = client.delete(f"/api/projects/{project_id}")
    assert dry.json()["requires_confirm"] is True

    result = client.delete(f"/api/projects/{project_id}?confirm=true")
    assert result.json()["deleted"] is True

    listed = client.get("/api/projects").json()["items"]
    assert all(item["id"] != project_id for item in listed)
    app.dependency_overrides.clear()


def test_cli_backup_and_restore(tmp_path, monkeypatch):
    """备份生成一致性快照；恢复前自动备份当前库。"""
    import sqlite3
    from types import SimpleNamespace

    from app.cli import cmd_backup, cmd_restore
    from app.core.config import settings

    db_file = tmp_path / "storage" / "autotest.db"
    db_file.parent.mkdir(parents=True)
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO t (name) VALUES ('hello')")
    conn.commit()
    conn.close()

    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_file}")
    backup_target = tmp_path / "backup.db"
    cmd_backup(SimpleNamespace(output=str(backup_target)))
    assert backup_target.exists()

    verify = sqlite3.connect(str(backup_target))
    rows = verify.execute("SELECT name FROM t").fetchall()
    verify.close()
    assert rows == [("hello",)]

    # 恢复：当前库被改动后恢复回备份内容，且产生 pre-restore 备份
    conn = sqlite3.connect(str(db_file))
    conn.execute("UPDATE t SET name='changed'")
    conn.commit()
    conn.close()
    cmd_restore(SimpleNamespace(source=str(backup_target)))

    final = sqlite3.connect(str(db_file))
    assert final.execute("SELECT name FROM t").fetchall() == [("hello",)]
    final.close()
    pre_backups = list((db_file.parent / "backups").glob("pre-restore-*.db"))
    assert len(pre_backups) == 1
