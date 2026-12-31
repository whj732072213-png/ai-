"""登记 122 · 同项目、构建、环境下的人工核验单、版本核验清单和 Web 套件。"""
import hmac
import secrets
import unicodedata
from collections import Counter
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.e2e import service
from app.models import E2ERun, Environment, Project, TestCase
from app.reports import candidate, delivery_evidence, worksheet
from app.runner.input_contract import requires_write


class _Input(APIRoute):
    """不向客户端反射原始输入。"""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                error = exc.errors()[0]
                if error["type"] == "value_error":
                    raise HTTPException(422, error["msg"].removeprefix("Value error, ")) from None
                raise HTTPException(422, "请核对项目、编号、范围、分组和必填字段，补测项最多 50 项") from None

        return guarded


router = APIRouter(prefix="/delivery", route_class=_Input)
_ID = Annotated[StrictInt, Field(gt=0, lt=2**63)]
_Label = Annotated[str, Field(min_length=1, max_length=160)]
_Key = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


def _normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class DeliveryScope(worksheet._BoundInput):
    owner: str = Field(min_length=1, max_length=80)
    sheet_id: _ID | None = None
    api: candidate.Plan | None = None
    web_suite_id: _ID | None = None
    web_environment_id: _ID | None = None
    pending: list[_Label] = Field(default_factory=list, max_length=50)

    @field_validator("pending")
    @classmethod
    def check_pending(cls, values):
        for label in values:
            worksheet._Fields.safe_text(label)
        if len({_normalize(label) for label in values}) != len(values):
            raise ValueError("请合并同名补测项，或写清不同的触发条件")
        return values


class Behavior(worksheet._Fields):
    label: _Label
    keys: list[Annotated[str, Field(pattern="^(api|manual|web|pending):[1-9][0-9]{0,18}$")]] = Field(min_length=2, max_length=800)


class DeliveryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: DeliveryScope
    groups: list[Behavior] = Field(default_factory=list, max_length=400)
    targets_confirmed: StrictBool = False
    confirm_key: _Key | None = None


class DeliveryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: DeliveryScope
    groups: list[Behavior]
    members: list[dict]
    targets: list[dict]
    review_key: _Key
    plan_id: str = Field(pattern="^[a-f0-9]{32}$")
    frozen_at: str
    web_boundary: StrictInt
    web_key: str | None
    sheet_key: str | None
    seal: _Key


class DeliveryLaunch(worksheet._Fields):
    plan: DeliveryPlan
    observed_build: str = Field(min_length=1, max_length=120)
    confirmed: StrictBool = False


class DeliveryAssessment(worksheet._Fields):
    plan: DeliveryPlan
    observed_build: str = Field(default="", max_length=120)
    reviewer: str = Field(default="", max_length=80)
    cleanup_confirmed: StrictBool = False


def _safe_name(name, fallback):
    try:
        return " ".join(worksheet._Fields.safe_text(name or "").split())[:160] or fallback
    except ValueError:
        return fallback


def _source(kind, entity_id, name, **fields):
    return dict(kind=kind, id=entity_id, key=f"{kind}:{entity_id}", label=name, **fields)


def _sheet(db, scope):
    sheet = worksheet._require(db, scope.sheet_id, scope.project_id)
    if (sheet.build, sheet.environment) != (scope.build, scope.environment):
        raise HTTPException(409, "核验单的构建和环境必须与本次范围一致")
    return sheet


def _api(db, scope, members, targets):
    api = scope.api
    candidate._verify(api)
    if api.project_id != scope.project_id or api.build != scope.build:
        raise HTTPException(409, "接口清单与当前项目或构建不符")
    try:
        if candidate._inputs(db, api) != (api.target, api.inputs) or candidate._records(db, api)[1] is not None:
            raise ValueError
        worksheet._Fields.safe_text(api.owner)
    except ValueError:
        raise HTTPException(409, "接口清单已失效，请核对环境、用例、构建和确认人后重新冻结") from None
    cases = {c.id:c for c in db.query(TestCase).filter(TestCase.id.in_(api.case_ids))}
    env = db.get(Environment, api.environment_id)
    targets.append(dict(kind="api", id=env.id, label=_safe_name(env.name, "接口环境"),
                        isolated=env.isolation_tag == "isolated"))
    for cid in api.case_ids:
        case = cases[cid]
        members.append(_source("api", cid, _safe_name(case.name, f"接口 #{cid}"),
                               version=case.version, writes=requires_write(case.request or {})))


def _web(db, scope):
    plan = service._build_plan(db, scope.web_suite_id, scope.web_environment_id, None)
    service._check_plan_environment(plan)
    pid = scope.project_id
    if (plan.suite.project_id != pid or plan.env.project_id != pid or plan.errors
            or any(row.get("project_id") != pid or row["status"] == "blocked" for row in plan.items)):
        raise HTTPException(409, "Web 套件、场景或环境不可用，请在当前项目的 Web 执行页检查阻断项")
    return plan


def _collect(db, scope):
    project = db.get(Project, scope.project_id)
    if not project or project.status != "active":
        raise HTTPException(404, "请先选择活跃项目")
    members, targets = [], []
    web_key = sheet_key = None
    if scope.sheet_id:
        sheet = _sheet(db, scope)
        sheet_key = delivery_evidence.sheet_key(sheet)
        targets.append(dict(kind="manual", id=sheet.id, label=scope.environment))
        for item in sheet.items:
            members.append(_source("manual", item["id"], _safe_name(item["label"], "人工行为")))
    if scope.api:
        _api(db, scope, members, targets)
    if bool(scope.web_suite_id) != bool(scope.web_environment_id):
        raise HTTPException(422, "请一起选择 Web 套件和执行环境")
    if scope.web_suite_id:
        plan = _web(db, scope)
        web_key = plan.key()
        targets.append(dict(kind="web", id=plan.env.id, label=_safe_name(plan.env.name, "Web 环境"),
                            isolated=plan.env.isolated))
        # 同一场景在多个阶段或重复出现时，按一个验证项计数，核对时仍要求每次执行都有证据。
        scenarios = {}
        for row in plan.items:
            sid = row["scenario_id"]
            if sid not in scenarios:
                scenarios[sid] = _source("web", sid, _safe_name(row["name"], f"场景 #{sid}"),
                                         version=row["version"], phases=[], ref_versions=[], writes=row["requires_write"],
                                         skipped=row["status"] == "skipped")
            scenarios[sid]["phases"].append(row["phase"])
            scenarios[sid]["ref_versions"].append(row["ref_version"])
        members.extend(scenarios.values())
    members.extend(_source("pending", i, label) for i, label in enumerate(scope.pending, 1))
    if not members or len(members) > 800:
        raise HTTPException(422, "请至少选择一个来源或填写补测项，单次范围最多 800 项")
    data = dict(members=members, targets=targets, web_key=web_key, sheet_key=sheet_key)
    key = candidate._seal({"kind":"delivery-check", "scope":scope.model_dump(), **data})
    return dict(review_key=key, **data)


def _validate_groups(groups, members):
    remaining = {row["key"] for row in members}
    seen = set()
    for group in groups:
        name = _normalize(group.label)
        keys = set(group.keys)
        if name in seen or len(keys) != len(group.keys) or not keys <= remaining:
            raise HTTPException(422, "请核对业务行为名称与成员，每个来源只能归入一个行为")
        seen.add(name)
        remaining -= keys


def _verify(plan):
    data = plan.model_dump(exclude={"seal"})
    if not hmac.compare_digest(plan.seal, candidate._seal({"kind":"delivery", **data})):
        raise HTTPException(409, "本次范围已变化或本机服务已重启，请重新核对范围")


@router.post("/scope")
def scope_check(payload: DeliveryRequest, db: Session = Depends(get_db)):
    scope = payload.scope
    current = _collect(db, scope)
    _validate_groups(payload.groups, current["members"])
    if not payload.confirm_key:
        return {key:current[key] for key in ("review_key", "members", "targets")}
    if not payload.targets_confirmed or not hmac.compare_digest(payload.confirm_key, current["review_key"]):
        raise HTTPException(409, "请重新检查范围，确认各环境指向同一部署与构建")
    data = dict(scope=scope.model_dump(), groups=[g.model_dump() for g in payload.groups],
                plan_id=secrets.token_hex(16), frozen_at=datetime.utcnow().isoformat(),
                web_boundary=db.query(func.max(E2ERun.id)).scalar() or 0, **current)
    return {"plan":DeliveryPlan(**data, seal=candidate._seal({"kind":"delivery", **data}))}


@router.post("/web")
def launch_web(payload: DeliveryLaunch, db: Session = Depends(get_db)):
    plan = payload.plan
    _verify(plan)
    scope = plan.scope
    if not scope.web_suite_id or not payload.confirmed or payload.observed_build != scope.build:
        raise HTTPException(409, "请确认 Web 套件、执行风险和当前部署的构建号")
    if _collect(db, scope)["review_key"] != plan.review_key:
        raise HTTPException(409, "范围、套件或环境发生变化，请先重新检查")
    binding = dict(plan_id=plan.plan_id, build=scope.build, source="manual", key=plan.web_key)
    run = service.create_run(db, scope.web_suite_id, scope.web_environment_id, execution_mode="regression",
                             preflight_key=plan.web_key, delivery_binding=binding)
    return {"run_id":run.id}


def _summarize(groups, members):
    remaining = {item["key"]: item for item in members}
    batches = []
    for group in groups:
        batches.append((group.label, [remaining.pop(key) for key in group.keys]))
    batches.extend((item["label"], [item]) for item in remaining.values())
    severity = ("failed", "missing", "review", "passed")
    rows = []
    for label, records in batches:
        statuses = {r["status"] for r in records}
        rows.append(dict(label=label, status=next(s for s in severity if s in statuses), members=records))
    counts = Counter(row["status"] for row in rows)
    return rows, {key:counts[key] for key in severity}


@router.post("/assess")
def assess(payload: DeliveryAssessment, db: Session = Depends(get_db)):
    plan = payload.plan
    _verify(plan)
    scope = plan.scope
    project = db.get(Project, scope.project_id)
    if not project or project.status != "active":
        raise HTTPException(409, "原项目已不可用，不能重新出具报告")
    evidence = delivery_evidence.Evidence(payload)
    if scope.sheet_id:
        try:
            sheet = _sheet(db, scope)
        except HTTPException:
            sheet = None
        evidence.manual(sheet)
    if scope.api:
        evidence.api(db)
    if scope.web_suite_id:
        try:
            current = _web(db, scope)
        except HTTPException:
            current = None
        evidence.web(db, current)
    evidence.finish()
    behaviors, counts = _summarize(plan.groups, evidence.members.values())
    state = ("blocked" if counts["failed"] or evidence.blocks else
             "insufficient" if counts["missing"] or evidence.gaps else
             "needs_review" if counts["review"] or evidence.reviews else "covered")
    return dict(state=state, total=len(behaviors), counts=counts, behaviors=behaviors,
                blocks=evidence.blocks, gaps=evidence.gaps, reviews=evidence.reviews,
                release_authorized=False, verified_at=datetime.utcnow().isoformat(),
                project_id=scope.project_id, build=scope.build, owner=scope.owner, environment=scope.environment,
                plan_id=plan.plan_id, frozen_at=plan.frozen_at, targets=plan.targets,
                reviewer=payload.reviewer, observed_build=payload.observed_build,
                cleanup_confirmed=payload.cleanup_confirmed, sheet_id=scope.sheet_id,
                api_plan_id=scope.api.plan_id if scope.api else None, web_suite_id=scope.web_suite_id)
