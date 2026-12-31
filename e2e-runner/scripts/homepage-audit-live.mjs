/**
 * 方案 71 · 工作台首页 2.0 真实数据一致性与交互/UI 实测审计（只读；不写库、不触发业务写操作）。
 *
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/homepage-audit-live.mjs
 * 可选环境变量：
 *   ATP_BASE_URL      生产地址（默认 http://127.0.0.1:8000，只读）
 *   ATP_SANDBOX_URL   沙箱地址（默认 http://127.0.0.1:8100，只读；用于 50 条边界/待恢复任务观察）
 *   ATP_DB            生产 SQLite 只读路径（默认 backend/storage/autotest.db）
 *   ATP_SANDBOX_DB    沙箱 SQLite 只读路径（默认 backend/storage/e2e-sandbox/autotest.db）
 *   ATP_AUDIT_SKIP_AI 设为 1 时跳过真实 AI 连接检测（默认执行一次只读连接检测，不写库）
 *   ATP_STRICT        设为 1 时，若契约检查有 FAIL 则以退出码 1 结束（默认 0，便于重复审计）
 *
 * 只读保证：
 * - 所有 SQLite 查询使用 `sqlite3 -readonly`；
 * - 浏览器内仅点击导航/抽屉/筛选/只读刷新；设备取消/重试与 AI 失败、进度、删除等状态全部用 route 拦截模拟，不落库；
 * - 不运行 E2E 套件、不创建 run、不点击任何写操作确认按钮；
 * - 唯一真实写外呼：AI「检测连接」→ POST /api/ai/test-connection（max_tokens=1，不写库；可用 ATP_AUDIT_SKIP_AI=1 关闭）。
 *
 * 输出：
 * - docs/test-reports/review/20261215-homepage-audit/live/audit-live.json（全部指标/入口/状态/UI/a11y 原始结果）
 * - docs/test-reports/review/20261215-homepage-audit/live/raw/*.json（API 快照）
 * - docs/test-reports/review/20261215-homepage-audit/live/screenshots/*.png（截图）
 */
import { chromium } from "playwright";
import { mkdir, writeFile } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const OUT = path.join(ROOT, "docs/test-reports/review/20261215-homepage-audit/live");
const SHOTS = path.join(OUT, "screenshots");
const RAW = path.join(OUT, "raw");
const BASE = (process.env.ATP_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const SANDBOX = (process.env.ATP_SANDBOX_URL || "http://127.0.0.1:8100").replace(/\/$/, "");
const DB = process.env.ATP_DB || path.join(ROOT, "backend/storage/autotest.db");
const SANDBOX_DB = process.env.ATP_SANDBOX_DB || path.join(ROOT, "backend/storage/e2e-sandbox/autotest.db");
const SKIP_AI = process.env.ATP_AUDIT_SKIP_AI === "1";
const SKIP_ENTRIES = process.env.ATP_AUDIT_SKIP_ENTRIES === "1";
const STRICT = process.env.ATP_STRICT === "1";
await mkdir(SHOTS, { recursive: true });
await mkdir(RAW, { recursive: true });

const results = [];
const findings = [];
const audit = {
  generatedAt: new Date().toISOString(),
  base: BASE,
  sandbox: SANDBOX,
  checks: results,
  findings,
  api: {},
  sql: {},
  reconciliation: [],
  dom: {},
  entries: [],
  interactions: {},
  states: {},
  boundary: {},
  ui: {},
  a11y: {},
  sandboxAudit: {},
};
const failures = [];
function check(name, ok, detail = "", extra = {}) {
  results.push({ name, ok: !!ok, detail, ...extra });
  if (!ok) failures.push({ name, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? ` — ${detail}` : ""}`);
}
/** 增量落盘（中途失败也保留已完成部分）。 */
async function flushAudit(tag) {
  audit.flushedAt = new Date().toISOString();
  audit.flushedTag = tag;
  try {
    await writeFile(path.join(OUT, "audit-live.json"), JSON.stringify({ ...audit, findings, summary: { checks: results.length, passed: results.filter((r) => r.ok).length, failed: results.filter((r) => !r.ok).length, entries: audit.entries.length, entriesFailed: audit.entries.filter((e) => !e.ok).length, findings: findings.length, failedChecks: failures } }, null, 2), "utf8");
  } catch (e) {
    console.log("WARN flushAudit failed:", String(e?.message || e));
  }
}
/** 记录发现（确认缺陷/待确认/设计取舍/观察）。severity: P0/P1/P2/P3；kind: defect/confirm/tradeoff/observation */
function finding(id, severity, kind, title, detail, evidence = "") {
  findings.push({ id, severity, kind, title, detail, evidence });
  console.log(`FINDING [${severity}/${kind}] ${id} ${title}`);
}

// ---------------------------------------------------------------- 基础工具
async function apiGet(pathname) {
  const res = await fetch(BASE + pathname, { headers: { Accept: "application/json" } });
  const text = await res.text();
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: res.status, body };
}
async function apiGetAbs(url) {
  const res = await fetch(url, { headers: { Accept: "application/json" } });
  const text = await res.text();
  let body = null;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: res.status, body };
}
function sqliteRaw(db, sql) {
  return execFileSync("sqlite3", ["-readonly", db, sql], { encoding: "utf8" }).trim();
}
function sqliteJson(db, sql) {
  const out = execFileSync("sqlite3", ["-readonly", "-json", db, sql], { encoding: "utf8" }).trim();
  return out ? JSON.parse(out) : [];
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function parseNum(text) {
  if (text == null) return null;
  const s = String(text).replace(/,/g, "");
  const m = s.match(/-?\d+(?:\.\d+)?/);
  return m ? Number(m[0]) : null;
}
function parsePct(text) {
  if (text == null) return null;
  const m = String(text).match(/(-?\d+(?:\.\d+)?)\s*%/);
  return m ? Number(m[1]) : null;
}

// ---------------------------------------------------------------- 浏览器上下文/页面
const browser = await chromium.launch({ headless: true });

function attachCollectors(page) {
  const state = { errors: [], apiCalls: [], requests: [], failed: [] };
  page.on("pageerror", (e) => state.errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") state.errors.push(`console: ${m.text()}`);
  });
  page.on("response", async (res) => {
    const url = res.url();
    if (!url.includes("/api/")) return;
    const entry = { method: res.request().method(), url: url.replace(/^https?:\/\/[^/]+/, ""), status: res.status() };
    try {
      const ct = res.headers()["content-type"] || "";
      if (ct.includes("application/json") && entry.method === "GET") {
        const body = await res.json();
        if (body && typeof body === "object" && !Array.isArray(body) && typeof body.total === "number") {
          entry.total = body.total;
          entry.items = Array.isArray(body.items) ? body.items.length : undefined;
        } else if (Array.isArray(body)) {
          entry.items = body.length;
          entry.array = true;
        }
      }
    } catch {
      /* 忽略非 JSON */
    }
    state.apiCalls.push(entry);
  });
  page.on("request", (req) => {
    if (req.url().includes("/api/") && req.method() !== "GET") {
      state.requests.push({ method: req.method(), url: req.url().replace(/^https?:\/\/[^/]+/, ""), postData: req.postData()?.slice(0, 300) });
    }
  });
  page.on("requestfailed", (req) => {
    state.failed.push({ url: req.url().replace(/^https?:\/\/[^/]+/, ""), failure: req.failure()?.errorText });
  });
  return state;
}

async function newSession(width = 1440, height = 900, routes = [], base = BASE) {
  const context = await browser.newContext({ viewport: { width, height }, locale: "zh-CN" });
  const page = await context.newPage();
  const col = attachCollectors(page);
  for (const [pattern, handler] of routes) await page.route(pattern, handler);
  return { context, page, ...col, base };
}

async function waitReady(page, timeout = 20000) {
  await page.waitForSelector(".focus-badge", { timeout });
  await page.waitForSelector(".q-row, .q-empty", { timeout });
  await page.waitForFunction(() => (document.querySelector(".main")?.scrollHeight || 0) > 0, null, { timeout });
  await page.waitForTimeout(500);
}

/** 进入目标页后的稳定等待：有 h1、无可见 loading mask、再等 500ms。 */
async function settleTarget(page, extraMs = 500) {
  await page.waitForLoadState("domcontentloaded");
  await page.waitForTimeout(350);
  try {
    await page.waitForFunction(
      () => {
        const masks = [...document.querySelectorAll(".el-loading-mask")].filter((e) => e.offsetParent !== null);
        const h1 = document.querySelector("h1.title, h1");
        return masks.length === 0 && !!h1;
      },
      null,
      { timeout: 12000 },
    );
  } catch {
    /* 允许慢页 */
  }
  await page.waitForTimeout(extraMs);
}

async function collectTarget(page, needles = []) {
  return page.evaluate((needles) => {
    const vis = (e) => e && e.offsetParent !== null;
    const txt = (s, root = document) => (root.querySelector(s)?.innerText || "").replace(/\s+/g, " ").trim();
    const h1 = txt("h1.title") || txt("h1");
    const pagTotal = txt(".el-pagination__total");
    const rows = [...document.querySelectorAll(".el-table__body tbody tr")].filter(vis).length;
    const tableRowTexts = [...document.querySelectorAll(".el-table__body tbody tr")]
      .filter(vis)
      .slice(0, 30)
      .map((tr) => (tr.innerText || "").replace(/\s+/g, " ").trim().slice(0, 140));
    const drawers = [...document.querySelectorAll(".el-drawer")]
      .filter(vis)
      .map((e) => ({ cls: e.className, text: (e.innerText || "").replace(/\s+/g, " ").trim().slice(0, 500) }));
    const dialogs = [...document.querySelectorAll(".el-dialog")]
      .filter(vis)
      .map((e) => ({ cls: e.className, text: (e.innerText || "").replace(/\s+/g, " ").trim().slice(0, 400) }));
    const selects = [...document.querySelectorAll(".toolbar .el-select__selected-item, .toolbar .el-select__placeholder")]
      .filter(vis)
      .map((e) => (e.innerText || "").trim())
      .filter(Boolean);
    const empty = txt(".el-empty__description") || txt(".el-empty");
    const toasts = [...document.querySelectorAll(".el-message")].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim());
    const body = (document.querySelector(".page")?.innerText || "").replace(/\s+/g, " ").trim();
    return {
      url: location.pathname + location.search,
      h1,
      pagTotal,
      rows,
      tableRowTexts,
      drawers,
      dialogs,
      selects,
      empty,
      toasts,
      needles: Object.fromEntries(needles.map((n) => [n, body.includes(n)])),
      bodySnippet: body.slice(0, 900),
    };
  }, needles);
}

/** 首页完整 DOM 采集（真实态）。 */
async function collectHome(page) {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const qa = (s) => [...document.querySelectorAll(s)];
    const vis = (e) => e && e.offsetParent !== null;
    const txt = (s, root = document) => (root.querySelector(s)?.innerText || "").replace(/\s+/g, " ").trim();
    const main = q(".main");
    const trunc = qa(".sd-page *")
      .filter((e) => vis(e) && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== "visible")
      .map((e) => ({
        tag: e.tagName,
        cls: (e.className || "").toString().slice(0, 50),
        text: (e.innerText || "").replace(/\s+/g, " ").trim().slice(0, 100),
        sw: e.scrollWidth,
        cw: e.clientWidth,
        title: e.getAttribute("title"),
      }));
    const stations = qa(".station").map((st) => ({
      key: st.getAttribute("data-asset-key"),
      label: txt(".st-label", st),
      total: txt(".st-total", st),
      totalAria: st.querySelector(".st-total")?.getAttribute("aria-label"),
      totalTitle: st.querySelector(".st-total")?.getAttribute("title"),
      chips: [...st.querySelectorAll(".st-chip")].map((c) => ({
        text: (c.innerText || "").replace(/\s+/g, " ").trim(),
        title: c.getAttribute("title"),
        cls: c.className,
      })),
    }));
    const projRows = qa(".proj-row").map((row) => {
      const meta = row.querySelector(".proj-meta");
      const name = row.querySelector(".proj-name");
      return {
        name: txt(".proj-name", row),
        nameAria: name?.getAttribute("aria-label"),
        nameTitle: name?.getAttribute("title"),
        meta: txt(".proj-meta", row),
        metaSW: meta?.scrollWidth,
        metaCW: meta?.clientWidth,
        metaTitle: meta?.getAttribute("title") || null,
        right: txt(".proj-right", row),
        rightAria: row.querySelector(".proj-right")?.getAttribute("aria-label") || null,
        rightTitle: row.querySelector(".proj-right")?.getAttribute("title") || null,
      };
    });
    const now = {
      badge: txt(".focus-badge"),
      h2: txt(".focus h2"),
      sub: txt(".focus-sub"),
      impact: txt(".focus-impact"),
      actions: qa(".focus-actions .btn").map((b) => ({ text: (b.innerText || "").trim(), aria: b.getAttribute("aria-label"), title: b.getAttribute("title") })),
      extra: txt(".focus-actions .focus-sub"),
    };
    const bars = qa(".sig-bar").map((b) => ({
      cls: b.className,
      aria: b.getAttribute("aria-label"),
      title: b.getAttribute("title"),
      color: getComputedStyle(b).backgroundColor,
      rect: (() => {
        const r = b.getBoundingClientRect();
        return { w: Math.round(r.width), h: Math.round(r.height) };
      })(),
    }));
    const pulse = {
      rate: txt(".ring-center b"),
      ringAria: q(".ring-wrap")?.getAttribute("aria-label"),
      stats: qa(".pstat").map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()),
      failAria: q(".pstat.fail")?.getAttribute("aria-label"),
      failTitle: q(".pstat.fail")?.getAttribute("title"),
      sub: txt(".pulse-sub"),
      split: txt(".pulse-split"),
      failedPill: txt(".pulse-recent .rpill.red"),
      failedPillAria: q(".pulse-recent .rpill.red")?.getAttribute("aria-label"),
      failedPillTitle: q(".pulse-recent .rpill.red")?.getAttribute("title"),
      okPill: txt(".pulse-recent .rpill.green"),
      okPillAria: q(".pulse-recent .rpill.green")?.getAttribute("aria-label"),
      infoBtnAria: q(".pulse-info-btn")?.getAttribute("aria-label"),
    };
    const queue = {
      hint: txt(".queue .card-title .card-hint"),
      tabs: qa(".qtab").map((t) => ({ text: (t.innerText || "").replace(/\s+/g, " ").trim(), aria: t.getAttribute("aria-label"), selected: t.getAttribute("aria-selected"), controls: t.getAttribute("aria-controls") })),
      rows: qa(".q-row").map((r) => ({
        visible: vis(r),
        kind: r.getAttribute("data-kind"),
        text: (r.innerText || "").replace(/\s+/g, " ").trim(),
        actionAria: r.querySelector("button")?.getAttribute("aria-label"),
        actionTitle: r.querySelector("button")?.getAttribute("title"),
      })),
      foot: txt(".q-foot"),
      govRowMeta: txt(".q-row.governance-row .q-meta"),
      govRowCount: txt(".q-row.governance-row .q-count"),
      govMoreAria: q(".q-row.governance-row .g-more")?.getAttribute("aria-label"),
      govMoreExpanded: q(".q-row.governance-row .g-more")?.getAttribute("aria-expanded"),
      govSubs: qa(".gov-sub").map((g) => (g.innerText || "").replace(/\s+/g, " ").trim()),
      govNote: txt(".gov-note"),
      empty: txt(".q-empty"),
      partialWarning: txt(".work-warning"),
    };
    const recent = {
      execHint: txt(".recent .prio-pill"),
      execRows: qa(".exec-row").map((r) => ({ visible: vis(r), text: (r.innerText || "").replace(/\s+/g, " ").trim(), aria: r.getAttribute("aria-label"), title: r.getAttribute("title") })),
      opsRows: qa(".op-row").map((r) => ({ visible: vis(r), text: (r.innerText || "").replace(/\s+/g, " ").trim(), aria: r.getAttribute("aria-label") })),
      opsNote: txt(".ops-note"),
      foot: txt(".recent-foot"),
      footBtn: txt(".recent-foot button"),
      footBtnAria: q(".recent-foot button")?.getAttribute("aria-label"),
      headBtnAria: q(".recent-head-actions button.link-btn-inline")?.getAttribute("aria-label"),
      refreshAria: q(".icon-refresh")?.getAttribute("aria-label"),
      tabs: qa(".tabs [role=tab]").map((t) => ({ text: (t.innerText || "").trim(), ariaSelected: t.getAttribute("aria-selected"), ariaControls: t.getAttribute("aria-controls"), id: t.id })),
      panels: qa("[role=tabpanel]").map((p) => ({ id: p.id, labelledby: p.getAttribute("aria-labelledby"), display: getComputedStyle(p).display })),
    };
    const resume = {
      visible: !!q(".resume") && vis(q(".resume")),
      text: txt(".resume"),
      obj: txt(".resume .trunc"),
      objTitle: q(".resume .trunc")?.getAttribute("title"),
      btnAria: q(".resume .btn")?.getAttribute("aria-label"),
      btnTitle: q(".resume .btn")?.getAttribute("title"),
    };
    const pipe = {
      sum: txt(".pipe-sum"),
      note: txt(".pipe-note"),
      matrixNote: txt(".ledger-notes"),
      allStatesAria: qa(".pipe-sum button").map((b) => ({ text: (b.innerText || "").trim(), aria: b.getAttribute("aria-label"), expanded: b.getAttribute("aria-expanded") })),
    };
    const projects = {
      headerAll: qa(".projects .card-head button").map((b) => ({ text: (b.innerText || "").replace(/\s+/g, " ").trim(), aria: b.getAttribute("aria-label") })),
      rows: projRows,
      foot: txt(".proj-foot"),
      note: txt(".proj-note"),
      noteLinks: qa(".proj-note button").map((b) => ({ text: (b.innerText || "").trim(), aria: b.getAttribute("aria-label") })),
    };
    const topbar = {
      chips: qa(".topbar-right .chip").map((c) => (c.innerText || "").replace(/\s+/g, " ").trim()),
      aiChipTitle: q(".chip-ai")?.getAttribute("title"),
      aiDetectAria: q(".chip-ai button")?.getAttribute("aria-label"),
      jobsAria: q(".topbar-right .chip button[aria-label='查看运行中任务详情']")?.getAttribute("aria-label"),
      updatedTitle: q(".chip.updated")?.getAttribute("title"),
      greet: txt(".greet-main"),
      date: txt(".date"),
    };
    const quick = qa(".quick").map((b) => ({
      text: (b.innerText || "").trim(),
      aria: b.getAttribute("aria-label"),
      title: b.getAttribute("title"),
      rect: (() => {
        const r = b.getBoundingClientRect();
        return { w: Math.round(r.width), h: Math.round(r.height) };
      })(),
    }));
    const badRefs = qa("[aria-labelledby],[aria-controls]").flatMap((e) =>
      ["aria-labelledby", "aria-controls"].flatMap((a) => {
        const v = e.getAttribute(a);
        if (!v) return [];
        return v
          .split(/\s+/)
          .filter((id) => !document.getElementById(id))
          .map((id) => ({ attr: a, target: id, on: `${e.tagName}.${(e.className || "").toString().split(" ").slice(0, 2).join(".")}` }));
      }),
    );
    const smallTargets = qa(".sd-page button, .sd-page [role=tab], .sd-page a")
      .filter(vis)
      .map((e) => {
        const r = e.getBoundingClientRect();
        return {
          cls: (e.className || "").toString().slice(0, 36),
          text: (e.innerText || e.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim().slice(0, 30),
          w: Math.round(r.width),
          h: Math.round(r.height),
        };
      })
      .filter((x) => x.w < 24 || x.h < 24);
    return {
      url: location.pathname + location.search,
      title: document.title,
      bundle: [...document.querySelectorAll("script[type=module]")].map((s) => s.src.split("/").pop()).join(","),
      viewport: { w: innerWidth, h: innerHeight },
      layout: {
        docScrollWidth: document.documentElement.scrollWidth,
        overflowX: document.documentElement.scrollWidth > innerWidth + 1,
        main: { scrollHeight: main?.scrollHeight, clientHeight: main?.clientHeight, scrollTop: main?.scrollTop },
        focus: (() => {
          const r = q(".focus")?.getBoundingClientRect();
          return r ? { top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height) } : null;
        })(),
        queue: (() => {
          const r = q(".queue")?.getBoundingClientRect();
          return r ? { top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height) } : null;
        })(),
        projects: (() => {
          const r = q(".projects")?.getBoundingClientRect();
          return r ? { top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height) } : null;
        })(),
        focusBg: q(".focus") ? getComputedStyle(q(".focus")).backgroundColor : null,
        focusShadow: q(".focus") ? getComputedStyle(q(".focus")).boxShadow : null,
        visibleExecRows: qa(".exec-row").filter(vis).length,
        visibleQueueRows: qa(".q-row").filter(vis).length,
        visibleProjRows: qa(".proj-row").filter(vis).length,
        focusScrollWidth: q(".focus")?.scrollWidth,
        focusClientWidth: q(".focus")?.clientWidth,
      },
      now,
      signal: { bars, legend: txt(".sig-legend"), note: txt(".sig-note"), containerAria: q(".focus-signal")?.getAttribute("aria-label") },
      stations,
      quick,
      pulse,
      queue,
      recent,
      resume,
      pipe,
      projects,
      topbar,
      a11y: { badRefs, smallTargets },
      trunc,
      text: {
        focus: txt(".focus"),
        pulse: txt(".pulse"),
        queue: txt(".queue"),
        recent: txt(".recent"),
        resume: txt(".resume"),
        pipeline: txt(".pipeline-card"),
        projects: txt(".projects"),
        topbar: txt(".topbar"),
        page: txt(".sd-page"),
      },
    };
  });
}

/** 运行时计算 Web 未解决异常（与 DashboardView 同规则；full=全部 run，feed=前 50 条 id 倒序）。 */
function computeUnresolved(runs) {
  const terminal = new Set(["passed", "failed", "error", "cancelled", "interrupted"]);
  const latest = new Map();
  for (const run of runs) {
    if (!terminal.has(run.status)) continue;
    const key = run.suite_id != null ? `suite:${run.suite_id}` : `run:${run.id}`;
    const prev = latest.get(key);
    const t = Date.parse(run.started_at || "") || 0;
    const pt = prev ? Date.parse(prev.started_at || "") || 0 : 0;
    if (!prev || t > pt || (t === pt && run.id > prev.id)) latest.set(key, run);
  }
  const unresolved = [...latest.values()].filter((r) => r.status === "failed" || r.status === "error");
  return {
    unresolved: unresolved.sort((a, b) => (Date.parse(b.started_at || "") || 0) - (Date.parse(a.started_at || "") || 0) || b.id - a.id),
    suiteBased: unresolved.filter((r) => r.suite_id != null),
    singleRun: unresolved.filter((r) => r.suite_id == null),
  };
}

// ================================================================ A. API / SQL 快照
console.log("\n=== A. API / SQL 快照 ===");
const apiSnap = {};
for (const [name, p] of [
  ["summary", "/api/dashboard/summary"],
  ["e2eStats", "/api/e2e/runs/stats"],
  ["runs500", "/api/e2e/runs?size=500"],
  ["executions500", "/api/executions?size=500"],
  ["projects", "/api/projects?page=1&size=500"],
  ["jobs", "/api/jobs?limit=200"],
  ["aiConfig", "/api/ai/config"],
  ["aiLogs", "/api/ai/call-logs?page=1&size=5"],
  ["reviewPage1", "/api/review-records?limit=200&lite=1"],
  ["reviewPage2", "/api/review-records?limit=200&offset=200&lite=1"],
  ["reviewPage3", "/api/review-records?limit=200&offset=400&lite=1"],
]) {
  const r = await apiGet(p);
  apiSnap[name] = r.body;
  await writeFile(path.join(RAW, `${name}.json`), JSON.stringify(r.body, null, 2), "utf8");
  if (r.status !== 200) console.log(`WARN api ${name} status=${r.status}`);
}
const summary = apiSnap.summary;
const apiTotals = {};
for (const [name, p] of [
  ["reqNeedsReview", "/api/requirements?review_status=needs_review&stale=0&project_id=0&size=1"],
  ["reqStale", "/api/requirements?review_status=all&stale=1&project_id=0&size=1"],
  ["reqApproved", "/api/requirements?review_status=approved&stale=0&project_id=0&size=1"],
  ["reqDraft", "/api/requirements?review_status=draft&stale=0&project_id=0&size=1"],
  ["reqRejected", "/api/requirements?review_status=rejected&stale=0&project_id=0&size=1"],
  ["reqAll", "/api/requirements?review_status=all&project_id=0&size=1"],
  ["reqDefault", "/api/requirements?size=1"],
  ["reqClarGeneralActionable", "/api/requirements?review_status=needs_review&stale=0&clarification_kind=general&project_id=0&size=1"],
  ["reqClarGeneralAll", "/api/requirements?review_status=all&clarification_kind=general&project_id=0&size=1"],
  ["reqClarDuplicateActionable", "/api/requirements?review_status=needs_review&stale=0&clarification_kind=duplicate&project_id=0&size=1"],
  ["reqClarDuplicateAll", "/api/requirements?review_status=all&clarification_kind=duplicate&project_id=0&size=1"],
  ["reqClarIncompleteActionable", "/api/requirements?review_status=needs_review&stale=0&clarification_kind=incomplete&project_id=0&size=1"],
  ["reqClarIncompleteAll", "/api/requirements?review_status=all&clarification_kind=incomplete&project_id=0&size=1"],
  ["reqClarInconsistencyAll", "/api/requirements?review_status=all&clarification_kind=inconsistency&project_id=0&size=1"],
  ["reqClarAmbiguityAll", "/api/requirements?review_status=all&clarification_kind=ambiguity&project_id=0&size=1"],
  ["tpNeedsReview", "/api/testpoints?review_status=needs_review&stale=0&project_id=0&size=1"],
  ["tpApproved", "/api/testpoints?review_status=approved&stale=0&project_id=0&size=1"],
  ["tpStale", "/api/testpoints?review_status=all&stale=1&project_id=0&size=1"],
  ["tpAll", "/api/testpoints?review_status=all&project_id=0&size=1"],
  ["tcNeedsReview", "/api/testcases?status=needs_review&stale=0&project_id=0&size=1"],
  ["tcDraft", "/api/testcases?status=draft&stale=0&project_id=0&size=1"],
  ["tcApproved", "/api/testcases?status=approved&stale=0&project_id=0&size=1"],
  ["tcStale", "/api/testcases?status=all&stale=1&project_id=0&size=1"],
  ["tcAll", "/api/testcases?status=all&project_id=0&size=1"],
  ["scDraft", "/api/e2e/scenarios?review_status=draft&project_id=0&size=1"],
  ["scProj6", "/api/e2e/scenarios?project_id=6&size=1"],
  ["scProj5", "/api/e2e/scenarios?project_id=5&size=1"],
  ["runsAll", "/api/e2e/runs?project_id=0&size=1"],
  ["runsUnassigned", "/api/e2e/runs?project_id=-1&size=1"],
  ["runsProj6", "/api/e2e/runs?project_id=6&size=1"],
  ["runsProj5", "/api/e2e/runs?project_id=5&size=1"],
]) {
  const r = await apiGet(p);
  apiTotals[name] = r.body?.total ?? null;
}
await writeFile(path.join(RAW, "filter-totals.json"), JSON.stringify(apiTotals, null, 2), "utf8");

const sql = {};
const countsBy = (rows, key = "status") => Object.fromEntries(rows.map((r) => [r[key] ?? "(null)", r.n]));
{
  const p = sqliteJson(DB, "select count(*) as total, sum(case when status != 'archived' then 1 else 0 end) as active from project")[0];
  sql.projects = { total: p.total, active: p.active };
  sql.documents = { total: sqliteJson(DB, "select count(*) as total from document where deleted_at is null")[0].total };
  sql.requirements = sqliteJson(
    DB,
    "select review_status as status, case when stale = 1 then 1 else 0 end as stale, count(*) as n from requirement where deleted_at is null group by 1,2",
  );
  sql.testpoints = sqliteJson(
    DB,
    "select review_status as status, case when stale = 1 then 1 else 0 end as stale, count(*) as n from test_point where deleted_at is null group by 1,2",
  );
  sql.testcases = sqliteJson(
    DB,
    "select status, case when stale = 1 then 1 else 0 end as stale, count(*) as n from test_case where deleted_at is null group by 1,2",
  );
  const asset = (rows) => {
    const out = { total: rows.reduce((s, r) => s + r.n, 0) };
    for (const r of rows) {
      const norm = r.status === "generated" ? "draft" : r.status;
      if (r.stale) {
        out[`${norm}_stale`] = (out[`${norm}_stale`] || 0) + r.n;
        out.stale_total = (out.stale_total || 0) + r.n;
      } else {
        out[norm] = (out[norm] || 0) + r.n;
      }
    }
    return out;
  };
  sql.assetCounts = {
    requirements: asset(sql.requirements),
    testpoints: asset(sql.testpoints),
    testcases: asset(sql.testcases),
  };
  // 质疑点：条数口径（与 build_clarifications 同 SQL 语义）
  const clarRows = sqliteJson(
    DB,
    `select coalesce(c.kind, 'general') as kind,
            coalesce(r.review_status, '(none)') as review_status,
            case when r.stale = 1 then 1 else 0 end as stale,
            count(*) as n
       from clarification c
       left join requirement r on r.id = c.requirement_id
      where (c.status is null or c.status not in ('resolved','closed'))
        and (c.requirement_id is null or r.deleted_at is null)
      group by 1,2,3`,
  );
  const kinds = ["inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible"];
  const byKind = Object.fromEntries(kinds.map((k) => [k, 0]));
  const scopes = { on_needs_review: 0, on_draft: 0, on_approved: 0, on_stale: 0 };
  const generalScopes = { on_needs_review: 0, on_draft: 0, on_approved: 0, on_stale: 0 };
  let generalOpen = 0;
  for (const row of clarRows) {
    const scope = row.stale ? "on_stale" : row.review_status === "needs_review" ? "on_needs_review" : row.review_status === "approved" ? "on_approved" : "on_draft";
    if (row.kind === "general") {
      generalOpen += row.n;
      generalScopes[scope] += row.n;
    } else if (row.kind in byKind) {
      byKind[row.kind] += row.n;
      scopes[scope] += row.n;
    }
  }
  sql.clarifications = {
    by_kind: byKind,
    pending_5kind: Object.values(byKind).reduce((a, b) => a + b, 0),
    general_open: generalOpen,
    general_by_scope: generalScopes,
    open_total: Object.values(byKind).reduce((a, b) => a + b, 0) + generalOpen,
    actionable_5kind: scopes.on_needs_review,
    by_scope_5kind: scopes,
  };
  // 涉及需求数口径
  const reqClar = sqliteJson(
    DB,
    `select coalesce(c.kind, 'general') as kind, count(distinct c.requirement_id) as n
       from clarification c join requirement r on r.id = c.requirement_id
      where r.deleted_at is null and (c.status is null or c.status not in ('resolved','closed'))
      group by 1`,
  );
  const reqClarAct = sqliteJson(
    DB,
    `select coalesce(c.kind, 'general') as kind, count(distinct c.requirement_id) as n
       from clarification c join requirement r on r.id = c.requirement_id
      where r.deleted_at is null and r.review_status = 'needs_review' and coalesce(r.stale,0) = 0
        and (c.status is null or c.status not in ('resolved','closed'))
      group by 1`,
  );
  sql.clarifications.requirements = Object.fromEntries(reqClar.map((r) => [r.kind, r.n]));
  sql.clarifications.requirements_actionable = Object.fromEntries(reqClarAct.map((r) => [r.kind, r.n]));
  sql.clarifications.requirements_total = reqClar.reduce((s, r) => s + r.n, 0);
  // E2E / 执行
  const runs30 = sqliteJson(
    DB,
    "select status, count(*) as n, sum(passed_count) as p, sum(failed_count) as f, sum(error_count) as e, sum(blocked_count+skipped_count) as s from e2e_run where started_at >= datetime('now','-30 days') group by 1",
  );
  const runsAll = sqliteJson(DB, "select status, count(*) as n from e2e_run group by 1");
  sql.e2e = {
    runs30d_by_status: countsBy(runs30),
    runs30d_total: runs30.reduce((s, r) => s + r.n, 0),
    runs30d_passed_items: runs30.reduce((s, r) => s + (r.p || 0), 0),
    runs30d_failed_items: runs30.reduce((s, r) => s + (r.f || 0), 0),
    runs30d_error_items: runs30.reduce((s, r) => s + (r.e || 0), 0),
    runs30d_skipped_items: runs30.reduce((s, r) => s + (r.s || 0), 0),
    runs_all_by_status: countsBy(runsAll),
    unassigned_runs: sqliteJson(DB, "select count(*) as n from e2e_run where project_id is null")[0].n,
    no_started_at: sqliteJson(DB, "select count(*) as n from e2e_run where started_at is null")[0].n,
    unassigned_30d: sqliteJson(DB, "select count(*) as n from e2e_run where project_id is null and started_at >= datetime('now','-30 days')")[0].n,
  };
  sql.e2eAssets = {
    scenarios_active: sqliteJson(DB, "select count(*) as n from e2e_scenario where deleted_at is null")[0].n,
    scenarios_by_status: countsBy(sqliteJson(DB, "select review_status as status, count(*) as n from e2e_scenario where deleted_at is null group by 1")),
    suites: sqliteJson(DB, "select count(*) as n from e2e_suite where deleted_at is null")[0].n,
    environments: sqliteJson(DB, "select count(*) as n from e2e_environment where deleted_at is null")[0].n,
  };
  sql.executions = {
    total: sqliteJson(DB, "select count(*) as n from execution")[0].n,
    runs30d_by_status: countsBy(sqliteJson(DB, "select status, count(*) as n from execution where started_at >= datetime('now','-30 days') group by 1")),
    no_started_at: sqliteJson(DB, "select count(*) as n from execution where started_at is null")[0].n,
  };
  const reviewTotal = sqliteJson(DB, "select count(*) as n from review_record")[0].n;
  const reviewTypeRows = sqliteJson(DB, "select target_type, count(*) as n from review_record group by 1 order by n desc");
  const reviewActionRows = sqliteJson(DB, "select action, count(*) as n from review_record group by 1 order by n desc");
  sql.review = {
    total: reviewTotal,
    by_target_type: countsBy(reviewTypeRows, "target_type"),
    by_action: countsBy(reviewActionRows, "action"),
    latest: sqliteJson(DB, "select id, target_type, target_id, action, created_at from review_record order by id desc limit 5"),
  };
  const allRuns = sqliteJson(DB, "select id, suite_id, project_id, status, started_at, passed_count, failed_count, error_count from e2e_run order by id desc");
  const full = computeUnresolved(allRuns);
  const feed = computeUnresolved(allRuns.slice(0, 50));
  sql.unresolved = {
    full: full.unresolved.map((r) => ({ id: r.id, status: r.status, suite_id: r.suite_id, started_at: r.started_at })),
    full_count: full.unresolved.length,
    full_suite_based_count: full.suiteBased.length,
    full_single_run_count: full.singleRun.length,
    feed_count: feed.unresolved.length,
    feed_ids: feed.unresolved.map((r) => r.id),
    feed_suite_based_count: feed.suiteBased.length,
    feed_single_run_count: feed.singleRun.length,
    missed: full.unresolved.filter((r) => !feed.unresolved.some((f) => f.id === r.id)).map((r) => ({ id: r.id, status: r.status, suite_id: r.suite_id, started_at: r.started_at })),
  };
}
audit.api = apiSnap;
audit.api.filterTotals = apiTotals;
audit.sql = sql;
await writeFile(path.join(RAW, "sql-snapshot.json"), JSON.stringify(sql, null, 2), "utf8");

// 基准数（从 API 读取，不硬编码）
const A = summary.assets;
const C = summary.clarifications;
const E = summary.executions;
const E2E = summary.e2e;
const expected = {
  reqNeedsReview: A.requirements.needs_review,
  reqNeedsReviewStale: A.requirements.needs_review_stale,
  reqStaleTotal: A.requirements.stale_total,
  reqDraft: A.requirements.draft,
  reqDraftStale: A.requirements.draft_stale,
  reqApproved: A.requirements.approved,
  reqTotal: A.requirements.total,
  tpNeedsReview: A.testpoints.needs_review,
  tpApproved: A.testpoints.approved,
  tpTotal: A.testpoints.total,
  tcNeedsReview: A.testcases.needs_review,
  tcDraft: A.testcases.draft,
  tcTotal: A.testcases.total,
  reviewAssetTotal: A.requirements.needs_review + A.testpoints.needs_review + A.testcases.needs_review,
  clarPending: C.pending,
  clarGeneral: C.general_open,
  clarOpenTotal: C.pending + C.general_open,
  clarActionable: C.actionable,
  clarActionableWithGeneral: C.actionable + C.general_by_scope.on_needs_review,
  govKindsShown: ["general", ...["inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible"].filter((k) => (C.by_kind?.[k] ?? 0) > 0)].length,
  projects: summary.projects.length,
  projectTotal: A.projects.total,
  documents: A.documents.total,
  scenariosDraft: E2E.pending_review,
  unassigned: E2E.unassigned_runs,
  webRuns: E.web.runs,
  webPassed: E.web.passed_runs,
  webFailed: E.web.failed_runs,
  apiRuns: E.api.runs,
  runRate: E.run_level.rate,
  itemPassed: E.item_level.passed,
  itemFailed: E.item_level.failed,
  itemRate: E.item_level.rate,
  itemSkipped: E.web.skipped + E.api.skipped,
  fullUnresolved: sql.unresolved.full_count,
  feedUnresolved: sql.unresolved.feed_count,
};
audit.expected = expected;
check("API 与 SQL：requirements 待复核(未失效)", A.requirements.needs_review === sql.assetCounts.requirements.needs_review, `${A.requirements.needs_review} vs ${sql.assetCounts.requirements.needs_review}`);
check("API 与 SQL：requirements 已失效(含全状态)", A.requirements.stale_total === (sql.assetCounts.requirements.stale_total || 0), `${A.requirements.stale_total} vs ${sql.assetCounts.requirements.stale_total || 0}`);
check("API 与 SQL：runs 30 天", E.web.runs === sql.e2e.runs30d_total, `${E.web.runs} vs ${sql.e2e.runs30d_total}`);
check("API 与 SQL：run 级 passed/failed", E.run_level.passed === (sql.e2e.runs30d_by_status.passed || 0) && E.run_level.failed === (sql.e2e.runs30d_by_status.failed || 0) + (sql.e2e.runs30d_by_status.error || 0), `${E.run_level.passed}/${E.run_level.failed} vs ${JSON.stringify(sql.e2e.runs30d_by_status)}`);
check("API 与 SQL：项级 passed/failed/skipped", E.item_level.passed === sql.e2e.runs30d_passed_items && E.item_level.failed === sql.e2e.runs30d_failed_items + sql.e2e.runs30d_error_items && E.web.skipped === sql.e2e.runs30d_skipped_items, `${E.item_level.passed}/${E.item_level.failed}/${E.web.skipped} vs ${sql.e2e.runs30d_passed_items}/${sql.e2e.runs30d_failed_items + sql.e2e.runs30d_error_items}/${sql.e2e.runs30d_skipped_items}`);
check("API 与 SQL：开放质疑点 5 类 + general", C.pending === sql.clarifications.pending_5kind && C.general_open === sql.clarifications.general_open, `${C.pending}+${C.general_open} vs ${sql.clarifications.pending_5kind}+${sql.clarifications.general_open}`);
check("API 与 SQL：可处理 5 类 + general", C.actionable === sql.clarifications.actionable_5kind && C.general_by_scope.on_needs_review === (sql.clarifications.general_by_scope?.on_needs_review ?? null), `${C.actionable}+${C.general_by_scope.on_needs_review} vs ${sql.clarifications.actionable_5kind}`);
check("API 与 SQL：未归属 runs", E2E.unassigned_runs === sql.e2e.unassigned_runs, `${E2E.unassigned_runs} vs ${sql.e2e.unassigned_runs}`);
check("SQL：stale 需求 = 26 待复核 + 2 草稿", (sql.assetCounts.requirements.needs_review_stale || 0) === 26 && (sql.assetCounts.requirements.draft_stale || 0) === 2 && (sql.assetCounts.requirements.stale_total || 0) === 28, JSON.stringify(sql.assetCounts.requirements));

// ================================================================ B. 真实首页三视口
console.log("\n=== B. 真实首页三视口 ===");
const domByVp = {};
for (const [w, h] of [[1366, 768], [1440, 900], [1920, 1080]]) {
  const s = await newSession(w, h);
  await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
  await waitReady(s.page);
  const m = await collectHome(s.page);
  m.apiCalls = s.apiCalls;
  m.errors = s.errors;
  m.requests = s.requests;
  domByVp[`${w}x${h}`] = m;
  await s.page.screenshot({ path: path.join(SHOTS, `homepage-${w}x${h}-first.png`) });
  if (m.layout.main.scrollHeight > m.layout.main.clientHeight + 2) {
    await s.page.evaluate(() => {
      const el = document.querySelector(".main");
      if (el) el.scrollTop = el.scrollHeight;
    });
    await s.page.waitForTimeout(300);
    await s.page.screenshot({ path: path.join(SHOTS, `homepage-${w}x${h}-bottom.png`) });
  }
  check(`${w}×${h} 真实首页无控制台/页面错误`, s.errors.length === 0, s.errors.slice(0, 3).join("; "));
  check(`${w}×${h} 无横向溢出`, !m.layout.overflowX, `docSW=${m.layout.docScrollWidth}`);
  check(`${w}×${h} NOW 淡蓝浅色 + 品牌蓝左轨`, m.layout.focusBg === "rgb(248, 251, 255)" && (m.layout.focusShadow || "").includes("rgb(59, 130, 246)"), `${m.layout.focusBg} / ${m.layout.focusShadow}`);
  await s.context.close();
}
const dom = domByVp["1440x900"];
const dom1366 = domByVp["1366x768"];
const dom1920 = domByVp["1920x1080"];
audit.dom = { "1366x768": dom1366, "1440x900": dom, "1920x1080": dom1920 };

// ---- 数字对账（首页 DOM ↔ summary/API ↔ SQL）
const station = (key) => dom[`stations`]?.find?.((s) => s.key === key) || {};
function chipsOf(key) {
  const st = (dom.stations || []).find((s) => s.key === key);
  const out = {};
  for (const c of st?.chips || []) {
    const m = c.text.match(/^([^\d]+?)\s*([\d,]+)$/);
    if (m) out[m[1].trim()] = parseNum(m[2]);
  }
  return out;
}
const reqChips = chipsOf("requirements");
const tpChips = chipsOf("testpoints");
const tcChips = chipsOf("testcases");
const totalOf = (key) => {
  const st = (dom.stations || []).find((s) => s.key === key);
  return parseNum(st?.total);
};
const pulseStats = {};
for (const t of dom.pulse.stats || []) {
  const m = t.match(/^(执行|通过|失败)\s*(\d+)/);
  if (m) pulseStats[m[1]] = Number(m[2]);
}
const pulseItem = (() => {
  const m = (dom.pulse.split || "").match(/项级\s*(\d+)\s*通过\s*·\s*(\d+)\s*失败\s*·\s*(\d+)\s*跳过\s*·\s*([\d.]+)%/);
  return m ? { passed: Number(m[1]), failed: Number(m[2]), skipped: Number(m[3]), rate: Number(m[4]) } : null;
})();
const pulseSplit = (() => {
  const m = (dom.pulse.split || "").match(/Web UI\s*(\d+)\s*次\s*·\s*接口\s*(\d+)\s*次/);
  return m ? { web: Number(m[1]), api: Number(m[2]) } : null;
})();
const govRowMeta = dom.queue.govRowMeta || "";
const govRowNums = {
  open: parseNum((govRowMeta.match(/开放质疑点总量\s*([\d,]+)/) || [])[1]),
  actionable: parseNum((govRowMeta.match(/当前可处理\s*(\d+)/) || [])[1]),
  kinds: parseNum((dom.queue.govRowCount || "").match(/(\d+)/)?.[1]),
};
const projectNames = (dom.projects.rows || []).map((r) => r.name);
const firstProj = dom.projects.rows[0] || {};

const recon = [
  { id: "req_needs_review", label: "待复核需求", dom: reqChips["待复核"], api: A.requirements.needs_review, sql: sql.assetCounts.requirements.needs_review, apiField: "assets.requirements.needs_review" },
  { id: "req_stale", label: "已失效需求", dom: reqChips["已失效"], api: A.requirements.stale_total, sql: sql.assetCounts.requirements.stale_total || 0, apiField: "assets.requirements.stale_total" },
  { id: "req_total", label: "需求总量", dom: totalOf("requirements"), api: A.requirements.total, sql: sql.assetCounts.requirements.total, apiField: "assets.requirements.total" },
  { id: "tp_needs_review", label: "待复核测试点", dom: tpChips["待复核"], api: A.testpoints.needs_review, sql: sql.assetCounts.testpoints.needs_review, apiField: "assets.testpoints.needs_review" },
  { id: "tp_approved", label: "已通过测试点", dom: tpChips["已通过"], api: A.testpoints.approved, sql: sql.assetCounts.testpoints.approved, apiField: "assets.testpoints.approved" },
  { id: "tp_total", label: "测试点总量", dom: totalOf("testpoints"), api: A.testpoints.total, sql: sql.assetCounts.testpoints.total, apiField: "assets.testpoints.total" },
  { id: "tc_needs_review", label: "待复核用例", dom: tcChips["待复核"], api: A.testcases.needs_review, sql: sql.assetCounts.testcases.needs_review, apiField: "assets.testcases.needs_review" },
  { id: "tc_draft", label: "草稿用例", dom: tcChips["草稿"], api: A.testcases.draft, sql: sql.assetCounts.testcases.draft, apiField: "assets.testcases.draft" },
  { id: "tc_total", label: "用例总量", dom: totalOf("testcases"), api: A.testcases.total, sql: sql.assetCounts.testcases.total, apiField: "assets.testcases.total" },
  { id: "review_asset_total", label: "待复核资产合计", dom: parseNum((dom.pipe.sum.match(/待复核\s*([\d,]+)/) || [])[1]), api: expected.reviewAssetTotal, sql: A.requirements.needs_review + A.testpoints.needs_review + A.testcases.needs_review, apiField: "112+1+124" },
  { id: "projects", label: "项目数", dom: totalOf("projects"), api: A.projects.total, sql: sql.projects.total, apiField: "assets.projects.total" },
  { id: "documents", label: "文档数", dom: totalOf("documents"), api: A.documents.total, sql: sql.documents.total, apiField: "assets.documents.total" },
  { id: "clar_open_total", label: "开放质疑点总量", dom: govRowNums.open, api: expected.clarOpenTotal, sql: sql.clarifications.open_total, apiField: "clarifications.pending+general_open" },
  { id: "clar_actionable_total", label: "当前可处理", dom: govRowNums.actionable, api: expected.clarActionableWithGeneral, sql: sql.clarifications.actionable_5kind + (sql.clarifications.general_by_scope?.on_needs_review ?? 0), apiField: "clarifications.actionable+general_by_scope.on_needs_review" },
  { id: "web_runs", label: "Web 执行次数(30d)", dom: pulseStats["执行"], api: E.run_level.runs, sql: sql.e2e.runs30d_total, apiField: "executions.run_level.runs" },
  { id: "web_passed", label: "通过次数", dom: pulseStats["通过"], api: E.run_level.passed, sql: sql.e2e.runs30d_by_status.passed || 0, apiField: "executions.run_level.passed" },
  { id: "web_failed", label: "失败次数", dom: pulseStats["失败"], api: E.run_level.failed, sql: (sql.e2e.runs30d_by_status.failed || 0) + (sql.e2e.runs30d_by_status.error || 0), apiField: "executions.run_level.failed" },
  { id: "run_rate", label: "运行通过率", dom: parsePct(dom.pulse.rate), api: E.run_level.rate != null ? Math.round(E.run_level.rate * 1000) / 10 : null, sql: Math.round(((sql.e2e.runs30d_by_status.passed || 0) / sql.e2e.runs30d_total) * 1000) / 10, apiField: "executions.run_level.rate" },
  { id: "item_passed", label: "项级通过", dom: pulseItem?.passed, api: E.item_level.passed, sql: sql.e2e.runs30d_passed_items, apiField: "executions.item_level.passed" },
  { id: "item_failed", label: "项级失败", dom: pulseItem?.failed, api: E.item_level.failed, sql: sql.e2e.runs30d_failed_items + sql.e2e.runs30d_error_items, apiField: "executions.item_level.failed" },
  { id: "item_skipped", label: "项级跳过", dom: pulseItem?.skipped, api: expected.itemSkipped, sql: sql.e2e.runs30d_skipped_items, apiField: "web.skipped+api.skipped" },
  { id: "item_rate", label: "项级通过率", dom: pulseItem?.rate, api: E.item_level.rate != null ? Math.round(E.item_level.rate * 1000) / 10 : null, sql: Math.round((sql.e2e.runs30d_passed_items / (sql.e2e.runs30d_passed_items + sql.e2e.runs30d_failed_items + sql.e2e.runs30d_error_items)) * 1000) / 10, apiField: "executions.item_level.rate" },
  { id: "web_runs_split", label: "Web 执行次数(分域)", dom: pulseSplit?.web, api: E.web.runs, sql: sql.e2e.runs30d_total, apiField: "executions.web.runs" },
  { id: "api_runs_split", label: "接口执行次数", dom: pulseSplit?.api, api: E.api.runs, sql: Object.values(sql.executions.runs30d_by_status).reduce((a, b) => a + b, 0), apiField: "executions.api.runs" },
  { id: "e2e_pending_review", label: "待审核 Web 场景", dom: parseNum((dom.queue.rows.find((r) => r.text.includes("待审核 Web 场景"))?.text.match(/(\d+)\s*个/) || [])[1]), api: E2E.pending_review, sql: sql.e2eAssets.scenarios_by_status.draft || 0, apiField: "e2e.pending_review" },
  { id: "unassigned", label: "未归属 Web 记录", dom: parseNum((dom.projects.note.match(/(\d+)\s*次未归属/) || [])[1]), api: E2E.unassigned_runs, sql: sql.e2e.unassigned_runs, apiField: "e2e.unassigned_runs" },
  { id: "project_rows_shown", label: "项目动态行数", dom: (dom.projects.rows || []).length, api: summary.projects.length, sql: sql.projects.active, apiField: "projects[] (slice 5)" },
  { id: "review_total", label: "操作记录总数(抽屉)", dom: null, api: apiSnap.reviewPage1.length + apiSnap.reviewPage2.length + apiSnap.reviewPage3.length, sql: sql.review.total, apiField: "/api/review-records 3页合计" },
  { id: "unresolved_now", label: "当前未解决异常(首页)", dom: parseNum((dom.now.extra || "").match(/(\d+)\s*项/)?.[1]) ?? (dom.now.badge.includes("当前未解决") ? 1 : 0), api: null, sql: sql.unresolved.full_count, apiField: "前端按 /api/e2e/runs?size=50 计算 vs SQL 全量" },
];
for (const row of recon) {
  const ok = row.dom != null && row.api != null && row.sql != null && row.dom === row.api && row.api === row.sql;
  row.match = ok;
  if (row.id === "review_total") row.match = row.api === row.sql;
  if (row.id === "unresolved_now") {
    row.feedValue = sql.unresolved.feed_count;
    row.match = row.dom === row.feedValue;
    row.note = `首页显示=${row.dom}；前端 feed(50) 计算=${row.feedValue}；SQL 全量=${row.sql}${row.dom === row.sql ? "" : "（不一致）"}`;
  }
  if (row.id === "project_rows_shown") row.match = row.dom === 5;
}
audit.reconciliation = recon;
for (const row of recon) {
  if (row.id === "unresolved_now") continue;
  check(`对账 ${row.label}：DOM=${row.dom} / API=${row.api} / SQL=${row.sql}`, row.match, row.match ? "" : `不一致：${row.dom} / ${row.api} / ${row.sql}`);
}
check("首页「当前未解决异常」计数 = 前端 feed(50) 计算值", recon.find((r) => r.id === "unresolved_now").dom === sql.unresolved.feed_count, `DOM=${recon.find((r) => r.id === "unresolved_now").dom} / feed=${sql.unresolved.feed_count}`);

// 首页文本/结构预期
check("NOW = 当前未解决异常 Web #2（1 个失败待定位）", /当前未解决异常/.test(dom.now.badge) && /Web 执行 #2/.test(dom.now.h2) && /1/.test(dom.now.h2), `${dom.now.badge} | ${dom.now.h2}`);
check("NOW 历史说明：尚未出现后续通过执行", dom.now.impact.includes("尚未出现后续通过执行"), dom.now.impact);
check("NOW 信号条 8 条且 3 历史失败 + 5 通过", dom.signal.bars.length === 8 && dom.signal.legend === "3 历史失败（已覆盖） · 5 通过", `${dom.signal.bars.length} / ${dom.signal.legend}`);
check("信号条按旧→新：#30..#37（当前未解决 #2 不在最近 8 次窗口内→无红色当前失败条）", dom.signal.bars.map((b) => b.aria.match(/#(\d+)/)?.[1]).join(",") === "30,31,32,33,34,35,36,37" && !dom.signal.bars.some((b) => b.cls.includes(" fail")), dom.signal.bars.map((b) => b.aria).join(" | "));
check("信号条颜色：历史失败灰粉 / 通过绿（3 灰粉 #32–#34、5 绿）", dom.signal.bars.filter((b) => b.cls.includes("hist")).every((b) => b.color === "rgb(224, 163, 163)") && dom.signal.bars.filter((b) => b.cls.includes("ok")).every((b) => b.color === "rgb(34, 197, 94)") && dom.signal.bars.filter((b) => b.cls.includes("hist")).length === 3, JSON.stringify(dom.signal.bars.map((b) => [b.aria?.slice(0, 14), b.color])));
check("快捷启动 5 个：上传文档/AI 需求分析/Web 自动化/需求覆盖报告/AI 评测中心", dom.quick.map((q) => q.text).join(",") === "上传文档,AI 需求分析,Web 自动化,需求覆盖报告,AI 评测中心", dom.quick.map((q) => q.text).join(","));
check("运行脉搏：最近失败 #2 当前 / 最近成功 #37", dom.pulse.failedPill.includes("最近失败 #2") && dom.pulse.failedPill.includes("当前") && dom.pulse.okPill.includes("最近成功 #37"), `${dom.pulse.failedPill} / ${dom.pulse.okPill}`);
check("运行脉搏失败按钮落点 = 最近失败记录 #34（历史）", (dom.pulse.failAria || "").includes("#34") && (dom.pulse.failAria || "").includes("运行级失败 16 次"), dom.pulse.failAria);
check("待处理队列 12 项 + 分类 Tab 12/1/4/5/2", dom.queue.hint.includes("12 项") && dom.queue.tabs.map((t) => `${t.text}`).join(" | ") === "全部 12 | 执行 1 | 复核 4 | 治理 5 | 恢复 2", `${dom.queue.hint} / ${dom.queue.tabs.map((t) => t.text).join(" | ")}`);
check("队列初始可见 6 行（1366/1440）+ 折叠提示「未展开：已通过需求待回溯 开放质疑点 103 条 · 已失效资产待恢复 28 条」", dom.queue.rows.filter((r) => r.visible).length === 6 && dom.queue.foot.includes("已通过需求待回溯") && dom.queue.foot.includes("已失效资产待恢复 28 条"), `${dom.queue.rows.filter((r) => r.visible).length} / ${dom.queue.foot}`);
check("治理合并行：5 类 / 2,938（≠ 待办数）/ 当前可处理 206", dom.queue.govRowCount.includes("5 类") && dom.queue.govRowMeta.includes("2,938（≠ 待办数）") && dom.queue.govRowMeta.includes("当前可处理 206"), `${dom.queue.govRowCount} | ${dom.queue.govRowMeta}`);
check("最近执行初始可见 4 行（1440）：#2 当前 → #37 → #36 → #35", dom.recent.execRows.filter((r) => r.visible).map((r) => r.aria.match(/#(\d+)/)?.[1]).join(",") === "2,37,36,35", dom.recent.execRows.filter((r) => r.visible).map((r) => r.text).join(" || "));
check("最近执行「异常优先」说明 + 底部语义", dom.recent.execHint === "异常优先" && dom.recent.foot.includes("未解决异常置顶；其余按时间倒序；历史失败标「已覆盖」"), `${dom.recent.execHint} / ${dom.recent.foot}`);
check("最近处理 = 编辑测试套件「工作台 UI 自测套件」+ 继续处理 + 非浏览历史", dom.resume.visible && dom.resume.obj.includes("编辑测试套件「工作台 UI 自测套件」") && (dom.resume.btnAria || "").includes("继续最近处理") && dom.resume.text.includes("非浏览历史"), `${dom.resume.obj} / ${dom.resume.btnAria}`);
check("项目动态 5 行 + 另有 1 个项目 + 未归属 13 + 全部项目 6", dom.projects.rows.length === 5 && dom.projects.foot.includes("另有 1 个项目未显示") && dom.projects.note.includes("13 次未归属") && dom.projects.headerAll[0]?.text.includes("全部项目6"), `${dom.projects.rows.length} / ${dom.projects.foot} / ${dom.projects.note} / ${dom.projects.headerAll[0]?.text}`);
check("项目动态行 1：平台自测 #37 全部通过；行 2：外部验证 #22 全部通过", firstProj.name === "平台自测（工作台 UI 自检）" && firstProj.right.includes("#37") && firstProj.right.includes("全部通过") && dom.projects.rows[1]?.right.includes("#22"), `${firstProj.name} ${firstProj.right} / ${dom.projects.rows[1]?.name} ${dom.projects.rows[1]?.right}`);
check("资产链路五节点独立（无箭头）+ 五节点说明", (dom.text.pipeline || "").includes("各节点独立统计") && !dom.text.pipeline.includes("→"), "");
check("状态带：本地服务正常 / AI 连接正常 / 运行中任务 0 / 数据更新时间", dom.topbar.chips.join(" | ").includes("本地服务正常") && dom.topbar.chips.join(" | ").includes("AI 连接正常") && dom.topbar.chips.join(" | ").includes("运行中任务 0") && dom.topbar.chips.join(" | ").includes("数据更新于"), dom.topbar.chips.join(" | "));

// 文字截断（项目动态长指标；.proj-meta 无 title，截断即丢信息）
const truncProj = (d) => d.trunc.filter((t) => t.cls.includes("proj-meta"));
const trunc1440 = truncProj(dom);
const trunc1366 = truncProj(dom1366);
const trunc1920 = truncProj(dom1920);
check("1366/1440 项目动态长指标无信息截断（.proj-meta 无 title）", trunc1440.length === 0 && trunc1366.length === 0, `1440=${JSON.stringify(trunc1440)}; 1366=${JSON.stringify(trunc1366)}`);
audit.ui.truncation = { "1440x900": trunc1440, "1366x768": trunc1366, "1920x1080": trunc1920 };
const truncOther = (d) => d.trunc.filter((t) => !t.cls.includes("proj-meta") && !t.cls.includes("focus") && !t.title);
audit.ui.truncationOther = { "1440x900": truncOther(dom), "1366x768": truncOther(dom1366), "1920x1080": truncOther(dom1920) };
check("其他截断元素均带 title 或不截断", Object.values(audit.ui.truncationOther).every((a) => a.length === 0), JSON.stringify(audit.ui.truncationOther));

// 响应式布局
check("1366 主内容纵向仅底部说明需滚动（≥60 且 ≤90px）", dom1366.layout.main.scrollHeight - dom1366.layout.main.clientHeight >= 60 && dom1366.layout.main.scrollHeight - dom1366.layout.main.clientHeight <= 90, `${dom1366.layout.main.scrollHeight}/${dom1366.layout.main.clientHeight}`);
check("1440 主要模块完整呈现（主内容滚动 ≤2px）", dom.layout.main.scrollHeight <= dom.layout.main.clientHeight + 2, `${dom.layout.main.scrollHeight}/${dom.layout.main.clientHeight}`);
check("1920 一屏（1023/1023）+ 6 行最近执行 + 8 行待办", dom1920.layout.main.scrollHeight <= dom1920.layout.main.clientHeight + 2 && dom1920.layout.visibleExecRows === 6 && dom1920.layout.visibleQueueRows === 8, `${dom1920.layout.main.scrollHeight}/${dom1920.layout.main.clientHeight}, exec=${dom1920.layout.visibleExecRows}, q=${dom1920.layout.visibleQueueRows}`);
check("1440 可见 4 行最近执行 / 6 行队列 / 5 行项目", dom.layout.visibleExecRows === 4 && dom.layout.visibleQueueRows === 6 && dom.layout.visibleProjRows === 5, `${dom.layout.visibleExecRows}/${dom.layout.visibleQueueRows}/${dom.layout.visibleProjRows}`);
check("1366 可见 4 行最近执行 / 6 行队列 / 5 行项目", dom1366.layout.visibleExecRows === 4 && dom1366.layout.visibleQueueRows === 6 && dom1366.layout.visibleProjRows === 5, `${dom1366.layout.visibleExecRows}/${dom1366.layout.visibleQueueRows}/${dom1366.layout.visibleProjRows}`);

// 记录：1440 可见的最近执行不含 #34（历史失败）— 与方案 70 报告文字核对
const reportClaim1440 = "1440 可见 #34";
const exec1440Text = dom.recent.execRows.filter((r) => r.visible).map((r) => r.text).join(" ");
finding("OBS-EXEC-1440", "P3", "observation", "1440×900 首屏最近执行实际可见 4 行（#2/#37/#36/#35），历史失败 #34 不在可见行；方案 70 report §4 中「1440 可见 #34」表述不准确", `实测 1440 可见：${dom.recent.execRows.filter((r) => r.visible).map((r) => r.aria).join(" | ")}；1920 可见 6 行：${dom1920.recent.execRows.filter((r) => r.visible).map((r) => r.aria.match(/#(\\d+)/)?.[1]).join(",")}。信号条 3 历史失败仍可见。`, "homepage-1440x900-first.png / homepage-1920x1080-first.png");

// ================================================================ C. 入口落点实测
console.log("\n=== C. 入口落点实测 ===");
const ET = {
  reqNeeds: apiTotals.reqNeedsReview,
  reqStale: apiTotals.reqStale,
  reqApproved: apiTotals.reqApproved,
  reqDraft: apiTotals.reqDraft,
  reqRejected: apiTotals.reqRejected,
  reqAll: apiTotals.reqAll,
  reqDefault: apiTotals.reqDefault,
  reqClarGeneralAct: apiTotals.reqClarGeneralActionable,
  reqClarDuplicateAct: apiTotals.reqClarDuplicateActionable,
  reqClarIncompleteAct: apiTotals.reqClarIncompleteActionable,
  reqClarInconsistencyAll: apiTotals.reqClarInconsistencyAll,
  reqClarAmbiguityAll: apiTotals.reqClarAmbiguityAll,
  tpNeeds: apiTotals.tpNeedsReview,
  tpApproved: apiTotals.tpApproved,
  tpStale: apiTotals.tpStale,
  tpAll: apiTotals.tpAll,
  tcNeeds: apiTotals.tcNeedsReview,
  tcDraft: apiTotals.tcDraft,
  tcApproved: apiTotals.tcApproved,
  tcStale: apiTotals.tcStale,
  tcAll: apiTotals.tcAll,
  scDraft: apiTotals.scDraft,
  scProj6: apiTotals.scProj6,
  scProj5: apiTotals.scProj5,
  runsAll: apiTotals.runsAll,
  runsUnassigned: apiTotals.runsUnassigned,
  runsProj6: apiTotals.runsProj6,
  runsProj5: apiTotals.runsProj5,
};
const clickQuick = (label) => (page) => page.locator(".quick").filter({ hasText: label }).first().click();
const clickQRow = (rowText, btnText) => async (page) => {
  const row = page.locator(".q-row").filter({ hasText: rowText }).first();
  await row.locator("button").filter({ hasText: btnText }).first().click();
};
const clickGov = (kindText) => async (page) => {
  await page.getByRole("button", { name: "展开治理明细", exact: true }).click();
  await page.waitForSelector("#gov-detail .gov-sub");
  await page.locator(".gov-sub").filter({ hasText: kindText }).locator("button").click();
};
const clickRecover = (rowText, btnText) => async (page) => {
  await page.locator(".q-foot button").click();
  await page.waitForTimeout(300);
  await page.locator(".q-row").filter({ hasText: rowText }).first().locator("button").filter({ hasText: btnText }).click();
};
const clickStationTotal = (key) => (page) => page.locator(`.station[data-asset-key="${key}"] .st-total`).click();
const clickStationChip = (key, label) => (page) => page.locator(`.station[data-asset-key="${key}"] .st-chip`).filter({ hasText: label }).click();
const clickMatrix = (assetRow, stateKey) => async (page) => {
  await page.getByRole("button", { name: "展开全部状态", exact: true }).click();
  await page.waitForSelector(".asset-matrix tbody tr");
  await page.locator(`.asset-matrix tr[data-asset-row="${assetRow}"] button[data-state-key="${stateKey}"]`).click();
};
const clickProjName = (name) => (page) => page.locator(".proj-row").filter({ hasText: name }).locator(".proj-name").click();
const clickProjLatest = (name) => (page) => page.locator(".proj-row").filter({ hasText: name }).locator(".proj-right").click();
const clickExecRow = (id) => (page) => page.locator(`.exec-row[aria-label^="Web 执行 #${id}，"]`).click();
const clickOpsRow = (idx) => async (page) => {
  await page.getByRole("tab", { name: "最近操作", exact: true }).click();
  await page.waitForSelector(".op-row");
  await page.locator(".op-row").nth(idx).click();
};

const ENTRIES = [
  // ---- 5 快捷入口
  { id: "quick-upload", area: "快捷启动", name: "上传文档", click: clickQuick("上传文档"), wait: "nav", expect: { route: /^\/documents\?upload=1$/, api: /\/api\/documents\?/, domTotal: 0, rows: 0, needles: ["已定位到上传入口", "平台自测（工作台 UI 自检）"], note: "默认落在首个项目「平台自测（6）」：该项目 0 文档；上传入口高亮/聚焦提示出现" }, shot: "entry-upload.png" },
  { id: "quick-analyze", area: "快捷启动", name: "AI 需求分析", click: clickQuick("AI 需求分析"), wait: "nav", expect: { route: /^\/requirements$/, api: /\/api\/requirements\?/, apiTotal: A.requirements.needs_review + A.requirements.needs_review_stale, domTotal: A.requirements.needs_review + A.requirements.needs_review_stale, needles: ["AI 分析文档"], note: "落地为需求页默认视图（待复核，未带 stale=0 → 138=112 未失效 + 26 失效待复核）；全部项目下「AI 分析文档」按钮禁用（需先选项目+文档）" } },
  { id: "quick-web", area: "快捷启动", name: "Web 自动化", click: clickQuick("Web 自动化"), wait: "nav", expect: { route: /^\/e2e\/suites\?project_id=6$/, rows: 1, needles: ["工作台 UI 自测套件"], note: "落地测试套件页；ProjectFilter 默认首个项目=平台自测（6），套件 5 可见" }, shot: "entry-web-suites.png" },
  { id: "quick-report", area: "快捷启动", name: "需求覆盖报告", click: clickQuick("需求覆盖报告"), wait: "nav", expect: { route: /^\/reports\?project_id=0$/, h1: "需求覆盖报告", note: "落地 /reports，自动归一 project_id=0" } },
  { id: "quick-eval", area: "快捷启动", name: "AI 评测中心", click: clickQuick("AI 评测中心"), wait: "nav", expect: { route: /^\/evaluations$/, h1: "AI 评测中心", note: "落地 AI 评测中心" } },

  // ---- NOW
  { id: "now-failure", area: "NOW", name: "查看失败记录 #2", click: (page) => page.locator(".focus-actions .btn-primary").click(), wait: "drawer", drawerSel: ".el-drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #2")), expect: { route: /^\/e2e\/runs\?id=2(?:&project_id=\d+)?$/, drawerIncludes: "执行报告 #2", locateId: 2, needles: ["未归属"], note: "报告抽屉打开 #2；URL 被 ProjectFilter 追加 project_id=6（底层列表变为项目 6，共 15 条，不含未归属 #2）" }, shot: "entry-failure-report.png" },
  { id: "now-all-exec", area: "NOW", name: "全部执行记录", click: (page) => page.locator(".focus-actions .btn-dark-ghost").click(), wait: "nav", expect: { route: /^\/e2e\/runs\?project_id=0$/, api: /\/api\/e2e\/runs\?/, apiTotal: ET.runsAll, domTotal: ET.runsAll, filters: ["全部项目"], note: "全部执行 37 条" } },

  // ---- 信号条（旧→新：30,31,32,33,34,35,36,37）
  { id: "sig-30", area: "信号条", name: "Web #30（通过，最旧）", click: (page) => page.locator('.sig-bar[aria-label^="Web 执行 #30 "]').click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #30")), expect: { route: /^\/e2e\/runs\?id=30(?:&project_id=6)?$/, drawerIncludes: "执行报告 #30", locateId: 30, note: "报告 #30 打开" } },
  { id: "sig-32", area: "信号条", name: "Web #32（历史失败，灰粉）", click: (page) => page.locator('.sig-bar[aria-label^="Web 执行 #32 "]').click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #32")), expect: { route: /^\/e2e\/runs\?id=32(?:&project_id=6)?$/, drawerIncludes: "执行报告 #32", locateId: 32, note: "历史已覆盖 #32 报告打开" } },
  { id: "sig-34", area: "信号条", name: "Web #34（历史失败，灰粉）", click: (page) => page.locator('.sig-bar[aria-label^="Web 执行 #34 "]').click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #34")), expect: { route: /^\/e2e\/runs\?id=34(?:&project_id=6)?$/, drawerIncludes: "执行报告 #34", locateId: 34, note: "历史已覆盖 #34 报告打开" } },
  { id: "sig-37", area: "信号条", name: "Web #37（通过，最新）", click: (page) => page.locator('.sig-bar[aria-label^="Web 执行 #37 "]').click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #37")), expect: { route: /^\/e2e\/runs\?id=37(?:&project_id=6)?$/, drawerIncludes: "执行报告 #37", locateId: 37, note: "最新通过 #37 报告打开" } },

  // ---- 运行脉搏
  { id: "pulse-fail-count", area: "运行脉搏", name: "失败数 16 次", click: (page) => page.locator(".pstat.fail").click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #34")), expect: { route: /^\/e2e\/runs\?id=34(?:&project_id=6)?$/, drawerIncludes: "执行报告 #34", locateId: 34, note: "失败数 → 最近失败记录 #34（历史已覆盖），非当前未解决 #2；与「最近失败 #2 当前」落点不同" } },
  { id: "pulse-failed-pill", area: "运行脉搏", name: "最近失败 #2 当前", click: (page) => page.locator(".rpill.red").click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #2")), expect: { route: /^\/e2e\/runs\?id=2(?:&project_id=6)?$/, drawerIncludes: "执行报告 #2", locateId: 2, note: "最近失败 → 当前未解决 #2" } },
  { id: "pulse-ok-pill", area: "运行脉搏", name: "最近成功 #37", click: (page) => page.locator(".rpill.green").click(), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #37")), expect: { route: /^\/e2e\/runs\?id=37(?:&project_id=6)?$/, drawerIncludes: "执行报告 #37", locateId: 37, note: "最近成功 → #37" } },

  // ---- 待办队列 12 项（可见 6 + 展开后 2 + 治理 5 类）
  { id: "q-exec", area: "待办队列", name: "执行失败 · 查看 #2", click: clickQRow("执行失败", "查看 #2"), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #2")), expect: { route: /^\/e2e\/runs\?id=2(?:&project_id=6)?$/, drawerIncludes: "执行报告 #2", locateId: 2, note: "执行失败待办 → #2 报告" } },
  { id: "q-req", area: "待办队列", name: "待复核需求 · 去复核", click: clickQRow("待复核需求", "去复核"), wait: "nav", expect: { route: /^\/requirements\?review_status=needs_review&stale=0&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqNeeds, domTotal: ET.reqNeeds, filters: ["全部项目", "待复核", "生效中"], note: "112 条待复核（未失效）" } },
  { id: "q-tc", area: "待办队列", name: "待复核用例 · 去复核", click: clickQRow("待复核用例", "去复核"), wait: "nav", expect: { route: /^\/testcases\?status=needs_review&stale=0&project_id=0$/, api: /\/api\/testcases\?/, apiTotal: ET.tcNeeds, domTotal: ET.tcNeeds, filters: ["全部项目", "待复核"], note: "124 条待复核用例" } },
  { id: "q-tp", area: "待办队列", name: "待复核测试点 · 去复核", click: clickQRow("待复核测试点", "去复核"), wait: "nav", expect: { route: /^\/testpoints\?review_status=needs_review&stale=0&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpNeeds, domTotal: ET.tpNeeds, rows: 1, filters: ["全部项目", "待复核", "生效中"], note: "1 条待复核测试点（行数=1；该页 ≤20 条不显示分页总数）" } },
  { id: "q-sc", area: "待办队列", name: "待审核 Web 场景 · 去审核", click: clickQRow("待审核 Web 场景", "去审核"), wait: "nav", expect: { route: /^\/e2e\/scenarios\?review_status=draft&project_id=0$/, api: /\/api\/e2e\/scenarios\?/, apiTotal: ET.scDraft, domTotal: ET.scDraft, rows: 1, filters: ["全部项目", "草稿（待完善）"], note: "1 个待审核 Web 场景" } },
  { id: "q-backtrack", area: "待办队列", name: "已通过需求待回溯 · 去确认（展开后）", click: clickRecover("已通过需求待回溯", "去确认"), wait: "nav", expect: { route: /^\/requirements\?review_status=approved&stale=0&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqApproved, domTotal: ET.reqApproved, filters: ["全部项目", "已通过", "生效中"], note: "按钮计数=开放质疑点 103 条（非需求数）；落地=118 条已通过需求（不按开放质疑点过滤，未定位具体需求）" } },
  { id: "q-stale", area: "待办队列", name: "已失效资产待恢复 · 去恢复（展开后）", click: clickRecover("已失效资产待恢复", "去恢复"), wait: "nav", expect: { route: /^\/requirements\?review_status=all&stale=1&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqStale, domTotal: ET.reqStale, filters: ["全部项目", "仅已失效"], needles: ["待复核"], note: "28 条已失效需求（26 待复核 + 2 草稿；第 1 页 20 条均为待复核→草稿排第 2 页；落地列表页）" }, shot: "entry-stale-list.png" },

  // ---- 治理展开 5 类 CTA（当前 5 行 = general + duplicate + incomplete + inconsistency + ambiguity；infeasible=0 未列出）
  { id: "gov-general", area: "治理", name: "信息不足/待确认 · 去处理 178 条", click: clickGov("信息不足/待确认"), wait: "nav", expect: { route: /^\/requirements\?review_status=needs_review&stale=0&clarification_kind=general&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqClarGeneralAct, domTotal: ET.reqClarGeneralAct, filters: ["全部项目", "待复核", "生效中", "信息不足/待确认"], note: "去处理 178 条（质疑点）→ 落地 112 条待复核需求（general_requirements_actionable=112）" } },
  { id: "gov-duplicate", area: "治理", name: "疑似重复质疑点 · 去处理 22 条", click: clickGov("疑似重复质疑点"), wait: "nav", expect: { route: /^\/requirements\?review_status=needs_review&stale=0&clarification_kind=duplicate&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqClarDuplicateAct, domTotal: ET.reqClarDuplicateAct, rows: 15, filters: ["全部项目", "待复核", "生效中", "疑似重复"], note: "去处理 22 条（质疑点）→ 落地 15 条需求（对应 15 条需求，口径在行 meta 注明）" } },
  { id: "gov-incomplete", area: "治理", name: "不完整质疑点 · 去处理 4 条", click: clickGov("不完整质疑点"), wait: "nav", expect: { route: /^\/requirements\?review_status=needs_review&stale=0&clarification_kind=incomplete&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqClarIncompleteAct, domTotal: ET.reqClarIncompleteAct, rows: 4, filters: ["全部项目", "待复核", "生效中", "不完整"], note: "去处理 4 条 → 4 条需求" } },
  { id: "gov-inconsistency", area: "治理", name: "不一致质疑点 · 查看涉及需求", click: clickGov("不一致质疑点"), wait: "nav", expect: { route: /^\/requirements\?review_status=all&clarification_kind=inconsistency&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqClarInconsistencyAll, domTotal: ET.reqClarInconsistencyAll, filters: ["全部项目", "不一致"], note: "可处理=0 → 文案为「查看涉及需求」；落地 178 条涉及需求（全部状态、不按 stale 过滤）" } },
  { id: "gov-ambiguity", area: "治理", name: "歧义质疑点 · 查看涉及需求", click: clickGov("歧义质疑点"), wait: "nav", expect: { route: /^\/requirements\?review_status=all&clarification_kind=ambiguity&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqClarAmbiguityAll, domTotal: ET.reqClarAmbiguityAll, filters: ["全部项目", "歧义"], note: "可处理=0 → 查看涉及需求 152 条" } },

  // ---- 项目动态
  { id: "proj-6", area: "项目动态", name: "平台自测（工作台 UI 自检）", click: clickProjName("平台自测（工作台 UI 自检）"), wait: "nav", expect: { route: /^\/e2e\/scenarios\?project_id=6$/, api: /\/api\/e2e\/scenarios\?/, apiTotal: E.scProj6, domTotal: E.scProj6, rows: 7, filters: ["平台自测（工作台 UI 自检）"], note: "项目 6 有文档=0、Web 场景 7 → 落 Web 场景页，过滤到项目 6" } },
  { id: "proj-5", area: "项目动态", name: "外部验证·Directus 合同链路", click: clickProjName("外部验证·Directus 合同链路"), wait: "nav", expect: { route: /^\/e2e\/scenarios\?project_id=5$/, api: /\/api\/e2e\/scenarios\?/, apiTotal: E.scProj5, domTotal: E.scProj5, rows: 3, filters: ["外部验证·Directus 合同链路"], note: "项目 5 → 3 个 Web 场景" } },
  { id: "proj-4", area: "项目动态", name: "自动化测试平台（自身）", click: clickProjName("自动化测试平台（自身）"), wait: "nav", expect: { route: /^\/projects$/, rows: 6, needles: ["自动化测试平台（自身）"], note: "无文档/无 Web 资产 → /projects 全部 6 个项目（无项目级定位）" } },
  { id: "proj-3", area: "项目动态", name: "HTML 原型验收", click: clickProjName("HTML 原型验收"), wait: "nav", expect: { route: /^\/documents\?project_id=3$/, api: /\/api\/documents\?/, rows: 3, filters: ["HTML 原型验收"], note: "项目 3 有 3 份文档；文档列表过滤到项目 3" } },
  { id: "proj-2", area: "项目动态", name: "示例-商城", click: clickProjName("示例-商城"), wait: "nav", expect: { route: /^\/documents\?project_id=2$/, rows: 1, filters: ["示例-商城"], note: "项目 2 有 1 份文档" } },
  // 注：项目 1「示例-人资」是第 6 个项目，默认 5 行不显示（页脚「另有 1 个项目未显示」→ /projects）；未单独点击
  { id: "proj-latest-37", area: "项目动态", name: "项目最近执行 #37 全部通过", click: clickProjLatest("平台自测（工作台 UI 自检）"), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #37")), expect: { route: /^\/e2e\/runs\?id=37(?:&project_id=6)?$/, drawerIncludes: "执行报告 #37", locateId: 37, note: "项目 6 最近执行 #37 报告打开" } },
  { id: "proj-latest-22", area: "项目动态", name: "项目最近执行 #22 全部通过（项目 5）", click: clickProjLatest("外部验证·Directus 合同链路"), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #22")), expect: { route: /^\/e2e\/runs\?id=22(?:&project_id=6)?$/, drawerIncludes: "执行报告 #22", locateId: 22, needles: ["外部验证·Directus 合同链路"], note: "报告 #22 正确打开（项目=外部验证），但 URL 被追加 project_id=6、底层列表为项目 6（列表上下文与来源项目 5 不一致；关闭报告后看不到 #22）" } },
  { id: "proj-all", area: "项目动态", name: "全部项目 6 →", click: (page) => page.locator(".projects .card-head button").click(), wait: "nav", expect: { route: /^\/projects$/, rows: 6, note: "/projects 6 行" } },
  { id: "proj-foot-all", area: "项目动态", name: "另有 1 个项目 · 查看全部 →", click: (page) => page.locator(".proj-foot button").click(), wait: "nav", expect: { route: /^\/projects$/, rows: 6, note: "同上（/projects 6 行）" } },
  { id: "proj-unassigned", area: "项目动态", name: "查看未归属记录（期望 13 条未归属）", click: (page) => page.locator(".proj-note button").click(), wait: "nav", expect: { route: /^\/e2e\/runs\?project_id=-1$/, api: /\/api\/e2e\/runs\?/, apiTotal: ET.runsUnassigned, domTotal: ET.runsUnassigned, filters: ["未归属"], knownBug: "UNASSIGNED", note: "期望：未归属筛选、13 条；实际见实测" }, shot: "entry-unassigned.png" },

  // ---- 资产链路：五节点 total
  { id: "asset-projects", area: "资产链路", name: "项目总量 6", click: clickStationTotal("projects"), wait: "nav", expect: { route: /^\/projects$/, rows: 6, note: "6 个项目" } },
  { id: "asset-documents", area: "资产链路", name: "文档总量 5", click: clickStationTotal("documents"), wait: "nav", expect: { route: /^\/documents\?project_id=0$/, rows: 5, filters: ["全部项目"], note: "全部项目视图 5 份文档" } },
  { id: "asset-requirements", area: "资产链路", name: "需求总量 3549", click: clickStationTotal("requirements"), wait: "nav", expect: { route: /^\/requirements\?review_status=all&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqAll, domTotal: ET.reqAll, filters: ["全部项目", "全部"], note: "全部需求 3549 条" } },
  { id: "asset-testpoints", area: "资产链路", name: "测试点总量 74", click: clickStationTotal("testpoints"), wait: "nav", expect: { route: /^\/testpoints\?review_status=all&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpAll, domTotal: ET.tpAll, filters: ["全部项目", "全部"], note: "全部测试点 74 条" } },
  { id: "asset-testcases", area: "资产链路", name: "用例总量 160", click: clickStationTotal("testcases"), wait: "nav", expect: { route: /^\/testcases\?status=all&project_id=0$/, api: /\/api\/testcases\?/, apiTotal: ET.tcAll, domTotal: ET.tcAll, filters: ["全部项目", "全部"], note: "全部用例 160 条" } },

  // ---- 资产链路：状态 chip
  { id: "chip-req-needs", area: "资产 chip", name: "需求 · 待复核 112", click: clickStationChip("requirements", "待复核"), wait: "nav", expect: { route: /^\/requirements\?review_status=needs_review&stale=0&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqNeeds, domTotal: ET.reqNeeds, filters: ["全部项目", "待复核", "生效中"], note: "112 条" } },
  { id: "chip-req-stale", area: "资产 chip", name: "需求 · 已失效 28", click: clickStationChip("requirements", "已失效"), wait: "nav", expect: { route: /^\/requirements\?review_status=all&stale=1&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqStale, domTotal: ET.reqStale, filters: ["全部项目", "仅已失效"], needles: ["待复核", "草稿"], note: "28 条（26 待复核+2 草稿）" } },
  { id: "chip-tp-needs", area: "资产 chip", name: "测试点 · 待复核 1", click: clickStationChip("testpoints", "待复核"), wait: "nav", expect: { route: /^\/testpoints\?review_status=needs_review&stale=0&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpNeeds, domTotal: ET.tpNeeds, rows: 1, filters: ["全部项目", "待复核", "生效中"], note: "1 条" } },
  { id: "chip-tp-approved", area: "资产 chip", name: "测试点 · 已通过 45", click: clickStationChip("testpoints", "已通过"), wait: "nav", expect: { route: /^\/testpoints\?review_status=approved&stale=0&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpApproved, domTotal: ET.tpApproved, filters: ["全部项目", "已通过", "生效中"], note: "45 条" } },
  { id: "chip-tc-needs", area: "资产 chip", name: "用例 · 待复核 124", click: clickStationChip("testcases", "待复核"), wait: "nav", expect: { route: /^\/testcases\?status=needs_review&stale=0&project_id=0$/, api: /\/api\/testcases\?/, apiTotal: ET.tcNeeds, domTotal: ET.tcNeeds, filters: ["全部项目", "待复核"], note: "124 条" } },
  { id: "chip-tc-draft", area: "资产 chip", name: "用例 · 草稿 36", click: clickStationChip("testcases", "草稿"), wait: "nav", expect: { route: /^\/testcases\?status=draft&stale=0&project_id=0$/, api: /\/api\/testcases\?/, apiTotal: ET.tcDraft, domTotal: ET.tcDraft, filters: ["全部项目", "草稿"], note: "36 条" } },

  // ---- 全部状态矩阵（代表单元格）
  { id: "matrix-req-draft", area: "状态矩阵", name: "需求 · 草稿 3291", click: clickMatrix("requirements", "draft"), wait: "nav", expect: { route: /^\/requirements\?review_status=draft&stale=0&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqDraft, domTotal: ET.reqDraft, filters: ["全部项目", "草稿", "生效中"], note: "3291 条草稿（未失效；另有 2 条草稿失效计入已失效 28）" } },
  { id: "matrix-req-rejected", area: "状态矩阵", name: "需求 · 已驳回 0", click: clickMatrix("requirements", "rejected"), wait: "nav", expect: { route: /^\/requirements\?review_status=rejected&stale=0&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqRejected, domTotal: ET.reqRejected, rows: 0, filters: ["全部项目", "已驳回", "生效中"], note: "0 条 → 空态（可点 0 进入）" } },
  { id: "matrix-tc-approved", area: "状态矩阵", name: "用例 · 已通过 0", click: clickMatrix("testcases", "approved"), wait: "nav", expect: { route: /^\/testcases\?status=approved&stale=0&project_id=0$/, api: /\/api\/testcases\?/, apiTotal: ET.tcApproved, domTotal: ET.tcApproved, rows: 0, filters: ["全部项目", "已通过"], note: "0 条 → 空态" } },
  { id: "matrix-tp-stale", area: "状态矩阵", name: "测试点 · 已失效 0", click: clickMatrix("testpoints", "stale"), wait: "nav", expect: { route: /^\/testpoints\?review_status=all&stale=1&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpStale, domTotal: ET.tpStale, rows: 0, filters: ["全部项目", "仅已失效"], note: "0 条 → 空态" } },

  // ---- 最近工作：最近执行行 / 全部
  { id: "recent-exec-2", area: "最近执行", name: "行 Web #2（当前）", click: clickExecRow(2), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #2")), expect: { route: /^\/e2e\/runs\?id=2(?:&project_id=6)?$/, drawerIncludes: "执行报告 #2", locateId: 2, note: "行点击 → #2 报告" } },
  { id: "recent-exec-37", area: "最近执行", name: "行 Web #37（全部通过）", click: clickExecRow(37), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("执行报告 #37")), expect: { route: /^\/e2e\/runs\?id=37(?:&project_id=6)?$/, drawerIncludes: "执行报告 #37", locateId: 37, note: "行点击 → #37 报告" } },
  { id: "recent-head-all", area: "最近执行", name: "标题栏「全部 →」", click: (page) => page.locator(".recent-head-actions button.link-btn-inline").click(), wait: "nav", expect: { route: /^\/e2e\/runs\?project_id=0$/, api: /\/api\/e2e\/runs\?/, apiTotal: ET.runsAll, domTotal: ET.runsAll, filters: ["全部项目"], note: "全部执行 37 条" } },
  { id: "recent-foot-all", area: "最近执行", name: "底部「全部执行 →」", click: (page) => page.locator(".recent-foot button").click(), wait: "nav", expect: { route: /^\/e2e\/runs\?project_id=0$/, api: /\/api\/e2e\/runs\?/, apiTotal: ET.runsAll, domTotal: ET.runsAll, filters: ["全部项目"], note: "全部执行 37 条" } },

  // ---- 最近操作行（当前 5 行：suite + scenario18×2 + scenario15×2 + scenario17 + scenario13）
  { id: "ops-row-0", area: "最近操作", name: "行 1 · 编辑测试套件", click: clickOpsRow(0), wait: "nav", expect: { route: /^\/e2e\/suites\?project_id=6$/, rows: 1, needles: ["工作台 UI 自测套件"], knownLocate: "list-only", note: "对象=套件 5；落地 /e2e/suites（默认项目 6，唯一行即套件 5 可见）；无对象 query、无高亮/编辑弹窗 → 未定位具体对象" } },
  { id: "ops-row-1", area: "最近操作", name: "行 2 · 通过测试场景（合并 2 次）", click: clickOpsRow(1), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("编辑测试场景 #18")), expect: { route: /^\/e2e\/scenarios\?scenario_id=18(?:&project_id=0)?$/, drawerIncludes: "编辑测试场景 #18", locateId: 18, note: "对象=场景 18；?scenario_id=18 直达编辑器（已定位）" }, shot: "entry-ops-scenario-editor.png" },
  { id: "ops-row-3", area: "最近操作", name: "行 4 · 通过测试场景（场景 17）", click: clickOpsRow(3), wait: "drawer", waitFor: () => [...document.querySelectorAll(".el-drawer")].some((e) => e.offsetParent !== null && e.innerText.includes("编辑测试场景 #17")), expect: { route: /^\/e2e\/scenarios\?scenario_id=17(?:&project_id=0)?$/, drawerIncludes: "编辑测试场景 #17", locateId: 17, note: "对象=场景 17；直达编辑器（已定位）" } },

  // ---- 最近处理 继续处理（当前最近记录 = 编辑测试套件 5）
  { id: "resume-continue", area: "最近处理", name: "继续处理（编辑测试套件 5）", click: (page) => page.locator(".resume .btn").click(), wait: "nav", expect: { route: /^\/e2e\/suites\?project_id=6$/, rows: 1, needles: ["工作台 UI 自测套件"], knownLocate: "list-only", note: "对象=套件 5；落地 /e2e/suites（默认项目 6，唯一行即套件 5）；无 query/高亮/编辑弹窗 → 未定位具体对象" }, shot: "entry-resume-suite.png" },
];

function slug(s) {
  return String(s).replace(/[^\w\u4e00-\u9fa5]+/g, "-").slice(0, 40);
}

async function runEntry(spec) {
  const exp = spec.expect || {};
  const s = await newSession(1440, 900);
  const rec = { id: spec.id, area: spec.area, name: spec.name, expect: exp, needles: spec.needles || [] };
  let err = null;
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    s.apiCalls.length = 0;
    s.requests.length = 0;
    s.errors.length = 0;
    await spec.click(s.page);
    if (spec.wait === "nav") {
      await s.page.waitForFunction(() => location.pathname !== "/", null, { timeout: 15000 });
      await settleTarget(s.page, spec.settleMs ?? 500);
    } else if (spec.wait === "drawer") {
      await s.page.waitForFunction(
        (sel) => [...document.querySelectorAll(sel)].some((e) => e.offsetParent !== null),
        spec.drawerSel || ".el-drawer",
        { timeout: 15000 },
      );
      if (spec.waitFor) await s.page.waitForFunction(spec.waitFor, null, { timeout: 15000 }).catch(() => {});
      await s.page.waitForTimeout(spec.settleMs ?? 900);
    }
    const target = await collectTarget(s.page, exp.needles || []);
    rec.target = {
      url: target.url,
      h1: target.h1,
      pagTotal: target.pagTotal,
      rows: target.rows,
      selects: target.selects,
      empty: target.empty,
      toasts: target.toasts,
      needles: target.needles,
      drawers: target.drawers.map((d) => d.text.slice(0, 360)),
      dialogs: target.dialogs.map((d) => d.text.slice(0, 200)),
      firstRows: target.tableRowTexts.slice(0, 4),
    };
    rec.requests = s.requests.filter((r) => r.method !== "GET");
    rec.apiCalls = s.apiCalls.filter((c) => c.url.includes("/api/")).map((c) => ({ url: c.url, status: c.status, total: c.total, items: c.items }));
    rec.errors = [...s.errors];
    const domTotal = parseNum(target.pagTotal) ?? target.rows;
    rec.domTotal = domTotal;
    const apiCalls = s.apiCalls.filter((c) => c.total != null);
    const listCall = exp.api ? apiCalls.filter((c) => exp.api.test(c.url)).pop() : null;
    rec.listApi = listCall ? { url: listCall.url, total: listCall.total } : null;

    // 定位判定
    const drawerText = target.drawers.map((d) => d.text).join(" ");
    const reportM = drawerText.match(/执行报告\s*#(\d+)/);
    const editorM = drawerText.match(/编辑测试场景\s*#(\d+)/);
    rec.located = reportM
      ? { kind: "report", objectId: Number(reportM[1]) }
      : editorM
        ? { kind: "editor", objectId: Number(editorM[1]) }
        : target.dialogs.length
          ? { kind: "dialog", objectId: null }
          : { kind: "list", objectId: null };
    rec.locatedObjectName = (() => {
      const m = drawerText.match(/编辑测试场景\s*#\d+/) || null;
      return m ? m[0] : null;
    })();

    // 断言
    const problems = [];
    if (exp.route) {
      const ok = exp.route instanceof RegExp ? exp.route.test(target.url) : target.url.includes(exp.route);
      if (!ok) problems.push(`URL 期望 ${exp.route} 实际 ${target.url}`);
    }
    if (exp.h1 && !target.h1.includes(exp.h1)) problems.push(`页面标题=${target.h1} 期望含 ${exp.h1}`);
    if (exp.api && listCall) {
      if (exp.apiTotal != null && listCall.total !== exp.apiTotal) problems.push(`列表 API total=${listCall.total} 期望 ${exp.apiTotal}`);
    } else if (exp.apiTotal != null) {
      problems.push("未捕获到列表 API total");
    }
    if (exp.domTotal != null && domTotal !== exp.domTotal) problems.push(`目标页条数=${domTotal} 期望 ${exp.domTotal}`);
    if (exp.rows != null && target.rows !== exp.rows) problems.push(`目标页行数=${target.rows} 期望 ${exp.rows}`);
    for (const f of exp.filters || []) {
      if (!target.selects.join(" | ").includes(f)) problems.push(`筛选缺少「${f}」（实际：${target.selects.join(" | ")}）`);
    }
    for (const n of exp.needles || []) {
      if (target.needles[n] === false) problems.push(`页面缺少文案「${n}」`);
    }
    if (exp.drawerIncludes && !drawerText.includes(exp.drawerIncludes)) problems.push(`抽屉缺少「${exp.drawerIncludes}」`);
    if (exp.locateId != null && rec.located.objectId !== exp.locateId) problems.push(`未定位到对象 #${exp.locateId}（实际 ${JSON.stringify(rec.located)}）`);
    // 未归属特例：把实际与期望差异写清
    if (exp.knownBug === "UNASSIGNED") {
      if (target.url.includes("project_id=-1")) problems.push("未归属深链未被保留（URL 应含 project_id=-1）");
      if (domTotal !== ET.runsUnassigned) problems.push(`目标页条数=${domTotal}，期望未归属 ${ET.runsUnassigned}（实际落点见 target.url / listApi）`);
    }
    rec.ok = problems.length === 0;
    rec.problems = problems;
    rec.conclusion = rec.ok ? "PASS 入口落点与首页数字/对象一致" : `FAIL：${problems.join("；")}`;
    audit.entries.push(rec);
    check(`入口 ${spec.area} · ${spec.name}`, rec.ok, rec.ok ? target.url : `${target.url} — ${problems.join("；")}`);
    if (spec.shot) await s.page.screenshot({ path: path.join(SHOTS, spec.shot) });
  } catch (e) {
    err = String(e?.message || e).slice(0, 400);
    rec.ok = false;
    rec.problems = [`执行异常：${err}`];
    rec.errors = [...s.errors];
    audit.entries.push(rec);
    check(`入口 ${spec.area} · ${spec.name}`, false, err);
  } finally {
    await s.context.close();
  }
}
if (!SKIP_ENTRIES) for (const spec of ENTRIES) await runEntry(spec);

// 未归属缺陷单独记录
{
  const e = audit.entries.find((x) => x.id === "proj-unassigned");
  finding(
    "DEF-UNASSIGNED",
    "P1",
    "defect",
    "首页「查看未归属记录」落到项目 6（15 条）而非未归属 13 条（既有缺陷，E2ERunsView 未启用未归属筛选）",
    `入口链接 /e2e/runs?project_id=-1；实际 URL=${e?.target?.url}，列表 API=${e?.listApi?.url || "?"}（total=${e?.listApi?.total}），页面 ${e?.target?.rows} 行，筛选=${JSON.stringify(e?.target?.selects)}。根因：E2ERunsView 的 ProjectFilter 未传 show-unassigned（默认 false），resolve(-1) 拒绝 -1 后回退首个项目（projects[0]=6），URL 被归一为 project_id=6；后端 /api/e2e/runs?project_id=-1 本身支持并返回 13 条。`,
    "homepage-1440x900-first.png（未归属 13）、entry-unassigned.png、raw/filter-totals.json",
  );
}

// ================================================================ D. 首页局部交互（不离开首页）
console.log("\n=== D. 首页局部交互 ===");
const I = {};
{
  const s = await newSession(1440, 900);
  const p = s.page;
  try {
    await p.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(p);
    // 1) 治理展开
    await p.getByRole("button", { name: "展开治理明细", exact: true }).click();
    await p.waitForSelector("#gov-detail .gov-sub");
    await p.waitForTimeout(350);
    I.govExpanded = await p.evaluate(() => {
      const qa = (sel) => [...document.querySelectorAll(sel)];
      const t = (e) => (e?.innerText || "").replace(/\s+/g, " ").trim();
      return {
        subs: qa(".gov-sub").map((e) => ({ text: t(e), button: t(e.querySelector("button")), aria: e.querySelector("button")?.getAttribute("aria-label"), title: e.querySelector("button")?.getAttribute("title") })),
        note: t(document.querySelector(".gov-note")),
        moreAria: document.querySelector(".g-more")?.getAttribute("aria-label"),
        moreExpanded: document.querySelector(".g-more")?.getAttribute("aria-expanded"),
        controls: document.querySelector(".g-more")?.getAttribute("aria-controls"),
        controlsExists: !!document.getElementById("gov-detail"),
        rowTexts: qa(".q-row").map((e) => t(e)),
        foot: t(document.querySelector(".q-foot")),
      };
    });
    await p.screenshot({ path: path.join(SHOTS, "1440x900-governance-expanded.png") });
    const subMap = Object.fromEntries(I.govExpanded.subs.map((x) => [x.text.split(" ")[0], x]));
    const expectGov = [
      ["信息不足/待确认", C.general_open, C.general_requirements, C.general_by_scope.on_needs_review, C.general_requirements_actionable],
      ["疑似重复质疑点", C.by_kind.duplicate, C.by_kind_requirements.duplicate, C.by_kind_scope.duplicate.on_needs_review, C.by_kind_requirements_actionable.duplicate],
      ["不完整质疑点", C.by_kind.incomplete, C.by_kind_requirements.incomplete, C.by_kind_scope.incomplete.on_needs_review, C.by_kind_requirements_actionable.incomplete],
      ["不一致质疑点", C.by_kind.inconsistency, C.by_kind_requirements.inconsistency, C.by_kind_scope.inconsistency.on_needs_review, C.by_kind_requirements_actionable.inconsistency],
      ["歧义质疑点", C.by_kind.ambiguity, C.by_kind_requirements.ambiguity, C.by_kind_scope.ambiguity.on_needs_review, C.by_kind_requirements_actionable.ambiguity],
    ];
    const govProblems = [];
    for (const [label, open, req, act, reqAct] of expectGov) {
      const row = I.govExpanded.subs.find((x) => x.text.startsWith(label));
      if (!row) {
        govProblems.push(`缺少 ${label}`);
        continue;
      }
      if (!row.text.includes(`问题总量 ${open}`)) govProblems.push(`${label} 问题总量≠${open}`);
      if (!row.text.includes(`涉及 ${req} 条需求`)) govProblems.push(`${label} 涉及需求≠${req}`);
      if (!row.text.includes(`当前可处理 ${act}（${reqAct} 条需求）`)) govProblems.push(`${label} 当前可处理≠${act}（${reqAct} 条需求）`);
    }
    check("治理展开 5 行（general + 4 个非零 kind；infeasible=0 不展示）", I.govExpanded.subs.length === 5 && !I.govExpanded.subs.some((x) => x.text.startsWith("不可行")), `${I.govExpanded.subs.length} 行：${I.govExpanded.subs.map((x) => x.text.split(" ")[0]).join("、")}`);
    check("治理展开三口径逐类与 summary/SQL 一致", govProblems.length === 0, govProblems.join("；"));
    check("治理 CTA 文案与可处理数：178 / 22 / 4 / 查看涉及需求 / 查看涉及需求", I.govExpanded.subs.map((x) => x.button).join(" | ") === "去处理 178 条 | 去处理 22 条 | 去处理 4 条 | 查看涉及需求 | 查看涉及需求", I.govExpanded.subs.map((x) => `${x.button} (${x.aria})`).join(" | "));
    check("治理 aria-expanded/aria-controls 展开态有效（#gov-detail 存在）", I.govExpanded.moreExpanded === "true" && I.govExpanded.moreAria === "收起治理明细" && I.govExpanded.controlsExists, `${I.govExpanded.moreAria}/${I.govExpanded.moreExpanded}/controls=${I.govExpanded.controls}`);
    finding(
      "OBS-GOV-CLASSES",
      "P2",
      "confirm",
      "治理合并行「5 类」口径 = general + 4 个非零 kind（infeasible=0 被过滤），并非「5 类（2711）+ general（227）」的 6 个桶",
      `当前 open>0 的 kind 为 inconsistency/duplicate/ambiguity/incomplete（infeasible=0），加上 general 合计 =5 行，故显示「5 类」；若 infeasible 后续出现 >0，将显示「6 类」，与「5 类质疑点 + general 单列」的文档口径不一致。展开行含「信息不足/待确认」227/151/178，且 gov-note 写「信息不足单列」但实际与 5 类同列展示。总数 2,938 与当前可处理 206 仍正确。`,
      "1440x900-governance-expanded.png、raw/summary.json",
    );
    // 2) 全部待办展开
    await p.locator(".q-foot button").click();
    await p.waitForTimeout(350);
    I.allTodo = await p.evaluate(() => {
      const vis = (e) => e.offsetParent !== null;
      const t = (e) => (e?.innerText || "").replace(/\s+/g, " ").trim();
      return {
        visibleRows: [...document.querySelectorAll(".q-row")].filter(vis).map((e) => t(e)),
        allRows: [...document.querySelectorAll(".q-row")].map((e) => ({ text: t(e), vis: vis(e) })),
        foot: t(document.querySelector(".q-foot")),
        footBtnAria: document.querySelector(".q-foot button")?.getAttribute("aria-label"),
        footBtnText: t(document.querySelector(".q-foot button")),
      };
    });
    await p.screenshot({ path: path.join(SHOTS, "1440x900-all-todo.png") });
    check("展开其余待办：1440 可见 8 行（6 + 回溯 + 失效恢复），页脚「已显示全部 12 项」", I.allTodo.visibleRows.length === 8 && I.allTodo.foot.includes("已显示全部 12 项") && I.allTodo.footBtnAria === "收起其余待办", `${I.allTodo.visibleRows.length} / ${I.allTodo.foot} / ${I.allTodo.footBtnAria}`);
    check("展开后「已通过需求待回溯 开放质疑点 103 条」「已失效资产待恢复 28 条」可见", I.allTodo.visibleRows.some((r) => r.includes("已通过需求待回溯") && r.includes("103 条")) && I.allTodo.visibleRows.some((r) => r.includes("已失效资产待恢复") && r.includes("28 条")), I.allTodo.visibleRows.slice(6).join(" || "));
    // 收起
    await p.locator(".q-foot button").click();
    await p.waitForTimeout(250);
    // 3) 分类 Tab
    I.tabs = {};
    for (const tab of ["执行", "复核", "治理", "恢复", "全部"]) {
      await p.getByRole("tab", { name: new RegExp(`^${tab} \\d+$`) }).click();
      await p.waitForTimeout(300);
      I.tabs[tab] = await p.evaluate(() => {
        const vis = (e) => e.offsetParent !== null;
        const t = (e) => (e?.innerText || "").replace(/\s+/g, " ").trim();
        return {
          rows: [...document.querySelectorAll(".q-row")].filter(vis).map((e) => t(e)),
          selected: [...document.querySelectorAll(".qtab")].filter((b) => b.getAttribute("aria-selected") === "true").map((b) => t(b)),
          foot: t(document.querySelector(".q-foot")),
          empty: t(document.querySelector(".sd-empty")),
        };
      });
      if (tab === "恢复") await p.screenshot({ path: path.join(SHOTS, "1440x900-queue-recover-tab.png") });
    }
    check("Tab 执行：仅 1 行「执行失败 当前 1 项」", I.tabs["执行"].rows.length === 1 && I.tabs["执行"].rows[0].includes("执行失败"), I.tabs["执行"].rows.join(" || "));
    check("Tab 复核：4 行（需求/用例/测试点/Web 场景）", I.tabs["复核"].rows.length === 4 && ["待复核需求", "待复核用例", "待复核测试点", "待审核 Web 场景"].every((x) => I.tabs["复核"].rows.some((r) => r.includes(x))), I.tabs["复核"].rows.map((r) => r.slice(0, 12)).join(" | "));
    check("Tab 治理：1 行合并「治理事项 5 类 / 2,938 / 206」", I.tabs["治理"].rows.length === 1 && I.tabs["治理"].rows[0].includes("治理事项") && I.tabs["治理"].rows[0].includes("2,938"), I.tabs["治理"].rows.join(" || "));
    check("Tab 恢复：2 行（回溯 + 失效恢复），不受 1440 折叠限制", I.tabs["恢复"].rows.length === 2 && I.tabs["恢复"].rows.some((r) => r.includes("已通过需求待回溯")) && I.tabs["恢复"].rows.some((r) => r.includes("已失效资产待恢复")), I.tabs["恢复"].rows.map((r) => r.slice(0, 14)).join(" | "));
    check("Tab 全部：恢复初始 6 行可见，页脚恢复折叠提示", I.tabs["全部"].rows.length === 6 && I.tabs["全部"].foot.includes("未展开"), `${I.tabs["全部"].rows.length} / ${I.tabs["全部"].foot}`);
    // 4) 状态矩阵
    await p.getByRole("button", { name: "展开全部状态", exact: true }).click();
    await p.waitForSelector(".asset-matrix tbody tr");
    await p.waitForTimeout(400);
    I.matrix = await p.evaluate(() => {
      const rows = [...document.querySelectorAll(".asset-matrix tbody tr")].map((tr) => ({
        key: tr.getAttribute("data-asset-row"),
        cells: [...tr.querySelectorAll("th,td")].map((td) => (td.innerText || "").replace(/\s+/g, " ").trim()),
        cellTitles: [...tr.querySelectorAll("button")].map((b) => ({ text: (b.innerText || "").trim(), title: b.getAttribute("title"), aria: b.getAttribute("aria-label") })),
      }));
      const t = (e) => (e?.innerText || "").replace(/\s+/g, " ").trim();
      return {
        rows,
        notes: t(document.querySelector(".ledger-notes")),
        allStatesAria: [...document.querySelectorAll(".pipe-sum button")].map((b) => ({ text: t(b), aria: b.getAttribute("aria-label"), expanded: b.getAttribute("aria-expanded") })),
      };
    });
    await p.locator(".pipeline-card").scrollIntoViewIfNeeded();
    await p.waitForTimeout(250);
    await p.screenshot({ path: path.join(SHOTS, "1440x900-asset-matrix.png") });
    const mRows = Object.fromEntries(I.matrix.rows.map((r) => [r.key, r.cells]));
    check("全部状态矩阵 5 行（项目/文档/需求/测试点/用例）", I.matrix.rows.length === 5 && I.matrix.rows.map((r) => r.key).join(",") === "projects,documents,requirements,testpoints,testcases", I.matrix.rows.map((r) => r.key).join(","));
    check("矩阵需求行：3549 = 112 待复核 + 3291 草稿 + 118 已通过 + 0 驳回 + 28 已失效", mRows.requirements?.join(" ") === "需求 3549 112 3291 118 28 0", mRows.requirements?.join(" "));
    check("矩阵测试点行：74 = 1 + 28 + 45 + 0 + 0；用例行：160 = 124 + 36 + 0 + 0 + 0", mRows.testpoints?.join(" ") === "测试点 74 1 28 45 0 0" && mRows.testcases?.join(" ") === "用例 160 124 36 0 0 0", `${mRows.testpoints?.join(" ")} | ${mRows.testcases?.join(" ")}`);
    check("矩阵合计口径说明：待复核+草稿+已通过+已驳回+已失效=总量", (I.matrix.notes || "").includes("待复核 + 草稿 + 已通过 + 已驳回 + 已失效 = 总量"), I.matrix.notes.slice(0, 100));
    await p.getByRole("button", { name: "收起全部状态", exact: true }).click();
    await p.waitForTimeout(250);
    // 5) 最近操作 tab + 全部记录抽屉
    await p.getByRole("tab", { name: "最近操作", exact: true }).click();
    await p.waitForTimeout(400);
    I.opsTab = await p.evaluate(() => {
      const t = (e) => (e?.innerText || "").replace(/\s+/g, " ").trim();
      const vis = (e) => e.offsetParent !== null;
      return {
        rows: [...document.querySelectorAll(".op-row")].map((r) => ({ text: t(r), aria: r.getAttribute("aria-label"), title: r.getAttribute("title"), vis: vis(r) })),
        note: t(document.querySelector(".ops-note")),
        foot: t(document.querySelector(".recent-foot")),
        footBtn: t(document.querySelector(".recent-foot button")),
        footBtnAria: document.querySelector(".recent-foot button")?.getAttribute("aria-label"),
        tabs: [...document.querySelectorAll(".tabs [role=tab]")].map((b) => ({ text: t(b), selected: b.getAttribute("aria-selected"), controls: b.getAttribute("aria-controls"), id: b.id })),
        panels: [...document.querySelectorAll("[role=tabpanel]")].map((pn) => ({ id: pn.id, labelledby: pn.getAttribute("aria-labelledby"), display: getComputedStyle(pn).display })),
        opsTabPanelExists: !!document.getElementById("ops-panel"),
        execPanelExists: !!document.getElementById("exec-panel"),
        execTabIdExists: !!document.getElementById("exec-tab"),
        opsTabIdExists: !!document.getElementById("ops-tab"),
      };
    });
    await p.screenshot({ path: path.join(SHOTS, "1440x900-ops-tab.png") });
    check("最近操作 5 行 + 折叠说明（另有 3 条未显示）", I.opsTab.rows.length === 5 && I.opsTab.note.includes("另有 3 条未显示"), `${I.opsTab.rows.length} / ${I.opsTab.note}`);
    check("最近操作行 1=编辑测试套件；行 2/3=合并 2 次操作；行 4/5=通过场景", I.opsTab.rows[0].text.includes("编辑测试套件「工作台 UI 自测套件」") && I.opsTab.rows[1].text.includes("2 次操作") && I.opsTab.rows[2].text.includes("2 次操作") && I.opsTab.rows[3].text.includes("通过测试场景") && I.opsTab.rows[4].text.includes("通过测试场景"), I.opsTab.rows.map((r) => r.text.slice(0, 26)).join(" | "));
    check("最近操作 Tab 语义：时间倒序 + 底部「最近操作 5 条 · 按时间倒序」", I.opsTab.foot.includes("最近操作 5 条 · 按时间倒序") && I.opsTab.footBtn === "全部记录 →", `${I.opsTab.foot} / ${I.opsTab.footBtn}`);
    check("最近操作 5 行可见（1440）", I.opsTab.rows.every((r) => r.vis), JSON.stringify(I.opsTab.rows.map((r) => r.vis)));
    // 抽屉：首次打开（footer 按钮）
    await p.locator(".recent-foot button").click();
    await p.waitForSelector(".record-row");
    await p.waitForTimeout(500);
    I.drawer = { stages: [] };
    const drawerSnap = async () =>
      p.evaluate(() => {
        const vis = (e) => e.offsetParent !== null;
        const rows = [...document.querySelectorAll(".record-row")].filter(vis);
        return {
          visibleDrawers: [...document.querySelectorAll(".el-drawer")].filter(vis).length,
          title: [...document.querySelectorAll(".el-drawer")].filter(vis).map((e) => (e.querySelector(".el-drawer__header")?.innerText || "").trim())[0] || "",
          summary: (document.querySelector(".record-summary")?.innerText || "").trim(),
          rows: rows.length,
          first: rows[0]?.getAttribute("data-record-id"),
          last: rows[rows.length - 1]?.getAttribute("data-record-id"),
          firstText: (rows[0]?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 110),
          moreBtn: (document.querySelector(".record-more")?.innerText || "").trim(),
          moreVisible: !!document.querySelector(".record-more button") && document.querySelector(".record-more button").offsetParent !== null,
          refreshVisible: !!document.querySelector(".record-head .link-btn") && document.querySelector(".record-head .link-btn").offsetParent !== null,
          note: (document.querySelector(".record-note")?.innerText || "").replace(/\s+/g, " ").trim(),
        };
      });
    I.drawer.stages.push(await drawerSnap());
    await p.screenshot({ path: path.join(SHOTS, "1440x900-all-records-drawer.png") });
    await p.getByRole("button", { name: "加载更早操作记录", exact: true }).click();
    await p.waitForFunction(() => document.querySelectorAll(".record-row").length >= 400, null, { timeout: 12000 }).catch(() => {});
    await p.waitForTimeout(600);
    I.drawer.stages.push(await drawerSnap());
    await p.getByRole("button", { name: "加载更早操作记录", exact: true }).click();
    await p.waitForFunction(() => document.querySelectorAll(".record-row").length >= 497, null, { timeout: 12000 }).catch(() => {});
    await p.waitForTimeout(700);
    I.drawer.stages.push(await drawerSnap());
    await p.screenshot({ path: path.join(SHOTS, "1440x900-all-records-drawer-loaded.png") });
    // 刷新（回到第一页 200 条）
    await p.getByRole("button", { name: "刷新操作记录", exact: true }).click();
    await p.waitForFunction(() => document.querySelectorAll(".record-row").length === 200, null, { timeout: 10000 }).catch(() => {});
    await p.waitForTimeout(600);
    I.drawer.stages.push(await drawerSnap());
    check("全部记录抽屉：初始 200 条 + 可加载更早 + 顺序 497→298", I.drawer.stages[0].visibleDrawers === 1 && I.drawer.stages[0].title === "操作记录" && I.drawer.stages[0].rows === 200 && I.drawer.stages[0].first === "497" && I.drawer.stages[0].last === "298" && I.drawer.stages[0].moreVisible && I.drawer.stages[0].summary.includes("已加载 200 条，可继续加载更早记录"), JSON.stringify(I.drawer.stages[0]));
    check("全部记录抽屉：加载更早 → 400 条；再加载 → 497 条且按钮消失、显示「已显示全部 497 条记录」", I.drawer.stages[1].rows === 400 && I.drawer.stages[2].rows === 497 && I.drawer.stages[2].first === "497" && I.drawer.stages[2].last === "1" && !I.drawer.stages[2].moreVisible && I.drawer.stages[2].summary.includes("已显示全部 497 条记录"), `${I.drawer.stages[1].rows} → ${I.drawer.stages[2].rows} / last=${I.drawer.stages[2].last} / ${I.drawer.stages[2].summary}`);
    check("全部记录抽屉：刷新回到 200 条、可继续加载（行为记录）", I.drawer.stages[3].rows === 200 && I.drawer.stages[3].moreVisible && I.drawer.stages[3].summary.includes("已加载 200 条"), JSON.stringify({ rows: I.drawer.stages[3].rows, summary: I.drawer.stages[3].summary }));
    finding("OBS-DRAWER-REFRESH", "P3", "tradeoff", "全部记录抽屉「刷新」回到第 1 页 200 条（已加载更早的 400/497 条被重置）", `实测：加载至 497 条后点刷新 → ${I.drawer.stages[3].rows} 条、按钮重新出现。行为可理解（重新加载首页）但会丢失已翻页位置；刷新期间无「已加载更早记录将重置」提示。`, "1440x900-all-records-drawer-loaded.png");
    // Escape 关闭
    await p.keyboard.press("Escape");
    await p.waitForTimeout(500);
    I.drawerEscClosed = await p.evaluate(() => [...document.querySelectorAll(".el-drawer")].filter((e) => e.offsetParent !== null).length === 0);
    check("全部记录抽屉 Escape 可关闭", I.drawerEscClosed, "");
    // 标题栏「全部 →」也打开抽屉
    await p.getByRole("tab", { name: "最近操作", exact: true }).click();
    await p.waitForTimeout(250);
    await p.locator(".recent-head-actions button.link-btn-inline").click();
    await p.waitForSelector(".record-row");
    await p.waitForTimeout(400);
    I.drawerFromHead = await p.evaluate(() => ({ drawers: [...document.querySelectorAll(".el-drawer")].filter((e) => e.offsetParent !== null).length, rows: document.querySelectorAll(".record-row").length }));
    await p.keyboard.press("Escape");
    await p.waitForTimeout(450);
    check("最近操作标题栏「全部 →」同样打开全部记录抽屉", I.drawerFromHead.drawers === 1 && I.drawerFromHead.rows === 200, JSON.stringify(I.drawerFromHead));
    // 跑马灯记录项：最近操作标题栏 aria 对照
    I.headAria = await p.evaluate(() => ({
      opsHead: document.querySelector(".recent-head-actions button.link-btn-inline")?.getAttribute("aria-label"),
      opsFoot: document.querySelector(".recent-foot button")?.getAttribute("aria-label"),
    }));
    await p.getByRole("tab", { name: "最近执行", exact: true }).click();
    await p.waitForTimeout(300);
    I.execHeadAria = await p.evaluate(() => ({
      head: document.querySelector(".recent-head-actions button.link-btn-inline")?.getAttribute("aria-label"),
      foot: document.querySelector(".recent-foot button")?.getAttribute("aria-label"),
      footText: (document.querySelector(".recent-foot button")?.innerText || "").trim(),
    }));
    check("最近工作标题栏/底部按钮 aria 与实际行为一致（执行：查看/打开全部执行记录；操作：查看/打开全部操作记录）", I.headAria.opsHead === "查看全部操作记录" && I.headAria.opsFoot === "打开全部操作记录" && I.execHeadAria.head === "查看全部执行记录" && I.execHeadAria.foot === "打开全部执行记录" && I.execHeadAria.footText === "全部执行 →", JSON.stringify({ ...I.headAria, ...I.execHeadAria }));

    // 6) 刷新最近动态
    s.apiCalls.length = 0;
    await p.getByRole("button", { name: "刷新最近动态", exact: true }).click();
    await p.waitForTimeout(1000);
    I.refreshRecent = {
      calls: s.apiCalls.filter((c) => /\/api\/(e2e\/runs|executions)\?/.test(c.url)).map((c) => ({ url: c.url, total: c.total })),
      refreshAria: await p.getByRole("button", { name: "刷新最近动态", exact: true }).getAttribute("aria-label"),
      rows: await p.evaluate(() => [...document.querySelectorAll(".exec-row")].filter((e) => e.offsetParent !== null).length),
    };
    check("刷新最近动态：重新请求 e2e/runs 与 executions（只读）且行保持 4 行", I.refreshRecent.calls.length >= 2 && [ET.runsAll, E.web.runs].includes(I.refreshRecent.calls[0]?.total ?? -1) && I.refreshRecent.rows === 4, `captured=${JSON.stringify(I.refreshRecent.calls)}; rows=${I.refreshRecent.rows}`);
    if (I.refreshRecent.calls.length === 0) {
      finding(
        "DEF-REFRESH-NOOP",
        "P1",
        "defect",
        "「刷新最近动态」按钮点击后不发起任何请求（无操作）：refreshRecentExecNow 置位 execRefreshing 后调用 refreshExecNow，后者又因同一标志为 true 直接 return（双锁 early-return）",
        "旧版生产实测：点击按钮后 1.5s 内 /api/ 请求 0 个（此前/此后均可用）；刷新图标不旋转、标题「上次刷新」不变。代码：DashboardView.vue refreshRecentExecNow() { if (execRefreshing.value) return; execRefreshing.value = true; try { await refreshExecNow(); } ... }，refreshExecNow() 开头同样 if (execRefreshing.value) return。方案 70 验收脚本只断言「点击后行数≥4、首行含执行失败」，未断言发生请求，故未暴露。修复：refreshRecentExecNow 直接 await fetchFeeds()+notifyErrors(false)（或去掉内层 guard）。",
        "audit-live.json → interactions.refreshRecent；基线源码 refreshRecentExecNow/refreshExecNow（当前工作区仍存在双锁）",
      );
    }

    // 7) 运行脉搏口径弹层
    await p.locator(".pulse-info-btn").click();
    await p.waitForTimeout(600);
    I.pulseInfo = await p.evaluate(() => {
      const vis = [...document.querySelectorAll(".el-popover")].filter((e) => e.offsetParent !== null);
      return { count: vis.length, text: vis.map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()).join(" ").slice(0, 1200) };
    });
    await p.screenshot({ path: path.join(SHOTS, "1440x900-pulse-caliber.png") });
    check("运行脉搏口径弹层可打开且含运行级/项级/分域/失败定位/Signal Desk 语义", I.pulseInfo.count === 1 && ["运行级", "项级", "分域", "失败定位", "Signal Desk 语义", "37 次执行、37 次终态", "21 次通过、16 次失败", "118", "35", "77.1%"].every((t) => I.pulseInfo.text.includes(t)), I.pulseInfo.text.slice(0, 200));
    await p.keyboard.press("Escape");
    await p.waitForTimeout(300);

    // 8) 运行中任务抽屉（真实态：空闲）
    await p.getByRole("button", { name: "查看运行中任务详情", exact: true }).click();
    await p.waitForSelector(".jobs-drawer-body");
    await p.waitForTimeout(500);
    I.jobsReal = await p.evaluate(() => {
      const vis = (e) => e.offsetParent !== null;
      const body = [...document.querySelectorAll(".jobs-drawer-body")].filter(vis)[0];
      return {
        drawerVisible: vis(body),
        title: (body?.closest(".el-drawer")?.querySelector(".el-drawer__header")?.innerText || "").trim(),
        text: (body?.innerText || "").replace(/\s+/g, " ").trim(),
        refreshAria: body?.querySelector("button[aria-label='刷新任务状态']")?.getAttribute("aria-label"),
      };
    });
    await p.screenshot({ path: path.join(SHOTS, "1440x900-jobs-drawer.png") });
    check("运行中任务抽屉（真实空闲态）：标题、刷新按钮、当前没有运行中的 AI 任务", I.jobsReal.drawerVisible && I.jobsReal.title === "运行中任务" && I.jobsReal.refreshAria === "刷新任务状态" && I.jobsReal.text.includes("当前没有运行中的 AI 任务"), JSON.stringify(I.jobsReal).slice(0, 240));
    await p.getByRole("button", { name: "刷新任务状态", exact: true }).click();
    await p.waitForTimeout(700);
    I.jobsRefresh = await p.evaluate(() => ({ text: (document.querySelector(".jobs-drawer-body")?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 160) }));
    await p.keyboard.press("Escape");
    await p.waitForTimeout(500);
    check("运行中任务抽屉刷新可用，Escape 关闭", (await p.evaluate(() => [...document.querySelectorAll(".el-drawer")].filter((e) => e.offsetParent !== null).length)) === 0 && I.jobsRefresh.text.includes("当前没有运行中的 AI 任务"), I.jobsRefresh.text);
    check("本段交互 0 控制台/页面错误", s.errors.length === 0, s.errors.slice(0, 3).join("; "));
    I.errors = [...s.errors];
  } catch (e) {
    check("局部交互段执行完成", false, String(e?.message || e).slice(0, 400));
    I.error = String(e?.stack || e).slice(0, 1200);
    I.errors = [...s.errors];
  } finally {
    await s.context.close();
  }
  audit.interactions = I;
}

// ================================================================ E. 全部记录抽屉行点击（不同 target_type / 已删除对象）
console.log("\n=== E. 全部记录抽屉行点击 ===");
const DRAWER_ENTRIES = [
  { id: "drawer-497-suite", name: "记录 497 · 编辑测试套件（e2e_suite 5）", rowId: 497, expect: { route: /^\/e2e\/suites\?project_id=6$/, rows: 1, needles: ["工作台 UI 自测套件"], note: "不定位（无 query/无高亮）；因默认项目=6，套件 5 恰好是唯一行可见" } },
  { id: "drawer-308-deleted-scenario", name: "记录 308 · 删除测试场景（e2e_scenario 16，已删除）", rowId: 308, expect: { route: /^\/e2e\/scenarios\?scenario_id=16(?:&project_id=0)?$/, rows: 15, editorAbsent: true, note: "已删除对象：404 被静默吞掉→保持列表；无「对象不存在/已删除」提示；URL 保留 scenario_id=16；控制台有 404 资源错误" } },
  { id: "drawer-214-requirement", name: "记录 214 · 编辑需求（requirement 2584「渠道差异见附录B」）", rowId: 214, expect: { route: /^\/requirements\?review_status=all&project_id=0$/, api: /\/api\/requirements\?/, apiTotal: ET.reqAll, domTotal: ET.reqAll, note: "不定位：仅落全部需求列表（3549 条）" } },
  { id: "drawer-250-testpoint", name: "记录 250 · 编辑测试点（test_point 16）", rowId: 250, expect: { route: /^\/testpoints\?review_status=all&project_id=0$/, api: /\/api\/testpoints\?/, apiTotal: ET.tpAll, domTotal: ET.tpAll, note: "不定位：仅落全部测试点列表（74 条）" } },
  { id: "drawer-271-env", name: "记录 271 · 新建 Web 环境（e2e_environment 4「平台自测（工作台）」）", rowId: 271, expect: { route: /^\/e2e\/environments\?project_id=6$/, rows: 1, needles: ["平台自测（工作台）"], note: "不定位：/e2e/environments 默认项目 6，环境 4 是唯一行可见；无高亮/编辑弹窗" } },
];
if (!SKIP_ENTRIES) for (const spec of DRAWER_ENTRIES) {
  const s = await newSession(1440, 900);
  const rec = { id: spec.id, area: "全部记录", name: spec.name, expect: spec.expect };
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.getByRole("tab", { name: "最近操作", exact: true }).click();
    await s.page.waitForTimeout(250);
    await s.page.locator(".recent-foot button").click();
    await s.page.waitForSelector(".record-row");
    await s.page.waitForTimeout(400);
    let loads = 0;
    while ((await s.page.locator(`.record-row[data-record-id="${spec.rowId}"]`).count()) === 0 && loads < 2) {
      const btn = s.page.getByRole("button", { name: "加载更早操作记录", exact: true });
      if (!(await btn.isVisible().catch(() => false))) break;
      await btn.click();
      loads += 1;
      await s.page.waitForTimeout(900);
    }
    rec.drawerLoads = loads;
    const rowLoc = s.page.locator(`.record-row[data-record-id="${spec.rowId}"]`);
    rec.rowText = (await rowLoc.innerText().catch(() => "")).replace(/\s+/g, " ").trim();
    s.errors.length = 0;
    await rowLoc.click();
    await s.page.waitForFunction(() => location.pathname !== "/", null, { timeout: 12000 });
    await settleTarget(s.page, 700);
    const target = await collectTarget(s.page, spec.expect.needles || []);
    const domTotal = parseNum(target.pagTotal) ?? target.rows;
    rec.target = { url: target.url, h1: target.h1, pagTotal: target.pagTotal, rows: target.rows, selects: target.selects, firstRows: target.tableRowTexts.slice(0, 5), drawers: target.drawers.map((d) => d.text.slice(0, 200)) };
    rec.errors = [...s.errors];
    const drawerText = target.drawers.map((d) => d.text).join(" ");
    rec.located = /执行报告\s*#(\d+)/.exec(drawerText)
      ? { kind: "report", objectId: Number(/执行报告\s*#(\d+)/.exec(drawerText)[1]) }
      : /编辑测试场景\s*#(\d+)/.exec(drawerText)
        ? { kind: "editor", objectId: Number(/编辑测试场景\s*#(\d+)/.exec(drawerText)[1]) }
        : { kind: "list", objectId: null };
    const problems = [];
    if (spec.expect.route && !spec.expect.route.test(target.url)) problems.push(`URL 期望 ${spec.expect.route} 实际 ${target.url}`);
    if (spec.expect.apiTotal != null) {
      const call = s.apiCalls.filter((c) => spec.expect.api?.test(c.url) && c.total != null).pop();
      if (!call || call.total !== spec.expect.apiTotal) problems.push(`列表 total=${call?.total} 期望 ${spec.expect.apiTotal}`);
    }
    if (spec.expect.domTotal != null && domTotal !== spec.expect.domTotal) problems.push(`条数=${domTotal} 期望 ${spec.expect.domTotal}`);
    if (spec.expect.rows != null && target.rows !== spec.expect.rows) problems.push(`行数=${target.rows} 期望 ${spec.expect.rows}`);
    for (const n of spec.expect.needles || []) if (target.needles[n] === false) problems.push(`缺少文案「${n}」`);
    if (spec.expect.editorAbsent && rec.located.kind === "editor") problems.push("已删除对象不应打开编辑器");
    rec.ok = problems.length === 0;
    rec.problems = problems;
    rec.conclusion = rec.ok ? `PASS：${target.url}（${rec.located.kind}${rec.located.objectId ? ` #${rec.located.objectId}` : ""}）` : `FAIL：${problems.join("；")}`;
    audit.entries.push(rec);
    check(`全部记录行 ${spec.name}`, rec.ok, rec.ok ? `${target.url} / 行文本「${rec.rowText.slice(0, 46)}」` : `${target.url} — ${problems.join("；")}`);
    if (spec.id === "drawer-308-deleted-scenario") await s.page.screenshot({ path: path.join(SHOTS, "entry-deleted-scenario.png") });
  } catch (e) {
    rec.ok = false;
    rec.problems = [`执行异常：${String(e?.message || e).slice(0, 300)}`];
    rec.errors = [...s.errors];
    audit.entries.push(rec);
    check(`全部记录行 ${spec.name}`, false, rec.problems[0]);
  } finally {
    await s.context.close();
  }
}
{
  const del = SKIP_ENTRIES ? null : audit.entries.find((x) => x.id === "drawer-308-deleted-scenario");
  finding(
    "DEF-DELETED-TARGET",
    "P2",
    "defect",
    "最近操作/全部记录点击已删除对象（场景 16）：静默停在列表、无「对象不存在/已删除」提示，URL 仍保留 scenario_id=16，控制台 404",
    `记录 308「删除测试场景 #16」（该记录 lite 无 name）→ 点击后 URL=${del?.target?.url}，未打开编辑器，页面 ${del?.target?.rows} 行；控制台错误=${JSON.stringify(del?.errors || [])}。代码：E2EScenariosView onMounted 对 getE2eScenario 失败 catch 后静默保持列表，未清理 scenario_id 也未提示。`,
    "entry-deleted-scenario.png、drawer-308-deleted-scenario",
  );
  finding(
    "DEF-NO-LOCATE",
    "P2",
    "confirm",
    "「继续处理/最近操作/全部记录」仅 e2e_scenario 能定位对象；requirement/test_point/test_case/e2e_suite/e2e_environment/document 等仅落到列表页，不定位/不高亮/不翻页",
    `当前生产：最近处理=编辑测试套件 5 → /e2e/suites（默认项目 6，套件 5 恰为唯一行，未高亮/未编辑）；最近操作行 1=同一路径；行 2/4 场景 18/17 → ?scenario_id= 打开编辑器（已定位）；全部记录 214 需求 → /requirements?review_status=all（3549 条，未定位「渠道差异见附录B」）；250 测试点 → /testpoints?review_status=all（74 条，未定位）；271 环境 → /e2e/environments（项目 6，环境 4 唯一行可见，未高亮）。actionRouteFor 对 requirement/test_point/test_case 硬编码为无 id 列表路由。`,`
${JSON.stringify((audit.entries || []).filter((e) => ["ops-row-0", "ops-row-1", "drawer-214-requirement", "drawer-250-testpoint", "drawer-271-env", "resume-continue"].includes(e.id)).map((e) => ({ id: e.id, url: e.target?.url, located: e.located, row: (e.rowText || "").slice(0, 40) })), null, 1)}`,
    "entry-ops-scenario-editor.png、entry-resume-suite.png、drawer-* 记录",
  );
}

// ================================================================ F. 深链/刷新/状态模拟
console.log("\n=== F. 深链、刷新保持与状态模拟 ===");
const B = {};

async function probeRoute(url, { reload = false, settle = 900 } = {}) {
  const s = await newSession(1440, 900);
  try {
    s.page.on("response", (res) => {
      if (res.url().includes("/api/") && res.status() >= 400 && !res.url().includes("/api/ai/")) {
        // 记录 API 非 2xx（作为证据）
        if (!s.apiCalls.some((c) => c.url === res.url().replace(/^https?:\/\/[^/]+/, "") && c.status === res.status())) {
          s.apiCalls.push({ method: res.request().method(), url: res.url().replace(/^https?:\/\/[^/]+/, ""), status: res.status() });
        }
      }
    });
    await s.page.goto(BASE + url, { waitUntil: "domcontentloaded" });
    await settleTarget(s.page, settle);
    const first = await collectTarget(s.page);
    let second = null;
    if (reload) {
      await s.page.reload({ waitUntil: "domcontentloaded" });
      await settleTarget(s.page, settle);
      second = await collectTarget(s.page);
    }
    const visibleDrawers = first.drawers.map((d) => d.text.slice(0, 160));
    return {
      input: url,
      url: first.url,
      h1: first.h1,
      pagTotal: first.pagTotal,
      rows: first.rows,
      selects: first.selects,
      empty: first.empty,
      drawers: visibleDrawers,
      toasts: first.toasts,
      errors: [...s.errors],
      apiCalls: s.apiCalls.map((c) => ({ url: c.url, status: c.status, total: c.total })),
      reloadState: second ? { url: second.url, pagTotal: second.pagTotal, rows: second.rows, selects: second.selects, drawers: second.drawers.map((d) => d.text.slice(0, 100)) } : null,
    };
  } finally {
    await s.context.close();
  }
}
B.deepLinks = {};
for (const url of [
  "/e2e/runs?id=999999",
  "/e2e/runs?id=22",
  "/e2e/runs?project_id=-1",
  "/e2e/runs?project_id=0",
  "/executions?id=999999",
  "/e2e/scenarios?scenario_id=999999",
  "/e2e/scenarios?scenario_id=16",
  "/e2e/scenarios?scenario_id=18",
  "/requirements?project_id=999999",
  "/requirements?project_id=-1",
  "/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999",
  "/testcases?status=bogus&stale=2&project_id=999999",
]) {
  B.deepLinks[url] = await probeRoute(url);
}
const dl = B.deepLinks;
check("深链 /e2e/runs?id=999999：安全保持列表、不弹错误（URL 被追加 project_id=6）", dl["/e2e/runs?id=999999"].rows === 15 && dl["/e2e/runs?id=999999"].drawers.length === 0 && dl["/e2e/runs?id=999999"].url === "/e2e/runs?id=999999&project_id=6", JSON.stringify({ url: dl["/e2e/runs?id=999999"].url, rows: dl["/e2e/runs?id=999999"].rows, errors: dl["/e2e/runs?id=999999"].errors }));
check("深链 /executions?id=999999：安全空态、无错误弹窗（project_id=6）", dl["/executions?id=999999"].rows === 0 && dl["/executions?id=999999"].empty.includes("暂无执行记录"), JSON.stringify({ url: dl["/executions?id=999999"].url, empty: dl["/executions?id=999999"].empty }));
check("深链 /e2e/scenarios?scenario_id=999999：安全保持列表（15 行）", dl["/e2e/scenarios?scenario_id=999999"].rows === 15 && dl["/e2e/scenarios?scenario_id=999999"].drawers.length === 0 && dl["/e2e/scenarios?scenario_id=999999"].url.includes("scenario_id=999999"), JSON.stringify({ url: dl["/e2e/scenarios?scenario_id=999999"].url, rows: dl["/e2e/scenarios?scenario_id=999999"].rows }));
check("深链 /e2e/scenarios?scenario_id=18：直接打开编辑器 #18（已定位）", dl["/e2e/scenarios?scenario_id=18"].drawers.some((t) => t.includes("编辑测试场景 #18")), dl["/e2e/scenarios?scenario_id=18"].drawers[0]?.slice(0, 60));
check("深链 /e2e/scenarios?scenario_id=16（已删除）：静默保持列表、不打开编辑器", dl["/e2e/scenarios?scenario_id=16"].drawers.length === 0 && dl["/e2e/scenarios?scenario_id=16"].rows === 15, JSON.stringify({ url: dl["/e2e/scenarios?scenario_id=16"].url, rows: dl["/e2e/scenarios?scenario_id=16"].rows }));
check("深链 /e2e/runs?id=22（项目 5 的运行）：报告 #22 可打开（URL 追加 project_id=6）", dl["/e2e/runs?id=22"].drawers.some((t) => t.includes("执行报告 #22")), JSON.stringify({ url: dl["/e2e/runs?id=22"].url, drawers: dl["/e2e/runs?id=22"].drawers }));
check("深链 /requirements?project_id=999999：无效项目安全回退全部项目并归一 URL（project_id=0）", dl["/requirements?project_id=999999"].url === "/requirements?project_id=0" && dl["/requirements?project_id=999999"].selects.includes("全部项目"), JSON.stringify({ url: dl["/requirements?project_id=999999"].url, selects: dl["/requirements?project_id=999999"].selects }));
check("深链 /requirements?project_id=-1：不支持未归属 → 回退全部项目并归一 URL", dl["/requirements?project_id=-1"].url === "/requirements?project_id=0" && dl["/requirements?project_id=-1"].selects.includes("全部项目"), JSON.stringify({ url: dl["/requirements?project_id=-1"].url, selects: dl["/requirements?project_id=-1"].selects }));
check("深链 /requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999：stale/kind 回退清理，但 review_status=bogus 未校验（原样保留→0 条）", dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].url.includes("review_status=bogus") && !dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].url.includes("stale=2") && !dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].url.includes("clarification_kind=bogus"), JSON.stringify({ url: dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].url, rows: dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].rows, empty: dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].empty, toasts: dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].toasts }));
check("深链 /testcases?status=bogus&stale=2&project_id=999999：stale 清理、status 原样保留→0 条", dl["/testcases?status=bogus&stale=2&project_id=999999"].url.includes("status=bogus") && !dl["/testcases?status=bogus&stale=2&project_id=999999"].url.includes("stale=2"), JSON.stringify({ url: dl["/testcases?status=bogus&stale=2&project_id=999999"].url, rows: dl["/testcases?status=bogus&stale=2&project_id=999999"].rows, empty: dl["/testcases?status=bogus&stale=2&project_id=999999"].empty }));
finding(
  "OBS-INVALID-ENUM",
  "P2",
  "confirm",
  "非法枚举深链：Requirements/Testcases 的 review_status/status 不做白名单校验（区别于 scenarios 的归一），原样发往后端→0 条空态、URL 保留非法值",
  `实测 /requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999 → URL=${dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].url}，rows=${dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].rows}，empty="${dl["/requirements?review_status=bogus&stale=2&clarification_kind=bogus&project_id=999999"].empty}"；/testcases?status=bogus → URL=${dl["/testcases?status=bogus&stale=2&project_id=999999"].url}，rows=${dl["/testcases?status=bogus&stale=2&project_id=999999"].rows}。stale=2 与 clarification_kind=bogus 会被清理，project_id 无效会归一；仅 status/review_status 例外（E2EScenariosView 已做归一，三页不一致）。`,
  "raw/deep-links.json（见 audit-live.json → boundary.deepLinks）",
);

// 刷新保持（带 query 目标页）
B.reloads = {};
for (const url of [
  "/requirements?review_status=needs_review&stale=0&project_id=0",
  "/requirements?review_status=needs_review&stale=0&clarification_kind=duplicate&project_id=0",
  "/requirements?review_status=all&stale=1&project_id=0",
  "/testpoints?review_status=needs_review&stale=0&project_id=0",
  "/testcases?status=needs_review&stale=0&project_id=0",
  "/e2e/scenarios?project_id=6",
  "/e2e/runs?project_id=0",
  "/e2e/runs?id=37",
  "/e2e/scenarios?scenario_id=18",
]) {
  B.reloads[url] = await probeRoute(url, { reload: true });
}
const rl = B.reloads;
const reloadProblems = [];
for (const [url, r] of Object.entries(rl)) {
  if (!r.reloadState) {
    reloadProblems.push(`${url} 无刷新结果`);
    continue;
  }
  if (r.reloadState.url !== r.url) reloadProblems.push(`${url} 刷新后 URL 变化 ${r.url}→${r.reloadState.url}`);
  if (r.reloadState.pagTotal !== r.pagTotal || r.reloadState.rows !== r.rows) reloadProblems.push(`${url} 刷新后条数/行数变化 ${r.pagTotal}/${r.rows}→${r.reloadState.pagTotal}/${r.reloadState.rows}`);
  if (JSON.stringify(r.reloadState.selects) !== JSON.stringify(r.selects)) reloadProblems.push(`${url} 刷新后筛选变化 ${JSON.stringify(r.selects)}→${JSON.stringify(r.reloadState.selects)}`);
}
check("目标页刷新保持：URL/筛选/条数/行数不变（9 条深链）", reloadProblems.length === 0, reloadProblems.join("；"));
check("刷新后 /e2e/runs?id=37 报告仍自动打开", rl["/e2e/runs?id=37"].reloadState?.drawers.some((t) => t.includes("执行报告 #37")), JSON.stringify(rl["/e2e/runs?id=37"].reloadState?.drawers));
check("刷新后 /e2e/scenarios?scenario_id=18 编辑器仍自动打开", rl["/e2e/scenarios?scenario_id=18"].reloadState?.drawers.some((t) => t.includes("编辑测试场景 #18")), JSON.stringify(rl["/e2e/scenarios?scenario_id=18"].reloadState?.drawers));

// 已失效需求 28 的构成（API + 页面）
{
  const r = await apiGet("/api/requirements?review_status=all&stale=1&size=50&project_id=0");
  const items = r.body?.items || [];
  const byStatus = {};
  for (const it of items) byStatus[it.review_status] = (byStatus[it.review_status] || 0) + 1;
  B.stale = { total: r.body?.total, itemCount: items.length, byStatus, sample: items.slice(0, 2).map((x) => ({ id: x.id, title: x.title, review_status: x.review_status, stale: x.stale, stale_reason: x.stale_reason })) };
  check("已失效需求 28 = 26 待复核 + 2 草稿（API 明细核对）", r.body?.total === 28 && byStatus.needs_review === 26 && byStatus.draft === 2, JSON.stringify(byStatus));
}
// 已删除需求：API 过滤
{
  const deleted = sqliteJson(DB, "select id, title from requirement where deleted_at is not null order by id desc limit 1")[0];
  const api = await apiGet(`/api/requirements?ids=${deleted.id}&review_status=all&project_id=0`);
  B.deletedRequirement = { id: deleted.id, title: deleted.title, apiTotal: api.body?.total, listPageHas: dl };
  check("已删除需求不出现在列表/按 ids 查询（软删过滤）", api.body?.total === 0, `deleted req #${deleted.id} → total=${api.body?.total}`);
}

// ---- 状态模拟（route 拦截；不写库）
const simBad = (detail = "模拟：接口不可用") => ({ status: 500, contentType: "application/json", body: JSON.stringify({ detail }) });
const zeroState = (s) => {
  const z = { draft: 0, draft_stale: 0, needs_review: 0, needs_review_stale: 0, approved: 0, approved_stale: 0, rejected: 0, rejected_stale: 0, stale_total: 0 };
  s.assets.requirements = { ...z, total: 0 };
  s.assets.testpoints = { ...z, total: 0 };
  s.assets.testcases = { ...z, total: 0, approved_api: 0 };
  s.assets.documents = { total: 0 };
  s.assets.projects = { total: 0, active: 0 };
  const zsc = { on_needs_review: 0, on_draft: 0, on_approved: 0, on_stale: 0 };
  s.clarifications = {
    pending: 0,
    by_kind: { inconsistency: 0, duplicate: 0, ambiguity: 0, incomplete: 0, infeasible: 0 },
    by_kind_scope: Object.fromEntries(["inconsistency", "duplicate", "ambiguity", "incomplete", "infeasible"].map((k) => [k, { ...zsc }])),
    general_open: 0,
    general_by_scope: { ...zsc },
    actionable: 0,
    by_scope: { ...zsc },
    by_kind_requirements: { inconsistency: 0, duplicate: 0, ambiguity: 0, incomplete: 0, infeasible: 0 },
    by_kind_requirements_actionable: { inconsistency: 0, duplicate: 0, ambiguity: 0, incomplete: 0, infeasible: 0 },
    general_requirements: 0,
    general_requirements_actionable: 0,
  };
  s.e2e = { pending_review: 0, scenarios_active: 0, suites: 0, environments: 0, unassigned_runs: 0 };
  s.executions = {
    api: { runs: 0, terminal_runs: 0, completed_runs: 0, failed_runs: 0, cancelled_runs: 0, items_passed: 0, items_failed: 0, skipped: 0 },
    web: { runs: 0, terminal_runs: 0, passed_runs: 0, failed_runs: 0, error_runs: 0, cancelled_runs: 0, interrupted_runs: 0, items_passed: 0, items_failed: 0, skipped: 0 },
    run_level: { runs: 0, terminal: 0, passed: 0, failed: 0, cancelled: 0, interrupted: 0, rate: null, denominator: "terminal_runs" },
    item_level: { passed: 0, failed: 0, rate: null, denominator: "passed+failed" },
    excluded_no_started_at: 0,
  };
  s.projects = [];
  return s;
};
const runSim = async (name, routes, body, { waitFor, timeout = 15000, shot } = {}) => {
  const s = await newSession(1440, 900, routes);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    if (waitFor) await s.page.waitForFunction(waitFor, null, { timeout }).catch(() => {});
    else await waitReady(s.page);
    await s.page.waitForTimeout(700);
    const m = await collectHome(s.page);
    m.errors = [...s.errors];
    m.requests = [...s.requests];
    if (shot) await s.page.screenshot({ path: path.join(SHOTS, shot) });
    audit.states[name] = m;
    return { s, m };
  } catch (e) {
    check(`状态模拟 ${name} 执行`, false, String(e?.message || e).slice(0, 300));
    audit.states[name] = { error: String(e?.stack || e).slice(0, 800), errors: [...s.errors] };
    return { s, m: null };
  }
};

// F1. 回退态：无未解决异常 → NOW 待复核需求 112 / 待办 11 / 历史失败已覆盖
{
  const routes = [
    [/\/api\/e2e\/runs\?/, async (route) => {
      const res = await route.fetch();
      const data = await res.json();
      const items = (data.items || []).filter((r) => r.id !== 2);
      await route.fulfill({ response: res, json: { ...data, items, total: items.length } });
    }],
  ];
  const { s, m } = await runSim("fallback", routes, null, { shot: "state-fallback-1440.png" });
  try {
    const q = m;
    check("回退态：NOW = 待复核需求 112（最高优先级）", q && q.now.badge.includes("最高优先级") && q.now.h2.includes("待复核需求") && q.now.h2.includes("112"), q ? `${q.now.badge} | ${q.now.h2}` : "无数据");
    check("回退态：待办 11 项且首行非执行失败；治理合并仍 2,938/206", q && q.queue.hint.includes("11 项") && q.queue.rows[0]?.text.includes("待复核需求") && q.queue.govRowMeta.includes("2,938") && q.queue.govRowMeta.includes("206"), q ? `${q.queue.hint} / ${q.queue.rows[0]?.text.slice(0, 20)} / ${q.queue.govRowMeta}` : "");
    check("回退态：NOW 历史说明注明最近失败 #34 已覆盖、不计入待办", q && q.now.impact.includes("最近失败 #34") && q.now.impact.includes("已由后续通过覆盖") && q.now.impact.includes("不计入当前待办"), q?.now.impact);
    check("回退态：最近执行首行 #37 全部通过（无「当前」项）；最近失败 #34 已覆盖", q && q.recent.execRows[0]?.text.includes("#37") && q.recent.execRows[0]?.text.includes("全部通过") && q.pulse.failedPill.includes("最近失败 #34") && q.pulse.failedPill.includes("已覆盖"), q ? `${q.recent.execRows[0]?.text} / ${q.pulse.failedPill}` : "");
    check("回退态：信号条仍 3 历史失败 + 5 通过（历史不消失）", q && q.signal.legend === "3 历史失败（已覆盖） · 5 通过", q?.signal.legend);
    check("回退态：0 控制台/页面错误", q && q.errors.length === 0, q?.errors.slice(0, 2).join("; "));
  } finally {
    await s.context.close();
  }
}
// F2. 完成态：待办清空、无有效最近处理隐藏续接
{
  const routes = [
    [/\/api\/dashboard\/summary/, async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      // 仅清空「待办来源」，保留项目/执行历史（用于展示清空态）
      d.assets.requirements.needs_review = 0;
      d.assets.requirements.needs_review_stale = 0;
      d.assets.requirements.stale_total = 0;
      d.assets.requirements.draft_stale = 0;
      d.assets.testpoints.needs_review = 0;
      d.assets.testpoints.stale_total = 0;
      d.assets.testcases.needs_review = 0;
      d.assets.testcases.stale_total = 0;
      d.assets.testcases.draft = 0;
      d.assets.testcases.draft_stale = 0;
      const zsc = { on_needs_review: 0, on_draft: 0, on_approved: 0, on_stale: 0 };
      d.clarifications.pending = 0;
      d.clarifications.actionable = 0;
      d.clarifications.general_open = 0;
      d.clarifications.general_by_scope = { ...zsc };
      d.clarifications.by_scope = { ...zsc };
      for (const k of Object.keys(d.clarifications.by_kind || {})) d.clarifications.by_kind[k] = 0;
      for (const k of Object.keys(d.clarifications.by_kind_scope || {})) d.clarifications.by_kind_scope[k] = { ...zsc };
      for (const k of Object.keys(d.clarifications.by_kind_requirements || {})) d.clarifications.by_kind_requirements[k] = 0;
      for (const k of Object.keys(d.clarifications.by_kind_requirements_actionable || {})) d.clarifications.by_kind_requirements_actionable[k] = 0;
      d.clarifications.general_requirements = 0;
      d.clarifications.general_requirements_actionable = 0;
      d.e2e.pending_review = 0;
      await route.fulfill({ response: res, json: d });
    }],
    [/\/api\/e2e\/runs\?/, async (route) => {
      const res = await route.fetch();
      const data = await res.json();
      const items = (data.items || []).filter((r) => r.id !== 2);
      await route.fulfill({ response: res, json: { ...data, items, total: items.length } });
    }],
    [/\/api\/executions\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], total: 0, page: 1, size: 50 }) })],
    [/\/api\/review-records\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: "[]" })],
  ];
  const { s, m } = await runSim("clear", routes, null, { waitFor: () => document.querySelector(".q-empty"), shot: "state-clear-1440.png" });
  try {
    check("完成态：NOW 全部完成 + 待办已清空", m && m.now.badge.includes("全部完成") && m.now.h2.includes("当前没有需要处理的异常或待办") && m.queue.empty.includes("待办已清空"), m ? `${m.now.badge} / ${m.now.h2} / ${m.queue.empty}` : "");
    check("完成态：无有效最近处理时隐藏续接", m && m.resume.visible === false, m ? `resume.visible=${m.resume.visible}` : "");
    check("完成态：最近操作空态「暂无复核/编辑记录。」", m && m.recent.opsRows.length === 0, m ? JSON.stringify(m.recent.opsRows) : "");
    check("完成态：运行脉搏保留历史「37 次/21 通过/16 失败」且 NOW 不误导", m && m.pulse.stats.join(" ").includes("执行 37次") && m.now.impact.includes("历史失败 16 次均已由后续通过覆盖"), m ? `${m.pulse.stats.join(" ")} / ${m.now.impact}` : "");
    check("完成态：0 控制台/页面错误", m && m.errors.length === 0, m?.errors.slice(0, 2).join("; "));
  } finally {
    await s.context.close();
  }
}
// F3. 错误态 + 重试恢复
{
  let fail = true;
  const guard = async (route) => {
    if (fail) return route.fulfill(simBad());
    return route.continue();
  };
  const routes = [
    [/\/api\/dashboard\/summary/, guard],
    [/\/api\/e2e\/runs\?/, guard],
    [/\/api\/executions\?/, guard],
    [/\/api\/review-records\?/, guard],
  ];
  const { s, m } = await runSim("errorAll", routes, null, { waitFor: () => document.body.innerText.includes("暂时无法确认当前最该处理的事项"), shot: "state-error-1440.png" });
  try {
    const body = String(m?.text?.page || "").replace(/\s+/g, " ");
    check("错误态：持久错误条（4 项）+ NOW 暂无法汇总，不误报完成", body.includes("部分数据加载失败（4 项）") && body.includes("暂时无法确认当前最该处理的事项") && !body.includes("待办已清空") && !body.includes("当前没有需要处理的异常或待办"), body.slice(0, 160));
    check("错误态：待办/运行脉搏/资产/项目/最近执行各自失败提示", ["待办汇总加载失败", "执行统计加载失败", "测试资产统计加载失败", "项目动态加载失败", "最近执行加载失败"].every((t) => body.includes(t)), "");
    check("错误态：错误条列出失败源（汇总数据/最近操作/接口执行动态/Web 执行动态）", ["汇总数据", "最近操作", "接口执行动态", "Web 执行动态"].every((t) => body.includes(t)), "");
    // 切回正常，点击重试
    fail = false;
    await s.page.locator(".error-banner button").click();
    await s.page.waitForFunction(() => !document.body.innerText.includes("部分数据加载失败"), null, { timeout: 15000 }).catch(() => {});
    await s.page.waitForTimeout(1200);
    const after = await collectHome(s.page);
    await s.page.screenshot({ path: path.join(SHOTS, "state-retry-recovered-1440.png") });
    audit.states.errorRetry = after;
    check("错误条重试：恢复真实数据（NOW #2、待办 12、错误条消失、0 控制台错误）", after.now.h2.includes("Web 执行 #2") && after.queue.hint.includes("12 项") && after.text.topbar.includes("本地服务正常") && s.errors.length === 0, `${after.now.h2} / ${after.queue.hint} / errs=${s.errors.slice(0, 2)}`);
  } finally {
    await s.context.close();
  }
}
// F4. 部分源失败（projects）→ 错误条 + 局部失败 + 重试恢复
{
  let fail = true;
  const routes = [
    [/\/api\/dashboard\/summary/, async (route) => {
      if (!fail) return route.continue();
      const res = await route.fetch();
      const d = await res.json();
      d.projects = null;
      d.errors = [{ source: "projects", message: "模拟：项目动态源失败" }];
      await route.fulfill({ response: res, json: d });
    }],
  ];
  const { s, m } = await runSim("partialProjects", routes, null, { waitFor: () => document.body.innerText.includes("模拟：项目动态源失败"), shot: "state-partial-error-1440.png" });
  try {
    const body = String(m?.text?.page || "").replace(/\s+/g, " ");
    check("部分失败：错误条「部分数据加载失败（1 项）」+ 项目动态面板失败 + 待办不完整警告；NOW 仍为 #2", body.includes("部分数据加载失败（1 项）") && body.includes("项目动态加载失败") && body.includes("模拟：项目动态源失败") && body.includes("部分数据加载失败，以下待办可能不完整") && m?.now.h2.includes("Web 执行 #2"), body.slice(0, 220));
    check("部分失败：项目动态空而不误报「还没有项目」", m && m.projects.rows.length === 0 && !body.includes("还没有项目"), m ? `rows=${m.projects.rows.length}` : "");
    fail = false;
    await s.page.locator(".error-banner button").click();
    await s.page.waitForFunction(() => !document.body.innerText.includes("模拟：项目动态源失败"), null, { timeout: 15000 }).catch(() => {});
    await s.page.waitForTimeout(1400);
    const after = await collectHome(s.page);
    audit.states.partialRetry = after;
    check("部分失败重试：项目动态恢复 5 行、错误条消失", after.projects.rows.length === 5 && after.text.topbar.includes("本地服务正常") && s.errors.length === 0, `rows=${after.projects.rows.length} errs=${s.errors.slice(0, 2)}`);
  } finally {
    await s.context.close();
  }
}
// F5. 加载态
{
  const delay = (ms) => async (route) => {
    await sleep(ms);
    await route.continue();
  };
  const s = await newSession(1440, 900);
  try {
    await s.page.route(/\/api\/dashboard\/summary/, delay(1600));
    await s.page.route(/\/api\/e2e\/runs\?/, delay(1500));
    await s.page.route(/\/api\/executions\?/, delay(1500));
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await s.page.waitForTimeout(650);
    const loadingText = (await s.page.locator("body").innerText()).replace(/\s+/g, " ");
    await s.page.screenshot({ path: path.join(SHOTS, "state-loading-1440.png") });
    audit.states.loading = { text: loadingText.slice(0, 700) };
    check("加载态：NOW/运行脉搏/待办/资产/项目读取提示可见，不误报 0/完成", ["正在汇总当前重点", "正在读取执行统计", "正在读取最近执行", "正在读取项目动态"].every((t) => loadingText.includes(t)) && !loadingText.includes("待办已清空") && !loadingText.includes("全部完成"), loadingText.slice(0, 200));
    await s.page.waitForSelector(".focus-badge", { timeout: 15000 });
    await s.page.waitForTimeout(900);
    const m = await collectHome(s.page);
    check("加载态结束后恢复真实态（NOW #2、待办 12）", m.now.h2.includes("Web 执行 #2") && m.queue.hint.includes("12 项"), `${m.now.h2} / ${m.queue.hint}`);
  } finally {
    await s.context.close();
  }
}
// F6. 空库（首次使用）态
{
  const routes = [
    [/\/api\/dashboard\/summary/, async (route) => {
      const res = await route.fetch();
      const d = zeroState(await res.json());
      await route.fulfill({ response: res, json: d });
    }],
    [/\/api\/e2e\/runs\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], total: 0, page: 1, size: 50 }) })],
    [/\/api\/executions\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], total: 0, page: 1, size: 50 }) })],
    [/\/api\/review-records\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: "[]" })],
    [/\/api\/jobs\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: "[]" })],
    [/\/api\/ai\/call-logs\?/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ items: [], total: 0, page: 1, size: 5 }) })],
  ];
  const { s, m } = await runSim("emptyDb", routes, null, { waitFor: () => document.querySelector(".focus-badge"), shot: "state-empty-db-1440.png" });
  try {
    check("空库态：NOW 引导「创建第一个项目」（最高优先级），不误报全部完成", m && m.now.h2.includes("创建第一个项目") && m.now.badge.includes("最高优先级"), m ? `${m.now.badge} | ${m.now.h2}` : "");
    check("空库态：待办 1 项 + 引导 Tab；项目动态「还没有项目」；运行脉搏空态", m && m.queue.hint.includes("1 项") && m.queue.tabs.some((t) => t.text.startsWith("引导 1")) && m.projects.rows.length === 0 && m.text.projects.includes("还没有项目") && m.text.pulse.includes("暂无执行记录"), m ? `${m.queue.hint} / ${m.queue.tabs.map((t) => t.text).join(",")} / ${m.text.projects.slice(0, 40)}` : "");
    check("空库态：最近处理隐藏、最近操作空态、资产五节点为 0", m && m.resume.visible === false && m.recent.opsRows.length === 0 && m.stations.every((st) => st.total === "0"), m ? JSON.stringify(m.stations.map((st) => `${st.key}=${st.total}`)) : "");
    check("空库态：0 控制台/页面错误", m && m.errors.length === 0, m?.errors.slice(0, 2).join("; "));
  } finally {
    await s.context.close();
  }
}
// F7. queued / preparing / running 注入（只读拦截）
{
  const nowIso = new Date().toISOString();
  const mk = (id, status, extra = {}) => ({
    id, project_id: 6, suite_id: 5, environment_id: 4, status, trigger_type: "manual", execution_mode: "smoke", config_snapshot: {},
    total_count: 7, passed_count: 2, failed_count: 1, error_count: 0, blocked_count: 0, skipped_count: 0,
    runner_pid: null, chromium_pid: null, error_summary: null, cancel_requested_at: null, started_at: nowIso, finished_at: null, duration_ms: null,
    project_name: "平台自测（工作台 UI 自检）", project_status: "active", suite_name: "工作台 UI 自测套件", residue: false, ...extra,
  });
  const routes = [
    [/\/api\/e2e\/runs\?/, async (route) => {
      const res = await route.fetch();
      const data = await res.json();
      const items = [mk(9001, "queued"), mk(9002, "preparing"), mk(9003, "running"), ...(data.items || []).filter((r) => r.id !== 9001 && r.id !== 9002 && r.id !== 9003)];
      await route.fulfill({ response: res, json: { ...data, items, total: (data.total || 0) + 3 } });
    }],
    [/\/api\/dashboard\/summary/, async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      d.executions.web.runs += 3;
      d.executions.run_level.runs += 3;
      d.executions.web.terminal_runs = d.executions.run_level.terminal;
      await route.fulfill({ response: res, json: d });
    }],
  ];
  const { s, m } = await runSim("queuedPreparingRunning", routes, null, { waitFor: () => document.querySelector(".exec-row") && document.body.innerText.includes("#9001"), shot: "state-queued-preparing-1440.png" });
  try {
    const rows = (m?.recent.execRows || []).map((r) => ({ text: r.text, aria: r.aria, title: r.title, visible: r.visible }));
    const r9001 = rows.find((r) => r.text.includes("#9001"));
    const r9002 = rows.find((r) => r.text.includes("#9002"));
    const r9003 = rows.find((r) => r.text.includes("#9003"));
    audit.states.queuedRows = rows;
    check("queued 行：状态显示为「排队中/执行中」等中文（不应裸英文 queued）", !!r9001 && /排队中|等待中/.test(r9001.text), r9001 ? r9001.text : "未找到 #9001");
    check("preparing 行：状态显示为中文（不应裸英文 preparing）", !!r9002 && /准备浏览器|执行中|等待中/.test(r9002.text), r9002 ? r9002.text : "未找到 #9002");
    check("running 行：显示执行中 + 进度（已完成 3/7）", !!r9003 && r9003.text.includes("执行中") && r9003.text.includes("已完成 3/7"), r9003 ? r9003.text : "未找到 #9003");
    check("quoted/preparing 行不计入信号条；信号条仍 8 条", m && m.signal.bars.length === 8 && !m.signal.bars.some((b) => /#900[123]/.test(b.aria || "")), m ? `${m.signal.bars.length} bars` : "");
    check("运行脉搏：执行 40 次 / 终态 37 / 执行中 3 不计入", m && m.pulse.stats.join(" ").includes("执行 40次") && m.pulse.sub.includes("执行中 3 不计入"), m ? `${m.pulse.stats.join(" ")} | ${m.pulse.sub}` : "");
    check("注入态：0 控制台/页面错误", m && m.errors.length === 0, m?.errors.slice(0, 2).join("; "));
    if (r9001 || r9002) {
      finding(
        "DEF-QUEUED-PREPARING",
        "P2",
        "defect",
        "最近执行对 queued/preparing 状态未本地化：显示裸英文状态、无进度、按终态显示「通过 0 · 失败 0」，且不按运行中样式处理",
        `代码：DashboardView.recentExecRows 的 running 仅判 running/pending；webRunStatusText 已定义 queued=排队中、preparing=准备浏览器，但 recentExecRows 未用。注入实测：queued 行="${r9001?.text || "?"}"，preparing 行="${r9002?.text || "?"}"，running 行="${r9003?.text || "?"}"。`,
        "state-queued-preparing-1440.png、raw/queued-rows.json",
      );
    }
  } finally {
    await s.context.close();
  }
}
// F8. 运行中任务抽屉：运行中 + 待恢复 + 取消/重试（全部拦截 POST，不写库）
{
  const jobRunning = {
    id: 9001, type: "requirement_analysis", status: "running", status_norm: "running", stage: "extract", progress: 42,
    params: { document_id: 9 }, result: {}, error: "", created_at: new Date(Date.now() - 120000).toISOString(), updated_at: new Date().toISOString(),
    heartbeat_at: new Date().toISOString(), cancel_requested_at: null, is_stalled: false, finished_at: null,
  };
  const jobStalled = {
    id: 9002, type: "functional_case", status: "running", status_norm: "running", stage: null, progress: 0,
    params: { test_point_ids: [1, 2] }, result: {}, error: "", created_at: new Date(Date.now() - 3 * 3600 * 1000).toISOString(), updated_at: new Date().toISOString(),
    heartbeat_at: null, cancel_requested_at: null, is_stalled: true, finished_at: null,
  };
  const postHits = [];
  const routes = [
    [/\/api\/jobs\?limit=200/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify([jobRunning, jobStalled]) })],
    [/\/api\/jobs\/9002\/retry$/, async (route) => {
      postHits.push({ method: route.request().method(), url: route.request().url().replace(/^https?:\/\/[^/]+/, ""), body: route.request().postData() });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ job_id: 9003, status: "running", retry_of: 9002 }) });
    }],
    [/\/api\/jobs\/9001\/cancel$/, async (route) => {
      postHits.push({ method: route.request().method(), url: route.request().url().replace(/^https?:\/\/[^/]+/, ""), body: route.request().postData() });
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...jobRunning, cancel_requested_at: new Date().toISOString() }) });
    }],
    [/\/api\/jobs\/900[12]$/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(jobRunning) })],
  ];
  const s = await newSession(1440, 900, routes);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.waitForTimeout(700);
    const topBefore = await s.page.evaluate(() => (document.querySelector(".topbar-right")?.innerText || "").replace(/\s+/g, " "));
    const chipBefore = await s.page.evaluate(() => [...document.querySelectorAll(".topbar-right .chip")].map((c) => (c.innerText || "").replace(/\s+/g, " ").trim()));
    await s.page.getByRole("button", { name: "查看运行中任务详情", exact: true }).click();
    await s.page.waitForSelector(".jobs-drawer-body");
    await s.page.waitForTimeout(900);
    const drawer = await s.page.evaluate(() => {
      const b = [...document.querySelectorAll(".jobs-drawer-body")].filter((e) => e.offsetParent !== null)[0];
      return {
        text: (b?.innerText || "").replace(/\s+/g, " ").trim(),
        rows: [...(b?.querySelectorAll(".job-row") || [])].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()),
        stalled: [...(b?.querySelectorAll(".stalled-row") || [])].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()),
        progress: [...(b?.querySelectorAll(".el-progress") || [])].map((e) => e.getAttribute("aria-valuenow")),
      };
    });
    await s.page.screenshot({ path: path.join(SHOTS, "state-jobs-mock-1440.png") });
    audit.states.jobsMock = { chipBefore, topBefore, drawer, postHits };
    check("任务抽屉（注入）：顶栏显示「运行中 1 · 待恢复 1 个任务」", chipBefore.some((t) => t.includes("运行中 1 · 待恢复 1 个任务")), chipBefore.join(" | "));
    check("任务抽屉（注入）：运行中任务行（需求分析/执行中/42%/取消）+ 待恢复行（功能用例生成/待恢复/重试）", drawer.rows.length === 1 && drawer.rows[0].includes("需求分析") && drawer.rows[0].includes("执行中") && drawer.rows[0].includes("42%") && drawer.rows[0].includes("取消") && drawer.stalled.length === 1 && drawer.stalled[0].includes("功能用例生成") && drawer.stalled[0].includes("待恢复") && drawer.stalled[0].includes("重试"), JSON.stringify(drawer).slice(0, 500));
    // 刷新
    await s.page.getByRole("button", { name: "刷新任务状态", exact: true }).click();
    await s.page.waitForTimeout(800);
    // 重试待恢复任务（POST 被拦截）
    await s.page.getByRole("button", { name: "重试任务 #9002", exact: true }).click();
    await s.page.waitForTimeout(1000);
    const toastRetry = await s.page.evaluate(() => [...document.querySelectorAll(".el-message")].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()));
    // 取消运行中任务：确认框 → 确认（POST 被拦截）
    await s.page.getByRole("button", { name: "取消", exact: true }).click();
    await s.page.waitForSelector(".el-message-box");
    await s.page.waitForTimeout(300);
    const confirmText = (await s.page.locator(".el-message-box").innerText()).replace(/\s+/g, " ");
    await s.page.locator(".el-message-box").getByRole("button", { name: "取消任务", exact: true }).click();
    await s.page.waitForTimeout(1200);
    const toastCancel = await s.page.evaluate(() => [...document.querySelectorAll(".el-message")].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()));
    audit.states.jobsMock.confirmText = confirmText;
    audit.states.jobsMock.toastRetry = toastRetry;
    audit.states.jobsMock.toastCancel = toastCancel;
    audit.states.jobsMock.postHits = postHits;
    check("任务抽屉：重试待恢复任务 → POST /api/jobs/9002/retry（仅拦截）+ 提示新建 #9003", postHits.some((p) => p.url === "/api/jobs/9002/retry") && toastRetry.some((t) => t.includes("已创建重试任务 #9003")), JSON.stringify({ postHits, toastRetry }));
    check("任务抽屉：取消运行中任务 → 先确认框（含任务类型/编号）→ POST /api/jobs/9001/cancel（仅拦截）+ 提示", confirmText.includes("确认取消任务 #9001") && postHits.some((p) => p.url === "/api/jobs/9001/cancel") && toastCancel.some((t) => t.includes("已请求取消任务 #9001")), JSON.stringify({ confirmText: confirmText.slice(0, 120), postHits, toastCancel }));
    check("任务抽屉交互：真实库未被写入（POST 全部命中拦截）且 0 页面错误", postHits.every((p) => [9001, 9002].includes(Number(p.url.match(/jobs\/(\d+)/)?.[1]))) && s.errors.filter((e) => !e.includes("404")).length === 0, `postHits=${JSON.stringify(postHits)} errs=${s.errors.slice(0, 2)}`);
  } catch (e) {
    check("任务抽屉（注入）执行", false, String(e?.message || e).slice(0, 300));
    audit.states.jobsMock = { error: String(e?.stack || e).slice(0, 800), postHits };
  } finally {
    await s.context.close();
  }
}

await flushAudit("F");
// ================================================================ G. AI 检测 / 最近处理语义 / UI & 可访问性
console.log("\n=== G. AI 检测、最近处理语义、UI/a11y ===");
const G = {};
// G1. AI 连接检测（真实调用一次；不写库；可用 ATP_AUDIT_SKIP_AI=1 跳过）
{
  const before = await apiGet("/api/ai/call-logs?page=1&size=1");
  const beforeId = before.body?.items?.[0]?.id ?? null;
  const s = await newSession(1440, 900);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.waitForTimeout(500);
    const beforeChip = await s.page.locator(".chip-ai").innerText();
    if (SKIP_AI) {
      G.aiReal = { skipped: true, beforeChip };
      console.log("SKIP AI 真实检测（ATP_AUDIT_SKIP_AI=1）");
    } else {
      s.requests.length = 0;
      await s.page.getByRole("button", { name: "检测 AI 连接", exact: true }).click();
      await s.page.waitForFunction(() => {
        const t = document.querySelector(".chip-ai")?.innerText || "";
        return t.includes("实测通过") || t.includes("检测未通过") || t.includes("检测中") === false && t.includes("AI 连接");
      }, null, { timeout: 40000 }).catch(() => {});
      await s.page.waitForFunction(() => {
        const t = document.querySelector(".chip-ai")?.innerText || "";
        return t.includes("实测通过") || t.includes("检测未通过");
      }, null, { timeout: 40000 }).catch(() => {});
      await s.page.waitForTimeout(400);
      const afterChip = await s.page.locator(".chip-ai").innerText();
      const afterTitle = await s.page.locator(".chip-ai").getAttribute("title");
      await s.page.screenshot({ path: path.join(SHOTS, "state-ai-detected-1440.png") });
      const after = await apiGet("/api/ai/call-logs?page=1&size=1");
      G.aiReal = { beforeChip, afterChip, afterTitle, requests: s.requests, beforeCallLogId: beforeId, afterCallLogId: after.body?.items?.[0]?.id ?? null, errors: [...s.errors] };
      check("AI 检测（真实）：点击「检测连接」→ POST /api/ai/test-connection，状态更新为实测结果", s.requests.some((r) => r.method === "POST" && r.url === "/api/ai/test-connection") && (afterChip.includes("实测通过") || afterChip.includes("检测未通过")), `${beforeChip} → ${afterChip}`);
      check("AI 检测（真实）：不写 llm_call_log（最新调用记录 id 不变）", G.aiReal.beforeCallLogId === G.aiReal.afterCallLogId, `${beforeId} → ${G.aiReal.afterCallLogId}`);
    }
  } catch (e) {
    G.aiReal = { error: String(e?.message || e).slice(0, 400) };
    check("AI 检测（真实）执行", false, G.aiReal.error);
  } finally {
    await s.context.close();
  }
}
// G2. AI 检测失败模拟
{
  const s = await newSession(1440, 900, [
    [/\/api\/ai\/test-connection/, async (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: false, latency_ms: 12, error: "模拟：连接超时" }) })],
  ]);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.getByRole("button", { name: "检测 AI 连接", exact: true }).click();
    await s.page.waitForFunction(() => (document.querySelector(".chip-ai")?.innerText || "").includes("检测未通过"), null, { timeout: 12000 }).catch(() => {});
    await s.page.waitForTimeout(400);
    const chip = await s.page.locator(".chip-ai").innerText();
    const title = await s.page.locator(".chip-ai").getAttribute("title");
    await s.page.screenshot({ path: path.join(SHOTS, "state-ai-failure-1440.png") });
    G.aiFailure = { chip, title };
    check("AI 检测失败态：显示「AI 连接异常 · 检测未通过」+ 错误原因（不显示连接正常）", chip.includes("检测未通过") && (title || "").includes("模拟：连接超时") && !chip.includes("连接正常"), `${chip} | ${title}`);
    check("AI 检测失败态：0 页面错误", s.errors.filter((e) => !e.includes("404")).length === 0, s.errors.slice(0, 2).join("; "));
  } catch (e) {
    check("AI 检测失败态执行", false, String(e?.message || e).slice(0, 300));
  } finally {
    await s.context.close();
  }
}
// G3. AI 未配置告警 + 跳转
{
  const s = await newSession(1440, 900, [
    [/\/api\/ai\/config$/, async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      await route.fulfill({ response: res, json: { ...d, has_key: false } });
    }],
  ]);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.waitForTimeout(500);
    const alertText = await s.page.locator(".ai-alert").innerText().catch(() => "");
    const chip = await s.page.locator(".chip-ai").innerText();
    await s.page.screenshot({ path: path.join(SHOTS, "state-ai-unconfigured-1440.png") });
    await s.page.getByRole("button", { name: "去「AI 配置」填写 API Key", exact: true }).click();
    await s.page.waitForFunction(() => location.pathname === "/ai-config", null, { timeout: 10000 }).catch(() => {});
    await settleTarget(s.page, 400);
    const url = await s.page.evaluate(() => location.pathname);
    G.aiUnconfigured = { alertText, chip, url };
    check("AI 未配置：页面告警 + 状态「AI 模型未配置」+ 按钮跳转 /ai-config", alertText.includes("尚未配置 AI 模型") && chip.includes("AI 模型未配置") && url === "/ai-config", `${chip} / ${url}`);
  } catch (e) {
    check("AI 未配置态执行", false, String(e?.message || e).slice(0, 300));
  } finally {
    await s.context.close();
  }
}

// G4. 最近处理：最新记录为 delete / stale / create / 未知类型（拦截 /api/review-records?limit=10 模拟）
{
  const iso = new Date().toISOString();
  const cases = [
    {
      id: "resume-delete-scenario",
      name: "最新记录=删除场景 16（带名称）",
      records: [{ id: 9991, target_type: "e2e_scenario", target_id: 16, action: "delete", reason: "", created_at: iso, name: "工作台-状态区与AI连接检测" }],
      expectText: "删除测试场景「工作台-状态区与AI连接检测」",
      click: true,
      expectRoute: /^\/e2e\/scenarios\?scenario_id=16(?:&project_id=0)?$/,
      shot: "state-resume-delete-1440.png",
    },
    {
      id: "resume-delete-noname",
      name: "最新记录=删除场景 16（真实 lite 行：无 name）",
      records: [{ id: 308, target_type: "e2e_scenario", target_id: 16, action: "delete", reason: "", created_at: iso, name: "" }],
      expectText: "删除测试场景 #16",
      click: true,
      expectRoute: /^\/e2e\/scenarios\?scenario_id=16(?:&project_id=0)?$/,
    },
    {
      id: "resume-stale-req",
      name: "最新记录=标记失效需求 2584",
      records: [{ id: 9992, target_type: "requirement", target_id: 2584, action: "stale", reason: "依据变更", created_at: iso, name: "渠道差异见附录B" }],
      expectText: "标记失效需求「渠道差异见附录B」",
      click: true,
      expectRoute: /^\/requirements\?review_status=all&project_id=0$/,
      shot: "state-resume-stale-1440.png",
    },
    {
      id: "resume-create-env",
      name: "最新记录=新建 Web 环境 4",
      records: [{ id: 271, target_type: "e2e_environment", target_id: 4, action: "create", reason: "", created_at: iso, name: "平台自测（工作台）" }],
      expectText: "新建Web 环境「平台自测（工作台）」",
      click: true,
      expectRoute: /^\/e2e\/environments\?project_id=6$/,
    },
    {
      id: "resume-unknown",
      name: "最新记录=未知 target_type（应隐藏卡片）",
      records: [{ id: 9993, target_type: "mystery", target_id: 1, action: "edit", reason: "", created_at: iso, name: "未知对象" }],
      expectHidden: true,
    },
  ];
  G.resumeCases = {};
  for (const c of cases) {
    const routes = [
      [/\/api\/review-records\?/, async (route) => {
        if (route.request().url().includes("limit=10")) {
          return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(c.records) });
        }
        return route.continue();
      }],
    ];
    const s = await newSession(1440, 900, routes);
    try {
      await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
      await waitReady(s.page);
      await s.page.waitForTimeout(600);
      const m = await collectHome(s.page);
      const rec = { name: c.name, resume: m.resume, execHint: m.recent.execHint };
      if (c.expectHidden) {
        G.resumeCases[c.id] = rec;
        check(`最近处理（${c.name}）：无有效路由 → 整个卡片隐藏`, m.resume.visible === false, JSON.stringify(m.resume));
        continue;
      }
      check(`最近处理（${c.name}）：文案「${c.expectText}」+ 继续处理 + 仍称「最近审核/编辑记录」`, m.resume.visible && m.resume.obj.includes(c.expectText) && m.resume.btnAria?.includes("继续最近处理") && m.resume.text.includes("最近审核/编辑记录"), `${m.resume.obj} / ${m.resume.btnAria} / ${m.resume.text}`);
      if (c.shot) await s.page.screenshot({ path: path.join(SHOTS, c.shot) });
      s.errors.length = 0;
      await s.page.locator(".resume .btn").click();
      await s.page.waitForFunction(() => location.pathname !== "/", null, { timeout: 12000 });
      await settleTarget(s.page, 800);
      const target = await collectTarget(s.page);
      rec.target = { url: target.url, rows: target.rows, pagTotal: target.pagTotal, drawers: target.drawers.map((d) => d.text.slice(0, 120)), empty: target.empty, toasts: target.toasts };
      rec.errors = [...s.errors];
      G.resumeCases[c.id] = rec;
      const drawerText = target.drawers.map((d) => d.text).join(" ");
      const locatedEditor = /编辑测试场景\s*#(\d+)/.exec(drawerText);
      rec.located = locatedEditor ? { kind: "editor", objectId: Number(locatedEditor[1]) } : { kind: "list", objectId: null };
      check(`最近处理（${c.name}）点击后：URL/落点`, c.expectRoute.test(target.url) && (c.id.includes("delete") ? !locatedEditor : true), `${target.url} / located=${JSON.stringify(rec.located)} / errors=${JSON.stringify(rec.errors)}`);
    } catch (e) {
      check(`最近处理（${c.name}）执行`, false, String(e?.message || e).slice(0, 300));
      G.resumeCases[c.id] = { error: String(e?.stack || e).slice(0, 500) };
    } finally {
      await s.context.close();
    }
  }
  finding(
    "DEF-RESUME-SEMANTICS",
    "P2",
    "defect",
    "最近处理在最新记录为 delete/stale/create 时仍标「最近审核/编辑记录」并给「继续处理」；删除对象的继续处理指向已删除对象且静默失败",
    `拦截模拟实测：① 最新=删除场景 16（带名）→ 卡片「${G.resumeCases["resume-delete-scenario"]?.resume?.obj}」+ 继续处理，点击 → ${G.resumeCases["resume-delete-scenario"]?.target?.url}，未打开编辑器；② 真实 lite 删除记录无 name → 卡片「${G.resumeCases["resume-delete-noname"]?.resume?.obj}」；③ 最新=标记失效需求 → 卡片「${G.resumeCases["resume-stale-req"]?.resume?.obj}」，点击 → ${G.resumeCases["resume-stale-req"]?.target?.url}（仅全部需求列表）；④ 最新=新建 Web 环境 → 卡片「${G.resumeCases["resume-create-env"]?.resume?.obj}」，点击 → ${G.resumeCases["resume-create-env"]?.target?.url}；⑤ 未知 target_type → 卡片隐藏（符合设计）。代码：lastWorkPosition 仅按 actionRouteFor 是否可得路由决定显隐，不区分 action 语义、不校验对象是否已删除。`,
    "state-resume-delete-1440.png、state-resume-stale-1440.png",
  );
}

// G5. 可访问性 / UI 扫描
{
  const s = await newSession(1440, 900);
  try {
    await s.page.goto(BASE + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.waitForTimeout(500);
    // 对比度扫描
    const contrast = await s.page.evaluate(() => {
      const vis = (e) => e && e.offsetParent !== null;
      const parse = (c) => {
        const m = String(c).match(/rgba?\(([^)]+)\)/);
        if (!m) return null;
        const p = m[1].split(",").map((x) => parseFloat(x));
        return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
      };
      const lin = (v) => {
        const s = v / 255;
        return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
      };
      const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
      const ratio = (a, b) => {
        const l1 = lum(a);
        const l2 = lum(b);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      };
      const effBg = (el) => {
        const layers = [];
        let n = el;
        while (n && n !== document.documentElement) {
          const c = parse(getComputedStyle(n).backgroundColor);
          if (c && c.a > 0) {
            layers.push(c);
            if (c.a >= 0.999) break;
          }
          n = n.parentElement;
        }
        let bg = { r: 255, g: 255, b: 255 };
        for (const l of layers.reverse()) {
          bg = { r: l.r * l.a + bg.r * (1 - l.a), g: l.g * l.a + bg.g * (1 - l.a), b: l.b * l.a + bg.b * (1 - l.a) };
        }
        return bg;
      };
      const out = [];
      for (const el of document.querySelectorAll(".sd-page *")) {
        if (!vis(el)) continue;
        if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
        const cs = getComputedStyle(el);
        const fg = parse(cs.color);
        if (!fg) continue;
        if (fg.a < 0.99) continue;
        const bg = effBg(el);
        const r = ratio(fg, bg);
        const fs = parseFloat(cs.fontSize);
        const fw = parseInt(cs.fontWeight, 10) || 400;
        const large = fs >= 24 || (fs >= 18.66 && fw >= 700);
        out.push({ cls: (el.className || "").toString().slice(0, 40), text: (el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 34), ratio: Math.round(r * 100) / 100, fs, fw, large, color: cs.color, bg: `rgb(${Math.round(bg.r)},${Math.round(bg.g)},${Math.round(bg.b)})` });
      }
      const fails = out.filter((x) => (x.large ? x.ratio < 3 : x.ratio < 4.5)).sort((a, b) => a.ratio - b.ratio);
      const worst = [...out].sort((a, b) => a.ratio - b.ratio).slice(0, 12);
      return { count: out.length, fails, worst };
    });
    // 非文本信号条对比度（1.4.11 3:1）
    const barContrast = await s.page.evaluate(() => {
      const parse = (c) => {
        const m = String(c).match(/rgba?\(([^)]+)\)/);
        if (!m) return null;
        const p = m[1].split(",").map((x) => parseFloat(x));
        return { r: p[0], g: p[1], b: p[2] };
      };
      const lin = (v) => {
        const s = v / 255;
        return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
      };
      const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
      const ratio = (a, b) => {
        const l1 = lum(a);
        const l2 = lum(b);
        return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      };
      const focusBg = parse(getComputedStyle(document.querySelector(".focus")).backgroundColor);
      return [...document.querySelectorAll(".sig-bar")].map((b) => {
        const c = parse(getComputedStyle(b).backgroundColor);
        return { cls: b.className, aria: b.getAttribute("aria-label"), bg: getComputedStyle(b).backgroundColor, ratio: Math.round(ratio(c, focusBg) * 100) / 100 };
      });
    });
    // 键盘 Tab 焦点可见性
    const focusSeq = [];
    await s.page.keyboard.press("Tab");
    for (let i = 0; i < 46; i++) {
      await s.page.keyboard.press("Tab");
      const info = await s.page.evaluate(() => {
        const el = document.activeElement;
        if (!el || el === document.body) return null;
        const cs = getComputedStyle(el);
        const r = el.getBoundingClientRect();
        return {
          tag: el.tagName,
          cls: (el.className || "").toString().slice(0, 36),
          text: (el.innerText || el.getAttribute("aria-label") || "").replace(/\s+/g, " ").trim().slice(0, 28),
          outline: `${cs.outlineStyle} ${cs.outlineWidth} ${cs.outlineColor}`,
          boxShadow: cs.boxShadow,
          rect: { w: Math.round(r.width), h: Math.round(r.height) },
        };
      });
      if (info) {
        info.visibleRing = !(info.outline.startsWith("none") || info.outline.includes("0px")) || (info.boxShadow && info.boxShadow !== "none");
        focusSeq.push(info);
      }
    }
    // Tab 键盘箭头行为（role=tablist 规范）
    const arrow = await s.page.evaluate(async () => {
      const tabs = [...document.querySelectorAll(".qtabs [role=tab]")];
      if (!tabs.length) return { noTabs: true };
      const first = tabs[0];
      first.focus();
      return { before: tabs.map((t) => t.getAttribute("aria-selected")), focused: document.activeElement === first };
    });
    await s.page.keyboard.press("ArrowRight");
    await s.page.waitForTimeout(200);
    const arrowAfter = await s.page.evaluate(() => {
      const tabs = [...document.querySelectorAll(".qtabs [role=tab]")];
      return { after: tabs.map((t) => t.getAttribute("aria-selected")), activeText: (document.activeElement?.innerText || "").replace(/\s+/g, " ").trim() };
    });
    // 最近工作 tabs 键盘
    const rtabs = await s.page.evaluate(() => {
      const tabs = [...document.querySelectorAll(".tabs [role=tab]")];
      tabs[0]?.focus();
      return { before: tabs.map((t) => t.getAttribute("aria-selected")), ids: tabs.map((t) => t.id), controls: tabs.map((t) => t.getAttribute("aria-controls")) };
    });
    await s.page.keyboard.press("ArrowRight");
    await s.page.waitForTimeout(200);
    const rtabsAfter = await s.page.evaluate(() => [...document.querySelectorAll(".tabs [role=tab]")].map((t) => t.getAttribute("aria-selected")));
    // ARIA 引用扫描（含展开态）
    const ariaScan = await s.page.evaluate(() => {
      const vis = (e) => e && e.offsetParent !== null;
      const bad = [...document.querySelectorAll("[aria-labelledby],[aria-controls]")].flatMap((e) =>
        ["aria-labelledby", "aria-controls"].flatMap((a) => {
          const v = e.getAttribute(a);
          if (!v) return [];
          return v
            .split(/\s+/)
            .filter((id) => !document.getElementById(id))
            .map((id) => ({ attr: a, target: id, on: `${e.tagName}.${(e.className || "").toString().split(" ").slice(0, 2).join(".")}`, visible: vis(e) }));
        }),
      );
      const qtablist = document.querySelector(".qtabs");
      return {
        bad,
        qtablist: qtablist ? { role: qtablist.getAttribute("role"), label: qtablist.getAttribute("aria-label"), tabs: [...qtablist.querySelectorAll("[role=tab]")].map((t) => ({ text: (t.innerText || "").trim(), selected: t.getAttribute("aria-selected"), controls: t.getAttribute("aria-controls") })) } : null,
        tabpanelCount: document.querySelectorAll("[role=tabpanel]").length,
        tabpanelLabels: [...document.querySelectorAll("[role=tabpanel]")].map((p) => ({ id: p.id, labelledby: p.getAttribute("aria-labelledby"), resolves: !!document.getElementById(p.getAttribute("aria-labelledby") || "") })),
        tabIds: [...document.querySelectorAll("[role=tab]")].map((t) => t.id),
      };
    });
    // 点击区尺寸汇总
    const smallSummary = (d) => {
      const byCls = {};
      for (const x of d.a11y.smallTargets) {
        const k = x.cls.split(" ").slice(0, 2).join(".") || x.cls;
        byCls[k] = byCls[k] || { count: 0, minW: 999, minH: 999, examples: [] };
        byCls[k].count += 1;
        byCls[k].minW = Math.min(byCls[k].minW, x.w);
        byCls[k].minH = Math.min(byCls[k].minH, x.h);
        if (byCls[k].examples.length < 2) byCls[k].examples.push(`${x.text}(${x.w}×${x.h})`);
      }
      return byCls;
    };
    const ui = {
      contrast,
      barContrast,
      focus: { total: focusSeq.length, noRing: focusSeq.filter((f) => !f.visibleRing), lowRing: focusSeq.filter((f) => /rgb\(147, 197, 253\)/.test(f.outline)) },
      focusSeq,
      arrow: { ...arrow, ...arrowAfter, recentTabs: { ...rtabs, after: rtabsAfter } },
      ariaScan,
      smallTargets: { "1440x900": smallSummary(dom), "1366x768": smallSummary(dom1366), counts: { "1440": dom.a11y.smallTargets.length, "1366": dom1366.a11y.smallTargets.length }, list1440: dom.a11y.smallTargets },
      focusCardOverflow: { scrollWidth: dom.layout.focusScrollWidth, clientWidth: dom.layout.focusClientWidth, note: "40px 差值来自装饰性 ::before/::after 圆环（right:-40px），overflow:hidden，无内容被裁切；实测子元素均未超出" },
    };
    G.ui = ui;
    audit.ui = { ...(audit.ui || {}), ...ui };
    check("文本对比度：所有可见文本 ≥ WCAG AA（普通 4.5 / 大字 3.0）", contrast.fails.length === 0, `${contrast.fails.length} 处不达标：${JSON.stringify(contrast.fails.slice(0, 8))}`);
    const lowBars = barContrast.filter((b) => b.ratio < 3);
    check("信号条（图形对象）对比度 ≥ 3:1", lowBars.length === 0, `${lowBars.length}/8 低于 3:1：${lowBars.map((b) => `${b.aria?.slice(0, 12)} ${b.ratio}`).join("; ")}`);
    check("键盘焦点可见：Tab 序列元素均有可见焦点指示（outline/box-shadow）", focusSeq.length >= 30 && focusSeq.every((f) => f.visibleRing), `${focusSeq.length} 个焦点，无指示 ${focusSeq.filter((f) => !f.visibleRing).length}`);
    check("最近工作 tabpanel 的 aria-labelledby 可解析（exec-tab/ops-tab 存在）", ariaScan.tabpanelLabels.every((p) => p.resolves), JSON.stringify(ariaScan.tabpanelLabels));
    check("Tab 键盘 ArrowRight 切换（role=tablist 约定）", JSON.stringify(arrow.before) !== JSON.stringify(arrowAfter.after) && JSON.stringify(rtabs.before) !== JSON.stringify(rtabsAfter), `队列=${JSON.stringify(arrow.before)}→${JSON.stringify(arrowAfter.after)}；最近工作=${JSON.stringify(rtabs.before)}→${JSON.stringify(rtabsAfter)}`);
    finding(
      "DEF-ARIA-TABS",
      "P2",
      "defect",
      "最近工作 tabpanel 的 aria-labelledby 指向不存在的 exec-tab/ops-tab；队列 role=tablist 无 aria-controls/tabpanel 且不支持方向键切换",
      `aria 扫描：${JSON.stringify(ariaScan.tabpanelLabels)}；tab id=${JSON.stringify(ariaScan.tabIds)}。队列 tabs：${JSON.stringify(ariaScan.qtablist?.tabs)}；ArrowRight 后选中态不变。另：折叠态 g-more 的 aria-controls="gov-detail" 指向未渲染元素（展开后存在）。`,
      "1440x900-first.png（DOM 结构）；audit-live.json → ui.ariaScan",
    );
    finding(
      "DEF-SIGBAR-A11Y",
      "P2",
      "confirm",
      "信号条仅靠颜色编码（8 根同形色条），且通过/历史失败/取消中断色与背景对比 <3:1（WCAG 1.4.11）；文字说明仅出现在 tooltip/aria 与整体图例",
      `非文本对比度：${barContrast.map((b) => `${b.cls.replace("sig-bar ", "")}=${b.ratio}`).join("、")}；图例仅给数量（当前失败/历史失败/通过），单条状态无可见文字标签；通过=#22c55e、历史=#e0a3a3、取消=#94a3b8 均 <3:1；当前失败=#ef4444 约 3.3。`,
      "homepage-1440x900-first.png（NOW 右下信号条）、audit-live.json → ui.barContrast",
    );
    finding(
      "OBS-TARGET-SIZE",
      "P3",
      "tradeoff",
      "点击区尺寸：34–36 个交互元素任一边 <24px（信号条 8–9×21–28、st-chip 高 19、行内文字按钮高 16–17、g-more 高 20、qtab 高 25、单数字总宽 10–12）；1366 行高降到 27px",
      `1366×768 计数=${dom1366.a11y.smallTargets.length}，1440×900 计数=${dom.a11y.smallTargets.length}。分组：${JSON.stringify(Object.fromEntries(Object.entries(smallSummary(dom)).map(([k, v]) => [k, `${v.count} 个，最小 ${v.minW}×${v.minH}`])))}。方案 70 明确「不缩字号/点击区/行高」；现状为设计取舍，若按 WCAG 2.2 AA 2.5.8（24×24）衡量则不达标（行内文字链接可豁免，信号条/状态 chip/展开按钮难以豁免）。`,
      "homepage-1366x768-first.png、homepage-1440x900-first.png；audit-live.json → ui.smallTargets",
    );
    check("本段 0 控制台/页面错误", s.errors.length === 0, s.errors.slice(0, 2).join("; "));
  } catch (e) {
    check("UI/a11y 扫描执行", false, String(e?.message || e).slice(0, 400));
    audit.ui.scanError = String(e?.stack || e).slice(0, 1200);
  } finally {
    await s.context.close();
  }
}

await flushAudit("G");
// ================================================================ H. 沙箱 50 条边界实测
console.log("\n=== H. 沙箱 50 条边界实测（只读） ===");
const SB = {};
try {
  const sbSummaryRes = await apiGetAbs(SANDBOX + "/api/dashboard/summary");
  const sbSummary = sbSummaryRes.body;
  const sbStatsRes = await apiGetAbs(SANDBOX + "/api/e2e/runs/stats");
  const sbRunsAll = [];
  {
    let page = 1;
    while (true) {
      const r = await apiGetAbs(`${SANDBOX}/api/e2e/runs?page=${page}&size=500`);
      sbRunsAll.push(...(r.body?.items || []));
      if (sbRunsAll.length >= (r.body?.total || 0) || (r.body?.items || []).length === 0) break;
      page += 1;
    }
  }
  const sbJobs = (await apiGetAbs(SANDBOX + "/api/jobs?limit=200")).body || [];
  const sbFull = computeUnresolved(sbRunsAll);
  const sbFeed = computeUnresolved(sbRunsAll.slice(0, 50));
  let sbSql = null;
  try {
    const runs = sqliteJson(SANDBOX_DB, "select id, suite_id, project_id, status, started_at, passed_count, failed_count, error_count from e2e_run order by id desc");
    const sqlFull = computeUnresolved(runs);
    sbSql = {
      runs: runs.length,
      by_status: countsBy(sqliteJson(SANDBOX_DB, "select status, count(*) as n from e2e_run group by 1")),
      unassigned: sqliteJson(SANDBOX_DB, "select count(*) as n from e2e_run where project_id is null")[0].n,
      full_unresolved: sqlFull.unresolved.length,
      full_suite_based: sqlFull.suiteBased.length,
      full_single_run: sqlFull.singleRun.length,
      min_started: sqliteJson(SANDBOX_DB, "select min(started_at) as v from e2e_run")[0].v,
      max_started: sqliteJson(SANDBOX_DB, "select max(started_at) as v from e2e_run")[0].v,
    };
  } catch (e) {
    sbSql = { error: String(e?.message || e).slice(0, 200) };
  }
  SB.snapshotAt = new Date().toISOString();
  SB.summary = sbSummary;
  SB.stats = sbStatsRes.body;
  SB.full = {
    runs: sbRunsAll.length,
    unresolvedCount: sbFull.unresolved.length,
    suiteBased: sbFull.suiteBased.length,
    singleRun: sbFull.singleRun.length,
    unresolvedIds: sbFull.unresolved.map((r) => r.id),
    feedUnresolvedCount: sbFeed.unresolved.length,
    feedUnresolvedIds: sbFeed.unresolved.map((r) => r.id),
    missed: sbFull.unresolved.filter((r) => !sbFeed.unresolved.some((f) => f.id === r.id)).map((r) => ({ id: r.id, status: r.status, suite_id: r.suite_id, started_at: r.started_at })),
    missedSuiteBased: sbFull.unresolved.filter((r) => !sbFeed.unresolved.some((f) => f.id === r.id) && r.suite_id != null).length,
    missedSingleRun: sbFull.unresolved.filter((r) => !sbFeed.unresolved.some((f) => f.id === r.id) && r.suite_id == null).length,
    feedIdsRange: [sbRunsAll.slice(0, 50)[0]?.id, sbRunsAll.slice(0, 50)[49]?.id],
    latestFailedAll: sbFull.unresolved[0]?.id ?? (() => {
      const failed = sbRunsAll.filter((r) => ["failed", "error"].includes(r.status)).sort((a, b) => (Date.parse(b.started_at || "") || 0) - (Date.parse(a.started_at || "") || 0) || b.id - a.id);
      return failed[0]?.id ?? null;
    })(),
  };
  SB.sql = sbSql;
  SB.stalledJobs = sbJobs.filter((j) => j.status_norm === "running" && j.is_stalled).map((j) => ({ id: j.id, type: j.type, created_at: j.created_at, is_stalled: j.is_stalled }));
  // 打开沙箱首页（只读）
  const s = await newSession(1440, 900, [], SANDBOX);
  try {
    await s.page.goto(SANDBOX + "/", { waitUntil: "domcontentloaded" });
    await waitReady(s.page);
    await s.page.waitForTimeout(900);
    const m = await collectHome(s.page);
    await s.page.screenshot({ path: path.join(SHOTS, "sandbox-1440x900-first.png") });
    SB.dom = {
      url: m.url,
      now: m.now,
      signal: { legend: m.signal.legend, bars: m.signal.bars.map((b) => b.aria) },
      queueHint: m.queue.hint,
      queueRows: m.queue.rows.filter((r) => r.visible).map((r) => r.text.slice(0, 80)),
      pulse: { stats: m.pulse.stats, failedPill: m.pulse.failedPill, okPill: m.pulse.okPill, split: m.pulse.split, splitText: m.pulse.split },
      recent: m.recent.execRows.map((r) => r.text),
      projects: { header: m.projects.headerAll?.[0]?.text, foot: m.projects.foot, note: m.projects.note },
      topbar: m.topbar.chips,
      errors: [...s.errors],
    };
    // 打开发送抽屉：真实待恢复任务（只读，不点重试/取消）
    if (SB.stalledJobs.length > 0) {
      await s.page.getByRole("button", { name: "查看运行中任务详情", exact: true }).click();
      await s.page.waitForSelector(".jobs-drawer-body");
      await s.page.waitForTimeout(900);
      SB.dom.jobsDrawer = await s.page.evaluate(() => {
        const b = [...document.querySelectorAll(".jobs-drawer-body")].filter((e) => e.offsetParent !== null)[0];
        return {
          text: (b?.innerText || "").replace(/\s+/g, " ").trim().slice(0, 700),
          stalledRows: [...(b?.querySelectorAll(".stalled-row") || [])].map((e) => (e.innerText || "").replace(/\s+/g, " ").trim()),
        };
      });
      await s.page.screenshot({ path: path.join(SHOTS, "sandbox-jobs-drawer-1440.png") });
      await s.page.getByRole("button", { name: "刷新任务状态", exact: true }).click();
      await s.page.waitForTimeout(900);
      await s.page.keyboard.press("Escape");
      await s.page.waitForTimeout(300);
    }
    const nowCount = parseNum((m.now.extra || "").match(/(\d+)\s*项/)?.[1]);
    const queueExec = (m.queue.rows.find((r) => r.text.includes("执行失败"))?.text.match(/当前\s*(\d+)\s*项/) || [])[1];
    SB.dom.nowUnresolvedCount = nowCount;
    SB.dom.queueExecCount = queueExec != null ? Number(queueExec) : null;
    SB.dom.nowTop = m.now.h2;
    SB.dom.queueExecRow = m.queue.rows.find((r) => r.text.includes("执行失败"))?.text || "";
    SB.comparison = {
      domNowCount: nowCount,
      domQueueExecCount: SB.dom.queueExecCount,
      feedUnresolved: sbFeed.unresolved.length,
      fullUnresolved: sbFull.unresolved.length,
      suiteBasedFull: sbFull.suiteBased.length,
      singleRunFull: sbFull.singleRun.length,
      missedByFeed: sbFull.unresolved.length - sbFeed.unresolved.length,
      summaryWebFailedRuns30d: sbSummary?.executions?.web?.failed_runs,
      summaryRunLevelFailed: sbSummary?.executions?.run_level?.failed,
    };
    check("沙箱：首页当前未解决异常数 = 前端 feed(50) 计算值", nowCount === sbFeed.unresolved.length && SB.dom.queueExecCount === sbFeed.unresolved.length, `首页 NOW=${nowCount} / 队列=${SB.dom.queueExecCount} / feed=${sbFeed.unresolved.length}`);
    check("沙箱：首页当前未解决异常数 = 全量数据真实值（按代码同规则，全部 runs）", nowCount === sbFull.unresolved.length, `首页=${nowCount} / 全量=${sbFull.unresolved.length} / 漏掉=${sbFull.unresolved.length - sbFeed.unresolved.length}`);
    check("沙箱：feed(50) 与全量 run 数（133）一致（即确为 >50 边界触发）", sbRunsAll.length > 50 && sbFull.missed.length > 0, `runs=${sbRunsAll.length}, missed=${sbFull.missed.length}`);
    check("沙箱：首页最近执行/NOW 首项为最新未解决 #127（对象仍正确，计数不正确）", SB.dom.nowTop.includes("#127") && sbFull.unresolved[0]?.id === 127, SB.dom.nowTop);
    check("沙箱：待恢复任务真实态可见（≥1 个 stalled job，抽屉列出；未点击重试/取消）", SB.stalledJobs.length === 0 || (SB.dom.jobsDrawer?.stalledRows?.length || 0) >= 1, `stalled=${SB.stalledJobs.length}, drawerRows=${SB.dom.jobsDrawer?.stalledRows?.length}`);
    finding(
      "DEF-UNRESOLVED-50",
      "P1",
      "defect",
      "「当前未解决异常」只从 /api/e2e/runs 前 50 条（id 倒序）推导：run 数 >50 后漏计更早套件的未解决失败；沙箱实测首页显示 15 项，全量真实 36 项（漏 21 项）",
      `沙箱快照 ${SB.snapshotAt}：总 runs=${sbRunsAll.length}（SQL=${sbSql?.runs}）；feed=最新 50 条（id ${SB.full.feedIdsRange[0]}–${SB.full.feedIdsRange[1]}）。按代码同规则（每套件最近一次终态 failed/error；无套件单次运行按 run 自身）全量未解决=${sbFull.unresolved.length}（套件 ${sbFull.suiteBased.length} + 单次运行 ${sbFull.singleRun.length}），feed 仅见=${sbFeed.unresolved.length}，漏 ${sbFull.unresolved.length - sbFeed.unresolved.length}（套件 ${SB.full.missedSuiteBased} + 单次 ${SB.full.missedSingleRun}，例：${SB.full.missed.slice(0, 8).map((r) => `#${r.id}${r.suite_id != null ? `(suite ${r.suite_id})` : "(单次)"}`).join("、")}）。首页 NOW「${SB.dom.nowTop}」与队列「${SB.dom.queueExecRow}」均按 15 计；运行脉搏失败 72 次（30 天）与待办 15 项口径不同但同为真实失败数据。生产当前 37 runs 未触发；按 id 倒序，当 run 总数达到 52（#2 排第 51 位）时 #2 将掉出前 50 → 首页将误判「无当前未解决异常」→ NOW 回退待复核需求、待办 12→11，而运行脉搏仍显示失败 16 次。`,
      "sandbox-1440x900-first.png、sandbox-jobs-drawer-1440.png；audit-live.json → sandboxAudit",
    );
    finding(
      "OBS-SINGLE-RUN",
      "P2",
      "confirm",
      "suite_id 为空的「单场景试运行」失败记录以 run 自身为 key，永远不会被后续通过覆盖 → 永远计为「当前未解决异常」",
      `代码：latestWebBySuite 对 suite_id == null 用 run:${"${run.id}"} 作 key。沙箱全量未解决中 ${sbFull.singleRun.length} 项为单次运行（全部 15 项 feed 中 0 项单次；漏掉的 21 项中 ${SB.full.missedSingleRun} 项为单次运行）；生产当前无 suite_id=null 的失败 run（单次运行 #11/#12/#15/#19 均 passed），故暂无影响。若产品口径「按套件最近一次」应仅覆盖有套件运行，单场景失败是否长期未解决需人工确认。`,
      "audit-live.json → sql.unresolved / sandboxAudit.full",
    );
  } finally {
    await s.context.close();
  }
} catch (e) {
  SB.error = String(e?.stack || e).slice(0, 1000);
  check("沙箱 50 条边界实测", false, String(e?.message || e).slice(0, 300));
}
audit.sandboxAudit = SB;

await flushAudit("H");
// ================================================================ I. 补充发现（基于实测证据）
console.log("\n=== I. 汇总发现 ===");
{
  const execProj = audit.entries.filter((e) => ["now-failure", "sig-2", "proj-latest-22", "pulse-failed-pill"].includes(e.id)).map((e) => ({ id: e.id, url: e.target?.url, listApi: e.listApi }));
  finding(
    "DEF-EXEC-DEEP-LINK-PROJECT",
    "P2",
    "defect",
    "工作台 → /e2e/runs?id=N 未带 project_id 时，ProjectFilter 默认落到首个项目（6）并回写 project_id=6：报告可打开，但底层列表上下文与来源对象/项目不一致",
    `实测：${JSON.stringify(execProj)}。例：① 当前未解决 #2 属「未归属」，报告打开正常，但关闭后列表只剩项目 6 的 15 条（#2 不在列表、URL 含 project_id=6）；② 项目 5 的最近执行 #22 报告正常（项目=外部验证），但 URL 变 /e2e/runs?id=22&project_id=6，底层列表为项目 6；③ /e2e/runs?id=999999 静默变为 /e2e/runs?id=999999&project_id=6 + 15 行。E2ERunsView 的 ProjectFilter 未读 route.query 的默认 all，也无「从 id 反推项目」；E2EScenariosView 深链则会归一 project_id=0。`,
    "entry-failure-report.png、entry-unassigned.png；audit-live.json → entries[now-failure/proj-latest-22]",
  );
  finding(
    "DEF-PROJECT-META-TRUNC",
    "P2",
    "defect",
    "项目动态长指标在 1366/1440 被省略号截断且无 title：示例-商城丢失「测试点/用例待复核」等末尾信息；1366 下项目 6 也有 2px 截断",
    `1440：${JSON.stringify(audit.ui.truncation["1440x900"])}；1366：${JSON.stringify(audit.ui.truncation["1366x768"])}；1920 全部完整。.proj-meta 无 title；项目名按钮的 aria/title 只含项目名与可直达入口，不含指标全文。`,
    "homepage-1366x768-first.png、homepage-1440x900-first.png、1440x900-bottom.png（若存在）",
  );
  finding(
    "OBS-PULSE-FAIL-VS-PILL",
    "P3",
    "confirm",
    "「失败数 16 次」与「最近失败 #2 当前」两个相邻入口落点不同：#34（最近一次失败记录，历史已覆盖）vs #2（当前未解决）",
    `实测：失败数 → /e2e/runs?id=34（报告 #34，状态 发现缺陷；aria 明确写「打开最近失败 Web 执行 #34 的报告（失败 1）」）；「最近失败 #2 当前」→ /e2e/runs?id=2。设计文档（方案 70 §2）规定失败数=最近失败记录、最近失败胶囊=当前未解决异常；两者均可解释，但相邻两个失败入口分别打开历史/当前，用户易混淆，建议人工确认是否需要统一或更明确文案。`,
    "entry-failure-report.png、audit-live.json → entries[pulse-fail-count/pulse-failed-pill]",
  );
  finding(
    "OBS-QUICK-LANDING",
    "P2",
    "confirm",
    "快捷入口落点上下文：「上传文档」默认选中平台自测项目（0 文档）、「AI 需求分析」落地为待复核（含 26 条失效）且 AI 分析按钮禁用、「Web 自动化」默认项目 6",
    `实测入口：${JSON.stringify(audit.entries.filter((e) => e.id.startsWith("quick-")).map((e) => ({ id: e.id, url: e.target?.url, rows: e.target?.rows, total: e.target?.pagTotal })))}。上传入口提示「已定位到上传入口：请选择文件上传（上传前请确认上方项目）」；requirements 默认待复核 138（=112 待复核未失效 + 26 失效待复核），与首页「待复核需求 112」口径不同，页面无 stale 筛选提示。是否调整默认落点/是否属预期需人工确认。`,
    "entry-upload.png、homepage-1440x900-first.png",
  );
  finding(
    "OBS-PIPE-SUM-NONCLICK",
    "P3",
    "tradeoff",
    "资产卡顶部汇总「待复核 237 / 已失效需求 28 / 草稿用例 36」为纯文本不可点；可点的是各节点 st-chip（待复核 112/1/124、已失效 28、草稿 36 等）",
    `DOM：.pipe-sum 仅「全部状态」为按钮；237/28/36 为 span。任务书中的「待复核/已失效/草稿 chip」若指顶部汇总，则无法直接点击；但分项 chip 与节点总数字段均可点且落点正确（已验证 6 个 chip + 5 个 total）。方案 64 曾约定合计不设误导跳转；方案 70/71 需确认是否要求 237 整体可点。`,
    "homepage-1440x900-first.png、audit-live.json → dom['1440x900'].pipe",
  );
  finding(
    "OBS-UNRESOLVED-DEFINITION",
    "P2",
    "confirm",
    "「当前未解决异常」= 套件/项目最近一次终态失败（无时间窗、无人工关闭）：生产 #2 已 7 天仍为当前；「已覆盖」仅表示后续通过，不等于缺陷修复",
    `生产：Web 套件 2 最近终态 #2（2026-12-08 07:28，failed）→ 当前未解决；Web 套件 5 最近终态 #37 passed → #32–#34 均标已覆盖；接口无执行。已由 docs/08 §0 列为已知遗留（①/②），本轮验证与文档一致；需人工确认是否引入时效窗口/人工关闭/修复状态。`,
    "homepage-1440x900-first.png；docs/08 §0 待拍板/遗留①",
  );
  finding(
    "OBS-1440-EXEC-ROWS",
    "P3",
    "observation",
    "1440×900 初始仅可见 4 行最近执行（#2/#37/#36/#35），历史失败 #34 需到 1920 或信号条查看；方案 70 report「1440 可见 #34」表述与实测不符",
    `实测 1440 可见：${dom.recent.execRows.filter((r) => r.visible).map((r) => r.aria).join(" | ")}；1920 可见 6 行：${dom1920.recent.execRows.filter((r) => r.visible).map((r) => r.aria.match(/#(\d+)/)?.[1]).join(",")}。`,
    "homepage-1440x900-first.png、homepage-1920x1080-first.png",
  );
}

// ================================================================ 输出
audit.findings = findings;
audit.summary = {
  checks: results.length,
  passed: results.filter((r) => r.ok).length,
  failed: results.filter((r) => !r.ok).length,
  entries: audit.entries.length,
  entriesFailed: audit.entries.filter((e) => !e.ok).length,
  findings: findings.length,
  bySeverity: findings.reduce((acc, f) => {
    acc[f.severity] = (acc[f.severity] || 0) + 1;
    return acc;
  }, {}),
  failedChecks: failures,
};
await writeFile(path.join(OUT, "audit-live.json"), JSON.stringify(audit, null, 2), "utf8");
await writeFile(path.join(RAW, "deep-links.json"), JSON.stringify(B.deepLinks, null, 2), "utf8");
await writeFile(path.join(RAW, "reloads.json"), JSON.stringify(B.reloads, null, 2), "utf8");
await writeFile(path.join(RAW, "findings.json"), JSON.stringify(findings, null, 2), "utf8");
await browser.close();
console.log(`\n===== 检查 ${audit.summary.passed}/${audit.summary.checks} PASS；入口 ${audit.entries.length - audit.entriesFailed}/${audit.entries.length} PASS；发现 ${findings.length} 项（${JSON.stringify(audit.summary.bySeverity)}）=====`);
if (failures.length) console.log("FAILED CHECKS:", JSON.stringify(failures, null, 2));
console.log(`输出：${path.join(OUT, "audit-live.json")}`);
if (STRICT && audit.summary.failed > 0) process.exitCode = 1;
