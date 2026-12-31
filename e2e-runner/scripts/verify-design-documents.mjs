// Driven by scripts/verify-change-review.py on a loopback port with an empty, disposable database.
import { mkdir } from "node:fs/promises";
import assert from "node:assert/strict";
import { chromium } from "playwright";

const port=Number(process.argv[2]), out=process.env.ATP_SCREENSHOTS;
assert(Number.isInteger(port) && port>1024 && port!==8000);
if (out) await mkdir(out,{recursive:true});
const base="http://127.0.0.1:"+port;
const browser=await chromium.launch();
const p=await browser.newPage({viewport:{width:1440,height:900}});
p.setDefaultTimeout(12000);
const errors=[];
p.on("pageerror",error=>errors.push(error.message));
p.on("response",r=>{ if (r.status()>=400) errors.push([new URL(r.url()).pathname,r.status()]); });
await p.route("**/*",r=>new URL(r.request().url()).origin===base ? r.continue() : r.abort());
const get=async path=>{
  const response=await p.request.get(base+"/api/"+path);
  assert(response.ok());
  return response.json();
};
const rows=p.locator(".asset-table .el-table__body-wrapper .el-table__row:visible");
const drawer=p.locator(".review-drawer:visible").last();
const flow=p.locator(".design-flow");
const modal=p.locator(".el-message-box:visible");
const btn=(area,name)=>area.getByRole("button",{name,exact:typeof name==="string"});
let steps=[],checks=0;
const act=async (el,label)=>{ await el.click(); steps.push(String(label)); };
const click=(name,area=p)=>act(btn(area,name),name);
async function confirm(name) {
  await click(name,modal);
  checks++;
  await modal.waitFor({state:"hidden"});
}
async function next(path) {
  await p.waitForURL(url=>url.pathname===path);
  await p.waitForLoadState("networkidle");
}
async function snap(label) {
  await flow.locator('[aria-current="step"]').waitFor();
  assert.equal(await flow.locator('[aria-current="step"]').count(),1);
  assert.match(await flow.innerText(),/下一步/);
  const width=p.viewportSize().width;
  assert(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),label+" page overflow "+width);
  for (const control of await flow.locator("button:visible,a:visible").all()) {
    assert(await control.evaluate(el=>{
      const box=el.getBoundingClientRect();
      return box.width>0 && box.left>=-1 && box.right<=innerWidth+1;
    }),label+" control outside screen");
  }
  if (out) await p.screenshot({path:out+"/"+label+"-"+width+".png",animations:"disabled"});
}
async function upload(name,content,mimeType="text/markdown") {
  const chooser=p.waitForEvent("filechooser");
  await act(p.locator(".el-upload button"),"上传文档");
  const response=p.waitForResponse(r=>r.url().endsWith("/api/documents/upload"));
  await (await chooser).setFiles({name,mimeType,buffer:Buffer.from(content)});
  const result=await response;
  assert(result.ok());
  return result.json();
}
const versions=p.locator(".doc-versions:visible");
const spec={openapi:"3.0.3",info:{title:"订单接口",version:"1"},paths:{}};
for (const [path,method,operationId] of [["/orders/{id}","get","order"],["/orders/{id}","post","save"],["/other/{id}","get","other"]]) {
  spec.paths[path] ??= {};
  spec.paths[path][method]={
    operationId,parameters:[{name:"id",in:"path",required:true,schema:{type:"integer",minimum:1}}],
    responses:{"200":{description:"ok"},"404":{description:"missing"}},
  };
}

try {
  await p.goto(base+"/documents?project_id=201",{waitUntil:"networkidle"});
  const text="# 核销\n同一张票兑换后须在5分钟内核销。重复回执如何处理待确认。";
  const first=await upload("渠道票.md",text);
  await confirm("稍后");
  const repeat=await upload("渠道票.md",text);
  assert.equal(repeat.document_id,first.document_id);
  assert(repeat.cache_hit);
  await btn(flow,"去需求分析").waitFor();
  const second=await upload("渠道票.md",text.replace("5分钟","2分钟"));
  assert.equal(second.document_id,first.document_id);
  assert.equal(second.version,2);
  await confirm("稍后");
  const historical=await upload("渠道票.md",text);
  assert.equal(historical.matched_version,1);
  assert.equal(historical.current_version,2);
  await flow.getByText(/匹配第 1 版，当前生效的是第 2 版/).waitFor();
  await p.reload({waitUntil:"networkidle"});
  await click("查看第 1 版原文",flow);
  await versions.getByText("正在查看第 1 版",{exact:true}).waitFor();
  assert.match(await versions.innerText(),/5分钟/);
  await versions.locator(".el-drawer__close-btn").click();
  await versions.waitFor({state:"hidden"});
  await click("核对当前第 2 版",flow);
  await confirm("取消");
  assert.equal(new URL(p.url()).pathname,"/documents");
  await snap("historical-match");
  await click("核对当前第 2 版",flow);
  await confirm("继续使用第 2 版");
  await next("/requirements");
  assert.equal(new URL(p.url()).searchParams.get("document_id"),String(first.document_id));
  await p.goto(base+"/documents?project_id=201",{waitUntil:"networkidle"});
  const source=rows.filter({hasText:"渠道票.md"}).first();
  await source.locator(".asset-name").click();
  const old=versions.locator("tr.el-table__row").filter({hasText:"v1"});
  const latest=versions.locator("tr.el-table__row").filter({hasText:"v2"});
  const delayed="**/api/documents/"+first.document_id+"/versions/1";
  let acknowledge;
  const intercepted=new Promise(resolve=>{acknowledge=resolve;});
  await p.route(delayed,async route=>{
    acknowledge();
    await new Promise(r=>setTimeout(r,650));
    await route.continue();
  });
  await click("查看",old);
  await intercepted;
  await click("查看",latest);
  await versions.getByText("正在查看第 2 版",{exact:true}).waitFor();
  await p.waitForLoadState("networkidle");
  assert.match(await versions.innerText(),/2分钟/);
  assert.doesNotMatch(await versions.innerText(),/5分钟/);
  await p.unroute(delayed);
  await p.route(delayed,route=>route.abort(),{times:1});
  await click("查看",old);
  await btn(versions,"重试读取").waitFor();
  assert.doesNotMatch(await versions.innerText(),/2分钟/);
  await click("重试读取",versions);
  await versions.getByText("正在查看第 1 版",{exact:true}).waitFor();
  assert.match(await versions.innerText(),/5分钟/);
  await versions.locator(".el-drawer__close-btn").click();
  await versions.waitFor({state:"hidden"});
  const openapi=await upload("orders.json",JSON.stringify(spec),"application/json");
  assert.equal(openapi.specs,3);
  const dialog=p.locator(".document-generate:visible");
  await dialog.waitFor();
  assert.equal(await dialog.getByRole("checkbox",{name:/同时起草/}).isChecked(),true);
  assert.equal(await dialog.getByRole("checkbox",{name:/使用已配置/}).isChecked(),false);
  await dialog.getByPlaceholder(/例如 \/orders/).fill("/orders");
  await dialog.locator(".el-select").click();
  await p.getByRole("option",{name:"GET",exact:true}).click();
  for (const width of [1440,1024,390]) {
    await p.setViewportSize({width,height:width===390?844:900});
    assert(await dialog.evaluate(el=>el.scrollWidth-el.clientWidth<=1));
    if (out) await p.screenshot({path:out+"/generation-"+width+".png"});
  }
  const submitted=p.waitForRequest(r=>r.url().endsWith("/documents/"+openapi.document_id+"/points"));
  await click("开始生成",dialog);
  const payload=(await submitted).postDataJSON();
  assert.equal(payload.expected_version,1);
  assert.equal(payload.expected_project_id,201);
  assert(payload.include_cases && !payload.use_llm);
  assert.equal(payload.prefix,"/orders");
  assert.equal(payload.method,"GET");
  const api=rows.filter({hasText:"orders.json"}).first();
  await api.locator(".draft-result").waitFor({timeout:30000});
  const pts=await get("testpoints?api_document_id="+openapi.document_id);
  const cases=await get("testcases?api_document_id="+openapi.document_id);
  assert(pts.total && cases.total);
  assert.equal(new Set(pts.items.map(x=>x.api_spec_id)).size,1);
  await snap("api-drafts");
  await click("用例 "+cases.total,api);
  await next("/testcases");
  await rows.first().waitFor();
  assert.equal(await rows.count(),Math.min(cases.total,20));
  await snap("api-cases");
  await flow.locator("nav .stage").first().click();
  await next("/documents");
  await click("更多",api);
  await p.locator(".el-dropdown-menu:visible").getByText("重新生成测试点").click();
  await dialog.waitFor();
  assert.equal(await dialog.getByText(/同时起草/).count(),0);
  await click("取消",dialog);
  await p.goto(base+"/documents?project_id=202",{waitUntil:"networkidle"});
  const path="**/api/documents/upload";
  await p.route(path,async route=>{
    assert.equal(await p.locator(".document-filters .el-select").first().locator(".is-disabled").count()>0,true);
    await route.continue();
  },{times:1});
  const cross=await upload("渠道票.md",text);
  assert.notEqual(cross.document_id,first.document_id);
  await confirm("稍后");
  assert.equal((await get("requirements?project_id=201")).total,0);
  assert.equal((await get("requirements?project_id=202")).total,0);
  await p.setViewportSize({width:390,height:844});
  await p.goto(base+"/documents?project_id=0&upload=1",{waitUntil:"networkidle"});
  const created=[];
  p.on("request",r=>{if (r.method()==="POST" && r.url()===base+"/api/projects")created.push(r.postDataJSON());});
  await click("新建项目");
  const name=p.getByRole("textbox",{name:"新项目名称",exact:true});
  await name.fill("取消未提交");
  await name.press("Escape");
  await name.waitFor({state:"hidden"});
  assert.deepEqual(created,[]);
  assert(await p.locator(".el-upload button").isDisabled());
  await click("新建项目");
  await name.fill("收货单核验");
  const saving=p.waitForResponse(r=>r.url()===base+"/api/projects" && r.request().method()==="POST");
  await name.press("Enter");
  const owner=await (await saving).json();
  assert.deepEqual(created,[{name:"收货单核验"}]);
  await p.waitForURL(u=>u.searchParams.get("project_id")===String(owner.id));
  await snap("创建并选用");
  const own=await upload("收货单.md",text);
  assert.notEqual(own.document_id,first.document_id);
  await confirm("稍后");
  const scoped=await get("documents?project_id="+owner.id);
  assert.equal(scoped.length,1);
  assert.equal(scoped[0].id,own.document_id);
  assert.equal(scoped[0].project_id,owner.id);
  assert.deepEqual(errors,[]);
  console.log("上传、同内容复用、跨项目、切换版本、失败恢复、接口范围与人工审核边界通过",pts.total,cases.total);
} catch(error) {
  console.error(error.message,p.url(),(await p.locator("body").innerText()).slice(-480),errors);
  if (out) await p.screenshot({path:out+"/error.png"});
  throw error;
} finally {
  await browser.close();
}
