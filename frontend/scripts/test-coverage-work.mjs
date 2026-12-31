import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

async function code(name, deps={}) {
  const raw=await readFile(new URL("../src/utils/"+name+".ts",import.meta.url),"utf8");
  let {outputText}=ts.transpileModule(raw,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}});
  for(const [k,v] of Object.entries(deps)) outputText=outputText.replace(k,v);
  return "data:text/javascript;base64,"+Buffer.from(outputText).toString("base64");
}
const {readTrail,saveTrail,coverageBack,positionMatches,coverageAction,scopeTarget} =
  await import(await code("coverageWork",{"./designFlow":await code("designFlow")}));
const item={requirement:{id:9,title:"退款",document_id:31,review_status:"approved",project_id:4,stale:false},
  counts:{testpoints:1,cases:1,approved_cases:1,api_cases:1,approved_scenarios:0},coverage_state:"not_executed"};
const state={project:0,owner:4,requirement:9,document:31,module:"售后",keyword:"退款",status:"not_executed",page:2,size:20};
test("覆盖返回仅为本标签页同项目保留筛选和位置，过期、替换项目或恶意链接不能恢复",()=>{
  const store=new Map(), storage={getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v)};
  const ref=saveTrail(storage,state);
  assert.equal(readTrail(storage,ref).page,2);
  assert.equal(coverageBack(storage,{project_id:"4",coverage_ref:ref}).query.project_id,"0");
  assert.equal(coverageBack(storage,{project_id:"5",coverage_ref:ref}),null);
  assert.equal(readTrail(storage,"//remote/"),null);
  const [key,value]=[...store][0];
  for(const patch of [{owner:5,project:4},{created:Date.now()-7300000},{size:500},{requirement:-1},{status:"__proto__"}]){
    store.set(key,JSON.stringify({...JSON.parse(value),...patch}));
    assert.equal(readTrail(storage,ref),null);
  }
  assert.equal(readTrail({getItem(){throw Error("denied");}},ref),null);
});
test("每一条设计动作都有项目、文档和明确的需求，避免误开同名对象",()=>{
  const scope=scopeTarget(item,"point",87);
  assert.equal(scope.path,"/testpoints");
  assert.deepEqual(scope.query,{project_id:"4",design_doc:"31",design_for:"9",requirement_id:"9",testpoint_id:"87",review_status:"all"});
  assert.equal(scopeTarget(item,"requirement",10),null);
  assert.equal(scopeTarget({...item,requirement:{...item.requirement,project_id:null}},"point",87),null);
  assert.equal(scopeTarget(item,"case",7,"api").query.case_type,"api");
});
test("当前有效失败、原失败、设计缺口和证据不足采用不同操作，失效需求优先核对",()=>{
  assert.equal(coverageAction(item),"准备验证");
  assert.equal(coverageAction({...item,coverage_state:"failed"}),"查看失败");
  assert.equal(coverageAction({...item,coverage_state:"needs_review"}),"复核原记录");
  assert.equal(coverageAction({...item,coverage_state:"no_case"}),"补用例");
  assert.equal(coverageAction({...item,coverage_state:"insufficient"}),"核对证据");
  assert.equal(coverageAction({...item,requirement:{...item.requirement,stale:true}}),"核对来源");
});
test("执行结果的项目、执行、用例、结果与位置同时吻合才定位",()=>{
  const data={project_id:4,execution_id:2,result_id:77,case_id:9,position:54};
  assert.ok(positionMatches(data,4,2,77,9));
  for(const bad of [{project_id:3},{execution_id:1},{case_id:11},{result_id:9},{position:-1},{position:"54"}])
    assert.ok(!positionMatches({...data,...bad},4,2,77,9));
});

test("排查历史与修复预览保留同项目来源，拒绝串项目和任意回跳参数", async()=>{
  const qualityNavigation=await code("qualityNavigation",{"./labels":await code("labels")});
  const {reviewOrigin}=await import(await code("reviewOrigin",{
    "./qualityReview":await code("qualityReview",{"./qualityNavigation":qualityNavigation}),
    "./coverageWork":await code("coverageWork",{"./designFlow":await code("designFlow")}),
    "./delivery":await code("delivery"),
  }));
  const data=new Map(), store={getItem:k=>data.get(k),setItem:(k,v)=>data.set(k,v)};
  const coverage_ref=saveTrail(store,state);
  const base={project_id:"4", keyword:"退款关键字",run_id:"12",return_to:"/other",coverage_ref};
  assert.deepEqual(reviewOrigin(base,4,store),{coverage_ref});
  assert.deepEqual(reviewOrigin(base,3,store),{});
  assert.deepEqual(reviewOrigin({...base,project_id:"3"},3,store),{});
  assert.deepEqual(reviewOrigin(base,4,{getItem(){throw Error("blocked");}}),{});
  const quality={quality_from:"1",quality_project:"4",quality_issue:"3",quality_scope:"4",quality_history:"1",quality_target:"4"};
  assert.deepEqual(reviewOrigin({...base,...quality},4,store),quality);
  const delivery="c".repeat(32);
  store.setItem("test-delivery:4",JSON.stringify({scope:{project_id:4},plan_id:delivery,seal:"d".repeat(64),
    members:[{kind:"api",id:7,label:"单据",key:"api:7"}],groups:[],targets:[]}));
  assert.deepEqual(reviewOrigin({...base,delivery},4,store),{delivery});
  assert.deepEqual(reviewOrigin({...base,coverage_ref:null,delivery:"d".repeat(32)},4,store),{});
});

const { qualityTarget, validProjectQuery, coverageOrder, qualityDetailProblem, issueRequirement,
        savedFilters, loadFilters, draftReportId } = await import(await code("qualityFlow"));
test("报告和质量切换只传当前项目，未归属和坏链接不能退成全部",()=>{
  const input={project_id:"4",id:"73",delivery:"x",keyword:"客户姓名",report_id:"23"};
  assert.deepEqual(qualityTarget("/quality","/reports",input),{path:"/quality",query:{project_id:"4",resume:"1"}});
  assert.deepEqual(qualityTarget("/reports","/quality",{project_id:"0"}),{path:"/reports",query:{project_id:"0",resume:"1"}});
  assert.equal(qualityTarget("/reports","/unknown",input),undefined);
  assert.equal(qualityTarget("/executions","/quality",input),undefined);
  assert.equal(qualityTarget("/quality","/reports",{project_id:"-1"}).query.project_id,"-1");
  for (const raw of [null,["4"],["4","5"],""," "," 2","01","+4","2.0","1e5","NaN","-2","-1","9007199254740992"])
    assert.equal(validProjectQuery(raw,false),false,JSON.stringify(raw));
  assert.equal(validProjectQuery("-1",true),true);
  assert.equal(validProjectQuery("0",true),true);
  assert.equal(validProjectQuery("1",false),true);
});
test("列表按失败、待核证、未执行、设计缺口和已通过排列，同状态按优先级和编号",()=>{
  const items=["passed","no_testpoint","failed","needs_review","insufficient","partial","not_executed","failed","failed"]
    .map((coverage_state,i)=>({coverage_state,requirement:{priority:i===7?"P0":"P1",id:i+1}}));
  assert.deepEqual(items.sort(coverageOrder).map(i=>i.requirement.id),[8,9,3,6,4,5,7,2,1]);
});
test("只恢复同项目、时效内的列表，关键词不进入跳转查询",()=>{
  let value;
  const storage={getItem:()=>value,setItem:(_k,v)=>{value=v}};
  const filter={module:"订单",keyword:"测试",status:"partial",page:5,size:50};
  savedFilters(storage,4,filter);
  assert.deepEqual(loadFilters(storage,4),filter);
  assert.equal(loadFilters(storage,5),null);
  const raw=JSON.parse(value);
  for(const patch of [{created:Date.now()-7300000},{size:1000},{page:0},{keyword:false},{status:"typo"}]){
    value=JSON.stringify({...raw,...patch});
    assert.equal(loadFilters(storage,4),null);
  }
  assert.equal(loadFilters({getItem(){throw Error()}},4),null);
});
test("浏览器的每一条返回记录与项目分开，支持未归属，忽略无效标识",()=>{
  const values=new Map();
  const storage={getItem:k=>values.get(k),setItem:(k,v)=>values.set(k,v)};
  const a={module:"退款",keyword:"",status:"all",page:2,size:20};
  const b={...a,keyword:"金额",page:1};
  const first=crypto.randomUUID(), second=crypto.randomUUID();
  savedFilters(storage,1,a,first);
  savedFilters(storage,1,b,second);
  savedFilters(storage,-1,b);
  assert.deepEqual(loadFilters(storage,1,first),a);
  assert.deepEqual(loadFilters(storage,1,second),b);
  assert.deepEqual(loadFilters(storage,1),b);
  assert.deepEqual(loadFilters(storage,-1),b);
  assert.equal(loadFilters(storage,2,first),null);
  assert.equal(loadFilters(storage,1,"unknown"),null);
});
test("问题的需求定位必须有明确项目，编号与来源不能相互矛盾",()=>{
  const issue={object_id:12,object_project_id:2,object_type:"requirement",requirement_id:12};
  assert.deepEqual(issueRequirement(issue,2),{project:2,id:12});
  assert.deepEqual(issueRequirement({...issue,object_type:"test_case",object_id:7},null),{project:2,id:12});
  for (const patch of [{object_project_id:3},{object_project_id:null},{requirement_id:13},{object_id:0},
                         {object_type:"other"},{requirement_id:-1}]) assert.equal(issueRequirement({...issue,...patch},2),null);
  assert.equal(issueRequirement({...issue,object_project_id:undefined},null),null);
});
test("质量报告的对象和问题分别核对，旧报告、截断与零对象关联问题各自保留",()=>{
  const report={id:8,project_id:2,scope:"all",status:"failed",total_count:0,failed_count:0,warning_count:0,passed_count:0,
    sections:{issue_summary:{total:2,error:1,warning:1,info:0,truncated:true}},
    issues:[{level:"error",object_project_id:2}],truncated:true};
  assert.equal(qualityDetailProblem(report),"");
  assert.equal(qualityDetailProblem({...report,sections:{},truncated:null}),"");
  for(const patch of [{status:"passed"},{scope:"bad"},{project_id:-1},{project_id:0},{total_count:10},{id:0},{truncated:false},
      {issues:[{level:"warning",object_project_id:4}]},{issues:[{level:"info"}]},
      {sections:{issue_summary:{...report.sections.issue_summary,total:1}}}])
    assert.ok(qualityDetailProblem({...report,...patch}));
  assert.equal(draftReportId(" #23 " ),23);
  assert.equal(draftReportId(""),undefined);
  for(const value of ["0","0.4","01","-2","1e4","9007199254740992"]) assert.equal(draftReportId(value),null);
});

const {coverageChecklist,qualityChecklist}=await import(await code("reviewChecklist",{
  "./coverageWork":await code("coverageWork",{"./designFlow":await code("designFlow")}),
  "./qualityNavigation":await code("qualityNavigation",{"./labels":await code("labels")}),
  "./datetime":await code("datetime"),
}));
test("覆盖交接跨页，已通过但仍有未审设计的需求单列，不带搜索词和原始执行内容",()=>{
  const rows=Array.from({length:34},(_,i)=>({...item,requirement:{...item.requirement,id:i+1,
    title:"手机号占位\n另起一行"},counts:{...item.counts,unreviewed_cases:i===32?1:0},
    coverage_state:i>=32?"passed":"failed",evidence:{failure_sources:[{kind:"api",run_id:4,result_id:12}],
      issues:["SECRET_RAW_FAILURE"]}}));
  const input={rows,project:4,total:38,time:new Date(2026,11,29,9,10),status:"全部",byModule:true,
    keyword:"SECRET_QUERY",label:row=>row.coverage_state==="failed"?"失败":"检查通过"};
  const draft=coverageChecklist(input,false);
  assert.equal(draft.count,33);
  assert.match(draft.text,/匹配 34 条.*列入 33 条/);
  assert.match(draft.text,/需求 32 · 失败 · 接口执行 4.*结果 12/);
  assert.match(draft.text,/需求 33 .*未审用例 1/);
  assert.doesNotMatch(draft.text,/需求 34 |手机号占位|SECRET/);
  const named=coverageChecklist(input,true);
  assert.match(named.text,/手机号占位 另起一行/);
  assert.doesNotMatch(named.text,/SECRET/);
  assert.equal(coverageChecklist({...input,rows:[rows.at(-1)]},false).count,0);
});
test("质量清单保留原问题号与暂缓、待复查，标记损坏和截断不能伪装成完整结果",()=>{
  const issue={object_id:9,object_type:"requirement",object_title:"业务标题",level:"error",code:"REQ_SOURCE",message:"示例说明\n不在第二行"};
  const report={id:28,project_id:4,scope:"requirement",issues:[issue,issue,issue],truncated:true,
    sections:{issue_summary:{total:1500,truncated:true}}};
  const rows=[{issue,number:3,mark:{state:"checked"}},{issue,number:1,mark:{state:"held",reason:"SECRET_REASON"}}];
  const draft=qualityChecklist({report,rows,filters:["阻断"],broken:false},false);
  assert.equal(draft.count,2);
  assert.match(draft.text,/报告 28/);
  assert.match(draft.text,/1500 条.*保存 3 条.*列入 2 条/);
  assert.match(draft.text,/问题 3 .*待复查/);
  assert.match(draft.text,/问题 1 .*暂缓/);
  assert.doesNotMatch(draft.text,/问题 2 |SECRET|业务标题|示例说明/);
  const named=qualityChecklist({report,rows,filters:[],broken:false},true);
  assert.match(named.text,/业务标题.*示例说明 不在第二行/);
  assert.doesNotMatch(named.text,/SECRET_REASON/);
  assert.match(qualityChecklist({report,rows,filters:[],broken:true},true).text,/标记未核实/);
  assert.match(qualityChecklist({report:{...report,sections:{}},rows,filters:[]},false).text,/完整性未知/);
});
