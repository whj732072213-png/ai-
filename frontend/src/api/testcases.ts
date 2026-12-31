import http from "./http";
import type { CoverageCounts, DesignCheckCounts } from "./worksheets";

export interface TestCase {
  requirement_document_id?:number|null;
  local_check?: {outcome:string;question:string;exploratory:boolean};
  id: number;
  review_revision?: string;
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
  approval_blocker?: string;
  approval_requirement_document_id?: number | null;
  newer_document?: {document_id:number;previous:number;current:number};
  has_unresolved_conflict?: boolean;
  rule_refs: { rule_id: number; name: string; explicit: boolean }[];
  scenario_type: string;
  quality_issues: string[];
  reasoning_type: string;
  evidence: { quote: string; section: string }[];
  review_reason: string | null;
}

export interface TestCaseDetail extends TestCase {
  api_document_id?: number | null;
  requirement_document_id?: number;
  requirement_title: string;
  source_requirement_id?: number;
  review_question?: string;
  testpoint_title: string;
  content_hash?: string;
  e2e_scenarios?: {
    id: number;
    code: string;
    name: string;
    review_status: string;
    source_type?: string | null;
    legacy_ai_unverified?: boolean;
    created_at: string | null;
  }[];
  // 接口用例请求/断言（详情端点下发；功能用例为 null/[]）
  request?: Record<string, unknown> | null;
  assertions?: { type?: string; path?: string | null; expect?: unknown }[];
}

export function listTestcases(params?: Record<string, unknown>, options?: {silent:boolean; timeout:number}) {
  return http.get("/testcases", { ...options, params: {include_payload:false, ...params} }) as unknown as Promise<{
    document_queue?: import("@/utils/designFlow").DocumentQueue | null;
    items: TestCase[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getTestcase(id: number, config?: Record<string, unknown>) {
  return http.get(`/testcases/${id}`, config) as unknown as Promise<TestCaseDetail>;
}

export function listCaseVersions(id: number, includeSnapshot = true) {
  return http.get(`/testcases/${id}/versions`, {params:{include_snapshot:includeSnapshot}}) as unknown as Promise<
    { version: number; change_source: string; reason: string; snapshot: Record<string, unknown>; created_at: string }[]
  >;
}

export function rollbackCase(id: number, version: number, expected_revision: string) {
  return http.post(`/testcases/${id}/rollback`, { version, expected_revision, reason: `回滚到 v${version}` }) as unknown as Promise<Record<string, unknown>>;
}

export function patchTestcase(id: number, data: Record<string, unknown>) {
  return http.patch(`/testcases/${id}`, data) as unknown as Promise<Record<string, unknown>>;
}

export function deleteTestcase(id: number, preview_token?: string) {
  return http.delete(`/testcases/${id}`, { params: { confirm: !!preview_token, preview_token } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
  }>;
}

/** 需求、测试点与用例共用。跳过数包含失效和依据未核验，ids 仅含可处理条目。 */
export interface BulkReviewResult {
  preview_token?: string;
  skipped_semantic?: number;
  affected?: number;
  skipped?: number;
  ids?: number[];
  needs_review?: number;
  stale?: number;
  dry_run?: boolean;
}

export function bulkReviewTestcases(data: Record<string, unknown>) {
  return http.post("/testcases/bulk-review", data) as unknown as Promise<BulkReviewResult>;
}

/** F2 恢复入口：清除失效标记（confirm + reason 必填；上游失效时由后端 409 拦截）。 */
export function restoreTestcase(id: number, reason: string) {
  return http.post(`/testcases/${id}/restore`, { confirm: true, reason, reviewer: "ui" }) as unknown as Promise<{
    restored: boolean;
    id: number;
    asset_type: string;
  }>;
}

export function bulkDeleteTestcases(ids: number[], preview_token?: string) {
  return http.post("/testcases/bulk-delete", { ids, confirm: !!preview_token, preview_token }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
  }>;
}

export interface ExportPreview {
  count: number;
  skipped_stale: number;
  skipped_conflict: number;
  pending_source_cases: number;
  pending_source_examples: number[];
  source_coverage: (CoverageCounts & {requirements: number; unanswered_questions?: number; unverified_sheets?: number}) | null;
  design_checks?: DesignCheckCounts | null;
  preview_token: string;
}
export function previewTestcasesExcel(data: Record<string, unknown>) {
  return http.post<never, ExportPreview>("/testcases/export-excel?dry_run=true", data, {timeout: 300000});
}

// http 实例的响应拦截器会把 AxiosResponse 拆包成 data，读取不到响应头；
// 通过请求级 transformResponse 在拆包前捕获 Content-Disposition / X-Export-Count / X-Export-Skipped。
export interface ExportExcelStreamResult {
  blob: Blob;
  filename: string;
  count: number | null;
  skipped: number | null;
  unverified: number | null;
}

function headerValue(headers: unknown, name: string): string {
  if (!headers) return "";
  const anyHeaders = headers as { get?: (n: string) => unknown; [k: string]: unknown };
  if (typeof anyHeaders.get === "function") {
    const value = anyHeaders.get(name);
    if (typeof value === "string") return value;
  }
  const raw = anyHeaders[name] ?? anyHeaders[name.toLowerCase()];
  return typeof raw === "string" ? raw : "";
}

function parseContentDispositionFilename(value: string): string {
  if (!value) return "";
  const star = value.match(/filename\*=UTF-8''([^;]+)/i);
  if (star) {
    try {
      const decoded = decodeURIComponent(star[1].trim());
      if (decoded) return decoded;
    } catch {
      /* 解码失败时回退到普通 filename */
    }
  }
  const plain = value.match(/filename="?([^";]+)"?/i);
  return plain ? plain[1].trim() : "";
}

export async function exportTestcasesExcelStream(data: Record<string, unknown>): Promise<ExportExcelStreamResult> {
  let disposition = "";
  let countHeader = "";
  let skippedHeader = "";
  let unverifiedHeader = "";
  const blob = (await http.post("/testcases/export-excel", data, {
    responseType: "blob",
    timeout: 300000,
    transformResponse: [
      (payload: unknown, headers: unknown, status?: number) => {
        if (status === 409) return {detail: "用例、来源或范围已变化，未导出。请刷新后重新确认导出范围。"};
        disposition = headerValue(headers, "content-disposition");
        countHeader = headerValue(headers, "x-export-count");
        skippedHeader = headerValue(headers, "x-export-skipped");
        unverifiedHeader = headerValue(headers, "x-export-unverified");
        return payload;
      },
    ],
  })) as unknown as Blob;
  return {
    blob,
    filename: parseContentDispositionFilename(disposition),
    count: countHeader === "" ? null : Number(countHeader),
    skipped: skippedHeader === "" ? null : Number(skippedHeader),
    unverified: unverifiedHeader === "" ? null : Number(unverifiedHeader),
  };
}
