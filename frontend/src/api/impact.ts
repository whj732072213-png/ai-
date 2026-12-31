import http from "./http";
import type {PlanReason, Selection} from "@/utils/regressionPlan";

export interface ImpactOptions {
  project_id: number;
  documents: { id: number; name: string }[];
  scan_id: number | null;
  commit: string;
}
export interface ImpactScope {
  project_id: number;
  requirement_ids: number[];
  operations: string[];
  files: string[];
  before_id: number | null;
  after_id: number | null;
}
export interface ImpactCandidate {
  kind: "api" | "functional" | "web";
  id: number;
  version: number;
  name: string;
  requirement_id: number | null;
  reasons: string[];
  blockers: string[];
  selectable: boolean;
}
export interface ImpactReport {
  project_id: number;
  fingerprint: string;
  changes: string[];
  gaps: string[];
  candidates: ImpactCandidate[];
  release_authorized: false;
}
export interface ImpactConfirmation {
  project_id: number;
  fingerprint: string;
  case_ids: number[];
}

// 失败时由视图按请求批次给出固定提示，避免旧请求弹窗或回显用户输入。
const options = { silent: true, timeout: 45000 };
export function impactOptions(projectId: number) {
  return http.get("/reports/impact/options", { ...options, params: { project_id: projectId } }) as unknown as Promise<ImpactOptions>;
}
export function analyzeImpact(scope: ImpactScope) {
  return http.post("/reports/impact", scope, options) as unknown as Promise<ImpactReport>;
}
export function confirmImpact(scope: ImpactScope, fingerprint: string, case_ids: number[]) {
  return http.post("/reports/impact/confirm", { scope, fingerprint, case_ids }, options) as unknown as Promise<ImpactConfirmation>;
}

export interface PreparationLink {preparation_id:number;edit_token:string;target:number;auto?:boolean}
export type Basis="requirement"|"schema"|"added"|"removed"|"operation"|"source"|"linked";
export type Focus="repeat"|"boundary"|"access"|"money"|"state"|"capacity"|"approval";
export type Priority="first"|"changed"|"linked"|"manual";
export interface AdviceRow extends Pick<ImpactCandidate,"id"|"version"|"kind"|"selectable"> {
  priority:Priority;basis:Basis[];
  selection:Selection;reason:PlanReason;ci:boolean;same_as:number|null;hits:Focus[];
  history:null|{failed_run:number|null;error_run?:number;latest_run:number;latest_status:"passed"|"failed"|"error"};
}
export interface Advice {
  project_id:number;fingerprint:string;snapshot:string;gap_count:number;rows:AdviceRow[];
  executed:false;release_authorized:false;
  comparison:null|{preparation_id:number;revision:number;mode:"new"|"supplement"|"revision";
    source_id:number|null;added:number;removed:number;kept:number;focus:Focus[]};
}
export const getAdvice=(scope:ImpactScope,fingerprint:string,link?:PreparationLink,snapshot?:string)=>
  http.post<never,Advice>("/reports/impact/advice",{scope,fingerprint,snapshot,
    preparation_id:link?.preparation_id,edit_token:link?.edit_token},options);
