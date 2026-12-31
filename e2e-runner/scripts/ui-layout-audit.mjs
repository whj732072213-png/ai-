/**
 * 平台页面布局与中文术语审计（开发自检工具，不参与构建/不依赖测试库）。
 *
 * 目的：补上「只读冒烟只断言渲染/交互、不检查字段长度/内页签」的缺口——
 * 1) 逐页检查表格单元格内的标签/文本是否超出列宽，以及页面是否出现横向溢出；
 * 2) 进入页面内部页签（如 AI 评测中心的评测报告/抽样与回归）与样本详情抽屉继续检查；
 * 3) 扫描可见文本中的内部英文枚举/对象引用/方案编号（如 no_evidence、requirement:3633、
 *    「方案 29 阶段」），防止英文术语与内部字段回潮。
 *
 * 用法（需先启动平台，默认审计沙箱 8100）：
 *   cd e2e-runner
 *   npm run audit:layout
 *   ATP_REQUIRE_EVAL_REPORT=1 npm run audit:layout  # 已准备报告和样本时必须实际打开抽屉
 *   ATP_UI_URL=http://127.0.0.1:8000 npm run audit:layout
 *
 * 退出码：0 = 无布局/术语问题；1 = 检出问题（输出 JSON）。
 */
import { chromium } from "playwright";

const BASE = process.env.ATP_UI_URL || "http://127.0.0.1:8100";
const WIDTHS = (process.env.ATP_LAYOUT_WIDTHS || "1440,1366,1280")
  .split(",")
  .map((value) => Number(value.trim()))
  .filter((value) => Number.isFinite(value) && value > 0);

if (!WIDTHS.length) throw new Error("未提供有效的审计宽度");
const requireEvaluation = process.env.ATP_REQUIRE_EVAL_REPORT === "1";
let checkedTabsAndDrawers = 0;
const incomplete = [];
const ROUTES = [
  ["工作台", "/"],
  ["项目管理", "/projects"],
  ["文档中心", "/documents"],
  ["AI 需求分析", "/requirements"],
  ["测试点管理", "/testpoints"],
  ["测试用例管理", "/testcases"],
  ["AI 评测中心", "/evaluations"],
  ["测试环境", "/e2e/environments"],
  ["测试场景", "/e2e/scenarios"],
  ["智能发现", "/e2e/source"],
  ["测试套件", "/e2e/suites"],
  ["执行记录", "/e2e/runs"],
  ["接口回归", "/executions"],
  ["需求覆盖报告", "/reports"],
  ["质量检查", "/quality"],
  ["环境管理", "/environments"],
  ["AI 配置", "/ai-config"],
];

/** 有内部页签的页面：逐页签审计（评测报告需先从评测任务打开一份报告）。 */
const TABBED = {
  "/evaluations": ["开始与概览", "评测记录", "报告详情", "参考基准", "抽检与回归（高级）"],
};

const TERM_SOURCES = [
  { src: "\\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\\b", desc: "内部英文枚举/字段名" },
  { src: "\\b(?:requirement|testpoint|testcase|case|sample):\\d+\\b", desc: "内部对象引用（应显示中文标题）" },
  { src: "方案\\s*\\d+\\s*阶段", desc: "内部方案编号" },
];

const RAW_ENUM_SRC =
  "^(?:draft|confirmed|dismissed|pending|passed|failed|skipped|high|medium|low|approved|misreport|missed_report|needs_info|exact_match|partial_coverage|critical_missing|conflict|must_include|must_not|must_be_traceable|must_be_testable|random|risk|blind)$";

const browser = await chromium.launch({ channel: "chromium", headless: true });
const issues = [];

async function collectLayoutIssues(page) {
  return page.evaluate(() => {
    const result = [];
    const checkCell = (td) => {
      if (!td.offsetParent) return;
      const cell = td.querySelector(".cell");
      if (!cell) return;
      const tdRect = td.getBoundingClientRect();
      const tag = cell.querySelector(".el-tag");
      if (tag && tag.offsetParent) {
        const tagRect = tag.getBoundingClientRect();
        if (tagRect.width > tdRect.width - 2) {
          result.push({
            kind: "标签超出列宽",
            text: (tag.innerText || "").trim().slice(0, 40),
            tagWidth: Math.round(tagRect.width),
            cellWidth: Math.round(tdRect.width),
          });
        }
        return;
      }
      const style = getComputedStyle(cell);
      if (cell.scrollWidth > cell.clientWidth + 2 && style.textOverflow !== "ellipsis" && style.overflow !== "hidden") {
        result.push({
          kind: "文本超出列宽",
          text: (cell.innerText || "").trim().slice(0, 40),
          scrollWidth: cell.scrollWidth,
          clientWidth: cell.clientWidth,
        });
      }
    };
    document.querySelectorAll("td").forEach(checkCell);
    if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 2) {
      result.push({
        kind: "页面横向溢出",
        scrollWidth: document.documentElement.scrollWidth,
        clientWidth: document.documentElement.clientWidth,
      });
    }
    return result;
  });
}

async function collectInteractionIssues(page) {
  return page.evaluate(() => {
    const result = [];
    const visible = (el) => el.getClientRects().length > 0;
    // 1) 禁用页签：导航类控件不应禁用，否则用户点击无任何反馈（2026-12-09 评测报告页签问题）
    document.querySelectorAll(".el-tabs__item.is-disabled").forEach((el) => {
      if (!visible(el)) return;
      result.push({ kind: "页签被禁用（点击无反馈）", text: (el.innerText || "").trim().slice(0, 30) });
    });
    // 2) 禁用操作按钮/链接：必须给出 title/aria 或 tooltip 包裹说明；
    //    批量操作（依赖勾选）与分页属标准交互模式，不视为问题。
    const skipPrefixes = ["上一页", "下一页", "批量"];
    document.querySelectorAll(".el-button.is-disabled, button:disabled, .el-link.is-disabled").forEach((el) => {
      if (!visible(el)) return;
      if (el.closest(".el-pagination")) return;
      const text = (el.innerText || "").trim();
      if (!text || skipPrefixes.some((prefix) => text.startsWith(prefix))) return;
      const explained =
        el.hasAttribute("title") ||
        el.getAttribute("aria-label") ||
        el.getAttribute("aria-describedby");
      const wrappedBySpan = el.parentElement && el.parentElement.tagName === "SPAN"; // el-tooltip 包裹约定
      if (explained || wrappedBySpan) return;
      result.push({ kind: "禁用操作无原因提示", text: text.slice(0, 40) });
    });
    return result;
  });
}

async function collectTermIssues(page, rootSelector = "body") {
  return page.evaluate(
    ({ rootSelector, sources, rawEnumSrc }) => {
      const root = document.querySelector(rootSelector);
      if (!root) return [];
      const rawEnum = new RegExp(rawEnumSrc);
      const result = [];
      const seen = new Set();
      const selectors = [
        ".el-table__cell",
        ".el-descriptions__cell",
        ".el-tag",
        ".el-alert__title",
        ".el-form-item__label",
        ".muted",
        "h1",
        "h2",
        "h3",
        "h4",
        ".el-tabs__item",
        ".el-empty__description",
        ".el-select__placeholder",
        ".el-dialog__title",
        ".el-drawer__title",
      ].join(",");
      for (const el of root.querySelectorAll(selectors)) {
        if (!el.getClientRects().length) continue;
        const text = (el.innerText || "").replace(/\s+/g, " ").trim();
        if (!text || text.length > 160) continue;
        for (const source of sources) {
          source.re.lastIndex = 0;
          const matched = text.match(source.re);
          if (matched) {
            const key = `${source.desc}|${matched.slice(0, 3).join(",")}`;
            if (seen.has(key)) continue;
            seen.add(key);
            result.push({ kind: source.desc, text: text.slice(0, 80) });
          }
        }
        if (rawEnum.test(text)) {
          const key = `原始枚举值|${text}`;
          if (!seen.has(key)) {
            seen.add(key);
            result.push({ kind: "原始枚举值直出", text: text.slice(0, 80) });
          }
        }
      }
      return result;
    },
    {
      rootSelector,
      sources: TERM_SOURCES.map((item) => ({ desc: item.desc, re: new RegExp(item.src, "g") })),
      rawEnumSrc: RAW_ENUM_SRC,
    },
  );
}

async function auditState(page, { width, pageName, path, state }) {
  const layoutIssues = await collectLayoutIssues(page);
  const interactionIssues = await collectInteractionIssues(page);
  const termIssues = await collectTermIssues(page);
  for (const item of [...layoutIssues, ...interactionIssues, ...termIssues]) {
    issues.push({ width, page: pageName, path, state, ...item });
  }
}

async function waitForLayout(page) {
  await page.waitForFunction(() => !document.querySelector(".el-loading-mask"), null, { timeout: 8000 });
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
}

async function auditEvaluationsTabs(page, width) {
  for (const tab of TABBED["/evaluations"]) {
    if (tab === "报告详情") {
      // 报告页签需先有已完成的评测任务：进「评测记录」点第一条「查看报告」（只读）。
      await page.getByRole("tab", { name: "评测记录" }).click();
      const reportButtons = page.getByRole("button", { name: "查看报告", exact:true });
      await waitForLayout(page);
      if (!requireEvaluation && !(await reportButtons.count())) {
        incomplete.push(`${width}px 未找到报告，未检查报告和样本抽屉`);
        continue;
      }
      await reportButtons.first().waitFor({ timeout: 8000 });
      await reportButtons.first().click();
      await page.locator(".report-summary").waitFor({ timeout: 8000 });
    } else {
      await page.getByRole("tab", { name: tab, exact: true }).click();
    }
    await page.getByRole("tab", { name: tab, selected: true, exact: true }).waitFor({timeout:6000});
    await waitForLayout(page);
    const activeTab = await page.evaluate(() =>
      document.querySelector(".el-tabs__item.is-active")?.textContent?.trim(),
    );
    if (activeTab !== tab) {
      issues.push({
        width,
        page: "AI 评测中心",
        path: "/evaluations",
        state: `页签：${tab}`,
        kind: "页签点击无响应",
        text: `期望激活「${tab}」，实际激活「${activeTab || "无"}」`,
      });
    }
    await auditState(page, { width, pageName: "AI 评测中心", path: "/evaluations", state: `页签：${tab}` });

    checkedTabsAndDrawers++;
    if (tab === "报告详情") {
      const detailButtons = page.getByRole("button", { name: "详情", exact: true });
      if (!requireEvaluation && !(await detailButtons.count())) {
        incomplete.push(`${width}px 报告没有可核对的样本，未检查样本抽屉`);
        continue;
      }
      await detailButtons.first().click({ timeout: 8000 });
      const drawer = page.getByRole("dialog", { name: "查看证据与人工复核" });
      await drawer.locator(".sample-detail").waitFor({ timeout: 8000 });
      await waitForLayout(page);
      await auditState(page, {
        width,
        pageName: "AI 评测中心",
        path: "/evaluations",
        state: "页签：报告详情 / 样本详情抽屉",
      });
      checkedTabsAndDrawers++;
      await page.keyboard.press("Escape");
      await drawer.waitFor({ state: "hidden", timeout: 5000 });
    }
  }
}

for (const width of WIDTHS) {
  const page = await browser.newPage({ viewport: { width, height: 900 } });
  page.on("pageerror", error => issues.push({ width, path: page.url(), kind:"页面运行异常", text:error.message.slice(0,120) }));
  for (const [name, path] of ROUTES) {
    const response = await page.goto(`${BASE}${path}`, { waitUntil: "networkidle" });
    if (!response?.ok()) throw new Error(`页面加载失败 ${path} HTTP ${response?.status()}`);
    await page.locator("#app main").first().waitFor({ timeout: 8000 });
    // 关闭入场动画后再量尺寸，避免把缩放中的标签误判为溢出。
    await page.addStyleTag({
      content: "*,*::before,*::after{animation:none!important;transition:none!important}",
    });
    await waitForLayout(page);
    await auditState(page, { width, pageName: name, path, state: "默认页" });

    if (TABBED[path]) {
      await auditEvaluationsTabs(page, width);
    }
  }
  await page.close();
}

await browser.close();

if (issues.length) {
  console.error(`布局/术语/交互审计失败：${issues.length} 项\n${JSON.stringify(issues, null, 2)}`);
  process.exit(1);
}
if (incomplete.length) console.error(`布局审计未覆盖：${incomplete.join("，")}`);
console.log(
  `布局/术语审计${incomplete.length ? "部分完成" : "通过"}：${ROUTES.length} 个页面 × ${WIDTHS.join("/")} 宽，实际走查 ${checkedTabsAndDrawers} 个内部页签/抽屉状态，已检查范围未发现字段或页面溢出、英文术语、禁用导航、无原因禁用操作`,
);
