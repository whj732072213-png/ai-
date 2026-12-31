import type {Advice} from "@/api/impact";
import type {Entry,Round,Plan} from "@/api/ci";

export const statuses={reported_passed:"申报全过",failed:"有失败或异常",incomplete:"覆盖不完整"};
export const statusGroups={failed:"失败",error:"异常",skipped:"跳过",missing:"缺项"};
export const buildId=(text:string)=>/^[1-9][0-9]{0,11}$/.test(text)?Number(text):0;
const positive=(n:number)=>Number.isSafeInteger(n) && n>0;
function exact(obj:object,keys:string[]){
  return obj && typeof obj==="object" && Object.keys(obj).length===keys.length &&
    keys.every(k=>Object.prototype.hasOwnProperty.call(obj,k));
}
export function planned(advice:Advice,manual:number[]){
  const extras=new Set(manual);
  return advice.rows.filter(r=>r.ci && r.selectable && r.kind==="api" &&
    (r.selection==="include" || (r.selection==="defer" && extras.has(r.id)))).map(r=>r.id).sort((a,b)=>a-b);
}

function validRound(row:Round,scope:Set<number>){
  if(!exact(row,["attempt","status","passed",...Object.keys(statusGroups)]) ||
      !positive(row.attempt) || row.attempt>999999 || !Number.isSafeInteger(row.passed) || row.passed<0)return false;
  const rest=new Set(scope);
  for(const key of Object.keys(statusGroups) as (keyof typeof statusGroups)[]){
    if(!Array.isArray(row[key]) || !row[key].every(id=>rest.delete(id)))return false;
  }
  const status=row.failed.length || row.error.length?"failed":row.skipped.length || row.missing.length?"incomplete":"reported_passed";
  return row.passed===rest.size && row.status===status;
}

export function validEntry(item:Entry,a:Advice){
  if(!item || item.release_authorized!==false || item.verified!==false || item.executed!==false)return false;
  const p=item.plan;
  if(!exact(p,["schema","plan_id","digest","project_id","build_id","cases","manual_count","gap_count",
    "deferred_count","executed","release_authorized"]) || p.schema!=="atp-ci-plan/v1" ||
    p.project_id!==a.project_id || !positive(p.project_id) || !positive(p.build_id) || p.build_id>=1e12 ||
    !/^[a-f0-9]{32}$/.test(p.plan_id) || !/^[a-f0-9]{64}$/.test(p.digest) ||
    !Array.isArray(p.cases) || !p.cases.length || p.cases.length>200 ||
    p.gap_count!==a.gap_count || p.executed!==false || p.release_authorized!==false)return false;
  const all=new Map(a.rows.filter(r=>r.kind==="api" && r.ci && r.selectable).map(r=>[r.id,r.version]));
  const ids=new Set(p.cases.map(c=>c?.id));
  if(ids.size!==p.cases.length || p.manual_count!==a.rows.length-all.size || p.deferred_count!==all.size-ids.size ||
    !planned(a,[]).every(id=>ids.has(id)) || !p.cases.every((c,i)=>exact(c,["id","version"]) && positive(c.id)
      && positive(c.version) && all.get(c.id)===c.version && (!i || p.cases[i-1].id<c.id)))return false;
  const current=item.latest,first=item.first_failure;
  if(!Array.isArray(item.recent) || item.recent.length>5)return false;
  if(current===null)return first===null && item.recent.length===0;
  if(!validRound(current,ids))return false;
  let prior=current.attempt;
  for(const r of item.recent){
    if(!validRound(r,ids) || r.attempt>=prior || r.attempt===first?.attempt ||
        (r.status==="failed" && (!first || first.attempt>r.attempt)))return false;
    prior=r.attempt;
  }
  if(first===null)return current.status!=="failed";
  if(!validRound(first,ids) || first.status!=="failed" || first.attempt>current.attempt)return false;
  return first.attempt!==current.attempt || JSON.stringify(first)===JSON.stringify(current);
}

export function planName(plan:Plan){
  return "atp-"+plan.build_id+"-"+plan.plan_id.slice(0,8);
}
export function pytestCommand(entry:Entry){
  const base=planName(entry.plan);
  const attempt=(entry.latest?.attempt||0)+1;
  return 'python3 -m pytest -p scripts.ci_regression --atp-plan '+base+'.json --atp-build "$ATP_BUILD_ID"'+
    ' --atp-attempt '+attempt+' --atp-receipt '+base+'-r'+attempt+'.json test_'+base.replace(/-/g,"_")+'.py';
}
export function pytestTemplate(plan:Plan){
  return ['"""每条替换为实际的隔离测试。保留编号和版本，未实现的条目会跳过并阻止全过。"""',
    'import pytest','',...plan.cases.flatMap(c=>['',
      '@pytest.mark.atp_case(project='+plan.project_id+', case='+c.id+', version='+c.version+')',
      'def test_atp_'+c.id+'():',
      '    pytest.skip("请实现对应版本的检查和断言")',''])].join("\n");
}
