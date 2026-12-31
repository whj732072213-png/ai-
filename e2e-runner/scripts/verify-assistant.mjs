// Run via scripts/verify-change-review.py --assistant. The fixture is disposable.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const port = Number(process.argv[2]);
const pid = Number(process.env.ATP_DELIVERY_PROJECT);
const rid = Number(process.env.ATP_DELIVERY_REQUIREMENT);
assert(Number.isInteger(port) && port > 1024 && port !== 8000 && pid > 102 && rid > 123456781);
const base = "http://127.0.0.1:" + port;
const browser = await chromium.launch();
const page = await browser.newPage({viewport:{width:1440,height:940}});
const errors = [], writes = [], reads = [];
page.on("pageerror", error => errors.push(error.message));
page.on("response", response => { if (response.status() >= 400) errors.push([response.status(),new URL(response.url()).pathname]); });
await page.route("**/*", route => {
  const req = route.request();
  if (new URL(req.url()).origin === base && req.method() === "GET") {
    reads.push(new URL(req.url()).pathname);
    return route.continue();
  }
  const url = new URL(req.url());
  if (url.origin === base && req.method() === "POST"
      && ["/api/testpoints/bulk-review","/api/testcases/bulk-review"].includes(url.pathname)
      && req.postDataJSON()?.dry_run === true) {
    return route.continue();
  }
  if (url.origin === base && url.pathname === "/api/testcases/bulk-review" && req.method() === "POST"
      && req.postDataJSON().action === "approve" && JSON.stringify(req.postDataJSON().ids) === "[81]") {
    writes.push("fixture-case-81");
    return route.continue();
  }
  if (url.origin === base && (
    (req.method() === "PUT" && url.pathname === "/api/requirements/preparation/" + rid)
    || (req.method() === "PATCH" && /^\/api\/clarifications\/\d+$/.test(url.pathname))
  )) {
    writes.push(req.method() === "PUT" ? "note" : req.postDataJSON().status);
    return route.continue();
  }
  errors.push("unexpected request");
  return route.abort();
});
page.setDefaultTimeout(7000);
const list = page.locator(".asset-table .el-table__body tr:visible");
const drawer = page.locator(".review-drawer:visible");
const title = drawer.locator(".record-header");
const open = async url => page.goto(base + url, {waitUntil:"networkidle"});
const project = "/requirements?project_id=" + pid;
const scoped = () => assert.equal(new URL(page.url()).searchParams.get("project_id"), String(pid));
try {
  // New drafts are visible from the normal entry. Existing work queues keep review priority.
  await open("/requirements");
  assert.match(await list.first().innerText(), /提交入职申请后通知审核人/);
  await list.first().locator(".el-checkbox").first().click();
  const priority = page.getByText("复核优先", {exact:true});
  await priority.click();
  await list.first().getByText("核对计费口径", {exact:true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get("sort"),"review");
  assert.equal(await list.locator("input:checked").count(),0);
  await page.reload({waitUntil:"networkidle"});
  assert.match(await list.first().innerText(), /核对计费口径/);
  await page.locator(".el-pagination .btn-next").last().click();
  // 默认未审范围包含 25 条待核对、1 条送审需求和 1 条普通草稿。末页须保留草稿。
  await list.filter({hasText:"新增加价规则"}).first().waitFor();
  assert.equal(await list.count(),7);
  assert.equal(await list.filter({hasText:"核对计费口径"}).count(),5);
  assert.equal(await list.filter({hasText:"提交入职申请后通知审核人"}).count(),1);
  await page.getByText("最新录入", {exact:true}).click();
  await list.first().getByText("提交入职申请后通知审核人", {exact:true}).waitFor();
  assert.equal(await list.count(),20);
  await list.first().locator(".row-project").click();
  await page.waitForURL(url=>url.searchParams.get("project_id")===String(pid));
  await list.first().locator(".asset-name").waitFor();
  assert.equal(await list.count(),1);
  // A slow reply for the project we just left must not replace the new document list.
  await open("/requirements");
  let hold, release;
  const started = new Promise(resolve => { hold = resolve; });
  const gate = new Promise(resolve => { release = resolve; });
  const docsPath = "/api/projects/" + pid + "/documents";
  await page.route("**" + docsPath, async route => {
    const response = await route.fetch();
    hold();
    await gate;
    await route.fulfill({response});
  }, {times:1});
  const delayed = page.waitForResponse(r => new URL(r.url()).pathname === docsPath);
  try {
    await list.first().locator(".row-project").click();
    await Promise.race([started, delayed.then(()=>assert.fail("document request was not delayed"))]);
    await page.locator(".scope-select").first().click();
    await page.getByRole("option", {name:"合成演练 · 合同计费",exact:true}).click();
    await list.first().getByText("核对计费口径", {exact:true}).waitFor();
  } finally {
    release();
  }
  await (await delayed).finished();
  await page.getByRole("button",{name:"文档分析与更多筛选",exact:true}).click();
  await page.locator(".scope-select").nth(1).click();
  const docs = page.getByRole("listbox").filter({has:page.getByRole("option", {name:"结算需求",exact:true})});
  await docs.waitFor();
  assert.deepEqual((await docs.getByRole("option").allTextContents()).sort(), ["计费接口旧版","计费接口新版","结算需求"].sort());
  await page.setViewportSize({width:901,height:930});
  for (const route of ["/requirements", project, "/testcases?project_id="+pid, "/testpoints?project_id="+pid]) {
    await open(route);
    const visible = await list.first().evaluate(row => {
      const right = row.closest(".el-table").getBoundingClientRect().right;
      return [...row.cells].every(cell => cell.getBoundingClientRect().right <= right+1)
        && [...row.querySelectorAll("button,a")].every(item=>item.getBoundingClientRect().right <= right+1);
    });
    assert(visible,route+" has controls or status fields covered at 901px");
  }
  await page.setViewportSize({width:1440,height:940});
  await open("/requirements?review_status=needs_review&stale=0&project_id=0");
  assert.match(await list.first().innerText(), /核对计费口径/);
  const filters=page.locator(".asset-filters");
  const reviewTools=filters.getByRole("button",{name:"文档分析与更多筛选",exact:true});
  const analysis=filters.getByRole("button",{name:"AI 分析文档",exact:true});
  const pendingUrl=page.url();
  assert(await reviewTools.isVisible(),"从工作台进入时应收起无关分析工具");
  assert(await filters.getByText("生效中",{exact:true}).isVisible());
  assert(await filters.getByText("仅看待复核",{exact:true}).isVisible());
  assert.equal(await analysis.count(),0);
  await page.setViewportSize({width:320,height:844});
  await reviewTools.click();
  assert(await analysis.isDisabled());
  await filters.getByRole("button",{name:"收起文档分析与筛选"}).click();
  assert(await filters.getByText("生效中",{exact:true}).isVisible());
  assert(await filters.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  assert.equal(page.url(),pendingUrl);
  await open("/requirements?stale=1&project_id=0");
  assert(await filters.getByText("仅已失效",{exact:true}).isVisible());
  assert(await reviewTools.isVisible());
  assert.equal(await analysis.count(),0);
  await page.setViewportSize({width:1440,height:940});
  await open(project);
  assert.equal(await list.count(),1);
  assert.equal(await priority.count(),0);
  await open("/testcases?project_id=101&test_point_id=10");
  assert.equal(await list.count(), 6);
  assert.equal(new URL(page.url()).searchParams.get("test_point_id"), "10");
  await open("/testcases?project_id=101&test_point_id=1999999999");
  assert.equal(await list.count(), 0);
  assert.equal(new URL(page.url()).searchParams.get("test_point_id"), "1999999999");
  await page.getByText(/来源不可用 · 编号 1999999999/).waitFor();
  await open("/testcases?project_id=102&test_point_id=10");
  await page.getByText(/当前项目无此测试点 · 编号 10/).waitFor();
  assert.equal(await list.count(), 0);
  await open("/requirements?project_id=" + pid + "&requirement_id=9007199254740993");
  assert.equal(await drawer.count(), 0);
  assert.equal(new URL(page.url()).searchParams.has("requirement_id"), false);
  for (const link of [
    "/testpoints?project_id=101&requirement_ids=123456780,invalid",
    "/testcases?project_id=101&test_point_id=9007199254740993",
    "/testcases?project_id=101&test_point_id=10&test_point_id=11",
    "/testcases?project_id=101&requirement_id=1e2",
  ]) {
    const start = reads.length;
    await open(link);
    await page.getByText(/来源编号不完整/).waitFor();
    assert.equal(await list.count(), 0);
    assert(!reads.slice(start).some(url => ["/api/testcases","/api/testpoints"].includes(url)));
  }
  await page.getByRole("link", {name:"清除筛选，查看当前项目"}).click();
  await page.waitForURL(/\/testcases\?project_id=101$/);
  await page.locator(".asset-table").waitFor();
  await open("/testpoints?project_id=0&requirement_id=123456780");
  assert.equal(await list.count(), 1);
  await page.locator(".el-tag").filter({hasText:"仅需求编号 123456780"}).locator(".el-tag__close").last().click();
  await page.waitForURL(url => !url.searchParams.has("requirement_id") && !url.searchParams.has("requirement_ids"));
  await open("/testpoints?project_id=101&requirement_ids=123456780");
  assert.equal(await list.count(), 1);
  assert.match(await list.innerText(), /编号 10/);
  await open("/requirements?project_id=102&requirement_id=" + rid);
  await drawer.getByText(/不在所选项目/).waitFor();
  assert.equal(await title.count(), 0);
  // Only dry runs may leave the browser. A blocked batch cannot ask to approve zero records.
  for (const area of ["testpoints","testcases"]) {
    await open("/" + area + "?project_id=" + pid);
    await list.first().locator(".el-checkbox").first().click();
    await page.getByRole("button",{name:"批量通过",exact:true}).click();
    const modal = page.locator(".el-message-box:visible");
    await modal.waitFor();
    assert.match(await modal.innerText(), /待核对来源或预期 1 条/);
    assert(!/跳过失效 1 条|确认继续/.test(await modal.innerText()));
    await modal.getByRole("button",{name:"知道了",exact:true}).click();
    await modal.waitFor({state:"hidden"});
  }
  for (const width of [1440, 390, 320]) {
    await page.setViewportSize({width,height:900});
    await open(project);
    assert.equal(await list.count(), 1);
    if (width <= 390) {
      const more = page.getByRole("button",{name:"文档分析与更多筛选"});
      await more.click();
      await page.getByRole("button",{name:"AI 分析文档"}).waitFor();
      await page.getByRole("button",{name:"收起文档分析与筛选"}).click();
    }
    await list.locator(".asset-name").click();
    await title.getByText(/作为审核人/).waitFor();
    assert.equal(new URL(page.url()).searchParams.get("requirement_id"), String(rid));
    if (width === 1440) {
      await page.reload({waitUntil:"networkidle"});
      await title.getByText(/作为审核人/).waitFor();
      await drawer.locator(".el-drawer__close-btn").click();
      await page.waitForURL(url => !url.searchParams.has("requirement_id"));
      await drawer.waitFor({state:"hidden"});
      await list.locator(".asset-name").click();
      await title.getByText(/作为审核人/).waitFor();
    }
    await drawer.getByRole("button",{name:"打开准备单"}).click();
    const prep = page.locator(".prep-drawer:visible");
    await prep.getByText(/作为审核人/).waitFor();
    await prep.getByRole("button",{name:/查看用例/}).click();
    await page.waitForURL(/testcases/);
    await list.locator(".asset-name").click();
    await drawer.locator(".case-plan").getByText("核对通知记录").waitFor();
    assert.match(await drawer.innerText(), /来源需求待复核/);
    assert(!/核验策略已变化/.test(await drawer.innerText()));
    assert(await drawer.getByRole("button",{name:"通过并锁定",exact:true}).isDisabled());
    assert(new URL(page.url()).searchParams.get("case_id"));
    assert(!/assistant_|#\d/.test(await drawer.innerText()));
    assert.equal(await drawer.locator(".asset-origin").count(), 2);
    assert(await drawer.locator(".el-drawer__body").evaluate(el => el.scrollWidth <= el.clientWidth + 2));
    await drawer.locator(".asset-origin").filter({hasText:"自动通知"}).click();
    await page.waitForURL(/testpoints/);
    await drawer.getByRole("button",{name:/查看关联用例/}).waitFor();
    assert.match(await drawer.innerText(), /来源需求待复核/);
    assert(!/核验策略已变化/.test(await drawer.innerText()));
    assert(await drawer.getByRole("button",{name:"通过并锁定",exact:true}).isDisabled());
    scoped();
    await drawer.getByRole("button",{name:"编辑",exact:true}).click();
    const edit = page.getByRole("dialog",{name:"编辑测试点"});
    await edit.waitFor();
    assert.equal(await edit.getByLabel("复核原因").inputValue(),"编码助手已提交，等待人工复核");
    assert(await edit.evaluate(el => el.scrollWidth <= el.clientWidth+1));
    await edit.getByRole("button",{name:"取消",exact:true}).click();
    await edit.waitFor({state:"hidden"});
    await drawer.locator(".asset-origin").click();
    await page.waitForURL(/requirements/);
    await title.getByText(/作为审核人/).waitFor();
    scoped();
    assert.equal(new URL(page.url()).searchParams.get("requirement_id"), String(rid));
  }
  // A note is not a business decision. Both decisions are explicit, on this fixture only.
  assert.deepEqual(writes, []);
  await drawer.getByRole("button", {name:"打开准备单"}).click();
  const form = page.locator(".prep-drawer:visible");
  const jump = form.getByRole("button", {name:"核对答复与待办"});
  await form.getByLabel("答复 1", {exact:true}).fill("演练答复，待产品确认");
  assert(await jump.isDisabled());
  await form.getByRole("button", {name:"保存修改"}).click();
  await form.getByText(/准备单第 2 版/).waitFor();
  await jump.click();
  const notes = drawer.locator(".linked-questions");
  await notes.getByText(/演练答复，待产品确认/).waitFor();
  assert.deepEqual(writes, ["note"]);
  await form.waitFor({state:"hidden"});
  assert(await notes.evaluate(el => el.getBoundingClientRect().top < innerHeight));
  await notes.getByRole("button", {name:"已解决"}).click();
  await notes.getByRole("button", {name:"重新打开"}).click();
  await notes.getByRole("button", {name:"已解决"}).waitFor();
  assert.deepEqual(writes, ["note","resolved","open"]);
  await open("/testcases?project_id=101&requirement_id=1&status=needs_review");
  assert.equal(await list.count(), 2);
  for (let i=0; i<2; i++) await list.nth(i).locator(".el-checkbox").first().click();
  await page.getByRole("button",{name:"批量通过", exact:true}).click();
  const mix = page.locator(".el-message-box:visible");
  await mix.waitFor();
  assert.match(await mix.innerText(), /本次通过 1 条，跳过 1 条/);
  assert.match(await mix.locator("ol").innerText(), /同名核对样例 · 编号 81/);
  assert(!/编号 82/.test(await mix.innerText()));
  assert(await mix.evaluate(el => el.scrollWidth <= el.clientWidth+1 && el.getBoundingClientRect().right <= innerWidth));
  await mix.getByRole("button",{name:"确认通过",exact:true}).click();
  await list.getByText(/编号 81/).waitFor({state:"hidden"});
  await list.getByText(/编号 82/).waitFor();
  for (const [id,status] of [[81,"approved"],[82,"needs_review"],[83,"rejected"]]) {
    await open("/testcases?project_id=101&requirement_id=1&case_id="+id+"&status="+status);
    const record = drawer.locator(".el-descriptions").first();
    await record.waitFor();
    const summary = await record.innerText();
    if (status==="needs_review") {
      assert.match(summary,/待复核原因.*编码助手已提交，等待人工复核/s);
    } else {
      assert.match(summary,/原复核原因/);
      assert.doesNotMatch(summary+await list.allInnerTexts(),/等待人工复核|待复核原因/);
      if (status==="rejected") {
        const design=await drawer.locator(".case-plan").innerText();
        assert.match(design,/送审时为风险假设.*送审问题.*假设涉及哪个渠道/s);
        assert.doesNotMatch(design,/需确认|待确认预期/);
      }
    }
  }
  assert.deepEqual(writes, ["note","resolved","open","fixture-case-81"]);
  assert.deepEqual(errors, [[404, "/api/testpoints/1999999999"]]);
  console.log("PASS assistant review, mobile, duplicate titles, project boundary, deep links past 500, scoped batch");
} finally {
  await browser.close();
}
