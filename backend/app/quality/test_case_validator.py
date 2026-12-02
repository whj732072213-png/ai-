"""P0-03 测试用例结构完整性校验（功能用例；规则复用 evaluation.metrics M01/M03/M04 同源判定）。"""
from app.evaluation import metrics as eval_metrics
from app.quality.base import (
    LEVEL_ERROR,
    LEVEL_WARNING,
    compute_score,
    make_issue,
)

# 评分权重：必要字段 25 / 步骤 20 / 预期 20 / 需求关联 10 / 测试点关联 15 / 重复 10
TEST_CASE_WEIGHTS = {
    "fields": 25,
    "steps": 20,
    "expected": 20,
    "requirement_link": 10,
    "test_point_link": 15,
    "duplicate": 10,
}

PRIORITY_LEVELS = {"P0", "P1", "P2", "P3"}

# 复用 M01 的判定（issues 内部标记 → 本校验器规则码）
M01_CODE_MAP = {
    "empty_title": ("TC_TITLE_EMPTY", LEVEL_ERROR, "用例标题为空", "name"),
    "empty_steps": ("TC_STEPS_EMPTY", LEVEL_ERROR, "用例缺少测试步骤", "steps"),
    "empty_expected": ("TC_EXPECTED_RESULT_EMPTY", LEVEL_ERROR, "用例缺少预期结果", "expected_result"),
}


def _snapshot(case) -> dict:
    return {
        "name": case.name,
        "steps": list(case.steps or []),
        "expected_result": case.expected_result or "",
        "case_type": case.case_type or "functional",
        "requirement_id": case.requirement_id,
        "test_point_id": case.test_point_id,
    }


def validate_test_cases(
    cases: list,
    *,
    valid_point_ids: set,
    valid_requirement_ids: set,
    point_to_requirement: dict,
    req_title_by_id: dict,
) -> tuple[list[dict], dict]:
    """校验功能用例（需求链），返回 (issues, section_stats)。"""
    issues: list[dict] = []
    passed_dimensions: set[str] = set()
    total = len(cases)

    fields_ok = True
    steps_ok = True
    expected_ok = True
    req_link_ok = True
    point_link_ok = True
    for case in cases:
        cid = case.id
        requirement_id = case.requirement_id or (point_to_requirement.get(case.test_point_id) if case.test_point_id else None)
        req_title = req_title_by_id.get(requirement_id, "")

        def emit(code, level, message, field):
            issues.append(
                make_issue(object_type="test_case", object_id=cid, code=code, level=level,
                           message=message, field=field,
                           requirement_id=requirement_id, requirement_title=req_title,
                           test_point_id=case.test_point_id)
            )

        # M01 结构完整性（同源判定）
        m01 = eval_metrics.metric_structure(_snapshot(case))
        for tag in m01.get("issues") or []:
            if tag in M01_CODE_MAP:
                code, level, message, field = M01_CODE_MAP[tag]
                emit(code, level, message, field)
                if code == "TC_TITLE_EMPTY":
                    fields_ok = False
                elif code == "TC_STEPS_EMPTY":
                    steps_ok = False
                elif code == "TC_EXPECTED_RESULT_EMPTY":
                    expected_ok = False

        # M03 预期结果可验证性（同源判定）
        m03 = eval_metrics.metric_expected_verifiability(_snapshot(case))
        if m03.get("status") == "needs_review":
            emit("TC_EXPECTED_RESULT_VAGUE", LEVEL_WARNING, "预期结果过于笼统（如「操作成功/符合预期」）", "expected_result")
            expected_ok = False

        if not (case.preconditions or []):
            emit("TC_PRECONDITION_MISSING", LEVEL_WARNING, "用例缺少前置条件（如无请明确标记）", "preconditions")
        if not case.test_data:
            emit("TC_TEST_DATA_MISSING", LEVEL_WARNING, "用例缺少测试数据（适用时请补充）", "test_data")
        if case.level and case.level not in PRIORITY_LEVELS:
            emit("TC_LEVEL_INVALID", LEVEL_WARNING, f"用例优先级非法：{case.level}", "level")

        # 关联（阻断）
        if case.test_point_id is None or case.test_point_id not in valid_point_ids:
            emit("TC_TEST_POINT_NOT_FOUND", LEVEL_ERROR, "用例关联的测试点不存在", "test_point_id")
            point_link_ok = False
        if case.requirement_id is None or case.requirement_id not in valid_requirement_ids:
            emit("TC_REQUIREMENT_NOT_FOUND", LEVEL_ERROR, "用例关联的需求不存在", "requirement_id")
            req_link_ok = False
        elif case.test_point_id in point_to_requirement and point_to_requirement[case.test_point_id] not in (None, case.requirement_id):
            emit("REL_CASE_POINT_REQUIREMENT_MISMATCH", LEVEL_ERROR,
                 f"用例关联的需求与所属测试点的需求不一致（用例指向需求 #{case.requirement_id}，测试点指向需求 #{point_to_requirement[case.test_point_id]}）",
                 "requirement_id")
            req_link_ok = False

    # 重复用例（复用 M04 同源 key 算法：标题+步骤+预期）
    snapshots = [_snapshot(case) for case in cases]
    keys = eval_metrics._duplicate_keys(snapshots)
    first: dict[str, int] = {}
    duplicate_groups: list[dict] = []
    for index, key in enumerate(keys):
        if key in first:
            duplicate_groups.append({"index": index, "primary_index": first[key]})
        else:
            first[key] = index
    dup_free = True
    for group in duplicate_groups:
        primary = cases[group["primary_index"]]
        current = cases[group["index"]]
        requirement_id = current.requirement_id or (point_to_requirement.get(current.test_point_id) if current.test_point_id else None)
        issues.append(
            make_issue(object_type="test_case", object_id=current.id, code="DUP_TEST_CASE",
                       level=LEVEL_WARNING, message=f"疑似重复用例：与用例 #{primary.id} 标题/步骤/预期一致",
                       field="name", related_id=primary.id,
                       requirement_id=requirement_id, requirement_title=req_title_by_id.get(requirement_id, ""),
                       test_point_id=current.test_point_id)
        )
        dup_free = False

    if fields_ok:
        passed_dimensions.add("fields")
    if steps_ok:
        passed_dimensions.add("steps")
    if expected_ok:
        passed_dimensions.add("expected")
    if req_link_ok:
        passed_dimensions.add("requirement_link")
    if point_link_ok:
        passed_dimensions.add("test_point_link")
    if dup_free:
        passed_dimensions.add("duplicate")

    score = compute_score(TEST_CASE_WEIGHTS, passed_dimensions)
    problem_ids = {item["object_id"] for item in issues}
    stats = {
        "total": total,
        "passed": max(0, total - len(problem_ids)),
        "warning": len({item["object_id"] for item in issues if item["level"] == LEVEL_WARNING}),
        "failed": len({item["object_id"] for item in issues if item["level"] == LEVEL_ERROR}),
        "score": score,
    }
    return issues, stats
