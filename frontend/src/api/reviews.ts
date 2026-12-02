import http from "./http";

export interface ReviewRecordItem {
  id: number;
  target_type: string;
  target_id: number;
  action: string;
  reviewer: string;
  reason: string;
  created_at: string;
}

export function listReviewRecords(limit = 10) {
  return http.get("/review-records", { params: { limit } }) as unknown as Promise<ReviewRecordItem[]>;
}
