import type { CandidatePlan } from "./reports";
import http from "./http";

export type MemberType = "api" | "manual" | "web" | "pending";
export type Status = "passed" | "missing" | "review" | "failed";
export interface DeliveryScope {
  project_id:number; build:string; environment:string; owner:string;
  sheet_id?:number | null; api?:CandidatePlan | null;
  web_suite_id?:number | null; web_environment_id?:number | null; pending:string[];
}
export interface Source {
  key:string; kind:MemberType; label:string; id:number; version?:number;
  ref_versions?:(number|null)[]; phases?:("setup"|"main"|"teardown")[]; writes?:boolean; skipped?:boolean;
}
export interface Target {kind:Exclude<MemberType,"pending">; label:string; id:number; isolated?:boolean}
export interface Group {label:string;keys:string[]}
export interface Draft {members:Source[]; targets:Target[]; review_key:string}
export interface DeliveryPlan extends Draft {
  scope:DeliveryScope; groups:Group[]; plan_id:string; frozen_at:string; seal:string;
  web_boundary:number; web_key:string | null; sheet_key:string | null;
}
export interface Observation {observed_build:string; reviewer:string; cleanup_confirmed:boolean}
export interface Evidence extends Source {
  status:Status; reason:string; execution_id?:number; result_id?:number; run_id?:number; step_id?:number;
  interrupted_run?:number; event?:number; first_failure?:number; failure_result_id?:number; cleanup?:string; cleanup_event?:number; sheet_revision?:number;
}
export interface BehaviorResult {label:string;status:Status;members:Evidence[]}
export interface DeliveryReport extends Observation, Pick<DeliveryScope,"project_id"|"build"|"environment"|"owner"|"sheet_id"|"web_suite_id"> {
  state:"blocked"|"insufficient"|"needs_review"|"covered"; plan_id:string; api_plan_id?:string;
  verified_at:string; frozen_at:string; targets:Target[]; total:number; counts:Record<Status,number>;
  behaviors:BehaviorResult[]; blocks:string[]; gaps:string[]; reviews:string[]; release_authorized:false;
}
const root="/reports/delivery/";
const options={silent:true,timeout:30000};
export const previewDelivery=(scope:DeliveryScope)=>http.post<never,Draft>(root+"scope",{scope},options);
export const freezeDelivery=(scope:DeliveryScope,confirm_key:string,groups:Group[],targets_confirmed:boolean)=>
  http.post<never,{plan:DeliveryPlan}>(root+"scope",{scope,confirm_key,groups,targets_confirmed},options);
export const assessDelivery=(plan:DeliveryPlan,fields:Observation)=>
  http.post<never,DeliveryReport>(root+"assess",{plan,...fields},options);
export const runDelivery=(plan:DeliveryPlan,observed_build:string,confirmed:boolean)=>
  http.post<never,{run_id:number}>(root+"web",{plan,observed_build,confirmed},options);
