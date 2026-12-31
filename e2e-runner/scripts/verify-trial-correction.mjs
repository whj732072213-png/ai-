// 用真实本机站点和浏览器执行两次。仅 --measure-only correction 测量 2f085ff 的旧路径。
import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";

export async function trialCorrection(page, helpers) {
  const { origin, desktop, phone } = helpers;
  const base = process.env.ATP_LOCAL_SCENARIO_SITE;
  assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
  async function create(path, data) {
    const result = await page.request.post(origin + "/api/" + path, { data });
    assert.equal(result.status(), 200, await result.text());
    return result.json();
  }
  for (const viewport of [phone, desktop]) {
    const project = await create("projects", { name: "首次失败后复测 " + viewport.width });
    const env = await create("e2e/environments", { project_id: project.id, name: "订单演练站", code: "check",
      base_url: base, isolated: false });
    await verifyPath(page, helpers, project.id, env.id, viewport);
  }
}

async function verifyPath(page, helpers, projectId, envId, viewport) {
  const { origin, out, mode, button, dialog, capture, ready, withinWidth } = helpers;
  const legacy = mode === "measure";
  const tag = "correction-" + viewport.width;
  const actions = [], writes = [], states = [];
  const path = url => new URL(url).pathname;
  const record = req => {
    if (req.method() !== "GET") writes.push({ path: path(req.url()), method: req.method(), data: req.postDataJSON() });
  };
  page.on("request", record);
  let phase = "编写与试跑";
  const shot = async label => {
    await ready(page);
    await capture(page, tag + "-" + label);
  };
  async function act(locator, label, value) {
    await locator.waitFor();
    // 不把抽屉进场、遮罩退场或 Playwright 自动滚动误算为首屏可操作。
    const inspect = el => {
      const b = el.getBoundingClientRect();
      const names = node => node ? (node.tagName + "." + [...node.classList].slice(0,3).join(".")) : null;
      const hit = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
      const scroll = [];
      let from = Math.max(0,b.y), to = Math.min(innerHeight,b.bottom);
      for (let p=el.parentElement; p; p=p.parentElement) {
        if (!/auto|scroll|hidden|clip/.test(getComputedStyle(p).overflowY)) continue;
        const bounds = p.getBoundingClientRect();
        from = Math.max(from,bounds.y);
        to = Math.min(to,bounds.bottom);
        if (p.scrollHeight > p.clientHeight) scroll.push([names(p),Math.round(p.scrollTop)]);
      }
      scroll.push(["window",Math.round(scrollY)]);
      return { top: Math.round(b.y), left: Math.round(b.x), height: Math.round(b.height),
        visibleHeight: Math.max(0,Math.round(to-from)), inView: el.contains(hit), hit: names(hit), scroll };
    };
    const initial = await locator.evaluate(inspect);
    await ready(page);
    // 加载遮罩可能刚开始退场，元素位置本身不会变。等遮罩离开后再判定是否仍需滚动。
    await page.locator(".el-loading-mask:visible").first().waitFor({state:"hidden"});
    await page.evaluate(async () => {
      const pending = document.getAnimations().filter(a => a.playState === "running" &&
        Number.isFinite(a.effect?.getComputedTiming().endTime) && a.effect.getComputedTiming().endTime < 1200);
      await Promise.all(pending.map(a => a.finished.catch(() => {})));
    });
    let stable = await locator.evaluate(inspect), identical = 0;
    for (let frame=0; frame<30 && identical<3; frame++) {
      await ready(page);
      const current = await locator.evaluate(inspect);
      identical = JSON.stringify(stable) === JSON.stringify(current) ? identical+1 : 0;
      stable = current;
    }
    assert.equal(identical,3,"布局未稳定 " + label);
    // trial 只做可点击检查，实际点击前比较祖先滚动条和命中目标。
    await locator.click({trial:true});
    const after = await locator.evaluate(inspect);
    const moved = JSON.stringify(after.scroll) !== JSON.stringify(stable.scroll);
    actions.push({ phase, action: value === undefined ? "点按" : "填写", label, initial, ...stable, after, moved });
    assert.ok(after.inView,"最终点击位置被遮挡 " + label);
    if (value === undefined) await locator.click();
    else await locator.fill(value);
  }
  const editor = page.locator(".el-drawer:visible");
  const field = name => editor.getByRole("textbox", { name, exact: true });
  const response = (url, method = "POST") => page.waitForResponse(r => path(r.url()) === "/api/e2e/" + url && r.request().method() === method);
  const read = async url => {
    const res = await page.request.get(origin + "/api/e2e/" + url);
    assert.equal(res.status(), 200);
    return res.json();
  };
  await page.setViewportSize(viewport);
  await page.goto(origin + "/e2e/scenarios?project_id=" + projectId);
  await act(button(page, "手动编写场景"), "手动编写场景");
  await act(field("场景名"), "场景名", "订单页就绪 " + viewport.width);
  await act(field("场景编号"), "场景编号", "check-" + viewport.width);
  await act(button(editor, "检查页面文字"), "检查页面文字");
  await act(field("页面路径"), "页面路径", "/demo");
  await act(field("可见文字"), "预期文字", "已就绪");
  const first = response("scenarios");
  await act(button(editor, "保存场景"), "保存场景");
  const saved = await (await first).json();
  assert.equal(saved.project_id, projectId);
  const id = saved.id;
  async function trial(scene, version, expected) {
    assert.equal(scene.id, id);
    assert.equal(scene.current_version, version);
    assert.equal(scene.review_status, "draft");
    states.push({ version, review: scene.review_status });
    const approved = response("scenarios/" + id + "/approve");
    await act(button(editor, "通过审核"), "通过审核");
    await act(button(page.locator(".el-message-box:visible"), "确定"), "确认审核");
    const checked = await (await approved).json();
    assert.equal(checked.review_status, "approved");
    assert.equal(checked.current_version, version);
    states.push({ version, review: checked.review_status });
    await act(button(editor, "试运行"), "试运行");
    const modal = dialog(page);
    await modal.getByText(/可执行 1 · 跳过 0 · 阻塞 0/).waitFor();
    await modal.getByText("订单演练站", { exact: true }).first().waitFor();
    if (!legacy) assert.equal(await page.locator(".el-message:visible").count(), 0, "确认时不能被成功提示遮挡");
    await shot("preflight-v" + version);
    const created = response("runs");
    await act(button(modal, "执行"), "确认执行");
    const run = (await (await created).json()).run_id;
    const payload = writes.at(-1).data;
    assert.deepEqual(payload.scenario_ids, [id]);
    assert.equal(payload.environment_id, envId);
    assert.ok(payload.preflight_key);
    await page.waitForURL(u => u.pathname === "/e2e/runs" && u.searchParams.get("id") === String(run));
    await editor.getByText("执行报告 #" + run, { exact: true }).waitFor();
    const failed = expected === "failed";
    const issue = editor.locator('[aria-label="步骤定位"]');
    await (failed ? issue : editor.getByText(/本次回归通过/).first()).waitFor({ timeout: 65000 });
    await shot("result-v" + version);
    const report = await read("runs/" + run);
    const steps = (await read("runs/" + run + "/steps")).items;
    console.log(tag, run, report.status, JSON.stringify(steps[1]));
    assert.equal(report.status, expected);
    assert.equal(report.project_id, projectId);
    assert.equal(report.environment_id, envId);
    assert.equal(steps.length, 2);
    assert.equal(steps[0].status, "passed");
    const step = steps[1];
    assert.equal(step.step_index, 1);
    assert.equal(step.scenario_id, id);
    assert.equal(step.scenario_version, version);
    assert.equal(step.action, "assert_visible");
    assert.equal(step.status, expected);
    if (failed) {
      await issue.getByText(/主体第 2 步/).waitFor();
      assert.ok(step.error_code);
    }
    states.push({ run, version, status: report.status, step: step.step_index + 1, error: step.error_code,
      summary: failed ? await issue.innerText() : "本次回归通过" });
    return { run, step, report };
  }
  const failed = await trial(saved, 1, "failed");
  if (!legacy) {
    await editor.getByText("验证失败", {exact:true}).first().waitFor();
    await editor.getByText(/未看到完整文字「已就绪」/).waitFor();
    await editor.getByText("原始错误", {exact:true}).waitFor();
    assert.ok(!await editor.getByText("发现缺陷", {exact:true}).count());
    assert.equal(await editor.getByRole("link", { name: "查看本次截图" }).count(), 1);
  }
  phase = "定位与修正";
  let target;
  if (legacy) {
    await act(editor.getByRole("link", { name: "打开当前场景", exact: true }), "打开当前场景");
    await editor.getByText("编辑测试场景 #" + id, { exact: true }).waitFor();
    await shot("editor");
    const card = editor.locator("[data-step='1']");
    await act(card.locator(".step-head"), "找到并展开第 2 步");
    target = card.getByPlaceholder("页面上的文本");
  } else {
    await act(button(editor, "修改第 2 步"), "修改第 2 步");
    await editor.getByText("编辑测试场景 #" + id, { exact: true }).waitFor();
    target = field("可见文字");
    await target.waitFor();
    await shot("editor");
    await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "可见文字");
    await withinWidth(editor.locator(".editor-body"));
    await withinWidth(editor.locator(".editor-footer"));
  }
  assert.equal(await target.inputValue(), "已就绪");
  await shot("field");
  await act(target, "改正文字", "就绪");
  assert.ok(await button(editor, "试运行").isDisabled());
  const updated = response("scenarios/" + id, "PUT");
  await act(button(editor, "保存场景"), "保存修改");
  const revised = await (await updated).json();
  assert.deepEqual(revised.steps, [saved.steps[0], { ...saved.steps[1], target: { ...saved.steps[1].target, ...(legacy ? { role: "", value: "" } : {}), name: "就绪" } }]);
  assert.equal(revised.code, saved.code);
  assert.equal(revised.name, saved.name);
  await button(editor, "通过审核").waitFor();
  await shot("updated");
  phase = "审核与复测";
  await trial(revised, 2, "passed");
  const original = await read("runs/" + failed.run);
  assert.equal(original.status, "failed");
  assert.deepEqual(original.scenario_snapshot, failed.report.scenario_snapshot);
  assert.equal(writes.length, 6);
  assert.equal(writes[3].data.expected_version, 1);
  assert.equal(writes[4].data.expected_version, 2);
  await withinWidth(editor);
  if (!legacy) {
    assert.deepEqual(actions.filter(a => a.phase === "定位与修正" && (!a.inView || a.moved)), []);
    assert.deepEqual(actions.filter(a => ["试运行","场景名"].includes(a.label) && (!a.inView || a.moved)), []);
    assert.equal(actions.filter(a => a.action === "点按").length, 13);
    assert.equal(actions.filter(a => a.action === "填写").length, 5);
  }
  await writeFile(out + "/" + tag + ".json", JSON.stringify({ viewport, legacy, actions, states,
    writes: writes.map(w => w.method + " " + w.path) }, null, 2));
  page.off("request", record);
}

// 真正跑出第二轮同名动作失败，以及主体通过但场景清理失败。编辑入口本身不得发出写请求。
export async function failurePositions(page, { origin, out, button, capture, ready, withinWidth }) {
  const base = process.env.ATP_LOCAL_SCENARIO_SITE;
  assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
  const call = async (url, data, method = data ? "POST" : "GET") => {
    const response = await page.request.fetch(origin + "/api/" + url, { method, data });
    assert.equal(response.status(), 200, await response.text());
    return response.json();
  };
  const project = await call("projects", { name: "失败位置核对" });
  const env = await call("e2e/environments", { name: "循环与清理", base_url: base, project_id: project.id,
    code: "proof", isolated: true });
  const write = [];
  page.on("request", req => { if(req.method() !== "GET") write.push(new URL(req.url()).pathname); });
  const go = {action:"navigate", url:"/demo"};
  const count = (name, expected = 1) => ({action:"assert_count",target:{type:"css",name},expected});
  const loop = {action:"repeat",times:2,steps:[count("body"),count("#status"),{action:"navigate",url:"/receipts"}]};
  const drawer = page.locator(".el-drawer:visible");
  const inspect = drawer.locator('[aria-label="步骤定位"]');
  const results = [];
  for (const cleanup of [false,true]) {
    const code = cleanup ? "cleanup" : "loop";
    const name = cleanup ? "清理后回查" : "每轮检查同名动作";
    const steps = cleanup ? [go, count("#status")] : [go,loop];
    const cleanup_steps = cleanup ? [count("body"),count("#status",2)] : [];
    const scene = await call("e2e/scenarios",{code,name,steps,cleanup_steps,project_id:project.id});
    const scenePath = "e2e/scenarios/" + scene.id;
    const approved = await call(scenePath + "/approve",{expected_version:1,expected_updated_at:scene.updated_at});
    const preflight = await call(scenePath + "/preflight?environment_id=" + env.id);
    assert.ok(preflight.preflight_key);
    const created = await call("e2e/runs", {scenario_ids:[scene.id],environment_id:env.id,
      execution_mode:"regression",preflight_key:preflight.preflight_key,config:{headless:true}});
    const runPath = "e2e/runs/" + created.run_id;
    const reportUrl = origin + "/e2e/runs?id=" + created.run_id + "&project_id=" + project.id;
    await page.setViewportSize({width:320,height:680});
    await page.goto(reportUrl);
    await inspect.waitFor({timeout:45000});
    const run = await call(runPath);
    const rows = (await call(runPath + "/steps")).items;
    const failure = rows.find(r => r.status === "failed");
    assert.equal(run.status,cleanup ? "passed" : "failed");
    assert.equal(failure.action,cleanup ? "cleanup:assert_count" : "assert_count");
    assert.equal(failure.step_index,cleanup ? 101 : 1);
    if (cleanup) {
      assert.ok(run.residue);
      await inspect.getByText(/清理失败.*场景清理第 2 步/).waitFor();
    } else {
      assert.equal(failure.round,2);
      assert.equal(failure.actual.sub_index,1);
      await inspect.getByText(/第 2 轮.*子步骤 2/).waitFor();
    }
    const editName = cleanup ? "修改清理第 2 步" : "修改子步骤 2";
    await capture(page,code+"-failure");
    await button(inspect,editName).click();
    const header = drawer.getByRole("region",{name:"原报告定位"});
    await header.waitFor();
    const editorLink = page.url();
    assert.equal(new URL(editorLink).searchParams.get("step_result"),String(failure.id));
    const selected = drawer.locator(cleanup ? "[data-cleanup='1']" : "[data-step='1'] [data-substep='1']");
    const unselected = drawer.locator(cleanup ? "[data-cleanup='0']" : "[data-step='1'] [data-substep='0']");
    await selected.locator(".step-body").waitFor();
    await page.waitForFunction(() => !!document.activeElement?.closest("[data-cleanup='1'],[data-substep='1']"));
    assert.equal(await unselected.locator(".step-body").count(),0);
    assert.equal(await selected.getByPlaceholder("如 .btn-submit").inputValue(),"#status");
    await withinWidth(drawer.locator(".editor-body"));
    await withinWidth(header);
    await withinWidth(selected);
    await capture(page,code+"-located");
    await button(header,"返回原报告").click();
    await inspect.getByText(new RegExp("已定位步骤记录 #"+failure.id)).waitFor();
    await capture(page,code+"-returned");
    assert.equal(write.length,0);
    const revised = await call(scenePath,{code,name,steps:[go,...steps],expected_version:1,
      expected_updated_at:approved.updated_at},"PUT");
    assert.equal(revised.current_version,2);
    await button(inspect,editName).click();
    await page.getByText(/场景版本已变.*v1.*v2/).waitFor();
    assert.equal(await drawer.count(),0);
    await capture(page,code+"-stale");
    await button(page,"返回原报告").click();
    await inspect.getByText(new RegExp("已定位步骤记录 #"+failure.id)).waitFor();
    assert.equal(write.length,0);
    await page.goto(editorLink);
    await page.getByText(/场景版本已变.*v1.*v2/).waitFor();
    await button(page,"查看当前版本").click();
    await drawer.getByText("编辑测试场景 #"+scene.id,{exact:true}).waitFor();
    assert.equal(await header.count(),0);
    assert.equal(await drawer.locator(".step-body").count(),0);
    assert.equal(await button(drawer,"试运行").count(),0);
    const forged = new URL(editorLink);
    forged.searchParams.set("project_id","101");
    await page.goto(forged.href);
    await page.getByText(/当前范围内找不到指定的测试场景/).waitFor();
    assert.equal(await drawer.count(),0);
    await ready(page);
    assert.deepEqual(write,[]);
    results.push({code,run:run.id,status:run.status,residue:run.residue,scenario:scene.id,step:failure.id,
      round:failure.round,index:failure.step_index,child:failure.actual?.sub_index,writes:write.length});
    console.log("failure-position",JSON.stringify(results.at(-1)));
    await writeFile(out + "/positions.json", JSON.stringify(results,null,2));
  }
}

// 这里的网络错误由本机拦截。最后一次冲突则由另一个请求真实修改场景产生。
export async function correctionGuards(page, { origin, button, dialog, capture, withinWidth }) {
  const base = process.env.ATP_LOCAL_SCENARIO_SITE;
  assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
  const call = async (url, data, method = data ? "POST" : "GET") => {
    const res = await page.request.fetch(origin + "/api/" + url, {method, data});
    assert.equal(res.status(),200,await res.text());
    return res.json();
  };
  const project = await call("projects",{name:"输入保护"});
  const env = await call("e2e/environments",{name:"原演练站",code:"original",base_url:base,project_id:project.id});
  await call("e2e/environments",{name:"其他演练站",code:"new",base_url:base,project_id:project.id});
  const code = "retry-guard", name = "核对订单";
  const steps = [{action:"navigate",url:"/demo"},{action:"assert_visible",target:{type:"text",name:"错别字",exact:true}}];
  const scene = await call("e2e/scenarios",{code,name,steps,project_id:project.id});
  const path = "e2e/scenarios/"+scene.id;
  const approved = await call(path + "/approve",{expected_version:1,expected_updated_at:scene.updated_at});
  const preview = await call(path + "/preflight?environment_id=" + env.id);
  const run = await call("e2e/runs", {scenario_ids:[scene.id],environment_id:env.id,
    execution_mode:"regression",preflight_key:preview.preflight_key,config:{headless:true}});
  const writes = [];
  page.on("request",req=>{ if(req.method()!=="GET") writes.push(new URL(req.url()).pathname); });
  await page.setViewportSize({width:320,height:660});
  const report = origin + "/e2e/runs?id=" + run.run_id + "&project_id=" + project.id;
  await page.goto(report);
  const drawer = page.locator(".el-drawer:visible");
  const edit = button(drawer,"修改第 2 步");
  await edit.waitFor({timeout:45000});
  const retryLoad = origin + "/api/e2e/runs/" + run.run_id + "/steps";
  await page.route(retryLoad,route=>route.fulfill({status:503,json:{detail:"模拟中断"}}),{times:1});
  await edit.click();
  await button(page,"重试加载详情").click();
  const target = drawer.getByRole("textbox",{name:"可见文字"});
  await target.waitFor();
  await button(drawer,"试运行").click();
  const modal = dialog(page);
  await modal.getByText(/可执行 1/).waitFor();
  await modal.getByText("原演练站",{exact:true}).first().waitFor();
  await modal.getByText(/回归（完整流程/).first().waitFor();
  await withinWidth(modal);
  await button(modal,"取消").click();
  await target.fill("就绪");
  const back = button(drawer,"返回原报告");
  await back.click();
  await button(page.locator(".el-message-box:visible"),"继续编辑").click();
  assert.equal(await target.inputValue(),"就绪");
  assert.equal(await drawer.getByRole("textbox",{name:"页面路径"}).inputValue(),"/demo");
  assert.ok(await button(drawer,"试运行").isDisabled());
  assert.deepEqual(writes,[]);
  const save = button(drawer,"保存场景");
  const updateUrl = origin + "/api/" + path;
  await page.route(updateUrl,route=>route.fulfill({status:503,json:{detail:"本机模拟保存失败"}}),{times:1});
  await save.click();
  const hint = drawer.getByRole("alert").filter({hasText:/输入已保留/});
  await hint.waitFor();
  assert.equal(await target.inputValue(),"就绪");
  assert.ok(await save.isEnabled());
  await capture(page,"preserve-503");
  await page.route(updateUrl,route=>route.fulfill({status:400,json:{detail:{
    message:"场景结构校验失败",errors:["第 2 步需要填写检查文字","第 1 步需要页面路径"]}}}),{times:1});
  await save.click();
  await hint.filter({hasText:/第 2 步需要填写检查文字/}).waitFor();
  assert.equal(await target.inputValue(),"就绪");
  assert.ok(await save.isEnabled());
  await withinWidth(hint);
  await capture(page,"preserve-400");
  // 不同请求插入步骤并升级到 v2，旧页面保存收到 409，不能盲目套用到新版本或显示已保存。
  const newSteps = [{action:"navigate",url:"/new"},...steps];
  const newer = await call(path,{name,code,steps:newSteps,expected_version:1,expected_updated_at:approved.updated_at},"PUT");
  assert.equal(newer.current_version,2);
  const conflict = page.waitForResponse(r=>r.url()===updateUrl && r.request().method()==="PUT");
  await save.click();
  assert.equal((await conflict).status(),409);
  await hint.getByText(/版本已变|场景已变化/).or(hint.filter({hasText:/版本已变|场景已变化/})).first().waitFor();
  assert.ok(await save.isDisabled());
  assert.equal(await target.inputValue(),"就绪");
  assert.ok(await button(drawer,"试运行").isDisabled());
  await withinWidth(drawer.locator(".editor-body"));
  await withinWidth(hint);
  await capture(page,"preserve-409");
  assert.deepEqual((await call(path)).steps,newSteps);
  await back.click();
  await button(page.locator(".el-message-box:visible"),"离开").click();
  await drawer.getByText(/已定位步骤记录/).waitFor();
  assert.deepEqual(writes,["/api/"+path,"/api/"+path,"/api/"+path]);
}


export async function retryChecks(page, { origin, out, button, dialog, capture, ready, withinWidth }) {
  const base = process.env.ATP_LOCAL_SCENARIO_SITE;
  assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
  const call = async (url, data, method = data ? "POST" : "GET") => {
    const res = await page.request.fetch(origin + "/api/" + url, {method, data});
    assert.equal(res.status(),200,await res.text());
    return res.json();
  };
  const project = await call("projects",{name:"重跑前核对"});
  const project_id = project.id;
  const env = await call("e2e/environments",{name:"本机核对环境",code:"retry",base_url:base,project_id});
  const steps = [{action:"navigate",url:"/demo"},{action:"assert_count",target:{type:"css",name:"#status"},expected:1}];
  const scenes = [];
  for (const name of ["正常打开订单","再次回查状态"]) {
    const scene = await call("e2e/scenarios",{name,code:"check"+scenes.length,steps,project_id});
    await call("e2e/scenarios/"+scene.id+"/approve",{expected_version:1,expected_updated_at:scene.updated_at});
    scenes.push({scenario_id:scene.id,version:1});
  }
  const originalFlow = {continue_on_failure:true,reuse_session:true,flow_overall_timeout_ms:140000};
  const currentFlow = {continue_on_failure:false,reuse_session:false,flow_overall_timeout_ms:80000};
  const suite = await call("e2e/suites",{name:"订单核对",scenario_refs:scenes.slice(0,1),setup_refs:[scenes[0]],
    config:{flow:originalFlow}, project_id});
  const preview = await call("e2e/runs/preflight?suite_id="+suite.id+"&environment_id="+env.id);
  const run = await call("e2e/runs",{suite_id:suite.id,environment_id:env.id,execution_mode:"regression",
    preflight_key:preview.preflight_key,config:{headless:true}});
  const runPath = "e2e/runs/"+run.run_id;
  const planPath = origin + "/api/" + runPath + "/retry-preflight";
  const postPath = origin + "/api/" + runPath + "/retry";
  const writes = [], reads = [];
  page.on("request",req=>{
    if(req.method()!=="GET") writes.push({url:req.url(),data:req.postDataJSON()});
    else if(req.url().includes("/api/e2e/")) reads.push(new URL(req.url()).pathname);
  });
  const drawer = page.locator(".el-drawer:visible");
  const modal = dialog(page);
  const open = button(drawer,"重跑"), submit = button(modal,"确认重跑"), check = button(modal,"重新检查");
  const consent = modal.getByRole("checkbox");
  const runCount = async () => (await call("e2e/runs?project_id="+project_id)).total;
  const report = origin+"/e2e/runs?id="+run.run_id+"&project_id="+project_id;
  await page.setViewportSize({width:320,height:680});
  await page.goto(report);
  await drawer.getByText(/本次回归通过/).first().waitFor({timeout:45000});
  reads.length = 0;
  await open.click();
  await modal.getByText(/可执行 2/).waitFor();
  await modal.getByText(/本机核对环境/).first().waitFor();
  assert.equal(await submit.isEnabled(),true);
  assert.equal(writes.length,0);
  await withinWidth(modal);
  await button(modal,"取消").click();
  await modal.waitFor({state:"hidden"});
  assert.equal(writes.length,0);
  assert.equal(await runCount(),1);
  assert.equal(new URL(page.url()).searchParams.get("id"),String(run.run_id));
  assert.deepEqual(reads, [new URL(planPath).pathname]);
  const mismatch = await call(runPath+"/retry-preflight");
  await page.route(planPath,r=>r.fulfill({json:{...mismatch,run_id:run.run_id+1}}),{times:1});
  await open.click();
  await modal.getByRole("alert").first().waitFor();
  assert.ok(await submit.isDisabled(),"串到另一报告时不可确认");
  await page.route(planPath,r=>r.fulfill({status:503,json:{detail:"本地检查暂时不可用"}}),{times:1});
  await check.click();
  await modal.getByText(/本地检查暂时不可用/).waitFor();
  assert.ok(await submit.isDisabled());
  const refresh = async () => {
    const [res] = await Promise.all([page.waitForResponse(planPath), check.click()]);
    assert.equal(res.status(),200);
    return res.json();
  };
  let plan = await refresh();
  await modal.getByText(/可执行 2/).waitFor();
  const updated = await call("e2e/suites/"+suite.id);
  await call("e2e/suites/"+suite.id,{name:suite.name,scenario_refs:scenes,config:{flow:currentFlow},expected_updated_at:updated.updated_at},"PUT");
  async function reject() {
    const [res] = await Promise.all([page.waitForResponse(postPath),submit.click()]);
    assert.equal(res.status(),409);
    assert.equal(res.request().postDataJSON().preflight_key,plan.preflight_key);
    await modal.getByText(/已变化.*未创建任务/).waitFor();
    assert.ok(await submit.isDisabled());
    assert.equal(await modal.getByText(/将重跑/).count(),0);
    assert.equal(await runCount(),1);
    assert.equal(new URL(page.url()).searchParams.get("id"),String(run.run_id));
  }
  await reject();
  await capture(page,"retry-stale");
  plan = await refresh();
  await modal.getByText(/可执行 3/).waitFor();
  await modal.getByText(/新增.*主体/).waitFor();
  const policy = modal.getByRole("region",{name:"本次执行策略"});
  await policy.getByText(/主体失败后继续/).waitFor();
  await policy.getByText(/复用前置会话/).waitFor();
  await policy.getByText(/整链时限 140 秒/).waitFor();
  assert.doesNotMatch(await policy.innerText(),/80 秒|不复用|失败后停止/);
  assert.equal(await policy.getByText("原报告",{exact:true}).count(),4);
  for(const [k,v] of Object.entries(originalFlow)) assert.equal(plan.policy[k],v);
  await modal.getByText("再次回查状态",{exact:true}).first().waitFor();
  assert.ok(await submit.isDisabled());
  await modal.locator(".el-checkbox").click();
  await call("e2e/environments/"+env.id,{name:env.name,code:env.code,base_url:base+"/new",expected_updated_at:env.updated_at},"PUT");
  await reject();
  plan = await refresh();
  await modal.getByText(/环境配置已变化/).first().waitFor();
  assert.ok((await modal.innerText()).includes(base+"/new"));
  assert.ok(!await consent.isChecked() && await submit.isDisabled());
  await withinWidth(modal);
  await modal.locator(".el-checkbox").click();
  await ready(page);
  const total = modal.getByText("将重跑 3 项",{exact:true});
  await total.waitFor();
  assert.ok(await total.evaluate(el=> {
    const box = el.getBoundingClientRect();
    return box.top > 0 && box.bottom <= innerHeight && el.contains(document.elementFromPoint(box.x+box.width/2,box.y+box.height/2));
  }));
  await capture(page,"retry-range-phone");
  const hit = await submit.evaluate(el=>{
    const r=el.getBoundingClientRect();
    return r.bottom<=innerHeight && r.top>0 && el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  });
  assert.ok(hit,"窄屏时重跑按钮应保持可点击");
  const [res] = await Promise.all([page.waitForResponse(postPath),submit.dblclick()]);
  assert.equal(res.status(),200,await res.text());
  const id = (await res.json()).run_id;
  await drawer.getByText("执行报告 #"+id,{exact:true}).waitFor();
  await drawer.getByText(/本次回归通过/).first().waitFor({timeout:45000});
  assert.equal(await runCount(),2);
  assert.equal(writes.length,3);
  assert.ok(writes.every(x => x.url === postPath && Object.keys(x.data).join() === "preflight_key"));
  assert.equal(writes.at(-1).data.preflight_key,plan.preflight_key);
  const child = await call("e2e/runs/"+id);
  assert.equal(child.execution_mode,"regression");
  assert.equal(child.config_snapshot.retry_of_run_id,run.run_id);
  assert.deepEqual(child.scenario_snapshot.map(s=>s.scenario_id),[scenes[0],...scenes].map(s=>s.scenario_id));
  for(const [k,v] of Object.entries(originalFlow)) assert.equal(child.config_snapshot[k],v);
  await button(drawer,"查看原报告 #"+run.run_id).click();
  await drawer.getByText("执行报告 #"+run.run_id,{exact:true}).waitFor();
  assert.equal((await call(runPath)).scenario_snapshot.length,2);
  await button(drawer,"返回重跑 #"+id).click();
  await drawer.getByText("执行报告 #"+id,{exact:true}).waitFor();
  await writeFile(out+"/retry.json", JSON.stringify({source:run.run_id,child:id,originalCount:2,originalFlow,currentFlow,policy:plan.policy,
    currentCount:child.total_count,changes:plan.changes,attempts:[409,409,200],hit},null,2));
}


export async function preserveStepEdits(page, { origin, out, button, capture, withinWidth }) {
  // 只改一个子步骤，检查保存和重开后每个字段，尤其是可空定位器与后续步骤依赖的提取值。
  const call = async (url, data) => {
    const res = await page.request.fetch(origin + "/api/" + url, {method:data?"POST":"GET", data});
    assert.equal(res.status(),200,await res.text());
    return res.json();
  };
  const project = await call("projects",{name:"只改失败的步骤"});
  const project_id = project.id;
  const css = name => ({type:"css",name});
  const txt = name => ({type:"text",name,exact:true});
  const scope = {type:"container",locator:css(".orders")};
  const steps = [
    {action:"navigate",url:"/demo"},
    {action:"assert_url",expected:"/demo",extract:{from:"url",as:"page_url"}},
    {action:"repeat",times:2,steps:[
      {action:"assert_text",target:txt("就绪"),expected:"就绪",exact:false,extract:{from:"text",as:"label"}},
      {action:"assert_count",target:css("#statuz"),expected:1,extract:{from:"count",as:"total"}},
    ]},
    {action:"click",target:{type:"role",role:"button",name:"查看"},scope,match:"unique",
      when:{condition:"count_eq",count:1,target:css(".control")}},
    {action:"check_table_row",row:txt("订单")},
    {action:"check_all_visible",scope},
    {action:"wait_for",target:css("#done")},
    {action:"select_modal_row",target:txt("行"),modal:{type:"test_id",value:"editor"}},
    {action:"assert_value",target:css("input"),expected:"就绪",exact:true,extract:{from:"value",as:"value"}},
    {action:"fill",target:css("input"),value:""},
    {action:"assert_value",target:css("input"),expected:""},
    {action:"assert_text",target:css("#empty"),expected:"",exact:true},
  ];
  const cleanup_steps = [{action:"navigate",url:"/list"},{action:"assert_count",target:css("tr"),expected:0}];
  const scene = await call("e2e/scenarios",{name:"订单细节核验",code:"edit_exact",project_id,steps,cleanup_steps});
  const path = "e2e/scenarios/"+scene.id;
  const approve = row => call(path + "/approve",{expected_version:row.current_version,expected_updated_at:row.updated_at});
  assert.equal((await approve(scene)).review_status,"approved");
  await page.setViewportSize({width:390,height:844});
  await page.goto(origin+"/e2e/scenarios?project_id="+project_id+"&scenario_id="+scene.id);
  const drawer = page.locator(".scenario-editor:visible");
  const card = i => drawer.locator('[data-step="'+i+'"]');
  const open = async locator => locator.locator(":scope > .step-head").click();
  const submit = async () => {
    const [res] = await Promise.all([
      page.waitForResponse(r=>r.url()===origin+"/api/"+path && r.request().method()==="PUT"),
      button(drawer,"保存场景").click(),
    ]);
    const sent = res.request().postDataJSON();
    await writeFile(out+"/step-preservation.json",JSON.stringify({before:{steps,cleanup_steps},sent},null,2));
    assert.equal(res.status(),200,await res.text());
    return {sent,saved:await res.json()};
  };
  assert.match(await card(3).locator(".step-summary").innerText(), /匹配数量等于 1/);
  assert.match(await card(8).locator(".step-summary").innerText(), /输入值等于/);
  assert.match(await card(9).locator(".step-summary").innerText(), /清空输入框/);
  assert.match(await card(10).locator(".step-summary").innerText(), /输入值等于空字符串/);
  assert.match(await card(11).locator(".step-summary").innerText(), /文本等于空字符串/);
  assert.equal(await drawer.getByText("待完善",{exact:true}).count(),0);
  await open(card(2));
  assert.match(await card(2).locator("[data-substep='0'] .step-summary").innerText(), /文本包含/);
  const child = card(2).locator("[data-substep='1']");
  await open(child);
  await child.getByPlaceholder("如 .btn-submit").fill("#status");
  await capture(page,"step-preserve");
  const {sent,saved} = await submit();
  const expected = structuredClone(steps);
  expected[2].steps[1].target.name="#status";
  for(const item of [sent,saved,await call(path)]) {
    assert.deepEqual(item.steps,expected);
    assert.deepEqual(item.cleanup_steps,cleanup_steps);
  }
  assert.equal(saved.current_version,2);
  assert.equal(saved.review_status,"draft");
  assert.equal((await approve(saved)).review_status,"approved");
  await page.reload();
  await open(card(1));
  const as = card(1).getByRole("textbox",{name:"提取网址到变量"});
  assert.equal(await as.inputValue(),"page_url");
  await withinWidth(card(1));
  await as.fill("9wrong");
  await card(1).getByText(/变量名须以/).first().waitFor();
  await as.fill("order_url");
  await capture(page,"url-extract");
  const next = await submit();
  expected[1].extract.as="order_url";
  for (const item of [next.sent,next.saved,await call(path)]) {
    assert.deepEqual(item.steps,expected);
    assert.deepEqual(item.cleanup_steps,cleanup_steps);
  }
  assert.equal(next.saved.current_version,3);
  assert.equal(next.saved.review_status,"draft");
}


export async function invalidLegacyFields(page, { origin, button, capture, withinWidth }) {
  const call = async (url, data) => {
    const res = await page.request.fetch(origin + "/api/" + url, {method:data?"POST":"GET", data});
    assert.equal(res.status(),200,await res.text());
    return res.json();
  };
  const project = await call("projects",{name:"历史数字字段核对"});
  const project_id = project.id;
  const target = {type:"css",name:"#status"};
  const click = {action:"click",target,match:"nth",index:0,when:{condition:"count_eq",count:1}};
  const count = {action:"assert_count",target,expected:1};
  const steps = [{action:"navigate",url:"/demo"},{action:"repeat",times:2,steps:[click,count]}];
  const cleanup_steps = [{...count,expected:0}];
  const saved = await call("e2e/scenarios",{name:"历史检查",code:"legacy_check",steps,cleanup_steps,project_id});
  const path = "e2e/scenarios/"+saved.id;
  const address = origin+"/api/"+path;
  const writes = [];
  const old = structuredClone(saved);
  old.steps[1].times=true;
  old.steps[1].steps[0].index=false;
  old.steps[1].steps[0].when.count=true;
  old.steps[1].steps[1].expected=false;
  old.cleanup_steps[0].expected=true;
  await page.route(url=>url.origin===origin && url.pathname==="/api/"+path,async route=>{
    if(route.request().method()==="GET") return route.fulfill({json:old});
    return route.continue();
  });
  page.on("request",req=>{if(req.method()!=="GET") writes.push(req.url());});
  await page.setViewportSize({width:320,height:680});
  await page.goto(origin+"/e2e/scenarios?project_id="+project_id+"&scenario_id="+saved.id);
  const panel = page.locator(".scenario-editor:visible");
  const save = button(panel,"保存场景");
  const locate = button(panel,"定位问题");
  const warning = panel.locator(".field-error").filter({hasText:"定位问题"});
  await locate.waitFor();
  assert.ok(await save.isDisabled());
  const rows = [
    ["主体第 2 步", "循环次数", "2"],
    ["子步骤 1", "匹配序号", "0"],
    ["子步骤 1", "条件数量", "1"],
    ["子步骤 2", "预期数量", "1"],
    ["清理第 1 步", "预期数量", "0"],
  ];
  for(const [n,[where,field,value]] of rows.entries()){
    await warning.filter({hasText:where}).waitFor();
    await withinWidth(warning);
    await locate.click();
    const selection = n===4 ? "[data-cleanup='0']" : n===0 ? "[data-step='1']"
      : "[data-step='1'] [data-substep='"+(n===3?1:0)+"']";
    const input = panel.locator(selection).getByRole("spinbutton",{name:field,exact:true});
    await input.waitFor();
    assert.equal(await input.inputValue(),"",field+" 不能被自动换成合法数字");
    assert.ok(await save.isDisabled());
    if (n===0) {
      const text = await panel.locator("[data-substep='0'] .step-summary").innerText();
      assert.match(text,/匹配序号待填写/);
      assert.match(text,/条件数量待填写/);
    }
    if(n===0 || n===4) await capture(page,"legacy-number-"+n);
    await input.fill(value);
    await input.press("Tab");
    assert.equal(await input.inputValue(),value);
  }
  await warning.waitFor({state:"hidden"});
  assert.ok(await save.isEnabled());
  const summary = await panel.locator("[data-substep='0'] .step-summary").innerText();
  assert.match(summary,/匹配数量等于 1/);
  assert.match(summary,/第 1 个匹配.*序号 0/);
  assert.deepEqual(writes,[]);
  const [reply] = await Promise.all([page.waitForResponse(address),save.click()]);
  assert.equal(reply.status(),200,await reply.text());
  const sent = reply.request().postDataJSON();
  assert.deepEqual(sent.steps,steps);
  assert.deepEqual(sent.cleanup_steps,cleanup_steps);
  assert.deepEqual(writes,[address]);
  Object.assign(old,await reply.json(),{
    cleanup_steps:[{action:"repeat",times:1,steps:[{action:"navigate",url:"/remove"}]}],
  });
  await page.reload();
  await warning.filter({hasText:/清理第 1 步.*不支持循环/}).waitFor();
  assert.ok(await save.isDisabled());
  await locate.click();
  await panel.locator("[data-cleanup='0'] [data-substep='0']").waitFor();
  await capture(page,"legacy-cleanup-loop");
  assert.deepEqual(writes,[address]);
}
