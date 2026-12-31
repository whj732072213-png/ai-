import json
import re
from pathlib import Path

from openpyxl import Workbook
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.testpoint import design_scope
from app.testpoint.design_coverage import export_coverage
from app.testpoint.requirement_rules import ApprovalSources, semantic_approval_blocked
from app.casegen import exporter as exporter_module
from app.casegen.exporter import _safe_output
from app.casegen.excel_presentation import format_row, setup_sheet
from app.core.conflict import obj_has_unresolved
from app.core.fingerprint import build
from app.core.review import ReviewError
from app.models import TestCase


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
    ("前置条件", 42),
    ("测试步骤", 62),
    ("测试数据", 42),
    ("预期结果", 52),
    ("审核状态", 16),
    ("创建时间", 20),
    ("更新时间", 20),
]


def _safe_cell(value) -> str:
    """防公式注入：以 = + - @ 开头的文本加前缀，避免 Excel 将内容当公式执行。"""
    text = value if isinstance(value, str) else str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


# openpyxl 会先截断过长的文本。验证最终写入的字符串，含防公式前缀和拼接的换行。
_CELL_LIMIT = 32767
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


class ExcelCellError(ValueError):
    """只返回位置，不在错误正文中携带原始业务内容。"""

    def __init__(self, case_id: int, field: str, reason: str):
        super().__init__(f"TC-{case_id} 的「{field}」{reason}，未生成文件。请核对原文，或仅勾选其他用例。")
        self.detail = dict(code="EXCEL_CELL_INVALID", case_id=case_id, field=field, message=str(self))


def _data_text(case):
    if case.test_data is None:
        return ""
    try:
        text = json.dumps(case.test_data, ensure_ascii=False, indent=2, allow_nan=False)
        if len(text) > _CELL_LIMIT or text.count("\n") >= 23:
            text = json.dumps(case.test_data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return text
    except (TypeError, ValueError, RecursionError):
        raise ExcelCellError(case.id, "测试数据", "无法表示为有效 JSON") from None


def _cell_texts(case, point, requirement) -> list[str]:
    # 接口用例历史步骤允许结构化内容，功能用例的操作和前置条件按逐行文本交付。
    for field, lines in (("前置条件", case.preconditions), ("测试步骤", case.steps)):
        if lines is None:
            continue
        if not isinstance(lines, list):
            raise ExcelCellError(case.id, field, "需要列表，请按行填写")
        if (field == "前置条件" or case.case_type == "functional") and not all(isinstance(line, str) for line in lines):
            raise ExcelCellError(case.id, field, "列表中存在非文本内容，请逐行核对")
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
        _data_text(case),
        case.expected_result or "",
        case.status or "",
        case.created_at.strftime("%Y-%m-%d %H:%M:%S") if case.created_at else "",
        case.updated_at.strftime("%Y-%m-%d %H:%M:%S") if case.updated_at else "",
    ]
    cells = []
    for (field, _), value in zip(COLUMNS, values, strict=True):
        text = _safe_cell(value)
        if len(text) > _CELL_LIMIT:
            raise ExcelCellError(case.id, field, f"超出单元格 {_CELL_LIMIT} 字符限制")
        invalid = _INVALID_XML.search(text)
        if invalid:
            # 指向使用者能看到的原字段，不计入防公式前缀。
            pos = invalid.start() + 1 - (len(text) - len(str(value)))
            raise ExcelCellError(case.id, field, f"第 {pos} 个字符无法写入 Excel")
        cells.append(text)
    return cells


def _pending_source_notes(cases, sources) -> dict[int, str]:
    """用例允许单独通过，未审的上游单列。每条用例只计一次。"""
    notes = {}
    for case in cases:
        point = sources.points.get(case.test_point_id)
        requirement_id = case.requirement_id or (point.requirement_id if point else None)
        requirement = sources.requirements.get(requirement_id)
        pending = []
        if requirement_id and (not requirement or requirement.review_status != "approved"):
            pending.append("需求")
        if case.test_point_id and (not point or point.review_status != "approved"):
            pending.append("测试点")
        if pending:
            notes[case.id] = "本用例已通过，关联" + "和".join(pending) + "尚未通过复核。"
    return notes


def export_cases_excel(
    db: Session,
    *,
    project_id: int | None = None,
    output: str | None = None,
    dry_run: bool = False,
    preview_token: str | None = None,
    expected_revisions: dict[int, str] | None = None,
    statuses: tuple[str, ...] = ("approved",),
    case_type: str = "functional",
    requirement_id: int | None = None,
    test_point_id: int | None = None,
    api_document_id: int | None = None,
    test_point_ids: list[int] | None = None,
    case_ids: list[int] | None = None,
    requirement_document_id: int | None = None,
    requirement_ids: list[int] | None = None,
) -> dict:
    if statuses != ("approved",):
        raise ValueError("交付文件只能包含已通过的用例。")
    changed = "用例、来源或范围已变化，未导出。请刷新后重新确认导出范围。"
    if expected_revisions is not None and (not case_ids or set(case_ids) != expected_revisions.keys()):
        raise ReviewError(changed)
    # 在同一只读快照里查用例和来源，避免并发修改拼出一个从未存在过的版本。
    conn = db.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN")
    # docs/plans/24 B4：导出筛选口径——项目/类型/需求/测试点共同作用于主查询与失效跳过统计，
    # 保证「导出数 + 跳过失效数」与用户可见范围自洽；stale 与软删始终排除。
    filters = [
        TestCase.deleted_at.is_(None),
        TestCase.case_type.in_(("api","functional")) if case_type=="all" else TestCase.case_type == case_type,
        TestCase.status.in_(statuses),
    ]
    if api_document_id is not None:
        filters.append(design_scope.case_filter(api_document_id))
    if project_id == -1:
        filters.append(TestCase.project_id.is_(None))
    elif project_id:
        filters.append(TestCase.project_id == project_id)
    if requirement_id:
        filters.append(TestCase.requirement_id == requirement_id)
    if requirement_ids is not None:
        filters.append(TestCase.requirement_id.in_(requirement_ids))
    if requirement_document_id:
        filters.append(design_scope.requirement_filter(TestCase, requirement_document_id))
    if test_point_id:
        filters.append(TestCase.test_point_id == test_point_id)
    if test_point_ids is not None:
        filters.append(TestCase.test_point_id.in_(test_point_ids))
    if case_ids is not None:
        filters.append(TestCase.id.in_(case_ids))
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
    sources = ApprovalSources(db, candidates)
    for case in candidates:
        if obj_has_unresolved(case) or semantic_approval_blocked(db, case, sources=sources):
            skipped_conflict += 1
        else:
            cases.append(case)

    # Reuse the same scoped source records that passed the checks above.
    points_map = sources.points
    requirements_map = sources.requirements
    counts = dict(count=len(cases), skipped_stale=skipped_stale, skipped_conflict=skipped_conflict)
    if expected_revisions is not None and any(
        expected_revisions[case.id] != sources.revision(case) for case in cases
    ):
        raise ReviewError(changed)
    pending = _pending_source_notes(cases, sources)
    notes = {}
    coverage, checks = export_coverage(db, cases, sources, notes=notes)
    if dry_run or preview_token is not None:
        token = build({
            "scope": [project_id, case_type, requirement_id, requirement_ids, requirement_document_id,
                      api_document_id, test_point_id, test_point_ids, case_ids],
            "counts": counts, "coverage": coverage, "checks": checks,
            "cases": [sources.revision(case) for case in cases],
        })
        if dry_run:
            for case in cases:
                _cell_texts(case, points_map.get(case.test_point_id), requirements_map.get(case.requirement_id))
            return dict(**counts, source_coverage=coverage, design_checks=checks, preview_token=token,
                        pending_source_cases=len(pending), pending_source_examples=list(pending)[:3])
        if preview_token != token:
            raise ReviewError(changed)
    if not output:
        raise ValueError("缺少导出文件名。")

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "测试用例"
    setup_sheet(sheet, COLUMNS, len(cases), coverage, checks)

    for row_index, case in enumerate(cases, start=2):
        point = points_map.get(case.test_point_id)
        requirement = requirements_map.get(case.requirement_id)
        format_row(sheet, row_index, _cell_texts(case, point, requirement), COLUMNS, notes.get(case.id), pending.get(case.id))

    output_path = _safe_output(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)
    return dict(output=str(output_path), **counts)
