import json
from pathlib import Path

from jinja2 import Environment as JinjaEnvironment
from jinja2 import FileSystemLoader
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.conflict import obj_has_unresolved
from app.models import Environment, TestCase

TEMPLATE_VERSION = "pytest-v1"
TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "templates"
BACKEND_ROOT = Path(__file__).resolve().parents[2]
STORAGE_ROOT = (BACKEND_ROOT / "storage").resolve()


def _safe_output(output: str) -> Path:
    candidate = Path(output)
    resolved = (candidate if candidate.is_absolute() else (BACKEND_ROOT / candidate)).resolve()
    if resolved != STORAGE_ROOT and STORAGE_ROOT not in resolved.parents:
        raise ValueError("导出路径必须位于 storage 目录内")
    return resolved


def _func_name(case: TestCase) -> str:
    safe = "".join(ch if ch.isalnum() else "_" for ch in case.name)[:40].strip("_") or "case"
    return f"{case.id}_{safe}"


def export_pytest(
    db: Session,
    *,
    output: str,
    case_ids: list[int] | None = None,
    environment_id: int | None = None,
    statuses: tuple[str, ...] = ("approved",),
) -> dict:
    base_filter = (
        TestCase.status.in_(statuses),
        TestCase.deleted_at.is_(None),
        or_(TestCase.case_type == "api", TestCase.case_type.is_(None)),
    )
    # 已失效的用例不进入交付脚本，但仍统计出来告知用户
    skipped_stale = db.query(TestCase).filter(*base_filter, TestCase.stale.is_(True)).count()
    query = db.query(TestCase).filter(
        *base_filter,
        or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
    )
    if case_ids:
        query = query.filter(TestCase.id.in_(case_ids))
    candidates = query.order_by(TestCase.id).all()
    # D3 §4.2.4：存在未解决冲突的用例不进入交付脚本，统计 skipped_conflict
    skipped_conflict = 0
    cases = []
    for case in candidates:
        if obj_has_unresolved(case):
            skipped_conflict += 1
        else:
            cases.append(case)

    environment = db.get(Environment, environment_id) if environment_id else None
    base_url = environment.base_url if environment else ""
    token = ""

    payload = [
        {
            "id": case.id,
            "name": case.name,
            "level": case.level,
            "request": case.request,
            "assertions": case.assertions,
            "func_name": _func_name(case),
        }
        for case in cases
    ]

    env = JinjaEnvironment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=False, keep_trailing_newline=True)
    template = env.get_template("pytest_case.py.j2")
    content = template.render(
        template_version=TEMPLATE_VERSION,
        base_url=base_url,
        token=token,
        cases_repr=repr(payload),
        cases=payload,
    )

    output_path = _safe_output(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    return {
        "output": str(output_path),
        "cases": len(payload),
        "template_version": TEMPLATE_VERSION,
        "skipped_stale": skipped_stale,
        "skipped_conflict": skipped_conflict,
    }
