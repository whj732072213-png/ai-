import json
import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core import jobs as job_governance
from app.core.audit import record as record_review
from app.core.cache import sha256
from app.core.conflict import add_conflict
from app.core.db import reserve_write
from app.core.eta import estimate_eta
from app.core.fingerprint import canonical as _canonical
from app.core.protection import is_protected_obj
from app.core.stale import STALE_REASON_NOT_REGENERATED
from app.models import AiJob, ApiSpec, Document, GenerationBatch, TestCase, TestPoint
from app.parsers.openapi import load_spec
from app.testpoint import design_scope, llm_semantic, mutation, rules, schemathesis_gen

# 随机采样和模型补充不是穷举。关闭、降级、样本数量减少均不能证明同一契约上的旧点已失效。
OPTIONAL_SOURCES = {"llm", "schemathesis"}


def _stale_cases_for_points(db: Session, point_ids: list[int]) -> tuple[list[int], list[int]]:
    """P0-03：接口测试点失效后级联其用例。

    未受保护用例置 stale（与需求链缺席收尾同口径）；受保护用例不失效，改写冲突，
    避免「测试点已失效但旧 approved 用例仍被导出/执行」。
    """
    if not point_ids:
        return [], []
    now = datetime.utcnow()
    cases = (
        db.query(TestCase)
        .filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None))
        .all()
    )
    stale_case_ids: list[int] = []
    conflict_case_ids: list[int] = []
    for case in cases:
        if case.stale:
            continue
        if is_protected_obj(case):
            meta = dict(case.meta or {})
            case.meta = {
                **meta,
                "conflicts": add_conflict(
                    meta.get("conflicts"),
                    asset_type="test_case",
                    asset_id=case.id,
                    source_type="not_regenerated",
                    source_id=case.test_point_id,
                    reason="上游接口测试点本轮未再生成",
                ),
            }
            conflict_case_ids.append(case.id)
        else:
            case.stale = True
            case.stale_reason = STALE_REASON_NOT_REGENERATED
            case.stale_at = now
            stale_case_ids.append(case.id)
    return stale_case_ids, conflict_case_ids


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
        "retained_optional": 0,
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

    source_doc = design_scope.GenerationSource.capture(document)
    contracts = {api.id: api.spec_hash for api in apis}
    batch_id = 0
    batch = None
    if not dry_run:
        # No open batch while planning. A cancellation or version change can stop here.
        db.commit()

    allow_fuzz = use_schemathesis and (document.doc_type or "") == "openapi"
    # 保存本轮实际输入。生成指纹不包含版本、时间或批次。
    raw_hash = sha256(document.raw) if document.raw else ""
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
        "skipped"
        if not use_llm
        else "ok"
        if not llm_errors
        else "unavailable"
        if use_llm and len(llm_errors) == len(apis)
        else "partial"
    )
    processed = 0
    stale_ids: list[int] = []
    conflict_ids: list[int] = []
    for api, points in plans:
        produced: set[str] = set()
        # 批次内去重：autoflush=False 下同批次刚插入的行查不到，同指纹多样例会重复入库
        batch_seen: set[str] = set()
        # 规划期间不持写锁。每次进度提交后重新读取，不覆盖其他会话刚完成的审核。
        if not dry_run:
            reserve_write(db)
            if not source_doc.current(db, contract=(api.id, contracts[api.id])):
                if batch is not None:
                    batch.status = "failed"
                    batch.finished_at = datetime.utcnow()
                    db.commit()
                raise design_scope.SourceChanged("来源文档版本、归属或接口已变化。已停止生成，请刷新后重新核对。")
            if batch is None:
                batch = GenerationBatch(job_id=job_id, source="generate", document_id=source_doc.doc_id, status="running")
                db.add(batch)
                db.flush()
                batch_id = batch.id
        existing_rows = (db.query(TestPoint)
                         .filter(TestPoint.api_spec_id == api.id, TestPoint.deleted_at.is_(None))
                         .order_by(TestPoint.id).populate_existing().all())
        existing_by_fp: dict[str, TestPoint] = {}
        for row in existing_rows:
            existing_by_fp.setdefault(row.fingerprint, row)
        # 同输入按生成序号复用采样点。真正换版时仍按当前内容指纹判断。
        existing_fuzz = [pt for pt in existing_rows if pt.source == "schemathesis"]
        doc_content_hash = raw_hash or api.spec_hash or ""
        fuzz_by_index = {
            index + 1: point
            for index, point in enumerate(
                [pt for pt in existing_fuzz if ((pt.extra or {}).get("spec_hash") or "") == doc_content_hash]
            )
        }
        fuzz_index = 0
        for point in points:
            source = point.get("source", "rule")
            if source in OPTIONAL_SOURCES:
                point["extra"] = {**(point.get("extra") or {}), "spec_hash": doc_content_hash}
            if source == "schemathesis":
                fuzz_index += 1
                stable_match = fuzz_by_index.get(fuzz_index)
                if stable_match is not None:
                    # 复用既有测试点：其指纹加入 produced，避免被误标失效
                    produced.add(stable_match.fingerprint)
                    if _is_protected(stable_match):
                        stats["to_skip_protected"] += 1
                    else:
                        stats["to_skip_same"] += 1
                        if not dry_run and stable_match.stale:
                            stable_match.stale = False
                            stable_match.batch_id = batch_id
                    continue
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

        now = datetime.utcnow()
        for pt in existing_rows:
            if pt.stale or pt.fingerprint is None or pt.fingerprint in produced:
                continue
            if pt.source in OPTIONAL_SOURCES:
                prior = (pt.extra or {}).get("spec_hash")
                if not prior or not doc_content_hash or prior == doc_content_hash or parse_error:
                    stats["retained_optional"] += 1
                    continue
            elif pt.source != "rule":
                continue
            if _is_protected(pt):
                stats["to_conflict"] += 1
                if dry_run:
                    continue
                extra = dict(pt.extra or {})
                pt.extra = {
                    **extra,
                    "conflicts": add_conflict(
                        extra.get("conflicts"),
                        asset_type="test_point", asset_id=pt.id,
                        source_type="not_regenerated", source_id=api.id,
                        reason="接口契约变化后本轮未再生成",
                    ),
                }
                conflict_ids.append(pt.id)
            else:
                stats["to_stale"] += 1
                if dry_run:
                    continue
                pt.stale = True
                pt.stale_reason = STALE_REASON_NOT_REGENERATED
                pt.stale_at = now
                stale_ids.append(pt.id)
        processed += 1
        if progress_cb is not None:
            progress_cb(processed, total_apis)

    if not dry_run:
        # P0-03：测试点失效必须级联其用例，否则旧用例仍会进入导出/执行。
        stale_case_ids, conflict_case_ids = _stale_cases_for_points(db, stale_ids)
        stats["stale_cases"] = len(stale_case_ids)
        stats["conflict_cases"] = len(conflict_case_ids)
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
                    "stale_assets": {"points": stale_ids, "cases": stale_case_ids},
                    "conflict_assets": {"points": conflict_ids, "cases": conflict_case_ids},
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
    elif stats.get("cases_paused"):
        job.status = "partial_succeeded"
        job.error = stats["cases_paused"]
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


def _continue_with_cases(db, job, document, stats, emit_progress):
    """Within the same claim, use only new points in this batch. Never pass an empty list as 'all'."""
    from app.casegen.service import generate_cases_and_store
    if job_governance.is_cancelled(db, job.id):
        raise job_governance.JobCancelled()
    if not stats.get("to_insert"):
        stats["cases_paused"] = "当前范围没有新测试点，未起草用例。请核对路径和请求方法。"
        return
    if stats.get("parse_error") or stats.get("llm_status") == "partial":
        stats["cases_paused"] = "部分测试点需要核对，已暂停用例起草。"
        return
    try:
        design_scope.guard_generation(db, document.id, job.params)
    except ValueError as exc:
        stats["cases_paused"] = str(exc)
        return
    try:
        ids = [pid for (pid,) in db.query(TestPoint.id)
               .join(GenerationBatch, GenerationBatch.id == TestPoint.batch_id)
               .join(ApiSpec, ApiSpec.id == TestPoint.api_spec_id)
               .filter(GenerationBatch.job_id == job.id, ApiSpec.document_id == document.id,
                       TestPoint.project_id == document.project_id, TestPoint.deleted_at.is_(None),
                       TestPoint.stale.is_(False), TestPoint.review_status != "rejected",
                       TestPoint.manual_edited.is_(False), TestPoint.locked.is_(False),
                       ~db.query(TestCase.id).filter(TestCase.test_point_id == TestPoint.id).exists())]
        if not ids or len(ids) != stats["to_insert"]:
            stats["cases_paused"] = "本次新增测试点的状态或关联已变化，请核对后单独生成用例。"
            return
        result = generate_cases_and_store(
            db, document, point_ids=ids, new_points_only=True, job_id=job.id, use_llm=job.params["use_llm"],
            progress_cb=lambda n,total: emit_progress("cases", "起草接口用例", n, total),
            plan_progress_cb=lambda n,total: emit_progress("case_planning", "检查用例范围", n, total),
        )
        stats["cases"] = result
        if result.get("skipped_source"):
            changed = [str(r["point_id"]) for r in result["errors"] if r.get("error_code") == "source_changed"]
            stats["cases_paused"] = f"已跳过 {len(changed)} 个来源发生变化的测试点（编号 {', '.join(changed[:8])}），请核对后再起草。"
        elif not result["to_insert"] or result["skipped"] or result["errors"] or result["llm_errors"]:
            stats["cases_paused"] = "用例未全部生成或模型补充未完成。请核对本次草稿后再继续。"
    except job_governance.JobCancelled:
        raise
    except Exception:
        db.rollback()
        # A failure in the second stage must not invite users to regenerate the first.
        stats["cases_paused"] = "用例生成中断，已保留测试点和已写入的草稿。请核对后单独生成用例。"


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
        params = job.params or {}
        combined = bool(params.get("include_cases"))
        design_scope.guard_generation(db, document_id, params, first=combined)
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
            design_scope.guard_generation(db, document_id, params)
            elapsed_ms = int((time.monotonic() - started) * 1000)
            job.heartbeat_at = datetime.utcnow()
            percent = max(0, min(99, int(done * 99 / max(1, phase_total))))
            if combined:
                group = {"planning":0, "generating":1, "case_planning":2, "cases":3}[stage]
                percent = 25 * group + percent // 4
            job.progress = percent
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
            emit_progress("planning", "接口规划与 LLM 调用" if use_llm else "按本机规则规划测试点", done, phase_total)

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
        if combined:
            _continue_with_cases(db, job, document, stats, emit_progress)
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
