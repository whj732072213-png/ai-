"""只审计本次实际新增、更新或预演可写的条目。不把模型自报的规则名当成验证结果。"""
import json
import re
from collections import defaultdict

from app.requirement.permissions import permissions
from app.requirement.semantic_review import semantic_rule_eligible

VAGUE_EXPECTED = "预期只说明符合预期，请写明可核对的状态、金额或提示"


def _steps_for_comparison(steps):
    # Only strip a complete 1..n sequence with an unambiguous list separator.
    clean = [step.strip() for step in steps]
    numbered = [re.fullmatch(r"([1-9]\d*)(?:[.．]\s+|[、)]\s*)(\S.*)", s, re.S) for s in clean]
    if all(m and m[1] == str(i) for i, m in enumerate(numbered, 1)):
        return [m[2] for m in numbered]
    return clean


def _input_key(row):
    # 标题和场景标签不产生新检查。保留数据类型、大小写、步骤顺序和业务边界。
    return json.dumps(
        [
            row["project_id"],
            row["requirement_id"] or ("point", row["test_point_id"]),
            [s.strip() for s in row["preconditions"]],
            _steps_for_comparison(row["steps"]),
            row["test_data"],
        ],
        sort_keys=True,
        ensure_ascii=False,
    )


def _flag(row, reason, message):
    row["status"] = "needs_review"
    row["review_reason"] = row["review_reason"] or reason
    if message not in row["quality_issues"]:
        row["quality_issues"].append(message)


def audit_batch(scopes: dict[int, dict[int, str]], rows: list[dict]) -> dict:
    """逐点提示关联缺口，整批按规则 ID 去重。草稿只表示无需本轮质量复核。"""
    by_point = defaultdict(list)
    groups = defaultdict(list)
    decisions = defaultdict(lambda: {True: [], False: []})
    for row in rows:
        by_point[row["test_point_id"]].append(row)
        inputs = _input_key(row)
        expected = row["expected_result"].strip().rstrip("。")
        groups[inputs, expected].append(row)
        for scope, allowed in set(permissions(expected)):
            decisions[inputs, scope][allowed].append(row)

    eligible, linked, gaps = set(), set(), []
    for pid, rules in scopes.items():
        eligible.update(rules)
        matches = {ref["rule_id"] for row in by_point[pid] for ref in row["rule_refs"]} & rules.keys()
        linked.update(matches)
        missing = sorted(rules.keys() - matches)
        if missing:
            names = sorted({rules[rid] for rid in missing})
            gaps.append({"point_id": pid, "rules": names, "rule_ids": missing})
            for row in by_point[pid]:
                if row["quality_issues"] == [VAGUE_EXPECTED]:
                    # 缺少关联时仍突出原有的规则缺口，同时保留预期不具体的提示。
                    row["review_reason"] = "coverage_insufficient"
                _flag(row, "coverage_insufficient", "规则未覆盖：" + "、".join(names))

    for sides in decisions.values():
        if sides[True] and sides[False]:
            for row in sides[True] + sides[False]:
                _flag(row, "quality_issues", "相同前置、步骤和数据出现相反权限预期，请核对两种结论")

    for group in groups.values():
        # 当同一检查同时有完整、待确认两种写法，完整的那条优先作对照。
        group.sort(key=lambda row: row["status"] != "draft")
        for repeat in group[1:]:
            first = group[0]
            _flag(
                repeat,
                "quality_issues",
                f"与测试点 #{first['test_point_id']} 的「{first['name']}」前置、步骤、数据和预期相同，请核对重复场景",
            )

    drafts = {ref["rule_id"] for row in rows if row["status"] == "draft" for ref in row["rule_refs"]}
    semantic_rows=[row for row in rows if "semantic_review" in (row.get("meta") or {})]
    semantic_ids={ref["rule_id"] for row in semantic_rows for ref in row["rule_refs"]}
    semantic_verified={ref["rule_id"] for row in semantic_rows if row["status"]=="draft" for ref in row["rule_refs"]
                       if semantic_rule_eligible(row,ref["rule_id"])}
    return {
        "rules_total": len(eligible),
        "rules_covered": len(linked),
        "uncovered_rules": gaps,
        "coverage_audit": {
            "draft_rules": len(drafts & linked),
            **({"semantic_verified_rules":len(semantic_verified & linked),"semantic_unverified_rules":len((semantic_ids-semantic_verified)&linked)} if semantic_rows else {}),
            "distinct_checks": len(groups),
            "duplicate_cases": len(rows) - len(groups),
            "review_cases": sum(row["status"] == "needs_review" for row in rows),
        },
    }
