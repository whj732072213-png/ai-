import http from "./http";

export interface FailureRef {
  project_id:number; kind:"api"|"web"; run_id:number; result_id:number;
}
export interface Locator { type:string; name?:string; value?:string; role?:string; exact?:boolean }
export interface LocatorChoice { target:Locator; source:string; at:string; seal:string }
export interface Repair extends LocatorChoice {
  ref:FailureRef; scenario_id:number; version:number; environment_id:number;
  action:string; step_index:number; old:Locator;
}
export interface Occurrence {
  run_id:number; result_id:number; status:"failed"|"error"; asset_id:number|null;
  version:number|null; code:string; action:string; step?:number; phase?:string; round?:number; sub_index?:number|null; occurrence?:number;
  assertion?:number; http?:number; environment_id:number|null;
  defect:string|null; revision:number; confirmed_at?:string;
}
export interface Inspection extends FailureRef,Occurrence {
  active:boolean; facts:string[]; title:string; checks:string[];
  history:Occurrence[]; limited:boolean; degraded:boolean;
  locator?:{ available:boolean; reason?:string; source?:string; old?:Locator; environment_id?:number }|null;
  model?:{summary:string;recommendation:string;possible_causes:string[];evidence:string[]}|null;
}
const root="/reports/failures/";
const options={silent:true,timeout:120000};
export const inspectFailure=(ref:FailureRef,use_model=false)=>
  http.post<never,Inspection>(root+"inspect",{...ref,use_model},options);
export const linkDefect=(ref:FailureRef,defect:string|null,reviewer:string,expected_revision:number)=>
  http.post<never,FailureRef & Pick<Occurrence,"defect"|"revision">>(root+"link",{...ref,defect,reviewer,expected_revision,confirmed:true},options);
export const probeFailure=(ref:FailureRef,source:string,choice?:LocatorChoice)=>
  http.post<never,{result_id?:number;count?:number;choices?:LocatorChoice[];preview?:Repair}>(root+"locators",
    {...ref,source,choice,confirmed:true},options);
export const verifyRepair=(preview:Repair)=>
  http.post<never,Repair>(root+"preview",{preview},options);
