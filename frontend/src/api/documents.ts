import http from "./http";

export interface DocumentItem {
  id: number;
  name: string;
  doc_type: string;
  version: number;
  size_bytes: number;
  diagnosis: Record<string, unknown>;
  created_at: string;
  /** 方案 60 §10：文档归属（GET /documents 全部项目视图下发 project_name；单项目接口可缺省） */
  project_id?: number | null;
  project_name?: string | null;
  /** A3：需求计数（后端口径=排除软删、包含 stale，与一致性分析输入一致）；为 0 时一致性分析入口置灰 */
  requirement_count?: number;
  api_design?: {specs:number;points:number;available:number;cases:number} | null;
}

export function listProjectDocuments(projectId: number) {
  return http.get(`/projects/${projectId}/documents`) as unknown as Promise<DocumentItem[]>;
}

/** 方案 60 §10：全部项目文档视图（GET /documents 不带 project_id = 全部；补 project_id/project_name/created_at/requirement_count）。 */
export function listAllDocuments(projectId?: number) {
  return http.get("/documents", { params: { project_id: projectId } }) as unknown as Promise<DocumentItem[]>;
}

export function getDocument(documentId: number, config?: Record<string, unknown>) {
  return http.get(`/documents/${documentId}`, config) as unknown as Promise<Record<string, any>>;
}

export interface DocumentSummaryEntry {
  doc_type: string;
  count: number;
}

export function documentsSummary(projectIds: number[]) {
  return http.post("/projects/documents-summary", { project_ids: projectIds }) as unknown as Promise<{
    projects: Record<string, DocumentSummaryEntry[]>;
  }>;
}

export function uploadDocument(form: FormData) {
  // 图片上传会在请求内做视觉转写（LLM），单独放大超时避免慢模型误报失败
  return http.post("/documents/upload", form, {
    headers: { "Content-Type": "multipart/form-data" },
    timeout: 300000,
  }) as unknown as Promise<Record<string, unknown>>;
}

export function listDocumentVersions(documentId: number) {
  return http.get(`/documents/${documentId}/versions`, {silent:true} as Record<string,unknown>) as unknown as Promise<Record<string, unknown>[]>;
}

export function getDocumentVersion(documentId: number, version: number) {
  return http.get(`/documents/${documentId}/versions/${version}`, {silent:true} as Record<string,unknown>) as unknown as Promise<Record<string, unknown>>;
}

export function reparseDocument(documentId: number) {
  return http.post(`/documents/${documentId}/reparse`) as unknown as Promise<Record<string, unknown>>;
}

/** 文档歧义评审的最终结果（后台 job.result 与 sync 响应同构，仅异步时不含 findings 明细） */
export interface AmbiguityReviewSummary {
  ok: boolean;
  inserted: number;
  deterministic: number;
  total: number;
  total_requirements: number;
  reviewed_count: number;
  partial: boolean;
  degraded: boolean;
  degraded_message: string;
  llm?: Record<string, unknown>;
  stage?: string;
  chunk_done?: number;
  chunk_total?: number;
  elapsed_ms?: number;
  eta_ms?: number | null;
}

/**
 * docs/17 阶段四：文档歧义评审（确定性规则 + 分块并发 LLM）。
 * 默认后台任务：长文档多块评审需数分钟，同步请求会触发 120s 超时；返回 job_id 后用 getJob 轮询。
 */
export function ambiguityReviewDocument(documentId: number, wait = false) {
  return http.post(`/documents/${documentId}/ambiguity-review`, null, {
    params: { wait },
  }) as unknown as Promise<{ job_id: number; status: string; type: string; reused?: boolean }>;
}

/** v1.2 阶段 2：需求一致性分析（Fact→候选召回→LLM 精审→归并），默认后台任务，用 getJob 轮询 */
export function consistencyReviewDocument(documentId: number, wait = false, useLlm = true) {
  return http.post(`/documents/${documentId}/consistency-review`, null, {
    params: { wait, use_llm: useLlm },
  }) as unknown as Promise<{ job_id: number; status: string; type: string; reused?: boolean }>;
}

interface DocumentGeneration {
  prefix?: string;
  method?: string;
  limit?: number;
  wait?: boolean;
  expected_version?: number;
  expected_project_id?: number;
}

export function generateApiPoints(
  documentId: number,
  useSchemathesis = true,
  useLlm = true,
  options: DocumentGeneration & {include_cases?:boolean} = {},
) {
  return http.post(`/documents/${documentId}/points`, {
    use_schemathesis: useSchemathesis,
    use_llm: useLlm,
    dry_run: false,
    wait: options.wait ?? false,
    ...options,
  }) as unknown as Promise<Record<string, unknown>>;
}

export function generateApiCases(
  documentId: number,
  useLlm = true,
  options: DocumentGeneration = {},
) {
  return http.post(`/documents/${documentId}/cases`, {
    use_llm: useLlm,
    dry_run: false,
    wait: options.wait ?? false,
    ...options,
  }) as unknown as Promise<Record<string, unknown>>;
}

export function documentStats(documentId: number) {
  return http.get(`/documents/${documentId}/stats`) as unknown as Promise<Record<string, unknown>>;
}

export function deleteDocument(documentId: number, preview_token?: string) {
  return http.delete(`/documents/${documentId}`, { params: { confirm: !!preview_token, preview_token } }) as unknown as Promise<{
    deleted: boolean;
    requires_confirm?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
  }>;
}
