import json
import time
from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core import jobs as job_governance
from app.core.audit import record as record_review
from app.core.conflict import add_conflict
from app.core.eta import estimate_eta
from app.core.fingerprint import canonical as _canonical
from app.core.protection import is_protected_obj
from app.core.stale import STALE_REASON_NOT_REGENERATED
from app.models import AiJob, ApiSpec, Document, GenerationBatch, TestPoint
from app.parsers.openapi import load_spec
from app.testpoint import llm_semantic, mutation, rules, schemathesis_gen

# P0-1：Schemathesis 产物与 rule/llm 同为「确定性生成源」，本轮未再生成的未保护点必须置 stale，
# 否则契约变化后旧 fuzz 点持续残留为有效资产（docs/reviews/2026-12-06 P0-1）
DETERMINISTIC_SOURCES = {"rule", "llm", "schemathesis"}


def _merge(points: list[dict]) -> list[dict]:
    merged: list[dict] = []
    seen: dict[str, dict] = {}
    for point in points:
        # C1：业务错误码点请求与正向点相同但断言业务码不同，必须保留为独立点，不得被请求签名合并吞掉
        if point.get("category") == "business_error":
            merged.append(point)
            continue
        request = (point.get("extra") or {}).get("request")
        if request is None:
            merged.append(point)
            continue
        signature = f"{point['api_spec_id']}::{json.dumps(request, sort_keys=True, default=str)}"
        if signature in seen:
            target = seen[signature]
            for source in point.get("sources", []):
                if source not in target["sources"]:
                    target["sources"].append(source)
            continue
        seen[signature] = point
        merged.append(point)
    return merged


def _is_protected(point: TestPoint) -> bool:
    return is_protected_obj(point)


def _candidate_content(point: dict) -> dict:
    return {
        "title": point.get("title"),
        "description": point.get("description"),
        "priority": point.get("priority"),
        "category": point.get("category"),
        "extra": point.get("extra") or {},
    }


def _existing_content(point: TestPoint) -> dict:
    return {
        "title": point.title,
        "description": point.description,
        "priority": point.priority,
        "category": point.category,
        "extra": point.extra or {},
    }


def collect_points(
    api: ApiSpec,
    spec_dict: dict,
    *,
    use_schemathesis: bool = True,
    use_llm: bool = True,
) -> tuple[list[dict], dict]:
    rule_points = rules.generate_points(api)
    schema_points = schemathesis_gen.generate_points(api, spec_dict=spec_dict) if use_schemathesis else []
    for point in schema_points:
        request = (point.get("extra") or {}).get("request") or {}
        point["fingerprint"] = fingerprint.fuzz_key(
            owner=f"api_spec:{api.id}",
            method=api.method,
            path_template=api.path,
            mutation_class=mutation.classify_request(api, request),
            request=request,
        )
    llm_status = {"called": use_llm, "status": "skipped", "error": ""}
    llm_points: list[dict] = []
    if use_llm:
        llm_points, llm_status = llm_semantic.generate_points(api, rule_points + schema_points)
    return _merge(rule_points + schema_points + llm_points), llm_status


def _ensure_fingerprint(api: ApiSpec, point: dict) -> str:
    value = point.get("fingerprint")
    if not value:
        value = fingerprint.build(
            {
                "kind": "fallback",
                "owner": f"api_spec:{api.id}",
                "title": fingerprint.normalize_title(point.get("title", "")),
            }
        )
        point["fingerprint"] = value
    return value


def generate_and_store(
    db: Session,
    document: Document,
    *,
    use_schemathesis: bool = True,
    use_llm: bool = True,
    dry_run: bool = False,
    job_id: int | None = None,
    prefix: str | None = None,
    method: str | None = None,
    limit: int | None = None,
    progress_cb=None,
    plan_progress_cb=None,
) -> dict:
    apis = list(document.specs)
    if prefix:
        apis = [api for api in apis if (api.path or "").startswith(prefix)]
    if method:
        apis = [api for api in apis if (api.method or "").lower() == method.lower()]
    if limit and limit > 0:
        apis = apis[:limit]
    spec_ids = [api.id for api in apis]
    stats = {
        "rule": 0,
        "schemathesis": 0,
        "llm": 0,
        "total": 0,
        "specs": len(spec_ids),
        "to_insert": 0,
        "to_update": 0,
        "to_skip_same": 0,
        "to_skip_protected": 0,
        "to_deferred": 0,
        "to_stale": 0,
        "to_conflict": 0,
        "dry_run": dry_run,
    }
    if not spec_ids:
        return stats

    spec_dict: dict = {}
    parse_error: str | None = None
    if (document.doc_type or "") == "openapi":
        try:
            spec_dict = load_spec(document.raw)
        except Exception as exc:  # noqa: BLE001
            spec_dict = {}
            parse_error = str(exc)[:300]
    stats["parse_error"] = parse_error
    stats["parse_ok"] = parse_error is None

    batch_id = 0
    batch = None
    if not dry_run:
        batch = GenerationBatch(job_id=job_id, source="generate", document_id=document.id, status="running")
        db.add(batch)
        db.commit()
        db.refresh(batch)
        batch_id = batch.id

    allow_fuzz = use_schemathesis and (document.doc_type or "") == "openapi"
    llm_errors: list[str] = []
    plans = []
    total_apis = len(apis)
    # P2-1 补充（复核轮）：首个接口的 LLM 调用可能长达数秒到数分钟，必须在此之前
    # 先发布 planned=0/total_apis，页面立刻显示「规划中 0/N」而不是 0/0 空窗。
    if plan_progress_cb is not None:
        plan_progress_cb(0, total_apis)
    planned = 0
    for api in apis:
        points, llm_status = collect_points(api, spec_dict, use_schemathesis=allow_fuzz, use_llm=use_llm)
        if llm_status.get("status") in ("unavailable", "error"):
            llm_errors.append(f"{api.method.upper()} {api.path}: {llm_status.get('error')}")
        plans.append((api, points))
        # P2-1：规划/LLM 调用阶段也纳入进度（此前只有落库阶段有回调，慢 LLM 期间显示 0/0 空窗）
        planned += 1
        if plan_progress_cb is not None:
            plan_progress_cb(planned, total_apis)
    stats["llm_errors"] = llm_errors
    stats["llm_status"] = (
        "ok"
        if not llm_errors
        else "unavailable"
        if use_llm and len(llm_errors) == len(apis)
        else "partial"
        if llm_errors
        else "skipped"
    )
    processed = 0
    stale_ids: list[int] = []
    conflict_ids: list[int] = []
    for api, points in plans:
        produced: set[str] = set()
        # 批次内去重：autoflush=False 下同批次刚插入的行查不到，同指纹多样例会重复入库
        batch_seen: set[str] = set()
        # 预加载本接口全部现存测试点（一次查询替代逐点查询，N+1 治理）；按 id 升序取最低 id 命中
        existing_by_fp: dict[str, TestPoint] = {}
        for row in (
            db.query(TestPoint)
            .filter(TestPoint.api_spec_id == api.id, TestPoint.deleted_at.is_(None))
            .order_by(TestPoint.id)
            .all()
        ):
            existing_by_fp.setdefault(row.fingerprint, row)
        for point in points:
            source = point.get("source", "rule")
            stats[source] = stats.get(source, 0) + 1
            stats["total"] += 1
            value = _ensure_fingerprint(api, point)
            if value in batch_seen:
                continue
            batch_seen.add(value)
            point["batch_id"] = batch_id
            point.setdefault("project_id", document.project_id)
            produced.add(value)

            existing = existing_by_fp.get(value)
            if existing is None:
                stats["to_insert"] += 1
                if not dry_run:
                    db.add(TestPoint(**point))
                continue
            if _is_protected(existing):
                stats["to_skip_protected"] += 1
                continue
            if _canonical(_existing_content(existing)) == _canonical(_candidate_content(point)):
                stats["to_skip_same"] += 1
                if not dry_run and existing.stale:
                    # 内容未变但已失效：本轮重新推导出它，视为复活
                    existing.stale = False
                    existing.batch_id = batch_id
                continue
            if (existing.review_status or "draft") in ("draft", "generated"):
                stats["to_update"] += 1
                if not dry_run:
                    existing.version = (existing.version or 1) + 1
                    existing.title = point["title"]
                    existing.description = point["description"]
                    existing.priority = point["priority"]
                    existing.category = point["category"]
                    existing.source = source
                    merged_sources = list(existing.sources or [])
                    for item in point.get("sources", []):
                        if item not in merged_sources:
                            merged_sources.append(item)
                    existing.sources = merged_sources
                    existing.extra = point["extra"]
                    existing.project_id = document.project_id
                    existing.batch_id = batch_id
                    existing.stale = False  # 重新生成复活失效资产
            else:
                stats["to_deferred"] += 1
                if not dry_run and existing.stale:
                    # 待复核等受保护资产：内容不覆盖，但解除失效标记（本轮重新推导出它）
                    existing.stale = False

        stale_query = db.query(TestPoint).filter(
            TestPoint.api_spec_id == api.id,
            TestPoint.deleted_at.is_(None),
            TestPoint.source.in_(list(DETERMINISTIC_SOURCES)),
            TestPoint.fingerprint.isnot(None),
            or_(TestPoint.locked.is_(False), TestPoint.locked.is_(None)),
            or_(TestPoint.manual_edited.is_(False), TestPoint.manual_edited.is_(None)),
            ~TestPoint.review_status.in_(["approved", "rejected"]),
            or_(TestPoint.stale.is_(False), TestPoint.stale.is_(None)),
        )
        # D3：受保护但本轮未再生成的接口点 → 写冲突（不失效），与「非保护写 stale」互补
        protected_query = db.query(TestPoint).filter(
            TestPoint.api_spec_id == api.id,
            TestPoint.deleted_at.is_(None),
            TestPoint.source.in_(list(DETERMINISTIC_SOURCES)),
            TestPoint.fingerprint.isnot(None),
            or_(TestPoint.locked.is_(True), TestPoint.manual_edited.is_(True), TestPoint.review_status.in_(["approved", "rejected"])),
            or_(TestPoint.stale.is_(False), TestPoint.stale.is_(None)),
        )
        if produced:
            stale_query = stale_query.filter(~TestPoint.fingerprint.in_(produced))
            protected_query = protected_query.filter(~TestPoint.fingerprint.in_(produced))
        if dry_run:
            stats["to_stale"] += stale_query.count()
            stats["to_conflict"] += protected_query.count()
        else:
            _now = datetime.utcnow()
            for pt in stale_query.all():
                pt.stale = True
                pt.stale_reason = STALE_REASON_NOT_REGENERATED
                pt.stale_at = _now
                stale_ids.append(pt.id)
                stats["to_stale"] += 1
            for pt in protected_query.all():
                _extra = dict(pt.extra or {})
                pt.extra = {
                    **_extra,
                    "conflicts": add_conflict(
                        _extra.get("conflicts"),
                        asset_type="test_point", asset_id=pt.id,
                        source_type="not_regenerated", source_id=api.id,
                        reason="接口契约变化后本轮未再生成",
                    ),
                }
                conflict_ids.append(pt.id)
                stats["to_conflict"] += 1
        processed += 1
        if progress_cb is not None:
            progress_cb(processed, total_apis)

    if not dry_run:
        # D10：接口点生成差异收尾写动作级审计（after 含 stale_assets / conflict_assets 明细）
        if stale_ids or conflict_ids:
            record_review(
                db,
                target_type="document",
                target_id=document.id,
                action="stale",
                before={},
                after={
                    "reason": "not_regenerated",
                    "stale_assets": {"points": stale_ids},
                    "conflict_assets": {"points": conflict_ids},
                },
                reviewer="system",
                reason="interface_point_generation_diff",
            )
        batch.status = "completed"
        batch.finished_at = datetime.utcnow()
        db.commit()

    return stats


def finalize_generation_job(job: AiJob, stats: dict) -> None:
    produced = int(stats.get("to_insert") or 0) + int(stats.get("to_update") or 0)
    llm_status = stats.get("llm_status")
    parse_error = stats.get("parse_error")
    if parse_error and produced == 0:
        job.status = "failed"
        job.error = f"接口解析失败：{parse_error}"
    elif llm_status == "unavailable" and produced == 0:
        job.status = "failed"
        job.error = "; ".join((stats.get("llm_errors") or [])[:3]) or "LLM 不可用且无规则测试点产出"
    elif llm_status == "partial":
        # P0-2：部分接口 LLM 失败不得被普通成功提示掩盖——任务落 partial_succeeded，
        # 规则/fuzz 资产保留，失败接口清单在 result.llm_errors 中可查（前端展示并引导重试）
        job.status = "partial_succeeded"
        failed_count = len(stats.get("llm_errors") or [])
        job.error = f"部分接口 LLM 生成失败（{failed_count} 个），规则/fuzz 测试点已保留"
    else:
        # 规则/fuzz 点照常产出时，LLM 不可用只降级不算失败（前端按 llm_status 提示）
        job.status = "succeeded"
    job.progress = 100
    job.result = stats
    job.finished_at = datetime.utcnow()


def run_generation_job(
    job_id: int,
    document_id: int,
    *,
    use_schemathesis: bool = True,
    use_llm: bool = True,
    prefix: str | None = None,
    method: str | None = None,
    limit: int | None = None,
) -> None:
    """后台线程执行接口测试点生成：进度 + ETA 写入 AiJob，前端轮询。"""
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
        apis = list(document.specs)
        if prefix:
            apis = [api for api in apis if (api.path or "").startswith(prefix)]
        if method:
            apis = [api for api in apis if (api.method or "").lower() == method.lower()]
        if limit and limit > 0:
            apis = apis[:limit]
        total = len(apis)

        def emit_progress(stage: str, stage_label: str, done: int, phase_total: int) -> None:
            # v1.2 T1-4/T1-5：协作式取消（条目边界检查）+ 独立心跳
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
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
            emit_progress("generating", "生成测试点", done, phase_total)

        def plan_progress(done: int, phase_total: int) -> None:
            # P2-1：规划/LLM 调用阶段可见进度；0 个完成时也显示真实阶段而不是 0/0 空窗
            emit_progress("planning", "接口规划与 LLM 调用", done, phase_total)

        stats = generate_and_store(
            db,
            document,
            use_schemathesis=use_schemathesis,
            use_llm=use_llm,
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
