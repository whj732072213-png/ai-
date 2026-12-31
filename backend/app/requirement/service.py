import hashlib
import math
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import case, or_
from sqlalchemy.orm import Session

from app.core import fingerprint
from app.core import llm_client  # 测试通过 requirement_service.llm_client 打桩，勿删
from app.core.audit import record as record_review
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.cache import sha256
from app.core.config import settings
from app.core.eta import estimate_eta as _estimate_eta
from app.core.prompt import get_prompt_version
from app.core.review import status_filter
from app.requirement.extraction_review import document_guard, review_question
from app.e2e import source_links
from app.models import (
    AiJob,
    AnalysisChunkCheckpoint,
    BusinessRule,
    Clarification,
    Document,
    DocumentVersion,
    Evidence,
    Requirement,
    RequirementEmbedding,
    TestCase,
    TestPoint,
)
from app.requirement import ambiguity as ambiguity_detector
from app.requirement.impact import changed_evidence, flag_conflict, mark_rule_impact
from app.requirement.chunker import (
    build_document_outline,
    chunk_document,
    chunk_fingerprint,
    estimate_output_potential,
)
from app.core.conflict import add_conflict
from app.core.protection import is_protected_obj
from app.core.db import reserve_write
from app.core.review import check_deletion, check_preview, check_revision, ensure_not_stale
from app.testpoint.design_scope import GenerationSource, ReviewSources, SourceChanged, guard_generation
from app.core.stale import MANUAL_STALE_REASONS, STALE_REASON_ABSENT, STALE_REASON_MERGED, STALE_REASON_RULE_ABSENT, STALE_REASON_SPLIT, STALE_REASON_UPSTREAM
from app.requirement.extractor import RequirementExtractionResult, extract_from_chunk
from app.requirement.trace_refs import build_trace_meta

INSUFFICIENT_EVIDENCE_REASON = "原文未给出明确依据，需人工补充确认"


def clarification_reason_text(reason: str | None, kind: str | None = None) -> str:
    """把内部机器码/历史文案转换为用户可读文案。

    数据库中的 reason 仍保留机器可读格式（如 duplicate_of=12）供前端判断；
    对外展示统一走本函数，避免 reasoning_type=unknown 等内部术语直接出现在界面。
    """
    raw = (reason or "").strip()
    if raw.startswith("duplicate_of="):
        target = raw.split("=", 1)[1].strip()
        if target:
            return f"与需求 #{target} 内容可能重复，可确认后合并"
        return "疑似与其他需求重复，可确认后合并"
    if "reasoning_type=unknown" in raw or "缺少需求证据" in raw:
        return INSUFFICIENT_EVIDENCE_REASON
    if "reasoning_type=inferred" in raw:
        return "该结论由 AI 推断，建议人工确认"
    cleaned = re.sub(r"reasoning_type\s*=\s*[A-Za-z_]+", "", raw).strip()
    cleaned = cleaned.replace("insufficient_info", "信息不足").replace("point_unknown", "测试点依据不足")
    if cleaned:
        return cleaned
    return "疑似与其他需求重复" if kind == "duplicate" else "需要人工确认"


# 进程内活跃线程注册表（v1.2 阶段 1 起收敛到 app.core.jobs，本模块保留同名函数供旧调用点使用）：
# 用于区分「真僵尸（进程重启）」与「慢块仍在跑」，避免心跳阈值小于单块 LLM 最坏耗时时误判。
from app.core import jobs as job_governance


def register_analysis_thread(job_id: int, thread: threading.Thread) -> None:
    job_governance.register_thread(job_id, thread)


def unregister_analysis_thread(job_id: int) -> None:
    job_governance.unregister_thread(job_id)


def analysis_thread_alive(job_id: int) -> bool:
    return job_governance.thread_alive(job_id)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def _quote_ok(quote: str, source: str) -> bool:
    quote_norm = _normalize(quote)
    return bool(quote_norm) and quote_norm in _normalize(source)


def _evidence_targets(chunk) -> list[str]:
    """docs/plans/31 P0-2：证据比对源。HTML 家族分块携带 evidence_text 原子条目列表
    （单文本块/单属性值），逐条目匹配以拒绝跨控件拼接引文——**空列表也按条目语义
    （无目标=无证据），不得回退 chunk.text**；仅 None（其余格式）回退 chunk.text。"""
    entries = getattr(chunk, "evidence_text", None)
    if entries is not None:
        return [entry for entry in entries if entry]
    return [chunk.text or ""]


def _quote_ok_in_chunk(quote: str, chunk) -> bool:
    quote_norm = _normalize(quote)
    if not quote_norm:
        return False
    # 仅 HTML 家族（evidence_text 非 None）允许"去空白"兜底：div 排版换行折叠出的
    # 单空格与 LLM 引文的无空格形态视为同一原文（仍限定单个原子条目内匹配，
    # 跨控件拼接依旧被拒）；其余格式保持既有逐字语义零变化。
    html_family = getattr(chunk, "evidence_text", None) is not None
    quote_compact = re.sub(r"\s+", "", quote_norm) if html_family else None
    for target in _evidence_targets(chunk):
        target_norm = _normalize(target)
        if quote_norm in target_norm:
            return True
        if quote_compact and quote_compact in re.sub(r"\s+", "", target_norm):
            return True
    return False


def _is_too_coarse(chunk_text: str, produced: list) -> bool:
    """拆解颗粒度判定（docs/plans/16 Q2 相对阈值）：以确定性「产出潜力」为基准，
    潜力 ≥2 且实际产出 < max(2, 0.3×潜力) 视为偏粗。
    原 800 字符绝对阈值随块粒度变化会静默失效（长块恒真、细块恒假），故改相对式；
    潜力估算见 chunker.estimate_output_potential（散文段落含 字符/500 保守下限）。"""
    est = estimate_output_potential(chunk_text)
    if est < 2:
        return False
    return len(produced) < max(2, math.ceil(0.3 * est))


def _is_too_fine(chunk_text: str, produced: list) -> bool:
    """过度拆分判定（docs/plans/16 Q2）：短文本产出远超潜力（>2×）视为过度拆分。"""
    if len(chunk_text) >= 400:
        return False
    est = estimate_output_potential(chunk_text)
    if est <= 0:
        return False
    return len(produced) > 2 * est


def _requirement_fp(document_id: int, module: str, title: str) -> str:
    return fingerprint.build(
        {
            "kind": "requirement",
            "document_id": document_id,
            "module": module or "",
            "title": fingerprint.normalize_title(title),
        }
    )


def _load_checkpoints(db: Session, job_id: int) -> dict[int, AnalysisChunkCheckpoint]:
    rows = db.query(AnalysisChunkCheckpoint).filter(AnalysisChunkCheckpoint.job_id == job_id).all()
    return {row.chunk_index: row for row in rows}


def _record_checkpoint(
    db: Session,
    row: AnalysisChunkCheckpoint | None,
    *,
    job: AiJob | None,
    document: Document,
    version: DocumentVersion,
    chunk,
    status: str,
    result_obj: RequirementExtractionResult | None = None,
    error: str = "",
) -> AnalysisChunkCheckpoint | None:
    if job is None:
        return None
    if row is None:
        row = AnalysisChunkCheckpoint(job_id=job.id, chunk_index=chunk.index)
        db.add(row)
    row.document_id = document.id
    row.document_version_id = version.id
    row.section = chunk.section or ""
    row.chunk_fp = chunk_fingerprint(chunk.text)
    row.status = status
    if result_obj is not None:
        row.result = result_obj.model_dump()
    row.error = error
    row.updated_at = datetime.utcnow()
    return row


def _job_snapshot(
    stats: dict,
    stage: str,
    done: int,
    total: int,
    *,
    elapsed_ms: int | None = None,
    avg_chunk_ms: int | None = None,
    eta_ms: int | None = None,
) -> dict:
    return {
        "stage": stage,
        "chunks_total": total,
        "chunks_done": done,
        "chunks_succeeded": stats.get("chunks_succeeded", 0),
        "chunks_failed": stats.get("chunks_failed", 0),
        "requirements_inserted": stats.get("requirements_inserted", 0),
        "requirements_updated": stats.get("requirements_updated", 0),
        "needs_review": stats.get("needs_review", 0),
        "errors_count": len(stats.get("errors") or []),
        "last_error": (stats.get("errors") or [""])[-1],
        "failed_chunks": stats.get("failed_chunks") or [],
        "quality_warnings_count": len(stats.get("quality_warnings") or []),
        "quality_warnings": stats.get("quality_warnings") or [],
        "elapsed_ms": elapsed_ms,
        "avg_chunk_ms": avg_chunk_ms,
        "eta_ms": eta_ms,
    }


def _final_result(
    stats: dict,
    total: int,
    *,
    elapsed_ms: int | None = None,
    avg_chunk_ms: int | None = None,
) -> dict:
    result = {k: v for k, v in stats.items() if k != "dry_run"}
    result.update(_job_snapshot(stats, "done", total, total, elapsed_ms=elapsed_ms, avg_chunk_ms=avg_chunk_ms, eta_ms=0))
    return result


def preview_document(db: Session, document: Document) -> dict:
    if (document.doc_type or "") == "openapi":
        return {"supported": False, "message": "OpenAPI 文档不参与需求分析"}
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    threshold = {"chunks": 60, "chars": 80000}
    if version is None:
        return {"supported": True, "chunks": 0, "chars": 0, "estimated_calls": 0, "large": False, "threshold": threshold}
    chunks = chunk_document(version.parsed or {}, document.doc_type or "")
    chars = sum(len(chunk.text) for chunk in chunks)
    return {
        "supported": True,
        "chunks": len(chunks),
        "chars": chars,
        "estimated_calls": len(chunks),
        "large": len(chunks) > threshold["chunks"] or chars > threshold["chars"],
        "threshold": threshold,
    }


def analyze_document(
    db: Session,
    document: Document,
    *,
    dry_run: bool = False,
    job_id: int | None = None,
    progress_cb: Callable[[str, int, int, dict], None] | None = None,
    retry_chunk_indexes: list[int] | None = None,
    use_cache: bool = True,
) -> dict:
    stats = {
        "chunks": 0,
        "chunks_succeeded": 0,
        "chunks_failed": 0,
        "failed_chunks": [],
        "requirements_inserted": 0,
        "requirements_updated": 0,
        "skipped_protected": 0,
        "needs_review": 0,
        "rules": 0,
        "evidence": 0,
        "rule_evidence": 0,
        "clarifications": 0,
        "errors": [],
        "quality_warnings": [],
        "fine_retried": 0,
        "dry_run": dry_run,
    }
    if (document.doc_type or "") == "openapi":
        stats["errors"].append("OpenAPI 文档不参与需求分析")
        return stats

    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.version.desc())
        .first()
    )
    if version is None:
        stats["errors"].append("文档无解析版本，请先解析")
        return stats

    chunks = chunk_document(version.parsed or {}, document.doc_type or "")
    if retry_chunk_indexes is not None:
        retry_set = set(retry_chunk_indexes)
        chunks = [chunk for chunk in chunks if chunk.index in retry_set]
    stats["chunks"] = len(chunks)
    if not chunks:
        stats["errors"].append("文档无有效内容，无可分析分块")
        if not dry_run and job_id is not None:
            job = db.get(AiJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = "文档无有效内容，无可分析分块"
                job.progress = 100
                job.result = _final_result(stats, 0)
                job.finished_at = datetime.utcnow()
                db.commit()
        return stats

    source_doc = GenerationSource.capture(document)
    total = len(chunks)
    prior_elapsed_ms = 0
    job = None
    checkpoints: dict[int, AnalysisChunkCheckpoint] = {}

    # docs/plans/16 Q3：全局大纲（确定性、默认关）。大纲口径变化时旧检查点不得复用。
    outline = ""
    outline_fp = ""
    prior_outline_fp = ""
    if settings.analysis_outline_enabled:
        outline = build_document_outline(
            version.parsed or {},
            document.doc_type or "",
            max_chars=settings.analysis_outline_max_chars,
        )
        if outline:
            outline_fp = chunk_fingerprint(outline)

    # 仅在大纲非空时传递 outline 参数，避免对既有调用方（含测试 fake）签名破坏；
    # （原「拆得太粗」文档级强制细抽已移除：改为单条需求按需细拆 POST /requirements/{id}/resplit，
    # 粒度自动纠偏由下方 _is_too_coarse 质量门 + 同轮细粒度重抽承担。）
    extract_kwargs = {
        "title": document.name,
        "spec_hash": document.content_hash,
        "doc_type": document.doc_type or "",
        "use_cache": use_cache,
    }
    if outline:
        extract_kwargs["outline"] = outline
    if not dry_run:
        if job_id is not None:
            job = db.get(AiJob, job_id)
        if job is None:
            job = AiJob(
                type="requirement_analysis",
                status="running",
                params={"document_id": document.id, "version": version.version},
                prompt_version=get_prompt_version(),
            )
            db.add(job)
            db.flush()
        else:
            # 续跑：沿用中断前的累计耗时，避免“已用时/预计剩余”从 0 重新起算
            prior_elapsed_ms = int(((job.result or {}).get("elapsed_ms")) or 0)
        checkpoints = _load_checkpoints(db, job.id)
        # 大纲口径变化 → 旧检查点整体失效（避免同一任务混用两种口径的产出）
        prior_outline_fp = (job.params or {}).get("outline_fp", "")
        if prior_outline_fp != outline_fp:
            job.params = dict(job.params or {})
            job.params["outline_fp"] = outline_fp
            db.commit()
        already_done = sum(
            1
            for chunk in chunks
            if checkpoints.get(chunk.index) is not None and checkpoints[chunk.index].status == "succeeded"
        )
        job.status = "running"
        job.progress = int(already_done * 85 / max(1, total))
        job.error = ""
        job.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(job)
        stats["job_id"] = job.id

    started = time.monotonic()

    def emit(stage: str, done: int, phase_total: int) -> None:
        elapsed_ms = prior_elapsed_ms + int((time.monotonic() - started) * 1000)
        avg_chunk_ms = int(elapsed_ms / done) if stage == "extracting" and done > 0 else None
        eta_ms = _estimate_eta(elapsed_ms, done if stage == "extracting" else 0, phase_total, stage)
        if job is not None:
            job.updated_at = datetime.utcnow()
            job.heartbeat_at = datetime.utcnow()  # v1.2 T1-5：独立心跳列，stall 判定优先用它
            if stage == "extracting":
                pct = int(done * 85 / max(1, phase_total))
            else:
                pct = 85 + int(done * 14 / max(1, phase_total))
            job.progress = max(job.progress or 0, min(99, pct))
            snapshot = _job_snapshot(
                stats,
                stage,
                done if stage == "extracting" else total,
                total,
                elapsed_ms=elapsed_ms,
                avg_chunk_ms=avg_chunk_ms,
                eta_ms=eta_ms,
            )
            if stage == "persisting":
                snapshot["persist_done"] = done
                snapshot["persist_total"] = phase_total
            job.result = snapshot
            db.commit()
        if progress_cb is not None:
            progress_cb(stage, done, phase_total, stats)

    emit("extracting", 0, total)

    extracted = []
    extracted_ok = 0
    # 第一遍：复用同文档版本已完成检查点（断点续跑语义），其余进入并发抽取。
    # 并发约束：worker 只调 extract_from_chunk（其内部缓存/日志均自建 SessionLocal，不共享主线程 Session）；
    # 检查点、统计、进度、持久化全部由主线程按完成顺序执行，最终需求按原始 chunk 顺序组装。
    results_by_index: dict[int, tuple[RequirementExtractionResult | None, Exception | None]] = {}
    pending_chunks: list[Chunk] = []
    for chunk in chunks:
        checkpoint = checkpoints.get(chunk.index)
        # 仅复用同一文档版本的已完成结果；文档已更新版本时旧块结果作废，重新抽取
        if (
            checkpoint is not None
            and checkpoint.status == "succeeded"
            and checkpoint.result
            and checkpoint.document_version_id == version.id
            and checkpoint.chunk_fp == chunk_fingerprint(chunk.text)
            and prior_outline_fp == outline_fp
        ):
            try:
                result = RequirementExtractionResult.model_validate(checkpoint.result)
            except Exception:  # noqa: BLE001
                result = None
            if result is not None:
                results_by_index[chunk.index] = (result, None)
                continue
        pending_chunks.append(chunk)

    done = 0
    for chunk in chunks:
        if chunk.index not in results_by_index:
            continue
        done += 1
        extracted_ok += 1
        stats["chunks_succeeded"] += 1
        emit("extracting", done, total)

    workers = max(1, min(int(settings.analyze_concurrency or 1), 8))
    window = workers * 2  # 提交窗口：限制在途任务数量，避免一次性提交全部块
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        pending_iter = iter(pending_chunks)
        futures: dict = {}
        for chunk in pending_iter:
            futures[executor.submit(extract_from_chunk, chunk, **extract_kwargs)] = chunk
            if len(futures) >= window:
                break
        while futures:
            for future in as_completed(tuple(futures)):
                chunk = futures.pop(future)
                try:
                    result = future.result()
                    error = None
                except Exception as exc:  # noqa: BLE001
                    result = None
                    error = exc
                results_by_index[chunk.index] = (result, error)
                done += 1
                checkpoint = checkpoints.get(chunk.index)
                if error is not None:
                    stats["errors"].append(f"chunk {chunk.index}: {error}")
                    stats["chunks_failed"] += 1
                    stats["failed_chunks"].append(
                        {"index": chunk.index, "section": chunk.section or "", "error": str(error)[:300]}
                    )
                    _record_checkpoint(
                        db,
                        checkpoint,
                        job=job,
                        document=document,
                        version=version,
                        chunk=chunk,
                        status="failed",
                        error=str(error)[:500],
                    )
                else:
                    extracted_ok += 1
                    stats["chunks_succeeded"] += 1
                    _record_checkpoint(
                        db,
                        checkpoint,
                        job=job,
                        document=document,
                        version=version,
                        chunk=chunk,
                        status="succeeded",
                        result_obj=result,
                    )
                emit("extracting", done, total)
                # 完成一个补一个，保持提交窗口大小
                try:
                    next_chunk = next(pending_iter)
                except StopIteration:
                    continue
                futures[executor.submit(extract_from_chunk, next_chunk, **extract_kwargs)] = next_chunk
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    # 按原始 chunk 顺序组装：持久化、拆解质量告警、语义去重均保持与串行一致
    for chunk in chunks:
        entry = results_by_index.get(chunk.index)
        if entry is None:
            continue
        result, error = entry
        if error is not None or result is None:
            continue
        for requirement in result.requirements:
            extracted.append((chunk, requirement))

    coarse_chunks: list[Chunk] = []
    # O(块数×产出数) → O(产出数)：按 chunk index 预分组，避免每个块全量扫描 extracted
    extracted_by_index: dict[int, list] = {}
    for source, requirement in extracted:
        extracted_by_index.setdefault(source.index, []).append(requirement)
    for chunk in chunks:
        produced = extracted_by_index.get(chunk.index, [])
        if _is_too_coarse(chunk.text, produced):
            coarse_chunks.append(chunk)
            stats["quality_warnings"].append(
                {
                    "index": chunk.index,
                    "kind": "too_coarse",
                    "message": "分块文本较长但拆解粒度偏粗，可能遗漏业务点，请人工确认",
                }
            )
        elif _is_too_fine(chunk.text, produced):
            stats["quality_warnings"].append(
                {
                    "index": chunk.index,
                    "kind": "too_fine",
                    "message": "短文本拆出需求偏多，可能存在过度拆分",
                }
            )

    # 细化重抽：too_coarse 块用细粒度 prompt 重新抽取一轮，成功后替换该块结果。
    # 持久化按指纹幂等 upsert，替换不产生重复需求、不物理删除旧需求；
    # 细化失败保留第一轮结果与告警（不丢产出、不判失败）。
    if coarse_chunks:
        fine_workers = max(1, min(int(settings.analyze_concurrency or 1), 8))
        fine_results: dict[int, tuple[RequirementExtractionResult | None, Exception | None]] = {}
        fine_executor = ThreadPoolExecutor(max_workers=fine_workers)
        try:
            fine_iter = iter(coarse_chunks)
            fine_futures: dict = {}
            fine_window = fine_workers * 2
            for chunk in fine_iter:
                fine_futures[
                    fine_executor.submit(
                        extract_from_chunk,
                        chunk,
                        fine_grained=True,
                        **extract_kwargs,
                    )
                ] = chunk
                if len(fine_futures) >= fine_window:
                    break
            while fine_futures:
                for future in as_completed(tuple(fine_futures)):
                    chunk = fine_futures.pop(future)
                    try:
                        fine_results[chunk.index] = (future.result(), None)
                    except Exception as exc:  # noqa: BLE001
                        fine_results[chunk.index] = (None, exc)
                    # 细化阶段心跳：细粒度抽取单块可达分钟级，持续刷新 updated_at 防僵尸误判
                    if job is not None:
                        job.updated_at = datetime.utcnow()
                        db.commit()
                    try:
                        next_chunk = next(fine_iter)
                    except StopIteration:
                        continue
                    fine_futures[
                        fine_executor.submit(
                            extract_from_chunk,
                            next_chunk,
                            fine_grained=True,
                            **extract_kwargs,
                        )
                    ] = next_chunk
        finally:
            fine_executor.shutdown(wait=False, cancel_futures=True)

        # 按 chunk 顺序应用替换（与串行语义一致）
        for chunk in coarse_chunks:
            entry = fine_results.get(chunk.index)
            if entry is None:
                continue
            fine_result, fine_error = entry
            if fine_error is not None or fine_result is None or not fine_result.requirements:
                if fine_error is not None:
                    stats["errors"].append(f"chunk {chunk.index} 细化重抽失败：{fine_error}")
                continue
            stats["fine_retried"] += 1
            extracted = [(source, requirement) for source, requirement in extracted if source.index != chunk.index]
            for requirement in fine_result.requirements:
                extracted.append((chunk, requirement))
            extracted.sort(key=lambda item: item[0].index)
            # 该块在主分析阶段已写过检查点，需按 job+chunk 重新取行更新，避免唯一约束冲突
            checkpoint = (
                db.query(AnalysisChunkCheckpoint)
                .filter(AnalysisChunkCheckpoint.job_id == job.id, AnalysisChunkCheckpoint.chunk_index == chunk.index)
                .first()
            ) if job is not None else None
            _record_checkpoint(
                db,
                checkpoint,
                job=job,
                document=document,
                version=version,
                chunk=chunk,
                status="succeeded",
                result_obj=fine_result,
            )
            refined = [requirement for source, requirement in extracted if source.index == chunk.index]
            if not _is_too_coarse(chunk.text, refined):
                stats["quality_warnings"] = [
                    warning
                    for warning in stats["quality_warnings"]
                    if not (warning.get("index") == chunk.index and warning.get("kind") == "too_coarse")
                ]
            emit("extracting", total, total)

    def check_document():
        if dry_run:
            return
        reserve_write(db)
        if not source_doc.current(db):
            reason = "文档版本或所属项目已变化，已停止保存分析结果，请核对最新原文。"
            stats["errors"].append(reason)
            job.status = "failed"
            job.error = reason
            job.finished_at = datetime.utcnow()
            job.result = _final_result(stats, total)
            db.commit()
            raise SourceChanged(reason)

    persist_total = len(extracted)
    blocked = document_guard(document.doc_type, version.raw) if extracted else None
    for index, (chunk, requirement) in enumerate(extracted, start=1):
        # emit() commits each saved requirement. A document can change between two saves.
        check_document()
        _persist_requirement(db, document, version, chunk, requirement, stats, blocked=blocked)
        emit("persisting", index, persist_total)

    touched_ids = set(stats.pop("_touched_requirement_ids", None) or [])
    # “出现过”包含被保护或证据降级的需求，只有成功刷新规则的需求才可参与规则收尾。
    seen_ids = touched_ids | set(stats.pop("_preserved_requirement_ids", []))
    complete = retry_chunk_indexes is None and stats["chunks_failed"] == 0 and stats["chunks_succeeded"] > 0
    if not dry_run:
        check_document()
        # P1-1：完整且成功的文档重分析做差异收尾——本轮未出现的旧需求置 stale 并失效下游资产，
        # 消除「幽灵需求」；部分失败/取消/只分析部分块（retry 子集）时不误伤。
        # P0-02：零产出保护——若本轮成功块没有产出任何需求（模型空响应/全部受保护跳过），
        # 缺席收尾会把整篇旧需求误判为「消失」。此时跳过自动失效并留下可观测告警。
        if complete:
            for requirement_id in touched_ids:
                _expire_stale_rules(db, requirement_id, version.version)
            produced = int(stats.get("requirements_inserted") or 0) + int(stats.get("requirements_updated") or 0)
            if produced == 0:
                stats["absent_staled"] = 0
                stats["absent_protected_skipped"] = 0
                stats.setdefault("quality_warnings", []).append(
                    {
                        "kind": "absent_close_skipped",
                        "message": "本轮分析零需求产出，已跳过「缺席收尾」以避免误失效存量需求，请人工确认后重跑",
                    }
                )
            else:
                closed = _close_absent_requirements(db, document, seen_ids)
                stats["absent_staled"] = closed["absent_staled"]
                stats["absent_protected_skipped"] = closed["absent_protected_skipped"]
        _detect_duplicates(db, touched_ids)
        # DEF-004：文档级确定性歧义/冲突检测（无 LLM，安全幂等），产出 kind 化 Clarification
        doc_requirements = (
            db.query(Requirement)
            .filter(Requirement.document_id == document.id, Requirement.deleted_at.is_(None))
            .all()
        )
        stats["ambiguity"] = ambiguity_detector.detect_document_ambiguities(db, document, doc_requirements)

    final_elapsed_ms = prior_elapsed_ms + int((time.monotonic() - started) * 1000)
    final_avg_chunk_ms = int(final_elapsed_ms / total) if total > 0 else None
    if dry_run:
        db.rollback()
    else:
        if stats["chunks_failed"] == 0:
            job.status = "succeeded"
        elif stats["chunks_succeeded"] == 0:
            job.status = "failed"
            job.error = stats["errors"][0] if stats["errors"] else "全部 chunk 失败"
        else:
            job.status = "partial_succeeded"
        job.progress = 100
        job.result = _final_result(stats, total, elapsed_ms=final_elapsed_ms, avg_chunk_ms=final_avg_chunk_ms)
        job.finished_at = datetime.utcnow()
        db.commit()
        # docs/plans/29 阶段 2/4：自动评测（需求链硬检查）+ 回归约束命中检查。
        # 放在 analyze_document 内：同步/wait 路径与后台任务路径统一入口；失败不影响分析结果。
        if document.project_id:
            try:
                from app.evaluation import service as evaluation_service

                evaluation_service.auto_evaluate_requirement_chain(
                    db,
                    project_id=document.project_id,
                    document_id=document.id,
                    job_id=job.id if job is not None else 0,
                )
                evaluation_service.check_regressions(db, project_id=document.project_id)
            except Exception:  # noqa: BLE001
                db.rollback()
    return stats


def run_analysis_job(
    job_id: int,
    document_id: int,
    retry_chunk_indexes: list[int] | None = None,
    use_cache: bool = True,
) -> None:
    from app.core.db import SessionLocal

    db = SessionLocal()
    try:
        document = db.get(Document, document_id)
        if document is None or document.deleted_at is not None:
            job = db.get(AiJob, job_id)
            if job is not None:
                job.status = "failed"
                job.error = "文档不存在或已删除"
                job.finished_at = datetime.utcnow()
                db.commit()
            return
        job = db.get(AiJob, job_id)
        if job is not None:
            guard_generation(db, document_id, job.params or {})
        analyze_document(
            db, document, job_id=job_id, retry_chunk_indexes=retry_chunk_indexes, use_cache=use_cache
        )
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        job = db.get(AiJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = datetime.utcnow()
            db.commit()
    finally:
        unregister_analysis_thread(job_id)
        db.close()


def run_review_job(job_id: int, requirement_id: int) -> None:
    """后台线程执行单需求 AI 评审（D3，1 次 LLM 调用）：进度/心跳/取消写 AiJob，前端轮询。

    加固批次：原同步 300s 请求改为任务轮询，点击立即返回；模型不可用时本地规则兜底并落 degraded。
    """
    from app.core import jobs as job_governance
    from app.core.db import SessionLocal

    db = SessionLocal()
    started = time.monotonic()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        if job_governance.is_cancelled(db, job_id):
            job_governance.mark_cancelled(db, job_id)
            return
        job.progress = 5
        job.heartbeat_at = datetime.utcnow()
        job.result = {"stage": "reviewing", "stage_label": "评审中", "elapsed_ms": 0}
        db.commit()
        result = review_requirement(db, requirement_id)
        summary = {key: value for key, value in result.items() if key != "findings"}
        summary.update(
            stage="done",
            stage_label="完成",
            findings_count=len(result.get("findings") or []),
            elapsed_ms=int((time.monotonic() - started) * 1000),
        )
        job.result = summary
        job.progress = 100
        job.status = "succeeded"
        job.finished_at = datetime.utcnow()
        db.commit()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        job = db.get(AiJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error = str(exc)[:500]
            job.finished_at = datetime.utcnow()
            db.commit()
    finally:
        job_governance.unregister_thread(job_id)
        db.close()


def recover_stalled_jobs(db: Session, *, document_id: int | None = None) -> dict:
    """把停滞（心跳超时）的 running 后台任务标记为 failed（v1.2 T1-5：全类型）。

    心跳优先 heartbeat_at（缺失回退 updated_at/created_at）；本进程线程仍存活的不动。
    """
    now = datetime.utcnow()
    cutoff = now - timedelta(seconds=settings.analysis_stall_seconds)
    jobs = (
        db.query(AiJob)
        .filter(AiJob.status == "running")
        .order_by(AiJob.id.desc())
        .all()
    )
    recovered: list[int] = []
    for job in jobs:
        if document_id is not None and (job.params or {}).get("document_id") != document_id:
            continue
        # 线程仍存活说明只是某个慢块暂时没有心跳，不能当僵尸清理
        if analysis_thread_alive(job.id):
            continue
        last = job.heartbeat_at or job.updated_at or job.created_at
        if last is not None and last >= cutoff:
            continue
        job.status = "failed"
        job.error_code = "stalled"
        job.error = "任务中断（进程重启或平台关闭）"
        job.finished_at = now
        recovered.append(job.id)
    if recovered:
        db.commit()
    return {"recovered": len(recovered), "job_ids": recovered}


def _cosine_similarity(a: list, b: list) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def _add_duplicate_clarification(db: Session, requirement_id: int, other_id: int, score: float) -> None:
    reason = f"duplicate_of={other_id}"
    exists = (
        db.query(Clarification)
        .filter(
            Clarification.requirement_id == requirement_id,
            Clarification.kind == "duplicate",
            Clarification.reason == reason,
        )
        .first()
    )
    if exists is not None:
        return
    db.add(
        Clarification(
            requirement_id=requirement_id,
            kind="duplicate",
            question=f"疑似与需求 #{other_id} 重复（相似度 {score:.2f}），请人工确认后合并或忽略",
            reason=reason,
        )
    )


def _detect_duplicates(db: Session, requirement_ids: set[int]) -> None:
    """D2：用 embedding 语义相似度检测疑似重复需求；未配置 embedding 时用字面相似度兜底。

    v1.2 T2-0：向量刷新收敛到 consistency.embed（增量/分批/维度版本元数据），比较限定同模型+同版本空间。
    """
    import difflib

    from app.consistency import embed as embed_support

    if not requirement_ids:
        return
    requirements = (
        db.query(Requirement)
        .filter(Requirement.id.in_(requirement_ids), Requirement.deleted_at.is_(None))
        .all()
    )
    if not requirements:
        return
    emb_status = embed_support.refresh_embeddings(db, requirements)
    model = emb_status.get("model") or ""
    vectors_by_id = embed_support.vectors_for(db, [r.id for r in requirements], model=model) if model else {}

    for requirement in requirements:
        vector = vectors_by_id.get(requirement.id)
        if vector is not None:
            for other in (
                db.query(RequirementEmbedding)
                .join(Requirement, Requirement.id == RequirementEmbedding.requirement_id)
                .filter(
                    RequirementEmbedding.model == model,
                    RequirementEmbedding.embedding_version == settings.embedding_version,
                    RequirementEmbedding.requirement_id != requirement.id,
                    RequirementEmbedding.vector.isnot(None),
                    Requirement.project_id == requirement.project_id,
                    Requirement.deleted_at.is_(None),
                )
                .all()
            ):
                similarity = _cosine_similarity(vector, other.vector or [])
                if similarity >= settings.embedding_dup_threshold:
                    _add_duplicate_clarification(db, requirement.id, other.requirement_id, similarity)
        else:
            for other in (
                db.query(Requirement)
                .filter(
                    Requirement.project_id == requirement.project_id,
                    Requirement.id != requirement.id,
                    Requirement.deleted_at.is_(None),
                )
                .all()
            ):
                ratio = difflib.SequenceMatcher(None, other.title or "", requirement.title or "").ratio()
                if ratio >= 0.85:
                    _add_duplicate_clarification(db, requirement.id, other.id, ratio)
    db.commit()


def review_requirement(db: Session, requirement_id: int) -> dict:
    """D3：AI 需求评审，输出矛盾/歧义/不可行/不完整质疑点写入 Clarification（kind 分类）。LLM 不可用时本地规则兜底。"""
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        return {"ok": False, "error": "requirement not found"}
    rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement_id, BusinessRule.stale.is_(False))
        .all()
    )
    rules_text = "\n".join(f"- {rule.name}：{rule.description or ''}" for rule in rules) or "无"
    findings: list[dict] = []
    llm_status = {"called": False, "status": "skipped", "error": ""}
    try:
        from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
        from app.core.prompt import requirement_review_prompt
        from app.schemas import RequirementReviewResult

        system, user = requirement_review_prompt(requirement.title, requirement.description or "", rules_text)
        # 缓存键必须含 prompt 内容指纹：需求/规则内容更新（同 id）后不得命中旧评审缓存
        content_fp = sha256(user)[:12]
        result, _ = call_structured(
            system,
            user,
            RequirementReviewResult,
            spec_hash=requirement.fingerprint or str(requirement.id),
            operation_id=f"requirement_review:{content_fp}:{requirement.id}",
            task_type="requirement_review",
        )
        llm_status = {"called": True, "status": "ok", "error": ""}
        findings = [item.model_dump() for item in result.findings]
    except (LLMUnavailableError, LLMGenerationError) as exc:
        llm_status = {"called": True, "status": "unavailable", "error": str(exc)[:200]}
        findings = _local_review_findings(requirement, rules)

    inserted = 0
    for finding in findings:
        kind = (
            finding.get("kind")
            if finding.get("kind") in ("inconsistency", "ambiguity", "infeasible", "incomplete")
            else "incomplete"
        )
        exists = (
            db.query(Clarification)
            .filter(
                Clarification.requirement_id == requirement_id,
                Clarification.kind == kind,
                Clarification.question == finding.get("question", ""),
            )
            .first()
        )
        if exists is not None:
            continue
        db.add(
            Clarification(
                requirement_id=requirement_id,
                kind=kind,
                question=finding.get("question", ""),
                reason=finding.get("reason", ""),
            )
        )
        inserted += 1
    db.commit()
    degraded = llm_status.get("status") != "ok"
    result = {"ok": True, "findings": findings, "inserted": inserted, "llm": llm_status}
    if degraded:
        # 模型不可用时本地兜底能力有限，必须让调用方知道「这次没真正评审过」
        result["degraded"] = True
        result["degraded_message"] = (
            "模型不可用，本次未完成 AI 质疑评审；"
            + ("已用本地规则做基础检查" if inserted else "本地规则也未发现可自动提示的问题，请配置模型后重试或人工复核")
        )
    return result


def _local_review_findings(requirement: Requirement, rules: list[BusinessRule]) -> list[dict]:
    findings: list[dict] = []
    description = (requirement.description or "").strip()
    if not description or len(description) <= 6 or description.startswith("需求文本仅包含章节标题"):
        findings.append(
            {
                "kind": "incomplete",
                "question": "需求缺少可验证的业务内容",
                "reason": "需求描述为空或仅包含标题性文字，无法支撑测试设计，请补充业务动作与可观察结果",
                "severity": "high",
            }
        )
    if not rules:
        findings.append(
            {
                "kind": "incomplete",
                "question": "需求未提取到任何业务规则",
                "reason": "缺少明确规则时无法生成有依据的测试点，请补充规则或人工确认",
                "severity": "medium",
            }
        )
    return findings


def merge_requirement(db: Session, source_id: int, target_id: int) -> dict:
    """人工合并重复需求：源需求置 stale 并指向目标，下游资产标 stale 待复核（不搬资产、不物理删）。"""
    source = db.get(Requirement, source_id)
    target = db.get(Requirement, target_id)
    if source is None or source.deleted_at is not None:
        return {"merged": False, "error": "源需求不存在"}
    if target is None or target.deleted_at is not None:
        return {"merged": False, "error": "目标需求不存在"}
    if source_id == target_id:
        return {"merged": False, "error": "不能合并到自身"}
    if source.project_id and target.project_id and source.project_id != target.project_id:
        return {"merged": False, "error": "仅允许合并同一项目的需求"}

    # D3/B3：受保护源需求默认拒绝（对齐 resplit guard，不静默失效人工确认资产）
    if is_protected_obj(source):
        return {"merged": False, "error": "源需求已锁定或人工确认，受保护不可合并；如需合并请先人工处理"}

    _now = datetime.utcnow()
    source.stale = True
    source.stale_reason = STALE_REASON_MERGED
    source.stale_at = _now
    meta = dict(source.meta or {})
    meta["superseded_by"] = target_id
    source.meta = meta
    staled_rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == source_id, BusinessRule.stale.is_(False))
        .update(
            {"stale": True, "superseded_by": target_id, "stale_reason": STALE_REASON_UPSTREAM, "stale_at": _now},
            synchronize_session=False,
        )
    )
    points = (
        db.query(TestPoint)
        .filter(TestPoint.requirement_id == source_id, TestPoint.deleted_at.is_(None))
        .all()
    )
    point_ids: list[int] = []  # 实际置 stale 的点
    conflict_points = 0
    for point in points:
        if is_protected_obj(point):
            _point_extra = dict(point.extra or {})
            point.extra = {
                **_point_extra,
                "conflicts": add_conflict(
                    _point_extra.get("conflicts"),
                    asset_type="test_point", asset_id=point.id,
                    source_type="requirement_merged", source_id=target_id,
                    reason=f"上游需求合并到 #{target_id}",
                ),
            }
            conflict_points += 1
        else:
            point.stale = True
            point.stale_reason = STALE_REASON_UPSTREAM
            point.stale_at = _now
            point_ids.append(point.id)
    # 用例：覆盖所有点的用例，受保护→冲突，非保护→失效（逐条，级联语义与点一致；NULL stale 视为可失效）
    cases = (
        db.query(TestCase)
        .filter(
            TestCase.test_point_id.in_([p.id for p in points]),
            TestCase.deleted_at.is_(None),
        )
        .all()
    )
    staled_cases = 0
    conflict_cases = 0
    for case in cases:
        if is_protected_obj(case):
            _case_meta = dict(case.meta or {})
            case.meta = {
                **_case_meta,
                "conflicts": add_conflict(
                    _case_meta.get("conflicts"),
                    asset_type="test_case", asset_id=case.id,
                    source_type="requirement_merged", source_id=target_id,
                    reason=f"上游需求合并到 #{target_id}",
                ),
            }
            conflict_cases += 1
        elif case.stale is not True:
            case.stale = True
            case.stale_reason = STALE_REASON_UPSTREAM
            case.stale_at = _now
            staled_cases += 1
    # 破坏性操作必须写审计记录（AGENTS.md 硬约束 4e）
    record_review(
        db,
        target_type="requirement",
        target_id=source_id,
        action="merge",
        before={"title": source.title, "id": source_id},
        after={
            "title": source.title,
            "id": source_id,
            "superseded_by": target_id,
            "staled_rules": staled_rules,
            "staled_points": len(point_ids),
            "staled_cases": staled_cases,
            "conflict_points": conflict_points,
            "conflict_cases": conflict_cases,
        },
        reviewer="system",
        reason=f"merged_into_{target_id}",
    )
    db.commit()
    return {
        "merged": True,
        "source_id": source_id,
        "target_id": target_id,
        "staled_points": len(point_ids),
        "staled_cases": staled_cases,
        "staled_rules": staled_rules,
        "conflict_points": conflict_points,
        "conflict_cases": conflict_cases,
    }


RESPLIT_NO_SPLIT_MESSAGE = "该需求已足够细，未发现可再拆分的独立业务点，无需拆分"


def _requirement_evidence_quotes(db: Session, requirement_id: int) -> list[str]:
    return [
        item.quote
        for item in db.query(Evidence)
        .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement_id)
        .all()
        if (item.quote or "").strip()
    ]


def _locate_requirement_chunk(document: Document, version: DocumentVersion, quotes: list[str]):
    """用需求证据引文在确定性重放的块里定位原文块：按引文命中长度打分取最优块。"""
    chunks = chunk_document(version.parsed or {}, document.doc_type or "")
    best, best_score = None, 0
    for chunk in chunks:
        normalized_targets = [_normalize(target) for target in _evidence_targets(chunk)]
        score = 0
        for quote in quotes:
            quote_norm = _normalize(quote)
            if quote_norm and any(quote_norm in target for target in normalized_targets):
                score += len(quote_norm)
        if score > best_score:
            best, best_score = chunk, score
    return best


def _stale_downstream_for_split(db: Session, requirement_id: int) -> dict:
    """拆分为多条子需求时原需求下游资产整体失效（不搬资产、不物理删），供子需求重新生成。"""
    _now = datetime.utcnow()
    staled_rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement_id, BusinessRule.stale.is_(False))
        .update(
            {"stale": True, "stale_reason": STALE_REASON_UPSTREAM, "stale_at": _now},
            synchronize_session=False,
        )
    )
    points = (
        db.query(TestPoint)
        .filter(TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None))
        .all()
    )
    point_ids: list[int] = []
    conflict_points = 0
    for point in points:
        if is_protected_obj(point):
            _extra = dict(point.extra or {})
            point.extra = {
                **_extra,
                "conflicts": add_conflict(
                    _extra.get("conflicts"),
                    asset_type="test_point", asset_id=point.id,
                    source_type="requirement_split", source_id=requirement_id,
                    reason=f"上游需求拆分为子需求 #{requirement_id}",
                ),
            }
            conflict_points += 1
        else:
            point.stale = True
            point.stale_reason = STALE_REASON_UPSTREAM
            point.stale_at = _now
            point_ids.append(point.id)
    cases = (
        db.query(TestCase)
        .filter(
            TestCase.test_point_id.in_([p.id for p in points]),
            TestCase.deleted_at.is_(None),
        )
        .all()
    )
    staled_cases = 0
    conflict_cases = 0
    for case in cases:
        if is_protected_obj(case):
            _meta = dict(case.meta or {})
            case.meta = {
                **_meta,
                "conflicts": add_conflict(
                    _meta.get("conflicts"),
                    asset_type="test_case", asset_id=case.id,
                    source_type="requirement_split", source_id=requirement_id,
                    reason=f"上游需求拆分为子需求 #{requirement_id}",
                ),
            }
            conflict_cases += 1
        elif case.stale is not True:
            case.stale = True
            case.stale_reason = STALE_REASON_UPSTREAM
            case.stale_at = _now
            staled_cases += 1
    return {
        "rules": staled_rules,
        "testpoints": len(point_ids),
        "cases": staled_cases,
        "conflict_points": conflict_points,
        "conflict_cases": conflict_cases,
    }


def _resplit_candidate_brief(item, chunk) -> dict:
    valid_evidence = [e.quote for e in (item.evidence or []) if _quote_ok_in_chunk(e.quote, chunk)]
    return {
        "module_name": item.module_name or "",
        "title": item.title,
        "description": (item.description or "")[:200],
        "priority": item.priority if item.priority in {"P0", "P1", "P2", "P3"} else "P2",
        "reasoning_type": item.reasoning_type,
        "evidence": valid_evidence[:3],
        "evidence_ok": bool(valid_evidence),
        "rules": len(item.rules or []),
    }


def resplit_requirement(db: Session, requirement_id: int, *, dry_run: bool = True, note: str = "", reopen: bool = False) -> dict:
    """单条需求按需细拆（替代原「拆得太粗→文档级重新分析」反馈）：

    1. 用该需求的证据引文在确定性重放的块中定位原文块；
    2. 窄 prompt 只拆这一条，输出 ≥2 条候选子需求；
    3. dry_run 仅预览；提交时：软删上一轮未受保护的子需求（幂等）、插入新子需求
       （复用 _persist_requirement 的证据校验/规则落库/元数据路径）、原需求置 stale、
       下游规则/测试点/用例置 stale（不物理删、不搬资产）、写 ReviewRecord 审计。
    4. 锁定/人工编辑/已审核确认的需求受人工资产保护，默认拒绝；
       docs/plans/24 §2：reopen=true 为显式「重新开放并拆分」——允许对受保护需求
       在人工预览+二次确认后拆分（前端两步），审计 action=resplit_reopen，
       原审核记录保留、保护状态不清除；历史子需求含受保护资产仍阻止替换。
    """
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        return {"ok": False, "error": "requirement not found"}
    if requirement.stale and not (requirement.meta or {}).get("split_into"):
        # 被合并/替换失效的需求不可再拆；但本功能自己拆分产出的失效源需求允许重复拆分（幂等替换子需求）
        return {"ok": False, "error": "该需求已失效（被合并/替换），不可再拆分"}
    was_protected = is_protected_obj(requirement)
    if was_protected and not reopen:
        return {
            "ok": False,
            "error": "该需求已锁定或人工确认，受保护不可自动拆分；如需拆分请使用「重新开放并拆分」并人工确认",
        }
    document = db.get(Document, requirement.document_id)
    if document is None or document.deleted_at is not None:
        return {"ok": False, "error": "document not found"}
    version = (
        db.get(DocumentVersion, requirement.document_version_id)
        if requirement.document_version_id
        else db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == document.id)
        .order_by(DocumentVersion.id.desc())
        .first()
    )
    if version is None or not version.parsed:
        return {"ok": False, "error": "文档无解析版本，无法定位原文"}
    quotes = _requirement_evidence_quotes(db, requirement_id)
    if not quotes:
        return {
            "ok": False,
            "error": "该需求没有逐字证据引文，无法定位原文块；请先人工补充描述或重新分析文档",
        }
    chunk = _locate_requirement_chunk(document, version, quotes)
    if chunk is None:
        return {
            "ok": False,
            "error": "无法在文档原文中定位该需求的证据引文（原文可能已变化），请重新分析文档",
        }

    rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement_id, BusinessRule.stale.is_(False))
        .all()
    )
    rules_text = "\n".join(f"- {rule.name}：{rule.description or ''}" for rule in rules)

    from app.core.prompt import requirement_resplit_prompt

    system, user = requirement_resplit_prompt(
        module=requirement.module_name or "",
        title=requirement.title,
        description=requirement.description or "",
        rules_text=rules_text,
        text=chunk.text,
        prev_tail=getattr(chunk, "prev_tail", ""),
    )
    # 缓存键含需求 id + 提示内容指纹：需求内容/原文变化后不得命中旧缓存
    operation_id = f"requirement_resplit:{requirement_id}:{sha256(user)[:12]}"
    try:
        result, _ = call_structured(
            system,
            user,
            RequirementExtractionResult,
            spec_hash=requirement.fingerprint or str(requirement.id),
            operation_id=operation_id,
            task_type="requirement_resplit",
        )
    except (LLMUnavailableError, LLMGenerationError) as exc:
        return {"ok": False, "error": f"拆分失败（LLM 不可用）：{exc}", "degraded": True}

    existing_fps = {
        row.fingerprint
        for row in db.query(Requirement)
        .filter(Requirement.document_id == document.id, Requirement.deleted_at.is_(None))
        .all()
        if row.fingerprint
    }
    source_title_norm = fingerprint.normalize_title(requirement.title)
    candidates = []
    for item in result.requirements or []:
        if fingerprint.normalize_title(item.title) == source_title_norm:
            continue  # 没拆开：与源需求同名
        fp = _requirement_fp(document.id, item.module_name, item.title)
        if fp in existing_fps:
            continue  # 与现存需求指纹冲突：resplit 只允许新建，禁止覆盖存量需求
        candidates.append(item)

    source_brief = {"id": requirement.id, "title": requirement.title, "chunk_index": chunk.index, "section": chunk.section or ""}
    downstream = {
        "rules": len(rules),
        "testpoints": db.query(TestPoint)
        .filter(TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None))
        .count(),
        "cases": 0,
    }
    point_ids = [
        point.id
        for point in db.query(TestPoint)
        .filter(TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None))
        .all()
    ]
    if point_ids:
        downstream["cases"] = (
            db.query(TestCase)
            .filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None))
            .count()
        )

    if len(candidates) < 2:
        return {"ok": False, "error": RESPLIT_NO_SPLIT_MESSAGE, "candidate_count": len(candidates)}

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "source": source_brief,
            "downstream": downstream,
            "candidates": [_resplit_candidate_brief(item, chunk) for item in candidates],
        }

    # 提交路径：幂等替换上一轮未受保护的子需求
    prev_children = [
        row
        for row in db.query(Requirement)
        .filter(Requirement.document_id == document.id, Requirement.deleted_at.is_(None))
        .all()
        if (row.meta or {}).get("split_from") == requirement_id
    ]
    protected_prev = [row for row in prev_children if is_protected_obj(row)]
    if protected_prev:
        return {
            "ok": False,
            "error": "存在已锁定/人工编辑的历史拆分结果，请先处理后再重新拆分",
        }
    now = datetime.utcnow()
    for child in prev_children:
        child_points = (
            db.query(TestPoint)
            .filter(TestPoint.requirement_id == child.id, TestPoint.deleted_at.is_(None))
            .all()
        )
        child_point_ids = [point.id for point in child_points]
        child_cases = (
            db.query(TestCase)
            .filter(TestCase.test_point_id.in_(child_point_ids), TestCase.deleted_at.is_(None)).all()
            if child_point_ids
            else []
        )
        _soft_delete_requirement_chain(db, child, child_points, child_cases, now)

    stats: dict = {
        "requirements_inserted": 0,
        "requirements_updated": 0,
        "skipped_protected": 0,
        "needs_review": 0,
        "evidence": 0,
        "rules": 0,
        "rule_evidence": 0,
        "clarifications": 0,
    }
    blocked = document_guard(document.doc_type, version.raw)
    for item in candidates:
        _persist_requirement(db, document, version, chunk, item, stats, blocked=blocked)
    child_ids = stats.get("_touched_requirement_ids") or []
    for child_id in child_ids:
        child = db.get(Requirement, child_id)
        if child is None:
            continue
        meta = dict(child.meta or {})
        meta["split_from"] = requirement_id
        child.meta = meta
        child.review_status = "needs_review"  # 拆分产物必须人工复核
    if len(child_ids) < 2:
        db.rollback()
        return {"ok": False, "error": RESPLIT_NO_SPLIT_MESSAGE, "candidate_count": len(child_ids)}

    requirement.stale = True
    meta = dict(requirement.meta or {})
    meta["split_into"] = child_ids
    requirement.meta = meta
    staled = _stale_downstream_for_split(db, requirement_id)
    record_review(
        db,
        target_type="requirement",
        target_id=requirement.id,
        # docs/plans/24 §2：受保护需求经「重新开放并拆分」人工确认后走 resplit_reopen 审计；
        # 原审核记录保留（本记录为新增审计行，不改写历史）
        action="resplit_reopen" if (reopen and was_protected) else "resplit",
        before={"stale": False, "was_protected": was_protected},
        after={"stale": True, "split_into": child_ids, "note": note, "replaced_children": len(prev_children)},
        reviewer="user",
        reason=note or f"resplit_into_{len(child_ids)}",
    )
    db.commit()
    return {
        "ok": True,
        "dry_run": False,
        "created": child_ids,
        "replaced_children": len(prev_children),
        "staled": staled,
    }


def run_resplit_job(job_id: int, requirement_id: int, note: str = "", reopen: bool = False) -> None:
    """后台线程执行单需求细拆（1 次 LLM 调用）：进度/心跳/取消写 AiJob，前端轮询。"""
    from app.core import jobs as job_governance
    from app.core.db import SessionLocal

    db = SessionLocal()
    started = time.monotonic()
    job = None
    try:
        job = db.get(AiJob, job_id)
        if job is None:
            return
        if job_governance.is_cancelled(db, job_id):
            job_governance.mark_cancelled(db, job_id)
            return
        job.progress = 10
        job.heartbeat_at = datetime.utcnow()
        job.result = {"stage": "resplitting", "stage_label": "拆分中", "elapsed_ms": 0}
        db.commit()
        result = resplit_requirement(db, requirement_id, dry_run=False, note=note, reopen=reopen)
        job.result = {
            **result,
            "stage": "done",
            "stage_label": "完成",
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        job.progress = 100
        job.status = "succeeded"
        job.finished_at = datetime.utcnow()
        db.commit()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        job = db.get(AiJob, job_id)
        if job is not None:
            job.status = "failed"
            job.error = str(exc)[:500]
            job.finished_at = datetime.utcnow()
            db.commit()
    finally:
        job_governance.unregister_thread(job_id)
        db.close()


def _expire_stale_rules(db: Session, requirement_id: int, revision: int) -> None:
    _now = datetime.utcnow()
    stale_rules = (
        db.query(BusinessRule)
        .filter(
            BusinessRule.requirement_id == requirement_id,
            BusinessRule.analysis_revision != revision,
            BusinessRule.stale.is_(False),
        )
        .all()
    )
    for rule in stale_rules:
        rule.stale = True
        rule.stale_reason = STALE_REASON_RULE_ABSENT
        rule.stale_at = _now
    if stale_rules:
        mark_rule_impact(db, requirement_id, stale_rules)


def _stale_requirement_downstream(db: Session, requirement_id: int) -> dict:
    """P1-1：需求被文档级收尾置 stale 后，下游未受保护资产按规则失效（不搬资产、不物理删）。

    受保护资产（locked/manual_edited/approved/rejected）保持不动，与 merge/resplit 口径一致。
    """
    _now = datetime.utcnow()
    stale_rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id == requirement_id, BusinessRule.stale.is_(False))
        .all()
    )
    staled_rule_ids = [rule.id for rule in stale_rules]
    for rule in stale_rules:
        rule.stale = True
        rule.stale_reason = STALE_REASON_ABSENT
        rule.stale_at = _now
    points = (
        db.query(TestPoint)
        .filter(TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None))
        .all()
    )
    staled_point_ids: list[int] = []
    conflict_point_ids: list[int] = []
    for point in points:
        if is_protected_obj(point):
            _extra = dict(point.extra or {})
            point.extra = {
                **_extra,
                "conflicts": add_conflict(
                    _extra.get("conflicts"),
                    asset_type="test_point", asset_id=point.id,
                    source_type="absent_in_reanalysis", source_id=requirement_id,
                    reason="上游需求缺席重分析",
                ),
            }
            conflict_point_ids.append(point.id)
        else:
            point.stale = True
            point.stale_reason = STALE_REASON_ABSENT
            point.stale_at = _now
            staled_point_ids.append(point.id)
    cases = (
        db.query(TestCase)
        .filter(
            TestCase.test_point_id.in_([p.id for p in points]),
            TestCase.deleted_at.is_(None),
        )
        .all()
    )
    staled_case_ids: list[int] = []
    conflict_case_ids: list[int] = []
    for case in cases:
        if is_protected_obj(case):
            _meta = dict(case.meta or {})
            case.meta = {
                **_meta,
                "conflicts": add_conflict(
                    _meta.get("conflicts"),
                    asset_type="test_case", asset_id=case.id,
                    source_type="absent_in_reanalysis", source_id=requirement_id,
                    reason="上游需求缺席重分析",
                ),
            }
            conflict_case_ids.append(case.id)
        elif case.stale is not True:
            case.stale = True
            case.stale_reason = STALE_REASON_ABSENT
            case.stale_at = _now
            staled_case_ids.append(case.id)
    return {
        "rules": len(staled_rule_ids),
        "points": len(staled_point_ids),
        "cases": len(staled_case_ids),
        "conflict_points": len(conflict_point_ids),
        "conflict_cases": len(conflict_case_ids),
        "stale_rule_ids": staled_rule_ids,
        "stale_point_ids": staled_point_ids,
        "stale_case_ids": staled_case_ids,
        "conflict_point_ids": conflict_point_ids,
        "conflict_case_ids": conflict_case_ids,
    }


def _close_absent_requirements(db: Session, document: Document, touched_ids: set[int]) -> dict:
    """P1-1：完整成功重分析后，本轮未出现的旧需求置 stale（可解释的差异统计 + 受保护跳过）。

    只处理未软删、未失效、未受保护的缺席需求；受保护需求整体跳过（不失效、不碰下游）。
    重新出现的稳定指纹会在 _persist_requirement 中复活（stale 需求内容更新时被覆盖为有效）。
    """
    query = db.query(Requirement).filter(
        Requirement.document_id == document.id,
        Requirement.deleted_at.is_(None),
        or_(Requirement.stale.is_(False), Requirement.stale.is_(None)),
    )
    if touched_ids:
        query = query.filter(~Requirement.id.in_(touched_ids))
    absent = query.all()
    staled = 0
    protected_skipped = 0
    downstream = {"rules": 0, "points": 0, "cases": 0, "conflict_points": 0, "conflict_cases": 0}
    stale_req_ids: list[int] = []
    conflict_req_ids: list[int] = []
    stale_rule_ids: list[int] = []
    stale_point_ids: list[int] = []
    stale_case_ids: list[int] = []
    conflict_point_ids: list[int] = []
    conflict_case_ids: list[int] = []
    for requirement in absent:
        if is_protected_obj(requirement):
            # B10：受保护需求缺席写冲突（不失效、不碰下游）
            _meta = dict(requirement.meta or {})
            requirement.meta = {
                **_meta,
                "conflicts": add_conflict(
                    _meta.get("conflicts"),
                    asset_type="requirement", asset_id=requirement.id,
                    source_type="absent_in_reanalysis", source_id=document.id,
                    reason="文档重分析中缺席",
                ),
            }
            protected_skipped += 1
            conflict_req_ids.append(requirement.id)
            continue
        requirement.stale = True
        requirement.stale_reason = STALE_REASON_ABSENT  # B19：写列，不再写 meta.stale_reason
        requirement.stale_at = datetime.utcnow()
        staled += 1
        stale_req_ids.append(requirement.id)
        changed = _stale_requirement_downstream(db, requirement.id)
        downstream["rules"] += changed["rules"]
        downstream["points"] += changed["points"]
        downstream["cases"] += changed["cases"]
        downstream["conflict_points"] += changed["conflict_points"]
        downstream["conflict_cases"] += changed["conflict_cases"]
        stale_rule_ids.extend(changed["stale_rule_ids"])
        stale_point_ids.extend(changed["stale_point_ids"])
        stale_case_ids.extend(changed["stale_case_ids"])
        conflict_point_ids.extend(changed["conflict_point_ids"])
        conflict_case_ids.extend(changed["conflict_case_ids"])
    # D10：缺席收尾写动作级审计（after 含 stale_assets / conflict_assets 明细）
    if stale_req_ids or conflict_req_ids:
        record_review(
            db,
            target_type="document",
            target_id=document.id,
            action="stale",
            before={},
            after={
                "reason": "absent_in_reanalysis",
                "stale_assets": {
                    "requirements": stale_req_ids,
                    "rules": stale_rule_ids,
                    "points": stale_point_ids,
                    "cases": stale_case_ids,
                },
                "conflict_assets": {
                    "requirements": conflict_req_ids,
                    "points": conflict_point_ids,
                    "cases": conflict_case_ids,
                },
            },
            reviewer="system",
            reason="document_reanalysis_absent",
        )
    if staled:
        db.commit()
    return {
        "absent_staled": staled,
        "absent_protected_skipped": protected_skipped,
        "downstream": downstream,
    }


def _persist_requirement(db: Session, document: Document, version: DocumentVersion, chunk, data, stats: dict,
                         *, blocked=None) -> None:
    fp = _requirement_fp(document.id, data.module_name, data.title)

    valid_evidence = [item for item in data.evidence if _quote_ok_in_chunk(item.quote, chunk)]
    dropped_evidence = len(data.evidence) - len(valid_evidence)

    original_reasoning = data.reasoning_type
    reasoning = data.reasoning_type
    confidence = data.confidence or 0.0
    if reasoning == "explicit" and (not valid_evidence or dropped_evidence):
        reasoning = "inferred"
        confidence = min(confidence, 0.5)
    # 分层复核（docs/reviews/2026-12-06 复核报告 R2，产品拍板）：
    # inferred 与 unknown 一律进入待复核独立队列，「未经人工确认不算已审核」；
    # 明确来自原文的 explicit 仍按现有流程落 draft。
    needs_review = reasoning in ("unknown", "inferred") or (original_reasoning == "explicit" and not valid_evidence)

    existing = (
        db.query(Requirement)
        .filter(Requirement.document_id == document.id, Requirement.fingerprint == fp, Requirement.deleted_at.is_(None))
        .first()
    )
    if existing is not None and is_protected_obj(existing):
        stats["skipped_protected"] += 1
        stats.setdefault("_preserved_requirement_ids", []).append(existing.id)
        if (not existing.stale and not needs_review and existing.document_version_id != version.id
                and changed_evidence(db, "requirement", existing.id, valid_evidence, version)):
            reason = f"文档第 {version.version} 版的原文依据已变化，保留已审核或锁定的需求，请比对后确认"
            if flag_conflict(existing, "requirement", STALE_REASON_UPSTREAM, version.id, reason):
                record_review(db, target_type="requirement", target_id=existing.id, action="conflict",
                              before={"document_version_id": existing.document_version_id},
                              after={"source_version_id": version.id}, reviewer="system", reason=reason)
            stats.setdefault("quality_warnings", []).append(
                {"kind": "protected_evidence_changed", "requirement_id": existing.id, "message": reason}
            )
        return

    # 保留 explicit 原始依据类型。命中文字仍可能只描述现状、缺少限定条件或颠倒结论。
    question = review_question(chunk, [e.quote for e in valid_evidence], data, blocked=blocked) if reasoning == "explicit" else ""
    needs_review = needs_review or bool(question)
    if existing is None:
        stats["requirements_inserted"] += 1
        row = Requirement(
            project_id=document.project_id,
            document_id=document.id,
            document_version_id=version.id,
            module_name=data.module_name or "",
            title=data.title,
            description=data.description or "",
            preconditions=list(data.preconditions or []),
            postconditions=list(data.postconditions or []),
            priority=data.priority if data.priority in {"P0", "P1", "P2", "P3"} else "P2",
            confidence=confidence,
            reasoning_type=reasoning,
            review_status="needs_review" if needs_review else "draft",
            clarifications=list(data.clarifications or []),
            meta={},
            fingerprint=fp,
        )
        db.add(row)
        db.flush()
    else:
        if existing.reasoning_type == "explicit" and reasoning != "explicit":
            # R3（复核报告）：本轮证据降级不得静默丢需求——保留旧 explicit 内容、
            # 计入 touched（防止差异收尾误置 stale），并写质量告警供人工复核。
            stats["requirements_skipped_degraded"] = stats.get("requirements_skipped_degraded", 0) + 1
            stats["quality_warnings"].append(
                {
                    "requirement_id": existing.id,
                    "kind": "explicit_degraded",
                    "message": f"需求「{existing.title}」本轮未获得原文依据（降级为 {reasoning}），保留上一轮明确依据内容待人工确认",
                }
            )
            stats.setdefault("_preserved_requirement_ids", []).append(existing.id)
            return
        # D2：人为失效（合并/拆分）禁止自动复活（v3.2 B9.2；否则重分析/resume 会复活拆分源需求）
        _meta = existing.meta or {}
        if existing.stale and (
            _meta.get("superseded_by") or _meta.get("split_into") or existing.stale_reason in MANUAL_STALE_REASONS
        ):
            record_review(
                db,
                target_type="requirement",
                target_id=existing.id,
                action="revive_blocked",
                before={"stale": True, "stale_reason": existing.stale_reason},
                after={"stale": True},
                reason="人为失效（合并/拆分）禁止自动复活",
            )
            stats["revive_blocked"] = stats.get("revive_blocked", 0) + 1
            stats.setdefault("_preserved_requirement_ids", []).append(existing.id)
            return
        stats["requirements_updated"] += 1
        if not needs_review and existing.review_status == "needs_review":
            existing.review_status = "draft"
        existing.document_version_id = version.id
        existing.module_name = data.module_name or existing.module_name
        existing.stale = False
        existing.stale_at = existing.stale_reason = None
        existing.description = data.description or existing.description
        existing.preconditions = list(data.preconditions or [])
        existing.postconditions = list(data.postconditions or [])
        existing.priority = data.priority if data.priority in {"P0", "P1", "P2", "P3"} else existing.priority
        existing.confidence = confidence
        existing.reasoning_type = reasoning
        existing.clarifications = list(data.clarifications or [])
        if needs_review:
            existing.review_status = "needs_review"
        row = existing
        row.fingerprint = fp
        db.flush()

    if needs_review:
        stats["needs_review"] += 1
    if question:
        row.clarifications = list(dict.fromkeys([question, *(row.clarifications or [])]))
        stats.setdefault("quality_warnings", []).append(
            {"kind": "source_intent", "requirement_id": row.id, "message": question}
        )

    db.query(Evidence).filter(
        Evidence.target_type == "requirement", Evidence.target_id == row.id
    ).delete(synchronize_session=False)
    for item in valid_evidence:
        db.add(
            Evidence(
                project_id=document.project_id,
                document_id=document.id,
                document_version_id=version.id,
                target_type="requirement",
                target_id=row.id,
                section=item.section or chunk.section or "",
                page=item.page if item.page is not None else chunk.page,
                paragraph=item.paragraph if item.paragraph is not None else chunk.paragraph_start,
                quote=item.quote,
            )
        )
        stats["evidence"] += 1

    is_explicit_context = reasoning == "explicit" and bool(valid_evidence)
    for rule in data.rules:
        rule_fp = fingerprint.build(
            {"kind": "rule", "requirement": fp, "name": fingerprint.normalize_title(rule.name)}
        )
        rule_row = (
            db.query(BusinessRule)
            .filter(BusinessRule.requirement_id == row.id, BusinessRule.fingerprint == rule_fp)
            .first()
        )
        # docs/plans/17 阶段一：规则级证据——复用 _quote_ok 逐字校验（与需求级证据同路径）；
        # 无有效引文的规则不得标 explicit，降级为待确认（历史/旧模型输出同样保守处理）。
        valid_rule_evidence = [item for item in (rule.evidence or []) if _quote_ok_in_chunk(item.quote, chunk)]
        rule_reasoning = rule.reasoning_type
        if rule_reasoning == "explicit" and not valid_rule_evidence:
            rule_reasoning = "inferred"
        explicit = bool(rule.is_explicit) and is_explicit_context and bool(valid_rule_evidence)
        needs_confirmation = bool(rule.needs_confirmation) or not explicit
        if rule_row is None:
            rule_row = BusinessRule(
                project_id=document.project_id,
                requirement_id=row.id,
                name=rule.name,
                description=rule.description or "",
                rule_type=rule.rule_type or "business",
                is_explicit=explicit,
                needs_confirmation=needs_confirmation,
                reasoning_type=rule_reasoning,
                review_status="draft",
                fingerprint=rule_fp,
                analysis_revision=version.version,
                stale=False,
            )
            db.add(rule_row)
            db.flush()
        else:
            if rule_row.is_explicit and not rule_row.stale and not explicit and not valid_rule_evidence:
                # 新版仍返回了该规则，但引文不可信。保留上轮规则和证据，避免误判为缺席。
                rule_row.analysis_revision = version.version
                stats.setdefault("quality_warnings", []).append({
                    "kind": "rule_evidence_degraded", "requirement_id": row.id,
                    "message": f"规则「{rule_row.name}」缺少有效新引文，保留上次证据，请复核",
                })
                continue
            if (not rule_row.stale and rule_row.analysis_revision != version.version
                    and changed_evidence(db, "business_rule", rule_row.id, valid_rule_evidence, version)):
                mark_rule_impact(db, row.id, [rule_row], version_id=version.id)
                stats.setdefault("quality_warnings", []).append({
                    "kind": "rule_evidence_changed", "requirement_id": row.id,
                    "message": f"规则「{rule.name}」的原文依据已变化，请复核关联测试点和用例",
                })
            rule_row.name = rule.name
            rule_row.description = rule.description or rule_row.description
            rule_row.rule_type = rule.rule_type or rule_row.rule_type
            rule_row.is_explicit = explicit
            rule_row.needs_confirmation = needs_confirmation
            rule_row.reasoning_type = rule_reasoning
            rule_row.analysis_revision = version.version
            rule_row.stale = False
            rule_row.stale_reason = rule_row.stale_at = None
        # 规则证据与需求证据同款 replace 模式：先清后写，证据随块重分析同步刷新
        db.query(Evidence).filter(
            Evidence.target_type == "business_rule", Evidence.target_id == rule_row.id
        ).delete(synchronize_session=False)
        for item in valid_rule_evidence:
            db.add(
                Evidence(
                    project_id=document.project_id,
                    document_id=document.id,
                    document_version_id=version.id,
                    target_type="business_rule",
                    target_id=rule_row.id,
                    section=item.section or chunk.section or "",
                    page=item.page if item.page is not None else chunk.page,
                    paragraph=item.paragraph if item.paragraph is not None else chunk.paragraph_start,
                    quote=item.quote,
                )
            )
            stats["rule_evidence"] = stats.get("rule_evidence", 0) + 1
        stats["rules"] += 1
    stats.setdefault("_touched_requirement_ids", []).append(row.id)

    # A1 编号/章节追溯：确定性提取块内编号与章节引用，合并进 Requirement.meta（不覆盖既有键）
    trace_meta = build_trace_meta(getattr(chunk, "text", "") or "", data.rules)
    merged_meta = dict(row.meta or {})
    # docs/plans/17 阶段四：生成产物 Prompt 版本追溯（需求链由 meta 承载，测试点/用例各有列）
    merged_meta["prompt_version"] = get_prompt_version()
    if trace_meta:
        for key, value in trace_meta.items():
            if key in ("rule_codes", "sections"):
                merged = list(dict.fromkeys([*list(merged_meta.get(key) or []), *list(value)]))
                if merged:
                    merged_meta[key] = merged
            else:
                merged_meta[key] = value
    # Semantic categories are tied to the verified evidence row and its
    # document version. A classification does not alter historical approvals.
    from app.requirement.semantic_review import POLICY_VERSION, classify_clauses
    db.flush()
    evidence_rows = db.query(Evidence).filter(
        Evidence.project_id == document.project_id, Evidence.document_id == document.id,
        Evidence.document_version_id == version.id,
        or_( (Evidence.target_type == "requirement") & (Evidence.target_id == row.id),
             (Evidence.target_type == "business_rule") & Evidence.target_id.in_(
                 db.query(BusinessRule.id).filter(BusinessRule.requirement_id==row.id))),
    ).order_by(Evidence.id).all()
    source_text = getattr(chunk,"text","") or ""
    classifications = []
    for item in evidence_rows:
        quote = item.quote or ""
        offset = source_text.find(quote) if quote and source_text.count(quote)==1 else -1
        classifications.append({"evidence_id":item.id,"kind": "clarify" if not quote else None,
            "target_type":item.target_type,"target_id":item.target_id,"section":item.section,
            "document_version_id":version.id,"source_offset":offset if offset>=0 else None,
            "clauses":classify_clauses(quote)})
    previous=(merged_meta.get("semantic_review") or {})
    # Human classifications apply only to the same evidence/version; on a
    # replaced evidence row they remain in ReviewRecord, not silently copied.
    merged_meta["semantic_review"]={"policy_version":POLICY_VERSION, "document_version_id":version.id,
        "source_classifications":classifications}
    if previous.get("document_version_id")==version.id and previous.get("manual_classifications"):
        active_ids={item["evidence_id"] for item in classifications}
        merged_meta["semantic_review"]["manual_classifications"]={
            key:value for key,value in previous["manual_classifications"].items()
            if str(key).split(":",1)[0].isdigit() and int(str(key).split(":",1)[0]) in active_ids}
    row.meta = merged_meta

    if needs_review:
        questions = list(row.clarifications or [])
        if not questions:
            questions = [f"需求信息不足，请确认：{data.title}"]
        existing_questions = {
            item.question
            for item in db.query(Clarification).filter(Clarification.requirement_id == row.id).all()
        }
        for question in questions:
            if question in existing_questions:
                continue
            db.add(
                Clarification(
                    requirement_id=row.id,
                    question=question,
                    reason=INSUFFICIENT_EVIDENCE_REASON,
                )
            )
            stats["clarifications"] += 1


def list_requirements(
    db: Session,
    *,
    project_id: int | None = None,
    document_id: int | None = None,
    review_status: str | None = None,
    reasoning_type: str | None = None,
    clarification_kind: str | None = None,
    clarification_status: str | None = None,
    page: int = 1,
    size: int = 20,
    stale: bool | None = None,
    ids: list[int] | None = None,
    sort: str = "review",
) -> tuple[list[Requirement], int]:
    query = db.query(Requirement).filter(Requirement.deleted_at.is_(None))
    if project_id:
        query = query.filter(Requirement.project_id == project_id)
    if document_id:
        query = query.filter(Requirement.document_id == document_id)
    if review_status:
        query = query.filter(status_filter(Requirement.review_status, review_status))
    if reasoning_type:
        # 分层复核队列：inferred/unknown/explicit 子队列筛选（复核报告 R2 拍板）
        query = query.filter(Requirement.reasoning_type == reasoning_type)
    if clarification_kind is not None or clarification_status is not None:
        # 方案 60 §5.3：筛选「存在该 kind/status 质疑点」的需求（与 project_id/review_status/stale 正交）。
        # clarification_status 缺省按 open 口径：status 为空或非 resolved/closed；all 不限制状态。
        status = clarification_status or "open"
        exists_query = db.query(Clarification.id).filter(Clarification.requirement_id == Requirement.id)
        if clarification_kind is not None:
            if clarification_kind == "general":
                # 历史行 kind 为空时对外按 general 展示（见 routes._clarification_brief），筛选口径保持一致
                exists_query = exists_query.filter(or_(Clarification.kind == "general", Clarification.kind.is_(None)))
            else:
                exists_query = exists_query.filter(Clarification.kind == clarification_kind)
        if status == "open":
            exists_query = exists_query.filter(
                or_(Clarification.status.is_(None), ~Clarification.status.in_(["resolved", "closed"]))
            )
        elif status in ("resolved", "closed"):
            exists_query = exists_query.filter(Clarification.status == status)
        query = query.filter(exists_query.exists())
    if stale is not None:
        query = query.filter(Requirement.stale == stale)
    if ids:
        # 深链兜底：按 ID 批量取需求（项目需求超过 500 条时，下拉选项未必包含目标需求）
        query = query.filter(Requirement.id.in_(ids))
    total = query.count()
    # 先筛选再排序和分页。最近录入按创建时间，不因重审、改名而置顶。同刻按主键消歧。
    if sort == "recent":
        query = query.order_by(Requirement.created_at.desc(), Requirement.id.desc())
        return query.offset((page - 1) * size).limit(size).all(), total
    # 原有复核顺序按状态、依据、优先级、编号。
    status_rank = case(
        (Requirement.review_status == "needs_review", 0),
        (Requirement.review_status == "draft", 1),
        (Requirement.review_status == "generated", 1),
        (Requirement.review_status == "approved", 2),
        else_=3,
    )
    reasoning_rank = case(
        (Requirement.reasoning_type == "unknown", 0),
        (Requirement.reasoning_type == "inferred", 1),
        (Requirement.reasoning_type == "explicit", 2),
        else_=3,
    )
    items = (
        query.order_by(status_rank, reasoning_rank, Requirement.priority.asc(), Requirement.id.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    return items, total


def get_requirement(db: Session, requirement_id: int) -> dict | None:
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        return None
    rules = db.query(BusinessRule).filter(BusinessRule.requirement_id == requirement.id).all()
    evidence = db.query(Evidence).filter(Evidence.target_type == "requirement", Evidence.target_id == requirement.id).all()
    clarifications = db.query(Clarification).filter(Clarification.requirement_id == requirement.id).all()
    # docs/plans/17 体验优化 C：规则级证据映射（前端业务规则表证据列的数据来源）
    rule_evidence: dict[int, list] = defaultdict(list)
    if rules:
        for item in (
            db.query(Evidence)
            .filter(
                Evidence.target_type == "business_rule",
                Evidence.target_id.in_([rule.id for rule in rules]),
            )
            .all()
        ):
            rule_evidence[item.target_id].append(item)
    return {
        "requirement": requirement,
        "rules": rules,
        "evidence": evidence,
        "clarifications": clarifications,
        "rule_evidence": rule_evidence,
    }


def update_requirement(db: Session, requirement_id: int, payload: dict, reviewer: str = "system") -> Requirement | None:
    reserve_write(db)
    requirement = db.get(Requirement, requirement_id)
    if payload.get("expected_revision") is not None:
        sources = ReviewSources(db, [requirement] if requirement else [])
        check_revision(requirement, payload["expected_revision"], revision_for=sources.revision)
    if requirement is None or requirement.deleted_at is not None:
        return None
    # 方案 60 F0：stale 需求禁止通过 PATCH 改复核状态（与 manual-review 一致，路由层转 409）；
    # 只改标题/描述/优先级等非复核字段时仍允许。
    if payload.get("review_status") is not None:
        ensure_not_stale(requirement, asset_type="需求")
    before = {
        "title": requirement.title,
        "module_name": requirement.module_name,
        "priority": requirement.priority,
        "review_status": requirement.review_status,
    }
    for field in ("title", "description", "module_name", "priority", "review_status"):
        if field in payload and payload[field] is not None:
            setattr(requirement, field, payload[field])
            requirement.manual_edited = True
    if "preconditions" in payload and payload["preconditions"] is not None:
        requirement.preconditions = payload["preconditions"]
        requirement.manual_edited = True
    if "postconditions" in payload and payload["postconditions"] is not None:
        requirement.postconditions = payload["postconditions"]
        requirement.manual_edited = True
    if payload.get("review_status") == "approved":
        requirement.locked = True
    record_review(
        db,
        target_type="requirement",
        target_id=requirement.id,
        action="update",
        before=before,
        after={
            "title": requirement.title,
            "module_name": requirement.module_name,
            "priority": requirement.priority,
            "review_status": requirement.review_status,
        },
        reviewer=reviewer,
        reason=payload.get("reason", ""),
    )
    db.commit()
    db.refresh(requirement)
    return requirement


def bulk_review(db: Session, ids: list[int], action: str, reason: str = "", reviewer: str = "system",
                dry_run: bool = False, *, expected_revisions: dict[int, str] | None = None,
                preview_token: str | None = None) -> dict:
    if action not in ("approve", "reject"):
        raise ValueError("invalid action")
    if not dry_run:
        reserve_write(db)
    requirements = db.query(Requirement).filter(Requirement.id.in_(ids), Requirement.deleted_at.is_(None)).all()
    # 方案 60 F0：批量复核跳过 stale（与测试点 bulk 口径一致）；
    # affected/ids 只含实际处理项，新增 skipped=失效跳过数；needs_review/stale 保持全选口径。
    active_items = [item for item in requirements if not item.stale]
    preview = check_preview("requirement", action, ids, requirements, active_items, dry_run=dry_run,
                            expected_revisions=expected_revisions, preview_token=preview_token,
                            revision_for=ReviewSources(db, requirements).revision)
    skipped = len(requirements) - len(active_items)
    # needs_review/stale 为变更前全选口径快照（与测试点 bulk 一致：预演与真实执行同口径）
    pending_before = sum(1 for item in requirements if item.review_status == "needs_review")
    stale_before = sum(1 for item in requirements if item.stale)
    touched = []
    for requirement in active_items:
        touched.append(requirement.id)
        if dry_run:
            continue
        before = {"review_status": requirement.review_status}
        requirement.review_status = "approved" if action == "approve" else "rejected"
        if action == "approve":
            requirement.locked = True
        record_review(
            db,
            target_type="requirement",
            target_id=requirement.id,
            action=action,
            before=before,
            after={"review_status": requirement.review_status},
            reviewer=reviewer,
            reason=reason,
        )
    if not dry_run:
        db.commit()
    return {
        **preview,
        "affected": len(touched),
        "skipped": skipped,
        "ids": touched,
        "dry_run": dry_run,
        "needs_review": pending_before,
        "stale": stale_before,
    }


def _soft_delete_requirement_chain(db: Session, requirement: Requirement, points: list, cases: list, now: datetime) -> None:
    preflight = source_links.preflight_case_delete(db, cases)
    if preflight["blockers"]:
        raise ValueError(
            "来源用例生成的 E2E 场景被套件引用，不能整链删除；请先从套件移除（blockers="
            + ",".join(str(item.get("suite_id")) for item in preflight["blockers"][:5])
            + "）"
        )
    requirement.deleted_at = now
    for point in points:
        point.deleted_at = now
    source_links.soft_delete_case_chain(db, cases, now)


def delete_requirement(db: Session, requirement_id: int, *, confirm: bool = False, preview_token=None) -> dict:
    if confirm:
        reserve_write(db)
    requirement = db.get(Requirement, requirement_id)
    if requirement is None or requirement.deleted_at is not None:
        return {"deleted": False, "error": "requirement not found"}
    point_query = db.query(TestPoint).filter(
        TestPoint.requirement_id == requirement_id, TestPoint.deleted_at.is_(None)
    )
    points = point_query.all()
    point_ids = [point.id for point in points]
    cases = (
        db.query(TestCase).filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None)).all()
        if point_ids
        else []
    )
    preflight = source_links.preflight_case_delete(db, cases)
    affected = {"testpoints": len(points), "cases": len(cases)}
    if preflight["scenarios"]:
        affected["scenarios"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        return {"deleted": False, "blocked": True, "blockers": preflight["blockers"], "affected": affected}
    proof = check_deletion("requirement", [requirement], points, cases, preflight["scenarios"],
                           confirm=confirm, expected=preview_token)
    if not confirm:
        return {"deleted": False, "requires_confirm": True, "affected": affected, **proof}

    now = datetime.utcnow()
    _soft_delete_requirement_chain(db, requirement, points, cases, now)
    db.commit()
    return {
        "deleted": True,
        "affected": {
            "testpoints_removed": len(points),
            "testpoints_kept": 0,
            "cases_removed": len(cases),
        },
    }


def bulk_delete(db: Session, ids: list[int], *, confirm: bool = False, preview_token=None) -> dict:
    if confirm:
        reserve_write(db)
    requirements = (
        db.query(Requirement).filter(Requirement.id.in_(ids), Requirement.deleted_at.is_(None)).all()
        if ids
        else []
    )
    affected = {"requirements_removed": 0, "testpoints_removed": 0, "cases_removed": 0}
    now = datetime.utcnow()
    chains = []
    for requirement in requirements:
        points = (
            db.query(TestPoint)
            .filter(TestPoint.requirement_id == requirement.id, TestPoint.deleted_at.is_(None))
            .all()
        )
        point_ids = [point.id for point in points]
        cases = (
            db.query(TestCase).filter(TestCase.test_point_id.in_(point_ids), TestCase.deleted_at.is_(None)).all()
            if point_ids
            else []
        )
        chains.append((requirement, points, cases))
        affected["requirements_removed"] += 1
        affected["testpoints_removed"] += len(points)
        affected["cases_removed"] += len(cases)
    all_cases = [case for _, _, cases in chains for case in cases]
    preflight = source_links.preflight_case_delete(db, all_cases)
    if preflight["scenarios"]:
        affected["scenarios_removed"] = len(preflight["scenarios"])
    if preflight["blockers"]:
        return {"deleted": False, "blocked": True, "blockers": preflight["blockers"], "affected": affected}
    all_points = [point for _, points, _ in chains for point in points]
    proof = check_deletion("requirements", requirements, all_points, all_cases, preflight["scenarios"],
                           confirm=confirm, expected=preview_token)
    if confirm:
        for requirement, points, cases in chains:
            _soft_delete_requirement_chain(db, requirement, points, cases, now)
        db.commit()
        return {"deleted": True, "affected": affected}
    return {"requires_confirm": True, "affected": affected, **proof}


def list_evidence(db: Session, requirement_id: int) -> list[Evidence]:
    return db.query(Evidence).filter(Evidence.target_type == "requirement", Evidence.target_id == requirement_id).all()


def list_clarifications(db: Session, requirement_id: int) -> list[Clarification]:
    return db.query(Clarification).filter(Clarification.requirement_id == requirement_id).all()


def update_clarification(db: Session, clarification_id: int, status: str) -> Clarification | None:
    clarification = db.get(Clarification, clarification_id)
    if clarification is None:
        return None
    clarification.status = status
    db.commit()
    db.refresh(clarification)
    return clarification
