import http from "./http";

export interface SampleItem {
  id: number;
  title?: string;
  name?: string;
  module_name?: string;
  priority?: string;
  level?: string;
  reasoning_type?: string;
  review_status?: string;
  status?: string;
}

export type SampleTarget = "requirement" | "testpoint" | "testcase";

export function sampleReviews(targetType: SampleTarget, count = 5, projectId?: number | null, status = "approved") {
  return http.get("/sample-reviews", {
    params: {
      target_type: targetType,
      count,
      status,
      ...(projectId ? { project_id: projectId } : {}),
    },
  }) as unknown as Promise<{ items: SampleItem[]; count: number }>;
}
