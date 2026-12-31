import type { ExecutionChoice } from "@/api/executionReview";

export type RunMode = "sequence" | "independent";
export interface ApiCombination {
  id: string;
  name: string;
  project: number;
  environment: number | null;
  address: string | null;
  mode: RunMode;
  ids: number[];
  versions: Array<number | null>;
  updated: number;
}

export function combinationKey(project: number, created: string) {
  return "api-combinations:1:" + project + ":" + created;
}

const validId = (value: unknown) => typeof value === "number" && Number.isSafeInteger(value) && value > 0;

export function readCombinations(storage: Storage, key: string, project: number): ApiCombination[] {
  const raw = storage.getItem(key);
  if (raw === null) return [];
  const rows = JSON.parse(raw);
  if (!Array.isArray(rows) || rows.some(c => !c || c.project !== project || !project ||
    typeof c.id !== "string" || !/^[a-f0-9-]{36}$/.test(c.id) ||
    typeof c.name !== "string" || !c.name.trim() || c.name.length > 60 ||
    !Number.isFinite(c.updated) || !["sequence", "independent"].includes(c.mode) ||
    !(c.environment === null || validId(c.environment)) ||
    (c.environment === null ? c.address !== null : typeof c.address !== "string" || !/^[a-f0-9]{64}$/.test(c.address)) ||
    !Array.isArray(c.ids) || !c.ids.length || c.ids.length > 200 || c.ids.some((id: unknown) => !validId(id)) ||
    (c.mode === "independent" && new Set(c.ids).size !== c.ids.length) ||
    !Array.isArray(c.versions) || c.versions.length !== c.ids.length ||
    c.versions.some((v: unknown, i: number) => (v !== null && !validId(v)) || v !== c.versions[c.ids.indexOf(c.ids[i])])) ||
      new Set(rows.map(c => c.id)).size !== rows.length || new Set(rows.map(c => c.name)).size !== rows.length) throw new Error("本机组合数据不可用，未覆盖原记录");
  return rows;
}

export async function addressMark(base: string): Promise<string> {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(base));
  return Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, "0")).join("");
}

export function reconcileOrder(old: number[], selected: number[]): number[] {
  const included = new Set(selected);
  const result = old.filter(id => included.has(id));
  const seen = new Set(result);
  for (const id of included) if (!seen.has(id)) result.push(id);
  return result;
}

export function combinationChanges(record: ApiCombination, choices: ExecutionChoice[]) {
  const current = new Map(choices.map(row => [row.id, row]));
  const blocked: string[] = [], changes: string[] = [];
  for (const id of new Set(record.ids)) {
    const item = current.get(id);
    const version = record.versions[record.ids.indexOf(id)];
    if (!item) blocked.push("#" + id + " 已删除或移出本项目");
    else if (item.problems.length) blocked.push("#" + id + " " + item.problems.join("、"));
    else if (!version || !item.version || item.version !== version)
      changes.push("#" + id + " 由 v" + (version ?? "未知") + " 变为 v" + (item.version ?? "未知"));
  }
  return {blocked, changes};
}

/** 只描述变量名和最近一次明确提供它的步骤。环境凭据和提取值不参与。 */
export function variableFlow(ids: number[], choices: ExecutionChoice[]) {
  const records = new Map(choices.map(row => [row.id, row]));
  const from = new Map<string, number>();
  return ids.map((id, index) => {
    const row = records.get(id);
    const dependencies = (row?.uses || []).map(name => {
      const source = from.get(name);
      return source ? name + " ← 第 " + source + " 步" : name === "token" ? "token ← 环境" : name + " 缺少上游";
    });
    for (const name of [...(row?.defines || []), ...(row?.exports || [])]) from.set(name, index + 1);
    return {id, index, name: row?.name ?? "用例 #" + id, dependencies, exports: row?.exports || [], writes: row?.writes};
  });
}

export type SequenceEdit = {kind:"move"; index:number; to:number} | {kind:"remove"|"repeat"; index:number};

/** 根据本次出现的位置编排。to 从 0 开始，移动后的最终位置不受插入方向影响。 */
export function editSequence(order: readonly number[], edit: SequenceEdit, frozen: boolean) {
  const {index,kind} = edit;
  const validPosition=(n:number)=>Number.isInteger(n) && n>=0 && n<order.length;
  if (!validPosition(index) || order.length>200 || !order.every(validId)) return null;
  const ids = [...order];
  if (kind==="move") {
    if (!validPosition(edit.to) || edit.to===index) return null;
    ids.splice(index,1);
    ids.splice(edit.to,0,order[index]);
    if (ids.every((id,i)=>id===order[i])) return null;
    return {ids,index:edit.to};
  }
  if (frozen) return null;
  if (kind==="repeat" && ids.length<200) {
    ids.splice(index+1,0,ids[index]);
    return {ids,index:index+1};
  }
  if (kind==="remove" && ids.length>1) {
    ids.splice(index,1);
    return {ids,index:Math.min(index,ids.length-1)};
  }
  return null;
}
