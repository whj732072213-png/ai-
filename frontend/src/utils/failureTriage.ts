import type {FailureRef,Inspection,Locator,Occurrence,Repair} from "@/api/failureTriage";

export const sameRef=(a:FailureRef,b:FailureRef)=>a.kind===b.kind && a.run_id===b.run_id &&
  a.project_id===b.project_id && a.result_id===b.result_id;
const id=(n:unknown)=>Number.isSafeInteger(n) && Number(n)>0;
const validKey=(v:unknown)=>typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const strings=(a:unknown)=>Array.isArray(a) && a.length>0 && a.every(v=>typeof v==="string" && !!v);
export function matchFailure(ref:FailureRef,report:Inspection) {
  try{
    if(!sameRef(ref,report) || !id(ref.run_id) || !id(ref.result_id) || (!id(ref.project_id)&&ref.project_id!==-1)
      || !["failed","error"].includes(report.status) || !Array.isArray(report.history) || report.history.length>8
      || !strings(report.facts) || !strings(report.checks) || !report.title || !report.code) return false;
    if(report.history.length && report.code==="UNKNOWN") return false;
    return report.history.every(h=>h.status===report.status && id(h.run_id) && id(h.result_id) && h.run_id<ref.run_id
      && id(h.asset_id) && h.asset_id===report.asset_id && h.code===report.code && h.action===report.action &&
      (ref.kind==="web"?h.step===report.step && h.phase===report.phase && h.round===report.round &&
        h.sub_index===report.sub_index && (!report.round || (Number.isSafeInteger(report.sub_index) && Number(report.sub_index)>=0)):
        h.http===report.http && h.assertion===report.assertion && (report.action!=="sequence" ||
          id(report.step) && id(report.occurrence) && h.step===report.step && h.occurrence===report.occurrence)));
  }catch{return false;}
}
export function sourceUrl(ref:FailureRef,source:Occurrence,origin:Record<string,string>={}) {
  if(!id(source?.run_id) || !id(source?.result_id) || !id(source?.asset_id)) return null;
  const query={...origin,id:source.run_id,project_id:ref.project_id};
  return ref.kind==="web"?{path:"/e2e/runs",query:{...query,scenario_id:source.asset_id,step_result:source.result_id}}:
    {path:"/executions",query:{...query,result_case:source.asset_id,result_id:source.result_id}};
}

export function locatorText(t?:Locator) {
  const type:Record<string,string>={test_id:"测试 ID",role:"角色",label:"标签",text:"文字",placeholder:"占位提示",css:"CSS"};
  return t?[type[t.type]||t.type,t.role,t.name||t.value,t.exact?"精确匹配":""].filter(Boolean).join(" · "):"未记录";
}
export function sameTarget(a?:Locator,b?:Locator) {
  return !!a && !!b && a.type===b.type && (a.name||"")===(b.name||"") && (a.value||"")===(b.value||"") &&
    (a.role||"")===(b.role||"") && a.exact===b.exact;
}
function locatorCandidate(t:Locator) {
  if(!t || typeof t!=="object" || !Object.keys(t).every(k=>["type","name","role","exact","value"].includes(k)))return false;
  if(t.type==="test_id")return /^[a-z_][a-z0-9_-]{1,63}$/i.test(t.value||"");
  if(t.type==="css")return /^#[a-z_][a-z0-9_-]{1,63}$/i.test(t.name||"");
  return (t.type==="placeholder" || (t.type==="role" && !!t.role)) && t.exact===true && !!t.name;
}
export function previewMatches(saved:Repair,current:Repair) {
  return !!current && current.step_index===saved.step_index && current.version===saved.version &&
    current.action===saved.action && current.environment_id===saved.environment_id && current.at===saved.at &&
    current.scenario_id===saved.scenario_id && sameRef(saved.ref,current.ref) &&
    sameTarget(saved.old,current.old) && sameTarget(saved.target,current.target) && locatorCandidate(current.target);
}
interface Asset<T> {
  project_id:number|null; id:number; current_version:number; steps:T[]; enabled:boolean; review_status:string;
}
export function patchedSteps<T extends {action:string;target?:Locator}>(scene:Asset<T>,data:Repair):T[]|null {
  const index=data?.step_index;
  if(!scene || !data || !id(scene.id) || !Number.isSafeInteger(index) || index<0 || !scene.steps?.[index] ||
    scene.id!==data.scenario_id || scene.project_id!==data.ref.project_id || data.ref.kind!=="web" ||
    scene.current_version!==data.version || !scene.enabled || scene.review_status!=="approved" ||
    !sameTarget(scene.steps[index].target,data.old) || scene.steps[index].action!==data.action ||
    !locatorCandidate(data.target) || sameTarget(data.old,data.target)) return null;
  return scene.steps.map((s,i)=>i===index?{...s,target:{...data.target}}:s);
}

export function repairPersisted<T extends {action:string;target?:Locator}>(scene:Asset<T>,patch:Repair) {
  const step=scene.steps?.[patch.step_index];
  return scene.id===patch.scenario_id && scene.project_id===patch.ref.project_id &&
    scene.current_version===patch.version+1 && scene.review_status==="draft" &&
    step?.action===patch.action && sameTarget(step.target,patch.target);
}

const storageKey="locator-preview:";
export function keepPreview(storage:Storage,proposal:Repair) {
  if(!validKey(proposal.seal) || !validKey(proposal.source) || !locatorCandidate(proposal.target))throw Error("未通过验证");
  const token=crypto.randomUUID();
  // 每个场景只保留最近一次带入，地址栏不携带定位器或页面信息。
  storage.setItem(storageKey+proposal.scenario_id,JSON.stringify({created:Date.now(),token,proposal}));
  return token;
}
export function readPreview(storage:Storage,key:unknown,project:number,scenario:number):Repair|null {
  try{
    if(typeof key!=="string" || !/^[a-f0-9-]{36}$/.test(key) || !id(project) || !id(scenario))return null;
    const name=storageKey+scenario;
    const record=JSON.parse(storage.getItem(name)||"null");
    if(!record || record.token!==key || !Number.isFinite(record.created) || record.created>Date.now() ||
       Date.now()-record.created>=900000)return null;
    const p=record.proposal;
    return p?.ref?.kind==="web" && p.ref.project_id===project && p.scenario_id===scenario && validKey(p.seal) &&
      validKey(p.source) && id(p.ref.result_id) && id(p.ref.run_id) && locatorCandidate(p.target)?p:null;
  }catch{return null;}
}
export function forgetPreview(storage:Storage,p:Repair) {
  const key=storageKey+p.scenario_id;
  if(JSON.parse(storage.getItem(key)||"null")?.proposal?.seal===p.seal)storage.removeItem(key);
}
