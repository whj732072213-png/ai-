// N1-1 浏览器显示验证：历史 unknown/NULL 状态样本报告应显示「结果不完整」警告，不得显示「未发现问题样本」。
// 由 scripts/verify-evaluation-p1-browser.py 启动隔离临时后端并传入参数；只读页面，不写业务数据。
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const BASE = process.argv[2];
const OUT = process.argv[3];
const PROJECT_ID = Number(process.argv[4]);
const RUN_ID = Number(process.argv[5]);
if (!BASE || !OUT || !PROJECT_ID || !RUN_ID) {
  console.error("参数错误：node evaluation-p1-unknown-browser.mjs <BASE> <OUT> <PROJECT_ID> <RUN_ID>");
  process.exit(2);
}
mkdirSync(OUT, { recursive: true });
const checks = [];
const consoleErrors = [];
const pageErrors = [];
let browser;
let page;

function check(label, ok, detail = "") {
  checks.push({ label, ok: Boolean(ok), detail });
  console.log(`${ok ? "PASS" : "FAIL"}: ${label}${detail ? `（${detail}）` : ""}`);
}

try {
  browser = await chromium.launch({ channel: "chromium", headless: true });
  page = await browser.newPage({ viewport: { width: 1500, height: 980 } });
  page.on("console", (message) => {
    if (message.type() === "error" && !message.text().includes("favicon")) consoleErrors.push(message.text());
  });
  page.on("pageerror", (error) => pageErrors.push(String(error)));

  await page.goto(`${BASE}/evaluations?project_id=${PROJECT_ID}&tab=report&run_id=${RUN_ID}`, { waitUntil: "networkidle" });
  await page.getByText("自动检查 · 结果不完整", { exact: false }).first().waitFor({ state: "visible", timeout: 20000 });
  const summary = page.locator(".report-summary:visible").first();
  const text = (await summary.innerText()).replace(/\s+/g, " ");
  check("报告显示「自动检查 · 结果不完整」", text.includes("自动检查 · 结果不完整"), text.slice(0, 160));
  check("明确未知状态不等于通过", text.includes("未知状态不等于通过") && text.includes("未知状态样本"), text.slice(0, 260));
  check("不显示「未发现问题样本」", !text.includes("未发现问题样本"));
  check("不显示「评测通过」类质量肯定文案", !(await page.locator(".eval-page").innerText()).includes("评测通过"));
  check("报告仍展示样本与人工复核区", (await page.locator(".review-summary").innerText()).includes("人工复核") && (await page.locator(".review-summary").innerText()).includes("全部样本"));
  await page.waitForTimeout(300);
  await page.screenshot({ path: `${OUT}/01-unknown-status-report.png`, fullPage: false });
  check("浏览器控制台无 pageerror", pageErrors.length === 0, pageErrors.join(" | "));
  check("浏览器控制台无 error 级日志", consoleErrors.length === 0, consoleErrors.slice(0, 3).join(" | "));
} catch (error) {
  checks.push({ label: "脚本异常", ok: false, detail: String(error?.stack || error) });
  console.error(`FAIL: 脚本异常：${error?.stack || error}`);
  if (page) {
    try { await page.screenshot({ path: `${OUT}/failure.png`, fullPage: false }); } catch { /* ignore */ }
  }
} finally {
  if (browser) await browser.close().catch(() => {});
}
const failed = checks.filter((item) => !item.ok);
writeFileSync(`${OUT}/result.json`, `${JSON.stringify({ base: BASE, project_id: PROJECT_ID, run_id: RUN_ID, checks, checks_total: checks.length, checks_failed: failed.length, consoleErrors, pageErrors, finishedAt: new Date().toISOString() }, null, 2)}\n`, "utf8");
console.log(`SUMMARY: checks=${checks.length} failed=${failed.length}`);
process.exit(failed.length === 0 ? 0 : 1);
