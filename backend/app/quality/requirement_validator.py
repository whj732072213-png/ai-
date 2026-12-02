"""P0-01 需求分析结果质量校验（确定性规则，全部需求级可追溯）。"""
from app.quality import duplicate_checker
from app.quality.base import (
    LEVEL_ERROR,
    LEVEL_INFO,
    LEVEL_WARNING,
    compute_score,
    make_issue,
    normalize_for_dup,
)

# 评分权重（方案 §11.1）：必要字段完整性 30 / ID 唯一性 20 / 来源追溯 20 / 业务规则字段 15 / 歧义标记 15
REQUIREMENT_WEIGHTS = {
    "fields": 30,
    "id_unique": 20,
    "source": 20,
    "rules": 15,
    "ambiguity": 15,
}

# 常见测试设计维度（提示级用，仅统计缺口，不判定缺陷）
COMMON_DIMENSIONS = ("positive", "negative", "boundary", "state", "permission", "idempotent")


def validate_requirements(
    requirements: list,
    *,
    evidence_requirement_ids: set,
    rule_ids_by_requirement: dict,
    covered_rule_ids_by_requirement: dict,
    point_count_by_requirement: dict,
    category_by_requirement: dict,
    req_title_by_id: dict,
) -> tuple[list[dict], dict]:
    """校验需求列表（ORM Requirement 对象），返回 (issues, section_stats)。"""
    issues: list[dict] = []
    passed_dimensions: set[str] = set()
    total = len(requirements)

    # 字段完整性 / 来源 / 歧义（逐条）
    fields_ok = True
    source_ok = True
    ambiguity_ok = True
    for requirement in requirements:
        rid = requirement.id
        title = requirement.title
        if not (title or "").strip():
            issues.append(
                make_issue(
                    object_type="requirement", object_id=rid, code="REQ_TITLE_EMPTY",
                    level=LEVEL_ERROR, message="需求标题为空", field="title",
                    requirement_id=rid, requirement_title=title,
                )
            )
            fields_ok = False
        if not (requirement.description or "").strip():
            issues.append(
                make_issue(
                    object_type="requirement", object_id=rid, code="REQ_DESCRIPTION_EMPTY",
                    level=LEVEL_ERROR, message="需求描述为空", field="description",
                    requirement_id=rid, requirement_title=title,
                )
            )
            fields_ok = False
        if not (requirement.module_name or "").strip():
            issues.append(
                make_issue(
                    object_type="requirement", object_id=rid, code="REQ_MODULE_MISSING",
                    level=LEVEL_WARNING, message="需求缺少所属模块", field="module_name",
                    requirement_id=rid, requirement_title=title,
                )
            )
        if rid not in evidence_requirement_ids:
            issues.append(
                make_issue(
                    object_type="requirement", object_id=rid, code="REQ_SOURCE_MISSING",
                    level=LEVEL_WARNING, message="未关联原始需求来源（证据）", field="evidence",
                    requirement_id=rid, requirement_title=title,
                )
            )
            source_ok = False
        if requirement.reasoning_type == "unknown":
            issues.append(
                make_issue(
                    object_type="requirement", object_id=rid, code="REQ_UNCONFIRMED",
                    level=LEVEL_WARNING, message="需求依据不明确（unknown），应有待确认标记", field="reasoning_type",
                    requirement_id=rid, requirement_title=title,
                )
            )
            ambiguity_ok = False

    # 业务规则缺失
    rules_ok = True
    for requirement in requirements:
        if len(rule_ids_by_requirement.get(requirement.id) or []) == 0:
            issues.append(
                make_issue(
                    object_type="requirement", object_id=requirement.id, code="REQ_NO_RULES",
                    level=LEVEL_WARNING, message="需求未拆出任何业务规则（字段/约束类需求请确认是否遗漏）",
                    field="business_rules",
                    requirement_id=requirement.id, requirement_title=requirement.title,
                )
            )
            rules_ok = False

    # 规则→测试点覆盖（AI 遗漏的确定性信号；无任何测试点的需求由 REQ_NO_TESTPOINT 覆盖，避免重复报）
    for requirement in requirements:
        if point_count_by_requirement.get(requirement.id, 0) == 0:
            continue
        rule_ids = rule_ids_by_requirement.get(requirement.id) or []
        covered = covered_rule_ids_by_requirement.get(requirement.id) or set()
        uncovered = [rule_id for rule_id in rule_ids if rule_id not in covered]
        if uncovered:
            issues.append(
                make_issue(
                    object_type="requirement", object_id=requirement.id, code="REQ_RULE_NOT_COVERED",
                    level=LEVEL_WARNING,
                    message=f"需求有 {len(uncovered)} 条业务规则未生成对应测试点",
                    field="rule_refs",
                    requirement_id=requirement.id, requirement_title=requirement.title,
                )
            )

    # 孤立需求（无测试点）
    for requirement in requirements:
        if point_count_by_requirement.get(requirement.id, 0) == 0:
            issues.append(
                make_issue(
                    object_type="requirement", object_id=requirement.id, code="REQ_NO_TESTPOINT",
                    level=LEVEL_WARNING, message="需求没有任何关联测试点（疑似遗漏）",
                    requirement_id=requirement.id, requirement_title=requirement.title,
                )
            )

    # 维度缺口（提示级，不阻断）
    for requirement in requirements:
        categories = category_by_requirement.get(requirement.id) or set()
        missing = [dim for dim in COMMON_DIMENSIONS if dim not in categories]
        if missing and categories:
            issues.append(
                make_issue(
                    object_type="requirement", object_id=requirement.id, code="REQ_DIMENSION_MISSING",
                    level=LEVEL_INFO,
                    message=f"测试维度提示：缺少 {', '.join(missing)} 类测试点（仅供参考，不判定缺陷）",
                    field="category",
                    requirement_id=requirement.id, requirement_title=requirement.title,
                )
            )

    # 重复需求（同项目内：规范化标题 + 同模块，跨模块同名标题不判重复）
    duplicate_keys = duplicate_checker.find_duplicates(
        requirements,
        key_fn=lambda req: f"{normalize_for_dup(req.module_name)}|{normalize_for_dup(req.title)}",
    )
    id_unique = True
    for group in duplicate_keys:
        primary = requirements[group["primary_index"]]
        current = requirements[group["index"]]
        issues.append(
            make_issue(
                object_type="requirement", object_id=current.id, code="DUP_REQUIREMENT",
                level=LEVEL_WARNING,
                message=f"疑似重复需求：与同模块需求 #{primary.id} 标题一致",
                field="title", related_id=primary.id,
                requirement_id=current.id, requirement_title=current.title,
            )
        )
        id_unique = False

    if fields_ok:
        passed_dimensions.add("fields")
    if id_unique:
        passed_dimensions.add("id_unique")
    if source_ok:
        passed_dimensions.add("source")
    if rules_ok:
        passed_dimensions.add("rules")
    if ambiguity_ok:
        passed_dimensions.add("ambiguity")

    score = compute_score(REQUIREMENT_WEIGHTS, passed_dimensions)
    problem_ids = {item["object_id"] for item in issues}
    stats = {
        "total": total,
        "passed": max(0, total - len(problem_ids)),
        "warning": len({item["object_id"] for item in issues if item["level"] == LEVEL_WARNING}),
        "failed": len({item["object_id"] for item in issues if item["level"] == LEVEL_ERROR}),
        "score": score,
    }
    return issues, stats
