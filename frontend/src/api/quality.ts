import http from "./http";

export interface QualityIssue {
  object_type: string;
  object_id: number;
  requirement_id: number | null;
  requirement_title: string;
  test_point_id: number | null;
  code: string;
  level: string;
  message: string;
  field: string;
  related_id: number | null;
}

export interface QualitySection {
  total: number;
  passed: number;
  warning: number;
  failed: number;
  score: number | null;
}

export interface QualityReport {
  id: number;
  project_id: number | null;
  scope: string;
  trigger: string;
  status: string;
  total_count: number;
  passed_count: number;
  warning_count: number;
  failed_count: number;
  scores: Record<string, number | null>;
  sections: Record<string, QualitySection>;
  issues: QualityIssue[];
  link_stats: Record<string, any>;
  reused?: boolean;
  truncated?: boolean;
  created_at: string;
}

export function runQualityCheck(payload: {
  project_id?: number | null;
  scope?: string;
  job_id?: number | null;
  trigger?: string;
}) {
  return http.post("/quality/check", payload) as unknown as Promise<QualityReport>;
}

export function listQualityReports(params?: Record<string, unknown>) {
  return http.get("/quality/reports", { params }) as unknown as Promise<{
    items: QualityReport[];
    total: number;
    page: number;
    size: number;
  }>;
}

export function getQualityReport(id: number) {
  return http.get(`/quality/reports/${id}`) as unknown as Promise<QualityReport>;
}
