"""v1.2 阶段 2：需求一致性分析编排（同步 run_consistency + 异步任务 run_consistency_job）。

主链路（docs/plans/20 §3.2）：需求资产 → Fact 抽取 → 候选召回 → LLM 精审 → 归并 → Clarification。
全部需求进入候选发现（无 400 上限）；覆盖口径区分「无候选 / 待精审 / 精审完成 / 失败」。
"""
from __future__ import annotations

import time
from datetime import datetime

from sqlalchemy.orm import Session

from app.consistency import candidates as candidate_engine
from app.consistency import embed as embed_support
from app.consistency import facts as fact_engine
from app.consistency import judge as judge_engine
from app.consistency import merge as merge_engine
from app.core import jobs as job_governance
from app.models import AiJob, BusinessRule, Document, Requirement
from app.requirement import ambiguity as ambiguity_detector

STAGE_LABELS = {
    "extracting_facts": "事实抽取",
    "embedding": "向量刷新",
    "recalling": "候选召回",
    "judging": "候选精审",
    "merging": "归并落库",
}


def run_consistency(db: Session, document: Document, *, use_llm: bool = True, progress_cb=None) -> dict:
    """文档级一致性分析（同步路径）。progress_cb(stage, payload) 供任务层写进度/心跳/取消。"""
    requirements = (
        db.query(Requirement)
        .filter(Requirement.document_id == document.id, Requirement.deleted_at.is_(None))
        .order_by(Requirement.id.asc())
        .all()
    )
    total = len(requirements)
    started = time.monotonic()

    def report(stage: str, payload: dict) -> None:
        if progress_cb is not None:
            progress_cb(stage, payload)

    # 1) 确定性规则（与旧歧义评审链路共用规则，幂等落库）
    det = ambiguity_detector.detect_deterministic_conflicts(requirements, {})
    inserted_det = ambiguity_detector._persist_findings(db, requirements, det)
    db.commit()

    # 2) Fact 抽取（全量需求，无上限；输入含业务规则，规则命中的事实记录 rule_id/业务实体）
    rules_by_req: dict[int, list] = {}
    for rule in (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id.in_([r.id for r in requirements]), BusinessRule.stale.is_(False))
        .all()
    ):
        rules_by_req.setdefault(rule.requirement_id, []).append(rule)
    facts_stats = {"processed": 0, "extracted": 0}
    for index, requirement in enumerate(requirements):
        facts_stats["extracted"] += fact_engine.extract_facts(db, requirement, rules=rules_by_req.get(requirement.id, []))
        facts_stats["processed"] += 1
        if (index + 1) % 100 == 0 or index + 1 == total:
            db.flush()
            report("extracting_facts", {**facts_stats, "total": total})
    db.commit()

    # 3) Embedding 刷新（增量；不可用则降级，语义召回跳过）
    emb_status = embed_support.refresh_embeddings(db, requirements)
    db.commit()
    report("embedding", {"status": emb_status["status"], "model": emb_status["model"]})

    # 4) 候选召回（三路并集）
    recall = candidate_engine.recall_candidates(db, document.id, requirements, emb_status)
    db.commit()
    report("recalling", {"total_candidates": recall["total_candidates"], "no_candidate": recall["requirements_no_candidate"]})

    # 5) LLM 精审（候选数 + Token 预算）
    judge_stats: dict
    if use_llm:
        def judge_progress(done: int, total: int) -> None:
            report("judging", {"done": done, "total": total})

        judge_stats = judge_engine.judge_candidates(db, document.id, progress_cb=judge_progress)
        db.commit()
    else:
        judge_stats = {"status": "skipped", "candidates_total": recall["total_candidates"], "pending": recall["total_candidates"], "error": "use_llm=false"}

    # 6) 归并 + Clarification 落库
    merged = merge_engine.merge_and_persist(db, document.id, requirements)
    report("merging", {"inserted": merged["clarifications_inserted"]})

    degraded = judge_stats.get("status") != "ok"
    partial = bool(judge_stats.get("budget_hit") or judge_stats.get("pending") or judge_stats.get("failed_batches"))
    findings_total = len(det) + merged["issues_found"] + merged["uncertain_surfaced"]
    degraded_message = ""
    if judge_stats.get("status") == "unavailable":
        degraded_message = "模型不可用，本次仅完成事实抽取与候选召回；候选已保留为「待精审」，可配置模型后重试。"
    elif judge_stats.get("status") == "partial":
        degraded_message = f"模型部分调用失败（{judge_stats.get('failed_batches')} 批），部分候选待精审。"
    elif judge_stats.get("budget_hit"):
        degraded_message = "精审预算耗尽（候选数/Token 上限），剩余候选标记为「待精审」。"
    return {
        "ok": True,
        "stage": "done",
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        # 覆盖口径（§5.7：无候选≠无问题，待精审≠无问题）
        "coverage": {
            "total_requirements": total,
            "with_facts": recall.get("with_facts", 0),
            "requirements_in_candidates": recall.get("requirements_in_candidates", 0),
            "requirements_no_candidate": recall.get("requirements_no_candidate", 0),
            "candidates_total": recall.get("total_candidates", 0),
            "judged": judge_stats.get("judged", 0),
            "judge_failed_batches": judge_stats.get("failed_batches", 0),
            "pending": judge_stats.get("pending", 0),
            "tokens_used": judge_stats.get("tokens_used", 0),
            "budget_hit": bool(judge_stats.get("budget_hit")),
            "candidate_types": recall.get("candidate_types", {}),
        },
        "facts": facts_stats,
        "recall": recall,
        "embedding": emb_status,
        "judge": judge_stats,
        "findings_total": findings_total,
        "deterministic": len(det),
        "llm_issues": merged["issues_found"],
        "uncertain": merged["uncertain_surfaced"],
        "inserted": inserted_det + merged["clarifications_inserted"],
        "groups": merged["groups"],
        "partial": partial,
        "degraded": degraded,
        "degraded_message": degraded_message,
        "total_requirements": total,
        "reviewed_count": judge_stats.get("judged", 0),
    }


def run_consistency_job(job_id: int, document_id: int, *, use_llm: bool = True) -> None:
    """后台线程执行文档一致性分析：进度/心跳/取消写 AiJob，前端轮询。"""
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

        def progress(stage: str, payload: dict) -> None:
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            elapsed_ms = int((time.monotonic() - started) * 1000)
            job.current_stage = stage
            job.heartbeat_at = datetime.utcnow()
            # 阶段基值：facts 0-30 / embedding 35 / recall 40 / judging 40-90 / merging 95
            if stage == "extracting_facts":
                pct = int((payload.get("processed") or 0) * 30 / max(1, payload.get("total") or 1))
            elif stage == "judging":
                pct = 40 + int((payload.get("done") or 0) * 50 / max(1, payload.get("total") or 1))
            else:
                pct = {"embedding": 35, "recalling": 40, "merging": 95}.get(stage, 10)
            job.progress = max(0, min(99, pct))
            job.result = {
                "stage": stage,
                "stage_label": STAGE_LABELS.get(stage, stage),
                "elapsed_ms": elapsed_ms,
                **payload,
            }
            db.commit()

        result = run_consistency(db, document, use_llm=use_llm, progress_cb=progress)
        result["stage"] = "done"
        result["stage_label"] = "完成"
        job.result = result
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
