import type { CoverageItem } from "@/api/reports";
import { designPath } from "./designFlow";

const prefix = "coverage-return:1:";
const lifetime = 2*60*60*1000;
const valid = (n:unknown):n is number => Number.isSafeInteger(n) && Number(n)>0;
const ownerId = (n:unknown) => n===-1 || valid(n);
const stages = ["all","no_testpoint","no_case","pending_review","not_executed","failed","partial","insufficient","needs_review","passed"];
export type CoverageTrail = {
  project:number; owner:number; requirement:number; document:number|null;
  module:string; keyword:string; status:string; page:number; size:number;
};
type SavedTrail = CoverageTrail & {created:number};
function matches(value:SavedTrail) {
  return !!value && Number.isFinite(value.created) && value.created<=Date.now() && Date.now()-value.created<lifetime
    && ownerId(value.owner) && (value.project===0 || value.project===value.owner) && valid(value.requirement)
    && (value.document===null || valid(value.document)) && typeof value.module==="string" && value.module.length<=512
    && typeof value.keyword==="string" && value.keyword.length<=512 && stages.includes(value.status)
    && valid(value.page) && [20,50,100].includes(value.size);
}
export function readTrail(storage:Storage, key:unknown):SavedTrail|null {
  if (typeof key!=="string" || !/^[a-f0-9-]{36}$/.test(key)) return null;
  try {
    const value=JSON.parse(storage.getItem(prefix+key) || "null");
    return matches(value) ? value : null;
  } catch { return null; }
}

export function saveTrail(storage:Storage, state:CoverageTrail, existing?:string) {
  const record={...state,created:Date.now()};
  if (!matches(record)) throw new Error("报告筛选范围无效");
  const previous=readTrail(storage,existing);
  const key=previous?.project===record.project && previous.owner===record.owner && previous.requirement===record.requirement ? existing! : crypto.randomUUID();
  storage.setItem(prefix+key,JSON.stringify(record));
  return key;
}
export function coverageBack(storage:Storage,query:Record<string,unknown>) {
  const token=query.coverage_ref;
  const record=readTrail(storage,token);
  if (!record || typeof token!=="string" || String(record.owner)!==query.project_id) return null;
  return {path:"/reports",query:{project_id:String(record.project),coverage_ref:token}};
}
export function coverageAction(row:CoverageItem) {
  const r=row.requirement;
  if (!r.project_id || r.stale || r.review_status==="rejected") return "核对来源";
  if (r.review_status!=="approved") return "复核需求";
  return ({
    failed:"查看失败",partial:"查看失败",needs_review:"复核原记录",no_testpoint:"补测试点",no_case:"补用例",
    pending_review:"继续复核",not_executed:"准备验证",insufficient:"核对证据",passed:"查看证据",
  } as Record<string,string>)[row.coverage_state] || "查看进度";
}
export type FocusKind="requirement"|"point"|"case";
export function scopeTarget(row:CoverageItem,kind:FocusKind,id:number,type?:string) {
  const r=row.requirement;
  if (!valid(r.project_id) || !valid(id) || !valid(r.id) || (kind==="requirement" && id!==r.id)) return null;
  const stage=kind==="requirement"?"requirements":kind==="point"?"testpoints":"testcases";
  const target=designPath(stage,{project:r.project_id,document:r.document_id,requirements:[r.id]})!;
  target.query.design_for=String(r.id);
  target.query[kind==="requirement"?"requirement_id":kind==="point"?"testpoint_id":"case_id"]=String(id);
  if (kind==="case" && type==="api") target.query.case_type="api";
  return target;
}
export interface ExecutionPosition {
  project_id:number|null; execution_id:number; result_id:number; case_id:number|null; position:number;
}
export function positionMatches(row:ExecutionPosition, project:number, execution:number, result:number, testCase?:number) {
  return !!row && row.project_id!==undefined && ownerId(project) && valid(result) && valid(execution) && (row?.project_id ?? -1)===project
    && row.execution_id===execution && row.result_id===result && (testCase===undefined || (valid(testCase) && row.case_id===testCase))
    && Number.isSafeInteger(row.position) && row.position>=0;
}
