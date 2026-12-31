import http from "./http";

/**
 * 评测中心响应契约（A2-3A）：与后端 `app/schemas/evaluations.py` / OpenAPI 对齐。
 *
 * 约定：
 * - 固定字段显式声明；动态/历史 JSON 保持 `Record<string, any>`（config_snapshot、metric_summary、
 *   target_snapshot、rule_results/reference_results/judge_results、证据快照内容等）原样透传。
 * - 端点形状分开建模：`EvaluationSample`（复核响应 12 键）→ `EvaluationSampleListItem`（列表/详情基础
 *   + 可选 prior_review*）→ `EvaluationSampleDetail`（+ 必填 evidence_context）；不把详情字段塞进公共类型。
 * - 后端可空/条件键如实声明（如 target_ref/overall_status/source_type/created_at、comparison 动态计数）：
 *   不通过全可选或 any 绕过固定字段检查。
 * - 跨端检查见 `scripts/check-evaluation-contract.mjs`（复用 `contracts/lib/` 公共核心，已接入构建门禁）。
 */

export interface EvaluationRunSummary {
  id: number;
  project_id: number | null;
  name: string;
  target_type: string | null;
  source_type: string | null;
  source_ref: string | null;
  dataset_id: number | null;
  dataset_version: number | null;
  status: string | null;
  config_snapshot: Record<string, any>;
  context_frozen: boolean;
  total_samples: number | null;
  scope_total: number;
  scope_truncated: boolean;
  calibration_eligible: boolean;
  completed_samples: number | null;
  failed_samples: number | null;
  skipped_samples: number | null;
  metric_summary: Record<string, any>;
  error_message: string;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  progress: number;
}

export interface EvaluationRunPage {
  items: EvaluationRunSummary[];
  pending_counts?: Record<string, number> | null;
  basis_review_counts?: Record<string, number> | null;
  total: number;
  page: number;
  size: number;
}

export interface EvaluationOverview {
  total_runs: number;
  total_samples: number;
  latest_run: EvaluationRunSummary | null;
  pending_runs?: number | null;
  pending_samples?: number | null;
  resume_pending?: number | null;
  resume_run?: EvaluationRunSummary | null;
}

export interface EvaluationExecuteResponse {
  ok: boolean;
  run_id: number;
  status: "completed" | "running";
}

export interface EvaluationRecheckPreview {
  baseline_run_id: number;
  target_count: number;
  changed_count: number;
  fingerprint: string;
  judge_enabled: boolean;
  note: string;
}

export interface EvaluationQualityConclusion {
  code: string;
  severity: string;
  label: string;
  text: string;
}

export interface EvaluationScope {
  matched: number | null;
  evaluated: number;
  truncated: boolean;
  limit: number;
}

export interface EvaluationReviewSummary {
  pending: number;
  reviewed: number;
  confirmed_issues: number;
  confirmed_clean: number;
  needs_info: number;
  ai_signals: number;
  unreviewed_unknown: number;
}

export interface EvaluationTopFailedIssue {
  code: string;
  count: number;
}

export interface EvaluationJudgeCalibrationGroup {
  project_id: number | null;
  target_type: string | null;
  model: string;
  prompt_version: string;
  comparable: number;
  agree: number;
  disagree: number;
  agreement_rate: number;
  calibrated: boolean;
}

export interface EvaluationJudgeCalibration {
  reviewed: number;
  eligible: number;
  comparable: number;
  unavailable: number;
  excluded: number;
  agree: number;
  disagree: number;
  target: number;
  agreement_rate: number | null;
  calibrated: boolean;
  counts: Record<string, number>;
  groups: EvaluationJudgeCalibrationGroup[];
  note: string;
}

export interface EvaluationRegressionSummary {
  total: number;
  confirmed: number;
  draft: number;
  dismissed: number;
  last_status: Record<string, number>;
}

export interface EvaluationComparisonItem {
  target_ref: string | null;
  sample_id: number;
  title: string;
  before: string | null;
  after: string | null;
  change: string;
  resolved_issues: string[];
  new_issues: string[];
  content_changed?: boolean;
}

export interface EvaluationComparison {
  baseline_run_id: number;
  comparable: boolean;
  note: string;
  items: EvaluationComparisonItem[];
  improved: number;
  regressed: number;
  unchanged: number;
  mixed: number;
  context_changed?: boolean;
  not_comparable?: number;
}

export interface EvaluationRunReport {
  id: number;
  project_id: number | null;
  name: string;
  target_type: string | null;
  source_type: string | null;
  source_ref: string | null;
  dataset_id: number | null;
  dataset_version: number | null;
  status: string | null;
  config_snapshot: Record<string, any>;
  context_frozen: boolean;
  total_samples: number | null;
  scope_total: number;
  scope_truncated: boolean;
  calibration_eligible: boolean;
  completed_samples: number | null;
  failed_samples: number | null;
  skipped_samples: number | null;
  metric_summary: Record<string, any>;
  error_message: string;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  progress: number;
  issue_distribution: Record<string, number>;
  not_applicable_reasons: Record<string, Record<string, number>>;
  skipped_reasons: Record<string, Record<string, number>>;
  sample_counts: Record<string, number>;
  review_counts: Record<string, number>;
  review_summary: EvaluationReviewSummary;
  asset_status: Record<string, number>;
  top_failed_issues: EvaluationTopFailedIssue[];
  quality_conclusion: EvaluationQualityConclusion;
  scope: EvaluationScope;
  degraded: boolean;
  degraded_message: string;
  judge_calibration: EvaluationJudgeCalibration;
  comparison: EvaluationComparison | null;
  regression_summary: EvaluationRegressionSummary;
}

export interface EvaluationPriorReview {
  run_id: number;
  status: string;
  note: string;
}

export interface EvaluationEvidenceDocument {
  id: number;
  name: string;
  version: number | null;
  content_hash: string;
  excerpt: string;
  excerpt_only: boolean;
}

export interface EvaluationEvidenceRequirement {
  id: number;
  title: string;
  description: string | null;
  document_id: number | null;
  document_version_id: number | null;
}

export interface EvaluationEvidenceRule {
  id: number;
  requirement_id: number;
  name: string;
  description: string | null;
}

export interface EvaluationEvidenceSpec {
  id: number;
  document_id: number | null;
  method: string;
  path: string;
  operation_id: string | null;
  params_schema: Record<string, any> | null;
  request_body_schema: Record<string, any> | null;
  response_schema: Record<string, any> | null;
  responses: Record<string, any> | null;
  security: Record<string, any> | null;
}

export interface EvaluationEvidenceContext {
  frozen: boolean;
  note: string;
  documents: EvaluationEvidenceDocument[];
  requirements: EvaluationEvidenceRequirement[];
  specs: EvaluationEvidenceSpec[];
  rules: EvaluationEvidenceRule[];
  /** 金标参考答案快照：动态历史对象，已知键（name/steps/expected_result 等）由页面按需消费，其余键/顺序原样保留。 */
  reference: Record<string, any> | null;
}

/** 样本通用 brief（12 键；人工复核响应）。 */
export interface EvaluationSample {
  id: number;
  run_id: number;
  target_ref: string | null;
  target_snapshot: Record<string, any>;
  rule_results: Record<string, any>;
  reference_results: Record<string, any>;
  judge_results: Record<string, any>;
  overall_status: string | null;
  issue_codes: string[];
  human_review_status: string | null;
  human_review_note: string;
  human_review_minutes: number | null;
}

/** 样本列表/详情基础：12 键 + prior 两键（历史空 target_ref 页可能缺省）。 */
export interface EvaluationSampleListItem {
  id: number;
  run_id: number;
  target_ref: string | null;
  target_snapshot: Record<string, any>;
  rule_results: Record<string, any>;
  reference_results: Record<string, any>;
  judge_results: Record<string, any>;
  overall_status: string | null;
  issue_codes: string[];
  human_review_status: string | null;
  human_review_note: string;
  human_review_minutes: number | null;
  prior_review?: EvaluationPriorReview | null;
  prior_review_compatible?: boolean;
}

/** 样本详情：12 键 + prior 两键 + 必填 evidence_context。 */
export interface EvaluationSampleDetail {
  id: number;
  run_id: number;
  target_ref: string | null;
  target_snapshot: Record<string, any>;
  rule_results: Record<string, any>;
  reference_results: Record<string, any>;
  judge_results: Record<string, any>;
  overall_status: string | null;
  issue_codes: string[];
  human_review_status: string | null;
  human_review_note: string;
  human_review_minutes: number | null;
  prior_review?: EvaluationPriorReview | null;
  prior_review_compatible?: boolean;
  evidence_context: EvaluationEvidenceContext;
  previous_fields?: Record<string, any> | null;
}

export interface EvaluationSamplePage {
  items: EvaluationSampleListItem[];
  total: number;
  page: number;
  size: number;
}

export type EvaluationRecheckResponse = EvaluationRecheckPreview | EvaluationRunSummary;

export function evaluationOverview(projectId?: number, includePending = false): Promise<EvaluationOverview> {
  return http.get("/evaluations/overview", {
    params: { project_id: projectId, include_pending: includePending || undefined },
  }) as unknown as Promise<EvaluationOverview>;
}

export function listEvaluationBatches(projectId?: number, targetType?: string): Promise<EvaluationBatch[]> {
  return http.get("/evaluations/batches", { params: { project_id: projectId, target_type: targetType } }) as unknown as Promise<EvaluationBatch[]>;
}

export function listEvaluationRuns(params?: Record<string, unknown>): Promise<EvaluationRunPage> {
  return http.get("/evaluations/runs", { params }) as unknown as Promise<EvaluationRunPage>;
}

export function createEvaluationRun(data: Record<string, unknown>): Promise<EvaluationRunSummary> {
  return http.post("/evaluations/runs", data) as unknown as Promise<EvaluationRunSummary>;
}

export function getEvaluationRun(id: number): Promise<EvaluationRunSummary> {
  return http.get(`/evaluations/runs/${id}`) as unknown as Promise<EvaluationRunSummary>;
}

export function executeEvaluationRun(id: number, wait = false): Promise<EvaluationExecuteResponse> {
  return http.post(`/evaluations/runs/${id}/execute`, undefined, {
    params: wait ? { wait: true } : {},
  }) as unknown as Promise<EvaluationExecuteResponse>;
}

export function getEvaluationReport(id: number): Promise<EvaluationRunReport> {
  return http.get(`/evaluations/runs/${id}/report`) as unknown as Promise<EvaluationRunReport>;
}

export function listEvaluationSamples(id: number, params?: Record<string, unknown>): Promise<EvaluationSamplePage> {
  return http.get(`/evaluations/runs/${id}/samples`, { params }) as unknown as Promise<EvaluationSamplePage>;
}

export function reviewEvaluationSample(
  runId: number,
  sampleId: number,
  data: Record<string, unknown>,
): Promise<EvaluationSample> {
  return http.patch(`/evaluations/runs/${runId}/samples/${sampleId}/review`, data) as unknown as Promise<EvaluationSample>;
}

// ---------------- docs/plans/29 阶段 2/3/4：A2-3B 辅助接口（N2 契约加固） ----------------

export interface EvaluationDataset {
  id: number;
  project_id: number | null;
  name: string;
  description: string;
  target_type: string | null;
  version: number | null;
  status: string | null;
  created_at: string | null;
}

export interface EvaluationDatasetListItem {
  id: number;
  project_id: number | null;
  name: string;
  description: string;
  target_type: string | null;
  version: number | null;
  status: string | null;
  created_at: string | null;
  sample_count: number;
  matched_count?: number | null;
  availability_note?: string;
}

export interface EvaluationDatasetSample {
  id: number;
  sample_key: string;
  requirement_id: number | null;
  test_point_id: number | null;
  is_verified: boolean | null;
  comparison_note?: string;
  reference_case_snapshot: Record<string, any>;
}

export interface EvaluationDatasetDetail {
  id: number;
  project_id: number | null;
  name: string;
  description: string;
  target_type: string | null;
  version: number | null;
  status: string | null;
  created_at: string | null;
  samples: EvaluationDatasetSample[];
}

export interface EvaluationDatasetPage {
  items: EvaluationDatasetListItem[];
  total: number;
}

export interface EvaluationBatch {
  id: number;
  sample_count: number;
  started_at: string;
}

export interface EvaluationSamplingPlanCounts {
  random: number;
  risk: number;
  blind: number;
  testcase: number;
}

export interface EvaluationSamplingPlan {
  week: string;
  items: Record<string, any>[];
  counts: EvaluationSamplingPlanCounts;
  note: string;
}

export interface EvaluationRegressionConstraint {
  id: number;
  project_id: number | null;
  document_id: number | null;
  dataset_id: number | null;
  chain: string;
  case_type: string | null;
  kind: string;
  note: string;
  evidence_quote: string;
  status: string;
  last_check_status: string;
  last_checked_at: string | null;
  created_at: string;
  availability_note?: string;
  match_available?: boolean | null;
}

export interface EvaluationRegressionList {
  items: EvaluationRegressionConstraint[];
}

export interface EvaluationRegressionMissingGolden {
  count: number;
  target_refs: string[];
}

export interface EvaluationRegressionCheckViolation {
  id: number;
  project_id: number | null;
  document_id: number | null;
  dataset_id: number | null;
  chain: string;
  case_type: string | null;
  kind: string;
  note: string;
  evidence_quote: string;
  status: string;
  last_check_status: string;
  last_checked_at: string | null;
  created_at: string;
  violations: string[];
  missing_golden?: EvaluationRegressionMissingGolden | null;
}

export interface EvaluationRegressionCheck {
  checked: number;
  failed: number;
  passed: number;
  skipped: number;
  incomplete: number;
  violations: EvaluationRegressionCheckViolation[];
}

export function createEvaluationDataset(data: Record<string, unknown>): Promise<EvaluationDataset> {
  return http.post("/evaluations/datasets", data) as unknown as Promise<EvaluationDataset>;
}

export function listEvaluationDatasets(params?: Record<string, unknown>): Promise<EvaluationDatasetPage> {
  return http.get("/evaluations/datasets", { params: { ...params, availability: true } }) as unknown as Promise<EvaluationDatasetPage>;
}

export function getEvaluationDataset(id: number): Promise<EvaluationDatasetDetail> {
  return http.get(`/evaluations/datasets/${id}`, { params: { availability: true } }) as unknown as Promise<EvaluationDatasetDetail>;
}

export function getSamplingPlan(projectId: number, week?: string): Promise<EvaluationSamplingPlan> {
  return http.get("/evaluations/sampling-plan", { params: { project_id: projectId, week } }) as unknown as Promise<EvaluationSamplingPlan>;
}

export function createSamplingRun(data: { project_id: number; week?: string; judge_enabled?: boolean }): Promise<EvaluationRunSummary> {
  return http.post("/evaluations/sampling", data) as unknown as Promise<EvaluationRunSummary>;
}

export function getJudgeCalibration(projectId?: number): Promise<EvaluationJudgeCalibration> {
  return http.get("/evaluations/judge-calibration", { params: { project_id: projectId } }) as unknown as Promise<EvaluationJudgeCalibration>;
}

export function listRegressions(projectId?: number): Promise<EvaluationRegressionList> {
  return http.get("/evaluations/regressions", { params: { project_id: projectId } }) as unknown as Promise<EvaluationRegressionList>;
}

export function createRegression(data: Record<string, unknown>): Promise<EvaluationRegressionConstraint> {
  return http.post("/evaluations/regressions", data) as unknown as Promise<EvaluationRegressionConstraint>;
}

export function patchRegression(id: number, status: string): Promise<EvaluationRegressionConstraint> {
  return http.patch(`/evaluations/regressions/${id}`, { status }) as unknown as Promise<EvaluationRegressionConstraint>;
}

export function checkRegressions(projectId?: number): Promise<EvaluationRegressionCheck> {
  return http.post("/evaluations/regressions/check", {}, { params: { project_id: projectId } }) as unknown as Promise<EvaluationRegressionCheck>;
}

export function getEvaluationSample(runId: number, sampleId: number, reveal = false): Promise<EvaluationSampleDetail> {
  return http.get(`/evaluations/runs/${runId}/samples/${sampleId}`, { params: reveal ? { reveal: true } : {} }) as unknown as Promise<EvaluationSampleDetail>;
}

export function recheckEvaluationRun(
  id: number,
  data: { dry_run: boolean; expected_fingerprint?: string },
): Promise<EvaluationRecheckResponse> {
  return http.post(`/evaluations/runs/${id}/recheck`, data) as unknown as Promise<EvaluationRecheckResponse>;
}

export interface EvaluationCandidate {
  id: number;
  title: string;
  priority: string;
  status: string;
}

export interface EvaluationCandidatePage {
  items: EvaluationCandidate[];
  total: number;
  page: number;
  size: number;
}

export function listEvaluationCandidates(params: {
  project_id: number;
  target_type: string;
  source_type?: string;
  source_ref?: string;
  page: number;
  size: number;
  q?: string;
  priority?: string;
  approved_only?: boolean;
  shuffle?: boolean;
}): Promise<EvaluationCandidatePage> {
  return http.get("/evaluations/candidates", { params, silent: true } as any) as unknown as Promise<EvaluationCandidatePage>;
}
