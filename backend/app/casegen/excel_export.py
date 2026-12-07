import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.casegen import exporter as exporter_module
from app.casegen.exporter import _safe_output
from app.core.conflict import obj_has_unresolved
from app.models import Requirement, TestCase, TestPoint


def server_export_path(filename: str) -> Path:
    """docs/plans/24 B4：服务端生成安全文件名——固定落在导出根目录内，不接受客户端路径。"""
    return _safe_output(str(exporter_module.STORAGE_ROOT / filename))

COLUMNS = [
    ("用例编号", 14),
    ("标题", 36),
    ("项目", 18),
    ("模块", 18),
    ("关联需求", 24),
    ("关联测试点", 24),
    ("用例类型", 12),
    ("优先级", 10),
    ("前置条件", 30),
    ("测试步骤", 40),
    ("测试数据", 30),
    ("预期结果", 36),
    ("审核状态", 12),
    ("创建时间", 20),
    ("更新时间", 20),
]


def _safe_cell(value) -> str:
    """防公式注入：以 = + - @ 开头的文本加前缀，避免 Excel 将内容当公式执行。"""
    text = value if isinstance(value, str) else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def export_cases_excel(
    db: Session,
    *,
    project_id: int | None = None,
    output: str,
    statuses: tuple[str, ...] = ("approved",),
    case_type: str = "functional",
    requirement_id: int | None = None,
    test_point_id: int | None = None,
) -> dict:
    # docs/plans/24 B4：导出筛选口径——项目/类型/需求/测试点共同作用于主查询与失效跳过统计，
    # 保证「导出数 + 跳过失效数」与用户可见范围自洽；stale 与软删始终排除。
    filters = [
        TestCase.deleted_at.is_(None),
        TestCase.case_type == case_type,
        TestCase.status.in_(statuses),
    ]
    if project_id:
        filters.append(TestCase.project_id == project_id)
    if requirement_id:
        filters.append(TestCase.requirement_id == requirement_id)
    if test_point_id:
        filters.append(TestCase.test_point_id == test_point_id)
    # 已失效的用例不进入交付 Excel，但仍统计出来告知用户（与主查询完全同口径）
    skipped_stale = db.query(TestCase).filter(*filters, TestCase.stale.is_(True)).count()
    query = db.query(TestCase).filter(
        *filters,
        or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
    )
    candidates = query.order_by(TestCase.id).all()
    # D3 §4.2.4：存在未解决冲突的用例不进入交付 Excel，统计 skipped_conflict
    skipped_conflict = 0
    cases = []
    for case in candidates:
        if obj_has_unresolved(case):
            skipped_conflict += 1
        else:
            cases.append(case)

    # 预加载关联映射：避免每导出行 2 次查询（N+1），同时过滤软删
    point_ids = {case.test_point_id for case in cases if case.test_point_id}
    requirement_ids = {case.requirement_id for case in cases if case.requirement_id}
    points_map = {
        point.id: point
        for point in db.query(TestPoint)
        .filter(TestPoint.id.in_(point_ids or [0]), TestPoint.deleted_at.is_(None))
        .all()
    }
    requirements_map = {
        requirement.id: requirement
        for requirement in db.query(Requirement)
        .filter(Requirement.id.in_(requirement_ids or [0]), Requirement.deleted_at.is_(None))
        .all()
    }

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "测试用例"
    for index, (name, width) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=index, value=name)
        cell.font = Font(bold=True)
        sheet.column_dimensions[cell.column_letter].width = width

    for row_index, case in enumerate(cases, start=2):
        point = points_map.get(case.test_point_id)
        requirement = requirements_map.get(case.requirement_id)
        values = [
            f"TC-{case.id}",
            case.name,
            str(case.project_id or ""),
            case.module_name or (point.module_name if point else ""),
            requirement.title if requirement else "",
            point.title if point else "",
            case.case_type or "",
            case.level or "",
            "\n".join(case.preconditions or []),
            "\n".join(str(step) for step in (case.steps or [])),
            str(case.test_data or ""),
            case.expected_result or "",
            case.status or "",
            case.created_at.strftime("%Y-%m-%d %H:%M:%S") if case.created_at else "",
            case.updated_at.strftime("%Y-%m-%d %H:%M:%S") if case.updated_at else "",
        ]
        for column_index, value in enumerate(values, start=1):
            cell = sheet.cell(row=row_index, column=column_index, value=_safe_cell(value))
            cell.alignment = Alignment(wrap_text=True, vertical="top")

    output_path = _safe_output(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
    return {"output": str(output_path), "count": len(cases), "skipped_stale": skipped_stale, "skipped_conflict": skipped_conflict}
