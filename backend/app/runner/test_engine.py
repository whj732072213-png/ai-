import json
import os

import allure
import pytest

from app.core.db import SessionLocal
from app.models import Environment, Execution, ExecutionResult, TestCase
from app.runner.executor import execute_case

SEVERITY = {"P0": allure.severity_level.BLOCKER, "P1": allure.severity_level.CRITICAL, "P2": allure.severity_level.NORMAL, "P3": allure.severity_level.MINOR}


def _load():
    raw = os.environ.get("ATP_RUN_EXECUTION_ID")
    if not raw:
        return None
    with SessionLocal() as db:
        execution = db.get(Execution, int(raw))
        if execution is None:
            return None
        cases = db.query(TestCase).filter(TestCase.id.in_(execution.case_ids or [])).all()
        environment = db.get(Environment, execution.environment_id) if execution.environment_id else None
        base_url = environment.base_url if environment else ""
        token = environment.static_token if environment else ""
        allow_hosts = list(environment.allow_hosts or []) if environment else []
        timeout = environment.timeout if environment else None
        max_response_bytes = environment.max_response_bytes if environment else None
    return int(raw), cases, base_url, token, allow_hosts, timeout, max_response_bytes


DATA = _load()


def _record(execution_id: int, case, result: dict) -> None:
    with SessionLocal() as db:
        db.add(
            ExecutionResult(
                execution_id=execution_id,
                case_id=case.id,
                status=result["status"],
                duration_ms=result["duration_ms"],
                error_message=result["error_message"],
                request_snapshot=result["request_snapshot"],
                response_snapshot=result["response_snapshot"],
                level=case.level,
                source=case.source_ref,
            )
        )
        db.commit()


if DATA and DATA[1]:
    EXECUTION_ID, CASES, BASE_URL, TOKEN, ALLOW_HOSTS, TIMEOUT, MAX_RESPONSE_BYTES = DATA

    @allure.feature("接口自动化")
    @pytest.mark.parametrize("case", CASES, ids=[f"case{c.id}-{c.level}" for c in CASES])
    def test_api_case(case):
        allure.dynamic.title(case.name)
        allure.dynamic.severity(SEVERITY.get(case.level, allure.severity_level.NORMAL))
        allure.dynamic.tag(case.source_ref or "unknown")
        try:
            result = execute_case(
                case.request,
                case.assertions,
                base_url=BASE_URL,
                token=TOKEN,
                allow_hosts=ALLOW_HOSTS,
                timeout=TIMEOUT,
                max_response_bytes=MAX_RESPONSE_BYTES,
            )
        except Exception as exc:  # noqa: BLE001
            # 断言配置异常等逃逸异常必须落一条 error 结果，避免汇总静默缺行
            result = {
                "status": "error",
                "duration_ms": 0,
                "error_message": f"用例执行异常: {exc}",
                "request_snapshot": {},
                "response_snapshot": {},
            }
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
