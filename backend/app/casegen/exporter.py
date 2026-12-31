import json
from pathlib import Path

from jinja2 import Environment as JinjaEnvironment
from jinja2 import FileSystemLoader
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.testpoint.requirement_rules import ApprovalSources, semantic_approval_blocked
from app.core.conflict import obj_has_unresolved
from app.models import Environment, Project, TestCase
from app.runner import assertions, input_contract, request_parts
from app.runner.executor import _sensitive_values, has_inline_secret

TEMPLATE_VERSION = "pytest-v3"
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
    if set(statuses) != {"approved"}:
        raise ValueError("脚本只允许导出已审核接口用例")
    if case_ids is not None and (not case_ids or any(type(i) is not int or i <= 0 for i in case_ids)):
        raise ValueError("请明确指定有效的用例编号")
    environment = db.get(Environment, environment_id) if environment_id is not None else None
    if environment_id is not None and (not environment or environment.deleted_at is not None):
        raise ValueError("接口环境不存在或已删除")
    if environment and environment.project_id is not None:
        project = db.get(Project, environment.project_id)
        if not project or project.status != "active":
            raise ValueError("接口环境所属项目不可用")
    base_filter = (
        TestCase.status.in_(statuses),
        TestCase.deleted_at.is_(None),
        or_(TestCase.case_type == "api", TestCase.case_type.is_(None)),
    )
    if environment:
        base_filter += (TestCase.project_id == environment.project_id,)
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
    sources = ApprovalSources(db, candidates)
    for case in candidates:
        if obj_has_unresolved(case) or semantic_approval_blocked(db, case, sources=sources):
            skipped_conflict += 1
        else:
            cases.append(case)

    if case_ids is not None and set(case_ids) != {case.id for case in cases}:
        raise ValueError("指定用例跨项目或不可用，未导出")
    if not environment and len({case.project_id for case in cases}) > 1:
        raise ValueError("不能跨项目导出，请先选择对应项目的接口环境")
    from app.runner.sequence import referenced_names
    if any((case.request or {}).get('variables') or (case.request or {}).get('extract')
           or ((referenced_names(case.request) | referenced_names(case.assertions)) - {'token'})
           for case in cases):
        raise ValueError('所选用例包含运行时变量或响应提取，请在平台接口回归中执行；独立脚本暂不支持该语义')
    for case in cases:
        request = case.request or {}
        if environment and input_contract.write_denied(case, environment):
            raise ValueError("写操作仅允许导出到可写隔离环境")
        secrets = _sensitive_values(request)
        if has_inline_secret(request) or any(v.strip() not in ("{{token}}", "Bearer {{token}}") for v in secrets):
            raise ValueError(f"用例 #{case.id} 包含内嵌敏感字段，请先移除或改用令牌占位符")
        assertions.validate_assertions(case.assertions)
    base_url = environment.base_url if environment else ""
    token = ""

    payload = [
        {
            "id": case.id,
            "name": case.name,
            "level": case.level,
            "request": case.request,
            "requires_write": input_contract.requires_write(case.request or {}),
            "assertions": case.assertions,
            "func_name": _func_name(case),
        }
        for case in cases
    ]

    env = JinjaEnvironment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=False, keep_trailing_newline=True)
    template = env.get_template("pytest_case.py.j2")
    content = template.render(
        template_version=TEMPLATE_VERSION,
        assertion_helpers=Path(assertions.__file__).read_text(encoding="utf-8"),
        request_helpers=Path(request_parts.__file__).read_text(encoding="utf-8"),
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
