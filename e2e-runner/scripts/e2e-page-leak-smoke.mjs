// 冒烟检查：E2E 五页 + 场景编辑器抽屉不得渲染出"模板属性文本"（:with-header / class="... / v-model 等泄漏）
// 用法：node scripts/e2e-page-leak-smoke.mjs [baseUrl]
import { chromium } from "/Users/wanghongjian/Documents/autotest-platform/e2e-runner/node_modules/playwright/index.mjs";

const BASE = process.argv[2] || "http://127.0.0.1:8000";
const LEAK_PATTERNS = [
  ':with-header=',
  ':size=',
  'v-model=',
  'class="scenario-editor"',
  '<el-',
  '</el-',
  ':disabled=',
];
const PAGES = [
  "/e2e/environments",
  "/e2e/scenarios",
  "/e2e/suites",
  "/e2e/source",
  "/e2e/runs",
];

function leaked(text) {
  return LEAK_PATTERNS.filter((p) => text.includes(p));
}

// 与 runner/ui-layout-audit 一致：用完整 chromium（headless-shell 在 macOS 26.5 有 actionability 问题）
const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const failures = [];

for (const path of PAGES) {
  await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(600);
  let text = await page.evaluate(() => document.body.innerText);
  let hits = leaked(text);
  if (hits.length) {
    failures.push(`${path} 页面渲染泄漏模板文本：${hits.join(", ")}`);
  }

  // 场景页：打开「手动编写场景/新建测试场景」编辑器，检查抽屉内是否泄漏
  if (path === "/e2e/scenarios") {
    const btn = page.getByRole("button", { name: /手动编写场景|新建测试场景/ }).first();
    if (await btn.count()) {
      await btn.click();
      await page.waitForTimeout(800);
      text = await page.evaluate(() => document.body.innerText);
      hits = leaked(text);
      if (hits.length) failures.push(`/e2e/scenarios 场景编辑器打开后泄漏模板文本：${hits.join(", ")}`);
      // 校验抽屉已打开（编辑区域可见）
      const visible = await page.locator(".scenario-editor").first().isVisible().catch(() => false);
      if (!visible) failures.push("/e2e/scenarios 场景编辑器未正常打开（.scenario-editor 不可见）");
      await page.keyboard.press("Escape");
      await page.waitForTimeout(400);
    } else {
      failures.push("/e2e/scenarios 未找到「手动编写场景/新建测试场景」按钮");
    }
  }
}

await browser.close();
if (failures.length) {
  console.error("FAIL\n" + failures.map((f) => `- ${f}`).join("\n"));
  process.exit(1);
}
console.log("PASS：E2E 五页与场景编辑器无模板属性文本泄漏");
