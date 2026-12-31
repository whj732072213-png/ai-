"""Web 未归属资产整体核对。预览和写入都按相同规则校验，不按列表搜索或分页截断。"""
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session, load_only

from app.core.fingerprint import build
from app.e2e.source_links import coerce_scenario_ref_id
from app.models import E2EEnvironment, E2EScenario, E2ESuite, Project, Requirement, TestCase, TestPoint
from app.schemas.web_e2e import E2EOwnershipPreview

Kind = Literal["environments", "scenarios", "suites"]
_OWNERSHIP_MODELS = {
    "environments": E2EEnvironment,
    "scenarios": E2EScenario,
    "suites": E2ESuite,
}
KINDS = tuple(_OWNERSHIP_MODELS)


def settings_to_reset(env: E2EEnvironment) -> str:
    auth = env.auth_config or {}
    login = auth.get("mode") not in (None, "", "none") or any(
        auth.get(key) for key in ("username", "login_url", "password_encrypted", "success_locator")
    )
    return "、".join(name for flag, name in (
        (login, "登录配置"), (env.allow_origins, "额外来源"), (env.isolated, "沙箱授权")
    ) if flag)


def has_target_settings(env: E2EEnvironment) -> bool:
    return bool(settings_to_reset(env))


def reset_environment_target(env: E2EEnvironment) -> None:
    env.auth_config = {"mode": "none"}
    env.allow_origins = []
    env.isolated = False


@dataclass
class Scope:
    rows: list
    preview: E2EOwnershipPreview


def _members(db: Session, kind: Kind):
    model = _OWNERSHIP_MODELS[kind]
    columns = [model.id, model.name, model.updated_at]
    if model is E2EEnvironment:
        columns.extend([model.code, model.auth_config, model.isolated, model.allow_origins])
    elif model is E2EScenario:
        columns.extend([model.code, model.requirement_id, model.source_test_case_id, model.source_test_point_id,
                        model.current_version, model.review_status])
    else:
        columns.extend([model.setup_refs, model.scenario_refs, model.teardown_refs])
    return (db.query(model).options(load_only(*columns))
            .filter(model.project_id.is_(None), model.deleted_at.is_(None))
            .order_by(model.id).populate_existing().all())


def _by_project(db, model, field, values, target, include_unassigned=False):
    result = set()
    values = sorted(values)
    project = model.project_id == target
    if include_unassigned:
        project = project | model.project_id.is_(None)
    for start in range(0, len(values), 500):
        query = db.query(field).filter(field.in_(values[start:start + 500]), project, model.deleted_at.is_(None))
        result.update(row[0] for row in query)
    return result


def _reference_ids(suite: E2ESuite) -> set[int | None]:
    refs = set()
    for phase in (suite.setup_refs, suite.scenario_refs, suite.teardown_refs):
        if not isinstance(phase or [], list):
            refs.add(None)
            continue
        for item in phase or []:
            value = item.get("scenario_id") if isinstance(item, dict) else None
            refs.add(coerce_scenario_ref_id(value) if not isinstance(value, bool) else None)
    return refs


def review(db: Session, project: Project, kind: Kind, *, page=1, with_scenarios=False) -> Scope:
    rows = _members(db, kind)
    model = _OWNERSHIP_MODELS[kind]
    blocked: dict[int, str] = {}
    protected = []
    if model is E2ESuite:
        refs = {row.id: _reference_ids(row) for row in rows}
        ids = {i for members in refs.values() for i in members if i is not None}
        valid = _by_project(db, E2EScenario, E2EScenario.id, ids, project.id, with_scenarios)
        for ident, members in refs.items():
            if not members.issubset(valid):
                blocked[ident] = "前置、主体或清理引用了无效场景或其他项目的场景，请先核对场景归属"
    else:
        codes = Counter(row.code for row in rows)
        taken = _by_project(db, model, model.code, codes, project.id)
        for row in rows:
            if row.code in taken or codes[row.code] > 1:
                blocked[row.id] = "标识与目标项目或本批其他资产重复，请先修改标识"
        if model is E2EEnvironment:
            protected = [{"id":row.id, "name":row.name, "reason":settings}
                         for row in rows if (settings := settings_to_reset(row))]
        else:
            for key, source, label in (("requirement_id", Requirement, "所测需求"),
                                       ("source_test_case_id", TestCase, "来源用例"),
                                       ("source_test_point_id", TestPoint, "来源测试点")):
                ids = {getattr(row, key) for row in rows} - {None}
                valid = _by_project(db, source, source.id, ids, project.id)
                missing = ids - valid
                for row in rows:
                    if getattr(row, key) in missing:
                        blocked.setdefault(row.id, f"{label}不在目标项目或已删除，请先核对来源")
    issues = [{"id":row.id, "name":row.name, "reason":blocked[row.id]} for row in rows if row.id in blocked]
    # 绑定成员及其编辑版本。公开摘要不含账号、密码、步骤或配置原文。
    token = build({
        "asset_type": kind, "project": [project.id, project.name],
        "members": [[r.id, r.name, r.updated_at, getattr(r, "code", None), getattr(r, "current_version", None),
                     getattr(r, "review_status", None)] for r in rows],
        "protected": protected, "issues": issues,
    })
    size = 6
    window = slice((page - 1) * size, page * size)
    return Scope(rows, E2EOwnershipPreview(
        asset_type=kind, project_id=project.id, project_name=project.name, total=len(rows),
        protected_environments=len(protected), blocked=len(issues), issues=issues[window], preview_key=token,
        page=page, size=size, resets=protected[window] if not issues else [],
    ))
