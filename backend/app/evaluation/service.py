"""AI 评测中心 · 服务层：任务创建、执行（后台线程）、报告聚合、人工复核。

只读评测：不修改正式 TestCase / 审核状态 / 保护字段。
docs/plans/17 阶段三：功能/API 用例均可评测、快照保留证据/规则关联/断言、
人工金标数据集闭环（EvaluationDataset/Sample）、LLM 评审（可验证原文依据、不自动批准）。
"""

import json
import random
import re
import threading
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.cache import sha256
from app.core.db import SessionLocal
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured
from app.core.prompt import evaluation_judge_asset_prompt, evaluation_judge_prompt
from app.evaluation import metrics
from app.evaluation.schemas import (
    API_METRICS,
    REQUIREMENT_METRICS,
    RULE_METRICS,
    TESTPOINT_METRICS,
    EvaluationDatasetIn,
    EvaluationRunIn,
)
from app.models import (
    ApiSpec,
    BusinessRule,
    Document,
    EvaluationDataset,
    EvaluationDatasetSample,
    EvaluationRun,
    EvaluationSampleResult,
    Evidence,
    Project,
    RegressionConstraint,
    Requirement,
    TestCase,
    TestPoint,
)
from app.schemas import EvaluationJudgeResult

STALE_RUNNING_CUTOFF_MINUTES = 30


def _restore_stale_running(db: Session) -> None:
    cutoff = datetime.utcnow() - timedelta(minutes=STALE_RUNNING_CUTOFF_MINUTES)
    stale = (
        db.query(EvaluationRun)
        .filter(EvaluationRun.status == "running", EvaluationRun.started_at < cutoff)
        .all()
    )
    for run in stale:
        run.status = "failed"
        run.error_message = "评测超时或进程中断"
        run.finished_at = datetime.utcnow()
    if stale:
        db.commit()


def _case_snapshot(case: TestCase, api_spec_id: int | None = None) -> dict:
    """docs/plans/17 阶段三：快照保留证据、规则关联、断言；API 用例保留请求与契约引用。

    P1-02：额外记录来源用例 ID、版本号、项目、用例类型与审核状态，
    保证金标样本可追溯（复用 JSON 快照，无数据迁移）。
    """
    return {
        "case_id": case.id,
        "name": case.name,
        "case_type": case.case_type,
        "project_id": case.project_id,
        "version": case.version,
        "review_status": case.status,
        "steps": list(case.steps or []),
        "preconditions": list(case.preconditions or []),
        "expected_result": case.expected_result or "",
        "requirement_id": case.requirement_id,
        "test_point_id": case.test_point_id,
        "level": case.level,
        "scenario_type": case.scenario_type,
        "rule_refs": list(case.rule_refs or []),
        "evidence": list(case.evidence or []),
        "request": case.request if case.case_type == "api" else None,
        "assertions": list(case.assertions or []) if case.case_type == "api" else None,
        "api_spec_id": api_spec_id,
    }


def _requirement_snapshot(db: Session, requirement: Requirement) -> dict:
    """docs/plans/29 阶段 1：需求链评测快照（标题/描述/证据引文/依据类型/审核状态/文档引用）。"""
    evidence = [
        item.quote
        for item in db.query(Evidence)
        .filter(Evidence.target_type == "requirement", Evidence.target_id == requirement.id)
        .all()
    ]
    return {
        "requirement_id": requirement.id,
        "title": requirement.title,
        "module_name": requirement.module_name or "",
        "description": requirement.description or "",
        "priority": requirement.priority,
        "reasoning_type": requirement.reasoning_type,
        "review_status": requirement.review_status,
        "document_id": requirement.document_id,
        "document_version_id": requirement.document_version_id,
        "project_id": requirement.project_id,
        "evidence": [q for q in evidence if q],
    }


def _testpoint_snapshot(db: Session, point: TestPoint) -> dict:
    """docs/plans/29 阶段 1：测试点链评测快照。"""
    return {
        "test_point_id": point.id,
        "title": point.title,
        "category": point.category,
        "priority": point.priority,
        "expected_behavior": point.expected_behavior or "",
        "requirement_id": point.requirement_id,
        "project_id": point.project_id,
        "rule_refs": list(point.rule_refs or []),
        "reasoning_type": point.reasoning_type,
        "review_status": point.review_status,
    }


def _resolve_asset_targets(db: Session, payload: EvaluationRunIn):
    """docs/plans/29 阶段 1：需求/测试点目标的解析（manual_selection / document / requirement / generation_batch）。

    返回 (items, error)；items 为 Requirement 或 TestPoint 列表。
    """
    is_requirement = payload.target_type == "requirement"
    model = Requirement if is_requirement else TestPoint
    query = db.query(model).filter(
        model.project_id == payload.project_id,
        model.deleted_at.is_(None),
        model.stale.is_(False),
    )
    if payload.source_type == "manual_selection":
        if not payload.case_ids:
            return [], "手动选择至少需要一条目标"
        query = query.filter(model.id.in_(payload.case_ids))
    elif payload.source_type == "document":
        try:
            document_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "document 来源需要有效文档编号"
        if db.get(Document, document_id) is None:
            return [], "文档不存在"
        query = query.filter(model.document_id == document_id)
    elif payload.source_type == "requirement":
        if is_requirement:
            return [], "需求链不支持按需求过滤（请用 document 或手动选择）"
        try:
            requirement_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "requirement 来源需要有效需求编号"
        if db.get(Requirement, requirement_id) is None:
            return [], "需求不存在"
        query = query.filter(model.requirement_id == requirement_id)
    elif payload.source_type == "generation_batch":
        if is_requirement:
            return [], "需求链不支持按生成批次过滤（需求无批次概念）"
        try:
            batch_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "generation_batch 来源需要有效批次编号"
        query = query.filter(model.batch_id == batch_id)
    elif payload.source_type == "dataset":
        return [], "需求/测试点链的金标数据集对照将在后续阶段支持"
    items = query.order_by(model.id).limit(max(1, min(payload.sample_limit, 500))).all()
    return items, None





def _case_type_filter(target_type: str) -> str:
    return "api" if target_type == "api_testcase" else "functional"


def _resolve_cases(db: Session, payload: EvaluationRunIn) -> tuple[list[TestCase], str | None]:
    case_type = _case_type_filter(payload.target_type)
    query = db.query(TestCase).filter(
        TestCase.project_id == payload.project_id,
        TestCase.case_type == case_type,
        TestCase.deleted_at.is_(None),
        TestCase.stale.is_(False),
    )
    if payload.source_type == "generation_batch":
        try:
            batch_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "generation_batch 来源需要有效批次编号"
        query = query.filter(TestCase.batch_id == batch_id)
    elif payload.source_type == "requirement":
        try:
            requirement_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "requirement 来源需要有效需求编号"
        if db.get(Requirement, requirement_id) is None:
            return [], "需求不存在"
        query = query.filter(TestCase.requirement_id == requirement_id)
    elif payload.source_type == "manual_selection":
        if not payload.case_ids:
            return [], "手动选择至少需要一条用例"
        query = query.filter(TestCase.id.in_(payload.case_ids))
    elif payload.source_type == "dataset":
        # docs/plans/17 阶段三：金标数据集来源——按样本的测试点取当前有效用例做目标
        # P1-03：后端强制校验数据集项目/类型与评测任务一致，混入其他项目资产时明确报错
        try:
            dataset_id = int(str(payload.source_ref or "").split(":")[-1])
        except (ValueError, IndexError):
            return [], "dataset 来源需要有效数据集编号"
        dataset = db.get(EvaluationDataset, dataset_id)
        if dataset is None:
            return [], "数据集不存在"
        if dataset.project_id is not None and dataset.project_id != payload.project_id:
            return [], "数据集不属于当前项目，禁止跨项目引用"
        if dataset.target_type != payload.target_type:
            return [], f"数据集类型（{dataset.target_type}）与评测类型（{payload.target_type}）不一致，禁止引用"
        samples = (
            db.query(EvaluationDatasetSample)
            .filter(
                EvaluationDatasetSample.dataset_id == dataset_id,
                EvaluationDatasetSample.is_verified.is_(True),
                EvaluationDatasetSample.deleted_at.is_(None),
            )
            .all()
        )
        point_ids = [sample.test_point_id for sample in samples if sample.test_point_id]
        if not point_ids:
            return [], "数据集没有可用样本"
        if point_ids:
            points_by_id = {
                point.id: point
                for point in db.query(TestPoint)
                .filter(TestPoint.id.in_(point_ids), TestPoint.deleted_at.is_(None))
                .all()
            }
            foreign = [
                pid for pid in point_ids
                if pid not in points_by_id or points_by_id[pid].project_id != payload.project_id
            ]
            if foreign:
                return [], "数据集样本引用的测试点不属于当前项目或已删除，禁止评测"
        current_by_point: dict[int, TestCase] = {}
        for case in (
            db.query(TestCase)
            .filter(
                TestCase.test_point_id.in_(point_ids),
                TestCase.project_id == payload.project_id,
                TestCase.case_type == case_type,
                TestCase.deleted_at.is_(None),
                TestCase.stale.is_(False),
            )
            .order_by(TestCase.id)
            .all()
        ):
            if case.test_point_id is not None:
                current_by_point[case.test_point_id] = case
        cases = [current_by_point[pid] for pid in point_ids if pid in current_by_point]
        return cases, None
    cases = query.order_by(TestCase.id).limit(max(1, min(payload.sample_limit, 500))).all()
    return cases, None


def create_run(db: Session, payload: EvaluationRunIn) -> tuple[EvaluationRun | None, str | None]:
    _restore_stale_running(db)
    if db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    if payload.target_type in ("requirement", "testpoint"):
        return _create_asset_run(db, payload)
    # docs/plans/17 阶段三：指标白名单按用例类型校验（API 评测需契约类指标；金标对照 reference_match 始终有效）
    allowed = (API_METRICS if payload.target_type == "api_testcase" else RULE_METRICS) + ("reference_match",)
    if not any(payload.metrics.get(code) for code in allowed):
        return None, "至少开启一项该类型的评测指标"
    cases, error = _resolve_cases(db, payload)
    if error:
        return None, error
    if not cases:
        if payload.source_type == "manual_selection" and payload.case_ids:
            existing_ids = {
                row[0]
                for row in db.query(TestCase.id)
                .filter(TestCase.id.in_(payload.case_ids), TestCase.deleted_at.is_(None))
                .all()
            }
            if existing_ids:
                return None, "所选用例不属于该项目或不是有效用例类型"
        label = "接口" if payload.target_type == "api_testcase" else "功能"
        return None, f"没有匹配到可评测的{label}用例（仅纳入未删除、未失效用例）"
    if payload.source_type == "manual_selection":
        ids = {case.id for case in cases}
        invalid = [case_id for case_id in payload.case_ids if case_id not in ids]
        if invalid:
            return None, f"用例不属于该项目或类型不符：{invalid[:5]}"
    # API 用例快照需要契约引用：测试点 → api_spec_id
    spec_id_by_point: dict[int, int] = {}
    if payload.target_type == "api_testcase":
        point_ids = {case.test_point_id for case in cases if case.test_point_id is not None}
        if point_ids:
            spec_id_by_point = {
                point.id: point.api_spec_id
                for point in db.query(TestPoint).filter(TestPoint.id.in_(point_ids)).all()
                if point.api_spec_id is not None
            }
    run = EvaluationRun(
        project_id=payload.project_id,
        name=payload.name or f"{'接口' if payload.target_type == 'api_testcase' else '功能'}用例质量评测-{datetime.utcnow().isoformat(timespec='seconds')}",
        target_type=payload.target_type,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        dataset_id=int(str(payload.source_ref or "").split(":")[-1]) if payload.source_type == "dataset" else None,
        dataset_version=1 if payload.source_type == "dataset" else None,
        status="pending",
        config_snapshot={"metrics": payload.metrics, "judge": payload.judge or {"enabled": False}},
        target_snapshot=[
            _case_snapshot(case, spec_id_by_point.get(case.test_point_id)) for case in cases
        ],
        total_samples=len(cases),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run, None


def _create_asset_run(db: Session, payload: EvaluationRunIn) -> tuple[EvaluationRun | None, str | None]:
    """docs/plans/29 阶段 1：需求/测试点链评测任务创建。"""
    is_requirement = payload.target_type == "requirement"
    allowed = REQUIREMENT_METRICS if is_requirement else TESTPOINT_METRICS
    # 未显式勾选该链指标时按全量默认启用；全部显式关闭才拒绝
    explicitly_disabled = [code for code in allowed if payload.metrics.get(code) is False]
    if explicitly_disabled and set(explicitly_disabled) == set(allowed):
        return None, "至少开启一项该类型的评测指标"
    metrics_config = {code: bool(payload.metrics.get(code, True)) for code in allowed}
    items, error = _resolve_asset_targets(db, payload)
    if error:
        return None, error
    if not items:
        label = "需求" if is_requirement else "测试点"
        return None, f"没有匹配到可评测的{label}（仅纳入未删除、未失效资产）"
    snapshots = [
        _requirement_snapshot(db, item) if is_requirement else _testpoint_snapshot(db, item)
        for item in items
    ]
    run = EvaluationRun(
        project_id=payload.project_id,
        name=payload.name or f"{'需求' if is_requirement else '测试点'}质量评测-{datetime.utcnow().isoformat(timespec='seconds')}",
        target_type=payload.target_type,
        source_type=payload.source_type,
        source_ref=payload.source_ref,
        status="pending",
        config_snapshot={"metrics": metrics_config, "judge": {"enabled": False}},
        target_snapshot=snapshots,
        total_samples=len(items),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run, None


def _metric_summary(results: list[dict], total_samples: int, codes: list[str]) -> dict:
    """按本任务启用的指标码聚合分子/分母/跳过（docs/plans/17 阶段三泛化：功能与 API 指标同口径）。"""
    summary: dict = {}
    for code in codes:
        relevant = [result for result in results if code in result and isinstance(result.get(code), dict)]
        numerator = sum(1 for result in relevant if result[code]["status"] == "passed")
        denominator = sum(1 for result in relevant if result[code]["status"] in ("passed", "failed", "needs_review"))
        summary[code] = {
            "numerator": numerator,
            "denominator": denominator,
            "value": round(numerator * 100 / denominator, 1) if denominator else None,
            "skipped": sum(1 for result in relevant if result[code]["status"] == "skipped"),
        }
    if "expected_verifiability" in summary:
        verifiability = [result["expected_verifiability"] for result in results if "expected_verifiability" in result]
        summary["expected_verifiability"]["passed_count"] = sum(1 for item in verifiability if item["status"] == "passed")
        summary["expected_verifiability"]["vague_count"] = sum(1 for item in verifiability if item["status"] == "needs_review")
        summary["expected_verifiability"]["failed_count"] = sum(1 for item in verifiability if item["status"] == "failed")
    if "duplicate_detection" in summary:
        duplicate_count = sum(1 for result in results if result.get("duplicate_candidate"))
        summary["duplicate_detection"].update(
            {
                "count": duplicate_count,
                "denominator": total_samples,
                "value": round(duplicate_count * 100 / total_samples, 1) if total_samples else None,
            }
        )
    return summary


def _quote_in_text(quote: str, *texts: str) -> bool:
    """可验证原文依据：quote 规范化空白后必须完整出现在任一快照原文中（docs/plans/17 阶段三）。"""
    normalized_quote = re.sub(r"\s+", "", quote)
    if not normalized_quote:
        return False
    for text in texts:
        if normalized_quote in re.sub(r"\s+", "", text or ""):
            return True
    return False


def _judge_sample(snapshot: dict, reference: dict | None) -> dict:
    """LLM 评审：结论只作复核建议；findings 的 quote 无法在快照原文验证时丢弃。"""
    target_text = json.dumps(snapshot, ensure_ascii=False)
    reference_text = json.dumps(reference, ensure_ascii=False) if reference else ""
    system, user = evaluation_judge_prompt(target_text, reference_text)
    try:
        result, _ = call_structured(
            system,
            user,
            EvaluationJudgeResult,
            operation_id=f"evaluation_judge:{sha256(user)[:12]}",
            task_type="evaluation_judge",
        )
    except (LLMUnavailableError, LLMGenerationError):
        return {"status": "unavailable", "findings": []}
    findings = []
    for finding in result.findings:
        quote = (finding.quote or "").strip()
        if _quote_in_text(quote, target_text, reference_text):
            findings.append({"issue": finding.issue, "severity": finding.severity, "quote": quote})
    return {"status": "ok", "findings": findings}


def _execute_samples(db: Session, run: EvaluationRun) -> None:
    # docs/plans/29 阶段 1：需求/测试点链走独立指标集（LLM 评审与金标对照阶段 3/4 接入）
    if run.target_type == "mixed":
        _execute_mixed_samples(db, run)
        return
    if run.target_type in ("requirement", "testpoint"):
        _execute_asset_samples(db, run)
        return
    snapshots = list(run.target_snapshot or [])
    config = run.config_snapshot or {}
    enabled = config.get("metrics") or {}
    judge_enabled = bool((config.get("judge") or {}).get("enabled"))
    is_api = run.target_type == "api_testcase"
    valid_requirement_ids = {
        req.id
        for req in db.query(Requirement)
        .filter(Requirement.project_id == run.project_id, Requirement.deleted_at.is_(None))
        .all()
    }
    points = db.query(TestPoint).filter(TestPoint.project_id == run.project_id, TestPoint.deleted_at.is_(None)).all()
    valid_point_ids = {point.id for point in points}
    point_to_requirement = {point.id: point.requirement_id for point in points}

    # API 契约指标所需的 ApiSpec 映射
    specs_map: dict[int, ApiSpec] = {}
    if is_api:
        spec_ids = {snapshot.get("api_spec_id") for snapshot in snapshots if snapshot.get("api_spec_id")}
        specs_map = {spec.id: spec for spec in db.query(ApiSpec).filter(ApiSpec.id.in_(spec_ids)).all()}

    # 金标对照所需的参考快照映射（按测试点）
    dataset_refs: dict[int, dict] = {}
    if run.dataset_id:
        for sample in (
            db.query(EvaluationDatasetSample)
            .filter(
                EvaluationDatasetSample.dataset_id == run.dataset_id,
                EvaluationDatasetSample.is_verified.is_(True),
                EvaluationDatasetSample.deleted_at.is_(None),
            )
            .all()
        ):
            if sample.test_point_id is not None:
                dataset_refs[sample.test_point_id] = sample.reference_case_snapshot or {}

    duplicate_report = metrics.metric_duplicate(snapshots)
    duplicate_indexes = {group["sample_index"] for group in duplicate_report["groups"]}

    for index, snapshot in enumerate(snapshots):
        rule_results: dict = {}
        issue_codes: list[str] = []
        if is_api:
            if enabled.get("contract_conformance", True):
                rule_results["contract_conformance"] = metrics.metric_contract(snapshot, specs_map.get(snapshot.get("api_spec_id")))
            if enabled.get("request_completeness", True):
                rule_results["request_completeness"] = metrics.metric_request(snapshot)
            if enabled.get("association", True):
                rule_results["association"] = metrics.metric_association(snapshot, valid_requirement_ids, valid_point_ids)
            if enabled.get("traceability", True):
                rule_results["traceability"] = metrics.metric_traceability(snapshot, valid_requirement_ids, point_to_requirement)
        else:
            if enabled.get("structure_completeness", True):
                rule_results["structure_completeness"] = metrics.metric_structure(snapshot)
            if enabled.get("association", True):
                rule_results["association"] = metrics.metric_association(snapshot, valid_requirement_ids, valid_point_ids)
            if enabled.get("expected_verifiability", True):
                rule_results["expected_verifiability"] = metrics.metric_expected_verifiability(snapshot)
            if enabled.get("traceability", True):
                rule_results["traceability"] = metrics.metric_traceability(snapshot, valid_requirement_ids, point_to_requirement)
            if enabled.get("duplicate_detection", True):
                rule_results["duplicate_candidate"] = index in duplicate_indexes
                if index in duplicate_indexes:
                    issue_codes.append("duplicate_candidate")

        reference = dataset_refs.get(snapshot.get("test_point_id"))
        reference_results: dict | None = None
        if run.dataset_id:
            # 金标对照：数据集评测的必选指标，与配置无关（金标闭环的核心口径）
            rule_results["reference_match"] = metrics.metric_reference(snapshot, reference)
            reference_results = (
                {"reference_name": reference.get("name"), "reference_case_id": reference.get("case_id")}
                if reference
                else {"reference_missing": True}
            )

        judge_results = _judge_sample(snapshot, reference) if judge_enabled else None

        for item in rule_results.values():
            if isinstance(item, dict) and item.get("issues"):
                issue_codes.extend(item["issues"])
        status = metrics.overall_status(
            [item for item in rule_results.values() if isinstance(item, dict) and "status" in item]
        )
        db.add(
            EvaluationSampleResult(
                run_id=run.id,
                target_ref=f"case:{snapshot.get('case_id')}",
                target_snapshot=snapshot,
                rule_results=rule_results,
                reference_results=reference_results,
                judge_results=judge_results,
                overall_status=status,
                issue_codes=sorted(set(issue_codes)),
            )
        )
        run.completed_samples = index + 1
        if status == "failed":
            run.failed_samples = (run.failed_samples or 0) + 1
        elif status == "skipped":
            run.skipped_samples = (run.skipped_samples or 0) + 1
        db.commit()

    results = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all()
    payloads = [{**(item.rule_results or {})} for item in results]
    produced_codes = sorted({code for payload in payloads for code in payload.keys() if isinstance(payload.get(code), dict)})
    # duplicate_detection 是布尔标记非 dict 结果，功能评测启用时保持历史 summary 口径
    if not is_api and enabled.get("duplicate_detection", True) and "duplicate_detection" not in produced_codes:
        produced_codes.append("duplicate_detection")
    run.metric_summary = _metric_summary(payloads, len(snapshots), produced_codes)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


def _execute_asset_samples(db: Session, run: EvaluationRun) -> None:
    """docs/plans/29 阶段 1：需求/测试点链硬检查执行（确定性指标，无 LLM）。"""
    snapshots = list(run.target_snapshot or [])
    enabled = (run.config_snapshot or {}).get("metrics") or {}
    is_requirement = run.target_type == "requirement"

    if is_requirement:
        doc_ids = {s.get("document_id") for s in snapshots if s.get("document_id")}
        doc_texts = {
            doc.id: doc.raw or ""
            for doc in db.query(Document).filter(Document.id.in_(doc_ids)).all()
        }
        dup_groups = metrics.metric_requirement_duplicate(snapshots)["groups"]
    else:
        valid_requirement_ids = {
            r.id
            for r in db.query(Requirement)
            .filter(Requirement.project_id == run.project_id, Requirement.deleted_at.is_(None))
            .all()
        }
        req_ids = {s.get("requirement_id") for s in snapshots if s.get("requirement_id")}
        rule_ids_by_req: dict[int, set[int]] = {}
        for rule in (
            db.query(BusinessRule)
            .filter(BusinessRule.requirement_id.in_(req_ids), BusinessRule.stale.is_(False))
            .all()
        ):
            rule_ids_by_req.setdefault(rule.requirement_id, set()).add(rule.id)
        dup_groups = metrics.metric_testpoint_duplicate(snapshots)["groups"]
    dup_indexes = {group["sample_index"] for group in dup_groups}

    for index, snapshot in enumerate(snapshots):
        rule_results: dict = {}
        issue_codes: list[str] = []
        if is_requirement:
            if enabled.get("structure", True):
                rule_results["structure"] = metrics.metric_requirement_structure(snapshot)
            if enabled.get("evidence_traceable", True):
                rule_results["evidence_traceable"] = metrics.metric_requirement_evidence(snapshot, doc_texts)
            if enabled.get("state_consistency", True):
                rule_results["state_consistency"] = metrics.metric_requirement_state(snapshot)
            if enabled.get("duplicate", True):
                rule_results["duplicate_candidate"] = index in dup_indexes
                if index in dup_indexes:
                    issue_codes.append("duplicate_candidate")
        else:
            if enabled.get("structure", True):
                rule_results["structure"] = metrics.metric_testpoint_structure(snapshot)
            if enabled.get("association", True):
                rule_results["association"] = metrics.metric_testpoint_association(
                    snapshot, valid_requirement_ids, rule_ids_by_req
                )
            if enabled.get("expected_verifiable", True):
                rule_results["expected_verifiable"] = metrics.metric_testpoint_expected(snapshot)
            if enabled.get("duplicate", True):
                rule_results["duplicate_candidate"] = index in dup_indexes
                if index in dup_indexes:
                    issue_codes.append("duplicate_candidate")
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("issues"):
                issue_codes.extend(item["issues"])
        status = metrics.overall_status(
            [item for item in rule_results.values() if isinstance(item, dict) and "status" in item]
        )
        db.add(
            EvaluationSampleResult(
                run_id=run.id,
                target_ref=(
                    f"requirement:{snapshot.get('requirement_id')}"
                    if is_requirement
                    else f"testpoint:{snapshot.get('test_point_id')}"
                ),
                target_snapshot=snapshot,
                rule_results=rule_results,
                overall_status=status,
                issue_codes=sorted(set(issue_codes)),
            )
        )
        run.completed_samples = index + 1
        if status == "failed":
            run.failed_samples = (run.failed_samples or 0) + 1
        elif status == "skipped":
            run.skipped_samples = (run.skipped_samples or 0) + 1
        db.commit()

    results = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all()
    payloads = [{**(item.rule_results or {})} for item in results]
    produced_codes = sorted(
        {code for payload in payloads for code in payload.keys() if isinstance(payload.get(code), dict)}
    )
    run.metric_summary = _metric_summary(payloads, len(snapshots), produced_codes)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


# ================================================================ docs/plans/29 阶段 2：自动评测与抽样

AUTO_REQUIREMENT_METRICS = {"structure": True, "evidence_traceable": True, "state_consistency": True, "duplicate": True}
AUTO_TESTPOINT_METRICS = {"structure": True, "association": True, "expected_verifiable": True, "duplicate": True}

JUDGE_CALIBRATION_TARGET = 20


def _iso_week_key(now: datetime | None = None) -> str:
    current = now or datetime.utcnow()
    year, week, _ = current.isocalendar()
    return f"{year}-W{week:02d}"


def auto_evaluate_requirement_chain(
    db: Session, *, project_id: int | None, document_id: int | None, job_id: int
) -> EvaluationRun | None:
    """需求分析完成后自动跑需求链硬检查（幂等：同 job 只建一次；失败静默不拖垮主任务）。"""
    if not project_id or not document_id:
        return None
    return _auto_evaluate(db, project_id=project_id, target_type="requirement", job_id=job_id,
                          document_id=document_id, requirement_id=None)


def auto_evaluate_testpoint_chain(
    db: Session, *, project_id: int | None, requirement_id: int | None, job_id: int
) -> EvaluationRun | None:
    """需求测试点生成完成后自动跑测试点链硬检查（幂等）。"""
    if not project_id or not requirement_id:
        return None
    return _auto_evaluate(db, project_id=project_id, target_type="testpoint", job_id=job_id,
                          document_id=None, requirement_id=requirement_id)


def _auto_evaluate(db, *, project_id, target_type, job_id, document_id, requirement_id) -> EvaluationRun | None:
    marker = f"auto:job:{job_id}:{target_type}:{document_id or requirement_id}"
    existing = (
        db.query(EvaluationRun)
        .filter(EvaluationRun.source_type == "auto", EvaluationRun.source_ref == marker)
        .first()
    )
    if existing is not None:
        return existing
    try:
        if target_type == "requirement":
            requirements = (
                db.query(Requirement)
                .filter(
                    Requirement.document_id == document_id,
                    Requirement.deleted_at.is_(None),
                    Requirement.stale.is_(False),
                )
                .order_by(Requirement.id)
                .limit(500)
                .all()
            )
            snapshots = [_requirement_snapshot(db, item) for item in requirements]
            metrics_config = AUTO_REQUIREMENT_METRICS
            label = "需求"
        else:
            points = (
                db.query(TestPoint)
                .filter(
                    TestPoint.requirement_id == requirement_id,
                    TestPoint.deleted_at.is_(None),
                    TestPoint.stale.is_(False),
                )
                .order_by(TestPoint.id)
                .limit(500)
                .all()
            )
            snapshots = [_testpoint_snapshot(db, item) for item in points]
            metrics_config = AUTO_TESTPOINT_METRICS
            label = "测试点"
        if not snapshots:
            return None
        run = EvaluationRun(
            project_id=project_id,
            name=f"自动{label}检查-{datetime.utcnow().isoformat(timespec='seconds')}",
            target_type=target_type,
            source_type="auto",
            source_ref=marker,
            status="pending",
            config_snapshot={"metrics": dict(metrics_config), "judge": {"enabled": False}, "auto_job_id": job_id},
            target_snapshot=snapshots,
            total_samples=len(snapshots),
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        _execute_asset_samples(db, run)
        return run
    except Exception:  # noqa: BLE001 自动评测失败不得影响主任务
        db.rollback()
        return None


def build_sampling_plan(db: Session, project_id: int, week: str | None = None) -> dict:
    """docs/plans/29 阶段 2：每周抽样计划（确定性：同周同项目同结果；惰性计算，无调度器）。

    默认 5 份：随机 2（新生成且非待复核）+ 风险 2（待复核/失效候选）+ 盲区 1（随机需求，先看原文）。
    当前覆盖需求链与测试点链；用例链标注本周期样本不足，不伪造。
    """
    week_key = week or _iso_week_key()
    rng = random.Random(int(sha256(f"{project_id}:{week_key}")[:8], 16))
    window_start = datetime.utcnow() - timedelta(days=7)
    requirements = (
        db.query(Requirement)
        .filter(
            Requirement.project_id == project_id,
            Requirement.deleted_at.is_(None),
            Requirement.stale.is_(False),
            Requirement.created_at >= window_start,
        )
        .order_by(Requirement.id.desc())
        .limit(200)
        .all()
    )
    points = (
        db.query(TestPoint)
        .filter(
            TestPoint.project_id == project_id,
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
            TestPoint.created_at >= window_start,
        )
        .order_by(TestPoint.id.desc())
        .limit(200)
        .all()
    )
    random_pool = [("requirement", item) for item in requirements if item.review_status == "draft"]
    random_pool += [("testpoint", item) for item in points if item.review_status == "draft"]
    risk_pool = [("requirement", item) for item in requirements if item.review_status == "needs_review"]
    risk_pool += [("testpoint", item) for item in points if item.review_status == "needs_review"]
    blind_pool = [item for item in requirements if item.document_id is not None]

    items: list[dict] = []

    def pick(pool, count):
        if not pool:
            return
        chosen = rng.sample(pool, min(count, len(pool)))
        for chain, item in chosen:
            snapshot = _requirement_snapshot(db, item) if chain == "requirement" else _testpoint_snapshot(db, item)
            snapshot["chain"] = chain
            snapshot["sample_kind"] = "random" if pool is random_pool else "risk"
            items.append(snapshot)
            pool.remove((chain, item))

    pick(random_pool, 2)
    pick(risk_pool, 2)
    if blind_pool:
        blind_item = rng.choice(blind_pool)
        snapshot = _requirement_snapshot(db, blind_item)
        snapshot["chain"] = "requirement"
        snapshot["sample_kind"] = "blind"
        snapshot["blind"] = True
        items.append(snapshot)
    return {
        "week": week_key,
        "items": items,
        "counts": {
            "random": sum(1 for item in items if item.get("sample_kind") == "random"),
            "risk": sum(1 for item in items if item.get("sample_kind") == "risk"),
            "blind": sum(1 for item in items if item.get("sample_kind") == "blind"),
            "testcase": 0,
        },
        "note": "当前抽样覆盖需求链与测试点链；用例链本周期样本不足（不伪造样本）。",
    }


def create_sampling_run(db: Session, project_id: int, week: str | None = None) -> tuple[EvaluationRun | None, str | None]:
    plan = build_sampling_plan(db, project_id, week=week)
    week_key = plan["week"]
    marker = f"sampling:{week_key}"
    existing = (
        db.query(EvaluationRun)
        .filter(EvaluationRun.source_type == "sampling", EvaluationRun.source_ref == marker)
        .first()
    )
    if existing is not None:
        return existing, None
    if not plan["items"]:
        return None, "本周暂无可抽样产出（近 7 天无新需求/测试点），可稍后再试"
    run = EvaluationRun(
        project_id=project_id,
        name=f"每周抽样复核-{week_key}",
        target_type="mixed",
        source_type="sampling",
        source_ref=marker,
        status="pending",
        config_snapshot={
            "metrics": {"structure": True, "evidence_traceable": True, "state_consistency": True,
                        "association": True, "expected_verifiable": True, "duplicate": True},
            "judge": {"enabled": True},
        },
        target_snapshot=plan["items"],
        total_samples=len(plan["items"]),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    _execute_mixed_samples(db, run)
    return run, None


def _execute_mixed_samples(db: Session, run: EvaluationRun) -> None:
    """混合链抽样任务：按样本 chain 分派确定性硬检查 + 限定用途 LLM 评审。"""
    snapshots = list(run.target_snapshot or [])
    config = run.config_snapshot or {}
    enabled = config.get("metrics") or {}
    judge_enabled = bool((config.get("judge") or {}).get("enabled"))
    calibration = judge_calibration_status(db)

    valid_requirement_ids = {
        r.id
        for r in db.query(Requirement)
        .filter(Requirement.project_id == run.project_id, Requirement.deleted_at.is_(None))
        .all()
    }
    rule_ids_by_req: dict[int, set[int]] = {}
    for rule in db.query(BusinessRule).filter(BusinessRule.stale.is_(False)).all():
        rule_ids_by_req.setdefault(rule.requirement_id, set()).add(rule.id)
    doc_texts = {
        doc.id: doc.raw or ""
        for doc in db.query(Document).filter(Document.project_id == run.project_id).all()
    }
    dup_groups = metrics.metric_requirement_duplicate([s for s in snapshots if s.get("chain") == "requirement"])["groups"]
    dup_requirement_ids = {
        group["sample_index"] for group in metrics.metric_requirement_duplicate(
            [s for s in snapshots if s.get("chain") == "requirement"]
        )["groups"]
    }
    tp_groups = metrics.metric_testpoint_duplicate([s for s in snapshots if s.get("chain") == "testpoint"])["groups"]
    dup_testpoint_indexes = {group["sample_index"] for group in tp_groups}

    for index, snapshot in enumerate(snapshots):
        chain = snapshot.get("chain") or "requirement"
        rule_results: dict = {}
        issue_codes: list[str] = []
        if chain == "requirement":
            rule_results["structure"] = metrics.metric_requirement_structure(snapshot)
            rule_results["evidence_traceable"] = metrics.metric_requirement_evidence(snapshot, doc_texts)
            rule_results["state_consistency"] = metrics.metric_requirement_state(snapshot)
            rule_results["duplicate_candidate"] = snapshot.get("requirement_id") in {
                item.get("requirement_id") for item in snapshots
            } and index in dup_requirement_ids
            if rule_results["duplicate_candidate"]:
                issue_codes.append("duplicate_candidate")
        else:
            rule_results["structure"] = metrics.metric_testpoint_structure(snapshot)
            rule_results["association"] = metrics.metric_testpoint_association(
                snapshot, valid_requirement_ids, rule_ids_by_req
            )
            rule_results["expected_verifiable"] = metrics.metric_testpoint_expected(snapshot)
            rule_results["duplicate_candidate"] = index in dup_testpoint_indexes
            if rule_results["duplicate_candidate"]:
                issue_codes.append("duplicate_candidate")
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("issues"):
                issue_codes.extend(item["issues"])
        status = metrics.overall_status(
            [item for item in rule_results.values() if isinstance(item, dict) and "status" in item]
        )
        judge_results = None
        if judge_enabled:
            judge_results = _judge_asset_sample(snapshot, chain, calibrated=calibration["calibrated"])
        db.add(
            EvaluationSampleResult(
                run_id=run.id,
                target_ref=(
                    f"{chain}:{snapshot.get('requirement_id') if chain == 'requirement' else snapshot.get('test_point_id')}"
                ),
                target_snapshot=snapshot,
                rule_results=rule_results,
                judge_results=judge_results,
                overall_status=status,
                issue_codes=sorted(set(issue_codes)),
            )
        )
        run.completed_samples = index + 1
        if status == "failed":
            run.failed_samples = (run.failed_samples or 0) + 1
        elif status == "skipped":
            run.skipped_samples = (run.skipped_samples or 0) + 1
        db.commit()

    results = db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run.id).all()
    payloads = [{**(item.rule_results or {})} for item in results]
    produced_codes = sorted(
        {code for payload in payloads for code in payload.keys() if isinstance(payload.get(code), dict)}
    )
    run.metric_summary = _metric_summary(payloads, len(snapshots), produced_codes)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


# ================================================================ docs/plans/29 阶段 3：LLM 评审校准

def judge_calibration_status(db: Session) -> dict:
    """校准门禁：抽样任务上的人工复核结论覆盖度。≥20 条才认为评审器可用。"""
    rows = (
        db.query(EvaluationSampleResult)
        .join(EvaluationRun, EvaluationRun.id == EvaluationSampleResult.run_id)
        .filter(
            EvaluationRun.source_type == "sampling",
            EvaluationSampleResult.human_review_status.isnot(None),
        )
        .all()
    )
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.human_review_status] = counts.get(row.human_review_status, 0) + 1
    reviewed = len(rows)
    return {
        "reviewed": reviewed,
        "target": JUDGE_CALIBRATION_TARGET,
        "calibrated": reviewed >= JUDGE_CALIBRATION_TARGET,
        "counts": counts,
        "note": (
            "评审器已校准，可进入汇总"
            if reviewed >= JUDGE_CALIBRATION_TARGET
            else f"校准样本 {reviewed}/{JUDGE_CALIBRATION_TARGET}，评审结果仅作筛查、不进入汇总"
        ),
    }


def _judge_asset_sample(snapshot: dict, chain: str, *, calibrated: bool) -> dict:
    """需求/测试点链 LLM 评审：带逐字引用校验；未校准只标记筛查。"""
    if not calibrated:
        return {"status": "uncalibrated", "findings": [], "note": "评审器未校准，结果仅作筛查、不进入汇总"}
    target_text = json.dumps(snapshot, ensure_ascii=False)
    system, user = evaluation_judge_asset_prompt(chain, target_text)
    try:
        result, _ = call_structured(
            system,
            user,
            EvaluationJudgeResult,
            operation_id=f"evaluation_judge_asset:{chain}:{sha256(user)[:12]}",
            task_type="evaluation_judge_asset",
        )
    except (LLMUnavailableError, LLMGenerationError):
        return {"status": "unavailable", "findings": []}
    findings = []
    for finding in result.findings:
        quote = (finding.quote or "").strip()
        if _quote_in_text(quote, target_text):
            findings.append({"issue": finding.issue, "severity": finding.severity, "quote": quote})
    return {"status": "ok", "findings": findings}


# ================================================================ docs/plans/29 阶段 4：缺陷回灌与回归约束

def create_regression(db: Session, payload) -> tuple[dict | None, str | None]:
    if payload.project_id and db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    if not (payload.note or "").strip():
        return None, "回归约束需填写具体内容（note）"
    row = RegressionConstraint(
        project_id=payload.project_id,
        document_id=payload.document_id,
        chain=payload.chain,
        kind=payload.kind,
        note=payload.note.strip(),
        evidence_quote=(payload.evidence_quote or "").strip(),
        status="draft",
        last_check_status="pending",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _regression_brief(row), None


def _regression_brief(row) -> dict:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "document_id": row.document_id,
        "chain": row.chain,
        "kind": row.kind,
        "note": row.note,
        "evidence_quote": row.evidence_quote,
        "status": row.status,
        "last_check_status": row.last_check_status,
        "last_checked_at": row.last_checked_at,
        "created_at": row.created_at,
    }


def list_regressions(db: Session, project_id: int | None = None) -> list[dict]:
    query = db.query(RegressionConstraint)
    if project_id is not None:
        query = query.filter(RegressionConstraint.project_id == project_id)
    return [_regression_brief(row) for row in query.order_by(RegressionConstraint.id.desc()).limit(200).all()]


def set_regression_status(db: Session, constraint_id: int, status: str) -> dict | None:
    row = db.get(RegressionConstraint, constraint_id)
    if row is None:
        return None
    row.status = status
    db.commit()
    db.refresh(row)
    return _regression_brief(row)


def regression_summary(db: Session, project_id: int | None = None) -> dict:
    """只读汇总：各状态回归约束数量（report/GET 不得触发写操作）。"""
    query = db.query(RegressionConstraint)
    if project_id is not None:
        query = query.filter(RegressionConstraint.project_id == project_id)
    rows = query.all()
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.last_check_status] = counts.get(row.last_check_status, 0) + 1
    return {
        "total": len(rows),
        "confirmed": sum(1 for row in rows if row.status == "confirmed"),
        "draft": sum(1 for row in rows if row.status == "draft"),
        "dismissed": sum(1 for row in rows if row.status == "dismissed"),
        "last_status": counts,
    }


def check_regressions(db: Session, project_id: int | None = None) -> dict:
    """对 confirmed 约束执行确定性命中检查（只提示，不改资产）。"""
    query = db.query(RegressionConstraint).filter(RegressionConstraint.status == "confirmed")
    if project_id is not None:
        query = query.filter(RegressionConstraint.project_id == project_id)
    constraints = query.all()
    checked = 0
    for row in constraints:
        result = _check_one(db, row)
        row.last_check_status = result
        row.last_checked_at = datetime.utcnow()
        checked += 1
    if checked:
        db.commit()
    return {
        "checked": checked,
        "failed": sum(1 for row in constraints if row.last_check_status == "failed"),
        "passed": sum(1 for row in constraints if row.last_check_status == "passed"),
        "skipped": sum(1 for row in constraints if row.last_check_status == "skipped"),
    }


def _check_one(db: Session, row) -> str:
    try:
        if row.kind == "must_be_traceable":
            ok = (
                db.query(Requirement)
                .filter(
                    Requirement.project_id == row.project_id,
                    Requirement.deleted_at.is_(None),
                    Requirement.stale.is_(False),
                    Requirement.document_version_id.isnot(None),
                )
                .count()
                > 0
            )
            return "passed" if ok else "failed"
        if row.kind == "must_be_testable":
            ok = (
                db.query(TestPoint)
                .filter(
                    TestPoint.project_id == row.project_id,
                    TestPoint.deleted_at.is_(None),
                    TestPoint.stale.is_(False),
                    TestPoint.expected_behavior.isnot(None),
                    TestPoint.expected_behavior != "",
                )
                .count()
                > 0
            )
            return "passed" if ok else "failed"
        pattern = re.sub(r"\s+", "", row.note)
        texts: list[str] = []
        if row.chain == "requirement":
            texts = [
                f"{item.title} {item.description or ''}"
                for item in db.query(Requirement)
                .filter(
                    Requirement.project_id == row.project_id,
                    Requirement.deleted_at.is_(None),
                    Requirement.stale.is_(False),
                )
                .limit(2000)
                .all()
            ]
        else:
            texts = [
                f"{item.title} {item.description or ''}"
                for item in db.query(TestPoint)
                .filter(
                    TestPoint.project_id == row.project_id,
                    TestPoint.deleted_at.is_(None),
                    TestPoint.stale.is_(False),
                )
                .limit(2000)
                .all()
            ]
        corpus = re.sub(r"\s+", "", " ".join(texts))
        present = bool(pattern) and pattern in corpus
        if row.kind == "must_include":
            return "passed" if present else "failed"
        if row.kind == "must_not":
            return "failed" if present else "passed"
        return "skipped"
    except Exception:  # noqa: BLE001
        return "skipped"


def _guarded_execute(db: Session, run_id: int) -> None:
    """执行评测并保证失败兜底：任何异常都落到 failed 状态，不会卡 running。"""
    run = db.get(EvaluationRun, run_id)
    if run is None:
        return
    try:
        _execute_samples(db, run)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        run = db.get(EvaluationRun, run_id)
        if run is not None:
            run.status = "failed"
            run.error_message = str(exc)[:500]
            run.finished_at = datetime.utcnow()
            db.commit()


def run_evaluation(run_id: int) -> None:
    db = SessionLocal()
    try:
        _guarded_execute(db, run_id)
    finally:
        db.close()


def execute_run(db: Session, run_id: int, *, wait: bool = False) -> tuple[dict, int]:
    _restore_stale_running(db)
    if db.get(EvaluationRun, run_id) is None:
        return {"ok": False, "error": "评测任务不存在"}, 404

    # B1 原子抢占：只有 pending/failed 能抢到 running，避免并发重复执行
    claimed = db.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == run_id, EvaluationRun.status.in_(("pending", "failed")))
        .values(
            status="running",
            started_at=datetime.utcnow(),
            error_message="",
            completed_samples=0,
            failed_samples=0,
            skipped_samples=0,
        )
    )
    db.commit()
    if claimed.rowcount == 0:
        current = db.get(EvaluationRun, run_id)
        if current is not None:
            if current.status == "running":
                return {"ok": False, "error": "任务正在执行中，请勿重复启动", "run_id": run_id}, 409
            if current.status == "completed":
                return {"ok": False, "error": "任务已完成；重跑请新建任务", "run_id": run_id}, 409
        return {"ok": False, "error": "任务状态不允许执行", "run_id": run_id}, 409

    # B2 重跑清空旧样本，避免指标分母被灌水
    db.query(EvaluationSampleResult).filter(EvaluationSampleResult.run_id == run_id).delete(
        synchronize_session=False
    )
    db.commit()

    if wait:
        _guarded_execute(db, run_id)
        final = db.get(EvaluationRun, run_id)
        if final is not None and final.status == "failed":
            return {
                "ok": False,
                "error": final.error_message or "评测执行失败",
                "run_id": run_id,
                "status": "failed",
            }, 500
        return {"ok": True, "run_id": run_id, "status": "completed"}, 200

    threading.Thread(target=run_evaluation, args=(run_id,), daemon=True).start()
    return {"ok": True, "run_id": run_id, "status": "running"}, 200


# ---------------------------------------------------------------- docs/plans/17 阶段三：人工金标数据集


def _dataset_brief(dataset: EvaluationDataset) -> dict:
    return {
        "id": dataset.id,
        "project_id": dataset.project_id,
        "name": dataset.name,
        "description": dataset.description or "",
        "target_type": dataset.target_type,
        "version": dataset.version,
        "status": dataset.status,
        "created_at": dataset.created_at,
    }


def create_dataset(db: Session, payload: EvaluationDatasetIn) -> tuple[EvaluationDataset | None, str | None]:
    """把人工审核通过/确认过的用例快照存为金标数据集（人工金标 = is_verified）。

    P1-02：只有本项目「审核通过（approved）」且未删除、未失效的用例可进入金标；
    任一用例不合格即整批拒绝，不静默丢弃后创建看似成功的金标集。
    """
    if db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    case_type = _case_type_filter(payload.target_type)
    approved_ids = {
        row[0]
        for row in db.query(TestCase.id)
        .filter(
            TestCase.project_id == payload.project_id,
            TestCase.case_type == case_type,
            TestCase.id.in_(set(payload.case_ids)),
            TestCase.status == "approved",
            TestCase.deleted_at.is_(None),
            TestCase.stale.is_(False),
        )
        .all()
    }
    invalid = [case_id for case_id in dict.fromkeys(payload.case_ids) if case_id not in approved_ids]
    if invalid:
        return None, (
            "以下用例不可作为金标（仅限本项目已审核通过、未删除、未失效的用例）："
            + ", ".join(str(case_id) for case_id in invalid[:10])
        )
    if not approved_ids:
        label = "接口" if payload.target_type == "api_testcase" else "功能"
        return None, f"没有匹配的可作为金标的{label}用例"
    cases = (
        db.query(TestCase)
        .filter(TestCase.id.in_(approved_ids))
        .order_by(TestCase.id)
        .limit(max(1, min(payload.sample_limit, 500)))
        .all()
    )
    spec_id_by_point: dict[int, int] = {}
    if payload.target_type == "api_testcase":
        point_ids = {case.test_point_id for case in cases if case.test_point_id is not None}
        if point_ids:
            spec_id_by_point = {
                point.id: point.api_spec_id
                for point in db.query(TestPoint).filter(TestPoint.id.in_(point_ids)).all()
                if point.api_spec_id is not None
            }
    dataset = EvaluationDataset(
        project_id=payload.project_id,
        name=payload.name or f"金标集-{datetime.utcnow().isoformat(timespec='seconds')}",
        description=payload.description,
        target_type=payload.target_type,
        version=1,
        status="active",
    )
    db.add(dataset)
    db.flush()
    for case in cases:
        db.add(
            EvaluationDatasetSample(
                dataset_id=dataset.id,
                sample_key=f"case:{case.id}",
                requirement_id=case.requirement_id,
                test_point_id=case.test_point_id,
                reference_case_snapshot=_case_snapshot(case, spec_id_by_point.get(case.test_point_id)),
                source_type="manual",
                is_verified=True,
            )
        )
    db.commit()
    db.refresh(dataset)
    return dataset, None


def list_datasets(db: Session, project_id: int | None = None, target_type: str | None = None) -> list[dict]:
    query = db.query(EvaluationDataset)
    if project_id:
        query = query.filter(EvaluationDataset.project_id == project_id)
    if target_type:
        query = query.filter(EvaluationDataset.target_type == target_type)
    datasets = query.order_by(EvaluationDataset.id.desc()).limit(500).all()
    counts: dict[int, int] = {}
    if datasets:
        from sqlalchemy import func

        counts = dict(
            db.query(EvaluationDatasetSample.dataset_id, func.count(EvaluationDatasetSample.id))
            .filter(
                EvaluationDatasetSample.dataset_id.in_([dataset.id for dataset in datasets]),
                EvaluationDatasetSample.deleted_at.is_(None),
            )
            .group_by(EvaluationDatasetSample.dataset_id)
            .all()
        )
    items = []
    for dataset in datasets:
        brief = _dataset_brief(dataset)
        brief["sample_count"] = counts.get(dataset.id, 0)
        items.append(brief)
    return items


def get_dataset(db: Session, dataset_id: int) -> dict | None:
    dataset = db.get(EvaluationDataset, dataset_id)
    if dataset is None:
        return None
    samples = (
        db.query(EvaluationDatasetSample)
        .filter(EvaluationDatasetSample.dataset_id == dataset_id, EvaluationDatasetSample.deleted_at.is_(None))
        .order_by(EvaluationDatasetSample.id)
        .all()
    )
    brief = _dataset_brief(dataset)
    brief["samples"] = [
        {
            "id": sample.id,
            "sample_key": sample.sample_key,
            "requirement_id": sample.requirement_id,
            "test_point_id": sample.test_point_id,
            "is_verified": sample.is_verified,
            "reference_case_snapshot": sample.reference_case_snapshot or {},
        }
        for sample in samples
    ]
    return brief
