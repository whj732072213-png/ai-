import { qualityBack } from "./qualityReview";
import { coverageBack } from "./coverageWork";
import { deliveryBack } from "./delivery";

/** 历史失败和场景编辑都能回到起点。只传原报告已校验的引用，不传搜索词、执行参数或回调地址。 */
export function reviewOrigin(query: Record<string, unknown>, project: number, store?: Storage): Record<string, string> {
  if (query.project_id !== String(project) || !Number.isSafeInteger(project) || (project < 1 && project !== -1)) return {};
  if (qualityBack(query)) {
    const keys = ["quality_from", "quality_project", "quality_issue", "quality_scope", "quality_history", "quality_target"];
    return Object.fromEntries(keys.map(key => [key, String(query[key])]));
  }
  try {
    const storage = store ?? sessionStorage;
    const delivery = deliveryBack(storage, query);
    if (delivery) return { delivery: delivery.query.delivery };
    const coverage = coverageBack(storage, query);
    if (coverage) return { coverage_ref: coverage.query.coverage_ref };
  } catch { /* 存储不可用时仍允许查看原件 */ }
  return {};
}
