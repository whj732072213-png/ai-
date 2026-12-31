/**
 * 在真实 Vue 构建上拦截全部请求。只从本地 dist 读静态文件，数据全部合成。
 * cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH="$PWD/.pw-browsers" node scripts/plan91-verify-dashboard.mjs
 */
import assert from "node:assert/strict";
import { chromium } from "playwright";
import { mkdir, mkdtemp } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const dist = resolve(process.env.ATP_BROWSER_TEST_DIST || fileURLToPath(new URL("../../frontend/dist", import.meta.url)));
const output = process.env.ATP_DASHBOARD_OUT || await mkdtemp(join(tmpdir(), "atp-dashboard-"));
await mkdir(output, { recursive: true });
const origin = "http://127.0.0.1:8000";
const ago = minutes => new Date(Date.now() - minutes * 60000).toISOString();
const paged = items => ({ items, total: items.length, page: 1, size: 50 });

function fixture(mode) {
  const empty = mode === "empty";
  const running = mode === "running";
  const failed = mode === "failed" || mode === "covered";
  const webFailed = mode === "web-failed";
  const itemOnly = mode === "item-only";
  const review = !empty && mode !== "clear";
  const assets = (total, count) => ({
    total: empty ? 0 : total, needs_review: review ? count : 0, approved: empty ? 0 : total - (review ? count : 0),
    draft: 0, rejected: 0, needs_review_stale: 0, rejected_stale: 0, approved_stale: 0, draft_stale: 0, stale_total: 0,
  });
  const web = empty ? [] : Array.from({ length: 7 }, (_, i) => ({
    id: 7 - i, status: "passed", suite_id: 1, suite_name: "申请审批回归", project_id: 1, project_name: "审批中心",
    passed_count: 3, total_count: 3, failed_count: 0, error_count: 0, blocked_count: 0, skipped_count: 0,
    started_at: ago(10 + i * 12), finished_at: ago(9 + i * 12), error_summary: "",
  }));
  if (webFailed) Object.assign(web[0], { status: "failed", passed_count: 2, failed_count: 1 });
  const record = {
    id: 8, name: "查询申请列表", project_name: "审批中心", project_id: 1, environment_name: "集成环境",
    status: failed ? "failed" : running ? "running" : "completed", total: 3, failed: Number(failed || itemOnly), passed: 3 - Number(failed || itemOnly || running),
    started_at: ago(4), finished_at: running ? null : ago(3), skipped_stale: 0, skipped_conflict: 0,
    error_summary: failed ? "查询申请列表，预期 HTTP 200，实际返回 500" : "",
  };
  const api = empty ? [] : [record];
  if (mode === "covered") api.unshift({ ...record, id: 9, started_at: ago(2), finished_at: ago(1),
    status: "completed", failed: 0, passed: 3, error_summary: "" });
  const terminal = api.length - Number(running);
  const completed = terminal - Number(failed);
  const webPassed = web.length - Number(webFailed);
  const passed = completed + webPassed;
  const failedRuns = Number(failed || webFailed);
  const failedItems = Number(failed || webFailed || itemOnly);
  const itemPass = (terminal + web.length) * 3 - failedItems;
  const webItemPass = 3 * web.length - Number(webFailed);
  const anomalies = { unresolved: webFailed ? [web[0]] : [], covered_failed_ids: [],
    latest_failed: webFailed ? { ...web[0], covered: false } : null, latest_passed: web[Number(webFailed)] || null };
  const summary = {
    generated_at: ago(0), window_days: 30, errors: [],
    assets: { projects: { total: +!empty, active: +!empty }, documents: { total: empty ? 0 : 3 },
      requirements: assets(128, 12), testpoints: assets(260, 26), testcases: assets(105, 9) },
    e2e: { environments: +!empty, suites: +!empty, pending_review: 0, scenarios_active: empty ? 0 : 3, unassigned_runs: 0 },
    clarifications: { pending: 0, by_kind: {}, by_kind_scope: {}, by_scope: {}, general_open: 0, general_by_scope: {}, actionable: 0 },
    projects: empty ? [] : [{ id: 1, name: "审批中心", status: "active", documents: 3,
      requirements: 128, requirements_needs_review: review ? 12 : 0, requirements_stale: 0,
      testpoints: 260, testpoints_needs_review: review ? 26 : 0, testcases: 105, testcases_needs_review: review ? 9 : 0,
      e2e_scenarios: 3, e2e_scenarios_draft: 0, e2e_suites: 1, e2e_runs: web.length, executions: api.length,
      latest_web_run: web[0], latest_api_execution: api[0] }],
    executions: {
      api: { runs: api.length, terminal_runs: terminal, completed_runs: completed, failed_runs: +failed, cancelled_runs: 0,
        items_passed: itemPass - webItemPass, items_failed: record.failed, skipped: 0 },
      web: { runs: web.length, terminal_runs: web.length, passed_runs: webPassed, failed_runs: +webFailed, error_runs: 0,
        cancelled_runs: 0, interrupted_runs: 0, items_passed: webItemPass, items_failed: +webFailed, skipped: 0 },
      run_level: { runs: api.length + web.length, terminal: terminal + web.length, passed, failed: failedRuns, cancelled: 0,
        interrupted: 0, rate: empty ? null : passed / (terminal + web.length), denominator: "terminal_runs" },
      item_level: { passed: itemPass, failed: failedItems, rate: empty ? null : itemPass / (itemPass + failedItems), denominator: "passed+failed" },
      excluded_no_started_at: 0, anomalies: { web: anomalies, api: { unresolved: mode === "failed" ? [record] : [],
        covered_failed_ids: mode === "covered" ? [8] : [], latest_failed: failed ? { ...record, covered: mode === "covered" } : null,
        latest_passed: completed && !itemOnly ? api[0] : null } },
    },
  };
  return {
    "/api/dashboard/summary": summary, "/api/executions": paged(api), "/api/e2e/runs": paged(web),
    "/api/ai/config": { has_key: mode !== "unconfigured", is_active: true },
    "/api/ai/call-logs": paged(empty ? [] : [{ id: 1, created_at: ago(10), latency_ms: 870, status: mode === "offline" ? "error" : "ok" }]),
    "/api/jobs": [], "/api/review-records": empty ? [] : [{ id: 1, target_type: "requirement", target_id: 1, action: "approve", name: "主管审批", created_at: ago(22) }],
  };
}

// 工作台正文均在实色背景上，沿祖先节点找出实际底色。
function minContrast(root) {
  const luminance = rgb => {
    const [r,g,b] = rgb.match(/[\d.]+/g).slice(0, 3).map(x => Number(x) / 255)
      .map(x => x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
    return 0.2126*r + 0.7152*g + 0.0722*b;
  };
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let lowest = { ratio: Infinity };
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (!node.textContent.trim() || !el.getClientRects().length || !el.checkVisibility()) continue;
    const foreground = luminance(getComputedStyle(el).color);
    let parent = el;
    while (parent && getComputedStyle(parent).backgroundColor === "rgba(0, 0, 0, 0)") parent = parent.parentElement;
    const background = parent ? luminance(getComputedStyle(parent).backgroundColor) : 1;
    const ratio = (Math.max(foreground, background) + 0.05) / (Math.min(foreground, background) + 0.05);
    if (ratio < lowest.ratio) lowest = { ratio, label: node.textContent.trim().slice(0,20) };
  }
  return lowest;
}

function layout() {
  const root = document.querySelector(".dashboard");
  const nodes = sel => [...root.querySelectorAll(sel)].filter(x => x.getClientRects().length);
  const ink = el => getComputedStyle(el).color;
  const fill = el => getComputedStyle(el).backgroundColor;
  const cards = nodes("section.card").map(el => el.getBoundingClientRect());
  const overlaps = cards.some((a, i) => cards.slice(i + 1).some(b =>
    Math.min(a.right,b.right) > Math.max(a.left,b.left) + 1 && Math.min(a.bottom,b.bottom) > Math.max(a.top,b.top) + 1));
  return {
    overflow: document.documentElement.scrollWidth > innerWidth || root.scrollWidth > root.clientWidth + 1 || overlaps,
    primary: nodes("button").filter(b => fill(b) === fill(root.querySelector(".focus .btn-primary"))).map(b => b.textContent.trim()),
    icons: [".q-ic",".st-icon"].map(s => nodes(s).map(i => ink(i) + fill(i))),
    minFont: Math.min(...nodes("*").filter(el => [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()))
      .map(el => parseFloat(getComputedStyle(el).fontSize))),
    duplicate: root.querySelector(".focus").innerText.split("当前没有待处理的失败").length - 1,
    rows: nodes(".exec-row").length,
  };
}

const browser = await chromium.launch({ headless: true });
const errors = [];
try {
  const page = await browser.newPage({ locale: "zh-CN", serviceWorkers: "block" });
  page.on("pageerror", err => errors.push(err.message));
  let data, mode;
  await page.route("**/*", route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (url.origin === origin && request.method() === "GET") {
      if (path === "/") return route.fulfill({ path: join(dist, "index.html") });
      if (/^\/assets\/[\w.-]+$/.test(path)) return route.fulfill({ path: join(dist, path) });
      if (mode === "unavailable" && path === "/api/dashboard/summary") return route.fulfill({ status: 500, json: { detail: "测试汇总不可用" } });
      if (Object.hasOwn(data, path)) return route.fulfill({ json: data[path] });
    }
    errors.push(request.method() + " " + path);
    return route.abort();
  });
  for (mode of ["healthy","failed","web-failed","item-only","covered","running","empty","offline","unconfigured","clear","unavailable"]) {
    data = fixture(mode);
    await page.goto(origin, { waitUntil: "networkidle" });
    const text = sel => page.locator(sel).innerText();
    await page.locator(".focus .btn-primary").waitFor({ timeout: 5000 });
    const head = await text(".focus-main");
    if (!["offline", "unconfigured", "empty"].includes(mode)) assert.match(await text(".chip-ai"), /AI 连接正常/);
    const cta = await text(".focus .btn-primary");
    if (mode === "failed") {
      assert.match(cta, /查看失败详情/);
      assert.match(head, /1 个接口用例未通过/);
      assert.match(await text(".ring-center"), /87.5%/);
      assert.match(await text(".exec-row >> nth=0"), /待处理/);
    } else if (mode === "web-failed") {
      assert.match(cta, /查看失败报告/);
      assert.match(head, /1 个场景未通过/);
      assert.match(await page.locator(".sig-bar.fail").getAttribute("aria-label"), /#7.*待处理/);
      assert.match(await text(".exec-row >> nth=0"), /#7.*待处理/s);
    } else if (mode === "item-only") {
      assert.match(cta, /去复核/);
      assert.match(await text(".ring-center"), /100%/);
      assert.match(await text(".pulse-split"), /1 失败.*95.8%/);
      assert.match(await text(".exec-row >> nth=0"), /用例有失败/);
      assert.equal(await page.locator(".has-failures").count(), 1, "mixed results must not show a green ring");
    } else if (mode === "empty") {
      assert.match(head, /创建第一个项目/);
      assert.match(await text(".pulse"), /暂无执行记录/);
    } else if (mode === "unavailable") {
      assert.match(cta, /重试失败项/);
      assert.doesNotMatch(head, /全部完成|创建第一个项目/);
    } else if (mode === "clear") {
      assert.match(head, /全部完成/);
    } else {
      assert.match(cta, /去复核/);
      if (mode === "covered") assert.match(head, /后来已通过/);
      if (mode === "running") assert.match(await text(".pulse-sub"), /执行中 1 不计入/);
      if (mode === "offline") assert.match(await text(".chip-ai"), /AI 连接异常/);
    }
    for (const [width, height] of [[1366,768],[1440,900],[1920,1080],[1024,768]]) {
      await page.setViewportSize({ width, height });
      const dom = await page.evaluate(layout);
      const contrast = await page.locator(".dashboard").evaluate(minContrast);
      assert.ok(contrast.ratio >= 4.5, mode + " " + width + " " + JSON.stringify(contrast));
      assert.equal(dom.overflow, false, mode + " overlap/overflow " + width);
      assert.equal(dom.duplicate <= 1, true, "duplicate NOW status");
      assert.ok(dom.minFont >= 12, mode + " " + width + " font " + dom.minFont);
      assert.deepEqual(dom.primary, [cta.trim()]);
      const [quick, assets] = dom.icons;
      assert.equal(quick.length, 5);
      assert.equal(new Set(quick).size, 1);
      if (mode === "unavailable") {
        assert.equal(assets.length, 0);
        assert.match(await text(".pipeline-card"), /统计加载失败/);
      } else {
        assert.equal(assets.length, 5);
        assert.equal(new Set([...assets, ...quick]).size, 1);
      }
      if (!["empty","unavailable"].includes(mode)) assert.equal(dom.rows, width >= 1600 ? 6 : 4);
      if (width === 1366 || width === 1440) {
        await page.screenshot({ path: join(output, mode + "-" + width + ".png") });
        if (width === 1366 && mode === "failed") {
          const style = await page.addStyleTag({ content: "html { filter: grayscale(1); }" });
          await page.screenshot({ path: join(output, "failed-gray-1366.png") });
          await style.evaluate(el => el.remove());
        }
      }
    }
    if (mode === "healthy") {
      const quick = page.locator(".quick");
      await quick.first().focus();
      await page.keyboard.press("Tab");
      assert.ok(await quick.nth(1).evaluate(el => el.matches(":focus-visible") && parseFloat(getComputedStyle(el).outlineWidth) >= 2));
      const color = () => quick.first().evaluate(el => getComputedStyle(el).backgroundColor);
      const baseColor = await color();
      await quick.first().hover();
      await page.waitForTimeout(180);
      const hoverColor = await color();
      await page.mouse.down();
      await page.waitForTimeout(180);
      const pressed = await color();
      await page.mouse.move(0, 0);
      await page.mouse.up();
      assert.equal(new Set([baseColor, hoverColor, pressed]).size, 3);
    }
    console.log("PASS", mode, cta.trim());
  }
  assert.deepEqual(errors, []);
  console.log("PASS dashboard", output);
} finally {
  await browser.close();
}
