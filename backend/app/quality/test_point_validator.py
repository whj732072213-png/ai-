"""P0-02 测试点质量校验（确定性规则，需求链测试点）。"""
from app.quality import duplicate_checker
from app.quality.base import (
    LEVEL_ERROR,
    LEVEL_WARNING,
    compute_score,
    make_issue,
    normalize_for_dup,
)

# 评分权重：必要字段 25 / ID 唯一性 20 / 需求关联 25 / 测试类型 10 / 重复 10 / 描述 10
TEST_POINT_WEIGHTS = {
    "fields": 25,
    "id_unique": 20,
    "requirement_link": 25,
    "category": 10,
    "duplicate": 10,
    "description": 10,
}

PRIORITY_LEVELS = {"P0", "P1", "P2", "P3"}


def validate_test_points(
    points: list,
    *,
    valid_requirement_ids: set,
    case_count_by_point: dict,
    req_title_by_id: dict,
    point_to_requirement: dict,
) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    passed_dimensions: set[str] = set()
    total = len(points)

    fields_ok = True
    link_ok = True
    category_ok = True
    description_ok = True
    for point in points:
        pid = point.id
        requirement_id = point_to_requirement.get(pid) or point.requirement_id
        req_title = req_title_by_id.get(requirement_id, "")
        if not (point.title or "").strip():
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_TITLE_EMPTY",
                           level=LEVEL_ERROR, message="测试点名称为空", field="title",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )
            fields_ok = False
        if not (point.description or "").strip():
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_DESCRIPTION_EMPTY",
                           level=LEVEL_ERROR, message="测试点描述为空", field="description",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )
            description_ok = False
        if requirement_id is None or requirement_id not in valid_requirement_ids:
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_REQUIREMENT_NOT_FOUND",
                           level=LEVEL_ERROR, message="测试点关联的需求不存在", field="requirement_id",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )
            link_ok = False
        if not (point.category or "").strip():
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_CATEGORY_MISSING",
                           level=LEVEL_WARNING, message="测试点缺少明确的测试类型", field="category",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )
            category_ok = False
        if point.priority and point.priority not in PRIORITY_LEVELS:
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_PRIORITY_INVALID",
                           level=LEVEL_WARNING, message=f"测试点优先级非法：{point.priority}", field="priority",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )
        if case_count_by_point.get(pid, 0) == 0:
            issues.append(
                make_issue(object_type="test_point", object_id=pid, code="TP_NO_CASE",
                           level=LEVEL_WARNING, message="测试点没有任何关联测试用例（疑似遗漏）",
                           requirement_id=requirement_id, requirement_title=req_title, test_point_id=pid)
            )

    # 重复测试点（同需求，规范化标题+描述）
    duplicate_keys = duplicate_checker.find_duplicates(
        points,
        key_fn=lambda point: (
            f"{point_to_requirement.get(point.id) or point.requirement_id}|"
            f"{normalize_for_dup(point.title)}|{normalize_for_dup(point.description)}"
        ),
    )
    id_unique = True
    for group in duplicate_keys:
        primary = points[group["primary_index"]]
        current = points[group["index"]]
        requirement_id = point_to_requirement.get(current.id) or current.requirement_id
        issues.append(
            make_issue(object_type="test_point", object_id=current.id, code="DUP_TEST_POINT",
                       level=LEVEL_WARNING,
                       message=f"疑似重复测试点：与测试点 #{primary.id} 内容一致",
                       field="title", related_id=primary.id,
                       requirement_id=requirement_id, requirement_title=req_title_by_id.get(requirement_id, ""),
                       test_point_id=current.id)
        )
        id_unique = False

    if fields_ok:
        passed_dimensions.add("fields")
    if id_unique:
        passed_dimensions.add("id_unique")
    if link_ok:
        passed_dimensions.add("requirement_link")
    if category_ok:
        passed_dimensions.add("category")
    if id_unique:
        passed_dimensions.add("duplicate")
    if description_ok:
        passed_dimensions.add("description")

    score = compute_score(TEST_POINT_WEIGHTS, passed_dimensions)
    problem_ids = {item["object_id"] for item in issues}
    stats = {
        "total": total,
        "passed": max(0, total - len(problem_ids)),
        "warning": len({item["object_id"] for item in issues if item["level"] == LEVEL_WARNING}),
        "failed": len({item["object_id"] for item in issues if item["level"] == LEVEL_ERROR}),
        "score": score,
    }
    return issues, stats
