"""DEF-004 文档级真实歧义/冲突识别。

分两路（与既有 review_requirement 的 D3 单条评审互补）：
1. **确定性冲突规则**（无需 LLM，可稳定复现、可单测）：
   - 数值阈值冲突：同一文档同一单位/口径出现多个不同数值阈值；
   - 舍入口径冲突：文档内出现多种舍入/取整方式；
   - 未明确/待确认表述：需求文本含待定/未说明语义。
2. **文档级 LLM 评审**（跨块/跨表冲突与语义歧义，显式触发，LLM 不可用时优雅降级）。

产出 Clarification（kind=ambiguity/inconsistency/incomplete），按需求归属、分通道统计。
确定性规则在 `analyze_document` 结束时自动执行（不依赖 LLM，测试环境零网络调用）。
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import jobs as job_governance
from app.core.cache import sha256
from app.core.config import settings
from app.core.eta import estimate_eta
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import document_ambiguity_review_prompt
from app.models import AiJob, BusinessRule, Clarification, Document, Requirement

logger = logging.getLogger(__name__)

FINDING_KINDS = ("ambiguity", "inconsistency", "incomplete")

# docs/plans/17 阶段四：LLM 评审分块化——每块输入预算受控，超上限显式「部分完成」而非静默截断
AMBIGUITY_LLM_CHUNK_SIZE = 60
AMBIGUITY_LLM_MAX_REQUIREMENTS = 400

# 高精度「未明确/待定」表述，避免把正常业务文本误判为歧义
UNRESOLVED_MARKERS = (
    "需确认",
    "待确认",
    "待定",
    "待明确",
    "未明确",
    "未说明",
    "未定义",
    "另行规定",
    "另行通知",
    "视情况",
    "视...而定",
    "以...为准",
)

# 数值 + 单位（元/%/天/次 等），用于阈值冲突检测
_NUM_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?|[零一二两三四五六七八九十百千万亿]+)\s*(元|%|％|天|小时|分钟|秒|次|条|个|人|级|分|笔|件|月|年|日|位)"
)

_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# 舍入/取整方式（同一文档出现多种 → 冲突）
ROUND_MODES = ("四舍五入", "向上取整", "进一法", "向下取整", "去尾", "截断", "舍入")


class DocumentAmbiguityFinding(BaseModel):
    kind: Literal["ambiguity", "inconsistency", "incomplete"] = "ambiguity"
    requirement_ids: list[int] = Field(default_factory=list)
    question: str
    reason: str = ""
    severity: Literal["high", "medium", "low"] = "medium"


class DocumentAmbiguityResult(BaseModel):
    findings: list[DocumentAmbiguityFinding] = Field(default_factory=list)


def _cn_to_float(token: str) -> float | None:
    if not token:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", token):
        return float(token)
    total = 0.0
    section = 0.0
    number = 0.0
    for ch in token:
        if ch in _CN_DIGITS:
            number = float(_CN_DIGITS[ch])
        elif ch == "十":
            section += (number or 1.0) * 10
            number = 0.0
        elif ch == "百":
            section += (number or 1.0) * 100
            number = 0.0
        elif ch == "千":
            section += (number or 1.0) * 1000
            number = 0.0
        elif ch == "万":
            total += (section + number) * 10000
            section = 0.0
            number = 0.0
        elif ch == "亿":
            total += (section + number) * 100000000
            section = 0.0
            number = 0.0
        else:
            return None
    return float(total + section + number)


def _threshold_mentions(req_id: int, text: str) -> list[tuple[float, str, str]]:
    mentions: list[tuple[float, str, str]] = []
    for match in _NUM_RE.finditer(text or ""):
        value = _cn_to_float(match.group(1))
        if value is None:
            continue
        unit = match.group(2)
        start = max(0, match.start() - 6)
        ctx = re.sub(r"[^\u4e00-\u9fa5A-Za-z0-9]", "", text[start : match.start()])[-4:]
        mentions.append((value, unit, ctx))
    return mentions


def detect_numeric_conflicts(requirements: list[Requirement]) -> list[dict]:
    """同一单位 + 相近口径出现多个不同数值阈值 → inconsistency。"""
    by_unit: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    ids_by_group: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    for req in requirements:
        text = f"{req.title}\n{req.description or ''}"
        for value, unit, ctx in _threshold_mentions(req.id, text):
            key = ctx or "*"
            by_unit[unit][key].add(value)
            ids_by_group[unit][key].add(req.id)
    findings: list[dict] = []
    for unit, ctx_map in by_unit.items():
        for ctx, values in ctx_map.items():
            if len(values) >= 2:
                findings.append(
                    {
                        "kind": "inconsistency",
                        "requirement_ids": sorted(ids_by_group[unit][ctx]),
                        "question": f"同一字段/口径出现多个不同的「{unit}」阈值，请确认以哪个为准",
                        "reason": f"检测到 {len(values)} 个不同数值阈值（{sorted(values)}）共用单位「{unit}」",
                        "severity": "high",
                    }
                )
    return findings


def detect_rounding_conflicts(requirements: list[Requirement]) -> list[dict]:
    """同一文档出现多种舍入/取整方式 → ambiguity。"""
    modes: dict[str, set] = defaultdict(set)
    reqs_with_rounding: set = set()
    for req in requirements:
        text = f"{req.title}\n{req.description or ''}"
        if not any(keyword in text for keyword in ("舍入", "取整", "小数", "四舍五入")):
            continue
        reqs_with_rounding.add(req.id)
        for mode in ROUND_MODES:
            if mode in text:
                modes[mode].add(req.id)
    if len(modes) >= 2:
        return [
            {
                "kind": "ambiguity",
                "requirement_ids": sorted(reqs_with_rounding),
                "question": "金额/数值舍入或取整口径不一致，请统一舍入规则",
                "reason": f"检测到多种舍入/取整方式：{'、'.join(sorted(modes))}",
                "severity": "high",
            }
        ]
    return []


def detect_unresolved_markers(requirements: list[Requirement]) -> list[dict]:
    """需求文本含未明确/待确认表述 → incomplete（区别于「分块级上下文不足」的假缺失）。"""
    findings: list[dict] = []
    for req in requirements:
        text = f"{req.title}\n{req.description or ''}"
        hits = [marker for marker in UNRESOLVED_MARKERS if marker in text]
        if hits:
            findings.append(
                {
                    "kind": "incomplete",
                    "requirement_ids": [req.id],
                    "question": f"需求存在未明确/待确认表述：{'、'.join(hits)}",
                    "reason": "需求文本存在待定/未明确语义，无法直接生成确定测试点，请补充口径",
                    "severity": "medium",
                }
            )
    return findings


def detect_deterministic_conflicts(requirements: list[Requirement], rules_by_requirement: dict) -> list[dict]:
    findings: list[dict] = []
    findings.extend(detect_numeric_conflicts(requirements))
    findings.extend(detect_rounding_conflicts(requirements))
    findings.extend(detect_unresolved_markers(requirements))
    # 去重：同 kind + 同 question 只保留一条
    deduped: list[dict] = []
    seen: set = set()
    for finding in findings:
        key = (finding["kind"], finding["question"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(finding)
    return deduped


def _load_rules(db: Session, requirements: list[Requirement]) -> dict[int, list[BusinessRule]]:
    rules_by_requirement: dict[int, list[BusinessRule]] = defaultdict(list)
    req_ids = [req.id for req in requirements]
    if not req_ids:
        return rules_by_requirement
    rows = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id.in_(req_ids), BusinessRule.stale.is_(False))
        .all()
    )
    for rule in rows:
        rules_by_requirement[rule.requirement_id].append(rule)
    return rules_by_requirement


def _match_by_keyword(finding: dict, title_by_id: dict[int, str]) -> list[int]:
    question = finding.get("question") or ""
    reason = finding.get("reason") or ""
    tokens = set()
    for token in re.split(r"[，。；：、？！\s()（）【】\[\]\"'“”]", f"{question} {reason}"):
        token = token.strip()
        if len(token) >= 2:
            tokens.add(token)
    return [rid for rid, title in title_by_id.items() if title and any(token in title for token in tokens)]


def _persist_findings(
    db: Session,
    requirements: list[Requirement],
    findings: list[dict],
) -> int:
    valid_ids = {req.id for req in requirements}
    title_by_id = {req.id: req.title for req in requirements}
    inserted = 0
    for finding in findings:
        kind = finding.get("kind") if finding.get("kind") in FINDING_KINDS else "incomplete"
        question = (finding.get("question") or "").strip()
        if not question:
            continue
        reason = finding.get("reason") or ""
        target_ids = [rid for rid in (finding.get("requirement_ids") or []) if rid in valid_ids]
        if not target_ids:
            target_ids = _match_by_keyword(finding, title_by_id)
        if not target_ids:
            continue
        for rid in target_ids:
            exists = (
                db.query(Clarification)
                .filter(
                    Clarification.requirement_id == rid,
                    Clarification.kind == kind,
                    Clarification.question == question,
                )
                .first()
            )
            if exists is not None:
                continue
            db.add(Clarification(requirement_id=rid, kind=kind, question=question, reason=reason))
            inserted += 1
    return inserted


def detect_document_ambiguities(db: Session, document: Document, requirements: list[Requirement]) -> dict:
    """确定性冲突检测（不依赖 LLM），在需求分析结束时自动执行。不 commit，由调用方统一提交。"""
    rules_by_requirement = _load_rules(db, requirements)
    det = detect_deterministic_conflicts(requirements, rules_by_requirement)
    inserted = _persist_findings(db, requirements, det)
    return {"deterministic": len(det), "inserted": inserted}


def _review_chunk(document: Document, chunk_lines: list[str]) -> tuple[list[dict], str]:
    """单块 LLM 评审：返回（findings, 错误信息）。块内失败隔离，不拖垮其余块。"""
    summary = "\n".join(chunk_lines)
    system, user = document_ambiguity_review_prompt(summary)
    content_fp = sha256(user)[:12]
    try:
        result, _ = call_structured(
            system,
            user,
            DocumentAmbiguityResult,
            spec_hash=document.content_hash or str(document.id),
            operation_id=f"document_ambiguity:{content_fp}:{document.id}",
            task_type="document_ambiguity_review",
        )
    except (LLMUnavailableError, LLMGenerationError) as exc:
        return [], str(exc)[:200]
    return [item.model_dump() for item in result.findings], ""


def _llm_review(
    db: Session,
    document: Document,
    requirements: list[Requirement],
    rules_by_requirement: dict[int, list[BusinessRule]],
    *,
    progress_cb=None,
    concurrency: int | None = None,
) -> tuple[list[dict], dict]:
    """文档级 LLM 评审（分块 + 块内并发）：
    需求清单按块（60 条/块）拆分后并发评审（默认 settings.ambiguity_llm_concurrency=4），
    块内失败不影响其余块，进度经 progress_cb(done, total, failed) 上报；
    超过上限的需求显式计入「未评审」，由调用方汇报部分完成状态（不再静默截断）。"""
    llm_status: dict = {
        "called": False,
        "status": "skipped",
        "error": "",
        "chunks": 0,
        "failed_chunks": 0,
        "reviewed_requirements": 0,
        "concurrency": 0,
    }
    if not requirements:
        return [], llm_status

    reviewed = requirements[:AMBIGUITY_LLM_MAX_REQUIREMENTS]
    lines: list[str] = []
    for req in reviewed:
        rules = rules_by_requirement.get(req.id, [])
        rule_text = "；".join(f"{rule.name}:{rule.description or ''}" for rule in rules[:8]) or "无"
        description = (req.description or "").replace("\n", " ")[:120]
        lines.append(f"#{req.id} {req.title}｜{description}｜规则:{rule_text}")

    chunks = [lines[offset : offset + AMBIGUITY_LLM_CHUNK_SIZE] for offset in range(0, len(lines), AMBIGUITY_LLM_CHUNK_SIZE)]
    workers = max(1, min(concurrency or settings.ambiguity_llm_concurrency, len(chunks)))
    llm_status["called"] = True
    llm_status["chunks"] = len(chunks)
    llm_status["reviewed_requirements"] = len(reviewed)
    llm_status["concurrency"] = workers

    chunk_findings: list[list[dict]] = [[] for _ in chunks]
    chunk_errors = [""] * len(chunks)
    done = 0
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ambiguity-review") as pool:
        futures = {pool.submit(_review_chunk, document, chunk): index for index, chunk in enumerate(chunks)}
        for future in as_completed(futures):
            index = futures[future]
            chunk_findings[index], chunk_errors[index] = future.result()
            done += 1
            if progress_cb is not None:
                failed_so_far = sum(1 for error in chunk_errors if error)
                try:
                    progress_cb(done, len(chunks), failed_so_far)
                except Exception:  # noqa: BLE001 - 进度上报失败不影响评审本体
                    logger.warning("歧义评审进度上报失败", exc_info=True)

    findings = [item for chunk in chunk_findings for item in chunk]
    failed_chunks = sum(1 for error in chunk_errors if error)
    llm_status["failed_chunks"] = failed_chunks
    if failed_chunks:
        llm_status["error"] = next(error for error in chunk_errors if error)
    if failed_chunks == 0:
        llm_status["status"] = "ok"
    elif failed_chunks == len(chunks):
        llm_status["status"] = "unavailable"
    else:
        llm_status["status"] = "partial"
    # 块间去重：同 kind + 同 question 只保留一条
    deduped: list[dict] = []
    seen: set = set()
    for finding in findings:
        key = (finding.get("kind"), finding.get("question"))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(finding)
    return deduped, llm_status


def review_document_ambiguities(db: Session, document: Document, *, progress_cb=None) -> dict:
    """显式文档歧义评审：确定性规则 + 文档级分块并发 LLM，产出并持久化 Clarification。"""
    requirements = (
        db.query(Requirement)
        .filter(Requirement.document_id == document.id, Requirement.deleted_at.is_(None))
        .all()
    )
    rules_by_requirement = _load_rules(db, requirements)
    det = detect_deterministic_conflicts(requirements, rules_by_requirement)
    llm_findings, llm_status = _llm_review(
        db,
        document,
        requirements,
        rules_by_requirement,
        progress_cb=progress_cb,
    )
    findings = det + llm_findings
    inserted = _persist_findings(db, requirements, findings)
    db.commit()
    reviewed_count = llm_status.get("reviewed_requirements") or 0
    total_count = len(requirements)
    partial = reviewed_count < total_count or llm_status.get("status") == "partial"
    result = {
        "ok": True,
        "findings": findings,
        "inserted": inserted,
        "deterministic": len(det),
        "llm": llm_status,
        "total": len(findings),
        # docs/plans/17 阶段四：已评审数量与部分完成状态（确定性规则始终全量）
        "total_requirements": total_count,
        "reviewed_count": reviewed_count,
        "partial": partial,
        "degraded": llm_status.get("status") != "ok",
        "degraded_message": "",
    }
    if result["degraded"]:
        if llm_status.get("status") == "partial":
            result["degraded_message"] = (
                f"模型部分调用失败（{llm_status.get('failed_chunks')}/{llm_status.get('chunks')} 块），"
                f"本次为部分完成评审；确定性规则已覆盖全量。"
            )
        else:
            result["degraded_message"] = (
                "模型不可用，本次未完成文档级 AI 歧义评审；"
                + ("已用确定性规则做冲突检测" if det else "确定性规则也未发现可自动提示的冲突，请配置模型后重试或人工复核")
            )
    return result


def run_ambiguity_review_job(job_id: int, document_id: int) -> None:
    """后台线程执行文档歧义评审：分块并发 + 进度/ETA 写 AiJob，前端轮询。

    759 条需求 = 7 块，串行实测每块 39~74s（合计约 6 分钟），同步 HTTP 必然超过前端 120s 超时，
    因此端点默认异步（wait=false），由本函数在后台跑完后再落 Clarification。
    """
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
        job.result = {"stage": "reviewing", "chunk_done": 0, "chunk_total": 0}
        db.commit()

        def progress(done: int, total: int, failed: int) -> None:
            # v1.2 T1-4/T1-5：协作式取消（块完成边界）+ 心跳；块内 LLM 调用不中断，等其返回
            if job_governance.is_cancelled(db, job_id):
                raise job_governance.JobCancelled(f"job {job_id} cancelled")
            elapsed_ms = int((time.monotonic() - started) * 1000)
            job.heartbeat_at = datetime.utcnow()
            job.progress = max(0, min(99, int(done * 99 / max(1, total))))
            job.result = {
                "stage": "reviewing",
                "chunk_done": done,
                "chunk_total": total,
                "failed_chunks": failed,
                "elapsed_ms": elapsed_ms,
                "eta_ms": estimate_eta(elapsed_ms, done, total, "reviewing"),
            }
            db.commit()

        result = review_document_ambiguities(db, document, progress_cb=progress)
        llm = result.get("llm") or {}
        summary = {key: value for key, value in result.items() if key != "findings"}
        chunks = llm.get("chunks", 0)
        summary.update(
            stage="done",
            chunk_done=chunks,
            chunk_total=chunks,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            eta_ms=0,
        )
        job.result = summary
        job.progress = 100
        job.status = "succeeded"
        job.finished_at = datetime.utcnow()
        db.commit()
    except job_governance.JobCancelled:
        db.rollback()
        job_governance.mark_cancelled(db, job_id)
    except Exception as exc:  # noqa: BLE001 - 后台任务异常必须落到 job，供前端展示与重试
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
