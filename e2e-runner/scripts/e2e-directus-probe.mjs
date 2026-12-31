// Directus v10 验证目标站点 UI 定位器深度探测（一次性工具；输出 DOM 结构清单，供编写场景步骤用）
// 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/e2e-directus-probe.mjs
import { mkdirSync } from "node:fs";
import { chromium } from "playwright";

const BASE = "http://127.0.0.1:8055";
const OUT = process.env.PROBE_OUT || "/Users/wanghongjian/Documents/autotest-platform/.tmp/validation-apps/probe";
const EMAIL = process.env.DIRECTUS_EMAIL || "admin@example.com";
const PASSWORD = process.env.DIRECTUS_PASSWORD || "TestPass@2026";

mkdirSync(OUT, { recursive: true });

async function dump(page, label) {
  const buttons = await page.getByRole("button").allInnerTexts();
  const links = await page.getByRole("link").allInnerTexts();
  const aria = await page.locator("[aria-label]").evaluateAll((els) =>
    els
      .slice(0, 40)
      .map((e) => `${e.tagName.toLowerCase()}[aria=${e.getAttribute("aria-label")}]`)
      .filter((s) => s.length < 90),
  );
  const inputs = await page.locator("input:not([type=hidden])").evaluateAll((els) =>
    els.map((e) => ({ t: e.type, p: e.placeholder, a: e.getAttribute("aria-label") })).slice(0, 30),
  );
  const labels = await page.locator("label").evaluateAll((els) => els.map((e) => e.textContent.trim()).filter(Boolean).slice(0, 40));
  const vselects = await page
    .locator(".v-select")
    .evaluateAll((els) => els.map((e) => e.textContent.trim().replace(/\s+/g, " ").slice(0, 40)).slice(0, 20));
  console.log(`\n--- ${label} ---`);
  console.log("buttons:", JSON.stringify(buttons.filter((t) => t.trim()).slice(0, 25)));
  console.log("links:", JSON.stringify(links.filter((t) => t.trim()).slice(0, 25)));
  console.log("aria:", JSON.stringify(aria));
  console.log("inputs:", JSON.stringify(inputs));
  console.log("labels:", JSON.stringify(labels));
  console.log("v-selects:", JSON.stringify(vselects));
}

const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });

await page.goto(`${BASE}/admin/login`, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(1800);
await dump(page, "login");
await page.screenshot({ path: `${OUT}/01-login.png` });

await page.locator('input[type="email"]').first().fill(EMAIL);
await page.locator('input[type="password"]').first().fill(PASSWORD);
await page.getByRole("button", { name: /sign in/i }).first().click();
await page.waitForTimeout(3000);
await dump(page, "after-login");
await page.screenshot({ path: `${OUT}/02-home.png` });

// unit 列表 + 新建抽屉
await page.goto(`${BASE}/admin/content/unit`, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(2500);
await dump(page, "unit-list");
await page.screenshot({ path: `${OUT}/03-unit-list.png` });

const create = page.getByText("Create Item", { exact: true }).first();
if (await create.count()) {
  console.log("\ncreate-item 元素:", await create.evaluate((e) => `${e.tagName.toLowerCase()} class=${e.className}`));
  await create.click();
  await page.waitForTimeout(2500);
  await dump(page, "unit-create-drawer");
  await page.screenshot({ path: `${OUT}/04-unit-create.png` });
  const saveBtn = page.getByRole("button", { name: /^save$/i }).first();
  console.log("save 按钮存在:", (await saveBtn.count()) > 0);
  const cancel = page.locator('[aria-label="Close"], [data-tooltip="Close"]').first();
  if (await cancel.count()) await cancel.click();
  await page.waitForTimeout(1000);
}

// contract 新建抽屉 + M2O 选择器
await page.goto(`${BASE}/admin/content/contract`, { waitUntil: "domcontentloaded" });
await page.waitForTimeout(2500);
const createContract = page.getByText("Create Item", { exact: true }).first();
if (await createContract.count()) {
  await createContract.click();
  await page.waitForTimeout(2500);
  await dump(page, "contract-create-drawer");
  await page.screenshot({ path: `${OUT}/05-contract-create.png` });
  const addExisting = page.getByText("Add Existing", { exact: true }).first();
  if (await addExisting.count()) {
    await addExisting.click();
    await page.waitForTimeout(2500);
    await dump(page, "unit-picker-drawer");
    await page.screenshot({ path: `${OUT}/06-unit-picker.png` });
  }
}

await browser.close();
console.log("\nDONE ->", OUT);
