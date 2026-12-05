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
  }>;
}

export function getExecution(id: number, params?: { page?: number; size?: number; status?: string }) {
  return http.get(`/executions/${id}`, { params }) as unknown as Promise<ExecutionDetail>;
}

export function exportPytestScript(data: Record<string, unknown>) {
  return http.post("/exports", data) as unknown as Promise<{ output: string; cases: number }>;
}
