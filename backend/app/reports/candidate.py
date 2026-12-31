"""Single-project API trial. Sampled versions cannot prove continuous deployment."""
import hmac
import json
import secrets
from collections import defaultdict
from datetime import datetime

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.conflict import obj_has_unresolved
from app.models import (
    Document, Environment, Execution, ExecutionResult, Project, RegressionConstraint, Requirement, TestCase,
)
from app.reports.evidence import has_content_check, load_api
from app.testpoint.requirement_rules import ApprovalSources, semantic_approval_blocked
from app.runner import build_probe, input_contract

# The local service is single-process. A restart deliberately expires open plans.
_KEY = secrets.token_hex(32)


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: StrictInt = Field(gt=0, lt=2**63)
    environment_id: StrictInt = Field(gt=0, lt=2**63)
    case_ids: list[StrictInt] = Field(min_length=1, max_length=200)
    probe_case_id: StrictInt | None = Field(default=None, gt=0, lt=2**63)
    build: str = Field(min_length=1, max_length=120)
    owner: str = Field(min_length=1, max_length=80)


class Plan(Scope):
    # Immutable. Every refreeze, including identical input, creates a new revision.
    plan_id: str = Field(pattern="^[0-9a-f]{32}$")
    boundary: StrictInt
    frozen_at: str
    inputs: list[dict]
    target: str
    seal: str = Field(pattern="^[0-9a-f]{64}$")


class Launch(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    plan: Plan
    observed_build: str = Field(min_length=1, max_length=120)


class Assessment(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    plan: Plan
    observed_build: str = Field(max_length=120)
    reviewer: str = Field(default="", max_length=80)
    cleanup_confirmed: StrictBool = False


def _seal(obj):
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hmac.digest(bytes.fromhex(_KEY), payload.encode(), "sha256").hex()


def _valid(row, pid):
    return (row is not None and row.project_id == pid and row.deleted_at is None
            and not row.stale and not obj_has_unresolved(row))


def upstream(db, case, point, *, sources=None):
    """Recheck the same upstream links and approvals before each candidate request."""
    cid, pid = case.id, case.project_id
    sources = sources or ApprovalSources(db, [case])
    if (not _valid(point, pid) or semantic_approval_blocked(db, point, sources=sources)
            or semantic_approval_blocked(db, case, sources=sources) or point.review_status != "approved"
            or point.requirement_id != case.requirement_id):
        raise ValueError(f"接口 #{cid} 的测试点或关联关系需复核")
    item = {"point": point.id, "requirement": case.requirement_id}
    if case.requirement_id:
        req = db.get(Requirement, case.requirement_id)
        if not _valid(req, pid) or req.review_status != "approved":
            raise ValueError(f"接口 #{cid} 的上游需求需复核")
        doc = db.get(Document, req.document_id)
        if not doc or doc.deleted_at or doc.project_id != pid:
            raise ValueError(f"接口 #{cid} 的需求文档已不可用")
        item.update(document=doc.id, document_version=doc.version, requirement_version=req.document_version_id)
    return item


def _inputs(db, scope):
    pid = scope.project_id
    project = db.get(Project, pid)
    env = db.get(Environment, scope.environment_id)
    if not project or project.status != "active" or not env or env.deleted_at or env.project_id != pid:
        raise ValueError("请选择同一活跃项目的有效接口环境")
    if len(set(scope.case_ids)) != len(scope.case_ids) or any(not 0 < i < 2**63 for i in scope.case_ids):
        raise ValueError("清单只接收不重复的正整数用例编号")
    if scope.probe_case_id and scope.probe_case_id not in scope.case_ids:
        raise ValueError("版本回查来源必须在本清单内")
    cases = {c.id:c for c in db.query(TestCase).filter(TestCase.id.in_(scope.case_ids))}
    sources = ApprovalSources(db, cases.values())
    items = []
    for cid in scope.case_ids:
        case = cases.get(cid)
        if (not _valid(case, pid) or case.status != "approved" or not case.version
                or case.case_type != "api" or input_contract.write_denied(case, env)):
            raise ValueError(f"接口 #{cid} 不可用，请核对项目、审核、版本及环境写权限")
        point = sources.points.get(case.test_point_id)
        item = dict(id=cid, version=case.version, digest=input_contract.case_digest(case, _KEY),
                    **upstream(db, case, point, sources=sources))
        if not has_content_check(case):
            raise ValueError(f"接口 #{cid} 需要可核对业务结果的内容断言")
        if scope.probe_case_id == cid:
            build_probe.source(case, scope.build, env.base_url)
        items.append(item)
    return input_contract.environment_digest(env, _KEY), items


def freeze(db: Session, scope: Scope):
    try:
        target, inputs = _inputs(db, scope)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    plan = dict(**scope.model_dump(), plan_id=secrets.token_hex(16), target=target, inputs=inputs,
                boundary=db.query(func.max(Execution.id)).scalar() or 0, frozen_at=datetime.utcnow().isoformat())
    return Plan(**plan, seal=_seal(plan))


def _verify(plan: Plan):
    if not hmac.compare_digest(plan.seal, _seal(plan.model_dump(exclude={"seal"}))):
        raise HTTPException(409, "清单已变更或本机服务重启，请重新冻结并执行")


def validate_launch(db, launch: Launch, environment_id, case_ids):
    plan = launch.plan
    _verify(plan)
    if _records(db, plan)[1] is not None:
        raise HTTPException(409, "本清单已观察到换版，请核对现场并重新冻结")
    if launch.observed_build != plan.build:
        raise HTTPException(409, "执行时核实的构建号与清单不一致，请检查部署后重新预演")
    if (environment_id != plan.environment_id or not case_ids
            or len(set(case_ids)) != len(case_ids) or not set(case_ids) <= set(plan.case_ids)):
        raise HTTPException(400, "请在清单指定的环境中明确选择清单内的用例，每项最多一次")
    try:
        if _inputs(db, plan) != (plan.target, plan.inputs):
            raise ValueError("目标环境、用例或上游版本变化，请重新冻结")
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None


def bind(run, plan: Plan):
    """Record server receipt time and a manual observation, never a deployment attestation."""
    info = dict(plan_id=plan.plan_id, build=plan.build, source="manual",
                observed_at=run.started_at.isoformat())
    if plan.probe_case_id:
        info["probe_case_id"] = plan.probe_case_id
    return dict(**info, proof=_seal(dict(**info, execution_id=run.id, cases=run.case_ids)))


def observation(run):
    data = run.candidate_binding
    keys = ("plan_id", "build", "source", "observed_at")
    if (isinstance(data, dict) and data.get("source") == "manual"
            and all(isinstance(data.get(k), str) for k in keys)):
        return {k: data[k] for k in keys}
    return None


def _records(db, plan):
    if not plan.probe_case_id:
        return {}, None
    snapshot = ExecutionResult.request_snapshot["build_probe"]
    rows = db.query(Execution.id, ExecutionResult.case_id, snapshot).join(
        ExecutionResult, ExecutionResult.execution_id == Execution.id,
    ).filter(Execution.id > plan.boundary, Execution.project_id == plan.project_id,
             Execution.candidate_binding["plan_id"].as_string() == plan.plan_id).order_by(Execution.id)
    checks, mismatch = {}, None
    for run_id, cid, record in rows:
        if not isinstance(record, dict) or record.get("case_id") != plan.probe_case_id:
            continue
        sample = {}
        for side in ("before", "after"):
            value = record.get(side)
            if not isinstance(value, dict) or value.get("status") not in ("matched", "mismatch", "unavailable"):
                continue
            if value["status"] == "mismatch" and mismatch is None:
                mismatch = run_id
            try:
                at = datetime.fromisoformat(value.get("at"))
            except (ValueError, TypeError):
                continue
            if at.tzinfo is None:
                sample[side] = dict(status=value["status"], at=at.isoformat())
        checks[run_id, cid] = sample
    return checks, mismatch


def _matched(sample, run):
    if not run.started_at or not run.finished_at:
        return False
    if any(sample.get(side, {}).get("status") != "matched" for side in ("before", "after")):
        return False
    return (run.started_at <= datetime.fromisoformat(sample["before"]["at"])
            <= datetime.fromisoformat(sample["after"]["at"]) <= run.finished_at)


def assess(db: Session, payload: Assessment, *, include_result=False):
    plan = payload.plan
    _verify(plan)
    gaps, blocks, reviews, items = [], [], [], []
    if payload.observed_build != plan.build:
        gaps.append("执行前后的构建标识不一致或未核实")
    scope_matches = not gaps
    if not payload.cleanup_confirmed:
        gaps.append("尚未确认清理完成或无需清理")
    if not payload.reviewer:
        reviews.append("缺少人工复核人")
    try:
        if _inputs(db, plan) != (plan.target, plan.inputs):
            scope_matches = False
            gaps.append("目标环境、用例或上游版本变化，请重新冻结")
    except ValueError as exc:
        scope_matches = False
        gaps.append(str(exc))
    frozen = datetime.fromisoformat(plan.frozen_at)
    rules = db.query(RegressionConstraint).filter_by(project_id=plan.project_id, status="confirmed")
    for rule in rules:
        if rule.last_check_status == "failed":
            blocks.append(f"项目回归约束 #{rule.id} 失败")
        elif rule.last_check_status != "passed" or not rule.last_checked_at or rule.last_checked_at < frozen:
            gaps.append(f"项目回归约束 #{rule.id} 需在冻结后重新核对")
    history = defaultdict(list)
    load_api(db, dict.fromkeys(plan.case_ids, plan.project_id), history, after=plan.boundary)
    checks, mismatch = _records(db, plan)
    if mismatch is not None:
        scope_matches = False
        gaps.append(f"执行 #{mismatch} 回查发现构建不一致，请检查已发请求和清理情况，重新冻结")
    passed = 0
    for item in plan.inputs:
        cid = item["id"]
        attempts = [a for a in history["api", cid] if a.run.environment_id == plan.environment_id
                    and isinstance(a.run.candidate_binding, dict)
                    and a.run.candidate_binding.get("plan_id") == plan.plan_id]
        row = dict(id=cid, version=item["version"], status="insufficient", execution_id=None, failure_id=None)
        items.append(row)
        if not attempts:
            gaps.append(f"接口 #{cid} 尚无绑定此清单的执行，请带清单去接口回归")
            continue
        current = attempts[0]
        run = current.run
        row["execution_id"] = run.id
        if include_result:
            row["result_id"] = current.result_id
        if not run.started_at or run.candidate_binding != bind(run, plan):
            gaps.append(f"接口 #{cid} 执行 #{run.id} 的清单或构建记录不完整")
            continue
        row["observation"] = observation(run)
        first = next((a for a in reversed(attempts) if a.needs_review_on_retry), None)
        if first:
            row["failure_id"] = first.run.id
            if include_result:
                row["failure_result_id"] = first.result_id
        if plan.probe_case_id:
            row["build_checks"] = checks.get((run.id, cid), {})
            if not _matched(row["build_checks"], run):
                gaps.append(f"接口 #{cid} 执行 #{run.id} 缺少前后匹配的版本回查，请检查已发请求及清理情况")
                if current.status != "failed":
                    continue
        if current.status == "failed":
            row["status"] = "blocked"
            blocks.append(f"接口 #{cid} 在执行 #{run.id} 失败")
        elif not scope_matches:
            continue
        elif (current.status != "passed" or current.version != item["version"]
              or run.skipped_stale or run.skipped_conflict or not run.finished_at
              or not run.started_at or not frozen <= run.started_at <= run.finished_at):
            reason = current.reason or "用例版本或执行时间与清单不符"
            gaps.append(f"接口 #{cid} 执行 #{run.id} 缺少有效证据，{reason}")
        elif first:
            row["status"] = "needs_review"
            reviews.append(f"接口 #{cid} 复跑通过，原失败或异常 #{first.run.id} 需复核")
        else:
            row["status"] = "passed"
            passed += 1
    state = "blocked" if blocks else "insufficient" if gaps else "needs_review" if reviews else "passed"
    details = dict(blocks=blocks, gaps=gaps, reviews=reviews) if include_result else {}
    return dict(state=state, passed=passed, total=len(items), items=items, reasons=blocks+gaps+reviews, **details,
                release_authorized=False, verified_at=datetime.utcnow().isoformat(), **payload.model_dump())
