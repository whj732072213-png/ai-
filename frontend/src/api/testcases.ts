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

// B4 导出附件下载（后端即将改为 POST /exports 直接返回 Excel 附件流，JSON 不再有 output 路径）。
// http 实例的响应拦截器会把 AxiosResponse 拆包成 data，读取不到响应头；
// 通过请求级 transformResponse 在拆包前捕获 Content-Disposition / X-Export-Count / X-Export-Skipped。
export interface ExportExcelStreamResult {
  blob: Blob;
  filename: string;
  count: number | null;
  skipped: number | null;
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
  const blob = (await http.post("/testcases/export-excel", data, {
    responseType: "blob",
    timeout: 300000,
    transformResponse: [
      (payload: unknown, headers: unknown) => {
        disposition = headerValue(headers, "content-disposition");
        countHeader = headerValue(headers, "x-export-count");
        skippedHeader = headerValue(headers, "x-export-skipped");
        return payload;
      },
    ],
  })) as unknown as Blob;
  return {
    blob,
    filename: parseContentDispositionFilename(disposition),
    count: countHeader === "" ? null : Number(countHeader),
    skipped: skippedHeader === "" ? null : Number(skippedHeader),
  };
}
