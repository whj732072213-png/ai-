import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const raw=await readFile(new URL("../src/utils/delivery.ts",import.meta.url),"utf8");
const {outputText}=ts.transpileModule(raw,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}});
const {storeDelivery,readDelivery,deliveryBack,assessmentMatches,reportText,reportHtml,deliveryLink} =
  await import("data:text/javascript;base64,"+Buffer.from(outputText).toString("base64"));
const member={kind:"api",key:"api:1",label:"<script>甲 & 乙</script>",id:1,version:4};
const scope={project_id:21,build:"rc-1",environment:"预发",owner:"小林",pending:[],api:{plan_id:"c".repeat(32)}};
const plan={scope,targets:[],members:[member],groups:[],plan_id:"a".repeat(32),seal:"b".repeat(64),frozen_at:"2026-12-29T12:00:00"};
const row={...member,status:"review",reason:"首败待复核",execution_id:20,result_id:285,first_failure:17,failure_result_id:131};
const fields={observed_build:"rc-1",reviewer:"小张",cleanup_confirmed:true};
const report={...scope,...fields,plan_id:plan.plan_id,frozen_at:plan.frozen_at,api_plan_id:scope.api.plan_id,
  state:"needs_review",verified_at:"2026-12-29T13:00:00",release_authorized:false,targets:[],total:1,
  counts:{passed:0,failed:0,review:1,missing:0},blocks:[],gaps:[],reviews:["首次失败待核对"],
  behaviors:[{label:member.label,status:"review",members:[row]}]};
test("冻结范围与回跳只认同一标签页、项目、清单和合法来源",()=>{
  const data=new Map(),storage={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v)};
  storeDelivery(storage,plan);
  assert.equal(readDelivery(storage,21).plan_id,plan.plan_id);
  const query={delivery:plan.plan_id,project_id:"21"};
  assert.equal(deliveryBack(storage,query).path,"/reports");
  for(const patch of [{delivery:"https://evil"},{delivery:"c".repeat(32)},{project_id:"22"},{project_id:["21"]}]){
    assert.equal(deliveryBack(storage,{...query,...patch}),null);
  }
  const key=[...data.keys()][0];
  for(const patch of [{scope:{...scope,project_id:2}},{members:[]},{members:[member,member]},{seal:"x"}]){
    data.set(key,JSON.stringify({...plan,...patch}));
    assert.equal(readDelivery(storage,21),null);
  }
  assert.equal(readDelivery({getItem(){throw Error("blocked");}},21),null);
});
test("状态、分组、范围和清理信息与本次核对必须一致",()=>{
  assert.equal(assessmentMatches(plan,fields,report),true);
  for (const patch of [{plan_id:"c".repeat(32)},{build:"xx"},{cleanup_confirmed:false},{project_id:2},{release_authorized:true},
    {state:"covered"},{total:2},{counts:{...report.counts,review:0}},{behaviors:[{...report.behaviors[0],status:"passed"}]},
    {behaviors:[{...report.behaviors[0],members:[{...row,id:9}]}]},{behaviors:[{...report.behaviors[0],members:[]}]}]){
    assert.equal(assessmentMatches(plan,fields,{...report,...patch}),false);
  }
});
test("下载与复制仅使用白名单字段，正文转义，保留首败和复测出处",()=>{
  const payload={...report,secret:"NO-SECRET",request_snapshot:{token:"NO-SECRET"}};
  const html=reportHtml(payload);
  assert.ok(html.includes("&lt;script&gt;甲 &amp; 乙&lt;/script&gt;"));
  assert.doesNotMatch(html,/<script|NO-SECRET|https?:|src=|href=/i);
  const text=reportText(payload,true);
  assert.match(text,/首次.*17/);
  assert.match(text,/285/);
  assert.doesNotMatch(text,/NO-SECRET/);
  const completed={...row,status:"passed",label:"已完成"};
  const done={...report,behaviors:[...report.behaviors,{label:"已完成",status:"passed",members:[completed]}]};
  assert.doesNotMatch(reportText(done,true),/已完成/);
  assert.match(reportText(done,false),/已完成/);
});
test("结果链接保留构建范围、具体调用和场景编号，未执行不能伪造链接",()=>{
  assert.deepEqual(deliveryLink(plan,row).query,{project_id:21,delivery:plan.plan_id,id:20,result_id:285,result_case:1});
  assert.equal(deliveryLink(plan,row,true).query.result_id,131);
  assert.equal(deliveryLink(plan,{...member,kind:"web",run_id:3}).query.scenario_id,1);
  assert.equal(deliveryLink(plan,{...member,kind:"pending"}),null);
  assert.equal(deliveryLink(plan,member),null);
});
