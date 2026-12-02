"""AI 评测中心 · 服务层：任务创建、执行（后台线程）、报告聚合、人工复核。

只读评测：不修改正式 TestCase / 审核状态 / 保护字段。
"""

import threading
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.evaluation import metrics
from app.evaluation.schemas import EvaluationRunIn
from app.models import (
    EvaluationRun,
    EvaluationSampleResult,
    Project,
    Requirement,
    TestCase,
    TestPoint,
)

STALE_RUNNING_CUTOFF_MINUTES = 30


def _restore_stale_running(db: Session) -> None:
    cutoff = datetime.utcnow() - timedelta(minutes=STALE_RUNNING_CUTOFF_MINUTES)
    stale = (
        db.query(EvaluationRun)
        .filter(EvaluationRun.status == "running", EvaluationRun.started_at < cutoff)
        .all()
    )
    for run in stale:
        run.status = "failed"
        run.error_message = "评测超时或进程中断"
        run.finished_at = datetime.utcnow()
    if stale:
        db.commit()


def _case_snapshot(case: TestCase) -> dict:
    return {
        "case_id": case.id,
        "name": case.name,
        "case_type": case.case_type,
        "steps": list(case.steps or []),
        "preconditions": list(case.preconditions or []),
        "expected_result": case.expected_result or "",
        "requirement_id": case.requirement_id,
        "test_point_id": case.test_point_id,
        "level": case.level,
        "scenario_type": case.scenario_type,
    }


def _resolve_cases(db: Session, payload: EvaluationRunIn) -> tuple[list[TestCase], str | None]:
    query = db.query(TestCase).filter(
        TestCase.project_id == payload.project_id,
        TestCase.case_type == "functional",
        TestCase.deleted_at.is_(None),
        TestCase.stale.is_(False),
    )
    if payload.source_type == "generation_batch":
        try:
            batch_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "generation_batch 来源需要有效批次编号"
        query = query.filter(TestCase.batch_id == batch_id)
    elif payload.source_type == "requirement":
        try:
            requirement_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "requirement 来源需要有效需求编号"
        if db.get(Requirement, requirement_id) is None:
            return [], "需求不存在"
        query = query.filter(TestCase.requirement_id == requirement_id)
    elif payload.source_type == "manual_selection":
        if not payload.case_ids:
            return [], "手动选择至少需要一条用例"
        query = query.filter(TestCase.id.in_(payload.case_ids))
    cases = query.order_by(TestCase.id).limit(max(1, min(payload.sample_limit, 500))).all()
    return cases, None


def create_run(db: Session, payload: EvaluationRunIn) -> tuple[EvaluationRun | None, str | None]:
    _restore_stale_running(db)
    if db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    if not any(payload.metrics.values()):
        return None, "至少开启一项评测指标"
    cases, error = _resolve_cases(db, payload)
    if error:
        return None, error
    if not cases:
        if payload.source_type == "manual_selection" and payload.case_ids:
            existing_ids = {
                row[0]
                for row in db.query(TestCase.id)
                .filter(TestCase.id.in_(payload.case_ids), TestCase.deleted_at.is_(None))
                .all()
            }
            if existing_ids:
                return None, "所选用例不属于该项目或不是有效功能用例"
        return None, "没有匹配到可评测的功能用例（仅纳入未删除、未失效的功能用例）"
    if payload.source_type == "manual_selection":
        ids = {case.id for case in cases}
        invalid = [case_id for case_id in payload.case_ids if case_id not in ids]
        if invalid:
            return None, f"用例不属于该项目或类型不符：{invalid[:5]}"
    run = EvaluationRun(
        project_id=payload.project_id,
        name=payload.name or f"功能用例质量评测-{datetime.utcnow().isoformat(timespec='seconds')}",
        target_type="functional_testcase",
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        status="pending",
        config_snapshot={"metrics": payload.metrics},
        target_snapshot=[_case_snapshot(case) for case in cases],
        total_samples=len(cases),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run, None


def _metric_summary(results: list[dict], total_samples: int) -> dict:
    summary: dict = {}
    for code in ("structure_completeness", "association", "expected_verifiability", "traceability"):
        relevant = [result for result in results if code in result]
        numerator = sum(1 for result in relevant if result[code]["status"] == "passed")
        denominator = sum(1 for result in relevant if result[code]["status"] in ("passed", "failed", "needs_review"))
        summary[code] = {
            "numerator": numerator,
            "denominator": denominator,
            "value": round(numerator * 100 / denominator, 1) if denominator else None,
            "skipped": sum(1 for result in relevant if result[code]["status"] == "skipped"),
        }
    verifiability = [result["expected_verifiability"] for result in results if "expected_verifiability" in result]
    summary["expected_verifiability"]["passed_count"] = sum(1 for item in verifiability if item["status"] == "passed")
    summary["expected_verifiability"]["vague_count"] = sum(1 for item in verifiability if item["status"] == "needs_review")
    summary["expected_verifiability"]["failed_count"] = sum(1 for item in verifiability if item["status"] == "failed")
    duplicate_count = sum(1 for result in results if result.get("duplicate_candidate"))
    summary["duplicate_detection"] = {
        "count": duplicate_count,
        "denominator": total_samples,
        "value": round(duplicate_count * 100 / total_samples, 1) if total_samples else None,
    }
    return summary


def _execute_samples(db: Session, run: EvaluationRun) -> None:
    snapshots = list(run.target_snapshot or [])
    enabled = (run.config_snapshot or {}).get("metrics") or {}
    valid_requirement_ids = {
        req.id
        for req in db.query(Requirement)
        .filter(Requirement.project_id == run.project_id, Requirement.deleted_at.is_(None))
        .all()
    }
    points = db.query(TestPoint).filter(TestPoint.project_id == run.project_id, TestPoint.deleted_at.is_(None)).all()
    valid_point_ids = {point.id for point in points}
    point_to_requirement = {point.id: point.requirement_id for point in points}

    duplicate_report = metrics.metric_duplicate(snapshots)
    duplicate_indexes = {group["sample_index"] for group in duplicate_report["groups"]}

    for index, snapshot in enumerate(snapshots):
        rule_results: dict = {}
        issue_codes: list[str] = []
        if enabled.get("structure_completeness", True):
            rule_results["structure_completeness"] = metrics.metric_structure(snapshot)
        if enabled.get("association", True):
            rule_results["association"] = metrics.metric_association(snapshot, valid_requirement_ids, valid_point_ids)
        if enabled.get("expected_verifiability", True):
            rule_results["expected_verifiability"] = metrics.metric_expected_verifiability(snapshot)
        if enabled.get("traceability", True):
            rule_results["traceability"] = metrics.metric_traceability(snapshot, valid_requirement_ids, point_to_requirement)
        if enabled.get("duplicate_detection", True):
            rule_results["duplicate_candidate"] = index in duplicate_indexes
            if index in duplicate_indexes:
                issue_codes.append("duplicate_candidate")
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("issues"):
                issue_codes.extend(item["issues"])
        status = metrics.overall_status(
            [
                item
                for item in rule_results.values()
                if isinstance(item, dict) and "status" in item
            ]
        )
        db.add(
            EvaluationSampleResult(
                run_id=run.id,
                target_ref=f"case:{snapshot.get('case_id')}",
                target_snapshot=snapshot,
                rule_results=rule_results,
                overall_status=status,
                issue_codes=sorted(set(issue_codes)),
            )
        )
        run.completed_samples = index + 1
        if status == "failed":
            run.failed_samples = (run.failed_samples or 0) + 1
        elif status == "skipped":
            run.skipped_samples = (run.skipped_samples or 0) + 1
        db.commit()

    results = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all()
    payloads = [{**(item.rule_results or {})} for item in results]
    run.metric_summary = _metric_summary(payloads, len(snapshots))
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


def _guarded_execute(db: Session, run_id: int) -> None:
    """执行评测并保证失败兜底：任何异常都落到 failed 状态，不会卡 running。"""
    run = db.get(EvaluationRun, run_id)
    if run is None:
        return
    try:
        _execute_samples(db, run)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        run = db.get(EvaluationRun, run_id)
        if run is not None:
            run.status = "failed"
            run.error_message = str(exc)[:500]
            run.finished_at = datetime.utcnow()
            db.commit()


def run_evaluation(run_id: int) -> None:
    db = SessionLocal()
    try:
        _guarded_execute(db, run_id)
    finally:
        db.close()


def execute_run(db: Session, run_id: int, *, wait: bool = False) -> tuple[dict, int]:
    _restore_stale_running(db)
    if db.get(EvaluationRun, run_id) is None:
        return {"ok": False, "error": "评测任务不存在"}, 404

    # B1 原子抢占：只有 pending/failed 能抢到 running，避免并发重复执行
    claimed = db.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == run_id, EvaluationRun.status.in_(("pending", "failed")))
        .values(
            status="running",
            started_at=datetime.utcnow(),
            error_message="",
            completed_samples=0,
            failed_samples=0,
            skipped_samples=0,
        )
    )
    db.commit()
    if claimed.rowcount == 0:
        current = db.get(EvaluationRun, run_id)
        if current is not None:
            if current.status == "running":
                return {"ok": False, "error": "任务正在执行中，请勿重复启动", "run_id": run_id}, 409
            if current.status == "completed":
                return {"ok": False, "error": "任务已完成；重跑请新建任务", "run_id": run_id}, 409
        return {"ok": False, "error": "任务状态不允许执行", "run_id": run_id}, 409

    # B2 重跑清空旧样本，避免指标分母被灌水
    db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id).delete(
        synchronize_session=False
    )
    db.commit()

    if wait:
        _guarded_execute(db, run_id)
        final = db.get(EvaluationRun, run_id)
        if final is not None and final.status == "failed":
            return {
                "ok": False,
                "error": final.error_message or "评测执行失败",
                "run_id": run_id,
                "status": "failed",
            }, 500
        return {"ok": True, "run_id": run_id, "status": "completed"}, 200

    threading.Thread(target=run_evaluation, args=(run_id,), daemon=True).start()
    return {"ok": True, "run_id": run_id, "status": "running"}, 200
