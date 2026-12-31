import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/utils/regressionImpact.ts', import.meta.url), 'utf8');
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
});
const {
  validAdvice, exportAdvice, makeScope, validOptions, validReport, exactConfirmation, exportImpact, draftItems,
} = await import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'));

const scope = {project_id: 3, requirement_ids: [1, 2], operations: ['GET /refunds/{id}'],
  files: ['src/orders.vue'], before_id: 5, after_id: 7};
const fields = {requirements: '1，2  1', operations: 'get /refunds/{id}\r\nGET /refunds/{id}', files: 'src/orders.vue\n',
  before: 5, after: 7};
const fingerprint = '9'.repeat(64);
const row = {kind: 'api', id: 12, version: 2, name: '自由文本', requirement_id: 1, reasons: ['接口 GET /refunds/{id}'], blockers: [], selectable: true};
const report = {project_id: 3, fingerprint, release_authorized: false,
  changes: ['修改 GET /refunds/{id} 响应字段 amount'], gaps: ['未映射 src/orders.vue'],
  candidates: [row, {...row,id: 2}, {...row,id: 3,selectable:false,blockers:['待审']},
    {...row,kind:'web',selectable:false}, {...row,kind:'functional',id:42,selectable:false}]};
const verified = {project_id: 3, fingerprint, case_ids: [2, 12]};
test('组合来源、逐行规范化与重复去重，不扩大需求或接口范围', () => {
  assert.deepEqual(makeScope(3, fields), scope);
  assert.deepEqual(makeScope(3, {...fields, before:undefined,after:null}), {...scope,before_id:null,after_id:null});
});
for (const [what,patch] of [
  ['无输入', {requirements:'',operations:'',files:'',before:null,after:null}], ['缺少新版',{after:null}],
  ['同文档',{before:7}], ['非法编号',{requirements:'1 0x12'}], ['编号超出整数范围',{requirements:'1234567890123456789'}],
  ['不可隐式截断',{requirements:Array.from({length:201},(_,i)=>i+1).join(',')}],
  ['绝对网址',{operations:'GET https://example.test'}], ['查询参数',{operations:'GET /orders?key=abc'}],
  ['越级路径',{files:'a/../b'}], ['绝对路径',{files:'/opt/data'}], ['反斜杠',{files:'x\\files'}],
]) test('拒绝' + what, () => assert.throws(() => makeScope(3, {...fields,...patch})));
test('项目选项不串项目，拒绝缺失或重复的文档编号', () => {
  const options = {project_id:3,documents:[{id:1,name:'订单'}],scan_id:null,commit:''};
  assert.equal(validOptions(options, 3), true);
  assert.equal(validOptions(options, 5), false);
  assert.equal(validOptions({...options,documents:[...options.documents,...options.documents]}, 3), false);
  assert.throws(() => makeScope(0,fields));
});
test('候选唯一，不接受跨项目、缺版本、重复、未获授权的可选类型或矛盾状态', () => {
  assert.equal(validReport(report,3), true);
  assert.equal(validReport(report,7), false);
  assert.equal(validReport({...report,release_authorized:true},3), false);
  for (const patch of [{version:0},{id:2},{kind:'web'},{kind:'functional'},{kind:'unknown'},{blockers:['未审核']},{reasons:null}]) {
    assert.equal(validReport({...report,candidates:[{...row,...patch},report.candidates[1]]},3),false);
  }
});
test('确认逐项比对，同项目、同指纹、非空、无重复，服务端只可调整顺序', () => {
  assert.equal(exactConfirmation(report,[12,2],verified),true);
  for (const patch of [{fingerprint:'expired'},{project_id:1},{case_ids:[12]},{case_ids:[2,2]},{case_ids:[12,2,3]}]) {
    assert.equal(exactConfirmation(report,[12,2],{...verified,...patch}),false);
  }
  for (const ids of [[],[12,12],[12,3],[42],[777]]) {
    assert.equal(exactConfirmation(report,ids,{...verified,case_ids:ids}),false);
  }
});
test('导出仅包含显式选择与必要范围，保留未选、不可交接、无映射项，不能授权发布', () => {
  const json = JSON.parse(exportImpact('json',scope,report,[12],{...verified,case_ids:[12]}));
  assert.deepEqual(json.selected_case_ids,[12]);
  assert.deepEqual(json.candidates.filter(c=>c.selected).map(c=>c.kind),['api']);
  assert.equal(json.executed,false);
  assert.equal(json.release_authorized,false);
  assert.deepEqual(json.gaps,report.gaps);
  assert.deepEqual(json.changes,report.changes);
  assert.deepEqual(json.scope.requirement_ids,[1,2]);
  const md = exportImpact('md',scope,report,[],null);
  assert.match(md,/未映射 src\/orders.vue/);
  assert.match(md,/未执行/);
  assert.match(md,/待审/);
  assert.match(md,/修改 GET \/refunds/);
  assert.throws(()=>exportImpact('json',scope,report,[12],null));
  assert.throws(()=>exportImpact('md',scope,report,[12],verified));
  assert.throws(()=>exportImpact('md',{...scope,project_id:1},report,[],null));
});
test('防泄露自由文本、隐藏字段、命令、链接与控制字符', () => {
  const unsafe = {...report, token:'SECRET', changes:['字段\n::warning::SECRET','[SECRET](javascript:run())','<img src=SECRET>'],
    gaps:['口令 SECRET','缺少 /orders?token=SECRET','路径：src/$(SECRET).vue','\u202esecret'],
    candidates:[{...row,authorization:'SECRET',reasons:['Bearer SECRET'],blockers:[]}]};
  for (const fmt of ['md','json']) {
    const out=exportImpact(fmt,{...scope,files:['SECRET.vue']},unsafe,[],null);
    assert.doesNotMatch(out,/secret|自由文本|javascript:|<img|::warning|\u202e/i);
  }
});
test('仅按勾选引用起草，预期留空，功能与 Web 同号不串用，包含无映射路径，不隐式截断', () => {
  const items = draftItems(report,['web-12','gap-0']);
  assert.equal(items.length,2);
  assert.ok(items.some(i=>i.label.includes('Web') && i.label.includes('编号 12')));
  assert.ok(items.some(i=>i.label.includes('src/orders.vue')));
  assert.ok(items.every(i=>!i.expected && !i.label.includes(row.name)));
  for (const ids of [[],['gap-3'],['api-12','api-12']]) assert.throws(()=>draftItems(report,ids));
  assert.throws(()=>draftItems({...report,gaps:Array(51).fill('待核实')},Array.from({length:51},(_,i)=>'gap-'+i)));
});
test('合法接口名和源码别名可分析，链接、参数、控制符和带值凭据禁止送出', () => {
  const accepted = makeScope(3,{...fields,files:'src/@types/session.ts',operations:'GET /auth/token\nPOST /orders/{order_id}'});
  assert.equal(accepted.files[0],'src/@types/session.ts');
  assert.equal(accepted.operations[0],'GET /auth/token');
  for (const operations of ['GET /user/../a','GET /name%3Dabc','GET /orders/{id','GET /private/1234567890123456',
     'GET /orders/'+ 'a'.repeat(505),'GET /abc/secret=abc','POST /a\u0000']) {
    assert.throws(()=>makeScope(3,{...fields,operations}));
  }
  for(const files of ['src/ ../a','//server/t','a/./b','src/hello@foo.com','a/\u202eabc','src/x?secret=value']) {
    assert.throws(()=>makeScope(3,{...fields,files}));
  }
});

test('编号直接输入，兼容旧标记，同号去重，导出用中文说明编号',()=>{
  assert.deepEqual(makeScope(3,{...fields,requirements:'12345678 #12345678 12'}).requirement_ids,[12345678,12]);
  const doc=exportImpact('md',scope,report,[12,2],verified);
  assert.match(doc,/接口用例编号 12/);
  assert.doesNotMatch(doc,/#\d/);
});

test("只读建议拒绝范围与版本漂移，文件不含自由文本或凭据",()=>{
  const a={project_id:3,fingerprint,snapshot:"b".repeat(64),comparison:null,release_authorized:false,executed:false,
    gap_count:1,secret:"不要导出",rows:report.candidates.map(c=>({...c,priority:"manual",basis:["requirement"],history:null}))};
  assert.ok(validAdvice(a,report));
  for(const json of [false,true]){
    const text=exportAdvice(a,report,undefined,json);
    assert.doesNotMatch(text,/不要导出|自由文本|\/refunds|password|fingerprint|snapshot|src\/orders/);
    if(json)assert.deepEqual(JSON.parse(text).selected_case_ids,[]);
  }
  for(const patch of [{executed:true},{project_id:7},{release_authorized:true},{rows:[]},
    {rows:a.rows.map(c=>({...c,version:4}))},{rows:a.rows.map(c=>({...c,basis:["secret-content"]}))},
    {rows:a.rows.map(c=>({...c,history:{failed_run:5,latest_run:4,latest_status:"passed"}}))}]){
    assert.throws(()=>exportAdvice({...a,...patch},report,undefined,true));
  }
});

const selectionFile=await readFile(new URL('../src/utils/regressionPlan.ts', import.meta.url),'utf8');
const selectionCode=ts.transpileModule(selectionFile,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
const rec=await import('data:text/javascript;base64,'+Buffer.from(selectionCode).toString('base64'));
const retained={kind:"api",id:1,version:3,selectable:true,selection:"include",reason:"distinct",hits:[],ci:true,same_as:null};
const canDefer={...retained,id:2,selection:"defer",same_as:1,reason:"equivalent"};
const manual={...retained,id:4,kind:"functional",selectable:false,ci:false,selection:"priority",reason:"focus",hits:["repeat"]};
const pending={...manual,id:6,selection:"review",reason:"pending_rule",hits:[]};
test("后查项必须有同版的已保留项。失效、伪造或仅人工检查不得混入接口",()=>{
  assert(rec.validPlan([retained,canDefer,manual,pending]));
  for(const pair of [[canDefer],[retained,{...canDefer,same_as:2}],[retained,{...canDefer,version:5}],
    [{...pending,ci:true}],[{...manual,selectable:true}],[{...manual,hits:["raw"]}],[{...manual,kind:"web"}],
    [retained,{...canDefer,reason:"direct"}],[retained,{...retained,reason:"raw"}],
    [{...pending,selection:"priority"}],[{...retained,selectable:false}],[{...manual,selection:"include"}]]){
    assert(!rec.validPlan(pair),JSON.stringify(pair));
  }
});
test("推荐与已选择取并集，保留其他选择，达到上限不做截断",()=>{
  const group=rec.partition([retained,canDefer,manual,pending]);
  assert.deepEqual(group.included,[1]);assert.deepEqual(group.attention,["functional-4"]);
  assert.deepEqual(group.later,[2]);assert.equal(group.pending,1);
  assert.deepEqual(rec.mergeSelection([5,1,3],[1,2],4),[5,1,3,2]);
  assert.deepEqual(rec.mergeSelection(["gap-1"],group.attention,2),["gap-1","functional-4"]);
  assert.equal(rec.mergeSelection([2,3],[1,2],2),null);
});

const ciFile=await readFile(new URL('../src/utils/ciHandoff.ts',import.meta.url),'utf8');
const ciCode=ts.transpileModule(ciFile,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
const ci=await import('data:text/javascript;base64,'+Buffer.from(ciCode).toString('base64'));
const prop={project_id:101,gap_count:1,rows:[retained,canDefer,manual,pending]};
const packet={schema:"atp-ci-plan/v1",project_id:101,build_id:600,plan_id:"a".repeat(32),digest:"b".repeat(64),
  executed:false,release_authorized:false,manual_count:2,deferred_count:1,gap_count:1,cases:[{id:1,version:3}]};
const round={status:"failed",attempt:1,failed:[1],error:[],skipped:[],missing:[],passed:0};
const handoff={plan:packet,recent:[],latest:round,first_failure:round,release_authorized:false,executed:false,verified:false};
test("CI 按完整只读推荐范围选择。仅加入手选的等价检查，跳过功能用例和依赖环境的检查",()=>{
  assert.deepEqual(ci.planned(prop,[]),[1]);
  assert.deepEqual(ci.planned(prop,[2,1,4,6]),[1,2]);
  assert.deepEqual(ci.planned({...prop,rows:[{...retained,ci:false},pending]},[1]),[]);
  assert(ci.validEntry(handoff,prop));
  assert(ci.validEntry({...handoff,latest:{...round,failed:[],status:"reported_passed",attempt:2,passed:1}},prop));
  for(const patch of [{cases:[]},{gap_count:2},{raw:"secret"},{project_id:200},{manual_count:3},{executed:true},
    {cases:[{id:1,version:2}]},{cases:[{id:1,version:3,data:"raw"}]},{cases:[{id:2,version:3}]},{release_authorized:true}]){
    assert(!ci.validEntry({...handoff,plan:{...packet,...patch}},prop),JSON.stringify(patch));
  }
  for(const patch of [{passed:1},{attempt:0},{failed:[1,1]},{status:"reported_passed"},{failed:[2]},{skipped:[1]}]){
    assert(!ci.validEntry({...handoff,latest:{...round,...patch}},prop));
  }
  assert(!ci.validEntry({...handoff,verified:true},prop));
  assert(!ci.validEntry({...handoff,latest:null},prop));
  assert(!ci.validEntry({...handoff,first_failure:null},prop));
  assert(!ci.validEntry({...handoff,recent:[round]},prop));
  assert(!ci.validEntry({...handoff,recent:[{...round,attempt:2}]},prop));
});
test("回归脚本示例仅由已校验编号构成，空测试必须跳过，不能虚报通过",()=>{
  assert.match(ci.pytestTemplate(packet),/@pytest.mark.atp_case\(project=101, case=1, version=3\)/);
  assert(ci.pytestTemplate(packet).includes("pytest.skip("));
  assert(ci.pytestCommand(handoff).includes("--atp-attempt 2"));
  assert(ci.pytestCommand(handoff).includes('"$ATP_BUILD_ID"'));
  assert(!ci.pytestCommand(handoff).includes("secret"));
  assert.equal(ci.buildId("01"),0);
  assert.equal(ci.buildId("-1"),0);
  assert.equal(ci.buildId("12.1"),0);
  assert.equal(ci.buildId("190"),190);
});

test('异常后通过仍能定位原执行，拒绝后查与错误历史编号',()=>{
  const h={latest_run:26,latest_status:"passed",failed_run:null,error_run:24};
  const a={project_id:3,fingerprint,snapshot:"b".repeat(64),comparison:null,release_authorized:false,executed:false,
    gap_count:1,rows:report.candidates.map(c=>({...c,priority:"manual",basis:["requirement"],history:c===row?h:null}))};
  assert.ok(validAdvice(a,report));
  assert.match(exportAdvice(a,report,undefined,false),/执行 24.*异常/);
  assert.equal(JSON.parse(exportAdvice(a,report,undefined,true)).suggestions[0].history.error_run,24);
  assert.ok(!rec.validPlan([retained,{...canDefer,history:h}]));
  assert.ok(!rec.validPlan([{...retained,history:h,reason:"past_problem"},canDefer]));
  for (const bad of [0,26,27,"遗漏",true,null]) {
    h.error_run=bad;
    assert.ok(!validAdvice(a,report));
  }
});
