// Run with scripts/verify-change-review.py --design. All writes are confined to a disposable DB.
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const port = Number(process.argv[2]);
assert(Number.isInteger(port) && port > 1024 && port !== 8000);
const origin = "http://127.0.0.1:" + port;
const out = process.env.ATP_SCREENSHOTS;
if (out) await mkdir(out, {recursive:true});
const browser = await chromium.launch();
const page = await browser.newPage({viewport:{width:1440,height:960}});
page.setDefaultTimeout(12000);
const errors = [];
page.on("pageerror", e => errors.push(e.message));
await page.route("**/*", route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
const drawer = page.locator(".review-drawer:visible").last();
const guide = drawer.locator(".design-guide");
const modal = page.locator(".el-message-box:visible");
const button = (scope, name) => scope.getByRole("button",{name, exact: typeof name === "string"});
const get = async path => {
  const response = await page.request.get(origin + "/api/" + path);
  assert.equal(response.status(), 200);
  return response.json();
};
const checkStep = async step => guide.locator(`[data-step="${step}"]`).waitFor();
async function capture(name) {
  for (const width of [1440,1024,390]) {
    await page.setViewportSize({width,height:width===390?844:960});
    await page.waitForTimeout(360);
    await page.locator(".el-message:visible").last().waitFor({state:"hidden"});
    const panel = page.locator(".el-drawer:visible").last();
    const scope = await panel.count() ? panel : page.locator("body");
    assert(await scope.evaluate(el => el.scrollWidth <= el.clientWidth+1),name+" overflow "+width);
    // 外层抽屉有固定宽度，内层的长规则仍可能把整条用例挤出屏幕。
    for (const body of await scope.locator(".el-drawer__body:visible").all()) {
      assert(await body.evaluate(el => el.scrollWidth <= el.clientWidth+1),name+" drawer body overflow "+width);
    }
    if (out) await page.screenshot({path:`${out}/${name}-${width}.png`,animations:"disabled"});
  }
  await page.setViewportSize({width:1440,height:960});
}
async function confirmReview() {
  await button(drawer,"通过并锁定").click();
  await button(modal,"确认通过").click();
}
async function unsaved(field) {
  const original = await field.inputValue();
  await field.fill("未保存的临时改写");
  assert(await button(drawer,"通过并锁定").isDisabled(),"不能把旧内容当成新内容审核");
  await drawer.locator(".el-drawer__close-btn").click();
  await button(modal,"继续编辑").click();
  assert.equal(await field.inputValue(),"未保存的临时改写");
  await button(drawer,"撤销未保存的修改").click();
  await button(modal,"放弃修改").click();
  await page.waitForFunction(() => !!document.querySelector(".review-drawer .record-header"));
  await button(drawer,"通过并锁定").waitFor();
  assert.equal(await field.inputValue(),original);
}
try {
  const text = "同一员工同一天只能提交一次加班申请。已撤回的申请不计入次数。";
  await page.goto(origin + "/requirements?project_id=102");
  await button(page,"粘贴需求，生成准备单").click();
  await page.getByLabel("需求原文",{exact:true}).fill(text);
  await button(drawer,"生成测试准备单").click();
  const save = page.waitForResponse(r => r.request().method()==="POST" && r.url().endsWith("/api/requirements/preparation"));
  await button(drawer,"保存准备单").click();
  const {id} = await (await save).json();
  assert(id);
  await button(drawer,"核对原文与规则").waitFor();
  await page.goto(origin+"/reports?project_id=102");
  const entry = page.locator(".next-step").getByText("核对需求 "+id,{exact:true});
  await entry.waitFor();
  await capture("01-报告直达来源");
  // A failed read must leave the original review controls available and offer a retry.
  await page.route("**/design-progress?*", r => r.fulfill({status:503,json:{detail:"暂时不可用"}}),{times:1});
  await entry.click();
  await button(guide,"重试").waitFor();
  await button(drawer,"通过并锁定").waitFor();
  await button(guide,"重试").click();
  await checkStep("review_requirement");
  assert(await guide.getByRole("checkbox").isChecked());
  assert.match(await drawer.innerText(),/已撤回的申请不计入次数/);
  await unsaved(drawer.locator(".el-form-item").filter({hasText:"标题"}).first().locator("input").first());
  await checkStep("review_requirement");
  await capture("02-同一条需求");
  await confirmReview();
  await page.waitForURL("**/testpoints?**");
  await checkStep("review_point");
  const query = "?project_id=102&requirement_id="+id;
  const pts = await get("testpoints"+query);
  assert.equal(pts.total,1);
  const point = pts.items[0];
  assert.equal(point.review_status,"draft");
  assert.equal(Number(new URL(page.url()).searchParams.get("testpoint_id")),point.id);
  assert(await guide.getByRole("checkbox").isChecked());
  await button(drawer,"编辑").click();
  const pointDialog = page.locator(".el-dialog:visible").last();
  await pointDialog.locator("input").first().fill("仅改草稿");
  await button(pointDialog,"取消").click();
  await button(modal,"继续编辑").click();
  assert.equal(await pointDialog.locator("input").first().inputValue(),"仅改草稿");
  await button(pointDialog,"取消").click();
  await button(modal,"放弃修改").click();
  await pointDialog.waitFor({state:"hidden"});
  await capture("03-核对条件与例外");
  await confirmReview();
  await page.waitForURL("**/testcases?**");
  await checkStep("review_case");
  const list = await get("testcases"+query);
  assert(list.total>0 && list.items.every(c => c.status==="needs_review"));
  await capture("04-用例起草完毕");
  const cid = Number(new URL(page.url()).searchParams.get("case_id"));
  assert(list.items.some(row=>row.id===cid));
  assert(await guide.getByRole("checkbox").isChecked());
  await unsaved(drawer.locator(".case-editor textarea").last());
  await checkStep("review_case");
  await capture("05-用例复核");
  await confirmReview();
  const seen = new Set([cid]);
  for(let i=1;i<list.total;i++){
    await page.waitForURL(url=>url.pathname==="/testcases" && !seen.has(Number(url.searchParams.get("case_id"))) && Number(url.searchParams.get("case_id"))>0);
    await checkStep("review_case");
    const current = Number(new URL(page.url()).searchParams.get("case_id"));
    assert(list.items.some(row=>row.id===current));
    seen.add(current);
    assert.equal((await get("testcases"+query)).items.filter(c=>c.status==="approved").length,i);
    await confirmReview();
  }
  await checkStep("ready");
  assert.equal(seen.size,list.total);
  const proof=guide.locator(".source-coverage");
  assert.match(await proof.locator("summary").innerText(), /已审用例覆盖 1\/1 条明确规则/);
  await capture("06-本条需求复核完毕");
  await button(guide,/带入人工核验单/).click();
  const sheet = page.locator(".change-drawer:visible");
  await sheet.getByText("新建核验单").waitFor();
  const field = name => sheet.locator("label").filter({hasText:name}).locator("input,textarea").first();
  assert.equal(await sheet.locator(".behavior").count(),list.total);
  const expected = await sheet.locator(".behavior textarea").last().inputValue();
  assert(expected.includes(text.slice(0,-1)));
  for (const [name,value] of [["负责人","隔离演练"],["构建号","LAB-116"],["测试环境","本机验证"]]) {
    assert.equal(await field(name).inputValue(),"");
    await field(name).fill(value);
  }
  for (const name of ["数据准备","清理与回查"]) {
    assert((await field(name).inputValue()).trim(),"已自动带入准备单的 "+name);
    await field(name).fill("");
  }
  assert(await button(sheet,"保存并锁定范围").isDisabled());
  await sheet.getByText("还缺 2 项",{exact:true}).waitFor();
  for (const [name,value] of [["数据准备","同日两条申请，撤回其中一条"],["清理与回查","移除临时申请，再核对当天次数"]]) {
    await button(sheet,name).click();
    assert(await field(name).evaluate(el=>el===document.activeElement));
    await field(name).fill(value);
  }
  assert(await button(sheet,"保存并锁定范围").isEnabled());
  await capture("07-复用不继承结论");
  await button(sheet,"保存并锁定范围").click();
  await sheet.getByText("人工通过 0/"+list.total).first().waitFor();
  await page.goto(origin+"/testcases"+query+"&case_id="+cid+"&design_for="+id);
  await checkStep("ready");
  await guide.getByRole("link",{name:"查看本需求其他用例"}).click();
  await drawer.waitFor({state:"hidden"});
  await page.waitForURL(url=>url.pathname==="/testcases" && !url.searchParams.get("case_id"));
  assert.equal(Number(new URL(page.url()).searchParams.get("requirement_id")),id);
  await page.goto(origin+"/testpoints"+query+"&testpoint_id="+point.id+"&design_for="+id+"&design_case=19999");
  await guide.getByText(/找不到这条设计关联/).waitFor();
  assert.equal(await button(guide,"带入人工核验单").count(),0);
  await button(guide,"仅查看当前记录").click();
  await guide.locator("[data-step]").waitFor();
  assert.equal(new URL(page.url()).searchParams.has("design_case"),false);
  await page.reload({waitUntil:"networkidle"});
  await guide.locator("[data-step]").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("testpoint_id"),String(point.id));
  await page.goto(origin+"/testcases?project_id=101&case_id=2");
  await button(drawer,"通过并锁定").waitFor();
  await unsaved(drawer.locator(".case-editor input").first());
  // An interrupted acknowledgement after creation cannot result in duplicate drafts on resuming.
  await page.goto(origin + "/requirements?project_id=102");
  async function start(raw) {
    await button(page,"粘贴需求，生成准备单").click();
    await page.getByLabel("需求原文",{exact:true}).fill(raw);
    await button(drawer,"生成测试准备单").click();
    await button(drawer,"保存并开始设计").click();
    await drawer.locator(".design-guide [data-step]").waitFor();
    return Number(new URL(page.url()).searchParams.get("requirement_id"));
  }
  const conflict=await start("退款超过100元必须经过主管审批。退款超过100元无需主管审批。");
  await checkStep("clarify");
  assert.equal(await button(drawer,"通过并锁定").count(),0);
  assert.equal(await button(drawer,"生成测试点").count(),0);
  await button(drawer,"补充或改版").waitFor();
  assert(conflict && conflict!==id);
  assert.equal((await get("testpoints?project_id=102&requirement_id="+conflict)).total,0);
  assert.match(await proof.locator("summary").innerText(), /原文待核对 2 处/);
  assert.doesNotMatch(await proof.locator("summary").innerText(), /0\/0/);
  await proof.locator("summary").click();
  assert.match(await proof.innerText(), /原文第 1 行/);
  assert.match(await proof.innerText(), /必须经过主管审批/);
  assert.match(await proof.innerText(), /无需主管审批/);
  await capture("08-冲突停止");
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({state:"hidden"});
  const retry=await start("申请通过后系统自动发送确认通知。");
  await checkStep("review_requirement");
  assert(retry && retry!==id);
  assert(await guide.getByRole("checkbox").isChecked());
  await page.route("**/draft-next", async route=>{
    const r=await route.fetch();
    assert.equal(r.status(),200);
    await route.fulfill({status:503,json:{detail:"回复中断"}});
  },{times:1});
  await confirmReview();
  await checkStep("review_point");
  const one=await get("testpoints?project_id=102&requirement_id="+retry);
  assert.equal(one.total,1);
  await guide.getByRole("link",{name:"核对测试点 "+one.items[0].id}).click();
  await checkStep("review_point");
  await guide.locator("label.el-checkbox").click();
  assert(!await guide.getByRole("checkbox").isChecked());
  await confirmReview();
  await page.waitForFunction(()=>!document.querySelector(".review-drawer .design-guide [data-step=review_point]"));
  assert.equal((await get("testcases?project_id=102&requirement_id="+retry)).total,0);
  assert.deepEqual(errors,[]);
  console.log("需求、报告返回、加载失败重试、测试点、用例、人工核验和错误关联均通过",id,point.id,cid);
} catch(error) {
  if(out) await page.screenshot({path:out+"/中断.png"});
  console.log(page.url(),(await page.locator("body").innerText()).slice(-850));
  throw error;
} finally {
  await browser.close();
}
