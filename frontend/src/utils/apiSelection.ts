import type { CandidatePlan } from "@/api/reports";

/** Tab-local identity handoff only. Never store executable requests or credentials. */
export const API_SELECTION_LIMIT = 200;
const TTL_MS = 2 * 60 * 60 * 1000;
const prefix = "api-selection:";
export interface ApiSelection { schema: 1; projectId: number; createdAt: number; caseIds: number[]; planId?: string; initialOrder?: number[] }
export type ApiSelectionResult = { record: ApiSelection; error: "" } | { record: null; error: string };

export function saveApiSelection(projectId: number, caseIds: number[], planId?: string, preserveOrder = false): string {
  if (!Number.isInteger(projectId) || (projectId <= 0 && projectId !== -1)) throw new Error("请只选择同一具体项目的接口用例");
  if (!caseIds.length || caseIds.length > API_SELECTION_LIMIT || caseIds.some(id => !Number.isSafeInteger(id) || id <= 0)) {
    throw new Error("请明确选择1至200条接口用例，不能自动截断或扩大范围");
  }
  const value: ApiSelection = { schema: 1, planId, projectId, createdAt: Date.now(), caseIds: [...new Set(caseIds)].sort((a,b) => a-b) };
  if (preserveOrder) value.initialOrder = [...caseIds];
  const ref = crypto.randomUUID();
  try { sessionStorage.setItem(prefix + ref, JSON.stringify(value)); }
  catch { throw new Error("标签页存储不可用，未交接选例；请恢复存储后重试"); }
  return ref;
}

export function readApiSelection(ref: unknown, projectId: number | null): ApiSelectionResult {
  const invalid = { record: null, error: "选例已失效，请重新选择；当前不会退回全项目执行" } as const;
  if (typeof ref !== "string" || !/^[a-f0-9-]{36}$/.test(ref)) return invalid;
  try {
    const data = JSON.parse(sessionStorage.getItem(prefix + ref) || "null");
    if (!data || (data.planId !== undefined && !/^[a-f0-9]{32}$/.test(data.planId)) || data.schema !== 1 || data.projectId !== projectId || !Number.isInteger(data.projectId)
        || (data.projectId <= 0 && data.projectId !== -1)
        || !Number.isFinite(data.createdAt) || data.createdAt > Date.now() || Date.now()-data.createdAt >= TTL_MS
        || !Array.isArray(data.caseIds) || !data.caseIds.length || data.caseIds.length > API_SELECTION_LIMIT
        || data.caseIds.some((id: unknown) => typeof id !== "number" || !Number.isSafeInteger(id) || id <= 0)) return invalid;
    const caseIds = [...new Set<number>(data.caseIds)].sort((a,b) => a-b);
    if (data.initialOrder !== undefined && (!Array.isArray(data.initialOrder) || data.initialOrder.length > API_SELECTION_LIMIT ||
        JSON.stringify([...new Set<number>(data.initialOrder)].sort((a,b)=>a-b)) !== JSON.stringify(caseIds))) return invalid;
    return { record: { schema: 1, planId: data.planId, projectId: data.projectId, createdAt: data.createdAt, caseIds,
      ...(data.initialOrder ? { initialOrder:data.initialOrder } : {}) }, error: "" };
  } catch { return invalid; }
}

/** Only the API flow carries project scope through its sidebar links. */
export function apiNavigationTarget(path: string, sourcePath: string, project: unknown) {
  if (!["/executions", "/environments"].includes(path) || !["/testcases", "/executions", "/environments"].includes(sourcePath)) return path;
  if (typeof project !== "string" || !/^(0|-1|[1-9]\d*)$/.test(project) || !Number.isSafeInteger(Number(project))) return path;
  return { path, query: { project_id: project } };
}

/** Only return to the same project's local execution screen; never accept external redirects. */
export function apiExecutionReturnTarget(value: unknown, projectId: number | null): string | null {
  if (typeof value !== "string" || !value.startsWith("/executions?") || value.length > 8192 || projectId === null) return null;
  const url = new URL(value, "http://local");
  if (url.origin !== "http://local" || url.pathname !== "/executions" || url.searchParams.get("project_id") !== String(projectId)) return null;
  // 一条 200 步的长业务链经 URL 编码后可能超过 2000 字符；只为合法顺序放宽。
  if (value.length > 2000) {
    const order = url.searchParams.get("order") || "";
    if (url.searchParams.get("mode") !== "sequence" || url.searchParams.getAll("order").length !== 1 ||
        !/^[1-9]\d*(,[1-9]\d*)*$/.test(order) || order.split(",").length > API_SELECTION_LIMIT ||
        order.split(",").some(id => !Number.isSafeInteger(Number(id))) ||
        !/^[a-f0-9-]{36}$/.test(url.searchParams.get("selection_ref") || "")) return null;
    url.searchParams.delete("order");
    if (url.search.length > 2000) return null;
    url.searchParams.set("order",order);
  }
  const query = new URLSearchParams();
  for (const key of ["project_id", "page", "size", "keyword", "environment_id", "levels", "id", "selection_ref", "candidate", "mode", "order", "retry_of", "result_id", "result_case", "coverage_ref", "delivery"]) {
    const entry = url.searchParams.get(key);
    if (entry !== null) query.set(key, entry);
  }
  return `/executions?${query}`;
}

/** Only the currently frozen plan in this tab can be handed back to execution. */
export function readCandidate(projectId: number): CandidatePlan | null {
  try {
    const plan = JSON.parse(sessionStorage.getItem("api-candidate:" + projectId) || "null");
    return plan?.project_id === projectId && /^[a-f0-9]{32}$/.test(plan.plan_id)
      && Array.isArray(plan.inputs) && Array.isArray(plan.case_ids) && plan.seal ? plan : null;
  } catch { return null; }
}
