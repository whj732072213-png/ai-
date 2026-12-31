import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import ts from "typescript";
const raw=await readFile(new URL("../src/utils/failureTriage.ts",import.meta.url),"utf8");
const {outputText}=ts.transpileModule(raw,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}});
const {matchFailure,sourceUrl,keepPreview,readPreview,sameTarget,patchedSteps,previewMatches,repairPersisted}=
  await import("data:text/javascript;base64,"+Buffer.from(outputText).toString("base64"));
const ref={kind:"web",project_id:11,run_id:21,result_id:50};
const summary={...ref,step:2,phase:"main",round:0,action:"assert_text",asset_id:8,status:"failed",version:4,
  title:"未找到目标",code:"E2E_001",facts:["步骤 2"],checks:["核对"],defect:null,revision:0,environment_id:6,
  history:[{run_id:4,result_id:7,status:"failed",asset_id:8,step:2,round:0,phase:"main",code:"E2E_001",action:"assert_text"}]};
const preview={ref,scenario_id:8,version:4,environment_id:6,step_index:1,action:"assert_text",
  old:{type:"test_id",value:"save-receipt"},target:{type:"test_id",value:"save-receipt-now"},at:"2026-12-29T02:01:02",
  source:"b".repeat(64),seal:"a".repeat(64)};
const scenario={id:8,current_version:4,review_status:"approved",project_id:11,enabled:true,
  steps:[{action:"navigate",url:"/test"},{action:"assert_text",target:preview.old,exact:true,expected:"柜台验票"},
         {action:"assert_count",target:{type:"css",name:".receipt"},expected:1}],
  cleanup_steps:[{action:"click",target:{type:"test_id",value:"remove"}}]};
test("拒绝错项目、错结果、后来的失败或其他动作混入",()=>{
  assert.equal(matchFailure(ref,summary),true);
  for(const patch of [{project_id:0},{result_id:99},{kind:"api"},{status:"passed"},{history:null},{facts:[]}]){
    assert.equal(matchFailure(ref,{...summary,...patch}),false);
  }
  for(const patch of [{run_id:21},{asset_id:7},{code:"E2E_002"},{phase:"setup"},{status:"passed"},{round:2}]){
    assert.equal(matchFailure(ref,{...summary,history:[{...summary.history[0],...patch}]}),false);
  }
});
test("原件链接严格带回项目、执行、动作或接口结果",()=>{
  const previous=summary.history[0];
  assert.deepEqual(sourceUrl(ref,previous).query,{id:4,scenario_id:8,step_result:7,project_id:11});
  assert.deepEqual(sourceUrl({...ref,kind:"api"},previous).query,{id:4,result_case:8,result_id:7,project_id:11});
  assert.equal(sourceUrl(ref,{...previous,run_id:-1}),null);
});
test("只替换目标，保留断言精确性、其他步骤、清理与原始对象",()=>{
  const before=JSON.stringify(scenario);
  assert.ok(sameTarget({...preview.old,role:"",name:""},preview.old));
  assert.ok(!sameTarget({...preview.old,exact:false},{...preview.old,exact:true}));
  const result=patchedSteps(scenario,preview);
  assert.equal(JSON.stringify(scenario),before);
  assert.deepEqual(result,[scenario.steps[0],{...scenario.steps[1],target:preview.target},scenario.steps[2]]);
  for(const patch of [{version:1},{scenario_id:9},{step_index:0},{action:"click"},{old:preview.target},
                      {ref:{...ref,project_id:12}},{target:{type:"css",name:"*"}}]){
    assert.equal(patchedSteps(scenario,{...preview,...patch}),null);
  }
  assert.equal(patchedSteps({...scenario,review_status:"draft"},preview),null);
  assert.equal(previewMatches(preview,{...preview,step_index:0}),false);
});
test("预览只绑定同标签页同项目同场景，篡改、过期和存储异常均不可带入",()=>{
  const data=new Map(),storage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v)};
  const key=keepPreview(storage,preview);
  assert.equal(readPreview(storage,key,11,8).seal,preview.seal);
  assert.equal(readPreview(storage,key,12,8),null);
  assert.equal(readPreview(storage,key,11,7),null);
  assert.equal(readPreview({getItem(){throw Error("blocked");}},key,11,8),null);
  const [k,v]=[...data][0];
  data.set(k,JSON.stringify({...JSON.parse(v),created:0}));
  assert.equal(readPreview(storage,key,11,8),null);
});
test("同一轮不同子步骤、顺序链中不同次序、原因未知都不能混入历史",()=>{
  const other=summary.history[0];
  const web={...summary,round:1,sub_index:1};
  assert.equal(matchFailure(ref,{...web,history:[{...other,round:1,sub_index:2}]}),false);
  assert.equal(matchFailure(ref,{...web,history:[{...other,round:1,sub_index:1}]}),true);
  const api={...summary,kind:"api",action:"sequence",code:"VALUE_MISMATCH",http:200,assertion:1,occurrence:2};
  const prior={...api,run_id:1,result_id:7};
  assert.equal(matchFailure(api,{...api,history:[prior]}),true);
  for (const patch of [{step:1},{occurrence:1},{assertion:2},{http:500}])
    assert.equal(matchFailure(api,{...api,history:[{...prior,...patch}]}),false);
  assert.equal(matchFailure(api,{...api,code:"UNKNOWN",history:[{...prior,code:"UNKNOWN"}]}),false);
});
test("另有编辑时，只有目标仍然匹配且实际回到新草稿才显示带入成功",()=>{
  const saved={...scenario,steps:patchedSteps(scenario,preview),review_status:"draft",current_version:5};
  assert.ok(repairPersisted(saved,preview));
  for(const patch of [{steps:scenario.steps},{review_status:"approved"},{id:6},{project_id:12},{current_version:4}]){
    assert.equal(repairPersisted({...saved,...patch},preview),false);
  }
});
