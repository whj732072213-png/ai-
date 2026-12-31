import http from "./http";

/**
 * 任务响应契约（A1 批次）：字段与后端 OpenAPI `components.schemas.JobBrief` 对齐。
 *
 * 约定：
 * - JobBrief 全部字段必填（无默认值）；可空字段用 `T | null` 明确表达，不能用 `?` 偷懒；
 * - `status` 是旧值（succeeded / partial_succeeded 等），`status_norm` 是规范状态，
 *   活跃/终态判定只消费 `status_norm`（方案 60 §5.2）；
 * - `params` / `result` 是动态字典（后端 `dict[str, Any]`），结构随任务类型变化；
 * - 字段增删、类型、必填性、可空性的跨端漂移由 `scripts/check-job-contract.mjs`
 *   对照后端导出的 OpenAPI 校验（`node scripts/check-job-contract.mjs --openapi <path>`）。
 */
export interface Job {
  id: number;
  type: string;
  /** 旧值（succeeded/partial_succeeded 等），新代码不要用它判断活跃/终态 */
  status: string;
  /** 规范化状态（方案 60 §5.2，如 completed/partial_success/pending）：活跃/终态判定只消费该字段 */
  status_norm: string;
  /** 当前阶段（result.stage 优先，回退 current_stage）；无阶段时为 null */
  stage: string | null;
  progress: number;
  /** 动态参数（后端 dict[str, Any]），结构随任务类型变化，按需读取 */
  params: Record<string, any>;
  /** 动态结果（后端 dict[str, Any]），结构随任务类型变化，按需读取 */
  result: Record<string, any>;
  /** 任务创建时的 Prompt 版本；空串表示未记录 */
  prompt_version: string;
  /** 失败/取消说明；空串表示无错误 */
  error: string;
  /** 结构化失败码（如 stalled）；无错误码时为 null */
  error_code: string | null;
  /** 重试代次；历史 NULL 归一为 0 */
  retry_count: number;
  /** 最近一次心跳时间（ISO 8601 字符串）；无心跳时为 null */
  heartbeat_at: string | null;
  /** 取消请求时间（ISO 8601 字符串）；未请求取消时为 null */
  cancel_requested_at: string | null;
  /** 创建时间（ISO 8601 字符串） */
  created_at: string;
  /** 更新时间（ISO 8601 字符串）；尚无更新时为 null */
  updated_at: string | null;
  /** 活跃任务是否心跳超时（stalled） */
  is_stalled: boolean;
  /** 结束时间（ISO 8601 字符串）；未结束时为 null */
  finished_at: string | null;
}

/**
 * POST /api/jobs/{job_id}/retry 响应（后端 OpenAPI `JobRetryResponse`）。
 *
 * `job_id` / `status` / `retry_of` 必填；`reused` 为可选字段：
 * 成功新建重试任务时后端省略该字段，幂等复用已有重试任务时返回 `true`。
 */
export interface JobRetryResponse {
  job_id: number;
  status: string;
  retry_of: number;
  reused?: boolean;
}

export function getJob(id: number) {
  return http.get(`/jobs/${id}`) as unknown as Promise<Job>;
}

export function listJobs(limit = 20, config?: Record<string, unknown>) {
  return http.get("/jobs", { params: { limit }, ...(config || {}) }) as unknown as Promise<Job[]>;
}

/** v1.2 T1-4：请求取消运行中任务（协作式，runner 在块/条目边界响应） */
export function cancelJob(id: number) {
  return http.post(`/jobs/${id}/cancel`) as unknown as Promise<Job>;
}

/** v1.2 T1-4：重试终态任务（返回新任务 job_id） */
export function retryJob(id: number): Promise<JobRetryResponse> {
  return http.post(`/jobs/${id}/retry`) as unknown as Promise<JobRetryResponse>;
}
