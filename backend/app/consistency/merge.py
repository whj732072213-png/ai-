"""v1.2 T2-4：全局归并 + Clarification 兼容落库（阶段 2 口径）。

- 精审结果 issue → 落 Clarification；uncertain → 落「【待人工复核·低置信】」前缀行（不自动升级为确认问题）；
- 归组口径 = (kind, question)（阶段 2 只统计分组，Issue 实体在阶段 3 建）；
- 逐需求落行沿用 (requirement_id, kind, question) 幂等（与旧歧义评审链路共用去重，不重复产生）。
"""
from __future__ import annotations

from app.models import IssueCandidate, Requirement
from app.requirement import ambiguity


def merge_and_persist(db, document_id: int, requirements: list[Requirement]) -> dict:
    candidates = (
        db.query(IssueCandidate)
        .filter(
            IssueCandidate.document_id == document_id,
            IssueCandidate.status == "judged",
        )
        .all()
    )
    findings: list[dict] = []
    issues = 0
    uncertain = 0
    for candidate in candidates:
        judgment = candidate.judge_result or {}
        if judgment.get("result") not in ("issue", "uncertain"):
            continue
        kind = judgment.get("kind") or "inconsistency"
        confidence = judgment.get("confidence") or 0.0
        short_reason = (judgment.get("short_reason") or "").strip()
        suggested = (judgment.get("suggested_question") or "").strip()
        question = short_reason or suggested or (
            f"需求 #{candidate.requirement_a_id} 与 #{candidate.requirement_b_id} 存在冲突，请人工复核"
        )
        if judgment.get("result") == "uncertain":
            question = f"【待人工复核·低置信】{question}"
            uncertain += 1
        else:
            issues += 1
        evidence_ids = [f"E{eid}" for eid in (judgment.get("evidence_ids") or [])]
        reason = f"来源:一致性分析; 置信度 {confidence:.2f}; 证据: {'、'.join(evidence_ids) if evidence_ids else '无'}"
        findings.append(
            {
                "kind": kind,
                "requirement_ids": [candidate.requirement_a_id, candidate.requirement_b_id],
                "question": question,
                "reason": reason,
            }
        )
    inserted = ambiguity._persist_findings(db, requirements, findings)
    db.commit()
    return {
        "judged_candidates": len(candidates),
        "issues_found": issues,
        "uncertain_surfaced": uncertain,
        "clarifications_inserted": inserted,
        "groups": len({(item["kind"], item["question"]) for item in findings}),
    }
