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

const prd=process.env.ATP_TEST_PRD;
assert(prd);
let starts=0;
let lastAnalysis;
p.on("request",r=>{
  if (r.method()==="POST" && r.url().endsWith("/analyze")) {
    starts++;
    lastAnalysis=r.postDataJSON();
  }
});

async function pass() {
  await drawer.locator(".record-header").waitFor();
  const name=await drawer.locator(".record-header").innerText();
  const decision=p.waitForResponse(r=>r.request().method()==="POST" && /\/(manual-review|bulk-review)$/.test(r.url()));
  await click("通过并锁定",drawer);
  await confirm("确认通过");
  assert((await decision).ok());
  await p.waitForFunction(old=>{
    const header=document.querySelector(".review-drawer .record-header");
    return !header || header.offsetWidth===0 || header.innerText!==old;
  },name);
  await p.waitForLoadState("networkidle");
}

async function download(selected=false) {
  const plan=p.waitForResponse(r=>r.url().endsWith("/testcases/export-excel?dry_run=true"));
  await click(selected ? "导出所选（已通过）" : "导出 Excel（已通过）");
  const responsePlan=await plan;
  const preview=await responsePlan.json();
  assert(preview.preview_token);
  if(preview.count===0){
    await p.getByText(/没有可导出的已审用例，未生成文件/).waitFor();
    await confirm("取消");
    return {count:0,payload:responsePlan.request().postDataJSON()};
  }
  await p.getByText(new RegExp("预计导出 "+preview.count+" 条")).waitFor();
  const done=p.waitForResponse(r=>r.url().endsWith("/testcases/export-excel"));
  await confirm("导出");
  const response=await done;
  assert(response.ok());
  assert.equal(response.request().postDataJSON().preview_token,preview.preview_token);
  assert.equal(Number(response.headers()["x-export-count"]),preview.count);
  await response.finished();
  return {count:Number(response.headers()["x-export-count"]),payload:response.request().postDataJSON()};
}

async function main(pid,width) {
  await p.setViewportSize({width,height:width===390 ? 844:900});
  await p.goto(base+"/documents?project_id="+pid,{waitUntil:"networkidle"});
  const before=starts;
  steps=[]; checks=0;
  await snap("01-upload");
  const doc=await upload("入职申请.md",prd);
  await confirm("分析这份文档");
  await next("/requirements");
  await btn(flow,"复核需求").waitFor();
  await snap("02-analyzed");
  assert.equal(starts,before+1);
  assert.equal(lastAnalysis.expected_version,doc.version);
  assert.equal(lastAnalysis.expected_project_id,pid);
  await click("复核需求",flow);
  await pass();
  await drawer.waitFor({state:"hidden"});
  await snap("03-approved");
  await click("生成测试点",flow);
  await confirm("继续生成");
  await next("/testpoints");
  await btn(flow,"复核测试点").waitFor();
  await snap("04-points");
  assert.match(await flow.innerText(),/待补覆盖 2 项/);
  assert.match(await flow.innerText(),/需处理 4/);
  assert.doesNotMatch(await rows.first().innerText(),/需处理/);
  const params=new URL(p.url()).searchParams;
  const requirement=params.get("requirement_id") || params.get("requirement_ids");
  assert(requirement);
  assert.equal(params.get("design_doc"),String(doc.document_id));
  await click("复核测试点",flow);
  await pass(); await pass();
  await drawer.waitFor({state:"hidden"});
  await snap("05-approved-points");
  await click(/生成功能用例/,flow);
  await confirm("继续生成");
  await next("/testcases");
  await btn(flow,"复核用例").waitFor();
  await snap("06-cases");
  assert.match(await flow.innerText(),/本次生成结果/);
  assert.equal(await rows.count(),2);
  await click("复核用例",flow);
  await pass(); await pass();
  await drawer.waitFor({state:"hidden"});
  await snap("07-export");
  assert.equal(await btn(flow,"继续下一条需求").count(),0);
  const {count,payload}=await download();
  assert.equal(count,2);
  assert.equal(payload.requirement_id,Number(requirement));
  assert.equal(payload.requirement_document_id,doc.document_id);
  assert.equal(payload.test_point_ids.length,2);
  assert.equal(steps.length,21);
  assert.equal(checks,9);
  console.log(width,steps.length,"次页面点击",checks,"次确认",steps.join(" / "));

  // Back, forward and refresh are read-only. Four anchors must retain the original scope.
  for(const [step,path] of [[1,"/documents"],[2,"/requirements"],[3,"/testpoints"],[4,"/testcases"]]) {
    await flow.locator("nav .stage").nth(step-1).click();
    await next(path);
    const q=new URL(p.url()).searchParams;
    assert.equal(q.get("project_id"),String(pid));
    assert.equal(q.get("design_doc") || q.get("document_id"),String(doc.document_id));
    assert.equal(q.get("design_req") || q.get("requirement_id") || q.get("requirement_ids"),requirement);
    await p.reload({waitUntil:"networkidle"});
    assert(!await drawer.isVisible());
  }
  await p.goBack({waitUntil:"networkidle"});
  await btn(flow,"查看已有用例").waitFor();
  await p.goForward({waitUntil:"networkidle"});
  // The detail links and the stage bar should agree even after revisiting a finished PRD.
  const sameSource=async path=>{
    await next(path);
    const q=new URL(p.url()).searchParams;
    assert.equal(q.get("project_id"),String(pid));
    assert.equal(q.get(path==="/requirements"?"document_id":"design_doc"),String(doc.document_id),path+" document");
    assert.equal(q.get("requirement_id")||q.get("requirement_ids"),requirement,path+" requirement");
  };
  const openPoint=async()=>{
    await btn(rows.first(),"详情").click();
    await drawer.locator('a.asset-origin[href*="testpoint_id="]').click();
    await sameSource("/testpoints");
  };
  await openPoint();
  await btn(drawer,/查看关联用例/).click();
  await sameSource("/testcases");
  await rows.first().waitFor();
  assert.equal(await rows.count(),1);
  await openPoint();
  await drawer.locator('a.asset-origin[href*="requirement_id="]').click();
  await sameSource("/requirements");
  const follow=drawer.locator(".design-guide a.jump");
  await follow.waitFor();
  const target=new URL(await follow.getAttribute("href"),base);
  assert(["/testpoints","/testcases"].includes(target.pathname));
  await follow.click();
  await sameSource(target.pathname);
  await drawer.locator(".record-header").waitFor();
  assert.equal(starts,before+1);
}

async function multiple() {
  const pid=206;
  const sets=[];
  const post=async (path,data)=>{
    const r=await p.request.post(base+"/api/"+path,{data});
    assert(r.ok(),path);
    return r.json();
  };
  const audit={action:"approve",reason:"独立核对",reviewer:"演练"};
  for (const name of ["历史","新版甲","新版乙"]) {
    const file={name:name+".md",mimeType:"text/markdown",buffer:Buffer.from(prd.replace("员工入职管理",name+"职员入职管理"))};
    const f=await p.request.post(base+"/api/documents/upload",{multipart:{project_id:String(pid),file}});
    const doc=await f.json();
    assert(doc.document_id && !doc.cache_hit);
    await post("documents/"+doc.document_id+"/analyze",{dry_run:false,wait:true});
    const [req]=(await get("requirements?project_id="+pid+"&document_id="+doc.document_id)).items;
    await post("requirements/"+req.id+"/manual-review",audit);
    if (name==="新版甲") {
      await p.goto(base+"/requirements?project_id="+pid+"&document_id="+doc.document_id+"&review_status=all",{waitUntil:"networkidle"});
      await rows.first().locator(".el-checkbox").first().click();
      await btn(p,"批量生成测试点").click();
      await confirm("继续生成");
      await confirm("查看测试点");
      await next("/testpoints");
      await rows.first().waitFor();
      const result=new URL(p.url()).searchParams;
      assert.equal(result.get("project_id"),String(pid));
      assert.equal(result.get("design_doc"),String(doc.document_id),"selected PRD after bulk generation");
      assert.equal(result.get("requirement_ids")||result.get("requirement_id"),String(req.id));
    } else {
      await post("requirements/"+req.id+"/testpoints/generate",{wait:true});
    }
    const pts=(await get("testpoints?project_id="+pid+"&requirement_id="+req.id)).items;
    const pt=pts.find(i=>i.review_status==="draft" && i.title.includes(name==="新版甲" ? "每人":"创建账号"));
    assert(pt);
    await post("testpoints/"+pt.id+"/manual-review",audit);
    if (name==="历史") {
      await post("testpoints/generate-cases",{test_point_ids:[pt.id],wait:true});
      const items=(await get("testcases?project_id="+pid+"&test_point_id="+pt.id)).items;
      assert.equal(items.length,1);
      await post("testcases/"+items[0].id+"/manual-review",audit);
    } else sets.push([req.id,pt.id]);
  }
  const reqs=sets.map(x=>x[0]).join(",");
  await p.goto(base+"/testpoints?project_id="+pid+"&requirement_ids="+reqs+"&review_status=approved",{waitUntil:"networkidle"});
  assert.equal(await rows.count(),2);
  for(const row of await rows.all()) await row.locator(".el-checkbox").first().click();
  await click("批量生成功能用例");
  await confirm("继续生成");await confirm("查看用例");await next("/testcases");
  await p.reload({waitUntil:"networkidle"});
  await snap("08-multiple");
  assert.equal(await rows.count(),2);
  const review=await download();
  assert.equal(review.count,0);
  assert.deepEqual(review.payload.test_point_ids.sort(),sets.map(x=>x[1]).sort());
  await click("复核用例",flow);
  await pass(); await pass();
  await drawer.waitFor({state:"hidden"});
  assert.equal((await download()).count,2);
  await rows.first().locator(".el-checkbox").first().click();
  const one=await download(true);
  assert.equal(one.count,1);
  assert.equal(one.payload.case_ids.length,1);
  assert.ok(one.payload.expected_revisions[one.payload.case_ids[0]]);
  for (const bad of ["test_point_ids=1,x","requirement_ids=0","design_doc=-2"]) {
    await p.goto(base+"/testcases?project_id="+pid+"&"+bad,{waitUntil:"networkidle"});
    await p.getByText(/来源编号不完整/).waitFor();
    assert.equal(await rows.count(),0);
    assert.equal(await btn(p,"导出 Excel（已通过）").count(),0);
  }
}

try {
  for(const [pid,width] of [[201,1440],[202,1024],[203,390]]) await main(pid,width);
  await multiple();
  assert.deepEqual(errors,[]);
} catch(error) {
  console.error(p.url(),(await p.locator("body").innerText()).slice(-500),errors);
  if (out) await p.screenshot({path:out+"/error.png"});
  throw error;
} finally {
  await browser.close();
}
