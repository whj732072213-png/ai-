import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const {outputText} = ts.transpileModule(await readFile(new URL("../src/utils/worksheet.ts", import.meta.url), "utf8"),
  {compilerOptions:{module: ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}});
const {ensureSafeText,evidenceByItem,mergeDesigns,sourceText,preparationNote, validateSheet, reuse, manualNote, example,
  unverifiedBreakdown, recordIssues, validCollection} = await import("data:text/javascript;base64,"+Buffer.from(outputText).toString("base64"));
test("核验单分批汇总逐页校验数量、版本、来源编号和顺序",()=>{
  const item=id=>({label:"检查"+id,expected:"保留输入",origin:{kind:"case",id,revision:1,position:1,token:"9".repeat(64)}});
  const snapshot="a".repeat(64);
  const cases={approved:52,total:54};
  const b={total:52,pages:2,number:2,excluded:2,start:51,end:52,snapshot,items:[item(51),item(52)]};
  assert.equal(validCollection(b,cases,item(33).origin,2,snapshot),true);
  for(const change of [{items:[item(51)]},{total:54},{pages:1},{number:1},{excluded:0},{end:53},{start:50},
    {items:[item(51),item(51)]},{items:[item(52),item(51)]},{items:[item(51),item(0)]},
    {snapshot:"b".repeat(64)},{snapshot:undefined},{items:[null,item(52)]},{items:[{},item(52)]}]){
    assert.equal(validCollection({...b,...change},cases,item(33).origin,2,snapshot),false);
  }
  const small={...b,total:2,pages:1,number:1,start:1,end:2,items:[item(52),item(51)]};
  assert.equal(validCollection(small,{total:4,approved:2},item(52).origin,1),true);
  assert.equal(validCollection(small,{total:4,approved:2},item(51).origin,1),false);
});
function sheet() {
  const event = {status:"passed",reviewer:"甲",actual:"已保存",evidence:"T-1",created_at:"2026-12-27T10:01:00"};
  return {...example("contract"),id:16,revision:3,project_id:2,created_at:"2026-12-27T10:00:00",
    build:"rc1",environment:"A",owner:"甲",release_authorized:false,
    items:example("contract").items.map((r,i)=>({...r,id:i+1,status:i===2?"missing":"passed"})),
    events:[{...event,item_id:1},{...event,item_id:2,evidence:"T-2"}],
    summary:{total:3,passed:2,failed:0,missing:1,review:0},cleanup_status:"pending"};
}
test("受阻计入未验证，首次失败和清理记录不会混入",()=>{
  const r=sheet();
  assert.deepEqual(unverifiedBreakdown(r),{blocked:0,untested:1});
  r.events.push({...r.events[0],item_id:3,status:"blocked"});
  r.events.push({...r.events[0],item_id:null,status:"done"});
  assert.deepEqual(unverifiedBreakdown(r),{blocked:1,untested:0});
  assert.match(manualNote(r),/未做 0.*受阻 1/);
  r.events.push({...r.events[0],item_id:2,status:"failed"},{...r.events[0],item_id:2,status:"blocked"});
  r.items[1].status="failed";
  assert.deepEqual(unverifiedBreakdown(r),{blocked:1,untested:0});
  r.events.push({...r.events[0],item_id:3,status:"passed"});
  r.items[2].status="passed";
  assert.deepEqual(unverifiedBreakdown(r),{blocked:0,untested:0});
});
test("追加前精确指出缺少的记录与证据格式",()=>{
  const data={item_id:1,status:"blocked",actual:"缺样本",reviewer:"甲",evidence:"截图-A1"};
  assert.deepEqual(recordIssues(data,true),[]);
  assert.deepEqual(recordIssues({...data,evidence:"  "},true),["填写证据代号"]);
  assert.match(recordIssues({...data,evidence:"截图 A"},true).join(""),/证据代号/);
  assert.match(recordIssues({...data,evidence:"截图 A"},true).join(""),/修正/);
  assert.ok(recordIssues({...data,evidence:"A".repeat(81)},true).length);
  assert.deepEqual(recordIssues({...data,evidence:" A-2_截图 "},true),[]);
  assert.equal(recordIssues({...data,status:undefined,reviewer:" ",actual:""},false).length,4);
  assert.deepEqual(recordIssues({...data,item_id:null,status:"not_needed"},true),[]);
});
test("合同验收按行为计数，导出能看到漏测与清理，旧单只复用设计",()=>{
  const row=sheet();
  assert.equal(validateSheet(row,2,16),"");
  const note=manualNote(row);
  assert.match(note,/2\/3/);assert.match(note,/未验证/);assert.match(note,/待清理|待确认/);assert.match(note,/T-2/);
  const draft=reuse(row);
  assert.equal(draft.build,""); assert.equal(draft.environment,"");assert.equal(draft.owner,"");
  assert.equal(draft.events,undefined);assert.equal(draft.items[0].status,undefined);
  draft.items[0].expected="changed";assert.notEqual(row.items[0].expected,"changed");
});
for (const [label,edit] of [
  ["错误项目",s=>s.project_id=8],["错误单号",s=>s.id++],["多计通过",s=>s.summary.passed++],
  ["错行",s=>s.events[1].item_id=1],["缺事件",s=>s.events.pop()],["跳过清理",s=>s.cleanup_status="done"],
  ["矛盾预期",s=>s.items[1].status="review"],["伪造发布授权",s=>s.release_authorized=true],
  ["空证据",s=>s.events[0].evidence=""],["空身份",s=>s.items[0].label=""],["未知状态",s=>s.events[0].status="ok"]
]) test(label,()=>{const row=sheet();edit(row);assert.ok(validateSheet(row,2,16))});
test("复跑不覆盖首败，清理后再执行需重核清理",()=>{
  const row=sheet();
  row.events.unshift({...row.events[0],status:"failed",actual:"未保存"});
  row.revision++;
  assert.ok(validateSheet(row,2));
  row.items[0].status="review";row.summary.passed--;row.summary.review++;
  assert.equal(validateSheet(row,2),"");
  row.events.push({...row.events[0],item_id:null,status:"done"});row.cleanup_status="done";row.revision++;
  assert.equal(validateSheet(row,2),"");
  row.events.push({...row.events[2]});row.revision++;
  assert.ok(validateSheet(row,2));row.cleanup_status="pending";
  assert.equal(validateSheet(row,2),"");
});

test("提测前只写一项行为即可取得准备稿，空预期留给评审，不复制实测和责任人",()=>{
  const d=example();d.items[0].label="检查延迟回执";
  const note=preparationNote(d);
  assert.match(note,/延迟回执/); assert.match(note,/预期待确认/); assert.match(note,/未执行/);
  assert.doesNotMatch(preparationNote(sheet()),/T-1|rc1|人工通过/);
  assert.throws(()=>preparationNote(example()));
});
for (const raw of ["token=hidden","https://example.org","手机号：13800000000","Bearer abc"]) {
  test("准备稿拒绝敏感输入 "+raw.split(/[:=： ]/)[0],()=>{
    const d=example("ticket"); d.items[0].expected=raw;assert.throws(()=>preparationNote(d));
  });
}

async function utilityUrl(name, dependency="") {
  const source=await readFile(new URL("../src/utils/"+name+".ts",import.meta.url),"utf8");
  const js=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
  return "data:text/javascript;base64,"+Buffer.from(js.replace('"./preparationActions"',JSON.stringify(dependency))).toString("base64");
}
const notes=await import(await utilityUrl("reviewNote",await utilityUrl("preparationActions")));

test("复制未拆解项保留补写参考与原文，不带入已确认预期",()=>{
  const guide={sample:"文件甲和乙",steps:["只改变一行","独立回查记录"],question:"如何核对原始行号？"};
  const text=notes.actionNote({group:"gap",line:3,basis:"导入出错显示原行号",outcome:"不应采用的判定",guide});
  for(const word of ["第 3 行","导入出错显示原行号","补写参考",guide.sample,...guide.steps,guide.question]) {
    assert(text.includes(word),word);
  }
  assert.doesNotMatch(text,/本项判定|不应采用|已通过/);
});
const prepared={mode:"revision",id:21,project_id:7,title:"入职日期校验",text:"本版原文",notice:"场景仅抽样",
  source:{id:18,title:"入职",document_name:"人资摘录"},analysis:{rules:["按日期校验"],context:[],unclear:[]},
  changes:{added:["晚于"],removed:["不早于"],kept:[],impact:"仅比较单条"},
  sheet:{questions:[{question:"哪些岗位？",answer:"待核对的答复"}],checks:"核对日期提示",
    scenarios:[{label:"等值",expected:"查登记结果",status:"passed"}],preparation:"隔离账号",cleanup:"恢复初态"}};
test("准备单按编辑顺序列出漏填项，答复可留空，删除后重新编号",()=>{
  const d=structuredClone(prepared);
  d.sheet.questions[0].answer="";
  assert.deepEqual(notes.missingDraftFields(d),[]);
  d.title=" \t";
  d.sheet.questions.push({question:"　",answer:"待回复"});
  d.sheet.scenarios.splice(0,0,{label:"",expected:"\n"});
  d.sheet.cleanup=d.sheet.checks=d.sheet.preparation="";
  assert.deepEqual(notes.missingDraftFields(d),
    ["需求标题","问题 2","场景 1","观察方式 1","数据准备","清理与回查","开发自测清单"]);
  d.sheet.questions.splice(0,1);
  d.sheet.scenarios.splice(0,1);
  assert.deepEqual(notes.missingDraftFields(d),["需求标题","问题 1","数据准备","清理与回查","开发自测清单"]);
});

test("评审复制只带所选部分，全文保留差异、答复、抽样提示和原文",()=>{
  const full=notes.reviewNote(prepared,"人资","全文");
  for(const word of ["入职日期校验","本版原文","场景仅抽样","不早于","待核对的答复","编号 18","核对日期提示","恢复初态"])assert(full.includes(word));
  assert(!notes.reviewNote(prepared,"人资","问题").includes("核对日期提示"));
  assert(!notes.reviewNote(prepared,"人资","自测").includes("待核对的答复"));
});

test("只有单一字段、相同来源、未被修改的一整组检查才展示对照，不按结果倒推条件",()=>{
  const basis="订单数量必须为1至6的整数，含首尾，否则禁止提交";
  const rows=["0","1","6","7"].map((v,i)=>({
    basis,title:"数量 "+v,data:{核对项:"订单数量",输入:v,区间下限:1,区间上限:6},
    line:1,setup:"准备订单",steps:["填写数量","回查记录"],outcome:i===0||i===3?"禁止提交":"符合数量要求",question:"",exploratory:false,
  }));
  const scenarios=rows.map(r=>({label:r.title,expected:"演练输入　"+JSON.stringify(r.data)+"\n1. 填写数量\n2. 回查记录\n本项判定　"+r.outcome}));
  const preview={eligible:1,pending:0,planned:4,exploratory:0,unmapped:0,truncated:false,rows,gaps:[]};
  const d={text:basis+"。",sheet:{scenarios},action_preview:preview};
  const matrix=notes.compareScenarios(d);
  assert.equal(matrix.field,"订单数量");
  assert.deepEqual(matrix.rows.map(x=>x.value),["0","1","6","7"]);
  assert.deepEqual(matrix.rows.map(x=>x.outcome),rows.map(x=>x.outcome));
  for(const changed of [
    {...d,id:17}, {...d,sheet:{scenarios:scenarios.slice(1)}}, {...d,text:d.text+d.text},
    {...d,action_preview:{...preview,truncated:true,planned:22}},
    {...d,action_preview:{...preview,pending:1}},
    {...d,sheet:{scenarios:[...scenarios.slice(0,3),{...scenarios[3],expected:"已经改写"}]}},
  ]) assert.equal(notes.compareScenarios(changed),undefined);
});

test("评审会上直接核对条件和判定，保留原文、精度、空值，复制不改变核验单",()=>{
  const basis="报销金额超过500元时需经理审批，否则无需经理审批";
  const data={输入值:{报销金额:"500.00",备注:"  ",附件:null},条件核对:[
    {字段:"报销金额",比较:">",条件值:"500",单位:"元",满足:false}],组合方式:"全部满足",命中条件:false};
  const row={basis,title:"金额等于上限",data,line:2,setup:"使用隔离申请",steps:["输入金额","回查记录"],
    outcome:"无需经理审批",question:"",exploratory:false};
  const expected='演练输入　'+JSON.stringify(data)+'\n1. 输入金额\n2. 回查记录\n本项判定　无需经理审批';
  const item={label:row.title,expected};
  const d={...prepared,mode:"new",id:undefined,text:"说明：\r\n"+basis+"。",source:undefined,
    changes:undefined,notice:"",analysis:{rules:[basis]},sheet:{...prepared.sheet,questions:[],scenarios:[item]},
    action_preview:{eligible:1,pending:0,planned:1,exploratory:0,unmapped:0,truncated:false,rows:[row],gaps:[]}};
  const initial=JSON.stringify(d),full=notes.reviewNote(d,"人资","全文");
  for(const text of ["原文第 2 行",'报销金额 = "500.00"','备注 = "  "',"附件 = null",
      "报销金额 > 500 元","不满足","命中条件　否","本项判定　无需经理审批","尚未执行"])
    assert.ok(full.includes(text),text);
  assert.doesNotMatch(full,/待澄清问题与答复|演练输入\s*\{/);
  assert.equal(JSON.stringify(d),initial);
  assert.equal(notes.handoff(d).items[0].expected,expected);
  const matched=notes.reviewScenario(d,item);
  const original=JSON.stringify(d);
  const note=notes.actionNote({...row,group:"planned"});
  assert.match(note,/原文推演.*未执行[\s\S]+金额等于上限[\s\S]+原文第 2 行.*报销金额/);
  assert.match(note,/使用隔离申请[\s\S]+500\.00[\s\S]+附件 = null[\s\S]+2\. 回查记录[\s\S]+本项判定.*无需经理审批/);
  assert.doesNotMatch(note,/待确认/);
  const pending=notes.actionNote({...row,group:"explore",exploratory:true,outcome:"",question:"金额上限？"});
  assert.match(pending,/待确认.*金额上限？/);
  assert.doesNotMatch(pending,/本项判定/);
  const gap=notes.actionNote({...row,group:"gap",basis:"审批规则另见附表"});
  assert.match(gap,/未拆解[\s\S]+原文第 2 行/);
  assert.doesNotMatch(gap,/本项判定|无需经理审批|500\.00/);
  assert.equal(JSON.stringify(d),original);
  assert.equal(matched.line,2);
  assert.equal(matched.outcome,"无需经理审批");
  assert.deepEqual(matched.inputs.map(([k,v])=>[k,v]),[
    ["演练输入",'报销金额 = "500.00"，备注 = "  "，附件 = null'],
    ["条件核对","报销金额 > 500 元 → 不满足"],["组合方式",'"全部满足"'],["命中条件","否"],
  ]);
  assert.equal(notes.reviewScenario({...d,sheet:{...d.sheet,scenarios:[item,{...item}]}},item),undefined);
  for(const bad of [null,[],[null],[{...row,steps:null}],[{...row,exploratory:true}],[{...row,outcome:""}]]) {
    const invalid={...d,action_preview:{...d.action_preview,rows:bad}};
    assert.equal(notes.reviewScenario(invalid,item),undefined);
    assert.ok(notes.reviewNote(invalid,"人资","全文").includes(expected.split("\n")[0]));
  }
  assert.equal(notes.reviewScenario({...d,id:91},item),undefined);
  assert.equal(notes.reviewScenario({...d,text:d.text+"\n"+basis},item),undefined);
  assert.equal(notes.reviewScenario(d,{...item,expected:expected.replace("500.00","333.00")}),undefined);
  assert.equal(notes.reviewScenario(d,{...item,expected:expected.replace("回查记录","查看记录")}),undefined);
  assert.equal(JSON.stringify(d),initial);
  assert.ok(notes.reviewNote(d,"人资","问题").includes("暂无"));
  assert.doesNotMatch(notes.reviewNote(d,"人资","问题"),/500\.00/);
  for(const changed of [
    {...d, text:"已替换原文"}, {...d,id:12}, {...d,action_preview:undefined},
    {...d,action_preview:{...d.action_preview,rows:[row,row]}},
    {...d,action_preview:{...d.action_preview,rows:[{...row,line:1}]}},
  ]) assert.doesNotMatch(notes.reviewNote(changed,"人资","全文"),/原文第 2 行|原文第 1 行/);
  for(const custom of [expected.replace("500.00","600.00"),expected.replace("无需经理审批","等待核对"),"原样保留\n1. 自定义"]){
    item.expected=custom;
    const out=notes.reviewNote(d,"人资","全文");
    assert.doesNotMatch(out,/原文第 2 行/);
    assert.ok(out.includes(custom));
  }
});
test("已存观察方式只按草稿展开，保留数字、标点、疑问和移交原件，不反推原文或结论",()=>{
  const data='{"输入值": {"报销金额": "500.00", "备注": "a, b: c \\"x\\"", "附件": null}, "命中条件": false}';
  const steps="\n1. 输入金额\n2. 回查记录";
  const end="\n本项判定　无需经理审批\n待确认　是否通知？";
  const expected="演练输入　"+data+steps+end;
  const item={label:"等于 500 元",expected};
  const d={...prepared,sheet:{...prepared.sheet,scenarios:[item]}};
  for(const draft of [d,{...d,read_only:"已通过"}]){
    assert.equal(notes.reviewScenario(draft,item),undefined);
    const detail=notes.savedObservation(draft,item);
    assert.deepEqual(detail.inputs,[["演练输入",'报销金额 = "500.00"，备注 = "a, b: c \\"x\\""，附件 = null'],["命中条件","否"]]);
    assert.deepEqual(detail.steps,["输入金额","回查记录"]);
    assert.equal(detail.outcome,"无需经理审批");
    assert.equal(detail.question,"是否通知？");
    assert(!("line" in detail) && !("basis" in detail));
    assert.equal(notes.handoff(draft).items[0].expected,expected);
  }
  const parsed=s=>notes.savedObservation(d,{...item,expected:s});
  assert.equal(notes.savedObservation({...d,id:undefined},item),undefined);
  assert.equal(parsed(expected.replace(data,JSON.stringify(JSON.parse(data)))).outcome,"无需经理审批");
  assert.equal(parsed("演练输入　"+data+steps+"\n待确认　保留几位？").outcome,"");
  for(const bad of [
    ...["{}","null","[]","123","{","{\"a\":1,\"a\":2}",'{"a":9007199254740993}','{"a":1.00}'].map(raw=>expected.replace(data,raw)),
    expected.replace("2. ","3. "),expected.replace("输入金额"," "),expected.replace(steps,"\n1. 只有一步"),
    expected.replace(end,""),expected.replace("是否通知？"," "),expected+"\n我补充的文字","自己写的观察",
  ]) assert.equal(parsed(bad),undefined,bad);
});
test("准备单移交只取设计，原始观察、答复及构建信息不串入核验单",()=>{
  const d=notes.handoff({...prepared,environment:"旧环境",owner:"历史操作人",build:"旧构建"});
  assert.equal(d.items[0].expected,"查登记结果");
  assert.deepEqual([d.environment,d.build,d.owner],["","",""]);
  assert(!JSON.stringify(d).includes("passed") && !JSON.stringify(d).includes("答复"));
  d.items[0].label="修改核验单";
  assert.equal(prepared.sheet.scenarios[0].label,"等值");
});
test("差异标记不改写原句，无法配对时不显示局部标记",()=>{
  const a="入职日期晚于确认日期";
  const h=notes.highlight(a,["入职日期不早于确认日期"]);
  assert(h.change.includes("晚") && h.before+h.change+h.after===a);
  assert(!notes.highlight(a,["另一个业务"]).change);
});

test("挑选设计保留手填，阻止跨版本重复、同名与超限",()=>{
  const origin={id:13,kind:"worksheet",position:2,revision:3};
  const manual={label:"A",expected:"手填"};
  const one={label:"期票",expected:"核销",origin};
  assert.deepEqual(mergeDesigns([manual,{label:"",expected:""}],[one]).items,[manual,one]);
  assert.ok(mergeDesigns([manual],[{...one,label:"ａ "}]).error);
  assert.ok(mergeDesigns([one],[{...one,label:"改名",origin:{...origin,revision:4}}]).error);
  assert.ok(mergeDesigns(Array(50).fill(manual),[one]).error);
  assert.match(sourceText({...origin,edited:true}),/核验单编号 13.*第 3 版.*第 2 项.*已改写/);
});

test("准备单场景删改后仍追溯原项次，新增手填不冒充引用",()=>{
  const old={...prepared,revision:3,edit_token:"a".repeat(64),sheet:{...prepared.sheet,
    scenarios:[{label:"早于",expected:"拒绝"},{label:"等于",expected:"接受"}]}};
  const draft={...old,sheet:{...old.sheet,scenarios:[{label:"等于",expected:"另核对入职档案"},{label:"手工新增",expected:"自定义"}]}};
  const items=notes.handoff(draft,old).items;
  assert.equal(items[0].origin.position,2);assert.equal(items[1].origin,undefined);
});

function record(item_id,status,evidence,actual=evidence) {
  return {item_id,status,evidence,actual,created_at:"2026-12-28T01:01:01",reviewer:"乙"};
}
test("受阻和从未执行都计未验证，仅在受阻项提示最新原因，后续通过后清掉提示",()=>{
  const row=sheet();
  assert.equal(evidenceByItem(row.events).size,0);
  row.events.push(record(3,"blocked","B-1"),record(3,"blocked","B-2","预览不可用"));
  row.revision+=2;
  assert.equal(validateSheet(row,2),"");
  const attention=evidenceByItem(row.events);
  assert.deepEqual([...attention.keys()],[3]);
  assert.deepEqual(attention.get(3).map(({label,event})=>[label,event.actual]),[["最近受阻","预览不可用"]]);
  const [intro,history]=manualNote(row).split("历次记录");
  assert.match(intro,/结算预览 · 未验证.*最近受阻 · B-2/);
  assert.doesNotMatch(intro,/B-1/);
  assert.match(history,/B-1/);
  assert.equal(evidenceByItem([...row.events,record(3,"passed","B-3")]).size,0);
});
test("同秒同代号仍按追加次序保留首次失败和最近一次实测，不串入其他行为或清理",()=>{
  const events=[record(3,"failed","复用","初次异常"),record(2,"blocked","待机"),record(null,"failed","清理异常")];
  const marks=()=>evidenceByItem(events).get(3).map(({label,event})=>[label,event.actual]);
  const first=["首次失败","初次异常"];
  assert.deepEqual(marks(),[first]);
  for(const [status,label] of [["failed","再次失败"],["passed","复测通过"],["blocked","最近受阻"]]){
    events.push(record(3,status,"复用","后续"+status),record(null,"done","回收完成"));
    assert.deepEqual(marks(),[first,[label,"后续"+status]]);
  }
});
test("复测通过仍须复核，导出对照两份证据，复用设计或导出准备稿均不携带实测",()=>{
  const row=sheet();
  row.events.push(record(3,"failed","回查-A"),record(3,"passed","回查-B"));
  row.revision+=2;
  row.items[2].status="review";row.summary.review=1;row.summary.missing=0;
  assert.equal(validateSheet(row,2),"");
  assert.match(manualNote(row).split("历次记录")[0],/复测待复核.*首次失败 · 回查-A.*复测通过 · 回查-B/);
  assert.doesNotMatch(preparationNote(reuse(row)),/回查-[AB]|首次失败|复测通过/);
});

const impactCode=ts.transpileModule(await readFile(new URL("../src/utils/impactChoice.ts",import.meta.url),"utf8"),
  {compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
const choices=await import("data:text/javascript;base64,"+Buffer.from(impactCode).toString("base64"));
test("答复改口或重复后，复制内容停止引用旧结论和自测",()=>{
  const d=structuredClone(prepared);
  d.review_notes=[{...d.sheet.questions[0],current:true,rule:"旧口径",check:"旧自测",items:[]}];
  assert.match(notes.reviewNote(d,"人资","全文"),/旧口径/);
  assert.match(notes.reviewNote(d,"人资","自测"),/旧自测/);
  d.sheet.questions.push({...d.sheet.questions[0]});
  assert.doesNotMatch(notes.reviewNote(d,"人资","全文"),/旧口径/);
  d.sheet.questions.pop();
  d.sheet.questions[0].answer="新的说法";
  const content=notes.reviewNote(d,"人资","全文");
  assert.match(content,/依据已变化/);
  assert.doesNotMatch(content,/旧口径|旧自测/);
});
test("预演须匹配当前项目、问题、版本和唯一条目",()=>{
  const d={...prepared,edit_token:"v1",revision:1};
  const v={id:21,project_id:7,edit_token:"v1",revision:1,focus:2,token:"scope",rows:[{key:"case:19"}]};
  assert(choices.matchesDraft(v,d,2));
  for(const patch of [{id:19},{project_id:4},{focus:1},{edit_token:"v2"},{revision:2},{token:""},{rows:[...v.rows,...v.rows]}])
    assert(!choices.matchesDraft({...v,...patch},d,2));
});
test("修改建议只带设计。真实用例写入、停用理由必须由人选择",()=>{
  const sample={key:"case:4",label:"票据",proposed:"按票核对",expected:"原预期",can_edit_case:true};
  assert.deepEqual(choices.selectImpact(sample,"edit"),{key:"case:4",action:"edit",label:"票据",expected:"按票核对"});
  assert.deepEqual(choices.selectImpact(sample,"keep"),{key:"case:4",action:"keep"});
  assert.match(choices.validation([choices.selectImpact(sample,"retire")]),/停用原因/);
  assert.match(choices.validation([{action:"edit",expected:"   "}]),/补全/);
  assert.equal(choices.validation([choices.selectImpact(sample,"edit")]),"");
});
test("同一样本保留新旧两个口径和等值待确认，单独复制问题不带用例",()=>{
  const d=structuredClone(prepared);
  d.changes={added:[],removed:[],kept:[],impact:"补充不删除",comparisons:[
    {old:"原条件",new:"新条件",samples:[
      {input:"180 秒",old:"时限内",new:"超时",changed:true},
      {input:"120 秒",old:"时限内",new:"等值待确认",changed:false}
    ]}
  ]};
  assert.match(notes.reviewNote(d,"订单","全文"),/180 秒.*时限内.*超时/);
  assert.match(notes.reviewNote(d,"订单","全文"),/120 秒.*等值待确认/);
  assert.doesNotMatch(notes.reviewNote(d,"订单","问题"),/180 秒/);
});
test("一键选择仅含明确沿用、未处理、未手选的条目；改写带新标题",()=>{
  const items=[{key:"a",action:"keep"},{key:"b",action:"keep",adopted:"keep"},
    {key:"c",action:"edit",label:"旧",proposed_label:"新",proposed:"旧值变化"},{key:"d",action:"keep"},
    {key:"e",action:"retire"}];
  assert.deepEqual(choices.availableKeeps(items,{d:{action:"retire"}}),[{key:"a",action:"keep"}]);
  assert.deepEqual(choices.selectImpact(items[2],"edit"),{key:"c",action:"edit",label:"新",expected:"旧值变化"});
});

const fixturesCode=ts.transpileModule(await readFile(new URL("../src/utils/fixture.ts",import.meta.url),"utf8"),
  {compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2020}}).outputText;
const lab=await import("data:text/javascript;base64,"+Buffer.from(fixturesCode).toString("base64"));
test("样本回包必须与项目、来源和本批对应。隐藏的过期样本不能导出",()=>{
  const b={project_id:2,id:10,preparation_id:20,revision:1,status:"ready",count:1,verified:true,
    rows:[{id:"LAB-10-1",fields:{state:"有效"}}],token:"f".repeat(64),source_current:true,can_use:true};
  assert(lab.validBatch(b,2,10,20));
  for(const patch of [{id:1},{project_id:1},{preparation_id:0},{token:""},{count:2},{rows:[{id:"LAB-3-1"}]},
    {source_current:false},{verified:false},{status:"stopped"}])assert(!lab.validBatch({...b,...patch},2,10,20));
  assert(lab.validBatch({...b,source_current:false,rows:[],can_use:false},2,10,20));
  const data={schema:"atp-fixtures/v1",synthetic:true,batch_id:10,project_id:2,revision:1,preparation_id:20,
    rows:b.rows,status:b.status,recipe:"ticket"};
  assert(lab.matchesData({...b,recipe:"ticket"},data));
  for(const patch of [{batch_id:1},{schema:"x"},{synthetic:false},{project_id:1},{revision:2},{rows:[]},{secret:"bad"}])
    assert(!lab.matchesData({...b,recipe:"ticket"},{...data,...patch}));
  assert(!lab.matchesData({...b,recipe:"ticket",status:"interrupted"},data));
});
test("中断不直接重放，已清理、独占和未核实批次不显示普通写入入口",()=>{
  const item={verified:true,status:"ready",can_use:true,count:3};
  assert(lab.available(item).includes("exercise"));
  assert(!lab.available({...item,status:"interrupted"}).includes("exercise"));
  assert(lab.available({...item,status:"changed"}).includes("restore"));
  assert.deepEqual(lab.available({...item,can_use:false}),["cleanup"]);
  for(const patch of [{status:"cleaned"},{verified:false},{exclusive:true}])
    assert.deepEqual(lab.available({...item,...patch}),[]);
});
test("自动准备命令只使用本机端口、正整数、模板代号及可公开核对的版本",()=>{
  const args=[101,345,"partial","a".repeat(16),8000];
  const shown=lab.sampleCommand(...args);
  assert(shown.includes("--project 101 --preparation 345 --recipe partial"));
  assert(shown.includes("--snapshot "+"a".repeat(16)));
  for(const [i,x] of [[0,0],[1,1.1],[2,"invalid -v"],[3,"a /tmp"],[4,99999]]){
    const a=[...args];a[i]=x;
    assert.equal(lab.sampleCommand(...a),"");
  }
});

test("准备单标题、分析与原文内的无值表头可复制，示例行不改写",()=>{
  const header="票号 | 状态 | 备注";
  const body=header+"\n--- | --- | ---\nLAB-001 | 待核对 | 示例对照行 001";
  const raw=notes.reviewNote({...prepared,title:"目标待确认 · "+header,
    analysis:{rules:[],unclear:[header,"--- | --- | ---","LAB-001 | 待核对 | 示例对照行 001"]},text:body},"订单","全文");
  assert(raw.endsWith(body));
  for(const sample of [raw,"状态 | 订单号 | 备注\n---|---|---","|票号|类型|状态|\n|:---|---|---|\n|***|单程|已退|","按票号回查"])
    assert.doesNotThrow(()=>ensureSafeText(sample));
});
test("不能把票号或订单号的内容、凭据或任意值伪装成表头",()=>{
  for(const value of ["票号 | X7700","票号|X7700","订单号 AB-3209","订单号：AB-3209","票号 = 4477","票号 | 状态 | 备注\n---|---|---\nABC-077 | 已退 | 测试",
    "状态 | 订单号 | 备注\n---|---|---\n正常 | 12001 | 备注","票号 | 状态\nX777 | 已退","状态 | 订单号 | 备注\n已退 | 8 | -",
    "票号 | 备注\n--- | ---\n*** | token=hidden","票号 | 状态 | 密码 login","票号 | 手机号 13800000000",
    "票号 | 状态 | 备注\n--- | --- | ---\nLAB-001 | 待核对 | https://example.org","票号 | 状态\n --- | ---\n 000-001 | 正常"])
    assert.throws(()=>ensureSafeText(value),/请移除/,value);
});
test("粘贴上限按与服务端一致的 Unicode 字符数，去掉首尾空白",()=>{
  for(const [value,n] of [["🚢🚢"+"测".repeat(5997),5999],[" 🎫"+"测".repeat(5999)+"\n",6000],["🚢"+"测".repeat(6000),6001]])
    assert.equal(notes.materialLength(value),n);
});
test("保存响应丢失，仅接受同项目、同原文、同依据并恰好前进一版的完整改写",()=>{
  const d={...prepared,revision:1,edit_token:"old",source_token:"v1",review_status:"needs_review"};
  const saved={...d,revision:2,edit_token:"new"};
  assert(notes.matchesSavedDraft(d,saved));
  for(const patch of [{id:22},{project_id:8},{source_id:15},{source_token:"v2"},{text:"另一原文"},
    {sheet:{...d.sheet,checks:"另一版"}},{title:"另一标题"},{revision:1},{revision:3},
    {stale:true},{read_only:"只读"},{review_status:"approved"},{edit_token:"old"},{edit_token:""}]){
    assert.equal(notes.matchesSavedDraft(d,{...saved,...patch}),false);
  }
});

test("新答复或重复问题使原采纳失效时，只清空该项旧预期，不改源稿和其余关联",()=>{
  const d={...structuredClone(prepared),revision:3,edit_token:"x"};
  const first=d.sheet.scenarios[0];
  d.sheet.scenarios.push({label:"第二条",expected:"不影响"});
  const note={...d.sheet.questions[0],current:true,revision:3,items:[{...first,action:"edit"}]};
  d.review_notes=[note];
  const saved=structuredClone(d);
  assert.equal(notes.handoff(d,saved).items[0].expected,first.expected);
  d.sheet.questions[0].answer="还没确认";
  const items=notes.handoff(d,saved).items;
  assert.equal(items[0].expected,"");
  assert.equal(items[0].origin,undefined);
  assert.equal(items[1].origin.position,2);
  assert.equal(items[1].expected,"不影响");
  assert.equal(first.expected,"查登记结果");
  d.review_notes.unshift({...note,answer:"还没确认",revision:4});
  assert.equal(notes.handoff(d,saved).items[0].expected,first.expected);
  d.sheet.questions.push({...d.sheet.questions[0]});
  assert.equal(notes.handoff(d,saved).items[0].expected,"");
  d.sheet.scenarios[0]={label:first.label,expected:"已由人工另行校正"};
  assert.equal(notes.handoff(d,saved).items[0].expected,"已由人工另行校正");
});

test("保存后按场景原文排版，不重建原文依据，不改手工内容或交接",()=>{
  const data={"退订票":"TA","保留票":["TB1","TB2"],"票款（元）":{TA:"120.00",TB1:"175.00",TB2:"230.00"}};
  const expected='演练输入　'+JSON.stringify(data)+'\n1. 只退 TA\n2. 查 TB1、TB2\n本项判定　票款 120.00 元\n待确认　整单状态？';
  const item={label:"退一张票",expected};
  const draft={...prepared,sheet:{...prepared.sheet,scenarios:[item]}};
  const row=notes.savedObservation(draft,item);
  assert.deepEqual(row.inputs,[["退订票","TA"],["保留票","TB1、TB2"],["票款（元）","TA 120.00，TB1 175.00，TB2 230.00"]]);
  assert.deepEqual(row.steps,["只退 TA","查 TB1、TB2"]);
  assert.equal(row.outcome,"票款 120.00 元");
  assert.equal(row.question,"整单状态？");
  assert.ok(!row.line && !row.setup);
  assert.equal(notes.reviewScenario(draft,item),undefined);
  assert.equal(notes.savedObservation({...draft,id:undefined},item),undefined);
  assert.equal(notes.handoff(draft).items[0].expected,expected);
  const full=notes.reviewNote(draft,"游轮","全文");
  assert.doesNotMatch(full,/原文第|演练输入\s*\{/);
  assert.match(full,/TA 120.00，TB1 175.00，TB2 230.00/);
  for (const raw of ["未按格式编辑",expected+"\n后续补充",expected.replace("2. ","4. "),
    expected.replace('{"退订票"', '{"退订票":"ZZ", "退订票"'),expected.replace("1. ",""),
    expected.replace("1. ","0. "),expected.replace('{"退订票"', '{"大数":9007199254740993,"退订票"'),
    expected.replace("2. ","2.  "),expected.replace("待确认　","本项判定　")]) {
    const custom={...item,expected:raw};
    const d={...draft,sheet:{...draft.sheet,scenarios:[custom]}};
    assert.equal(notes.savedObservation(d,custom),undefined,raw);
    assert.ok(notes.reviewNote(d,"游轮","全文").includes(raw));
  }
});

function casePreview() {
  const rules=["只退取消游客的票款","订单超时须人工确认","库存预留失败不得扣款","审批后锁定金额"];
  const build=(source,title,outcome,question="")=>({basis:rules[source],line:source<2?1:source,
    title,setup:"使用隔离数据",steps:["准备独立样本","按标识回查"],data:{操作:title},outcome,question,exploratory:!outcome});
  const rows=[
    build(0,"退甲","只退甲的 120.00 元"),
    build(0,"退乙","只退乙的 175.00 元"),
    build(0,"重复申请","","同一申请怎样识别？"),
    build(1,"推进时钟","人工确认","时限多长？"),
    build(2,"预留失败","本次未扣款"),
    build(3,"尝试修改","回查金额不变"),
  ];
  const scenarios=[0,3,4,5,1,2].map(i=>{
    const r=rows[i];
    return {label:r.title,expected:"演练输入　"+JSON.stringify(r.data)+"\n1. 准备独立样本\n2. 按标识回查"+
      (r.outcome?"\n本项判定　"+r.outcome:"")+(r.question?"\n待确认　"+r.question:"")};
  });
  return {mode:"new",text:rules[0]+"。"+rules.slice(1).join("。\r\n")+"。\n特殊订单另议。",sheet:{scenarios},
    action_preview:{eligible:5,pending:1,planned:5,exploratory:1,unmapped:1,truncated:false,rows,
      gaps:[{quote:"特殊订单另议",line:4}]}};
}

test("用例草稿按原句分组，首屏先看不同条件，跳转保留实际场景编号",()=>{
  const d=casePreview(),before=JSON.stringify(d);
  const result=notes.caseDraftGroups(d);
  assert.deepEqual(result.groups.map(g=>[g.line,g.rows.map(r=>r.number),g.limit]),[
    [1,[1,5],1],[1,[2],1],[2,[3],1],[3,[4],0],
  ]);
  assert.equal(result.groups[0].rows[1].outcome,"只退乙的 175.00 元");
  assert.equal(result.groups[1].rows[0].question,"时限多长？");
  assert.equal(result.count,5);
  assert.equal(result.more,2);
  assert.equal(result.exploratory,1);
  assert.equal(result.pending,1);
  assert.equal(result.unmapped,1);
  assert.doesNotMatch(JSON.stringify(result.groups),/重复申请/);
  assert.equal(JSON.stringify(d),before);
});

test("只汇总原样判定，改写、移除、重名和探索都不能借用旧依据",()=>{
  const d=casePreview();
  d.sheet.scenarios.splice(1,1);
  d.sheet.scenarios[0].expected=d.sheet.scenarios[0].expected.replace("120.00","100.00");
  d.sheet.scenarios.push({...d.sheet.scenarios[1]});
  const summary=notes.caseDraftGroups(d);
  assert.equal(summary.sampled,true);
  assert.equal(summary.count,2);
  assert.equal(summary.more,0);
  assert.deepEqual(summary.groups.flatMap(g=>g.rows.map(r=>r.number)).sort(),[3,4]);
  assert.doesNotMatch(JSON.stringify(summary),/120.00|人工确认|本次未扣款/);
  for (const patch of [{id:18},{mode:"revision"},{text:d.text+d.text},{action_preview:null},
    {action_preview:{...d.action_preview,rows:[null]}},{sheet:{scenarios:[d.sheet.scenarios[4]]}}])
    assert.equal(notes.caseDraftGroups({...d,...patch}),undefined);
});

test("一条原文的多种结果按原值并列，长文仅统计可点开的草稿",()=>{
  const d=casePreview();
  d.sheet.scenarios=d.sheet.scenarios.filter(s=>s.label.startsWith("退"));
  const preview=notes.caseDraftGroups({...d,action_preview:{...d.action_preview,truncated:true,planned:130}});
  assert.equal(preview.count,2);
  assert.equal(preview.sampled,true);
  assert.equal(preview.groups[0].limit,2);
  assert.deepEqual(preview.groups[0].rows.map(r=>r.title),["退甲","退乙"]);
});

test("一键复制只带当前原文下可核验的草稿，保留触发、数据、判定和附带的问题",()=>{
  const d=casePreview();
  const copied=notes.copyableCases(d);
  assert.match(copied,/5 项.*未审核.*未执行/);
  for(const row of d.action_preview.rows.filter(r=>r.outcome)){
    for(const t of [row.title,row.basis,row.outcome,row.setup,...row.steps])
      assert.ok(copied.includes(t),t);
  }
  assert.match(copied,/时限多长/);
  assert.doesNotMatch(copied,/重复申请/);
  assert.match(copied,/待确认探索 1 项/);
  d.sheet.scenarios[0].expected="人工改写";
  assert.doesNotMatch(notes.copyableCases(d),/退甲/);
  assert.equal(notes.copyableCases({...d,id:123}),"");
});

test("原文页可核对独立检查建议的步骤，编辑页不借用建议，缺少原句时不复制",()=>{
  const d=casePreview();
  d.sheet.scenarios=[{label:"同日提交对照",expected:"按日期分别比对申请次数。"}];
  assert.equal(notes.caseDraftGroups(d),undefined);
  assert.equal(notes.copyableCases(d),"");
  const view=notes.caseDraftGroups(d,true);
  assert.equal(view.count,5);
  const first=view.groups[0].rows[0];
  assert.equal(first.number,0);
  assert.deepEqual(first.detail.steps,["准备独立样本","按标识回查"]);
  const note=notes.copyableCases(d,true);
  assert.match(note,/5 项.*未审核/);
  assert.match(note,/本项判定　只退甲的 120.00 元/);
  assert.doesNotMatch(note,/重复申请|按日期分别比对/);
  assert.equal(notes.copyableCases({...d,text:d.text+d.text},true),"");
  assert.equal(notes.copyableCases({...d,id:21},true),"");
  d.sheet.scenarios=casePreview().sheet.scenarios;
  d.sheet.scenarios[0].expected="手动改写的场景";
  assert.doesNotMatch(notes.copyableCases(d,true),/只退甲的 120.00 元/);
  assert.equal(notes.caseDraftGroups(d,true).groups[0].rows[0].number,5);
});

test("原文预览的待确认清单保留问题、探索操作与未拆解原句，不把判定放入问题",()=>{
  const d=casePreview();
  d.analysis={rules:[],context:[],unclear:["特殊订单另议"]};
  d.sheet.questions=[{question:"同一申请怎样识别？",answer:""},{question:"希望核对时区吗？",answer:""}];
  d.action_preview.pending_sources=[{line:4,quote:"特殊订单另议"}];
  const before=JSON.stringify(d),issues=notes.draftQuestions(d),questionNote=notes.copyQuestions(d);
  const item=issues.find(q=>q.text==="同一申请怎样识别？");
  assert.equal(item.line,1);
  assert.deepEqual(item.steps,["准备独立样本","按标识回查"]);
  assert.equal(issues.filter(q=>q.text===item.text).length,1);
  assert.match(questionNote,/特殊订单另议/);
  assert.match(questionNote,/时限多长/);
  assert.match(questionNote,/同一申请怎样识别/);
  assert.doesNotMatch(questionNote,/本项判定|只退甲的|人工确认\s*$/);
  assert.equal(notes.copyQuestions({...d,id:9}),"");
  assert.equal(notes.copyQuestions({...d,text:"已切换原文"}),"");
  assert.equal(notes.copyQuestions({...d,mode:"revision"}),"");
  assert.equal(JSON.stringify(d),before);
});
test("按原文标题定位，不丢前后同名章节；复制选择范围只带当前章节的检查",()=>{
  const d=casePreview();
  d.text="# 费用管理\n## 需求说明\n"+d.text.replace("库存预留失败不得扣款","# 库存管理\n## 需求说明\n库存预留失败不得扣款");
  for (const r of [...d.action_preview.rows,...d.action_preview.gaps])r.line+=r.line===1?2:4;
  const summary=notes.caseDraftGroups(d,true);
  const chapters=notes.draftChapters(d,summary.groups);
  assert.deepEqual(chapters.map(c=>[c.line,c.title,c.count]),[[1,"费用管理",3],[4,"库存管理",2]]);
  const filtered=notes.filterDraft(d,summary.groups,4,"未扣款");
  assert.equal(filtered.length,1);
  assert.equal(filtered[0].rows[0].number,3);
  const note=notes.copyableCases(d,true,{line:4,query:"未扣款"});
  assert.match(note,/库存管理.*1 项/);
  assert.match(note,/本次未扣款/);
  assert.doesNotMatch(note,/退甲|回查金额不变/);
  assert.equal(notes.copyableCases(d,true,{line:42,query:""}),"");
  assert.equal(notes.copyableCases(d,true,{line:4,query:"找不到的内容"}),"");
  assert.match(notes.copyableCases(d,true),/5 项/);
});

test("保存后可按原文独立回看和复制，不用人工改写或答复冒充生成的判定",()=>{
  const initial=casePreview();
  const d={...initial,id:13,project_id:11,revision:4,edit_token:"verified",can_reuse:true,
    original_preview:initial.action_preview,action_preview:undefined};
  const expected=notes.copyableCases(initial,true);
  d.sheet.scenarios[0].expected="人工补写，不允许串入原文版";
  assert.equal(notes.caseDraftGroups(d),undefined);
  const copied=notes.copyableCases(d,true);
  assert(copied.includes("需求编号 13") && copied.includes("按原文重新生成"));
  assert(copied.endsWith(expected));
  assert(!copied.includes("人工补写"));
  assert(notes.caseDraftGroups(d,true).groups.every(g=>g.rows.every(r=>r.detail && r.number===0)));
  for(const change of [{can_reuse:false},{source_id:8},{stale:true},{mode:"supplement"},{review_status:"rejected"},
    {project_id:null},{text:"替换了原文"},{original_preview:undefined},{edit_token:""},{action_preview:initial.action_preview}])
    assert.equal(notes.copyableCases({...d,...change},true),"");
});

test("同一冲突只问一次，保留候选原文，定位依据错位时不复制",()=>{
  const first="每人每日最多领 1 张体验券",second=first.replace("1","2");
  const q="冲突待确认 · 「"+first+"」和「"+second+"」的限额有冲突，分别适用哪些范围？";
  const d={text:first+"。\n"+second,mode:"new",analysis:{rules:[],context:[],unclear:[first,second]},
    sheet:{questions:[{question:q,answer:""}]},action_preview:{eligible:0,planned:0,exploratory:0,unmapped:0,
      truncated:false,pending:2,rows:[],gaps:[],pending_sources:[0,1].map(index=>({index,section:"unclear",reason:"conflict"}))}};
  const issues=notes.draftQuestions(d);
  assert.equal(issues.length,1);
  assert.equal(issues[0].text,q);
  assert.equal(notes.copyableCases(d,true),"");
  assert.equal(notes.copyQuestions({...d,text:second}),"");
  d.action_preview.pending_sources[1].index=5;
  assert.equal(notes.copyQuestions(d),"");
});
test("只有现状风险时，复制带来源的目标问题仍不允许复制用例，换文或已填答复不再沿用",()=>{
  const text="目前通知回执丢失后重复扣费";
  const q="「"+text+"」本次希望的目标是什么？";
  const d={mode:"new",text,analysis:{rules:[],context:[text],unclear:[]},
    sheet:{questions:[{question:q,answer:""}]},action_preview:{eligible:0,planned:0,exploratory:0,unmapped:0,
      truncated:false,pending:0,rows:[],gaps:[]}};
  const issues=notes.draftQuestions(d);
  assert.deepEqual(issues.map(a=>[a.line,a.text]),[[1,q]]);
  assert.equal(notes.copyableCases(d,true),"");
  assert.equal(notes.copyQuestions({...d,text:"新原文"}),"");
  d.sheet.questions[0].answer="尚待业务方进一步确认";
  assert.equal(notes.copyQuestions(d),"");
});

test("未拆解或缺结果时可直接复制核对方法，不代填验收口径或重复提问",()=>{
  const gap="合同由两个身份复核",pending="外出申请需填写办公室、日期和用途";
  const guide={sample:"甲乙同名而人员号不同",steps:["单人点两次","两人分别操作"],question:"驳回后在哪一步停止？"};
  const form={sample:"填齐三项作对照",steps:["每次只留空一项","分别检查草稿与提交"],question:"从哪一步开始要求填写？"};
  const d={text:gap+"。\n"+pending+"。",mode:"new",analysis:{rules:[gap,pending],context:[],unclear:[]},
    action_preview:{eligible:1,planned:0,exploratory:0,pending:1,unmapped:1,truncated:false,rows:[],
      gaps:[{line:1,quote:gap,guide}],pending_sources:[{section:"rules",index:1,reason:"target"}],
      pending_guides:[{index:1,guide:form}]},
    sheet:{questions:[guide,form].map(v=>({question:v.question,answer:""}))}};
  const initial=JSON.stringify(d),questions=notes.draftQuestions(d),probe=notes.copyTrials(d);
  assert.equal(questions.length,2);
  assert.deepEqual(questions.map(q=>q.line),[1,2]);
  assert.deepEqual(questions[0].steps,[guide.sample,...guide.steps]);
  assert.match(probe,/待核对.*未执行.*不作为通过依据/);
  for(const text of [gap,pending,"原文第 1 行","原文第 2 行",guide.sample,...guide.steps,form.sample,...form.steps,form.question])
    assert(probe.includes(text),text);
  assert(!notes.copyQuestions(d).includes("单人点两次"));
  assert(!probe.includes("本项判定"));
  assert.equal(notes.copyableCases(d,true),"");
  assert.equal(JSON.stringify(d),initial);
  for (const patch of [{text:gap},{id:3},{text:d.text+"。"+gap},{read_only:true},{mode:"revision"}])
    assert.equal(notes.copyTrials({...d,...patch}),"");
  for(const patch of [{index:0},{index:-1},{guide:{...form,steps:["第一步"]}},{guide:{...form,question:"本项判定　允许"}}]){
    const changed=structuredClone(d);
    Object.assign(changed.action_preview.pending_guides[0],patch);
    assert(!notes.copyTrials(changed).includes(form.sample));
  }
  const changed=structuredClone(d);
  changed.action_preview.pending_sources[0].reason="scope";
  assert(!notes.copyTrials(changed).includes(form.sample));
});
