import http from "./http";

export interface TestCase {
  id: number;
  test_point_id: number;
  project_id: number | null;
  requirement_id: number | null;
  module_name: string;
  name: string;
  case_type: string;
  level: string;
  status: string;
  preconditions: string[];
  steps: string[];
  test_data: Record<string, unknown>;
  expected_result: string;
  locked: boolean;
  manual_edited: boolean;
  version: number;
  stale?: boolean;
  rule_refs: { rule_id: number; name: string; explicit: boolean }[];
  scenario_type: string;
  quality_issues: string[];
  reasoning_type: string;
  evidence: { quote: string; section: string }[];
  review_reason: string | null;
}

export interface TestCaseDetail extends TestCase {
  requirement_title: string;
  testpoint_title: string;
  // 接口用例请求/断言（详情端点下发；功能用例为 null/[]）
  request?: Record<string, unknown> | null;
  assertions?: { type?: string; path?: string | null; expect?: unknown }[];
}

export function listTestcases(params?: Record<string, unknown>) {
  return http.get("/testcases", { params }) as unknown as Promise<{
    items: TestCase[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getTestcase(id: number) {
  return http.get(`/testcases/${id}`) as unknown as Promise<TestCaseDetail>;
}

export function listCaseVersions(id: number) {
  return http.get(`/testcases/${id}/versions`) as unknown as Promise<
    { version: number; change_source: string; reason: string; snapshot: Record<string, unknown>; created_at: string }[]
  >;
}

export function rollbackCase(id: number, version: number) {
  return http.post(`/testcases/${id}/rollback`, { version, reason: `回滚到 v${version}` }) as unknown as Promise<Record<string, unknown>>;
}

export function patchTestcase(id: number, data: Record<string, unknown>) {
  return http.patch(`/testcases/${id}`, data) as unknown as Promise<Record<string, unknown>>;
}

export function deleteTestcase(id: number, confirm = false) {
  return http.delete(`/testcases/${id}`, { params: { confirm } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function bulkReviewTestcases(data: Record<string, unknown>) {
  return http.post("/testcases/bulk-review", data) as unknown as Promise<Record<string, unknown>>;
}

export function bulkDeleteTestcases(ids: number[], confirm = false) {
  return http.post("/testcases/bulk-delete", { ids, confirm }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function exportTestcasesExcel(data: Record<string, unknown>) {
  return http.post("/testcases/export-excel", data) as unknown as Promise<{
    output: string;
    count: number;
  }>;
}
