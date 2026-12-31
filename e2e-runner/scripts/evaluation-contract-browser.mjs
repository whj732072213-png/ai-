// A2-3A 评测中心核心接口浏览器交互回归（Playwright；只对隔离临时环境运行）。
//
// 覆盖（用户要求的最低核心流程 + 语义保护）：
// 1) 任务列表：主任务（已完成）/失败任务/待执行任务可见，状态与操作正确；
// 2) 报告：完成任务质量结论「发现问题样本」而非通过；失败任务「评测执行失败」「执行失败不等于质量良好」；
//    匹配候选/实际评测/样本构成/复测入口可见；
// 3) 样本详情：被检查的产出快照、当时的检查依据（需求/文档原文摘录）、规则结果、人工复核区；
// 4) 人工复核：确认有问题+备注+保存 → toast「复核已保存，正式资产未改变」→ 列表回显 → 刷新后仍持久化；
// 5) 历史复核复用：另一任务同对象显示 prior_review 且预填，不自动批准/不串写。
//
// 运行：由 scripts/verify-evaluation-browser-regression.py 启动临时后端并传入参数；
// 也可手动：node scripts/evaluation-contract-browser.mjs <BASE> <OUT> <PROJECT_ID> <MAIN_RUN_ID> <HISTORY_RUN_ID>
// 使用真实后端与真实临时数据库；不 mock 业务接口；不调用真实 LLM（judge 关闭）。
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const BASE = process.argv[2];
const OUT = process.argv[3];
const PROJECT_ID = Number(process.argv[4]);
const MAIN_RUN_ID = Number(process.argv[5]);
const HISTORY_RUN_ID = Number(process.argv[6]);
if (!BASE || !OUT || !PROJECT_ID || !MAIN_RUN_ID || !HISTORY_RUN_ID) {
  console.error("参数错误：node evaluation-contract-browser.mjs <BASE> <OUT> <PROJECT_ID> <MAIN_RUN_ID> <HISTORY_RUN_ID>");
  process.exit(2);
}
mkdirSync(OUT, { recursive: true });

const MAIN_NAME = "A2-3A 浏览器回归任务";
const HISTORY_NAME = "A2-3A 浏览器回归-历史复核";
const FAILED_NAME = "A2-3A 浏览器回归-执行失败";
const PENDING_NAME = "A2-3A 浏览器回归-待执行";
const NOTE = "浏览器回归：缺少预期结果，确认问题";
const checks = [];
const screenshots = [];
const consoleErrors = [];
const pageErrors = [];
let step = 0;
let browser;
let page;

function check(label, condition, detail = "") {
  const ok = Boolean(condition);
  checks.push({ label, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}: ${label}${detail ? `（${detail}）` : ""}`);
  return ok;
}

async function expectText(locator, expected, label) {
  await locator.waitFor({ state: "visible", timeout: 20000 });
  const text = (await locator.innerText()).replace(/\s+/g, " ");
  return check(label, text.includes(expected), `应包含「${expected}」`);
}

async function expectNoText(locator, unexpected, label) {
  const text = (await locator.innerText()).replace(/\s+/g, " ");
  return check(label, !text.includes(unexpected), `不应包含「${unexpected}」`);
}

async function shot(name) {
  step += 1;
  const file = `${String(step).padStart(2, "0")}-${name}.png`;
  await page.evaluate(async () => {
    await document.fonts.ready;
    await Promise.allSettled(document.getAnimations().filter(a => a.effect?.getTiming().iterations === 1).map(a => a.finished));
  });
  await page.screenshot({ path: `${OUT}/${file}`, fullPage: false });
  screenshots.push(file);
  return file;
}

async function rowByName(name) {
  const row = page.locator("article.record:visible, .eval-list .el-table__row:visible").filter({ hasText: name }).first();
  await row.waitFor({ state: "visible", timeout: 20000 });
  return row;
}

async function rowStatus(row) {
  // 独立读取状态列标签，避免仅靠行文本被任务名中的“失败/待执行/已完成”字样误满足。
  const tag = row.locator(".el-tag").first();
  await tag.waitFor({ state: "visible", timeout: 10000 });
  return (await tag.innerText()).trim();
}

async function openTaskReport(name) {
  const row = await rowByName(name);
  const text = (await row.innerText()).replace(/\s+/g, " ");
  await row.getByRole("button", { name: "查看报告" }).click();
  await page.locator(".report-summary:visible").getByText("自动检查 · ", { exact: false }).first().waitFor({ state: "visible", timeout: 20000 });
  return { row, text };
}

async function openFailedSampleDrawer() {
  const row = page.locator(".el-table__row:visible").filter({ hasText: "缺少预期结果" }).first();
  await row.waitFor({ state: "visible", timeout: 20000 });
  await row.getByRole("button", { name: "详情" }).click();
  await page.getByText("被检查的产出快照", { exact: true }).waitFor({ state: "visible", timeout: 20000 });
  const drawer = page.locator(".el-drawer:visible").filter({ hasText: "查看证据与人工复核" }).first();
  await drawer.waitFor({ state: "visible", timeout: 20000 });
  // 测量前等候抽屉入场结束。可见状态本身不保证位置已经稳定。
  await drawer.evaluate(async el => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    await Promise.allSettled(el.getAnimations().filter(a => a.effect?.getTiming().iterations === 1).map(a => a.finished));
  });
  const ruleDetails = drawer.locator("details").filter({hasText:"查看逐项检查结果"}).first();
  if (!(await ruleDetails.evaluate(node => node.open))) await ruleDetails.locator("summary").click();
  await ruleDetails.getByText("预期结果可验证性", {exact:true}).first().waitFor({state:"visible"});
  return drawer;
}

async function closeDrawer(drawer) {
  await drawer.locator(".el-drawer__close-btn").click();
  await drawer.waitFor({ state: "hidden", timeout: 10000 });
  await page.locator(".el-overlay:visible").first().waitFor({ state: "hidden", timeout: 10000 });
}

try {
  browser = await chromium.launch({ channel: "chromium", headless: true });
  page = await browser.newPage({ viewport: { width: 1500, height: 980 } });
  page.on("console", (message) => {
    if (message.type() !== "error") return;
    const text = message.text();
    if (text.includes("favicon")) return;
    consoleErrors.push(text);
  });
  page.on("pageerror", (error) => pageErrors.push(String(error)));

  // ------------------------------------------------------------------ 1) 任务列表
  await page.goto(`${BASE}/evaluations?project_id=${PROJECT_ID}&tab=tasks`, { waitUntil: "networkidle" });
  const mainRow = await rowByName(MAIN_NAME);
  const mainRowText = (await mainRow.innerText()).replace(/\s+/g, " ");
  check("任务列表：主任务行可见", true);
  const mainStatus = await rowStatus(mainRow);
  check("任务列表：已完成状态标签", mainStatus === "已完成", `实际标签「${mainStatus}」`);
  check("任务列表：已完成任务提供「查看报告」", mainRowText.includes("查看报告"));
  const failedRowForList = await rowByName(FAILED_NAME);
  const failedRowText = (await failedRowForList.innerText()).replace(/\s+/g, " ");
  const failedStatus = await rowStatus(failedRowForList);
  check("任务列表：失败任务状态标签为「失败」", failedStatus === "失败", `实际标签「${failedStatus}」`);
  check("任务列表：失败任务提供「查看报告」", failedRowText.includes("查看报告"));
  const pendingRow = await rowByName(PENDING_NAME);
  const pendingRowText = (await pendingRow.innerText()).replace(/\s+/g, " ");
  const pendingStatus = await rowStatus(pendingRow);
  check(
    "任务列表：待执行任务状态标签为「待执行」且提供「执行评测」",
    pendingStatus === "待执行" && pendingRowText.includes("执行评测"),
    `实际标签「${pendingStatus}」`,
  );
  check("任务完成不使用质量通过的成功标识", await mainRow.locator(".el-tag--success").count() === 0);
  await shot("task-list");

  // ------------------------------------------------------------------ 2) 失败任务报告：执行失败≠质量良好
  await openTaskReport(FAILED_NAME);
  const failedSummary = page.locator(".report-summary:visible").first();
  await expectText(failedSummary, "自动检查 · 评测执行失败", "失败报告：质量结论为「评测执行失败」");
  await expectText(failedSummary, "执行失败不等于质量良好", "失败报告：明确「执行失败不等于质量良好」");
  await expectNoText(failedSummary, "未发现问题样本", "失败报告：不显示「未发现问题样本」");
  await shot("failed-report");
  await page.getByRole("button", { name: "返回评测记录" }).click();
  await rowByName(MAIN_NAME);

  // ------------------------------------------------------------------ 3) 主任务报告：发现问题≠通过
  await openTaskReport(MAIN_NAME);
  const reportBody = await page.locator(".eval-page").innerText();
  const reportSummary = page.locator(".report-summary:visible").first();
  const reportSummaryText = (await reportSummary.innerText()).replace(/\s+/g, " ");
  check("报告：质量结论为「发现问题样本」", reportSummaryText.includes("自动检查 · 发现问题样本"), reportSummaryText.slice(0, 160));
  check("报告：样本构成为失败1/待复核1/通过1", reportSummaryText.includes("失败 1 条、待复核 1 条、通过 1 条"), reportSummaryText.slice(0, 220));
  check("报告：不把「已完成」当质量通过（无「未发现问题样本」）", !reportSummaryText.includes("未发现问题样本"));
  check("报告：无「评测通过」类质量肯定文案", !reportBody.includes("评测通过"));
  check("报告：计划和实际均为三条", /计划检查\s*3/.test(reportSummaryText) && /实际评测\s*3/.test(reportSummaryText));
  check("报告：展示复测入口", reportBody.includes("用当前产出复测"));
  check("报告：展示样本与人工复核区", reportBody.includes("人工复核") && reportBody.includes("全部样本") && reportBody.includes("开始复核 2 条"));
  await shot("report");

  // ------------------------------------------------------------------ 4) 样本详情
  let drawer = await openFailedSampleDrawer();
  const drawerText = (await drawer.innerText()).replace(/\s+/g, " ");
  check("样本详情：抽屉标题「查看证据与人工复核」", drawerText.includes("查看证据与人工复核"));
  check("样本详情：被检查的产出快照", drawerText.includes("被检查的产出快照"));
  check("样本详情：当时的检查依据", drawerText.includes("当时的检查依据"));
  check("样本详情：冻结的需求/文档证据", drawerText.includes("员工入职审批") && drawerText.includes("评测依据.md") && drawerText.includes("原文摘录，非全文"), "需求标题/文档摘录");
  check("样本详情：规则结果", drawerText.includes("查看逐项检查结果") && drawerText.includes("预期结果可验证性"));
  check("样本详情：人工复核说明明确不改正式资产", drawerText.includes("人工复核 · 只记录本次判断，不改原数据"));
  check("未选复核结论时解释保存条件", drawerText.includes("请先选择复核结论") && await drawer.getByRole("button", {name:"保存复核", exact:true}).isDisabled());
  await shot("sample-detail");

  // ------------------------------------------------------------------ 5) 人工复核并持久化
  await drawer.getByText("确认有问题", { exact: true }).click();
  const checkedRadio = drawer.locator(".el-radio.is-checked").filter({ hasText: "确认有问题" });
  check("复核：选中「确认有问题」", (await checkedRadio.count()) > 0);
  await drawer.getByPlaceholder("备注（可选）：原因与来源").fill(NOTE);
  await drawer.getByRole("button", { name: "保存复核", exact: true }).click();
  await page.locator(".el-message").filter({ hasText: "复核已保存，正式资产未改变" }).first().waitFor({ state: "visible", timeout: 20000 });
  check("复核：保存 toast 明确「复核已保存，正式资产未改变」", true);
  await shot("review-saved");
  await closeDrawer(drawer);
  const reviewedRow = page.locator(".el-table__row:visible").filter({ hasText: "缺少预期结果" }).first();
  await reviewedRow.getByText("确认问题", {exact: false}).first().waitFor({state:"visible"});
  const reviewedRowText = (await reviewedRow.innerText()).replace(/\s+/g, " ");
  check("复核：样本列表回显「确认问题」", reviewedRowText.includes("确认问题"), reviewedRowText.slice(0, 160));
  await shot("report-after-review");

  // 刷新后报告/样本上下文恢复 + 复核持久化
  await page.reload({ waitUntil: "networkidle" });
  await page.getByText("自动检查 · 发现问题样本", { exact: false }).first().waitFor({ state: "visible", timeout: 20000 });
  drawer = await openFailedSampleDrawer();
  const persistedText = (await drawer.innerText()).replace(/\s+/g, " ");
  check("复核持久化：刷新后抽屉仍显示已复核状态", persistedText.includes("确认有问题") && await drawer.getByRole("radio", {name:"确认有问题", exact:true}).isChecked());
  check("复核持久化：备注保留", (await drawer.getByPlaceholder("备注（可选）：原因与来源").inputValue()) === NOTE);
  check("复核持久化：刷新后质量结论仍为发现问题样本", (await page.locator(".report-summary:visible").first().innerText()).includes("自动检查 · 发现问题样本"));
  await shot("review-persisted");
  await closeDrawer(drawer);
  await page.getByRole("button", { name: "返回评测记录" }).click();
  await rowByName(HISTORY_NAME);

  // ------------------------------------------------------------------ 6) 历史复核复用（另一任务同对象）
  await openTaskReport(HISTORY_NAME);
  drawer = await openFailedSampleDrawer();
  const priorText = (await drawer.innerText()).replace(/\s+/g, " ");
  check(
    "历史复核：显示此前任务复核记录",
    priorText.includes(`该对象在此前评测任务 ${MAIN_RUN_ID} 已复核为「确认问题」`),
    `应引用任务 ${MAIN_RUN_ID}`,
  );
  check("历史复核：兼容时提示已预填", priorText.includes("已预填此前评测结论"), "预填提示");
  check("历史复核：预填结论为「确认有问题」", (await drawer.locator(".el-radio.is-checked").filter({ hasText: "确认有问题" }).count()) > 0);
  check("历史复核：预填备注", (await drawer.getByPlaceholder("备注（可选）：原因与来源").inputValue()) === NOTE);
  await shot("prior-review-prefill");
  await closeDrawer(drawer);

  // ------------------------------------------------------------------ 7) 收尾：待执行任务仍在且未被误执行
  await page.getByRole("button", { name: "返回评测记录" }).click();
  const pendingAgain = await rowByName(PENDING_NAME);
  const pendingAgainText = (await pendingAgain.innerText()).replace(/\s+/g, " ");
  const pendingAgainStatus = await rowStatus(pendingAgain);
  check(
    "任务列表：待执行任务未被本次回归误执行",
    pendingAgainStatus === "待执行" && pendingAgainText.includes("执行评测"),
    `实际标签「${pendingAgainStatus}」`,
  );

  // 窄屏实际查看有问题的记录，不能依靠横向滚动或页面别处的同名文本通过。
  for (const width of [320, 390]) {
    await page.setViewportSize({ width, height: 800 });
    const task = await rowByName(MAIN_NAME);
    await task.locator(".text-title").waitFor({ state:"visible",timeout:5000 });
    const visibleAcross = async locator => locator.evaluate(el => {
      const rect=el.getBoundingClientRect();
      return rect.width>0 && rect.left>=0 && rect.right<=innerWidth+1 && el.scrollWidth<=el.clientWidth+2;
    });
    check(`${width}px 任务与报告入口均在首列内`,
      await visibleAcross(task.locator(".text-title")) && await visibleAcross(task.getByRole("button", {name:"查看报告"})));
    if (width === 320) {
      // 主报告与历史报告同名样本的人工复核结论不同。只暂停请求，仍由真实后端处理。
      let resume;
      const gate = new Promise(resolve => { resume = resolve; });
      const pattern = new RegExp(`/evaluations/runs/${MAIN_RUN_ID}/samples(?:[?].*)?$`);
      let intercepted = 0;
      const paused = async route => { intercepted++; await gate; await route.continue(); };
      await page.route(pattern, paused);
      const waiting = page.waitForRequest(pattern, {timeout:10000});
      try {
        await Promise.all([openTaskReport(MAIN_NAME), waiting]);
        await page.locator(".report-summary__name:visible").filter({hasText:MAIN_NAME}).waitFor();
        const stale = page.locator(".el-table__row:visible").filter({hasText:"缺少预期结果"});
        check("更换评测报告时等待新样本期间不应显示上一份报告的旧结论",
          (await stale.count()) === 0, (await stale.allInnerTexts()).join(" ").slice(0,120));
        await shot("waiting-for-samples");
      } finally {
        const received = page.waitForResponse(pattern, {timeout:10000});
        resume();
        const response = await received;
        await page.unrouteAll({behavior:"wait"});
        check("切换报告只加载当前页一次", intercepted === 1 && response.ok(), `请求数 ${intercepted}`);
      }
    } else {
      await openTaskReport(MAIN_NAME);
    }
    const suspect = await rowByName("缺少预期结果");
    await suspect.getByText("确认问题", {exact:false}).first().waitFor({state:"visible", timeout:5000});
    const suspectText = await suspect.innerText();
    check(`${width}px 复核状态和详情按钮在同一行内可读`, suspectText.includes("确认问题") &&
      await visibleAcross(suspect.getByRole("button",{name:"详情",exact:true})), suspectText.slice(0,90));
    const detail = await openFailedSampleDrawer();
    const problem = detail.locator(".el-table__row").filter({hasText:"预期结果可验证性"}).first();
    await problem.waitFor({state:"visible"});
    const issues = problem.locator("td").last();
    const problemText = (await issues.innerText()).trim();
    check(`${width}px 规则问题可见且可读`, problemText.includes("预期结果为空") && await visibleAcross(issues), problemText);
    check(`${width}px 复核抽屉底栏可操作`, await visibleAcross(detail.getByRole("button", {name:"保存复核", exact:true})) &&
      await detail.getByRole("radio", {name:"确认有问题", exact:true}).isChecked());
    await problem.scrollIntoViewIfNeeded();
    await shot(`rule-details-${width}`);
    await closeDrawer(detail);
    await page.getByRole("button", { name:"返回评测记录" }).click();
    await rowByName(PENDING_NAME);
  }

  check("浏览器控制台无 pageerror", pageErrors.length === 0, pageErrors.join(" | "));
  check("浏览器控制台无 error 级日志", consoleErrors.length === 0, consoleErrors.slice(0, 3).join(" | "));
} catch (error) {
  checks.push({ label: "脚本异常", ok: false, detail: String(error?.stack || error) });
  console.error(`FAIL: 脚本异常：${error?.stack || error}`);
  if (page) {
    try {
      await page.screenshot({ path: `${OUT}/failure.png`, fullPage: false });
      screenshots.push("failure.png");
    } catch { /* ignore */ }
  }
} finally {
  if (browser) await browser.close().catch(() => {});
}

const failed = checks.filter((item) => !item.ok);
const result = {
  base: BASE,
  output: OUT,
  project_id: PROJECT_ID,
  main_run_id: MAIN_RUN_ID,
  history_run_id: HISTORY_RUN_ID,
  checks,
  checks_total: checks.length,
  checks_failed: failed.length,
  screenshots,
  consoleErrors,
  pageErrors,
  note: "隔离临时 DB/端口/目录；judge 关闭；真实后端与真实 UI 交互；不 mock 业务接口。",
  finishedAt: new Date().toISOString(),
};
writeFileSync(`${OUT}/result.json`, `${JSON.stringify(result, null, 2)}\n`, "utf8");
console.log(`SUMMARY: checks=${checks.length} failed=${failed.length} screenshots=${screenshots.length}`);
process.exit(failed.length === 0 ? 0 : 1);
