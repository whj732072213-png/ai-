"""v1.2 T2-3：候选关系 LLM 精审（批量、Schema/引用校验、候选数+Token 预算）。

- result ∈ issue/not_issue/uncertain（not_issue 为合法结果；低置信/证据不足必须 uncertain，不得自动升级）；
- requirement_ids/evidence_ids 必须来自输入，否则丢弃该条并计数（不编造原文、不静默接受）；
- 候选数预算（consistency_max_candidates，按 score 排序取前 N）与 Token 预算
  （consistency_token_budget，按 llm_call_log 实扣统计）任一耗尽 → 剩余候选标 pending（待处理），不静默丢弃。
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core import llm_client
from app.core.cache import sha256
from app.core.config import settings
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import consistency_judge_prompt
from app.models import BusinessRule, Evidence, Fact, IssueCandidate, LlmCallLog, Requirement

JUDGE_RESULTS = ("issue", "not_issue", "uncertain")
JUDGE_KINDS = ("ambiguity", "inconsistency", "incomplete")


class JudgeJudgment(BaseModel):
    key: str
    result: Literal["issue", "not_issue", "uncertain"]
    kind: Literal["ambiguity", "inconsistency", "incomplete"] = "inconsistency"
    requirement_ids: list[int] = Field(default_factory=list)
    evidence_ids: list[int] = Field(default_factory=list)
    severity: Literal["high", "medium", "low"] = "medium"
    confidence: float = Field(ge=0.0, le=1.0, default=0.5)
    short_reason: str = ""
    suggested_question: str = ""


class JudgeBatchResult(BaseModel):
    judgments: list[JudgeJudgment] = Field(default_factory=list)


def _usage_so_far(db: Session, document_id: int) -> int:
    rows = (
        db.query(LlmCallLog)
        .filter(LlmCallLog.operation_id.like(f"consistency_judge:{document_id}:%"))
        .all()
    )
    return sum((row.tokens_in or 0) + (row.tokens_out or 0) for row in rows)


def _candidate_context(db: Session, candidate: IssueCandidate, rules_by_req: dict) -> tuple[dict, dict]:
    """构造单个候选的输入上下文：完整描述 + 相关规则 + 原文证据（引用校验的合法 id 集合）。"""

    def build(requirement_id: int, keywords: set[str]) -> dict:
        requirement = db.get(Requirement, requirement_id)
        rules = rules_by_req.get(requirement_id, [])
        picked = []
        for rule in rules:
            text = f"{rule.name} {rule.description or ''}"
            if any(keyword and keyword in text for keyword in keywords):
                picked.append(rule)
                if len(picked) >= 4:
                    break
        if not picked:
            picked = rules[:4]
        evidences = (
            db.query(Evidence)
            .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement_id)
            .limit(2)
            .all()
        )
        return {
            "requirement": requirement,
            "rules": picked,
            "evidences": evidences,
        }

    keywords = set()
    # 关键词 = 两个需求共享的 fact 字段（若有），用于规则相关性过滤
    facts = (
        db.query(Fact)
        .filter(
            Fact.document_id == candidate.document_id,
            Fact.requirement_id.in_([candidate.requirement_a_id, candidate.requirement_b_id]),
            Fact.field_name.isnot(None),
        )
        .all()
    )
    keywords = {fact.field_name for fact in facts if fact.field_name}
    return (
        build(candidate.requirement_a_id, keywords),
        build(candidate.requirement_b_id, keywords),
    )


def _render_block(ctx: dict, label: str) -> tuple[str, set[int]]:
    requirement = ctx["requirement"]
    lines = [f"#需求{label} #{requirement.id} {requirement.title or ''}"]
    lines.append(f"描述：{(requirement.description or '')[:600]}")
    rule_lines = [f"- {rule.name}：{(rule.description or '')[:150]}" for rule in ctx["rules"]]
    lines.append("业务规则：" + ("；".join(rule_lines) if rule_lines else "无"))
    evidence_ids: set[int] = set()
    evidence_lines = []
    for evidence in ctx["evidences"]:
        evidence_ids.add(evidence.id)
        evidence_lines.append(f"E{evidence.id}：{(evidence.quote or '')[:200]}")
    lines.append("原文证据：" + ("；".join(evidence_lines) if evidence_lines else "无"))
    return "\n".join(lines), evidence_ids


def judge_candidates(db: Session, document_id: int, *, progress_cb=None) -> dict:
    """对候选关系批量精审并落回 judge_result。返回精审统计。"""
    stats = {
        "status": "ok",
        "candidates_total": 0,
        "judged": 0,
        "issues": 0,
        "not_issues": 0,
        "uncertain": 0,
        "invalid": 0,
        "pending": 0,
        "failed_batches": 0,
        "tokens_used": 0,
        "budget_hit": False,
        "error": "",
    }
    candidates = (
        db.query(IssueCandidate)
        .filter(IssueCandidate.document_id == document_id)
        .order_by(IssueCandidate.score.desc(), IssueCandidate.id.asc())
        .all()
    )
    stats["candidates_total"] = len(candidates)
    if not candidates:
        return stats
    # 候选数预算：按 score 排序取前 N，其余保持 pending（待处理，不静默丢弃）
    budget_candidates = candidates[: settings.consistency_max_candidates]
    pending_rest = candidates[settings.consistency_max_candidates :]
    stats["pending"] = len(pending_rest)

    requirement_ids = {c.requirement_a_id for c in budget_candidates} | {c.requirement_b_id for c in budget_candidates}
    rules_by_req: dict[int, list[BusinessRule]] = {}
    for rule in (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id.in_(requirement_ids), BusinessRule.stale.is_(False))
        .all()
    ):
        rules_by_req.setdefault(rule.requirement_id, []).append(rule)

    model = (llm_client._resolve_config() or {}).get("model") or ""
    batch_size = max(1, settings.consistency_judge_batch)
    batches = [budget_candidates[i : i + batch_size] for i in range(0, len(budget_candidates), batch_size)]
    done = 0
    for batch in batches:
        blocks: dict[str, str] = {}
        allowed_evidence: dict[str, set[int]] = {}
        allowed_requirements: dict[str, set[int]] = {}
        for candidate in batch:
            ctx_a, ctx_b = _candidate_context(db, candidate, rules_by_req)
            block_a, evidence_a = _render_block(ctx_a, "A")
            block_b, evidence_b = _render_block(ctx_b, "B")
            key = f"{candidate.requirement_a_id}-{candidate.requirement_b_id}"
            blocks[key] = f"{block_a}\n---\n{block_b}"
            allowed_evidence[key] = evidence_a | evidence_b
            allowed_requirements[key] = {candidate.requirement_a_id, candidate.requirement_b_id}

        system, user = consistency_judge_prompt("\n\n".join(f"[{key}]\n{block}" for key, block in blocks.items()))
        batch_fp = sha256(user)[:12]
        try:
            result, _ = call_structured(
                system,
                user,
                JudgeBatchResult,
                spec_hash=str(document_id),
                operation_id=f"consistency_judge:{document_id}:{batch_fp}",
                task_type="consistency_judge",
            )
        except (LLMUnavailableError, LLMGenerationError) as exc:
            stats["failed_batches"] += 1
            stats["error"] = str(exc)[:200]
            for candidate in batch:
                candidate.status = "pending"
                candidate.model_version = model
                candidate.prompt_version = settings.prompt_version
            stats["pending"] += len(batch)
            db.flush()
            continue
        for judgment in result.judgments:
            candidate = next((c for c in batch if f"{c.requirement_a_id}-{c.requirement_b_id}" == judgment.key), None)
            if candidate is None:
                stats["invalid"] += 1
                continue
            # 引用校验：requirement_ids/evidence_ids 必须是输入中存在的
            if not set(judgment.requirement_ids).issubset(allowed_requirements[judgment.key]):
                stats["invalid"] += 1
                candidate.status = "invalid"
                db.flush()
                continue
            if not set(judgment.evidence_ids).issubset(allowed_evidence[judgment.key]):
                judgment.evidence_ids = [eid for eid in judgment.evidence_ids if eid in allowed_evidence[judgment.key]]
            candidate.judge_result = judgment.model_dump()
            candidate.status = "judged"
            candidate.model_version = model
            candidate.prompt_version = settings.prompt_version
            stats["judged"] += 1
            if judgment.result == "issue":
                stats["issues"] += 1
            elif judgment.result == "uncertain":
                stats["uncertain"] += 1
            else:
                stats["not_issues"] += 1
        db.flush()
        done += len(batch)
        if progress_cb is not None:
            progress_cb(done, len(budget_candidates))
        # Token 预算：按 llm_call_log 实际扣量统计（缓存命中 0 成本）
        stats["tokens_used"] = _usage_so_far(db, document_id)
        if stats["tokens_used"] >= settings.consistency_token_budget:
            stats["budget_hit"] = True
            remaining = budget_candidates[done:]
            for candidate in remaining:
                candidate.status = "pending"
            stats["pending"] += len(remaining)
            db.flush()
            break
    if stats["failed_batches"] == len(batches) and batches:
        stats["status"] = "unavailable"
    elif stats["failed_batches"]:
        stats["status"] = "partial"
    # 按真实状态统计待处理候选（预算溢出/失败批次/未给出结论的候选统一口径）
    stats["pending"] = (
        db.query(IssueCandidate)
        .filter(IssueCandidate.document_id == document_id, IssueCandidate.status == "pending")
        .count()
    )
    return stats
