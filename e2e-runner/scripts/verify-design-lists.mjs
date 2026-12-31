// Run with scripts/verify-change-review.py --design-lists. Verify reachability as well as density.
import assert from "node:assert/strict";
import {mkdir} from "node:fs/promises";
import {chromium} from "playwright";
const port=Number(process.argv[2]), out=process.env.ATP_SCREENSHOTS;
assert(Number.isInteger(port)&&port>1024&&port!==8000);
if (out) await mkdir(out,{recursive:true});
const origin="http://127.0.0.1:"+port;
const browser=await chromium.launch();
const p=await browser.newPage({viewport:{width:1440,height:900}});
const errors=[],writes=[];
p.setDefaultTimeout(8000);
p.on("pageerror",e=>errors.push(e.message));
await p.route("**/*",r=>{
  const url=new URL(r.request().url());
  if (url.origin!==origin) return r.abort();
  const preview=url.pathname==="/api/testcases/export-excel" && url.search==="?dry_run=true";
  if (!preview && url.pathname.startsWith("/api/") && !["GET","HEAD"].includes(r.request().method())) writes.push(url.pathname);
  return r.continue();
});
const btn=(area,name)=>area.getByRole("button",{name,exact:true});
const menu=()=>p.locator(".el-dropdown-menu:visible");
const rows=p.locator(".el-table__body-wrapper tr.el-table__row:visible");
async function pageOf(path) {
  await p.goto(origin+path);
  await rows.first().waitFor();
  await p.waitForTimeout(360);
}

async function checkExcelContent() {
  const before=writes.length;
  await pageOf("/testcases?project_id=104&case_type=functional&status=approved");
  const pending=p.waitForResponse(r=>r.url()===origin+"/api/testcases/export-excel?dry_run=true");
  await btn(p,"导出 Excel（已通过）").click();
  assert.equal((await pending).status(),400);
  const alert=p.locator(".el-alert").filter({hasText:"TC-402"});
  await btn(alert,"核对 TC-402").waitFor();
  await p.locator(".el-message:visible").last().waitFor({state:"hidden"});
  assert.match(await alert.innerText(), /预期结果.*32767.*未生成文件/);
  if(out) await p.screenshot({path:out+"/Excel-内容超限.png",animations:"disabled"});
  await btn(alert,"核对 TC-402").click();
  const drawer=p.locator(".review-drawer:visible");
  await drawer.locator(".record-header").waitFor();
  assert.match(await drawer.innerText(), /配额核对 402/);
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({state:"hidden"});
  await rows.filter({hasText:"配额核对 401"}).locator(".el-checkbox").first().click();
  await alert.waitFor({state:"hidden"});
  await btn(p,"导出所选（已通过）").click();
  const dialog=p.locator(".el-message-box:visible");
  assert.match(await dialog.innerText(), /1 条用例的来源尚未通过复核.*TC-401.*批注/);
  if(out) await p.screenshot({path:out+"/Excel-来源未审.png",animations:"disabled"});
  await p.setViewportSize({width:390,height:620});
  await p.waitForTimeout(260);
  const box=await dialog.boundingBox();
  assert.ok(box && box.x>=0 && box.x+box.width<=391 && box.y>=0 && box.y+box.height<=621);
  assert.ok(await dialog.locator(".export-summary").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  if(out) await p.screenshot({path:out+"/Excel-来源未审-390.png",animations:"disabled"});
  await btn(dialog,"取消").click();
  await p.setViewportSize({width:1440,height:900});
  assert.equal(writes.length,before);
}

async function checkChangedExport() {
  await pageOf("/testcases?project_id=103&case_type=functional&status=approved");
  const dialog=p.locator(".el-message-box:visible");
  const download=[];
  p.on("download",file=>download.push(file.suggestedFilename()));
  await btn(p,"导出 Excel（已通过）").click();
  assert.match(await dialog.innerText(), /预计导出 1 条/);
  const res=await p.request.get(origin+"/api/testcases?project_id=103&status=approved");
  const {items}=await res.json();
  assert.equal(items.length,1);
  const url=origin+"/api/testpoints/"+items[0].test_point_id;
  const source=await (await p.request.get(url)).json();
  assert.ok(source.review_revision);
  const changed=await p.request.patch(url, {data:{
    expected_revision:source.review_revision, title:"预览后更新的排班测试点", reason:"另一页更正测试条件",
  }});
  assert.equal(changed.status(),200);
  const sent=p.waitForResponse(r=>r.url()===origin+"/api/testcases/export-excel");
  await btn(dialog,"导出").click();
  assert.equal((await sent).status(),409);
  await p.getByText(/来源或范围已变化，未导出/).waitFor();
  await btn(p,"刷新后重新核对").waitFor();
  await p.locator(".el-message:visible").last().waitFor({state:"hidden"});
  if(out) await p.screenshot({path:out+"/导出确认失效.png",animations:"disabled"});
  assert.deepEqual(download,[]);
  await btn(p,"刷新后重新核对").click();
  await btn(p,"导出 Excel（已通过）").waitFor();
}

async function checkChangedDelete() {
  const path="/api/testpoints/310";
  const dialog=p.locator(".el-message-box:visible");
  const open=async()=>{
    const preview=p.waitForResponse(r=>r.request().method()==="DELETE" &&
      r.url()===origin+path+"?confirm=false");
    await btn(rows.first(),"更多").click();
    await menu().getByText("删除",{exact:true}).click();
    const proof=(await (await preview).json()).preview_token;
    assert.ok(proof);
    assert.match(await dialog.innerText(),/关联用例 1 条/);
    return proof;
  };
  const remove=async proof=>{
    const sent=p.waitForResponse(r=>r.request().method()==="DELETE" && new URL(r.url()).pathname===path);
    await btn(dialog,"删除").click();
    const response=await sent;
    assert.equal(new URL(response.url()).searchParams.get("preview_token"),proof);
    return response.status();
  };
  await pageOf("/testpoints?project_id=103&requirement_id=310&review_status=all");
  assert.equal(await rows.count(),1);
  const token=await open();
  const child=origin+"/api/testcases/310";
  const original=await (await p.request.get(child)).json();
  assert.ok(original.review_revision && original.name==="排班用例 310");
  const changed=await p.request.patch(child,{data:{
    expected_revision:original.review_revision,name:"另一页修订的排班规则",reason:"重新核对",
  }});
  assert.equal(changed.status(),200);
  assert.equal(await remove(token),409);
  await p.getByText(/下游影响已变化，未删除/).waitFor();
  assert.equal((await p.request.get(origin+path)).status(),200);
  assert.equal((await p.request.get(child)).status(),200);
  await dialog.waitFor({state:"hidden"});
  const fresh=await open();
  assert.notEqual(fresh,token);
  assert.equal(await remove(fresh),200);
  for(const url of [child,origin+path]) assert.equal((await p.request.get(url)).status(),404);
}

async function checkLastPageAndEditor() {
  const drawer=p.locator(".review-drawer:visible");
  const dialog=p.locator(".el-message-box:visible");
  const pending=rows.filter({hasText:"排班"});
  for (const [stage,width] of [["requirements",1440],["testpoints",1024],["testcases",390]]) {
    await p.setViewportSize({width,height:900});
    const status=stage==="testcases" ? "status" : "review_status";
    await pageOf("/"+stage+"?project_id=103&"+status+"=needs_review");
    assert.equal(await pending.count(),20);
    await p.locator(".el-pagination .btn-next").click();
    await p.waitForFunction(()=>document.querySelectorAll(".el-table__body-wrapper tr.el-table__row").length===1);
    await btn(pending.first(),"详情").click();
    await btn(drawer,"通过并锁定").click();
    await btn(dialog,"确认通过").click();
    await pending.nth(19).waitFor();
    assert.equal(await pending.count(),20);
    const query=new URL(p.url()).searchParams;
    assert.equal(query.get("project_id"),"103");
    assert.equal(query.get(status),"needs_review");
    await p.locator(".el-pagination").waitFor({state:"hidden"});
    if (out) await p.screenshot({path:out+"/末页-"+stage+".png",animations:"disabled"});
  }
  await p.setViewportSize({width:1024,height:900});
  await pageOf("/testcases?project_id=103&status=all");
  await btn(pending.filter({hasText:"待复核"}).first(),"详情").click();
  const field=drawer.locator(".case-editor input").first();
  await field.fill("已保存的排班修改");
  await btn(drawer,"保存修改").click();
  await drawer.waitFor({state:"hidden"});
  await p.waitForLoadState("networkidle");
  await btn(pending.filter({hasText:"排班用例"}).first(),"详情").click();
  await field.waitFor();
  await p.waitForLoadState("networkidle");
  assert.match(await field.inputValue(),/排班用例/);
  assert.equal(await dialog.count(),0,"打开下一条不应弹出上一条的放弃提示");
  await field.fill("还没保存的用例");
  await drawer.locator(".el-drawer__close-btn").click();
  await btn(dialog,"继续编辑").click();
  assert.equal(await field.inputValue(),"还没保存的用例");
  await drawer.locator(".el-drawer__close-btn").click();
  await btn(dialog,"放弃修改").click();
  await drawer.waitFor({state:"hidden"});
}
try {
  for (const name of ["requirements","testpoints","testcases","documents"]) {
    const prefix="/"+name+"?project_id=101";
    await pageOf(prefix+(name==="documents"?"":name==="testcases"?"&status=all":"&review_status=all"));
    for(const width of [1440,1024,390]){
      await p.setViewportSize({width,height:width===390?844:900});
      await p.waitForTimeout(420);
      const first=rows.first();
      const more=btn(first,"更多");
      await more.waitFor();
      assert.equal(await p.locator(".asset-batch:visible").count(),0);
      assert.equal(await btn(first,"删除").count(),0);
      const area=p.locator(".page:visible").first();
      assert(await area.evaluate(el=>el.scrollWidth-el.clientWidth<2),name+" page width");
      assert(await first.locator(".asset-name").first().evaluate(el=>{
        const box=el.getBoundingClientRect();
        return box.width>45 && box.left>=0 && box.right<=innerWidth;
      }),name+" title must be fully visible");
      assert(await first.locator(".asset-actions button:visible").count()<=3,name+" too many actions");
      if (out) await p.screenshot({path:out+"/"+name+"-"+width+".png",animations:"disabled"});
      if (width===1440) { await more.focus(); await p.keyboard.press("Enter"); }
      else await more.click();
      await menu().getByText("删除",{exact:true}).waitFor();
      await p.keyboard.press("Escape");
      await menu().waitFor({state:"hidden"});
      if (name!=="documents") {
        const check=first.locator(".el-checkbox").first();
        await check.click();
        await p.locator(".asset-batch:visible").waitFor();
        await btn(p,"批量通过").waitFor();
        await check.click();
        await p.locator(".asset-batch:visible").waitFor({state:"hidden"});
        await btn(first,"详情").click();
        await p.locator(".review-drawer:visible .record-header").waitFor();
        await p.locator(".review-drawer:visible .el-drawer__close-btn").click();
        await p.locator(".review-drawer:visible").waitFor({state:"hidden"});
      }
    }
    await p.setViewportSize({width:1440,height:900});
  }
  const prd=rows.filter({hasText:"结算需求"}).first();
  await btn(prd,"查看需求").click();
  await p.waitForURL(url=>url.pathname==="/requirements" && url.searchParams.get("document_id")==="1");
  await btn(p,"更多分析与筛选").click();
  await btn(p,"AI 分析文档").waitFor();
  await pageOf("/documents?project_id=101");
  const api=rows.filter({hasText:"计费接口新版"}).first();
  await btn(api,"测试点 1").click();
  await p.waitForURL(url=>url.pathname==="/testpoints" && url.searchParams.get("api_document_id")==="3");
  await rows.first().waitFor();
  assert.equal(await rows.count(),1);
  assert.match(await rows.first().innerText(),/独立回查/);
  await btn(rows.first(),"详情").click();
  await p.locator(".review-drawer:visible").getByText(/来源接口文档/).first().waitFor();
  await p.locator(".review-drawer:visible .el-drawer__close-btn").click();
  await p.locator(".review-drawer:visible").waitFor({state:"hidden"});
  await btn(p,"返回来源文档").click();
  await p.waitForURL("**/documents?**");
  await btn(api,"用例 2").click();
  await p.waitForURL(url=>url.pathname==="/testcases" && url.searchParams.get("api_document_id")==="3");
  await rows.first().waitFor();
  assert.equal(await rows.count(),2);
  await btn(p,"导出 Excel（已通过）").click();
  const confirm=p.locator(".el-message-box:visible");
  const exportScope=confirm.getByRole("region",{name:"本次 Excel 的范围与排除项"});
  await exportScope.waitFor();
  // 核对各标签所对应的值，避免把其他范围或导出条数里的 3 当成文档编号。
  assert.deepEqual(await exportScope.locator("dl > dt").evaluateAll(labels =>
    labels.map(label => [label.innerText, label.nextElementSibling?.innerText])),[
    ["项目","合成演练 · 合同计费"], ["用例类型","接口用例"], ["文档范围","接口文档编号 3"],
  ]);
  assert.match(await confirm.innerText(),/预计导出 1 条/);
  await btn(confirm,"取消").click();
  await btn(p,"清除文档筛选").click();
  await p.waitForURL(url=>!url.searchParams.has("api_document_id"));
  await p.waitForFunction(()=>document.querySelectorAll(".el-table__body-wrapper tr.el-table__row").length>2);
  await pageOf("/testcases?project_id=101&design_doc=1&requirement_id=1&status=approved");
  const ready=rows.filter({hasText:"人工核对预览"});
  assert.equal(await ready.locator(".asset-actions button:visible").count(),2);
  await btn(ready,"更多").click();
  await menu().getByText("生成浏览器场景草稿",{exact:true}).waitFor();
  await p.keyboard.press("Escape");
  await menu().waitFor({state:"hidden"});
  await btn(p,"继续下一条需求").click();
  await p.waitForURL(url=>url.pathname==="/requirements" && url.searchParams.get("document_id")==="1");
  await p.locator(".review-drawer:visible .record-header").getByText("新增加价规则",{exact:true}).waitFor();
  assert.equal(new URL(p.url()).searchParams.get("requirement_id"),"2");
  await p.goBack();
  await p.waitForURL(url=>url.pathname==="/testcases" && url.searchParams.get("design_doc")==="1");
  // A sidebar hop must keep the same source as the progress strip, even on phones.
  for(const width of [1440,1024,390]){
    await p.setViewportSize({width,height:width===390?844:900});
    await pageOf("/testcases?project_id=101&design_doc=1&requirement_id=1&status=approved");
    const steps=p.getByRole("navigation",{name:"测试设计步骤"});
    const expected=await steps.getByRole("link",{name:/测试点/}).getAttribute("href");
    assert.equal(new URL(expected,origin).searchParams.get("requirement_id"),"1");
    if(width===390) await btn(p,"打开导航").click();
    const link=p.locator("aside").getByRole("link",{name:"测试点管理",exact:true});
    assert.equal(await link.getAttribute("href"),expected);
    await link.click();
    await p.waitForURL(origin+expected);
    await rows.first().waitFor();
    const q=new URL(p.url()).searchParams;
    assert.equal(q.get("project_id"),"101");
    assert.equal(q.get("design_doc"),"1");
    assert.equal(q.has("case_id"),false);
    assert.equal(await p.locator(".review-drawer:visible").count(),0);
  }
  await p.setViewportSize({width:1440,height:900});
  await pageOf("/testcases?project_id=101&requirement_ids=1,2&status=all");
  const menuPoint=p.locator("aside").getByRole("link",{name:"测试点管理",exact:true});
  assert.equal(new URL(await menuPoint.getAttribute("href"),origin).searchParams.get("requirement_ids"),"1,2");
  await p.locator("aside").getByRole("link",{name:"项目管理",exact:true}).click();
  await p.waitForURL("**/projects");
  if (!await menuPoint.isVisible()) await btn(p,"测试设计").click();
  assert.equal(await menuPoint.getAttribute("href"),"/testpoints");
  for(const width of [1440,1024,390]){
    await p.setViewportSize({width,height:width===390?844:900});
    for (const [stage,status] of [["testpoints","review_status"],["testcases","status"]]){
      await pageOf("/"+stage+"?project_id=102&requirement_id=4&"+status+"=all");
      const flow=p.locator(".design-flow");
      assert.match(await flow.innerText(),/需处理 1/);
      assert.equal(await btn(flow,"查看已有用例").count(),0,"No usable point in this scope");
      await btn(flow,"核对来源需求").click();
      await p.waitForURL(url=>url.pathname==="/requirements" && url.searchParams.get("project_id")==="102" &&
        url.searchParams.get("document_id")==="4" && url.searchParams.get("requirement_id")==="4");
      await p.locator(".review-drawer:visible .record-header").getByText("同一张票只核销一次",{exact:true}).waitFor();
    }
  }
  await p.setViewportSize({width:1440,height:900});
  for (const area of ["testpoints","testcases"]) {
    await p.goto(origin+"/"+area+"?project_id=101&api_document_id=0");
    await p.getByText(/来源编号不完整/).waitFor();
    assert.equal(await rows.count(),0);
  }
  for(const path of [
    "requirements?project_id=9999&requirement_id=1", "requirements?project_id=0&document_id=4&requirement_id=1",
    "requirements?project_id=101&design_req=1,x", "documents?project_id=9999&design_doc=1",
    "documents?project_id=101&design_points=1,x", "testcases?project_id=101&project_id=102&case_id=3",
    "testpoints?project_id=101&design_type=wrong&testpoint_id=1",
  ]) {
    await p.goto(origin+"/"+path);
    await p.getByText(/来源编号不完整/).waitFor();
    assert.equal(await rows.count(),0);
    assert.equal(await p.locator(".review-drawer:visible").count(),0);
  }
  await p.goto(origin+"/testcases?project_id=101&case_type=api&case_id=3");
  await p.getByText(/不在所选项目或来源范围/).waitFor();
  assert.equal(await btn(p,"通过并锁定").count(),0);
  await p.goto(origin+"/requirements?project_id=101&document_id=9999&requirement_id=1");
  await p.getByText(/当前项目下没有这份文档/).waitFor();
  assert.equal(await rows.count(),0);
  assert.equal(await p.locator(".review-drawer:visible").count(),0);
  assert.deepEqual(writes,[]);
  await checkExcelContent();
  await checkLastPageAndEditor();
  await checkChangedExport();
  await checkChangedDelete();
  assert.deepEqual(errors,[]);
  console.log("四页收纳、键盘触屏、末页续审、来源范围、导出和删除预演失效、错误链接均通过");
} catch(e) {
  if(out) await p.screenshot({path:out+"/中断.png"});
  console.log(p.url(),(await p.locator("body").innerText()).slice(-650));
  throw e;
} finally { await browser.close(); }
