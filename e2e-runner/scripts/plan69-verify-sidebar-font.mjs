/**
 * 方案 69 / 90 · 侧栏导航字号、层级与交互验收（只读）
 *
 * 目标：确认侧栏字号上调后（二级项 14px / 分组标题 13px / 子组标题 13px）
 * 1366×768 下导航仍全部可见、无文字截断、分组折叠与侧栏折叠行为不变。
 *
 * 边界：只读访问生产页面，只做侧栏折叠/展开（仅写浏览器 localStorage），不写业务库。
 *
 * 运行：
 *   cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/plan69-verify-sidebar-font.mjs
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const OUT = process.env.ATP_SIDEBAR_OUT || fs.mkdtempSync(path.join(os.tmpdir(), "atp-sidebar-"));
console.log("验收输出", OUT);
const SHOTS = path.join(OUT, "screenshots");
const BASE = process.env.ATP_PROD_URL || "http://127.0.0.1:8000";
fs.mkdirSync(SHOTS, { recursive: true });

const results = { kind: "plan69-sidebar-font", startedAt: new Date().toISOString(), base: BASE, checks: [], errors: [] };
const consoleErrors = [];

function check(id, name, ok, detail = "") {
  results.checks.push({ id, name, ok: Boolean(ok), detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${id} ${name}${detail ? ` :: ${detail}` : ""}`);
}

async function readSidebar(page) {
  return page.evaluate(() => {
    const px = (el, prop) => (el ? getComputedStyle(el).getPropertyValue(prop).trim() : null);
    const sidebar = document.querySelector(".sidebar");
    const nav = document.querySelector(".nav-scroll");
    const items = [...document.querySelectorAll(".nav-item")];
    const scrollLabels = [...document.querySelectorAll(".nav-label, .group-label, .subgroup-title span")];
    return {
      collapsed: sidebar?.classList.contains("collapsed") ?? false,
      sidebarWidth: sidebar ? getComputedStyle(sidebar).width : null,
      navItemFont: px(document.querySelector(".nav-item"), "font-size"),
      groupHeadFont: px(document.querySelector(".group-head"), "font-size"),
      subgroupTitleFont: px(document.querySelector(".subgroup-title"), "font-size"),
      navItemCount: items.length,
      navItemVisible: items.filter((el) => el.getClientRects().length > 0).length,
      groupCount: document.querySelectorAll(".group-head").length,
      subgroupTitles: [...document.querySelectorAll(".subgroup-title")].map((el) => el.innerText.trim()),
      navClientHeight: nav?.clientHeight ?? null,
      navScrollHeight: nav?.scrollHeight ?? null,
      navOverflowHint: Boolean(document.querySelector(".nav-more-hint")),
      labelOverflow: scrollLabels
        .filter((el) => el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 1)
        .map((el) => el.textContent.trim()),
      hrefs: items.map((el) => el.getAttribute("href")),
      active: document.querySelector(".nav-item.active")?.innerText.trim() ?? null,
    };
  });
}

let browser;
try {
  browser = await chromium.launch({ channel: "chromium", headless: true });
  const context = await browser.newContext({ viewport: { width: 1366, height: 768 } });
  // 使用独立浏览器上下文，刷新时保留本轮折叠偏好。
  const page = await context.newPage();
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => consoleErrors.push(String(err)));

  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.locator(".sidebar .nav-item").first().waitFor({ state: "visible", timeout: 15000 });

  check("S24", "首次进入工作台只显示顶层入口，非当前分组收起",
    await page.locator('.group-head[aria-expanded=true]').count() === 0 &&
    await page.locator('.nav-item').count() === 2);
  // 全部展开后仍须满足原有的 17 个入口、字号与短屏可用性断言。
  for (const group of await page.locator(".group-head").all()) {
    if (await group.getAttribute("aria-expanded") === "false") await group.click();
  }
  const dom = await readSidebar(page);
  results.metrics = { 1366: dom };

  check("S01", "二级导航项字号 14px", dom.navItemFont === "14px", String(dom.navItemFont));
  check("S02", "一级分组标题字号 13px", dom.groupHeadFont === "13px", String(dom.groupHeadFont));
  check("S03", "二级分组标题字号 13px", dom.subgroupTitleFont === "13px", String(dom.subgroupTitleFont));
  check(
    "S04",
    "1366×768 全部导航项可见且无滚动提示",
    dom.navItemCount === dom.navItemVisible && dom.navItemVisible === 17 && !dom.navOverflowHint && dom.navScrollHeight <= dom.navClientHeight + 2,
    JSON.stringify({ items: dom.navItemCount, visible: dom.navItemVisible, scroll: [dom.navClientHeight, dom.navScrollHeight], hint: dom.navOverflowHint })
  );
  check("S05", "侧栏文字无省略截断", dom.labelOverflow.length === 0, JSON.stringify(dom.labelOverflow));
  check("S06", "Web 与 API 自动化子组按顺序显示", dom.subgroupTitles.join("|") === "Web UI 自动化|API 自动化", dom.subgroupTitles.join("|"));
  check("S07", "导航项数量/路由未变（17 项）", dom.navItemCount === 17, `${dom.navItemCount} 项`);

  await page.locator(".sidebar").screenshot({ path: path.join(SHOTS, "sidebar-1366x768.png") });

  // 分组折叠/展开行为保持
  const firstGroup = page.locator(".group-head").first();
  await firstGroup.click();
  const collapsedGroup = await page.evaluate(() => {
    const group = document.querySelector(".nav-group");
    return {
      expanded: group?.querySelector(".group-head")?.getAttribute("aria-expanded"),
      items: [...(group?.querySelectorAll(".nav-item") ?? [])].filter((el) => el.getClientRects().length > 0).length,
    };
  });
  check("S08", "分组可折叠（测试设计收起后 0 项）", collapsedGroup.expanded === "false" && collapsedGroup.items === 0, JSON.stringify(collapsedGroup));
  await firstGroup.click();
  const reopened = await page.evaluate(() => {
    const group = document.querySelector(".nav-group");
    return {
      expanded: group?.querySelector(".group-head")?.getAttribute("aria-expanded"),
      items: [...(group?.querySelectorAll(".nav-item") ?? [])].filter((el) => el.getClientRects().length > 0).length,
    };
  });
  check("S09", "分组可再次展开（测试设计恢复 4 项）", reopened.expanded === "true" && reopened.items === 4, JSON.stringify(reopened));

  // 侧栏折叠为图标模式（64px），文字隐藏；再展开恢复
  await page.locator(".collapse-btn").click();
  await page.waitForFunction(() => getComputedStyle(document.querySelector(".sidebar")).width === "64px", null, { timeout: 5000 });
  const folded = await readSidebar(page);
  check("S10", "侧栏折叠 64px 且文字隐藏", folded.collapsed && folded.sidebarWidth === "64px" && folded.navItemVisible === 2, JSON.stringify({ collapsed: folded.collapsed, width: folded.sidebarWidth, visible: folded.navItemVisible }));
  await page.locator(".collapse-btn").click();
  await page.waitForFunction(() => getComputedStyle(document.querySelector(".sidebar")).width === "232px", null, { timeout: 5000 });
  const restored = await readSidebar(page);
  check("S11", "侧栏展开恢复 232px / 全量导航", !restored.collapsed && restored.sidebarWidth === "232px" && restored.navItemVisible === 17, JSON.stringify({ collapsed: restored.collapsed, width: restored.sidebarWidth, visible: restored.navItemVisible }));

  // 1440×900 留档（生产常用视口）
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForTimeout(250);
  const dom1440 = await readSidebar(page);
  results.metrics["1440"] = dom1440;
  check("S21", "1440×900 末项无遮挡", !dom1440.navOverflowHint && dom1440.navScrollHeight <= dom1440.navClientHeight + 2 &&
    await page.locator(".nav-item").last().evaluate(el => el.getBoundingClientRect().bottom <= innerHeight));

  const nav = page.locator(".sidebar");
  const iconCount = await nav.locator(".nav-item .nav-icon").count();
  check("S13", "每个业务入口有图标", iconCount === 17, String(iconCount));
  await nav.screenshot({ path: path.join(SHOTS, "sidebar-1440x900.png") });
  await firstGroup.click();
  await page.reload({waitUntil: "domcontentloaded"});
  await firstGroup.waitFor();
  check("S14", "刷新保留手动折叠", await firstGroup.getAttribute("aria-expanded") === "false");
  await page.goto(new URL("/requirements", BASE).href);
  await nav.locator(".nav-item.active").waitFor();
  check("S15", "深链展开并选中正确页面", await firstGroup.getAttribute("aria-expanded") === "true" &&
    await nav.locator('.nav-item.active[aria-current="page"]').getAttribute("href") === "/requirements");
  await nav.screenshot({path: path.join(SHOTS, "sidebar-current.png")});
  await firstGroup.click();
  check("S16", "允许主动收起当前页所在组", await firstGroup.getAttribute("aria-expanded") === "false");
  await nav.locator(".collapse-btn").click();
  await page.waitForFunction(() => document.querySelector(".sidebar").offsetWidth === 64);
  check("S17", "图标模式标明当前位置且有可读名称", await nav.locator(".group-head.current[aria-label='测试设计']").count() === 1 &&
    await firstGroup.getAttribute("aria-expanded") === "false");
  await nav.screenshot({ path: path.join(SHOTS, "sidebar-folded.png") });
  await firstGroup.click();
  await page.waitForFunction(() => document.querySelector(".sidebar").offsetWidth === 232);
  check("S18", "从图标模式展开时定位到当前页", await nav.locator(".nav-item.active").count() === 1);
  await page.setViewportSize({width:1280, height:800});
  const medium = await readSidebar(page);
  check("S19", "1280×800 无截断、无溢出", medium.navItemVisible === 17 && !medium.labelOverflow.length &&
    medium.navScrollHeight <= medium.navClientHeight + 2);
  await page.setViewportSize({width:1024, height:570});
  await page.goto(new URL("/ai-config", BASE).href);
  const selected = nav.locator(".nav-item.active");
  await selected.waitFor();
  check("S20", "短屏深链末项进入可视区域", await selected.evaluate(el => {
    const box = el.getBoundingClientRect();
    return box.bottom <= innerHeight + 1 && box.top >= 0;
  }));
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(new URL("/testcases?project_id=1", BASE).href);
  const api = nav.locator('.nav-item[href^="/executions"]');
  check("S22", "接口回归保留当前项目", await api.getAttribute("href") === "/executions?project_id=1");
  await api.click();
  await nav.locator('.nav-item.active[href^="/executions"]').waitFor();
  check("S23", "接口环境保留回归页项目，选中项唯一", await nav.locator('.nav-item[href^="/environments"]').getAttribute("href") === "/environments?project_id=1" &&
    await nav.locator('.nav-item[aria-current="page"]').count() === 1);
  const desktopChoice = await page.evaluate(() => localStorage.getItem("sidebar-collapsed"));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(350);
  const menu = page.getByRole("button", { name: "打开导航" });
  check("S25", "窄窗口执行区可用且页面没有水平溢出", await page.locator(".execution-setup").evaluate(el =>
    document.documentElement.scrollWidth <= innerWidth && el.clientWidth >= innerWidth - 48 && el.scrollWidth <= el.clientWidth + 1));
  check("S26", "窄窗口导航按需展开", await menu.isVisible() && !await page.locator(".sidebar").isVisible());
  if (await menu.isVisible()) {
    await menu.click();
    await page.locator(".sidebar").waitFor();
    await page.keyboard.press("Escape");
    await page.locator(".sidebar").waitFor({ state: "hidden" });
    check("S27", "退出导航后焦点归还打开按钮", await menu.evaluate(el => el === document.activeElement));
    await menu.click();
    await page.locator('.sidebar a[href^="/environments"]').click();
    await page.waitForURL("**/environments?project_id=1");
    await page.locator(".sidebar").waitFor({ state: "hidden" });
    check("S28", "导航后自动收起并保留项目", await menu.isVisible());
  }
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.locator(".sidebar").waitFor();
  check("S29", "恢复桌面时保留原折叠偏好",
    await page.evaluate(() => localStorage.getItem("sidebar-collapsed")) === desktopChoice &&
    await page.locator(".sidebar").evaluate(el => !el.classList.contains("collapsed")));
  results.consoleErrors = consoleErrors;
  check("S12", "控制台 0 error", consoleErrors.length === 0, JSON.stringify(consoleErrors.slice(0, 3)));
} catch (error) {
  results.errors.push(String(error?.stack || error));
  console.error(error);
} finally {
  await browser?.close();
}

const passed = results.checks.filter((item) => item.ok).length;
results.summary = { total: results.checks.length, passed, failed: results.checks.length - passed, consoleErrors: consoleErrors.length };
results.finishedAt = new Date().toISOString();
fs.writeFileSync(path.join(OUT, "verify-results.json"), JSON.stringify(results, null, 2) + "\n");
console.log(`\n${passed}/${results.checks.length} PASS · console errors ${consoleErrors.length}`);
process.exit(results.summary.failed === 0 && results.errors.length === 0 ? 0 : 1);
