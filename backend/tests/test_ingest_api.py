from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base, get_db
from app.main import app
from app.models import Project


def _client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    # 上传用例显式传 project_id=1；给该前置条件真实实体，保留全部响应断言。
    with session_factory() as session:
        session.add(Project(id=1, name="上传测试项目"))
        session.commit()

    def override():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override
    return TestClient(app)


def test_raw_ingest_and_versions_api():
    client = _client()
    first = client.post("/api/documents/raw", json={"name": "prd.md", "raw": "# 员工管理\n- 新增员工\n"})
    assert first.status_code == 200
    body = first.json()
    assert body["doc_type"] == "markdown"
    assert body["version"] == 1
    document_id = body["document_id"]

    same = client.post("/api/documents/raw", json={"name": "prd.md", "raw": "# 员工管理\n- 新增员工\n"})
    assert same.status_code == 200
    assert same.json()["cache_hit"] is True

    changed = client.post("/api/documents/raw", json={"name": "prd.md", "raw": "# 员工管理\n- 新增员工\n- 导入\n"})
    assert changed.status_code == 200
    assert changed.json()["version"] == 2

    versions = client.get(f"/api/documents/{document_id}/versions")
    assert versions.status_code == 200
    assert [item["version"] for item in versions.json()] == [1, 2]

    detail = client.get(f"/api/documents/{document_id}/versions/2")
    assert detail.status_code == 200
    assert "导入" in detail.json()["raw"]

    listed = client.get("/api/documents")
    assert listed.status_code == 200
    assert listed.json()[0]["doc_type"] == "markdown"
    app.dependency_overrides.clear()


def test_upload_multipart_sql():
    client = _client()
    ddl = "CREATE TABLE departments (\n  id INT NOT NULL,\n  title VARCHAR(50)\n);\n"
    response = client.post(
        "/api/documents/upload",
        files={"file": ("schema.sql", ddl, "text/plain")},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["doc_type"] == "db_schema"
    assert body["diagnosis"]["table_count"] == 1
    app.dependency_overrides.clear()


def test_upload_rejects_unsupported_extension():
    client = _client()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("evil.exe", b"MZ\x90\x00", "application/octet-stream")},
        data={"project_id": "1"},
    )
    assert response.status_code == 400
    assert "不支持的文件格式" in response.json()["detail"]


def test_upload_empty_file_400():
    client = _client()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
        data={"project_id": "1"},
    )
    assert response.status_code == 400
    assert "为空" in response.json()["detail"]
    # 纯空白内容同样拒绝（strip 后为空）
    whitespace = client.post(
        "/api/documents/upload",
        files={"file": ("blank.txt", b"  \n\t ", "text/plain")},
        data={"project_id": "1"},
    )
    assert whitespace.status_code == 400


def test_upload_corrupt_docx_400():
    client = _client()
    # 15 字节伪造 docx（非 zip），python-docx 解析失败应转 400 而非 500
    response = client.post(
        "/api/documents/upload",
        files={"file": ("corrupt.docx", b"this is not a zip", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        data={"project_id": "1"},
    )
    assert response.status_code == 400
    assert "docx" in response.json()["detail"]


def test_raw_empty_document_400():
    client = _client()
    response = client.post("/api/documents/raw", json={"name": "empty.md", "raw": ""})
    assert response.status_code == 400
    assert "为空" in response.json()["detail"]


def test_upload_accepts_supported_extension():
    client = _client()
    response = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", "# 标题\n内容", "text/markdown")},
        data={"project_id": "1"},
    )
    assert response.status_code == 200
    assert response.json()["doc_type"] == "markdown"


def test_reupload_after_delete_creates_new_document():
    client = _client()
    project = client.post("/api/projects", json={"name": "重传项目"}).json()
    pid = project["id"]
    first = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", "# 员工入职管理\n内容", "text/markdown")},
        data={"project_id": str(pid)},
    )
    first_id = first.json()["document_id"]

    removed = client.delete(f"/api/documents/{first_id}", params={"confirm": "true"})
    assert removed.json()["deleted"] is True

    second = client.post(
        "/api/documents/upload",
        files={"file": ("prd.md", "# 员工入职管理\n内容", "text/markdown")},
        data={"project_id": str(pid)},
    )
    assert second.json()["cache_hit"] is False
    assert second.json()["document_id"] != first_id

    documents = client.get(f"/api/projects/{pid}/documents").json()
    assert len(documents) == 1
    assert documents[0]["id"] == second.json()["document_id"]
