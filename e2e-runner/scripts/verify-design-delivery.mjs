// Run via scripts/verify-change-review.py --design-delivery, disposable database only.
import assert from "node:assert/strict";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const port = Number(process.argv[2]);
assert(Number.isInteger(port) && port > 1024 && port !== 8000 && port < 65536);
assert.equal(process.env.ATP_DESIGN_DELIVERY_FIXTURE, String(port));
const origin = "http://127.0.0.1:" + port;
const out = process.env.ATP_SCREENSHOTS;
if (out) await mkdir(out,{recursive:true});
const browser = await chromium.launch();
const page = await browser.newPage({viewport:{width:1440,height:960}});
page.setDefaultTimeout(15000);
const errors = [];
page.on("pageerror", e => errors.push(e.message));
await page.context().route("**/*", r=> new URL(r.request().url()).origin===origin ? r.continue() : r.abort());
const api = async (path, data) => {
  const response = await page.request.fetch(origin + "/api/" + path,
    {method:data ? "POST" : "GET", data, maxRedirects:0});
  assert.equal(response.status(),200,path+" "+(response.ok()?"":(await response.text()).slice(0,120)));
  return response.json();
};
const approve = (kind,id) => api(kind+"/"+id+"/manual-review",
  {action:"approve",reviewer:"隔离验收",reason:"长文分批演练"});
const button = (root,name) => root.getByRole("button",{name,exact:typeof name==="string"});
const drawer = page.locator(".review-drawer:visible").last();
const guide = drawer.locator(".design-guide");
const sheet = page.locator(".change-drawer:visible").last();
const field = name => sheet.locator("label").filter({hasText:name}).locator("input,textarea").first();
async function capture(name, target) {
  for (const width of [1440,390]) {
    await page.setViewportSize({width,height:width===390 ? 844 : 960});
    await page.locator(".el-message:visible").last().waitFor({state:"hidden"});
    await target.scrollIntoViewIfNeeded();
    await target.evaluate(el => el.closest(".source-coverage")?.scrollIntoView({block:"start"}));
    if (width===390 && await target.evaluate(el=>el.classList.contains("action-preview"))) {
      await target.evaluate(el=>el.scrollIntoView({block:"start"}));
      assert(await target.evaluate(el=>el.querySelector("summary").getBoundingClientRect().top >=
        el.closest(".prep").querySelector(".contents").getBoundingClientRect().bottom),"标题被快速定位栏遮挡");
    }
    await page.waitForTimeout(300);
    assert(await target.evaluate(el => [el,el.closest(".el-drawer__body,.el-message-box")].every(
      node => node.scrollWidth<=node.clientWidth+1)), name+" overflow "+width);
    if(out) await page.screenshot({path:out+"/"+name+"-"+width+".png",animations:"disabled"});
  }
  await page.setViewportSize({width:1440,height:960});
}

async function draft(project_id,text) {
  const preview = await api("requirements/preparation/preview",{project_id,text});
  const {id} = await api("requirements/preparation",Object.fromEntries(
    ["text","mode","project_id","source_id","source_token","title","sheet"].map(key=>[key,preview[key]])));
  await approve("requirements",id);
  const query = "?project_id="+project_id+"&requirement_id="+id+"&size=100";
  await api("requirements/"+id+"/testpoints/generate",{wait:true,dry_run:false});
  const points = (await api("testpoints"+query)).items;
  for (const p of points) await approve("testpoints",p.id);
  await api("testpoints/generate-cases",{wait:true,dry_run:false,test_point_ids:points.map(p=>p.id)});
  const cases = (await api("testcases"+query)).items.sort((a,b)=>a.id-b.id);
  assert(cases.every(c=>c.status==="needs_review"));
  return {id,query,points,cases};
}

async function verifyChecks() {
  const {id,query,cases}=await draft(101,"会员支付成功后15分钟内可以申请退款。\n库管员必须复核特殊物料清单。");
  for(const c of cases) await approve("testcases",c.id);
  const path=origin+"/testcases"+query+"&design_for="+id+"&case_id="+cases[0].id;
  await page.goto(path);
  await guide.locator('[data-step="ready"]').waitFor();
  const coverage=guide.locator(".source-coverage");
  const summary=coverage.locator("summary");
  const value=await summary.innerText();
  assert.match(value,/已审用例覆盖 2\/2/);
  assert.match(value,/明确检查 \d+\/\d+.*探索 \d+ 项.*未拆解 1 处.*未匹配用例 [1-9]/);
  await summary.click();
  const checks=coverage.getByRole("region",{name:"逐项核对检查依据"});
  await button(checks,"未拆解 1").click();
  assert.match(await checks.innerText(),/原文第 2 行.*库管员必须复核特殊物料清单/);
  const source=checks.getByRole("link",{name:/查看来源需求/});
  const popup=page.waitForEvent("popup");
  await source.click();
  const next=await popup;
  await next.locator(".review-drawer .design-guide [data-step]").waitFor();
  assert.equal(new URL(next.url()).searchParams.get("requirement_id"),String(id));
  await next.close();
  await button(checks,/^未匹配用例 /).click();
  const ref=checks.getByRole("link",{name:/查看用例/}).first();
  const link=new URL(await ref.getAttribute("href"),origin);
  assert.equal(link.searchParams.get("requirement_id"),String(id));
  assert(cases.some(c=>String(c.id)===link.searchParams.get("case_id")));
  await capture("04-定位未匹配用例",checks);
  await button(checks,/^待确认探索 /).click();
  assert((await checks.locator("li .open").count())>0);
  await capture("05-待确认探索",checks);
  await button(checks,/^已覆盖检查 /).click();
  assert.match(await checks.innerText(),/本项判定/);
  await capture("06-已覆盖检查",checks);
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({state:"hidden"});
  await button(page,"导出 Excel（已通过）").click();
  const box=page.locator(".el-message-box:visible .export-summary");
  await box.locator(".check-scope").waitFor();
  assert.match(await box.innerText(),/明确检查.*待确认探索.*未拆解.*未匹配用例/);
  await capture("07-交付范围",box.locator(".check-scope"));
  await button(page.locator(".el-message-box:visible"),"取消").click();
  // An old API response with no checks retains the original summary.
  await page.route("**/design-progress?*",async r=>{
    const response=await r.fetch();
    const json=await response.json();
    delete json.source_coverage.checks;
    await r.fulfill({response,json});
  },{times:1});
  await page.goto(path);
  await guide.locator('[data-step="ready"]').waitFor();
  assert.match(await summary.innerText(),/已审用例覆盖 2\/2/);
  assert.doesNotMatch(await summary.innerText(),/明确检查|未匹配|未拆解/);
}

async function verifyPreview() {
  await page.goto(origin+"/requirements?project_id=102");
  await button(page,"粘贴需求，生成准备单").click();
  const raw = "模型调用超时时间设置为 15 秒。\n库管员必须复核特殊物料清单。\n是否允许重试？";
  await page.getByLabel("需求原文",{exact:true}).fill(raw);
  await button(drawer,"生成测试准备单").click();
  const panel=drawer.locator(".action-preview");
  await panel.locator(":scope > summary").click();
  assert.match(await panel.innerText(),/明确检查 2 项.*待确认探索 1 项.*未拆解 1 处/);
  assert.match(await panel.innerText(),/第 1 行.*模型调用超时时间设置为 15 秒/s);
  assert.match(await panel.innerText(),/14999/);
  await capture("08-生成前的检查建议",panel);
  const search=panel.getByLabel("搜索检查建议");
  const options=panel.getByLabel("选择检查建议").locator("option");
  const current=panel.getByLabel("当前检查建议");
  await button(panel,/^定位到场景 \d+$/).click();
  assert.ok(await drawer.locator("[data-scenario]:focus").count());
  await button(drawer,"建议").click();
  await button(panel,/未拆解 1/).click();
  assert.equal(await options.count(),1);
  assert.match(await current.innerText(),/第 2 行.*特殊物料清单/s);
  assert.equal(await button(panel,/定位到场景/).count(),0);
  const nearby=current.locator(".context");
  await nearby.locator("summary").focus();
  await page.keyboard.press("Enter");
  assert.equal(await nearby.locator("p").innerText(),raw);
  assert.equal(await nearby.locator("mark").textContent(),"库管员必须复核特殊物料清单");
  assert.equal(await options.count(),1);
  const writes=[];
  const checkWrites=req=>{if (req.method()!=="GET") writes.push(req.method());};
  page.on("request",checkWrites);
  const manual=drawer.getByLabel("观察方式 4",{exact:true});
  const label=drawer.getByLabel("场景 4",{exact:true});
  const direction=await manual.inputValue(),before=await label.inputValue();
  await page.setViewportSize({width:320,height:844});
  await button(panel,"补写场景 4").click();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="观察方式 4");
  assert.equal(await manual.inputValue(),direction);
  await button(drawer,"移除场景 4").click();
  await button(drawer,"建议").click();
  await button(panel,"用原句新建场景").click();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="观察方式 4");
  assert.equal(await label.inputValue(),"库管员必须复核特殊物料清单");
  assert.equal(await manual.inputValue(),"");
  assert(await manual.evaluate(el=>{
    const r=el.getBoundingClientRect(),root=el.closest(".prep-drawer");
    return r.left>=0 && r.right<=innerWidth && r.top>root.querySelector(".contents").getBoundingClientRect().bottom &&
      r.bottom<root.querySelector(".foot").getBoundingClientRect().top;
  }));
  if(out) await page.screenshot({path:out+"/11-手工补写-320.png",animations:"disabled"});
  await manual.fill("人工核对复核时间、对象和结果");
  await button(drawer,"建议").click();
  assert.equal(await options.count(),1);
  assert.match(await current.innerText(),/未拆解/);
  await button(panel,"补写场景 4").click();
  assert.equal(await manual.inputValue(),"人工核对复核时间、对象和结果");
  assert.equal(await drawer.locator("[data-scenario]").count(),4);
  await label.fill(before);
  await manual.fill(direction);
  page.off("request",checkWrites);
  assert.deepEqual(writes,[]);
  await page.setViewportSize({width:1440,height:960});
  await button(drawer,"建议").click();
  await search.fill("不在原文");
  await panel.getByText("没有匹配的建议",{exact:true}).waitFor();
  assert.equal(await current.count(),0);
  await button(panel,"重置筛选").click();
  assert.equal(await options.count(),4);
  await button(panel,/含待确认/).click();
  await search.fill("１５０００");
  assert.equal(await options.count(),1);
  assert.equal(await nearby.getAttribute("open"),null);
  await nearby.locator("summary").click();
  assert.equal(await nearby.locator("p").innerText(),raw);
  assert.match(await nearby.locator("mark").innerText(),/模型调用超时时间设置为 15 秒/);
  assert.match(await current.innerText(),/15000.*时限恰好届满/s);
  assert.equal(await current.locator(".outcome").count(),0);
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{
    window.previewClip=text;
  }}}));
  await button(panel,"复制本项").click();
  await button(panel,"复制本项").click();
  await panel.getByText("已复制",{exact:true}).waitFor();
  assert.equal(await page.locator(".el-message").filter({hasText:"已复制"}).count(),0);
  const value=await page.evaluate(()=>window.previewClip);
  assert.match(value,/按原文推演，未执行.*原文第 1 行.*15000.*待确认/s);
  assert.doesNotMatch(value,/14999|本项判定|物料/);
  await capture("10-前后文与依据",panel);
  await nearby.locator("summary").click();
  await capture("09-搜索待确认的时限",panel);
  await button(panel,"重置筛选").click();
  await button(panel,"下一项").click();
  assert.match(await panel.innerText(),/15000.*时限恰好届满/s);
  assert.equal(await panel.locator(".outcome").count(),0);
  await panel.getByLabel("选择检查建议").selectOption({index:3});
  assert.match(await panel.innerText(),/第 2 行.*特殊物料清单/s);
  assert.equal(await panel.getByText("已复制",{exact:true}).count(),0);
  assert.equal(await panel.locator(".outcome").count(),0);
  await search.fill("物料");
  await button(drawer,"修改原文").click();
  await page.getByLabel("需求原文",{exact:true}).fill("模式取值为 brief 与 point，二者互斥，必须且只能选择一种，未传时按 brief 处理。");
  await button(drawer,"生成测试准备单").click();
  await panel.locator(":scope > summary").click();
  assert.equal(await search.inputValue(),"");
  await panel.getByLabel("选择检查建议").selectOption({index:4});
  assert.match(await panel.innerText(),/null/);
  assert.doesNotMatch(await panel.innerText(),/15000|特殊物料/);
  await button(drawer,"修改原文").click();
  await page.route("**/requirements/preparation/preview",async r=>{
    const response=await r.fetch();
    const json=await response.json();
    delete json.action_preview;
    await r.fulfill({response,json});
  },{times:1});
  await button(drawer,"生成测试准备单").click();
  await button(drawer,"保存准备单").waitFor();
  assert.equal(await panel.count(),0);

  // 部分原句只有回查方法。换项后迟到的复制反馈不能落到新原句上。
  await button(drawer,"修改原文").click();
  await page.setViewportSize({width:320,height:844});
  const lines=[
    "每份合同需要两名法务人员复核。",
    "导入文件发现无效行时必须登记。",
  ];
  await page.getByLabel("需求原文",{exact:true}).fill(lines.join("\n"));
  await button(drawer,"生成测试准备单").click();
  await button(drawer,"建议").click();
  assert.match(await current.innerText(),/补写参考.*同一人.*人员身份/s);
  assert.equal(await current.locator(".outcome").count(),0);
  assert.match(await options.first().innerText(),/每份合同/);
  await page.evaluate(()=>{
    navigator.clipboard.writeText=()=>new Promise((_,reject)=>{window.rejectCopy=reject;});
  });
  await button(panel,"复制本项").click();
  await button(panel,"下一项").click();
  await page.evaluate(()=>window.rejectCopy(new Error("denied")));
  assert.match(await current.innerText(),/原文第 2 行.*补写参考.*行号.*写入了哪些/s);
  const fallback=page.getByLabel("手动复制内容");
  assert.equal(await fallback.count(),0);
  await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{throw Error("denied");};});
  await button(panel,"复制本项").click();
  await fallback.waitFor();
  assert.match(await fallback.inputValue(),/无效行.*写入了哪些/s);
  assert.doesNotMatch(await fallback.inputValue(),/合同|本项判定/);
  await page.keyboard.press("Escape");
  await fallback.waitFor({state:"hidden"});
}

async function verifyPendingSources(){
  await button(drawer,"修改原文").click();
  const field=drawer.getByLabel("需求原文",{exact:true});
  const quote="用户取消预约后，所有候补人员按指定顺序递补";
  const prefix=Array.from({length:60},(_,i)=>"背景：旧版第"+(i+1)+"期项目要求登录后填写资料。");
  const raw=[...prefix,"本次要求："+quote+"。","报销金额超过500元时需经理审批，否则无需经理审批。"].join("\n");
  await field.fill(raw);
  await button(drawer,"生成测试准备单").click();
  await button(drawer,"规则").click();
  const source=drawer.getByRole("region",{name:"原文分类"});
  assert.match(await source.innerText(),/1 处原文未进入起草/);
  const filter=source.getByLabel("搜索分类原文");
  const range=source.getByLabel("原文显示范围");
  assert.equal(await source.locator(".quote").count(),50);
  await range.selectOption({index:1});
  assert.match(await source.innerText(),/旧版第60期/);
  await filter.fill("第 ６１ 行");
  assert.equal(await source.locator(".quote").count(),1);
  assert.match(await source.innerText(),/候补人员/);
  await filter.fill("不会出现的关键词");
  assert.match(await source.innerText(),/没有匹配的原句/);
  await button(source,"还原全部").click();
  assert.equal(await range.inputValue(),"0");
  const toggle=button(source,"只看待核对");
  await toggle.focus();
  await page.keyboard.press("Enter");
  assert.equal(await toggle.getAttribute("aria-pressed"),"true");
  assert.doesNotMatch(await source.innerText(),/旧版|报销金额/);
  await button(source,"定位修改 · 第 61 行").click();
  await page.waitForFunction(q=>{
    const e=document.activeElement;
    return e instanceof HTMLTextAreaElement && e.value.slice(e.selectionStart,e.selectionEnd)===q;
  },quote);
  assert.equal(await field.inputValue(),raw);
  assert(await field.evaluate(e=>e.scrollTop+e.clientHeight>=e.scrollHeight-75));
  if(out) await page.screenshot({path:out+"/12-待核原句定位-320.png",animations:"disabled"});
  await field.fill(quote+"。\n"+quote+"。");
  await button(drawer,"生成测试准备单").click();
  await source.waitFor();
  assert.match(await source.innerText(),/暂不能起草测试点/);
  assert.equal(await button(source,/定位修改/).count(),0);
}

async function verifyAnswerLink(){
  await button(drawer,"修改原文").click();
  const field=drawer.getByLabel("需求原文",{exact:true});
  const quote="员工在年度中间离职时，按已工作月份折算应享天数，公式为：（当年度已工作日历天数 ÷ 365）× 全年应享天数，向下取整到整天";
  await field.fill("离职当月薪资按实际计薪天数折算，社保与公积金按当地规则处理，详见第 8 章。\n"+quote+"。");
  await button(drawer,"生成测试准备单").click();
  const source=drawer.getByRole("region",{name:"原文分类"}).locator(".quote").filter({hasText:quote});
  await button(drawer,"规则").click();
  assert.match(await source.innerText(),/应按月份还是日历天数折算/);
  await button(source,"去答复 · 问题 2").click();
  const answer=n=>drawer.getByLabel("答复 "+n,{exact:true});
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="答复 2");
  assert.equal(await answer(2).inputValue(),"");
  await answer(2).fill("仍需业务确认");
  await button(drawer,"移除问题 1").click();
  await button(source,"查看答复 · 问题 1").click();
  await page.waitForFunction(()=>document.activeElement?.getAttribute("aria-label")==="答复 1");
  assert.equal(await answer(1).inputValue(),"仍需业务确认");
  await drawer.getByLabel("问题 1",{exact:true}).fill("已改成另一个问题");
  assert.equal(await button(source,/去答复|查看答复/).count(),0);
  assert.equal(await answer(1).inputValue(),"仍需业务确认");
}

try {
  const roles = "会员 游客 用户 代理 员工 经理 主管 店长 司机 顾客 商家 销售 客服 财务 会计 管理员 审核员 采购 运营".split(" ");
  const text = roles.map((role,i)=>role+"支付成功后"+(i+1)*5+"分钟内可以申请退款。").join("\n");
  const {id,query,points,cases}=await draft(102,text);
  assert.equal(points.length,19);
  assert.equal(cases.length,57);
  for (const c of cases.slice(1)) await approve("testcases",c.id);
  await page.goto(origin+"/testcases"+query+"&design_for="+id+"&case_id="+cases.at(-1).id);
  await guide.locator('[data-step="ready"]').waitFor();
  await button(guide,/汇总已审用例/).click();
  const picker = guide.getByRole("region",{name:"按批带入人工核验单"});
  await picker.waitFor();
  assert.match(await picker.innerText(),/可引用 56 项 · 分 2 单/);
  assert.match(await picker.innerText(),/另有 1 项待审/);
  assert.equal(await sheet.count(),0);
  await capture("01-选择核验范围",picker);
  const ids = [];
  // Start from the smaller page to exercise out-of-order selection.
  for (const [number,count] of [[2,6],[1,50]]) {
    if (number===2) await picker.locator("select").selectOption({index:1});
    await button(picker,"带入第 "+number+" 批").click();
    await sheet.getByText("新建核验单").waitFor();
    assert.equal(await sheet.locator(".behavior").count(),count);
    assert((await field("本次变更").inputValue()).includes("第 "+number+"/2 批"));
    assert.equal(await button(sheet,"添加行为").count(),0);
    if(number===2) await capture("02-带入末批",sheet.getByText("新建核验单"));
    for (const [name,value] of [["负责人","隔离演练"],["构建号","LAB-124"],["测试环境","本机验证"]]) {
      assert.equal(await field(name).inputValue(),"");
      await field(name).fill(value);
    }
    const saved = page.waitForResponse(r=>r.url()===origin+"/api/reports/worksheets" && r.request().method()==="POST");
    await button(sheet,"保存并锁定范围").click();
    const result = await saved;
    assert.equal(result.status(),200);
    assert.equal(result.request().postDataJSON().collection.number,number);
    const record = await result.json();
    assert.equal(record.summary.missing,count);
    assert.equal(record.events.length,0);
    ids.push(...record.items.map(i=>i.origin.id));
    await sheet.getByText("人工通过 0/"+count).first().waitFor();
    await sheet.locator(".el-drawer__close-btn").click();
    await sheet.waitFor({state:"hidden"});
    if (number===2) assert.equal(await picker.locator("select").inputValue(),"1");
    else assert(await button(picker,"带入第 1 批").isDisabled());
  }
  assert.deepEqual(ids.sort((a,b)=>a-b),cases.slice(1).map(c=>c.id));
  await capture("03-已建单未实测",picker);
  await verifyChecks();
  await verifyPreview();
  await verifyPendingSources();
  await verifyAnswerLink();
  assert.deepEqual(errors,[]);
  console.log("6 + 50 项逐条追溯、1 条待审、0 条实测。起草建议、逐项覆盖明细、来源跳转、旧版兼容、交付范围通过");
} catch(error) {
  if (out) await page.screenshot({path:out+"/中断.png"});
  console.log(page.url(),(await page.locator("body").innerText()).slice(-450));
  throw error;
} finally {
  await browser.close();
}
