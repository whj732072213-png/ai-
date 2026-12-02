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
