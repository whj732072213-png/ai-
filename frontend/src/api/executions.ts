import http from "./http";

export interface ExecutionSummary {
  id: number;
  name: string;
  environment_id: number | null;
  environment_name: string;
  status: string;
  total: number;
  passed: number;
  failed: number;
  started_at: string | null;
  finished_at: string | null;
  allure_dir: string;
  error_code?: string;
  error_summary?: string;
  /** P1-2：服务端动态超时（秒，历史行为 NULL，前端回退本地公式） */
  timeout_seconds?: number | null;
  /** P2-4：筛选范围内被安全跳过的失效用例数（历史行为 NULL） */
  skipped_stale?: number | null;
  /** B2：筛选范围内存在未解决冲突被跳过的用例数 */
  skipped_conflict?: number | null;
}

export interface ExecutionResult {
  case_id: number | null;
  status: string;
  level: string;
  source: string;
  duration_ms: number;
  error_message: string;
  request_snapshot: Record<string, unknown>;
  response_snapshot: Record<string, unknown>;
}

export interface ExecutionDetail {
  total_results?: number;
  execution: {
    id: number;
    status: string;
    total: number;
    passed: number;
    failed: number;
    allure_dir: string;
    error_code?: string;
    return_code?: number | null;
    error_summary?: string;
    timeout_seconds?: number | null;
    skipped_stale?: number | null;
    skipped_conflict?: number | null;
  };
  results: ExecutionResult[];
}

export function cancelExecution(id: number) {
  return http.post(`/executions/${id}/cancel`) as unknown as Promise<{
    cancelled: boolean;
    execution_id: number;
    status: string;
  }>;
}

export function listExecutions(params?: Record<string, unknown>) {
  return http.get("/executions", { params }) as unknown as Promise<{
    items: ExecutionSummary[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function createExecution(data: Record<string, unknown>) {
  return http.post("/executions", data, { timeout: 660000 }) as unknown as Promise<{
    execution_id: number;
    status?: string;
    total: number;
    passed?: number;
    failed?: number;
    allure_dir?: string;
    returncode?: number;
    stdout?: string;
    /** P1-2：服务端动态超时（秒），前端轮询上限使用该值 */
    timeout_seconds?: number | null;
    /** P2-4：失效用例跳过数 */
    skipped_stale?: number | null;
    /** B2：冲突用例跳过数 */
    skipped_conflict?: number | null;
  }>;
}

export function getExecution(id: number, params?: { page?: number; size?: number; status?: string }) {
  return http.get(`/executions/${id}`, { params }) as unknown as Promise<ExecutionDetail>;
}

export function exportPytestScript(data: Record<string, unknown>) {
  return http.post("/exports", data) as unknown as Promise<{ output: string; cases: number }>;
}
