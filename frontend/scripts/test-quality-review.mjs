import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

async function transpile(name, overrides={}) {
  const text = await readFile(new URL("../src/utils/" + name + ".ts", import.meta.url), "utf8");
  let {outputText} = ts.transpileModule(text,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}});
  for (const [source, url] of Object.entries(overrides)) outputText = outputText.replace(source,url);
  return "data:text/javascript;base64," + Buffer.from(outputText).toString("base64");
}
const nav = await transpile("qualityNavigation",{"./labels":await transpile("labels")});
const {qualityOrigin, qualityBack, reviewState, reviewRows, reviewKey, readMarks, nextOpen, validateDelta}
  = await import(await transpile("qualityReview",{"./qualityNavigation":nav}));
const issue = {object_id:2, object_project_id:5, object_type:"requirement", message:"待检查", code:"REQ_RULE",level:"warning"};
const report = {id:7, project_id:5, scope:"all", created_at:"2026-12-29", issues:[
  issue,{...issue,level:"error"}, {...issue,level:"info",object_id:5},
  {...issue,level:"error",object_type:"test_point"}
]};
test("按阻断优先处理，重复问题各自留存，跳过已处理与暂缓项",()=>{
  const marks = {2:{state:"held",reason:"等确认"},4:{state:"checked",reason:""}};
  const all = reviewRows(report,reviewState({}),marks);
  assert.deepEqual(all.map(row=>row.number),[2,4,1,3]);
  assert.equal(nextOpen(all,2)?.number,1);
  assert.equal(nextOpen(all,3)?.number,1);
  assert.deepEqual(reviewRows(report,reviewState({stage:"open"}),marks).map(r=>r.number),[1,3]);
  assert.deepEqual(reviewRows(report,reviewState({level:"error",type:"requirement",keyword:"需求编号 2"}),marks).map(r=>r.number),[2]);
  assert.equal(nextOpen(reviewRows(report,reviewState({stage:"held"}),marks),2),undefined);
});
test("未选中问题时从当前页开始，移到末页后循环查漏，当前问题本身不重复",()=>{
  const rows=Array.from({length:45},(_,i)=>({issue,number:i+1}));
  assert.equal(nextOpen(rows,0,20)?.number,21);
  assert.equal(nextOpen(rows,0,40)?.number,41);
  assert.equal(nextOpen(rows,45,40)?.number,1);
  const held=rows.map((r,i)=>i===19?r:{...r,mark:{state:"held",reason:"等确认"}});
  assert.equal(nextOpen(held,0,20)?.number,20);
  assert.equal(nextOpen(held,20,0),undefined);
  assert.equal(nextOpen([],0,20),undefined);
});
test("定位只带必要编号，返回原筛选项目及历史页，拒绝跨范围和非法链接",()=>{
  const query = qualityOrigin(report,0,3,2);
  assert.deepEqual(qualityBack({...query,project_id:"5",url:"//other"}),{
    path:"/quality",query:{project_id:"0",report_id:"7",report_project:"5",finding:"2",history_page:"3"}});
  for(const patch of [{project_id:"2"},{quality_issue:"-1"},{quality_from:"1e2"},{quality_scope:"7"},{quality_from:["7"]}])
    assert.equal(qualityBack({...query,project_id:"5",...patch}),null);
  const global = {...report,project_id:null};
  assert.equal(qualityBack({...qualityOrigin(global,0,1,1),project_id:"5"}).query.report_project,"0");
});
test("位置与备注按报告创建时间隔离，缓存损坏或空原因不得伪装为已处理",()=>{
  assert.notEqual(reviewKey(report),reviewKey({...report,created_at:"2026-12-30"}));
  assert.notEqual(reviewKey(report),reviewKey({...report,project_id:9}));
  const state = reviewState({page:-1,size:55,keyword:1,stage:"__proto__",level:"warn",type:"member"});
  assert.deepEqual(state,{page:1,size:20,keyword:"",stage:"",level:"",type:"",focus:0});
  for (const invalid of [{5:{state:"checked",reason:""}},{1:{state:"held",reason:" "}}, {1:{state:"done"}}])
    assert.throws(()=>readMarks(JSON.stringify(invalid),4));
  assert.deepEqual(readMarks(null,4),{});
});
test("复查明细逐一对应新旧报告，不得在新报告内多次计算同一条",()=>{
  const old = {...report,id:3};
  const delta={source_id:3,before_complete:true,after_complete:true,items:[1,2,3,4].map(i=>({state:"persistent",before:i,after:i,reason:""}))};
  assert.ok(validateDelta(report, old,delta));
  assert.ok(!validateDelta(report,{...old,scope:"test_case"},delta));
  assert.ok(!validateDelta(report,{...old,project_id:null},delta));
  assert.ok(!validateDelta(report,old,{...delta,items:delta.items.slice(0,3)}));
  assert.ok(!validateDelta(report,old,{...delta,items:[...delta.items,delta.items[0]]}));
  assert.ok(!validateDelta(report,old,{...delta,items:[...delta.items.slice(0,3),{...delta.items[3],state:"gone"}]}));
});
