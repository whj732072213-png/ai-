import json
import time
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.casegen.generator import generate_for_point
from app.core import jobs as job_governance
from app.core.version_snapshots import api_case
from app.core import fingerprint
from app.core.audit import record as record_review
from app.core.conflict import add_conflict, obj_has_unresolved
from app.core.db import reserve_write
from app.core.review import revision
from app.core.fingerprint import canonical as _canonical
from app.core.eta import estimate_eta
from app.core.protection import is_protected_obj
from app.core.stale import STALE_REASON_NOT_REGENERATED
from app.testpoint import design_scope
from app.models import AiJob, ApiSpec, Clarification, Document, Requirement, TestCase, TestCaseVersion, TestPoint


def _is_protected(case: TestCase) -> bool:
    return is_protected_obj(case)


def _content(case: TestCase) -> dict:
    return {"name": case.name, "request": case.request, "assertions": case.assertions, "level": case.level}


def _candidate(row: dict) -> dict:
    return {"name": row.get("name"), "request": row.get("request"), "assertions": row.get("assertions"), "level": row.get("level")}


def generate_cases_and_store(
    db: Session,
    document: Document,
    *,
    use_llm: bool = True,
    point_ids: list[int] | None = None,
    new_points_only: bool = False,
    dry_run: bool = False,
    job_id: int | None = None,
    prefix: str | None = None,
    method: str | None = None,
    limit: int | None = None,
    progress_cb=None,
    plan_progress_cb=None,
) -> dict:
    stats = {
        "draft": 0,
        "needs_review": 0,
        "skipped": 0,
        "skipped_rejected": 0,
        "skipped_source": 0,
        "errors": [],
        "total": 0,
        "to_insert": 0,
        "to_update": 0,
        "to_skip_same": 0,
        "to_skip_protected": 0,
        "to_deferred": 0,
        "to_stale": 0,
        "to_conflict": 0,
        "dry_run": dry_run,
        # R1（复核报告）：LLM 降级可见性——失败接口清单与聚合状态，finalize 据此落任务状态
        "llm_errors": [],
        "llm_status": "ok",
        "llm_skipped": 0,
    }
    if point_ids == []:
        return stats
    doc_id, doc_version, owner = document.id, document.version, document.project_id
    apis = list(document.specs)
    if prefix:
        apis = [api for api in apis if (api.path or "").startswith(prefix)]
    if method:
        apis = [api for api in apis if (api.method or "").lower() == method.lower()]
    if limit and limit > 0:
        apis = apis[:limit]
    spec_ids = [api.id for api in apis]
    if not spec_ids:
        return stats
    contract_hashes = {api.id: api.spec_hash for api in apis}
    document_hash = document.content_hash

    query = db.query(TestPoint).filter(
        TestPoint.api_spec_id.in_(spec_ids),
        TestPoint.stale.is_(False),
        TestPoint.deleted_at.is_(None),
    )
    if point_ids:
        query = query.filter(TestPoint.id.in_(point_ids))
    all_points = query.all()
    excluded = [point for point in all_points if point.review_status == "rejected"]
    if excluded:
        stats["skipped_rejected"] = len(excluded)
        stats["errors"].extend(
            {
                "point_id": point.id,
                "status": "skipped",
                "error_code": "point_rejected",
                "message": "测试点已驳回，不允许生成用例",
                "retryable": False,
            }
            for point in excluded
        )
    points = [point for point in all_points if point.review_status != "rejected"]
    if limit and limit > 0:
        points = points[:limit]
    if not points:
        return stats

    # v1.2 T1-7：读事务收口——在进入 LLM 循环前结束读事务，
    # 不在任何未提交事务期间等待模型响应（WAL 下避免长事务占用连接/回滚放大）
    # Capture before the first callback. Model calls and progress commits can
    # interleave with edits from another page, even with expire_on_commit=False.
    originals = {p.id: revision(p) for p in points}
    planned_contracts = {p.id: contract_hashes[p.api_spec_id] for p in points}
    db.commit()

    total_points = len(points)
    # P2-1 补充（复核轮）：首个用例点 LLM 调用前先发布 planned=0/total_points，
    # 页面立刻显示「规划中 0/N」而不是 0/0 空窗。
    if plan_progress_cb is not None:
        plan_progress_cb(0, total_points)
    # P2-1：规划阶段（LLM 调用）逐点汇报进度，避免慢 LLM 期间 0/0 空窗
    plans = []
    llm_errors: list[str] = []
    llm_called = 0
    llm_failed = 0
    llm_failed_points: set[int] = set()
    # R8（复核报告）：上游需求未确认（unknown）或存在未解决冲突 → 用例不得为可直接使用草稿
    gate_issues_by_point: dict[int, list[str]] = {}
    for index, point in enumerate(points, start=1):
        status_out: dict = {}
        rows = generate_for_point(point, point.spec, use_llm=use_llm, status_out=status_out)
        if status_out.get("called"):
            llm_called += 1
            if status_out.get("status") in ("unavailable", "error"):
                llm_failed += 1
                llm_failed_points.add(point.id)
                label = f"{point.spec.method.upper()} {point.spec.path} · {point.title}"
                llm_errors.append(f"{label}: {status_out.get('error') or status_out.get('status')}")
        plans.append((point, rows))
        if point.requirement_id:
            issues = []
            requirement = db.get(Requirement, point.requirement_id)
            if requirement is not None and requirement.reasoning_type == "unknown":
                issues.append("requirement_unknown")
            conflicts = (
                db.query(Clarification)
                .filter(
                    Clarification.requirement_id == point.requirement_id,
                    Clarification.kind.in_(("inconsistency", "conflict")),
                    or_(Clarification.status.is_(None), Clarification.status == "open"),
                )
                .count()
            )
            if conflicts:
                issues.append("requirement_conflict")
            if issues:
                gate_issues_by_point[point.id] = issues
        if plan_progress_cb is not None:
            plan_progress_cb(index, total_points)
    stats["llm_errors"] = llm_errors
    stats["llm_status"] = (
        "ok"
        if llm_failed == 0
        else "unavailable"
        if use_llm and llm_called > 0 and llm_failed == llm_called
        else "partial"
        if llm_failed > 0
        else "skipped"
    )
    stats["llm_skipped"] = len(llm_failed_points)

    processed = 0
    # P2-6：dry-run 批内去重——正式写入分支逐条 flush 后同指纹候选可被查询命中（计入 to_skip_same），
    # dry-run 不落库，必须以 (test_point_id, fingerprint) 在本批内去重，保证预览与正式统计口径一致
    batch_fps: set[tuple[int, str]] = set()
    stale_ids: list[int] = []
    conflict_ids: list[int] = []
    for point, rows in plans:
        # Each progress callback can commit, so take a new short lock per point.
        # No model call or external work runs inside this write transaction.
        point_id = point.id
        if not dry_run:
            reserve_write(db)
        current = (db.query(TestPoint)
                   .join(ApiSpec, ApiSpec.id == TestPoint.api_spec_id)
                   .join(Document, Document.id == ApiSpec.document_id)
                   .filter(TestPoint.id == point_id, TestPoint.project_id == owner,
                           TestPoint.deleted_at.is_(None), TestPoint.stale.is_(False),
                           TestPoint.review_status != "rejected", Document.id == doc_id,
                           Document.deleted_at.is_(None), Document.version == doc_version,
                           Document.content_hash == document_hash,
                           ApiSpec.spec_hash == planned_contracts[point_id],
                           Document.project_id == owner).populate_existing().one_or_none())
        if (current is None or revision(current) != originals[point_id] or obj_has_unresolved(current)
                or (new_points_only and (current.locked or current.manual_edited or
                    db.query(TestCase.id).filter_by(test_point_id=point_id).first()))):
            stats["skipped_source"] += 1
            stats["errors"].append({
                "point_id": point_id, "status": "skipped", "error_code": "source_changed",
                "message": f"测试点 {point_id} 的来源、内容或状态已变化，已跳过，请重新核对。",
                "retryable": False,
            })
            rows = []
        if not rows:
            stats["skipped"] += 1
            processed += 1
            if progress_cb is not None:
                progress_cb(processed, total_points)
            continue

        seen: list[str] = []
        for row in rows:
            value = row.get("fingerprint")
            if not value:
                value = fingerprint.build(
                    {
                        "kind": "case",
                        "point": point.id,
                        "name": fingerprint.normalize_title(row.get("name", "")),
                        "level": row.get("level", ""),
                    }
                )
                row["fingerprint"] = value
            row.setdefault("batch_id", point.batch_id or 0)
            # R8：上游需求未确认/存在未解决冲突 → 用例必须待复核，不得作为可直接使用草稿流转
            if point.id in gate_issues_by_point and row.get("status", "draft") == "draft":
                row["status"] = "needs_review"
                row["review_reason"] = "upstream_uncertain"
                row["quality_issues"] = list(dict.fromkeys(
                    (row.get("quality_issues") or []) + gate_issues_by_point[point.id]
                ))
            seen.append(value)

            status = row.get("status", "draft")
            stats[status] = stats.get(status, 0) + 1
            stats["total"] += 1

            existing = (
                db.query(TestCase)
                .filter(
                    TestCase.test_point_id == point.id,
                    TestCase.fingerprint == value,
                    TestCase.deleted_at.is_(None),
                )
                .populate_existing().first()
            )
            if existing is None:
                batch_key = (point.id, value)
                if dry_run and batch_key in batch_fps:
                    # P2-6：dry-run 不落库，同批同指纹候选重复计数（正式写入会经 flush 命中并按 to_skip_same 收敛）
                    stats["to_skip_same"] += 1
                    continue
                batch_fps.add(batch_key)
                stats["to_insert"] += 1
                if not dry_run:
                    case = TestCase(**row)
                    case.version = 1
                    db.add(case)
                    db.flush()
                    db.add(
                        TestCaseVersion(
                            case_id=case.id,
                            version=1,
                            snapshot=api_case(case),
                            change_source="ai",
                            reason="generated",
                        )
                    )
                continue

            if _is_protected(existing):
                stats["to_skip_protected"] += 1
                continue
            if _canonical(_content(existing)) == _canonical(_candidate(row)):
                stats["to_skip_same"] += 1
                if not dry_run and existing.stale:
                    # 内容未变但已失效：本轮重新推导出它，视为复活
                    existing.stale = False
                continue
            if (existing.status or "draft") in ("draft", "generated"):
                stats["to_update"] += 1
                if not dry_run:
                    existing.version = (existing.version or 1) + 1
                    existing.name = row["name"]
                    existing.request = row["request"]
                    existing.assertions = row["assertions"]
                    existing.level = row["level"]
                    existing.source_ref = row.get("source_ref", existing.source_ref)
                    existing.batch_id = row.get("batch_id", existing.batch_id)
                    # R8：重新生成时同步门禁状态（上游未确认/契约未验证 → needs_review 不得被旧 draft 掩盖）
                    existing.status = row.get("status", existing.status)
                    existing.review_reason = row.get("review_reason", existing.review_reason)
                    existing.quality_issues = row.get("quality_issues", existing.quality_issues)
                    existing.stale = False  # 重新生成复活失效资产
                    db.flush()
                    db.add(
                        TestCaseVersion(
                            case_id=existing.id,
                            version=existing.version,
                            snapshot=api_case(existing),
                            change_source="ai",
                            reason="regenerated",
                        )
                    )
            else:
                stats["to_deferred"] += 1
                if not dry_run and existing.stale:
                    existing.stale = False

        if not dry_run and seen:
            stale_query = db.query(TestCase).filter(
                TestCase.test_point_id == point.id,
                TestCase.deleted_at.is_(None),
                ~TestCase.fingerprint.in_(seen),
                or_(TestCase.locked.is_(False), TestCase.locked.is_(None)),
                or_(TestCase.manual_edited.is_(False), TestCase.manual_edited.is_(None)),
                ~TestCase.status.in_(["approved", "rejected"]),
                or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
            )
            # D3：受保护但本轮未再生成的用例 → 写冲突（不失效）
            protected_query = db.query(TestCase).filter(
                TestCase.test_point_id == point.id,
                TestCase.deleted_at.is_(None),
                ~TestCase.fingerprint.in_(seen),
                or_(TestCase.locked.is_(True), TestCase.manual_edited.is_(True), TestCase.status.in_(["approved", "rejected"])),
                or_(TestCase.stale.is_(False), TestCase.stale.is_(None)),
            )
            _now = datetime.utcnow()
            for case in stale_query.all():
                case.stale = True
                case.stale_reason = STALE_REASON_NOT_REGENERATED
                case.stale_at = _now
                stale_ids.append(case.id)
                stats["to_stale"] += 1
            for case in protected_query.all():
                _meta = dict(case.meta or {})
                case.meta = {
                    **_meta,
                    "conflicts": add_conflict(
                        _meta.get("conflicts"),
                        asset_type="test_case", asset_id=case.id,
                        source_type="not_regenerated", source_id=point.id,
                        reason="接口契约变化后本轮未再生成",
                    ),
                }
                conflict_ids.append(case.id)
                stats["to_conflict"] += 1
        processed += 1
        if progress_cb is not None:
            progress_cb(processed, total_points)

    if not dry_run:
        # D10：用例生成差异收尾写动作级审计（after 含 stale_assets / conflict_assets 明细）
        if stale_ids or conflict_ids:
            record_review(
                db,
                target_type="document",
                target_id=document.id,
                action="stale",
                before={},
                after={
                    "reason": "not_regenerated",
                    "stale_assets": {"cases": stale_ids},
                    "conflict_assets": {"cases": conflict_ids},
                },
                reviewer="system",
                reason="case_generation_diff",
            )
        db.commit()
    return stats


def finalize_generation_job(job: AiJob, stats: dict) -> None:
    produced = int(stats.get("to_insert") or 0) + int(stats.get("to_update") or 0)
    failed = len(stats.get("errors") or [])
    llm_status = stats.get("llm_status")
    if failed > 0 and produced == 0:
        job.status = "failed"
        job.error = "; ".join(
            item.get("message") or item.get("error_code") or "生成失败"
            for item in (stats.get("errors") or [])[:3]
        ) or "全部生成失败"
    elif llm_status in ("unavailable", "error") and produced == 0 and failed == 0:
        # R1：LLM 全挂且无任何用例产出不得报成功
        job.status = "failed"
        job.error = "; ".join((stats.get("llm_errors") or [])[:3]) or "LLM 不可用且无任何用例产出"
    elif failed > 0 or llm_status in ("partial", "unavailable", "error"):
        job.status = "partial_succeeded"
        parts = []
        if failed > 0:
            parts.append(f"{failed} 个测试点生成失败")
        if llm_status in ("unavailable", "error"):
            parts.append("LLM 不可用/失败（无 LLM 用例产出）")
        elif llm_status == "partial":
            parts.append(f"{len(stats.get('llm_errors') or [])} 个接口 LLM 生成失败")
        job.error = "；".join(parts)
    else:
        job.status = "succeeded"
    job.progress = 100
    job.result = stats
    job.finished_at = datetime.utcnow()


def run_generation_job(
    job_id: int,
    document_id: int,
    *,
    use_llm: bool = True,
    point_ids: list[int] | None = None,
    prefix: str | None = None,
    method: str | None = None,
    limit: int | None = None,
) -> None:
    """后台线程执行接口用例生成：进度 + ETA 写入 AiJob，前端轮询。"""
    from app.core.db import SessionLocal

    db = SessionLocal()
    started = time.monotonic()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        document = db.get(Document, document_id)
        if document is None or document.deleted_at is not None:
            raise ValueError("document not found")
        design_scope.guard_generation(db, document_id, job.params or {})
        apis = list(document.specs)
        if prefix:
            apis = [api for api in apis if (api.path or "").startswith(prefix)]
        if method:
            apis = [api for api in apis if (api.method or "").lower() == method.lower()]
        if limit and limit > 0:
            apis = apis[:limit]
        spec_ids = [api.id for api in apis]
        query = db.query(TestPoint).filter(
            TestPoint.api_spec_id.in_(spec_ids),
            TestPoint.stale.is_(False),
            TestPoint.deleted_at.is_(None),
        )
        if point_ids:
            query = query.filter(TestPoint.id.in_(point_ids))
        total = query.count()

        def emit_progress(stage: str, stage_label: str, done: int, phase_total: int) -> None:
            # v1.2 T1-4/T1-5：协作式取消（条目边界检查）+ 独立心跳
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            design_scope.guard_generation(db, document_id, job.params or {})
            elapsed_ms = int((time.monotonic() - started) * 1000)
            job.heartbeat_at = datetime.utcnow()
            job.progress = max(0, min(99, int(done * 99 / max(1, phase_total))))
            job.result = {
                "stage": stage,
                "stage_label": stage_label,
                "done": done,
                "total": phase_total,
                "elapsed_ms": elapsed_ms,
                "avg_chunk_ms": int(elapsed_ms / done) if done > 0 else None,
                "eta_ms": estimate_eta(elapsed_ms, done, phase_total, stage),
            }
            db.commit()

        def progress(done: int, phase_total: int) -> None:
            emit_progress("generating", "生成用例", done, phase_total)

        def plan_progress(done: int, phase_total: int) -> None:
            # P2-1：规划/LLM 调用阶段可见进度；0 个完成时也显示真实阶段而不是 0/0 空窗
            emit_progress("planning", "用例规划与 LLM 调用", done, phase_total)

        stats = generate_cases_and_store(
            db,
            document,
            use_llm=use_llm,
            point_ids=point_ids,
            job_id=job_id,
            prefix=prefix,
            method=method,
            limit=limit,
            progress_cb=progress,
            plan_progress_cb=plan_progress,
        )
        finalize_generation_job(job, stats)
        elapsed_ms = int((time.monotonic() - started) * 1000)
        result = dict(stats)
        result["stage"] = "done"
        result["done"] = total
        result["total"] = total
        result["elapsed_ms"] = elapsed_ms
        result["eta_ms"] = 0
        job.result = result
        db.commit()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        if job is not None:
            job = db.get(AiJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = str(exc)[:500]
                job.finished_at = datetime.utcnow()
                db.commit()
    finally:
        job_governance.unregister_thread(job_id)
        db.close()
