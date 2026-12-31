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
page.on("response", r=>{if(r.status()>=400) errors.push(r.status()+" "+r.url());});
await page.route("**/*", route=>new URL(route.request().url()).origin===base ? route.continue() : route.abort());
const sheet=page.locator(".ws");
const impact=page.locator(".regression-impact");
const button=name=>page.getByRole("button",{name,exact:true});
const click=async name=>button(name).click();
const field=name=>sheet.locator("label").filter({hasText:name}).locator("input,textarea").first();
const proof=async name=>{
  if (!process.env.ATP_SCREENSHOTS) return;
  await mkdir(process.env.ATP_SCREENSHOTS,{recursive:true});
  await page.waitForTimeout(350);
  await page.locator(".change-drawer").screenshot({path:process.env.ATP_SCREENSHOTS+"/"+name+".png"});
};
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
async function layout(target) {
  for(const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:1000});
    await page.waitForTimeout(150);
    for (const element of [target,page.locator(".change-drawer .el-drawer__body")]) {
      const overflow=await element.evaluate(el=>el.scrollWidth-el.clientWidth);
      assert(overflow<=1,"overflow at "+width+": "+overflow);
    }
  }
}
try {
  await open(101);
  await click("试填合同示例");
  await page.waitForTimeout(250);
  await proof("draft");
  const note=await download("导出准备单");
  assert(note.includes("未执行") && note.includes("结算预览"));
  assert(await button("保存并锁定范围").isDisabled());
  for(const [key,value] of [["构建号","RC-12"],["测试环境","隔离环境 A"],["负责人","测试甲"]]) await field(key).fill(value);
  await layout(sheet);
  await click("保存并锁定范围");
  await sheet.getByText("人工通过 0/3").waitFor();
  await append(1,"人工通过","重新打开，甲显示四月","合同-A1");
  await append(2,"人工通过","乙保持五月","合同-A2");
  await sheet.getByText("人工通过 2/3").waitFor();
  await sheet.getByText("未验证 1").waitFor();
  const preview=sheet.locator("article").nth(2);
  assert.equal(await preview.locator(".evidence").count(),0);
  const reason="隔离结算预览暂时不可用\n"+"T".repeat(900);
  await append(3,"受阻",reason,"合同-B1");
  await sheet.locator(".metrics").getByText("未验证 1").waitFor();
  await preview.getByText(/查看实际情况/).click();
  assert.equal(await preview.locator("details p").textContent(),reason);
  await layout(sheet);
  assert.match(await preview.innerText(),/最近受阻 · 合同-B1.*隔离结算预览暂时不可用/s);
  await append(3,"失败","甲仍从三月计费","合同-A3");
  assert.equal(await preview.locator(".evidence").count(),1);
  assert.doesNotMatch(await preview.innerText(),/合同-B1/);
  await append(3,"人工通过","重试时才从四月计费","合同-A4");
  await append(null,"已清理","恢复并核对了两个险种","清理-A5");
  await open(101);
  await sheet.locator(".list-row").click();
  await sheet.locator(".metrics").getByText("待复核 1").waitFor();
  await sheet.locator(".metrics").getByText("已清理").waitFor();
  await layout(sheet);
  assert.match(await preview.innerText(),/复测待复核.*首次失败 · 合同-A3.*复测通过 · 合同-A4/s);
  await proof("worksheet");
  const record=await download("导出记录");
  for (const item of ["人工通过 2/3","合同-A3","合同-A4","合同-B1","首次失败 · 合同-A3","复测通过 · 合同-A4","清理-A5","待复核 1"]) assert(record.includes(item));
  await click("复用到新版");
  for (const key of ["构建号","测试环境","负责人"]) assert.equal(await field(key).inputValue(),"");
  assert.match(await field("可观察预期 1").inputValue(),/4 月/);
  assert(await button("保存并锁定范围").isDisabled());
  await click("返回清单");
  await click("放弃修改");
  await open(102);
  await sheet.getByText("本项目核验单 · 0 份").waitFor();
  console.log("PASS manual records, 2/3, failure + retry, cleanup, persisted, export, reuse, project isolation");
  await page.goto(base+"/reports?project_id=101");
  const search=page.getByLabel("搜索需求标题或编号");
  await search.fill("班次调整");
  await page.getByRole("button",{name:"为需求编号 123456780「班次调整」选例"}).waitFor();
  assert.equal(await page.locator(".req-title").count(),2);
  await search.fill("123456780");
  await click("为需求编号 123456780「班次调整」选例");
  await impact.locator(".overview").waitFor();
  assert.equal(await impact.locator("article").count(),6);
  await click("调整范围");
  await impact.getByLabel("按标题添加需求").click();
  await page.getByRole("option",{name:/班次调整.*123456781/}).click();
  await click("分析影响");
  await impact.locator(".overview").waitFor();
  assert.match(await impact.locator(".overview").innerText(),/候选 12 项/);
  assert.equal(await impact.locator("article").count(),10);
  const first=impact.locator("article").first();
  assert.match(await first.locator(".headline a").getAttribute("href"),/case_id=987654320/);
  await impact.getByLabel("选择接口用例编号 987654320").check();
  await impact.getByRole("button",{name:"下一页",exact:true}).click();
  await impact.getByLabel("选择接口用例编号 987654331").check();
  await impact.getByLabel("只看已勾选").check();
  assert.equal(await impact.locator("article").count(),2);
  await impact.getByLabel("筛选关联需求").click();
  await page.getByRole("option",{name:/班次调整.*123456781/}).click();
  assert.equal(await impact.locator("article").count(),1);
  assert.match(await first.locator(".metadata a").getAttribute("href"),/requirement_id=123456781/);
  assert.match(await first.locator(".headline a").getAttribute("href"),/case_id=987654331/);
  await layout(impact);
  await impact.evaluate(el=>el.closest(".el-drawer__body").scrollTo(0,0));
  await proof("linked");
  const multi=JSON.parse(await download("导出 JSON"));
  assert.deepEqual(multi.selected_case_ids,[987654320,987654331]);
  assert.equal(multi.candidates.length,12);
  await click("另有 1 项在筛选外，查看已选");
  assert.equal(await impact.locator("article").count(),2);
  await click("调整范围");
  await impact.getByLabel("需求编号",{exact:true}).fill("1");
  assert.equal(await impact.locator("article").count(),0);
  assert.equal(await button("带选例去接口回归").count(),0);
  console.log("PASS duplicate names, linked titles, long IDs, 2-page selection, filtered export and reset");
  await page.goto(base+"/reports?project_id=101");
  await search.fill("#1");
  await click("为需求编号 1「查询结算余额」选例");
  assert.equal(await page.locator(".req-title").count(),1);
  await impact.locator(".overview").waitFor();
  assert.match(await impact.locator(".source-title a").getAttribute("href"),/requirement_id=1/);
  assert.equal(await impact.getByLabel("需求编号",{exact:true}).isVisible(),false);
  assert.doesNotMatch(await impact.innerText(),/#\d/);
  assert.equal(await impact.getByLabel("接口方法与路径").isVisible(),false);
  assert.equal(await impact.locator("input:checked").count(),0);
  await impact.getByLabel("筛选候选").fill("人工核对");
  assert.equal(await impact.locator("article").count(),1);
  await impact.getByLabel("筛选候选").fill("");
  await impact.getByLabel("只看可交接").check();
  assert.equal(await impact.locator("article").count(),1);
  await impact.getByLabel("只看可交接").uncheck();
  await proof("quick");
  await click("调整范围");
  await impact.getByText(/^按接口、文档差异或源码查找/).click();
  await impact.getByText(/最新扫描/).waitFor();
  await impact.getByLabel("需求编号").fill("1");
  await impact.getByLabel("接口方法与路径").fill("GET /credits");
  await impact.getByLabel("相对源码路径").fill("src/credits.ts\nsrc/unknown.ts");
  for(const [fieldName,name] of [["变更前接口文档","计费接口旧版"],["变更后接口文档","计费接口新版"]]){
    await impact.getByLabel(fieldName).click();
    await page.getByRole("listbox",{name:fieldName}).getByRole("option",{name:new RegExp(name)}).click();
  }
  await click("分析影响");
  await impact.locator(".overview").waitFor();
  await layout(impact);
  const api=impact.locator('[data-candidate="api-1"]');
  await api.getByLabel("选择接口用例编号 1").check();
  assert.equal(await impact.locator('[data-candidate="api-2"]').getByLabel(/选择接口/).count(),0);
  await impact.locator('[data-candidate="functional-3"]').getByLabel(/引用/).check();
  await impact.evaluate(el=>el.closest(".el-drawer__body").scrollTo(0,0));
  await proof("impact");
  const data=JSON.parse(await download("导出 JSON"));
  assert.deepEqual(data.selected_case_ids,[1]);
  assert(!data.executed && !data.release_authorized && data.selection_verified);
  assert(data.gaps.length && data.changes.length && data.candidates.length>=3);
  const md=await download("导出 Markdown");
  for(const doc of [JSON.stringify(data),md]) assert(!doc.includes("never-export-this"));
  await click("起草核验单");
  await field("可观察预期 1").waitFor();
  assert.equal(await field("可观察预期 1").inputValue(),"");
  assert.match(await field("行为 1").inputValue(),/3/);
  await sheet.getByText("人工核对预览",{exact:true}).waitFor();
  await click("采用标题");
  assert.match(await field("行为 1").inputValue(),/人工核对预览/);
  await page.getByRole("tab",{name:"变更选例"}).click();
  await click("带选例去接口回归");
  await click("放弃修改");
  await page.waitForURL(/\/executions\?.*selection_ref=/);
  await page.getByText("精确选择 1 条").waitFor();
  assert.equal(await page.locator(".selection-ids p").textContent(),"1");
  await page.setViewportSize({width:390,height:844});
  await page.goto(base+"/reports?project_id=101");
  await click("为需求编号 2「新增加价规则」选例");
  await impact.getByText(/候选 0 项/).waitFor();
  await click("为这条需求起草核验单");
  assert.match(await field("本次变更").inputValue(),/需求编号 2/);
  assert.equal(await field("可观察预期 1").inputValue(),"");
  await field("行为 1").fill("核对加价前后的合计");
  const early=await download("导出准备单");
  assert(early.includes("需求编号 2") && early.includes("预期待确认") && !early.includes("结算余额"));
  assert.deepEqual(errors,[]);
  console.log("PASS impact, selected #1 only, draft, handoff, both exports, responsive widths 320/390/768/1440");
} catch (e) {
  console.error(errors, (await page.locator("body").innerText()).slice(-950));
  await proof("error");
  throw e;
} finally {
  await browser.close();
}
