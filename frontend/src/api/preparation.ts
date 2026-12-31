import http from "./http";
import type { Behavior } from "./worksheets";

export const modes = {new:"新增需求", supplement:"补充需求", revision:"完整改版"};
export type Mode = keyof typeof modes;
export interface Material {
  text:string; mode:Mode; project_id:number | null; source_id:number | null;
}
export interface Sheet {
  questions: {question:string; answer:string}[];
  scenarios: Behavior[];
  preparation:string;
  cleanup:string;
  checks:string;
}
export interface PreviewAction {
  title:string; basis:string; line:number; setup:string; data:Record<string,unknown>; steps:string[];
  outcome:string; question:string; exploratory:boolean;
}
export interface GapGuide {
  sample:string; steps:[string,string]; question:string;
}
export type PendingSource =
  | {section:"rules";index:number;reason:"length"|"scope"|"wording"|"target"}
  | {section:"unclear";index:number;reason:"clarify"|"conflict"};
export interface ActionPreview {
  eligible:number; pending:number; planned:number; exploratory:number; unmapped:number;
  pending_sources?:PendingSource[];
  pending_guides?:{index:number;guide:GapGuide}[];
  truncated:boolean; rows:PreviewAction[]; gaps:{line:number;quote:string;guide?:GapGuide}[];
}
export interface RelatedCheck { id:number; title:string; reason:string }
export interface DocumentOrigin { document_id:number; version:number }
export interface ModuleHint {title:string; line:number; rules:number; planned:number; exploratory:number}
export interface SavedModules {project_id:number;document_id:number;requirement_ids:number[];duplicate:boolean}
export interface Draft extends Material {
  modules?:ModuleHint[];
  section?:{title:string;start:number;end:number;line:number};
  document_origin?:DocumentOrigin;
  word_tables?:number;
  permission_changes?:{role:string;operation:string;before:"允许"|"禁止";after:"允许"|"禁止"}[];
  related_checks?: RelatedCheck[];
  title:string;
  analysis:{rules:string[];context:string[];unclear:string[];excluded?:string[]};
  sheet:Sheet;
  action_preview?:ActionPreview;
  original_preview?:ActionPreview;
  notice:string; user_story?:string; case_count?:number; tracked_questions?:boolean;

  id?:number; review_status?:string; can_reuse?:boolean; document_name?:string; stale?:boolean; revision?:number; read_only?:string; duplicate?:boolean; edit_token?:string;
  related?:Entry[]; source?:Entry & {text:string;token:string}; source_token?:string;
  changes?:Changes; review_notes?:ReviewNote[];
}

export interface Entry {
  id:number; project_id:number; title:string; document_name:string; mode?:Mode;
  stale?:boolean; review_status?:string;
}
export interface Comparison {
  old:string; new:string;
  samples:{input:string; old:string; new:string; changed:boolean}[];
}
export interface Changes {comparisons?:Comparison[];added:string[];removed:string[];kept:string[];impact:string}
const quiet={silent:true,timeout:15000};
const base="/requirements/preparation";
export async function preview(material:Material, assist:boolean, signal?:AbortSignal) {
  const request=(useModel:boolean)=>http.post<never,Draft>(base+"/preview",{...material,assist:useModel},{...quiet,signal});
  try {return await request(assist);}
  catch(e:any){
    if(!assist || (e?.code!=="ECONNABORTED" && e?.code!=="ETIMEDOUT"))throw e;
    const local=await request(false);
    local.notice="模型响应超时，已使用本地初稿。"+(local.notice || "");
    return local;
  }
}

export const documentDraft = (project_id:number,origin:DocumentOrigin) =>
  http.post<never,Draft>(base+"/document-preview",{project_id,...origin},quiet);

export const search = (project_id:number,q:string,page:number,saved:boolean) =>
  http.get<never,{items:Entry[];total:number;size:number;page:number}>(base+"/sources",{...quiet,params:{project_id,q,page,saved}});
export const read = (project_id:number,id:number) =>
  http.get<never,Draft>(base+"/"+id,{...quiet,params:{project_id}});
export async function saveModules(d:Draft) {
  const {text,project_id,modules,document_origin}=d;
  if(!project_id || d.id || d.source || d.mode!=="new" || !modules || modules.length<2)throw Error();
  const result=await http.post<never,SavedModules>(base+"/modules",{project_id,text,modules,document_origin},quiet);
  const ids=result.requirement_ids;
  if(result.project_id!==project_id || !Number.isSafeInteger(result.document_id) || result.document_id<=0 ||
     (document_origin && result.document_id!==document_origin.document_id) || !Array.isArray(ids) ||
     ids.length!==modules.length || new Set(ids).size!==ids.length || !ids.every(id=>Number.isSafeInteger(id) && id>0))throw Error();
  return result;
}
export function save(d:Draft,project_id:number) {
  const {id,title,sheet,mode,text,source_id,source_token,edit_token}=d;
  return id?http.put<never,Draft>(base+"/"+id,{project_id,title,sheet,edit_token},quiet)
    :http.post<never,Draft>(base,{project_id,title,sheet,mode,text,source_id,source_token,document_origin:d.document_origin},quiet);
}

export type Decision = "keep" | "edit" | "add" | "retire";
export const decisionNames = {keep:"沿用", edit:"修改", add:"新增", retire:"停用", review:"待核对"} as const;
export interface Selection {
  key:string; action:Decision; label?:string; expected?:string; write_case?:boolean; reason?:string;
}
export interface ReviewNote {
  question:string|null; answer:string|null; rule:string; check:string; current:boolean; resolved:boolean;
  revision:number; source_id:number|null;
  items:(Selection & {drifted?:boolean; case_id?:number; version?:number; written_version?:number; before?:string})[];
}
export interface ImpactRow {
  scope_check?:boolean;
  key:string; kind:"case"|"scenario"|"new"|"rule"; proposed_label?:string; adopted?:Decision; target_position?:number; target_expected?:string; position?:number; case_id?:number; version?:number;
  label:string; expected:string; proposed:string; reason:string; action:Decision | "review";
  can_edit_case:boolean; protected?:boolean; status?:string;
}
export interface ImpactReport {
  related_checks?: RelatedCheck[];
  id:number; project_id:number; focus:number; revision:number; edit_token:string; token:string;
  summary?:string; source_title?:string; question?:string; answer?:string; clarification?:{id:number;status:string};
  rule:string; check:string; blocked:string; read_only:string; skipped:number;
  rules:{id?:number; name:string; text:string; pending?:boolean; terms?:string[]}[];
  rows:ImpactRow[];
}
export interface Adoption {
  rule:string; check:string; resolve:boolean; choices:Selection[];
}
export const previewImpact = (draft:Draft, focus:number) =>
  http.get<never,ImpactReport>(base+"/"+draft.id+"/impact",{...quiet,params:{project_id:draft.project_id,focus}});
export const confirmImpact = (view:ImpactReport, adoption:Adoption) =>
  http.post<never,Draft>(base+"/"+view.id+"/impact",{
    project_id:view.project_id,focus:view.focus,token:view.token,...adoption
  },quiet);
