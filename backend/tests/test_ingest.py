import io
import pathlib

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.core.db import Base
from app.ingest.service import ingest_document
from app.models import ApiSpec, Document, DocumentVersion
from app.parsers.openapi import parse_document

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def test_openapi_advanced_parse():
    db = _session()
    raw = (FIXTURES / "openapi_advanced.yaml").read_text(encoding="utf-8")
    document, _ = parse_document(db, "advanced.yaml", raw)
    specs = {spec.operation_id: spec for spec in document.specs}

    employee = specs["getEmployee"]
    assert set(employee.responses.keys()) == {"200", "404"}
    assert employee.responses["200"]["schema"]["properties"].keys() >= {"id", "name", "dept"}
    assert set(employee.responses["200"]["schema"]["required"]) >= {"id", "name"}
    assert employee.param_styles["query.verbose"]["style"] == "form"
    assert employee.param_styles["query.verbose"]["explode"] is True
    assert "bearerAuth" in employee.security["schemes"]
    assert employee.auth_required is True

    payment = specs["createPayment"]
    assert "application/json" in payment.request_content_types
    assert "multipart/form-data" in payment.request_content_types
    assert "oneOf" in payment.request_body_schema["schema"]

    external = specs["externalRef"]
    assert any("外部 $ref" in issue for issue in external.parse_issues)


def test_ingest_markdown_versions():
    db = _session()
    first, hit1 = ingest_document(db, "prd.md", "# 员工管理\n\n- 支持新增员工\n\n# 部门管理\n")
    assert hit1 is False
    assert first.doc_type == "markdown"
    assert first.version == 1

    again, hit2 = ingest_document(db, "prd.md", "# 员工管理\n\n- 支持新增员工\n\n# 部门管理\n")
    assert hit2 is True
    assert again.id == first.id
    assert db.query(DocumentVersion).filter(DocumentVersion.document_id == first.id).count() == 1

    updated, hit3 = ingest_document(db, "prd.md", "# 员工管理\n\n- 支持新增员工\n- 新增批量导入\n")
    assert hit3 is False
    assert updated.id == first.id
    assert updated.version == 2
    assert db.query(DocumentVersion).filter(DocumentVersion.document_id == first.id).count() == 2


def test_ingest_sql_schema():
    db = _session()
    ddl = (
        "CREATE TABLE employees (\n"
        "  id INT NOT NULL,\n"
        "  name VARCHAR(100) NOT NULL,\n"
        "  dept_id INT,\n"
        "  salary DECIMAL(10,2) DEFAULT 0,\n"
        "  PRIMARY KEY (id)\n"
        ");\n"
    )
    document, _ = ingest_document(db, "schema.sql", ddl)
    assert document.doc_type == "db_schema"
    version = db.query(DocumentVersion).filter(DocumentVersion.document_id == document.id).first()
    table = version.parsed["tables"][0]
    assert table["name"] == "employees"
    columns = {column["name"]: column for column in table["columns"]}
    assert set(columns) == {"id", "name", "dept_id", "salary"}
    assert columns["name"]["type"].upper().startswith("VARCHAR")
    assert columns["name"]["nullable"] is False


def test_ingest_xlsx():
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "员工"
    sheet.append(["id", "name"])
    sheet.append([1, "张三"])
    buffer = io.BytesIO()
    workbook.save(buffer)

    db = _session()
    document, _ = ingest_document(db, "data.xlsx", buffer.getvalue())
    assert document.doc_type == "spreadsheet"
    version = db.query(DocumentVersion).filter(DocumentVersion.document_id == document.id).first()
    assert version.parsed["sheet_count"] == 1
    assert version.parsed["sheets"][0]["rows"][1] == [1, "张三"]


def test_ingest_docx():
    import docx

    document = docx.Document()
    document.add_heading("员工管理", level=1)
    document.add_paragraph("支持员工新增、修改、删除。")
    buffer = io.BytesIO()
    document.save(buffer)

    db = _session()
    stored, _ = ingest_document(db, "prd.docx", buffer.getvalue())
    assert stored.doc_type == "docx"
    version = db.query(DocumentVersion).filter(DocumentVersion.document_id == stored.id).first()
    assert version.parsed["sections"][0]["title"] == "员工管理"
    assert "支持员工新增" in version.parsed["text"]


def test_ingest_pdf():
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(0, 10, "Employee Management PRD")
    data = bytes(pdf.output())

    db = _session()
    stored, _ = ingest_document(db, "prd.pdf", data)
    assert stored.doc_type == "pdf"
    version = db.query(DocumentVersion).filter(DocumentVersion.document_id == stored.id).first()
    assert version.parsed["page_count"] >= 1
    assert "Employee Management" in version.parsed["text"]


def test_detect_image_and_doc_types():
    from app.ingest import detect

    assert detect.detect_doc_type("a.png", "") == "image"
    assert detect.detect_doc_type("a.JPG", "") == "image"
    assert detect.detect_doc_type("a.webp", "") == "image"
    assert detect.detect_doc_type("a.doc", "") == "doc"


def test_ingest_image_uses_vision(monkeypatch):
    import app.core.llm_client as llm

    monkeypatch.setattr(
        llm,
        "call_vision",
        lambda prompt, data, mime="image/png", max_tokens=3000: "# 需求\n\n登录后进入首页。",
    )
    db = _session()
    document, hit = ingest_document(db, "shot.png", b"\x89PNG\r\n\x1a\nfake")
    assert hit is False
    assert document.doc_type == "image"
    assert "登录后进入首页" in document.raw
    version = db.query(DocumentVersion).filter(DocumentVersion.document_id == document.id).first()
    assert version is not None
    assert version.parsed["text"].startswith("# 需求")


def test_parse_markdown_api_operations():
    from app.parsers.markdown_api import parse_operations

    text = """
| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/sys/login` | 登录 |
| GET/POST | `/sys/logout` | 退出 |
| GET | `/sys/randomImage/{key}` | 验证码 |
| POST | `/{module}/add` | 新增（模板） |
"""
    ops = parse_operations(text)
    keys = {(op["method"], op["path"]) for op in ops}
    assert ("post", "/sys/login") in keys
    assert ("get", "/sys/logout") in keys and ("post", "/sys/logout") in keys
    assert ("get", "/sys/randomImage/{key}") in keys
    assert all("{module}" not in op["path"] for op in ops)
    assert len(ops) == 4


def test_ingest_api_markdown_creates_specs():
    db = _session()
    text = "| 方法 | 路径 | 说明 |\n|---|---|---|\n| POST | `/a/login` | 登录 |\n| GET | `/a/list` | 列表 |\n"
    document, hit = ingest_document(db, "api.md", text.encode(), doc_type_hint="api")
    assert hit is False
    assert document.doc_type == "api_markdown"
    assert len(document.specs) == 2
    assert {spec.path for spec in document.specs} == {"/a/login", "/a/list"}


def test_generate_points_respects_prefix_and_limit():
    from app.testpoint.service import generate_and_store

    db = _session()
    rows = "".join(f"| GET | `/a/p{i}` | p{i} |\n" for i in range(5)) + "| POST | `/b/x` | x |\n"
    text = "| 方法 | 路径 | 说明 |\n|---|---|---|\n" + rows
    document, _ = ingest_document(db, "api.md", text.encode(), doc_type_hint="api")
    assert len(document.specs) == 6
    stats = generate_and_store(
        db, document, use_schemathesis=False, use_llm=False, dry_run=True, prefix="/a", limit=2
    )
    assert stats["specs"] == 2


def test_same_document_name_does_not_cross_project():
    from app.models import Project

    db = _session()
    p1 = Project(name="项目A")
    p2 = Project(name="项目B")
    db.add_all([p1, p2])
    db.commit()

    d1, hit1 = ingest_document(db, "同名需求.md", "# 员工管理\n\n支持新增员工。", project_id=p1.id)
    assert hit1 is False and d1.project_id == p1.id and d1.version == 1

    # 另一个项目上传同名同内容：应新建，不能移动/复用项目A的文档
    d2, hit2 = ingest_document(db, "同名需求.md", "# 员工管理\n\n支持新增员工。", project_id=p2.id)
    assert hit2 is False
    assert d2.id != d1.id
    assert d2.project_id == p2.id and d2.version == 1
    assert db.query(DocumentVersion).filter(DocumentVersion.document_id == d1.id).count() == 1

    # 项目A同名不同内容：在原文档上升版本，版本号唯一递增
    d3, hit3 = ingest_document(db, "同名需求.md", "# 员工管理\n\n支持新增员工。\n\n支持批量导入。", project_id=p1.id)
    assert hit3 is False and d3.id == d1.id and d3.version == 2
    versions = [row.version for row in db.query(DocumentVersion).filter(DocumentVersion.document_id == d1.id).all()]
    assert sorted(versions) == [1, 2]
    assert len(versions) == len(set(versions))

    # 同内容再次上传：缓存命中，不新增版本
    d4, hit4 = ingest_document(db, "同名需求.md", "# 员工管理\n\n支持新增员工。\n\n支持批量导入。", project_id=p1.id)
    assert hit4 is True and d4.id == d1.id and d4.version == 2
