import http from "./http";
import type { ExecutionPosition } from "@/utils/coverageWork";

export const resultPosition=(id:number,result:number,project:number) =>
  http.get<never,ExecutionPosition>("/executions/"+id+"/results/"+result+"/position",
    { params:{project_id:project},silent:true } as any);

export interface ExecutionChoice {
  id: number; project_id: number | null; name: string; module_name: string;
  version: number | null; level: string; path: string; method: string; writes: boolean;
  defines: string[]; exports: string[]; uses: string[]; problems: string[];
}
export interface ExecutionChoices { items: ExecutionChoice[]; page: number; total: number; size: number }
export interface ExecutionChange {
  case_id: number | null; step: number | null; result_id: number | null; previous_result_id: number | null;
  previous_status: string; status: string;
  state: "new_failure" | "recovered" | "persistent" | "passed" | "unverified"; reason: string;
}
export interface ExecutionReview {
  id: number; project_id: number | null; environment_id: number | null; plan_id: string | null;
  mode: "independent" | "sequence"; retry_ids: number[]; changed_ids: number[];
  failed_count: number; error_count: number; blocked: string[];
  previous: Array<{ id: number; name: string; total: number; failed: number }>; comparison: ExecutionChange[];
}

export async function executionChoices(project: number, options: {
  page?: number; ids?: number[]; keyword?: string; level?: string;
}): Promise<ExecutionChoices> {
  const { ids, ...filters } = options;
  if (!project || (ids && (!ids.length || ids.length > 200))) throw new Error("请检查选例范围");
  const data = await http.get("/executions/choices", {
    params: { project_id: project, size: ids ? 200 : 20, ...filters, ids: ids?.join(",") }, silent: true,
  } as any) as unknown as ExecutionChoices;
  if (!Array.isArray(data.items) || data.items.some(item =>
    (item.project_id ?? -1) !== project || !Number.isSafeInteger(item.id) || (ids && !ids.includes(item.id)))
    || (ids && data.items.length !== data.total)) throw new Error("选例明细与项目或范围不符，请重新加载");
  return data;
}

export function executionReview(id: number, against?: number) {
  return http.get("/executions/" + id + "/review", { params: {against}, silent: true } as any) as unknown as Promise<ExecutionReview>;
}
