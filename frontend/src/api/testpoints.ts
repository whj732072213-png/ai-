import type { BulkReviewResult } from "./testcases";
import http from "./http";

export interface TestPoint {
  id: number;
  review_revision?: string;
  api_spec_id: number | null;
  api_document_id?: number | null;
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
  approval_blocker?: string;
  approval_requirement_document_id?: number | null;
  newer_document?: {document_id:number;previous:number;current:number};
  has_unresolved_conflict?: boolean;
  case_count?: number;
}

export interface TestPointDetail extends TestPoint {
  requirement_document_id?: number;
  sources: string[];
  rule_refs: { rule_id: number; name: string; explicit: boolean }[];
  evidence: { quote: string; section: string; page: number | null; paragraph: number | null }[];
  reasoning_type: string;
  requirement_title: string;
  preconditions: string[];
  version: number;
  semantic_review?: {
    policy_version: number;
    checks: {rule_id?: number; evidence_id?: number; kind: string; link: string; verdict: string; eligible: boolean; findings: {code:string;reason:string}[]}[];
  } | null;
}

export function listTestpoints(params?: Record<string, unknown>, options?: {silent:boolean; timeout:number}) {
  // params 支持 project_id / requirement_id(s) / review_status / stale / source（docs/plans/55 来源筛选）
  return http.get("/testpoints", { ...options, params }) as unknown as Promise<{
    items: TestPoint[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getTestpoint(id: number, config?: Record<string, unknown>) {
  return http.get(`/testpoints/${id}`, config) as unknown as Promise<TestPointDetail>;
}

/** 单条人工复核（方案 71）：审计 action 记为 approve/reject（不再走 PATCH 误记 update，首页「最近处理」不再把通过测试点显示成编辑测试点）。 */
export function manualReviewTestpoint(
  id: number,
  data: { action: "approve" | "reject"; reason?: string; reviewer?: string; expected_revision: string },
) {
  return http.post(`/testpoints/${id}/manual-review`, {
    reason: data.reason ?? "",
    reviewer: data.reviewer ?? "ui",
    action: data.action,
    expected_revision: data.expected_revision,
  }) as unknown as Promise<Record<string, unknown>>;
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

/** F2 恢复入口：清除失效标记（confirm + reason 必填；上游失效时由后端 409 拦截）。 */
export function restoreTestpoint(id: number, reason: string) {
  return http.post(`/testpoints/${id}/restore`, { confirm: true, reason, reviewer: "ui" }) as unknown as Promise<{
    restored: boolean;
    id: number;
    asset_type: string;
  }>;
}

export function deleteTestpoint(id: number, preview_token?: string) {
  return http.delete(`/testpoints/${id}`, { params: { confirm: !!preview_token, preview_token } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
  }>;
}

export function bulkReviewTestpoints(data: Record<string, unknown>) {
  return http.post("/testpoints/bulk-review", data) as unknown as Promise<BulkReviewResult>;
}

export function bulkDeleteTestpoints(ids: number[], preview_token?: string) {
  return http.post("/testpoints/bulk-delete", { ids, confirm: !!preview_token, preview_token }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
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


export function semanticRebind(id:number, data:{rule_id:number;evidence_id:number;version:number;expected_behavior:string;reason:string;dry_run:boolean;preview_token?:string}) {
  return http.post(`/testpoints/${id}/semantic-rebind`,data) as unknown as Promise<{
    preview_token:string; version:number; dry_run:boolean;
    assessment:{verdict:string;eligible:boolean;findings:{code:string;reason:string}[]};
    affected_cases:{id:number;protected:boolean;stale:boolean}[];
  }>;
}

export function semanticClarification(id:number,data:{version:number;question:string;reason:string}) {
  return http.post(`/testpoints/${id}/semantic-clarification`,data) as unknown as Promise<{id:number;created:boolean}>;
}
