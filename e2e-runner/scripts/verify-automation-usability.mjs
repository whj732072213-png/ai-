// 与 scripts/verify-automation-usability.py 配套。测从用户动作到内容可用，断言请求量与行为。
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import { chromium } from "playwright";
import { trialCorrection, failurePositions, correctionGuards, retryChecks, preserveStepEdits, invalidLegacyFields } from "./verify-trial-correction.mjs";

const [origin, out, rounds, mode, ...groups] = process.argv.slice(2);
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({ headless: true });
const desktop = { width: 1440, height: 960 };
const phone = { width: 390, height: 844 };
const button = (scope, name) => scope.getByRole("button", { name, exact: true });
const samples = [];
const dialog = page => page.locator(".el-dialog:visible").first();
const capture = (page, name) => page.screenshot({ path: out + "/" + name + ".png", animations: "disabled" });
const row = page => page.locator(".el-table__row:visible").first();
const ready = page => page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));

async function exercise(group, test) {
  if (groups.length && !groups.includes(group)) return;
  const context = await browser.newContext({ viewport: desktop });
  const page = await context.newPage();
  const errors = [], requests = [];
  page.setDefaultTimeout(12000);
  page.on("pageerror", error => errors.push(error.message));
  // 只拦截非演练站点。切页取消同源资源时无需再次接管已由浏览器处理的请求。
  await context.route(url => url.origin !== origin, route => {
    errors.push("禁止外部请求");
    return route.abort();
  });
  page.on("response", res => {
    const url = new URL(res.url());
    if (!url.pathname.startsWith("/api/")) return;
    const headers = res.headers();
    const data = { url: url.pathname + url.search, status: res.status(), sql: Number(headers["x-test-reads"]),
      ms: Number(headers["x-test-ms"]), bytes: Number(headers["content-length"] || 0) };
    requests.push(data);
    if (!data.bytes) res.body().then(body => data.bytes = body.length, () => {});
  });
  async function measure(name, action, save) {
    requests.length = 0;
    const start = performance.now();
    await action();
    await ready(page);
    const elapsed = Math.round(performance.now() - start);
    await page.waitForLoadState("networkidle");
    await ready(page);
    const nodes = await page.locator("*").count();
    if (save) await capture(page, name);
    const sample = { name, elapsed, nodes, count: requests.length, sql: requests.reduce((n, r) => n + r.sql, 0),
      bytes: requests.reduce((n, r) => n + r.bytes, 0), requests: [...requests] };
    console.log(name, elapsed + "ms", "nodes", nodes, "api", sample.count, "sql", sample.sql, "bytes", sample.bytes);
    samples.push(sample);
    await writeFile(out + "/observations.json", JSON.stringify(samples, null, 2));
    return sample;
  }
  try {
    await test(page, measure);
    await page.waitForLoadState("networkidle");
    assert.deepEqual(errors, []);
    console.log(group + " OK");
  } catch (error) {
    console.error(page.url(), errors, (await page.locator("body").innerText()).slice(-620));
    await capture(page, group + "-error");
    throw error;
  } finally {
    await context.close();
  }
}

async function benchmark(page, measure) {
  for (let round = 0; round < Number(rounds); round++) {
    const save = round === 0;
    for (const name of ["suites", "runs", "scenarios", "environments", "executions"]) {
      const path = (name === "executions" ? "/" : "/e2e/") + name;
      const loading = await measure(name, async () => {
        await page.goto(origin + path + "?project_id=101");
        await row(page).waitFor();
        await page.getByText("订单中心", { exact: true }).first().waitFor();
      }, save);
      if (name === "suites") {
        const open = await measure("composer", async () => {
          await button(page, "新建业务链").first().click();
          await button(dialog(page), "保存").waitFor();
          await dialog(page).getByText("正在读取项目场景…").waitFor({ state: "hidden" });
          await button(dialog(page), "保存").evaluate(el => el.disabled);
        }, save);
        if (mode !== "measure") {
          assert.equal(loading.requests.filter(r => r.url.startsWith("/api/e2e/suites?")).length, 1);
          assert.ok(open.bytes <= 45_000 && open.count <= 2 && open.sql <= 6, "编排首屏须按需获取");
        }
      } else if (name === "executions") {
        await measure("case-picker", async () => {
          await button(page, "选择接口用例").click();
          await row(dialog(page)).waitFor();
        }, save);
      } else if (mode !== "measure") {
        assert.ok(loading.sql <= 25, name + " 列表不能逐行查询");
        if (name === "runs") {
          assert.equal(loading.requests.some(r => /e2e\/(suites|environments)/.test(r.url)), false);
          assert.match(await row(page).innerText(), /订单沙箱/);
        }
      }
    }
  }
}

async function walkthrough(page) {
  for (const name of ["suites", "runs", "scenarios", "environments", "executions"]) {
    const path = (name === "executions" ? "/" : "/e2e/") + name;
    for (const [kind, viewport, project] of [["phone", phone, 101], ["empty", desktop, 102]]) {
      await page.setViewportSize(viewport);
      await page.goto(origin + path + "?project_id=" + project);
      await page.waitForLoadState("networkidle");
      await capture(page, name + "-" + kind);
    }
  }
}

async function withinWidth(locator) {
  assert.ok(await locator.evaluate(el => el.scrollWidth <= el.clientWidth + 1), "不应横向溢出 " + locator);
}

async function composerFlow(page) {
  const editor = dialog(page);
  const choices = editor.getByRole("region", { name: "可选场景" });
  const schedule = editor.getByRole("region", { name: "执行顺序" });
  const search = editor.getByRole("textbox", { name: "查找场景" });
  const save = button(editor, "保存");
  const title = editor.getByRole("textbox", { name: "套件名称" });
  const writes = [];
  page.on("request", r => { if (r.method() !== "GET") writes.push([r.method(),r.postDataJSON()]); });
  await page.goto(origin + "/e2e/suites?project_id=101");
  await button(page, "新建业务链").first().click();
  await choices.getByText(/共 1,?200 个/).waitFor();
  assert.ok(await save.isDisabled());
  await title.fill("下单和付款");
  assert.ok(await save.isDisabled());
  await search.fill("核对付款状态");
  await choices.getByText(/共 2 个/).waitFor();
  assert.match(await choices.innerText(), /order-00004/);
  await button(choices, "添加到主体 #4").click();
  assert.ok(await button(choices, "已在主体 #4").isDisabled());
  await button(choices, "添加到主体 #1200").click();
  await button(schedule, "上移 主体 #1200").click();
  await button(schedule, "移除 主体 #4").click();
  await button(editor, "撤销").click();
  await button(editor, "选择前置").click();
  await button(choices, "添加到前置 #4").click();
  await button(editor, "选择清理").click();
  await search.fill("#1199");
  await button(choices, "添加到清理 #1199").click();
  await editor.getByText(/阻断 1/).first().waitFor();
  await capture(page, "ordered-suite");
  await page.setViewportSize(phone);
  await withinWidth(editor);
  await withinWidth(schedule);
  await button(schedule, "移除 清理 #1199").click();
  await capture(page, "ordered-suite-phone");
  assert.deepEqual(writes, []);
  await save.click();
  await editor.waitFor({ state: "hidden" });
  assert.deepEqual(writes.map(r => r[0]), ["POST"]);
  const payload = writes[0][1];
  assert.deepEqual(payload.scenario_refs.map(r => r.scenario_id), [1200, 4]);
  assert.deepEqual(payload.setup_refs, [{scenario_id:4, version:1}]);
  assert.deepEqual(payload.teardown_refs, []);
  await row(page).getByText("下单和付款", {exact:true}).waitFor();
  await withinWidth(row(page));
  await page.locator(".el-loading-mask:visible").first().waitFor({state:"hidden"});
  await capture(page, "saved-suite-phone");
  await page.setViewportSize(desktop);

  const path = origin + "/e2e/suites?project_id=101&suite_id=1";
  await page.goto(path);
  await schedule.getByText(/引用 v1.*当前 v3/).first().waitFor();
  await title.fill("只改名的订单链");
  await capture(page, "suite-revision");
  await save.click();
  await editor.waitFor({ state:"hidden" });
  const saved = await (await page.request.get(origin + "/api/e2e/suites/1")).json();
  assert.deepEqual(saved.scenario_refs, [{scenario_id:2, version:1},{scenario_id:1, version:1,note:"保留原注释"}]);
  assert.equal(saved.name, "只改名的订单链");
  assert.equal(writes[1][0],"PUT");
  await page.goto(path);
  await schedule.getByText(/引用 v1.*当前 v3/).first().waitFor();
  await title.fill("不应覆盖");
  assert.equal((await page.request.put(origin + "/api/e2e/suites/1", { data:{name:"其他标签的新名称"} })).status(), 200);
  await save.click();
  await editor.getByText(/套件已变化/).first().waitFor();
  assert.equal(await title.inputValue(), "不应覆盖");
  assert.ok(await save.isDisabled());
  await capture(page, "suite-conflict");
  await button(editor,"读取最新套件").click();
  const reloaded = page.waitForResponse(r => r.url() === origin + "/api/e2e/suites/1" && r.request().method() === "GET");
  await button(page, "放弃并读取").click();
  assert.ok((await reloaded).ok());
  await page.waitForFunction(() => document.querySelector('input[aria-label="套件名称"]')?.value === "其他标签的新名称");
  await schedule.getByText(/引用 v1.*当前 v3/).first().waitFor();
  assert.equal(await title.inputValue(), "其他标签的新名称");
  await button(editor, "取消").click();
  await editor.waitFor({state:"hidden"});
  assert.equal(new URL(page.url()).searchParams.get("suite_id"),null);
}

async function composerRetry(page) {
  const editor = dialog(page);
  let fail = true;
  await page.route("**/api/e2e/scenarios/choices**", route => fail ? route.fulfill({status:503, json:{detail:"测试故障"}}) : route.continue());
  await page.goto(origin + "/e2e/suites?project_id=101&suite_id=1");
  await button(editor,"重试读取已选场景").waitFor();
  assert.ok(await button(editor,"保存").isDisabled());
  fail = false;
  await button(editor,"重试读取已选场景").click();
  await button(editor,"重试搜索").click();
  await editor.getByText(/引用 v1.*当前 v3/).first().waitFor();
  await button(editor,"确认当前版本 主体 #1").click();
  await button(editor,"取消").click();
  await button(page,"继续编辑").click();
  await button(editor,"保存").click();
  await editor.waitFor({state:"hidden"});
  const saved = await (await page.request.get(origin + "/api/e2e/suites/1")).json();
  assert.equal(saved.scenario_refs[1].version,3);
  assert.equal(saved.scenario_refs[1].note,"保留原注释");
  assert.equal(saved.setup_refs[0].version,1);
}


async function findAsset(page, title, query, expected) {
  const combo = dialog(page).getByRole("combobox", { name: title, exact: true });
  await combo.click();
  await combo.fill(query);
  await page.locator(".el-select-dropdown__item:visible").filter({ hasText: expected }).first().click();
}

async function webOwnership(page) {
  const writes = [];
  page.on("request", r=>{ if (r.method()!=="GET") writes.push({url:new URL(r.url()).pathname,body:r.postDataJSON()}); });
  const api = origin+"/api/e2e/";
  async function create(kind, data) {
    const response = await page.request.post(api+kind,{data});
    assert.equal(response.status(),200,await response.text());
    return response.json();
  }
  const get = async (kind,id) => (await page.request.get(api+kind+"/"+id)).json();
  const environment = {base_url:"http://127.0.0.1:1/demo",name:"待认领环境",code:"qa-2"};
  const first = await create("environments",{...environment,auth_mode:"form",auth_password:"local-synthetic",
    isolated:true,allow_origins:["http://127.0.0.1:7"]});
  await create("environments",{...environment,name:"筛选外的环境",code:"second-preview"});
  await page.setViewportSize(phone);
  const visit = async kind => page.goto(origin+"/e2e/"+kind+"?project_id=-1");
  await visit("environments");
  const search = page.getByRole("textbox",{name:"搜索环境"});
  await search.fill("#"+first.id);
  await search.press("Enter");
  await row(page).getByText("待认领环境",{exact:true}).waitFor();
  assert.equal(await page.locator(".el-table__row:visible").count(),1);
  const check = page.getByRole("dialog",{name:"核对批量归属"});
  async function prepare(project) {
    await page.getByRole("combobox",{name:"归属目标项目"}).press("Enter");
    await page.getByRole("option",{name:project,exact:true}).click();
    await button(page,"批量归属到该项目").click();
    await check.getByText(/全部 \d+ 个未归属/).waitFor();
    await withinWidth(check);
  }
  const cancel = button(check,"取消");
  const confirm = button(check,"确认归属");
  await prepare("订单中心");
  await check.getByText(/标识与目标项目/).waitFor();
  assert.ok(await confirm.isDisabled());
  await capture(page,"web-ownership-conflict");
  await check.getByRole("link",{name:"查看 #"+first.id,exact:true}).click();
  const detail = page.getByRole("dialog",{name:"编辑测试环境"});
  await detail.waitFor();
  await button(detail,"取消").click();
  await detail.waitFor({state:"hidden"});
  assert.equal(writes.length,0);
  await prepare("独立项目");
  const agree = check.getByText("确认清除原目标设置",{exact:true});
  await check.getByText(/全部 2 个未归属环境/).waitFor();
  await check.getByText("待认领环境",{exact:true}).waitFor();
  await check.getByText("登录配置、额外来源、沙箱授权",{exact:true}).waitFor();
  assert.ok(await confirm.isDisabled());
  await agree.click();
  assert.ok(await confirm.isEnabled());
  await cancel.click();
  await check.waitFor({state:"hidden"});
  assert.equal(writes.length,0);
  await button(page,"批量归属到该项目").click();
  await agree.waitFor();
  assert.ok(await confirm.isDisabled(),"取消后的确认不可复用");
  await agree.click();
  await create("environments",{...environment,name:"确认时新导入",code:"third-preview"});
  await confirm.click();
  await check.getByText(/待归属资产已变化/).waitFor();
  assert.ok(await confirm.isDisabled());
  const unchanged = await get("environments",first.id);
  assert.ok(unchanged.has_password && unchanged.isolated && !unchanged.project_id);
  await button(check,"重新核对").click();
  await check.getByText(/全部 3 个未归属环境/).waitFor();
  assert.ok(await confirm.isDisabled(),"重新核对后需重新确认清除设置");
  await agree.click();
  await capture(page,"web-ownership-phone");
  await confirm.click();
  await check.waitFor({state:"hidden"});
  const saved = await get("environments",first.id);
  assert.ok(!saved.isolated && !saved.has_password && saved.project_id===103);
  assert.deepEqual(saved.allow_origins,[]);
  assert.equal(writes.length,2);
  assert.notEqual(writes[0].body.preview_key,writes[1].body.preview_key);
  assert.ok(writes[1].body.reset_target_settings);
  const scenario = await create("scenarios",{name:"待归属场景",code:"pending-ownership",steps:[{action:"navigate",url:"/orders"}]});
  const suite = await create("suites",{name:"待归属套件",scenario_refs:[{scenario_id:scenario.id,version:1}]});
  await visit("suites");
  await prepare("订单中心");
  await check.getByText(/先核对场景归属/).waitFor();
  assert.ok(await confirm.isDisabled());
  await cancel.click();
  assert.equal(writes.length,2);
  for (const [kind,id] of [["scenarios",scenario.id],["suites",suite.id]]) {
    await visit(kind);
    await prepare("订单中心");
    assert.ok(await confirm.isEnabled());
    await confirm.click();
    await check.waitFor({state:"hidden"});
    assert.equal((await get(kind,id)).project_id,101);
    assert.deepEqual(writes.at(-1).body.types,[kind]);
    assert.equal(writes.at(-1).body.reset_target_settings,false);
  }
  assert.equal(writes.length,4);
  assert.ok(writes.every(r=>r.url==="/api/e2e/ownership/assign" && r.body.preview_key));
}

async function webTarget(page) {
  const initial = {
    project_id:103, name:"登录演练站", code:"login-preview", base_url:"http://127.0.0.1:1/shop",
    auth_mode:"form", auth_username:"演练账号", auth_password:"local-synthetic", login_url:"/login",
    isolated:true, allow_origins:["http://127.0.0.1:7"],
  };
  const response = await page.request.post(origin+"/api/e2e/environments",{data:initial});
  assert.equal(response.status(),200);
  const before = await response.json();
  assert.equal(before.has_password,true);
  const url=origin+"/e2e/environments?project_id=103&environment_id="+before.id;
  const endpoint = origin+"/api/e2e/environments/"+before.id;
  const writes = [];
  page.on("request",r=>{if(r.method()!=="GET")writes.push(r.postDataJSON());});
  const editor = page.getByRole("dialog",{name:"编辑测试环境"});
  const save = button(editor,"保存");
  const host = editor.getByRole("textbox",{name:"被测网站地址"});
  const user = editor.getByRole("textbox",{name:"登录用户名"});
  const password = editor.locator("input[aria-label=登录密码]");
  const reset = editor.getByRole("checkbox",{name:"确认清除原目标设置"});
  await page.setViewportSize(phone);
  await page.goto(url);
  await user.waitFor();
  assert.equal(await password.inputValue(),"");
  assert.ok(await save.isEnabled());
  await user.fill("另一个账号");
  assert.ok(await save.isDisabled(),"不能给新账号自动复用原密码");
  await editor.getByText(/填写新密码或清除已保存的密码/).waitFor();
  await editor.getByText("清除已保存的密码",{exact:true}).click();
  assert.ok(await save.isEnabled());
  await button(editor,"取消").click();
  await editor.waitFor({state:"hidden"});
  assert.equal(writes.length,0);
  const target="http://127.0.0.1:1/new-target";
  await page.goto(url);
  await password.fill("temporary-input");
  await host.fill(target);
  await editor.getByText("确认清除原目标设置",{exact:true}).waitFor();
  assert.ok(!(await reset.isChecked()));
  assert.ok(await save.isDisabled());
  assert.equal(await password.count(),0);
  assert.ok(await editor.getByRole("switch",{name:"沙箱模式"}).isDisabled());
  assert.ok(!(await editor.getByRole("switch",{name:"沙箱模式"}).isChecked()));
  await withinWidth(editor);
  await editor.getByText("确认清除原目标设置",{exact:true}).click();
  assert.ok(await reset.isChecked());
  await capture(page,"target-reset");
  assert.ok(await save.isEnabled());
  await host.fill("http://127.0.0.1:1/third-target");
  assert.ok(await save.isDisabled(),"确认后再次变更需重新核对");
  await host.fill(target);
  await editor.getByText("确认清除原目标设置",{exact:true}).click();
  await save.click();
  await editor.waitFor({state:"hidden"});
  assert.equal(writes.length,1);
  assert.equal(writes[0].reset_target_settings,true);
  assert.equal(writes[0].expected_updated_at,before.updated_at);
  assert.ok(!writes[0].auth_password && !writes[0].auth_username && !writes[0].isolated);
  assert.deepEqual(writes[0].allow_origins,[]);
  const after = await (await page.request.get(endpoint)).json();
  assert.ok(!after.has_password && !after.isolated && after.base_url===target);
  assert.deepEqual(after.auth_config,{mode:"none"});
  await page.getByText(/已清除原登录配置/).first().waitFor();
}

async function projectLinks(page) {
  const posted=[];
  page.on("request", r=>{ if (r.method()!=="GET") posted.push(new URL(r.url()).pathname); });
  for (const [type,key,editor] of [
    ["scenarios","scenario_id",page.locator(".scenario-editor:visible")],
    ["suites","suite_id",page.locator(".suite-composer:visible")],
    ["environments","environment_id",page.getByRole("dialog",{name:"编辑测试环境"})],
  ]) {
    const entry = origin+"/e2e/"+type+"?"+key+"=1";
    const scoped = entry+"&project_id=101";
    const read = u=>u.pathname==="/api/e2e/"+type+"/1";
    await page.goto(entry+"&project_id=103");
    await page.waitForLoadState("networkidle");
    assert.equal(await editor.count(),0,type+" 不应打开其他项目下的编辑器");
    await page.getByText(/当前范围内找不到/).first().waitFor();
    await page.waitForURL(u=>!u.searchParams.has(key));
    assert.equal(new URL(page.url()).searchParams.get("project_id"),"103");
    await page.goto(entry);
    await editor.waitFor();
    await page.waitForURL(u=>u.searchParams.get("project_id")==="0");
    await page.route(read, r=>r.fulfill({status:503,json:{detail:"模拟详情暂时不可读取"}}),{times:1});
    await page.goto(scoped);
    const again=button(page,"重试加载详情");
    await again.waitFor();
    assert.equal(await editor.count(),0);
    assert.equal(new URL(page.url()).searchParams.get(key),"1");
    const detail=page.waitForRequest(r=>read(new URL(r.url())));
    await again.click();
    assert.equal(new URL((await detail).url()).searchParams.get("project_id"),"101");
    await editor.waitFor();
    // 检查即使响应错误地带回别的项目，浏览器也不会把该对象送入编辑器。
    await page.route(read, async route=>{
      const response = await route.fetch();
      const data = await response.json();
      await route.fulfill({response,json:{...data,project_id:103}});
    },{times:1});
    await page.goto(scoped);
    await page.getByText(/当前范围内找不到/).first().waitFor();
    assert.equal(await editor.count(),0);
  }
  await page.goto(origin+"/e2e/scenarios?project_id=101&scenario_id=1&review_suite=2");
  await page.getByText(/套件或场景已变化/).first().waitFor();
  assert.equal(await page.locator(".scenario-editor:visible").count(),0);
  assert.deepEqual(posted,[]);
}

async function suiteTrend(page) {
  const visits = [], writes = [];
  page.on("request", r=>{
    const u=new URL(r.url());
    if(u.pathname.endsWith("/trend"))visits.push(u);
    if(r.method() !== "GET")writes.push(u.pathname);
  });
  const first = u => u.pathname === "/api/e2e/suites/1/trend";
  await page.route(first, r=>r.fulfill({status:503, json:{detail:"模拟读取失败"}}),{times:1});
  await page.setViewportSize(phone);
  await page.goto(origin + "/e2e/suites?project_id=101");
  const search = page.getByRole("textbox",{name:"搜索套件"});
  async function open(id, text) {
    await search.fill("#"+id);
    await search.press("Enter");
    await row(page).getByText(text,{exact:true}).waitFor();
    await button(row(page),"趋势").click();
  }
  const drawer = page.getByRole("dialog",{name:"执行趋势"});
  await open(1,"提交订单与回查");
  await button(drawer,"重新加载趋势").click({timeout:3500});
  await drawer.getByText(/近 10 次/).first().waitFor();
  await withinWidth(drawer);
  await drawer.getByText(/取消.*计入/).first().waitFor();
  const link = drawer.getByRole("link",{name:"查看执行报告 #44",exact:true});
  await link.waitFor();
  assert.equal(await drawer.getByRole("link").count(),10);
  await capture(page,"suite-trend-phone");
  const [report]=await Promise.all([page.waitForEvent("popup"),link.click()]);
  await report.getByRole("dialog",{name:"执行报告 #44",exact:true}).waitFor();
  assert.equal(new URL(report.url()).searchParams.get("project_id"),"101");
  await report.close();
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({state:"hidden"});
  let release;
  const unblock = new Promise(resolve=>{release=resolve;});
  await page.route(first,async r=>{
    const response = await r.fetch();
    await unblock;
    await r.fulfill({response}).catch(()=>{});
  },{times:1});
  const pending = page.waitForRequest(r=>first(new URL(r.url())));
  await open(1,"提交订单与回查");
  await pending;
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({state:"hidden"});
  await open(240,"订单回归 240");
  await drawer.getByText(/没有已结束的执行记录/).waitFor();
  release();
  await page.waitForLoadState("networkidle");
  assert.ok(await drawer.getByText(/没有已结束的执行记录/).isVisible());
  assert.equal(await drawer.getByRole("link").count(),0);
  assert.ok(visits.length===4 && visits.every(u=>u.searchParams.get("project_id")==="101"));
  assert.deepEqual(writes,[]);
}

async function runSearch(page) {
  const url = origin + "/e2e/runs?project_id=101";
  const assetRequests = [];
  page.on("request", r => { if (/\/e2e\/(suites|environments)/.test(r.url())) assetRequests.push(r.url()); });
  await page.route(/\/api\/e2e\/(suites|environments)/, route => route.fulfill({ status: 503, json:{detail:"模拟配置列表失败"} }));
  await page.goto(url);
  await row(page).getByText(/提交订单与回查.*订单沙箱/).waitFor();
  const input = page.getByRole("textbox", { name: "搜索执行记录" });
  for (const [key, result] of [["#3", "订单回归 3"],["订单回归 3","订单回归 3"],["订单沙箱","提交订单与回查"]]) {
    await input.fill(key);
    const received = page.waitForResponse(r => new URL(r.url()).searchParams.get("keyword") === key);
    await input.press("Enter");
    assert.ok((await received).ok());
    await row(page).getByText(new RegExp(result)).waitFor();
    if (key === "#3") assert.equal(await page.locator(".web-run-table .el-table__row").count(), 1);
  }
  await page.locator(".el-select__wrapper").filter({has:page.getByRole("combobox", {name:"按执行状态筛选"})}).click();
  await page.getByRole("option", {name:"执行失败", exact:true}).click();
  await page.waitForLoadState("networkidle");
  await page.reload();
  await row(page).waitFor();
  assert.equal(await input.inputValue(),"订单沙箱");
  assert.equal(new URL(page.url()).searchParams.get("status"),"failed");
  await button(row(page), "查看报告").click();
  const report = page.locator(".el-drawer:visible").first();
  await report.getByText("订单沙箱", {exact:true}).first().waitFor();
  await report.getByText("提交订单与回查", {exact:true}).first().waitFor();
  assert.deepEqual(assetRequests, []);
  await page.setViewportSize(phone);
  await page.goto(url + "&keyword=%233");
  await row(page).getByText(/订单回归 3.*订单沙箱/).waitFor();
  await withinWidth(row(page));
  await capture(page, "history-phone");
}

async function runSetup(page) {
  const link = origin + "/e2e/runs?project_id=101";
  const dialogBox = dialog(page);
  const plan = dialogBox.getByRole("region", { name:"执行前检查" });
  const writes = [];
  const reads = [];
  page.on("request", r => {
    if (r.method() !== "GET") writes.push(r.url());
    if (/\/e2e\/(suites|environments)/.test(r.url())) reads.push(new URL(r.url()));
  });
  await page.goto(link);
  await button(page,"执行套件").first().click();
  await dialogBox.getByText("请选择业务链",{exact:true}).waitFor();
  assert.ok(await button(dialogBox,"执行").isDisabled());
  await findAsset(page,"选择 Web 套件","#2","订单回归 2");
  await findAsset(page,"选择 Web 环境","#1","订单沙箱");
  await plan.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  assert.ok(await button(dialogBox,"执行").isEnabled());
  await capture(page, "suite-launch");
  await button(dialogBox,"取消").click();
  await dialogBox.waitFor({state:"hidden"});
  await button(page,"定时回归").click();
  await findAsset(page, "选择 Web 套件", "#2", "订单回归 2");
  await findAsset(page, "选择 Web 环境", "订单沙箱", "订单沙箱");
  await plan.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  const command = await dialogBox.locator("textarea").first().inputValue();
  assert.match(command, /"suite_id":2/);
  assert.match(command, /"environment_id":1/);
  assert.match(command, /"execution_mode":"regression"/);
  assert.match(command, /"preflight_key":"[a-f0-9]{64}"/);
  await button(dialogBox,"关闭").last().click();
  await page.goto(link + "&suite=2&check_env=1");
  await plan.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  await page.goto(link + "&suite=2&check_env=99999");
  await dialogBox.getByText(/指定的环境不可用/).waitFor();
  assert.ok(await button(dialogBox,"执行").isDisabled());
  assert.ok(reads.length && reads.every(r => r.pathname.endsWith("/choices") && Number(r.searchParams.get("size")) <= 20));
  assert.deepEqual(writes,[]);
}

async function singlePreview(page) {
  await page.goto(origin + "/e2e/scenarios?project_id=101");
  const writes = [];
  page.on("request", r => { if (r.method() !== "GET") writes.push(r.url()); });
  await button(row(page), "执行").click();
  await findAsset(page,"选择 Web 环境","#1","订单沙箱");
  const preview = dialog(page).getByRole("region",{name:"执行前检查"});
  await preview.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  assert.ok(await button(dialog(page),"执行").isEnabled());
  await capture(page, "trial-preview");
  await page.setViewportSize(phone);
  await withinWidth(dialog(page));
  await withinWidth(preview);
  await capture(page, "trial-preview-phone");
  await page.route("**/api/e2e/scenarios/*/preflight**", route => route.fulfill({status:503,json:{detail:"场景暂时不可读"}}));
  await button(preview,"重新检查").click();
  await preview.getByText("场景暂时不可读").waitFor();
  assert.ok(await button(dialog(page),"执行").isDisabled());
  assert.deepEqual(writes,[]);
}


async function trialDrift(page) {
  const path = origin + "/api/e2e/scenarios/1200";
  async function revise(version) {
    const update = await page.request.put(path, {data:{
      expected_version: version - 1, code:"order-01200", name:"核对付款状态",
      steps:[{action:"navigate",url:"/orders"}, {action:"assert_text", target:{type:"css",name:"#result"}, expected:"第" + version + "版"}],
    }});
    assert.equal(update.status(),200,await update.text());
    assert.equal((await update.json()).current_version,version);
    const approve = await page.request.post(path + "/approve", {data:{expected_version: version}});
    assert.equal(approve.status(),200,await approve.text());
  }
  const preview = dialog(page).getByRole("region",{name:"执行前检查"});
  const submit = button(dialog(page),"执行");
  const writes = [];
  page.on("request", r => { if (r.method() !== "GET") writes.push(r.url()); });
  const open = async () => {
    await page.goto(origin + "/e2e/scenarios?project_id=101");
    await button(row(page),"执行").click();
    await dialog(page).getByText(/单场景试运行/).waitFor();
  };
  await open();
  await revise(2);
  await findAsset(page, "选择 Web 环境","#1","订单沙箱");
  await preview.getByText(/打开时为 v1.*当前为 v2/).waitFor();
  assert.ok(await submit.isDisabled());
  assert.deepEqual(writes, []);
  assert.doesNotMatch(await preview.innerText(), /可执行/);
  assert.match(await preview.innerText(), /版本已变，需重新核对/);
  await capture(page,"trial-version-before");
  await button(preview,"查看最新场景").click();
  await page.locator(".scenario-editor:visible").waitFor();
  await open();
  await findAsset(page, "选择 Web 环境","#1","订单沙箱");
  await preview.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  assert.ok(await submit.isEnabled());
  await revise(3);
  const reply = page.waitForResponse(r => r.request().method()==="POST" && r.url() === origin + "/api/e2e/runs");
  await submit.click();
  assert.equal((await reply).status(),409);
  await preview.getByText(/已变化.*重新检查/).waitFor();
  assert.ok(await submit.isDisabled());
  await button(preview, "重新检查").click();
  await preview.getByText(/打开时为 v2.*当前为 v3/).waitFor();
  assert.ok(await submit.isDisabled());
  assert.deepEqual(writes,[origin + "/api/e2e/runs"]);
  const runs = await (await page.request.get(origin + "/api/e2e/runs?project_id=101&size=1")).json();
  assert.equal(runs.total,44);
  assert.doesNotMatch(await preview.innerText(), /可执行/);
  assert.match(await preview.innerText(), /版本已变，需重新核对/);
  await capture(page,"trial-version-after");
}


async function viewportChecks(page) {
  const pages = [["scenarios","核对付款状态"], ["suites","订单回归 240"], ["environments","隔离回归环境 240"]];
  for (const [asset, title] of pages) {
    await page.goto(origin + "/e2e/" + asset + "?project_id=101");
    await row(page).waitFor();
    await page.waitForLoadState("networkidle");
    for (const width of [320, 390, 768, 1024, 1280, 1440]) {
      await page.setViewportSize({width, height:844});
      await ready(page);
      const first = row(page);
      const name = first.getByText(title,{exact:true}).first();
      await name.scrollIntoViewIfNeeded();
      await ready(page);
      const readable = await name.evaluate(el => {
        const box = el.getBoundingClientRect();
        const node = document.elementFromPoint(box.left + 7, box.top + box.height/2);
        return box.left >= 0 && box.right <= innerWidth && box.width > 42 && !!node && (el.contains(node) || node.contains(el));
      });
      assert.ok(readable, "记录名称被遮挡 " + asset + " " + width);
      await withinWidth(page.locator(".page").last());
      if (width <= 768) {
        assert.match(await first.innerText(), /订单中心/);
        await withinWidth(first);
      }
      if (width === 390) await capture(page,asset + "-readable");
    }
  }
}

async function scopedAssets(page) {
  for (const kind of ["scenarios", "suites", "environments"]) {
    const issued = [];
    const path = "/api/e2e/" + kind;
    let failed = false;
    await page.route("**" + path + "?*", async r => {
      const query = new URL(r.request().url()).searchParams;
      issued.push(query);
      if (!failed && query.get("keyword") === "故障") {
        failed = true;
        return r.fulfill({status:503,json:{detail:"模拟加载失败"}});
      }
      return r.continue();
    });
    await page.goto(origin + "/e2e/" + kind + "?project_id=101");
    await row(page).waitFor();
    await page.waitForLoadState("networkidle");
    assert.equal(issued.length,1,kind + " 不应先读全部项目");
    assert.equal(issued[0].get("project_id"),"101");
    const input = page.getByRole("textbox",{name:"搜索" + ({scenarios:"场景",suites:"套件",environments:"环境"})[kind]});
    await input.fill("故障");
    await input.press("Enter");
    const retry = button(page,"重新加载" + ({scenarios:"场景",suites:"套件",environments:"环境"})[kind]);
    await retry.waitFor();
    assert.equal(await page.locator(".el-table__row:visible").count(),0);
    await retry.click();
    await button(page,"清除搜索").waitFor();
    await button(page,"清除搜索").click();
    await row(page).waitFor();
    assert.equal(new URL(page.url()).searchParams.get("project_id"),"101");
    await input.fill("#1");
    await input.press("Enter");
    await row(page).getByText(({scenarios:"检查测试账号",suites:"提交订单与回查",environments:"订单沙箱"})[kind],{exact:true}).first().waitFor();
    assert.equal(await page.locator(".el-table__row:visible").count(),1);
  }
}

async function firstScenario(page) {
  const site = process.env.ATP_LOCAL_SCENARIO_SITE;
  assert.match(site,/^http:\/\/127\.0\.0\.1:\d+$/);
  async function create(path,data) {
    const response = await page.request.post(origin+"/api/"+path,{data});
    assert.equal(response.status(),200,await response.text());
    return response.json();
  }
  const project = await create("projects",{name:"手动验收项目"});
  const environment = await create("e2e/environments",{project_id:project.id, name:"演练网站", code:"demo",
    base_url:site, isolated:false});
  const writes = [];
  page.on("request",r=>{
    const url = new URL(r.url());
    if (r.method()!=="GET") writes.push({path:url.pathname,data:r.postDataJSON()});
  });
  await page.setViewportSize(phone);
  await page.goto(origin+"/e2e/scenarios?project_id="+project.id);
  await button(page,"手动编写场景").click();
  const editor = page.locator(".el-drawer:visible");
  const save = button(editor,"保存场景");
  await save.waitFor();
  await capture(page,"first-scenario-empty");
  const shortcut = button(editor,"检查页面文字");
  assert.ok(await shortcut.evaluate(el=>{
    const rect = el.getBoundingClientRect();
    return rect.y >= 0 && rect.bottom < window.innerHeight - 60;
  }),"手机首屏必须能看到添加第一个检查的入口");
  assert.equal(await editor.getByText(/来源与验证状态/).count(),0);
  await withinWidth(editor.locator(".editor-body"));
  const name = editor.getByRole("textbox",{name:"场景名",exact:true});
  const code = editor.getByRole("textbox",{name:"场景编号",exact:true});
  await name.fill("订单页已就绪");
  await code.fill("   ");
  await shortcut.click();
  const path = editor.getByRole("textbox",{name:"页面路径",exact:true});
  const text = editor.getByRole("textbox",{name:"可见文字",exact:true});
  await path.fill("/demo");
  await text.fill("就绪");
  await capture(page,"first-scenario-starter");
  await save.click();
  await editor.getByText(/请填写场景编号/).first().waitFor();
  assert.equal(writes.length,0);
  await code.fill("orders-ready");
  await path.fill("//other.invalid/");
  await save.click();
  await editor.getByText(/请填写以单个/).first().waitFor();
  assert.equal(writes.length,0);
  await path.fill("/demo");
  await text.fill(" ");
  await save.click();
  await editor.getByText(/请填写要检查的文字/).first().waitFor();
  assert.equal(writes.length,0);
  await text.fill("就绪");
  await button(editor,"编辑完整步骤").click();
  await editor.locator("[data-step='0']").waitFor();
  assert.equal(await editor.locator("[data-step]").count(),2);
  await button(editor,"校验场景").click();
  await page.getByText(/校验通过/).first().waitFor();
  assert.equal(writes.length,1);
  assert.equal(writes[0].path,"/api/e2e/scenarios/validate");
  const savedResponse = page.waitForResponse(r=>new URL(r.url()).pathname==="/api/e2e/scenarios" && r.request().method()==="POST");
  await save.click();
  const saved = await (await savedResponse).json();
  assert.equal(saved.project_id,project.id);
  assert.equal(saved.review_status,"draft");
  assert.equal(saved.current_version,1);
  assert.equal(saved.code,"orders-ready");
  assert.equal(saved.steps.length,2);
  assert.deepEqual(saved.steps[0],{action:"navigate",url:"/demo"});
  assert.equal(saved.steps[1].action,"assert_visible");
  assert.equal(saved.steps[1].target.type,"text");
  assert.equal(saved.steps[1].target.name,"就绪");
  assert.equal(saved.steps[1].target.exact,true);
  assert.equal(writes.length,2);
  assert.equal(writes[1].path,"/api/e2e/scenarios");
  await editor.getByText("编辑测试场景 #"+saved.id,{exact:true}).waitFor();
  await withinWidth(editor.locator(".editor-footer"));
  assert.ok(await save.isDisabled());
  assert.equal(await button(editor,"试运行").count(),0);
  await editor.getByText(/已保存草稿/).first().waitFor();
  const summary = editor.getByRole("region",{name:"本次检查"});
  await summary.getByText(/打开.*\/demo/).waitFor();
  await summary.getByText(/显示.*就绪/).waitFor();
  assert.ok(await summary.evaluate(el=>el.getBoundingClientRect().bottom < window.innerHeight-60));
  assert.ok(!(await editor.textContent()).includes('${"${uuid}"}'),"变量示例不可泄漏模板语法");
  const samples = editor.locator("summary").filter({hasText:"变量示例"});
  await samples.click();
  await editor.getByText("${uuid}",{exact:true}).first().waitFor();
  await samples.click();
  await summary.evaluate(el=>el.parentElement.parentElement.scrollTop=0);
  await capture(page,"first-scenario-saved");
  const approve = button(editor,"通过审核");
  await approve.click();
  await button(page.locator(".el-message-box:visible"),"确定").click();
  const trial = button(editor,"试运行");
  await trial.waitFor();
  assert.equal(writes[2].path,"/api/e2e/scenarios/"+saved.id+"/approve");
  assert.equal(writes[2].data.expected_version,1);
  await name.fill("新内容还没有审核");
  assert.ok(await trial.isDisabled());
  await name.fill(saved.name);
  assert.ok(await trial.isEnabled());
  await withinWidth(editor.locator(".editor-footer"));
  await trial.click();
  const preview = dialog(page).getByRole("region",{name:"执行前检查"});
  await preview.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  assert.equal(writes.length,3);
  await button(dialog(page),"取消").click();
  await editor.getByText("已通过",{exact:true}).waitFor();
  assert.equal(writes.length,3);
  await trial.click();
  await preview.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
  await withinWidth(dialog(page));
  assert.equal(await page.locator(".el-message:visible").count(),0,"不能用连续的成功提示遮住执行确认");
  await capture(page,"first-scenario-run");
  const runResponse = page.waitForResponse(r=>r.request().method()==="POST" && new URL(r.url()).pathname==="/api/e2e/runs");
  await button(dialog(page),"执行").click();
  const response = await runResponse;
  assert.ok(response.ok(),await response.text());
  const run = (await response.json()).run_id;
  assert.equal(writes.length,4);
  assert.ok(writes[3].data.preflight_key);
  assert.equal(writes[3].data.environment_id,environment.id);
  assert.deepEqual(writes[3].data.scenario_ids,[saved.id]);
  await page.waitForURL(u=>u.pathname==="/e2e/runs" && u.searchParams.get("project_id")===String(project.id));
  await editor.getByText("执行报告 #"+run,{exact:true}).waitFor();
  await editor.getByText(/本次回归通过/).first().waitFor({timeout:45000});
  await withinWidth(editor);
  await capture(page,"first-scenario-result");
  await page.goto(origin+"/e2e/scenarios?project_id="+project.id);
  const search = page.getByRole("textbox",{name:"搜索场景"});
  await search.fill("完全无关");
  await search.press("Enter");
  await row(page).waitFor({state:"hidden"});
  await button(page,"新建测试场景").click();
  await name.fill("不切换编辑方式直接保存");
  await code.fill("quick-check");
  await shortcut.click();
  await path.fill("/second");
  await text.fill("待处理");
  const direct = page.waitForResponse(r=>new URL(r.url()).pathname==="/api/e2e/scenarios" && r.request().method()==="POST");
  await save.click();
  const item = await (await direct).json();
  assert.equal(item.steps[0].url,"/second");
  assert.equal(item.steps[1].target.name,"待处理");
  assert.equal(item.review_status,"draft");
  await editor.getByText("编辑测试场景 #"+item.id,{exact:true}).waitFor();
  await approve.waitFor();
  await button(editor,"取消").click();
  await editor.waitFor({state:"hidden"});
  assert.equal(await search.inputValue(),"完全无关");
  await page.goto(origin+"/e2e/scenarios?project_id=101&create=1&requirement_id=1");
  await editor.getByText("第 1 个退款条件",{exact:true}).first().waitFor();
  assert.ok(await save.isDisabled(),"带入需求本身不算用户修改");
  await button(editor,"取消").click();
  await editor.waitFor({state:"hidden"});
  assert.equal(writes.length,5);
}

async function guideSteps(page) {
  const guide = page.getByRole("region", {name:"Web 测试操作导航"});
  await page.goto(origin + "/e2e/runs?project_id=102");
  await button(guide,"收起").click();
  await button(page,"配置测试环境").click();
  await button(guide,"展开").waitFor();
  await page.waitForLoadState("networkidle");
  assert.equal(new URL(page.url()).searchParams.get("project_id"),"102");
  await button(page,"新建测试环境").first().click();
  const modal = dialog(page);
  await modal.getByText("新项目",{exact:true}).first().waitFor();
  const save = button(modal,"保存");
  assert.ok(await save.isDisabled());
  await modal.getByRole("textbox",{name:"环境名",exact:true}).fill("演练网站");
  await modal.getByRole("textbox",{name:"环境标识"}).fill("first-site");
  const url = modal.getByRole("textbox",{name:"被测网站地址"});
  await url.fill("缺少协议");
  assert.ok(await save.isDisabled());
  await url.fill("http://127.0.0.1:1");
  await page.setViewportSize(phone);
  await withinWidth(modal);
  await capture(page,"first-setup-phone");
  await save.click();
  await row(page).getByText("演练网站",{exact:true}).waitFor();
  await button(page,"去创建场景").click();
  await page.waitForURL("**/e2e/scenarios?**");
  assert.equal(new URL(page.url()).searchParams.get("project_id"),"102");
  await page.getByRole("button",{name:"手动编写场景",exact:true}).waitFor();
  await button(guide,"展开").click();
  await guide.getByText(/1 个环境/).waitFor();
  await capture(page,"after-first-setup");
}

async function requirementPicker(page) {
  const requests = [];
  page.on("request", req => {
    const url = new URL(req.url());
    if (url.pathname.startsWith("/api/") && (url.pathname.includes("/requirements") || url.pathname.includes("/e2e/environments"))) requests.push(url);
  });
  await page.goto(origin + "/e2e/scenarios?project_id=101");
  await row(page).waitFor();
  await button(page,"AI 从需求生成草稿").click();
  await findAsset(page, "选择所测需求", "#1", "第 1 个退款条件");
  await dialog(page).getByText("第 1 个退款条件",{exact:true}).waitFor();
  await button(dialog(page),"取消").click();
  await button(row(page),"编辑").click();
  const drawer = page.locator(".scenario-editor:visible");
  const meta = drawer.locator("details").filter({has:page.locator("summary",{hasText:"场景信息"})});
  if (!(await meta.evaluate(el => el.open))) await meta.locator("summary").click();
  await drawer.getByText("第 1 个退款条件",{exact:true}).first().waitFor();
  await page.goto(origin + "/e2e/suites?project_id=101");
  await button(page,"AI 从需求生成业务链").click();
  await findAsset(page, "选择所测需求", "第 2 个退款条件", "第 2 个退款条件");
  await findAsset(page, "业务链参考环境", "#1", "订单沙箱");
  await capture(page,"requirements-search");
  assert.ok(requests.length && requests.every(r => r.pathname.endsWith("/choices") && Number(r.searchParams.get("size")) <= 20), requests.map(String).join("\n"));
}


async function apiTargets(page) {
  const entry = origin + "/executions?project_id=101";
  const start = button(page,"开始执行");
  const setup = page.getByRole("region",{name:"执行配置"});
  const combo = setup.getByRole("combobox",{name:"执行环境"});
  const reads = [], writes = [];
  page.on("request",r=>{
    const u = new URL(r.url());
    if(u.pathname.startsWith("/api/environments"))reads.push(u);
    if(r.method()!=="GET")writes.push(u.pathname);
  });
  await page.goto(entry);
  await row(page).waitFor();
  await page.waitForLoadState("networkidle");
  assert.ok(await start.isDisabled());
  await setup.getByText(/先选择执行环境/).first().waitFor();
  assert.equal(reads.length,1);
  await combo.click();
  await combo.fill("#1");
  await page.getByRole("option",{name:/本机接口沙箱/}).click();
  await setup.getByText(/隔离可写/).first().waitFor();
  await page.waitForURL(u=>u.searchParams.get("environment_id")==="1");
  assert.ok(await start.isEnabled());
  await combo.click();
  await combo.fill("演练接口站点 360");
  await page.getByRole("option",{name:/演练接口站点 360/}).click();
  await page.waitForURL(u=>u.searchParams.get("environment_id")==="360");
  await setup.getByText(/仅只读方法/).first().waitFor();
  await page.setViewportSize(phone);
  await withinWidth(setup);
  await capture(page,"api-environment");
  await page.goto(entry + "&environment_id=361");
  await setup.getByText(/指定的接口环境不可用/).waitFor();
  assert.ok(await start.isDisabled());
  assert.equal(await setup.getByText("独立接口站点",{exact:true}).count(),0);
  await page.route("**/api/environments/page?*",r=>r.fulfill({status:503,json:{detail:"模拟环境故障"}}),{times:1});
  await page.goto(entry + "&environment_id=1");
  await setup.getByText("环境加载失败", {exact:false}).first().waitFor();
  assert.ok(await start.isDisabled());
  await button(setup,"重试加载环境").click();
  await setup.getByText(/本机接口沙箱/).first().waitFor();
  assert.ok(await start.isEnabled());
  await page.goto(origin + "/executions?project_id=102");
  await setup.getByText(/当前范围没有接口环境/).waitFor();
  assert.ok(await start.isDisabled());
  assert.ok(reads.every(u=>u.pathname.endsWith("/page") && Number(u.searchParams.get("size")) <= 20 && !!u.searchParams.get("project_id")));
  assert.deepEqual(writes,[]);
}

async function apiCombo(page) {
  const entry = origin + "/executions?project_id=101";
  const setup = page.getByRole("region",{name:"执行配置"});
  const posted = [];
  page.on("request", r=>{if(r.method() !== "GET")posted.push(r.url());});
  await page.goto(entry + "&environment_id=1");
  await setup.getByText(/本机接口沙箱/).first().waitFor();
  await button(page,"选择接口用例").click();
  const picker = page.getByRole("dialog",{name:"选择接口用例"});
  await row(picker).locator(".el-checkbox").click();
  await button(picker,"使用选定用例").click();
  await button(setup,"保存组合").click();
  const save = page.getByRole("dialog",{name:"保存回归组合"});
  await save.getByPlaceholder("例如 订单创建、回查与取消").fill("准备环境回归");
  await button(save,"保存").click();
  await save.waitFor({state:"hidden"});
  await page.goto(entry + "&environment_id=360");
  await setup.getByText(/演练接口站点 360/).first().waitFor();
  await button(setup,"常用组合（1）").click();
  const library = page.getByRole("dialog",{name:"常用回归组合"});
  const apply = button(library,"应用到待执行清单");
  const check = button(library,"核对");
  for (const field of ["base_url","revision","version"]) {
    await check.click();
    await library.getByText(/编号和用例版本一致/).waitFor();
    const url = u => field === "version" ? u.pathname === "/api/executions/choices" : u.pathname === "/api/environments/page";
    await page.route(url, async route=>{
      const response = await route.fetch();
      const json = await response.json();
      const item = json.items[0];
      item[field] = field === "version" ? item.version+1 : item[field]+"-changed";
      await route.fulfill({ response, json });
    },{times:1});
    await apply.click();
    await library.getByText(/已变化，请重新核对/).waitFor({timeout:3000});
    assert.equal(new URL(page.url()).searchParams.get("environment_id"), "360");
    assert.ok(!new URL(page.url()).searchParams.has("selection_ref"));
    assert.ok(!(await apply.count()) || await apply.isDisabled());
  }
  await check.click();
  await library.getByText(/编号和用例版本一致/).waitFor();
  await apply.click();
  await page.waitForURL(u=>u.searchParams.get("environment_id")==="1" && u.searchParams.has("selection_ref"));
  await setup.getByText(/本机接口沙箱/).first().waitFor();
  await setup.getByText("精确选择 1 条",{exact:true}).waitFor();
  assert.deepEqual(posted,[]);
}

async function apiConfig(page) {
  const list = origin + "/environments?project_id=101";
  const readEnv = async id => {
    const request = await page.request.get(origin + "/api/environments/page?id=" + id);
    assert.equal(request.status(),200);
    return (await request.json()).items[0];
  };
  const seen=[], posts=[];
  page.on("request",r=>{
    const url = new URL(r.url());
    if(r.method() !== "GET") posts.push({path:url.pathname, data:r.postDataJSON()});
    else if(url.pathname.startsWith("/api/environments")) seen.push(url);
  });
  await page.goto(list);
  await page.waitForLoadState("networkidle");
  assert.equal(seen.length,1,"首次只按当前项目取一页环境");
  assert.ok(seen[0].pathname.endsWith("/page") && seen[0].searchParams.get("project_id") === "101");
  const panel = page.getByRole("region",{name:"接口环境列表"});
  const search = page.getByRole("textbox",{name:"查找接口环境"});
  const modal = dialog(page);
  const name = modal.getByRole("textbox",{name:"环境名",exact:true});
  const address = modal.getByPlaceholder("https://api.example.com");
  const save = button(modal,"保存");
  await panel.getByText(/演练接口站点 360/).first().waitFor();
  assert.equal(await panel.getByText(/本机接口沙箱/).count(),0);
  await capture(page,"api-config");
  await button(page,"新建环境").click();
  await name.fill("本机接口沙箱");
  await address.fill("https://");
  await save.click();
  await modal.getByRole("alert").getByText(/基础地址/).first().waitFor();
  assert.equal(posts.length,0);
  const before = await readEnv(1);
  await address.fill("http://127.0.0.1:1/new");
  await save.click();
  await modal.getByText(/已有同名接口环境/).waitFor();
  assert.equal(posts[0].data.create_only,true);
  assert.deepEqual(await readEnv(1),before,"不能覆盖不在首页的同名目标");
  await button(modal,"取消").click();
  await search.fill("#1");
  await search.press("Enter");
  await panel.getByText(/本机接口沙箱/).first().waitFor();
  await button(panel,"编辑").click();
  await name.fill("未提交的环境名");
  const changed = await page.request.post(origin + "/api/environments", {data:{
    id:1, name:before.name, project_id:before.project_id, base_url:before.base_url, timeout:before.timeout+1,
    max_response_bytes:before.max_response_bytes, allow_writes:before.allow_writes, allow_hosts:before.allow_hosts,
    expected_revision:before.revision,
  }});
  assert.equal(changed.status(),200);
  await save.click();
  await modal.getByText(/接口环境已变化/).waitFor();
  assert.equal(posts.at(-1).data.expected_revision,before.revision);
  assert.equal((await readEnv(1)).name,before.name);
  assert.ok(await save.isDisabled());
  await button(modal,"载入最新配置").click();
  await page.waitForFunction(expected => document.querySelector(".el-dialog .el-input__inner[placeholder='例如 订单回归沙箱']")?.value === expected, before.name);
  assert.ok(await save.isEnabled());
  assert.ok(await modal.getByRole("checkbox").isChecked());
  await address.fill("http://127.0.0.1:1/change");
  assert.ok(!(await modal.getByRole("checkbox").isChecked()));
  assert.ok(await modal.getByRole("checkbox").isDisabled());
  await button(modal,"取消").click();
  await page.route("**/api/environments/page?*",r=>r.fulfill({status:503,json:{detail:"模拟加载失败"}}),{times:1});
  await button(page,"刷新").click();
  await button(page,"重试加载接口环境").click();
  await panel.getByText(/本机接口沙箱/).first().waitFor();
  assert.equal(await search.inputValue(),"#1");
  await page.setViewportSize(phone);
  await withinWidth(panel);
  await capture(page,"api-config-phone");
  await page.goto(list + "&environment_id=361");
  await page.getByText(/当前范围找不到指定的接口环境/).first().waitFor();
  assert.equal(await modal.count(),0);
  await page.goto(list + "&environment_id=1");
  await page.waitForFunction(expected => document.querySelector(".el-dialog .el-input__inner[placeholder='例如 订单回归沙箱']")?.value === expected, before.name);
  await withinWidth(modal);
  await capture(page,"api-config-edit");
  await button(modal,"取消").click();
  await page.waitForURL(u=>!u.searchParams.has("environment_id"));
  await page.goto(origin + "/executions?project_id=102&levels=P2");
  await page.getByRole("link",{name:"配置接口环境"}).click();
  await button(page,"新建环境").first().click();
  await name.fill("小屏接口演练");
  await address.fill("http://127.0.0.1:1/onboarding");
  await save.click();
  await button(page,"使用此环境回归").first().click();
  await page.waitForURL(u=>u.pathname === "/executions" && u.searchParams.get("project_id")==="102" &&
    u.searchParams.get("levels")==="P2" && u.searchParams.has("environment_id"));
  const created = await readEnv(new URL(page.url()).searchParams.get("environment_id"));
  assert.equal(created.name,"小屏接口演练");
  assert.equal(created.allow_writes,false);
  await page.getByText("小屏接口演练",{exact:true}).first().waitFor();
  assert.equal(posts.length,3);
  assert.ok(posts.every(item=>item.path==="/api/environments"));
  assert.ok(seen.every(url=>url.pathname.endsWith("/page") && Number(url.searchParams.get("size"))<=20));
}

async function ownership(page) {
  const create = async no => {
    const response = await page.request.post(origin + "/api/environments",{data:{
      create_only:true, name:"待认领 " + no, base_url:"http://127.0.0.1:1/work/" + no,
      token:no===1 || no>3 ? "token-local-only" : "", allow_writes:no===1,
    }});
    assert.equal(response.status(),200);
    return (await response.json()).id;
  };
  const first = await create(1);
  await create(2);
  const writes = [];
  page.on("request",r=>{if(r.method() !== "GET")writes.push(r.postDataJSON());});
  await page.setViewportSize(phone);
  await page.goto(origin + "/environments?project_id=-1");
  const panel = page.getByRole("region",{name:"接口环境列表"});
  const search = page.getByRole("textbox",{name:"查找接口环境"});
  await search.fill("#"+first);
  await search.press("Enter");
  await panel.getByText(/查到 1 个环境/).waitFor();
  await page.getByRole("combobox",{name:"目标项目"}).press("Enter");
  await page.getByRole("option",{name:"独立项目",exact:true}).click();
  const review = button(page,"核对批量归属");
  const box = page.getByRole("dialog",{name:"核对批量归属"});
  const agree = box.getByText("确认清除原目标设置",{exact:true});
  const confirm = button(box,"确认归属");
  await review.click();
  await box.getByText(/全部 2 个未归属环境/).waitFor();
  await box.getByText(/关闭 1 个环境的写权限.*清除 1 个原令牌/).waitFor();
  await box.getByText("访问令牌、写权限",{exact:true}).waitFor();
  await box.getByText("待认领 1",{exact:true}).waitFor();
  assert.ok(await confirm.isDisabled());
  await withinWidth(box);
  await capture(page,"api-ownership");
  await button(box,"取消").click();
  await box.waitFor({state:"hidden"});
  assert.equal(writes.length,0);
  await review.click();
  await box.getByText(/全部 2 个未归属环境/).waitFor();
  await agree.click();
  await create(3);
  await confirm.click();
  await box.getByText(/未归属环境已变化/).waitFor();
  assert.ok(await confirm.isDisabled());
  await button(box,"重新核对").click();
  await box.getByText(/全部 3 个未归属环境/).waitFor();
  assert.ok(await confirm.isDisabled());
  await agree.click();
  await confirm.click();
  await page.getByText(/已将 3 个环境归属到/).first().waitFor();
  await panel.getByText(/查到 0 个环境/).waitFor();
  assert.equal(writes.length,2);
  assert.ok(writes.every(data=>data.expected_revision && data.clear_tokens && data.project_id===103));
  const result = await (await page.request.get(origin+"/api/environments/page?id="+first)).json();
  assert.equal(result.items[0].project_id,103);
  assert.equal(result.items[0].allow_writes,false);
  for (let n = 4; n <= 11; n++) await create(n);
  await page.getByRole("combobox",{name:"目标项目"}).press("Enter");
  await page.getByRole("option",{name:"独立项目",exact:true}).click();
  await review.click();
  await box.getByText(/全部 8 个未归属环境/).waitFor();
  assert.equal(await box.getByRole("listitem").count(),6);
  await button(box,"下一页").click();
  await box.getByText("待认领 11",{exact:true}).waitFor();
  assert.equal(await box.getByRole("listitem").count(),2);
  await box.getByText(/全部 8 个未归属环境/).waitFor();
  await withinWidth(box);
  await agree.click();
  await create(12);
  await button(box,"上一页").click();
  await box.getByText(/归属清单已变化/).waitFor();
  assert.ok(await confirm.isDisabled());
  await button(box,"重新核对").click();
  await box.getByText(/全部 9 个未归属环境/).waitFor();
  assert.ok(await confirm.isDisabled());
  await button(box,"取消").click();
  await box.waitFor({state:"hidden"});
  assert.equal(writes.length,2);
}

async function apiIssues(page) {
  const writes = [];
  page.on("request",r=>{if(r.method()!=="GET")writes.push(new URL(r.url()).pathname);});
  await page.route("**/api/executions/preview?*",async route=>{
    const response = await route.fetch();
    const json = await response.json();
    assert.equal(json.cases.length,4940);
    for (const item of json.cases) {
      item.assertion_error = item.id===5000 ? "断言缺少预期值" : "需要填写有效的状态码";
      delete item.outcome_warning;
    }
    await route.fulfill({response,json});
  });
  await page.goto(origin + "/executions?project_id=101&environment_id=1&levels=P2");
  await button(page,"开始执行").click();
  const panel = page.getByRole("region",{name:"断言配置需修正"});
  await panel.getByText(/请先修正 4,?940 条用例的断言/).waitFor({timeout:30000});
  assert.ok(await panel.locator("li").count() <= 20,"错误提示也要按页阅读");
  assert.ok(await page.locator("*").count()<1600);
  await button(panel,"末页").click();
  await panel.getByText("订单状态回查 5000",{exact:true}).waitFor();
  await page.setViewportSize(phone);
  const box = panel.getByRole("textbox",{name:"查找断言问题"});
  await box.fill("缺少");
  await panel.getByText(/查到 1 条/).first().waitFor();
  assert.equal(await panel.locator("li").count(),1);
  await box.fill("#201");
  await panel.getByText("订单状态回查 201",{exact:true}).waitFor();
  await box.press("Enter");
  await withinWidth(panel);
  await capture(page,"api-issue-phone");
  const target = await panel.getByRole("link",{name:"核对用例 #201",exact:true}).getAttribute("href");
  const href=new URL(target,origin);
  assert.equal(href.searchParams.get("assertions_for"),"201");
  assert.equal(new URL(href.searchParams.get("return_to"),origin).searchParams.get("levels"),"P2");
  await box.fill("#900000");
  await panel.getByText(/没有匹配的断言问题/).waitFor();
  await button(panel,"清除搜索").click();
  await panel.getByText("订单状态回查 61",{exact:true}).waitFor();
  assert.equal(await button(page,"确认并执行").count(),0);
  assert.deepEqual(writes,["/api/executions/preview"]);
}

// 记录页面自身的时间线。Playwright 的可见性轮询粒度会掩盖两个响应之间的差距。
async function observePreview(page) {
  await page.evaluate(() => {
    window.__previewTiming = new Promise((resolve, reject) => {
      const whenClicked = event => {
        const submit = event.target.closest("button");
        if (submit?.textContent.trim() !== "开始执行") return;
        document.removeEventListener("click", whenClicked, true);
        const start = performance.now();
        const timing = {};
        let lastRect, consecutive = 0;
        function frame() {
          const elapsed = performance.now() - start;
          if (elapsed > 30000) return reject(new Error("确认按钮不可点击"));
          const confirm = [...document.querySelectorAll(".api-scope-box button")]
            .find(button => button.textContent.trim() === "确认并执行");
          if (confirm) {
            timing.firstDom ??= elapsed;
            const {x, y, width, height} = confirm.getBoundingClientRect();
            const cx = x + width/2, cy = y + height/2;
            let showing = width > 0 && height > 0 && getComputedStyle(confirm).visibility === "visible";
            let animating = false;
            for (let el = confirm; el; el = el.parentElement) {
              if (Number(getComputedStyle(el).opacity) === 0) showing = false;
              if (el.getAnimations().some(a => a.playState === "running")) animating = true;
            }
            if (showing) timing.visible ??= elapsed;
            const target = document.elementFromPoint(cx, cy);
            const hit = showing && !confirm.matches(":disabled,[aria-disabled=true]") &&
              cx >= 0 && cy >= 0 && cx < innerWidth && cy < innerHeight && confirm.contains(target);
            if (hit) {
              timing.firstHit ??= elapsed;
              const rect = [x,y,width,height].join(",");
              consecutive = !animating && rect === lastRect ? consecutive + 1 : 0;
              lastRect = rect;
              if (consecutive >= 2) {
                const request = performance.getEntriesByType("resource")
                  .find(e => e.startTime >= start && new URL(e.name).pathname === "/api/executions/preview");
                if (!request) return reject(new Error("未捕捉预演网络时序"));
                const responseEnd = request.responseEnd - start;
                Object.assign(timing, {
                  requestStart:request.startTime-start, responseEnd,
                  render:timing.firstDom-responseEnd, waitHit:timing.firstHit-timing.firstDom,
                  settled:elapsed, settleAfterHit:elapsed-timing.firstHit,
                });
                const ms = Object.fromEntries(Object.entries(timing).map(([key,v]) => [key,Math.round(v*10)/10]));
                return resolve({...ms, hit:target.tagName, visibleHeight:Math.min(y + height,innerHeight)-Math.max(y,0)});
              }
            } else {
              consecutive = 0;
              lastRect = undefined;
            }
          }
          requestAnimationFrame(frame);
        }
        requestAnimationFrame(frame);
      };
      document.addEventListener("click", whenClicked, true);
    });
  });
}

async function apiLarge(page, measure) {
  const previews=[], creates=[];
  await page.route(origin + "/api/executions", route => {
    if (route.request().method() !== "POST") return route.continue();
    creates.push(route.request().postDataJSON());
    return route.fulfill({status:409,json:{detail:"本地拦截，未执行"}});
  });
  page.on("response",async res => {
    if (res.url().includes("/api/executions/preview")) previews.push(await res.json());
  });
  const writes=[];
  page.on("request", req => {
    if(req.method()!=="GET")writes.push(new URL(req.url()).pathname);
  });
  const confirm = page.getByRole("button",{name:"确认并执行",exact:true});
  const url = origin + "/executions?project_id=101&environment_id=1&levels=P2";
  for (let round=0;round<Number(rounds);round++) {
    const loading = await measure("api-entry", async () => {
      await page.goto(url);
      await row(page).waitFor();
      await page.getByText(/本机接口沙箱/).first().waitFor();
    },round===0);
    await observePreview(page);
    const report = await measure("api-review",async () => {
      await button(page,"开始执行").click();
      await confirm.waitFor({timeout:30000});
      assert.ok(await confirm.isEnabled(), "确认按钮必须可用");
    },round===0);
    assert.equal(previews[round].cases.length,4940);
    assert.deepEqual(previews[round].case_ids,Array.from({length:4940},(_,i)=>i+61));
    assert.ok(previews[round].cases.every((r,i)=>r.id===i+61 && r.outcome_warning && !r.assertion_error));
    report.timing = await page.evaluate(() => window.__previewTiming);
    assert.ok(report.timing.visibleHeight > 0 && report.timing.firstHit >= report.timing.responseEnd);
    await writeFile(out+"/preview-timings.json", JSON.stringify(
      samples.filter(row => row.name === "api-review").map(row => row.timing),null,2));
    const box = await confirm.boundingBox();
    console.log("确认按钮位置",box);
    if(mode !== "measure") {
      assert.ok(loading.requests.every(r=>r.bytes<30000));
      assert.ok(loading.nodes<1400);
      assert.ok(report.sql<28);
      assert.ok(box.y>0 && box.y+box.height<desktop.height);
      const panel = page.getByRole("region",{name:"预演明细"});
      await panel.getByText(/4,?940 条/).first().waitFor();
      assert.ok(await panel.locator("li").count() <= 20);
      await button(panel,"末页").click();
      await panel.getByText("订单状态回查 5000",{exact:true}).waitFor();
      await panel.getByRole("textbox",{name:"查找预演用例"}).fill("#201");
      await panel.getByText("订单状态回查 201",{exact:true}).waitFor();
      assert.equal(await panel.locator("li").count(),1);
      await page.setViewportSize(phone);
      await withinWidth(panel);
      const scope = panel.getByText("将执行 4,940 条",{exact:true});
      const query = panel.getByRole("textbox",{name:"查找预演用例"});
      async function checkScope(amount) {
        for(const field of [confirm, scope, panel.getByText("查到 "+amount+" 条",{exact:true})]) {
          await field.waitFor();
          const visible = await field.evaluate(el => {
            const bounds = el.getBoundingClientRect();
            const item = document.elementFromPoint(bounds.x + bounds.width/2,bounds.y+bounds.height/2);
            return bounds.left>=0 && bounds.right<=innerWidth && bounds.y>=0 && bounds.bottom<=innerHeight && item && (el.contains(item) || item.contains(el));
          });
          assert.ok(visible,"核对范围和提交按钮应同时可见");
        }
      }
      await checkScope(1);
      await capture(page,"api-review-phone");
      await query.fill("#999999");
      await query.press("Enter");
      await checkScope(0);
      await capture(page,"api-review-no-match");
      assert.deepEqual(creates,[]);
      await button(panel,"清除筛选").click();
      await panel.getByText("订单状态回查 61",{exact:true}).waitFor();
      await page.setViewportSize(desktop);
    }
    await button(page,"返回检查").click();
    await confirm.waitFor({state:"hidden"});
  }
  assert.deepEqual(writes,Array(Number(rounds)).fill("/api/executions/preview"));
  if(mode === "measure")return;
  await page.setViewportSize(phone);
  await button(page,"开始执行").click();
  await confirm.waitFor();
  await page.getByRole("textbox",{name:"查找预演用例"}).fill("#201");
  await page.getByText("查到 1 条",{exact:true}).waitFor();
  const simulated=page.waitForResponse(r=>r.request().method()==="POST" && r.url()===origin+"/api/executions");
  await confirm.click();
  assert.equal((await simulated).status(),409);
  assert.equal(creates.length,1);
  assert.equal(creates[0].expected_selection_digest,previews.at(-1).selection_digest);
  assert.equal(previews.at(-1).case_ids.length,4940);
  assert.deepEqual(creates[0].levels,["P2"]);
  assert.ok(!creates[0].case_ids && creates[0].environment_id===1);
}

async function bulkCheck(page) {
  const path = origin + "/api/e2e/scenarios/1199";
  const read = async () => (await page.request.get(path)).json();
  const change = async name => {
    const current = await read();
    const res = await page.request.put(path, {data:{name,code:current.code,expected_version:current.current_version,
      expected_updated_at:current.updated_at}});
    assert.equal(res.status(),200,await res.text());
  };
  const checks = [];
  page.on("request", req => {
    if (req.url().endsWith("/scenarios/bulk-review")) checks.push(req.postDataJSON());
  });
  await page.goto(origin + "/e2e/scenarios?project_id=101");
  const modal = dialog(page);
  const rowFor = name => page.locator(".scene-table .el-table__row").filter({hasText:name});
  const choose = name => rowFor(name).locator(".el-checkbox").click();
  const preview = () => button(page,"批量通过（1）").click();
  const confirm = () => button(modal,"确认通过（1 条）");
  const stale = async () => {
    await modal.getByText(/本次未修改任何场景/).waitFor();
    assert.equal(await modal.getByText(/可操作/).count(),0);
    assert.equal((await read()).review_status,"draft");
    await button(modal,"刷新并重新选择").click();
    await modal.waitFor({state:"hidden"});
  };
  await choose("核对订单 1199");
  await change("预演前已变");
  await preview();
  await stale();
  await choose("预演前已变");
  await preview();
  await modal.getByText("预演前已变",{exact:true}).waitFor();
  await change("预演后已变");
  await confirm().click();
  await stale();
  await choose("预演后已变");
  await choose("核对付款状态");
  await button(page,"批量通过（2）").click();
  await modal.getByText(/跳过 1/).waitFor();
  await modal.getByText("预演后已变",{exact:true}).waitFor();
  await page.setViewportSize(phone);
  await withinWidth(modal);
  await capture(page,"bulk-review");
  await confirm().dblclick();
  await modal.waitFor({state:"hidden"});
  await rowFor("预演后已变").getByText("已通过",{exact:true}).waitFor();
  assert.equal((await read()).review_status,"approved");
  assert.equal(checks.filter(r => !r.dry_run).length,2);
  assert.ok(checks.every(r => r.expected_revisions.length === r.ids.length && (r.dry_run || r.preview_key)));
  await choose("预演后已变");
  await button(page,"批量驳回（1）").click();
  await modal.getByText("预演后已变",{exact:true}).waitFor();
  assert.ok(await button(modal,"确认驳回（1 条）").isDisabled());
  await modal.getByRole("textbox",{name:"驳回理由"}).fill("份额有变，重新整理");
  await button(modal,"确认驳回（1 条）").click();
  await modal.waitFor({state:"hidden"});
  assert.equal((await read()).review_status,"draft");
}

async function deliveryPicker(page) {
  const loads = [];
  page.on("request", req => {
    const u = new URL(req.url());
    if (/\/api\/e2e\/(suites|environments)/.test(u.pathname)) loads.push(u);
  });
  await page.goto(origin + "/reports?project_id=101");
  await button(page,"本次测试报告").click();
  const setup = page.getByRole("region",{name:"确认报告范围"});
  await setup.waitFor();
  await page.waitForLoadState("networkidle");
  assert.ok(loads.length > 0 && loads.every(u => u.pathname.endsWith("/choices") &&
    u.searchParams.get("project_id")==="101" && Number(u.searchParams.get("size"))<=20));
  assert.ok(!loads.some(u => u.pathname.includes("environments")));
  const field = name => setup.getByRole("combobox",{name});
  const select = async (name,expected) => {
    await field(name).click();
    await field(name).fill("#1");
    await page.locator(".el-select-dropdown__item:visible").filter({hasText:expected}).click();
    await setup.getByText(expected,{exact:true}).waitFor();
  };
  await select("选择 Web 套件","提交订单与回查");
  await select("选择 Web 环境","订单沙箱");
  await button(setup,"更新来源").click();
  await page.waitForLoadState("networkidle");
  await setup.getByText("订单沙箱",{exact:true}).waitFor();
  await capture(page,"report-choices");
  await setup.locator(".asset-picker").first().hover();
  await setup.locator(".asset-picker .el-select__clear:visible").first().click();
  await ready(page);
  assert.equal(await setup.getByText("订单沙箱",{exact:true}).count(),0);
  assert.ok(await field("选择 Web 环境").isDisabled());
  assert.ok(loads.every(u => u.pathname.endsWith("/choices") && Number(u.searchParams.get("size"))<=20));
}

async function draftBindings(page) {
  const writes = [];
  page.on("request", req => {
    if (req.method() === "POST" && /\/api\/e2e\/(ai\/import-draft|scenarios|suites|runs)$/.test(req.url()))
      writes.push({ path:new URL(req.url()).pathname, body:req.postDataJSON() });
  });
  for (const chain of [false, true]) {
    const entry = chain ? "套件" : "场景";
    const path = chain ? "/e2e/suites" : "/e2e/scenarios";
    const api = "**/api/e2e/ai/generate-" + (chain ? "chain-" : "") + "draft";
    const start = chain ? "AI 从需求生成业务链" : "AI 从需求生成草稿";
    const save = chain ? "导入为链草稿" : "导入为草稿";
    const generate = chain ? "生成业务链" : "生成框架";
    const open = () => button(page, start).click();
    const select = async id => {
      await findAsset(page, "选择所测需求", "#" + id, "第 " + id + " 个退款条件");
      await dialog(page).getByText("第 " + id + " 个退款条件", {exact:true}).waitFor();
    };
    const modal = dialog(page);
    const old = modal.getByText("来自需求700", {exact:true});
    const fresh = modal.getByText("来自需求699", {exact:true});
    const before = writes.length;
    await page.goto(origin + path + "?project_id=101");
    await row(page).waitFor();
    await open();
    await select(700);
    await button(modal,generate).click();
    await old.waitFor();
    await select(699);
    await ready(page);
    assert.equal(await old.count(),0);
    assert.equal(await button(modal,save).count(),0);
    await modal.getByText(/已更换.*重新生成/).waitFor();
    // A 的结果晚于 B，或晚于关闭重开同一个 A。只允许当前选择继续。
    for (const closing of [false, true]) {
      await select(700);
      let release, received, finished;
      const pending = new Promise(r => {release = r;});
      const arrived = new Promise(r => {received = r;});
      const done = new Promise(r => {finished = r;});
      await page.route(api, async route => {
        const response = await route.fetch();
        received();
        await pending;
        try { await route.fulfill({response}); } finally { finished(); }
      }, {times:1});
      await button(modal,generate).click();
      await arrived;
      if (closing) {
        await button(modal,"取消").click();
        await modal.waitFor({state:"hidden"});
        await open();
        await select(700);
      } else {
        await select(699);
        await button(modal,generate).click();
        await fresh.waitFor();
      }
      release();
      await done;
      await page.waitForLoadState("networkidle");
      await ready(page);
      assert.equal(await old.count(),0, entry);
      if (!closing) await fresh.waitFor();
      else assert.equal(await button(modal,save).count(),0);
    }
    await select(699);
    await page.route(api, async route => {
      const response = await route.fetch();
      await route.fulfill({response, json:{...await response.json(), requirement_id:700}});
    }, {times:1});
    await button(modal,generate).click();
    await modal.getByText(/来源不一致/).waitFor();
    assert.equal(await button(modal,save).count(),0);
    await button(modal,generate).click();
    await fresh.waitFor();
    if (chain) {
      await findAsset(page, "业务链参考环境", "#1", "订单沙箱");
      assert.equal(await button(modal,save).count(),0);
      await button(modal,generate).click();
      await fresh.waitFor();
      await modal.getByText(/1 个草稿场景/).waitFor();
    }
    await page.setViewportSize(phone);
    await withinWidth(modal);
    await capture(page,chain?"chain-import":"draft-import");
    assert.equal(writes.length,before);
    const response = page.waitForResponse(r => r.url().endsWith("/api/e2e/ai/import-draft"));
    await button(modal,save).dblclick();
    const result = await response;
    assert.ok(result.ok(), await result.text());
    const saved = await result.json();
    assert.equal(saved.requirement_id,699);
    assert.equal(saved.scenario_ids.length,1);
    assert.equal(Boolean(saved.suite_id),chain);
    const created = await (await page.request.get(origin + "/api/e2e/scenarios/" + saved.scenario_ids[0])).json();
    assert.equal(created.name,"来自需求699");
    assert.equal(created.project_id,101);
    assert.equal(created.requirement_id,699);
    assert.equal(created.steps[0].url,"/returns/699");
    assert.equal(created.review_status,"draft");
    await page.locator(".scenario-editor:visible").waitFor();
    assert.equal(writes.length, before + 1);
    assert.equal(writes[before].path, "/api/e2e/ai/import-draft");
    assert.equal(writes[before].body.requirement_id,699);
    assert.equal(writes[before].body.environment_id,chain ? 1 : null);
    await page.setViewportSize(desktop);
  }
}

try {
  await exercise("benchmark", benchmark);
  await exercise("walkthrough", walkthrough);
  await exercise("api-large", apiLarge);
  if (mode !== "measure") {
    await exercise("history", runSearch);
    await exercise("trend", suiteTrend);
    await exercise("links", projectLinks);
    await exercise("setup", runSetup);
    await exercise("trial", singlePreview);
    await exercise("layouts", viewportChecks);
    await exercise("scopes", scopedAssets);
    await exercise("requirements", requirementPicker);
    await exercise("api-targets", apiTargets);
    await exercise("api-combo", apiCombo);
    await exercise("api-issues", apiIssues);
    // 只读场景先执行。后续步骤会重命名套件、修改版本、创建环境和新草稿。
    await exercise("delivery", deliveryPicker);
    await exercise("composer", composerFlow);
    await exercise("composer-retry", composerRetry);
    await exercise("trial-drift", trialDrift);
    await exercise("guide", guideSteps);
    await exercise("api-config", apiConfig);
    await exercise("ownership", ownership);
    await exercise("bulk", bulkCheck);
    await exercise("draft", draftBindings);
    await exercise("web-target", webTarget);
    await exercise("web-ownership", webOwnership);
    await exercise("first-scenario", firstScenario);
  }
  if (mode !== "measure" || groups.includes("correction")) {
    await exercise("correction", page => trialCorrection(page, { origin, out, mode, desktop, phone, button, dialog, capture, ready, withinWidth }));
  }
  if (mode !== "measure") {
    await exercise("failure-positions", page => failurePositions(page, { origin, out, button, dialog, capture, ready, withinWidth }));
    await exercise("correction-guards", page => correctionGuards(page, { origin, button, dialog, capture, withinWidth }));
    await exercise("retry-checks", page => retryChecks(page, { origin, out, button, dialog, capture, ready, withinWidth }));
    await exercise("preserve-steps", page => preserveStepEdits(page, { origin, out, button, capture, withinWidth }));
    await exercise("legacy-fields", page => invalidLegacyFields(page,{origin,button,capture,withinWidth}));
  }
} finally {
  await browser.close();
}
