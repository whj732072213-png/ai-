import assert from "node:assert/strict";
import fs from "node:fs/promises";
import {chromium} from "../e2e-runner/node_modules/playwright/index.mjs";
const root=process.argv[2];
assert.ok(root,"Provide the isolated fixture directory");
const ids=JSON.parse(await fs.readFile(root+"/browser-fixture.json","utf8"));
const base="http://127.0.0.1:"+ids.port;
const count=async()=> (await (await fetch("http://127.0.0.1:"+ids.stub+"/count")).json()).count;
const browser=await chromium.launch({channel:"chromium",headless:true});
// Measure after Vue layout and finite transitions. No sleep, retry, or screenshot timing as a gate.
async function settle(page) {
  await page.evaluate(async()=>{
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(resolve)));
    await Promise.allSettled(document.getAnimations().filter(a=>a.effect?.getTiming().iterations===1).map(a=>a.finished));
  });
}
let checks=[];
try {
  for (const width of [390,1440,320,768]) {
    const page=await browser.newPage({viewport:{width,height:width===320?640:width===390?844:900}});
    const errors=[];
    page.on("pageerror",e=>errors.push(e.message));
    await page.goto(base+"/executions?id="+ids.execution+"&project_id="+ids.project);
    const summary=page.locator(".diagnostic-summary");
    await summary.waitFor({timeout:15000});
    const text=await summary.innerText();
    assert.match(text,/第 51 步/);
    assert.match(text,/预期\s*0/);assert.match(text,/实际\s*1/);assert.match(text,/差额\s*\+1/);
    assert.ok(!text.includes("99"),"must not show current modified expectation");
    await page.waitForFunction(()=>document.querySelector(".diagnostic-summary")?.getBoundingClientRect().right<=innerWidth+3,{},{timeout:5000});
    await settle(page);
    const box=await summary.boundingBox();
    await page.screenshot({path:root+"/diagnostic-bounds-"+width+".png"});
    console.log("bounds",width,box);
    assert.ok(box && box.x>=-3 && box.x+box.width<=width+3, "summary overflows viewport");
    assert.ok(box.y>=0 && box.y+box.height < page.viewportSize().height, "the first failure must be readable without scrolling");
    const columns=await summary.locator(".comparison-values > div").evaluateAll(nodes=>nodes.map(node=>node.getBoundingClientRect().top));
    assert.equal(columns.length,3,"expected, actual and signed delta must be comparable");
    assert.equal(new Set(columns).size,1,"comparison columns should line up");
    const locate=summary.getByRole("button",{name:"定位失败行"});
    if (width===768) await locate.press("Enter");
    else await locate.click();
    await page.locator(".diagnostic-row:visible").getByText("响应缺少该字段",{exact:false}).first().waitFor({timeout:15000});
    const lines=(await page.locator(".result-card:visible").allTextContents()).join(" ");
    assert.match(lines,/缺少该字段/);
    assert.match(lines,/实际\s*null/);
    assert.match(lines,/已隐藏（字符串）/);
    assert.match(lines,/预期\s*禁止命中\s*200、409/);
    assert.match(lines,/第 52 步/);
    assert.match(lines,/第 53 步/);
    assert.match(lines,/预期与实际均已隐藏/);
    assert.match(await page.locator(".el-drawer:visible").innerText(),/已完成.*有失败/);
    assert.equal(await page.locator(".diagnostic-row:visible").filter({hasText:"差额"}).count(),1);
    const detail=await (await page.request.get(base+"/api/executions/"+ids.execution+"?include_diagnostics=true")).text();
    assert.ok(!detail.includes("SYNTH_TICKET"));
    assert.equal(JSON.parse(detail).results.length,53);
    if (width===390) { const card=page.locator(".result-card:visible").last(); const b=await card.boundingBox(); assert.ok(b && b.x>=0 && b.x+b.width<=390); }
    assert.ok(!(await page.locator("body").innerText()).includes("SYNTH_TICKET_ACTUAL"));
    assert.ok(!(await page.locator("body").innerText()).includes("SYNTH_TICKET_EXPECTED"));
    const focused = page.locator("[data-result-id]:focus");
    try {
      await focused.waitFor({timeout:5000});
    } catch (error) {
      console.error("Focus diagnostic",await page.evaluate(()=>({
        current:document.activeElement?.tagName,
        targets:Array.from(document.querySelectorAll("[data-result-id]"),el=>[el.dataset.resultId,el.tabIndex,el.clientWidth])
      })));
      throw error;
    }
    assert.equal(await focused.getAttribute("data-result-id"),String(JSON.parse(detail).first_failure.result_id));
    const drawer=page.locator(".el-drawer:visible");
    assert.equal(await summary.count(),0,"do not repeat the same comparison after jumping to the row");
    assert.equal(await drawer.locator(".comparison-delta").count(),1);
    assert.match(await focused.innerText(),/差额\s*\+1/);
    assert.equal(await drawer.locator(".el-drawer__body").evaluate(el=>el.scrollTop),0,"first row on page does not clip the overview");
    assert.equal(await drawer.locator(".el-drawer__body").evaluate(el=>el.scrollWidth>el.clientWidth+1),false);
    assert.ok((await focused.boundingBox()).y < page.viewportSize().height-80);
    await page.screenshot({path:root+"/diagnostics-"+width+".png",animations:"disabled"});
    await focused.getByRole("button",{name:"请求 / 响应"}).click();
    const snapshot=page.getByRole("dialog",{name:/请求.响应快照/});
    await snapshot.waitFor();
    assert.doesNotMatch(await snapshot.innerText(),/SYNTH_TICKET/);
    assert.match(await snapshot.innerText(),/assertion_diagnostics_v1/);
    await snapshot.locator(".el-dialog__headerbtn").click();
    await snapshot.waitFor({state:"hidden"});
    await page.goto(base+"/executions?id="+ids.old+"&project_id="+ids.project);
    await page.getByText(/本次记录未保存结构化断言预期/).waitFor({timeout:10000});
    assert.doesNotMatch(await summary.innerText(),/差额|99/);
    await page.route("**/api/executions/"+ids.old+"?*",route=>route.abort("failed"), {times:1});
    await summary.getByRole("button",{name:"定位失败行"}).click();
    const retry=page.getByRole("button",{name:"重试加载详情"});
    await retry.waitFor({timeout:8000});
    assert.equal(await summary.count(),0);
    await retry.click();
    await page.getByText(/本次记录未保存结构化断言预期/).waitFor({timeout:8000});
    await page.goto(base+"/executions?id="+ids.weak+"&project_id="+ids.project);
    const gap=page.locator(".outcome-warning");
    await gap.getByText(/仅确认受理/).waitFor({timeout:8000});
    assert.match(await page.locator(".el-drawer:visible").innerText(),/业务结果待核对/);
    assert.match(await page.locator(".el-drawer:visible").innerText(),/仅本步通过/);
    await page.screenshot({path:root+"/receipt-"+width+".png",animations:"disabled"});
    checks.push("receipt-warning-"+width);
    if (width<=768) {
      const lists=[
        ["testpoints","review_status=all","隔离语义测试点","测试点详情","业务语义核验"],
        ["requirements","review_status=all","合成同步需求","需求详情","需求证据"],
        ["testcases","case_type=api&status=all","隔离接口步骤 51","用例详情与编辑","来源测试点"],
      ];
      for (const [route,filter,title,dialogTitle,inside] of lists) {
        await page.goto(`${base}/${route}?project_id=${ids.project}&${filter}`);
        const row=page.locator(".el-table__body tr").filter({hasText:title}).first();
        await row.waitFor({timeout:10000});
        await settle(page);
        const cell=row.getByText(title,{exact:true}).first();
        assert.ok(await cell.evaluate(el=>{
          const r=el.getBoundingClientRect();
          const root=el.closest(".el-table__body-wrapper")?.getBoundingClientRect();
          return r.width>75 && r.left>=root.left && r.right<=root.right+1;
        }),route+" title must be readable next to selection and actions");
        const table=row.locator("xpath=ancestor::table[1]");
        assert.ok((await table.boundingBox()).width<=width,"no fixed column covering the title");
        await row.locator(".el-checkbox").click({timeout:5000});
        assert.ok(await row.getByRole("checkbox").isChecked());
        await page.getByText(/已选 1 条/).first().waitFor();
        if (width===390) {
          await page.setViewportSize({width:1250,height:900});
          await settle(page);
          assert.ok(await row.getByRole("checkbox").isChecked(),"selection survives orientation change");
          await page.setViewportSize({width,height:844});
          await settle(page);
          assert.ok(await row.getByRole("checkbox").isChecked(),"selection restored in narrow view");
        }
        await row.locator(".el-checkbox").click({timeout:5000});
        assert.equal(await row.getByRole("checkbox").isChecked(),false);
        await page.screenshot({path:root+"/"+route+"-list-"+width+".png",animations:"disabled"});
        await row.getByRole("button",{name:"详情",exact:true}).click();
        const dlg=page.getByRole("dialog",{name:dialogTitle,exact:true});
        await dlg.getByText(inside,{exact:true}).first().waitFor({timeout:10000});
        await settle(page);
        assert.ok((await dlg.boundingBox()).width>=width-24,dialogTitle+" must use the narrow viewport");
        assert.ok(await dlg.locator(".el-drawer__body").evaluate(el=>el.scrollWidth<=el.clientWidth+1),dialogTitle+" content must fit");
        await page.screenshot({path:root+"/"+route+"-detail-"+width+".png",animations:"disabled"});
        checks.push(route+"-responsive-"+width);
      }
    }
    await page.goto(base+"/reports?project_id="+ids.project);
    const gapPanel=page.locator(".module-panel");
    await gapPanel.waitFor({timeout:8000});
    assert.doesNotMatch(await gapPanel.innerText(),/当前范围内没有未覆盖需求/);
    assert.match(await gapPanel.innerText(),/未分模块.*1/);
    const traceBtn=page.getByRole("button",{name:/合成同步需求.*追溯链路/});
    await traceBtn.scrollIntoViewIfNeeded();
    await settle(page);
    const bounds=await traceBtn.boundingBox();
    assert.ok(bounds.x>=0 && bounds.x+bounds.width<=width);
    assert.ok(await traceBtn.evaluate(el=>!el.closest(".el-scrollbar__wrap")?.scrollLeft),"reach trace without horizontal scrolling");
    await page.screenshot({path:root+"/coverage-"+width+".png",animations:"disabled"});
    await page.route("**/api/reports/requirements/*/trace",r=>r.abort("failed"),{times:1});
    await traceBtn.click();
    const trace=page.getByRole("dialog",{name:"需求追溯"});
    await trace.getByText(/追溯加载失败/).waitFor({timeout:6000});
    await trace.getByRole("button",{name:"重试追溯"}).click();
    const pointLink=trace.locator("a.asset-origin").filter({hasText:"隔离语义测试点"});
    await pointLink.waitFor({timeout:6000});
    assert.equal((await pointLink.innerText()).replace(/\s/g,""),"隔离语义测试点编号"+ids.point);
    const pointUrl=new URL(await pointLink.getAttribute("href"),base);
    assert.equal(pointUrl.pathname,"/testpoints");
    assert.equal(pointUrl.searchParams.get("project_id"),String(ids.project));
    assert.equal(pointUrl.searchParams.get("testpoint_id"),String(ids.point));
    await settle(page);
    assert.ok(await trace.locator(".el-drawer__body").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
    await page.screenshot({path:root+"/trace-"+width+".png",animations:"disabled"});
    checks.push("coverage-trace-retry-"+width);
    assert.deepEqual(errors,[]);
    checks.push("diagnostic-"+width);
    await page.close();
  }
  // A project-list outage must never silently widen a deep link.
  for (const failure of ["first-page","later-page","duplicated-id"]) for (const [pageName,endpoint] of [
    ["executions","executions"],["e2e/runs","e2e/runs"],["testpoints","testpoints"],
    ["testcases","testcases"],["requirements","requirements"],["evaluations","evaluations/runs"],
  ]) {
    if (failure==="duplicated-id" && pageName!=="executions") continue;
    const scopePage=await browser.newPage({viewport:{width:390,height:844}});
    const requested=[];
    let interrupted=0;
    scopePage.on("request",request=>{
      const url=new URL(request.url());
      if(url.pathname==="/api/"+endpoint) requested.push(url.searchParams.get("project_id"));
    });
    const pages=[];
    await scopePage.route(url=>url.pathname==="/api/projects",route=>{
      const number=Number(new URL(route.request().url()).searchParams.get("page"));
      pages.push(number);
      if(failure==="first-page") {
        if(interrupted) return route.continue();
        interrupted++;
        return route.abort("failed");
      }
      // The server can cap the requested size. The linked project is on page two.
      const other={id:ids.project+5,name:"另一个项目"};
      const first={items:[other],total:2,page:1,size:1};
      if(number===1) return route.fulfill({json:first});
      if(number!==2) return route.abort("failed");
      if(!interrupted) {
        interrupted++;
        return failure==="later-page" ? route.abort("failed") : route.fulfill({json:{...first,page:2}});
      }
      return route.fulfill({json:{items:[{id:ids.project,name:"方案102隔离验收"}],total:2,page:2,size:1}});
    });
    const extras=pageName==="testcases"?"&case_type=api&status=all":pageName==="requirements"?"&review_status=all":"";
    await scopePage.goto(`${base}/${pageName}?project_id=${ids.project}${extras}`,{waitUntil:"networkidle"});
    await scopePage.getByRole("button",{name:"项目加载失败，重试"}).waitFor({timeout:6000});
    const expectedPages=failure==="first-page" ? [1] : [1,2];
    assert.deepEqual(pages,expectedPages);
    assert.equal(interrupted,1);
    assert.equal(new URL(scopePage.url()).searchParams.get("project_id"),String(ids.project),pageName);
    assert.deepEqual(requested,[],pageName+" must wait for scope");
    assert.equal(await scopePage.locator(".el-loading-mask:visible").count(),0,"failed scope must not spin indefinitely");
    assert.doesNotMatch(await scopePage.locator("body").innerText(),/还没有执行记录|当前项目还没有执行记录|暂无数据/);
    const [response] = await Promise.all([
      scopePage.waitForResponse(r=>new URL(r.url()).pathname==="/api/"+endpoint,{timeout:10000}),
      scopePage.getByRole("button",{name:"项目加载失败，重试"}).click({timeout:6000}),
    ]);
    assert.equal(response.status(),200,pageName+" retry must finish");
    const visibleValue={executions:"历史合成记录","e2e/runs":"还没有执行记录",testpoints:"隔离语义测试点",
      testcases:"隔离接口步骤 51",requirements:"合成同步需求",evaluations:"开始规则检查"}[pageName];
    await scopePage.waitForFunction(text=>document.body.innerText.includes("方案102隔离验收") &&
      document.body.innerText.includes(text) && !document.querySelector(".el-loading-mask"),visibleValue,{timeout:10000});
    await settle(scopePage);
    assert.ok(requested.length>0 && requested.every(value=>value===String(ids.project)),pageName+" loaded only the linked project: "+requested);
    assert.equal(new URL(scopePage.url()).searchParams.get("project_id"),String(ids.project));
    assert.deepEqual(pages,[...expectedPages,...expectedPages]);
    await scopePage.close();
    checks.push(pageName+"-scope-preserved-on-"+failure);
  }
  // A network error is not a deletion. Inspecting the same deep link must not fetch two snapshots.
  for (const [route,id,query,label,ready] of [
    ["testpoints",ids.point,"testpoint_id","测试点","周期不一致"],
    ["requirements",ids.req,"requirement_id","需求","需求证据"],
    ["testcases",51,"case_id","用例","隔离接口步骤 51"],
  ]) {
    const failedPage=await browser.newPage({viewport:{width:390,height:844}});
    const endpoint=`/api/${route}/${id}`;
    let attempts=0;
    await failedPage.route(url=>url.pathname===endpoint,route=>{
      attempts++;
      return attempts===1 ? route.abort("failed") : route.continue();
    });
    if (route==="requirements") {
      await failedPage.route("**/api/e2e/scenarios?*",r=>r.abort("failed"),{times:1});
    }
    await failedPage.goto(`${base}/${route}?project_id=${ids.project}&${query}=${id}`);
    const dlg=failedPage.getByRole("dialog",{name:label+"详情"+(route==="testcases"?"与编辑":""),exact:true});
    await dlg.getByText(/详情加载失败/).waitFor({timeout:8000});
    assert.doesNotMatch(await failedPage.locator("body").innerText(),/不存在或已删除/);
    assert.equal(new URL(failedPage.url()).searchParams.get(query),String(id));
    await dlg.getByRole("button",{name:"重试加载详情"}).click();
    await dlg.getByText(ready,{exact:true}).waitFor({timeout:8000});
    assert.equal(attempts,2,"one request per inspection, including the failed one");
    if (route==="requirements") {
      await dlg.getByText(/关联场景加载失败/).waitFor({timeout:8000});
      assert.doesNotMatch(await dlg.innerText(),/尚无关联 Web 场景/);
      await dlg.getByRole("button",{name:"重新加载场景"}).click();
      await dlg.getByText(/尚无关联 Web 场景/).waitFor({timeout:8000});
    }
    await failedPage.route(url=>url.pathname===endpoint,async route=>{
      const response=await route.fetch();
      const json=await response.json();
      if (json.requirement) json.requirement.id=999999;
      else json.id=999999;
      await route.fulfill({response,json});
    },{times:1});
    await failedPage.reload();
    await dlg.getByText(/返回的编号不一致/).waitFor({timeout:8000});
    assert.equal(await dlg.locator(".record-header:visible").count(),0);
    await dlg.getByRole("button",{name:"重试加载详情"}).click();
    await dlg.getByText(ready,{exact:true}).waitFor({timeout:8000});
    assert.equal(attempts,3,"mismatched object rejected, explicit reload reads fresh data once");
    checks.push(route+"-wrong-record-blocked");
    await failedPage.goto(`${base}/${route}?project_id=${ids.project}&${query}=999999`);
    await failedPage.getByText(/不存在或已删除/).waitFor({timeout:8000});
    await failedPage.waitForURL(url=>!url.searchParams.has(query),{timeout:5000});
    await failedPage.close();
    checks.push(route+"-offline-retry-real404");
  }
  const page=await browser.newPage({viewport:{width:1440,height:900}});
  await page.goto(base+"/testpoints?project_id="+ids.project+"&testpoint_id="+ids.point);
  await page.getByText("业务语义核验",{exact:true}).waitFor({timeout:15000});
  assert.ok(await page.getByText("周期不一致",{exact:true}).isVisible());
  const review=page.getByRole("dialog",{name:"测试点详情"});
  const approve=review.getByRole("button",{name:"通过并锁定",exact:true});
  assert.equal(await approve.isDisabled(),true,"conflicts cannot be approved");
  await review.getByRole("button",{name:"编辑",exact:true}).click();
  const editor=page.getByRole("dialog",{name:"编辑测试点"});
  await editor.waitFor({timeout:6000});
  assert.equal(await editor.getByRole("textbox",{name:"预期行为"}).isEditable(),false);
  await editor.getByRole("button",{name:"取消"}).click();
  await editor.waitFor({state:"hidden"});
  await page.getByRole("button",{name:"重新关联／修订预期"}).click();
  const dialog=page.getByRole("dialog",{name:"重新关联与语义核验"});
  await dialog.waitFor();
  await dialog.locator(".el-select").nth(0).click();
  await page.getByRole("option",{name:"同步周期规则",exact:true}).click();
  await dialog.locator(".el-select").nth(1).click();
  await page.getByRole("option",{name:"后续每小时自动同步一次",exact:true}).click();
  await dialog.getByRole("button",{name:"将原句填入预期"}).click();
  assert.equal(await dialog.getByRole("textbox").nth(0).inputValue(),"后续每小时自动同步一次");
  await dialog.getByRole("textbox").nth(1).fill("浏览器校准原文");
  await dialog.getByRole("button",{name:"预演",exact:true}).click();
  await dialog.getByText("核验一致",{exact:true}).waitFor();
  let stored=await (await page.request.get(base+"/api/testpoints/"+ids.point)).json();
  assert.equal(stored.expected_behavior,"后续每天自动同步一次","preview must not write");
  await dialog.getByRole("button",{name:"确认修改",exact:true}).click();
  await dialog.waitFor({state:"hidden"});
  stored=await (await page.request.get(base+"/api/testpoints/"+ids.point)).json();
  assert.equal(stored.expected_behavior,"后续每小时自动同步一次");
  assert.equal(stored.semantic_review.checks[0].eligible,true);
  await review.getByText("一致",{exact:true}).waitFor({timeout:8000});
  assert.equal(await approve.isEnabled(),true);
  await page.getByRole("button",{name:"提出澄清",exact:true}).click();
  const clarify=page.getByRole("dialog",{name:"提出澄清"});
  await clarify.getByRole("textbox").fill("合成同步的时区需核对");
  await clarify.getByRole("button",{name:"确定",exact:true}).click();
  await clarify.waitFor({state:"hidden"});
  const reqBefore=await (await page.request.get(base+"/api/requirements/"+ids.req)).json();
  assert.ok(reqBefore.clarifications.some(c=>c.question==="合成同步的时区需核对"));
  await page.getByRole("button",{name:"定位原文",exact:true}).click();
  await page.getByText("需求证据",{exact:true}).waitFor({timeout:15000});
  await page.getByText("后续每小时自动同步一次",{exact:true}).first().waitFor();
  await page.getByText("目标要求",{exact:true}).last().waitFor({timeout:10000});
  assert.ok(await page.getByText("目标要求",{exact:true}).last().isVisible());
  await page.screenshot({path:root+"/semantic-1440.png"});
  const classification=page.getByRole("button",{name:"改类",exact:true}).last();
  await classification.click();
  const classify=page.getByRole("dialog",{name:"人工语义改类"});
  await classify.locator(".el-select").click();
  await page.getByRole("option",{name:"待澄清",exact:true}).click();
  await classify.getByRole("textbox").last().fill("补充需要核对调度时区");
  await classify.getByRole("button",{name:"保存",exact:true}).click();
  await classify.waitFor({state:"hidden"});
  const reqAfter=await (await page.request.get(base+"/api/requirements/"+ids.req)).json();
  assert.ok(Object.values(reqAfter.requirement.semantic_review.manual_classifications).some(x=>x.kind==="clarify" && x.source_kind==="target"));
  stored=await (await page.request.get(base+"/api/testpoints/"+ids.point)).json();
  assert.equal(stored.semantic_review.checks[0].eligible,false);
  assert.equal(stored.semantic_review.checks[0].findings[0].code,"SOURCE_UNVERIFIED");
  await page.goto(base+"/testpoints?project_id="+ids.project+"&testpoint_id="+ids.point);
  await review.getByText("业务语义核验",{exact:true}).waitFor({timeout:10000});
  const reason=stored.semantic_review.checks[0].findings[0].reason;
  assert.ok(stored.approval_blocker?.length && reason?.length);
  await review.getByText(stored.approval_blocker,{exact:true}).waitFor({timeout:5000});
  await review.getByText(reason,{exact:true}).waitFor({timeout:5000});
  assert.equal(await approve.isDisabled(),true,"Unverified sources must block approval");
  await page.screenshot({path:root+"/semantic-stale.png"});
  checks.push("semantic-rebind-preview-commit-source-clarify-classify-invalidate");
  assert.equal(await count(),ids.count,"reading reports must not issue another business request");
  checks.push("no-business-replay");
  console.log(JSON.stringify({checks,originalCalls:ids.count,finalCalls:await count()}));
} finally {await browser.close();}
