import http from "./http";

export type Status="ready"|"changed"|"interrupted"|"cleaned"|"unknown";
export type FixtureAction="exercise"|"restore"|"interrupt"|"cleanup"|"exercise_clean";
export interface Batch {
  id:number; project_id:number; preparation_id:number; recipe:string; title:string; source_title:string; revision:number;
  count:number; status:Status; verified:boolean; exclusive:boolean; updated_at:string;
}
export interface FixturePlan {
  project_id:number; preparation_id:number; edit_token:string; active?:Batch; recipe?:string;
  options:{key:string;snapshot:string;name:string;action:string;count:number;description:string}[];
}
export interface FixturePage {items:Batch[];total:number;size:number;page:number;live:number}
export interface FixtureRow {id:string;role:string;fields:Record<string,string|number>}
export interface Detail extends Batch {
  action_label:string; fields:Record<string,string>; token:string; can_use:boolean;
  warning:string; rows:FixtureRow[]; source_current:boolean; reused:boolean;
  delta:{id:string;field:string;before:string|number;after:string|number}[];
  events:{action:string;label:string;note:string;time:string;revision:number;remaining:number}[];
}
export interface Dataset {
  schema:string; synthetic:boolean; project_id:number; batch_id:number; revision:number;
  preparation_id:number; recipe:string; status:Status; rows:FixtureRow[];
}
const base="/fixtures";
const quiet={silent:true,timeout:15000};
export function listFixtures(project_id:number,active=false,page=1){
  return http.get<never,FixturePage>(base,{...quiet,params:{project_id,active,page}});
}
export function queryPlan(project_id:number,rid:number) {
  return http.get<never,FixturePlan>(base+"/plans/"+rid,{...quiet,params:{project_id}});
}
export function readBatch(project_id:number,id:number) {
  return http.get<never,Detail>(base+"/"+id,{...quiet,params:{project_id}});
}
export function createBatch(plan:FixturePlan,recipe:string,request_id:string,exercise_clean=false) {
  const {project_id,preparation_id,edit_token}=plan;
  return http.post<never,Detail>(base,{project_id,preparation_id,edit_token,recipe,request_id,exercise_clean},quiet);
}
export function changeBatch(b:Detail,action:FixtureAction,release_abandoned=false) {
  const {project_id,revision,token}=b;
  return http.post<never,Detail>(base+"/"+b.id+"/actions",{project_id,revision,token,action,release_abandoned},quiet);
}
export function getDataset(b:Detail){
  return http.get<never,Dataset>(base+"/"+b.id+"/data",{...quiet,params:{project_id:b.project_id,revision:b.revision}});
}
