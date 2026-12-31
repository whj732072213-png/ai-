import type {DeliveryPlan,DeliveryReport,Evidence,Observation,Source,Status,Target} from "@/api/delivery";

export const kindName={manual:"人工",api:"接口",web:"Web",pending:"补测"};
export const stateName={covered:"范围内证据齐全",blocked:"存在阻断",insufficient:"证据不足",needs_review:"需要复核"};
export const statusName={failed:"失败",missing:"待补证",review:"待复核",passed:"通过"};
const severity=Object.keys(statusName) as Status[];
const phaseName={setup:"前置",main:"主体",teardown:"后置"};
const prefix="test-delivery:";
function id(value:unknown):value is number {return Number.isSafeInteger(value) && Number(value)>0;}
function validPlan(value:DeliveryPlan, project:number) {
  if (!id(project) || value?.scope?.project_id!==project || !/^[a-f0-9]{32}$/.test(value.plan_id)
      || !/^[a-f0-9]{64}$/.test(value.seal) || !Array.isArray(value.members) || !value.members.length
      || value.members.length>800 || !Array.isArray(value.groups) || !Array.isArray(value.targets)) return false;
  const remaining=new Set<string>();
  for(const m of value.members) {
    if(!m || !Object.prototype.hasOwnProperty.call(kindName,m.kind) || !id(m.id) || m.key!==m.kind+":"+m.id
       || typeof m.label!=="string" || (m.phases!==undefined && !Array.isArray(m.phases)) || remaining.has(m.key)) return false;
    remaining.add(m.key);
  }
  return value.groups.every(g=>Array.isArray(g?.keys) && g.keys.length>1 && g.keys.every(k=>remaining.delete(k)));
}

export function storeDelivery(storage:Storage, plan:DeliveryPlan) {
  if (!validPlan(plan,plan.scope.project_id)) throw Error("范围明细异常，未保存，请重新核对");
  storage.setItem(prefix+plan.scope.project_id,JSON.stringify(plan));
}
export function readDelivery(storage:Storage, project:number):DeliveryPlan|null {
  try {
    const value=JSON.parse(storage.getItem(prefix+project)||"null");
    return validPlan(value,project)?value:null;
  } catch {return null;}
}
export function removeDelivery(storage:Storage, plan:DeliveryPlan) {
  if (readDelivery(storage,plan.scope.project_id)?.plan_id===plan.plan_id) storage.removeItem(prefix+plan.scope.project_id);
}
export function deliveryBack(storage:Storage,query:Record<string,unknown>) {
  const project=query.project_id;
  if(typeof project!=="string" || !/^[1-9]\d*$/.test(project) || typeof query.delivery!=="string") return null;
  const plan=readDelivery(storage,Number(project));
  if(!plan || plan.plan_id!==query.delivery) return null;
  return {path:"/reports",query:{project_id:project,delivery:plan.plan_id}};
}
export function deliveryLink(plan:DeliveryPlan,row:Evidence,first=false) {
  const run=first?(row.first_failure||row.interrupted_run):(row.kind==="api"?row.execution_id:row.run_id);
  if(!id(run) || !id(row.id)) return null;
  const query={project_id:plan.scope.project_id,delivery:plan.plan_id,id:run};
  if(row.kind==="web") return {path:"/e2e/runs",query:{...query,...(first && !row.first_failure?{}:{scenario_id:row.id})}};
  if(row.kind!=="api") return null;
  const result=first?row.failure_result_id:row.result_id;
  return {path:"/executions",query:{...query,...(id(result)?{result_id:result,result_case:row.id}:{})}};
}

/** 冻结和核对之间新增或遗漏成员、重新分组、汇总与明细不符，均不能展示为本次结论。 */
export function assessmentMatches(plan:DeliveryPlan,fields:Observation,result:DeliveryReport) {
  try {
    const scope=plan.scope;
    if(!validPlan(plan,scope.project_id) || result.plan_id!==plan.plan_id || result.frozen_at!==plan.frozen_at
      || result.project_id!==scope.project_id || result.build!==scope.build || result.owner!==scope.owner
      || result.environment!==scope.environment || result.observed_build!==fields.observed_build
      || result.reviewer!==fields.reviewer || result.cleanup_confirmed!==fields.cleanup_confirmed
      || result.release_authorized!==false || !result.verified_at
      || (result.sheet_id??null)!==(scope.sheet_id??null) || (result.web_suite_id??null)!==(scope.web_suite_id??null)
      || (result.api_plan_id??null)!==(scope.api?.plan_id??null)
      || JSON.stringify(result.targets)!==JSON.stringify(plan.targets)
      || ![result.blocks,result.reviews,result.gaps].every(a=>Array.isArray(a)&&a.every(v=>typeof v==="string"))) return false;
    const sources=new Map(plan.members.map(m=>[m.key,m]));
    const together=new Set(plan.groups.flatMap(g=>g.keys));
    const ordered=[...plan.groups,...plan.members.filter(m=>!together.has(m.key)).map(m=>({label:m.label,keys:[m.key]}))];
    if(result.total!==ordered.length || result.behaviors.length!==ordered.length) return false;
    const counts={failed:0,missing:0,review:0,passed:0};
    for (const [index,g] of ordered.entries()) {
      const row=result.behaviors[index];
      if(row.label!==g.label || row.members.length!==g.keys.length || !Object.prototype.hasOwnProperty.call(counts,row.status)) return false;
      for(const [idx,m] of row.members.entries()) {
        const frozen=sources.get(g.keys[idx]);
        if(!frozen || !Object.entries(frozen).every(([k,v])=>JSON.stringify(m[k as keyof Source])===JSON.stringify(v))
           || typeof m.reason!=="string" || !Object.prototype.hasOwnProperty.call(counts,m.status)) return false;
        if(m.status==="passed" && (!fields.cleanup_confirmed || fields.observed_build!==scope.build
          || m.kind==="pending" || m.skipped || !id(m.kind==="api"?m.result_id:m.kind==="web"?m.run_id:m.event))) return false;
      }
      if(row.status!==severity.find(s=>row.members.some(m=>m.status===s))) return false;
      counts[row.status]++;
    }
    const state=counts.failed||result.blocks.length?"blocked":counts.missing||result.gaps.length?"insufficient":
      counts.review||result.reviews.length?"needs_review":"covered";
    return state===result.state && severity.every(s=>result.counts[s]===counts[s]) &&
      (state!=="covered" || (!!fields.reviewer && fields.cleanup_confirmed && fields.observed_build===scope.build));
  } catch {return false;}
}

export function sourceText(m:Source) {
  const old=[...new Set(m.ref_versions?.filter(v=>v && v!==m.version)??[])];
  return kindName[m.kind]+" #"+m.id+(m.version?" · v"+m.version:"")+
    (old.length?" · 选入时 v"+old.join("、v"):"")+(m.phases?.length?" · "+m.phases.map(p=>phaseName[p]).join(" → "):"")+(m.writes?" · 涉及写入":"")+(m.skipped?" · 将跳过":"");
}
export function targetText(t:Target) {
  return (t.kind==="manual"?"核验单":kindName[t.kind]+"环境")+" #"+t.id+" · "+t.label+
    (t.kind==="manual"?"":t.isolated?" · 隔离":" · 未标记隔离");
}
export function referenceText(m:Evidence) {
  const refs=[];
  if(m.event) refs.push("观察 "+m.event);
  if(m.cleanup_event) refs.push("清理记录 "+m.cleanup_event);
  if(m.execution_id || m.run_id) refs.push("执行 #"+(m.execution_id||m.run_id));
  if(m.result_id) refs.push("结果 #"+m.result_id);
  if(m.step_id) refs.push("步骤记录 #"+m.step_id);
  if(m.interrupted_run) refs.push("未定位到场景的异常执行 #"+m.interrupted_run);
  if(m.first_failure) refs.push("首次失败或异常"+(m.kind==="manual"?"记录 ":"执行 #")+m.first_failure+
    (m.failure_result_id?" · 结果 #"+m.failure_result_id:""));
  return refs.join(" · ");
}
export function displayTime(s:string) {
  return new Date(s+"Z").toLocaleString("zh-CN",{hour12:false});
}
function heading(r:DeliveryReport) {
  return "项目 #"+r.project_id+" · "+r.environment+" · "+r.build+" · "+stateName[r.state];
}
export function totalText(r:DeliveryReport) {
  return "共 "+r.total+" 项业务行为，"+severity.map(s=>statusName[s]+" "+r.counts[s]+" 项").join("，");
}
const limits="仅覆盖已列范围。构建与环境由人工核实，不能据此自动放行。";
function riskLines(r:DeliveryReport) {
  return [...r.blocks.map(v=>"阻断 · "+v),...r.gaps.map(v=>"待补证 · "+v),...r.reviews.map(v=>"待复核 · "+v)];
}
function context(r:DeliveryReport) {
  return [heading(r),totalText(r),"确认人 "+r.owner+"　复核人 "+(r.reviewer||"待填")+"　现场构建 "+(r.observed_build||"待核实")+
    "　清理 "+(r.cleanup_confirmed?"已确认或无需清理":"未确认"),
    "范围 "+r.plan_id+"　冻结 "+displayTime(r.frozen_at)+"　复核 "+displayTime(r.verified_at),
    ...r.targets.map(targetText),...(r.api_plan_id?["接口清单 "+r.api_plan_id]:[]),...(r.web_suite_id?["Web 套件 #"+r.web_suite_id]:[]),limits];
}
function memberLine(m:Evidence) {
  return [sourceText(m),m.label,statusName[m.status],m.reason,referenceText(m)].filter(Boolean).join(" · ");
}
export function reportText(r:DeliveryReport,workOnly=false) {
  const lines=[workOnly?"补测与复核清单":"本次测试报告",...context(r),...riskLines(r)];
  for(const item of r.behaviors) {
    if(workOnly && item.status==="passed") continue;
    lines.push("【"+statusName[item.status]+"】"+item.label);
    for(const m of item.members) if(!workOnly || m.status!=="passed") lines.push("  - "+memberLine(m));
  }
  if(workOnly && r.state==="covered") lines.push("当前范围没有待补测或复核项。");
  return lines.join("\n");
}
const escape=(s:string)=>s.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;");
export function reportHtml(r:DeliveryReport) {
  const e=escape;
  const risks=riskLines(r);
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'+
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\';style-src \'unsafe-inline\'"><title>本次测试报告</title><style>'+
    'body{font:15px/1.7 system-ui,sans-serif;color:#22364a;max-width:900px;margin:4% auto;padding:0 4%;overflow-wrap:anywhere}'+
    'header{border-top:5px solid #226cb5;background:#f2f7fb;padding:16px 24px}h1,h2,h3,p{margin:6px 0}h2{font-size:19px;margin-top:26px}'+
    'article{border-top:1px solid #cad6e3;padding:14px 0;break-inside:avoid}b{color:#985022}.passed{color:#11744b}.failed{color:#b63627}'+
    '@media print{body{margin:0;font-size:11pt}h2,h3{break-after:avoid}}</style></head><body><header><h1>本次测试报告</h1>'+
    context(r).map(s=>"<p>"+e(s)+"</p>").join("")+"</header><h2>风险与待办</h2>"+
    (risks.length?risks.map(s=>"<p>"+e(s)+"</p>").join(""):"<p>未发现额外全局风险，请核对下方逐项结论。</p>")+
    ["待补测与复核","已通过"].map((title,index)=>{
      const rows=r.behaviors.filter(b=>(b.status==="passed")===Boolean(index));
      return rows.length?"<h2>"+title+" · "+rows.length+"</h2>"+rows.map(b=>'<article><h3><b class="'+e(b.status)+'">'+
        statusName[b.status]+"</b>　"+e(b.label)+"</h3>"+b.members.map(m=>"<p>"+e(memberLine(m))+"</p>").join("")+"</article>").join(""):"";
    }).join("")+"</body></html>";
}
