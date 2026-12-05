"""v1.2 T2-2：候选关系多路召回（规则/术语/Embedding 语义）+ 排序 + 持久化。

- 召回只代表「值得比较」，不直接定性问题（docs/plans/20 §5.3）；
- A<B 规范排序 + 唯一约束防双向重复；
- Embedding 不可用/组过大 → 记录状态并降级（不静默丢弃，不阻断规则/术语召回）。
"""
from __future__ import annotations

import math

from app.consistency import embed as embed_support
from app.core.cache import sha256
from app.core.config import settings
from app.models import Fact, IssueCandidate, Requirement


def _pair(a: int, b: int) -> tuple[int, int]:
    return (a, b) if a < b else (b, a)


def _candidate_fingerprint(document_id: int, a: int, b: int, candidate_type: str) -> str:
    return sha256(f"candidate|{document_id}|{a}|{b}|{candidate_type}")[:64]


def _cosine(x: list, y: list) -> float:
    if not x or not y or len(x) != len(y):
        return 0.0
    dot = sum(i * j for i, j in zip(x, y))
    norm_x = math.sqrt(sum(i * i for i in x))
    norm_y = math.sqrt(sum(i * i for i in y))
    if not norm_x or not norm_y:
        return 0.0
    return dot / (norm_x * norm_y)


def _persist_candidate(db, document_id: int, a: int, b: int, candidate_type: str, score: float) -> bool:
    a, b = _pair(a, b)
    existing = (
        db.query(IssueCandidate)
        .filter(
            IssueCandidate.document_id == document_id,
            IssueCandidate.requirement_a_id == a,
            IssueCandidate.requirement_b_id == b,
            IssueCandidate.candidate_type == candidate_type,
        )
        .first()
    )
    if existing is not None:
        return False
    db.add(
        IssueCandidate(
            document_id=document_id,
            requirement_a_id=a,
            requirement_b_id=b,
            candidate_type=candidate_type,
            candidate_fingerprint=_candidate_fingerprint(document_id, a, b, candidate_type),
            status="pending",
            score=score,
        )
    )
    db.flush()
    return True


def _rule_recall(db, document_id: int, facts_by_req: dict[int, list[Fact]]) -> set[tuple[int, int]]:
    """规则召回：同字段+同单位不同阈值、舍入口径不一致 → 候选对。"""
    pairs: set[tuple[int, int]] = set()
    # 阈值：按 (field_name, unit) 分组，组内不同数值的需求两两成对
    groups: dict[tuple[str, str], dict[float, list[int]]] = {}
    for requirement_id, facts in facts_by_req.items():
        for fact in facts:
            if fact.rule_type != "threshold" or not fact.field_name or not fact.unit:
                continue
            try:
                value = float(fact.value or "")
            except (TypeError, ValueError):
                continue
            key = (fact.field_name, fact.unit)
            groups.setdefault(key, {}).setdefault(value, []).append(requirement_id)
    for values_by_req in groups.values():
        if len(values_by_req) < 2:
            continue
        ids = sorted({rid for rids in values_by_req.values() for rid in rids})
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.add(_pair(ids[i], ids[j]))
    # 舍入：不同口径的需求两两成对
    rounding: dict[str, set[int]] = {}
    for requirement_id, facts in facts_by_req.items():
        for fact in facts:
            if fact.rule_type == "rounding" and fact.value:
                rounding.setdefault(fact.value, set()).add(requirement_id)
    if len(rounding) >= 2:
        ids = sorted({rid for rids in rounding.values() for rid in rids})
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pairs.add(_pair(ids[i], ids[j]))
    for a, b in pairs:
        _persist_candidate(db, document_id, a, b, "fact_conflict", 1.0)
    return pairs


def _term_recall(db, document_id: int, facts_by_req: dict[int, list[Fact]], seen: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """术语召回：同字段（无单位）不同取值 → 候选对（覆盖单位缺失/表达差异）。"""
    pairs: set[tuple[int, int]] = set()
    groups: dict[str, set[int]] = {}
    for requirement_id, facts in facts_by_req.items():
        for fact in facts:
            if fact.field_name:
                groups.setdefault(fact.field_name, set()).add(requirement_id)
    for ids in groups.values():
        ordered = sorted(ids)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                pair = _pair(ordered[i], ordered[j])
                if pair in seen:
                    continue
                pairs.add(pair)
                _persist_candidate(db, document_id, pair[0], pair[1], "term_conflict", 0.8)
    return pairs


def _semantic_recall(db, document_id: int, requirements: list[Requirement], emb_status: dict, seen: set[tuple[int, int]]) -> dict:
    """Embedding 语义召回（纯 Python 有界比较）：模块内成对 + top_k 截断。

    - 无向量（模型未配置/失败）→ skipped，规则/术语路径继续；
    - 模块内对数超过上限 → 该模块跳过并记录（不静默丢候选规则）。
    """
    result = {"status": "skipped", "pairs": 0, "skipped_groups": []}
    if emb_status.get("status") != "ok" or not emb_status.get("model"):
        return result
    model = emb_status["model"]
    vectors = embed_support.vectors_for(db, [r.id for r in requirements], model=model)
    if not vectors:
        return result
    by_module: dict[str, list[Requirement]] = {}
    for requirement in requirements:
        by_module.setdefault(requirement.module_name or "", []).append(requirement)
    max_pairs = getattr(settings, "candidate_semantic_max_pairs", 20000)
    total_pairs = 0
    result["status"] = "ok"
    for module_name, members in by_module.items():
        n = len(members)
        group_pairs = n * (n - 1) // 2
        if group_pairs > max_pairs:
            result["skipped_groups"].append({"module": module_name or "(无模块)", "size": n})
            continue
        sims: list[tuple[float, int, int]] = []
        for i in range(n):
            for j in range(i + 1, n):
                a, b = members[i].id, members[j].id
                va, vb = vectors.get(a), vectors.get(b)
                if not va or not vb:
                    continue
                sim = _cosine(va, vb)
                if sim >= settings.candidate_similarity_threshold:
                    pa, pb = _pair(a, b)
                    sims.append((sim, pa, pb))
        sims.sort(reverse=True)
        kept: dict[int, int] = {}
        for sim, a, b in sims:
            if kept.get(a, 0) >= settings.candidate_top_k or kept.get(b, 0) >= settings.candidate_top_k:
                continue
            pair = (a, b)
            if pair in seen:
                continue
            _persist_candidate(db, document_id, a, b, "semantic", round(sim, 4))
            seen.add(pair)
            kept[a] = kept.get(a, 0) + 1
            kept[b] = kept.get(b, 0) + 1
            total_pairs += 1
            result["pairs"] += 1
    return result


def recall_candidates(db, document_id: int, requirements: list[Requirement], emb_status: dict) -> dict:
    """三路召回并集 + 持久化。返回召回统计（含每条需求是否已进入候选发现的口径数据）。"""
    requirement_ids = [r.id for r in requirements]
    # 重跑语义：候选关系按本次事实/向量重新生成（replace），精审结论不残留旧候选
    db.query(IssueCandidate).filter(IssueCandidate.document_id == document_id).delete(synchronize_session="fetch")
    db.flush()
    facts_by_req: dict[int, list[Fact]] = {rid: [] for rid in requirement_ids}
    for fact in (
        db.query(Fact)
        .filter(Fact.document_id == document_id, Fact.requirement_id.in_(requirement_ids))
        .all()
    ):
        facts_by_req.setdefault(fact.requirement_id, []).append(fact)

    rule_pairs = _rule_recall(db, document_id, facts_by_req)
    seen = set(rule_pairs)
    term_pairs = _term_recall(db, document_id, facts_by_req, seen)
    seen |= term_pairs
    semantic = _semantic_recall(db, document_id, requirements, emb_status, seen)

    in_candidates = {a for pair in seen for a in pair}
    stats = {
        "total_requirements": len(requirements),
        "with_facts": sum(1 for rid in requirement_ids if facts_by_req.get(rid)),
        "rule_pairs": len(rule_pairs),
        "term_pairs": len(term_pairs),
        "semantic_pairs": semantic["pairs"],
        "total_candidates": len(seen),
        "requirements_in_candidates": len(in_candidates),
        "requirements_no_candidate": len(requirements) - len(in_candidates),
        "semantic_recall": semantic,
        "candidate_types": {"fact_conflict": len(rule_pairs), "term_conflict": len(term_pairs), "semantic": semantic["pairs"]},
    }
    return stats
