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

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from app.core.cache import sha256
from app.evaluation.api_fields import public_snapshot
from app.evaluation.golden import GoldenMatch, frozen_reference_error, match_datasets, original_id
from app.core.db import SessionLocal, commit_with_retry
from app.core.llm_client import LLMGenerationError, LLMUnavailableError, call_structured, llm_signature
from app.core.project_assets import validate_project_ref
from app.core.prompt import evaluation_judge_asset_prompt, evaluation_judge_prompt
from app.evaluation import metrics
from app.evaluation.context import EVALUATOR_VERSION, freeze_context, execution_context, spec_map, rule_map, snapshot_ref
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


def filter_project(query, model, project_id):
    if project_id == -1:
        return query.filter(model.project_id.is_(None))
    if project_id:
        return query.filter(model.project_id == project_id)
    return query


def blind_pending(row) -> bool:
    return bool((row.target_snapshot or {}).get("blind") and not row.human_review_status)


def blind_pending_condition():
    sample = EvaluationSampleResult
    return and_(
        func.coalesce(sample.target_snapshot["blind"].as_boolean(), False).is_(True),
        func.coalesce(sample.human_review_status, "") == "",
    )


def blind_placeholder() -> dict:
    return {"chain": "requirement", "sample_kind": "blind", "blind": True}


def pending_sample_condition():
    """用于关联 EvaluationRun 的查询。每周抽检要求逐条人工核实，即使自动检查通过。"""
    sample = EvaluationSampleResult
    return or_(
        sample.human_review_status == "needs_info",
        and_(
            or_(sample.human_review_status.is_(None), sample.human_review_status == ""),
            or_(
                EvaluationRun.source_type == "sampling",
                sample.target_snapshot["blind"].as_boolean().is_(True),
                sample.overall_status.in_(("failed", "needs_review")),
                func.json_array_length(sample.judge_results, "$.findings") > 0,
                sample.judge_results["status"].as_string() == "invalid_evidence",
            )
        ),
    )


def sample_needs_review(row, *, sampling=False) -> bool:
    judge = row.judge_results or {}
    signaled = row.overall_status in ("failed", "needs_review") or bool(judge.get("findings")) or judge.get("status") == "invalid_evidence"
    return row.human_review_status == "needs_info" or (not row.human_review_status and (sampling or signaled or blind_pending(row)))


def review_summary(rows, *, sampling=False) -> dict:
    return {
        "pending": sum(sample_needs_review(row, sampling=sampling) for row in rows),
        # 依据标注是来源信息，不把它计作规则失败或强制待办。
        "unreviewed_unknown": sum(
            not row.human_review_status and not blind_pending(row) and (row.target_snapshot or {}).get("reasoning_type") == "unknown"
            for row in rows
        ),
        "reviewed": sum(bool(row.human_review_status) for row in rows),
        "confirmed_issues": sum(row.human_review_status in ("confirmed_issue", "missed_report") for row in rows),
        "confirmed_clean": sum(row.human_review_status in ("confirmed_clean", "misreport", "approved") for row in rows),
        "needs_info": sum(row.human_review_status == "needs_info" for row in rows),
        "ai_signals": sum(bool((row.judge_results or {}).get("findings")) for row in rows if not blind_pending(row)),
    }


def _restore_stale_running(db: Session) -> None:
    cutoff = datetime.utcnow() - timedelta(minutes=STALE_RUNNING_CUTOFF_MINUTES)

    def _apply(session: Session) -> list[EvaluationRun]:
        stale = (
            session.query(EvaluationRun)
            .filter(EvaluationRun.status == "running", EvaluationRun.started_at < cutoff)
            .all()
        )
        for run in stale:
            run.status = "failed"
            run.error_message = "评测超时或进程中断"
            run.finished_at = datetime.utcnow()
        return stale

    stale = _apply(db)
    if stale:
        # docs/plans/56 P0：lock 重试必须重放状态变更（rollback 会撤销修改，裸重试会提交空事务）
        commit_with_retry(db, reapply=_apply)


def _case_snapshot(case: TestCase, api_spec_id: int | None = None, point_meta: dict | None = None) -> dict:
    """docs/plans/17 阶段三：快照保留证据、规则关联、断言；API 用例保留请求与契约引用。

    P1-02：额外记录来源用例 ID、版本号、项目、用例类型与审核状态，
    保证金标样本可追溯（复用 JSON 快照，无数据迁移）。
    docs/plans/55：补充 test_point_source / api_document_id / operation_id 来源字段
    （接口来源分层评测依据；旧 run 快照无这些键，前端按缺失兼容展示）。
    """
    meta = point_meta or {}
    return {
        "case_id": case.id,
        "name": case.name,
        "case_type": case.case_type,
        "project_id": case.project_id,
        "version": case.version,
        "review_status": case.status,
        "reasoning_type": case.reasoning_type or "",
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
        "test_point_source": meta.get("source") or "",
        "api_document_id": meta.get("document_id"),
        "operation_id": meta.get("operation_id"),
    }


def _point_meta_by_id(db: Session, point_ids: set[int]) -> dict[int, dict]:
    """docs/plans/55：测试点来源元数据（source/api_spec_id/document_id/operation_id）一次查询。"""
    if not point_ids:
        return {}
    points = (
        db.query(TestPoint)
        .filter(
            TestPoint.id.in_(point_ids),
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
        )
        .all()
    )
    spec_ids = {point.api_spec_id for point in points if point.api_spec_id}
    specs = {spec.id: spec for spec in db.query(ApiSpec).filter(ApiSpec.id.in_(spec_ids)).all()} if spec_ids else {}
    meta: dict[int, dict] = {}
    for point in points:
        item = {"source": point.source or ""}
        if point.api_spec_id and point.api_spec_id in specs:
            spec = specs[point.api_spec_id]
            item["api_spec_id"] = spec.id
            item["document_id"] = spec.document_id
            item["operation_id"] = spec.operation_id
        meta[point.id] = item
    return meta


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


def _document_id(ref: str | None) -> int | None:
    """允许既有数字、doc:N 和 document:N。拒绝串用其他来源和 SQLite 整数溢出。"""
    match = re.fullmatch(r"(?:(?:doc|document):)?([1-9][0-9]{0,18})", ref or "")
    if match and int(match[1]) <= 2**63 - 1:
        return int(match[1])
    return None


def _asset_scope(db: Session, payload: EvaluationRunIn, *, browse=False):
    is_requirement = payload.target_type == "requirement"
    model = Requirement if is_requirement else TestPoint
    query = db.query(model).filter(
        model.project_id == payload.project_id,
        model.deleted_at.is_(None),
        model.stale.is_(False),
    )
    if browse and payload.source_type == "manual_selection":
        return query, None
    if payload.source_type == "manual_selection":
        if not payload.case_ids:
            return None, "手动选择至少需要一条目标"
        query = query.filter(model.id.in_(payload.case_ids))
    elif payload.source_type == "document":
        document_id = _document_id(payload.source_ref)
        if document_id is None:
            return None, "document 来源需要有效文档编号"
        document = db.get(Document, document_id)
        if document is None:
            return None, "文档不存在"
        # N1-2：文档必须属于当前项目且未软删除；禁止跨项目/已删文档取样（也不允许回退到未归属资产）。
        if document.deleted_at is not None or document.project_id != payload.project_id:
            return None, "文档不存在或不属于当前项目"
        if is_requirement:
            query = query.filter(model.document_id == document_id)
        else:
            # 按当前项目、该文档、有效（未删除/未失效）需求确定测试点范围；
            # 需求为空时内连接返回空集，
            # 绝不把未归属测试点纳入；历史 RequirementTestPoint 仅为审计表，不作为范围依据。
            query = query.join(Requirement, TestPoint.requirement_id == Requirement.id).filter(
                Requirement.project_id == payload.project_id,
                Requirement.document_id == document_id,
                Requirement.deleted_at.is_(None),
                Requirement.stale.is_(False),
            )
    elif payload.source_type == "requirement":
        if is_requirement:
            return None, "需求链不支持按需求过滤（请用 document 或手动选择）"
        try:
            requirement_id = int(str(payload.source_ref or "").split(":")[-1])
            if not 0 < requirement_id <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return None, "requirement 来源需要有效需求编号"
        if not db.query(Requirement.id).filter(
            Requirement.id == requirement_id, Requirement.project_id == payload.project_id,
            Requirement.deleted_at.is_(None), Requirement.stale.is_(False)
        ).first():
            return None, "需求不存在"
        query = query.filter(model.requirement_id == requirement_id)
    elif payload.source_type == "generation_batch":
        if is_requirement:
            return None, "需求链不支持按生成批次过滤（需求无批次概念）"
        try:
            batch_id = int(str(payload.source_ref or "").split(":")[-1])
            if not 0 < batch_id <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return None, "generation_batch 来源需要有效批次编号"
        query = query.filter(model.batch_id == batch_id)
    elif payload.source_type == "dataset":
        return None, "需求/测试点链的金标数据集对照将在后续阶段支持"
    else:
        # 专用流程自行确定样本，通用创建入口不能把未知来源解释为全项目。
        return None, "通用评测创建不支持该来源，请使用对应的自动评测或抽样流程"
    return query, None


def _take_targets(query, model, payload):
    """显式选择切换到精确模式，核对选择和归属后一次性提交。"""
    if payload.exact_selection:
        ids = set(payload.case_ids)
        if not ids or len(ids) > payload.sample_limit:
            return [], "请选取至少一条对象，且不要超过本次上限", 0, False
        query = query.filter(model.id.in_(ids))
        items = query.order_by(model.id).all()
        if len(items) != len(ids):
            return [], "所选对象已失效或不属于当前范围，请刷新后重新选择", 0, False
        return items, None, len(items), False
    total = query.count()
    items = query.order_by(model.id).limit(payload.sample_limit).all()
    return items, None, total, len(items) < total


def _resolve_asset_targets(db: Session, payload: EvaluationRunIn):
    query, error = _asset_scope(db, payload)
    if error:
        return [], error, 0, False
    return _take_targets(query, Requirement if payload.target_type == "requirement" else TestPoint, payload)


def _case_type_filter(target_type: str) -> str:
    return "api" if target_type == "api_testcase" else "functional"


def _resolve_dataset_targets(db: Session, payload: EvaluationRunIn, dataset: EvaluationDataset):
    match = match_datasets(db, [dataset])[dataset.id]
    if match.error:
        message = match.error
        if match.unmatched:
            # 只解释歧义，绝不按名称或测试点选择替代品。
            ambiguous = db.query(TestCase.test_point_id).filter(
                TestCase.project_id == payload.project_id,
                TestCase.case_type == _case_type_filter(payload.target_type),
                TestCase.test_point_id.in_({s.test_point_id for s in match.unmatched if s.test_point_id}),
                TestCase.deleted_at.is_(None), TestCase.stale.is_(False),
            ).group_by(TestCase.test_point_id).having(func.count(TestCase.id) > 1).first()
            if ambiguous:
                message += " 同一测试点下的用例关联不唯一，无法据此替代原用例。"
        return [], message, 0, False, None
    ids = sorted(match.pairs)[:max(1, min(payload.sample_limit, 500))]
    cases = db.query(TestCase).filter(TestCase.id.in_(ids)).order_by(TestCase.id).all()
    meta = {
        "reference_map": {str(cid): match.pairs[cid].id for cid in ids},
        "dataset_samples": len(match.samples),
        "matched": len(ids),
        "unmatched": [s.id for s in match.unmatched],
        "unmatched_labels": [
            f"用例 {original_id(s)}" if original_id(s) else f"金标样本 {s.id}"
            for s in match.unmatched
        ],
    }
    return cases, None, len(match.pairs), len(ids) < len(match.pairs), meta


def _case_scope(db: Session, payload: EvaluationRunIn, *, browse=False):
    case_type = _case_type_filter(payload.target_type)
    query = db.query(TestCase).filter(
        TestCase.project_id == payload.project_id,
        TestCase.case_type == case_type,
        TestCase.deleted_at.is_(None),
        TestCase.stale.is_(False),
    )
    if browse and payload.source_type == "manual_selection":
        return query, None
    if payload.source_type == "document":
        document_id = _document_id(payload.source_ref)
        if document_id is None:
            return None, "document 来源需要有效文档编号"
        # 两条生成链都依赖测试点。先用 SQL 限定有效归属，再按用例 ID 截取样本。
        query = query.join(TestPoint, TestCase.test_point_id == TestPoint.id).filter(
            TestPoint.project_id == payload.project_id,
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
        )
        if case_type == "functional":
            query = query.join(Requirement, TestPoint.requirement_id == Requirement.id).filter(
                TestCase.requirement_id == Requirement.id,
                Requirement.project_id == payload.project_id,
                Requirement.deleted_at.is_(None),
                Requirement.stale.is_(False),
            ).join(Document, Requirement.document_id == Document.id)
        else:
            # 接口用例按接口定义所属文档追溯，不要求一定关联需求。
            query = query.join(ApiSpec, TestPoint.api_spec_id == ApiSpec.id).join(
                Document, ApiSpec.document_id == Document.id
            )
        query = query.filter(
            Document.id == document_id,
            Document.project_id == payload.project_id,
            Document.deleted_at.is_(None),
        )
    elif payload.source_type == "generation_batch":
        try:
            batch_id = int(str(payload.source_ref or "").split(":")[-1])
            if not 0 < batch_id <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return None, "generation_batch 来源需要有效批次编号"
        query = query.filter(TestCase.batch_id == batch_id)
    elif payload.source_type == "requirement":
        try:
            requirement_id = int(str(payload.source_ref or "").split(":")[-1])
            if not 0 < requirement_id <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return None, "requirement 来源需要有效需求编号"
        if not db.query(Requirement.id).filter(
            Requirement.id == requirement_id, Requirement.project_id == payload.project_id,
            Requirement.deleted_at.is_(None), Requirement.stale.is_(False)
        ).first():
            return None, "需求不存在"
        query = query.filter(TestCase.requirement_id == requirement_id)
    elif payload.source_type == "manual_selection":
        if not payload.case_ids:
            return None, "手动选择至少需要一条用例"
        query = query.filter(TestCase.id.in_(payload.case_ids))
    else:
        return None, "通用评测创建不支持该来源，请使用对应的自动评测或抽样流程"
    return query, None


_OBJECT_NUMBER = re.compile(
    r"(?:(样本|用例|需求|测试点|任务|评测|报告|sample|case|testcase|requirement|testpoint)"
    r"(?=\s|编号|号|[#＃:：]))?\s*(?:编号|号)?\s*([#＃:：]?)\s*([0-9０-９]+)", re.I,
)
_NUMBER_TYPES = {
    "样本": "sample", "用例": "case", "需求": "requirement", "测试点": "testpoint", "testcase": "case",
    "任务": "run", "评测": "run", "报告": "run",
}


def _object_number(term: str):
    match = _OBJECT_NUMBER.fullmatch(term)
    if not match:
        return None
    label = (match[1] or "").lower()
    value = int(match[3]) if len(match[3]) <= 19 else 0
    return _NUMBER_TYPES.get(label, label), value if 0 < value < 2**63 else 0, match[2] in ("#", "＃")


def filter_sample_keyword(query, keyword: str):
    """直接输数字查原件和样本，带对象名可缩小范围。旧 #编号仅查样本。"""
    sample = EvaluationSampleResult
    term = keyword.strip()
    if not term:
        return query
    parsed = _object_number(term)
    if parsed:
        kind, number, legacy = parsed
        if not number or kind == "run":
            return query.filter(False)
        if kind == "sample" or (not kind and legacy):
            return query.filter(sample.id == number)
        refs = [f"{prefix}:{number}" for prefix in ([kind] if kind else ("case", "requirement", "testpoint"))]
        original = and_(~blind_pending_condition(), sample.target_ref.in_(refs))
        return query.filter(original if kind else or_(sample.id == number, original))
    snapshot = sample.target_snapshot
    title = func.coalesce(snapshot["name"].as_string(), snapshot["title"].as_string(), "")
    return query.filter(~blind_pending_condition(), title.icontains(term, autoescape=True))


def search_title(query, model, title, keyword: str):
    """数字、带说明的编号和旧链接精确匹配。标题中 % 和 _ 视为文字。"""
    term = keyword.strip()
    if not term:
        return query
    parsed = _object_number(term)
    if parsed:
        kind, number, _ = parsed
        if not number or (kind and kind != {
            EvaluationRun: "run", TestCase: "case", TestPoint: "testpoint", Requirement: "requirement",
        }.get(model)):
            return query.filter(False)
        return query.filter(model.id == number)
    return query.filter(title.icontains(term, autoescape=True))


def list_candidates(db, payload, *, q, priority, approved_only, page, size, shuffle):
    """使用执行入口的有效范围，只返回挑选所需的字段。"""
    validate_project_ref(db, payload.project_id)
    if payload.target_type in ("requirement", "testpoint"):
        model = Requirement if payload.target_type == "requirement" else TestPoint
        title, level, status = model.title, model.priority, model.review_status
        query, error = _asset_scope(db, payload, browse=True)
    else:
        model = TestCase
        title, level, status = TestCase.name, TestCase.level, TestCase.status
        query, error = _case_scope(db, payload, browse=True)
    if error:
        return None, error
    query = search_title(query, model, title, q)
    if priority:
        query = query.filter(level == priority)
    if approved_only:
        query = query.filter(status == "approved")
    query = query.with_entities(model.id, title, level, status)
    total = query.count()
    if shuffle:
        page = 1
        query = query.order_by(func.random())
    else:
        query = query.order_by(model.id).offset((page - 1) * size)
    items = [{"id": key, "title": label, "priority": priority, "status": review}
             for key, label, priority, review in query.limit(size).all()]
    return {"total": total, "page": page, "size": size, "items": items}, None


def _resolve_cases(db: Session, payload: EvaluationRunIn):
    """返回 (cases, error, scope_total, truncated, dataset_meta)。"""
    case_type = _case_type_filter(payload.target_type)
    if payload.source_type == "dataset":
        # docs/plans/17 阶段三：金标数据集来源；docs/plans/52 D2：按用例身份关联参考
        # P1-03：后端强制校验数据集项目/类型与评测任务一致，混入其他项目资产时明确报错
        try:
            dataset_id = int(str(payload.source_ref or "").split(":")[-1])
            if not 0 < dataset_id <= 2**63 - 1:
                raise ValueError
        except (ValueError, IndexError):
            return [], "dataset 来源需要有效数据集编号", 0, False, None
        dataset = db.get(EvaluationDataset, dataset_id)
        if dataset is None:
            return [], "数据集不存在", 0, False, None
        if dataset.project_id != payload.project_id:
            return [], "数据集不属于当前项目，禁止跨项目引用", 0, False, None
        if dataset.target_type != payload.target_type:
            return [], f"数据集类型（{dataset.target_type}）与评测类型（{payload.target_type}）不一致，禁止引用", 0, False, None
        return _resolve_dataset_targets(db, payload, dataset)
    query, error = _case_scope(db, payload)
    if error:
        return [], error, 0, False, None
    return (*_take_targets(query, TestCase, payload), None)


def create_run(db: Session, payload: EvaluationRunIn) -> tuple[EvaluationRun | None, str | None]:
    _restore_stale_running(db)
    if db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    validate_project_ref(db, payload.project_id)
    if payload.exact_selection and (
        payload.source_type == "dataset" or not payload.case_ids
        or len(set(payload.case_ids)) != len(payload.case_ids)
        or len(payload.case_ids) > payload.sample_limit
        or any(i <= 0 or i > 2**63 - 1 for i in payload.case_ids)
    ):
        return None, "请重新选择有效对象，且不要超过本次上限"
    if payload.target_type in ("requirement", "testpoint"):
        return _create_asset_run(db, payload)
    # docs/plans/56：接口评测追溯拆三维度——旧请求 traceability 归一化转换为三新指标（历史兼容）
    if payload.target_type == "api_testcase" and "traceability" in payload.metrics:
        metrics = dict(payload.metrics)
        legacy = bool(metrics["traceability"])
        metrics.setdefault("contract_source", legacy)
        metrics.setdefault("document_source", legacy)
        metrics.setdefault("business_association", legacy)
        payload.metrics = metrics
    # docs/plans/17 阶段三：指标白名单按用例类型校验（API 评测需契约类指标；金标对照 reference_match 始终有效）
    allowed = (API_METRICS if payload.target_type == "api_testcase" else RULE_METRICS) + ("reference_match",)
    if not any(payload.metrics.get(code) for code in allowed):
        return None, "至少开启一项该类型的评测指标"
    cases, error, scope_total, truncated, dataset_meta = _resolve_cases(db, payload)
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
    if payload.source_type == "manual_selection" and not payload.exact_selection:
        # docs/plans/52 D3：非法 id 校验必须针对「截断前的全部有效候选」，不能把被上限截断的合法用例误报为非法
        case_type = _case_type_filter(payload.target_type)
        valid_ids = {
            row[0]
            for row in db.query(TestCase.id)
            .filter(
                TestCase.id.in_(payload.case_ids),
                TestCase.project_id == payload.project_id,
                TestCase.case_type == case_type,
                TestCase.deleted_at.is_(None),
                TestCase.stale.is_(False),
            )
            .all()
        }
        invalid = [case_id for case_id in dict.fromkeys(payload.case_ids) if case_id not in valid_ids]
        if invalid:
            return None, f"用例不属于该项目或类型不符：{invalid[:5]}"
    # 用例快照来源元数据：测试点来源 + 契约/文档引用（docs/plans/55 接口来源分层评测）
    point_ids = {case.test_point_id for case in cases if case.test_point_id is not None}
    point_meta_by_id = _point_meta_by_id(db, point_ids)
    config_snapshot = {
        "metrics": payload.metrics,
        "judge": payload.judge or {"enabled": False},
        "sample_limit": payload.sample_limit,
    }
    if dataset_meta:
        config_snapshot["reference_map"] = dataset_meta["reference_map"]
        config_snapshot["dataset_scope"] = {
            "dataset_samples": dataset_meta["dataset_samples"],
            "matched": dataset_meta["matched"],
            "unmatched": dataset_meta["unmatched"],
            "unmatched_labels": dataset_meta["unmatched_labels"],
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
        config_snapshot=config_snapshot,
        target_snapshot=[
            _case_snapshot(case, (point_meta_by_id.get(case.test_point_id) or {}).get("api_spec_id"), point_meta_by_id.get(case.test_point_id))
            for case in cases
        ],
        total_samples=len(cases),
        scope_total=scope_total,
        scope_truncated=truncated,
        calibration_eligible=bool(payload.calibration_eligible),
    )
    freeze_context(db, run)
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
    items, error, scope_total, truncated = _resolve_asset_targets(db, payload)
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
        config_snapshot={"metrics": metrics_config, "judge": {"enabled": False}, "sample_limit": payload.sample_limit},
        target_snapshot=snapshots,
        total_samples=len(items),
        scope_total=scope_total,
        scope_truncated=truncated,
    )
    freeze_context(db, run)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run, None


def _rule_status(rule_results: dict) -> str:
    """包括重复候选在内的规则结论和报告、待办使用相同口径。"""
    observed = []
    for key, item in rule_results.items():
        if key == "duplicate_candidate" and isinstance(item, bool):
            # 未命中重复只是补充信号，不能让其余指标全部跳过的样本变成通过。
            if item:
                observed.append({"status": "needs_review"})
            continue
        if not isinstance(item, dict) or item.get("status") not in (
            "passed", "failed", "needs_review", "skipped", "not_applicable",
        ):
            item = rule_results[key] = {"status": "needs_review", "issues": ["metric_result_invalid"]}
        observed.append(item)
    return metrics.overall_status(observed)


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
            # docs/plans/55：not_applicable 与 skipped 同口径不进分母，单独计数供前端显示「不适用 N」
            "skipped": sum(1 for result in relevant if result[code]["status"] == "skipped"),
            "not_applicable": sum(1 for result in relevant if result[code]["status"] == "not_applicable"),
        }
    if "expected_verifiability" in summary:
        verifiability = [result["expected_verifiability"] for result in results if "expected_verifiability" in result]
        summary["expected_verifiability"]["passed_count"] = sum(1 for item in verifiability if item["status"] == "passed")
        summary["expected_verifiability"]["vague_count"] = sum("vague_expected_result" in item["issues"] for item in verifiability)
        summary["expected_verifiability"]["conflict_count"] = sum("source_rule_conflict" in item["issues"] for item in verifiability)
        summary["expected_verifiability"]["failed_count"] = sum(1 for item in verifiability if item["status"] == "failed")
    if any("duplicate_candidate" in result for result in results):
        code = "duplicate_detection" if "duplicate_detection" in summary else "duplicate"
        duplicate_count = sum(1 for result in results if result.get("duplicate_candidate"))
        summary.setdefault(code, {}).update(
            {
                "count": duplicate_count,
                "numerator": duplicate_count,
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
    signature = llm_signature()
    try:
        result, _ = call_structured(
            system,
            user,
            EvaluationJudgeResult,
            operation_id=f"evaluation_judge:{sha256(user)[:12]}",
            task_type="evaluation_judge",
        )
    except (LLMUnavailableError, LLMGenerationError):
        return {"status": "unavailable", "findings": [], "signature": signature}
    findings = []
    for finding in result.findings:
        quote = (finding.quote or "").strip()
        if _quote_in_text(quote, target_text, reference_text):
            findings.append({"issue": finding.issue, "severity": finding.severity, "quote": quote})
    return {"status": "invalid_evidence" if result.findings and not findings else "ok", "findings": findings, "rejected_findings": len(result.findings) - len(findings), "signature": signature}


def _dim_enabled(enabled: dict, code: str) -> bool:
    """docs/plans/56：接口追溯三维度分别启停；旧 config 只有 traceability 时按它统一兜底。"""
    if code in enabled:
        return bool(enabled[code])
    legacy = enabled.get("traceability")
    return bool(legacy) if legacy is not None else True


def actionable_issue_codes(row) -> list[str]:
    """docs/plans/56：可执行问题码 = 指标结果中 failed/needs_review 的问题码 + duplicate_candidate
    + 存量 issue_codes 中不属于「本行 not_applicable/skipped 原因」的码。

    兼容旧 run：存量 issue_codes 保留（除非它在同一行的指标结果里明确是不适用/跳过原因——
    这类原因不得作为缺陷进入问题分布/TOP 失败/issue 筛选）；新 run 的 issue_codes 本身已是
    failed/needs_review 口径，结果为幂等并集。不修改任何历史数据。
    """
    failed_codes: set[str] = set()
    codes: list[str] = []
    for code, item in (row.rule_results or {}).items():
        if isinstance(item, bool):
            if item and code == "duplicate_candidate":
                codes.append("duplicate_candidate")
            continue
        if isinstance(item, dict) and item.get("status") in ("failed", "needs_review"):
            failed_codes.update(item.get("issues") or [])
    codes.extend(sorted(failed_codes))
    na_skipped_codes: set[str] = set()
    for code, item in (row.rule_results or {}).items():
        if isinstance(item, dict) and item.get("status") in ("not_applicable", "skipped"):
            na_skipped_codes.update(item.get("issues") or [])
    for code in row.issue_codes or []:
        if code in failed_codes or code not in na_skipped_codes:
            codes.append(code)
    return sorted(set(codes))


def _execute_samples(db: Session, run: EvaluationRun) -> None:
    # 升级前创建、升级后才执行的任务依然使用原证据，比较时按实际执行的规则版本判断。
    if execution_context(run) is not None and run.config_snapshot.get("evaluator_version") != EVALUATOR_VERSION:
        run.config_snapshot = {**run.config_snapshot, "evaluator_version": EVALUATOR_VERSION}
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
        .filter(
            Requirement.project_id == run.project_id,
            Requirement.deleted_at.is_(None),
            Requirement.stale.is_(False),
        )
        .all()
    }
    # docs/plans/56：有效资产统一过滤 deleted_at + stale（测试点同样）
    points = (
        db.query(TestPoint)
        .filter(
            TestPoint.project_id == run.project_id,
            TestPoint.deleted_at.is_(None),
            TestPoint.stale.is_(False),
        )
        .all()
    )
    valid_point_ids = {point.id for point in points}
    point_to_requirement = {point.id: point.requirement_id for point in points}
    # docs/plans/55：接口来源分层评测——测试点来源（rule/schemathesis/llm/requirement）与有效文档集合
    point_source_by_id = {point.id: point.source or "" for point in points}
    valid_document_ids = {
        doc.id
        for doc in db.query(Document)
        .filter(Document.project_id == run.project_id, Document.deleted_at.is_(None))
        .all()
    }

    # API 契约指标所需的 ApiSpec 映射
    specs_map: dict[int, ApiSpec] = {}
    if is_api:
        spec_ids = {snapshot.get("api_spec_id") for snapshot in snapshots if snapshot.get("api_spec_id")}
        specs_map = {spec.id: spec for spec in db.query(ApiSpec).filter(ApiSpec.id.in_(spec_ids)).all()}
    spec_doc_map = {spec.id: spec.document_id for spec in specs_map.values()}

    # 创建时保存的参考答案才是本次基准。旧任务无法验证身份时在执行入口阻止。
    dataset_refs: dict[int, dict] = {}
    frozen = execution_context(run)
    if frozen:
        valid_requirement_ids = set(frozen['valid_requirement_ids'])
        valid_point_ids = set(frozen['valid_point_ids'])
        valid_document_ids = set(frozen['valid_document_ids'])
        point_to_requirement = {int(k):v for k,v in frozen['point_to_requirement'].items()}
        point_source_by_id = {int(k):v for k,v in frozen['point_source_by_id'].items()}
        specs_map = spec_map(frozen)
        spec_doc_map = {spec.id:spec.document_id for spec in specs_map.values()}
        dataset_refs = {int(k):v for k,v in frozen['references'].items()}

    disputed_rule_ids = set((frozen or {}).get("disputed_rule_ids", []))
    duplicate_report = metrics.metric_duplicate(snapshots)
    duplicate_indexes = {group["sample_index"]: group["primary_index"] for group in duplicate_report["groups"]}

    # docs/plans/55：读取阶段结束——LLM 调用期间不得持有长事务；先结束本次读事务
    db.commit()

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
            # docs/plans/55：追溯拆为契约来源/文档来源/业务需求关联三维度；
            # 契约/fuzz 用例无业务需求关联 → not_applicable（不进失败、不进分母）
            # docs/plans/56：三维度按各自开关分别启用（旧 traceability 配置统一兜底）
            if _dim_enabled(enabled, "contract_source"):
                rule_results["contract_source"] = metrics.metric_contract_source(snapshot, set(specs_map.keys()) or None)
            if _dim_enabled(enabled, "document_source"):
                rule_results["document_source"] = metrics.metric_document_source(snapshot, spec_doc_map, valid_document_ids)
            if _dim_enabled(enabled, "business_association"):
                rule_results["business_association"] = metrics.metric_business_association(
                    snapshot,
                    point_source_by_id.get(snapshot.get("test_point_id")),
                    valid_requirement_ids,
                    point_to_requirement,
                )
        else:
            if enabled.get("structure_completeness", True):
                rule_results["structure_completeness"] = metrics.metric_structure(snapshot)
            if enabled.get("association", True):
                rule_results["association"] = metrics.metric_association(snapshot, valid_requirement_ids, valid_point_ids)
            if enabled.get("expected_verifiability", True):
                rule_results["expected_verifiability"] = metrics.metric_expected_verifiability(
                    snapshot, disputed_rule_ids=disputed_rule_ids,
                )
            if enabled.get("traceability", True):
                rule_results["traceability"] = metrics.metric_traceability(snapshot, valid_requirement_ids, point_to_requirement)
            if enabled.get("duplicate_detection", True):
                rule_results["duplicate_candidate"] = index in duplicate_indexes
                if index in duplicate_indexes:
                    issue_codes.append("duplicate_candidate")

        reference = dataset_refs.get(snapshot.get("case_id"))
        reference_results: dict | None = None
        if run.dataset_id:
            # 金标对照：数据集评测的必选指标，与配置无关（金标闭环的核心口径）
            rule_results["reference_match"] = metrics.metric_reference(snapshot, reference)
            reference_results = (
                {"reference_name": reference.get("name"), "reference_case_id": reference.get("case_id")}
                if reference
                else {"reference_missing": True}
            )

        # docs/plans/55：LLM 评审调用前结束一切事务——评审期间不持有数据库事务
        db.commit()
        judge_results = _judge_sample(snapshot, reference) if judge_enabled else None

        # docs/plans/56：failed/needs_review 才进入 actionable issue_codes；
        # skipped/not_applicable 原因保留在对应指标结果中，不得作为缺陷问题码展示
        status = _rule_status(rule_results)
        if rule_results.get("duplicate_candidate"):
            rule_results["duplicate_of"] = snapshot_ref(snapshots[duplicate_indexes[index]], run.target_type)
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("status") in ("failed", "needs_review"):
                issue_codes.extend(item.get("issues") or [])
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
    run.metric_summary = _metric_summary(payloads, len(results), produced_codes)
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
            for doc in db.query(Document)
            .filter(Document.id.in_(doc_ids), Document.deleted_at.is_(None))
            .all()
        }
        dup_groups = metrics.metric_requirement_duplicate(snapshots)["groups"]
    else:
        valid_requirement_ids = {
            r.id
            for r in db.query(Requirement)
            .filter(
                Requirement.project_id == run.project_id,
                Requirement.deleted_at.is_(None),
                Requirement.stale.is_(False),
            )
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
    frozen = execution_context(run)
    if frozen and not is_requirement:
        valid_requirement_ids = set(frozen['valid_requirement_ids'])
        rule_ids_by_req = rule_map(frozen)
    duplicate_indexes = {group["sample_index"]: group["primary_index"] for group in dup_groups}

    # docs/plans/55：读取阶段结束，逐样本短事务写入
    db.commit()

    for index, snapshot in enumerate(snapshots):
        rule_results: dict = {}
        issue_codes: list[str] = []
        if is_requirement:
            if enabled.get("structure", True):
                rule_results["structure"] = metrics.metric_requirement_structure(snapshot)
            if enabled.get("evidence_traceable", True):
                rule_results["evidence_traceable"] = (frozen["evidence_results"].get(str(snapshot.get("requirement_id"))) if frozen else None) or metrics.metric_requirement_evidence(snapshot, doc_texts)
            if enabled.get("state_consistency", True):
                rule_results["state_consistency"] = metrics.metric_requirement_state(snapshot)
            if enabled.get("duplicate", True):
                rule_results["duplicate_candidate"] = index in duplicate_indexes
                if index in duplicate_indexes:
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
                rule_results["duplicate_candidate"] = index in duplicate_indexes
                if index in duplicate_indexes:
                    issue_codes.append("duplicate_candidate")
        status = _rule_status(rule_results)
        if rule_results.get("duplicate_candidate"):
            rule_results["duplicate_of"] = snapshot_ref(snapshots[duplicate_indexes[index]], run.target_type)
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("status") in ("failed", "needs_review"):
                issue_codes.extend(item.get("issues") or [])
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
    run.metric_summary = _metric_summary(payloads, len(results), produced_codes)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


# ================================================================ docs/plans/29 阶段 2：自动评测与抽样

AUTO_REQUIREMENT_METRICS = {"structure": True, "evidence_traceable": True, "state_consistency": True, "duplicate": True}
AUTO_TESTPOINT_METRICS = {"structure": True, "association": True, "expected_verifiable": True, "duplicate": True}

JUDGE_CALIBRATION_TARGET = 20
JUDGE_CALIBRATION_AGREEMENT = 0.9

# docs/plans/52 D1：人机对照的人工结论映射——confirmed_issue/missed_report=人认为有问题；
# approved/misreport=人认为无问题；needs_info 与语义矛盾组合（flagged+missed_report、clean+misreport）不计对照
_HUMAN_ISSUE_STATUSES = {"confirmed_issue", "missed_report"}
_HUMAN_CLEAN_STATUSES = {"approved", "misreport"}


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
            scope_query = db.query(Requirement).filter(
                Requirement.document_id == document_id,
                Requirement.deleted_at.is_(None),
                Requirement.stale.is_(False),
            )
            requirements = scope_query.order_by(Requirement.id).limit(500).all()
            snapshots = [_requirement_snapshot(db, item) for item in requirements]
            metrics_config = AUTO_REQUIREMENT_METRICS
            label = "需求"
        else:
            scope_query = db.query(TestPoint).filter(
                TestPoint.requirement_id == requirement_id,
                TestPoint.deleted_at.is_(None),
                TestPoint.stale.is_(False),
            )
            points = scope_query.order_by(TestPoint.id).limit(500).all()
            snapshots = [_testpoint_snapshot(db, item) for item in points]
            metrics_config = AUTO_TESTPOINT_METRICS
            label = "测试点"
        if not snapshots:
            return None
        scope_total = scope_query.count()
        run = EvaluationRun(
            project_id=project_id,
            name=f"自动{label}检查-{datetime.utcnow().isoformat(timespec='seconds')}",
            target_type=target_type,
            source_type="auto",
            source_ref=marker,
            status="pending",
            config_snapshot={"metrics": dict(metrics_config), "judge": {"enabled": False}, "auto_job_id": job_id, "sample_limit": 500},
            target_snapshot=snapshots,
            total_samples=len(snapshots),
            scope_total=scope_total,
            scope_truncated=len(snapshots) < scope_total,
        )
        freeze_context(db, run)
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
    picked = {item["requirement_id"] for item in items if item["chain"] == "requirement"}
    blind_pool = [item for item in blind_pool if item.id not in picked]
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
        "note": "近 7 天的需求和测试点各取最新 200 条作为候选。随机抽取草稿和待复核项各最多 2 条，另选 1 条未抽过的需求核对原文。",
    }


def create_sampling_run(db: Session, project_id: int, week: str | None = None, *, judge_enabled: bool = True) -> tuple[EvaluationRun | None, str | None]:
    """docs/plans/53：抽样任务幂等键必须含 project_id——不同项目同一周不得复用对方任务。

    新任务 source_ref=sampling:{project_id}:{week_key}；历史 sampling:{week_key} 仅在
    project_id 一致时复用；任何路径都不得返回其他项目的 EvaluationRun。
    """
    plan = build_sampling_plan(db, project_id, week=week)
    week_key = plan["week"]
    marker = f"sampling:{project_id}:{week_key}"
    existing = (
        db.query(EvaluationRun)
        .filter(
            EvaluationRun.source_type == "sampling",
            EvaluationRun.source_ref == marker,
            EvaluationRun.project_id == project_id,
        )
        .first()
    )
    if existing is not None:
        return existing, None
    # 兼容历史幂等键（无 project_id）：只允许同项目复用，跨项目一律新建
    legacy_marker = f"sampling:{week_key}"
    legacy = (
        db.query(EvaluationRun)
        .filter(
            EvaluationRun.source_type == "sampling",
            EvaluationRun.source_ref == legacy_marker,
            EvaluationRun.project_id == project_id,
        )
        .first()
    )
    if legacy is not None:
        return legacy, None
    if not plan["items"]:
        return None, "本周暂无可抽样产出（近 7 天无新需求/测试点），可稍后再试"
    run = EvaluationRun(
        project_id=project_id,
        name=f"抽样复核-{week_key}",
        target_type="mixed",
        source_type="sampling",
        source_ref=marker,
        status="pending",
        # docs/plans/55：抽样任务默认进入校准池
        calibration_eligible=True,
        config_snapshot={
            "metrics": {"structure": True, "evidence_traceable": True, "state_consistency": True,
                        "association": True, "expected_verifiable": True, "duplicate": True},
            "judge": {"enabled": judge_enabled},
        },
        target_snapshot=plan["items"],
        total_samples=len(plan["items"]),
    )
    freeze_context(db, run)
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
    calibration_by_chain = {
        chain: judge_calibration_status(
            db, run.project_id if run.project_id is not None else -1,
            signature=llm_signature(), target_type=chain,
        )
        for chain in {snapshot.get("chain") or "requirement" for snapshot in snapshots}
    } if judge_enabled else {}

    valid_requirement_ids = {
        r.id
        for r in db.query(Requirement)
        .filter(
            Requirement.project_id == run.project_id,
            Requirement.deleted_at.is_(None),
            Requirement.stale.is_(False),
        )
        .all()
    }
    rule_ids_by_req: dict[int, set[int]] = {}
    for rule in db.query(BusinessRule).filter(BusinessRule.stale.is_(False)).all():
        rule_ids_by_req.setdefault(rule.requirement_id, set()).add(rule.id)
    doc_texts = {
        doc.id: doc.raw or ""
        for doc in db.query(Document)
        .filter(Document.project_id == run.project_id, Document.deleted_at.is_(None))
        .all()
    }
    frozen = execution_context(run)
    if frozen:
        valid_requirement_ids = set(frozen['valid_requirement_ids'])
        rule_ids_by_req = rule_map(frozen)
    # 混合列表的重复算法返回链内位置，需要映射回整批位置。
    duplicate_indexes = {}
    for target_chain, metric in (("requirement", metrics.metric_requirement_duplicate), ("testpoint", metrics.metric_testpoint_duplicate)):
        positions = [i for i, item in enumerate(snapshots) if item.get("chain") == target_chain]
        groups = metric([snapshots[i] for i in positions])["groups"]
        duplicate_indexes.update({positions[g["sample_index"]]: positions[g["primary_index"]] for g in groups})

    # docs/plans/55：读取阶段结束——LLM 评审前不持有事务
    db.commit()

    for index, snapshot in enumerate(snapshots):
        chain = snapshot.get("chain") or "requirement"
        rule_results: dict = {}
        issue_codes: list[str] = []
        if chain == "requirement":
            rule_results["structure"] = metrics.metric_requirement_structure(snapshot)
            rule_results["evidence_traceable"] = (frozen["evidence_results"].get(str(snapshot.get("requirement_id"))) if frozen else None) or metrics.metric_requirement_evidence(snapshot, doc_texts)
            rule_results["state_consistency"] = metrics.metric_requirement_state(snapshot)
            rule_results["duplicate_candidate"] = index in duplicate_indexes
            if rule_results["duplicate_candidate"]:
                issue_codes.append("duplicate_candidate")
        else:
            rule_results["structure"] = metrics.metric_testpoint_structure(snapshot)
            rule_results["association"] = metrics.metric_testpoint_association(
                snapshot, valid_requirement_ids, rule_ids_by_req
            )
            rule_results["expected_verifiable"] = metrics.metric_testpoint_expected(snapshot)
            rule_results["duplicate_candidate"] = index in duplicate_indexes
            if rule_results["duplicate_candidate"]:
                issue_codes.append("duplicate_candidate")
        status = _rule_status(rule_results)
        if rule_results.get("duplicate_candidate"):
            rule_results["duplicate_of"] = snapshot_ref(snapshots[duplicate_indexes[index]], run.target_type)
        for item in rule_results.values():
            if isinstance(item, dict) and item.get("status") in ("failed", "needs_review"):
                issue_codes.extend(item.get("issues") or [])
        judge_results = None
        if judge_enabled:
            judge_results = _judge_asset_sample(snapshot, chain, calibrated=calibration_by_chain[chain]["calibrated"])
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
    run.metric_summary = _metric_summary(payloads, len(results), produced_codes)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    db.commit()


# ================================================================ docs/plans/29 阶段 3：LLM 评审校准

def _judge_flag(judge_results: dict | None) -> str | None:
    """LLM 评审实际运行（status=ok）才可对照；返回 flagged/clean，未运行或失败返回 None。"""
    if not judge_results or judge_results.get("status") != "ok" or judge_results.get("rejected_findings", 0):
        return None
    return "flagged" if judge_results.get("findings") else "clean"


def _run_calibration_eligible(run: EvaluationRun) -> bool:
    """docs/plans/55：校准池——显式 eligible；旧抽样任务（无标记）兼容视为 eligible，普通评测不进入。"""
    if run.calibration_eligible is True:
        return True
    if run.calibration_eligible in (False, None) and run.source_type == "sampling":
        return True
    return False


def judge_calibration_status(db: Session, project_id: int | None = None, *, signature: dict | None = None, target_type: str | None = None) -> dict:
    """校准门禁（docs/plans/52 D1 + docs/plans/55 W3）：校准 = 校准池内真实人机对照。

    计数口径：reviewed=人工复核总数；eligible=复核落在校准池（抽样/显式 eligible）；
    excluded=复核不在校准池或结论不可映射；unavailable=池内但 LLM 评审不可用/未运行；
    comparable=agree+disagree（LLM status=ok 且人工结论可映射）。
    按 project_id × model × prompt_version 分组统计；project_id 传入时只统计该项目（隔离）。
    """
    query = (
        db.query(EvaluationSampleResult, EvaluationRun)
        .join(EvaluationRun, EvaluationRun.id == EvaluationSampleResult.run_id)
        .filter(EvaluationSampleResult.human_review_status.isnot(None))
    )
    query = filter_project(query, EvaluationRun, project_id)
    rows = query.all()

    reviewed = 0
    eligible = 0
    comparable = 0
    unavailable = 0
    excluded = 0
    agree = 0
    disagree = 0
    counts: dict[str, int] = {}
    groups: dict[tuple, dict] = {}

    for row, run in rows:
        row_target_type = (row.target_snapshot or {}).get("chain") or run.target_type
        if target_type and row_target_type != target_type:
            continue
        row_signature = (row.judge_results or {}).get("signature") or {}
        if signature is not None and any(row_signature.get(k) != signature.get(k) for k in ("model", "prompt_version")):
            continue
        reviewed += 1
        status = row.human_review_status
        counts[status] = counts.get(status, 0) + 1
        if not _run_calibration_eligible(run):
            excluded += 1
            continue
        eligible += 1
        flag = _judge_flag(row.judge_results)
        if flag is None:
            if (row.judge_results or {}).get("status") == "unavailable" or not row.judge_results:
                unavailable += 1
            else:
                excluded += 1
            continue
        if status in ("needs_info", None):
            excluded += 1
            continue
        comparable += 1
        if flag == "flagged":
            if status == "confirmed_issue":
                agree += 1
            elif status in ("misreport", "approved", "confirmed_clean"):
                disagree += 1
            else:
                excluded += 1
                comparable -= 1
                continue
        else:
            if status in ("approved", "confirmed_clean"):
                agree += 1
            elif status in ("missed_report", "confirmed_issue"):
                disagree += 1
            else:
                excluded += 1
                comparable -= 1
                continue
        group_signature = row_signature
        key = (
            run.project_id,
            row_target_type,
            group_signature.get("model") or "",
            group_signature.get("prompt_version") or "",
        )
        group = groups.setdefault(key, {"project_id": run.project_id, "target_type": row_target_type, "model": group_signature.get("model") or "", "prompt_version": group_signature.get("prompt_version") or "", "comparable": 0, "agree": 0, "disagree": 0})
        group["comparable"] += 1
        if flag == "flagged" and status == "confirmed_issue":
            group["agree"] += 1
        elif flag == "clean" and status in ("approved", "confirmed_clean"):
            group["agree"] += 1
        else:
            group["disagree"] += 1

    agreement_rate = round(agree * 100 / comparable, 1) if comparable else None
    for group in groups.values():
        group["agreement_rate"] = round(group["agree"] * 100 / group["comparable"], 1)
        group["calibrated"] = bool(group["model"] and group["prompt_version"] and group["comparable"] >= JUDGE_CALIBRATION_TARGET and group["agreement_rate"] >= JUDGE_CALIBRATION_AGREEMENT * 100)
    calibrated = bool(groups) and all(group["calibrated"] for group in groups.values())
    if calibrated:
        note = (
            f"评审器已通过校准验证：{comparable} 条人机对照中一致 {agree} 条（一致率 {agreement_rate}%）。"
        )
    elif reviewed == 0:
        note = "暂无人工复核样本；LLM 评审结论仅作筛查线索，不进入质量结论。"
    elif comparable < JUDGE_CALIBRATION_TARGET:
        note = (
            f"已积累 {reviewed} 条人工复核（校准池内 {eligible} 条，其中 {comparable} 条可与评审结论对照，"
            f"LLM 不可用 {unavailable} 条，未入池/不可映射 {excluded} 条），"
            f"尚未达到校准验证条件（需 ≥{JUDGE_CALIBRATION_TARGET} 条人机对照）；"
            "LLM 评审结论仅作筛查线索，不进入质量结论。"
        )
    elif (agreement_rate or 0) >= JUDGE_CALIBRATION_AGREEMENT * 100:
        note = "各模型/提示词/评测对象需分别达到校准条件；当前分组样本不足或历史版本信息缺失。AI 建议仅作筛查线索。"
    else:
        note = (
            f"已积累 {reviewed} 条人工复核、{comparable} 条人机对照，一致率 {agreement_rate}%，"
            f"未达 {int(JUDGE_CALIBRATION_AGREEMENT * 100)}% 校准门槛；"
            "LLM 评审结论仅作筛查线索，不进入质量结论。"
        )
    return {
        "reviewed": reviewed,
        "eligible": eligible,
        "comparable": comparable,
        "unavailable": unavailable,
        "excluded": excluded,
        "agree": agree,
        "disagree": disagree,
        "target": JUDGE_CALIBRATION_TARGET,
        "agreement_rate": agreement_rate,
        "calibrated": calibrated,
        "counts": counts,
        "groups": sorted(groups.values(), key=lambda item: (item["project_id"] or 0, item["model"], item["prompt_version"])),
        "note": note,
    }


def _judge_asset_sample(snapshot: dict, chain: str, *, calibrated: bool) -> dict:
    """需求/测试点链 LLM 评审：带逐字引用校验。

    docs/plans/52 D1：未校准时同样运行 LLM（作为筛查线索并积累人机对照样本，解除鸡生蛋死锁）；
    结论永不进入质量结论（overall_status 只由确定性规则决定），结果带 calibrated 标记供前端展示。
    """
    target_text = json.dumps(snapshot, ensure_ascii=False)
    system, user = evaluation_judge_asset_prompt(chain, target_text)
    signature = llm_signature()
    try:
        result, _ = call_structured(
            system,
            user,
            EvaluationJudgeResult,
            operation_id=f"evaluation_judge_asset:{chain}:{sha256(user)[:12]}",
            task_type="evaluation_judge_asset",
        )
    except (LLMUnavailableError, LLMGenerationError):
        return {
            "status": "unavailable",
            "findings": [],
            "calibrated": calibrated,
            "signature": signature,
            "note": "LLM 评审不可用（未配置 AI Key 或调用失败），本次仅规则检查结论",
        }
    findings = []
    for finding in result.findings:
        quote = (finding.quote or "").strip()
        if _quote_in_text(quote, target_text):
            findings.append({"issue": finding.issue, "severity": finding.severity, "quote": quote})
    return {"status": "invalid_evidence" if result.findings and not findings else "ok", "findings": findings, "rejected_findings": len(result.findings) - len(findings), "calibrated": calibrated, "signature": signature}


# ================================================================ docs/plans/29 阶段 4：缺陷回灌与回归约束

def create_regression(db: Session, payload) -> tuple[dict | None, str | None]:
    if payload.project_id and db.get(Project, payload.project_id) is None:
        return None, "项目不存在"
    if payload.kind != "match_golden" and not (payload.note or "").strip():
        return None, "回归约束需填写具体内容（note）"
    if payload.kind == "match_golden":
        if payload.chain != "testcase":
            return None, "金标对照型约束（match_golden）仅支持用例链"
        # docs/plans/56：match_golden 必须绑定明确的金标数据集
        if payload.dataset_id is None:
            return None, "金标对照型约束（match_golden）需选择金标数据集"
    if payload.document_id is not None:
        # docs/plans/55：document_id 必须属于本项目——文档范围过滤不得跨项目
        document = db.get(Document, payload.document_id)
        if document is None or document.deleted_at is not None:
            return None, "文档不存在"
        if payload.project_id is not None and document.project_id != payload.project_id:
            return None, "文档不属于当前项目，禁止引用"
    if payload.kind == "match_golden":
        match = _regression_match(db, payload)
        if match.error:
            return None, match.error
    row = RegressionConstraint(
        project_id=payload.project_id,
        document_id=payload.document_id,
        dataset_id=payload.dataset_id if payload.kind == "match_golden" else None,
        chain=payload.chain,
        case_type=(payload.case_type or "functional") if payload.kind == "match_golden" else (
            payload.case_type if payload.chain == "testcase" else None
        ),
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
        "dataset_id": row.dataset_id,
        "chain": row.chain,
        "case_type": row.case_type,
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
    # 检查会覆盖所有已确认规则，管理列表也必须能找到同一批规则。
    results = []
    matches = {}
    for row in query.order_by(RegressionConstraint.id.desc()).all():
        brief = _regression_brief(row)
        if row.kind == "match_golden":
            key = (row.project_id, row.dataset_id, row.case_type, row.document_id)
            if key not in matches:
                matches[key] = _regression_match(db, row)
            if matches[key].note:
                brief["availability_note"] = matches[key].note
                brief["match_available"] = not bool(matches[key].error)
        results.append(brief)
    return results


def set_regression_status(db: Session, constraint_id: int, status: str) -> tuple[dict | None, str | None]:
    row = db.get(RegressionConstraint, constraint_id)
    if row is None:
        return None, None
    if status == "confirmed" and row.kind == "match_golden":
        match = _regression_match(db, row)
        if match.error:
            return None, match.error
    row.status = status
    db.commit()
    db.refresh(row)
    return _regression_brief(row), None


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
    """对 confirmed 约束执行确定性命中检查（只提示，不改资产）。

    docs/plans/55：must_be_traceable/testable 检查全量资产（任一不满足即 failed）；
    文本约束逐资产检查并返回违规对象 target_ref；返回 violations 明细。
    """
    query = db.query(RegressionConstraint).filter(RegressionConstraint.status == "confirmed")
    if project_id is not None:
        query = query.filter(RegressionConstraint.project_id == project_id)
    constraints = query.all()
    checked = 0
    violations: list[dict] = []
    for row in constraints:
        result = _check_one(db, row)
        row.last_check_status = result
        row.last_checked_at = datetime.utcnow()
        checked += 1
        if result in ("failed", "incomplete"):
            entry = _regression_brief(row) | {"violations": _violation_targets(db, row)}
            # docs/plans/56：缺失金标显式报告（数量 + 目标对象），不得静默忽略
            if row.kind == "match_golden":
                entry["missing_golden"] = _missing_golden(db, row)
            violations.append(entry)
    if checked:
        # docs/plans/56 P0：lock 重试必须重放状态变更（rollback 会撤销修改，裸重试会提交空事务）
        status_map = {row.id: row.last_check_status for row in constraints}

        def _reapply(session: Session) -> None:
            for constraint_id, status in status_map.items():
                target = session.get(RegressionConstraint, constraint_id)
                if target is not None:
                    target.last_check_status = status
                    target.last_checked_at = datetime.utcnow()

        commit_with_retry(db, reapply=_reapply)
    return {
        "checked": checked,
        "failed": sum(1 for row in constraints if row.last_check_status == "failed"),
        "passed": sum(1 for row in constraints if row.last_check_status == "passed"),
        "skipped": sum(1 for row in constraints if row.last_check_status == "skipped"),
        "incomplete": sum(1 for row in constraints if row.last_check_status == "incomplete"),
        "violations": violations,
    }


def _regression_documents(row):
    # 约束确认后文档仍可能移动或删除，每次检查重新确认归属。
    return select(Document.id).where(
        Document.id == row.document_id,
        Document.project_id == row.project_id,
        Document.deleted_at.is_(None),
    )


def _regression_requirements(row):
    filters = [
        Requirement.project_id == row.project_id,
        Requirement.deleted_at.is_(None),
        Requirement.stale.is_(False),
    ]
    if row.document_id is not None:
        filters.append(Requirement.document_id.in_(_regression_documents(row)))
    return filters


def _scoped_requirements(db, row) -> list[Requirement]:
    return db.query(Requirement).filter(*_regression_requirements(row)).order_by(Requirement.id).all()


def _active_point_filters(row):
    return (TestPoint.project_id == row.project_id, TestPoint.deleted_at.is_(None), TestPoint.stale.is_(False))


def _point_sources(row):
    # 空子查询必须匹配零行。接口点按接口定义归属，关联需求仅作补充证据。
    requirements = select(Requirement.id).where(*_regression_requirements(row))
    specs = select(ApiSpec.id).where(ApiSpec.document_id.in_(_regression_documents(row)))
    return (
        and_(TestPoint.api_spec_id.is_(None), TestPoint.requirement_id.in_(requirements)),
        TestPoint.api_spec_id.in_(specs),
    )


def _scoped_testpoints(db, row) -> list[TestPoint]:
    query = db.query(TestPoint).filter(*_active_point_filters(row))
    if row.document_id is not None:
        query = query.filter(or_(*_point_sources(row)))
    return query.order_by(TestPoint.id).all()


def _scoped_cases(db, row) -> list[TestCase]:
    query = db.query(TestCase).filter(
        TestCase.project_id == row.project_id,
        TestCase.deleted_at.is_(None),
        TestCase.stale.is_(False),
    )
    if row.case_type or row.kind == "match_golden":
        query = query.filter(TestCase.case_type == (row.case_type or "functional"))
    if row.document_id is not None:
        requirement_point, api_point = _point_sources(row)
        query = query.join(TestPoint, TestCase.test_point_id == TestPoint.id).filter(
            *_active_point_filters(row),
            or_(
                and_(TestCase.case_type == "functional", requirement_point,
                     TestCase.requirement_id == TestPoint.requirement_id),
                and_(TestCase.case_type == "api", api_point),
            ),
        )
    return query.order_by(TestCase.id).all()


def _regression_match(db: Session, row, cases=None) -> GoldenMatch:
    dataset = db.get(EvaluationDataset, row.dataset_id) if row.dataset_id else None
    if dataset is None:
        return GoldenMatch([], {}, [], "金标数据集不存在，请重新选择。")
    if dataset.project_id != row.project_id:
        return GoldenMatch([], {}, [], "金标数据集不属于当前项目，禁止引用")
    target = "api_testcase" if row.case_type == "api" else "functional_testcase"
    if dataset.target_type != target:
        return GoldenMatch([], {}, [], f"金标数据集类型（{dataset.target_type}）与用例链类型（{target}）不一致，禁止引用")
    if cases is None and row.document_id is not None:
        cases = _scoped_cases(db, row)
    scope = {case.id for case in cases} if cases is not None else None
    return match_datasets(db, [dataset], scoped_ids=scope)[dataset.id]


def _regression_refs(db, row, cases):
    match = _regression_match(db, row, cases)
    return {sample.sample_key: sample.reference_case_snapshot for sample in match.pairs.values()}


def _case_text(case: TestCase) -> str:
    parts = [case.name or "", " ".join(str(step) for step in (case.steps or [])), case.expected_result or ""]
    if case.case_type == "api":
        parts.append(json.dumps(case.request or {}, ensure_ascii=False))
        parts.append(json.dumps(case.assertions or [], ensure_ascii=False))
    return re.sub(r"\s+", "", " ".join(parts))


def _check_testcase(db, row) -> str:
    """docs/plans/55：用例链约束真实实现（禁止静默走测试点分支）。"""
    cases = _scoped_cases(db, row)
    if not cases:
        return "skipped"
    if row.kind == "match_golden":
        refs = _regression_refs(db, row, cases)
        if not refs:
            return "skipped"
        bad = 0
        for case in cases:
            reference = refs.get(f"case:{case.id}")
            if reference is None:
                continue  # 缺失金标在 check 结果层显式报告（incomplete），不静默判通过
            result = metrics.metric_reference(_case_snapshot(case), reference)
            if result["status"] in ("failed", "needs_review"):
                bad += 1
        if bad:
            return "failed"
        missing = sum(1 for case in cases if f"case:{case.id}" not in refs)
        return "incomplete" if missing else "passed"
    if row.kind == "must_be_traceable":
        valid_req = {item.id for item in _scoped_requirements(db, row)}
        point_req = {
            point.id: point.requirement_id
            for point in db.query(TestPoint).filter(
                TestPoint.id.in_([case.test_point_id for case in cases if case.test_point_id]),
                *_active_point_filters(row),
            ).all()
        }
        bad = 0
        for case in cases:
            if (case.requirement_id and case.requirement_id in valid_req) or (
                case.test_point_id and point_req.get(case.test_point_id) in valid_req
            ):
                continue
            bad += 1
        return "passed" if bad == 0 else "failed"
    if row.kind == "must_be_testable":
        return "passed" if all((case.expected_result or "").strip() for case in cases) else "failed"
    pattern = re.sub(r"\s+", "", row.note)
    if not pattern:
        return "skipped"
    hits = [case for case in cases if pattern in _case_text(case)]
    if row.kind == "must_include":
        return "passed" if hits else "failed"
    if row.kind == "must_not":
        return "failed" if hits else "passed"
    return "skipped"


def _check_one(db: Session, row) -> str:
    try:
        if row.chain == "testcase":
            return _check_testcase(db, row)
        if row.kind == "must_be_traceable":
            requirements = _scoped_requirements(db, row)
            if not requirements:
                return "skipped"
            # docs/plans/55：全量资产检查——任一不可追溯即 failed（不再 count>0 即通过）
            bad = [item for item in requirements if item.document_version_id is None]
            return "failed" if bad else "passed"
        if row.kind == "must_be_testable":
            points = _scoped_testpoints(db, row)
            if not points:
                return "skipped"
            bad = [item for item in points if not (item.expected_behavior or "").strip()]
            return "failed" if bad else "passed"
        pattern = re.sub(r"\s+", "", row.note)
        if not pattern:
            return "skipped"
        if row.chain == "requirement":
            items: list = _scoped_requirements(db, row)
            texts = [f"{item.title} {item.description or ''}" for item in items]
            ref = lambda item: f"requirement:{item.id}"  # noqa: E731
        else:
            items = _scoped_testpoints(db, row)
            texts = [f"{item.title} {item.description or ''} {item.expected_behavior or ''}" for item in items]
            ref = lambda item: f"testpoint:{item.id}"  # noqa: E731
        if not items:
            return "skipped"
        hits = [item for item, text in zip(items, texts) if pattern in re.sub(r"\s+", "", text)]
        if row.kind == "must_include":
            return "passed" if hits else "failed"
        if row.kind == "must_not":
            return "failed" if hits else "passed"
        return "skipped"
    except Exception:  # noqa: BLE001
        return "skipped"


def _missing_golden(db: Session, row) -> dict:
    """docs/plans/56：作用域内缺失金标的用例（数量 + target_ref），供 check 结果显式报告。"""
    cases = _scoped_cases(db, row)
    have = _regression_refs(db, row, cases)
    missing = [f"case:{case.id}" for case in cases if f"case:{case.id}" not in have]
    return {"count": len(missing), "target_refs": missing[:50]}


def _violation_targets(db: Session, row) -> list[str]:
    """docs/plans/55：违规对象 target_ref（只读重算，不再次改状态）。"""
    try:
        if row.chain == "testcase":
            cases = _scoped_cases(db, row)
            if row.kind == "match_golden":
                # docs/plans/56：violations 只返回实际 reference_match 为 failed/needs_review 的漂移用例
                refs = _regression_refs(db, row, cases)
                drifted = []
                for case in cases:
                    reference = refs.get(f"case:{case.id}")
                    if reference is None:
                        continue
                    result = metrics.metric_reference(_case_snapshot(case), reference)
                    if result["status"] in ("failed", "needs_review"):
                        drifted.append(f"case:{case.id}")
                return drifted[:50]
            if row.kind == "must_be_traceable":
                valid_req = {item.id for item in _scoped_requirements(db, row)}
                point_req = {
                    point.id: point.requirement_id
                    for point in db.query(TestPoint).filter(
                        TestPoint.id.in_([case.test_point_id for case in cases if case.test_point_id]),
                        *_active_point_filters(row),
                    ).all()
                }
                return [
                    f"case:{case.id}"
                    for case in cases
                    if not (
                        (case.requirement_id and case.requirement_id in valid_req)
                        or (case.test_point_id and point_req.get(case.test_point_id) in valid_req)
                    )
                ][:50]
            if row.kind == "must_be_testable":
                return [f"case:{case.id}" for case in cases if not (case.expected_result or "").strip()][:50]
            pattern = re.sub(r"\s+", "", row.note)
            if not pattern:
                return []
            if row.kind == "must_include":
                return [f"case:{case.id}" for case in cases if pattern not in _case_text(case)][:50]
            return [f"case:{case.id}" for case in cases if pattern in _case_text(case)][:50]
        if row.chain == "requirement":
            items = _scoped_requirements(db, row)
            texts = [re.sub(r"\s+", "", f"{item.title} {item.description or ''}") for item in items]
            prefix = "requirement"
        else:
            items = _scoped_testpoints(db, row)
            texts = [re.sub(r"\s+", "", f"{item.title} {item.description or ''} {item.expected_behavior or ''}") for item in items]
            prefix = "testpoint"
        if row.kind == "must_be_traceable":
            return [f"{prefix}:{item.id}" for item in items if getattr(item, "document_version_id", None) is None][:50]
        if row.kind == "must_be_testable":
            return [f"{prefix}:{item.id}" for item in items if not (item.expected_behavior or "").strip()][:50]
        pattern = re.sub(r"\s+", "", row.note)
        if not pattern:
            return []
        if row.kind == "must_include":
            return [f"{prefix}:{item.id}" for item, text in zip(items, texts) if pattern not in text][:50]
        return [f"{prefix}:{item.id}" for item, text in zip(items, texts) if pattern in text][:50]
    except Exception:  # noqa: BLE001
        return []


def _quality_conclusion(run: EvaluationRun, counts: dict) -> dict:
    """docs/plans/52 D4：报告唯一质量结论判定——执行状态、样本构成、空/全跳过必须区分，
    不得让「跑完」看起来像「通过」。

    N1-1：未知样本状态（历史 NULL / 非 passed·failed·needs_review·skipped 的未知字符串）不得计为通过：
    - 无明确失败/待复核、但存在未知状态 → incomplete_results/warning（结果不完整），不返回 no_issues；
    - 同时存在明确失败/待复核 → 仍返回 issues_found（绝不掩盖已发现问题），文本补充未知数量；
    - 保持 nosamples/all_skipped/execution_failed/pending/running 与正常样本口径。
    """
    if run.status == "failed":
        return {
            "code": "execution_failed",
            "severity": "error",
            "label": "评测执行失败",
            "text": f"任务执行失败：{run.error_message or '未知错误'}。执行失败不等于质量良好，请修复后重跑。",
        }
    if run.status == "pending":
        return {"code": "pending", "severity": "info", "label": "评测尚未执行", "text": "任务已创建但尚未执行，没有可下的质量结论。"}
    if run.status == "running":
        return {"code": "running", "severity": "info", "label": "评测执行中", "text": "评测正在执行，结论尚未产生。"}
    total = sum(counts.values())
    if total == 0:
        return {"code": "no_samples", "severity": "warning", "label": "无样本进入评测", "text": "本任务没有任何样本进入评测，无法得出质量结论。"}
    known_statuses = ("passed", "failed", "needs_review", "skipped")
    known_total = sum(int(counts.get(status, 0) or 0) for status in known_statuses)
    unknown = max(0, total - known_total)
    skipped = counts.get("skipped", 0)
    if skipped == total and unknown == 0:
        return {
            "code": "all_skipped",
            "severity": "warning",
            "label": "样本全部跳过",
            "text": f"{total} 条样本全部跳过（如契约缺失），未产生有效质量结论；跳过不等于通过。",
        }
    failed = counts.get("failed", 0)
    needs_review = counts.get("needs_review", 0)
    if failed or needs_review:
        text = (
            f"失败 {failed} 条、待复核 {needs_review} 条、通过 {counts.get('passed', 0)} 条"
            f"（跳过 {skipped} 条）。请结合原文和预期复核。"
        )
        if unknown:
            text += f" 另有 {unknown} 条未知状态样本无法判定，请一并核查。"
        return {
            "code": "issues_found",
            "severity": "warning",
            "label": "发现问题样本",
            "text": text,
        }
    if run.status != "completed":
        return {
            "code": "incomplete_results",
            "severity": "warning",
            "label": "结果不完整",
            "text": "任务状态未知，无法确认执行已完成，请检查任务记录。",
        }
    if unknown:
        return {
            "code": "incomplete_results",
            "severity": "warning",
            "label": "结果不完整",
            "text": (
                f"存在 {unknown} 条未知状态样本（既非通过/失败/待复核/跳过，如历史 NULL 或未知状态），"
                "无法给出完整质量结论；未知状态不等于通过，请核查样本状态来源后重新评测。"
            ),
        }
    return {
        "code": "no_issues",
        "severity": "success",
        "label": "未发现问题样本",
        "text": (
            f"{counts.get('passed', total)} 条样本通过本次规则检查。"
            + (f"{skipped} 条已跳过，未参与判断。" if skipped else "")
            + "规则检查不代表业务正确性已验证。"
        ),
    }


def _guarded_execute(db: Session, run_id: int) -> None:
    """执行评测并保证失败兜底：任何异常都落到 failed 状态，不会卡 running。

    docs/plans/56 P0：失败兜底写入也走 commit_with_retry + reapply——lock 竞争下
    rollback 后必须重新查询并重新应用 failed 状态，保证兜底真正落库。
    """
    run = db.get(EvaluationRun, run_id)
    if run is None:
        return
    try:
        _execute_samples(db, run)
    except Exception as exc:  # noqa: BLE001
        db.rollback()

        def _reapply(session: Session) -> None:
            target = session.get(EvaluationRun, run_id)
            if target is not None:
                target.status = "failed"
                target.error_message = str(exc)[:500]
                target.finished_at = datetime.utcnow()

        _reapply(db)
        commit_with_retry(db, reapply=_reapply)


def run_evaluation(run_id: int) -> None:
    db = SessionLocal()
    try:
        _guarded_execute(db, run_id)
    finally:
        db.close()


def execute_run(db: Session, run_id: int, *, wait: bool = False) -> tuple[dict, int]:
    _restore_stale_running(db)
    run = db.get(EvaluationRun, run_id)
    if run is None:
        return {"ok": False, "error": "评测任务不存在"}, 404
    if run.status in ("pending", "failed") and (error := frozen_reference_error(run)):
        return {"ok": False, "error": error, "run_id": run_id}, 409
    # 原子抢占之后必须重新读取，避免会话复用旧状态。
    db.expire(run)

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
            # docs/plans/55：重跑开始时清空旧 metric_summary——成功后再跑失败不得残留旧汇总
            metric_summary={},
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
        if final is None:
            return {"ok": False, "error": "评测任务不存在", "run_id": run_id}, 404
        if final.status == "failed":
            return {
                "ok": False,
                "error": final.error_message or "评测执行失败",
                "run_id": run_id,
                "status": "failed",
            }, 500
        # docs/plans/56 P0：wait=true 只有真正 completed 才返回成功，其余状态一律报错
        if final.status != "completed":
            return {
                "ok": False,
                "error": f"评测任务未完成（status={final.status}），请检查任务状态后重试",
                "run_id": run_id,
                "status": final.status,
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
    validate_project_ref(db, payload.project_id)
    case_type = _case_type_filter(payload.target_type)
    if payload.target_type not in ("functional_testcase", "api_testcase"):
        return None, "基准仅支持功能用例或接口用例"
    if any(i <= 0 or i > 2**63 - 1 for i in payload.case_ids) or len(set(payload.case_ids)) > min(payload.sample_limit, 500):
        return None, "基准所选用例编号无效或超出本次上限，请重新选择"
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
        .all()
    )
    point_ids = {case.test_point_id for case in cases if case.test_point_id is not None}
    point_meta_by_id = _point_meta_by_id(db, point_ids)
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
                reference_case_snapshot=_case_snapshot(case, (point_meta_by_id.get(case.test_point_id) or {}).get("api_spec_id"), point_meta_by_id.get(case.test_point_id)),
                source_type="manual",
                is_verified=True,
            )
        )
    db.commit()
    db.refresh(dataset)
    return dataset, None


def list_datasets(db: Session, project_id: int | None = None, target_type: str | None = None, *, availability=False) -> list[dict]:
    query = db.query(EvaluationDataset)
    query = filter_project(query, EvaluationDataset, project_id)
    if target_type:
        query = query.filter(EvaluationDataset.target_type == target_type)
    datasets = query.order_by(EvaluationDataset.id.desc()).all()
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
    matches = match_datasets(db, datasets) if availability else {}
    items = []
    for dataset in datasets:
        brief = _dataset_brief(dataset)
        brief["sample_count"] = counts.get(dataset.id, 0)
        if availability:
            match = matches[dataset.id]
            brief.update(matched_count=len(match.pairs), availability_note=match.note)
        items.append(brief)
    return items


def get_dataset(db: Session, dataset_id: int, *, availability: bool = False) -> dict | None:
    dataset = db.get(EvaluationDataset, dataset_id)
    if dataset is None:
        return None
    samples = (
        db.query(EvaluationDatasetSample)
        .filter(EvaluationDatasetSample.dataset_id == dataset_id, EvaluationDatasetSample.deleted_at.is_(None))
        .order_by(EvaluationDatasetSample.id)
        .all()
    )
    match = match_datasets(db, [dataset])[dataset_id] if availability else None
    brief = _dataset_brief(dataset)
    brief["samples"] = [
        {
            "id": sample.id,
            "sample_key": sample.sample_key,
            "requirement_id": sample.requirement_id,
            "test_point_id": sample.test_point_id,
            "is_verified": sample.is_verified,
            **({"comparison_note": match.comparison_note(sample)} if match is not None else {}),
            "reference_case_snapshot": public_snapshot(sample.reference_case_snapshot or {}),
        }
        for sample in samples
    ]
    return brief
