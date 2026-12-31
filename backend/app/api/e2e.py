"""Web E2E 冒烟测试模块路由（docs/plans/33/34/35；决策 D2：独立路由模块，不追加进 routes.py）。

WP2a 范围：环境/场景/套件管理 + 场景审核/版本/克隆/校验。
执行编排（runs/cancel/retry/证据服务）在 WP2b 接入；模型与迁移已含执行三表。
"""
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, defer

from app.schemas import web_e2e as web
from app.core.audit import record as audit_record
from app.core.crypto import encrypt
from app.core.db import get_db, reserve_write
from app.core import project_assets
from app.core.version_snapshots import web_scenario
from app.core.config import settings
from app.core import jobs as job_governance
from app.core.fingerprint import build as fingerprint_build
from app.core.prompt import get_prompt_version
from app.e2e.evidence import cleanup_complete, count_measurement, run_warning
from app.e2e import case_draft as case_draft_service, ownership
from app.e2e import probe as probe_service
from app.e2e.source_links import coerce_scenario_ref_id, suite_blockers
from app.core.url_guard import SecurityError, validate_target
from app.e2e.validation import (
    compute_requires_isolation,
    compute_requires_write,
    scenario_has_assertion,
    validate_environment_targets,
    validate_scenario_quality,
    validate_scenario_steps,
    validate_scenario_structure,
)
from app.models import (
    BusinessRule,
    E2EEnvironment,
    E2ELocatorCheck,
    E2ERun,
    E2EScenario,
    E2EScenarioVersion,
    E2ESuite,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

e2e_router = APIRouter(prefix="/api/e2e")

ACTIVE_RUN_STATUSES = ("queued", "preparing", "running")


# ---------------------------------------------------------------- payload 模型


class EnvIn(BaseModel):
    expected_updated_at: str | None = None
    reset_target_settings: StrictBool = False
    clear_saved_password: StrictBool = False
    name: str
    code: str
    base_url: str
    project_id: int | None = None
    auth_mode: str = "none"  # none | form | manual
    auth_username: str = ""
    auth_password: str = ""  # 仅请求侧明文；空 = 不修改已存凭证
    login_url: str = ""
    success_locator: dict | None = None
    browser_config: dict = Field(default_factory=dict)
    timeout_config: dict = Field(default_factory=dict)
    allow_origins: list[str] = Field(default_factory=list)
    isolated: bool = False
    enabled: bool = True


class ScenarioGuard(BaseModel):
    expected_version: int | None = None
    expected_updated_at: str | None = None

    def check_revision(self, scenario: E2EScenario) -> None:
        # 草稿连续修改时版本号不递增，一并校验编辑时看到的更新时间。
        stamp = scenario.updated_at.isoformat() if scenario.updated_at else None
        if ((self.expected_version is not None and self.expected_version != scenario.current_version) or
                ("expected_updated_at" in self.model_fields_set and self.expected_updated_at != stamp)):
            raise HTTPException(status_code=409, detail="场景已变化，请重新打开，核对最新步骤后再操作")


class ScenarioIn(ScenarioGuard):
    name: str
    code: str
    module: str = ""
    project_id: int | None = None
    description: str = ""
    priority: str = "P1"
    preconditions: list = Field(default_factory=list)
    steps: list[dict] = Field(default_factory=list)
    cleanup_steps: list = Field(default_factory=list)
    source: str = "manual"  # manual | ai
    requires_write: bool | None = None  # None = 按步骤启发式计算
    enabled: bool = True
    requirement_id: int | None = None  # 0032（45 号 P0-T1）：关联所测需求；NULL=未关联/清空
    schema_version: str = "1.0"  # 0033（49 号 1a）：DSL 版本，白名单控制；更新时不接受改动
    suggested_mode: str | None = None  # 0035（49 号 1b）：资产建议默认模式元数据（smoke|regression，可空）


class ScenarioValidateIn(BaseModel):
    steps: list[dict] = Field(default_factory=list)
    cleanup_steps: list = Field(default_factory=list)
    requires_write: bool | None = None


# 0033（49 号 1a）：场景 DSL 版本白名单（新增结构能力的版本随功能迭代扩展）
SCHEMA_VERSIONS = ("1.0",)

# 0035（49 号 1b T2.3）：执行模式白名单——smoke/regression 是一级执行策略（48 蓝图 §4）
EXECUTION_MODES = ("smoke", "regression")


class ReviewIn(ScenarioGuard):
    reason: str = ""
    acks: dict[str, bool] | None = None


class ScenarioReviewRevision(BaseModel):
    id: int
    version: int
    updated_at: str | None


class ScenarioBulkReviewIn(BaseModel):
    """T2（47 号遗留）：场景批量审核。dry_run=true 预演（不落库），返回 affected 与逐条 skipped 明细。"""

    ids: list[int]
    action: str  # approve | reject（端点内校验）
    reason: str = ""
    reviewer: str = "ui"
    dry_run: bool = False
    expected_revisions: list[ScenarioReviewRevision] | None = Field(default=None, max_length=200)
    preview_key: str | None = None


class SuiteIn(BaseModel):
    expected_updated_at: str | None = None
    name: str
    description: str = ""
    project_id: int | None = None
    scenario_refs: list[dict] = Field(default_factory=list)  # 主体 [{scenario_id, version}]
    # 38 号 F2：业务链前置/后置；空 = 旧套件（平铺）
    setup_refs: list[dict] = Field(default_factory=list)
    teardown_refs: list[dict] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)
    enabled: bool = True

    @field_validator("scenario_refs", "setup_refs", "teardown_refs")
    @classmethod
    def normalize_reference_ids(cls, refs: list[dict]) -> list[dict]:
        normalized = []
        for ref in refs:
            raw_id = ref.get("scenario_id")
            # 数字字符串是既有可用输入；新写入统一为整数，杜绝删除检查身份不一致。
            scenario_id = coerce_scenario_ref_id(raw_id)
            if isinstance(raw_id, bool) or not isinstance(raw_id, (int, str)) or scenario_id is None:
                raise ValueError("scenario_id 必须为有效正整数或整数字符串")
            normalized.append({**ref, "scenario_id": scenario_id})
        return normalized


# ---------------------------------------------------------------- 工具函数


def _paginate(page: int, size: int) -> tuple[int, int]:
    return min(max(1, int(page or 1)), 1000), min(max(1, int(size or 20)), 500)


_DetailProject = Annotated[int | None, Query(ge=-1, le=2**63 - 1)]


def _linked_asset(db: Session, model, ident: int, project_id: int | None, label: str):
    """编辑器按链接指定的项目取详情，旧链接未给项目时仍可按编号定位。"""
    query = db.query(model).filter(model.id == ident, model.deleted_at.is_(None))
    item = _project_filter(query, model, project_id).first()
    if item is None:
        raise HTTPException(404, label + "不存在")
    return item


def _env_or_404(db: Session, env_id: int) -> E2EEnvironment:
    env = db.get(E2EEnvironment, env_id)
    if env is None or env.deleted_at is not None:
        raise HTTPException(status_code=404, detail="环境不存在")
    return env


def _scenario_or_404(db: Session, scenario_id: int) -> E2EScenario:
    scenario = db.get(E2EScenario, scenario_id)
    if scenario is None or scenario.deleted_at is not None:
        raise HTTPException(status_code=404, detail="场景不存在")
    return scenario


def _suite_or_404(db: Session, suite_id: int) -> E2ESuite:
    suite = db.get(E2ESuite, suite_id)
    if suite is None or suite.deleted_at is not None:
        raise HTTPException(status_code=404, detail="套件不存在")
    return suite


def _ensure_code_free(db: Session, model, code: str, exclude_id: int | None = None, project_id: int | None = None) -> None:
    """code 唯一性（43 号 P6）：项目内唯一；未归属行（project_id IS NULL）按全局兜底口径判重。"""
    query = db.query(model).filter(model.code == code, model.deleted_at.is_(None))
    if exclude_id:
        query = query.filter(model.id != exclude_id)
    if project_id is None:
        query = query.filter(model.project_id.is_(None))
    else:
        query = query.filter(model.project_id == project_id)
    if query.first() is not None:
        if project_id is None:
            raise HTTPException(status_code=400, detail=f"标识 {code} 已被其他未归属资产使用（请先归属项目或更换标识）")
        raise HTTPException(status_code=400, detail=f"标识 {code} 在当前项目内已被使用")


def _project_filter(query, model, project_id: int | None):
    """项目筛选语义（43 号 P1）：None/0=全部项目；-1=未归属；正整数=该项目。"""
    if project_id is None or project_id == 0:
        return query
    if project_id == -1:
        return query.filter(model.project_id.is_(None))
    return query.filter(model.project_id == project_id)


def _guard_edit(db: Session, item: E2ESuite | E2EEnvironment, payload: SuiteIn | EnvIn, message: str) -> None:
    """旧调用未带时间戳时保持兼容。条件写获得 SQLite 事务锁，直到审核与字段变更一起提交。"""
    if "expected_updated_at" not in payload.model_fields_set:
        return
    model = type(item)
    stamp = item.updated_at.isoformat() if item.updated_at else None
    if payload.expected_updated_at != stamp or db.query(model).filter(
        model.id == item.id, model.deleted_at.is_(None), model.updated_at == item.updated_at,
    ).update({model.updated_at: model.updated_at}, synchronize_session=False) != 1:
        raise HTTPException(status_code=409, detail=message)



def _validate_payload_project(db: Session, project_id: int | None) -> None:
    """创建/更新时校验项目存在且未归档（43 号 P2/INF1）。"""
    project_assets.validate_project_ref(db, project_id)


def _validate_requirement_link(db: Session, requirement_id: int | None, scenario_project_id: int | None) -> None:
    """0032（45 号 P0-T1 · 47 号严格规则）：需求关联校验。

    严格规则（评审 R-01）：双方均有归属必须相同；双方均未归属允许；仅一方有归属拒绝——
    追溯关系必须能回答「这个场景属于哪个项目、验证哪个项目的需求」。
    """
    if requirement_id is None:
        return
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=400, detail=f"需求 #{requirement_id} 不存在或已删除，请重新选择")
    if scenario_project_id is not None and requirement.project_id is None:
        raise HTTPException(
            status_code=400,
            detail=f"所测需求「{requirement.title}」还没有归属项目：请先在需求侧把它归属到当前项目，再关联到场景",
        )
    if scenario_project_id is None and requirement.project_id is not None:
        req_project = db.get(Project, requirement.project_id)
        raise HTTPException(
            status_code=400,
            detail=f"所测需求「{requirement.title}」属于项目「{req_project.name if req_project else requirement.project_id}」：请先把场景归属到该项目，再关联需求",
        )
    if (
        scenario_project_id is not None
        and requirement.project_id is not None
        and requirement.project_id != scenario_project_id
    ):
        scenario_project = db.get(Project, scenario_project_id)
        req_project = db.get(Project, requirement.project_id)
        raise HTTPException(
            status_code=400,
            detail=f"所测需求「{requirement.title}」属于项目「{req_project.name if req_project else requirement.project_id}」，与场景所属项目「{scenario_project.name if scenario_project else scenario_project_id}」不一致，不能关联",
        )


def ensure_requirement_project_change_legal(db: Session, requirement_id: int, new_project_id: int | None) -> None:
    """0032（47 号 R-02 未来防护）：需求改项目前检查关联场景，避免产生跨项目关联。

    当前产品没有运行期修改 Requirement.project_id 的入口（RequirementPatch 无该字段、
    update_requirement 白名单不含 project_id），本守卫为未来入口准备：一旦出现
    「需求归属变更/批量归属」端点，必须先调用本函数；会跨项目则 400 并列出影响数量。
    """
    if new_project_id is None:
        return  # 归为未归属：场景同项目时才需要检查——未归属需求+有项目场景在严格规则下本就不允许
    linked = (
        db.query(E2EScenario)
        .filter(
            E2EScenario.requirement_id == requirement_id,
            E2EScenario.deleted_at.is_(None),
            E2EScenario.project_id.isnot(None),
            E2EScenario.project_id != new_project_id,
        )
        .all()
    )
    if linked:
        raise HTTPException(
            status_code=400,
            detail=(
                f"需求已有 {len(linked)} 个 Web 场景关联到其他项目"
                f"（如场景「{linked[0].name}」），变更归属会破坏场景↔需求追溯，请先解除这些关联"
            ),
        )


def _project_names(db: Session, project_ids: set[int]) -> dict[int, str]:
    """批量取项目名（错误文案/列表展示用，含已归档项目）。"""
    if not project_ids:
        return {}
    return {item.id: item.name for item in db.query(Project).filter(Project.id.in_(sorted(project_ids))).all()}


def _env_public(env: E2EEnvironment) -> dict:
    """序列化环境：凭证永不回传（只报 has_password）。"""
    auth = dict(env.auth_config or {})
    has_password = bool(auth.pop("password_encrypted", None))
    # 历史配置即使误存明文也不能在详情、列表或审计快照中回传。
    auth.pop("password", None)
    auth.pop("auth_password", None)
    return {
        "id": env.id,
        "project_id": env.project_id,
        "name": env.name,
        "code": env.code,
        "base_url": env.base_url,
        "auth_config": auth,
        "has_password": has_password,
        "browser_config": env.browser_config or {},
        "timeout_config": env.timeout_config or {},
        "allow_origins": env.allow_origins or [],
        "isolated": env.isolated,
        "enabled": env.enabled,
        "created_at": env.created_at.isoformat() if env.created_at else None,
        "updated_at": env.updated_at.isoformat() if env.updated_at else None,
    }


def _scenario_public(scenario: E2EScenario) -> dict:
    return {
        "id": scenario.id,
        "project_id": scenario.project_id,
        "module": scenario.module,
        "name": scenario.name,
        "code": scenario.code,
        "description": scenario.description,
        "priority": scenario.priority,
        "preconditions": scenario.preconditions or [],
        "steps": scenario.steps or [],
        "cleanup_steps": scenario.cleanup_steps or [],
        "source": scenario.source,
        "review_status": scenario.review_status,
        "requires_write": scenario.requires_write,
        "requires_isolation": bool(
            scenario.requires_write
            or compute_requires_isolation(scenario.steps or [])
            or compute_requires_isolation(scenario.cleanup_steps or [])
        ),
        "enabled": scenario.enabled,
        "current_version": scenario.current_version,
        "requirement_id": scenario.requirement_id,
        "schema_version": scenario.schema_version or "1.0",
        "suggested_mode": scenario.suggested_mode,
        "source_type": case_draft_service.source_type_of(scenario),
        "source_test_case_id": scenario.source_test_case_id,
        "source_test_point_id": scenario.source_test_point_id,
        "source_case_version": scenario.source_case_version,
        "source_case_hash": scenario.source_case_hash,
        "source_meta": scenario.source_meta or {},
        "legacy_ai_unverified": case_draft_service.legacy_ai_unverified(scenario),
        "verification": case_draft_service.verification_map(scenario) if case_draft_service.is_ai_scenario(scenario) else {},
        "created_at": scenario.created_at.isoformat() if scenario.created_at else None,
        "updated_at": scenario.updated_at.isoformat() if scenario.updated_at else None,
    }


def _incomplete_steps(steps: list) -> int:
    """U4（47 号遗留）：待完善步骤数——需要定位器的步骤缺 target（含 repeat 子步骤递归）。"""
    count = 0
    for step in steps:
        if not isinstance(step, dict):
            count += 1
            continue
        action = step.get("action")
        if action == "repeat":
            count += _incomplete_steps(step.get("steps") or [])
            continue
        if action in ("navigate", "reload", "assert_url", "check_all_visible"):
            continue
        if action in ("check_table_row", "click_table_row", "select_modal_row"):
            # 表格/弹窗动作的必填定位器语义在验证层细化，就绪度按「有任一可用定位器」判
            if not isinstance(step.get("target"), dict) and not isinstance(step.get("row"), dict):
                count += 1
            continue
        if not isinstance(step.get("target"), dict):
            count += 1
    return count


def _scenario_readiness(scenario: E2EScenario) -> dict:
    """U4（47 号遗留）：就绪度预警——与 approve 完整性门禁同口径（无断言/写无清理）+ N 步待完善。"""
    steps = scenario.steps or []
    cleanup_steps = scenario.cleanup_steps or []
    reasons: list[str] = []
    if not scenario_has_assertion(steps):
        reasons.append("缺少断言步骤")
    effective_write = bool(
        scenario.requires_write or compute_requires_write(steps) or compute_requires_write(cleanup_steps)
    )
    if effective_write and not cleanup_steps:
        reasons.append("写操作缺少清理步骤")
    incomplete = _incomplete_steps(steps)
    if incomplete:
        reasons.append(f"{incomplete} 步待完善")
    structure = validate_scenario_structure(steps, cleanup_steps)
    if structure:
        reasons.append(structure[0])
    return {"ready": not reasons, "reasons": reasons}


def _check_steps(steps: list[dict], cleanup_steps: list | None = None) -> None:
    errors = validate_scenario_structure(steps, cleanup_steps)
    if errors:
        raise HTTPException(status_code=400, detail={"message": "场景结构校验失败", "errors": errors})


def _check_suggested_mode(value: str | None) -> None:
    if value is not None and value not in EXECUTION_MODES:
        raise HTTPException(status_code=400, detail=f"suggested_mode 不支持: {value}（可选 {EXECUTION_MODES} 或留空）")


def _check_requires_write(steps: list[dict], explicit: bool | None, cleanup_steps: list[dict] | None = None) -> bool:
    """服务端最终裁定（R1 P1-02 + 清理步骤门禁）：客户端 false 不得降级，显式 true 可升高；
    清理步骤里的写操作同样计入（清理删数据也是写）。"""
    detected = compute_requires_write(steps) or compute_requires_write(cleanup_steps or [])
    if explicit is True:
        return True
    return detected


def _check_environment_change(env: E2EEnvironment, payload: EnvIn) -> None:
    fields = payload.model_fields_set
    changed = (env.base_url.strip() != payload.base_url.strip()
               or ("project_id" in fields and env.project_id != payload.project_id))
    if payload.reset_target_settings or payload.clear_saved_password:
        if "expected_updated_at" not in fields:
            raise HTTPException(409, "请先读取最新环境配置再确认清除登录设置")
    if payload.reset_target_settings:
        if not changed:
            raise HTTPException(400, "目标未变化，无需重置环境设置")
        if (payload.isolated or payload.allow_origins or payload.auth_mode != "none" or payload.auth_username
                or payload.auth_password or payload.login_url or payload.success_locator):
            raise HTTPException(400, "更换目标时不可沿用原登录、其他来源或沙箱授权，请保存后重新配置")
        ownership.reset_environment_target(env)
        return
    if changed and ownership.has_target_settings(env):
        raise HTTPException(409, "地址或项目已变化，请确认清除原登录配置、额外来源并关闭沙箱模式")
    auth = dict(env.auth_config or {})
    if payload.clear_saved_password:
        if payload.auth_password:
            raise HTTPException(400, "清除旧密码和填写新密码请选择一项")
        for key in ("password_encrypted", "password", "auth_password"):
            auth.pop(key, None)
        env.auth_config = {"mode":"none"} if "auth_mode" in fields and payload.auth_mode == "none" else auth
    elif auth.get("password_encrypted") and not payload.auth_password.strip():
        for field, key, default in (("auth_username", "username", ""), ("login_url", "login_url", ""),
                                    ("auth_mode", "mode", "none")):
            if field in fields and getattr(payload, field) != (auth.get(key) or default):
                raise HTTPException(409, "登录方式、用户名或登录页已变化，请填写新密码或确认清除旧密码")


def _apply_env_payload(env: E2EEnvironment, payload: EnvIn, *, partial: bool = False) -> None:
    """创建=全量；更新=只覆盖请求显式提交的字段（P2-04）。未提交字段保留原值。"""
    fields = payload.model_fields_set

    def submitted(name: str) -> bool:
        return not partial or name in fields

    if submitted("name"):
        env.name = payload.name
    if submitted("code"):
        env.code = payload.code
    if submitted("base_url"):
        env.base_url = payload.base_url
    if submitted("project_id"):
        env.project_id = payload.project_id
    if submitted("browser_config"):
        env.browser_config = payload.browser_config or {}
    if submitted("timeout_config"):
        env.timeout_config = payload.timeout_config or {}
    if submitted("allow_origins"):
        env.allow_origins = payload.allow_origins or []
    if submitted("isolated"):
        env.isolated = payload.isolated
    if submitted("enabled"):
        env.enabled = payload.enabled

    auth = dict(env.auth_config or {})
    if submitted("auth_mode"):
        auth["mode"] = payload.auth_mode
    if submitted("auth_username"):
        auth["username"] = payload.auth_username
    if submitted("login_url"):
        auth["login_url"] = payload.login_url
    if "success_locator" in fields:
        if payload.success_locator:
            auth["success_locator"] = payload.success_locator
        else:
            auth.pop("success_locator", None)
    elif not partial and payload.auth_mode == "form":
        auth.pop("success_locator", None)
    if payload.auth_password.strip():
        # 凭证加密落库（复用 crypto.py，与平台 API Key 同机制）；不回传、不落日志
        auth["password_encrypted"] = encrypt(payload.auth_password)
    env.auth_config = auth


class _ChoiceFilter(BaseModel):
    project_id: int | None = Field(default=None, ge=-1, le=2**63 - 1)
    ids: str | None = Field(default=None, max_length=4000)
    keyword: str | None = Field(default=None, max_length=255)
    enabled_only: bool = False
    page: int = Field(default=1, ge=1, le=1_000_000)
    size: int = Field(default=20, ge=1, le=200)


def _asset_match(keyword: str, id_column, *columns):
    term = keyword.strip()
    if term.startswith("#") and term[1:].isdecimal():
        return id_column == (coerce_scenario_ref_id(term[1:]) or -1)
    return or_(*(column.contains(term, autoescape=True) for column in columns))


def _choice_page(db: Session, model, options: _ChoiceFilter, *, extra=(), search=(), approved_only=False):
    """仅投影选择器所需字段。换页、精确回显均经过项目和软删过滤。"""
    columns = (model.id, model.project_id, model.name, model.enabled, *extra)
    query = db.query(*columns).filter(model.deleted_at.is_(None))
    query = _project_filter(query, model, options.project_id)
    if options.enabled_only or approved_only:
        query = query.filter(model.enabled.is_(True))
    if approved_only:
        query = query.filter(model.review_status == "approved")
    return _choice_results(query, model, options, model.name, *search)


def _choice_results(query, model, options: _ChoiceFilter, *search):
    if options.ids is not None:
        ids = [coerce_scenario_ref_id(raw) for raw in options.ids.split(",")]
        if len(ids) > 200 or None in ids:
            raise HTTPException(status_code=400, detail="请指定 1 至 200 个有效编号")
        query = query.filter(model.id.in_(set(ids)))
    if options.keyword and options.keyword.strip():
        query = query.filter(_asset_match(options.keyword, model.id, *search))
    total = query.with_entities(model.id).count()
    rows = query.order_by(model.id.desc()).offset((options.page - 1) * options.size).limit(options.size)
    return {"items": [row._asdict() for row in rows], "total": total, "page": options.page, "size": options.size}


@e2e_router.get("/requirements/choices", response_model=web.E2ERequirementChoicePage)
def requirement_choices(options: _ChoiceFilter = Depends(), db: Session = Depends(get_db)):
    if not options.project_id or options.project_id < 0:
        raise HTTPException(status_code=400, detail="请指定要关联需求的项目")
    _validate_payload_project(db, options.project_id)
    query = db.query(Requirement.id, Requirement.project_id, Requirement.title, Requirement.module_name).filter(
        Requirement.project_id == options.project_id, Requirement.stale.is_(False), Requirement.deleted_at.is_(None),
    )
    return _choice_results(query, Requirement, options, Requirement.title, Requirement.module_name)


@e2e_router.get("/scenarios/choices", response_model=web.E2EScenarioChoicePage)
def scenario_choices(options: _ChoiceFilter = Depends(), approved_only: bool = False, db: Session = Depends(get_db)):
    model = E2EScenario
    return _choice_page(db, model, options, approved_only=approved_only, search=(model.code, model.module),
                        extra=(model.code, model.module, model.current_version, model.review_status))


@e2e_router.get("/environments/choices", response_model=web.E2EEnvironmentChoicePage)
def environment_choices(options: _ChoiceFilter = Depends(), db: Session = Depends(get_db)):
    model = E2EEnvironment
    return _choice_page(db, model, options, search=(model.code, model.base_url),
                        extra=(model.code, model.base_url, model.isolated))


@e2e_router.get("/suites/choices", response_model=web.E2ESuiteChoicePage)
def suite_choices(options: _ChoiceFilter = Depends(), db: Session = Depends(get_db)):
    return _choice_page(db, E2ESuite, options, search=(E2ESuite.description,))



# ---------------------------------------------------------------- 环境管理（33 §9.1）


@e2e_router.get("/environments", response_model=web.E2EEnvironmentPage, response_model_exclude_unset=True)
def list_e2e_environments(
    project_id: int | None = None, keyword: str | None = None, page: int = 1, size: int = 20, db: Session = Depends(get_db)
):
    page, size = _paginate(page, size)
    query = db.query(E2EEnvironment).filter(E2EEnvironment.deleted_at.is_(None))
    query = _project_filter(query, E2EEnvironment, project_id)
    if keyword:
        query = query.filter(_asset_match(keyword, E2EEnvironment.id, E2EEnvironment.name, E2EEnvironment.code, E2EEnvironment.base_url))
    total = query.with_entities(E2EEnvironment.id).count()
    items = query.order_by(E2EEnvironment.id.desc()).offset((page - 1) * size).limit(size).all()
    return {"items": [_env_public(item) for item in items], "total": total, "page": page, "size": size}


@e2e_router.post("/environments", response_model=web.E2EEnvironment, response_model_exclude_unset=True)
def create_e2e_environment(payload: EnvIn, db: Session = Depends(get_db)):
    errors = validate_environment_targets(payload.base_url, payload.allow_origins)
    if errors:
        raise HTTPException(status_code=400, detail={"message": "网络目标校验失败", "errors": errors})
    env = E2EEnvironment(name=payload.name, code=payload.code, base_url=payload.base_url)
    _apply_env_payload(env, payload)
    _validate_payload_project(db, env.project_id)
    _ensure_code_free(db, E2EEnvironment, env.code, project_id=env.project_id)
    db.add(env)
    db.flush()
    audit_record(db, target_type="e2e_environment", target_id=env.id, action="create", after=_env_public(env), reviewer="ui")
    db.commit()
    return _env_public(env)


@e2e_router.get("/environments/{env_id}", response_model=web.E2EEnvironment, response_model_exclude_unset=True)
def get_e2e_environment(env_id: int, db: Session = Depends(get_db), project_id: _DetailProject = None):
    return _env_public(_linked_asset(db, E2EEnvironment, env_id, project_id, "环境"))


@e2e_router.put("/environments/{env_id}", response_model=web.E2EEnvironment, response_model_exclude_unset=True)
def update_e2e_environment(env_id: int, payload: EnvIn, db: Session = Depends(get_db)):
    errors = validate_environment_targets(payload.base_url, payload.allow_origins)
    if errors:
        raise HTTPException(status_code=400, detail={"message": "网络目标校验失败", "errors": errors})
    reserve_write(db)
    env = _env_or_404(db, env_id)
    _guard_edit(db, env, payload, "环境已变化，请重新打开，核对地址和沙箱设置后再保存")
    before = _env_public(env)
    _check_environment_change(env, payload)
    _apply_env_payload(env, payload, partial=True)
    _validate_payload_project(db, env.project_id)
    _ensure_code_free(db, E2EEnvironment, env.code, exclude_id=env.id, project_id=env.project_id)
    db.flush()
    audit_record(db, target_type="e2e_environment", target_id=env.id, action="edit", before=before, after=_env_public(env), reviewer="ui")
    db.commit()
    return _env_public(env)


@e2e_router.post("/environments/{env_id}/test-connection", response_model=web.E2EConnection, response_model_exclude_unset=True)
def test_e2e_environment_connection(env_id: int, db: Session = Depends(get_db)):
    """P2-11：轻量连通性检测（只读 GET，不保存、不执行写操作、不回显敏感信息）。"""
    env = _env_or_404(db, env_id)
    base_url = (env.base_url or "").strip()
    host = (urlparse(base_url).hostname or "").lower()
    try:
        validate_target(base_url, base_host=host, allow_hosts=[host], allow_private=False)
    except SecurityError as error:
        return {
            "ok": False,
            "category": "security_rejected",
            "status_code": None,
            "latency_ms": 0,
            "message": f"安全校验失败：{error}",
        }
    except Exception:  # noqa: BLE001
        return {
            "ok": False,
            "category": "security_rejected",
            "status_code": None,
            "latency_ms": 0,
            "message": "安全校验失败：Base URL 格式非法",
        }

    started = time.monotonic()
    try:
        # trust_env=False：目标探测不走系统代理（代理配置异常不应让检测 500，也不应绕过 allowlist）
        response = httpx.get(base_url, timeout=5.0, follow_redirects=False, trust_env=False)
        latency = int((time.monotonic() - started) * 1000)
        if 200 <= response.status_code < 300:
            return {
                "ok": True,
                "category": "ok",
                "status_code": response.status_code,
                "latency_ms": latency,
                "message": f"连接成功（HTTP {response.status_code}，{latency}ms）",
            }
        if 300 <= response.status_code < 400:
            return {
                "ok": False,
                "category": "redirect",
                "status_code": response.status_code,
                "latency_ms": latency,
                "message": f"目标返回重定向（HTTP {response.status_code}），未跟随；请确认 Base URL",
            }
        return {
            "ok": False,
            "category": "http_error",
            "status_code": response.status_code,
            "latency_ms": latency,
            "message": f"目标返回 HTTP {response.status_code}",
        }
    except httpx.InvalidURL:
        latency = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "category": "unreachable",
            "status_code": None,
            "latency_ms": latency,
            "message": "Base URL 格式非法",
        }
    except httpx.TimeoutException:
        latency = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "category": "timeout",
            "status_code": None,
            "latency_ms": latency,
            "message": "连接超时（5s）",
        }
    except httpx.HTTPError as error:
        latency = int((time.monotonic() - started) * 1000)
        return {
            "ok": False,
            "category": "unreachable",
            "status_code": None,
            "latency_ms": latency,
            "message": f"网络不可达：{type(error).__name__}",
        }


@e2e_router.delete("/environments/{env_id}", response_model=web.E2EDeleted, response_model_exclude_unset=True)
def delete_e2e_environment(env_id: int, db: Session = Depends(get_db)):
    env = _env_or_404(db, env_id)
    active = db.query(E2ERun).filter(E2ERun.environment_id == env.id, E2ERun.status.in_(ACTIVE_RUN_STATUSES)).first()
    if active:
        raise HTTPException(status_code=409, detail=f"环境存在进行中的执行任务（run #{active.id}），不能删除")
    env.deleted_at = datetime.now(timezone.utc)
    db.flush()
    audit_record(db, target_type="e2e_environment", target_id=env.id, action="delete", reviewer="ui")
    db.commit()
    return {"deleted": True, "id": env.id}


# ---------------------------------------------------------------- 场景管理（33 §9.2）


@e2e_router.get("/scenarios", response_model=web.E2EScenarioPage, response_model_exclude_unset=True)
def list_e2e_scenarios(
    project_id: int | None = None,
    module: str | None = None,
    review_status: str | None = None,
    enabled: bool | None = None,
    keyword: str | None = None,
    requirement_id: int | None = None,
    source_test_case_id: int | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    query = db.query(E2EScenario).filter(E2EScenario.deleted_at.is_(None))
    query = _project_filter(query, E2EScenario, project_id)
    if module:
        query = query.filter(E2EScenario.module == module)
    if review_status:
        query = query.filter(E2EScenario.review_status == review_status)
    if enabled is not None:
        query = query.filter(E2EScenario.enabled == enabled)
    if requirement_id is not None:
        query = query.filter(E2EScenario.requirement_id == requirement_id)
    if source_test_case_id is not None:
        query = query.filter(E2EScenario.source_test_case_id == source_test_case_id)
    if keyword:
        query = query.filter(_asset_match(keyword, E2EScenario.id, E2EScenario.name, E2EScenario.code, E2EScenario.module))
    total = query.with_entities(E2EScenario.id).count()
    items = query.order_by(E2EScenario.id.desc()).offset((page - 1) * size).limit(size).all()
    # 0032：批量取需求标题与软删状态（历史关联保留：软删需求仍可读原标题，标记「已删除」）
    requirement_ids = {item.requirement_id for item in items if item.requirement_id is not None}
    requirement_rows = {
        r.id: r for r in db.query(Requirement.id, Requirement.title, Requirement.deleted_at)
        .filter(Requirement.id.in_(requirement_ids))
    } if requirement_ids else {}
    case_ids = {item.source_test_case_id for item in items if item.source_test_case_id}
    point_ids = {item.source_test_point_id for item in items if item.source_test_point_id}
    case_rows = {
        row.id: row for row in db.query(TestCase.id, TestCase.name, TestCase.status).filter(TestCase.id.in_(case_ids))
    } if case_ids else {}
    point_rows = {
        row.id: row for row in db.query(TestPoint.id, TestPoint.title).filter(TestPoint.id.in_(point_ids))
    } if point_ids else {}
    rows = []
    for item in items:
        row = _scenario_public(item)
        row["readiness"] = _scenario_readiness(item)  # U4（47 号遗留）：就绪度预警
        if item.requirement_id:
            linked = requirement_rows.get(item.requirement_id)
            row["requirement_title"] = linked.title if linked else ""
            row["requirement_deleted"] = bool(linked is None or linked.deleted_at is not None)
        else:
            row["requirement_title"] = ""
            row["requirement_deleted"] = False
        source_case = case_rows.get(item.source_test_case_id)
        source_point = point_rows.get(item.source_test_point_id)
        row["source_test_case_title"] = source_case.name if source_case is not None else ""
        row["source_test_case_status"] = source_case.status if source_case is not None else ""
        row["source_test_point_title"] = source_point.title if source_point is not None else ""
        rows.append(row)
    return {"items": rows, "total": total, "page": page, "size": size}


@e2e_router.post("/scenarios", response_model=web.E2EScenario, response_model_exclude_unset=True)
def create_e2e_scenario(payload: ScenarioIn, db: Session = Depends(get_db)):
    scenario = _insert_scenario(payload, db)
    db.commit()
    return _scenario_public(scenario)


def _check_scenario_identity(payload: ScenarioIn) -> None:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="请填写场景名")
    if not payload.code.strip():
        raise HTTPException(status_code=400, detail="请填写场景编号")


def _insert_scenario(payload: ScenarioIn, db: Session) -> E2EScenario:
    _check_scenario_identity(payload)
    _check_steps(payload.steps, payload.cleanup_steps)
    if payload.schema_version not in SCHEMA_VERSIONS:
        raise HTTPException(status_code=400, detail=f"场景 DSL 版本不支持: {payload.schema_version}（当前支持 {SCHEMA_VERSIONS}）")
    _check_suggested_mode(payload.suggested_mode)
    _validate_payload_project(db, payload.project_id)
    _validate_requirement_link(db, payload.requirement_id, payload.project_id)
    _ensure_code_free(db, E2EScenario, payload.code, project_id=payload.project_id)
    scenario = E2EScenario(
        project_id=payload.project_id,
        module=payload.module,
        name=payload.name,
        code=payload.code,
        description=payload.description,
        priority=payload.priority,
        preconditions=payload.preconditions,
        steps=payload.steps,
        cleanup_steps=payload.cleanup_steps,
        source=payload.source,
        requires_write=_check_requires_write(payload.steps, payload.requires_write, payload.cleanup_steps),
        enabled=payload.enabled,
        requirement_id=payload.requirement_id,
        schema_version=payload.schema_version,
        suggested_mode=payload.suggested_mode,
    )
    if payload.source == "ai":
        case_draft_service.initialize_ai_source(db, scenario)
    db.add(scenario)
    db.flush()
    db.add(E2EScenarioVersion(scenario_id=scenario.id, version=1, snapshot=web_scenario(scenario), change_source=payload.source))
    db.flush()
    audit_record(db, target_type="e2e_scenario", target_id=scenario.id, action="create", after=_scenario_public(scenario), reviewer="ui")
    return scenario


@e2e_router.get("/scenarios/{scenario_id}", response_model=web.E2EScenario, response_model_exclude_unset=True)
def get_e2e_scenario(scenario_id: int, db: Session = Depends(get_db), project_id: _DetailProject = None):
    return _scenario_public(_linked_asset(db, E2EScenario, scenario_id, project_id, "场景"))


@e2e_router.put("/scenarios/{scenario_id}", response_model=web.E2EScenario, response_model_exclude_unset=True)
def update_e2e_scenario(scenario_id: int, payload: ScenarioIn, db: Session = Depends(get_db)):
    reserve_write(db)
    scenario = _scenario_or_404(db, scenario_id)
    payload.check_revision(scenario)
    _check_scenario_identity(payload)
    fields = payload.model_fields_set
    if "steps" in fields or "cleanup_steps" in fields:
        _check_steps(payload.steps if "steps" in fields else scenario.steps,
                     payload.cleanup_steps if "cleanup_steps" in fields else scenario.cleanup_steps)
    before = _scenario_public(scenario)
    was_approved = scenario.review_status == "approved"
    old_steps = fingerprint_build({"steps": scenario.steps or []})
    old_cleanup = fingerprint_build({"steps": scenario.cleanup_steps or []})

    # P2-04：只覆盖显式提交的字段；未提交的 project/preconditions/enabled/steps 保留原值。
    for attr in (
        "project_id", "module", "name", "code", "description", "priority",
        "preconditions", "steps", "cleanup_steps", "enabled", "requirement_id",
        "suggested_mode",
    ):
        if attr in fields:
            setattr(scenario, attr, getattr(payload, attr))

    _validate_payload_project(db, scenario.project_id)
    _validate_requirement_link(db, scenario.requirement_id, scenario.project_id)
    if "suggested_mode" in fields:
        _check_suggested_mode(scenario.suggested_mode)
    _ensure_code_free(db, E2EScenario, scenario.code, exclude_id=scenario.id, project_id=scenario.project_id)

    detected = compute_requires_write(scenario.steps or []) or compute_requires_write(scenario.cleanup_steps or [])
    # P0-04：写操作判定只升不降。客户端 true 可升；传了 steps 也只能在原有 True
    # 之上叠加服务端启发式，绝不把历史 True 覆盖成 False（否则编辑保存即可绕过隔离门禁）。
    if "requires_write" in fields and payload.requires_write is True:
        scenario.requires_write = True
    else:
        scenario.requires_write = bool(scenario.requires_write or detected)

    if scenario.source == "ai":
        case_draft_service.initialize_ai_source(db, scenario)
        case_draft_service.update_step_sources_on_edit(scenario)
        new_steps = fingerprint_build({"steps": scenario.steps or []})
        new_cleanup = fingerprint_build({"steps": scenario.cleanup_steps or []})
        meta = dict(scenario.source_meta or {})
        verification = meta.get("verification") or {}
        if new_steps != old_steps:
            for dim in ("locator", "assertion", "navigation"):
                if isinstance(verification.get(dim), dict) and verification[dim].get("state") in ("acknowledged", "verified"):
                    verification[dim]["state"] = "unverified"
        if new_cleanup != old_cleanup:
            if isinstance(verification.get("cleanup"), dict) and verification["cleanup"].get("state") not in ("incomplete", "not_applicable"):
                verification["cleanup"]["state"] = "unverified"
            if scenario.cleanup_steps:
                meta["cleanup_origin"] = "human"
        meta["verification"] = verification
        scenario.source_meta = meta
    if was_approved:
        # 33 状态机：Approved → Edit → 新版本 Draft
        scenario.current_version = (scenario.current_version or 1) + 1
        scenario.review_status = "draft"
        db.add(
            E2EScenarioVersion(
                scenario_id=scenario.id,
                version=scenario.current_version,
                snapshot=web_scenario(scenario),
                change_source="manual",
            )
        )
    db.flush()
    audit_record(
        db,
        target_type="e2e_scenario",
        target_id=scenario.id,
        action="edit",
        before=before,
        after=_scenario_public(scenario),
        reviewer="ui",
    )
    db.commit()
    return _scenario_public(scenario)


@e2e_router.delete("/scenarios/{scenario_id}", response_model=web.E2EDeleted, response_model_exclude_unset=True)
def delete_e2e_scenario(scenario_id: int, db: Session = Depends(get_db)):
    scenario = _scenario_or_404(db, scenario_id)
    blockers = suite_blockers(db, [scenario.id])
    if blockers:
        raise HTTPException(status_code=409, detail=f"场景被套件「{blockers[0]['suite_name']}」引用，不能删除")
    scenario.deleted_at = datetime.now(timezone.utc)
    db.flush()
    audit_record(db, target_type="e2e_scenario", target_id=scenario.id, action="delete", reviewer="ui")
    db.commit()
    return {"deleted": True, "id": scenario.id}


@e2e_router.post("/scenarios/{scenario_id}/approve", response_model=web.E2EScenario, response_model_exclude_unset=True)
def approve_e2e_scenario(scenario_id: int, payload: ReviewIn, db: Session = Depends(get_db)):
    reserve_write(db)
    scenario = _scenario_or_404(db, scenario_id)
    payload.check_revision(scenario)
    already = scenario.review_status == "approved"
    _check_steps(scenario.steps or [], scenario.cleanup_steps)
    # R1 P1-02 A 方案：审核时重新跑服务端启发式；与落库口径不一致则拒绝，不静默改历史数据。
    heuristic = compute_requires_write(scenario.steps or []) or compute_requires_write(scenario.cleanup_steps or [])
    if heuristic and not scenario.requires_write:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "REQUIRES_WRITE_MISMATCH",
                "message": "写操作判定与服务端规则不一致",
                "errors": [
                    f"场景「{scenario.name}」包含写操作步骤，但记录为只读；"
                    "请重新保存场景（服务端会按当前规则升为写操作）并配置清理步骤后再审核"
                ],
            },
        )
    effective_requires_write = bool(scenario.requires_write or heuristic)
    quality_errors = validate_scenario_quality(scenario.steps or [], effective_requires_write, scenario.cleanup_steps)
    if quality_errors:
        raise HTTPException(
            status_code=400,
            detail={"code": "QUALITY_INCOMPLETE", "message": "断言/清理完整性校验失败", "errors": quality_errors},
        )
    gate = case_draft_service.approve_gate(db, scenario, payload.acks, payload.reason)
    if gate["errors"]:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "APPROVE_GATE_FAILED",
                "message": "场景未满足审核门禁",
                "errors": gate["errors"],
            },
        )
    if already and not gate["reconfirm"]:
        raise HTTPException(status_code=409, detail="场景已审核通过")
    before = _scenario_public(scenario)
    scenario.review_status = "approved"
    case_draft_service.apply_approve_meta(db, scenario)
    db.flush()
    audit_record(
        db,
        target_type="e2e_scenario",
        target_id=scenario.id,
        action="reconfirm_source" if already else "approve",
        before=before,
        after={**_scenario_public(scenario), "_acks": payload.acks or {}, "_reason": payload.reason},
        reviewer="ui",
        reason=payload.reason,
    )
    db.commit()
    return _scenario_public(scenario)


@e2e_router.post("/scenarios/{scenario_id}/reject", response_model=web.E2EScenario, response_model_exclude_unset=True)
def reject_e2e_scenario(scenario_id: int, payload: ReviewIn, db: Session = Depends(get_db)):
    reserve_write(db)
    scenario = _scenario_or_404(db, scenario_id)
    payload.check_revision(scenario)
    before = _scenario_public(scenario)
    scenario.review_status = "draft"
    db.flush()
    audit_record(db, target_type="e2e_scenario", target_id=scenario.id, action="reject", before=before, after=_scenario_public(scenario), reviewer="ui", reason=payload.reason)
    db.commit()
    return _scenario_public(scenario)


@e2e_router.post("/scenarios/bulk-review", response_model=web.E2EBulkReview, response_model_exclude_unset=True)
def bulk_review_e2e_scenarios(payload: ScenarioBulkReviewIn, db: Session = Depends(get_db)):
    """T2（47 号遗留）：多选批量通过/驳回。dry_run=true 预演（不落库）返回 affected 与逐条 skipped 明细；
    执行时与单条 approve 同口径门禁（写判定一致 + 断言完整性），门禁不通过逐条跳过并披露，不整批失败。"""
    if payload.action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 只支持 approve / reject")
    ids = list(dict.fromkeys(payload.ids or []))
    if not ids or len(ids) > 200:
        raise HTTPException(status_code=400, detail="ids 必须为 1..200 个场景 ID")
    if not payload.dry_run:
        reserve_write(db)
    scenarios = db.query(E2EScenario).filter(E2EScenario.id.in_(ids), E2EScenario.deleted_at.is_(None)).all()
    by_id = {s.id: s for s in scenarios}
    changed = HTTPException(status_code=409, detail="所选场景或审核条件已变化，本次未修改任何场景，请刷新列表后重新核对")
    if payload.expected_revisions is not None:
        expected = {item.id: (item.version, item.updated_at) for item in payload.expected_revisions}
        actual = {s.id: (s.current_version, s.updated_at.isoformat() if s.updated_at else None) for s in scenarios}
        if len(payload.expected_revisions) != len(ids) or set(expected) != set(ids) or actual != expected:
            raise changed
        if not payload.dry_run and not payload.preview_key:
            raise changed
    affected: list[int] = []
    skipped: list[dict] = []
    for scenario_id in ids:
        scenario = by_id.get(scenario_id)
        if scenario is None:
            skipped.append({"id": scenario_id, "reason": "场景不存在或已删除"})
            continue
        if payload.action == "approve":
            if scenario.review_status == "approved":
                skipped.append({"id": scenario_id, "code": scenario.code, "reason": "已通过审核"})
                continue
            structure = validate_scenario_structure(scenario.steps, scenario.cleanup_steps)
            if structure:
                skipped.append({"id": scenario_id, "code": scenario.code, "reason": "；".join(structure)})
                continue
            # 与单条 approve 同口径（R1 P1-02 + 断言完整性门禁）；批量场景跳过并披露，不整批 400
            heuristic = compute_requires_write(scenario.steps or []) or compute_requires_write(scenario.cleanup_steps or [])
            if heuristic and not scenario.requires_write:
                skipped.append({"id": scenario_id, "code": scenario.code, "reason": "写操作判定与服务端规则不一致，请先重新保存场景"})
                continue
            quality_errors = validate_scenario_quality(
                scenario.steps or [], bool(scenario.requires_write or heuristic), scenario.cleanup_steps
            )
            if quality_errors:
                skipped.append({"id": scenario_id, "code": scenario.code, "reason": "；".join(quality_errors)})
                continue
            if case_draft_service.is_ai_scenario(scenario):
                gate = case_draft_service.approve_gate(db, scenario, {}, payload.reason)
                if gate["errors"]:
                    skipped.append({"id": scenario_id, "code": scenario.code, "reason": "AI 场景需逐条确认验证项/来源链，不能批量通过"})
                    continue
        elif scenario.review_status == "draft":
            skipped.append({"id": scenario_id, "code": scenario.code, "reason": "已是草稿状态"})
            continue
        affected.append(scenario_id)
    if payload.dry_run or payload.preview_key is not None:
        # 包括预演时跳过的项目，防止确认时自动把刚满足条件的场景一并审核。
        key = fingerprint_build({
            "ids": ids, "action": payload.action, "affected": affected, "skipped": skipped,
            "scenes": [
                (sid, row.current_version, row.updated_at, row.review_status, web_scenario(row))
                for sid in ids if (row := by_id.get(sid)) is not None
            ],
        })
        if payload.dry_run:
            return {"dry_run": True, "total": len(ids), "affected": affected, "skipped": skipped, "preview_key": key}
        if key != payload.preview_key:
            raise changed
    for scenario_id in affected:
        scenario = by_id[scenario_id]
        before = _scenario_public(scenario)
        scenario.review_status = "approved" if payload.action == "approve" else "draft"
        if payload.action == "approve" and case_draft_service.is_ai_scenario(scenario):
            case_draft_service.apply_approve_meta(db, scenario)
        audit_record(
            db, target_type="e2e_scenario", target_id=scenario.id, action=payload.action,
            before=before, after=_scenario_public(scenario), reviewer=payload.reviewer, reason=payload.reason,
        )
    db.commit()
    return {"total": len(ids), "affected": affected, "skipped": skipped}


@e2e_router.post("/scenarios/{scenario_id}/clone", response_model=web.E2EScenario, response_model_exclude_unset=True)
def clone_e2e_scenario(scenario_id: int, db: Session = Depends(get_db)):
    scenario = _scenario_or_404(db, scenario_id)
    stamp = datetime.now(timezone.utc).strftime("%H%M%S")
    code = f"{scenario.code}-copy-{stamp}"
    _ensure_code_free(db, E2EScenario, code, project_id=scenario.project_id)
    cloned = E2EScenario(
        project_id=scenario.project_id,
        module=scenario.module,
        name=f"{scenario.name}（副本）",
        code=code,
        description=scenario.description,
        priority=scenario.priority,
        preconditions=scenario.preconditions or [],
        steps=scenario.steps or [],
        cleanup_steps=scenario.cleanup_steps or [],
        source="manual",
        requires_write=scenario.requires_write,
        enabled=scenario.enabled,
        requirement_id=scenario.requirement_id,
    )
    db.add(cloned)
    db.flush()
    db.add(E2EScenarioVersion(scenario_id=cloned.id, version=1, snapshot=web_scenario(cloned), change_source="clone"))
    db.flush()
    audit_record(db, target_type="e2e_scenario", target_id=cloned.id, action="create", after=_scenario_public(cloned), reviewer="ui", reason=f"clone from #{scenario.id}")
    db.commit()
    return _scenario_public(cloned)


@e2e_router.get("/scenarios/{scenario_id}/history", response_model=web.E2EHistory, response_model_exclude_unset=True)
def scenario_history(scenario_id: int, db: Session = Depends(get_db)):
    scenario = _scenario_or_404(db, scenario_id)
    versions = (
        db.query(E2EScenarioVersion)
        .filter(E2EScenarioVersion.scenario_id == scenario.id)
        .order_by(E2EScenarioVersion.version.desc())
        .all()
    )
    return {
        "scenario_id": scenario.id,
        "current_version": scenario.current_version,
        "items": [
            {
                "id": item.id,
                "version": item.version,
                "snapshot": item.snapshot or {},
                "change_source": item.change_source,
                "reason": item.reason,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in versions
        ],
    }


def _draft_rules(db: Session, requirement: Requirement) -> list[BusinessRule]:
    return (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement.id, BusinessRule.stale.is_(False))
        .order_by(BusinessRule.id)
        .limit(10)
        .all()
    )


def _draft_key(requirement: Requirement, rules: list[BusinessRule], env: E2EEnvironment | None, draft: dict) -> str:
    """仅用生成依据及完整预览检查内容漂移。不要把环境凭据放入预览。"""
    return fingerprint_build({
        "requirement": [requirement.id, requirement.project_id, requirement.title, requirement.module_name,
                        requirement.description, requirement.priority, requirement.preconditions, requirement.stale],
        "rules": [(r.id, r.name, r.description) for r in rules],
        "environment": [env.id, env.project_id, env.updated_at, env.enabled, (env.auth_config or {}).get("mode")]
                       if env else None,
        "draft": draft,
    })


class DraftGenIn(BaseModel):
    requirement_id: int


@e2e_router.post("/ai/generate-draft", response_model=web.E2EDraftResult, response_model_exclude_unset=True)
def generate_e2e_draft(payload: DraftGenIn, db: Session = Depends(get_db)):
    """需求 → E2E 场景草稿框架（半自动）。只返回 Draft 素材，不落库、不审核、不执行。"""
    from app.e2e.ai import generate_draft

    requirement = db.get(Requirement, payload.requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="需求不存在")
    rules = _draft_rules(db, requirement)
    result = generate_draft(requirement, rules)
    result["requirement_id"] = requirement.id
    # 43 号 P3.1：草稿回填需求所属项目，导入时自动继承归属
    result["project_id"] = requirement.project_id
    result["code"] = f"AI-{requirement.id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    result["preview_key"] = _draft_key(requirement, rules, None, result)
    return result


class ChainDraftIn(BaseModel):
    requirement_id: int
    environment_id: int | None = None


@e2e_router.post("/ai/generate-chain-draft", response_model=web.E2EChainDraftResult, response_model_exclude_unset=True)
def generate_e2e_chain_draft(payload: ChainDraftIn, db: Session = Depends(get_db)):
    """需求 → 业务链三件套草稿（前置/主体/清理）。只返回素材，不落库、不审核、不执行。"""
    from app.e2e.ai import generate_chain_draft

    requirement = db.get(Requirement, payload.requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        raise HTTPException(status_code=404, detail="需求不存在")
    login_env = False
    env = None
    if payload.environment_id is not None:
        env = db.get(E2EEnvironment, payload.environment_id)
        if env is None or env.deleted_at is not None:
            raise HTTPException(status_code=404, detail="环境不存在")
        # 43 号 P3.2：AI 业务链的环境必须与需求同项目（否则生成的链落地即跨项目）
        if env.project_id is not None and requirement.project_id is not None and env.project_id != requirement.project_id:
            env_name = _project_names(db, {env.project_id, requirement.project_id})
            raise HTTPException(
                status_code=400,
                detail=(
                    f"环境属于项目「{env_name.get(env.project_id, '未知')}」，与需求所属项目"
                    f"「{env_name.get(requirement.project_id, '未知')}」不一致，不能生成业务链草稿"
                ),
            )
        login_env = bool((env.auth_config or {}).get("mode") == "form")
    rules = _draft_rules(db, requirement)
    result = generate_chain_draft(requirement, rules, login_env)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S%f")
    result["environment_id"] = payload.environment_id
    result["requirement_id"] = requirement.id
    # 43 号 P3.2：链三件套继承需求所属项目
    result["project_id"] = requirement.project_id
    result["codes"] = {
        key: f"AI-{requirement.id}-{stamp}-{key}"
        for key in ("setup", "main", "teardown")
    }
    result["preview_key"] = _draft_key(requirement, rules, env, result)
    return result


class DraftImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["scenario", "chain"]
    project_id: int = Field(gt=0)
    requirement_id: int = Field(gt=0)
    environment_id: int | None = Field(default=None, gt=0)
    draft: web.E2EDraftResult | web.E2EChainDraftResult


def _check_draft_origin(db: Session, payload: DraftImportIn) -> None:
    draft = payload.draft
    chain = isinstance(draft, web.E2EChainDraftResult)
    changed = HTTPException(status_code=409, detail="所选项目、需求、规则、环境或草稿已变化，请重新生成后核对")
    if (chain != (payload.kind == "chain") or draft.project_id != payload.project_id
            or draft.requirement_id != payload.requirement_id
            or (draft.environment_id if chain else None) != payload.environment_id):
        raise changed
    _validate_payload_project(db, payload.project_id)
    req = db.get(Requirement, payload.requirement_id)
    if not req or req.deleted_at or req.stale or req.project_id != payload.project_id:
        raise changed
    env = None
    if payload.environment_id:
        env = db.get(E2EEnvironment, payload.environment_id)
        if not env or env.deleted_at or not env.enabled or env.project_id != payload.project_id:
            raise changed
    data = draft.model_dump(mode="json", exclude_unset=True, exclude={"preview_key"})
    if draft.preview_key != _draft_key(req, _draft_rules(db, req), env, data):
        raise changed


@e2e_router.post("/ai/import-draft", response_model=web.E2EDraftSaved, response_model_exclude_unset=True)
def import_e2e_draft(payload: DraftImportIn, db: Session = Depends(get_db)):
    """一次只保存刚核对过的一份预览，场景、版本、审核记录和业务链一起提交。"""
    draft = payload.draft
    if isinstance(draft, web.E2EChainDraftResult):
        parts = [(key, getattr(draft, key), getattr(draft.codes, key)) for key in ("setup", "main", "teardown")
                 if getattr(draft, key) is not None]
    else:
        parts = [("main", draft, draft.code)]

    with db.begin():
        reserve_write(db)
        _check_draft_origin(db, payload)
        codes = [code for _, _, code in parts]
        if db.query(E2EScenario.id).filter(
            E2EScenario.project_id == payload.project_id, E2EScenario.deleted_at.is_(None),
            E2EScenario.code.in_(codes),
        ).first():
            raise HTTPException(status_code=409, detail="草稿已导入或标识已占用，请先查看已有场景或重新生成")
        refs = {}
        for phase, part, code in parts:
            steps = [step.model_dump(exclude_unset=True) for step in part.steps]
            cleanup = [step.model_dump(exclude_unset=True) for step in part.cleanup_steps]
            if cleanup:
                _check_steps(cleanup)
            scenario = _insert_scenario(ScenarioIn(
                project_id=payload.project_id, requirement_id=payload.requirement_id, source="ai",
                name=part.name, code=code, module=part.module, description=part.description, priority=part.priority,
                steps=steps, cleanup_steps=cleanup, requires_write=part.requires_write,
            ), db)
            refs[phase] = [{"scenario_id": scenario.id, "version": scenario.current_version}]
        suite_id = None
        if isinstance(draft, web.E2EChainDraftResult):
            suite_id = _insert_suite(SuiteIn(
                project_id=payload.project_id, name=f"{draft.main.name}（链草稿）",
                setup_refs=refs.get("setup", []), scenario_refs=refs["main"], teardown_refs=refs.get("teardown", []),
                config={"flow": {"reuse_session": bool(draft.login_supported and draft.setup)}},
            ), db).id
        return {"project_id": payload.project_id, "requirement_id": payload.requirement_id,
                "scenario_ids": [items[0]["scenario_id"] for items in refs.values()], "suite_id": suite_id}



# ---------------------------------------------------------------- 方案 57：功能用例 → 场景草稿


class CaseDraftPreviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_case_id: int
    environment_id: int | None = None


class CaseDraftImportItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    test_case_id: int
    expected_version: int
    expected_content_hash: str


class CaseDraftImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CaseDraftImportItem]
    wait: bool = False


def _draft_http(error: Exception) -> HTTPException:
    code = getattr(error, "code", "DRAFT_FAILED")
    message = getattr(error, "message", str(error))
    status = 404 if code == "TESTCASE_NOT_FOUND" else 409 if code in {
        "TESTCASE_NOT_APPROVED", "TESTCASE_STALE", "SOURCE_INVALID", "SOURCE_CHANGED",
        "ALREADY_GENERATED", "SOURCE_DELETED", "SOURCE_OUTDATED",
    } else 400
    return HTTPException(status_code=status, detail={"code": code, "message": message})


@e2e_router.post("/ai/testcase-draft", response_model=web.CaseDraftPreview, response_model_exclude_unset=True)
def preview_case_draft(payload: CaseDraftPreviewIn, db: Session = Depends(get_db)):
    """已审核功能用例 → 场景草稿预览。只读，不落库、不审核、不执行。"""
    case = db.get(TestCase, payload.test_case_id)
    if case is None or case.deleted_at is not None:
        raise _draft_http(case_draft_service.DraftError("TESTCASE_NOT_FOUND", "功能用例不存在或已删除"))
    try:
        case_draft_service.validate_case_for_conversion(db, case)
        env = None
        if payload.environment_id is not None:
            env = db.get(E2EEnvironment, payload.environment_id)
            if env is None or env.deleted_at is not None:
                raise HTTPException(status_code=404, detail="环境不存在")
            project_id = case_draft_service._effective_project(db, case)
            if env.project_id is not None and project_id is not None and env.project_id != project_id:
                raise HTTPException(status_code=400, detail="环境与功能用例不属于同一项目，不能用于 URL 校验")
        result = case_draft_service.generate_case_draft(db, case, env)
    except case_draft_service.DraftError as error:
        raise _draft_http(error) from error
    existing = (
        db.query(E2EScenario)
        .filter(
            E2EScenario.source_type == "testcase_ai",
            E2EScenario.source_test_case_id == case.id,
            E2EScenario.deleted_at.is_(None),
        )
        .first()
    )
    result["existing_scenario_id"] = existing.id if existing else None
    return result


@e2e_router.post("/ai/testcase-drafts/import", response_model=web.E2EImportJob | web.E2EImportResult, response_model_exclude_unset=True)
def import_case_drafts(payload: CaseDraftImportIn, db: Session = Depends(get_db)):
    """批量导入为草稿（≤20，同项目）；只写 draft，不 approve、不执行。"""
    if not payload.items:
        raise HTTPException(status_code=400, detail={"code": "ITEMS_REQUIRED", "message": "至少选择 1 个功能用例"})
    if len(payload.items) > 20:
        raise HTTPException(status_code=400, detail={"code": "TOO_MANY_ITEMS", "message": "一次最多导入 20 个功能用例"})
    ids = [item.test_case_id for item in payload.items]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail={"code": "DUPLICATE_ITEMS", "message": "导入列表存在重复用例"})
    projects: set[int | None] = set()
    errors: list[dict] = []
    for item in payload.items:
        case = db.get(TestCase, item.test_case_id)
        try:
            case_draft_service.validate_case_for_conversion(db, case)
        except case_draft_service.DraftError as error:
            errors.append({"test_case_id": item.test_case_id, "reason": error.code, "message": error.message})
            continue
        if case.version != item.expected_version or case_draft_service.case_content_hash(case) != item.expected_content_hash:
            errors.append({"test_case_id": item.test_case_id, "reason": "SOURCE_CHANGED", "message": "来源用例版本/内容已变化，请重新预览"})
            continue
        projects.add(case_draft_service._effective_project(db, case))
    if errors:
        code = "SOURCE_CHANGED" if any(item["reason"] == "SOURCE_CHANGED" for item in errors) else "INVALID_ITEMS"
        status = 409 if code == "SOURCE_CHANGED" else 400
        raise HTTPException(status_code=status, detail={"code": code, "message": "部分用例不满足导入条件", "items": errors})
    if None in projects:
        raise HTTPException(status_code=400, detail={"code": "PROJECT_REQUIRED", "message": "存在无法推导项目归属的用例，请先补充项目"})
    if len(projects) > 1:
        raise HTTPException(status_code=400, detail={"code": "MIXED_PROJECTS", "message": "批量导入只支持同一项目的功能用例"})
    project_id = next(iter(projects))
    project_assets.validate_project_ref(db, project_id)
    if job_governance.running_job_count(db) >= settings.background_job_max_concurrency:
        raise HTTPException(status_code=429, detail=f"后台任务并发已达上限（{settings.background_job_max_concurrency}），请等待现有任务完成后再发起")
    items = [item.model_dump() for item in payload.items]
    fingerprint = fingerprint_build({"type": "e2e_case_draft", "items": sorted(items, key=lambda item: item["test_case_id"])})
    job, created = job_governance.create_job(
        db,
        job_type="e2e_case_draft",
        params={"items": items, "project_id": project_id},
        resource_type="project",
        resource_id=project_id,
        input_fingerprint=fingerprint,
        prompt_version=get_prompt_version(),
    )
    if payload.wait and not created:
        return {"job_id": job.id, "status": job.status, "result": job.result or {}, "reused": True}
    if payload.wait:
        case_draft_service.run_case_draft_sync(db, job.id, items)
        db.refresh(job)
        return {"job_id": job.id, "status": job.status, "result": job.result or {}, "reused": False}
    if created:
        from app.api.routes import _spawn_runner

        _spawn_runner(job, db)
    return {"job_id": job.id, "type": "e2e_case_draft", "status": job.status, "total": len(items), "reused": not created}


class ProbeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    environment_id: int
    url: str | None = None


@e2e_router.post("/scenarios/{scenario_id}/probe", response_model=web.E2EProbeResult, response_model_exclude_unset=True)
def probe_e2e_scenario(scenario_id: int, payload: ProbeIn, db: Session = Depends(get_db)):
    """页面探测 + 单定位器验证（只读，不执行场景、不改 steps）。"""
    scenario = _scenario_or_404(db, scenario_id)
    env = db.get(E2EEnvironment, payload.environment_id)
    if env is None or env.deleted_at is not None:
        raise HTTPException(status_code=404, detail="环境不存在")
    if not env.enabled:
        raise HTTPException(status_code=400, detail="环境已停用，不能探测")
    if env.project_id is not None and scenario.project_id is not None and env.project_id != scenario.project_id:
        raise HTTPException(status_code=400, detail="环境与场景不属于同一项目，不能探测")
    try:
        return probe_service.probe_scenario(db, scenario, env, payload.url)
    except probe_service.ProbeError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error


@e2e_router.get("/scenarios/{scenario_id}/locator-checks", response_model=web.E2ELocatorHistory, response_model_exclude_unset=True)
def list_locator_checks(scenario_id: int, limit: int = 50, db: Session = Depends(get_db)):
    _scenario_or_404(db, scenario_id)
    rows = (
        db.query(E2ELocatorCheck)
        .filter(E2ELocatorCheck.scenario_id == scenario_id)
        .order_by(E2ELocatorCheck.checked_at.desc(), E2ELocatorCheck.id.desc())
        .limit(min(max(1, limit), 200))
        .all()
    )
    return {
        "scenario_id": scenario_id,
        "items": [
            {
                "id": item.id,
                "phase": item.phase,
                "step_index": item.step_index,
                "action": item.action,
                "locator": item.locator,
                "status": item.status,
                "match_count": item.match_count,
                "page_url": item.page_url,
                "page_title": item.page_title,
                "screenshot_path": item.screenshot_path,
                "dom_excerpt": item.dom_excerpt,
                "detail": item.detail,
                "checked_at": item.checked_at.isoformat() if item.checked_at else None,
            }
            for item in rows
        ],
    }


@e2e_router.post("/scenarios/validate", response_model=web.E2EValidation, response_model_exclude_unset=True)
def validate_scenario_payload(payload: ScenarioValidateIn):
    requires_write = _check_requires_write(payload.steps, payload.requires_write, payload.cleanup_steps)
    errors = validate_scenario_structure(payload.steps, payload.cleanup_steps)
    errors += validate_scenario_quality(payload.steps, requires_write, payload.cleanup_steps)
    return {
        "valid": not errors,
        "errors": errors,
        "requires_write": requires_write,
        "requires_isolation": bool(
            requires_write
            or compute_requires_isolation(payload.steps)
            or compute_requires_isolation(payload.cleanup_steps or [])
        ),
    }


# ---------------------------------------------------------------- 套件管理（33 §9.3）


def _validate_suite_refs(scenarios: dict, refs: list[dict], project_id: int | None, project_names: dict[int, str]) -> list[str]:
    """43 号 P4.1：保存时校验引用场景存在、未软删、与套件同项目；错误逐条列出。"""
    errors: list[str] = []
    seen: set[int] = set()
    for ref in refs or []:
        sid = coerce_scenario_ref_id((ref or {}).get("scenario_id"))
        if not sid:
            errors.append("存在缺少 scenario_id 的引用条目")
            continue
        if sid in seen:
            errors.append(f"场景 #{sid} 被重复引用")
            continue
        seen.add(sid)
        scenario = scenarios.get(sid)
        if scenario is None:
            errors.append(f"引用的场景 #{sid} 不存在或已删除")
            continue
        if project_id is not None and scenario.project_id != project_id:
            errors.append(
                f"场景「{scenario.name}」（#{sid}）属于项目"
                f"「{project_names.get(scenario.project_id, '未知')}」，与套件所属项目"
                f"「{project_names.get(project_id, '未知')}」不一致"
            )
    return errors


def _check_suite_refs_consistency(db: Session, refs_all: list[list[dict]], suite_project_id: int | None) -> None:
    """43 号 P4.1：保存套件时整体校验三阶段引用；不一致给出逐条错误。"""
    involved: set[int] = set()
    for refs in refs_all:
        for ref in refs or []:
            sid = coerce_scenario_ref_id((ref or {}).get("scenario_id"))
            if sid:
                involved.add(sid)
    scenarios = {}
    ids = sorted(involved)
    for offset in range(0, len(ids), 500):
        rows = db.query(E2EScenario.id, E2EScenario.name, E2EScenario.project_id).filter(
            E2EScenario.id.in_(ids[offset:offset+500]), E2EScenario.deleted_at.is_(None),
        )
        scenarios.update((row.id, row) for row in rows)
    project_ids = {row.project_id for row in scenarios.values() if row.project_id is not None}
    project_names = {}
    if suite_project_id is not None and project_ids != {suite_project_id}:
        project_names = _project_names(db, project_ids | {suite_project_id})
    errors: list[str] = []
    for refs in refs_all:
        errors.extend(_validate_suite_refs(scenarios, refs, suite_project_id, project_names))
    if errors:
        raise HTTPException(status_code=400, detail={"message": "套件引用校验失败", "errors": errors})


@e2e_router.get("/suites", response_model=web.E2ESuitePage, response_model_exclude_unset=True)
def list_e2e_suites(
    project_id: int | None = None, keyword: str | None = None, page: int = 1, size: int = 20, db: Session = Depends(get_db)
):
    page, size = _paginate(page, size)
    query = db.query(E2ESuite).filter(E2ESuite.deleted_at.is_(None))
    query = _project_filter(query, E2ESuite, project_id)
    if keyword:
        query = query.filter(_asset_match(keyword, E2ESuite.id, E2ESuite.name, E2ESuite.description))
    total = query.with_entities(E2ESuite.id).count()
    items = query.order_by(E2ESuite.id.desc()).offset((page - 1) * size).limit(size).all()
    return {
        "items": [
            {
                "id": item.id,
                "project_id": item.project_id,
                "name": item.name,
                "description": item.description,
                "scenario_refs": item.scenario_refs or [],
                "setup_refs": item.setup_refs or [],
                "teardown_refs": item.teardown_refs or [],
                "config": item.config or {},
                "enabled": item.enabled,
                "created_at": item.created_at.isoformat() if item.created_at else None,
                "updated_at": item.updated_at.isoformat() if item.updated_at else None,
            }
            for item in items
        ],
        "total": total,
        "page": page,
        "size": size,
    }


@e2e_router.get("/suites/{suite_id}/trend", response_model=web.E2ETrend, response_model_exclude_unset=True)
def get_e2e_suite_trend(
    suite_id: int, limit: int = 10, db: Session = Depends(get_db),
    project_id: _DetailProject = None,
):
    """T3（47 号遗留）：同套件执行趋势——近 N 次终态执行的通过率/耗时（轻量统计端点，
    替代不可靠的纯前端聚合，47 §1 Q7）。"""
    suite = db.query(E2ESuite.id).filter(E2ESuite.id == suite_id, E2ESuite.deleted_at.is_(None))
    if _project_filter(suite, E2ESuite, project_id).first() is None:
        raise HTTPException(404, "当前范围内找不到该套件，请刷新列表后核对")
    limit = min(max(int(limit or 10), 1), 30)
    # 同一个套件可能更换归属。仅在本次指定的历史范围取最近几次，避免载入步骤快照和分析正文。
    summary_rows = db.query(
        E2ERun.id, E2ERun.status, E2ERun.passed_count, E2ERun.failed_count, E2ERun.error_count,
        E2ERun.skipped_count, E2ERun.blocked_count, E2ERun.duration_ms, E2ERun.execution_mode, E2ERun.started_at,
    )
    runs = (
        _project_filter(summary_rows, E2ERun, project_id)
        .filter(E2ERun.suite_id == suite_id, E2ERun.status.in_(("passed", "failed", "error", "cancelled")))
        .order_by(E2ERun.id.desc())
        .limit(limit)
        .all()
    )
    items = [
        {
            "id": run.id,
            "status": run.status,
            "passed": run.passed_count,
            "failed": run.failed_count,
            "error": run.error_count,
            "skipped": run.skipped_count,
            "blocked": run.blocked_count,
            "duration_ms": run.duration_ms,
            "mode": run.execution_mode,
            "created_at": run.started_at.isoformat() if run.started_at else None,
        }
        for run in runs
    ]
    passed_runs = [run for run in runs if run.status == "passed"]
    summary = {
        "runs": len(runs),
        "pass_rate": round(len(passed_runs) / len(runs), 4) if runs else None,
        "avg_duration_ms": round(sum(run.duration_ms for run in runs) / len(runs)) if runs else None,
    }
    return {"items": items, "summary": summary}


@e2e_router.post("/suites", response_model=web.E2ESuiteSaved, response_model_exclude_unset=True)
def create_e2e_suite(payload: SuiteIn, db: Session = Depends(get_db)):
    suite = _insert_suite(payload, db)
    db.commit()
    return {"id": suite.id, "name": suite.name, "scenario_refs": suite.scenario_refs or []}


def _insert_suite(payload: SuiteIn, db: Session) -> E2ESuite:
    _validate_payload_project(db, payload.project_id)
    _check_suite_refs_consistency(db, [payload.scenario_refs, payload.setup_refs, payload.teardown_refs], payload.project_id)
    suite = E2ESuite(
        project_id=payload.project_id,
        name=payload.name,
        description=payload.description,
        scenario_refs=payload.scenario_refs,
        setup_refs=payload.setup_refs,
        teardown_refs=payload.teardown_refs,
        config=payload.config,
        enabled=payload.enabled,
    )
    db.add(suite)
    db.flush()
    audit_record(db, target_type="e2e_suite", target_id=suite.id, action="create", reviewer="ui")
    return suite


@e2e_router.get("/suites/{suite_id}", response_model=web.E2ESuite, response_model_exclude_unset=True)
def get_e2e_suite(suite_id: int, db: Session = Depends(get_db), project_id: _DetailProject = None):
    suite = _linked_asset(db, E2ESuite, suite_id, project_id, "套件")
    return {
        "id": suite.id,
        "project_id": suite.project_id,
        "name": suite.name,
        "description": suite.description,
        "scenario_refs": suite.scenario_refs or [],
        "setup_refs": suite.setup_refs or [],
        "teardown_refs": suite.teardown_refs or [],
        "config": suite.config or {},
        "enabled": suite.enabled,
        "created_at": suite.created_at.isoformat() if suite.created_at else None,
        "updated_at": suite.updated_at.isoformat() if suite.updated_at else None,
    }


@e2e_router.put("/suites/{suite_id}", response_model=web.E2ESuiteSaved, response_model_exclude_unset=True)
def update_e2e_suite(suite_id: int, payload: SuiteIn, db: Session = Depends(get_db)):
    suite = _suite_or_404(db, suite_id)
    _guard_edit(db, suite, payload, "套件已变化，请重新打开，核对最新编排后再保存")
    before = {"name": suite.name, "scenario_refs": suite.scenario_refs or [],
              "setup_refs": suite.setup_refs or [], "teardown_refs": suite.teardown_refs or []}
    # P2-04：只覆盖显式提交字段；未提交的 project_id/config/enabled 保留原值。
    fields = payload.model_fields_set
    for attr in ("project_id", "name", "description", "scenario_refs", "setup_refs", "teardown_refs", "config", "enabled"):
        if attr in fields:
            setattr(suite, attr, getattr(payload, attr))
    _validate_payload_project(db, suite.project_id)
    _check_suite_refs_consistency(db, [suite.scenario_refs, suite.setup_refs, suite.teardown_refs], suite.project_id)
    db.flush()
    audit_record(
        db,
        target_type="e2e_suite",
        target_id=suite.id,
        action="edit",
        before=before,
        after={"name": suite.name, "scenario_refs": suite.scenario_refs or [],
               "setup_refs": suite.setup_refs or [], "teardown_refs": suite.teardown_refs or []},
        reviewer="ui",
    )
    db.commit()
    return {"id": suite.id, "name": suite.name, "scenario_refs": suite.scenario_refs or []}


@e2e_router.delete("/suites/{suite_id}", response_model=web.E2EDeleted, response_model_exclude_unset=True)
def delete_e2e_suite(suite_id: int, db: Session = Depends(get_db)):
    suite = _suite_or_404(db, suite_id)
    active = db.query(E2ERun).filter(E2ERun.suite_id == suite.id, E2ERun.status.in_(ACTIVE_RUN_STATUSES)).first()
    if active:
        raise HTTPException(status_code=409, detail=f"套件存在进行中的执行任务（run #{active.id}），不能删除")
    suite.deleted_at = datetime.now(timezone.utc)
    db.flush()
    audit_record(db, target_type="e2e_suite", target_id=suite.id, action="delete", reviewer="ui")
    db.commit()
    return {"deleted": True, "id": suite.id}


# ---------------------------------------------------------------- 执行管理（33 §9.4 · WP2b）
from app.e2e import paths  # noqa: E402
from app.e2e.service import cancel_run, compute_e2e_run_stats, create_run, live_completed, preflight_retry, preflight_run, retry_run  # noqa: E402
from app.models import E2EArtifact, E2EStepResult  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402


class RunCreateIn(BaseModel):
    """执行创建入参：suite_id（套件执行）与 scenario_ids（单场景试运行）二选一；
    config.headless 控制浏览器运行模式（True=无头默认，False=有头调试）；
    execution_mode（0035）= 执行期策略 smoke|regression（默认 smoke；资产建议模式仅作预填）。"""

    suite_id: int | None = None
    scenario_ids: list[int] | None = None
    environment_id: int
    config: dict = Field(default_factory=dict)
    execution_mode: str = "smoke"
    preflight_key: str | None = Field(None, min_length=64, max_length=64)


def _run_extra_counts(db: Session, run: E2ERun) -> dict:
    """P2-08 + 38 号 F2：从场景级行派生统计（phase_breakdown/residue），终态进度必为 total。"""
    skipped_rows = (
        db.query(E2EStepResult)
        .filter(E2EStepResult.run_id == run.id, E2EStepResult.action == "scenario:skipped")
        .all()
    )
    suite_skipped = sum(1 for row in skipped_rows if row.error_code == "suite")
    run_skipped = sum(1 for row in skipped_rows if row.error_code in ("run", "flow"))
    terminal = run.status in ("passed", "failed", "error", "cancelled", "interrupted")
    cancelled = 0
    if run.status in ("cancelled", "interrupted"):
        cancelled = max(
            0,
            run.total_count - run.passed_count - run.failed_count - run.error_count - run_skipped,
        )
    completed = (
        run.total_count
        if terminal
        else max(live_completed(run.id), run.passed_count + run.failed_count + run.error_count + run_skipped)
    )
    rows = _evidence_rows(db, [run])[run.id]
    phase_breakdown = _phase_breakdown(rows)
    residue = _run_residue(run, rows, phase_breakdown)
    return {
        "completed": completed,
        "cancelled": cancelled,
        "suite_skipped": suite_skipped,
        "run_skipped": run_skipped,
        "phase_breakdown": phase_breakdown,
        "residue": residue,
        "evidence_warning": run_warning(run, rows, residue),
    }


def _evidence_rows(db: Session, runs):
    """Load identifiers and outcomes for the current page in one query, excluding page/input content."""
    ids = [run.id for run in runs]
    grouped = defaultdict(list)
    if ids:
        model = E2EStepResult
        rows = db.query(model.run_id, model.scenario_id, model.scenario_version, model.phase, model.step_index,
                        model.round, model.action, model.status, count_measurement(model)).filter(
                            model.run_id.in_(ids)).order_by(model.id)
        for row in rows:
            grouped[row.run_id].append(row)
    return grouped


def _phase_breakdown(rows):
    breakdown = {phase: {"passed": 0, "failed": 0, "error": 0, "cancelled": 0, "skipped": 0} for phase in ("setup", "main", "teardown")}
    for row in rows:
        if row.action != "scenario:result":
            continue
        phase = row.phase if row.phase in breakdown else "main"
        bucket = breakdown[phase]
        if row.status in bucket:
            bucket[row.status] += 1
    return breakdown


def _run_residue(run: E2ERun, rows, breakdown: dict) -> bool:
    """teardown 未完成 = 数据可能残留；强杀取消且链含写操作也算残留。"""
    td = breakdown.get("teardown") or {}
    if td.get("failed") or td.get("error") or td.get("skipped") or td.get("cancelled"):
        return True
    snapshot = run.scenario_snapshot or []
    if run.status in {"passed", "failed", "error", "cancelled", "interrupted"}:
        if sum(item.get("phase") == "teardown" for item in snapshot) > td.get("passed", 0):
            return True
        if not cleanup_complete(snapshot, rows):
            return True
    if run.status == "cancelled" and "强制终止" in (run.error_summary or ""):
        if any(item.get("requires_write") for item in (run.scenario_snapshot or []) if item.get("phase") != "teardown"):
            return True
    return False


def _run_public(run: E2ERun, project: Project | None = None) -> dict:
    data = {
        "id": run.id,
        "project_id": run.project_id,
        "suite_id": run.suite_id,
        "environment_id": run.environment_id,
        "status": run.status,
        "trigger_type": run.trigger_type,
        "execution_mode": run.execution_mode or "smoke",
        "config_snapshot": run.config_snapshot or {},
        "total_count": run.total_count,
        "passed_count": run.passed_count,
        "failed_count": run.failed_count,
        "error_count": run.error_count,
        "blocked_count": run.blocked_count,
        "skipped_count": run.skipped_count,
        "runner_pid": run.runner_pid,
        "chromium_pid": run.chromium_pid,
        "error_summary": run.error_summary,
        "cancel_requested_at": run.cancel_requested_at.isoformat() if run.cancel_requested_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "duration_ms": run.duration_ms,
    }
    # 43 号 P1.6：项目名与归档标记随列表/详情下发（含已归档项目，join 不过滤 status）
    data["project_name"] = project.name if project else None
    data["project_status"] = project.status if project else None
    return data


def _resolve_run_projects(db: Session, runs: list[E2ERun]) -> dict[int, Project]:
    ids = {run.project_id for run in runs if run.project_id is not None}
    if not ids:
        return {}
    return {item.id: item for item in db.query(Project).filter(Project.id.in_(sorted(ids))).all()}


def _runs_with_names(db: Session):
    """历史关联含已软删资产，仅取名称，避免读取环境配置、凭证或整条套件。"""
    return (
        db.query(E2ERun, E2ESuite.name, E2EEnvironment.name)
        .outerjoin(E2ESuite, E2ERun.suite_id == E2ESuite.id)
        .outerjoin(E2EEnvironment, E2ERun.environment_id == E2EEnvironment.id)
    )


@e2e_router.get("/scenarios/{scenario_id}/preflight", response_model=web.E2ETrialPreflight,
                response_model_exclude_unset=True)
def check_e2e_trial(scenario_id: int, environment_id: int, db: Session = Depends(get_db)):
    if not 0 < scenario_id <= 2**63 - 1 or not 0 < environment_id <= 2**63 - 1:
        raise HTTPException(status_code=400, detail="请指定有效的场景和环境")
    return preflight_run(db, None, environment_id, scenario_id=scenario_id)


@e2e_router.get("/runs/preflight", response_model=web.E2EPreflight, response_model_exclude_unset=True)
def check_e2e_run(suite_id: int, environment_id: int, db: Session = Depends(get_db)):
    if not 0 < suite_id <= 2**63 - 1 or not 0 < environment_id <= 2**63 - 1:
        raise HTTPException(status_code=400, detail="请指定有效的套件和环境")
    return preflight_run(db, suite_id, environment_id)


@e2e_router.post("/runs", response_model=web.E2ERunCreated, response_model_exclude_unset=True)
def create_e2e_run(payload: RunCreateIn, db: Session = Depends(get_db)):
    if bool(payload.scenario_ids) == bool(payload.suite_id):
        raise HTTPException(status_code=400, detail="必须且只能指定套件或待执行场景（suite_id / scenario_ids 二选一）")
    if payload.execution_mode not in EXECUTION_MODES:
        raise HTTPException(status_code=400, detail=f"execution_mode 不支持: {payload.execution_mode}（可选 {EXECUTION_MODES}）")
    run = create_run(
        db,
        payload.suite_id,
        payload.environment_id,
        config=payload.config,
        trigger_type="manual",
        scenario_ids=payload.scenario_ids,
        execution_mode=payload.execution_mode,
        preflight_key=payload.preflight_key,
    )
    return {"run_id": run.id, "status": run.status, "message": "E2E 测试任务已创建并开始执行"}


@e2e_router.get("/runs", response_model=web.E2ERunPage, response_model_exclude_unset=True)
def list_e2e_runs(
    project_id: int | None = None,
    include_evidence: bool = False,
    status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    size: int = 20,
    db: Session = Depends(get_db),
):
    page, size = _paginate(page, size)
    query = _project_filter(_runs_with_names(db), E2ERun, project_id)
    if status:
        query = query.filter(E2ERun.status == status)
    if keyword and keyword.strip():
        # 单场景按不可变执行快照中的名称搜索，避免场景改名后历史记录不可查。
        single_name = case(
            (E2ERun.suite_id.is_(None) & (func.json_array_length(E2ERun.scenario_snapshot) == 1),
             func.json_extract(E2ERun.scenario_snapshot, "$[0].name")),
        )
        query = query.filter(_asset_match(keyword, E2ERun.id, E2ERun.error_summary,
                                           E2ESuite.name, E2EEnvironment.name, single_name))
    total = query.with_entities(E2ERun.id).count()
    # 证据和清理判定需要原始场景快照，列表无需读取 AI 分析。
    results = (query.options(defer(E2ERun.analysis)).order_by(E2ERun.id.desc())
               .offset((page - 1) * size).limit(size).all())
    items = [row[0] for row in results]
    projects = _resolve_run_projects(db, items)
    records = _evidence_rows(db, items)
    payload_items = []
    for item, suite_name, environment_name in results:
        data = _run_public(item, projects.get(item.project_id))
        data["suite_name"] = suite_name
        if item.environment_id is not None:
            data["environment_name"] = environment_name
        snapshot = item.scenario_snapshot or []
        if item.suite_id is None and len(snapshot) == 1 and snapshot[0].get("name"):
            data["scenario_name"] = snapshot[0]["name"]
        rows = records[item.id]
        data["residue"] = _run_residue(item, rows, _phase_breakdown(rows))
        if include_evidence:
            data["evidence_warning"] = run_warning(item, rows, data["residue"])
        payload_items.append(data)
    return {"items": payload_items, "total": total, "page": page, "size": size}


@e2e_router.get("/runs/stats", response_model=web.E2ERunStats, response_model_exclude_unset=True)
def e2e_run_stats(project_id: int | None = 0, db: Session = Depends(get_db)):
    """43 号 P10 最小版：项目维度待审核数 + 近 30 天通过率。
    口径：通过率分母 = 近 30 天已终态（passed/failed/error/cancelled/interrupted）的执行记录；
    时间按 UTC 存储（started_at 为 UTC），前端本地时区展示。
    实现复用 app.e2e.service.compute_e2e_run_stats（方案 60 §5.1：与 dashboard summary 同源同实现，
    本端点响应字段与值保持不变）。"""
    stats = compute_e2e_run_stats(db, project_id)
    return {
        "project_id": stats["project_id"],
        "pending_review": stats["pending_review"],
        "runs_30d": stats["runs"],
        "terminal_30d": stats["terminal"],
        "passed_30d": stats["passed"],
        "pass_rate_30d": stats["rate"],
    }


def _run_or_404(db: Session, run_id: int) -> E2ERun:
    run = db.get(E2ERun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    return run


@e2e_router.get("/runs/{run_id}", response_model=web.E2ERunDetail, response_model_exclude_unset=True)
def get_e2e_run(run_id: int, db: Session = Depends(get_db)):
    found = _runs_with_names(db).filter(E2ERun.id == run_id).one_or_none()
    if found is None:
        raise HTTPException(status_code=404, detail="执行记录不存在")
    run, suite_name, environment_name = found
    project = db.get(Project, run.project_id) if run.project_id is not None else None
    data = _run_public(run, project)
    if run.suite_id is not None:
        data["suite_name"] = suite_name
    if run.environment_id is not None:
        data["environment_name"] = environment_name
    data["scenario_snapshot"] = run.scenario_snapshot or []
    # AI 失败分析结论（33 §11.2）：随详情下发，报告重开时直接展示，无需重复调用模型
    data["analysis"] = run.analysis
    data.update(_run_extra_counts(db, run))
    return data


@e2e_router.get("/runs/{run_id}/status", response_model=web.E2ERunStatus, response_model_exclude_unset=True)
def e2e_run_status(run_id: int, db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    extra = _run_extra_counts(db, run)
    return {
        "run_id": run.id,
        "status": run.status,
        "progress": {"total": run.total_count, "completed": extra["completed"]},
        "summary": {
            "passed": run.passed_count,
            "failed": run.failed_count,
            "error": run.error_count,
            "cancelled": extra["cancelled"],
            "blocked": run.blocked_count,
            "skipped": run.skipped_count,
            "suite_skipped": extra["suite_skipped"],
            "run_skipped": extra["run_skipped"],
            "phase_breakdown": extra["phase_breakdown"],
            "residue": extra["residue"],
            "evidence_warning": extra["evidence_warning"],
        },
    }


@e2e_router.get("/runs/{run_id}/steps", response_model=web.E2ESteps, response_model_exclude_unset=True)
def e2e_run_steps(run_id: int, db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    # 场景级统计行（step_index=-1）用于阶段统计，不在步骤表展示
    steps = (
        db.query(E2EStepResult)
        .filter(E2EStepResult.run_id == run.id, E2EStepResult.step_index >= 0)
        .order_by(E2EStepResult.id.asc())
        .all()
    )
    return {
        "run_id": run.id,
        "items": [
            {
                "id": step.id,
                "scenario_id": step.scenario_id,
                "scenario_version": step.scenario_version,
                "phase": step.phase,
                "step_index": step.step_index,
                "round": step.round,
                "action": step.action,
                "target_snapshot": step.target_snapshot,
                "expected": step.expected,
                "actual": step.actual,
                "status": step.status,
                "error_code": step.error_code,
                "error_message": step.error_message,
                "duration_ms": step.duration_ms,
            }
            for step in steps
        ],
    }


@e2e_router.get("/runs/{run_id}/artifacts", response_model=web.E2EArtifacts, response_model_exclude_unset=True)
def e2e_run_artifacts(run_id: int, db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    artifacts = db.query(E2EArtifact).filter(E2EArtifact.run_id == run.id).order_by(E2EArtifact.id.asc()).all()
    return {
        "run_id": run.id,
        "items": [
            {
                "id": artifact.id,
                "artifact_type": artifact.artifact_type,
                "relative_path": artifact.relative_path,
                "file_size": artifact.file_size,
                "created_at": artifact.created_at.isoformat() if artifact.created_at else None,
            }
            for artifact in artifacts
        ],
    }


@e2e_router.get(
    "/runs/{run_id}/artifacts/{artifact_id}/download",
    response_class=FileResponse,
    responses={200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}},
)
def download_e2e_artifact(run_id: int, artifact_id: int, db: Session = Depends(get_db)):
    run = _run_or_404(db, run_id)
    artifact = db.get(E2EArtifact, artifact_id)
    if artifact is None or artifact.run_id != run.id:
        raise HTTPException(status_code=404, detail="证据不存在或不属于该执行记录")
    path = paths.safe_artifact_path(run.id, artifact.relative_path)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="证据文件不存在（可能已被保留策略清理）")
    return FileResponse(path, filename=path.name)


@e2e_router.post("/runs/{run_id}/cancel", response_model=web.E2ECancel, response_model_exclude_unset=True)
def cancel_e2e_run(run_id: int, db: Session = Depends(get_db)):
    run = cancel_run(db, run_id)
    return {"run_id": run.id, "status": run.status, "cancel_requested": True}


class RetryRunIn(BaseModel):
    # 兼容过去无请求体的脚本。提供确认值时，空值也不能降级成免检查。
    preflight_key: str | None = Field(None, min_length=64, max_length=64)

    @field_validator("preflight_key")
    @classmethod
    def validate_confirmation(cls, key):
        if key is None:
            raise ValueError("重跑确认已失效，请重新检查")
        return key


@e2e_router.get("/runs/{run_id}/retry-preflight", response_model=web.E2ERetryPreflight,
                response_model_exclude_unset=True)
def preflight_e2e_retry(run_id: int, db: Session = Depends(get_db)):
    run, data = preflight_retry(db, run_id)
    rows = _evidence_rows(db, [run])[run.id]
    return {**data, "residue": _run_residue(run, rows, _phase_breakdown(rows))}


@e2e_router.post("/runs/{run_id}/retry", response_model=web.E2ERunCreated, response_model_exclude_unset=True)
def retry_e2e_run(run_id: int, payload: RetryRunIn | None = None, db: Session = Depends(get_db)):
    run = retry_run(db, run_id, preflight_key=payload.preflight_key if payload else None)
    return {"run_id": run.id, "status": run.status, "message": "已创建新的重试任务（原执行结果保留）"}


# ---------------------------------------------------------------- AI 失败分析（33 §11.2 · WP6）
from app.e2e.ai import analyze_failure  # noqa: E402


@e2e_router.post("/runs/{run_id}/analyze-failure", response_model=web.E2EFailure, response_model_exclude_unset=True)
def analyze_e2e_failure(run_id: int, db: Session = Depends(get_db)):
    try:
        result = analyze_failure(db, run_id)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    run = _run_or_404(db, run_id)
    return {"run_id": run.id, "status": run.status, **result, "message": "分析结果不改变执行原始结果"}


# ---------------------------------------------------------------- 源码辅助探索（34 §6.5 · WP4）
from sqlalchemy.orm.attributes import flag_modified  # noqa: E402

from app.e2e import source_scanner  # noqa: E402
from app.e2e.source_scanner import scan_source  # noqa: E402
from app.models import E2ESourceConfig, E2ESourceScan  # noqa: E402


class SourceImportIn(BaseModel):
    scan_id: int
    candidate_index: int


class SourceScanIn(BaseModel):
    project_id: int


class SourceConfigIn(BaseModel):
    """多目标智能发现的项目源码配置（40 号方案 B · 0030）。

    路径均相对 repo_root；routes_file 必填；views/api/backend 可选。
    内置项目不允许配置（使用平台默认布局）。"""

    project_id: int
    repo_root: str
    routes_file: str
    views_dir: str = ""
    api_dir: str = ""
    backend_route_files: list[dict] = Field(default_factory=list)  # [{file, prefix}]


def _validate_source_config(db: Session, payload: SourceConfigIn) -> Project:
    """配置校验：项目存在、未归档、非内置；路径存在且位于仓库根内。"""
    project = db.get(Project, payload.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.status == "archived":
        raise HTTPException(status_code=400, detail=f"项目「{project.name}」已归档，不能配置源码扫描")
    if project.is_builtin:
        raise HTTPException(status_code=400, detail="内置项目使用平台默认源码布局，无需配置")

    root = Path(payload.repo_root).expanduser().resolve()
    if not root.is_dir():
        raise HTTPException(status_code=400, detail=f"仓库根目录不存在：{payload.repo_root}")
    if not payload.routes_file.strip():
        raise HTTPException(status_code=400, detail="前端路由文件必填（相对仓库根，如 frontend/src/router/routes.ts）")
    routes_path = source_scanner._safe_in_root(root, payload.routes_file.strip())
    if routes_path is None or not routes_path.is_file():
        raise HTTPException(status_code=400, detail=f"前端路由文件不存在或超出仓库根：{payload.routes_file}")
    for field, label in ((payload.views_dir, "前端视图目录"), (payload.api_dir, "前端 API 目录")):
        if not field.strip():
            continue
        resolved = source_scanner._safe_in_root(root, field.strip())
        if resolved is None or not resolved.is_dir():
            raise HTTPException(status_code=400, detail=f"{label}不存在或超出仓库根：{field}")
    backend_files: list[dict] = []
    for entry in payload.backend_route_files:
        file_name = (entry or {}).get("file") or ""
        if not file_name:
            raise HTTPException(status_code=400, detail="后端路由文件配置缺少 file 字段")
        resolved = source_scanner._safe_in_root(root, file_name)
        if resolved is None or not resolved.is_file():
            raise HTTPException(status_code=400, detail=f"后端路由文件不存在或超出仓库根：{file_name}")
        backend_files.append({"file": file_name, "prefix": (entry or {}).get("prefix") or ""})
    return project


def _source_config_public(config: E2ESourceConfig) -> dict:
    return {
        "id": config.id,
        "project_id": config.project_id,
        "repo_root": config.repo_root,
        "routes_file": config.routes_file,
        "views_dir": config.views_dir or "",
        "api_dir": config.api_dir or "",
        "backend_route_files": config.backend_route_files or [],
        "created_at": config.created_at.isoformat() if config.created_at else None,
        "updated_at": config.updated_at.isoformat() if config.updated_at else None,
    }


@e2e_router.get("/source/config", response_model=web.E2ESourceConfig, response_model_exclude_unset=True)
def get_source_config(project_id: int, db: Session = Depends(get_db)):
    """获取项目源码扫描配置；未配置返回 404（前端据此进入「未配置」引导态）。"""
    config = db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id == project_id).first()
    if config is None:
        raise HTTPException(status_code=404, detail="该项目未配置源码自动发现")
    return _source_config_public(config)


@e2e_router.put("/source/config", response_model=web.E2ESourceConfig, response_model_exclude_unset=True)
def save_source_config(payload: SourceConfigIn, db: Session = Depends(get_db)):
    """保存/更新项目源码扫描配置（存在即更新）。"""
    project = _validate_source_config(db, payload)
    config = db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id == payload.project_id).first()
    if config is None:
        config = E2ESourceConfig(project_id=payload.project_id, repo_root="", routes_file="")
        db.add(config)
    before = _source_config_public(config) if config.id else None
    config.repo_root = str(Path(payload.repo_root).expanduser().resolve())
    config.routes_file = payload.routes_file.strip()
    config.views_dir = payload.views_dir.strip()
    config.api_dir = payload.api_dir.strip()
    config.backend_route_files = [
        {"file": (entry or {}).get("file", "").strip(), "prefix": (entry or {}).get("prefix") or ""}
        for entry in payload.backend_route_files
    ]
    db.flush()
    db.refresh(config)
    audit_record(
        db,
        target_type="e2e_source_config",
        target_id=config.id,
        action="create" if before is None else "edit",
        before=before,
        after=_source_config_public(config),
        reviewer="ui",
        reason=f"项目 #{project.id}「{project.name}」的源码扫描配置",
    )
    db.commit()
    return _source_config_public(config)


@e2e_router.post("/source/scan", response_model=web.E2EScan, response_model_exclude_unset=True)
def trigger_source_scan(payload: SourceScanIn, db: Session = Depends(get_db)):
    """源码扫描（43 号 P0 禁扫门禁 + 0030 多目标）：
    - 内置项目：平台默认布局；
    - 非内置项目：须先配置源码位置（未配置 400 引导），按其配置扫描。"""
    project = db.get(Project, payload.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.status == "archived":
        raise HTTPException(status_code=400, detail=f"项目「{project.name}」已归档，不能扫描")

    if project.is_builtin:
        result = scan_source()
    else:
        config = db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id == project.id).first()
        if config is None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"项目「{project.name}」未配置源码自动发现；请先点击「配置源码位置」填写仓库根与路由文件，"
                    "或手工创建场景"
                ),
            )
        root = Path(config.repo_root).expanduser().resolve()
        if not root.is_dir():
            raise HTTPException(status_code=400, detail=f"配置的仓库根目录不存在：{config.repo_root}（请重新配置）")
        result = scan_source(
            repo_root=root,
            routes_file=config.routes_file,
            views_dir=config.views_dir or None,
            api_dir=config.api_dir or None,
            backend_route_files=config.backend_route_files or [],
        )
    scan = E2ESourceScan(
        project_id=project.id,
        commit=result["commit"],
        files=result["files"],
        candidates=result["candidates"],
        warnings=result.get("warnings") or [],
    )
    db.add(scan)
    db.commit()
    db.refresh(scan)
    return {
        "scan_id": scan.id,
        "project_id": scan.project_id,
        "commit": scan.commit,
        "file_count": len(result["files"]),
        "candidate_count": len(result["candidates"]),
        "warnings": scan.warnings or [],
        "message": "源码扫描完成；候选路径可在候选列表查看并导入为 Draft 场景",
    }


@e2e_router.get("/source/candidates", response_model=web.E2ECandidates, response_model_exclude_unset=True)
def list_source_candidates(scan_id: int | None = None, project_id: int | None = None, db: Session = Depends(get_db)):
    """候选列表（43 号 P7）：默认返回指定项目的最近一次扫描。"""
    query = _project_filter(db.query(E2ESourceScan), E2ESourceScan, project_id)
    if scan_id is not None:
        query = query.filter(E2ESourceScan.id == scan_id)
    scan = query.order_by(E2ESourceScan.id.desc()).first()
    if scan is None:
        raise HTTPException(status_code=404, detail="该项目没有源码扫描记录（请先执行扫描）")
    return {
        "scan_id": scan.id,
        "project_id": scan.project_id,
        "commit": scan.commit,
        "created_at": scan.created_at.isoformat() if scan.created_at else None,
        "warnings": scan.warnings or [],
        "candidates": scan.candidates or [],
    }


@e2e_router.post("/source/candidates/import", response_model=web.E2EScenario, response_model_exclude_unset=True)
def import_source_candidate(payload: SourceImportIn, db: Session = Depends(get_db)):
    scan = db.get(E2ESourceScan, payload.scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="扫描记录不存在")
    project_assets.validate_project_ref(db, scan.project_id)
    candidates = scan.candidates or []
    if payload.candidate_index < 0 or payload.candidate_index >= len(candidates):
        raise HTTPException(status_code=400, detail="候选索引越界")
    candidate = candidates[payload.candidate_index]
    if candidate.get("imported_scenario_id"):
        raise HTTPException(status_code=409, detail=f"该候选已导入为场景 #{candidate['imported_scenario_id']}")

    steps = candidate.get("suggested_steps") or []
    errors = validate_scenario_steps(steps)
    if errors:
        raise HTTPException(status_code=400, detail={"message": "候选步骤结构非法", "errors": errors})

    stamp = datetime.now(timezone.utc).strftime("%H%M%S")
    code = f"AUTO-{scan.id}-{payload.candidate_index}-{stamp}"
    provenance = "；".join(
        f"{ref.get('file')}:{ref.get('line')}" for ref in (candidate.get("source_refs") or [])[:5]
    )
    scenario = E2EScenario(
        # 43 号 P3.3：候选导入写入扫描记录所属项目（扫描/候选/导入三步归属一致）
        project_id=scan.project_id,
        module="源码探索",
        name=candidate.get("name") or "源码候选场景",
        code=code,
        description=f"源码辅助探索候选（commit {scan.commit[:8]}；来源 {provenance}）。"
        "断言与定位器文案需人工校对后方可审核。",
        steps=steps,
        cleanup_steps=[],
        source="ai",
        source_type="source_scan",
        # 候选 requires_review 基于 HTTP 写方法判定（比按钮文案启发式更权威），作为 requires_write 的兜底
        requires_write=bool(candidate.get("requires_review")) or compute_requires_write(steps),
        enabled=True,
    )
    case_draft_service.initialize_ai_source(db, scenario)
    db.add(scenario)
    db.flush()
    db.add(E2EScenarioVersion(
        scenario_id=scenario.id, version=1, snapshot=web_scenario(scenario), change_source="source_scan"
    ))
    candidate["imported_scenario_id"] = scenario.id
    scan.candidates = candidates
    flag_modified(scan, "candidates")
    db.flush()
    audit_record(db, target_type="e2e_scenario", target_id=scenario.id, action="create", reviewer="ai", reason=f"source_scan #{scan.id} candidate #{payload.candidate_index}")
    db.commit()
    return _scenario_public(scenario)


# ---------------------------------------------------------------- 存量归属工具（43 号 P6.2）


class OwnershipAssignIn(BaseModel):
    project_id: int = Field(ge=1, le=2**63 - 1)
    types: list[str] = ["environments", "scenarios", "suites"]
    preview_key: str | None = None
    reset_target_settings: StrictBool = False


def _ownership_target(db: Session, project_id: int):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.status == "archived":
        raise HTTPException(status_code=400, detail=f"项目「{project.name}」已归档，不能写入资产")
    return project


@e2e_router.get("/ownership/preview", response_model=web.E2EOwnershipPreview, response_model_exclude_unset=True)
def preview_unassigned_assets(asset_type: ownership.Kind, project_id: Annotated[int, Query(ge=1, le=2**63 - 1)],
                              page: int = Query(1, ge=1, le=2**31 - 1), db: Session = Depends(get_db)):
    return ownership.review(db, _ownership_target(db, project_id), asset_type, page=page).preview


@e2e_router.post("/ownership/assign", response_model=web.E2EAssigned, response_model_exclude_unset=True)
def assign_unassigned_assets(payload: OwnershipAssignIn, db: Session = Depends(get_db)):
    """全部通过后在同一事务归属。历史执行、场景版本和审核结论均保留。"""
    kinds = list(dict.fromkeys(payload.types))
    if not kinds or any(kind not in ownership.KINDS for kind in kinds):
        raise HTTPException(400, "请选择有效的资产类型")
    if payload.preview_key is not None and len(kinds) != 1:
        raise HTTPException(400, "请按预演中的资产类型提交")
    reserve_write(db)
    project = _ownership_target(db, payload.project_id)
    scopes = {kind: ownership.review(db, project, kind, with_scenarios="scenarios" in kinds) for kind in kinds}
    for plan in scopes.values():
        if payload.preview_key is not None and plan.preview.preview_key != payload.preview_key:
            raise HTTPException(409, "项目或待归属资产已变化，本次未修改，请重新核对")
        if plan.preview.blocked:
            raise HTTPException(409, f"有 {plan.preview.blocked} 项归属冲突，本次未修改。{plan.preview.issues[0].reason}")
    reset_count = sum(item.preview.protected_environments for item in scopes.values())
    if reset_count and (not payload.preview_key or not payload.reset_target_settings):
        raise HTTPException(409, "请先核对将归属的环境并明确确认清除原登录、额外来源和沙箱授权")
    if payload.reset_target_settings and not reset_count:
        raise HTTPException(409, "环境设置已变化，请重新核对")

    assigned = {}
    for asset_type, plan in scopes.items():
        for row in plan.rows:
            if asset_type == "environments" and ownership.has_target_settings(row):
                ownership.reset_environment_target(row)
            row.project_id = project.id
        assigned[asset_type] = plan.preview.total
        if plan.preview.total:
            audit_record(
                db, target_type=f"e2e_{asset_type.rstrip('s')}", target_id=0, action="ownership_assign", reviewer="ui",
                reason=f"批量归属 {plan.preview.total} 条到项目 #{project.id}「{project.name}」",
                after={"project_id":project.id, "count":plan.preview.total,
                       "reset_environments":plan.preview.protected_environments},
            )
    db.commit()
    return {"assigned": assigned, "project_id": project.id, "project_name": project.name}


# ---------------------------------------------------------------- 项目归档联动 / 统计贡献注册（INF2/INF3）


def _e2e_archive_hook(db: Session, project_id: int, now, apply: bool) -> dict:
    """43 号 P5.1：归档项目 → 环境/场景/链软删；执行记录保留（不可变历史，不删）；
    源码扫描配置为项目私属配置，归档时一并清除（配置非资产，无需软删）。"""
    affected: dict[str, int] = {}
    for model, key in ((E2EEnvironment, "e2e_environments"), (E2EScenario, "e2e_scenarios"), (E2ESuite, "e2e_suites")):
        rows = db.query(model).filter(model.project_id == project_id, model.deleted_at.is_(None)).all()
        if apply:
            for row in rows:
                row.deleted_at = now
        affected[key] = len(rows)
    if apply:
        db.query(E2ESourceConfig).filter(E2ESourceConfig.project_id == project_id).delete(synchronize_session=False)
    return affected


project_assets.register_archive_hook("e2e", _e2e_archive_hook)
project_assets.register_count_provider("e2e", project_assets.RowCounts(
    e2e_environments=E2EEnvironment, e2e_scenarios=E2EScenario, e2e_suites=E2ESuite, e2e_runs=E2ERun,
))
