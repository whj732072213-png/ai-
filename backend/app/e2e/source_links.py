"""功能用例 → E2E 场景的整链软删与套件引用检查（方案 57 v2）。"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.core.audit import record as audit_record
from app.models import E2EScenario, E2ESuite, TestCase


def coerce_scenario_ref_id(value: object) -> int | None:
    """读取旧 JSON 引用时兼容整数及数字字符串，不把非法值传入数据库查询。"""
    if isinstance(value, int):
        scenario_id = int(value)
    elif isinstance(value, str):
        numeric = value.strip().removeprefix("+")
        if not numeric.isdecimal():
            return None
        try:
            scenario_id = int(numeric)
        except ValueError:
            return None
    elif isinstance(value, float) and value.is_integer():
        # 旧 JSON 数字 1.0 与整数 1 原本即可匹配，读取时保留此保护语义。
        scenario_id = int(value)
    else:
        return None
    return scenario_id if 0 < scenario_id <= 2**63 - 1 else None


def generated_scenarios(db: Session, case_ids: list[int]) -> list[E2EScenario]:
    if not case_ids:
        return []
    return (
        db.query(E2EScenario)
        .filter(
            E2EScenario.source_type == "testcase_ai",
            E2EScenario.source_test_case_id.in_(case_ids),
            E2EScenario.deleted_at.is_(None),
        )
        .all()
    )


def suite_blockers(db: Session, scenario_ids: list[int]) -> list[dict]:
    """检查场景是否被活跃套件任一阶段引用；返回逐条阻断明细。"""
    if not scenario_ids:
        return []
    wanted = set(scenario_ids)
    blockers: list[dict] = []
    suites = db.query(E2ESuite).filter(E2ESuite.deleted_at.is_(None)).all()
    for suite in suites:
        for phase, refs in (
            ("main", suite.scenario_refs or []),
            ("setup", suite.setup_refs or []),
            ("teardown", suite.teardown_refs or []),
        ):
            for ref in refs:
                sid = coerce_scenario_ref_id(ref.get("scenario_id")) if isinstance(ref, dict) else None
                if sid in wanted:
                    blockers.append(
                        {
                            "suite_id": suite.id,
                            "suite_name": suite.name,
                            "phase": phase,
                            "scenario_id": sid,
                        }
                    )
    return blockers


def preflight_case_delete(db: Session, cases: list[TestCase]) -> dict:
    case_ids = [case.id for case in cases]
    scenarios = generated_scenarios(db, case_ids)
    blockers = suite_blockers(db, [scenario.id for scenario in scenarios])
    return {
        "case_ids": case_ids,
        "scenarios": scenarios,
        "blockers": blockers,
        "affected": {"cases": len(cases), "scenarios": len(scenarios)},
    }


def soft_delete_case_chain(db: Session, cases: list[TestCase], now: datetime) -> dict:
    """调用方已完成 preflight（无套件引用）后，在同一事务内软删用例+来源场景。"""
    for case in cases:
        case.deleted_at = now
    scenarios = generated_scenarios(db, [case.id for case in cases])
    for scenario in scenarios:
        scenario.deleted_at = now
        audit_record(
            db,
            target_type="e2e_scenario",
            target_id=scenario.id,
            action="delete",
            reviewer="system",
            reason=f"来源功能用例 #{scenario.source_test_case_id} 显式删除，整链软删",
        )
    return {"cases": len(cases), "scenarios": len(scenarios)}
