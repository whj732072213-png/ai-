import type {Dataset,Detail,FixtureAction} from "@/api/fixtures";

export const batchStates={ready:"初态就绪",changed:"已模拟",interrupted:"模拟中断",cleaned:"已清理",unknown:"待核实"};
export function validBatch(b:Detail,pid:number,id:number|undefined,rid:number) {
  if(b.project_id!==pid || b.preparation_id!==rid || (id!==undefined && b.id!==id) ||
      !Number.isSafeInteger(b.id) || b.id<1 || !Number.isSafeInteger(b.revision) || b.revision<1 ||
      !Number.isSafeInteger(b.count) || b.count<0 || !Array.isArray(b.rows) ||
      !/^[0-9a-f]{64}$/.test(b.token) || !Object.prototype.hasOwnProperty.call(batchStates,b.status))return false;
  if(!b.can_use)return !b.rows.length;
  return b.verified && b.source_current && ["ready","interrupted","changed"].includes(b.status)
    && b.count===b.rows.length && b.count>0 &&
    b.rows.every((r,i)=>r.id==="LAB-"+b.id+"-"+(i+1) && !!r.fields);
}
export function matchesData(b:Detail,data:Dataset){
  return b.can_use && b.verified && b.source_current && ["ready","changed"].includes(b.status)
    && data.schema==="atp-fixtures/v1" && data.synthetic && data.project_id===b.project_id &&
    data.batch_id===b.id && data.preparation_id===b.preparation_id && data.revision===b.revision &&
    data.recipe===b.recipe && data.status===b.status && Object.keys(data).length===9 &&
    JSON.stringify(data.rows)===JSON.stringify(b.rows);
}
export function available(b:Detail):FixtureAction[]{
  if(!b.verified || b.status==="cleaned" || b.exclusive)return [];
  if(!b.can_use)return ["cleanup"];
  const direct:FixtureAction[]=b.status==="interrupted"?["restore"]:
    b.status==="ready"?["exercise","interrupt"]:["exercise","restore"];
  return [...direct,"exercise_clean","cleanup"];
}

export function sampleCommand(pid:number,rid:number,recipe:string,snapshot:string,port:number) {
  if(![pid,rid,port].every(n=>Number.isSafeInteger(n) && n>0) || port>65535 ||
    !/^[a-z][a-z_]{0,31}$/.test(recipe) || !/^[a-f0-9]{16}$/.test(snapshot))return "";
  return "python3 scripts/fixture_session.py --project "+pid+" --preparation "+rid+
    " --recipe "+recipe+" --snapshot "+snapshot+" --port "+port;
}
