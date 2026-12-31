// 全界面视觉审计：16 路由截图 + 关键抽屉/弹窗 + 可视化缺陷启发式检查
// 缺陷检测（启发式）：① 交互控件两两重叠；② 文本溢出（scrollWidth>clientWidth 且 overflow hidden）；
// ③ 页面横向滚动；④ 可见元素越出视口；⑤ 零尺寸可见元素；⑥ JS 异常/console error/HTTP≥400。
// 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/e2e-visual-audit.mjs
import { mkdirSync, writeFileSync } from "node:fs";
import { chromium } from "playwright";

const BASE = process.env.AUDIT_TARGET || "http://127.0.0.1:8000";
const OUT = process.env.AUDIT_OUT || "/Users/wanghongjian/Documents/autotest-platform/docs/test-reports/e2e/20261210-visual-audit";
const VIEWPORTS = [{ width: 1440, height: 900 }];

mkdirSync(OUT, { recursive: true });

const ROUTES = [
  ["dashboard", "/"],
  ["projects", "/projects"],
  ["documents", "/documents"],
  ["requirements", "/requirements"],
  ["testpoints", "/testpoints"],
  ["testcases", "/testcases"],
  ["evaluations", "/evaluations"],
  ["e2e-environments", "/e2e/environments"],
  ["e2e-scenarios", "/e2e/scenarios"],
  ["e2e-suites", "/e2e/suites"],
  ["e2e-runs", "/e2e/runs"],
  ["e2e-source", "/e2e/source"],
  ["executions", "/executions"],
  ["quality", "/quality"],
  ["environments", "/environments"],
  ["ai-config", "/ai-config"],
];

const issues = [];
const screenshots = [];

async function runHeuristics(page, label) {
  const result = await page.evaluate(() => {
    const out = { jsErrors: [], overlapped: [], clipped: [], zeroSize: [], outOfViewport: [], zeroBadges: [], cellOverflow: [], unrendered: [], horizontalOverflow: false };
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;
    if (document.documentElement.scrollWidth > vw + 24) out.horizontalOverflow = true;
    const overlayOpen = [...document.querySelectorAll(".el-overlay, .el-drawer, .el-dialog")].some((o) => o.offsetParent !== null);
    const interactive = [...document.querySelectorAll("button, input, select, textarea, a, [role='button'], .el-select")];
    const boxes = interactive
      .map((el) => ({ el, rect: el.getBoundingClientRect() }))
      .filter(({ rect }) => rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.right > 0)
      // 抽屉/弹窗打开时，背景页元素被浮层覆盖属正常（不参与重叠检测）
      .filter(({ el }) => !overlayOpen || !!el.closest(".el-overlay, .el-drawer, .el-dialog"));
    for (let i = 0; i < boxes.length; i += 1) {
      const a = boxes[i].rect;
      for (let j = i + 1; j < boxes.length; j += 1) {
        const ael = boxes[i].el;
        const bel = boxes[j].el;
        if (!ael.offsetParent || !bel.offsetParent) continue;
        if (ael.contains(bel) || bel.contains(ael)) continue;
        if (ael.closest(".el-select") && bel.closest(".el-select")) continue;
        const b = boxes[j].rect;
        const ix = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const iy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ix > 8 && iy > 8) {
          const inter = ix * iy;
          const area = Math.min(a.width * a.height, b.width * b.height);
          if (area > 0 && inter / area > 0.6) {
            out.overlapped.push(
              `${boxes[i].el.tagName}.${(boxes[i].el.className || "").toString().split(" ")[0] || "?"}` +
                `[${(boxes[i].el.textContent || "").trim().slice(0, 12)}] × ` +
                `${boxes[j].el.tagName}.${(boxes[j].el.className || "").toString().split(" ")[0] || "?"}` +
                `[${(boxes[j].el.textContent || "").trim().slice(0, 12)}]`,
            );
          }
        }
      }
    }
    // 模板插值未渲染：可见文本形如 { item.name } / { row.name }（少写一对大括号）
    for (const el of document.querySelectorAll("body *")) {
      if (!el.offsetParent) continue;
      const own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent.trim()).join("");
      if (!own) continue;
      if (/^\{\s*[A-Za-z_][\w.]*\s*\}$/.test(own)) out.unrendered.push(own.slice(0, 40));
    }
    // 单元格内徽标溢出：标签宽度超过所在表格单元格的内容区（如「有头（调试）」88px 塞进 90px 列）
    for (const tag of document.querySelectorAll("td .el-tag, th .el-tag")) {
      if (!tag.offsetParent) continue;
      const td = tag.closest("td, th");
      if (!td) continue;
      const t = tag.getBoundingClientRect();
      const c = td.getBoundingClientRect();
      const cs = getComputedStyle(td.querySelector(".cell") || td);
      const pad = parseFloat(cs.paddingRight) || 0;
      if (t.width > 0 && t.right > c.right - pad + 2) {
        out.cellOverflow.push(`${tag.textContent.trim().slice(0, 12)}（${Math.round(t.width)}px 宽，列 ${Math.round(c.width)}px）`);
      }
    }
    // 零值徽标：工具栏内「待审核/待复核/待处理… 0」属于噪音（数据驱动的展示规则，几何类检测覆盖不到）
    for (const el of document.querySelectorAll(".toolbar span, .toolbar div, .toolbar b, .toolbar strong")) {
      if (!el.offsetParent) continue;
      const txt = (el.textContent || "").replace(/\s+/g, "");
      if (/^(待审核|待复核|待处理|待确认|未处理|未审核)[0０]$/.test(txt)) {
        out.zeroBadges.push(txt);
      }
    }
    const all = document.querySelectorAll("body *");
    for (const el of all) {
      const style = getComputedStyle(el);
      if (style.visibility === "hidden" || style.display === "none") continue;
      const rect = el.getBoundingClientRect();
      if (!el.offsetParent) continue;
      if (rect.width === 0 && rect.height === 0) {
        const txt = (el.textContent || "").trim();
        if (txt && !el.closest(".el-drawer, .el-dialog, .el-overlay, .el-popover, .el-popper, .el-message-box, [class*='tooltip'], [class*='popper']"))
          out.zeroSize.push(`${el.tagName}.${(el.className || "").toString().split(" ")[0] || "?"}[${txt.slice(0, 16)}]`);
        continue;
      }
      if (rect.width > 0 && (el.scrollWidth > el.clientWidth + 12 || el.scrollHeight > el.clientHeight + 12)) {
        const overflow = style.overflow;
        if ((overflow === "hidden" || style.textOverflow === "ellipsis" || style.whiteSpace === "nowrap") && !el.closest(".el-table, .el-select")) {
          out.clipped.push(`${el.tagName}.${(el.className || "").toString().split(" ")[0] || "?"}[${(el.textContent || "").trim().slice(0, 18)}]`);
        }
      }
      if (rect.right > vw + 12 && rect.left < vw && !el.closest(".el-table, .el-drawer, .el-dialog, .el-overlay, .el-popper")) {
        out.outOfViewport.push(`${el.tagName}.${(el.className || "").toString().split(" ")[0] || "?"}[${(el.textContent || "").trim().slice(0, 16)}]`);
      }
    }
    return out;
  });
  for (const item of result.overlapped.slice(0, 8)) issues.push({ page: label, kind: "控件重叠", detail: item });
  for (const item of result.clipped.slice(0, 8)) issues.push({ page: label, kind: "文本溢出截断", detail: item });
  for (const item of result.zeroSize.slice(0, 8)) issues.push({ page: label, kind: "零尺寸可见元素", detail: item });
  for (const item of result.zeroBadges.slice(0, 8)) issues.push({ page: label, kind: "零值待办徽标", detail: item });
  for (const item of result.cellOverflow.slice(0, 8)) issues.push({ page: label, kind: "徽标溢出单元格", detail: item });
  for (const item of result.unrendered.slice(0, 8)) issues.push({ page: label, kind: "模板插值未渲染", detail: item });
  for (const item of result.outOfViewport.slice(0, 8)) issues.push({ page: label, kind: "元素越出视口", detail: item });
  if (result.horizontalOverflow) issues.push({ page: label, kind: "页面横向滚动", detail: `${documentWidth()}px` });
  return result;
}

function documentWidth() {
  return 1440;
}

const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: VIEWPORTS[0] });
page.on("pageerror", (error) => issues.push({ page: "全局", kind: "JS异常", detail: String(error).slice(0, 120) }));
page.on("console", (msg) => {
  if (msg.type() === "error") issues.push({ page: "全局", kind: "console错误", detail: msg.text().slice(0, 120) });
});
page.on("response", (resp) => {
  if (resp.status() >= 400 && !/\.(png|jpg|woff2?|svg)$/.test(resp.url())) {
    issues.push({ page: "全局", kind: `HTTP ${resp.status()}`, detail: resp.url().replace(BASE, "") });
  }
});

for (const [name, path] of ROUTES) {
  try {
    await page.goto(`${BASE}${path}`, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2200);
    const file = `${OUT}/${name}.png`;
    await page.screenshot({ path: file, fullPage: false });
    screenshots.push(file);
    await runHeuristics(page, name);
    process.stdout.write(`✓ ${name}\n`);
  } catch (error) {
    issues.push({ page: name, kind: "页面加载异常", detail: String(error).slice(0, 120) });
  }
}

// 关键抽屉/弹窗截图（安全交互：打开后截图再关闭）
const drawerCases = [
  ["e2e-scenarios-editor", "/e2e/scenarios", "新建测试场景"],
  ["e2e-environments-editor", "/e2e/environments", "新建测试环境"],
  ["environments-editor", "/environments", "新建环境"],
  ["projects-editor", "/projects", "新建项目"],
  ["e2e-suites-editor", "/e2e/suites", "新建业务链"],
];
for (const [name, path, buttonText] of drawerCases) {
  try {
    await page.goto(`${BASE}${path}`, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(2000);
    const btn = page.getByRole("button", { name: buttonText, exact: true }).first();
    if (await btn.count()) {
      await btn.click();
      await page.waitForTimeout(1800);
      const file = `${OUT}/${name}.png`;
      await page.screenshot({ path: file });
      screenshots.push(file);
      await runHeuristics(page, name);
      await page.keyboard.press("Escape");
      await page.waitForTimeout(600);
      process.stdout.write(`✓ ${name}\n`);
    }
  } catch (error) {
    issues.push({ page: name, kind: "抽屉打开异常", detail: String(error).slice(0, 120) });
  }
}

const summary = {
  target: BASE,
  viewport: VIEWPORTS[0],
  routes: ROUTES.length,
  screenshots: screenshots.length,
  issues: issues.length,
};
writeFileSync(`${OUT}/issues.json`, JSON.stringify({ summary, issues }, null, 2));
console.log("\n=== 审计汇总 ===");
console.log(JSON.stringify(summary));
const kinds = {};
for (const item of issues) kinds[item.kind] = (kinds[item.kind] || 0) + 1;
console.log("问题分类:", JSON.stringify(kinds));
for (const item of issues.slice(0, 30)) console.log(`- [${item.page}] ${item.kind}: ${item.detail}`);
await browser.close();
