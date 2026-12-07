import http from "./http";

export interface EvaluationRunSummary {
  id: number;
  project_id: number | null;
  name: string;
  target_type: string;
  source_type: string;
  source_ref: string | null;
  status: string;
  total_samples: number;
  completed_samples: number;
  failed_samples: number;
  skipped_samples: number;
  metric_summary: Record<string, any>;
  error_message: string;
  progress: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface EvaluationSample {
  id: number;
  run_id: number;
  target_ref: string;
  target_snapshot: Record<string, any>;
  rule_results: Record<string, any>;
  reference_results: Record<string, any>;
  judge_results: Record<string, any>;
  overall_status: string;
  issue_codes: string[];
  human_review_status: string | null;
  human_review_note: string;
}

export interface EvaluationDataset {
  id: number;
  project_id: number | null;
  name: string;
  description: string;
  target_type: string;
  version: number;
  status: string;
  created_at: string;
}

export function evaluationOverview(projectId?: number) {
  return http.get("/evaluations/overview", { params: { project_id: projectId } }) as unknown as Promise<{
    total_runs: number;
    total_samples: number;
    latest_run: EvaluationRunSummary | null;
  }>;
}

export function listEvaluationBatches(projectId?: number) {
  return http.get("/evaluations/batches", { params: { project_id: projectId } }) as unknown as Promise<
    { id: number; sample_count: number; started_at: string | null }[]
  >;
}

export function listEvaluationRuns(params?: Record<string, unknown>) {
  return http.get("/evaluations/runs", { params }) as unknown as Promise<{
    items: EvaluationRunSummary[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function createEvaluationRun(data: Record<string, unknown>) {
  return http.post("/evaluations/runs", data) as unknown as Promise<EvaluationRunSummary>;
}

export function getEvaluationRun(id: number) {
  return http.get(`/evaluations/runs/${id}`) as unknown as Promise<EvaluationRunSummary>;
}

export function executeEvaluationRun(id: number) {
  return http.post(`/evaluations/runs/${id}/execute`) as unknown as Promise<{ ok: boolean; run_id: number; status: string }>;
}

export function getEvaluationReport(id: number) {
  return http.get(`/evaluations/runs/${id}/report`) as unknown as Promise<EvaluationRunSummary & { issue_distribution: Record<string, number> }>;
}

export function listEvaluationSamples(id: number, params?: Record<string, unknown>) {
  return http.get(`/evaluations/runs/${id}/samples`, { params }) as unknown as Promise<{
    items: EvaluationSample[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function reviewEvaluationSample(runId: number, sampleId: number, data: Record<string, unknown>) {
  return http.patch(`/evaluations/runs/${runId}/samples/${sampleId}/review`, data) as unknown as Promise<EvaluationSample>;
}

export function createEvaluationDataset(data: Record<string, unknown>) {
  return http.post("/evaluations/datasets", data) as unknown as Promise<EvaluationDataset>;
}

export function listEvaluationDatasets(params?: Record<string, unknown>) {
  return http.get("/evaluations/datasets", { params }) as unknown as Promise<{ items: EvaluationDataset[]; total: number }>;
}

export function getEvaluationDataset(id: number) {
  return http.get(`/evaluations/datasets/${id}`) as unknown as Promise<EvaluationDataset & { samples: Record<string, any>[] }>;
}

// ---------------- docs/plans/29 阶段 2/3/4：抽样、评审校准、缺陷回灌 ----------------

export function getSamplingPlan(projectId: number, week?: string) {
  return http.get("/evaluations/sampling-plan", { params: { project_id: projectId, week } }) as unknown as Promise<{
    week: string;
    items: Record<string, any>[];
    counts: Record<string, number>;
    note: string;
  }>;
}

export function createSamplingRun(data: { project_id: number; week?: string }) {
  return http.post("/evaluations/sampling", data) as unknown as Promise<EvaluationRunSummary>;
}

export function getJudgeCalibration() {
  return http.get("/evaluations/judge-calibration") as unknown as Promise<{
    reviewed: number;
    target: number;
    calibrated: boolean;
    counts: Record<string, number>;
    note: string;
  }>;
}

export function listRegressions(projectId?: number) {
  return http.get("/evaluations/regressions", { params: { project_id: projectId } }) as unknown as Promise<{
    items: Record<string, any>[];
  }>;
}

export function createRegression(data: Record<string, unknown>) {
  return http.post("/evaluations/regressions", data) as unknown as Promise<Record<string, any>>;
}

export function patchRegression(id: number, status: string) {
  return http.patch(`/evaluations/regressions/${id}`, { status }) as unknown as Promise<Record<string, any>>;
}

export function checkRegressions(projectId?: number) {
  return http.post("/evaluations/regressions/check", {}, { params: { project_id: projectId } }) as unknown as Promise<{
    checked: number;
    passed: number;
    failed: number;
    skipped: number;
  }>;
}
