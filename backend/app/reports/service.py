"""需求覆盖与统一只读报告（方案 59 · 迭代 3）。

只聚合既有资产与执行事实：不修改需求/用例/场景/执行，不生成 AI 结论，
不替代评测中心报告与执行中心/E2E 报告。
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.review import UNREVIEWED
from app.reports.evidence import EvidenceIndex
from app.models import (
    E2EArtifact,
    E2ERun,
    E2EScenario,
    E2EStepResult,
    Execution,
    ExecutionResult,
    Requirement,
    TestCase,
    TestPoint,
)

STATE_LABELS = {
    "no_testpoint": "无测试点",
    "no_case": "无用例",
    "pending_review": "待审核",
    "not_executed": "未执行",
    "insufficient": "证据不足",
    "needs_review": "复跑待复核",
    "passed": "检查通过",
    "failed": "失败",
    "partial": "部分失败",
}


def _project_filter(query, model, project_id: int | None):
    if project_id is None or project_id == 0:
        return query
    if project_id == -1:
        return query.filter(model.project_id.is_(None))
    return query.filter(model.project_id == project_id)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _scenario_status_map(db: Session, run_ids: list[int]) -> dict[tuple[int, int], str]:
    """最近 500 条执行中，每个场景取最新一条（只读扫描快照 JSON）。"""
    if not run_ids:
        return {}
    rows = (
        db.query(E2EStepResult)
        .filter(E2EStepResult.run_id.in_(run_ids), E2EStepResult.action == "scenario:result")
        .all()
    )
    return {
        (row.run_id, row.scenario_id): (row.status or "").lower()
        for row in rows
        if row.scenario_id is not None
    }


def _latest_api_results(db: Session, case_ids: list[int], project_id: int | None) -> tuple[dict[int, tuple], list[tuple]]:
    """返回 {case_id: (ExecutionResult, Execution)} 与原始结果行（最新优先级）。"""
    if not case_ids:
        return {}, []
    rows = (
        db.query(ExecutionResult, Execution)
        .join(Execution, Execution.id == ExecutionResult.execution_id)
        .filter(ExecutionResult.case_id.in_(case_ids), Execution.project_id == project_id)
        .order_by(Execution.started_at.desc(), Execution.id.desc(), ExecutionResult.id.desc())
        .all()
    )
    latest: dict[int, tuple] = {}
    for result, execution in rows:
        if result.case_id is not None and result.case_id not in latest:
            latest[result.case_id] = (result, execution)
    return latest, rows


def _exec_status(result: ExecutionResult | None, execution: Execution | None) -> str:
    if result is not None and (result.status or "").strip():
        return (result.status or "").strip().lower()
    if execution is not None:
        return (execution.status or "").strip().lower()
    return ""


def coverage(db: Session, *, project_id: int | None = 0, document_id: int | None = None, module: str | None = None) -> dict:
    query = db.query(Requirement).filter(Requirement.deleted_at.is_(None))
    query = _project_filter(query, Requirement, project_id)
    if document_id is not None:
        query = query.filter(Requirement.document_id == document_id)
    if module:
        query = query.filter(Requirement.module_name == module)
    requirements = query.order_by(Requirement.id.desc()).all()
    req_ids = [item.id for item in requirements]
    owners = {item.id: item.project_id for item in requirements}

    points = (
        db.query(TestPoint).filter(TestPoint.requirement_id.in_(req_ids), TestPoint.deleted_at.is_(None)).all()
        if req_ids
        else []
    )
    points = [a for a in points if a.project_id == owners[a.requirement_id]]
    points_by_req: dict[int, list[TestPoint]] = {}
    for point in points:
        points_by_req.setdefault(point.requirement_id, []).append(point)

    cases = (
        db.query(TestCase).filter(TestCase.requirement_id.in_(req_ids), TestCase.deleted_at.is_(None)).all()
        if req_ids
        else []
    )
    cases = [a for a in cases if a.project_id == owners[a.requirement_id]]
    cases_by_req: dict[int, list[TestCase]] = {}
    for case in cases:
        cases_by_req.setdefault(case.requirement_id, []).append(case)

    scenarios = (
        db.query(E2EScenario).filter(E2EScenario.requirement_id.in_(req_ids), E2EScenario.deleted_at.is_(None)).all()
        if req_ids
        else []
    )
    scenarios = [a for a in scenarios if a.project_id == owners[a.requirement_id]]
    scenarios_by_req: dict[int, list[E2EScenario]] = {}
    for scenario in scenarios:
        scenarios_by_req.setdefault(scenario.requirement_id, []).append(scenario)
    evidence_index = EvidenceIndex(db, cases, scenarios)

    items = []
    summary = {
        "requirements": len(requirements),
        "with_testpoint": 0,
        "with_case": 0,
        "with_approved_case": 0,
        "unreviewed_points": 0,
        "unreviewed_cases": 0,
        "with_scenario": 0,
        "with_approved_scenario": 0,
        "executed": 0,
        "passed": 0,
        "insufficient": 0,
        "needs_review": 0,
        "failed": 0,
        "partial": 0,
        "not_executed": 0,
        "uncovered": 0,
        "api_cases": len([case for case in cases if case.case_type == "api"]),
        "functional_cases": len([case for case in cases if case.case_type == "functional"]),
        "testpoints": len(points),
        "scenarios": len(scenarios),
    }
    uncovered_items: list[dict] = []
    for requirement in requirements:
        req_points = points_by_req.get(requirement.id, [])
        req_cases = cases_by_req.get(requirement.id, [])
        req_scenarios = scenarios_by_req.get(requirement.id, [])
        usable_cases = [case for case in req_cases if case.status == "approved" and not case.stale]
        approved_scenarios = [s for s in req_scenarios if s.review_status == "approved" and s.enabled]
        state, executions, evidence = evidence_index.assess(requirement, req_points, usable_cases, approved_scenarios)
        if not req_cases and req_points and state == "pending_review":
            state = "no_case"
        last_execution = None
        if executions:
            last_execution = sorted(executions, key=lambda item: item.get("finished_at") or "", reverse=True)[0]
        row = {
            "requirement": {
                "id": requirement.id,
                "title": requirement.title,
                "module_name": requirement.module_name,
                "priority": requirement.priority,
                "review_status": requirement.review_status,
                "stale": bool(requirement.stale),
                "document_id": requirement.document_id,
                "project_id": requirement.project_id,
            },
            "counts": {
                "testpoints": len(req_points),
                "unreviewed_points": sum(not p.stale and p.review_status in UNREVIEWED for p in req_points),
                "cases": len(req_cases),
                "unreviewed_cases": sum(not c.stale and c.status in UNREVIEWED for c in req_cases),
                "functional_cases": len([case for case in req_cases if case.case_type == "functional"]),
                "api_cases": len([case for case in req_cases if case.case_type == "api"]),
                "approved_cases": len(usable_cases),
                "scenarios": len(req_scenarios),
                "approved_scenarios": len(approved_scenarios),
            },
            "coverage_state": state,
            "evidence": evidence,
            "coverage_label": STATE_LABELS.get(state, state),
            "executed": bool(executions),
            "last_execution": last_execution,
        }
        items.append(row)
        summary["unreviewed_points"] += row["counts"]["unreviewed_points"]
        summary["unreviewed_cases"] += row["counts"]["unreviewed_cases"]
        if req_points:
            summary["with_testpoint"] += 1
        if req_cases:
            summary["with_case"] += 1
        if usable_cases:
            summary["with_approved_case"] += 1
        if req_scenarios:
            summary["with_scenario"] += 1
        if approved_scenarios:
            summary["with_approved_scenario"] += 1
        if executions:
            summary["executed"] += 1
        if state in ("passed", "failed", "partial", "not_executed", "insufficient", "needs_review"):
            summary[state] += 1
        if not req_cases:
            summary["uncovered"] += 1
            uncovered_items.append({"id": requirement.id, "title": requirement.title, "state": state})
    return {
        "summary": {**summary, "coverage_note": "仅汇总当前已审检查。未绑定候选构建，不代表版本验收通过。"},
        "items": items,
        "uncovered": uncovered_items[:200],
        "filters": {"project_id": project_id, "document_id": document_id, "module": module},
    }


def _artifact_rows(db: Session, run_ids: list[int]) -> dict[int, list[dict]]:
    if not run_ids:
        return {}
    rows = db.query(E2EArtifact).filter(E2EArtifact.run_id.in_(run_ids)).order_by(E2EArtifact.id.asc()).all()
    result: dict[int, list[dict]] = {}
    for artifact in rows:
        result.setdefault(artifact.run_id, []).append(
            {
                "id": artifact.id,
                "artifact_type": artifact.artifact_type,
                "file_size": artifact.file_size,
                "download_url": f"/api/e2e/runs/{artifact.run_id}/artifacts/{artifact.id}/download",
            }
        )
    return result


def requirement_trace(db: Session, requirement_id: int, *, limit: int = 10) -> dict | None:
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        return None
    points = (
        db.query(TestPoint)
        .filter(TestPoint.project_id == requirement.project_id, TestPoint.requirement_id == requirement.id, TestPoint.deleted_at.is_(None))
        .order_by(TestPoint.id.desc())
        .all()
    )
    cases = (
        db.query(TestCase)
        .filter(TestCase.project_id == requirement.project_id, TestCase.requirement_id == requirement.id, TestCase.deleted_at.is_(None))
        .order_by(TestCase.id.desc())
        .all()
    )
    scenario_query = db.query(E2EScenario).filter(
        E2EScenario.project_id == requirement.project_id, E2EScenario.deleted_at.is_(None)
    )
    case_ids = [case.id for case in cases]
    if case_ids:
        scenario_query = scenario_query.filter(
            or_(
                E2EScenario.requirement_id == requirement.id,
                E2EScenario.source_test_case_id.in_(case_ids),
            )
        )
    else:
        scenario_query = scenario_query.filter(E2EScenario.requirement_id == requirement.id)
    scenarios = scenario_query.order_by(E2EScenario.id.desc()).all()
    latest_api, api_rows = _latest_api_results(db, case_ids, requirement.project_id)
    all_runs = (
        db.query(E2ERun)
        .filter(E2ERun.project_id == requirement.project_id)
        .order_by(E2ERun.id.desc())
        .limit(500)
        .all()
    )
    scenario_ids = {scenario.id for scenario in scenarios}
    runs = [run for run in all_runs if any((item or {}).get("scenario_id") in scenario_ids for item in (run.scenario_snapshot or []))][:limit]
    artifacts = _artifact_rows(db, [run.id for run in runs])
    scenario_statuses = _scenario_status_map(db, [run.id for run in runs])
    return {
        "requirement": {
            "id": requirement.id,
            "title": requirement.title,
            "description": requirement.description,
            "module_name": requirement.module_name,
            "priority": requirement.priority,
            "review_status": requirement.review_status,
            "stale": bool(requirement.stale),
            "project_id": requirement.project_id,
            "document_id": requirement.document_id,
        },
        "testpoints": [
            {
                "id": point.id,
                "title": point.title,
                "review_status": point.review_status,
                "stale": bool(point.stale),
                "category": point.category,
                "priority": point.priority,
            }
            for point in points
        ],
        "cases": [
            {
                "id": case.id,
                "name": case.name,
                "case_type": case.case_type,
                "status": case.status,
                "stale": bool(case.stale),
                "version": case.version,
                "steps_count": len(case.steps or []),
                "expected_result": (case.expected_result or "")[:300],
                "last_execution": (
                    {
                        "execution_id": latest_api[case.id][1].id,
                        "result_id": latest_api[case.id][0].id,
                        "status": _exec_status(*latest_api[case.id]),
                        "finished_at": _iso(latest_api[case.id][1].finished_at or latest_api[case.id][1].started_at),
                    }
                    if case.id in latest_api
                    else None
                ),
            }
            for case in cases
        ],
        "scenarios": [
            {
                "id": scenario.id,
                "name": scenario.name,
                "code": scenario.code,
                "review_status": scenario.review_status,
                "requires_write": bool(scenario.requires_write),
                "source_type": scenario.source_type,
                "source_test_case_id": scenario.source_test_case_id,
                "current_version": scenario.current_version,
                "enabled": bool(scenario.enabled),
                "last_run": next(
                    (
                        {"id": run.id, "status": scenario_statuses.get((run.id, scenario.id), "unknown"), "finished_at": _iso(run.finished_at or run.started_at)}
                        for run in runs
                        if any((item or {}).get("scenario_id") == scenario.id for item in (run.scenario_snapshot or []))
                    ),
                    None,
                ),
            }
            for scenario in scenarios
        ],
        "api_executions": [
            {
                "execution_id": execution.id,
                "result_id": result.id,
                "case_id": result.case_id,
                "status": _exec_status(result, execution),
                "finished_at": _iso(execution.finished_at or execution.started_at),
                "error_message": (result.error_message or "")[:300],
            }
            for result, execution in api_rows[:limit]
        ],
        "e2e_runs": [
            {
                "id": run.id,
                "status": run.status,
                "finished_at": _iso(run.finished_at or run.started_at),
                "duration_ms": run.duration_ms,
                "passed_count": run.passed_count,
                "failed_count": run.failed_count,
                "error_count": run.error_count,
                "skipped_count": run.skipped_count,
                "scenario_ids": [
                    item.get("scenario_id")
                    for item in (run.scenario_snapshot or [])
                    if item.get("scenario_id") in scenario_ids
                ],
                "artifacts": artifacts.get(run.id, []),
            }
            for run in runs
        ],
    }
