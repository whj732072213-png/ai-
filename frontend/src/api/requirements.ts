import type { BulkReviewResult } from "./testcases";
import type { DocumentItem } from "./documents";
import http from "./http";

export interface Requirement {
  id: number;
  review_revision?: string;
  preparation_mode?: string;
  preparation_line?: number;
  document_version_id?: number;
  review_notes?: import("./preparation").ReviewNote[];
  user_story?: string;
  source_section?: string;
  preparation_children?: import("./preparation").Entry[];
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
  preparation_questions?: {
    state: "current" | "historical" | "unavailable";
    items: import("./preparation").Sheet["questions"];
    editable?: boolean;
  };
  analysis_notes?: string[];
  has_unresolved_conflict?: boolean;
  pending_conflicts?: { id: string; reason: string }[];
  prompt_version?: string;
  semantic_review?: {document_version_id: number;
    manual_classifications?: Record<string,{kind:string;source_kind:string;reason:string;approval_basis:string}>;
    source_classifications: {evidence_id:number;target_type:string;target_id:number;section:string;clauses:{kind:string;quote:string;start:number;end:number}[]}[];
  } | null;
}

/** B1 详情返回的拆分子需求条目 */
export interface SplitRequirementChild {
  id: number;
  title: string;
  review_status: string;
  stale?: boolean;
}

export interface Clarification {
  preparation_answer?: string;
  id: number;
  question: string;
  reason: string;
  reason_text?: string;
  kind: string;
  status: string;
}

export function analyzeDocument(
  document: Pick<DocumentItem, "id" | "version" | "project_id">,
  {retryFailed = false, resume = false, restart = false, skipCache = false} = {},
) {
  return http.post(`/documents/${document.id}/analyze`, {
    expected_version: document.version,
    expected_project_id: document.project_id,
    dry_run: false,
    wait: false,
    retry_failed: retryFailed,
    resume,
    restart,
    skip_cache: skipCache,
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

export function listRequirements(params?: Record<string, unknown>, options?: {silent:boolean; timeout:number}) {
  return http.get("/requirements", { ...options, params }) as unknown as Promise<{
    items: Requirement[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function acknowledgeRequirementConflict(id: number, conflictId: string, reason: string) {
  return http.post(`/requirements/${id}/conflict-ack`, {
    conflict_id: conflictId, confirm: true, reason, reviewer: "人工复核",
  });
}

export function getRequirement(id: number, config?: Record<string, unknown>) {
  return http.get(`/requirements/${id}`, config) as unknown as Promise<{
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

// 单条恢复：只清 stale 三列，不恢复下游资产；confirm + reason 必填（人工核实）
export function restoreRequirement(id: number, reason: string) {
  return http.post(`/requirements/${id}/restore`, { confirm: true, reason, reviewer: "ui" }) as unknown as Promise<{
    restored: boolean;
    id: number;
    asset_type: string;
  }>;
}

export function deleteRequirement(id: number, preview_token?: string) {
  return http.delete(`/requirements/${id}`, { params: { confirm: !!preview_token, preview_token } }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
  }>;
}

/** 批量复核返回：affected=实际处理数（不含失效跳过）；skipped=失效跳过数（方案 60 F0）。 */
export type { BulkReviewResult };

export type ReviewAction = "approve" | "reject";

export function bulkReviewRequirements(data: Record<string, unknown>) {
  return http.post("/requirements/bulk-review", data) as unknown as Promise<BulkReviewResult>;
}

/**
 * 单条人工复核（方案 60 §5.4）：走 manual-review 而非 PATCH，
 * 审计记为 approve/reject（不误记成 update、不误置 manual_edited），stale → 409。
 */
export function manualReviewRequirement(
  id: number,
  data: { action: ReviewAction; reason?: string; reviewer?: string; expected_revision: string },
) {
  return http.post(`/requirements/${id}/manual-review`, {
    reason: data.reason ?? "",
    reviewer: data.reviewer ?? "ui",
    action: data.action,
    expected_revision: data.expected_revision,
  }) as unknown as Promise<Requirement>;
}

/** 批量恢复返回口径：restored/affected=恢复数；skipped_* 为分类跳过数；不存在/已删除写 not_found。 */
export interface BulkRestoreResult {
  restored: number;
  affected?: number;
  ids?: number[];
  requested?: number;
  unique?: number;
  not_found?: number;
  dry_run?: boolean;
  batch_id?: string;
  skipped_not_stale?: number;
  skipped_manual?: number;
  skipped_protected?: number;
  skipped_unverified?: number;
  skipped_unresolved_upstream?: number;
  skipped_manual_upstream?: number;
  skipped_conflict_upstream?: number;
}

/** 批量恢复失效需求（方案 60 F1b/F2）：先 dry_run=true 预演，正式提交需 confirm=true + reason。 */
export function bulkRestoreRequirements(data: {
  ids: number[];
  dry_run?: boolean;
  confirm?: boolean;
  reason?: string;
  reviewer?: string;
}) {
  return http.post("/requirements/bulk-restore", {
    ids: data.ids,
    dry_run: data.dry_run ?? false,
    confirm: data.confirm ?? false,
    reason: data.reason ?? "",
    reviewer: data.reviewer ?? "ui",
  }) as unknown as Promise<BulkRestoreResult>;
}

export function bulkDeleteRequirements(ids: number[], preview_token?: string) {
  return http.post("/requirements/bulk-delete", { ids, confirm: !!preview_token, preview_token }) as unknown as Promise<{
    requires_confirm?: boolean;
    deleted?: boolean;
    affected?: Record<string, number>;
    preview_token?: string;
    blockers?: unknown[];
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


export function classifyRequirementEvidence(id:number,data:{evidence_id:number;document_version_id:number;clause_start:number;kind:string;reason:string;approval_basis:string}) {
  return http.post(`/requirements/${id}/semantic-classification`,data);
}
