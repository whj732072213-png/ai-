import pathlib

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.casegen.excel_export import export_cases_excel
from app.core.db import Base
from app.models import TestCase, TestPoint


def _session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)()


def _seed(db):
    point = TestPoint(title="员工入职审批 正常流程", module_name="员工管理", source="requirement", fingerprint="p-excel")
    db.add(point)
    db.flush()
    case = TestCase(
        test_point_id=point.id,
        name="正常入职并创建账号",
        case_type="functional",
        status="approved",
        level="P1",
        preconditions=["主管已登录"],
        steps=["提交申请", "审批通过"],
        test_data={"name": "张三"},
        expected_result="账号创建成功",
        module_name="员工管理",
    )
    db.add(case)
    db.commit()
    return case


def test_export_functional_cases_to_excel():
    db = _session()
    case = _seed(db)
    result = export_cases_excel(db, output="storage/exports/p1c_test.xlsx")
    path = pathlib.Path(result["output"])
    assert path.exists()
    assert result["count"] == 1

    import openpyxl

    workbook = openpyxl.load_workbook(path)
    sheet = workbook.active
    assert sheet.cell(row=1, column=1).value == "用例编号"
    assert sheet.cell(row=2, column=2).value == "正常入职并创建账号"
    assert sheet.cell(row=2, column=12).value == "账号创建成功"
    path.unlink(missing_ok=True)


def test_export_rejects_path_outside_storage(tmp_path):
    db = _session()
    _seed(db)
    with pytest.raises(ValueError):
        export_cases_excel(db, output=str(tmp_path / "evil.xlsx"))


def test_export_excludes_deleted():
    from datetime import datetime

    db = _session()
    case = _seed(db)
    case.deleted_at = datetime.utcnow()
    db.commit()
    result = export_cases_excel(db, output="storage/exports/p1c_deleted.xlsx")
    assert result["count"] == 0
    pathlib.Path(result["output"]).unlink(missing_ok=True)


def test_safe_cell_escapes_formula_prefixes():
    from app.casegen.excel_export import _safe_cell

    assert _safe_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert _safe_cell("+cmd") == "'+cmd"
    assert _safe_cell("-2+3") == "'-2+3"
    assert _safe_cell("@import") == "'@import"
    assert _safe_cell("普通标题") == "普通标题"
    assert _safe_cell(123) == "123"


def test_export_excludes_conflicted_case():
    db = _session()
    _seed(db)
    case2 = TestCase(
        test_point_id=db.query(TestPoint).first().id,
        name="冲突用例",
        case_type="functional",
        status="approved",
        meta={"conflicts": [{"id": "cf_x", "source_type": "upstream_invalid", "source_id": 1, "acked": False, "reason": "r", "at": "x"}]},
    )
    db.add(case2)
    db.commit()
    result = export_cases_excel(db, output="storage/exports/p1c_conflict.xlsx")
    assert result["count"] == 1, "冲突用例不进入交付 Excel"
    assert result["skipped_conflict"] == 1
    pathlib.Path(result["output"]).unlink(missing_ok=True)


def test_export_excludes_softdeleted_point_title():
    from datetime import datetime

    db = _session()
    case = _seed(db)
    point = db.query(TestPoint).filter(TestPoint.id == case.test_point_id).first()
    point.deleted_at = datetime.utcnow()
    db.commit()
    result = export_cases_excel(db, project_id=None, output="storage/exports/t.xlsx")
    from openpyxl import load_workbook

    workbook = load_workbook(result["output"])
    sheet = workbook["测试用例"]
    # 列「关联测试点」为第 6 列
    assert sheet.cell(row=2, column=6).value in ("", None)
    pathlib.Path(result["output"]).unlink(missing_ok=True)
