// 由 scripts/verify-automation-quality.py 启动。独立数据库、本机回环、阻止所有外部请求。
import assert from "node:assert/strict";
import { chromium } from "playwright";

const [origin, data, out, ...selected] = process.argv.slice(2);
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const sample = JSON.parse(data);
const browser = await chromium.launch({ headless: true });
const button = (scope, name) => scope.getByRole("button", {name, exact: true});
const desktop = {width: 1440, height: 980};
const phone = {width: 390, height: 844};
async function noOverflow(region) {
  assert.ok(await region.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "区域横向溢出 " + region);
}
async function exercise(name, verify) {
  if (selected.length && !selected.includes(name)) return;
  const context = await browser.newContext({viewport: desktop, acceptDownloads: true});
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push("外部请求");
    return route.abort();
  });
  try {
    await verify(page);
    assert.deepEqual(errors, []);
    console.log(name, "OK");
  } catch (error) {
    console.error(page.url(), errors, (await page.locator("body").innerText()).slice(-920));
    await page.screenshot({path: out + "/" + name + "-error.png", animations: "disabled"});
    throw error;
  } finally { await context.close(); }
}

async function webReview(page) {
  const { suite, env, scenes } = sample.web;
  const url = origin + "/e2e/runs?project_id=101&suite=" + suite + "&check_env=" + env + "&check_mode=regression";
  const plan = page.getByRole("region", {name:"执行前检查"});
  const dialog = page.locator(".el-dialog:visible");
  const drawer = page.locator(".scenario-editor:visible");
  const writes = [];
  page.on("request", r => { if (r.method() !== "GET") writes.push(new URL(r.url()).pathname); });
  await page.goto(url);
  await plan.getByText(/可执行 1 · 跳过 2 · 阻塞 1/).waitFor();
  assert.ok(await button(dialog, "执行").isDisabled());
  await dialog.screenshot({path:out + "/web-preflight.png", animations:"disabled"});
  await page.setViewportSize(phone);
  await noOverflow(plan);
  await noOverflow(dialog);
  await plan.getByText(/共 4 项/).waitFor();
  await dialog.screenshot({path:out + "/web-preflight-phone.png", animations:"disabled"});
  const selected=plan.locator("ol li[aria-current='step']");
  for (const [action, index] of [["定位跳过",2],["定位跳过",3],["定位阻塞",1]]) {
    await button(plan,action).click();
    await selected.getByText(new RegExp("第 "+index+" 项")).waitFor();
    assert.ok(await selected.evaluate(el=>{
      const list=el.parentElement.getBoundingClientRect(), item=el.getBoundingClientRect();
      return item.top>=list.top-1 && item.bottom<=list.bottom+1;
    }), "在窄屏上可见 "+index);
  }
  assert.deepEqual(writes,[]);
  await dialog.screenshot({path:out + "/web-preflight-located.png", animations:"disabled"});
  await button(plan,"重新检查").click();
  await plan.getByText(/可执行 1 · 跳过 2 · 阻塞 1/).waitFor();
  assert.equal(await selected.count(),0);
  await noOverflow(plan);
  await page.setViewportSize(desktop);
  await button(plan, "去审核").first().click();
  await drawer.getByText(/1\/3 · 前置、主体/).waitFor();
  await drawer.locator("summary").filter({hasText:"场景信息"}).click();
  await drawer.locator(".el-switch__core").first().click();
  await drawer.getByText(/未保存的修改/).waitFor();
  await button(drawer,"下一条").click();
  await button(page,"继续编辑").click();
  assert.equal(Number(new URL(page.url()).searchParams.get("scenario_id")), scenes[0]);
  assert.ok(await button(drawer,"审核并继续").isDisabled());
  await drawer.locator(".el-switch__core").first().click();
  await drawer.getByPlaceholder("这个场景验证什么业务结果（可选）").fill("订单创建前应显示正确的测试账号。");
  await button(drawer,"保存场景").click();
  await drawer.getByText("已保存", {exact:true}).waitFor();
  await page.locator(".el-message:visible").first().waitFor({state:"hidden"});
  await drawer.locator("summary").filter({hasText:"场景信息"}).click();
  await drawer.locator(".step-head").first().scrollIntoViewIfNeeded();
  await drawer.screenshot({path:out + "/web-review.png", animations:"disabled"});
  await page.setViewportSize(phone);
  await noOverflow(drawer.locator(".editor-body"));
  await noOverflow(drawer.locator(".editor-footer"));
  await drawer.screenshot({path:out + "/web-review-phone.png", animations:"disabled"});
  await button(drawer, "展开全部").click();
  await noOverflow(drawer.locator(".editor-body"));
  await page.setViewportSize(desktop);
  for (const i of [0,1]) {
    await button(drawer,"审核并继续").click();
    await button(page.locator(".el-message-box:visible"), "确定").click();
    await drawer.getByText(new RegExp((i+2) + "/3 · ")).waitFor();
  }
  await button(drawer,"返回执行前检查").click();
  await plan.getByText(/可执行 4 · 跳过 0 · 阻塞 0/).waitFor();
  await button(plan,"查看末项").click();
  await selected.getByText(/第 4 项 · 清理/).waitFor();
  await button(plan,"回到首项").click();
  await selected.getByText(/第 1 项 · 前置/).waitFor();
  assert.ok(await button(dialog,"执行").isEnabled());
  assert.equal(new URL(page.url()).searchParams.get("check_env"), String(env));
  assert.equal(new URL(page.url()).searchParams.get("check_mode"), "regression");
  assert.deepEqual(writes, ["/api/e2e/scenarios/" + scenes[0], "/api/e2e/scenarios/" + scenes[0] + "/approve",
    "/api/e2e/scenarios/" + scenes[1] + "/approve"]);
  await page.locator(".el-message:visible").last().waitFor({state:"hidden",timeout:8000});
  await dialog.screenshot({path:out + "/web-ready.png", animations:"disabled"});
}
// 只有完成了前一阶段的只读预检和审核断言，才在独立站点真正启动。
async function runReviewedSuite(page) {
  const {suite,env}=sample.web;
  const plan=page.getByRole("region",{name:"执行前检查"});
  const dialog=page.locator(".el-dialog:visible");
  const drawer=page.locator(".el-drawer:visible");
  page.setDefaultTimeout(11000);
  await page.goto(origin+"/e2e/runs?project_id=101&suite="+suite+"&check_env="+env+"&check_mode=regression");
  await plan.getByText(/可执行 4 · 跳过 0 · 阻塞 0/).waitFor();
  const received=page.waitForResponse(r=>r.request().method()==="POST" && new URL(r.url()).pathname==="/api/e2e/runs");
  await button(dialog,"执行").click();
  const response=await received;
  assert.ok(response.ok(),"执行未提交 "+response.status());
  const run=(await response.json()).run_id;
  await drawer.getByText("执行报告 #"+run,{exact:true}).waitFor();
  await drawer.getByText(/本次回归通过/).first().waitFor({timeout:45000});
  await drawer.getByText(/前置 1 过.*主体 2 过.*链路清理 1 过/).first().waitFor();
  await drawer.screenshot({path:out+"/web-reviewed-run.png",animations:"disabled"});
}
async function apiRegression(page) {
  const url = origin + "/executions?project_id=101&environment_id=" + sample.api.env;
  const writes = [], previews = [];
  page.on("request", r => {
    if (r.method() !== "GET") {
      writes.push(new URL(r.url()).pathname);
      if (r.url().endsWith("/preview?include_diagnostics=true")) previews.push(r.postDataJSON());
    }
  });
  await page.goto(url);
  const size=page.getByRole("combobox",{name:"执行记录每页条数"});
  await size.press("Enter");
  await page.getByRole("option",{name:"50条/页",exact:true}).click();
  await page.waitForURL(u=>u.searchParams.get("size")==="50" && u.searchParams.get("page")==="1");
  await page.keyboard.press("Escape");
  await button(page,"选择接口用例").click();
  const picker = page.getByRole("dialog", {name:"选择接口用例"});
  await picker.getByText("核实订单明细 60",{exact:true}).waitFor();
  await picker.locator("tr.el-table__row").first().locator(".el-checkbox").click();
  await picker.locator(".btn-next").click();
  await picker.getByText("核实订单明细 40",{exact:true}).waitFor();
  await picker.locator("tr.el-table__row").first().locator(".el-checkbox").click();
  const search = picker.getByPlaceholder("编号、名称、模块、接口路径");
  await search.fill("/orders/verify-8");
  await search.press("Enter");
  await picker.getByText("核实订单明细 8",{exact:true}).waitFor();
  await picker.locator("tr.el-table__row").first().locator(".el-checkbox").click();
  await button(picker,"只看已选").click();
  await picker.getByText("核实订单明细 40",{exact:true}).waitFor();
  assert.equal(await picker.locator("tr.el-table__row").count(),3);
  await picker.screenshot({path:out+"/api-choices.png",animations:"disabled"});
  await button(picker,"清空待选").click();
  await button(picker,"撤销清空").click();
  await picker.getByText(/待执行选择 3 条/).waitFor();
  await button(picker,"使用选定用例").click();
  await page.getByText("精确选择 3 条",{exact:true}).waitFor();
  await button(page,"保存组合").click();
  const save = page.getByRole("dialog", {name:"保存回归组合"});
  await save.getByPlaceholder("例如 订单创建、回查与取消").fill("订单三项");
  await button(save,"保存").click();
  await save.waitFor({state:"hidden"});
  await page.goto(url);
  await button(page,"常用组合（1）").click();
  const library = page.getByRole("dialog",{name:"常用回归组合"});
  const selectedChoices = url => url.pathname === "/api/executions/choices" && url.searchParams.has("ids");
  for (const state of ["missing","version","foreign"]) {
    await page.route(selectedChoices, async route => {
      const response = await route.fetch();
      const json = await response.json();
      const row = json.items.find(item => item.id === 40);
      if (state === "version") row.version++;
      if (state === "foreign") row.project_id++;
      if (state === "missing") { json.items = json.items.filter(item => item !== row); json.total--; }
      await route.fulfill({response,json});
    });
    await button(library,"核对").click();
    const apply = button(library,"应用到待执行清单");
    if (state === "foreign") {
      await library.getByText(/无法核对组合/).waitFor();
      assert.equal(await apply.count(),0);
    } else {
      await library.getByText(state === "missing" ? /#40 已删除/ : /#40 由 v/).waitFor();
      assert.ok(await apply.isDisabled());
      if (state === "version") {
        await library.getByText("已核对差异，改用当前版本").click();
        assert.ok(await apply.isEnabled());
      }
    }
    await page.unroute(selectedChoices);
  }
  await button(library,"核对").click();
  await library.getByText(/编号和用例版本一致/).waitFor();
  await library.screenshot({path:out+"/api-combo.png", animations:"disabled"});
  await button(library,"应用到待执行清单").click();
  await page.getByText("精确选择 3 条",{exact:true}).waitFor();
  async function preview(ids) {
    await button(page,"开始执行").click();
    const box = page.locator(".el-message-box:visible");
    await box.getByText("确认接口执行范围").waitFor();
    assert.deepEqual(previews.at(-1).case_ids,ids);
    await button(box,"返回检查").click();
    await box.waitFor({state:"hidden"});
  }
  await preview([8,40,60]);
  const drawer = page.locator(".run-detail-drawer:visible");
  await page.goto(url+"&id=2");
  await button(drawer,"对比上次执行").click();
  await button(drawer,"仍失败 1").click();
  await drawer.getByText("用例 #60",{exact:true}).first().waitFor();
  assert.equal(await button(drawer,"新增失败 1").count(),1);
  assert.equal(await button(drawer,"已恢复 1").count(),1);
  const compare=drawer.getByRole("region",{name:"接口复测与对比"});
  async function checkBaseline(id,caseId,result) {
    const link=compare.getByRole("link",{name:/查看基准结果/});
    assert.equal(await link.count(),1);
    const expected=new URL(await link.getAttribute("href"),origin);
    assert.deepEqual(Object.fromEntries(expected.searchParams),{id:String(id),project_id:"101",result_id:String(result),result_case:String(caseId)});
    assert.equal(expected.pathname,"/executions");
    assert.equal(await link.getAttribute("target"),"_blank");
    const [previous]=await Promise.all([page.waitForEvent("popup"),link.click()]);
    try {
      await previous.locator('[data-result-id="'+result+'"].located-result').waitFor({timeout:12000});
      await previous.getByText("执行详情 #"+id,{exact:true}).waitFor();
      assert.equal(new URL(previous.url()).origin,origin);
    } finally {await previous.close();}
  }
  await checkBaseline(1,60,60);
  await button(compare,"待核实 1").click();
  await compare.getByText("用例 #10",{exact:true}).waitFor();
  await compare.getByText(/基准通过缺少业务结果证据/).waitFor();
  await checkBaseline(1,10,10);
  await compare.screenshot({path:out+"/api-compare-gap.png",animations:"disabled"});
  await button(compare,"仍失败 1").click();
  await page.setViewportSize(phone);
  await noOverflow(compare);
  await compare.screenshot({path:out+"/api-compare-phone.png",animations:"disabled"});
  await page.setViewportSize(desktop);
  await drawer.locator(".review").screenshot({path:out+"/api-compare.png",animations:"disabled"});
  await button(drawer,"查看本次结果").click();
  const pageTwo=u=>u.pathname==="/api/executions/2" && u.searchParams.get("page")==="2";
  await drawer.locator('[data-result-id="120"].located-result').waitFor();
  await compare.getByRole("link",{name:/查看基准结果/}).waitFor();
  assert.equal(await button(compare,"仍失败 1").getAttribute("aria-pressed"),"true");
  await page.route(pageTwo,async route=>{
    const r=await route.fetch();const json=await r.json();
    json.results.at(-1).case_id=1;
    await route.fulfill({response:r,json});
  },{times:1});
  await button(compare,"查看本次结果").click();
  await page.getByText(/结果位置或所属用例已变化/).first().waitFor();
  await page.unroute(pageTwo);
  await compare.getByRole("link",{name:/查看基准结果/}).waitFor();
  await button(compare,"查看本次结果").click();
  await drawer.locator('[data-result-id="120"].located-result').waitFor();
  await button(drawer,"复测失败与异常").click();
  await button(drawer,"带入待执行清单").click();
  await drawer.waitFor({state:"hidden"});
  await page.getByText("精确选择 2 条",{exact:true}).waitFor();
  await preview([5,60]);
  await page.goto(url + "&id=4");
  await button(drawer,"对比上次执行").click();
  await button(compare,"新增失败 1").click();
  await checkBaseline(3,2,123);
  await button(compare,"查看本次结果").click();
  await drawer.locator('[data-result-id="127"].located-result').waitFor();
  await compare.getByText("第 3 步 · 用例 #2",{exact:true}).waitFor();
  await button(drawer,"复测整条业务链").click();
  await drawer.getByText(/#1 → #2 → #2 → #3/).waitFor();
  await button(drawer,"带入待执行清单").click();
  await drawer.waitFor({state:"hidden"});
  await page.getByText("order_id ← 第 1 步", {exact:true}).first().waitFor();
  await button(page,"上移").nth(3).click();
  await button(page,"恢复初始顺序").click();
  await page.waitForFunction(()=>!new URL(location.href).searchParams.has("order"));
  assert.equal(await page.locator(".sequence-steps tr.el-table__row").count(), 4);
  await page.locator(".execution-setup").screenshot({path:out+"/api-retry.png",animations:"disabled"});
  await preview([1,2,2,3]);
  await page.setViewportSize({width:320,height:760});
  const order=page.getByRole("region",{name:"编排接口步骤"});
  const step=n=>order.locator('[data-sequence-index="'+n+'"]');
  const waitOrder=ids=>page.waitForFunction(expected=>
    [...document.querySelectorAll("[data-sequence-index]")].map(el=>el.dataset.sequenceId).join(",")===expected,ids.join(","));
  await waitOrder([1,2,2,3]);
  await noOverflow(order);
  await button(step(4),"移至").click();
  const to=order.getByRole("textbox",{name:"目标步号"});
  await to.fill("0");
  await to.press("Enter");
  await order.getByText(/请输入 1 至 4 的整数/).waitFor();
  await to.fill("1");
  await to.press("Enter");
  await waitOrder([3,1,2,2]);
  await page.waitForFunction(()=>document.activeElement?.getAttribute("data-sequence-index")==="1");
  await order.evaluate(el=>el.scrollIntoView({block:"center"}));
  await order.screenshot({path:out+"/api-arrange-phone.png",animations:"disabled"});
  await button(order,"撤销上一步").click();
  await waitOrder([1,2,2,3]);
  await button(step(2),"重复").click();await waitOrder([1,2,2,2,3]);
  await button(step(3),"移除").click();await waitOrder([1,2,2,3]);
  await button(step(4),"移除").click();await waitOrder([1,2,2]);
  await page.getByText("精确选择 2 条",{exact:true}).waitFor();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("data-sequence-index")==="3");
  await preview([1,2,2]);
  await button(order,"撤销上一步").click();
  await waitOrder([1,2,2,3]);
  await page.getByText("复测来源 #4",{exact:true}).waitFor();
  await order.getByText("order_id ← 第 1 步",{exact:true}).first().waitFor();
  assert.equal(await button(order,"撤销上一步").count(),0);
  await page.setViewportSize(phone);
  await noOverflow(page.locator(".execution-setup"));
  await button(page,"选择接口用例").click();
  await button(picker,"只看已选").click();
  await picker.getByText("创建订单",{exact:true}).waitFor();
  await noOverflow(picker);
  await button(picker,"使用选定用例").click();
  await picker.waitFor({state:"hidden"});
  await preview([1,2,2,3]);
  // 不允许通过缩小范围绕过已失效的原选择。撤销也必须重新核对来源。
  const oldRef=new URL(page.url()).searchParams.get("selection_ref");
  await button(step(4),"移除").click();await waitOrder([1,2,2]);
  const newRef=new URL(page.url()).searchParams.get("selection_ref");
  assert.notEqual(newRef,oldRef);
  await page.evaluate(ref=>sessionStorage.removeItem("api-selection:"+ref),oldRef);
  await button(order,"撤销上一步").click();
  await page.getByText(/原选择已失效，当前顺序未改变/).waitFor();
  await waitOrder([1,2,2]);
  await page.evaluate(ref=>sessionStorage.removeItem("api-selection:"+ref),newRef);
  await button(step(1),"移除").click();
  await page.getByText(/选例已失效，请重新选择/).first().waitFor();
  assert.ok(await button(page,"开始执行").isDisabled());
  assert.equal(new URL(page.url()).searchParams.get("selection_ref"),newRef);
  // 上限下移动第 200 步，不展开为独立用例、不丢重复次数；空 order 必须显式恢复。
  const long=[1,...Array(198).fill(2),3];
  const limitRef=await page.evaluate(initialOrder=>{
    const ref=crypto.randomUUID();
    sessionStorage.setItem("api-selection:"+ref,JSON.stringify({
      schema:1,projectId:101,createdAt:Date.now(),caseIds:[1,2,3],initialOrder,
    }));
    return ref;
  },long);
  await page.setViewportSize({width:320,height:820});
  let nameReads=0;
  page.on("request",request=>{if (selectedChoices(new URL(request.url()))) nameReads++;});
  await page.goto(url+"&mode=sequence&selection_ref="+limitRef+"&order=");
  await page.getByText(/步骤顺序格式无效/).waitFor();
  await button(page,"恢复初始顺序").click();
  await waitOrder(long);
  await step(200).getByText("核对订单状态").waitFor();
  const readsBeforeMove=nameReads;
  assert.ok(await button(step(200),"重复").isDisabled());
  await button(step(200),"移至").click();
  await to.fill("201");await to.press("Enter");
  await order.getByText(/请输入 1 至 200 的整数/).waitFor();
  await to.fill("1");await to.press("Enter");
  await waitOrder([3,...long.slice(0,-1)]);
  await button(order,"撤销上一步").click();
  await waitOrder(long);
  await page.waitForFunction(()=>document.activeElement?.dataset.sequenceIndex==="200");
  await step(200).getByText("核对订单状态").waitFor();
  assert.equal(nameReads,readsBeforeMove,"单纯调整顺序不应重新读取用例");
  const lastInView=async()=>{
    const rect=await step(200).boundingBox();
    assert.ok(rect.x>=0 && rect.x+rect.width<=320 && rect.y>0 && rect.y+rect.height<=820,JSON.stringify(rect));
  };
  await lastInView();
  await button(step(200),"移除").click();
  await waitOrder(long.slice(0,-1));
  await step(199).getByText("回查订单编号").waitFor();
  let allowNames;
  const held=new Promise(resolve=>{allowNames=resolve;});
  await page.route(selectedChoices,async route=>{await held; await route.continue();},{times:1});
  try {
    await button(order,"撤销上一步").click();
    await page.waitForFunction(()=>document.activeElement?.dataset.sequenceIndex==="200");
  } finally {allowNames();}
  await step(200).getByText("核对订单状态").waitFor();
  await lastInView();
  await page.evaluate(ref=>{
    const key="api-selection:"+ref;
    const stored=JSON.parse(sessionStorage.getItem(key));
    sessionStorage.setItem(key,JSON.stringify({...stored,initialOrder:[3,2,1]}));
  },limitRef);
  await button(page,"开始执行").click();
  await page.getByText(/选例已变化，请重新选择并预演/).waitFor();
  assert.ok(await button(page,"开始执行").isDisabled());
  assert.deepEqual(writes,Array(5).fill("/api/executions/preview"));
  const combinations = await page.evaluate(() => Object.entries(localStorage).filter(([k]) => k.startsWith("api-combinations:")));
  assert.equal(combinations.length,1);
  assert.doesNotMatch(JSON.stringify(combinations),/SECRET-ISOLATED|127\.0\.0\.1|orders\/verify|核实订单明细/);
}
async function qualityReview(page) {
  const {report,latest} = sample.quality;
  const url = origin + "/quality?project_id=101";
  await page.goto(url);
  await page.locator(".report-title").getByText(new RegExp("报告编号 "+latest+" ")).waitFor();
  await page.locator(".history tr.el-table__row").filter({hasText:"编号 "+report}).getByRole("button",{name:"查看"}).click();
  const card = page.locator(".issue-card");
  const search = card.getByRole("textbox",{name:"搜索质量问题",exact:true});
  assert.equal(await search.getAttribute("placeholder"),"标题、完整编号、规则码或关键词");
  await button(page,"查找问题").click();
  assert.ok(await search.evaluate(el=>document.activeElement===el));
  await card.getByRole("textbox",{name:"搜索质量问题"}).fill("订单退款核对 15");
  await search.press("Enter");
  await card.getByRole("region",{name:"当前问题"}).getByText("订单退款核对 15",{exact:true}).waitFor();
  await button(page,"查找问题").click();
  await search.fill("REQ_DESCRIPTION_EMPTY");
  await card.getByText("匹配 31 条",{exact:true}).waitFor();
  await card.locator(".btn-next").click();
  const row = card.locator("tr.el-table__row").first();
  await row.getByText("订单退款核对 21",{exact:true}).waitFor();
  await button(row,"处理").click();
  const current = page.getByRole("region",{name:"当前问题"});
  await current.getByText(/当前第 21 \/ 31 条/).waitFor();
  await card.locator(".el-pagination .el-select").click();
  await page.getByRole("option",{name:"50条/页",exact:true}).click();
  await card.locator("tr.el-table__row").nth(30).waitFor();
  assert.ok(await card.locator(".el-pagination .el-select").isVisible(),"31 条调到每页 50 条后仍能调回");
  await current.getByText(/当前第 21 \/ 31 条/).waitFor();
  await card.getByRole("combobox",{name:"问题明细每页条数"}).press("Enter");
  await page.getByRole("option",{name:"20条/页",exact:true}).click();
  await row.getByText("订单退款核对 21",{exact:true}).waitFor();
  await current.getByText(/当前第 21 \/ 31 条/).waitFor();
  await page.getByRole("combobox",{name:"选择项目",exact:true}).waitFor();
  await button(current,"暂缓").click();
  const hold = page.getByRole("dialog",{name:"暂缓处理"});
  assert.ok(await button(hold,"保存暂缓").isDisabled());
  await hold.getByPlaceholder("例如 等待确认退款时限").fill("等待确认退款到账时间");
  await button(hold,"保存暂缓").click();
  await current.getByText(/当前第 22 \/ 31 条/).waitFor();
  await hold.waitFor({state:"hidden"});
  await page.locator(".el-overlay:visible").first().waitFor({state:"hidden"});
  await current.scrollIntoViewIfNeeded();
  await page.screenshot({path:out+"/quality-list.png",animations:"disabled"});
  await current.screenshot({path:out+"/quality-next.png",animations:"disabled"});
  await button(current,"打开原件").click();
  const detail = page.getByRole("dialog",{name:"需求详情"});
  await detail.getByRole("heading",{name:"订单退款核对 22",exact:true}).waitFor();
  assert.doesNotMatch(page.url(),/REQ_DESCRIPTION_EMPTY|到账时间/);
  const back = detail.getByRole("link",{name:"返回质量报告 "+report});
  const description = detail.locator(".el-form-item").filter({hasText:"描述"}).locator("textarea").first();
  await description.fill("订单取消后，核对全额退回至原支付账户。");
  await back.click();
  await button(page,"继续编辑").click();
  assert.match(await description.inputValue(),/原支付账户/);
  // PATCH 成功后还要重读原件和列表。故意挂起这次 GET，验证返回入口不会提前误导用户。
  const isRecord = url=>/^\/api\/requirements\/\d+$/.test(url.pathname);
  let resume;
  const delayed = new Promise(resolve=>{ resume=resolve; });
  const holdRead = async route=>{
    if (route.request().method()==="GET") await delayed;
    return route.fallback();
  };
  await page.route(isRecord,holdRead);
  try {
    const saved=page.waitForResponse(r=>r.request().method()==="PATCH" && isRecord(new URL(r.url())));
    const reloading=page.waitForRequest(r=>r.method()==="GET" && isRecord(new URL(r.url())));
    await button(detail,"保存修改").click();
    assert.equal((await saved).status(),200);
    await reloading;
    assert.equal(await back.count(),0,"保存后的刷新尚未完成，不能显示可点击的返回入口");
    await detail.getByRole("status").filter({hasText:"完成后可返回原报告"}).waitFor();
  } finally {
    resume();
    await page.unroute(isRecord,holdRead);
  }
  await detail.getByRole("heading",{name:"订单退款核对 22",exact:true}).waitFor();
  await back.click();
  await current.getByText(/当前第 22 \/ 31 条/).waitFor();
  assert.equal(await search.inputValue(),"REQ_DESCRIPTION_EMPTY");
  assert.equal(await card.locator(".el-pager .is-active").innerText(),"2");
  await button(current,"标为已处理待复查").click();
  await current.getByText(/当前第 23 \/ 31 条/).waitFor();
  await page.reload();
  await current.getByText(/当前第 23 \/ 31 条/).waitFor();
  await button(card,"暂缓 1").click();
  await card.getByText("等待确认退款到账时间",{exact:true}).waitFor();
  const recheck = page.waitForResponse(r=>r.request().method()==="POST" && r.url().endsWith("/api/quality/check"));
  await button(page,"按原范围复查").click();
  const response=await recheck;
  assert.deepEqual(response.request().postDataJSON(),{project_id:101,scope:"requirement",trigger:"manual",recheck_of:report});
  assert.equal(response.status(),200);
  const result = await response.json();
  assert.ok(result.id>latest);
  const delta = page.getByRole("region",{name:"复查变化"});
  await button(delta,"本次未发现 1").click();
  await delta.getByText(/订单退款核对 22/).waitFor();
  await delta.screenshot({path:out+"/quality-compare.png",animations:"disabled"});
  await button(delta,"查看原项").click();
  await current.getByText("订单退款核对 22",{exact:true}).waitFor();
  await current.getByText(/已处理待复查/).first().waitFor();
  await page.setViewportSize(phone);
  await noOverflow(card);
  await noOverflow(current);
  await current.screenshot({path:out+"/quality-phone.png",animations:"disabled"});
  await page.setViewportSize({width:320,height:780});
  const title=page.locator(".report-title");
  await noOverflow(title);
  const searchButton=button(title,"查找问题"), checkButton=button(title,"按原范围复查");
  assert.ok(Math.abs((await searchButton.boundingBox()).y-(await checkButton.boundingBox()).y)<2,"手机上连续显示查找和复查");
  await searchButton.click();
  assert.equal(await search.getAttribute("placeholder"),"查标题、编号或规则码");
  assert.ok(await search.evaluate(el=>document.activeElement===el));
  await search.fill("订单退款核对 21");
  await search.press("Enter");
  await current.getByText("订单退款核对 21",{exact:true}).waitFor();
  await noOverflow(current);
  await page.goto(origin+"/quality?project_id=102&report_id="+report+"&report_project=101");
  await page.getByText(/报告编号或所属项目与当前范围不符/).waitFor();
  assert.equal(await card.count(),0);
}
async function coverageWork(page) {
  const {late,missing}=sample.coverage;
  const writes=[];
  page.on("request",r=>{if(r.method()!=="GET")writes.push(new URL(r.url()).pathname);});
  const url=origin+"/reports?project_id=101";
  const run=page.locator(".run-detail-drawer:visible");
  const trace=page.getByRole("dialog",{name:"需求追溯"});
  const search=page.getByPlaceholder("搜索需求标题或编号");
  const next=trace.getByRole("region",{name:"本条需求下一步"});
  await page.goto(url);
  await page.getByRole("combobox",{name:"选择项目",exact:true}).waitFor();
  await page.getByRole("combobox",{name:"需求明细每页条数"}).waitFor();
  await search.fill("退款清单");
  const lateRow=page.locator("tr.el-table__row").filter({hasText:"退款清单跨页核对"});
  await lateRow.getByRole("button",{name:/查看失败/}).click();
  await run.locator('[data-result-id="120"].located-result').waitFor();
  assert.equal(new URL(page.url()).searchParams.get("id"),"2");
  assert.equal(new URL(page.url()).searchParams.get("result_case"),"60");
  await run.locator('[data-result-id="120"]').screenshot({path:out+"/coverage-result.png",animations:"disabled"});
  // 查看更早一次失败时，仍能回到原需求及其筛选。仅多一次证据读取，不能触发执行或写缺陷。
  const trail=new URL(page.url()).searchParams.get("coverage_ref");
  assert.ok(trail);
  await button(run.locator('[data-result-id="120"]'),"排查失败").click();
  await page.locator(".failure-panel:visible").getByRole("link",{name:/执行 #1 · 结果 #60/}).click();
  await run.locator('[data-result-id="60"].located-result').waitFor();
  assert.equal(new URL(page.url()).searchParams.get("coverage_ref"),trail);
  assert.equal(new URL(page.url()).searchParams.get("result_case"),"60");
  assert.ok(!decodeURIComponent(page.url()).includes("退款清单"));
  assert.deepEqual(writes.splice(0),["/api/reports/failures/inspect"]);
  await run.getByRole("link",{name:"返回需求覆盖报告"}).click();
  await trace.getByRole("heading",{name:/退款清单跨页核对/}).waitFor();
  assert.equal(await search.inputValue(),"退款清单");
  await next.screenshot({path:out+"/coverage-failure.png",animations:"disabled"});
  await button(next,"上一缺口").click();
  await trace.getByRole("heading",{name:/退款清单重复回查/}).waitFor();
  await next.getByRole("button",{name:/结果 127/}).click();
  await run.locator('[data-result-id="127"].located-result').waitFor();
  assert.equal(await run.locator('[data-result-id="126"].located-result').count(),0);
  const repeated=run.locator('[data-result-id="127"].located-result');
  assert.match(await repeated.innerText(), /第 3 步/);
  assert.match(await repeated.innerText(), /已定位 · 结果 127/);
  await repeated.screenshot({path:out+"/coverage-step.png",animations:"disabled"});
  await run.getByRole("link",{name:"返回需求覆盖报告"}).click();
  await trace.getByRole("heading",{name:/退款清单重复回查/}).waitFor();
  // 登记 127 按失败优先。两条已知失败核对完后，才进入设计缺口。
  assert.ok(await button(next,"上一缺口").isDisabled());
  await button(next,"下一缺口").click();
  await trace.getByRole("heading",{name:/退款清单跨页核对/}).waitFor();
  await button(next,"下一缺口").click();
  await trace.getByRole("heading",{name:/退款清单待设计/}).waitFor();
  assert.ok(await button(next,"下一缺口").isDisabled());
  const fill = next.getByRole("button",{name:"为需求 "+missing+" 补测试点"});
  await fill.waitFor();
  await next.screenshot({path:out+"/coverage-next.png",animations:"disabled"});
  await fill.click();
  const detail=page.getByRole("dialog",{name:"需求详情"});
  await detail.getByRole("heading",{name:"退款清单待设计",exact:true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("requirement_id"),String(missing));
  await detail.getByRole("link",{name:"返回需求覆盖报告"}).click();
  await trace.getByRole("heading",{name:/退款清单待设计/}).waitFor();
  await page.goto(origin+"/reports?project_id=102");
  await page.getByRole("button",{name:/准备验证/}).first().click();
  await next.getByRole("button",{name:"带入 1 条接口用例"}).click();
  await page.getByText("精确选择 1 条",{exact:true}).waitFor();
  await page.getByRole("link",{name:"返回需求覆盖报告"}).click();
  await trace.getByRole("heading",{name:/物流单信息回查/}).waitFor();
  await page.setViewportSize(phone);
  await noOverflow(next);
  await page.goto(origin+"/executions?project_id=101&id=2&result_id=120&result_case=2");
  await run.getByText(/未找到属于当前项目/).waitFor();
  assert.equal(await run.locator("[data-result-id]").count(),0);
  await page.goto(origin+"/executions?project_id=102&id=2&result_id=120&result_case=60");
  await run.getByText(/未找到属于当前项目/).waitFor();
  assert.equal(await run.locator("[data-result-id]").count(),0);
  await page.goto(origin+"/executions?project_id=101&id=2&result_id=120&result_case=60");
  await run.locator(".located-result").waitFor();
  await noOverflow(run);
  assert.deepEqual(writes,[]);
}
async function deliveryFlow(page) {
  const {readFile}=await import("node:fs/promises");
  const area=page.locator(".delivery-panel:visible");
  const result=area.getByRole("region",{name:"本次核对结果"});
  const returns=page.getByRole("link",{name:"返回本次测试报告"});
  const hits=[];
  page.on("request",r=>{if(r.method()==="POST")hits.push(new URL(r.url()).pathname);});
  const select=async (el,match)=>{
    await el.locator(".el-select__wrapper").click();
    await page.locator(".el-select-dropdown__item:visible").filter({hasText:match}).first().click();
  };
  const resume=async()=>{
    await returns.first().click();
    await result.waitFor();
  };
  await page.goto(origin+"/reports?project_id=103");
  await button(page,"本次测试报告").click();
  const setup=area.getByRole("region",{name:"确认报告范围"});
  await select(setup.locator(".el-select").nth(0),"柜台验票");
  assert.equal(await setup.getByLabel("报告构建号").inputValue(),"RC-12");
  await button(setup,"查看或新建清单").click();
  const candidate=page.locator(".el-drawer:visible").filter({hasText:"版本核验 · 接口试点"});
  await select(candidate.locator(".el-select").first(),"票务接口");
  await candidate.getByPlaceholder("例如 RC-12").fill("RC-12");
  await candidate.locator("input[maxlength='80']").fill("值班测试");
  await candidate.locator(".el-checkbox").filter({hasText:"核销次数为一"}).click();
  await button(candidate,"冻结必测清单").click();
  await button(candidate,"带清单去接口回归").waitFor();
  await candidate.locator(".el-drawer__close-btn").click();
  await setup.locator(".el-checkbox").filter({hasText:"使用本标签页清单"}).click();
  await select(setup.locator(".el-select").nth(1),"核销凭证");
  await select(setup.locator(".el-select").nth(2),"票务网页");
  await button(setup,"检查本次范围").click();
  const sources=setup.locator(".members .el-checkbox");
  await sources.first().waitFor();
  assert.equal(await sources.count(),3);
  for(const source of await sources.all()) await source.click();
  await setup.getByLabel("业务行为名称").fill("只核销一次，三处记录一致");
  await setup.getByRole("button",{name:/合并所选/}).click();
  await setup.getByText("3 项来源 · 按 1 项业务行为统计").waitFor();
  await setup.locator(".el-checkbox").filter({hasText:"已核对以上来源"}).click();
  await area.screenshot({path:out+"/delivery-scope.png",animations:"disabled"});
  await button(setup,"冻结本次范围").click();
  await result.getByText("证据不足",{exact:true}).waitFor();
  assert.ok(await button(area,"执行本次 Web 套件").isDisabled());
  await button(area,"填写人工核验单").click();
  const sheet=page.locator(".change-drawer:visible");
  for(const [act,choice] of [["记录实测 1","人工通过"],["记录清理","无需清理"]]) {
    await button(sheet,act).click();
    await button(sheet,choice).click();
    await sheet.getByPlaceholder("实测结果、受阻原因或清理回查情况").fill("DO-NOT-EXPORT");
    await sheet.getByPlaceholder("如 截图-A1 或 API-42").fill("LOCAL-ONLY");
    await sheet.locator(".el-checkbox").filter({hasText:"已核对构建"}).click();
    await button(sheet,"追加记录").click();
    await sheet.locator(".editor").waitFor({state:"hidden"});
  }
  await sheet.locator(".el-drawer__close-btn").click();
  await result.getByText(/观察 1 · 清理记录 2/).waitFor();
  await button(area,"带清单去接口回归").click();
  await page.getByPlaceholder("请查部署记录后填写").fill("RC-12");
  await button(page,"开始执行").click();
  await button(page,"确认并执行").click();
  await page.getByText(/执行完成：共 1 条，通过 1/).first().waitFor({timeout:30000});
  await resume();
  const planId=new URL(page.url()).searchParams.get("delivery");
  assert.match(planId,/^[a-f0-9]{32}$/);
  await area.getByLabel("现场构建号").fill("RC-12");
  await button(area,"执行本次 Web 套件").click();
  await button(page,"取消").last().click();
  assert.ok(!hits.includes("/api/reports/delivery/web"));
  await button(area,"执行本次 Web 套件").click();
  const response=page.waitForResponse(r=>r.url().endsWith("/reports/delivery/web"));
  await button(page,"确认执行").click();
  const run=await (await response).json();
  assert.ok(run.run_id,JSON.stringify(run));
  await page.waitForURL(u=>u.pathname==="/e2e/runs" && u.searchParams.get("delivery")===planId);
  const runPath=origin+"/api/e2e/runs/"+run.run_id+"/status";
  let status;
  for(let i=0;i<100;i++){
    status=await (await page.request.get(runPath)).json();
    if(!["queued","preparing","running"].includes(status.status))break;
    await page.waitForTimeout(250);
  }
  assert.equal(status.status,"passed",JSON.stringify(status));
  await resume();
  await page.reload();
  await result.waitFor();
  const verify=async()=>{
    await area.getByLabel("现场构建号").fill("RC-12");
    await area.getByLabel("本次复核人").fill("项目复核");
    await area.locator(".el-checkbox").filter({hasText:"已确认数据清理"}).click();
    await button(area,"核对本次证据").click();
    await result.getByText("范围内证据齐全",{exact:true}).waitFor();
    assert.equal(await result.locator("article").count(),1);
    assert.equal(await result.locator(".item").count(),3);
  };
  await verify();
  await result.getByRole("link",{name:"查看本次结果"}).first().click();
  await page.waitForURL(u=>u.pathname==="/executions" && u.searchParams.has("result_id"));
  await page.getByText(new RegExp("用例 #"+sample.delivery.case+"\\b")).first().waitFor();
  await resume();
  await verify();
  await result.scrollIntoViewIfNeeded();
  await area.screenshot({path:out+"/delivery-result.png",animations:"disabled"});
  await page.setViewportSize(phone);
  await noOverflow(area.locator(".el-drawer__body"));
  await noOverflow(result);
  await result.screenshot({path:out+"/delivery-phone.png",animations:"disabled"});
  await page.setViewportSize(desktop);
  const save=page.waitForEvent("download");
  await button(result,"下载可打印报告").click();
  const file=await save;
  const text=await readFile(await file.path(),"utf8");
  assert.match(text,/范围内证据齐全/);
  assert.doesNotMatch(text,/DO-NOT-EXPORT|LOCAL-ONLY|127\.0\.0\.1|<script|request_snapshot|candidate_binding|auth_config/);
  await file.saveAs(out+"/delivery-offline.html");
  await page.context().grantPermissions(["clipboard-read","clipboard-write"],{origin});
  await button(result,"复制补测清单").click();
  await page.getByText("已复制补测清单").waitFor();
  assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/没有待补测/);
  const match=u=>u.pathname==="/api/reports/delivery/assess";
  await page.route(match,async route=>{
    const r=await route.fetch();const data=await r.json();
    data.behaviors[0].members.pop();
    await route.fulfill({json:data});
  });
  let bad=false;
  page.once("download",()=>{bad=true;});
  await button(result,"下载可打印报告").click();
  await area.getByText(/已停止展示和导出/).waitFor();
  assert.equal(await result.count(),0);
  assert.equal(bad,false);
  await page.unroute(match);
  await page.goto(origin+"/reports?project_id=102&delivery="+planId);
  await page.getByText(/当前标签页没有这份范围/).waitFor();
  assert.equal(await area.count(),0);
  assert.equal(hits.filter(p=>p==="/api/reports/delivery/web").length,1);
}

// 临时库中回放一条真实记录，首读改为执行中。只拦截详情读取，模拟断线、恢复和迟到的响应。
async function followApiDetail(page){
  const panel=page.locator(".run-detail-drawer:visible");
  const progress=panel.getByRole("region",{name:"接口执行跟踪"});
  const path=origin+"/executions?project_id=101&id=4";
  const writes=[];
  let calls=0,mode="offline",resume,unblock;
  const released=new Promise(resolve=>{resume=resolve;});
  const paused=new Promise(resolve=>{unblock=resolve;});
  page.on("request",r=>{if(r.method()!=="GET")writes.push(r.method());});
  await page.route("**/api/executions/4?*",async route=>{
    const size=new URL(route.request().url()).searchParams.get("size");
    calls++;
    if(calls===1 || mode==="again"){
      const response=await route.fetch();
      const data=await response.json();
      assert.equal(data.execution.id,4);
      data.execution={...data.execution,status:"running",passed:1,failed:0,finished_at:null};
      data.results=data.results.slice(0,1);
      data.total_results=1;
      data.first_failure=null;
      if(mode==="again")mode="late";
      return route.fulfill({response,json:data});
    }
    if(mode==="offline"){
      assert.equal(size,"1");
      return route.abort("failed");
    }
    if(mode==="late"){
      const response=await route.fetch();
      unblock();await released;
      return route.fulfill({response});
    }
    return route.continue();
  });
  page.setDefaultTimeout(11000);
  await page.goto(path);
  await progress.getByText(/自动更新进度/).waitFor();
  assert.equal(await panel.locator("[data-result-id]").count(),1);
  await progress.getByText(/连接中断/).waitFor({timeout:20000});
  assert.equal(calls,4);
  await page.setViewportSize(phone);
  await noOverflow(progress);
  await progress.screenshot({path:out+"/api-interrupt.png",animations:"disabled"});
  assert.equal(await panel.locator("[data-result-id]").count(),1);
  mode="ok";
  await button(progress,"重新连接").click();
  await panel.locator("[data-result-id]").nth(3).waitFor();
  assert.equal(await progress.count(),0);
  await panel.getByText("已完成 · 有失败",{exact:true}).first().waitFor();
  await page.setViewportSize(desktop);
  mode="again";
  await page.reload();
  await progress.getByText(/自动更新进度/).waitFor();
  await paused;
  await panel.locator(".el-drawer__close-btn").click();
  await panel.waitFor({state:"hidden"});
  const before=calls;
  await page.locator(".execution-history tbody tr").filter({hasText:"#3 "}).getByRole("button",{name:"详情"}).click();
  await panel.getByText("执行详情 #3",{exact:true}).waitFor();
  const lateResponse=page.waitForResponse(r=>new URL(r.url()).pathname==="/api/executions/4");
  resume();
  await lateResponse;
  await panel.locator("[data-result-id]").nth(3).waitFor();
  await page.waitForTimeout(2400); // 跨过一次刷新周期，确认旧任务不再读详情。
  assert.equal(calls,before);
  assert.equal(await panel.getByText("执行详情 #3",{exact:true}).count(),1);
  assert.equal(await progress.count(),0);
  assert.deepEqual(writes,[]);
}

async function pageHelp(page) {
  const writes=[];
  page.on("request",r=>{if (r.method()!=="GET") writes.push(new URL(r.url()).pathname);});
  await page.setViewportSize({width:320,height:770});
  for (const [path,labels,keyword,target] of [
    ["quality",["按原范围复查","查历史报告","预览待办","执行与质量切换"],"已处理待复查","按原范围复查"],
    ["executions",["接口精确选例","期望校验（断言）","失败排查"],"撤销上一步","接口精确选例"],
    ["testcases",["编辑接口请求","Excel 导出范围","另一页改过内容"],"原始文本","编辑接口请求"],
    ["reports",["本次测试报告","需求覆盖报告","受阻与未验证","预览待办","执行与质量切换"],"补测清单","本次测试报告"],
    ["e2e/runs",["失败排查"],"定位器修复","失败排查"],
  ]) {
    await page.goto(origin+"/"+path+"?project_id=101");
    await button(page,"帮助与术语").click();
    const panel=page.locator(".help-drawer:visible");
    await panel.getByText("本页会用到",{exact:true}).waitFor();
    await noOverflow(panel);
    for (const label of labels) assert.equal(await panel.getByText(label,{exact:true}).count(),1,path+" 页应直接显示 "+label);
    await panel.getByRole("textbox",{name:"搜索术语"}).fill(keyword);
    await panel.getByText(target,{exact:true}).waitFor();
    await noOverflow(panel);
    if (path==="executions") await panel.screenshot({path:out+"/api-help.png",animations:"disabled"});
    await page.keyboard.press("Escape");
    await panel.waitFor({state:"hidden"});
  }
  assert.deepEqual(writes,[]);
}

async function requestEdit(page) {
  const path="/api/testcases/59";
  const url=origin+"/testcases?project_id=101&case_type=api&status=all&case_id=59";
  const editor=page.getByRole("dialog",{name:"用例详情与编辑"});
  const writes=[];
  page.on("request",r=>{
    if (r.method()!=="GET") writes.push({method:r.method(),path:new URL(r.url()).pathname,data:r.postDataJSON()});
  });
  async function open() {
    const detail=page.waitForResponse(r=>r.request().method()==="GET" && new URL(r.url()).pathname===path);
    await page.goto(url);
    await editor.getByRole("tab",{name:"请求",exact:true}).waitFor();
    return (await detail).json();
  }
  async function save(original){
    const response=page.waitForResponse(r=>r.request().method()==="PATCH" && new URL(r.url()).pathname===path);
    await button(editor,"保存修改").click();
    if (original) await button(page.locator(".el-message-box:visible"),"继续保存").click();
    assert.equal((await response).status(),200);
    await editor.waitFor({state:"hidden"});
  }
  const original=await open();
  assert.equal(original.request.query.visible,"false");
  const format=editor.locator(".body-type");
  await format.getByText("JSON",{exact:true}).click();
  const initialBody=editor.getByRole("textbox",{name:"请求体 JSON"});
  await initialBody.fill('{"count":1,"count":2}');
  await button(editor,"保存修改").click();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="请求体 JSON");
  assert.equal(await page.locator(".el-message-box:visible").count(),0);
  assert.equal(await page.locator(".el-message--error:visible").count(),0);
  assert.equal(writes.length,0);
  await format.getByText("原始文本",{exact:true}).click();
  await editor.getByRole("textbox",{name:"请求体原始文本"}).fill(original.request.body);
  await editor.getByRole("textbox",{name:"请求头第 1 行值"}).fill("new");
  await save(true);
  const afterHeader=await open();
  const request={...original.request,headers:{"X-Sample":"new"}};
  assert.equal(afterHeader.version,2);
  assert.deepEqual(afterHeader.request,request,"仅改请求头时，其他字段与 JSON 类型必须原样保留");
  assert.deepEqual(writes[0].data.request,request);
  const visible=editor.getByRole("textbox",{name:"查询参数第 2 行值"});
  assert.equal(await visible.inputValue(),'"false"');
  const textBody=editor.getByRole("textbox",{name:"请求体原始文本"});
  assert.equal(await textBody.inputValue(),original.request.body);
  const bodyFormat=editor.locator(".body-type");
  await bodyFormat.getByText("JSON",{exact:true}).click();
  assert.ok(await editor.getByRole("radio",{name:"JSON",exact:true}).isChecked());
  assert.equal(await editor.getByRole("textbox",{name:"请求体 JSON"}).inputValue(),original.request.body);
  await bodyFormat.getByText("原始文本",{exact:true}).click();
  assert.ok(await editor.getByRole("radio",{name:"原始文本",exact:true}).isChecked());
  await page.setViewportSize({width:320,height:840});
  await noOverflow(editor.locator(".api-editor"));
  await editor.locator(".parameter-row").nth(2).evaluate(el=>el.scrollIntoView({block:"center"}));
  await page.screenshot({path:out+"/api-request-types.png",animations:"disabled"});
  await page.setViewportSize(desktop);
  await visible.fill("false");
  await save(false);
  const afterValue=await open();
  const changed={...request,query:{...request.query,visible:false}};
  assert.equal(afterValue.version,3);
  assert.deepEqual(afterValue.request,changed);
  await editor.getByRole("tab",{name:/断言/}).click();
  await editor.getByRole("textbox",{name:"第 1 条断言期望值"}).fill("true");
  await save(false);
  const final=await open();
  assert.equal(final.version,4);
  assert.equal(final.status,"draft");
  assert.deepEqual(final.request,changed);
  assert.equal(final.assertions[0].expect,true);
  assert.ok(!("request" in writes[2].data));
  assert.equal(writes.length,3);
  assert.ok(writes.every(r=>r.method==="PATCH" && r.path===path));
  const target=editor.getByTitle("回滚到 v2",{exact:true});
  const confirm=page.locator(".el-message-box:visible");
  await target.click();
  await button(confirm,"取消").click();
  assert.equal(writes.length,3);
  await target.click();
  // 原标签页停在确认框。另一页已保存新版本后，原确认不能覆盖它。
  const other=await page.context().newPage();
  other.setDefaultTimeout(7000);
  await other.route("**/*",route=>new URL(route.request().url()).origin===origin ? route.continue() : route.abort());
  try {
    await other.goto(url);
    const panel=other.getByRole("dialog",{name:"用例详情与编辑"});
    await panel.getByRole("textbox",{name:"请求头第 1 行值"}).fill("parallel");
    await button(panel,"保存修改").click();
    await panel.waitFor({state:"hidden"});
  } finally {await other.close();}
  const rollbackResponse=()=>page.waitForResponse(r=>r.request().method()==="POST" && new URL(r.url()).pathname===path+"/rollback");
  const blocked=rollbackResponse();
  await button(confirm,"回滚").click();
  assert.equal((await blocked).status(),409);
  assert.equal(writes.at(-1).data.expected_revision,final.review_revision);
  await editor.getByText(/接口用例编号 59 · 当前版本 v5/).waitFor();
  await editor.getByRole("textbox",{name:"请求头第 1 行值"}).waitFor();
  assert.equal(await editor.getByRole("textbox",{name:"请求头第 1 行值"}).inputValue(),"parallel");
  await target.click();
  await confirm.getByText(/用例 #59.*v5.*v2/).waitFor();
  await confirm.screenshot({path:out+"/api-rollback.png",animations:"disabled"});
  const verified=rollbackResponse();
  await button(confirm,"回滚").click();
  assert.equal((await verified).status(),200);
  await editor.getByText(/接口用例编号 59 · 当前版本 v6/).waitFor();
  const restored=await open();
  assert.equal(restored.version,6);
  assert.deepEqual(restored.request,request);
  assert.deepEqual(restored.assertions,original.assertions);
  assert.equal(writes.length,5);

  // 外层字符串即使值相同，也要区分按 JSON 编码和原始文本发送。
  const jsonBody=editor.getByRole("textbox",{name:"请求体 JSON"});
  await bodyFormat.getByText("JSON",{exact:true}).click();
  const duplicated='{\n  "meta": {"count":1,\n    "count":2}\n}';
  await page.setViewportSize({width:320,height:820});
  await jsonBody.fill(duplicated);
  const warning=editor.getByText(/第 3 行.*重复字段/);
  await warning.waitFor();
  await editor.getByRole("tab",{name:/断言/}).click();
  await button(editor,"保存修改").click();
  await warning.waitFor();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="请求体 JSON");
  assert.equal(await jsonBody.evaluate(el=>el.selectionStart),duplicated.lastIndexOf('"count"'));
  assert.equal(await jsonBody.inputValue(),duplicated);
  assert.equal(await page.locator(".el-message--error:visible").count(),0);
  assert.equal(await jsonBody.getAttribute("aria-invalid"),"true");
  assert.equal(writes.length,5);
  await noOverflow(editor.locator(".api-editor"));
  await page.screenshot({path:out+"/api-json-duplicate.png",animations:"disabled"});
  await jsonBody.fill('"false"');
  await warning.waitFor({state:"hidden"});
  await page.setViewportSize(desktop);
  await save(false);
  const jsonSaved=await open();
  assert.equal(jsonSaved.version,7);
  assert.deepEqual(jsonSaved.request,{...request,body:"false",body_format:"json"});
  assert.ok(await editor.getByRole("radio",{name:"JSON",exact:true}).isChecked());
  assert.equal(await jsonBody.inputValue(),'"false"');
  await page.setViewportSize({width:390,height:820});
  await jsonBody.scrollIntoViewIfNeeded();
  await noOverflow(editor.locator(".api-editor"));
  await editor.getByText(/JSON 字符串.*保留双引号/).waitFor();
  await page.screenshot({path:out+"/api-json-string.png",animations:"disabled"});
  await page.setViewportSize(desktop);
  await bodyFormat.getByText("原始文本",{exact:true}).click();
  await textBody.fill("false");
  await save(false);
  const textSaved=await open();
  assert.equal(textSaved.version,8);
  assert.deepEqual(textSaved.request,{...request,body:"false"});
  assert.ok(await editor.getByRole("radio",{name:"原始文本",exact:true}).isChecked());
  assert.equal(await textBody.inputValue(),"false");
  assert.equal(writes.length,7);
}

async function invalidAssertion(page){
  const order=[1,2,2,3], visits=[], submitted=[];
  const drawer=page.locator(".run-detail-drawer:visible");
  const issue=page.getByRole("region",{name:"断言配置需修正"});
  const editor=page.getByRole("dialog",{name:"用例详情与编辑"});
  const modal=page.locator(".el-message-box:visible");
  page.setDefaultTimeout(9000);
  page.on("request",r=>{
    if(r.method()==="GET")return;
    const path=new URL(r.url()).pathname;
    if(path==="/api/executions/preview")visits.push(r.postDataJSON());
    else submitted.push({path,data:r.postDataJSON()});
  });
  await page.goto(origin+"/executions?project_id=101&id=4&environment_id="+sample.api.env);
  await button(drawer,"复测整条业务链").click();
  await button(drawer,"带入待执行清单").click();
  await drawer.waitFor({state:"hidden"});
  await button(page,"开始执行").click();
  await issue.getByText(/第 2、3 步/).waitFor();
  await issue.getByText(/第 2 条断言配置无效，断言缺少预期值/).waitFor();
  assert.deepEqual(visits[0].case_ids,order);
  assert.deepEqual(submitted,[]);
  assert.equal(await modal.count(),0);
  await issue.screenshot({path:out+"/api-invalid.png",animations:"disabled"});
  await page.setViewportSize(phone);
  await noOverflow(issue);
  await issue.screenshot({path:out+"/api-invalid-phone.png",animations:"disabled"});
  await issue.getByRole("link",{name:"核对用例 #2"}).click();
  await editor.getByText(/第 2 条断言缺少预期值/).waitFor();
  const tab=editor.getByRole("tab",{name:/断言/});
  assert.equal(await tab.getAttribute("aria-selected"),"true");
  await noOverflow(editor.locator(".api-editor"));
  assert.equal(new URL(page.url()).searchParams.get("case_id"),"2");
  const targetRow=editor.locator(".assertion-row").nth(1);
  await targetRow.getByText("响应字段值",{exact:true}).waitFor();
  await editor.getByText("响应状态码",{exact:true}).first().waitFor();
  await targetRow.getByText(/字符串要加双引号/).waitFor();
  await targetRow.screenshot({path:out+"/api-edit-phone.png",animations:"disabled"});
  await noOverflow(targetRow);
  // 核实键盘能区分相同名称的多行，试填后删除不能改写原请求。
  await editor.getByRole("tab",{name:"请求",exact:true}).click();
  await button(editor,"添加查询参数").click();
  await editor.getByRole("textbox",{name:"查询参数第 1 行名称"}).fill("probe");
  await editor.getByRole("textbox",{name:"查询参数第 1 行值"}).fill("demo");
  await editor.getByRole("textbox",{name:"请求体 JSON"}).waitFor();
  await button(editor,"移除查询参数第 1 行").click();
  await editor.getByRole("tab",{name:"变量与响应提取"}).click();
  await button(editor,"添加赋值变量").click();
  await button(editor,"添加响应提取").click();
  await editor.getByRole("textbox",{name:"第 1 个赋值变量名称"}).fill("first");
  const variableType=editor.getByRole("combobox",{name:"第 1 个赋值变量类型"});
  await variableType.press("Enter");
  await page.getByRole("option",{name:"随机整数",exact:true}).click();
  await editor.getByRole("spinbutton",{name:"第 1 个变量最小值"}).fill("4");
  await editor.getByRole("spinbutton",{name:"第 1 个变量最大值"}).fill("9");
  await noOverflow(editor.locator(".api-editor"));
  await variableType.press("Enter");
  await page.getByRole("option",{name:"随机字符串",exact:true}).click();
  await editor.getByRole("spinbutton",{name:"第 1 个变量随机字符串长度"}).fill("12");
  await editor.getByRole("textbox",{name:"第 1 个提取变量名称"}).fill("next");
  await editor.getByRole("combobox",{name:"第 1 个提取来源"}).waitFor();
  await editor.getByRole("textbox",{name:"第 1 个提取路径"}).waitFor();
  await noOverflow(editor.locator(".api-editor"));
  await editor.locator(".api-editor .variable-row").last().screenshot({path:out+"/api-variable-phone.png",animations:"disabled"});
  await button(editor,"移除第 1 个赋值变量").click();
  await button(editor,"移除第 1 个响应提取").click();
  await tab.click();
  const expected=targetRow.getByRole("textbox",{name:"第 2 条断言期望值"});
  await expected.fill('"confirmed"');
  await editor.locator(".assertion-row").first().getByRole("textbox",{name:"第 1 条断言期望值"}).fill("900");
  await editor.getByText(/第 1 条断言需填写 100–599/).waitFor();
  await button(editor,"下载完整断言 JSON").click();
  await page.locator(".el-message:visible").filter({hasText:"需填写 100–599"}).first().waitFor();
  await editor.locator(".assertion-row").first().getByRole("textbox",{name:"第 1 条断言期望值"}).fill("200");
  await page.setViewportSize(desktop);
  await editor.locator(".api-editor").screenshot({path:out+"/api-fixed.png",animations:"disabled"});
  await button(editor,"保存修改").click();
  await button(modal,"取消").click();
  assert.equal(submitted.length,0);
  await button(editor,"保存修改").click();
  await button(modal,"继续保存").click();
  await page.getByText("已保存",{exact:true}).first().waitFor();
  assert.equal(submitted.length,1);
  assert.deepEqual(submitted[0].data.assertions,[{type:"status_code",expect:200},{type:"jsonpath",path:"$.state",expect:"confirmed"}]);
  assert.ok(!("request" in submitted[0].data));
  await editor.getByText(/接口用例编号 2 · 当前版本 v2/).waitFor();
  await editor.getByText("草稿",{exact:true}).first().waitFor();
  await button(editor,"通过并锁定").click();
  await button(modal,"取消").click();
  assert.equal(submitted.length,1);
  await button(editor,"通过并锁定").click();
  const reviewed=page.waitForResponse(r=>r.request().method()==="POST" && r.url().includes("/testcases/bulk-review"));
  await button(modal,"确认通过").click();
  assert.equal((await (await reviewed).json()).affected,1);
  await editor.waitFor({state:"hidden"});
  assert.deepEqual(submitted[1].data.ids,[2]);
  await button(page,"← 返回接口回归").click();
  await page.getByText("order_id ← 第 1 步",{exact:true}).first().waitFor();
  await button(page,"开始执行").click();
  await modal.getByText("确认接口执行范围").waitFor();
  assert.equal(await issue.count(),0);
  assert.deepEqual(visits.at(-1).case_ids,order);
  assert.equal(visits.length,2);
  await button(modal,"返回检查").click();
  await modal.waitFor({state:"hidden"});
  // 挂起真实的响应，用户切换项目后旧结果不得覆盖当前项目或弹出确认。
  let resume, ready;
  const hold=new Promise(resolve=>{resume=resolve;});
  const pending=new Promise(resolve=>{ready=resolve;});
  await page.route("**/api/executions/preview?*",async route=>{
    const response=await route.fetch();
    ready();
    await hold;
    await route.fulfill({response});
  },{times:1});
  await button(page,"开始执行").click();
  await pending;
  try{
    await page.locator(".execution-fields .el-select").first().click();
    await page.getByRole("option",{name:"物流服务"}).click();
    await page.waitForURL(url=>url.searchParams.get("project_id")==="102");
  } finally { resume(); }
  await page.getByText("预演期间选择已变化，请重新预演",{exact:true}).waitFor();
  assert.equal(await modal.count(),0);
  assert.equal(await issue.count(),0);
  assert.equal(visits.length,3);
  assert.equal(submitted.length,2);
  assert.ok(!submitted.some(item=>item.path==="/api/executions"));
}

// 在原先只预演并取消的检查结束后，独立确认两次真实请求，不能把两次同一用例合并。
async function liveSequence(page){
  const drawer=page.locator(".run-detail-drawer:visible");
  const series=[1,2,2,3], creates=[], previews=[];
  const url=origin+"/executions?project_id=101&environment_id="+sample.api.env;
  page.setDefaultTimeout(10000);
  page.on("request", r=>{
    if(r.method()!=="POST")return;
    const path=new URL(r.url()).pathname;
    if(path==="/api/executions")creates.push(r.postDataJSON());
    if(path==="/api/executions/preview")previews.push(r.postDataJSON());
  });
  async function retry(run,passed,leave=false){
    await page.goto(url+"&id="+run);
    await button(drawer,"复测整条业务链").click();
    await drawer.getByText(/#1 → #2 → #2 → #3/).waitFor();
    await button(drawer,"带入待执行清单").click();
    await drawer.waitFor({state:"hidden"});
    await page.getByText("order_id ← 第 1 步",{exact:true}).first().waitFor();
    await button(page,"开始执行").click();
    const modal=page.locator(".el-message-box:visible");
    await modal.getByText("确认接口执行范围").waitFor();
    assert.deepEqual(previews.at(-1).case_ids,series);
    assert.equal(previews.at(-1).execution_mode,"sequence");
    assert.equal(creates.length,previews.length-1);
    const received=page.waitForResponse(r=>r.url()===origin+"/api/executions" && r.request().method()==="POST");
    let hold, created, release;
    if(leave){
      // 后端已收到请求，先让用户切换项目，再交付这次提交的真实响应。
      hold=new Promise(resolve=>{release=resolve;});
      created=new Promise(resolve=>{
        page.route(origin+"/api/executions",async route=>{
          const response=await route.fetch();
          resolve();
          await hold;
          await route.fulfill({response});
        },{times:1});
      });
    }
    await button(modal,"确认并执行").click();
    if(leave){
      await created;
      try{
        await page.locator(".execution-fields .el-select").first().click();
        await page.getByRole("option",{name:"物流服务"}).click();
        await page.waitForURL(url=>url.searchParams.get("project_id")==="102");
      } finally { release(); }
    }
    const response=await received;
    assert.ok(response.ok(), "确认请求被拒绝 "+response.status());
    const data=await response.json();
    assert.deepEqual(creates.at(-1).case_ids,series);
    assert.equal(creates.at(-1).execution_mode,"sequence");
    assert.equal(data.total,4);
    if(leave){
      await page.getByText("原项目已提交执行 #"+data.execution_id+"，请回原项目查看结果",{exact:true}).waitFor();

      assert.equal(new URL(page.url()).searchParams.get("project_id"),"102");
      assert.equal(await page.getByText(/执行完成：共 4 条/).count(),0);
      assert.equal(await drawer.count(),0);
      const target=page.getByRole("link",{name:"在新标签页查看原执行"});
      await target.locator("xpath=ancestor::*[@role='alert'][1]").screenshot({path:out+"/api-original.png",animations:"disabled"});
      const link=new URL(await target.getAttribute("href"),origin);
      assert.equal(link.pathname,"/executions");
      assert.equal(link.searchParams.get("id"),String(data.execution_id));
      assert.equal(link.searchParams.get("project_id"),"101");
      const [original]=await Promise.all([page.waitForEvent("popup"),target.click()]);
      await original.locator(".run-detail-drawer:visible").getByText("执行详情 #"+data.execution_id,{exact:true}).waitFor();
      try {
        const panel=original.locator(".run-detail-drawer:visible");
        await panel.locator("[data-result-id]").nth(3).waitFor({timeout:45000});
        assert.equal(await panel.locator("[data-result-id]").count(),4);
        // 最后一条结果可能先于后台收尾写入，必须继续等执行终态和汇总。
        await panel.locator(".run-title").getByText("已完成",{exact:true}).waitFor({timeout:45000});
        await panel.locator(".run-stats").getByText(/通过 4/).waitFor();
        assert.equal(await panel.getByRole("region",{name:"接口执行跟踪"}).count(),0);
        await panel.screenshot({path:out+"/api-followed.png",animations:"disabled"});
      } catch (error){
        console.error("原项目回看",original.url(),(await original.locator("body").innerText()).slice(-800));
        throw error;
      }
      await original.close();
      assert.equal(new URL(page.url()).searchParams.get("project_id"),"102");
      return data.execution_id;
    }
    await page.getByText(/执行完成：共 4 条/).first().waitFor({timeout:45000});
    const completion=await page.getByText(/执行完成：共 4 条/).first().innerText();
    assert.ok(completion.includes("通过 "+passed+"，失败 "+(4-passed)),completion);
    return data.execution_id;
  }
  const failed=await retry(4,3);
  const recovered=await retry(failed,4);
  await page.goto(url+"&id="+recovered);
  await button(drawer,"对比上次执行").click();
  await drawer.getByText(new RegExp("执行 #"+failed+" → #"+recovered)).waitFor();
  await button(drawer,"持续通过 3").click();
  for(const step of [2,3])await drawer.getByText("第 "+step+" 步 · 用例 #2",{exact:true}).waitFor();
  await button(drawer,"已恢复 1").click();
  await drawer.getByText("第 4 步 · 用例 #3",{exact:true}).waitFor();
  assert.equal(creates.length,2);
  assert.equal(previews.length,2);
  await drawer.locator(".review").screenshot({path:out+"/api-live-comparison.png", animations:"disabled"});
  const other=await retry(4,4,true);
  assert.ok(other>recovered);
  assert.equal(creates.length,3);
  assert.equal(previews.length,3);
}

async function triageFlow(page){
  const {scene,ids}=sample.triage;
  const panel=page.locator(".failure-panel:visible");
  const editor=page.locator(".scenario-editor:visible");
  const web=page.locator(".review-drawer:visible");
  const api=page.locator(".run-detail-drawer:visible");
  const writes=[];
  page.setDefaultTimeout(9000);
  page.on("request",r=>{if(r.method()!=="GET")writes.push({path:new URL(r.url()).pathname,method:r.method(),data:r.postDataJSON()});});
  const inspectApi=async (id,row)=>{
    await page.goto(origin+"/executions?project_id=101&id="+id+"&result_case=60&result_id="+row);
    await button(api.locator("[data-result-id='"+row+"']"),"排查失败").click();
    await panel.getByText(new RegExp("结果 #"+row+" · 第 60 步")).waitFor();
  };
  const inspectWeb=async i=>{
    await page.goto(origin+"/e2e/runs?project_id=104&id="+ids[i].id+"&scenario_id="+scene+"&step_result="+ids[i].result);
    await web.getByText(new RegExp("已定位步骤记录 #"+ids[i].result)).waitFor();
    await button(web,"排查失败").click();
    await panel.getByText("定位器未找到目标",{exact:true}).waitFor();
  };
  const link=async defect=>{
    await button(panel,"关联已有缺陷").click();
    await panel.getByLabel("缺陷编号").fill(defect);
    await panel.getByLabel("缺陷复核人").fill("值班测试");
    const save=button(panel,"保存关联");
    assert.ok(await save.isDisabled());
    await panel.locator(".el-checkbox").click();
    await save.click();
    await panel.getByText("已关联 "+defect,{exact:true}).waitFor();
  };
  await inspectApi(1,60);
  assert.ok(!writes.some(w=>w.data?.use_model));
  await link("QA-102");
  await inspectApi(2,120);
  await panel.getByText("接口返回值与预期不同",{exact:true}).waitFor();
  assert.equal(await panel.getByText(/HTTP[ _]200/).count(),1);
  await panel.getByText("人工关联 · QA-102",{exact:true}).waitFor();
  await button(panel,"请 AI 分析本条").click();
  await panel.getByText(/AI 暂不可用，已保留本机证据/).waitFor();
  await panel.screenshot({path:out+"/triage-api.png",animations:"disabled"});
  await button(panel,"带入编号核对").click();
  assert.equal(await panel.getByLabel("缺陷编号").inputValue(),"QA-102");
  await button(panel,"取消").click();
  await panel.getByRole("link",{name:/执行 #1 · 结果 #60/}).click();
  await api.locator("[data-result-id='60'].located-result").waitFor();
  await button(api.locator("[data-result-id='60']"),"排查失败").click();
  await button(panel,"撤销关联").click();
  await panel.getByLabel("缺陷复核人").fill("核对人");
  await panel.locator(".el-checkbox").click();
  await button(panel,"确认撤销").click();
  await panel.getByText("本条尚未关联缺陷",{exact:true}).waitFor();
  await inspectWeb(0);
  await link("WEB-14");
  await inspectWeb(1);
  await panel.getByText("人工关联 · WEB-14",{exact:true}).waitFor();
  await panel.getByText(/不运行页面脚本/).waitFor();
  await button(panel,"检查页面并找候选").click();
  await page.locator(".el-message-box:visible").getByText(/不运行页面脚本/).waitFor();
  await button(page.locator(".el-message-box:visible"),"取消").click();
  assert.ok(!writes.some(w=>w.path.endsWith("/locators")));
  await button(panel,"检查页面并找候选").click();
  await button(page,"确认检查").click();
  const recheck=button(panel,"重新验证此候选");
  await recheck.waitFor({timeout:18000});
  assert.equal(await recheck.count(),1);
  assert.doesNotMatch(await panel.innerText(),/save-receipt-hidden|remove|forbidden/);
  await recheck.click();
  await button(page,"确认检查").click();
  await panel.getByText(/唯一且可见 · 测试 ID · save-receipt-now/).waitFor({timeout:18000});
  await panel.screenshot({path:out+"/triage-web.png",animations:"disabled"});
  await page.setViewportSize(phone);
  await noOverflow(panel.locator(".el-drawer__body"));
  await panel.screenshot({path:out+"/triage-phone.png",animations:"disabled"});
  await page.setViewportSize(desktop);
  await button(panel,"去编辑器预览").click();
  const preview=editor.getByRole("region",{name:"定位器修改预览"});
  await preview.getByText(/定位器预览 · 第 2 步/).waitFor();
  const save=button(editor,"保存场景");
  assert.ok(await save.isDisabled());
  await editor.screenshot({path:out+"/triage-preview.png",animations:"disabled"});
  await button(preview,"带入未保存的编辑").click();
  await preview.getByText(/已带入第 2 步/).waitFor();
  assert.ok(await save.isEnabled());
  await button(preview,"撤销带入").click();
  await button(preview,"带入未保存的编辑").waitFor();
  assert.ok(await save.isDisabled());
  await button(preview,"带入未保存的编辑").click();
  await preview.getByText(/已带入第 2 步/).waitFor();
  await preview.getByRole("link",{name:/返回执行/}).click();
  await button(page,"继续编辑").click();
  assert.ok(!writes.some(w=>w.method==="PUT"));
  await save.click();
  await preview.getByText(/已保存为 v2 草稿/).waitFor();
  const put=writes.filter(w=>w.method==="PUT");
  assert.equal(put.length,1);
  assert.equal(put[0].path,"/api/e2e/scenarios/"+scene);
  assert.deepEqual(put[0].data.steps,[sample.triage.steps[0],{action:"click",target:{type:"test_id",value:"save-receipt-now"}},sample.triage.steps[2]]);
  assert.equal(put[0].data.cleanup_steps,undefined);
  await preview.getByRole("link",{name:/返回执行/}).click();
  await web.getByText(new RegExp("已定位步骤记录 #"+ids[1].result)).waitFor();
  await button(web,"排查失败").click();
  await panel.getByText(/当前场景的版本、来源或审核状态已变化/).waitFor();
  await panel.getByRole("link",{name:new RegExp("执行 #"+ids[0].id+" · 步骤记录")}).click();
  await web.getByText(new RegExp("已定位步骤记录 #"+ids[0].result)).waitFor();
  await page.goto(origin+"/e2e/runs?project_id=104&id="+ids[1].id+"&scenario_id="+scene+"&step_result="+ids[0].result);
  await web.getByText(/所选失败步骤与本次执行不符/).waitFor();
  assert.equal(await button(web,"排查失败").count(),0);
  assert.equal(writes.filter(w=>w.path.endsWith("/locators")).length,2);
  assert.ok(!writes.some(w=>w.path==="/api/e2e/runs"||w.path.includes("approve")));
}

try {
  await exercise("web", webReview);
  if (selected.includes("web-live")) await exercise("web-live", runReviewedSuite);
  await exercise("api", apiRegression);
  await exercise("help",pageHelp);
  await exercise("tracking",followApiDetail);
  await exercise("quality", qualityReview);
  await exercise("triage", triageFlow);
  await exercise("delivery", deliveryFlow);
  await exercise("coverage", coverageWork);
  if (selected.includes("chain")) await exercise("chain", liveSequence);
  if (selected.includes("guard")) await exercise("guard", invalidAssertion);
  if (selected.includes("request-edit")) await exercise("request-edit",requestEdit);
} finally { await browser.close(); }
