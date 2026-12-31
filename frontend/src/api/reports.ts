import type { CandidateObservation } from "./executions";
// 需求覆盖与统一只读报告（方案 59 · 迭代 3）
import http from "./http";

export interface CoverageRequirement {
  id: number;
  title: string;
  module_name: string;
  priority: string;
  review_status: string;
  stale: boolean;
  document_id: number;
  project_id: number | null;
}

export interface CoverageSource {kind:"api"|"e2e"; asset_id:number; run_id:number; result_id?:number}
export interface CoverageLastExecution {
  result_id?: number;
  kind: "api" | "e2e";
  execution_id?: number;
  run_id?: number;
  case_id?: number;
  scenario_id?: number;
  status: string;
  finished_at: string | null;
}

export interface CoverageItem {
  requirement: CoverageRequirement;
  counts: {
    testpoints: number;
    unreviewed_points?: number;
    cases: number;
    unreviewed_cases?: number;
    functional_cases: number;
    api_cases: number;
    approved_cases: number;
    scenarios: number;
    approved_scenarios: number;
  };
  evidence?: {
    total: number;
    passed: number;
    failed: number;
    review: number;
    missing: number;
    issues: string[];
    release_authorized: false;
    retry_sources?: CoverageSource[];
    failure_sources?: CoverageSource[];
  };
  coverage_state: string;
  coverage_label: string;
  executed: boolean;
  last_execution: CoverageLastExecution | null;
}

export interface CoverageResult {
  summary: Record<string, number | string>;
  items: CoverageItem[];
  uncovered: { id: number; title: string; state: string }[];
  filters: { project_id: number | null; document_id: number | null; module: string | null };
}

export interface TraceResult {
  requirement: CoverageRequirement & { description: string };
  testpoints: { id: number; title: string; review_status: string; stale: boolean; category: string; priority: string }[];
  cases: {
    id: number;
    name: string;
    case_type: string;
    status: string;
    stale: boolean;
    version: number;
    steps_count: number;
    expected_result: string;
    last_execution: { execution_id: number; result_id?:number; status: string; finished_at: string | null } | null;
  }[];
  scenarios: {
    id: number;
    name: string;
    code: string;
    review_status: string;
    requires_write: boolean;
    source_type: string;
    source_test_case_id: number | null;
    current_version: number;
    enabled?:boolean;
    last_run: { id: number; status: string; finished_at: string | null } | null;
  }[];
  api_executions: {
    execution_id: number;
    result_id?:number;
    case_id: number | null;
    status: string;
    finished_at: string | null;
    error_message: string;
  }[];
  e2e_runs: {
    id: number;
    status: string;
    finished_at: string | null;
    duration_ms: number;
    passed_count: number;
    failed_count: number;
    error_count: number;
    skipped_count: number;
    scenario_ids: number[];
    artifacts: { id: number; artifact_type: string; file_size: number; download_url: string }[];
  }[];
}

export const getCoverage = (params?: Record<string, unknown>) =>
  http.get("/reports/coverage", { params }) as unknown as Promise<CoverageResult>;

export const getRequirementTrace = (requirementId: number) =>
  http.get(`/reports/requirements/${requirementId}/trace`) as unknown as Promise<TraceResult>;

export interface CandidateScope {
  project_id: number;
  environment_id: number;
  case_ids: number[];
  probe_case_id?: number | null;
  owner: string;
  build: string;
}
export interface CandidatePlan extends CandidateScope {
  plan_id: string;
  frozen_at: string;
  boundary: number;
  inputs: { id: number; version: number }[];
  seal: string;
  target: string;
}
export interface BuildSample {
  status: "matched" | "mismatch" | "unavailable";
  at: string;
}
export interface CandidateResult {
  state: "passed" | "needs_review" | "insufficient" | "blocked";
  release_authorized: false;
  passed: number;
  total: number;
  reasons: string[];
  items: { id: number; version: number; status: string; execution_id: number | null; failure_id: number | null; observation?: CandidateObservation;
    build_checks?: { before?: BuildSample; after?: BuildSample } }[];
  verified_at: string;
}

export const freezeCandidate = (scope: CandidateScope) =>
  http.post("/reports/candidate/freeze", scope) as unknown as Promise<CandidatePlan>;
export const assessCandidate = (payload: {
  plan: CandidatePlan; observed_build: string; reviewer: string; cleanup_confirmed: boolean;
}) => http.post("/reports/candidate/assess", payload) as unknown as Promise<CandidateResult>;
