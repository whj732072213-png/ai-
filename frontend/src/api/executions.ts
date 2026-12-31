import http from "./http";

/**
 * 接口执行响应契约（A2 第二组）：字段与后端 OpenAPI 的 Execution* schemas 对齐。
 *
 * 约定：
 * - `ExecutionSummary`（列表 20 键）、`ExecutionBrief`（详情 execution 16 键）、
 *   `ExecutionResult`（8 键）、`ExecutionPreview`（12 键）均为实际必填字段；可空字段显式 `| null`。
 * - `execution_mode` 为 `"independent" | "sequence"`；`selection_mode` 为 `"explicit" | "filtered"`。
 * - 创建端点兼容同步/后台两种结构：`ExecutionBackgroundResponse.status="running"`；
 *   `ExecutionSyncResponse.status` 仅终态且零用例时可省略（与后台分支互斥，可据 status 判别）。
 * - snapshot 为动态脱敏对象（`Record<string, unknown>`），任意嵌套键原样保留。
 * - 跨端检查见 `scripts/check-execution-contract.mjs`（复用项目契约检查核心，已接入 `npm run build`）。
 */
export interface CandidateObservation {
  plan_id: string;
  build: string;
  source: "manual";
  observed_at: string;
}

export interface ExecutionPage {
  items: ExecutionSummary[];
  total: number;
  page: number;
  size: number;
}

export interface ExecutionSummary {
  outcome_warning?: string | null;
  id: number;
  name: string;
  environment_id: number | null;
  environment_name: string;
  project_id: number | null;
  project_name: string;
  project_status: string;
  status: string;
  total: number;
  passed: number;
  failed: number;
  /** 开始时间（UTC 无时区 ISO 字符串；历史行/未开始可为 null） */
  started_at: string | null;
  /** 结束时间（UTC 无时区 ISO 字符串；运行中/历史行可为 null） */
  finished_at: string | null;
  allure_dir: string;
  execution_mode: "independent" | "sequence";
  error_code: string;
  error_summary: string;
  /** 服务端动态超时（秒，历史行为 NULL） */
  timeout_seconds: number | null;
  /** 筛选范围内被安全跳过的失效用例数（历史行为 NULL） */
  skipped_stale: number | null;
  /** 筛选范围内存在未解决冲突被跳过的用例数（历史行为 NULL） */
  skipped_conflict: number | null;
}

export interface ExecutionBrief {
  outcome_warning?: string | null;
  candidate?: CandidateObservation | null;
  id: number;
  status: string;
  total: number;
  passed: number;
  failed: number;
  allure_dir: string;
  execution_mode: "independent" | "sequence";
  case_ids: number[];
  error_code: string;
  return_code: number | null;
  error_summary: string;
  timeout_seconds: number | null;
  skipped_stale: number | null;
  skipped_conflict: number | null;
  project_id: number | null;
  project_name: string;
}

export interface AssertionDiagnosticValue {
  state: "visible" | "hidden" | "missing" | "null" | "unavailable";
  type?: string;
  value?: unknown;
}
export interface AssertionDiagnostic {
  assertion: number;
  kind: string;
  operator: string;
  field: string;
  unit?: string;
  expected: AssertionDiagnosticValue;
  actual: AssertionDiagnosticValue;
  delta?: number;
  reason: string;
}
export interface AssertionDiagnostics {
  version: 1;
  step?: number;
  http_status?: number;
  failed_total: number;
  items: AssertionDiagnostic[];
}
export interface ExecutionResult {
  result_id?: number | null;
  case_id: number | null;
  status: string;
  level: string;
  source: string;
  duration_ms: number;
  error_message: string;
  request_snapshot: Record<string, unknown>;
  response_snapshot: Record<string, unknown>;
}

export interface ExecutionFailureSummary {
  result_id: number;
  case_id: number | null;
  page: number;
  diagnostics: Record<string, unknown> | null;
}

export interface ExecutionDetail {
  execution: ExecutionBrief;
  total_results: number;
  results: ExecutionResult[];
  first_failure?: ExecutionFailureSummary | null;
}

export interface ExecutionPreviewCase {
  outcome_warning?: string | null;
  assertion_error?: string | null;
  id: number;
  /** 历史用例 version 列可空；保留真实可空性 */
  version: number | null;
  name: string;
  level: string;
}

export interface ExecutionPreview {
  environment_id?: number | null;
  allow_writes?: boolean | null;
  write_positions?: number[] | null;
  candidate_plan_id?: string | null;
  execution_mode: "independent" | "sequence";
  project_id: number | null;
  total: number;
  skipped_stale: number;
  skipped_conflict: number;
  selection_digest: string;
  selection_mode: "explicit" | "filtered";
  case_ids: number[];
  cases: ExecutionPreviewCase[];
  project_name: string;
  environment_name: string;
  base_url: string;
}

/** 同步执行（wait=true）：非空 12 键；零用例时无 status/error_code。 */
export interface ExecutionSyncResponse {
  execution_id: number;
  status?: "completed" | "failed" | "cancelled";
  total: number;
  passed: number;
  failed: number;
  allure_dir: string;
  error_code?: string;
  returncode: number;
  stdout: string;
  skipped_stale: number;
  skipped_conflict: number;
  timeout_seconds: number;
}

/** 后台执行（wait=false）：立即返回 6 键。 */
export interface ExecutionBackgroundResponse {
  execution_id: number;
  status: "running";
  total: number;
  skipped_stale: number;
  skipped_conflict: number;
  timeout_seconds: number;
}

export type ExecutionCreateResponse = ExecutionSyncResponse | ExecutionBackgroundResponse;

export interface ExecutionCancelResponse {
  cancelled: true;
  execution_id: number;
  status: "cancelled";
}

export function cancelExecution(id: number): Promise<ExecutionCancelResponse> {
  return http.post(`/executions/${id}/cancel`) as unknown as Promise<ExecutionCancelResponse>;
}

export function listExecutions(params?: Record<string, unknown>, config?: Record<string, unknown>): Promise<ExecutionPage> {
  return http.get("/executions", { params, ...(config || {}) }) as unknown as Promise<ExecutionPage>;
}

export function createExecution(data: Record<string, unknown>): Promise<ExecutionCreateResponse> {
  return http.post("/executions", data, { timeout: 660000 }) as unknown as Promise<ExecutionCreateResponse>;
}

export function previewExecution(data: Record<string, unknown>): Promise<ExecutionPreview> {
  return http.post("/executions/preview", data, { params: { include_diagnostics: true } }) as unknown as Promise<ExecutionPreview>;
}

export function getExecution(
  id: number,
  params?: { page?: number; size?: number; status?: string; include_diagnostics?: boolean },
  config?: Record<string, unknown>,
): Promise<ExecutionDetail> {
  return http.get(`/executions/${id}`, { params, ...(config || {}) }) as unknown as Promise<ExecutionDetail>;
}

export function exportPytestScript(data: Record<string, unknown>) {
  return http.post("/exports", data) as unknown as Promise<{ output: string; cases: number }>;
}
