"""Project-scoped, read-only regression suggestions (103).

Never dispatch requests. Explicit confirmation only hands identifiers to the
existing independent execution preview, which checks the chosen environment.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from sqlalchemy import or_
from sqlalchemy.orm import Session, load_only

from app.casegen.contract_guard import path_placeholders
from app.core.conflict import obj_has_unresolved
from app.core.db import get_db
from app.e2e.source_scanner import _frontend_full_path
from app.models import (
    ApiSpec, Document, E2EScenario, E2ESourceScan, Project, Requirement, TestCase, TestPoint,
)
from app.reports import candidate
from app.runner import assertion_diagnostics, assertions, executor, input_contract, outcomes, sequence
from app.runner.service import MAX_SELECTED_CASES
from app.testpoint.requirement_rules import document_changed


class _ImpactRoute(APIRoute):
    """Do not reflect invalid pasted paths, credentials or other raw fields."""
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def guarded(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                error = exc.errors()[0]
                detail = "请核对项目、变更来源和所选编号，每组最多 200 项"
                if error["type"] == "value_error":
                    detail = error["msg"].removeprefix("Value error, ")
                raise HTTPException(422, detail) from None

        return guarded


router = APIRouter(route_class=_ImpactRoute)
_KEY = secrets.token_hex(32)
Identifier = Annotated[StrictInt, Field(gt=0, lt=2**63)]
_METHODS = {"GET", "PUT", "POST", "PATCH", "DELETE", "OPTIONS", "HEAD"}
_PARAMETER = re.compile(r"\$?\{[\w.-]+\}")
_SEGMENT = re.compile(r"[\w.~+-]+")
_UNSAFE = re.compile(r"(?i)bearer|api[-_]?key|passwd|密码|密钥|[\d]{7,}|[a-z0-9]{25,}|[^\w. /{}()（）：，、~-]")


def _label(text, fallback):
    """Treat names as untrusted free text, never interpolate request values."""
    if not text or _UNSAFE.search(text) or assertion_diagnostics.sensitive_field(text):
        return fallback
    return text[:160].replace("{}", "{参数}")


def _operation(method, path):
    """Match endpoint templates, never infer IDs from literal path segments."""
    if not isinstance(method, str) or method.upper() not in _METHODS:
        return None
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 512:
        return None
    parts = path[1:].split("/")
    for part in (parts[:-1] if not parts[-1] else parts):
        if not part or part in (".", "..") or not (_SEGMENT.fullmatch(part) or _PARAMETER.fullmatch(part)):
            return None
    return method.upper() + " " + _PARAMETER.sub("{}", path)


class ImpactScope(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    project_id: Identifier
    requirement_ids: list[Identifier] = Field(default_factory=list, max_length=200)
    operations: list[Annotated[str, Field(max_length=520)]] = Field(default_factory=list, max_length=200)
    files: list[Annotated[str, Field(max_length=512)]] = Field(default_factory=list, max_length=200)
    before_id: Identifier | None = None
    after_id: Identifier | None = None

    @model_validator(mode="after")
    def check_scope(self):
        if not any((self.requirement_ids, self.operations, self.files, self.before_id, self.after_id)):
            raise ValueError("请填写至少一种变更来源")
        if self.before_id or self.after_id:
            if not self.before_id or not self.after_id or self.before_id == self.after_id:
                raise ValueError("请同时选择两份不同的接口定义")
        for raw in self.operations:
            method, _, path = raw.partition(" ")
            if "$" in path or not _operation(method, path):
                raise ValueError("请按 GET /orders/{id} 填写接口，不含域名、查询参数或片段")
        for file in self.files:
            if any(not re.fullmatch(r"[\w .@()+~-]+", part) or part.strip() in ("", ".", "..")
                   for part in file.split("/")):
                raise ValueError("请使用仓库相对路径，用正斜线分隔目录")
        return self


class ImpactConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: ImpactScope
    fingerprint: str = Field(min_length=1, max_length=128)
    case_ids: list[Identifier] = Field(min_length=1, max_length=MAX_SELECTED_CASES)


def _active(db, pid):
    project = db.get(Project, pid)
    if not project or project.status != "active":
        raise HTTPException(404, "请选择有效的活跃项目")


def _latest(db, pid):
    return db.query(E2ESourceScan).filter_by(project_id=pid).order_by(E2ESourceScan.id.desc()).first()


def _documents(db, pid):
    return db.query(Document.id, Document.name, Document.content_hash, Document.version).filter_by(
        project_id=pid, doc_type="openapi", deleted_at=None)


@router.get("/impact/options")
def impact_options(project_id: Annotated[int, Query(gt=0, lt=2**63)], db: Session = Depends(get_db)):
    _active(db, project_id)
    scan = _latest(db, project_id)
    docs = _documents(db, project_id).order_by(Document.id.desc())
    return {"project_id": project_id, "documents": [
        {"id": row.id, "name": _label(row.name, f"接口定义 {row.id}")} for row in docs
    ], "scan_id": scan.id if scan else None,
        "commit": scan.commit if scan and re.fullmatch(r"[0-9a-fA-F]{1,64}", scan.commit or "") else ""}


# ApiSpec.spec_hash includes the entire document. Compare parsed operations
# instead. Keep schema properties literally named "description" or "example".
_CONTRACT = {
    "params_schema": "参数", "param_styles": "参数格式", "request_body_schema": "请求体",
    "request_content_types": "请求格式", "response_schema": "响应", "responses": "响应码",
    "auth_required": "鉴权要求", "security": "鉴权方案",
}


def _fields(value, path=()):
    if isinstance(value, dict):
        if path and path[-1] not in {"properties", "$defs"}:
            yield path, "object"
        for key, child in value.items():
            if key in {"title", "description", "example", "examples", "externalDocs"} and (
                    not path or path[-1] not in {"properties", "$defs", "patternProperties"}):
                continue
            yield from _fields(child, (*path, str(key)))
    elif isinstance(value, list) and path and path[-1] in {"required", "enum", "content_types", "请求格式"}:
        if path[-1] == "required":
            for item in value:
                yield (*path, str(item)), True
        else:
            yield path, sorted(json.dumps(item, sort_keys=True) for item in value)
    else:
        yield path, json.dumps(value, sort_keys=True)


def _diff(before, after):
    changed = []
    for attr, label in _CONTRACT.items():
        old, new = getattr(before, attr), getattr(after, attr)
        if assertions.json_equal(old, new):
            continue
        if attr == "security":
            changed.append(label)
            continue
        left, right = (dict(_fields(value, (label,))) for value in (old, new))
        for key in sorted(left.keys() | right.keys()):
            if left.get(key) != right.get(key):
                changed.append(_label(".".join(key), label + "（字段已隐藏）"))
    return list(dict.fromkeys(changed))


class _Targets:
    """Explain every input, including valid inputs with no known check."""

    def __init__(self, db, scope):
        self.changes, self.gaps, self.revisions = [], [], []
        self.operations = defaultdict(list)
        self.removed = set()
        self.changed = set()
        self.document_drift = {}
        self.scenarios = defaultdict(list)
        self.requirements = {}
        reqs = db.query(Requirement.id, Requirement.updated_at, Requirement.document_version_id).filter(
            Requirement.project_id == scope.project_id, Requirement.deleted_at.is_(None),
            Requirement.id.in_(scope.requirement_ids))
        by_id = {row.id: row for row in reqs}
        for rid in dict.fromkeys(scope.requirement_ids):
            req = by_id.get(rid)
            if req:
                self.requirements[rid] = f"需求编号 {rid}"
                self.changes.append(f"核对需求编号 {rid} 的关联检查")
                self.revisions.append((rid, req.updated_at, req.document_version_id))
            else:
                self.gaps.append(f"需求编号 {rid} 在本项目不可用，请核对编号和归属")
        for raw in dict.fromkeys(scope.operations):
            method, _, path = raw.partition(" ")
            key = _operation(method, path)
            reason = f"指定接口 {_label(key, '（路径已隐藏）')}"
            self.operations[key].append(reason)
            self.changes.append(reason)
        if scope.before_id:
            self._definitions(db, scope)
        if scope.files:
            self._files(db, scope)

    def _definitions(self, db, scope):
        ids = (scope.before_id, scope.after_id)
        docs = _documents(db, scope.project_id).filter(Document.id.in_(ids)).order_by(Document.id).all()
        if len(docs) != 2:
            raise HTTPException(400, "请选择同一活跃项目下两份有效的 OpenAPI 定义")
        self.revisions.extend((d.id, d.version, d.content_hash) for d in docs)
        by_doc = {i: {} for i in ids}
        for spec in db.query(ApiSpec).filter(ApiSpec.document_id.in_(ids)).order_by(ApiSpec.id):
            key = _operation(spec.method, spec.path)
            group = by_doc[spec.document_id]
            if not key or key in group:
                raise HTTPException(400, f"接口定义编号 {spec.document_id} 含重复或无法识别的路径，请先检查定义")
            if spec.parse_issues:
                self.gaps.append(f"接口定义编号 {spec.document_id} 中 {_label(key, '一项接口')} 有解析提示，请核对原文")
            group[key] = spec
        old, new = (by_doc[i] for i in ids)
        if not old or not new:
            raise HTTPException(400, "接口定义缺少可比较的操作，请先核对解析结果")
        count = 0
        for key in sorted(old.keys() | new.keys()):
            label = _label(key, "（路径已隐藏）")
            if key not in old:
                reason = f"新增接口 {label}"
            elif key not in new:
                self.removed.add(key)
                reason = f"删除接口 {label}"
            else:
                fields = _diff(old[key], new[key])
                if not fields:
                    continue
                shown = "、".join(fields[:6])
                suffix = f" 等 {len(fields)} 处" if len(fields) > 6 else ""
                reason = f"修改接口 {label}，变更字段 {shown}{suffix}"
                self.changed.add(key)
            count += 1
            self.operations[key].append(reason)
            self.changes.append(reason)
        if not count:
            self.changes.append("两份定义在已解析的操作、参数、响应和鉴权中未发现差异")

    def _files(self, db, scope):
        scan = _latest(db, scope.project_id)
        files = set(scope.files)
        mapped = set()
        if scan:
            self.revisions.append((scan.id, scan.commit, scan.files))
            self.changes.append(f"源码使用已保存的扫描编号 {scan.id}，请核对快照是否适用于本版")
            if scan.warnings:
                self.gaps.append(f"扫描编号 {scan.id} 存在警告，请核对扫描范围和缺失的映射")
            for row in scan.candidates or []:
                if not isinstance(row, dict):
                    continue
                refs = row.get("source_refs") or []
                matches = {ref["file"] for ref in refs if isinstance(ref, dict) and
                           isinstance(ref.get("file"), str) and ref["file"] in files}
                api = row.get("api") or {}
                key = _operation(api.get("method"), api.get("path")) if isinstance(api, dict) else None
                # The scanner only confirms backend_match after resolving the
                # frontend client's /api base path. Never guess it for other scans.
                if key and api.get("backend_match") is True:
                    key = _operation(api["method"], _frontend_full_path(api["path"]))
                scenario_id = row.get("imported_scenario_id")
                for file in sorted(matches):
                    reason = f"源码 {_label(file, '（路径已隐藏）')} 命中扫描编号 {scan.id}"
                    if key:
                        self.operations[key].append(f"{reason} 的 {_label(key, '接口')}")
                        mapped.add(file)
                    if type(scenario_id) is int and 0 < scenario_id < 2**63:
                        self.scenarios[scenario_id].append(reason)
                        mapped.add(file)
        for file in sorted(files - mapped):
            cause = "还没有源码扫描" if not scan else "没有匹配的接口或场景"
            self.gaps.append(f"{_label(file, '该文件')} {cause}，请人工核对影响范围")


def _credential(value):
    if isinstance(value, list):
        return any(_credential(item) for item in value)
    if isinstance(value, dict):
        return any((executor._is_sensitive_param(field) and item and
                    item not in ("{{token}}", "Bearer {{token}}")) or _credential(item)
                   for field, item in value.items())
    return False


def _case_name(case):
    # A generated title can echo a path parameter, a credential or a private
    # assertion. The review stays actionable via the case ID.
    request = case.request or {}
    hidden = executor._sensitive_values(request)
    for rule in (case.assertions if isinstance(case.assertions, list) else []):
        if isinstance(rule, dict) and assertion_diagnostics.sensitive_path(rule.get("path")):
            hidden.append(str(rule.get("expect", "")))
    if _credential(request) or any(value and value in case.name for value in hidden):
        return f"检查编号 {case.id}"
    # 人工待核对标识由助手追加。只转换该前缀，后续仍完整经过 _label 的脱敏检查。
    return re.sub(r"^待确认\s*·\s*", "待确认：",case.name or "")


def _independent(case, key):
    """No environment is selected here. Actual write policy stays in preview."""
    request = case.request or {}
    if not isinstance(request, dict):
        return ["接口请求配置不完整，请核对方法和路径"]
    try:
        sequence.validate_dependencies([case], sequence=False)
    except sequence.VariableError:
        return ["请求或断言依赖未提供的变量，请核对顺序链的前置提取"]
    if request.get("extract") or request.get("variables"):
        return ["包含响应提取或运行时变量，请在接口回归中检查顺序编排"]
    if not key or not all(isinstance(request.get(k, {}), dict) for k in ("headers", "query", "path_params")):
        return ["接口请求配置不完整，请核对方法和路径"]
    if any(k.lower() in ("x-http-method-override", "x-method-override", "x-http-method")
           for k in request.get("headers", {})) or "_method" in request.get("query", {}):
        return ["存在方法覆盖，请先核对实际调用的接口"]
    template = request.get("path_template")
    if "{" in key:
        if not template or "$" in template:
            return ["路径占位符缺少可解析的模板，请先补齐"]
        for name in path_placeholders(template):
            param = request.get("path_params", {}).get(name)
            value = param.get("value") if isinstance(param, dict) else param
            if value is None or str(value).strip() in ("", ".", ".."):
                return ["路径参数不完整，请核对测试数据"]
    if executor.has_inline_secret(request) or _credential(request):
        return ["请移除内嵌凭据，改用环境令牌"]
    try:
        assertions.validate_assertions(case.assertions)
    except ValueError:
        return ["断言配置无效，请补充可核对的业务结果"]
    code = outcomes.outcome_code(case.assertions)
    return [outcomes.MESSAGES[code]] if code else []


def _blockers(db, case, point, spec, key, scope, targets):
    result = []
    functional = case.case_type == "functional"
    if functional:
        status = {"draft": "草稿", "generated": "草稿", "approved": "已审核",
                  "needs_review": "待复核", "rejected": "已驳回"}.get(case.status, "状态待确认")
        result.append(f"功能用例（{status}），请在用例页核对，不作为接口用例交接")
    elif case.status != "approved" or case.case_type != "api" or (case.version or 0) <= 0:
        result.append("请先核对接口类型、版本并通过审核")
    if case.stale:
        result.append("用例已失效，请核对当前依据")
    if obj_has_unresolved(case):
        result.append("用例有未解决冲突")
    if case.requirement_id:
        rid = case.requirement_id
        if rid not in targets.document_drift:
            req = db.get(Requirement, rid)
            targets.document_drift[rid] = bool(req and req.project_id == scope.project_id and document_changed(db, req))
        if targets.document_drift[rid]:
            result.append("需求文档版本已变或原文不一致，请复核")
    if functional:
        return result
    try:
        targets.revisions.append(candidate.upstream(db, case, point))
    except ValueError:
        result.append("请核对上游测试点、需求审核及当前语义依据")
    if point and point.api_spec_id:
        if not spec or _operation(spec.method, spec.path) != key:
            result.append("关联接口定义不可用或与请求不符")
        elif key in targets.changed and spec.document_id != scope.after_id:
            result.append("仍关联其他版本的接口定义，请按新版复核")
    if key in targets.removed:
        result.append("新版已删除该接口，请确认替代路径")
    return result + _independent(case, key)


def _report(db, scope):
    pid = scope.project_id
    _active(db, pid)
    targets = _Targets(db, scope)
    rows, affected = [], {}
    matched = set()

    def add(kind, ident, name, version, rid, reasons, blockers):
        matched.update(reasons)
        rows.append({"kind": kind, "id": ident, "name": _label(name, f"检查编号 {ident}"),
                     "version": version or 1, "requirement_id": rid,
                     "reasons": list(dict.fromkeys(reasons)), "blockers": blockers,
                     "selectable": kind == "api" and not blockers})

    # Keep missing / invalid parents visible, but never join another project's
    # names, definitions or identifiers into this report.
    point_query = db.query(TestPoint).filter_by(project_id=pid, deleted_at=None)
    cases = db.query(TestCase).filter_by(project_id=pid, deleted_at=None)
    if not targets.operations:
        # A request starting from one requirement should not hydrate every
        # script and request body in the project.
        point_query = point_query.filter(TestPoint.requirement_id.in_(targets.requirements))
        cases = cases.filter(or_(TestCase.requirement_id.in_(targets.requirements),
                                 TestCase.test_point_id.in_(point_query.with_entities(TestPoint.id))))
    points = {point.id: point for point in point_query}
    specs = {s.id: s for s in db.query(ApiSpec).options(load_only(
        ApiSpec.id, ApiSpec.document_id, ApiSpec.method, ApiSpec.path, ApiSpec.spec_hash,
    )).join(Document).filter(
        Document.project_id == pid, Document.deleted_at.is_(None),
        ApiSpec.id.in_({p.api_spec_id for p in points.values() if p.api_spec_id}))}
    req_ids = {ident for ident, in db.query(Requirement.id).filter_by(project_id=pid, deleted_at=None)}
    for case in cases.order_by(TestCase.id):
        point = points.get(case.test_point_id)
        spec = specs.get(point.api_spec_id) if point else None
        req_refs = {case.requirement_id, point.requirement_id if point else None}
        reasons = [text for rid, text in targets.requirements.items() if rid in req_refs]
        request = case.request if isinstance(case.request, dict) else {}
        key = _operation(request.get("method"), request.get("path_template") or request.get("path"))
        if case.case_type != "functional":
            reasons.extend(targets.operations.get(key, []))
        if spec:
            reasons.extend(targets.operations.get(_operation(spec.method, spec.path), []))
        if not reasons:
            continue
        kind = "functional" if case.case_type == "functional" else "api"
        blockers = _blockers(db, case, point, spec, key, scope, targets)
        rid = case.requirement_id if case.requirement_id in req_ids else None
        add(kind, case.id, _case_name(case), case.version, rid, reasons, blockers)
        affected[case.id] = rid
        targets.revisions.append((
            input_contract.case_digest(case, _KEY), case.test_point_id, case.requirement_id,
            point.version if point else None, spec.id if spec else None, spec.spec_hash if spec else None,
        ))
    scenes = db.query(E2EScenario).filter_by(project_id=pid, deleted_at=None).filter(or_(
        E2EScenario.requirement_id.in_(targets.requirements),
        E2EScenario.source_test_case_id.in_(affected), E2EScenario.id.in_(targets.scenarios)))
    for scene in scenes.order_by(E2EScenario.id):
        reasons = list(targets.scenarios.get(scene.id, []))
        if scene.requirement_id in targets.requirements:
            reasons.append(targets.requirements[scene.requirement_id])
        if scene.source_test_case_id in affected:
            reasons.append(f"来源用例编号 {scene.source_test_case_id} 受影响")
        if reasons:
            rid = scene.requirement_id if scene.requirement_id in req_ids else affected.get(scene.source_test_case_id)
            blockers = ["Web 场景请在页面自动化中复核"]
            if not scene.enabled or scene.review_status != "approved":
                blockers.append("场景未启用或未通过审核")
            add("web", scene.id, scene.name, scene.current_version, rid, reasons, blockers)
    for reason in targets.requirements.values():
        if reason not in matched:
            targets.gaps.append(f"{reason} 暂无可关联用例或场景，请补充检查")
    for reasons in targets.operations.values():
        for reason in reasons:
            if reason not in matched:
                targets.gaps.append(f"{reason} 暂无关联用例，请人工核查")
    for reasons in targets.scenarios.values():
        for reason in reasons:
            if reason not in matched:
                targets.gaps.append(f"{reason} 的场景已不可用，请人工核查")
    report = {"project_id": pid, "changes": list(dict.fromkeys(targets.changes)),
              "gaps": list(dict.fromkeys(targets.gaps)), "candidates": rows, "release_authorized": False}
    # Opaque, process-local, and sensitive to edits even without a version bump.
    fingerprint = input_contract._digest([scope.model_dump(), report, targets.revisions], _KEY)
    return {**report, "fingerprint": fingerprint}


@router.post("/impact")
def impact(scope: ImpactScope, db: Session = Depends(get_db)):
    return _report(db, scope)


@router.post("/impact/confirm")
def confirm_impact(payload: ImpactConfirmation, db: Session = Depends(get_db)):
    ids = payload.case_ids
    if len(ids) != len(set(ids)):
        raise HTTPException(400, "请勿重复选择接口用例")
    try:
        report = _report(db, payload.scope)
    except HTTPException as exc:
        raise HTTPException(409, "项目或来源已变化，请重新分析") from exc
    if not hmac.compare_digest(report["fingerprint"].encode(), payload.fingerprint.encode()):
        raise HTTPException(409, "变更范围或候选已变化，请重新分析")
    available = {row["id"] for row in report["candidates"] if row["selectable"]}
    if not set(ids) <= available:
        raise HTTPException(400, "仅可交接本次候选中可独立预演的接口用例")
    return {"project_id": payload.scope.project_id, "case_ids": ids, "fingerprint": report["fingerprint"]}
