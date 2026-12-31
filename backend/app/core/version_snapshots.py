"""保存时显式列出历史版本字段。运行快照、人工回滚和评测样本各自保留独立格式。"""
from app.models import E2EScenario, TestCase


def api_case(case: TestCase) -> dict:
    return {
        "name": case.name,
        "request": case.request,
        "assertions": case.assertions,
        "level": case.level,
        "status": case.status,
        "review_reason": case.review_reason,
        "version": case.version,
    }


def web_scenario(scenario: E2EScenario) -> dict:
    return {
        "project_id": scenario.project_id,
        "module": scenario.module,
        "name": scenario.name,
        "code": scenario.code,
        "description": scenario.description,
        "priority": scenario.priority,
        "preconditions": scenario.preconditions or [],
        "steps": scenario.steps or [],
        "cleanup_steps": scenario.cleanup_steps or [],
        "enabled": scenario.enabled,
        "requires_write": scenario.requires_write,
        "requirement_id": scenario.requirement_id,
        "schema_version": scenario.schema_version or "1.0",
        "suggested_mode": scenario.suggested_mode,
        "source_type": scenario.source_type,
        "source_test_case_id": scenario.source_test_case_id,
        "source_test_point_id": scenario.source_test_point_id,
        "source_case_version": scenario.source_case_version,
        "source_case_hash": scenario.source_case_hash,
        "source_meta": scenario.source_meta,
    }
