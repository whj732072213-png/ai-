"""质量校验编排：取数（每类资产 1~2 次聚合查询）→ 校验器 → 汇总 → 落库 QualityCheck。"""
from datetime import datetime

from sqlalchemy.orm import Session

from app.models import (
    BusinessRule,
    Evidence,
    QualityCheck,
    Requirement,
    RequirementTestPoint,
    TestCase,
    TestPoint,
)
from app.quality import (
    evidence_support,
    recheck,
    relationship_validator,
    requirement_validator,
    test_case_validator,
    test_point_validator,
)
from app.quality.base import LEVEL_RANK, aggregate_status, cap_issues
from app.testpoint import rule_refs

SCOPES = ("requirement", "test_point", "test_case", "all")

ISSUE_CAP = 1000


def _collect(db: Session, project_id: int | None) -> dict:
    """一次性收集需求链资产与映射（每类资产 1~2 次查询，无逐条查询）。"""
    data: dict = {}

    requirement_query = db.query(Requirement).filter(Requirement.deleted_at.is_(None))
    if project_id:
        requirement_query = requirement_query.filter(Requirement.project_id == project_id)
    requirements = requirement_query.all()
    stale_requirements = [item for item in requirements if item.stale]
    requirements = [item for item in requirements if not item.stale]
    data["requirements"] = requirements
    data["stale_requirements_count"] = len(stale_requirements)

    point_query = db.query(TestPoint).filter(TestPoint.deleted_at.is_(None))
    if project_id:
        point_query = point_query.filter(TestPoint.project_id == project_id)
    all_points = point_query.all()
    requirement_points = [p for p in all_points if p.requirement_id is not None]
    stale_points = [p for p in requirement_points if p.stale]
    requirement_points = [p for p in requirement_points if not p.stale]
    api_chain_points_excluded = sum(1 for p in all_points if p.requirement_id is None and p.api_spec_id is not None)
    data["points"] = requirement_points
    data["stale_points_count"] = len(stale_points)
    data["api_chain_points_excluded"] = api_chain_points_excluded

    case_query = db.query(TestCase).filter(
        TestCase.deleted_at.is_(None), TestCase.case_type == "functional"
    )
    if project_id:
        case_query = case_query.filter(TestCase.project_id == project_id)
    functional_cases = case_query.all()
    stale_cases = [c for c in functional_cases if c.stale]
    functional_cases = [c for c in functional_cases if not c.stale]
    data["cases"] = functional_cases
    data["stale_cases_count"] = len(stale_cases)
    api_case_query = db.query(TestCase).filter(
        TestCase.deleted_at.is_(None), TestCase.case_type == "api"
    )
    if project_id:
        api_case_query = api_case_query.filter(TestCase.project_id == project_id)
    data["api_chain_cases_excluded"] = api_case_query.count()

    requirement_ids = {item.id for item in requirements}
    data["req_title_by_id"] = {item.id: item.title for item in requirements}

    # 证据（需求级来源追溯）：target_id + quote，quote 供证据文本匹配度观测（A3）使用
    evidence_rows = (
        db.query(Evidence.target_id, Evidence.quote)
        .filter(Evidence.target_type == "requirement", Evidence.target_id.in_(requirement_ids or [0]))
        .all()
    )
    data["evidence_requirement_ids"] = {row[0] for row in evidence_rows}
    evidence_quotes_by_requirement: dict[int, list[str]] = {}
    for target_id, quote in evidence_rows:
        evidence_quotes_by_requirement.setdefault(target_id, []).append(quote or "")
    data["evidence_quotes_by_requirement"] = evidence_quotes_by_requirement

    # 业务规则（排除失效与待确认——与平台既有「待确认规则豁免」语义一致）
    rules = (
        db.query(BusinessRule)
        .filter(BusinessRule.requirement_id.in_(requirement_ids or [0]))
        .all()
    )
    valid_rules: list[BusinessRule] = []
    rule_ids_by_requirement: dict[int, set] = {}
    for rule in rules:
        if rule.stale or rule.needs_confirmation:
            continue
        valid_rules.append(rule)
        rule_ids_by_requirement.setdefault(rule.requirement_id, set()).add(rule.id)
    data["valid_rules"] = valid_rules
    data["rule_ids_by_requirement"] = rule_ids_by_requirement
    data["rule_name_to_ids_by_requirement"] = rule_refs.name_to_ids_by_requirement(valid_rules)

    # 测试点
    point_to_requirement = {p.id: p.requirement_id for p in requirement_points}
    data["point_to_requirement"] = point_to_requirement
    valid_requirement_ids = requirement_ids
    data["valid_requirement_ids"] = valid_requirement_ids
    data["valid_point_ids"] = {p.id for p in requirement_points}

    point_count_by_requirement: dict[int, int] = {}
    category_by_requirement: dict[int, set] = {}
    covered_rule_ids_by_requirement: dict[int, set] = {}
    for point in requirement_points:
        point_count_by_requirement[point.requirement_id] = point_count_by_requirement.get(point.requirement_id, 0) + 1
        category_by_requirement.setdefault(point.requirement_id, set()).add(point.category or "")
        # A2：覆盖统计统一走 rule_id（name 兜底映射限定 requirement_id），与 rule_refs 同口径
        covered = rule_refs.rule_ids_from_refs(
            point.rule_refs,
            requirement_id=point.requirement_id,
            name_to_ids=data["rule_name_to_ids_by_requirement"],
        )
        covered_rule_ids_by_requirement.setdefault(point.requirement_id, set()).update(covered)
    data["point_count_by_requirement"] = point_count_by_requirement
    data["category_by_requirement"] = category_by_requirement
    data["covered_rule_ids_by_requirement"] = covered_rule_ids_by_requirement

    # 用例
    case_count_by_point: dict[int, int] = {}
    for case in functional_cases:
        case_count_by_point[case.test_point_id] = case_count_by_point.get(case.test_point_id, 0) + 1
    data["case_count_by_point"] = case_count_by_point

    # 关联审计表行集（一致性对比用，不参与关联率）
    link_rows = (
        db.query(RequirementTestPoint)
        .filter(RequirementTestPoint.requirement_id.in_(requirement_ids or [0]))
        .all()
    )
    data["link_pairs"] = {(row.requirement_id, row.test_point_id) for row in link_rows}
    return data


def _capture_issue_names(issues: list[dict], data: dict) -> None:
    """名称取自本次校验的有效资产。报告不回查当前名称，也不跨项目补来源。"""
    requirements = {row.id: row for row in data["requirements"]}
    by_kind = {
        "requirement": requirements,
        "test_point": {row.id: row for row in data["points"]},
        "test_case": {row.id: row for row in data["cases"]},
    }
    for issue in issues:
        kind = issue["object_type"]
        row = by_kind.get(kind, {}).get(issue["object_id"])
        if row is None:
            continue
        title = row.name if kind == "test_case" else row.title
        issue["object_title"] = (title or "").strip()[:512]
        issue["object_project_id"] = row.project_id
        owner = requirements.get(issue.get("requirement_id"))
        if owner is None or owner.project_id != row.project_id:
            issue["requirement_title"] = ""


def run_quality_check(
    db: Session,
    *,
    project_id: int | None,
    scope: str = "all",
    job_id: int | None = None,
    trigger: str = "manual",
    recheck_of: int | None = None,
) -> dict:
    if scope not in SCOPES:
        raise ValueError(f"scope 仅支持：{', '.join(SCOPES)}")
    original = None
    if recheck_of is not None:
        original = recheck.original_report(db, recheck_of, project_id, scope, job_id, trigger)
    # 自动触发幂等：同一生成任务只产生一条检查记录
    if job_id is not None:
        existing = db.query(QualityCheck).filter(QualityCheck.job_id == job_id).first()
        if existing is not None:
            return {"check_id": existing.id, "reused": True}

    data = _collect(db, project_id)
    issues: list[dict] = []
    sections: dict = {}
    scores: dict = {}

    if scope in ("requirement", "all"):
        section_issues, stats = requirement_validator.validate_requirements(
            data["requirements"],
            evidence_requirement_ids=data["evidence_requirement_ids"],
            rule_ids_by_requirement=data["rule_ids_by_requirement"],
            covered_rule_ids_by_requirement=data["covered_rule_ids_by_requirement"],
            point_count_by_requirement=data["point_count_by_requirement"],
            category_by_requirement=data["category_by_requirement"],
            req_title_by_id=data["req_title_by_id"],
        )
        issues.extend(section_issues)
        sections["requirement"] = stats
        scores["requirement"] = stats["score"]
        # A3 证据文本匹配度观测（非语义正确性评分）：观测指标，不生成 issues、不改变资产状态
        sections["evidence_support"] = evidence_support.evaluate_rules(
            data["valid_rules"], data["evidence_quotes_by_requirement"]
        )

    if scope in ("test_point", "all"):
        section_issues, stats = test_point_validator.validate_test_points(
            data["points"],
            valid_requirement_ids=data["valid_requirement_ids"],
            case_count_by_point=data["case_count_by_point"],
            req_title_by_id=data["req_title_by_id"],
            point_to_requirement=data["point_to_requirement"],
        )
        issues.extend(section_issues)
        sections["test_point"] = stats
        scores["test_point"] = stats["score"]

    if scope in ("test_case", "all"):
        section_issues, stats = test_case_validator.validate_test_cases(
            data["cases"],
            valid_point_ids=data["valid_point_ids"],
            valid_requirement_ids=data["valid_requirement_ids"],
            point_to_requirement=data["point_to_requirement"],
            req_title_by_id=data["req_title_by_id"],
        )
        issues.extend(section_issues)
        sections["test_case"] = stats
        scores["test_case"] = stats["score"]

    link_issues = relationship_validator.validate_link_table_consistency(
        link_pairs=data["link_pairs"],
        point_to_requirement=data["point_to_requirement"],
        req_title_by_id=data["req_title_by_id"],
    )
    issues.extend(link_issues)

    link_stats = relationship_validator.build_link_stats(
        requirement_ids={item.id for item in data["requirements"]},
        point_to_requirement=data["point_to_requirement"],
        case_count_by_point=data["case_count_by_point"],
        total_requirement_chain_points=len(data["points"]),
        api_chain_points_excluded=data["api_chain_points_excluded"],
        api_chain_cases_excluded=data["api_chain_cases_excluded"],
    )

    # 明细可能只保存一部分，状态和条数始终以本次完整检查为准。旧报告不回填。
    status = aggregate_status(issues)
    summary = {level: sum(item["level"] == level for item in issues) for level in LEVEL_RANK}
    sections["issue_summary"] = {"total": len(issues), **summary}
    issues, truncated = cap_issues(issues, ISSUE_CAP)
    sections["issue_summary"]["truncated"] = truncated
    _capture_issue_names(issues, data)
    if original is not None:
        sections["recheck"] = recheck.compare(original, data, issues, sections["issue_summary"])

    # 总数聚合只统计三个校验分节（evidence_support 为观测指标，不参与对象计数）
    score_sections = {key: sections[key] for key in ("requirement", "test_point", "test_case") if key in sections}
    total_objects = sum(section.get("total", 0) for section in score_sections.values())
    failed_count = sum(section.get("failed", 0) for section in score_sections.values())
    warning_count = sum(section.get("warning", 0) for section in score_sections.values())
    passed_count = sum(section["passed"] for section in score_sections.values())

    check = QualityCheck(
        project_id=project_id,
        scope=scope,
        trigger=trigger,
        job_id=job_id,
        total_count=total_objects,
        passed_count=passed_count,
        warning_count=warning_count,
        failed_count=failed_count,
        scores=scores,
        status=status,
        sections=sections,
        issues=issues,
        link_stats=link_stats,
        created_at=datetime.utcnow(),
    )
    db.add(check)
    db.commit()
    db.refresh(check)
    return {"check_id": check.id, "reused": False, "truncated": truncated}
