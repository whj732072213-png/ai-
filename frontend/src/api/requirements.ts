import http from "./http";

export interface Requirement {
  id: number;
  project_id: number | null;
  document_id: number;
  module_name: string;
  title: string;
  description: string;
  priority: string;
  confidence: number;
  reasoning_type: string;
  review_status: string;
  locked: boolean;
  manual_edited: boolean;
  stale?: boolean;
  stale_reason?: string | null;
  stale_at?: string | null;
  superseded_by?: number | null;
  // B1 拆分子需求追溯：详情接口下发全部未软删子需求（含失效标记），字段做成可选以兼容后端未落地
  split_into?: SplitRequirementChild[];
  document_name?: string;
  testpoint_count?: number;
  case_count?: number;
  pending_clarification_count?: number;
  prompt_version?: string;
}

/** B1 详情返回的拆分子需求条目 */
export interface SplitRequirementChild {
  id: number;
  title: string;
  review_status: string;
  stale?: boolean;
}

export interface Clarification {
  id: number;
  question: string;
  reason: string;
  reason_text?: string;
  kind: string;
  status: string;
}

export function analyzeDocument(
  documentId: number,
  dryRun = false,
  wait = false,
  retryFailed = false,
  resume = false,
  restart = false,
) {
  return http.post(`/documents/${documentId}/analyze`, {
    dry_run: dryRun,
    wait,
    retry_failed: retryFailed,
    resume,
    restart,
  }) as unknown as Promise<{
    job_id: number | null;
    status: string;
    stats?: Record<string, any>;
  }>;
}

export interface AnalyzeStatus {
  job: {
    id: number;
    status: string;
    progress: number;
    result: Record<string, any>;
    error: string;
    is_stalled: boolean;
  } | null;
  is_stalled: boolean;
  checkpoints: { total: number; succeeded: number; failed: number };
}

export function getAnalyzeStatus(documentId: number) {
  return http.get(`/documents/${documentId}/analyze/status`) as unknown as Promise<AnalyzeStatus>;
}

export function previewAnalysis(documentId: number) {
  return http.get(`/documents/${documentId}/analyze/preview`) as unknown as Promise<{
    supported: boolean;
    message?: string;
    chunks: number;
    chars: number;
    estimated_calls: number;
    large: boolean;
    threshold?: Record<string, number>;
  }>;
}

export function listRequirements(params?: Record<string, unknown>) {
  return http.get("/requirements", { params }) as unknown as Promise<{
    items: Requirement[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getRequirement(id: number) {
  return http.get(`/requirements/${id}`) as unknown as Promise<{
    requirement: Requirement;
    rules: any[];
    evidence: any[];
    clarifications: Clarification[];
  }>;
}

export function listClarifications(requirementId: number) {
  return http.get(`/requirements/${requirementId}/clarifications`) as unknown as Promise<Clarification[]>;
}

export function updateRequirement(id: number, data: Record<string, unknown>) {
  return http.patch(`/requirements/${id}`, data) as unknown as Promise<Requirement>;
}

export function deleteRequirement(id: number, confirm = false) {
  return http.delete(`/requirements/${id}`, { params: { confirm } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function bulkReviewRequirements(data: Record<string, unknown>) {
  return http.post("/requirements/bulk-review", data) as unknown as Promise<Record<string, unknown>>;
}

export function bulkDeleteRequirements(ids: number[], confirm = false) {
  return http.post("/requirements/bulk-delete", { ids, confirm }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
  }>;
}

export function mergeRequirement(id: number, targetId: number) {
  return http.post(`/requirements/${id}/merge`, { target_id: targetId }) as unknown as Promise<{
    merged: boolean;
    error?: string;
  }>;
}

export interface ResplitCandidate {
  module_name: string;
  title: string;
  description: string;
  priority: string;
  reasoning_type: string;
  evidence: string[];
  evidence_ok: boolean;
  rules: number;
}

export interface ResplitPreview {
  ok: boolean;
  error?: string;
  dry_run?: boolean;
  source?: { id: number; title: string; chunk_index: number | null; section: string };
  downstream?: { rules: number; testpoints: number; cases: number };
  candidates?: ResplitCandidate[];
}

// §2 重新开放并拆分：reopen=true 时允许对已审核/已驳回/人工编辑/锁定的受保护需求在人工确认后重新拆分
export function resplitRequirement(id: number, dryRun: boolean, note = "", reopen = false) {
  return http.post(
    `/requirements/${id}/resplit`,
    { dry_run: dryRun, note, reopen },
    { params: { wait: dryRun } },
  ) as unknown as Promise<ResplitPreview | { job_id: number; status: string; type: string }>;
}

export function reviewRequirement(id: number) {
  // 加固批次：AI 评审改为后台任务（默认异步），返回 job_id 用 getJob 轮询，不再占用同步请求
  return http.post(`/requirements/${id}/review`, undefined, { params: { wait: false } }) as unknown as Promise<{
    job_id: number;
    status: string;
    type: string;
    reused?: boolean;
  }>;
}

export function reviewRequirementSync(id: number) {
  return http.post(`/requirements/${id}/review`, undefined, { params: { wait: true }, timeout: 300000 }) as unknown as Promise<{
    ok: boolean;
    inserted: number;
    findings?: Record<string, unknown>[];
    llm?: Record<string, unknown>;
    degraded?: boolean;
    degraded_message?: string;
  }>;
}

export function updateClarification(id: number, status: string) {
  return http.patch(`/clarifications/${id}`, { status }) as unknown as Promise<Record<string, unknown>>;
}

export function clarificationSummary(projectId?: number) {
  return http.get("/clarifications/summary", {
    params: projectId === undefined ? undefined : { project_id: projectId },
  }) as unknown as Promise<{ pending: number; by_kind: Record<string, number> }>;
}
