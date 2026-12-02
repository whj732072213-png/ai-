"""P0-04 关联关系校验与统计（权威源 = TestPoint.requirement_id 列，全平台业务读取均走该列）。

RequirementTestPoint 表为历史遗留审计表（仅 requirement_rules._link 写入、无读取点），
本校验器只对比两源一致性（提示级），不据此计算关联率、不修数。
"""
from app.quality.base import LEVEL_INFO, make_issue


def build_link_stats(
    *,
    requirement_ids: set,
    point_to_requirement: dict,
    case_count_by_point: dict,
    total_requirement_chain_points: int,
    api_chain_points_excluded: int,
    api_chain_cases_excluded: int,
) -> dict:
    req_total = len(requirement_ids)
    req_linked = len({rid for rid in requirement_ids if any(
        point_rid == rid for point_rid in point_to_requirement.values()
    )})
    point_total = total_requirement_chain_points
    point_linked = sum(1 for pid in point_to_requirement if case_count_by_point.get(pid, 0) > 0)
    return {
        "req_total": req_total,
        "req_linked": req_linked,
        "req_rate": round(req_linked * 100 / req_total, 1) if req_total else None,
        "point_total": point_total,
        "point_linked": point_linked,
        "point_rate": round(point_linked * 100 / point_total, 1) if point_total else None,
        "api_chain_points_excluded": api_chain_points_excluded,
        "api_chain_cases_excluded": api_chain_cases_excluded,
        "note": "关联率只代表数据关联情况，不代表业务测试覆盖率",
    }


def validate_link_table_consistency(
    *,
    link_pairs: set,
    point_to_requirement: dict,
    req_title_by_id: dict,
) -> list[dict]:
    """RequirementTestPoint 行集 vs TestPoint.requirement_id 列集的一致性（提示级）。"""
    issues: list[dict] = []
    for point_id, requirement_id in point_to_requirement.items():
        if requirement_id is None:
            continue
        if (requirement_id, point_id) not in link_pairs:
            issues.append(
                make_issue(
                    object_type="test_point", object_id=point_id, code="REL_LINK_TABLE_MISMATCH",
                    level=LEVEL_INFO,
                    message="关联审计表缺少该测试点记录（不影响业务，仅提示）",
                    field="requirement_id",
                    requirement_id=requirement_id, requirement_title=req_title_by_id.get(requirement_id, ""),
                    test_point_id=point_id,
                )
            )
    return issues
