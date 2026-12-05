import http from "./http";

export interface TestPoint {
  id: number;
  api_spec_id: number | null;
  project_id: number | null;
  requirement_id: number | null;
  module_name: string;
  title: string;
  description: string;
  source: string;
  category: string;
  priority: string;
  expected_behavior: string;
  review_status: string;
  review_reason?: string;
  preconditions: string[];
  locked: boolean;
  manual_edited: boolean;
  stale?: boolean;
}

export interface TestPointDetail extends TestPoint {
  sources: string[];
  rule_refs: { rule_id: number; name: string; explicit: boolean }[];
  evidence: { quote: string; section: string; page: number | null; paragraph: number | null }[];
  reasoning_type: string;
  requirement_title: string;
  preconditions: string[];
  version: number;
}

export function listTestpoints(params?: Record<string, unknown>) {
  return http.get("/testpoints", { params }) as unknown as Promise<{
    items: TestPoint[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getTestpoint(id: number) {
  return http.get(`/testpoints/${id}`) as unknown as Promise<TestPointDetail>;
}

export function generateRequirementTestpoints(requirementId: number, dryRun = false, wait = false) {
  return http.post(`/requirements/${requirementId}/testpoints/generate`, { dry_run: dryRun, wait }) as unknown as Promise<{
    job_id: number | null;
    status?: string;
    stats: Record<string, any>;
  }>;
}

export function generateBulkTestpoints(requirementIds: number[], dryRun = false, wait = false) {
  return http.post("/requirements/testpoints/generate-bulk", {
    requirement_ids: requirementIds,
    dry_run: dryRun,
    wait,
  }) as unknown as Promise<{
    job_id: number | null;
    status?: string;
    succeeded?: number;
    failed?: number;
    skipped?: number;
    results?: { requirement_id: number; status: string; message?: string; stats?: Record<string, any> }[];
  }>;
}

export function patchTestpoint(id: number, data: Record<string, unknown>) {
  // B3 编辑补复核原因：PointPatch 已支持 review_reason，data 透传即可（TestPoint.review_reason 已含类型）
  return http.patch(`/testpoints/${id}`, data) as unknown as Promise<Record<string, unknown>>;
}

export function deleteTestpoint(id: number, confirm = false) {
  return http.delete(`/testpoints/${id}`, { params: { confirm } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

// B2 批量审核跳过失效：后端返回实际 affected 与 skipped（stale 条目前后端均跳过）
export function bulkReviewTestpoints(data: Record<string, unknown>) {
  return http.post("/testpoints/bulk-review", data) as unknown as Promise<{
    affected?: number;
    skipped?: number;
    needs_review?: number;
    stale?: number;
  }>;
}

export function bulkDeleteTestpoints(ids: number[], confirm = false) {
  return http.post("/testpoints/bulk-delete", { ids, confirm }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function generateFunctionalCases(testPointIds: number[], dryRun = false) {
  return http.post("/testpoints/generate-cases", {
    test_point_ids: testPointIds,
    use_llm: true,
    dry_run: dryRun,
  }) as unknown as Promise<{
    job_id: number | null;
    status?: string;
    stats?: Record<string, any>;
  }>;
}
