import http from "./http";

export interface Job {
  id: number;
  type: string;
  status: string;
  progress: number;
  params: Record<string, any>;
  result: Record<string, any>;
  error: string;
  created_at: string;
  updated_at?: string | null;
  is_stalled?: boolean;
  finished_at: string | null;
}

export function getJob(id: number) {
  return http.get(`/jobs/${id}`) as unknown as Promise<Job>;
}

export function listJobs(limit = 20) {
  return http.get("/jobs", { params: { limit } }) as unknown as Promise<Job[]>;
}

/** v1.2 T1-4：请求取消运行中任务（协作式，runner 在块/条目边界响应） */
export function cancelJob(id: number) {
  return http.post(`/jobs/${id}/cancel`) as unknown as Promise<Job>;
}

/** v1.2 T1-4：重试终态任务（返回新任务 job_id） */
export function retryJob(id: number) {
  return http.post(`/jobs/${id}/retry`) as unknown as Promise<{
    job_id: number;
    status: string;
    retry_of: number;
    reused?: boolean;
  }>;
}
