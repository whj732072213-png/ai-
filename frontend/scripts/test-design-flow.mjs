import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";
import { effectScope, nextTick, ref } from "vue";

async function loadUtility(name, folder="utils") {
  const source=await readFile(new URL("../src/"+folder+"/"+name+".ts",import.meta.url),"utf8");
  const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
  return import("data:text/javascript;base64,"+Buffer.from(js.replace('from "vue"', 'from "' + import.meta.resolve("vue") + '"')).toString("base64"));
}
const { designPath, inDesignScope, invalidDesignQuery, reviewQueue, scopedIds, afterDecision, reviewFirst, pendingSourcePath, readReviewPage } =
  await loadUtility("designFlow");

test("工作台仅在各来源完整且无资产和活动时展示首次起草，来源异常和已有记录保留全貌",async()=>{
  const {canStartReview}=await loadUtility("dashboardStart");
  const empty={assets:{projects:{active:2},documents:{total:0},requirements:{total:0},testpoints:{total:0},testcases:{total:0}},
    projects:[{id:1,e2e_runs:0,executions:0},{id:2,e2e_runs:0,executions:0}],
    e2e:{pending_review:0,scenarios_active:0,suites:0,environments:0,unassigned_runs:0},
    clarifications:{pending:0,general_open:0},executions:{run_level:{runs:0},excluded_no_started_at:0},errors:[]};
  assert.equal(canStartReview(empty),true);
  for (const part of ["assets","projects","e2e","clarifications","executions","errors"]) {
    assert.equal(canStartReview({...empty,[part]:null}),false,part);
  }
  for (const key of ["documents","requirements","testpoints","testcases"]) {
    assert.equal(canStartReview({...empty,assets:{...empty.assets,[key]:{total:1}}}),false,key);
  }
  for (const key in empty.e2e) assert.equal(canStartReview({...empty,e2e:{...empty.e2e,[key]:1}}),false,key);
  assert.equal(canStartReview({...empty,projects:[]}),false);
  assert.equal(canStartReview({...empty,projects:[{...empty.projects[0],executions:1}]}),false);
  assert.equal(canStartReview({...empty,clarifications:{pending:0,general_open:1}}),false);
  assert.equal(canStartReview({...empty,errors:[{source:"executions"}]}),false);
  assert.equal(canStartReview({...empty,executions:{run_level:{runs:1},excluded_no_started_at:0}}),false);
  assert.equal(canStartReview({...empty,executions:{run_level:{runs:0},excluded_no_started_at:1}}),false);
});

test("only fold duplicate selectors for a clear PRD scope with no extra status or load failure",async()=>{
  const { canFoldDesignScope }=await loadUtility("designFlow");
  const doc={project:3,document:9};
  assert.equal(canFoldDesignScope(doc,"",""),true);
  assert.equal(canFoldDesignScope({...doc,requirements:[14],points:[1,2],caseType:"functional"},"",""),true);
  for (const changes of [
    {project:0}, {project:-1}, {project:null}, {document:null}, {document:undefined}, {apiDocument:4},
    {requirements:[12,14]}, {caseType:"api"}, {caseType:""},
  ]) assert.equal(canFoldDesignScope({...doc,...changes},"",""),false);
  for (const status of ["needs_review","approved","unreviewed","rejected","draft"]) {
    assert.equal(canFoldDesignScope(doc,status,""),false);
  }
  assert.equal(canFoldDesignScope(doc,"","保存后重新读取失败"),false);
});

test("following a link in the same list fills a missing requirement title without replacing the first page",async()=>{
  const { useDesignRequirements } = await loadUtility("useDesignRequirements","composables");
  const scope=effectScope(), project=ref(null), document=ref(81), invalid=ref(false), ids=ref([505]);
  const row=id=>({id,project_id:8,document_id:81,title:"换货 "+id});
  const calls=[];
  let release;
  const read=async params=>{
    calls.push(params);
    if(params.ids==="2") return new Promise(resolve=>{release=resolve});
    if(params.ids==="3") throw new Error("offline");
    if(params.ids) return {items:[row(1),row(99),{...row(4),project_id:7},{...row(5),document_id:1}]};
    return {items:[row(505)]};
  };
  const { options:names }=scope.run(()=>useDesignRequirements(project,document,invalid,()=>ids.value,read));
  const done=async()=>{await nextTick();await new Promise(resolve=>setImmediate(resolve));};
  await done();
  assert.equal(calls.length,0);
  project.value=8;
  await done();
  assert.deepEqual(names.value.map(r=>r.id),[505]);
  ids.value=[505,1,4,5];
  await done();
  assert.deepEqual(calls.map(q=>q.ids),[undefined,"1,4,5"]);
  assert.deepEqual(names.value.map(r=>r.id),[505,1]);
  ids.value=[2]; await done();
  ids.value=[3]; await done();
  release({items:[row(2)]}); await done();
  assert.deepEqual(names.value.map(r=>r.id),[505]);
  assert.deepEqual(ids.value,[3]);
  invalid.value=true; await done();
  assert.deepEqual(names.value,[]);
  assert.ok(calls.every(q=>q.project_id===8 && q.document_id===81));
  invalid.value=false;project.value=0;ids.value=[1];await done();
  assert.deepEqual(names.value.map(r=>r.id),[1]);
  assert.equal(calls.length,5);
  assert.equal(calls.at(-1).project_id,undefined);
  assert.equal(calls.at(-1).ids,"1");
  scope.stop();
});

test("the Excel preview distinguishes one point, 200 IDs and checked cases without changing the payload", async()=>{
  const { exportRanges }=await loadUtility("caseExport");
  const ids=Array.from({length:200},(_,i)=>500+i);
  const scope=Object.freeze({requirement_document_id:4,requirement_id:19,test_point_ids:Object.freeze(ids),case_ids:[8,7]});
  const rows=exportRanges(scope,"换货");
  assert.deepEqual(rows.map(r=>r.label),["需求文档","来源需求","测试点","勾选用例"]);
  assert.equal(rows[1].value,"19 · 换货");
  assert.equal(rows[2].ids.length,200);
  assert.equal(rows[2].ids[0],500);
  assert.equal(rows[2].ids[199],699);
  assert.equal(rows[3].value,"8、7");
  assert.deepEqual(scope.case_ids,[8,7]);
  assert.deepEqual(exportRanges({}),[]);
  assert.deepEqual(exportRanges({api_document_id:5,test_point_id:9}),[
    {label:"接口文档",value:"5"},{label:"测试点",value:"9"},
  ]);
});

test("case header only promotes a current review question, never arbitrary test data",async()=>{
  const { pendingCaseQuestion } = await loadUtility("reviewQuestions");
  const question="同房仍有人时，按人数、床位还是整间房释放？";
  const item={case_type:"functional",status:"needs_review",reasoning_type:"unknown",
    quality_issues:["用例存在待确认内容，需人工复核",question],test_data:{待确认:question}};
  assert.equal(pendingCaseQuestion(item),question);
  const submitted={...item,review_question:"确认退款依据。",test_data:{}};
  assert.equal(pendingCaseQuestion(submitted),submitted.review_question);
  for (const changes of [
    {case_type:"api"}, {status:"approved"}, {status:"rejected"}, {stale:true}, {status:"draft"},
  ]) {
    assert.equal(pendingCaseQuestion({...item,...changes}),"");
    assert.equal(pendingCaseQuestion({...submitted,...changes}),"");
  }
  for (const changes of [
    {test_data:{}}, {test_data:{待确认:["其他"]}}, {quality_issues:[]},
    {reasoning_type:"explicit"}, {test_data:{待确认:"其他问题？"}},
  ]) assert.equal(pendingCaseQuestion({...item,...changes}),"");
  assert.equal(pendingCaseQuestion(null),"");
});

test("sheet answers are separate from open tasks, historical sheets and analysis notes",async()=>{
  const { reviewQuestions } = await loadUtility("reviewQuestions");
  const task={id:1,question:"正式问题",status:"open",preparation_answer:"仅供核对"};
  const done={id:2,question:"旧问题",status:"resolved"};
  const prep={state:"current",items:[{question:"已填",answer:"待确认"},{question:"跨日？",answer:" "}]};
  const req={preparation_questions:prep,analysis_notes:["分析附注"]};
  const view=reviewQuestions(req,[done,task]);
  assert.deepEqual(view.tasks,[task,done]);
  assert.equal(view.preview,"正式问题");
  assert.match(view.notice,/1 条正式澄清/);
  assert.match(view.notice,/1 条未填答复/);
  assert.equal(reviewQuestions(req,[done]).preview,"跨日？");
  assert.equal(reviewQuestions({},[done]).notice,"");
  assert.equal(reviewQuestions({},[]).summary,"");
  assert.equal(reviewQuestions({analysis_notes:["分析附注"]},[]).notice,"");
  for (const state of ["historical","unavailable"]) {
    const history=reviewQuestions({preparation_questions:{...prep,state}},[]);
    assert.equal(history.items.length,0);
    assert.ok(history.summary && !history.summary.includes("未填"));
  }
});

test("an outdated decision reloads the same record, names changes and never resubmits or overwrites edits",async()=>{
  const { useReviewRecovery }=await loadUtility("useReviewRecovery","composables");
  const scope=effectScope(), detail=ref({id:7,version:1,steps:["原步骤"],review_revision:"old"});
  let dirty=false;
  const reads=[], list=ref([]), selected=ref([detail.value]);
  const state=scope.run(()=>useReviewRecovery({
    current:()=>detail.value, editing:()=>dirty, rows:()=>list.value, selection:selected,
    reload:async id=>{ reads.push(id); detail.value={id,version:2,steps:["改后内容不得写入提醒"],review_revision:"new"}; },
    refresh:async()=>{ reads.push("list"); list.value=[]; },
  }));
  const before=detail.value, error={response:{status:409}};
  for (const reason of ["cancel",{response:{status:503}}]) await state.recoverReview(reason,before);
  assert.deepEqual(reads,[]);
  dirty=true;
  await state.recoverReview(error,before);
  assert.equal(detail.value,before);assert.ok(!reads.includes(7));
  assert.match(state.reviewNotice.value,/保留/);
  dirty=false;reads.length=0;
  await state.recoverReview(error,before);
  assert.equal(detail.value.version,2);
  assert.deepEqual(reads.sort(),[7,"list"]);
  assert.match(state.reviewNotice.value,/步骤/);
  assert.match(state.reviewNotice.value,/v2/);
  assert.doesNotMatch(state.reviewNotice.value,/改后内容/);
  detail.value={id:8,review_revision:"different"};
  assert.equal(state.reviewNotice.value,"");
  reads.length=0;
  await state.recoverReview(error,before);
  assert.ok(!reads.includes(7) && !reads.includes(8));
  assert.equal(detail.value.id,8);
  assert.equal(state.reviewNotice.value,"");
  scope.stop();
});

test("a stale batch clears only its own selection and requires a new preview",async()=>{
  const { useReviewRecovery }=await loadUtility("useReviewRecovery","composables");
  const scope=effectScope(), selection=ref([{id:2},{id:1}]), rows=ref([]);
  let refreshed=0;
  const state=scope.run(()=>useReviewRecovery({
    current:()=>null, editing:()=>false, rows:()=>rows.value, selection,
    reload:async()=>assert.fail("not a detail"),refresh:async()=>{refreshed++;rows.value=[{id:2}]},
  }));
  const error={response:{status:409}};
  const old=selection.value;
  await state.recoverBatch("cancel",old);assert.equal(selection.value.length,2);
  selection.value=[{id:3}];
  await state.recoverBatch(error,old);assert.equal(selection.value[0].id,3);
  assert.equal(refreshed,0);
  await state.recoverBatch(error,selection.value);
  assert.equal(refreshed,1);assert.deepEqual(selection.value,[]);
  assert.match(state.batchNotice.value,/重新勾选/);
  selection.value=[{id:2}];assert.equal(state.batchNotice.value,"");
  scope.stop();
});

test("recover the last non-empty review page without clearing filters or refetching a valid page", async () => {
  for (const [start, remaining, expected] of [
    [1, 0, [1]], [1, 19, [1]], [2, 21, [2]], [2, 20, [2, 1]],
    [2, 0, [2]], [3, 40, [3, 2]], [3, 1, [3, 1]], [7, 41, [7, 3]],
  ]) {
    const requests = [];
    const result = await readReviewPage(start, 20, async page => {
      requests.push(page);
      return {total:remaining, items:remaining > (page-1)*20 ? [page] : []};
    }, () => true);
    assert.deepEqual(requests, expected);
    assert.equal(result.page, remaining ? expected.at(-1) : 1);
    assert.deepEqual(result.items, remaining ? [result.page] : []);
  }
});

test("the next action skips reviewed pages only when status order guarantees the remaining rows are terminal",async()=>{
  const {hasLaterReviews}=await loadUtility("designFlow");
  assert.equal(hasLaterReviews([{status:"approved"}],1,20,200),false);
  assert.equal(hasLaterReviews([{review_status:"rejected"}],1,20,200),false);
  assert.equal(hasLaterReviews([{review_status:"draft",stale:true},{review_status:"approved"}],1,20,21),false);
  assert.equal(hasLaterReviews([{review_status:"approved"}],1,20,200,false),true);
  assert.equal(hasLaterReviews([{status:"needs_review",approval_blocker:"需查来源"}],1,20,21),true);
  assert.equal(hasLaterReviews([{status:"draft"}],2,20,40),false);
  assert.equal(hasLaterReviews([{status:"other"}],2,20,41),true);
});

test("a reviewed requirement which just moved to another page keeps its document, title and next action",async()=>{
  const {offPageRequirement}=await loadUtility("designFlow");
  const scope={project:12,document:23,requirements:[31]};
  const target={id:31,project_id:12,document_id:23,review_status:"approved",testpoint_count:2};
  const page={items:[{...target,id:30}],total:2};
  const read=async id=>{assert.equal(id,31);return {items:[target]}};
  const never=async()=>assert.fail("unexpected second read");
  assert.equal(await offPageRequirement(scope,page,read),target);
  assert.equal(page.items.length,1);
  for (const changed of [{id:32},{project_id:2},{document_id:25}])
    assert.equal(await offPageRequirement(scope,page,async()=>({items:[{...target,...changed}]})),undefined);
  for(const s of [{requirements:[]},{requirements:[31,30]},{project:0},{document:null},{apiDocument:7}])
    assert.equal(await offPageRequirement({...scope,...s},page,never),undefined);
  assert.equal(await offPageRequirement(scope,{...page,total:1},never),undefined);
  assert.equal(await offPageRequirement(scope,{...page,items:[target]},never),undefined);
  await assert.rejects(offPageRequirement(scope,page,async()=>{throw new Error("offline")}),/offline/);
});

test("a changing queue can shrink twice and a late result never starts another request", async () => {
  const pages = [];
  const result = await readReviewPage(3, 50, async page => {
    pages.push(page);
    return {total:page===3 ? 100 : 50,items:page===1 ? ["last"] : []};
  }, () => true);
  assert.deepEqual(pages,[3,2,1]);
  assert.deepEqual(result.items, ["last"]);
  const stale = await readReviewPage(2, 20, async page => {
    assert.equal(page,2);
    return {total:20,items:[]};
  }, () => false);
  assert.equal(stale, undefined);
  await assert.rejects(readReviewPage(2,20,async page => {
    if(page===1) throw new Error("read failed");
    return {total:20,items:[]};
  }, () => true), /read failed/);
});

test("continuing in the same document drops previous point filters only on an explicit new branch",async()=>{
  const { documentWork } = await loadUtility("designFlow");
  const scope = {project:7,document:22,requirements:[100],points:[24,25]};
  const next = {id:99,title:"退货申请",step:"review_case",count:2};
  const data = {project_id:7,document_id:22,requirements:0,points:0,cases:2,next};
  const result = documentWork(scope,data);
  assert.match(result.label,/退货申请/);
  assert.match(result.label,/用例 2/);
  assert.deepEqual(result.to,{path:"/testcases",query:{
    project_id:"7",design_doc:"22",requirement_id:"99",case_type:"functional",status:"all",
  }});
  for(const [step,path] of [["make_cases","testpoints"],["review_point","testpoints"],
    ["make_points","requirements"],["review_requirement","requirements"]]){
    const {to}=documentWork(scope,{...data,next:{...next,step}});
    assert.equal(to.path,"/"+path);
    assert.equal(to.query.requirement_id,"99");
    assert.equal(to.query.design_points,undefined);
  }
  for(const invalid of [{project:2},{document:4},{apiDocument:2},{requirements:[99]}])
    assert.equal(documentWork({...scope,...invalid},data),undefined);
  for(const invalid of [null,{...next,id:-1},{...next,step:"approve"},{...next,count:0},{...next,count:2.5},
    {...next,title:"   "},{...next,count:undefined}])
    assert.equal(documentWork(scope,{...data,next:invalid}),undefined);
});

test("case delivery distinguishes the whole source from the selected point subset",async()=>{
  const { sourceAttention } = await loadUtility("designFlow");
  const scope = { project:7, document:22, requirements:[100], points:[24] };
  const focus = {requirement_id:100,unreviewed_points:4,open_questions:1};
  const data = {project_id:7,document_id:22,focus};
  const result = sourceAttention(scope,data);
  assert.match(result.label,/4 个未审测试点.*1 条待澄清/);
  assert.equal(result.points.query.review_status,"unreviewed");
  assert.equal(result.points.query.requirement_id,"100");
  assert.equal(result.points.query.stale,"0");
  assert.equal(result.points.query.design_points,undefined);
  assert.equal(result.questions.query.requirement_id,"100");
  assert.equal(result.questions.query.document_id,"22");
  assert.equal(result.questions.query.clarification_status,"open");
  assert.deepEqual(scope.points,[24]);
  for(const patch of [{requirements:[]},{requirements:[100,101]},{requirements:[102]},{project:4},{document:11},{apiDocument:9}])
    assert.equal(sourceAttention({...scope,...patch},data),undefined);
  for(const patch of [{unreviewed_points:-1},{open_questions:1.2},{unreviewed_points:0,open_questions:0}])
    assert.equal(sourceAttention(scope,{...data,focus:{...focus,...patch}}),undefined);
});

test("offer other points only in the same requirement and label the wider scope explicitly",async()=>{
  const { otherPointWork } = await loadUtility("designFlow");
  const scope = {project:7,document:22,requirements:[100],points:[24]};
  const data = {project_id:7,document_id:22,outside_points:{requirement_id:100,cases:2}};
  const result = otherPointWork(scope,data);
  assert.equal(result.count,2);
  assert.deepEqual(result.to,{path:"/testcases",query:{
    project_id:"7",design_doc:"22",requirement_id:"100",case_type:"functional",status:"all",
  }});
  for(const patch of [{requirements:[400]},{document:9},{project:8},{apiDocument:1},{points:[]}])
    assert.equal(otherPointWork({...scope,...patch},data),undefined);
});

test("after the last pending record, stay on the closest available page",async()=>{
  for (const size of [20,50,100,200]) {
    for(const [page,total,expected] of [[2,size,1],[2,size+1,2],[3,2*size,2],[1,2*size,1],[3,0,1]]) {
      const calls=[];
      const found = await readReviewPage(page,size,async n=>{calls.push(n);return {total}},()=>true);
      assert.equal(found.page,expected);
      assert.deepEqual(calls,page===expected || !total?[page]:[page,expected]);
    }
  }
  let current=true;
  assert.equal(await readReviewPage(2,20,async()=>{current=false;return {total:20}},()=>current),undefined);
});

test("return to the same source without opening or writing a record",()=>{
  const scope={project:9,document:15,requirements:[21]};
  assert.deepEqual(designPath("documents",scope),{path:"/documents",query:{project_id:"9",design_doc:"15",design_req:"21"}});
  assert.deepEqual(designPath("requirements",scope).query,{project_id:"9",document_id:"15",design_req:"21",review_status:"all"});
  assert.deepEqual(designPath("testpoints",scope).query,{project_id:"9",design_doc:"15",requirement_id:"21",review_status:"all"});
  assert.deepEqual(designPath("testcases",scope).query,{project_id:"9",design_doc:"15",requirement_id:"21",case_type:"functional",status:"all"});
  assert.equal(designPath("testcases",{...scope,requirements:[]}).query.design_doc,"15");
  assert.deepEqual(designPath("testpoints",{project:0}).query,{project_id:"0"});
});

test("multiple requirements and API documents never turn into a project shortcut",()=>{
  const multi={project:13,requirements:[11,12]};
  for (const area of ["testpoints","testcases"]) {
    assert.equal(designPath(area,multi).query.requirement_ids,"11,12");
    assert.equal(designPath(area,{project:13,apiDocument:7}).query.api_document_id,"7");
  }
  assert.equal(designPath("testcases",{project:13,apiDocument:7}).query.case_type,"api");
  assert.equal(designPath("requirements",{project:13,apiDocument:7}),null);
});

test("reject partial, ambiguous or excessive ranges instead of widening them",()=>{
  assert.deepEqual(scopedIds(undefined),[]);
  assert.deepEqual(scopedIds("5,5,4"),[5,4]);
  for(const raw of [null,"","1,","1, 2","-2","0",["1","2"],"9007199254740992",Array(201).fill(5).join(",")])
    assert.equal(scopedIds(raw),null);
});

test("a blocked chain returns to exactly its pending source even when cases already exist",()=>{
  const scope={project:7,requirements:[19]};
  const source={id:19,project_id:7,document_id:31,review_status:"needs_review"};
  const point={id:20,project_id:7,requirement_id:19,approval_blocker:"...",case_count:3};
  const queue=reviewQueue([point]);
  assert.deepEqual(pendingSourcePath(scope,queue,[source]),{path:"/requirements",query:{
    project_id:"7",document_id:"31",requirement_id:"19",design_req:"19",review_status:"all"
  }});
  for(const change of [{document:12},{project:3},{requirements:[19,20]},{apiDocument:3}])
    assert.equal(pendingSourcePath({...scope,...change},queue,[source]),undefined);
  for(const change of [{stale:true},{review_status:"approved"},{project_id:9},{document_id:0}])
    assert.equal(pendingSourcePath(scope,queue,[{...source,...change}]),undefined);
  for(const change of [{project_id:9},{requirement_id:9},{stale:true}])
    assert.equal(pendingSourcePath(scope,reviewQueue([{...point,...change}]),[source]),undefined);
  for(const status of ["approved","draft"])
    assert.equal(pendingSourcePath(scope,reviewQueue([point,{id:21,status}]),[source]),undefined);
});

test("an entirely blocked page can open its first verified requirement without scanning later pages",async()=>{
  const { pageReviewSource }=await loadUtility("designFlow");
  const scope={project:9,caseType:"functional"};
  const req=id=>({id,project_id:9,document_id:id+100,review_status:"needs_review"});
  const row=(id,rid)=>({id,project_id:9,requirement_id:rid,status:"needs_review",case_type:"functional",approval_blocker:"阻断原因可变"});
  const rows=[row(31,12),row(30,14)], sources=[req(14),req(12)];
  const hint=pageReviewSource(scope,rows,sources);
  assert.equal(hint.label,"核对需求 12");
  const titled=pageReviewSource(scope,rows,[{...req(14),title:"错误的第二条"},{...req(12),title:"换房后\n部分退票"}]);
  assert.equal(titled.advice,"本页的来源需求都待复核，从「换房后 部分退票」开始");
  const long=pageReviewSource(scope,rows,[req(14),{...req(12),title:"库存".repeat(80)}]);
  assert.ok(long.advice.includes("…」") && long.advice.length<48);
  assert.equal(hint.to.path,"/requirements");
  assert.deepEqual(hint.to.query,{project_id:"9",document_id:"112",design_req:"12",requirement_id:"12",review_status:"all",design_type:"functional"});
  const point={...row(29,14),case_type:undefined,status:undefined,review_status:"needs_review",source:"requirement"};
  assert.equal(pageReviewSource({project:9},[point],sources).to.query.requirement_id,"14");
  assert.equal(pageReviewSource({...scope,requirements:[12]},[rows[0]],sources).label,"核对来源需求");
  for (const change of [{project:0},{project:1},{apiDocument:6},{requirements:[12,14]},{points:[23]},{document:112},{caseType:"api"}])
    assert.equal(pageReviewSource({...scope,...change},rows,sources),undefined);
  for (const change of [{status:"approved"},{status:"rejected"},{stale:true},{project_id:8},{has_unresolved_conflict:true},
    {case_type:"api"},{api_spec_id:3},{requirement_id:null},{approval_blocker:""}])
    assert.equal(pageReviewSource(scope,[rows[0],{...rows[1],...change}],sources),undefined);
  for (const change of [{review_status:"approved"},{stale:true},{project_id:8},{has_unresolved_conflict:true},{document_id:0}])
    assert.equal(pageReviewSource(scope,rows,[req(12),{...req(14),...change}]),undefined);
  assert.equal(pageReviewSource(scope,rows,[req(12)]),undefined);
  assert.equal(pageReviewSource(scope,[],sources),undefined);
});

test("one requirement filter cannot bypass a mismatched row, document, blocker or conflict",async()=>{
  const { pageReviewSource }=await loadUtility("designFlow");
  const source={project_id:9,id:501,review_status:"needs_review",document_id:22};
  const data={id:50,project_id:9,requirement_id:501,approval_blocker:"不依赖文案",approval_requirement_document_id:22};
  const point={...data,source:"llm",review_status:"needs_review"};
  const item={...data,case_type:"functional",status:"needs_review",test_point_id:50};
  for(const row of [point,item]) for(const requirements of [[],[501]]) {
    const scope={project:9,requirements};
    const check=(change,extra={},sources=[source])=>pageReviewSource({...scope,...extra},[row,{...row,id:51,...change}],sources);
    assert.equal(check({}).to.query.requirement_id,"501");
    for(const change of [{requirement_document_id:35},{approval_requirement_document_id:null},
        {approval_requirement_document_id:35},{requirement_id:null},{requirement_id:502},{project_id:7},
        {has_unresolved_conflict:true},{stale:true},{approval_blocker:"  "},{approval_blocker:undefined},
        {api_document_id:33},{api_spec_id:12},{case_type:"api"},{source:"schemathesis"},{source:"rule"},
        {"status":"approved"},{"review_status":"rejected"}]) {
      assert.equal(check(change),undefined,JSON.stringify({requirements,change}));
    }
    for(const extra of [{project:0},{project:-1},{document:35},{caseType:"api"},{apiDocument:9},{points:[33]}])
      assert.equal(check({},extra),undefined);
    for(const change of [{document_id:35},{has_unresolved_conflict:true},{review_status:"approved"},{stale:true},{project_id:10}])
      assert.equal(check({},{},[{...source,...change}]),undefined);
    assert.equal(check({},{},[source,{...source,document_id:35}]),undefined);
  }
  const focus={project:9,document:22,requirements:[501],points:[50],caseType:"functional"};
  for(const row of [{...point,review_status:"draft"},{...item,status:"generated"}]) {
    const to=pageReviewSource(focus,[row],[source]).to;
    assert.deepEqual(to.query,{project_id:"9",document_id:"22",design_req:"501",requirement_id:"501",
      design_points:"50",design_type:"functional",review_status:"all"});
  }
});

test("blocked page fills only missing sources beyond 500 and drops stale, failed or foreign reads",async()=>{
  const { useDesignRequirements } = await loadUtility("useDesignRequirements","composables");
  const { pageReviewSource, reviewSourceIds }=await loadUtility("designFlow");
  const scope=effectScope(), project=ref(9), doc=ref(22), selected=ref([]), invalid=ref(false);
  const page=ref([500]), calls=[], late=[];
  const source=(id,p=9,d=22)=>({id,project_id:p,document_id:d,review_status:"needs_review"});
  const read=async (params,options)=>{
    calls.push(params);
    if(!params.ids) return {items:Array.from({length:500},(_,i)=>source(i+1,params.project_id,params.document_id)),total:601};
    if(params.ids==="502") return new Promise(resolve=>late.push(resolve));
    if(params.ids==="503") throw new Error("offline");
    if(params.ids==="504,505") return {items:[source(504,8),source(505,9,23),source(506)]};
    return {items:params.ids.split(",").map(id=>source(+id,params.project_id,params.document_id))};
  };
  const context=()=>({project:project.value,document:doc.value,requirements:selected.value});
  const rows=()=>page.value.map((n,i)=>({id:i+1,project_id:project.value,requirement_id:Math.abs(n),
    approval_blocker:n>0?"原文":"",review_status:"needs_review",source:"requirement"}));
  const {options,sources,checking}=scope.run(()=>useDesignRequirements(project,doc,invalid,
    ()=>selected.value,read,()=>invalid.value?[]:reviewSourceIds(context(),rows())));
  const settle=async()=>{await nextTick();await new Promise(resolve=>setImmediate(resolve));};
  const target=()=>pageReviewSource(context(),rows(),sources.value)?.to.query;
  await settle();
  assert.equal(target().requirement_id,"500");
  page.value=[501,500,501,507]; await settle();
  assert.equal(target().requirement_id,"501");
  assert.deepEqual(calls.map(q=>q.ids),[undefined,"501,507"]);
  assert.equal(calls.at(-1).size,2);
  assert.deepEqual(selected.value,[]);
  assert.equal(options.value.length,500);
  page.value=[502];await settle();
  assert.equal(target(),undefined);
  assert.equal(checking.value,true);
  page.value=[503];await settle();
  assert.equal(checking.value,false);
  late.shift()({items:[source(502)]});await settle();
  assert.equal(sources.value.length,500);
  assert.equal(target(),undefined);
  page.value=[504,505];await settle();
  assert.equal(sources.value.length,500);
  const count=calls.length;
  for(const ids of [[],[501,-509],Array.from({length:101},(_,i)=>501+i)]) {
    page.value=ids; await settle();
    assert.equal(target(),undefined);
  }
  assert.equal(calls.length,count);
  page.value=[502];await settle();
  project.value=8;doc.value=19;page.value=[508];await settle();
  late.shift()({items:[source(502)]});await settle();
  assert.equal(target().project_id,"8");
  assert.equal(target().document_id,"19");
  assert.equal(target().requirement_id,"508");
  assert.equal(sources.value.some(s=>s.project_id===9),false);
  selected.value=[509];page.value=[509];await settle();
  assert.equal(target().requirement_id,"509");
  assert.equal(calls.filter(q=>q.ids==="509").length,1);
  assert.equal(checking.value,false);
  invalid.value=true;await settle();
  assert.deepEqual(sources.value,[]);
  scope.stop();
});

test("wait only for a verified blocked page, keep its controls stable through a delayed initial lookup",async()=>{
  const { useDesignRequirements }=await loadUtility("useDesignRequirements","composables");
  const scope=effectScope(), blocked=ref([]), project=ref(9);
  let release;
  const read=()=>new Promise(resolve=>{release=resolve});
  const {checking,sources}=scope.run(()=>useDesignRequirements(project,ref(undefined),ref(false),()=>[],read,()=>blocked.value));
  assert.equal(checking.value,false);
  blocked.value=[10];await nextTick();
  assert.equal(checking.value,true);
  blocked.value=[];await nextTick();
  assert.equal(checking.value,false);
  blocked.value=[10];await nextTick();
  release({items:[{id:10,project_id:9,document_id:12,review_status:"needs_review"}]});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(checking.value,false);
  assert.equal(sources.value[0].id,10);
  scope.stop();
});

test("the active review queue separates stale and blocked items from actual decisions",()=>{
  const queue=reviewQueue([
    {id:1,status:"needs_review",stale:true},{id:2,status:"needs_review",approval_blocker:"依据不足"},
    {id:3,status:"draft",requirement_id:7},{id:4,status:"generated",requirement_id:8},
    {id:5,status:"needs_review",requirement_id:7},{id:6,status:"approved"},{id:7,status:"rejected"},
    {id:8,status:"approved",stale:true},{id:9,review_status:"needs_review",has_unresolved_conflict:true},
    {id:10,review_status:"draft"},{id:11,status:"other"}
  ]);
  const ids=items=>items.map(row=>row.id);
  assert.deepEqual(ids(queue.ready),[3,4,5,10]);
  assert.deepEqual(ids(queue.paused),[1,2,8,9]);
  assert.deepEqual(ids(queue.approved),[6]);
  assert.equal(afterDecision(queue.ready,{id:3,requirement_id:7}).id,5);
  assert.equal(afterDecision(queue.ready,{id:4,requirement_id:8}).id,3);
  assert.equal(afterDecision([{id:12}],{id:12}),undefined);
  const original=[{id:1,status:"needs_review",approval_blocker:"核对"},{id:3,status:"draft"},{id:4,status:"approved"}];
  assert.deepEqual(ids(reviewFirst(original)),[3,1,4]);
  assert.deepEqual(ids(original),[1,3,4]);
});

test("round trip keeps point filters without turning them into drawer actions",()=>{
  const scope={project:9,document:15,requirements:[21],points:[41]};
  for(const stage of ["documents","requirements","testpoints"]) {
    const q=designPath(stage,scope).query;
    assert.equal(q.design_points,"41");
    assert.equal(q.testpoint_id,undefined);
    assert.equal(q.design_point,undefined);
    assert.equal(q.design_case,undefined);
  }
  const one=designPath("testcases",scope).query;
  assert.equal(one.test_point_id,"41");
  assert.equal(one.test_point_ids,undefined);
  const many=designPath("testcases",{...scope,points:[41,44]}).query;
  assert.equal(many.test_point_ids,"41,44");
  assert.equal(many.test_point_id,undefined);
  const all = {...scope, caseType:""};
  assert.equal(designPath("testpoints",all).query.design_type,"all");
  assert.equal(designPath("testcases",{...scope,caseType:"all"}).query.case_type,"all");
  assert.ok(!invalidDesignQuery({design_type:"all"}));
  assert.ok(inDesignScope({id:4,test_point_id:41,case_type:"api"}, {project:0,points:[41],caseType:"all"}));
  const api={project:-1,points:[79],caseType:"api"};
  assert.equal(designPath("testpoints",api).query.design_type,"api");
  assert.deepEqual(designPath("testcases",api).query,
    {project_id:"-1",test_point_id:"79",case_type:"api",status:"all"});
});

test("show a single approved record as the next step only if it is the whole project list in view",async()=>{
  const { soleApproved }=await loadUtility("designFlow");
  const one={id:3,project_id:6};
  const scope={project:6};
  assert.equal(soleApproved(scope,1,[one]),one);
  assert.equal(soleApproved(scope,21,[one]),undefined);
  assert.equal(soleApproved(scope,1,[]),undefined);
  for(const extra of [{project:0},{project:9},{project:-1},{apiDocument:4},{points:[3,4]},{requirements:[5,6]}]){
    assert.equal(soleApproved({...scope,...extra},1,[one]),undefined);
  }
});

test("an empty inbox distinguishes a new scope from existing history, keeping all source filters",async()=>{
  const { readReviewList }=await loadUtility("designFlow");
  const filters=Object.freeze({project_id:7,requirement_document_id:13,case_type:"functional",test_point_ids:"1,3",
    include_reviewability:true,include_document_queue:true,status:"unreviewed"});
  const calls=[];
  const read=async (q,opts)=>{calls.push([q,opts]);return {total:q.status?0:31,items:[]}};
  const r=await readReviewList(2,20,filters,read,()=>true);
  assert.equal(r.total,0);
  assert.equal(r.scopeTotal,31);
  assert.equal(r.page,1);
  assert.equal(calls.length,2);
  assert.equal(calls[1][1].silent,true);
  assert.deepEqual(JSON.parse(JSON.stringify(calls[1][0])),{project_id:7,requirement_document_id:13,
    case_type:"functional",test_point_ids:"1,3",size:1,page:1});
  const points={project_id:3,review_status:"unreviewed"};
  const none=async()=>({items:[],total:0});
  assert.equal((await readReviewList(1,20,points,none,()=>true)).scopeTotal,0);
  let current=true;
  const changed=await readReviewList(1,20,points,async(_,opts)=>{if(opts) current=false;return none()},()=>current);
  assert.equal(changed,undefined);
  const broken=await readReviewList(1,20,points,async(_,opts)=>{if(opts) throw Error("offline");return none()},()=>true);
  assert.equal(broken.scopeTotal,undefined);
  assert.equal(broken.total,0);
  for(const q of [{review_status:"needs_review"},{status:"approved"},{...points,stale:false},{...points,source:"api"},
      {...points,reasoning_type:"inferred"},{...points,clarification_status:"open"},{...points,clarification_kind:"duplicate"}]){
    let calls=0;
    const list=await readReviewList(1,20,q,async()=>{calls++;return none()},()=>true);
    assert.equal(calls,1);assert.equal(list.scopeTotal,undefined);
  }
  const active=await readReviewList(1,20,points,async(_,opts)=>{assert.ok(!opts);return {items:[{id:3}],total:1}},()=>true);
  assert.equal(active.scopeTotal,undefined);
  await assert.rejects(()=>readReviewList(1,20,points,async()=>{throw Error("failed list")},()=>true),/failed list/);
});

test("a mixed preparation warns about conflicting source statements independently of blank answers",async()=>{
  const { sourceNotice }=await loadUtility("reviewQuestions");
  assert.equal(sourceNotice(undefined),"");
  assert.equal(sourceNotice({pending:0,conflicts:[]}),"");
  assert.match(sourceNotice({pending:2,conflicts:["已撤回是否占用？"]}),/冲突.*2 处.*不会/);
  assert.doesNotMatch(sourceNotice({pending:1,conflicts:[]}),/冲突/);
});

test("a single design picks up its saved document but never restricts a multi-source batch to one row",async()=>{
  const { followScope }=await loadUtility("designFlow");
  const record={projectId:9,documentId:11,requirementId:12};
  assert.deepEqual(designPath("testpoints",followScope({project:9},record)).query,
    {project_id:"9",design_doc:"11",requirement_id:"12",review_status:"all"});
  const list=Object.freeze({project:9,points:[10,14],requirements:[12,13],caseType:"all"});
  assert.deepEqual(followScope(list,record),list);
  assert.deepEqual(followScope(list,record,true),{project:9,document:11,requirements:[12],caseType:"functional"});
  assert.equal(followScope({project:9,document:15},record).document,15);
  assert.equal(followScope({project:9,caseType:"all"},record).caseType,"all");
});

test("drawer origins retain the list scope separately from the record being inspected",async()=>{
  const { originPath }=await loadUtility("designFlow");
  const scope=Object.freeze({project:22,document:221,requirements:[2201],points:[221,223],caseType:"functional"});
  const point=originPath("testpoint",223,22,scope,2201);
  assert.deepEqual(point,{path:"/testpoints",query:{project_id:"22",design_doc:"221",requirement_id:"2201",
    design_points:"221,223",design_type:"functional",testpoint_id:"223",review_status:"all"}});
  const req=originPath("requirement",2201,22,scope,null,223);
  assert.deepEqual(req,{path:"/requirements",query:{project_id:"22",document_id:"221",design_req:"2201",
    design_points:"221,223",design_type:"functional",design_point:"223",requirement_id:"2201",review_status:"all"}});
  assert.equal(req.query.design_for,undefined,"a source is not consent to follow or generate");
  assert.equal(designPath("testcases",scope).query.test_point_ids,"221,223");
  const many=originPath("requirement",2,22,{...scope,requirements:[1,2],caseType:""},null,223);
  assert.equal(many.query.design_req,"1,2");
  assert.equal(many.query.design_type,"all");
  assert.equal(originPath("testpoint",223,22,{project:22,points:[223],caseType:"api"}).query.design_points,"223");
  assert.deepEqual(originPath("case",33,null),{path:"/testcases",query:{project_id:"0",case_id:"33"}});
  assert.deepEqual(originPath("requirement",2201,22),{path:"/requirements",query:{project_id:"22",requirement_id:"2201"}});
  assert.equal(originPath("requirement",2201,23,scope),null);
  assert.equal(originPath("testpoint",222,22,scope),null);
  assert.equal(originPath("requirement",2201,22,scope,null,222),null);
  assert.equal(originPath("requirement",2202,22,scope),null);
  assert.equal(originPath("requirement",2201,22,{project:22,apiDocument:12}),null);
});

test("a link must satisfy every active filter, including one requirement or one point without a document",()=>{
  const row={id:603,project_id:11,requirement_id:302,test_point_id:505};
  const shared={project:11,requirements:[302],points:[505]};
  assert.ok(inDesignScope(row,shared));
  assert.ok(!inDesignScope(row,{...shared,project:21}));
  assert.ok(!inDesignScope(row,{...shared,requirements:[301]}));
  assert.ok(!inDesignScope(row,{...shared,points:[501]}));
  assert.ok(!inDesignScope(row,{...shared,points:[501,502]}));
  assert.ok(!inDesignScope(row,{...shared,document:406}));
  assert.ok(!inDesignScope(row,{...shared,apiDocument:400}));
  assert.ok(inDesignScope({id:505,project_id:null,requirement_id:302},{...shared,project:-1}));
  assert.ok(!inDesignScope({id:505,project_id:11,requirement_id:302},{...shared,project:-1}));
  assert.ok(!inDesignScope({id:505,project_id:11,requirement_id:301},shared));
  assert.ok(!inDesignScope({...row,case_type:"functional"},{...shared,caseType:"api"}));
  assert.ok(inDesignScope({id:505,project_id:11,requirement_id:302},{...shared,caseType:"api"}));
});

test("invalid and ambiguous project links cannot silently change the review scope",()=>{
  for(const project_id of ["",null,"1.1","2e0",["11","12"],"9007199254740992"])
    assert.ok(invalidDesignQuery({project_id}));
  for(const project_id of [undefined,"0","-1","9"]) assert.ok(!invalidDesignQuery({project_id}));
  assert.ok(invalidDesignQuery({design_points:"1,garbage"}));
  assert.ok(invalidDesignQuery({design_req:"0"}));
  assert.ok(invalidDesignQuery({design_doc:"99",design_api:"1"}));
  assert.ok(invalidDesignQuery({design_doc:["77","77"]}));
  assert.ok(invalidDesignQuery({design_type:"wrong"}));
  assert.ok(invalidDesignQuery({case_type:["api","functional"]}));
  assert.equal(designPath("requirements",{project:-1,points:[4]}),null);
});

test("单句已审不代替独立检查，兼容无明细版本，拒绝自相矛盾的分母",async ()=>{
  const { checkSummary, checkRows, evidenceLink }=await loadUtility("designChecks");
  const a={planned:3,covered:1,uncovered:2,exploratory:2,exploratory_reviewed:1,unmapped:1,unmatched_cases:1};
  assert.equal(checkSummary(undefined),"");
  assert.equal(checkSummary(null),"");
  assert.match(checkSummary(a),/明确检查 1\/3.*探索 2 项.*未拆解 1 处.*未匹配用例 1 条/);
  assert.doesNotMatch(checkSummary(a),/通过|失败|实测|100%/);
  assert.match(checkSummary({...a,planned:0,covered:0,uncovered:0}),/尚无明确检查/);
  for(const patch of [{planned:0},{covered:3},{exploratory_reviewed:3},{unmapped:-1},{covered:1.2},{unmatched_cases:null}])
    assert.equal(checkSummary({...a,...patch}),"检查统计待核对");
  const input={...a,rows:[{title:"已覆盖",case_id:7},{title:"漏项",case_id:null},{title:"漏项二",case_id:null},
    {title:"已核",exploratory:true,case_id:6},{title:"无结论",exploratory:true,case_id:null}],
    gaps:[{line:12,quote:"尚未拆解的原文"}],unmatched:[{line:4,basis:"待比对",case_id:17}]};
  const rows=checkRows(input);
  assert.deepEqual(rows.map(r=>r.group),["missing","missing","gap","explore","explore","other","matched"]);
  assert.equal(rows[2].basis,"尚未拆解的原文");
  assert.equal(rows[5].case_id,17);
  assert.equal(rows[5].basis,"待比对");
  assert.equal(rows[6].case_id,7);
  assert.equal(checkRows({...input,unmatched:undefined}).length,6);
  assert.equal(checkRows(undefined).length,0);
  assert.deepEqual(evidenceLink(2,9,7),{path:"/testcases",
     query:{project_id:"2",requirement_id:"9",design_for:"9",case_id:"7"}});
  assert.deepEqual(evidenceLink(2,9,null),{path:"/requirements",query:{project_id:"2",requirement_id:"9"}});
  for(const bad of [0,-1,NaN,"1",1.5]) {
    assert.equal(evidenceLink(bad,9,7),undefined);
    assert.equal(evidenceLink(2,bad,7),undefined);
    assert.equal(evidenceLink(2,9,bad),undefined);
  }
});

test("就地核对前后文保留限定条件与换行，不按相似字、错行或重名猜测位置",async()=>{
  const {previewContext}=await loadUtility("preparationActions");
  const row={basis:"金额超过500元时需复核",line:2};
  const raw="适用范围：本月报销\r\n提醒："+row.basis+"。\r\n跨月另行评估。";
  const context=previewContext(raw,row);
  assert.equal(context.before+row.basis+context.after,raw);
  for (const [text,entry] of [
    [raw,{...row,line:1}],[raw,{...row,basis:"金额超过 500 元时需复核"}],
    [raw+"\n"+row.basis,row],[raw,{...row,basis:""}],
    [row.basis+"。",{...row,line:1}],[" \n"+row.basis+"。\n",row],
  ]) assert.equal(previewContext(text,entry),undefined);
  const longer={line:1,basis:"订单金额超过100元，\n否则退回"};
  const around=previewContext("🍊".repeat(500)+longer.basis+"适用新订单".repeat(300),longer);
  assert.match(around.before,/^…🍊+$/u);
  assert.match(around.after,/^适用新订单.*…$/u);
  assert.ok(Array.from(around.before).length<=121 && Array.from(around.after).length<=121);
});

test("未拆解原句先找同名场景，新建只带完整原句，重名、抽样失效、超长和满单不猜",async()=>{
  const {gapTarget}=await loadUtility("preparationActions");
  const basis="库管员必须复核特殊物料清单", entry={basis,line:2,group:"gap"};
  const item={label:"核对 · "+basis,expected:"评审时补上观察记录"};
  const build=(scenarios,quote=basis)=>({text:"说明\n"+quote+"。",sheet:{scenarios},action_preview:{gaps:[{line:2,quote}]}});
  const d=build([{label:"其它",expected:"保留"},item]);
  const original=JSON.stringify(d);
  assert.deepEqual(gapTarget(d,entry),{index:1});
  assert.deepEqual(gapTarget(build([{...item,label:basis}]),entry),{index:0});
  assert.deepEqual(gapTarget(build([]),entry),{label:basis});
  assert.equal(JSON.stringify(d),original);
  assert.equal(gapTarget({...d,id:11},entry),undefined);
  assert.equal(gapTarget({...d,read_only:"已确认"},entry),undefined);
  assert.equal(gapTarget({...d,action_preview:undefined},entry),undefined);
  for (const bad of [{...entry,group:"planned"},{...entry,line:1},{...entry,basis:"特殊物料清单"}])
    assert.equal(gapTarget(d,bad),undefined);
  assert.equal(gapTarget({...d,text:d.text+basis},entry),undefined);
  assert.match(gapTarget(build([item,{...item,label:basis}]),entry).reason,/同名/);
  const many=Array.from({length:50},(_,i)=>({label:"另一项"+i,expected:"不改"}));
  assert.match(gapTarget(build(many),entry).reason,/50/);
  assert.deepEqual(gapTarget(build([...many.slice(1),item]),entry),{index:49});
  const long="一".repeat(161);
  assert.match(gapTarget(build([],long),{...entry,basis:long}).reason,/拆分/);
});

test("只搜索已展示的检查，按原文行、演练输入、操作或待确认问题找到同一项",async()=>{
  const {previewEntries,previewMatches}=await loadUtility("preparationActions");
  const row={title:"首次提交",line:12,outcome:"仅入账一次",question:"重试标识？",basis:"付款超过限额",
    steps:["选择银行卡","查看明细"],setup:"隔离账户",data:{金额:0,明细:[null,false,"ABC-37"]},exploratory:false};
  const view={eligible:12,pending:1,planned:120,exploratory:1,unmapped:1,truncated:true,
    rows:[row,{...row,line:15,title:"查看记录",outcome:"",question:"保留多久？",data:{},exploratory:true}],
    gaps:[{line:3,quote:"备份物料清单"}]};
  const entries=previewEntries(view);
  const groups=previewMatches(entries,"   ");
  assert.deepEqual(groups.all.map(r=>r.line),[3,12,15]);
  assert.deepEqual(groups.planned,[entries[1]]);
  assert.deepEqual(groups.question,[entries[1],entries[2]]);
  assert.deepEqual(groups.gap,[entries[0]]);
  for (const key of ["第 １２ 行","首次","重试标识?","入账","0","null","FALSE","ａｂｃ-37","金额"]) {
    assert.deepEqual(previewMatches(entries,key).all,[entries[1]],key);
  }
  for (const key of ["付款","隔离","明细"]) assert.equal(previewMatches(entries,key).all.length,2);
  assert.deepEqual(previewMatches(entries,"物料").gap,[entries[0]]);
  assert.equal(previewMatches(entries,".*").all.length,0);
  assert.deepEqual(previewMatches(entries,""),groups);
  assert.deepEqual(view.rows[0],row);
  const extra=previewEntries({...view,rows:[{...row,question:"",guide:{sample:"不应读取"}}]});
  assert.equal(previewMatches(extra,"不应读取").all.length,0);
  assert.equal(previewMatches(extra,"").question.length,0);
});

test("待核对原因只跟随同次预览的规则，筛选不挪动原始下标，重复引用不猜行号",async()=>{
  const {pendingReview,uniqueOffset}=await loadUtility("preparationActions");
  const a="明确的目标条件",b="还有一条未识别的要求",q="何时生效？";
  const refs=[{section:"unclear",index:0,reason:"clarify"},{section:"rules",index:1,reason:"target"}];
  const panel={eligible:1,pending:2,planned:0,exploratory:0,unmapped:1,truncated:false,rows:[],
    gaps:[{line:2,quote:a}],pending_sources:refs};
  const draft={analysis:{rules:[a,b],context:["原来如此"],unclear:[q]},text:["原来如此",a,b,q].join("\n"),action_preview:panel};
  const copy=JSON.stringify(draft);
  const review=pendingReview(draft);
  assert.equal(review.canFilter,true);
  assert.equal(review.notes.size,2);
  assert.equal(review.notes.get("rules:1").line,3);
  assert.match(review.notes.get("rules:1").hint,/结果/);
  assert.equal(review.notes.get("unclear:0").line,4);
  assert.equal(pendingReview({...draft,text:draft.text+"\n"+b}).notes.get("rules:1").line,0);
  assert.equal(uniqueOffset(draft.text,b),draft.text.indexOf(b));
  assert.equal(uniqueOffset("甲甲甲","甲甲"),-1);
  assert.equal(uniqueOffset(draft.text,""),-1);
  assert.equal(pendingReview({...draft,id:1}),undefined);
  assert.equal(pendingReview({...draft,action_preview:undefined}),undefined);
  for(const bad of [undefined,{},[...refs,null],[refs[0],refs[0]],...[
    {index:2},{index:"1"},{index:0.5},{section:"excluded"},{reason:"conflict"},{reason:"__proto__"},{reason:"new"},
  ].map(change=>[refs[0],{...refs[1],...change}])]){
    const fallback=pendingReview({...draft,action_preview:{...panel,pending_sources:bad}});
    assert.equal(fallback.notes.size,0);
    assert.equal(fallback.canFilter,false);
    assert.match(fallback.title,/2 处/);
  }
  assert.equal(JSON.stringify(draft),copy);
});

test("待确认原句只跳转到当前唯一引用它的问题，删除、改写和挪位后即时核对",async()=>{
  const {pendingReview,sourceRows,linkSourceQuestions,matchSources}=await loadUtility("preparationActions");
  const quote="年假按月份折算，公式为已工作日历天数除以 365";
  const detail="请核对不足整月的部分和闰年使用的分母。";
  const ref={section:"unclear",index:0,reason:"clarify"};
  const panel={eligible:0,pending:1,planned:0,exploratory:0,unmapped:0,truncated:false,rows:[],gaps:[],pending_sources:[ref]};
  const pair={question:"「"+quote+"」"+detail,answer:""};
  const other={question:"「"+quote+" 附注」请核对。",answer:""};
  const draft={text:quote,sheet:{questions:[other,pair]},analysis:{unclear:[quote],rules:[],context:[]},action_preview:panel};
  const view=()=>{
    const rows=sourceRows(draft,{unclear:"待确认原句"},pendingReview(draft)?.notes);
    return linkSourceQuestions(rows,draft);
  };
  const before=JSON.stringify(draft);
  assert.equal(view()[0].question,2);
  assert.equal(view()[0].note.hint,detail);
  assert.equal(matchSources(view(),"闰年",true).length,1);
  assert.equal(JSON.stringify(draft),before);
  draft.sheet.questions.shift();
  assert.equal(view()[0].question,1);
  for(const list of [[],[other],[pair,pair],[{question:"「"+quote+"」"}],[{question:"备注："+pair.question}]]){
    draft.sheet.questions=list;
    assert.equal(view()[0].question,undefined);
    assert.equal(matchSources(view(),"闰年",true).length,0);
  }
  draft.sheet.questions=[pair];
  ref.reason="conflict";
  assert.equal(view()[0].question,undefined);
  ref.reason="clarify";
  draft.text=quote+"。"+quote;
  assert.equal(view()[0].question,undefined);
  draft.text=quote;
  draft.read_only="仅查看";
  assert.equal(view()[0].question,undefined);
  draft.id=1;
  assert.equal(view()[0].question,undefined);
});

test("并列冲突原句共享同一答复，保留原文、当前题号和完整引文保护",async()=>{
  const {pendingReview,sourceRows,linkSourceQuestions}=await loadUtility("preparationActions");
  const a="上传附件最多4个", b="上传附件最多6个", c="上传附件最多9个";
  const original="冲突待确认 · 「"+a+"」、「"+b+"」的限额有冲突。应采用哪个数值？";
  const draft={text:a+"。\n"+b+"。",analysis:{rules:[],context:[],unclear:[a,b]},sheet:{questions:[]},
    action_preview:{eligible:0,pending:2,planned:0,exploratory:0,unmapped:0,truncated:false,rows:[],gaps:[],
      pending_sources:[0,1].map(index=>({section:"unclear",index,reason:"conflict"}))}};
  function view(questions, initial=[original]){
    draft.sheet.questions=questions.map(question=>({question,answer:""}));
    const rows=sourceRows(draft,{unclear:"待确认原句"},pendingReview(draft)?.notes);
    return linkSourceQuestions(rows,draft,initial).map(x=>x.question);
  }
  assert.deepEqual(view(["其他",original]),[2,2]);
  assert.deepEqual(view([original]),[1,1]);
  for (const list of [[],[original+"修改"],[original.replace(b,c)],[original,original],[original,"「"+a+"」另有何要求？"]]){
    assert.deepEqual(view(list),[undefined,undefined]);
  }
  const incomplete=original.replace(b,c);
  assert.deepEqual(view([incomplete],[incomplete]),[undefined,undefined]);
  draft.text+="\n"+a;
  assert.deepEqual(view([original]),[undefined,undefined]);
  draft.text=a+"。\n"+b+"。";
  draft.action_preview.pending_sources[0].reason="clarify";
  assert.deepEqual(view([original]),[undefined,undefined]);
  draft.action_preview.pending_sources[0].reason="conflict";
  draft.id=3;
  assert.deepEqual(view([original]),[undefined,undefined]);
});

test("原句搜索跨组核对业务词、行号和原因，不猜重复来源，不改变内容",async()=>{
  const {sourceRows,matchSources}=await loadUtility("preparationActions");
  const a=Array.from({length:82},(_,i)=>"第"+i+"批的组内申请");
  const q="系统是否允许撤回？",b="适用主管的评审";
  const draft={text:[...a,q,b,q].join("\n"),analysis:{rules:a,context:[b],unclear:[q,q]}};
  const labels={rules:"关键业务规则",context:"背景",unclear:"待确认原句",excluded:"排除"};
  const notes=new Map([["rules:80",{line:81,hint:"检查目标"}],["unclear:0",{line:0,hint:"请核对"}]]);
  const before=JSON.stringify(draft);
  const rows=sourceRows(draft,labels,notes);
  assert.equal(rows.length,85);
  assert.deepEqual(matchSources(rows,"第 ８１ 行",true).map(r=>r.quote),[a[80]]);
  assert.deepEqual(matchSources(rows,"目 标",false).map(r=>r.index),[80]);
  assert.deepEqual(matchSources(rows,"第 84 行",false).map(r=>r.quote),[b]);
  assert.equal(matchSources(rows,"主管",true).length,0);
  assert.equal(matchSources(rows,"主管",false).length,1);
  assert.equal(matchSources(rows,".*",false).length,0);
  assert.equal(matchSources(rows,"",true).length,2);
  assert.equal(matchSources(rows,"撤回",false).length,2);
  assert.equal(matchSources(rows,"第 83 行",false).length,0);
  assert.equal(matchSources(rows,"撤回",false)[0].line,0);
  assert.equal(JSON.stringify(draft),before);
});

test("全部未进入起草和只有背景的材料均要说明，不把场景数当成测试点",async()=>{
  const {pendingReview}=await loadUtility("preparationActions");
  const panel={eligible:0,pending:0,planned:0,exploratory:0,unmapped:0,truncated:false,rows:[],gaps:[]};
  const initial={text:"原有功能",analysis:{rules:[],context:["原有功能"],unclear:[]},action_preview:panel};
  assert.match(pendingReview(initial).title,/暂不能起草|暂无可起草/);
  const d={text:"何时生效？",analysis:{rules:[],context:[],unclear:["何时生效？"]},
    action_preview:{...panel,pending:1,pending_sources:[{section:"unclear",index:0,reason:"clarify"}]}};
  assert.equal(pendingReview(d).canFilter,false);
  assert.equal(pendingReview(d).notes.size,1);
  assert.equal(pendingReview({...initial,action_preview:{...panel,eligible:1}}),undefined);
});

test("未拆解原文可以查找补写参考，异常参考只隐藏本项，不能改变计数或生成判定",async()=>{
  const {previewEntries,previewSummary,previewMatches}=await loadUtility("preparationActions");
  const guide={sample:"两份隔离副本",steps:["同一人连续复核","两人分别复核"],question:"如何区分人员身份？"};
  const preview={eligible:1,pending:0,planned:0,exploratory:0,unmapped:1,truncated:false,rows:[],
    gaps:[{line:1,quote:"双人审核",guide}]};
  const original=JSON.stringify(preview);
  const [entry]=previewEntries(preview);
  assert.deepEqual(entry.guide,guide);
  assert.equal(entry.group,"gap");
  assert.equal(entry.outcome,"");
  assert.equal(entry.question,"");
  for(const term of ["隔离副本","两人分别","区分人员"]) {
    const groups=previewMatches([entry],term);
    assert.deepEqual(groups.gap,[entry]);
    assert.deepEqual(groups.question,[entry]);
    assert.equal(groups.planned.length,0);
  }
  assert.match(previewSummary(preview),/未拆解 1 处/);
  for (const broken of [null,{...guide,steps:["单步"]},{...guide,sample:1},{...guide,question:""},
    {...guide,steps:[null,"步骤"]},{...guide,outcome:"已通过"}]) {
    const [plain]=previewEntries({...preview,gaps:[{...preview.gaps[0],guide:broken}]});
    assert.equal(plain.guide,undefined);
    assert.equal(plain.group,"gap");
  }
  assert.equal(JSON.stringify(preview),original);
});

test("只读检查建议按证据定位，明确判定与待确认同时出现时仍单列问题",async()=>{
  const { previewEntries, previewSummary }=await loadUtility("preparationActions");
  const row=(title,line,outcome,question)=>({title,line,outcome,question,basis:"原文 "+line,
    steps:["尝试","回查"],data:{数字:0},setup:"隔离",exploratory:!outcome});
  const value={eligible:3,pending:1,planned:2,exploratory:1,unmapped:1,truncated:false,
    rows:[row("一次",1,"只扣一次",""),row("二次",3,"重复不扣","标识？"),row("三次",4,"","时限？")],
    gaps:[{line:2,quote:"特殊物料"}]};
  assert.equal(previewSummary(undefined),"");
  assert.deepEqual(previewEntries(undefined),[]);
  assert.equal(previewSummary(value),"明确检查 2 项 · 待确认探索 1 项 · 未拆解 1 处");
  const all=previewEntries(value);
  assert.deepEqual(all.map(r=>r.group),["planned","gap","planned","explore"]);
  assert.equal(all[1].basis,"特殊物料");
  assert.equal(all[2].question,"标识？");
  assert.equal(all.at(-1).outcome,"");
  assert.ok(!value.rows[0].group);
  for (const patch of [{planned:10},{truncated:"true"},{unmapped:-1},{gaps:null},
    {rows:[{...value.rows[0],steps:undefined},...value.rows.slice(1)]},
    {rows:[{...value.rows[0],exploratory:true},...value.rows.slice(1)]}]) {
    assert.deepEqual(previewEntries({...value,...patch}),[]);
    assert.equal(previewSummary({...value,...patch}),"");
  }
  assert.equal(previewEntries({...value,planned:120,truncated:true}).length,4);
});

test("演练值保留 0、空值、首尾空格、换行及嵌套输入",async()=>{
  const { displayInput }=await loadUtility("preparationActions");
  for (const x of ["前\n后"," 甲 ",false,0,null,"",["输入","2"],{数量:5,单位:"件"}]){
    assert.deepEqual(JSON.parse(displayInput(x)),x);
    assert(!displayInput(x).includes("\n"));
  }
});

test("从未拆解原文生成待问项，保留完整证据和已有答案，绝不据标题匹配",async()=>{
  const {gapQuestion}=await loadUtility("preparationActions");
  const gap={line:2,quote:"库管员必须复核特殊物料清单"};
  const text="订单创建成功后必须生成订单号。\n"+gap.quote+"。";
  const view={eligible:2,pending:0,planned:0,exploratory:0,unmapped:1,truncated:false,gaps:[gap],rows:[]};
  const draft={text,action_preview:view,sheet:{questions:[]}};
  const initial=JSON.stringify(draft);
  const result=gapQuestion(draft,gap.quote,2);
  assert.equal(result.index,-1);
  assert.ok(result.text.includes(gap.quote) && result.text.includes("第 2 行"));
  assert.equal(JSON.stringify(draft),initial);
  assert.equal(gapQuestion(draft,gap.quote,1),undefined);
  assert.equal(gapQuestion({...draft,id:17},gap.quote,2),undefined);
  assert.equal(gapQuestion({...draft,text:"新原文"},gap.quote,2),undefined);
  assert.equal(gapQuestion({...draft,text:text+gap.quote},gap.quote,2),undefined);
  assert.equal(gapQuestion({...draft,read_only:"旧记录"},gap.quote,2),undefined);
  assert.equal(gapQuestion(draft,"原文不存在",2),undefined);
  assert.equal(gapQuestion({...draft,action_preview:{...view,gaps:[],unmapped:0}},gap.quote,2),undefined);
  const linked={question:result.text,answer:" 已答 "};
  draft.sheet.questions=[linked];
  assert.equal(gapQuestion(draft,gap.quote,2).index,0);
  assert.equal(linked.answer," 已答 ");
  const full=Array(30).fill({question:"别的问题",answer:""});
  draft.sheet.questions=full;
  assert.equal(gapQuestion(draft,gap.quote,2),undefined);
  draft.sheet.questions[26]=linked;
  assert.equal(gapQuestion(draft,gap.quote,2).index,26);
  const long="物".repeat(999);
  assert.equal(gapQuestion({text:long,sheet:{questions:[]},action_preview:{
    ...view,gaps:[{line:1,quote:long}]}},long,1),undefined);
});

test("同时写了金额和例外，先问清楚哪些要求被排除，已有补问仍可定位",async()=>{
  const {gapQuestion}=await loadUtility("preparationActions");
  const build=text=>({text,action_preview:{eligible:1,pending:0,planned:0,exploratory:0,
    unmapped:1,truncated:false,gaps:[{quote:text,line:1}],rows:[]},sheet:{questions:[]}});
  const text="只退被取消游客的票款，保留另一人的床位。\n团体订单除外";
  const draft=build(text);
  const q=gapQuestion(draft,text,1);
  assert.ok(q.text.includes(text));
  assert.match(q.text,/如何识别.*团体订单.*床位.*票款/);
  assert.doesNotMatch(q.text,/费率|精度/);
  draft.sheet.questions=[{question:"原文第 1 行「"+text+"」。原问题",answer:"保留已有答复"}];
  assert.equal(gapQuestion(draft,text,1).index,0);
  assert.equal(draft.sheet.questions[0].answer,"保留已有答复");
  const other="审批通过后锁定金额，但特批人员除外";
  const ordinary=gapQuestion(build(other),other,1);
  assert.match(ordinary.text,/如何识别.*特批人员.*哪些要求/);
  assert.doesNotMatch(ordinary.text,/床位|票款/);
  const direct="按实际金额收费";
  assert.match(gapQuestion(build(direct),direct,1).text,/明细/);
});

test("自动预览只使用当前输入，编辑、切换项目和关窗后晚到的旧结果作废",async()=>{
  const {previewQueue}=await loadUtility("instantDraft");
  const requests=[],shown=[];
  const queue=previewQueue((payload,signal)=>new Promise((resolve,reject)=>requests.push({payload,resolve,reject,signal})),
    state=>shown.push(state),1);
  const a={text:"退票甲",project_id:1,mode:"new",source_id:null};
  const b={...a,text:"退票乙"};
  const delay=()=>new Promise(r=>setTimeout(r,10));
  queue.schedule(a);queue.schedule(b);await delay();
  assert.equal(requests.length,1);
  assert.deepEqual(requests[0].payload,b);
  const next={...b,project_id:2};
  queue.schedule(next);await delay();
  assert.equal(requests[0].signal.aborted,true);
  requests[0].resolve({...b,title:"旧的"});await delay();
  assert.equal(shown.at(-1).status,"loading");
  const manual=queue.take(next);
  requests[1].resolve({...next,title:"最新"});
  assert.equal((await manual).title,"最新");
  assert.equal(shown.at(-1).status,"idle");
  assert.equal(requests.length,2);
  queue.schedule(a);await delay();requests[2].resolve({...a,title:"准备好"});
  await delay();assert.equal(shown.at(-1).draft.title,"准备好");
  assert.equal((await queue.take(a)).title,"准备好");
  queue.schedule(b);await delay();queue.clear();
  requests[3].resolve({...b,title:"已关闭"});await delay();
  assert.equal(shown.at(-1).status,"idle");
  queue.schedule(a);await delay();
  requests[4].reject(Error("网络失败"));await delay();
  assert.equal(shown.at(-1).status,"error");
  assert.equal(queue.take(a),undefined);
});

test("自动起草仅在本机页面、文档地址和接口均为回环地址时启用",async()=>{
  const {localPreview}=await loadUtility("instantDraft");
  const local="http://127.0.0.1:8000/requirements";
  assert.equal(localPreview(local,"/api"),true);
  assert.equal(localPreview("http://localhost:5173","http://[::1]:8000/api"),true);
  assert.equal(localPreview("https://work.example/","/api"),false);
  assert.equal(localPreview(local,"//work.example/api"),false);
  assert.equal(localPreview(local,"https://localhost.example/api"),false);
  assert.equal(localPreview(local,"http://127.0.0.1@work.example/api"),false);
  assert.equal(localPreview(local,"/api","https://work.example/"),false);
  assert.equal(localPreview(local,"http://["),false);
});

test("从单条需求连续审批时先核对同需求的其余点，显式限制来源后不得更换目标",async()=>{
  const {nextLocalReview}=await loadUtility("designFlow");
  const scope={project:5,requirements:[19],points:[]};
  const focus={projectId:5,requirementId:19,pointId:7};
  const progress={step:"review_case",project_id:5,requirement_id:19,local_drafts:true,
    points:{approved:1,total:3},cases:{approved:0,total:14},next_review_point_id:8};
  assert.deepEqual(nextLocalReview(scope,focus,progress),{point:8});
  const last={...progress,points:{approved:3,total:3},next_review_point_id:undefined};
  assert.deepEqual(nextLocalReview(scope,focus,last),{cases:true});
  for(const change of [{project:3},{requirements:[8]},{requirements:[19,29]},{points:[7]},{apiDocument:2},{caseType:"api"}])
    assert.equal(nextLocalReview({...scope,...change},focus,progress),undefined);
  for(const change of [{step:"fix_point"},{local_drafts:false},{project_id:4},{requirement_id:18},{pause:"暂停"},
    {next_review_point_id:7},{next_review_point_id:0},{next_review_point_id:-2},{next_review_point_id:"8"},
    {next_review_point_id:undefined},{points:{approved:1,total:1}}])
    assert.equal(nextLocalReview(scope,focus,{...progress,...change}),undefined);
  assert.equal(nextLocalReview(scope,{...focus,caseId:15},progress),undefined);
});
test("只选有明确判定的原样待审用例。探索、失效、改写、缺来源、缺版本均排除",async()=>{
  const {canPickOutcome}=await loadUtility("designFlow");
  const row={id:2,case_type:"functional",steps:["提交","回查","本项判定　余额不变"],status:"needs_review",project_id:8,
    requirement_id:9,review_revision:"v2",quality_issues:[],reasoning_type:"explicit",manual_edited:false,locked:false,
    local_check:{outcome:"余额不变",question:"",exploratory:false}};
  assert(canPickOutcome(row));
  for (const patch of [{status:"approved"},{status:"rejected"},{review_revision:""},{case_type:"api"},{manual_edited:true},
    {quality_issues:["待确认"]},{stale:true},{locked:true},{approval_blocker:"上游过期"},{has_unresolved_conflict:true},
    {reasoning_type:"inferred"},{steps:["本项判定　余额为零"]},{local_check:undefined},
    {local_check:{outcome:"余额不变",question:"怎样确认",exploratory:true}}])
    assert(!canPickOutcome({...row,...patch}));
});
test("只在问题本身是唯一待确认项时注明原因，另有质量问题要保留原警示",async()=>{
  const {awaitingAnswer}=await loadUtility("designFlow");
  const row={local_check:{outcome:"",question:"截止当天能否补交？",exploratory:true},review_reason:"quality_issues",
    quality_issues:["用例存在待确认内容，需人工复核","截止当天能否补交？"]};
  assert(awaitingAnswer(row));
  for (const change of [{quality_issues:[...row.quality_issues,"准备不完整"]},{quality_issues:["其他问题"]},
      {review_reason:"rule_invalid"},{local_check:null},{local_check:{...row.local_check,exploratory:false}}])
    assert(!awaitingAnswer({...row,...change}));
});
test("同文档分模块保留独立设计范围，跨项目或版本、普通文档和人工多选不可借用导航",async()=>{
  const {moduleLinks}=await loadUtility("designFlow");
  const first={id:5,project_id:3,document_id:13,document_version_id:16,preparation_mode:"new",preparation_line:1,stale:false};
  const second={...first,id:7,preparation_line:9};
  const scope={project:3,document:13,requirements:[7]};
  const list=moduleLinks(scope,[second,first]);
  assert.deepEqual(list.map(r=>r.item.id),[5,7]);
  assert.deepEqual(list[0].to,{path:"/requirements",query:{requirement_id:"5",project_id:"3",document_id:"13",
    design_req:"5",review_status:"all",design_for:"5"}});
  assert.deepEqual(list.map(r=>r.current),[false,true]);
  for(const patch of [{document_version_id:18},{document_id:3},{project_id:1},{stale:true},{preparation_mode:"supplement"},
    {preparation_line:undefined},{preparation_line:9},{preparation_line:0},{preparation_line:"11"}])
    assert.deepEqual(moduleLinks(scope,[second,{...first,...patch}]),[]);
  for(const change of [{requirements:[7,5]},{requirements:[5,9]},{points:[2]},{apiDocument:8},{project:null},
    {project:0},{document:undefined},{requirements:[]},{requirements:[31]}])
    assert.deepEqual(moduleLinks({...scope,...change},[second,first]),[]);
});
test("整组预演要求逐点逐项有来源，确认回执不得漏项、换项或带回跳过的条目",async()=>{
  const {reviewGroup,exactGroup}=await loadUtility("designFlow");
  const rows=[{basis:"服务费",title:"检查 1",outcome:"免收",question:"",exploratory:false},
    {basis:"库存",title:"检查 2",outcome:"不扣",question:"",exploratory:false}];
  const group=[{id:3,quote:"免收服务费",title:"费用",review_revision:"r3",check_indexes:[0]},
    {id:8,quote:"库存不足时拒绝",title:"库存",review_revision:"r8",check_indexes:[1]}];
  const state={project_id:1,requirement_id:2,target_id:3,review_group:group,local_drafts:true,
    step:"review_point",review_status:"approved",points:{total:2,approved:0},cases:{total:0,approved:0},
    source_coverage:{eligible:2,pending:0,conflicts:[],checks:{rows,unmapped:0,planned:2,exploratory:0}}};
  const view=reviewGroup(state,1,2,3);
  assert.deepEqual(view.items.map(item=>item.checks[0].outcome),["免收","不扣"]);
  assert.equal(view.attached,0);
  const linked={...state.source_coverage.checks,rows:[{...rows[0],question:"范围？"}, rows[1]]};
  const withQuestion=reviewGroup({...state,source_coverage:{...state.source_coverage,checks:linked}},1,2,3);
  assert.equal(withQuestion.attached,1);
  assert.equal(withQuestion.items[0].checks[0].question,"范围？");
  assert.equal(withQuestion.explore,0);
  const sharedGroup=(patch={})=>{
    const same=linked.rows[0];
    const copies=[same,{...same,title:"同一条款的另一项",...patch},{...rows[1],question:same.question}];
    return reviewGroup({...state,review_group:[{...group[0],check_indexes:[0,1]},{...group[1],check_indexes:[2]}],
      source_coverage:{...state.source_coverage,checks:{...linked,planned:3,rows:copies}}},1,2,3);
  };
  const shared=sharedGroup();
  assert.equal(shared.attached,2); // 不同测试点即使问法相同，也要分开定位。
  assert.equal(shared.items[0].sharedQuestion,"范围？");
  assert.equal(shared.items[1].sharedQuestion,"");
  assert.equal(shared.items[0].checks.length,2);
  assert.equal(sharedGroup({question:"例外？"}).attached,3);
  assert.equal(sharedGroup({basis:"免收"}).attached,3);
  assert.equal(sharedGroup({question:""}).items[0].sharedQuestion,"");
  assert.equal(sharedGroup({question:""}).attached,2);

  for(const patch of [{local_drafts:false},{review_status:"draft"},{target_id:8},{project_id:9},{requirement_id:7},
    {step:"make_cases"},{cases:{total:1,approved:0}},{review_group:group.slice(1)},{points:{total:2,approved:1}}])
    assert(!reviewGroup({...state,...patch},1,2,3));
  for(const change of [{quote:"不同条件"},{check_indexes:[]},{check_indexes:[0]},{check_indexes:[5]},
    {check_indexes:[1,1]},{review_revision:""},{id:3}])
    assert(!reviewGroup({...state,review_group:[group[0],{...group[1],...change}]},1,2,3));
  const ok={ids:[3,8],preview_token:"token",affected:2,dry_run:true,skipped:0};
  assert(exactGroup(ok,[3,8],true));
  assert(exactGroup({...ok,dry_run:false},[8,3],false));
  for(const change of [{ids:[8,9]},{ids:[3]},{ids:[8,8]},{affected:1},{dry_run:false},{preview_token:""},{skipped:1}])
    assert(!exactGroup({...ok,...change},[3,8],true));
});

test("只固定原文整条需求、全部状态的翻页顺序，保留普通复核队列的优先级",async()=>{
  const {sourceCasePages,hasLaterReviews}=await loadUtility("designFlow");
  const scope={project:11,document:5,requirements:[18],points:[],caseType:"functional"};
  assert.equal(sourceCasePages(scope,18,"",null),true);
  for (const patch of [{project:0},{document:undefined},{apiDocument:3},{requirements:[17,18]},
       {requirements:[17]},{caseType:"api"},{points:[5]}])
    assert.equal(sourceCasePages({...scope,...patch},18,"",null),false);
  for(const status of ["approved","unreviewed","draft"])assert.equal(sourceCasePages(scope,18,status,null),false);
  assert.equal(sourceCasePages(scope,18,"",0),false);
  assert.equal(sourceCasePages(scope,null,"",null),false);
  assert.equal(hasLaterReviews([{status:"approved"}],1,50,116,false),true);
  assert.equal(hasLaterReviews([{status:"approved"}],3,50,116,false),false);
});

test("整条同一旧稿才能直接去新版本，混合列表、失效和跨项目无此跳转",async()=>{
  const {documentUpgrade}=await loadUtility("designFlow");
  const scope={project:5,document:63,requirements:[8],caseType:"functional"};
  const version={document_id:63,previous:2,current:4};
  const row={id:3,project_id:5,requirement_id:8,approval_blocker:"依据已换版",newer_document:version};
  const expected={project:5,document:63,version:4,previous:2,local:true};
  assert.deepEqual(documentUpgrade(scope,[row]),expected);
  assert.deepEqual(documentUpgrade(scope,[row,{...row,id:4}]),expected);
  assert.equal(documentUpgrade(scope,[]),undefined);
  for(const patch of [{project:0},{project:6},{document:62},{apiDocument:5},{requirements:[8,9]},{requirements:[]}]){
    assert.equal(documentUpgrade({...scope,...patch},[row]),undefined);
  }
  for(const patch of [{stale:true},{approval_blocker:""},{newer_document:undefined},{api_spec_id:3},
      {requirement_id:9},{newer_document:{...version,previous:1}},
      {newer_document:{...version,current:3}},{newer_document:{...version,document_id:16}}]){
    assert.equal(documentUpgrade(scope,[row,{...row,...patch}]),undefined);
  }
  for(const patch of [{previous:0},{previous:4},{previous:9},{current:0},{current:2.1},{current:Infinity}]){
    assert.equal(documentUpgrade(scope,[{...row,newer_document:{...version,...patch}}]),undefined);
  }
});
