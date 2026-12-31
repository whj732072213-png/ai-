import json
import os
from copy import deepcopy
from dataclasses import dataclass, field

import allure
import pytest

from app.core.db import SessionLocal
from app.models import Environment, Execution, ExecutionResult, Project, TestCase
from app.runner.executor import execute_case
from app.runner import input_contract
from app.runner.outcomes import outcome_gaps
from app.runner.assertion_diagnostics import KEY as DIAGNOSTICS_KEY

SEVERITY = {"P0": allure.severity_level.BLOCKER, "P1": allure.severity_level.CRITICAL, "P2": allure.severity_level.NORMAL, "P3": allure.severity_level.MINOR}


@dataclass
class PreparedCase:
    id: int
    name: str
    level: str
    source_ref: str
    version: int | None
    target_id: str
    request: dict = field(repr=False)
    assertions: list = field(repr=False)
    outcome_code: str = ""


@dataclass
class PreparedRun:
    execution_id: int
    cases: list
    base_url: str
    token: str = field(repr=False)
    allow_hosts: list
    timeout: float | None
    max_response_bytes: int | None
    contract: dict
    key: str = field(repr=False)
    load_errors: dict[int, str]
    context: object = field(default=None, repr=False)
    probe_stopped: bool = False


def _load():
    raw = os.environ.get("ATP_RUN_EXECUTION_ID")
    if not raw:
        return None
    with SessionLocal() as db:
        execution = db.get(Execution, int(raw))
        if execution is None:
            return None
        key = os.environ.get("ATP_RUN_INPUT_KEY", "")
        contract = input_contract.load_contract(execution, os.environ.get("ATP_RUN_INPUT_MANIFEST", ""), key)
        current_cases = {case.id: case for case in db.query(TestCase).filter(TestCase.id.in_(execution.case_ids or [])).all()}
        environment = db.get(Environment, execution.environment_id) if execution.environment_id else None
        project = db.get(Project, contract["project_id"]) if contract["project_id"] is not None else None
        base_url = environment.base_url if environment else ""
        token = environment.static_token if environment else ""
        allow_hosts = list(environment.allow_hosts or []) if environment else []
        timeout = environment.timeout if environment else None
        max_response_bytes = environment.max_response_bytes if environment else None
        cases = []
        load_errors = {}
        gaps = outcome_gaps([current_cases[it["id"]] for it in contract["cases"] if it["id"] in current_cases],
                            sequence=contract.get("execution_mode") == "sequence")
        for item in contract["cases"]:
            case = current_cases.get(item["id"])
            error = input_contract.dispatch_error(execution, case, environment, contract, key, project)
            if error:
                load_errors[item["id"]] = error
            # Plain copied data cannot be silently refreshed from a later DB
            # session. Missing rows still produce one explicit error result.
            cases.append(PreparedCase(
                id=item["id"], version=item["version"], target_id=input_contract.target_id(base_url),
                name=case.name if case is not None and not error else f"用例 #{item['id']}",
                level=case.level if case is not None else "",
                source_ref=case.source_ref if case is not None else "",
                request=deepcopy(case.request) if case is not None and not error else {},
                outcome_code=gaps.get(item["id"], ""),
                assertions=deepcopy(case.assertions) if case is not None and not error else [],
            ))
    from app.runner.sequence import SequenceContext
    context = SequenceContext(token) if contract.get("execution_mode") == "sequence" else None
    return PreparedRun(int(raw), cases, base_url, token, allow_hosts, timeout, max_response_bytes, contract, key, load_errors, context)


DATA = _load()


def _blocked_result(message: str) -> dict:
    return {"status": "error", "duration_ms": 0, "error_message": message,
            "request_snapshot": {}, "response_snapshot": {}}


def _dispatch_prepared_case(data: PreparedRun, case) -> dict:
    if case.id in data.load_errors:
        return _blocked_result(data.load_errors[case.id])
    # This is a dispatch checkpoint, not a promise to recall an HTTP request
    # already sent. Each fresh session observes review/cancel/config changes.
    with SessionLocal() as db:
        execution = db.get(Execution, data.execution_id)
        current = db.get(TestCase, case.id)
        environment = db.get(Environment, data.contract["environment_id"]) if data.contract["environment_id"] else None
        project = db.get(Project, data.contract["project_id"]) if data.contract["project_id"] is not None else None
        error = input_contract.dispatch_error(execution, current, environment, data.contract, data.key, project)
        if not error:
            from app.runner.service import ExecutionSelectionChangedError, _upstream_exclusions
            try:
                stale, conflicts = _upstream_exclusions(db, [current])
            except ExecutionSelectionChangedError:
                return _blocked_result("执行依据已变化，未发送请求，请重新核对清单")
            if stale or conflicts:
                error = "上游需求、测试点或规则依据已变化，未发送请求"
        if not error and "candidate_digest" in data.contract:
            from app.models import TestPoint
            from app.reports.candidate import upstream
            item = next(i for i in data.contract["cases"] if i["id"] == case.id)
            try:
                if item["upstream"] != upstream(db, current, db.get(TestPoint, current.test_point_id)):
                    error = "清单关联或上游版本变化，未发送请求"
            except ValueError:
                error = "清单上游审核或关联已失效，未发送请求"
    if error:
        return _blocked_result(error)
    try:
        return execute_case(
            case.request, case.assertions, base_url=data.base_url, token=data.token,
            allow_hosts=data.allow_hosts, timeout=data.timeout, max_response_bytes=data.max_response_bytes,
            **({"context": data.context} if data.context is not None else {}),
        )
    except Exception as exc:  # noqa: BLE001
        # Unhandled libraries may put full requests/credentials into exception
        # text; the type is sufficient to identify this unexpected failure.
        return _blocked_result(f"用例执行异常（{type(exc).__name__}），请检查用例配置")


def _sample(data):
    from datetime import datetime
    from app.runner import build_probe
    from app.models import TestPoint
    from app.reports.candidate import upstream

    item = data.contract["probe"]
    try:
        with SessionLocal() as db:
            execution = db.get(Execution, data.execution_id)
            probe = db.get(TestCase, item["id"])
            env = db.get(Environment, data.contract["environment_id"])
            project = db.get(Project, data.contract["project_id"])
            if input_contract.dispatch_error(execution, probe, env, data.contract, data.key, project, probing=True):
                raise ValueError("invalid source")
            if upstream(db, probe, db.get(TestPoint, probe.test_point_id)) != item["upstream"]:
                raise ValueError("changed source")
            build = execution.candidate_binding["build"]
            path, field = build_probe.source(probe, build, data.base_url)
    except ValueError:
        return {"status": "unavailable", "at": datetime.utcnow().isoformat()}
    return build_probe.check(data, path, field, build)


def _with_probe(data, case):
    import time

    if data.probe_stopped:
        return _blocked_result("前序版本回查失败，未发送请求")
    cid = data.contract["probe"]["id"]
    started = time.monotonic()
    record = {"case_id": cid, "before": _sample(data)}
    if record["before"]["status"] != "matched":
        data.probe_stopped = True
        result = _blocked_result("执行前版本回查不匹配或不可用，未发送业务请求")
    else:
        if case.id == cid:
            # The first read already evaluated both assertions. Never send the
            # normal environment token or persist the public endpoint's body.
            result = dict(status="passed", duration_ms=int((time.monotonic() - started) * 1000),
                          error_message="", request_snapshot=dict(case.request), response_snapshot={"status_code": 200})
        else:
            result = _dispatch_prepared_case(data, case)
        record["after"] = _sample(data)
        if record["after"]["status"] != "matched":
            data.probe_stopped = True
            if result["status"] == "passed":
                result["status"] = "error"
            result["error_message"] = ("执行后版本回查不匹配或不可用，请核对已发请求及清理情况。"
                                       + (result["error_message"] or ""))
    result["request_snapshot"]["build_probe"] = record
    return result


def _execute_prepared_case(data: PreparedRun, case) -> dict:
    if data.context is not None and data.context.failed:
        step = getattr(data.context, "failed_step", None)
        prefix = f"第 {step} 步失败" if step else "前置步骤失败"
        return _blocked_result(f"{prefix}，本步骤未发送请求；请处理失败原因后重新执行整条链")
    result = _with_probe(data, case) if "probe" in data.contract else _dispatch_prepared_case(data, case)
    # Frozen dispatch-plan order, never latest case order or result-page index.
    diagnostics = result.get("response_snapshot",{}).get(DIAGNOSTICS_KEY)
    if result["status"] != "passed":
        step = next((i for i, prepared in enumerate(data.cases, 1) if prepared is case), None)
        if isinstance(diagnostics, dict) and step is not None:
            diagnostics["step"] = step
    if data.context is not None and result["status"] != "passed":
        data.context.failed = True
        data.context.failed_step = step
    return result


def _record(execution_id: int, case, result: dict) -> None:
    with SessionLocal() as db:
        db.add(
            ExecutionResult(
                execution_id=execution_id,
                case_id=case.id,
                status=result["status"],
                duration_ms=result["duration_ms"],
                error_message=result["error_message"],
                request_snapshot={**result["request_snapshot"], "case_version": case.version,
                                  **({"outcome_code": case.outcome_code} if case.outcome_code else {}),
                                  "target_id": case.target_id},
                response_snapshot=result["response_snapshot"],
                level=case.level,
                source=case.source_ref,
            )
        )
        db.commit()


if DATA and DATA.cases:
    EXECUTION_ID, CASES = DATA.execution_id, DATA.cases

    @allure.feature("接口自动化")
    @pytest.mark.parametrize("case", CASES, ids=[f"case{c.id}-{c.level}" for c in CASES])
    def test_api_case(case):
        allure.dynamic.title(case.name)
        allure.dynamic.severity(SEVERITY.get(case.level, allure.severity_level.NORMAL))
        allure.dynamic.tag(case.source_ref or "unknown")
        result = _execute_prepared_case(DATA, case)
        _record(EXECUTION_ID, case, result)
        allure.attach(
            json.dumps(result["response_snapshot"], ensure_ascii=False, default=str),
            name="response",
            attachment_type=allure.attachment_type.JSON,
        )
        assert result["status"] == "passed", result["error_message"]

else:

    def test_no_execution():
        pytest.skip("ATP_RUN_EXECUTION_ID not set or no cases")
