// Run via scripts/verify-change-review.py, which owns the temporary DB and loopback server.
import assert from "node:assert/strict";
import {readFile, mkdir} from "node:fs/promises";
import {chromium} from "playwright";

const port = Number(process.argv[2]);
assert(Number.isInteger(port) && port > 1024 && port !== 8000);
const base = "http://127.0.0.1:" + port;
const browser = await chromium.launch({headless:true});
const page = await browser.newPage({viewport:{width:1440,height:1000}});
page.setDefaultTimeout(6000);
const errors=[];
page.on("pageerror", e=>errors.push(e.message));
page.on("response", r=>{if(r.status()>=400 && r.status()!==409) errors.push(r.status()+" "+r.url());});
await page.route("**/*", route=>new URL(route.request().url()).origin===base ? route.continue() : route.abort());
const sheet=page.locator(".ws");
const impact=page.locator(".regression-impact");
const button=name=>page.getByRole("button",{name,exact:true});
const click=async name=>button(name).click();
const field=name=>sheet.locator("label").filter({hasText:name}).locator("input,textarea").first();
async function open(project) {
  await page.goto(base+"/reports?project_id="+project);
  await click("变更回归");
  await sheet.getByText(/本项目核验单 · \d+ 份/).waitFor();
}
async function download(name) {
  const [file]=await Promise.all([page.waitForEvent("download"),click(name)]);
  return readFile(await file.path(),"utf8");
}
async function append(item, status, actual, proofId) {
  await click(item?"记录实测 "+item:"记录清理");
  await click(status);
  await field("实际情况").fill(actual);
  await field("证据代号").fill(proofId);
  assert(await button("追加记录").isDisabled());
  await sheet.getByText(/已核对构建/).click();
  await click("追加记录");
  await sheet.locator(".editor").waitFor({state:"detached"});
}
const output=process.env.ATP_SCREENSHOTS;
const modal=page.locator(".design-dialog");
const drawer=page.locator(".change-drawer");
async function proof(name,target=drawer,anchor){
  await page.locator(".el-message").first().waitFor({state:"hidden"});
  if (output)await mkdir(output,{recursive:true});
  for (const width of [1440,390,320]) {
    await page.setViewportSize({width,height:width>700?970:844});
    await page.waitForTimeout(280);
    const body=target===drawer?drawer.locator(".el-drawer__body").first():target;
    const dy=anchor?(await anchor.boundingBox()).y-(await body.boundingBox()).y-6:0;
    await body.evaluate((el,move)=>{el.scrollTop=move?el.scrollTop+move:0;},dy);
    if(output)await target.screenshot({path:output+"/"+name+"-"+width+".png"});
    for(const node of [body,target,page.locator("body")])
      assert(await node.evaluate(e=>e.scrollWidth-e.clientWidth<=1),name+" overflow "+width);
  }
  await page.setViewportSize({width:1440,height:970});
}
const make=async(path,data)=>{
  const r=await page.request.post(base+"/api/"+path,{data});
  assert.equal(r.status(),200,await r.text());
  return r.json();
};
const text="优化渠道期票退款流程，实现期票兑换后自动核销，杜绝未核销退款的资金风险。";
const items=[
 ["兑换后回查同票","无需手动操作，存在系统核销记录"],
 ["定金与尾款分别处理","退款结果区分定金与尾款，账务按订单回查"],
 ["经销商尝试退尾款","经销商不能主动发起尾款退款"],
 ["航次被征用后转换订单","旧订单已取消，能关联到生成的新订单"],
 ["开航当天执行首次同步","手动同步成功后，后续每小时自动同步一次"]
].map(([label,expected])=>({label,expected}));
const baseFields={project_id:101,environment:"模拟环境",owner:"测试甲",build:"RC-A",title:"订单与期票 · 旧版",preparation:"使用隔离票据",cleanup:"回查模拟记录"};
const source=n=>page.getByRole("checkbox",{name:"引用 worksheet 1 第 "+n+" 项"});
try{
  if(process.argv[3]==="advice")await verifyAdvice();
  else {
  const preview=await make("requirements/preparation/preview",{text});
  const prep=await make("requirements/preparation",{text,title:"期票兑换核销",sheet:preview.sheet,project_id:101});
  const old=await make("reports/worksheets",{...baseFields,items});
  assert.equal(old.id,1);
  await open(101);
  await click("新建核验单");
  await field("本次变更").fill("游轮订单回归 · 手工对照");
  let start=Date.now();
  for (const [i,row] of items.entries()){
    if(i)await click("添加行为");
    const fields=sheet.locator(".behavior").nth(i).locator("textarea");
    await fields.nth(0).fill(row.label);
    await fields.nth(1).fill(row.expected);
  }
  const values=()=>sheet.locator(".behavior textarea").evaluateAll(els=>els.map(e=>e.value));
  const baseline=await values();
  console.log("手填对照 10 次填值 4 次添加",baseline.join("").length,"字",Date.now()-start,"ms");
  await click("返回清单");await click("放弃修改");
  await click("新建核验单");
  await field("本次变更").fill("游轮订单回归 · 复用设计");
  start=Date.now();
  await click("挑选历史设计");
  await click("核验单");
  for(let i=1;i<=items.length;i++)await source(i).check();
  await click("追加 5 项");
  await modal.waitFor({state:"hidden"});
  assert.deepEqual(await values(),baseline);
  console.log("选取对照 8 次点击 0 次填值，逐项相同",Date.now()-start,"ms");
  await click("挑选历史设计");
  const selectPrep=page.getByRole("checkbox",{name:"引用 preparation "+prep.id+" 第 1 项"});
  await selectPrep.check();
  await proof("26-准备单挑选",modal);
  await click("核验单");
  await source(1).waitFor();
  assert(await source(1).isDisabled());
  await proof("27-防重复引用",modal);
  await click("功能用例");
  await page.getByRole("checkbox",{name:"引用 case 3 第 1 项"}).check();
  await modal.locator("summary").click();
  await proof("28-跨来源挑选",modal);
  await click("追加 2 项");
  await modal.waitFor({state:"hidden"});
  assert.deepEqual((await values()).slice(0,10),baseline);
  await sheet.locator(".behavior").nth(1).locator("textarea").nth(1).fill("核对定金和尾款分别入账的回查结果");
  for(const [key,value] of [["构建号","RC-B"],["测试环境","隔离试验"],["负责人","测试乙"],["数据准备","模拟兑换及订单明细，保留初始账本"],["清理与回查","还原模拟票据并回查账本"]])await field(key).fill(value);
  await proof("29-追加后改写",drawer,sheet.locator(".behavior").first());
  const changed=await page.request.put(base+"/api/requirements/preparation/"+prep.id,{data:{project_id:101,
    title:"原稿已修订",sheet:prep.sheet,edit_token:prep.edit_token}});
  assert.equal(changed.status(),200);
  await click("保存并锁定范围");
  await sheet.locator(".issue").filter({hasText:"行为 6"}).waitFor();
  await proof("30-保存重验来源");
  await click("定位行为 6");
  assert.equal(await sheet.locator(".attention").count(),1);
  await click("移除行为 6");
  await click("保存并锁定范围");
  await sheet.getByText("人工通过 0/6").waitFor();
  await proof("31-核验待执行");
  await append(1,"失败","模拟兑换后未查到核销记录","回查-A");
  await proof("32-首次失败");
  await append(1,"人工通过","模拟重试后同票存在系统核销","回查-B");
  await proof("33-复测待复核");
  await append(null,"失败","模拟账本仍有残留记录","清理-C");
  await proof("34-清理失败");
  await append(null,"已清理","还原隔离样本并复查无残留","清理-D");
  await open(101);
  await sheet.locator(".list-row").first().click();
  await sheet.locator(".metrics").getByText("已清理").waitFor();
  await proof("35-清理回查完成");
  await proof("36-历史留证",drawer,sheet.locator(".event").first());
  const note=await download("导出记录");
  for(const part of ["回查-A","回查-B","清理-C","清理-D","待复核 1","已改写","功能用例编号 3"])assert(note.includes(part),part);
  assert(!note.includes("never-export-this"));
  assert.deepEqual(errors,[]);
  console.log("PASS 105 · 设计复用、三种来源、变更保护、首败及清理历史");
  }
} catch(e) {
  if(output)await page.screenshot({path:output+"/error.png"});throw e;
}finally{await browser.close();}

async function verifyAdvice(){
  const advice=impact.locator(".advice");
  async function revision(source_id,text,title){
    const body={source_id,text,mode:"revision",project_id:101};
    const prev=await make("requirements/preparation/preview",body);
    const stored=await make("requirements/preparation",{...body,title,sheet:prev.sheet,source_token:prev.source_token});
    await page.goto(base+"/requirements?project_id=101");
    await click("已存准备单");
    await page.getByLabel("查找需求").fill(String(stored.id));
    await page.locator(".prep-drawer .rows button").filter({hasText:"编号 "+stored.id+" ·"}).click();
    await click("查原需求关联用例");
    await click("生成回归建议");
    await advice.getByText(/建议核对/).waitFor();
    return stored;
  }
  const prep=await revision(1,text+"重复兑换同一张票不得重复核销。","期票核销 · 补充幂等限制");
  const body=await advice.innerText();
  assert.match(body,/执行 81/);assert.match(body,/执行 82 · 通过/);assert.doesNotMatch(body,/执行 83/);
  assert.match(body,/原需求 1/);assert.match(body,/同一对象重复操作/);assert.doesNotMatch(body,/受限角色/);
  assert.equal(await impact.locator("input:checked").count(),0);
  await proof("37-游轮改版建议",drawer,advice);
  await click("定位接口用例编号 1");
  assert(await impact.locator('[data-candidate="api-1"] a').first().evaluate(el=>el===document.activeElement));
  assert.equal(await impact.locator("input:checked").count(),0);
  await proof("38-定位未勾选",drawer,impact.locator('[data-candidate="api-1"]'));
  await click("调整范围");
  await impact.getByText(/^按接口、文档差异或源码查找/).click();
  await impact.getByText(/最新扫描/).waitFor();
  for(const [fieldName,name] of [["变更前接口文档","模拟核销接口旧版"],["变更后接口文档","模拟核销接口新版"]]){
    await impact.getByLabel(fieldName).click();
    await page.getByRole("listbox",{name:fieldName}).getByRole("option",{name:new RegExp(name)}).click();
  }
  await click("分析影响");await click("生成回归建议");
  await advice.getByText(/建议核对/).waitFor();
  assert.match(await advice.innerText(),/接口定义修改/);
  await proof("39-接口字段与失败",drawer,advice);
  const file=await download("只读建议 JSON");
  const plan=JSON.parse(file);
  const note=await download("开发复核清单");
  assert.deepEqual(plan.selected_case_ids,[]);
  assert(!plan.executed && !plan.release_authorized && plan.review_only);
  assert.equal(plan.suggestions[0].history.failed_run,81);
  for(const doc of [file,note])assert.doesNotMatch(doc,/never-export|fingerprint|token|snapshot|redemptions|期票|redeemed|核销回执字段/);
  await proof("40-只读交接",drawer,advice.locator("small").last());
  const changed=await page.request.put(base+"/api/requirements/preparation/"+prep.id,{data:{project_id:101,
    title:"核销修订",sheet:prep.sheet,edit_token:prep.edit_token}});
  assert.equal(changed.status(),200);
  let downloads=0;page.on("download",()=>downloads++);
  await click("只读建议 JSON");
  await advice.getByRole("alert").waitFor();
  assert.match(await advice.innerText(),/已变化/);
  assert.equal(downloads,0);
  await proof("41-导出拦截",drawer,impact);
  await revision(123456780,"班次定义包含上班时间、下班时间、允许迟到分钟数、允许早退分钟数、是否跨天、休息时长六项参数。跨日时需回查次日的记录。","人资 · 班次日期归属");
  assert.match(await advice.innerText(),/跨日归属/);
  await proof("42-人资多页建议",drawer,advice);
  await click("下一组");
  await click("定位接口用例编号 987654325");
  assert.equal(await impact.locator("input:checked").count(),0);
  await page.goto(base+"/reports?project_id=101");
  await click("变更回归");
  await page.getByRole("tab",{name:"变更选例"}).click();
  await impact.getByLabel("需求编号").fill("2");
  await click("分析影响");await click("生成回归建议");
  await advice.getByText(/没有已关联的检查/).waitFor();
  await proof("43-缺口无证据",drawer,impact);
  assert.deepEqual(errors,[]);
  console.log("PASS 105 · 版本、接口定义、失败后再通过、无证据、不自动选择、分页定位、脱敏下载及过期拦截");
}
