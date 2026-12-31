import http from "./http";

export interface ReviewRecordItem {
  id: number;
  target_type: string;
  target_id: number;
  action: string;
  /** 变更前后快照（非 lite 模式返回；用于还原实体业务名） */
  before?: Record<string, any> | null;
  after?: Record<string, any> | null;
  reviewer?: string;
  reason: string;
  created_at: string;
  /** lite=1：后端从快照抽取的业务名（after 无 name/title 时回退 before；无快照为 null） */
  name?: string | null;
}

export interface ReviewRecordQueryOptions {
  /** 方案 60 §5.4：只回必要字段 + name（首页最近操作使用，避免整段快照载荷） */
  lite?: boolean;
  /** 方案 63：可选只读分页偏移（默认 0；既有调用不传时行为不变） */
  offset?: number;
}

export function listReviewRecords(
  limit = 10,
  options: ReviewRecordQueryOptions = {},
  config?: Record<string, unknown>,
) {
  const params: Record<string, unknown> = { limit };
  if (options.lite) params.lite = 1;
  if (typeof options.offset === "number" && options.offset > 0) params.offset = options.offset;
  return http.get("/review-records", { params, ...(config || {}) }) as unknown as Promise<ReviewRecordItem[]>;
}
