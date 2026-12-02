import http from "./http";

export interface DocumentItem {
  id: number;
  name: string;
  doc_type: string;
  version: number;
  size_bytes: number;
  diagnosis: Record<string, unknown>;
  created_at: string;
}

export function listProjectDocuments(projectId: number) {
  return http.get(`/projects/${projectId}/documents`) as unknown as Promise<DocumentItem[]>;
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
  return http.get(`/documents/${documentId}/versions`) as unknown as Promise<Record<string, unknown>[]>;
}

export function getDocumentVersion(documentId: number, version: number) {
  return http.get(`/documents/${documentId}/versions/${version}`) as unknown as Promise<Record<string, unknown>>;
}

export function reparseDocument(documentId: number) {
  return http.post(`/documents/${documentId}/reparse`) as unknown as Promise<Record<string, unknown>>;
}

export function generateApiPoints(
  documentId: number,
  useSchemathesis = true,
  useLlm = true,
  options: { prefix?: string; method?: string; limit?: number; wait?: boolean } = {},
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
  options: { prefix?: string; method?: string; limit?: number; wait?: boolean } = {},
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

export function deleteDocument(documentId: number, confirm = false) {
  return http.delete(`/documents/${documentId}`, { params: { confirm } }) as unknown as Promise<{
    deleted: boolean;
    requires_confirm?: boolean;
    affected?: Record<string, number>;
  }>;
}
