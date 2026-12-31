// 补充断言（docs/plans/51）：加载失败可重试 / 切换项目页码重置 / 场景需求深链回归。
// 用法：node scripts/project-scope-targeted-checks.mjs [OUT_DIR]（默认对沙箱 8100 只读执行，除截图外无副作用）
// 轻量定向脚本：仅 3 个页面状态，用于全量审计跑不动时复核追加断言。
import { chromium } from "playwright";
import { writeFileSync } from "node:fs";
const BASE = process.env.AUDIT_TARGET || "http://127.0.0.1:8100";
const OUT = process.argv[2] || "/tmp";
const results = {};
const browser = await chromium.launch({ channel: process.env.UI_AUDIT_CHANNEL || "chrome", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const wait = (ms) => page.waitForTimeout(ms);
try {
  // 1) 加载失败 → 可重试错误（不是「暂无需求」）
  await page.route(/\/api\/requirements(\?|$)/, (route) => route.abort());
  await page.goto(`${BASE}/requirements?project_id=0&review_status=draft`, { waitUntil: "domcontentloaded" });
  await wait(2500);
  const emptyText = (await page.locator(".el-table__empty-text").first().innerText().catch(() => "")).replace(/\s+/g, " ");
  const retry = await page.getByRole("button", { name: "重试", exact: true }).count();
  results.loadError = { emptyText, retry, ok: /加载失败/.test(emptyText) && retry > 0 };
  await page.screenshot({ path: `${OUT}/R11b-requirements-load-error.png`, fullPage: true });
  await page.unroute(/\/api\/requirements(\?|$)/);

  // 2) 切换项目 → 页码重置到第 1 页
  await page.goto(`${BASE}/testcases`, { waitUntil: "networkidle" });
  await wait(2200);
  await page.locator(".el-pager li", { hasText: /^2$/ }).first().click();
  await wait(1500);
  const before = (await page.locator(".el-pager li.is-active").first().innerText()).trim();
  await page.locator(".toolbar .el-select:visible").first().click({ timeout: 8000 });
  await wait(500);
  const option = page.locator(".el-select-dropdown__item:visible").filter({ hasText: "示例-人资" }).first();
  await option.click({ force: true, timeout: 8000 });
  await wait(1800);
  const after = (await page.locator(".el-pager li.is-active").first().innerText()).trim();
  results.pageReset = { before, after, ok: before === "2" && after === "1" };
  await page.screenshot({ path: `${OUT}/R13-page-reset-after-project-switch.png`, fullPage: true });

  // 3) 场景页需求深链回归（?requirement_id= 保留 + 筛选标签）
  const reqs = await (await fetch(`${BASE}/api/requirements?page=1&size=1`)).json();
  const reqId = reqs.items?.[0]?.id;
  if (reqId) {
    await page.goto(`${BASE}/e2e/scenarios?requirement_id=${reqId}`, { waitUntil: "networkidle" });
    await wait(2000);
    const url = page.url();
    const tagCount = await page.getByText(`需求 #${reqId}`).count();
    results.scenarioRequirementDeeplink = { reqId, url, tagCount, ok: url.includes(`requirement_id=${reqId}`) };
    await page.screenshot({ path: `${OUT}/R11c-scenarios-requirement-deeplink.png`, fullPage: true });
  }
} catch (error) {
  results.error = String(error).slice(0, 500);
} finally {
  await browser.close();
}
writeFileSync(`${OUT}/targeted-checks.json`, JSON.stringify(results, null, 2));
console.log(JSON.stringify(results, null, 2));
