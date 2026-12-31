"""A2-3A：评测中心核心接口响应契约（概览/任务列表/创建/详情/启动/报告/样本列表/样本详情/复核/复测）。

设计要点（与 A1/A2 响应契约一致，并结合评测历史兼容）：
- 所有模型 `extra="allow"`：禁止因 response_model 过滤动态指标、扩展字段、历史证据或未来兼容字段。
- 动态/历史 JSON 保持 `dict[str, Any]` 原样透传：`config_snapshot`、`metric_summary`、`target_snapshot`、
  `rule_results`、`reference_results`、`judge_results`、`evidence_context.reference` 等。
- 历史兼容：迁移中可空列（run 的 `target_type/status/source_type/total_samples/completed_samples/
  failed_samples/skipped_samples/created_at`；sample 的 `target_ref/overall_status`；`scope.matched`）
  在模型中声明为可空，避免旧行从 200 变 500；不改变实际返回值/口径。
- 端点差异用独立模型精确表达：`EvaluationSample`（复核响应 12 键）→ `EvaluationSampleListItem`
  （列表/详情基础 + 可选 `prior_review*`，历史空 target_ref 页可能缺省）→ `EvaluationSampleDetail`
  （+ 必填 `evidence_context`）；`EvaluationRunReport` 为 run brief + 报告 15 键。
- 条件键：`prior_review*`、`comparison.context_changed/not_comparable`、`evidence_context.reference`
  的可选字段默认值由路由 `response_model_exclude_unset=True` 控制，不注入默认键、不删除 null/false。
- `progress` 用 `StrictInt | StrictFloat` 保留 0 与 0.0/33.3/100.0 的原始 JSON 数值表示。
- 错误响应沿用现有 `{"detail":"字符串"}`（400/404/409/500）与 FastAPI 默认 422；不改错误文案。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictFloat, StrictInt


class _EvaluationBase(BaseModel):
    model_config = ConfigDict(extra="allow")


class EvaluationRunSummary(_EvaluationBase):
    """评测任务 brief（24 键；列表/详情/创建/复测创建/报告基础）。"""

    id: StrictInt
    project_id: StrictInt | None
    name: str
    target_type: str | None
    source_type: str | None
    source_ref: str | None
    dataset_id: StrictInt | None
    dataset_version: StrictInt | None
    status: str | None
    config_snapshot: dict[str, Any]
    context_frozen: StrictBool
    total_samples: StrictInt | None
    scope_total: StrictInt
    scope_truncated: StrictBool
    calibration_eligible: StrictBool
    completed_samples: StrictInt | None
    failed_samples: StrictInt | None
    skipped_samples: StrictInt | None
    metric_summary: dict[str, Any]
    error_message: str
    created_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    progress: StrictInt | StrictFloat


class EvaluationCandidate(_EvaluationBase):
    id: StrictInt
    title: str
    priority: str
    status: str


class EvaluationCandidatePage(_EvaluationBase):
    items: list[EvaluationCandidate]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class EvaluationRunPage(_EvaluationBase):
    pending_counts: dict[str, StrictInt] | None = None
    basis_review_counts: dict[str, StrictInt] | None = None
    items: list[EvaluationRunSummary]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class EvaluationOverview(_EvaluationBase):
    total_runs: StrictInt
    total_samples: StrictInt
    latest_run: EvaluationRunSummary | None
    pending_runs: StrictInt | None = None
    pending_samples: StrictInt | None = None
    resume_pending: StrictInt | None = None
    resume_run: EvaluationRunSummary | None = None


class EvaluationExecuteResponse(_EvaluationBase):
    """POST /evaluations/runs/{run_id}/execute 成功响应（200；失败为 detail 错误）。"""

    ok: StrictBool
    run_id: StrictInt
    status: Literal["completed", "running"]


class EvaluationRecheckPreview(_EvaluationBase):
    """POST /evaluations/runs/{run_id}/recheck（dry_run=true）预览响应（6 键）。"""

    baseline_run_id: StrictInt
    target_count: StrictInt
    changed_count: StrictInt
    fingerprint: str
    judge_enabled: StrictBool
    note: str


# 复测 200 的两种互斥形状：dry_run=true → 预览；dry_run=false → run brief。
EvaluationRecheckResponse = EvaluationRecheckPreview | EvaluationRunSummary


class EvaluationQualityConclusion(_EvaluationBase):
    code: str
    severity: str
    label: str
    text: str


class EvaluationScope(_EvaluationBase):
    matched: StrictInt | None
    evaluated: StrictInt
    truncated: StrictBool
    limit: StrictInt


class EvaluationReviewSummary(_EvaluationBase):
    pending: StrictInt
    reviewed: StrictInt
    confirmed_issues: StrictInt
    confirmed_clean: StrictInt
    needs_info: StrictInt
    ai_signals: StrictInt
    unreviewed_unknown: StrictInt


class EvaluationTopFailedIssue(_EvaluationBase):
    code: str
    count: StrictInt


class EvaluationJudgeCalibrationGroup(_EvaluationBase):
    project_id: StrictInt | None
    # 历史兼容（P1-1）：分组键由 (target_snapshot.chain or run.target_type) 派生；迁移允许
    # evaluation_run.target_type=NULL，旧 JSON 会输出 null；不得因响应模型把历史行 200 变 500。
    target_type: str | None
    model: str
    prompt_version: str
    comparable: StrictInt
    agree: StrictInt
    disagree: StrictInt
    agreement_rate: StrictFloat
    calibrated: StrictBool


class EvaluationJudgeCalibration(_EvaluationBase):
    reviewed: StrictInt
    eligible: StrictInt
    comparable: StrictInt
    unavailable: StrictInt
    excluded: StrictInt
    agree: StrictInt
    disagree: StrictInt
    target: StrictInt
    agreement_rate: StrictFloat | None
    calibrated: StrictBool
    counts: dict[str, StrictInt]
    groups: list[EvaluationJudgeCalibrationGroup]
    note: str


class EvaluationRegressionSummary(_EvaluationBase):
    total: StrictInt
    confirmed: StrictInt
    draft: StrictInt
    dismissed: StrictInt
    last_status: dict[str, StrictInt]


class EvaluationComparisonItem(_EvaluationBase):
    target_ref: str | None
    sample_id: StrictInt
    title: str
    before: str | None
    after: str | None
    change: str
    resolved_issues: list[str]
    new_issues: list[str]
    content_changed: StrictBool = False


class EvaluationComparison(_EvaluationBase):
    baseline_run_id: StrictInt
    comparable: StrictBool
    note: str
    items: list[EvaluationComparisonItem]
    improved: StrictInt
    regressed: StrictInt
    unchanged: StrictInt
    mixed: StrictInt
    # 仅 comparable=true / 存在不可比样本时出现；未出现时由 exclude_unset 省略（不注入默认键）。
    # 出现时恒为 bool/int（不写 null），故声明非空默认值，前端可选非空字段即可精确匹配。
    context_changed: StrictBool = False
    not_comparable: StrictInt = 0


class EvaluationPriorReview(_EvaluationBase):
    run_id: StrictInt
    status: str
    note: str


class EvaluationEvidenceDocument(_EvaluationBase):
    id: StrictInt
    name: str
    version: StrictInt | None
    content_hash: str
    excerpt: str
    excerpt_only: StrictBool


class EvaluationEvidenceRequirement(_EvaluationBase):
    id: StrictInt
    title: str
    description: str | None
    document_id: StrictInt | None
    document_version_id: StrictInt | None


class EvaluationEvidenceRule(_EvaluationBase):
    id: StrictInt
    requirement_id: StrictInt
    name: str
    description: str | None


class EvaluationEvidenceSpec(_EvaluationBase):
    id: StrictInt
    document_id: StrictInt | None
    method: str
    path: str
    operation_id: str | None
    params_schema: dict[str, Any] | None
    request_body_schema: dict[str, Any] | None
    response_schema: dict[str, Any] | None
    responses: dict[str, Any] | None
    security: dict[str, Any] | None


class EvaluationEvidenceContext(_EvaluationBase):
    frozen: StrictBool
    note: str
    documents: list[EvaluationEvidenceDocument]
    requirements: list[EvaluationEvidenceRequirement]
    specs: list[EvaluationEvidenceSpec]
    rules: list[EvaluationEvidenceRule]
    # 金标参考答案快照是动态历史对象（dataset 快照 JSON，内部类型不由迁移/模型约束）。
    # 用动态 map 原样透传：既不改写/过滤历史证据，也避免非标准历史类型（如 steps 为对象、
    # version 为字符串）被强类型模型拒成 500；前端消费已知键，其余键/顺序原样保留。
    reference: dict[str, Any] | None


class EvaluationSample(_EvaluationBase):
    """样本通用 brief（12 键；人工复核响应）。"""

    id: StrictInt
    run_id: StrictInt
    target_ref: str | None
    target_snapshot: dict[str, Any]
    rule_results: dict[str, Any]
    reference_results: dict[str, Any]
    judge_results: dict[str, Any]
    overall_status: str | None
    issue_codes: list[str]
    human_review_status: str | None
    human_review_note: str
    human_review_minutes: StrictInt | None


class EvaluationSampleListItem(EvaluationSample):
    """样本列表/详情基础：12 键 + prior 两键；历史空 target_ref 页可能缺省（exclude_unset）。"""

    prior_review: EvaluationPriorReview | None = None
    prior_review_compatible: StrictBool = False


class EvaluationSampleDetail(EvaluationSampleListItem):
    evidence_context: EvaluationEvidenceContext
    previous_fields: dict[str, Any] | None = None


class EvaluationSamplePage(_EvaluationBase):
    items: list[EvaluationSampleListItem]
    total: StrictInt
    page: StrictInt
    size: StrictInt


class EvaluationRunReport(EvaluationRunSummary):
    """评测报告：run brief 24 键 + 报告 15 键（字段顺序同现响应）。"""

    issue_distribution: dict[str, StrictInt]
    not_applicable_reasons: dict[str, dict[str, StrictInt]]
    skipped_reasons: dict[str, dict[str, StrictInt]]
    sample_counts: dict[str, StrictInt]
    review_counts: dict[str, StrictInt]
    review_summary: EvaluationReviewSummary
    asset_status: dict[str, StrictInt]
    top_failed_issues: list[EvaluationTopFailedIssue]
    quality_conclusion: EvaluationQualityConclusion
    scope: EvaluationScope
    degraded: StrictBool
    degraded_message: str
    judge_calibration: EvaluationJudgeCalibration
    comparison: EvaluationComparison | None
    regression_summary: EvaluationRegressionSummary


class EvaluationError(_EvaluationBase):
    """400/404/409/500 业务错误（沿用现有 detail 字符串；422 沿用 FastAPI 默认）。"""

    detail: str


# ===========================================================================
# A2-3B（N2）：datasets / batches / sampling / judge-calibration / regressions
# ===========================================================================


class EvaluationDataset(_EvaluationBase):
    """金标数据集 brief（8 键；创建响应/列表/详情基础）。"""

    id: StrictInt
    project_id: StrictInt | None
    name: str
    description: str
    target_type: str | None
    version: StrictInt | None
    status: str | None
    # 迁移 0012 该列可空（历史行 created_at 可能为 NULL），按真实可空性声明，避免旧行 500。
    created_at: datetime | None


class EvaluationDatasetListItem(EvaluationDataset):
    """数据集列表项：brief 8 键 + sample_count（未删除样本数，含未确认；与 service.list_datasets 口径一致）。"""

    sample_count: StrictInt
    matched_count: StrictInt | None = None
    availability_note: str = ""


class EvaluationDatasetSample(_EvaluationBase):
    """数据集快照。仅在请求可用性时附 comparison_note，空串表示当前可对照。"""

    id: StrictInt
    sample_key: str
    requirement_id: StrictInt | None
    test_point_id: StrictInt | None
    # 迁移 0012 该列可空（server_default=0）；历史 raw NULL 按可空声明，避免详情 500。
    is_verified: StrictBool | None
    comparison_note: str = ""
    reference_case_snapshot: dict[str, Any]


class EvaluationDatasetDetail(EvaluationDataset):
    """数据集详情：brief 8 键 + samples 列表（服务端按 id 升序）。"""

    samples: list[EvaluationDatasetSample]


class EvaluationDatasetPage(_EvaluationBase):
    items: list[EvaluationDatasetListItem]
    total: StrictInt


class EvaluationBatch(_EvaluationBase):
    """功能用例生成批次选择器项；`GET /evaluations/batches` 为顶层数组（不包装成 items）。"""

    id: StrictInt
    sample_count: StrictInt
    started_at: datetime


class EvaluationSamplingPlanCounts(_EvaluationBase):
    random: StrictInt
    risk: StrictInt
    blind: StrictInt
    testcase: StrictInt


class EvaluationSamplingPlan(_EvaluationBase):
    """抽样计划：items 为需求/测试点动态快照（保留 chain/sample_kind/blind 等扩展键）。"""

    week: str
    items: list[dict[str, Any]]
    counts: EvaluationSamplingPlanCounts
    note: str


class EvaluationRegressionConstraint(_EvaluationBase):
    """回归约束 brief（创建/列表/确认响应；13 键）。"""

    id: StrictInt
    project_id: StrictInt | None
    document_id: StrictInt | None
    dataset_id: StrictInt | None
    chain: str
    case_type: str | None
    kind: str
    note: str
    evidence_quote: str
    status: str
    last_check_status: str
    last_checked_at: datetime | None
    created_at: datetime
    availability_note: str = ""
    match_available: StrictBool | None = None


class EvaluationRegressionList(_EvaluationBase):
    items: list[EvaluationRegressionConstraint]


class EvaluationRegressionMissingGolden(_EvaluationBase):
    count: StrictInt
    target_refs: list[str]


class EvaluationRegressionCheckViolation(EvaluationRegressionConstraint):
    """命中失败/不完整的约束：brief 13 键 + violations（target_ref 列表）+ 可选 missing_golden。"""

    violations: list[str]
    missing_golden: EvaluationRegressionMissingGolden | None = None


class EvaluationRegressionCheck(_EvaluationBase):
    checked: StrictInt
    failed: StrictInt
    passed: StrictInt
    skipped: StrictInt
    incomplete: StrictInt
    violations: list[EvaluationRegressionCheckViolation]
