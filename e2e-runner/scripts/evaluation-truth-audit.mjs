// docs/plans/52 浏览器验收：评测中心结果可信度真实链路（沙箱 8100，数据由 scripts/seed-eval-audit-sandbox.py 预置）。
//
// 链路：进入评测页 → 创建任务（手动选择 3 条用例）→ 查看报告（结论/范围/样本构成断言）
// → 打开失败样本 → 确认问题+备注+耗时 → 保存 → 顺手回灌回归规则 → 刷新页面断言上下文保持
// → 失败任务报告（僵尸恢复真实失败态）→ 无问题结论 → 抽样页签可选文案。
// 断言数量/状态/提示文案/上下文；失败即 exit 1；截图输出到 OUT 目录。
import { chromium } from "playwright";
import { fileURLToPath } from "node:url";
const repoPath = (path) => fileURLToPath(new URL("../../" + path, import.meta.url));
import { mkdirSync, writeFileSync } from "node:fs";
import { assertLoopbackNonProductionTarget } from "./lib/sandbox-guard.mjs";

const BASE = process.argv[2] || "http://127.0.0.1:8100";
// N0 夜间隔离保护：该脚本会创建任务/保存复核/回灌规则，必须显式 opt-in 且仅允许 loopback 非 8000。
try {
  assertLoopbackNonProductionTarget(BASE, { label: "evaluation-truth-audit", optInEnv: "ATP_ALLOW_E2E_WRITE" });
} catch (error) {
  console.error(String(error?.message || error));
  process.exit(2);
}
const OUT = process.argv[3] || repoPath("docs/test-reports/review/20261213-evaluation-truth");
const PROJECT_NAME = process.argv[4] || "评测可信度验收";
const PROJECT_B_NAME = process.argv[5] || "评测可信度验收空";
mkdirSync(OUT, { recursive: true });

const failures = [];
const results = [];
let step = 0;

function log(msg) {
  console.log(`STEP: ${msg}`);
}
function fail(msg) {
  failures.push(msg);
  console.log(`FAIL: ${msg}`);
}
function ok(msg) {
  results.push(msg);
  console.log(`PASS: ${msg}`);
}
async function shot(name, note = "") {
  step += 1;
  const file = `${String(step).padStart(2, "0")}-${name}.png`;
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/${file}`, fullPage: false });
  results.push({ file, note });
  return file;
}
async function bodyText() {
  return page.evaluate(() => document.body.innerText);
}
async function expectText(substring, label) {
  const text = await bodyText();
  if (text.includes(substring)) ok(`${label}：「${substring}」`);
  else fail(`${label}：未找到「${substring}」`);
}
async function expectNoText(substring, label) {
  const text = await bodyText();
  if (!text.includes(substring)) ok(`${label}：无「${substring}」`);
  else fail(`${label}：不应出现「${substring}」`);
}
async function open(url) {
  await page.goto(`${BASE}${url}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(800);
}
async function clickTab(name) {
  await page.getByRole("tab", { name }).click();
  await page.waitForTimeout(700);
}
async function pickProjectInTasksTab(name = PROJECT_NAME) {
  const pane = page.getByRole("tabpanel", { includeHidden: false });
  const select = pane.locator(".toolbar").first().locator(".el-select").first();
  await select.click();
  await page.waitForTimeout(600);
  const option = page.locator(".el-select-dropdown:visible").getByText(name, { exact: true }).first();
  await option.click();
  await page.waitForTimeout(1200);
}
function visiblePane() {
  return page.getByRole("tabpanel", { includeHidden: false });
}
async function waitForCompletedRun() {
  // 只等「评测任务」可见面板里的已完成行（隐藏的概览表格不算）
  await page.waitForFunction(
    () => [...document.querySelectorAll('[role="tabpanel"] .el-table__row')]
      .filter((row) => row.offsetParent !== null)
      .some((row) => row.innerText.includes("已完成")),
    { timeout: 90000 },
  );
  await page.waitForTimeout(800);
}
async function clickFirstRunReport() {
  await visiblePane().locator(".el-table__row", { hasText: "功能用例质量评测" }).first()
    .getByRole("button", { name: "查看报告", exact: true }).click();
  await page.waitForTimeout(1200);
}
async function createManualRun(caseNames, label, projectName = PROJECT_NAME) {
  log("  - 切到评测任务页签");
  await clickTab("评测任务");
  log("  - 选择验收项目");
  await pickProjectInTasksTab(projectName);
  log("  - 点创建评测任务");
  await page.getByRole("button", { name: "创建评测任务", exact: true }).click();
  await page.waitForTimeout(500);
  const dialog = page.locator(".el-dialog:visible").first();
  log("  - 切来源=手动选择用例");
  await dialog.getByText("手动选择用例", { exact: true }).click();
  await page.waitForTimeout(600);
  log("  - 展开用例多选");
  await dialog.locator(".el-select").nth(1).click();
  await page.waitForTimeout(600);
  for (const caseName of caseNames) {
    log(`  - 选择用例「${caseName}」`);
    const item = page.locator('.el-select-dropdown:visible li.el-select-dropdown__item', { hasText: caseName }).first();
    await item.click();
    await page.waitForTimeout(250);
  }
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);
  await shot(label, "创建任务弹窗（手动选择用例 + 样本上限默认 200）");
  log("  - 创建并执行");
  const rowName = (row) => (row.innerText.split(/\n+/).find((line) => line.includes("功能用例质量评测")) || "");
  const prevFirstName = await visiblePane().locator(".el-table__row").first()
    .evaluate(rowName).catch(() => "");
  await dialog.getByRole("button", { name: "创建并执行", exact: true }).click();
  await page.waitForTimeout(1200);
  // 等「评测任务」面板第一行变为新任务且已完成（名称与创建前不同，避免命中旧任务行）
  await page.waitForFunction(
    (prev) => {
      const rows = [...document.querySelectorAll('[role="tabpanel"] .el-table__row')].filter(
        (row) => row.offsetParent !== null,
      );
      const first = rows[0];
      if (!first) return false;
      const name = first.innerText.split(/\n+/).find((line) => line.includes("功能用例质量评测")) || "";
      return name !== prev && first.innerText.includes("已完成");
    },
    prevFirstName,
    { timeout: 90000 },
  );
  await page.waitForTimeout(800);
}

const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: { width: 1500, height: 950 } });
const consoleErrors = [];
page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
page.on("console", (msg) => {
  const text = msg.text();
  if (msg.type() === "error" && !/404|Failed to load resource|favicon/.test(text)) consoleErrors.push(`console: ${text}`);
});

try {
  log("打开评测页");
  await open("/evaluations");

  log("1) 报告空态");
  await clickTab("评测报告");
  await expectText("还没有打开评测报告", "报告空态提示");
  await shot("report-empty-state", "报告空态（未打开任务）");

  log("2) 创建任务（3 条用例）并执行");
  await createManualRun(["正常入职用例", "预期模糊用例", "预期缺失用例"], "create-task-dialog");
  await shot("tasks-list-completed", "任务列表：评测完成出现查看报告");

  log("3) 打开报告：结论/范围/样本构成");
  await clickFirstRunReport();
  await expectText("质量结论：发现问题样本", "报告质量结论");
  await expectText("失败 1 条、待复核 1 条、通过 1 条", "报告样本构成文案");
  await expectText("匹配候选", "报告范围字段：匹配候选");
  await expectText("实际评测", "报告范围字段：实际评测");
  const reportText = await bodyText();
  if (/匹配候选\s*3/.test(reportText)) ok("匹配候选=3");
  else fail("匹配候选应显示 3");
  if (/实际评测\s*3/.test(reportText)) ok("实际评测=3");
  else fail("实际评测应显示 3");
  if (/1 \/ 1 \/ 1 \/ 0/.test(reportText)) ok("样本构成 通过1/失败1/待复核1/跳过0");
  else fail(`样本构成应为 1 / 1 / 1 / 0，实际页面片段：${(reportText.match(/通过\/失败[\s\S]{0,80}/) || ["?"])[0]}`);
  await shot("report-issues-found", "报告：发现问题样本（结论+范围+样本构成）");

  log("4) 失败样本：确认问题 → 保存 → 顺手回灌");
  await visiblePane().locator(".el-table__row", { hasText: "预期缺失用例" }).first()
    .getByRole("button", { name: "详情", exact: true }).click();
  await page.waitForTimeout(900);
  await expectText("规则结果", "样本详情：规则结果区块");
  await expectText("人工复核（问题处理", "样本详情：复核区块文案");
  const drawer = page.locator(".el-drawer:visible");
  await drawer.getByText("确认问题（可复现、值得防止）", { exact: true }).click();
  await page.waitForTimeout(300);
  await expectText("加入回归规则（顺手保存", "确认问题后出现回灌入口");
  await drawer.getByPlaceholder("备注（可选）：原因与来源").fill("预期结果为空，AI 生成时未补全，可复现");
  await drawer.getByPlaceholder("短约束，例如：不得把未提及的支付方式当需求").fill("功能用例必须包含可判定的预期结果");
  await shot("sample-confirm-issue", "样本详情：确认问题 + 备注 + 回灌表单");
  await drawer.getByRole("button", { name: "保存复核", exact: true }).click();
  await page.waitForTimeout(1000);
  await expectText("复核已保存", "保存复核成功提示");
  await drawer.getByRole("button", { name: "回灌为回归约束", exact: true }).click();
  await page.waitForTimeout(1000);
  await expectText("已回灌为回归约束", "回灌回归约束成功提示");
  await shot("sample-review-saved-regression", "保存结论+回灌后抽屉状态");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(600);
  await expectText("确认问题", "样本列表复核列回显「确认问题」");
  await shot("after-review-save", "报告样本列表：复核列=确认问题");

  log("5) 刷新页面：上下文保持");
  await page.reload({ waitUntil: "networkidle" });
  await page.waitForTimeout(1000);
  await clickTab("评测任务");
  await pickProjectInTasksTab();
  await clickFirstRunReport();
  await expectText("质量结论：发现问题样本", "刷新后质量结论保持");
  await expectText("确认问题", "刷新后复核结论保持");
  const afterReload = await bodyText();
  if (/1 \/ 1 \/ 1 \/ 0/.test(afterReload)) ok("刷新后样本构成保持");
  else fail("刷新后样本构成被改写");
  await shot("after-refresh-context-kept", "刷新后报告：结论/复核/构成保持一致");

  log("6) 失败任务报告：执行失败≠质量良好");
  await clickTab("评测任务");
  await pickProjectInTasksTab();
  await visiblePane().locator(".el-table__row", { hasText: "模拟中断评测" }).first()
    .getByRole("button", { name: "查看报告", exact: true }).click();
  await page.waitForTimeout(1000);
  await expectText("质量结论：评测执行失败", "失败任务质量结论");
  await expectText("执行失败不等于质量良好", "失败任务明示不等于质量良好");
  await shot("report-execution-failed", "失败任务报告：执行失败≠质量良好");

  log("7) 无问题结论：只选正常用例");
  await createManualRun(["正常入职用例"], "create-task-dialog-noissue");
  await clickFirstRunReport();
  await expectText("质量结论：未发现问题样本", "无问题结论");
  await shot("report-no-issues", "报告：未发现问题样本（正常结果）");

  log("8) 抽样页签：可选工具文案");
  await clickTab("抽样复核（可选）");
  await expectText("可选的高级工具", "抽样页签降级文案");
  await expectText("非必做流程", "抽样非必做提示");
  await expectNoText("每周", "抽样页签无每周强制文案");
  await shot("sampling-optional-copy", "抽样复核（可选）页签");

  log("9) prior_review 预填：任务 B 打开同一对象应预填历史结论（docs/plans/53 修复 4）");
  await createManualRun(["正常入职用例", "预期模糊用例", "预期缺失用例"], "create-task-dialog-prefill");
  await clickFirstRunReport();
  await visiblePane().locator(".el-table__row", { hasText: "预期缺失用例" }).first()
    .getByRole("button", { name: "详情", exact: true }).click();
  await page.waitForTimeout(900);
  const drawer9 = page.locator(".el-drawer:visible");
  const radioConfirmed = drawer9.locator('input[type="radio"][value="confirmed_issue"]');
  if (await radioConfirmed.isChecked()) ok("历史结论「确认问题」已预填选中");
  else fail("历史结论应预填「确认问题」，但 radio 未选中");
  const noteValue = await drawer9.locator("textarea").inputValue();
  if (noteValue.includes("预期结果为空")) ok("历史备注已预填");
  else fail(`历史备注未预填（实际值：${noteValue || "空"}）`);
  await expectText("已预填此前评测结论，可直接保存或重新选择", "预填提示文案");
  const saveBtn9 = drawer9.getByRole("button", { name: "保存复核", exact: true });
  if (await saveBtn9.isEnabled()) ok("预填后保存按钮可用（不再要求重新选择）");
  else fail("预填后保存按钮仍禁用");
  await shot("prior-review-prefilled", "任务 B 样本详情：历史结论/备注预填 + 提示");
  // 改判为误报 → 保存 → 当前任务独立更新
  await drawer9.getByText("误报（不存在该问题）", { exact: true }).click();
  await page.waitForTimeout(300);
  await drawer9.getByRole("button", { name: "保存复核", exact: true }).click();
  await page.waitForTimeout(1000);
  await expectText("复核已保存", "改判保存成功提示");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(600);
  await visiblePane().locator(".el-table__row", { hasText: "预期缺失用例" }).first()
    .getByText("误报", { exact: true }).waitFor({ timeout: 5000 }).then(
      () => ok("改判后列表立即回显「误报」"),
      () => fail("改判后列表未回显「误报」"),
    );
  // 任务 A（上一轮确认问题的任务）记录不得被改判覆盖：行序=任务B(本轮) → 无问题任务 → 任务A(步骤2)
  await clickTab("评测任务");
  await pickProjectInTasksTab();
  await visiblePane().locator(".el-table__row", { hasText: "功能用例质量评测" }).nth(2)
    .getByRole("button", { name: "查看报告", exact: true }).click();
  await page.waitForTimeout(1200);
  const rowA9 = visiblePane().locator(".el-table__row", { hasText: "预期缺失用例" }).first();
  if ((await rowA9.innerText()).includes("确认问题")) ok("任务 A 结论保持「确认问题」（改判未串写）");
  else fail("任务 A 结论被任务 B 的改判覆盖");
  await shot("prior-review-independent-update", "改判后：任务 B=误报、任务 A 仍=确认问题");

  log("10) 再建任务 C：预填应为任务 B 的「误报」结论");
  await createManualRun(["正常入职用例", "预期模糊用例", "预期缺失用例"], "create-task-dialog-prefill2");
  await clickFirstRunReport();
  await visiblePane().locator(".el-table__row", { hasText: "预期缺失用例" }).first()
    .getByRole("button", { name: "详情", exact: true }).click();
  await page.waitForTimeout(900);
  const drawer10 = page.locator(".el-drawer:visible");
  if (await drawer10.locator('input[type="radio"][value="misreport"]').isChecked()) ok("最新历史结论「误报」已预填");
  else fail("应预填最新历史结论「误报」");
  await expectText("已预填此前评测结论，可直接保存或重新选择", "再建任务仍复用历史结论提示");
  await shot("prior-review-prefilled-latest", "任务 C 样本详情：预填最新历史结论「误报」");
  await page.keyboard.press("Escape");
  await page.waitForTimeout(400);

  log("11) 跨项目切换：A 有抽样任务、B 无（docs/plans/53 修复 3）");
  await clickTab("评测任务");
  await pickProjectInTasksTab(PROJECT_B_NAME);
  await clickTab("抽样复核（可选）");
  await expectText("暂无抽样任务", "项目 B 抽样样本空态");
  await expectNoText("抽样样本）", "项目 B 不得显示项目 A 的抽样样本");
  await shot("sampling-project-b-empty", "项目 B：抽样空态（无旧项目样本残留）");
  await clickTab("评测任务");
  await pickProjectInTasksTab();
  await clickTab("抽样复核（可选）");
  await expectText("员工入职审批（抽样样本）", "切回项目 A 自动选中抽样任务并加载样本");
  await shot("sampling-project-a-restored", "切回项目 A：自动选中任务并恢复样本");
} catch (error) {
  fail(`脚本异常：${error.message.split("\n")[0]}`);
  try {
    const text = await bodyText();
    console.log(`DEBUG 页面文本片段：${text.slice(0, 600)}`);
  } catch { /* ignore */ }
  await shot("script-error", "脚本异常现场");
} finally {
  if (consoleErrors.length) fail(`浏览器控制台错误：${consoleErrors.slice(0, 5).join(" | ")}`);
  const summary = {
    base: BASE,
    project: PROJECT_NAME,
    passes: results.filter((r) => typeof r === "string").length,
    screenshots: results.filter((r) => typeof r === "object"),
    failures,
    consoleErrors: consoleErrors.slice(0, 10),
  };
  writeFileSync(`${OUT}/summary.json`, JSON.stringify(summary, null, 2));
  console.log(`\n=== 结果：${summary.passes} 项断言通过，失败 ${failures.length}，截图 ${summary.screenshots.length} 张 ===`);
  await browser.close();
  process.exit(failures.length ? 1 : 0);
}
