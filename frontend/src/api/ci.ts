import http from "./http";
import type {Advice,ImpactScope,PreparationLink} from "./impact";

export interface Plan {
  schema:"atp-ci-plan/v1";project_id:number;build_id:number;plan_id:string;digest:string;
  cases:{id:number;version:number}[];gap_count:number;manual_count:number;deferred_count:number;
  release_authorized:false;executed:false;
}
export interface Round {
  status:"reported_passed"|"failed"|"incomplete";attempt:number;
  passed:number;failed:number[];error:number[];skipped:number[];missing:number[];
}
export interface Entry {
  plan:Plan;recent:Round[];latest:Round|null;first_failure:Round|null;verified:false;executed:false;release_authorized:false;
}
interface Context {project_id:number;snapshot:string}
export interface History extends Context {items:Entry[];page:number;size:number;total:number}
export interface Update extends Context {entry:Entry;duplicate:boolean}

const base="/reports/impact/ci";
const quiet={silent:true,timeout:45000};
export function checkedAdvice(scope:ImpactScope,a:Advice,link?:PreparationLink){
  return {scope,fingerprint:a.fingerprint,snapshot:a.snapshot,preparation_id:link?.preparation_id,edit_token:link?.edit_token};
}
type Check=ReturnType<typeof checkedAdvice>;

export function ciHistory(check:Check,page=1){
  return http.post<never,History>(base+"/history",check,{...quiet,params:{page}});
}
export function ciExport(analysis:Check,build_id:number,case_ids:number[]){
  return http.post<never,Update>(base+"/plan",{analysis,build_id,case_ids},quiet);
}
export function ciImport(analysis:Check,plan_id:string,receipt:string){
  return http.post<never,Update>(base+"/receipt",{analysis,plan_id,receipt},quiet);
}
