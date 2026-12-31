import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "playwright";
import { join } from "node:path";

const [out, base] = process.argv.slice(2);
assert(/^http:\/\/127\.0\.0\.1:\d+$/.test(base));
const health = await fetch(base+"/health", {redirect:"error",signal:AbortSignal.timeout(8000)});
assert(process.env.SETTINGS_FIXTURE && health.headers.get("X-Settings-Fixture")===process.env.SETTINGS_FIXTURE,
  "仅允许在 verify-settings-browser.py 创建的独立演练库运行");

const browser = await chromium.launch({headless:true});
const results = [], issues = [];
const widths = [320,390,1440];
const save = async () => writeFile(join(out,"results.json"), JSON.stringify({results,issues},null,2));
const photo = (p,label) => p.screenshot({path:join(out,label+"-"+p.viewportSize().width+".png"),animations:"disabled"});
const button = (area,name) => area.getByRole("button",{name,exact:true});
const press = async (area,name) => button(area,name).click();
const waitFor = (area,text) => area.getByText(text,{exact:true}).first().waitFor();
async function bounds(control, checkText=false) {
  await control.scrollIntoViewIfNeeded();
  const data = await control.evaluate(el=>{
    const r=el.getBoundingClientRect();
    const clipped=[];
    for(let parent=el.parentElement;parent;parent=parent.parentElement) {
      if(getComputedStyle(parent).overflowX==="visible")continue;
      const b=parent.getBoundingClientRect();
      if(r.left<b.left-1 || r.right>b.right+1)clipped.push(parent.tagName);
    }
    const x=r.left+r.width/2,y=r.top+r.height/2;
    return {left:Math.round(r.left),right:Math.round(r.right),width:innerWidth,
      clipped,truncated:el.scrollWidth>el.clientWidth+1,
      reachable:el.contains(document.elementFromPoint(x,y))};
  });
  assert(data.left>=-1 && data.right<=data.width+1 && !data.clipped.length && data.reachable,JSON.stringify(data));
  if(checkText)assert(!data.truncated,JSON.stringify(data));
  return [data.left,data.right];
}
async function visit(p,path) {
  await p.goto(base+path,{waitUntil:"domcontentloaded"});
  await p.locator("main > *").first().waitFor({state:"attached"});
}
const ok = (width,area,details) => {results.push({width,area,...details});console.log(width,area,"PASS");};
async function projects(p,width,state) {
  const dialog=p.locator(".el-dialog:visible").last();
  const field=name=>dialog.getByLabel(name,{exact:true}).first();
  const row=name=>p.locator(width<=760 ? "main article" : "main .el-table__row").filter({hasText:name}).first();
  const name="验收 "+width+" · 华东一组同名场景 / 退改签结算回查";
  await visit(p,"/projects");
  await row("默认项目").waitFor();
  for(const action of ["编辑","归档"])assert(await button(row("自动化测试平台"),action).isDisabled());
  await press(p,"新建项目");
  await dialog.waitFor();
  await p.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="项目名称");
  const rect={save:await bounds(button(dialog,"保存")),cancel:await bounds(button(dialog,"取消")),
    close:await bounds(dialog.locator(".el-dialog__headerbtn")),input:await bounds(field("项目名称"))};
  await field("项目名称").fill("  ");
  await press(dialog,"保存");
  await waitFor(dialog,"请填写项目名称");
  assert(await field("项目名称").evaluate(el=>el===document.activeElement));
  assert.equal(state.writes.length,0);
  await photo(p,"project-error");
  await field("项目名称").fill(name);
  await field("描述").fill("仅用合成数据");
  await field("系统地址").fill("https://example.invalid/demo");
  state.failWrite=true;
  await press(dialog,"保存");
  await dialog.getByRole("alert").filter({hasText:/已保留/}).waitFor();
  assert.equal(await field("项目名称").inputValue(),name);
  await photo(p,"project-retained");
  await press(dialog,"保存");
  await row(name).waitFor();
  assert.deepEqual(state.writes,["POST","POST"]);
  await photo(p,"project-list");
  await press(row(name),"编辑");
  await field("描述").waitFor();
  assert.equal(await field("描述").inputValue(),"仅用合成数据");
  await field("项目名称").fill("默认项目");
  await press(dialog,"保存");
  await dialog.getByText(/项目名称已存在/).first().waitFor();
  await field("项目名称").fill(name+"乙");
  await press(dialog,"保存");
  await row(name+"乙").waitFor();
  await press(row(name+"乙"),"编辑");
  await field("描述").fill("取消不会改写");
  await press(dialog,"取消");
  await dialog.waitFor({state:"hidden"});
  await press(row(name+"乙"),"归档");
  const confirm=p.locator(".el-message-box:visible");
  await confirm.getByText(/归档「/).waitFor();
  await bounds(button(confirm,"确认归档"));
  await press(confirm,"取消");
  await confirm.waitFor({state:"hidden"});
  await press(p,"新建项目");
  assert.equal(await field("项目名称").inputValue(),"");
  await press(dialog,"取消");
  assert.deepEqual(state.writes,["POST","POST","PATCH","PATCH","预演归档"]);
  const kw=p.getByLabel("按项目名搜索");
  await kw.fill("无此项目-"+width);
  await press(p,"查询");
  await waitFor(p,"没有匹配的项目");
  state.failList=true;
  await press(p,"清空筛选");
  await button(p,"重试").waitFor();
  assert.equal(await p.getByText(/暂无项目/).count(),0);
  await photo(p,"project-offline");
  await press(p,"重试");
  await row(name+"乙").waitFor();
  const list=await (await p.request.get(base+"/api/projects?size=20")).json();
  const stored=list.items.filter(x=>x.name===name+"乙");
  assert.equal(stored.length,1);
  assert.equal(stored[0].description,"仅用合成数据");
  const deep=stored[0];
  state.hideFirst=true;
  state.failLookup=true;
  await visit(p,"/projects?project_id="+deep.id);
  await button(p,"重试").waitFor();
  assert.equal(await dialog.count(),0);
  await press(p,"重试");
  await dialog.waitFor();
  assert.equal(await field("项目名称").inputValue(),deep.name);
  await press(dialog,"取消");
  state.hideFirst=false;
  const builtin=list.items.find(x=>x.is_builtin);
  assert(builtin);
  await visit(p,"/projects?project_id="+builtin.id);
  await row(builtin.name).waitFor();
  await p.waitForURL(url=>!url.searchParams.has("project_id"));
  assert.equal(await dialog.count(),0);
  ok(width,"项目创建、编辑、重名、取消、归档取消、清空筛选和重试、内置保护",{rect,stored:stored.length,writes:state.writes});
}
async function run(kind,width) {
  const p=await browser.newPage({viewport:{width,height:width===320?568:width===390?844:900},locale:"zh-CN",reducedMotion:"reduce",serviceWorkers:"block"});
  p.setDefaultTimeout(9000);
  const state={writes:[],failWrite:false,failList:false};
  p.on("pageerror",e=>issues.push([kind,width,e.name]));
  await p.route("**/*",async rt=>{
    const req=rt.request(),u=new URL(req.url()),path=u.pathname;
    if(u.origin!==base){issues.push(["unexpected origin",kind,width]);return rt.abort();}
    const method=req.method();
    const fail=()=>rt.fulfill({status:503,json:{detail:"隔离演练，服务暂不可用"}});
    if(kind==="projects"){
      if(path==="/api/projects" && method==="GET" && u.searchParams.get("size")==="20" && state.failList){state.failList=false;return fail();}
      if(method==="GET" && state.hideFirst && path==="/api/projects" && u.searchParams.get("size")==="20") {
        const reply=await rt.fetch();
        const data=await reply.json();
        return rt.fulfill({json:{...data,items:data.items.filter(x=>!x.name.includes("场景 / 退改签"))}});
      }
      if(method==="GET" && state.failLookup && /^\/api\/projects\/\d+$/.test(path)){
        state.failLookup=false;return fail();
      }
      if(method!=="GET" && path.startsWith("/api/projects")){
        if(method==="DELETE")assert.equal(u.searchParams.get("confirm"),"false");
        state.writes.push(method==="DELETE"?"预演归档":method);
        if(state.failWrite){state.failWrite=false;return fail();}
        return rt.continue();
      }
    } else {
      const handled=await intercept(kind,rt,state,path,method,u,fail);
      if(handled)return;
    }
    if(method!=="GET"){issues.push(["unexpected write",kind,width]);return rt.abort();}
    return rt.continue();
  });
  try{
    if(kind==="projects")await projects(p,width,state);
    else if(kind==="settings")await settings(p,width,state);
    else await requirements(p,width,state);
    assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth-innerWidth),0);
    assert.deepEqual(issues,[]);
  }catch(e){await photo(p,"failure-"+kind);throw e;}
  finally{await save();await p.close();}
}
try {
  await mkdir(out,{recursive:true});
  for(const kind of ["projects","settings","requirements"]){
    for(const width of widths)await run(kind,width);
  }
}finally{await browser.close();}

async function intercept(kind, rt, state, path, method, url, fail) {
  if(kind==="requirements" && method==="POST" && path==="/api/requirements/preparation/preview") {
    assert.equal(rt.request().postDataJSON().assist,false);
    if(state.failDraft){state.failDraft=false;await fail();}
    else await rt.continue();
    return true;
  }
  if(kind!=="settings")return false;
  const reply=json=>rt.fulfill({json});
  if(path==="/api/ai/config" && method==="GET"){
    state.reads=(state.reads||0)+1;
    if(state.failedConfig){await fail();return true;}
  }
  if(path==="/api/ai/call-logs" && state.failedLogs){await fail();return true;}
  if(path==="/api/ai/prompts" && state.failedPrompts){await fail();return true;}
  if(path==="/api/ai/config" && method==="PUT") {
    const payload=rt.request().postDataJSON();
    state.writes.push([payload.base_url,Boolean(payload.api_key)]);
    if(state.save==="503")await fail();
    else if(state.save==="invalid")await reply({});
    else {
      if(state.gate)await state.gate;
      await rt.continue();
    }
    return true;
  }
  if(path==="/api/ai/test-connection" && method==="POST"){
    if(state.gate)await state.gate;
    if(state.conn==="empty")await reply({ok:true});
    else if(state.conn==="403")await reply({ok:false,latency_ms:7,error:"API Key 无访问权限，请检查账户权限"});
    else await reply({ok:true,latency_ms:17});
    return true;
  }
  if(path==="/api/ai/test-embedding" && method==="POST"){
    const model=rt.request().postDataJSON().embedding_model;
    await reply({ok:true,model,dimension:state.vector,latency_ms:23});
    return true;
  }
  return false;
}

async function settings(p,width,state) {
  state.failedConfig=state.failedLogs=state.failedPrompts=true;
  await visit(p,"/ai-config");
  const baseUrl=p.getByLabel("Base URL",{exact:true}), key=p.getByLabel("API Key",{exact:true});
  const retry=button(p,"重新读取配置");
  const msg=(text)=>p.locator(".result:visible").filter({hasText:text}).first().waitFor();
  await retry.waitFor();
  await button(p,"重新读取列表").waitFor();
  await p.getByText(/调用日志读取失败/).waitFor();
  for(const name of ["保存配置","测试连接","测试 Embedding"])assert(await button(p,name).isDisabled(),name);
  assert(await baseUrl.isDisabled());
  await photo(p,"read-failure");
  state.failedConfig=false;
  await retry.click();
  await retry.waitFor({state:"hidden"});
  assert(await key.isEnabled());
  state.failedLogs=state.failedPrompts=false;
  await press(p,"重新读取列表");
  await press(p,"刷新");
  await p.getByText(/调用日志读取失败/).waitFor({state:"hidden"});
  await button(p,"重新读取列表").waitFor({state:"hidden"});
  const combo=p.locator(".embedding .el-select");
  const embed=button(p,"测试 Embedding");
  const size={button:await bounds(embed,true),select:await bounds(combo)};
  const enter="http://127.0.0.1:1/review-"+width;
  await baseUrl.fill(enter);
  await key.fill("synthetic-preview-key-"+width);
  await combo.click();
  const choices=p.getByRole("listbox").last();
  const option=choices.getByRole("option").filter({hasText:"text-embedding-3-large"}).first();
  await option.waitFor();
  await p.waitForTimeout(260);
  const optBounds=await bounds(option.locator(".model-option span").first(),true);
  await photo(p,"embedding-options");
  await option.click();
  await waitFor(p,"已选 text-embedding-3-large");
  state.vector=0;
  await embed.click();
  await msg("Embedding 测试失败");
  state.vector=1024;
  await embed.click();
  await msg("1024 维向量");
  await photo(p,"embedding-result");
  state.conn="403";
  await press(p,"测试连接");
  await msg("无访问权限");
  await photo(p,"denied");
  state.conn="empty";
  await press(p,"测试连接");
  await msg("响应不完整");
  let release;
  state.conn="ok";state.gate=new Promise(resolve=>{release=resolve;});
  const pending=p.waitForRequest(r=>r.url()===base+"/api/ai/test-connection");
  await press(p,"测试连接"); await pending;
  await baseUrl.fill(enter+"-corrected");
  release();delete state.gate;
  await p.waitForFunction(()=>!document.querySelector(".ai-settings .el-button.is-loading"));
  assert.equal(await p.getByText(/连接成功/).count(),0);
  await press(p,"测试连接");
  await msg("连接成功");
  await msg("修改还未保存");
  assert.equal(state.writes.length,0);
  state.save="503";
  await press(p,"保存配置");
  await msg("填写内容已保留");
  assert.equal(await baseUrl.inputValue(),enter+"-corrected");
  assert((await key.inputValue()).length>0);
  state.save="invalid";
  await press(p,"保存配置");
  await msg("未确认保存结果");
  assert.equal(await p.getByText(/配置已保存/).count(),0);
  const before=state.reads;
  state.save="ok";state.gate=new Promise(resolve=>{release=resolve;});
  const saveReq=p.waitForRequest(r=>r.method()==="PUT"&&r.url().endsWith("/api/ai/config"));
  await press(p,"保存配置");await saveReq;
  assert(await baseUrl.isDisabled());
  release();delete state.gate;
  await msg("配置已保存");
  assert.equal(await key.inputValue(),"");
  assert.equal(state.reads,before);
  await photo(p,"saved-config");
  await visit(p,"/ai-config");
  await p.waitForFunction(v=>document.querySelector("input[aria-label='Base URL']")?.value===v,enter+"-corrected");
  assert.equal(await key.inputValue(),"");
  assert.match(await key.getAttribute("placeholder"),/已配置/);
  const reply=await (await p.request.get(base+"/api/ai/config")).json();
  assert(!JSON.stringify(reply).includes("synthetic-preview-key"));
  assert(reply.has_key && reply.embedding_model==="text-embedding-3-large");
  await press(p,"保存配置");
  await msg("配置已保存");
  assert.equal(state.writes.at(-1)[1],false);
  await press(p,"新建 Prompt");
  const modal=p.locator(".el-dialog:visible").last();
  await modal.waitFor();await p.waitForTimeout(410);
  const promptSave=await bounds(button(modal,"保存"));
  await modal.locator("textarea").fill("此处只检查取消");
  await photo(p,"prompt-dialog");
  await press(modal,"取消");
  await modal.waitFor({state:"hidden"});
  assert.equal(state.writes.length,4);
  ok(width,"读取分区独立重试、向量选择与零维保护、无权限和空回执、迟到回执、写入失败、实存和重开",
     {size,optBounds,promptSave,configRequests:state.writes.length,connectionStub:true,readBack:true});
}

async function requirements(p,width,state) {
  await visit(p,"/requirements");
  await press(p,"粘贴需求，生成准备单");
  const drawer=p.locator(".prep-drawer:visible");
  const field=drawer.getByRole("textbox",{name:"需求原文"});
  const appearance="本期只调整报表按钮颜色，不改变结算金额和审批规则。";
  const limits="上传附件最多4个。\n上传附件最多6个。";
  const corrected="报销金额超过500元时需经理审批，否则无需经理审批。";
  const doPreview=async()=>{
    const res=p.waitForResponse(r=>r.url().endsWith("/api/requirements/preparation/preview"));
    await press(drawer,"生成测试准备单");
    return await res;
  };
  await field.fill(appearance);
  state.failDraft=true;
  assert.equal((await doPreview()).status(),503);
  assert.equal(await field.inputValue(),appearance);
  await photo(p,"draft-retained");
  const initial=await (await doPreview()).json();
  assert.equal(initial.sheet.questions.length,1);
  assert.match(initial.sheet.questions[0].question,/色值/);
  assert.doesNotMatch(JSON.stringify(initial.sheet),/哪些角色|旧页|已处理单据/);
  await press(drawer,"规则");
  await press(drawer,"去答复 · 问题 1");
  const answer=drawer.getByLabel("答复 1",{exact:true});
  await answer.waitFor();
  assert(await answer.evaluate(el=>el===document.activeElement));
  await photo(p,"draft-question");
  await press(drawer,"修改原文");
  await field.fill(limits);
  const clash=await (await doPreview()).json();
  assert.equal(clash.sheet.questions.length,1);
  assert.equal(clash.action_preview.pending,2);
  assert.equal(clash.action_preview.planned,0);
  assert.deepEqual(clash.analysis.unclear,["上传附件最多4个","上传附件最多6个"]);
  await press(drawer,"规则");
  const choices=button(drawer,"去答复 · 问题 1");
  assert.equal(await choices.count(),2);
  await photo(p,"conflict-sources");
  await choices.last().click();
  assert(await answer.evaluate(el=>el===document.activeElement));
  const q=drawer.locator('[data-question="1"] textarea').first();
  assert.match(await q.inputValue(),/4个.*6个/);
  await photo(p,"conflict");
  await press(drawer,"修改原文");
  await field.fill(corrected);
  const revised=await (await doPreview()).json();
  assert.equal(revised.action_preview.planned,3);
  assert.equal(revised.action_preview.pending,0);
  await press(drawer,"建议");
  await drawer.getByText(/本次无需经理审批/).first().waitFor();
  await photo(p,"corrected");
  ok(width,"原文保留、外观追问、两条依据到同一答复、改写后重算",{visual:1,limits:2,questions:1,after:3});
}
