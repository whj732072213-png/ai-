/**
 * 方案 72 · 全平台按钮清单与安全点击审计（只读）
 *
 * 目的：在清空/重建最新 Web 自动化数据后，对生产平台 17 个页面（含工作台）的可见按钮做
 * 「全量造册 + 安全点击验证」：
 *   - 只读/导航/筛选/弹层/抽屉类按钮：真实点击，断言产生了 URL / 弹层 / 文本 / 布局 / API GET 变化；
 *   - 写操作按钮：点击前已用请求拦截器挡住所有非 GET /api 请求，记录其发起的请求与确认弹层，
 *     不改库；真实写路径由平台/Mock/Directus 长链覆盖。
 *   - 全局导航（侧栏/顶栏/帮助）单列；工作台展开态（质疑点/资产矩阵/最近操作/任务抽屉）单列；
 *     评测中心各页签单列。
 *
 * 运行（生产 8000，需最新构建与最终数据）：
 *   cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/plan72-global-button-audit.mjs
 * 调试：ATP_AUDIT_LIMIT=20 ... node scripts/plan72-global-button-audit.mjs
 *       ATP_AUDIT_CONTEXTS=home,global ... node ...
 * 证据：docs/test-reports/review/20261215-workbench-impact-web-e2e-rebuild/button-audit/
 * 快照：每个审计上下文一张 1440×900 初始截屏；失败/无效果动作另存截图。
 * 已知限制：选择器含 [tabindex="0"]，会收集到 Element Plus 输入框（.el-select__input/.el-input__inner）；
 * 它们会表现为 click timeout/NO_EFFECT，按按钮口径统计时需排除 tag=INPUT（详见 button-audit.md §3）。
 *
 * 安全边界：非 GET /api 请求一律 abort；跨域 http(s) 请求一律 abort；下载取消；
 * 文件选择器只清空不选文件；JS dialog 一律 dismiss；新窗口立即关闭。审计结束后校验项目/资产/执行记录计数未变化。
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "../..");
const BASE = (process.env.ATP_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const BASE_ORIGIN = new URL(BASE).origin;
const PROJECT_ID = Number(process.env.ATP_AUDIT_PROJECT_ID || 6);
const OUT = path.resolve(
  process.env.ATP_AUDIT_OUT ||
    path.join(ROOT, "docs", "test-reports", "review", "20261215-workbench-impact-web-e2e-rebuild", "button-audit"),
);
const LIMIT = Number(process.env.ATP_AUDIT_LIMIT || 0);
const ONLY = new Set(
  String(process.env.ATP_AUDIT_CONTEXTS || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean),
);
fs.mkdirSync(OUT, { recursive: true });
fs.mkdirSync(path.join(OUT, "contexts"), { recursive: true });
fs.mkdirSync(path.join(OUT, "problems"), { recursive: true });

const LABEL_MAX = 160;
const norm = (s) => String(s ?? "").replace(/\s+/g, " ").trim();
const hash = (s) => createHash("sha256").update(String(s)).digest("hex").slice(0, 16);
const slug = (s) =>
  String(s)
    .replace(/[\\/:*?"<>|]+/g, "_")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 70) || "item";

// ------------------------------ 上下文定义 ------------------------------
/**
 * prepare(page) 只在刚打开页面后执行；rootMode 决定审计哪一块可见控件。
 * rootMode: main（主内容区）/ global（不在 main 中的全局控件）/ drawer（当前可见抽屉）。
 */
const CONTEXTS = [
  {
    id: "global",
    title: "全局导航与顶栏（侧栏/品牌/折叠/帮助）",
    route: "/",
    rootMode: "global",
  },
  {
    id: "home",
    title: "工作台首页（默认真实状态）",
    route: "/",
    rootMode: "main",
  },
  {
    id: "home-gov",
    title: "工作台（展开开放质疑点 5 类）",
    route: "/",
    rootMode: "selector",
    rootSelector: "#gov-detail",
    prepare: async (page) => {
      await page.getByRole("button", { name: "展开质疑点明细", exact: true }).click();
      await page.locator("#gov-detail").waitFor({ timeout: 8000 });
    },
  },
  {
    id: "home-matrix",
    title: "工作台（展开资产全部状态矩阵）",
    route: "/",
    rootMode: "selector",
    rootSelector: ".asset-matrix",
    prepare: async (page) => {
      await page.getByRole("button", { name: "展开全部状态", exact: true }).click();
      await page.locator(".asset-matrix").waitFor({ timeout: 8000 });
    },
  },
  {
    id: "home-recent-ops",
    title: "工作台（最近操作 Tab）",
    route: "/",
    rootMode: "selector",
    rootSelector: ".card.recent",
    prepare: async (page) => {
      await page.getByRole("tab", { name: "最近操作", exact: true }).click();
      await page.waitForTimeout(500);
    },
  },
  {
    id: "home-jobs",
    title: "工作台（运行中任务抽屉）",
    route: "/",
    rootMode: "drawer",
    prepare: async (page) => {
      await page.getByRole("button", { name: "查看运行中任务详情", exact: true }).click();
      await page.locator(".jobs-drawer-body").waitFor({ timeout: 8000 });
    },
  },
  {
    id: "help",
    title: "帮助与术语抽屉",
    route: "/",
    rootMode: "drawer",
    prepare: async (page) => {
      await page.getByRole("button", { name: "帮助与术语", exact: true }).click();
      await page.locator(".el-drawer:visible").waitFor({ timeout: 8000 });
    },
  },
  { id: "page-projects", title: "项目管理", route: "/projects", rootMode: "main" },
  { id: "page-documents", title: "文档中心（全部项目）", route: "/documents?project_id=0", rootMode: "main" },
  {
    id: "page-requirements",
    title: "AI 需求分析（全部项目 / 全部复核状态）",
    route: "/requirements?project_id=0&review_status=all",
    rootMode: "main",
  },
  {
    id: "page-testpoints",
    title: "测试点管理（全部项目 / 全部状态）",
    route: "/testpoints?project_id=0&review_status=all",
    rootMode: "main",
  },
  {
    id: "page-testcases",
    title: "测试用例管理（全部项目 / 全部状态）",
    route: "/testcases?project_id=0&status=all",
    rootMode: "main",
  },
  { id: "page-evaluations", title: "AI 评测中心（概览）", route: "/evaluations", rootMode: "main" },
  {
    id: "eval-tasks",
    title: "AI 评测中心（评测任务 Tab）",
    route: "/evaluations",
    rootMode: "selector",
    rootSelector: ".el-tab-pane",
    prepare: async (page) => {
      await page.getByRole("tab", { name: "评测任务", exact: true }).click();
      await page.waitForTimeout(500);
    },
  },
  {
    id: "eval-golden",
    title: "AI 评测中心（金标数据集 Tab）",
    route: "/evaluations",
    rootMode: "selector",
    rootSelector: ".el-tab-pane",
    prepare: async (page) => {
      await page.getByRole("tab", { name: "金标数据集", exact: true }).click();
      await page.waitForTimeout(500);
    },
  },
  {
    id: "eval-report",
    title: "AI 评测中心（评测报告 Tab）",
    route: "/evaluations",
    rootMode: "selector",
    rootSelector: ".el-tab-pane",
    prepare: async (page) => {
      await page.getByRole("tab", { name: "评测报告", exact: true }).click();
      await page.waitForTimeout(500);
    },
  },
  {
    id: "eval-sample",
    title: "AI 评测中心（抽样复核 Tab）",
    route: "/evaluations",
    rootMode: "selector",
    rootSelector: ".el-tab-pane",
    prepare: async (page) => {
      await page.getByRole("tab", { name: "抽样复核（可选）", exact: true }).click();
      await page.waitForTimeout(500);
    },
  },
  {
    id: "page-e2e-environments",
    title: "Web 测试环境（全部项目）",
    route: "/e2e/environments?project_id=0",
    rootMode: "main",
  },
  {
    id: "page-e2e-scenarios",
    title: "Web 测试场景（全部项目）",
    route: "/e2e/scenarios?project_id=0",
    rootMode: "main",
  },
  {
    id: "page-e2e-source",
    title: "Web 智能发现（平台自测项目）",
    route: `/e2e/source?project_id=${PROJECT_ID}`,
    rootMode: "main",
  },
  {
    id: "page-e2e-suites",
    title: "Web 测试套件（全部项目）",
    route: "/e2e/suites?project_id=0",
    rootMode: "main",
  },
  {
    id: "page-e2e-runs",
    title: "Web 执行记录（全部项目）",
    route: "/e2e/runs?project_id=0",
    rootMode: "main",
  },
  {
    id: "page-executions",
    title: "接口执行中心（全部项目）",
    route: "/executions?project_id=0",
    rootMode: "main",
  },
  { id: "page-reports", title: "需求覆盖报告", route: "/reports", rootMode: "main" },
  { id: "page-quality", title: "质量检查", route: "/quality", rootMode: "main" },
  {
    id: "page-environments",
    title: "接口环境管理（全部项目）",
    route: "/environments?project_id=0",
    rootMode: "main",
  },
  { id: "page-ai-config", title: "AI 配置", route: "/ai-config", rootMode: "main" },
].filter((ctx) => !ONLY.size || ONLY.has(ctx.id));

const SELECTOR =
  'button, a[href], [role="button"], [role="tab"], [role="menuitem"], [role="link"], [tabindex="0"]';

// ------------------------------ 浏览器内工具 ------------------------------
async function collectControls(page, rootMode, rootSelector = "") {
  return page.evaluate(
    ({ selector, rootMode, rootSelector, labelMax }) => {
      const isVisible = (el) => {
        if (!el || !el.getClientRects) return false;
        const style = getComputedStyle(el);
        if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && el.getClientRects().length > 0;
      };
      let root = document;
      if (rootMode === "drawer") {
        const drawers = [...document.querySelectorAll(".el-drawer")].filter(isVisible);
        root = drawers[drawers.length - 1] || null;
        if (!root) return { controls: [], other: { selects: 0, inputs: 0, checkboxes: 0 } };
      } else if (rootMode === "selector") {
        const candidates = [...document.querySelectorAll(rootSelector || ".never-match")].filter(isVisible);
        root = candidates[candidates.length - 1] || null;
        if (!root) return { controls: [], other: { selects: 0, inputs: 0, checkboxes: 0 } };
      }
      let nodes = [...root.querySelectorAll(selector)].filter(isVisible).filter((el) => !el.classList.contains("skip-link"));
      if (rootMode === "global") {
        nodes = nodes.filter((el) => !el.closest("main"));
      } else if (rootMode === "main") {
        nodes = nodes.filter((el) => !!el.closest("main"));
      }
      nodes = nodes.filter((el) => !el.closest(".el-drawer,.el-dialog,.el-message-box") || rootMode === "drawer");
      // 去掉被其他已选可交互祖先包含的重复节点（保留最外层交互元素）
      const selected = new Set(nodes);
      nodes = nodes.filter((el) => {
        let p = el.parentElement;
        while (p) {
          if (selected.has(p)) return false;
          p = p.parentElement;
        }
        return true;
      });
      nodes.forEach((el, index) => el.setAttribute("data-atp-audit", `c${index}`));
      const controls = nodes.map((el) => {
        const text = String(el.innerText || "").replace(/\s+/g, " ").trim();
        const aria = el.getAttribute("aria-label") || "";
        const title = el.getAttribute("title") || "";
        return {
          id: el.getAttribute("data-atp-audit"),
          tag: el.tagName,
          role: el.getAttribute("role") || "",
          text: text.slice(0, labelMax),
          textFullLen: text.length,
          aria,
          title,
          href: el.getAttribute("href") || "",
          disabled: !!el.disabled || el.getAttribute("aria-disabled") === "true" || el.classList.contains("is-disabled"),
          selected: el.getAttribute("aria-selected") === "true" || /(^|\s)(is-active|active|on)(\s|$)/.test(String(el.className || "")),
          type: el.getAttribute("type") || "",
          className: typeof el.className === "string" ? el.className.slice(0, 120) : "",
        };
      });
      const rootEl = root === document ? document.body : root;
      const other = {
        selects: [...rootEl.querySelectorAll(".el-select")].filter(isVisible).length,
        inputs: [...rootEl.querySelectorAll("input, textarea")].filter(isVisible).length,
        checkboxes: [...rootEl.querySelectorAll('input[type="checkbox"]')].filter(isVisible).length,
      };
      return { controls, other };
    },
    { selector: SELECTOR, rootMode, rootSelector, labelMax: LABEL_MAX },
  );
}

async function snapshot(page) {
  return page.evaluate(() => {
    const isVisible = (el) => {
      if (!el || !el.getClientRects) return false;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0 && el.getClientRects().length > 0;
    };
    const countVisible = (sel) => [...document.querySelectorAll(sel)].filter(isVisible).length;
    const aside = document.querySelector("aside");
    const main = document.querySelector("main");
    const controls = [...document.querySelectorAll('button, a[href], [role="button"], [role="tab"], [role="menuitem"], [role="link"], [tabindex="0"]')].filter(isVisible).length;
    const overlays = {
      dialog: countVisible(".el-dialog"),
      drawer: countVisible(".el-drawer"),
      messageBox: countVisible(".el-message-box"),
      popover: countVisible(".el-popover"),
      selectDropdown: countVisible(".el-select-dropdown"),
      dropdownMenu: countVisible(".el-dropdown-menu"),
      picker: countVisible(".el-picker-panel"),
      message: countVisible(".el-message"),
    };
    const text = document.body ? document.body.innerText || "" : "";
    return {
      url: location.href,
      text,
      textLength: text.length,
      controls,
      overlays,
      asideWidth: aside ? Math.round(aside.getBoundingClientRect().width) : 0,
      mainWidth: main ? Math.round(main.getBoundingClientRect().width) : 0,
      windowScrollY: Math.round(window.scrollY),
    };
  });
}

const OVERLAY_KEYS = ["dialog", "drawer", "messageBox", "popover", "selectDropdown", "dropdownMenu", "picker", "message"];

// ------------------------------ 上下文/页面工具 ------------------------------
function mkState() {
  return {
    blocked: [],
    apiGets: [],
    fileChooser: 0,
    jsDialogs: [],
    downloads: [],
    popups: [],
    pageErrors: [],
    consoleErrors: [],
    crossOrigin: [],
  };
}

async function createTrackedPage(browser) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    deviceScaleFactor: 1,
    colorScheme: "light",
    acceptDownloads: true,
  });
  const state = mkState();
  await context.route("**/*", async (route) => {
    const request = route.request();
    const url = request.url();
    let parsed;
    try {
      parsed = new URL(url);
    } catch {
      return route.continue();
    }
    if (!["http:", "https:"].includes(parsed.protocol)) return route.continue();
    if (parsed.origin !== BASE_ORIGIN) {
      state.crossOrigin.push({ method: request.method(), url });
      return route.abort();
    }
    if (request.method() !== "GET" && request.method() !== "HEAD") {
      state.blocked.push({ method: request.method(), url: parsed.pathname + parsed.search });
      return route.abort();
    }
    return route.continue();
  });
  const page = await context.newPage();
  page.on("request", (request) => {
    if (request.method() === "GET" && request.url().startsWith(`${BASE}/api/`)) {
      state.apiGets.push(request.url().replace(BASE, ""));
    }
  });
  page.on("filechooser", async (chooser) => {
    state.fileChooser += 1;
    await chooser.setFiles([]).catch(() => {});
  });
  page.on("dialog", async (dialog) => {
    state.jsDialogs.push({ type: dialog.type(), message: dialog.message() });
    await dialog.dismiss().catch(() => {});
  });
  page.on("download", async (download) => {
    state.downloads.push(download.suggestedFilename());
    await download.cancel().catch(() => {});
  });
  page.on("pageerror", (error) => state.pageErrors.push(String(error)));
  page.on("console", (message) => {
    if (message.type() === "error") state.consoleErrors.push(message.text());
  });
  context.on("page", async (extra) => {
    if (extra === page) return;
    state.popups.push(extra.url());
    await extra.close().catch(() => {});
  });
  return { context, page, state };
}

function resetState(state) {
  state.blocked = [];
  state.apiGets = [];
  state.fileChooser = 0;
  state.jsDialogs = [];
  state.downloads = [];
  state.popups = [];
  state.pageErrors = [];
  state.consoleErrors = [];
  state.crossOrigin = [];
}

async function openPrepared(page, def) {
  await page.goto(new URL(def.route, BASE).href, { waitUntil: "domcontentloaded", timeout: 30000 });
  await page.waitForSelector("main", { timeout: 15000 });
  await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(550);
  if (def.prepare) {
    await def.prepare(page);
    await page.waitForTimeout(250);
  }
  await page.waitForTimeout(150);
}

function labelOf(c) {
  return c.text || c.aria || c.title || c.className || c.tag;
}

function signatureOf(c) {
  return [c.tag, c.role || "", labelOf(c), c.href || "", c.disabled ? "disabled" : "enabled", c.selected ? "selected" : "unselected", c.type || ""].join("::");
}

function overlayCount(overlays) {
  return OVERLAY_KEYS.reduce((sum, key) => sum + (overlays[key] || 0), 0);
}

function describeEffect(before, after, state) {
  const parts = [];
  if (before.url !== after.url) parts.push(`URL→${after.url.replace(BASE, "")}`);
  const changedOverlays = OVERLAY_KEYS.filter((key) => (after.overlays[key] || 0) > (before.overlays[key] || 0));
  const closedOverlays = OVERLAY_KEYS.filter((key) => (after.overlays[key] || 0) < (before.overlays[key] || 0));
  if (changedOverlays.length) parts.push(`打开 ${changedOverlays.map((k) => `${k}+${(after.overlays[k] || 0) - (before.overlays[k] || 0)}`).join(",")}`);
  if (closedOverlays.length) parts.push(`关闭 ${closedOverlays.join(",")}`);
  if (before.text !== after.text && !parts.length) parts.push(`文本变化(${before.textLength}→${after.textLength})`);
  else if (before.text !== after.text) parts.push(`文本变化`);
  if (before.controls !== after.controls) parts.push(`控件数 ${before.controls}→${after.controls}`);
  if (before.asideWidth !== after.asideWidth) parts.push(`侧栏宽 ${before.asideWidth}→${after.asideWidth}`);
  if (before.mainWidth !== after.mainWidth) parts.push(`主区宽 ${before.mainWidth}→${after.mainWidth}`);
  if (before.windowScrollY !== after.windowScrollY) parts.push(`滚动 ${before.windowScrollY}→${after.windowScrollY}`);
  if (state.apiGets.length) parts.push(`GET×${state.apiGets.length}`);
  if (state.blocked.length) parts.push(`拦截非GET×${state.blocked.length}`);
  if (state.fileChooser) parts.push("文件选择器");
  if (state.jsDialogs.length) parts.push(`JS弹窗×${state.jsDialogs.length}`);
  if (state.downloads.length) parts.push(`下载×${state.downloads.length}`);
  if (state.popups.length) parts.push(`新窗口×${state.popups.length}`);
  return parts;
}

async function runContext(browser, def, summary) {
  const ctxLog = { id: def.id, title: def.title, route: def.route, rootMode: def.rootMode, rootSelector: def.rootSelector || "", inventory: [], groups: [], results: [], other: {}, errors: [] };
  // 1) 发现页：清单 + 初始截图
  {
    const { context, page, state } = await createTrackedPage(browser);
    try {
      await openPrepared(page, def);
      const inv = await collectControls(page, def.rootMode, def.rootSelector);
      ctxLog.other = inv.other;
      const map = new Map();
      for (const c of inv.controls) {
        c.signature = signatureOf(c);
        c.label = labelOf(c);
        const key = c.signature;
        if (!map.has(key)) map.set(key, { ...c, count: 0 });
        map.get(key).count += 1;
      }
      ctxLog.inventory = inv.controls.map((c) => ({
        id: c.id,
        label: c.label,
        tag: c.tag,
        role: c.role,
        text: c.text,
        aria: c.aria,
        title: c.title,
        href: c.href,
        disabled: c.disabled,
        selected: c.selected,
        signature: c.signature,
      }));
      ctxLog.groups = [...map.values()].map((g) => ({
        signature: g.signature,
        label: g.label,
        tag: g.tag,
        role: g.role,
        text: g.text,
        aria: g.aria,
        disabled: g.disabled,
        selected: g.selected,
        href: g.href,
        count: g.count,
      }));
      ctxLog.initial = {
        url: page.url().replace(BASE, ""),
        controls: inv.controls.length,
        other: inv.other,
        errors: [...state.pageErrors],
        consoleErrors: [...state.consoleErrors],
        crossOrigin: [...state.crossOrigin],
      };
      await page.screenshot({ path: path.join(OUT, "contexts", `${def.id}.png`) }).catch(() => {});
      summary.contexts.push({
        id: def.id,
        title: def.title,
        route: def.route,
        controls: inv.controls.length,
        groups: map.size,
        other: inv.other,
        initialErrors: state.pageErrors.length,
        crossOrigin: state.crossOrigin.length,
      });
      console.log(`[discover] ${def.id}: ${inv.controls.length} controls / ${map.size} groups`);
    } catch (error) {
      ctxLog.errors.push(`discover: ${error.message}`);
      console.error(`[discover-fail] ${def.id}: ${error.message.split("\n")[0]}`);
    } finally {
      await context.close().catch(() => {});
    }
  }

  // 2) 每个唯一控件组：全新 context 重新打开 → 点击 → 采集效果
  let actionCount = 0;
  for (const group of ctxLog.groups) {
    if (LIMIT && actionCount >= LIMIT) break;
    actionCount += 1;
    const row = {
      context: def.id,
      label: group.label,
      tag: group.tag,
      role: group.role,
      text: group.text,
      aria: group.aria,
      href: group.href,
      count: group.count,
      disabled: group.disabled,
      selected: group.selected,
      status: "",
      detail: "",
      blocked: [],
      apiGets: [],
      fileChooser: 0,
      jsDialogs: [],
      downloads: [],
      popups: [],
      pageErrors: [],
      consoleErrors: [],
      crossOrigin: [],
    };
    if (group.disabled) {
      row.status = "DISABLED";
      row.detail = "按钮在审计上下文中为禁用状态，未点击";
      ctxLog.results.push(row);
      continue;
    }
    let context;
    try {
      const tracked = await createTrackedPage(browser);
      context = tracked.context;
      const { page, state } = tracked;
      await openPrepared(page, def);
      const inv = await collectControls(page, def.rootMode, def.rootSelector);
      const target = inv.controls.find((c) => signatureOf(c) === group.signature);
      if (!target) {
        row.status = "MISSING";
        row.detail = "同一上下文重新打开后未找到该控件（数据状态可能不同）";
        ctxLog.results.push(row);
        await context.close().catch(() => {});
        continue;
      }
      const before = await snapshot(page);
      resetState(state);
      const clickTarget = page.locator(`[data-atp-audit="${target.id}"]`);
      await clickTarget.click({ timeout: 6000 });
      await page.waitForTimeout(500);
      await page.waitForLoadState("networkidle", { timeout: 2000 }).catch(() => {});
      await page.waitForTimeout(250);
      const after = await snapshot(page);
      const effect = describeEffect(before, after, state);
      row.blocked = [...state.blocked];
      row.apiGets = [...state.apiGets];
      row.fileChooser = state.fileChooser;
      row.jsDialogs = [...state.jsDialogs];
      row.downloads = [...state.downloads];
      row.popups = [...state.popups];
      row.pageErrors = [...state.pageErrors];
      row.consoleErrors = [...state.consoleErrors];
      row.crossOrigin = [...state.crossOrigin];
      row.beforeUrl = before.url.replace(BASE, "");
      row.afterUrl = after.url.replace(BASE, "");

      const hrefPath = group.href ? new URL(group.href, BASE).pathname : "";
      const currentPath = new URL(before.url).pathname;
      const sameRouteLink = group.tag === "A" && hrefPath && hrefPath === currentPath;
      const expectedNoop = group.label.includes("跳到主要内容") || sameRouteLink || (group.role === "tab" && group.selected);
      if (state.blocked.length) {
        row.status = "BLOCKED_NON_GET";
        row.detail = `按钮触发了非 GET API 请求（${state.blocked.map((x) => `${x.method} ${x.url}`).join("、")}）已被审计拦截；UI 侧效果：${effect.join("、") || "无"}`;
      } else if (effect.length) {
        row.status = "PASS";
        row.detail = effect.join("；");
      } else {
        row.status = expectedNoop ? "NOOP_EXPECTED" : "NO_EFFECT";
        row.detail = expectedNoop
          ? group.label.includes("跳到主要内容")
            ? "无障碍跳转链接，未检测到可见变化"
            : group.role === "tab" && group.selected
              ? "当前激活页签，点击后无可见变化"
              : "当前路由导航链接，点击后无可见变化"
          : "点击后未检测到 URL/弹层/文本/布局/API GET/下载/文件选择器变化";
      }
      if (["NO_EFFECT", "MISSING", "ERROR"].includes(row.status)) {
        const file = `${slug(def.id)}__${slug(group.label)}__${row.status}.png`;
        await page.screenshot({ path: path.join(OUT, "problems", file) }).catch(() => {});
      }
      ctxLog.results.push(row);
      console.log(`[${row.status}] ${def.id} :: ${group.label}${row.detail ? " — " + row.detail.slice(0, 120) : ""}`);
    } catch (error) {
      row.status = "ERROR";
      row.detail = error.message.split("\n")[0];
      ctxLog.results.push(row);
      console.log(`[ERROR] ${def.id} :: ${group.label} — ${row.detail}`);
    } finally {
      if (context) await context.close().catch(() => {});
    }
  }
  summary.results.push(...ctxLog.results);
  return ctxLog;
}

// ------------------------------ 主流程 ------------------------------
const browser = await chromium.launch({ headless: true });
const startedAt = new Date().toISOString();
const summary = {
  kind: "plan72-global-button-audit",
  startedAt,
  base: BASE,
  projectId: PROJECT_ID,
  contexts: [],
  results: [],
  other: { skippedNotes: "下拉框/输入框/复选框/开关与抽屉内深层按钮不在本脚本逐一点击范围；写 APIs 被拦截，写路径由平台/Mock/Directus 长链与后端测试覆盖；无障碍 skip-link 不参与点击；展开态/页签上下文只审计新增区块，避免与默认页重复。" },
};

const before = await (async () => {
  try {
    const res = await fetch(`${BASE}/api/dashboard/summary`);
    const data = await res.json();
    return {
      assets: data.assets,
      e2e: data.e2e,
      projectCount: data.projects?.length ?? null,
      generatedAt: data.generated_at,
    };
  } catch {
    return null;
  }
})();

const ctxLogs = [];
for (const def of CONTEXTS) {
  // eslint-disable-next-line no-await-in-loop
  const log = await runContext(browser, def, summary);
  ctxLogs.push(log);
}

const after = await (async () => {
  try {
    const res = await fetch(`${BASE}/api/dashboard/summary`);
    const data = await res.json();
    return {
      assets: data.assets,
      e2e: data.e2e,
      projectCount: data.projects?.length ?? null,
      generatedAt: data.generated_at,
    };
  } catch {
    return null;
  }
})();

const counts = {};
for (const row of summary.results) counts[row.status] = (counts[row.status] || 0) + 1;
summary.summary = {
  finishedAt: new Date().toISOString(),
  contexts: summary.contexts.length,
  contextsWithErrors: summary.contexts.filter((c) => c.initialErrors).length,
  uniqueGroups: summary.results.length,
  totalVisibleControlInstances: summary.contexts.reduce((sum, c) => sum + c.controls, 0),
  statusCounts: counts,
  before,
  after,
  dataStable: JSON.stringify(before && { assets: before.assets, e2e: before.e2e, projectCount: before.projectCount }) === JSON.stringify(after && { assets: after.assets, e2e: after.e2e, projectCount: after.projectCount }),
  noEffect: summary.results.filter((r) => r.status === "NO_EFFECT"),
  blocked: summary.results.filter((r) => r.status === "BLOCKED_NON_GET"),
  errors: summary.results.filter((r) => r.status === "ERROR"),
  missing: summary.results.filter((r) => r.status === "MISSING"),
};

const jsonPath = path.join(OUT, `button-audit-${Date.now()}.json`);
fs.writeFileSync(jsonPath, JSON.stringify({ ...summary, contexts: ctxLogs }, null, 2));

// Markdown 摘要
const lines = [];
lines.push("# 全平台按钮清单与安全点击审计（方案 72）");
lines.push("");
lines.push(`- 目标：${BASE}`);
lines.push(`- 开始：${startedAt}`);
lines.push(`- 上下文：${summary.summary.contexts}；唯一控件组：${summary.summary.uniqueGroups}；可见控件实例：${summary.summary.totalVisibleControlInstances}`);
lines.push(`- 结果分布：${Object.entries(counts).map(([k, v]) => `${k}=${v}`).join(" / ")}`);
lines.push(`- 数据前后稳定（summary 对比）：${summary.summary.dataStable ? "是" : "否，请人工复核"}`);
lines.push("");
lines.push("## 上下文清单");
lines.push("");
lines.push("| 上下文 | 路由 | 可见控件实例 | 唯一控件组 | 输入/选择/复选 | 初始 JS 错误 |");
lines.push("|---|---|---:|---:|---|---|");
for (const c of summary.contexts) {
  lines.push(`| ${c.title} | \`${c.route}\` | ${c.controls} | ${c.groups} | ${c.other?.inputs ?? 0}/${c.other?.selects ?? 0}/${c.other?.checkboxes ?? 0} | ${c.initialErrors} |`);
}
lines.push("");
lines.push("## 非 PASS 结果");
lines.push("");
lines.push("| 上下文 | 控件 | 状态 | 说明 |");
lines.push("|---|---|---|---|");
for (const r of summary.results.filter((r) => !["PASS", "NOOP_EXPECTED", "DISABLED"].includes(r.status))) {
  lines.push(`| ${r.context} | ${String(r.label).replace(/\|/g, "\\|")} | ${r.status} | ${String(r.detail).replace(/\|/g, "\\|").slice(0, 200)} |`);
}
lines.push("");
lines.push("> 写操作按钮（非 GET API）已被拦截，未改库；真实写路径由平台/Mock/Directus 长链、平台业务链与后端测试覆盖。");
lines.push(`> JSON：\`${path.relative(ROOT, jsonPath)}\``);
fs.writeFileSync(path.join(OUT, `button-audit-summary-${Date.now()}.md`), lines.join("\n"));
fs.writeFileSync(path.join(OUT, "latest.json"), JSON.stringify({ ...summary, contexts: ctxLogs }, null, 2));
console.log(`\nDONE ${jsonPath}`);
console.log(JSON.stringify(summary.summary.statusCounts));
await browser.close();
