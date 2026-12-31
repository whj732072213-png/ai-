// 由 scripts/verify-quality-flow.py 启动。临时库 + 本机 HTTP 服务，跨页检查不会运行用例。
import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import { chromium } from "playwright";

const [origin,raw,out]=process.argv.slice(2);
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/);
const seed=JSON.parse(raw);
const browser=await chromium.launch();
const log={checks:[],views:[],pagination:[]};
const role=(section,kind,name)=>section.getByRole(kind,{name,exact:true});
const link=(section,name)=>role(section,"link",name);
const button=(section,name)=>role(section,"button",name);
const shot=async (page,name)=>{
  await page.screenshot({path:out+"/"+name+".png",animations:"disabled"});
};
const coverage="/reports?project_id=101";
const quality="/quality?project_id=101";
const trace=page=>role(page,"dialog","需求追溯");
const focus=page=>role(page,"region","当前问题");
const title=(page,id)=>page.locator(".report-title").getByText(new RegExp("报告编号 "+id+" ")).waitFor();
const drawerHeading=async(page,n)=>{
  const dialog=trace(page);
  await dialog.getByRole("heading").filter({hasText:"编号 "+n}).first().waitFor();
  await dialog.locator(".next").waitFor();
  return dialog;
};
const search=page=>role(page,"textbox","搜索需求标题或编号");
const nav=page=>role(page,"navigation","执行与质量切换");
const params=page=>new URL(page.url()).searchParams;

async function fits(page,selectors) {
  const issues=await page.evaluate(s=>{
    const bad=[];
    for(const el of document.querySelectorAll(s)) {
      const rect=el.getBoundingClientRect();
      if (rect.width===0 || !rect.height) continue;
      if (el.scrollWidth>el.clientWidth+2 || rect.x < -1 || rect.right>innerWidth+1)
        bad.push([el.tagName,el.className,String(el.innerText).slice(0,28),el.scrollWidth-el.clientWidth]);
    }
    return bad;
  },selectors);
  assert.deepEqual(issues,[]);
}

async function exercise(name,test,expectedWrites=0) {
  const context=await browser.newContext({viewport:{width:1400,height:900},locale:"zh-CN",serviceWorkers:"block"});
  const page=await context.newPage();
  page.setDefaultTimeout(6500);
  const requests=[],errors=[];
  page.on("pageerror",err=>errors.push(err.message));
  page.on("request",req=>{
    const url=new URL(req.url());
    if(url.origin!==origin) errors.push("拒绝非本机访问");
    if(url.pathname.startsWith("/api/")) requests.push({method:req.method(),url});
  });
  await page.route("**/*",r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
  try {
    await test(page,requests);
    assert.deepEqual(errors,[]);
    const writes=requests.filter(r=>r.method!=="GET").map(r=>r.url.pathname);
    assert.deepEqual(writes,Array(expectedWrites).fill("/api/quality/check"));
    log.checks.push({name,requests:requests.length,writes});
    console.log(name,"OK");
  } catch(error) {
    console.error(name,page.url(),errors,(await page.locator("main").innerText()).slice(0,510));
    await shot(page,"error");
    throw error;
  } finally { await context.close(); }
}

async function pageStarts(page) {
  for (const width of [1400,390,320]) {
    const height=width>900?900:844;
    await page.setViewportSize({width,height});
    for (const [url,selector] of [[coverage,".detail-card"],["/quality?project_id=104",".issue-card"]]) {
      await page.goto(origin+url);
      const section=page.locator(selector);
      const first=section.locator("tr.el-table__row,article").first();
      const pagination=section.locator(".el-pagination");
      const start=await first.innerText();
      await pagination.locator(".btn-next").click();
      await pagination.locator("li.is-active").filter({hasText:"2"}).waitFor();
      assert.notEqual(await first.innerText(),start);
      const head=async()=>{
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const rect=await first.boundingBox();
        assert.ok(rect.y>=55 && rect.y+Math.min(rect.height,120)<height,selector+" "+width+" 翻页后第一条不可读 "+rect.y);
        assert.ok(await section.evaluate(el=>el.contains(document.activeElement) && !document.activeElement.closest(".el-pagination")));
        return Math.round(rect.y);
      };
      const y=await head();
      log.pagination.push({width,view:selector===".detail-card"?"reports":"quality",first:y});
      await section.getByText(/第 2 页/, {exact:false}).first().waitFor();
      if (width===390) await shot(page,selector.slice(1)+"-page2");
      if (selector===".detail-card") {
        await button(section,"逐条核对缺口（34）").click();
        const selected=await drawerHeading(page,14);
        await page.keyboard.press("Escape");
        await selected.waitFor({state:"hidden"});
      } else {
        await button(section,"开始处理").click();
        await focus(page).getByText(/当前第 21 \/ 1000 条/).waitFor();
        await focus(page).getByText("候补订单 21",{exact:true}).waitFor();
        await button(focus(page),"收起").click();
      }
      await pagination.locator(".btn-prev").click();
      await pagination.locator("li.is-active").filter({hasText:"1"}).waitFor();
      await head();
      assert.equal(await first.innerText(),start);
    }
  }
  await page.goto(origin+quality);
  await button(page,"查历史报告").click();
  const history=page.locator(".history");
  await history.locator(".el-pagination .btn-next").click();
  await history.getByText(new RegExp("^编号 "+seed.full+" · ")).waitFor();
  await history.locator(".el-loading-mask:visible").waitFor({state:"hidden"});
  await history.locator(".el-pagination .btn-prev").click();
  await history.getByText(new RegExp("^编号 "+seed.recent+" · ")).first().waitFor();
  const record=history.locator("article").first();
  await page.waitForFunction(()=>document.activeElement?.classList.contains("history-tools"));
  const top=(await record.boundingBox()).y;
  assert.ok(top>=55 && top<550);
}

async function backAndReload(page,requests) {
  await page.goto(origin+coverage);
  await search(page).fill("订单退款核对");
  const pager=page.locator(".detail-card .el-pagination");
  await pager.locator(".btn-next").click();
  await pager.locator("li.is-active").filter({hasText:"2"}).waitFor();
  await link(nav(page),"质量检查").click();
  await title(page,seed.recent);
  await page.goBack();
  await search(page).waitFor();
  assert.equal(await search(page).inputValue(),"订单退款核对");
  await pager.locator("li.is-active").filter({hasText:"2"}).waitFor();
  assert.doesNotMatch(await page.evaluate(()=>JSON.stringify(history.state)),/订单退款核对/);
  await page.goForward();
  await title(page,seed.recent);
  await button(page,"开始处理").click();
  await link(focus(page),"查看需求覆盖").click();
  const dialog=await drawerHeading(page,1);
  await button(dialog,"上一缺口").click();
  await drawerHeading(page,2);
  await page.waitForURL(url=>url.searchParams.has("coverage_ref") && !url.searchParams.has("focus_requirement"));
  await page.reload();
  await drawerHeading(page,2);
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  await page.waitForURL(url=>!url.searchParams.has("coverage_ref"));
  await page.reload();
  await link(page,"返回质量报告 "+seed.recent).waitFor();
  await search(page).waitFor();
  assert.equal(await dialog.count(),0);
  const copy=new URL(page.url());
  copy.searchParams.set("focus_requirement",String(seed.late));
  const before=requests.length;
  await page.goto(copy.href);
  await page.getByText(/关联的需求已不在本项目或链接已失效/).waitFor();
  assert.ok(!requests.slice(before).some(r=>r.url.pathname.endsWith("/"+seed.late+"/trace")));
  assert.equal(await dialog.count(),0);
  await page.goto(origin+coverage);
  await search(page).waitFor();
  assert.equal(await search(page).inputValue(),"","直接进页不套用之前的搜索");
}

async function startingPoints(page,requests) {
  const step=page.locator(".next-step");
  await page.goto(origin+"/reports?project_id=103");
  await button(page,"去上传文档").waitFor();
  assert.equal(await step.count(),0);
  await page.goto(origin+"/quality?project_id=103");
  await page.getByText("当前项目暂无报告，可执行质量检查",{exact:true}).waitFor();
  assert.equal(await page.locator(".report-title").count(),0);
  await page.goto(origin+"/reports?project_id=102");
  await button(step,"需求 "+seed.fresh+" · 准备验证").click();
  const dialog=await drawerHeading(page,seed.fresh);
  await button(dialog,"带入 1 条接口用例").waitFor();
  await shot(page,"ready");
  await page.goto(origin+"/reports?project_id=105");
  await button(step,"需求 "+seed.req105+" · 补测试点").click();
  await drawerHeading(page,seed.req105);
  await button(dialog,"为需求 "+seed.req105+" 补测试点").waitFor();
  await link(dialog,"查看这条需求的质量问题").click();
  await page.getByText(/本项目暂无全部资产报告/).waitFor();
  assert.equal(await page.locator(".report-title").count(),0);
  assert.ok(!requests.some(r=>r.url.pathname.endsWith("/quality/reports/"+seed.report105)));
  await page.goto(origin+"/quality?project_id=105");
  await title(page,seed.report105);
  await button(page,"查看最近的全部资产报告").click();
  await page.getByText(/本项目还没有全部资产报告/).waitFor();
  await title(page,seed.report105);
  await shot(page,"no-full");
  await page.goto(origin+coverage);
  await page.locator(".module-select").click();
  await role(page,"option","售后").click();
  await button(step,"核对需求 31").click();
  const req=role(page,"dialog","需求详情");
  await req.getByText("订单退款核对 31",{exact:true}).first().waitFor();
  assert.equal(params(page).get("project_id"),"101");
  assert.equal(params(page).get("requirement_id"),"31");
  await link(req,"返回需求覆盖报告").click();
  await drawerHeading(page,31);
  assert.match(await page.locator(".eyebrow").innerText(),/订单中心.*售后/);
}

async function largeReport(page) {
  await page.goto(origin+"/quality?project_id=104");
  await title(page,seed.report104);
  const card=page.locator(".issue-card");
  await card.locator(".warning").filter({hasText:/仅保留 1000 条明细/}).waitFor();
  const count=Number((await card.innerText()).match(/整份报告 (\d+) 条/)[1]);
  assert.ok(count>1000);
  log.truncated={total:count,saved:1000};
  assert.equal(await card.locator("tr.el-table__row").count(),20);
  await shot(page,"truncated");
  await button(card,"预览待办").click();
  const preview=role(page,"dialog","待办清单");
  const text=await role(preview,"textbox","待办清单内容").inputValue();
  assert.match(text,new RegExp("共 "+count+" 条（明细截断） · 保存 1000 条 · 跨页列入 1000 条"));
  assert.equal(text.split("\n").filter(line=>line.startsWith("问题 ")).length,1000);
  await button(preview,"关闭").click();
  await button(card,"开始处理").click();
  await focus(page).getByText(/当前第 1 \/ 1000 条/).waitFor();
  assert.equal(await page.locator(".details .score-grid").count(),0);
}

async function compactFilters(page) {
  await page.setViewportSize({width:390,height:844});
  await page.goto(origin+quality);
  await title(page,seed.recent);
  const card=page.locator(".issue-card");
  const row=card.locator("article").first();
  assert.ok((await row.boundingBox()).y<735,"手机首屏应能读到第一条问题");
  await button(card,"筛选问题").click();
  await card.locator(".el-select").filter({has:role(page,"combobox","问题等级")}).click();
  await role(page,"option","阻断").click();
  await button(card,"待处理 31").click();
  await button(card,"收起筛选").click();
  await card.locator(".active-filters").filter({hasText:/阻断.*待处理.*31 条/}).waitFor();
  await button(page,"查找问题").click();
  const box=role(card,"textbox","搜索质量问题");
  await box.fill("订单退款核对 13");
  await box.press("Enter");
  await focus(page).getByText("订单退款核对 13",{exact:true}).waitFor();
  await page.setViewportSize({width:320,height:760});
  await button(card,"重置筛选").click();
  await fits(page,"html,.filters,.active-filters,.issue-card .line");
  await row.waitFor();
  assert.equal(await box.inputValue(),"");
}

async function layouts(page) {
  for (const width of [1400,1024,768,390,320]) {
    await page.setViewportSize({width,height:width>=1000?900:844});
    for(const view of ["reports","quality"]) {
      const isReport=view==="reports";
      await page.goto(origin+(isReport?coverage:quality));
      const section=page.locator(isReport?".detail-card":".issue-card");
      await section.waitFor();
      const row=section.locator("tr.el-table__row, article").first();
      await row.waitFor();
      await page.evaluate(()=>document.fonts.ready);
      if (isReport) {
        assert.match(await row.innerText(),/退款清单重复回查/);
        assert.match(await page.locator(".next-step").innerText(),/排查需求 33/);
      } else {
        assert.match(await page.locator(".quality-overview").innerText(),/34 个对象/);
        assert.match(await section.innerText(),/135 条/);
      }
      const top=Math.round((await section.boundingBox()).y);
      const first=Math.round((await row.boundingBox()).y);
      log.views.push({view,width,top,first});
      if(width>=1024) assert.ok(first<760);
      await fits(page,"html,main,.quality-flow,.toolbar,.track,.toolbar button,.report-title,.report-actions,.detail-card,.issue-card,.next-actions,.history-tools,.analysis");
      await shot(page,view+"-"+width);
      const details=page.locator(isReport?"details.analysis":"details.details");
      await details.locator("summary").click();
      await page.locator(isReport?".coverage-flow":".report-row").first().waitFor();
      await fits(page,"html,main,.analysis,.coverage-flow,.details,.details .el-card,.report-panels");
      if (width===1400) await shot(page,view+"-stats");
    }
  }
}

async function navigation(page) {
  await page.goto(origin+coverage);
  await search(page).fill("订单退款核对");
  const pager=page.locator(".detail-card .el-pagination");
  await pager.locator(".btn-next").click();
  await pager.locator("li.is-active").filter({hasText:"2"}).waitFor();
  const first=page.locator(".detail-card tr.el-table__row").first();
  const position=await first.innerText();
  const menu=page.locator("aside");
  await link(menu,"质量检查").click();
  await title(page,seed.recent);
  assert.equal(params(page).get("project_id"),"101");
  const searchIssues=role(page,"textbox","搜索质量问题");
  await searchIssues.fill("REQ_DESCRIPTION_EMPTY");
  await page.locator(".issue-card .btn-next").click();
  await button(page.locator(".issue-card tr.el-table__row").first(),"处理").click();
  await focus(page).getByText("订单退款核对 21",{exact:true}).waitFor();
  await link(nav(page),"需求覆盖报告").click();
  await first.waitFor();
  await pager.locator("li.is-active").filter({hasText:"2"}).waitFor();
  assert.equal(await search(page).inputValue(),"订单退款核对");
  assert.equal(await first.innerText(),position);
  assert.doesNotMatch(decodeURIComponent(page.url()),/订单|REQ_DESCRIPTION_EMPTY/);
  await link(nav(page),"质量检查").click();
  await title(page,seed.recent);
  await focus(page).getByText("订单退款核对 21",{exact:true}).waitFor();
  assert.equal(await searchIssues.inputValue(),"REQ_DESCRIPTION_EMPTY");
  await link(menu,"需求覆盖报告").click();
  await pager.locator("li.is-active").filter({hasText:"2"}).waitFor();
  assert.equal(await search(page).inputValue(),"订单退款核对");
  await shot(page,"resume-page");
}

async function cross(page,requests) {
  await page.goto(origin+coverage);
  await page.locator(".module-select").click();
  await role(page,"option","退款清单").click();
  await page.locator(".detail-count").filter({hasText:"共 3 条"}).waitFor();
  await search(page).fill("退款清单");
  await page.locator(".status-tab").filter({hasText:"失败"}).click();
  await page.locator(".coverage-table tr.el-table__row").filter({hasText:"跨页核对"}).getByRole("button",{name:/追溯/}).click();
  const dialog=await drawerHeading(page,seed.late);
  await link(dialog,"查看这条需求的质量问题").click();
  await title(page,seed.full);
  await page.locator(".link-note").filter({hasText:"需求 "+seed.late}).waitFor();
  assert.ok(requests.some(r=>r.url.pathname==="/api/quality/reports" && r.url.searchParams.get("scope")==="all"));
  const issues=page.locator(".issue-card");
  const summary=await issues.locator(".link-note").innerText();
  assert.match(summary,/关联 [1-9]\d* 条问题/);
  await shot(page,"linked-findings");
  await button(issues,"开始处理").click();
  const current=focus(page);
  const original=await current.innerText();
  assert.match(original,/跨页核对/);
  assert.match(original,/当前第 1/);
  await link(current,"查看需求覆盖").click();
  await drawerHeading(page,seed.late);
  assert.equal(params(page).get("project_id"),"101");
  await shot(page,"linked-trace");
  await link(dialog,"返回质量报告 "+seed.full).click();
  await current.waitFor();
  assert.equal(await current.innerText(),original);
  assert.doesNotMatch(decodeURIComponent(page.url()),/跨页|退款/);
  await link(page,"返回需求覆盖报告").click();
  await drawerHeading(page,seed.late);
  assert.equal(await search(page).inputValue(),"退款清单");
  assert.match(await page.locator(".status-tab.active").innerText(),/失败/);
  assert.match(await page.locator(".eyebrow").innerText(),/订单中心.*退款清单/);
  assert.ok(!requests.some(r=>r.url.pathname.endsWith("/"+seed.fresh+"/trace") || r.url.pathname.endsWith("/quality/reports/"+seed.other)));
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  await button(page,"逐条核对缺口（2）").click();
  await drawerHeading(page,seed.repeated);
  await button(dialog,"下一缺口").click();
  await drawerHeading(page,seed.late);
  assert.ok(await button(dialog,"下一缺口").isDisabled());
}

async function history(page,requests) {
  await page.goto(origin+quality);
  await title(page,seed.recent);
  const list=page.locator(".history");
  await button(page,"查历史报告").click();
  await fits(page,".history .el-table .cell");
  assert.doesNotMatch(await list.innerText(),/功能用例 100/);
  await list.locator(".el-pagination .btn-next").click();
  await list.locator("li.is-active").filter({hasText:"2"}).waitFor();
  await list.getByText("编号 "+seed.full,{exact:true}).waitFor();
  await list.locator(".history-tools .el-select").click();
  await role(page,"option","全部资产").click();
  const id=role(page,"textbox","查找报告编号");
  await id.fill("#"+seed.full);
  await id.press("Enter");
  await list.getByText(/历史报告 · 1 份/).waitFor();
  await title(page,seed.recent);
  await button(list,"查看").click();
  await title(page,seed.full);
  await page.reload();
  await title(page,seed.full);
  assert.equal(await id.inputValue(),String(seed.full));
  assert.equal(params(page).get("history_scope"),"all");
  await button(page,"查历史报告").click();
  await list.locator(".el-select").waitFor();
  await list.locator(".el-select__selected-item").filter({hasText:"全部资产"}).waitFor();
  await list.locator(".el-loading-mask:visible").waitFor({state:"hidden"});
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await shot(page,"history");
  await id.fill("1e6");
  const size=requests.length;
  await id.press("Enter");
  await list.getByText(/请输入有效的报告编号/).waitFor();
  assert.equal(requests.length,size);
  await id.fill(String(seed.other));
  await id.press("Enter");
  await list.getByText("没有符合条件的历史报告",{exact:true}).waitFor();
  await title(page,seed.full);
  assert.ok(!requests.some(r=>r.url.pathname.endsWith("/quality/reports/"+seed.other)));
  await button(list,"清除条件").click();
  await list.getByText(/历史报告 · 25 份/).waitFor();
  await page.goto(origin+quality);
  await title(page,seed.recent);
  await button(page,"查看最近的全部资产报告").click();
  await title(page,seed.full);
  await role(page,"textbox","搜索质量问题").fill("订单退款核对 13");
  await button(page,"开始处理").click();
  const selected=focus(page);
  await selected.getByText("订单退款核对 13",{exact:true}).waitFor();
  for (const width of [1400,320]) {
    await page.setViewportSize({width,height:840});
    await button(page,"查历史报告").click();
    await list.getByText("正在查看",{exact:true}).waitFor();
    await fits(page,".history-tools,.history-tools button,.history-tools .el-select,.history-tools .el-input");
    if (width===320) await shot(page,"history-phone");
    const previous=requests.length;
    if (width===1400) await button(list,"查看").click();
    else await button(list,"回到报告 "+seed.full).click();
    await selected.getByText("订单退款核对 13",{exact:true}).waitFor();
    assert.ok(await selected.evaluate(el=>el===document.activeElement && el.getBoundingClientRect().top<innerHeight));
    assert.equal(requests.length,previous);
    assert.equal(await role(page,"textbox","搜索质量问题").inputValue(),"订单退款核对 13");
  }
}

async function invalid(page,requests) {
  for(const view of ["reports","quality"]) {
    for(const value of ["999999","1e2","0&project_id=101","",...(view==="quality"?["-1"]:[])]) {
      await page.goto(origin+"/"+view+"?project_id="+value);
      await page.locator(".quality-flow .invalid").waitFor();
      assert.equal(await page.locator(".quality-overview,.detail-card,.history").count(),0);
      assert.equal(await button(page,"执行质量检查").count(),0);
    }
  }
  assert.ok(requests.every(r=>r.url.pathname==="/api/projects"));
  await shot(page,"invalid");
  await page.locator(".toolbar .el-select").first().click();
  await role(page,"option","票务新项目").click();
  await page.getByText(/当前项目暂无报告/).waitFor();
  assert.equal(params(page).get("project_id"),"103");
  await link(nav(page),"需求覆盖报告").click();
  await page.getByText("这个范围还没有需求",{exact:true}).waitFor();
  assert.ok(!requests.some(r=>r.url.pathname.includes("/reports/") && r.url.searchParams.get("project_id")==="0"));
}

async function checklists(page) {
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,"clipboard",{configurable:true,value:{writeText:async()=>{ throw Error("denied"); }}});
  });
  const preview=role(page,"dialog","待办清单");
  const content=role(preview,"textbox","待办清单内容");
  async function download(filename) {
    const pending=page.waitForEvent("download");
    await button(preview,"下载文本").click();
    const file=await pending;
    await file.saveAs(out+"/"+filename);
    assert.equal(await readFile(out+"/"+filename,"utf8"),await content.inputValue());
  }
  await page.goto(origin+coverage);
  await button(page,"预览待办").click();
  const all=await content.inputValue();
  assert.match(all,/跨页匹配 34 条 · 列入 34 条/);
  assert.match(all,/需求 32 .*接口执行 2 \/ 结果 120/);
  assert.match(all,/需求 1 ·/);
  assert.doesNotMatch(all,/核对订单|订单退款核对|退款清单|127\.0\.0\.1|SECRET/);
  await shot(page,"coverage-checklist");
  await download("coverage.txt");
  await button(preview,"复制清单").click();
  await preview.getByText(/浏览器没有允许复制/).waitFor();
  assert.ok(await content.evaluate(el=>el.selectionStart===0 && el.selectionEnd===el.value.length));
  await preview.locator(".el-checkbox").click();
  assert.match(await content.inputValue(),/退款清单跨页核对/);
  await button(preview,"关闭").click();
  await preview.waitFor({state:"hidden"});
  await search(page).fill("#"+seed.late);
  await button(page,"预览待办").click();
  assert.match(await content.inputValue(),/列入 1 条/);
  assert.doesNotMatch(await content.inputValue(),/需求 33 |退款清单|#32/);
  await button(preview,"关闭").click();
  await page.goto(origin+quality);
  await title(page,seed.recent);
  await role(page,"textbox","搜索质量问题").fill("REQ_DESCRIPTION_EMPTY");
  await button(page,"预览待办").click();
  assert.match(await content.inputValue(),/跨页列入 31 条/);
  const other=await page.context().newPage();
  try {
    await other.goto(origin+quality);
    await button(other,"开始处理").click();
    await button(focus(other),"暂缓").click();
    await role(other,"textbox","暂缓原因").fill("不外传的内部原因");
    await button(other,"保存暂缓").click();
    await preview.getByText(/明细或标记已变化/).waitFor();
    assert.ok(await button(preview,"下载文本").isDisabled());
    assert.ok(await button(preview,"复制清单").isDisabled());
    await button(preview,"更新预览").click();
    assert.match(await content.inputValue(),/问题 1 .*已暂缓/);
    assert.doesNotMatch(await content.inputValue(),/不外传|订单退款核对/);
    await download("quality.txt");
    await shot(page,"quality-checklist");
    await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{configurable:true,value:{
      writeText:async text=>{ window.copiedText=text; },
    }}));
    await button(preview,"复制清单").click();
    await page.getByText("已复制 31 条待办",{exact:true}).waitFor();
    assert.equal(await page.evaluate(()=>window.copiedText),await content.inputValue());
    await preview.locator(".el-checkbox").click();
    assert.match(await content.inputValue(),/订单退款核对 1.*需求描述为空/);
    assert.doesNotMatch(await content.inputValue(),/不外传/);
    await preview.locator(".el-checkbox").click();
    await page.locator(".el-message:visible").last().waitFor({state:"hidden"});
  } finally { await other.close(); }
  await page.setViewportSize({width:320,height:780});
  await fits(page,"html,.el-dialog,.checklist,.actions");
  await shot(page,"checklist-phone");
}

async function lateResponses(page,requests) {
  let release;
  const ready=new Promise(resolve=>{release=resolve;});
  const pattern="**/api/quality/reports?*";
  await page.route(pattern,async route=>{
    const url=new URL(route.request().url());
    if (url.searchParams.get("project_id")==="101" && url.searchParams.get("scope")==="all") {
      const result=await route.fetch();
      await ready;
      await route.fulfill({response:result});
    } else await route.continue();
  });
  await page.goto(origin+quality);
  await title(page,seed.recent);
  const slow=page.waitForRequest(req=>req.url().includes("/quality/reports?") && req.url().includes("scope=all"));
  await button(page,"查看最近的全部资产报告").click();
  await slow;
  await page.locator(".toolbar .el-select").first().click();
  await role(page,"option","物流服务").click();
  await title(page,seed.other);
  const late=page.waitForResponse(req=>req.url().includes("/quality/reports?") && req.url().includes("scope=all"));
  release();
  await (await late).finished();
  await page.waitForLoadState("networkidle");
  await title(page,seed.other);
  assert.equal(params(page).get("project_id"),"102");
  assert.ok(!requests.some(r=>r.url.pathname==="/api/quality/reports/"+seed.full));
  await page.route("**/api/quality/reports/"+seed.recent,async route=>{
    const response=await route.fetch();
    const data=await response.json();
    data.sections.issue_summary.total++;
    await route.fulfill({response,json:data});
  });
  await page.goto(origin+quality);
  await page.getByText(/报告与所选记录或问题汇总不符/).waitFor();
  assert.equal(await page.locator(".issue-card,.report-title").count(),0);
  await shot(page,"bad-counts");
}

async function recheck(page) {
  await page.goto(origin+quality);
  await title(page,seed.recent);
  await button(page,"开始处理").click();
  const panel=focus(page);
  await button(panel,"暂缓").click();
  await role(page,"textbox","暂缓原因").fill("等待独立回执");
  await button(page,"保存暂缓").click();
  await button(panel,"标为已处理待复查").click();
  await button(page,"暂缓 1").click();
  await page.locator(".issue-card").getByText("等待独立回执",{exact:true}).first().waitFor();
  assert.doesNotMatch(decodeURIComponent(page.url()),/等待/);
  const response=page.waitForResponse(r=>r.url().endsWith("/api/quality/check"));
  await button(page,"按原范围复查").click();
  const result=await response;
  assert.deepEqual(result.request().postDataJSON(),{project_id:101,scope:"requirement",trigger:"manual",recheck_of:seed.recent});
  const data=await result.json();
  await title(page,data.id);
  await role(page,"region","复查变化").getByText(/仍有/).first().waitFor();
  await page.locator(".el-message:visible").last().waitFor({state:"hidden"});
  await shot(page,"recheck");
  await button(page,"回看原报告").click();
  await title(page,seed.recent);
  await button(page,"暂缓 1").waitFor();
}

try {
  await exercise("跨页能看到首条，列表焦点和历史翻页可继续",pageStarts);
  await exercise("浏览器后退、前进、移动后刷新和错绑拦截",backAndReload);
  await exercise("千条明细、截断提示和跨页预览",largeReport);
  await exercise("空项目、未执行、补设计和没有全部资产报告",startingPoints);
  await exercise("手机筛选、精确查找和重置",compactFilters);
  await exercise("两页首屏、评分与分布",layouts);
  await exercise("侧栏和页内切换、两种末页筛选",navigation);
  await exercise("同名跨项目、单条追溯和原范围返回",cross);
  await exercise("历史分页、编号、范围和刷新",history);
  await exercise("无效项目、不支持的未归属及重新选择",invalid);
  await exercise("慢响应不串项目，数量矛盾不展示",lateResponses);
  await exercise("清单跨页、下载、复制受限和并发标记",checklists);
  await exercise("暂缓、处理和原范围复查",recheck,1);
  await writeFile(out+"/verification.json",JSON.stringify(log,null,2));
} finally { await browser.close(); }
