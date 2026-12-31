import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

async function unit(name) {
  const text = await readFile(new URL("../src/utils/" + name + ".ts", import.meta.url), "utf8");
  const { outputText } = ts.transpileModule(text, {
    compilerOptions:{ module:ts.ModuleKind.ESNext, target:ts.ScriptTarget.ES2022 }
  });
  return import("data:text/javascript;base64," + Buffer.from(outputText).toString("base64"));
}
const { combinationKey, readCombinations, combinationChanges, reconcileOrder, variableFlow, addressMark } =
  await unit("apiCombinations");
const { saveApiSelection, readApiSelection, apiExecutionReturnTarget } = await unit("apiSelection");
const record = {
  project: 3, id: crypto.randomUUID(), updated:Date.now(), environment:7, address:"a".repeat(64),
  name:"创建后两次确认", ids:[42,51,51], mode:"sequence", versions:[2,1,1]
};
test("组合按项目身份隔离，污染、跨项目或重复的独立执行不能复用", async () => {
  const key = combinationKey(3,"2026-06-21");
  assert.notEqual(key, combinationKey(3,"2026-06-22"));
  const read = rows => readCombinations({ getItem(k) { assert.equal(k,key); return JSON.stringify(rows); } }, key, 3);
  assert.deepEqual(read([record]), [record]);
  assert.notEqual(await addressMark("http://127.0.0.1:1"), await addressMark("http://127.0.0.1:2"));
  for (const patch of [{project:4}, {ids:[-1,1,2]}, {versions:[2,1]}, {address:null}, {mode:"independent"},
    {ids:Array(201).fill(3),versions:Array(201).fill(1)}, {versions:[2,1,9]}, {name:" "}])
    assert.throws(() => read([{...record,...patch}]));
  assert.throws(() => read([record, record]));
});
test("版本改变需确认，缺失和不可用都保留独立的阻断原因", () => {
  const current = [{id:42,version:3,problems:[]}];
  assert.deepEqual(combinationChanges(record,current), {
    changes:["#42 由 v2 变为 v3"], blocked:["#51 已删除或移出本项目"]
  });
  assert.deepEqual(combinationChanges(record,[...current,{id:51,version:1,problems:["冲突"]}]).blocked, ["#51 冲突"]);
});
test("修改选例保留重复步骤，依赖从最近的已完成步骤提取", () => {
  assert.deepEqual(reconcileOrder([3,1,2,2],[2,3,4]),[3,2,2,4]);
  const flow = variableFlow([2,1,2,2],[
    {id:1, uses:["token"], exports:["order"]}, {id:2, uses:["order"], exports:["order"]}
  ]);
  assert.deepEqual(flow.map(f => f.dependencies),[["order 缺少上游"],["token ← 环境"],["order ← 第 2 步"],["order ← 第 3 步"]]);
});
test("选例引用保留初始顺序，拒绝混入其他项目、超期与多余成员", () => {
  const store = new Map();
  const original = Object.getOwnPropertyDescriptor(globalThis,"sessionStorage");
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{
    getItem:key=>store.get(key),setItem:(key,value)=>store.set(key,value)
  }});
  try {
    const ref = saveApiSelection(3,[51,42,51],undefined,true);
    assert.deepEqual(readApiSelection(ref,3).record.initialOrder,[51,42,51]);
    assert.deepEqual(readApiSelection(ref,3).record.caseIds,[42,51]);
    assert.ok(readApiSelection(ref,4).error);
    const key = "api-selection:" + ref;
    const data = JSON.parse(store.get(key));
    for (const patch of [{createdAt: Date.now()-7200000},{initialOrder:[]},{initialOrder:[42,51,90]},
      {initialOrder:Array(201).fill(51).concat(42)}]) {
      store.set(key,JSON.stringify({...data,...patch}));
      assert.ok(readApiSelection(ref,3).error);
    }
  } finally {
    if (original) Object.defineProperty(globalThis,"sessionStorage",original);
    else delete globalThis.sessionStorage;
  }
});
test("环境核对只能返回本项目执行页", () => {
  assert.equal(apiExecutionReturnTarget("/executions?project_id=3&retry_of=1&token=private",3),"/executions?project_id=3&retry_of=1");
  for(const path of ["//other/executions?project_id=3","/executions?project_id=4","/executions?project_id=3&"+"a".repeat(2000)])
    assert.equal(apiExecutionReturnTarget(path,3),null);
});

test("修正断言不猜旧字段，不混淆空值、字符串、数字和变量", async () => {
  const { assertionValue, assertionIssue } = await unit("apiAssertions");
  const legacy={type:"jsonpath",path:"$.value",expected:200,meta:"preserved"};
  const row={...legacy,original:legacy,text:"",large:false};
  assert.match(assertionIssue(row),/缺少预期值/);
  assert.throws(()=>assertionValue(row,3),/第 3 条断言缺少预期值/);
  for (const [text,expect] of [['null',null],['""',''],['"001"','001'],['0',0],['false',false],['{{id}}','{{id}}']]) {
    assert.deepEqual(assertionValue({...row,text},1),{type:"jsonpath",path:"$.value",expect,meta:"preserved"});
  }
  assert.equal(legacy.expected,200);
  assert.match(assertionIssue({...row,path:" ",text:"0"}),/路径/);
  assert.match(assertionIssue({...row,type:"contains",text:'"  "'}),/文本/);
  assert.match(assertionIssue({...row,type:"unknown",text:"true"}),/类型/);
});
test("状态码和 Schema 按原生执行规则预检查，保留大结构和整值占位符", async () => {
  const {assertionValue, assertionIssue} = await unit("apiAssertions");
  const row={original:{type:"status_code"},type:"status_code",large:false};
  for (const text of ['99','600','"200"','2.5','[200,false]','[]','"2{{n}}"'])
    assert.match(assertionIssue({...row,text}),/状态码/);
  for (const text of ['200','[100,599]','[200,"{{code}}"]','{{code}}'])
    assert.equal(assertionIssue({...row,text}),"");
  assert.match(assertionIssue({...row,text:'200',type:"status_not_in"}),/状态码/);
  assert.equal(assertionIssue({...row,text:'[200]',type:"status_not_in"}),"");
  const schema={type:"schema",expect:{description:"s".repeat(50001)}};
  assert.deepEqual(assertionValue({original:schema,type:"schema",large:true,text:""},1),schema);
  assert.equal(assertionValue({original:schema,type:"status_code",large:true,text:"201"},1).expect,201);
  assert.match(assertionIssue({original:schema,type:"contains",large:true,text:""}),/缺少预期值/);
  for (const text of ['{}','[]','null','42','{"type":']) assert.match(assertionIssue({original:schema,type:"schema",text}),/Schema/);
});
test("长顺序只允许本项目、合法的 200 步以内清单返回，不能因长度丢失步骤",()=>{
  const order=Array.from({length:200},(_,i)=>10_000_000_000+i).join(",");
  const url="/executions?project_id=3&mode=sequence&order="+order+"&selection_ref="+crypto.randomUUID();
  const target=apiExecutionReturnTarget(url,3);
  assert.ok(target);
  assert.equal(new URL(target,"http://local").searchParams.get("order"),order);
  assert.equal(apiExecutionReturnTarget(url.replace("&selection_ref",",777&selection_ref"),3),null);
  assert.equal(apiExecutionReturnTarget(url.replace("mode=sequence","mode=independent"),3),null);
});

const { editSequence } = await unit("apiCombinations");
test("顺序编排按出现位置移动或移除，原数组不变且保留其它重复项", () => {
  const ids = [7, 8, 8, 9];
  assert.deepEqual(editSequence(ids,{kind:"move",index:2,to:0},false), {ids:[8,7,8,9],index:0});
  assert.deepEqual(editSequence(ids,{kind:"move",index:1,to:3},false), {ids:[7,8,9,8],index:3});
  assert.deepEqual(editSequence(ids,{kind:"repeat",index:1},false), {ids:[7,8,8,8,9],index:2});
  assert.deepEqual(editSequence(ids,{kind:"remove",index:1},false), {ids:[7,8,9],index:1});
  assert.deepEqual(editSequence(ids,{kind:"remove",index:3},false), {ids:[7,8,8],index:2});
  assert.deepEqual(ids,[7,8,8,9]);
});
test("顺序编排拒绝越界、无效位置、空清单和超过 200 步，冻结清单不增删", () => {
  const ids=[1,2,2,3];
  for(const to of [-1,0,4,1.1,Infinity,NaN,"2",null]) assert.equal(editSequence(ids,{kind:"move",index:0,to},false),null);
  for(const index of [-1,4,1.1]) assert.equal(editSequence(ids,{kind:"remove",index},false),null);
  for(const kind of ["repeat","remove"]) assert.equal(editSequence(ids,{kind,index:1},true),null);
  assert.equal(editSequence([7],{kind:"remove",index:0},false),null);
  assert.equal(editSequence(Array(200).fill(1),{kind:"repeat",index:0},false),null);
  assert.equal(editSequence([0,1],{kind:"remove",index:0},false),null);
  assert.equal(editSequence([],{kind:"repeat",index:0},false),null);
  assert.equal(editSequence(ids,{kind:"move",index:1,to:2},false),null);
  const long=Array.from({length:200},(_,i)=>i+1);
  const moved=editSequence(long,{kind:"move",index:199,to:0},true);
  assert.deepEqual(moved.ids,[200,...long.slice(0,-1)]);
});

const { requestDraft, requestChange, fieldText, fieldType } = await unit("apiRequestEditor");
const storedRequest = {
  method:"POST", path:"/orders/59", path_template:"/orders/{id}",
  path_params:{id:{value:"59",required:true,description:"订单编号"}},
  query:{code:"123",visible:"false",filters:'{"zone":1}',fallback:"null",sample:0,enabled:true},
  headers:{"X-Count":"1"}, body:'{"ticket":false}',
  variables:[{name:"code",value:"0"},{name:"legacy",type:"random_int",sensitive:false}],
  extract:[{name:"receipt",path:"$.id"}],custom:{keep:true}
};
function requestUpdate(source,update) {
  const initial=requestDraft(source);
  const draft=structuredClone(initial);
  update(draft);
  return requestChange(source,initial,draft);
}
test("只改请求头不转换参数、原始文本、旧变量或省略的字段",()=>{
  const original=structuredClone(storedRequest);
  const next=requestUpdate(original,d=>{d.groups[2].rows[0].value="false";});
  assert.deepEqual(next,{...storedRequest,headers:{"X-Count":"false"}});
  assert.deepEqual(original,storedRequest);
  assert.equal(requestUpdate(original,()=>{}),undefined);
  const minimal={path:"/orders/{{id}}",method:"GET"};
  assert.deepEqual(requestUpdate(minimal,d=>d.groups[2].rows.push({name:"X-Mode",value:"test"})),
    {...minimal,headers:{"X-Mode":"test"}});
});
test("字符串与同形 JSON 分开显示，改一个值保留同组其它成员",()=>{
  for(const str of ["123","0","true","false","null","[]","{}",'"value"',""]) {
    assert.equal(fieldText(str),JSON.stringify(str));
    assert.equal(fieldType(fieldText(str)),"文本");
  }
  assert.equal(fieldText("{{order_id}}"),"{{order_id}}");
  assert.equal(fieldType("false"),"布尔");
  assert.equal(fieldType("0"),"数字");
  assert.equal(fieldType("null"),"空值");
  assert.equal(fieldType("{{order_id}}"),"变量");
  const next=requestUpdate(storedRequest,d=>{d.groups[1].rows[1].value="false";});
  assert.deepEqual(next,{...storedRequest,query:{...storedRequest.query,visible:false}});
  const numeric=requestUpdate(storedRequest,d=>{d.variables[0].valueText="0";});
  assert.equal(numeric.variables[0].value,0);
  assert.deepEqual(numeric.variables[1],storedRequest.variables[1]);
  assert.equal(requestUpdate(storedRequest,d=>{d.groups[1].rows[1].value='"false"';}),undefined);
});
test("路径参数修改按段编码并保留说明，原始文本和 JSON 只按用户选择转换",()=>{
  const path=requestUpdate(storedRequest,d=>{d.groups[0].rows[0].value="A/B?C#D";});
  assert.deepEqual(path.path_params.id,{...storedRequest.path_params.id,value:"A/B?C#D"});
  assert.equal(path.path,"/orders/A%2FB%3FC%23D");
  assert.equal(requestDraft(storedRequest).bodyMode,"text");
  assert.deepEqual(requestUpdate(storedRequest,d=>{d.bodyMode="json";}).body,{ticket:false});
  assert.equal(requestUpdate(storedRequest,d=>{d.body='{"ticket":true}';}).body,'{"ticket":true}');
  assert.throws(()=>requestUpdate(storedRequest,d=>{d.bodyMode="json";d.body="{";}),/请求体.*JSON/);
  const old={method:"POST",path:"/save",body:{id:"A"}};
  assert.equal(requestUpdate(old,d=>{d.body="";}).body,null);
});
test("请求编辑拦截重复参数、超大整数舍入和不完整的变量范围",()=>{
  assert.throws(()=>requestUpdate(storedRequest,d=>d.groups[2].rows.push({name:"x-count",value:"2"})),/重复/);
  assert.throws(()=>requestUpdate(storedRequest,d=>{d.variables[0].valueText="null";}),/第 1 个变量/);
  assert.throws(()=>requestUpdate(storedRequest,d=>{d.variables[1].min=9;d.variables[1].max=1;}),/第 2 个变量/);
  assert.throws(()=>requestUpdate(storedRequest,d=>{d.groups[1].rows[0].value="9007199254740993";}),/整数/);
  assert.throws(()=>requestUpdate(storedRequest,d=>{d.bodyMode="json";d.body='{"id":9007199254740993}';}),/整数/);
  assert.equal(requestUpdate(storedRequest,d=>{d.groups[1].rows[0].value='"9007199254740993"';}).query.code,"9007199254740993");
});

test("最外层 JSON 字符串保存再打开仍是 JSON，同形文本不会混淆",()=>{
  for (const text of ["false", "", "{}", " null ", '双引号 " 和\n换行', "{{project_id}}"]) {
    const draft=requestUpdate({method:"POST",path:"/save",body:text},d=>{
      d.bodyMode="json";d.body=JSON.stringify(text);
    });
    assert.deepEqual(draft,{method:"POST",path:"/save",body:text,body_format:"json"});
    assert.equal(requestDraft(draft).bodyMode,"json");
    assert.equal(requestDraft(draft).body,JSON.stringify(text));
    assert.equal(requestUpdate(draft,d=>{d.groups[2].rows.push({name:"X-Check",value:"x"});}).body_format,"json");
    const raw=requestUpdate(draft,d=>{d.bodyMode="text";d.body=text;});
    assert.deepEqual(raw,{method:"POST",path:"/save",body:text});
    assert.equal(requestDraft(raw).bodyMode,"text");
    assert.equal(requestDraft(raw).body,text);
    for(const json of ["null","true","0","[]",'{"x":"false"}']) {
      const again=requestUpdate(draft,d=>{d.body=json;});
      assert.deepEqual(again,{method:"POST",path:"/save",body:JSON.parse(json)});
    }
  }
});

test("JSON 请求体的重复字段必须先修正，原始文本不被重写",async()=>{
  const {inspectJsonBody}=await unit("apiRequestEditor");
  const source={method:"POST",path:"/save",body:{}};
  for(const body of ['{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"o":[{"a":1,"a":false}]}',
    '{"":null, "":false}', '{"foo\\"bar":1,"foo\\"bar":2}', '{"a": {"value":1}, "a":0}']){
    assert.throws(()=>requestUpdate(source,d=>{d.body=body;}),/重复字段/);
    assert.deepEqual(requestUpdate(source,d=>{d.bodyMode="text";d.body=body;}),{...source,body});
  }
  for(const body of ['{"a":[{"a":1},{"a":2}]}','{"foo":"{\\\"text\\\":2}","bar":"}"}',
    '{"a":1,"A":2}', '{"a":{},"a ":1}', '{"__proto__":false}', '["a","a"]']){
    assert.deepEqual(requestUpdate(source,d=>{d.body=body;}).body,JSON.parse(body));
  }
  const text='{\n"sample": 1,\n"sample": 2\n}';
  const check=inspectJsonBody(text);
  assert.equal(check.offset,text.lastIndexOf('"sample"'));
  assert.match(check.error,/第 3 行.*重复字段/);
  assert.doesNotMatch(check.error,/sample/);
  assert.doesNotMatch(inspectJsonBody('{"private":X}').error,/private/);
  assert.match(inspectJsonBody('{"n":9007199254740993}').error,/整数/);
  assert.equal(inspectJsonBody('   ').value,null);
});
