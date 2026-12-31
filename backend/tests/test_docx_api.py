import io

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.service import generate_cases_and_store
from app.core.db import Base
from app.ingest.service import ingest_document
from app.models import ApiSpec, Project, TestCase, TestPoint
from app.parsers.docx_api import parse_docx_interface
from app.testpoint.service import generate_and_store


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _docx_bytes(build):
    import docx

    document = docx.Document()
    build(document)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _add_table(document, headers, rows):
    table = document.add_table(rows=1, cols=len(headers))
    for index, header in enumerate(headers):
        table.rows[0].cells[index].text = header
    for row in rows:
        cells = table.add_row().cells
        for index, value in enumerate(row):
            cells[index].text = str(value)


def _interface_doc():
    def build(document):
        document.add_heading("员工接口文档", level=1)
        document.add_heading("3.1 查询员工", level=3)
        document.add_paragraph(
            "请求方式：GET　　请求路径：/v1/employees/{employeeNo}　　鉴权：是　　幂等：是　　限流：50 QPS"
        )
        _add_table(
            document,
            ["字段", "类型", "必填", "说明"],
            [
                ["employeeNo", "String", "是", "员工编号"],
                ["withHistory", "Boolean", "否", "是否返回异动历史，默认 false"],
                ["asOfDate", "String", "否", "查询日期 yyyy-MM-dd"],
                ["status", "String", "否", "员工状态，取值：ACTIVE、PROBATION"],
            ],
        )
        document.add_heading("3.2 微信回调", level=3)
        document.add_paragraph(
            "请求方式：POST　　请求路径：/v1/notify/wechat　　鉴权：否（渠道签名鉴权）　　幂等：是　　限流：不限流"
        )
        _add_table(
            document,
            ["字段", "类型", "必填", "说明"],
            [
                ["body", "Object", "是", "微信通知报文"],
                ["Wechatpay-Serial", "Header", "是", "平台证书序列号"],
            ],
        )

    return _docx_bytes(build)


def test_docx_interface_auto_detected_and_parsed():
    db = _session()
    project = Project(name="接口项目")
    db.add(project)
    db.commit()

    document, hit = ingest_document(db, "api.docx", _interface_doc(), project_id=project.id)
    assert hit is False
    assert document.doc_type == "api_markdown"
    specs = db.query(ApiSpec).filter(ApiSpec.document_id == document.id).order_by(ApiSpec.id).all()
    assert len(specs) == 2

    query_spec = specs[0]
    assert (query_spec.method, query_spec.path) == ("get", "/v1/employees/{employeeNo}")
    assert query_spec.auth_required is True
    assert set(query_spec.params_schema) == {"path.employeeNo", "query.withHistory", "query.asOfDate", "query.status"}
    assert query_spec.params_schema["path.employeeNo"]["required"] is True
    assert query_spec.params_schema["query.asOfDate"]["schema"]["format"] == "date"
    assert query_spec.params_schema["query.status"]["schema"]["enum"] == ["ACTIVE", "PROBATION"]

    callback = specs[1]
    assert callback.auth_required is False
    assert callback.security["mode"] == "channel_signature"
    assert callback.request_body_schema["schema"]["properties"]["body"]["type"] == "object"
    assert callback.params_schema["header.Wechatpay-Serial"]["required"] is True


def test_docx_interface_generates_non_empty_points_and_cases():
    db = _session()
    project = Project(name="接口项目")
    db.add(project)
    db.commit()
    document, _ = ingest_document(db, "api.docx", _interface_doc(), project_id=project.id)
    specs = db.query(ApiSpec).filter(ApiSpec.document_id == document.id).all()

    stats = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    assert stats["total"] > 0
    points = db.query(TestPoint).filter(TestPoint.api_spec_id.in_([spec.id for spec in specs])).all()
    assert points
    assert all((point.expected_behavior or "").strip() for point in points)
    assert all(((point.extra or {}).get("assertions") or []) for point in points)

    case_stats = generate_cases_and_store(db, document, use_llm=False)
    assert case_stats["to_insert"] > 0
    # DEF-023（2026-12-10 语义变化）：含路径参数占位值的用例标 needs_review，
    # 提示人工填写真实样本（员工编号无样本，原默认值会稳定 404 假失败）
    assert case_stats["needs_review"] == 1
    cases = db.query(TestCase).filter(TestCase.project_id == project.id, TestCase.case_type == "api").all()
    assert cases
    assert all(case.request for case in cases)
    assert all(case.assertions for case in cases)
    placeholder_cases = [case for case in cases if case.status == "needs_review"]
    assert len(placeholder_cases) == 1
    assert placeholder_cases[0].review_reason == "path_param_placeholder"
    assert placeholder_cases[0].request.get("path_params")
    positive = next(case for case in cases if case.name.endswith("正向主流程调用"))
    assert positive.request["path"] == "/v1/employees/E001" or "{employeeNo}" not in positive.request["path"]
    assert positive.request["query"]["asOfDate"] == "2026-01-15"
    assert positive.assertions[0]["expect"] == [200]


def test_docx_prd_not_misclassified_as_interface():
    def build(document):
        document.add_heading("员工管理需求", level=1)
        document.add_paragraph("系统支持员工新增、修改、删除，并记录操作日志。")

    db = _session()
    document, _ = ingest_document(db, "prd.docx", _docx_bytes(build))
    assert document.doc_type == "docx"


def test_docx_explicit_api_hint_rejects_non_interface_docx():
    def build(document):
        document.add_heading("普通需求", level=1)
        document.add_paragraph("没有接口定义。")

    db = _session()
    with pytest.raises(ValueError, match="未识别到接口定义"):
        ingest_document(db, "prd.docx", _docx_bytes(build), doc_type_hint="api")


def _interface_doc_with_error_codes():
    def build(document):
        document.add_heading("接口文档", level=1)
        document.add_heading("3.1 查询员工", level=3)
        document.add_paragraph(
            "请求方式：GET　　请求路径：/v1/employees　　鉴权：是　　幂等：是　　限流：50 QPS"
        )
        _add_table(
            document,
            ["字段", "类型", "必填", "说明"],
            [["name", "String", "否", "姓名"]],
        )
        document.add_heading("错误码", level=3)
        _add_table(
            document,
            ["错误码", "说明"],
            [["HR_1001", "员工不存在"], ["SYS_1001", "参数校验失败"]],
        )

    return _docx_bytes(build)


def test_docx_business_error_codes_structured():
    """C1：错误码表结构化进 security.business_error_codes（JSON 承载，无迁移）。"""
    db = _session()
    project = Project(name="接口项目")
    db.add(project)
    db.commit()
    document, _ = parse_docx_interface(db, "api.docx", _interface_doc_with_error_codes(), project_id=project.id)
    spec = db.query(ApiSpec).filter(ApiSpec.document_id == document.id).first()
    codes = spec.security["business_error_codes"]
    assert {"code": "HR_1001", "message": "员工不存在"} in codes
    assert {"code": "SYS_1001", "message": "参数校验失败"} in codes
    assert "HR_1001" in spec.security["error_codes"]
    assert spec.security["business_code_field"] == "code"
    assert spec.security["common_error_code"] == "SYS_1001"

    from app.testpoint import rules as testpoint_rules

    points = testpoint_rules.generate_points(spec)
    business = [point for point in points if point["category"] == "business_error"]
    assert len(business) == 2
    assert all(point["extra"]["assertions"] for point in business)

    # 回归：真实编排路径（generate_and_store 含 _merge）不得把业务错误码点合并吞掉
    stats = generate_and_store(db, document, use_schemathesis=False, use_llm=False)
    assert stats["to_insert"] > 0
    stored_business = (
        db.query(TestPoint)
        .filter(TestPoint.api_spec_id == spec.id, TestPoint.category == "business_error", TestPoint.deleted_at.is_(None))
        .count()
    )
    assert stored_business == 2
