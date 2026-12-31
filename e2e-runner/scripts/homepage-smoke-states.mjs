/**
 * 工作台首页 2.0 冒烟 · 只读状态模拟（NOW 五态 / 错误条重试 / queued·preparing 显示）。
 *
 * 为什么需要本脚本：平台 Runner 的 Web E2E DSL 没有路由拦截/fetch mock 能力（只有 20 个白名单动作，
 * 网络守卫按 allowlist 全量放行），因此「无未解决→回退最高优先待办 / 全部完成 / 汇总失败 / 加载中」
 * 四个模拟态无法写进平台场景；平台套件（scripts/seed-homepage-smoke-suite.py 的 hp-smoke-01..13）覆盖真实数据态
 * 与全部交互，本脚本仅在浏览器内拦截响应模拟状态、不写库、不触发写请求，作为补充取证。
 *
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/homepage-smoke-states.mjs
 * 环境：ATP_BASE_URL（默认 http://127.0.0.1:8000）、ATP_SMOKE_STATES_OUT（默认 smoke/states）
 */
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const BASE = (process.env.ATP_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const OUT = process.env.ATP_SMOKE_STATES_OUT || path.join(ROOT, 'docs/test-reports/review/20261215-homepage-audit/smoke/states');
await mkdir(OUT, { recursive: true });

const results = [];
const details = {};
const failures = [];
function check(name, ok, detail = '') {
  results.push({ name, ok: !!ok, detail });
  if (!ok) failures.push({ name, detail });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`);
}
const getJson = async (p) => {
  const res = await fetch(BASE + p);
  if (!res.ok) throw new Error(`GET ${p} -> ${res.status}`);
  return res.json();
};
const norm = (s) => String(s ?? '').replace(/\s+/g, ' ').trim();

const browser = await chromium.launch({ headless: true, channel: 'chromium' });

async function openPage(routes = []) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });
  for (const [pattern, handler] of routes) await page.route(pattern, handler);
  return { context, page, errors };
}

async function waitReady(page, timeout = 20000) {
  await page.waitForSelector('.focus-badge', { timeout });
  await page.waitForSelector('.q-row, .q-empty', { timeout });
  await page.waitForFunction(() => !document.body.innerText.includes('正在汇总当前重点'), null, { timeout });
  await page.waitForTimeout(400);
}

async function collect(page) {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const qa = (s) => [...document.querySelectorAll(s)];
    const t = (s) => (q(s)?.innerText || '').replace(/\s+/g, ' ').trim();
    const vis = (el) => el.offsetParent !== null;
    const qrows = qa('.q-row');
    return {
      badge: t('.focus-badge'),
      h2: t('.focus h2'),
      sub: t('.focus-sub'),
      impact: t('.focus-impact'),
      actions: t('.focus-actions'),
      qHint: t('.queue .card-hint'),
      qFoot: t('.q-foot'),
      qRowsAll: qrows.map((e) => ({
        kind: e.getAttribute('data-kind'),
        text: e.innerText.replace(/\s+/g, ' ').trim(),
        name: (e.querySelector('.q-name')?.innerText || '').replace(/\s+/g, ' ').trim(),
        count: (e.querySelector('.q-count')?.innerText || '').replace(/\s+/g, ' ').trim(),
        visible: vis(e),
      })),
      qVisible: qrows.filter(vis).length,
      qEmpty: t('.q-empty'),
      resumeVisible: !!q('.resume') && vis(q('.resume')),
      execRows: qa('.exec-row').map((e) => ({ text: e.innerText.replace(/\s+/g, ' ').trim(), aria: e.getAttribute('aria-label'), visible: vis(e) })),
      execVisible: qa('.exec-row').filter(vis).length,
      execCurrentTags: qa('.exec-row .hist-tag.current').length,
      execUncoveredTags: qa('.exec-row .hist-tag.uncovered').length,
      execHistTags: qa('.exec-row .hist-tag').length,
      sigBars: qa('.sig-bar').length,
      sigFail: qa('.sig-bar.fail').length,
      sigOld: qa('.sig-bar.old').length,
      sigHist: qa('.sig-bar.hist').length,
      sigLegend: t('.sig-legend'),
      nowLoading: document.body.innerText.includes('正在汇总当前重点'),
      errorBanner: !!q('.error-banner'),
      errorBannerText: t('.error-banner'),
      errorBannerBtn: !!q('.error-banner button'),
      body: (document.body.innerText || '').replace(/\s+/g, ' '),
    };
  });
}

// ---------------- 0. 真实态基线（对照组） ----------------
const realSummary = await getJson('/api/dashboard/summary');
const anomalies = realSummary.executions.anomalies;
const unresolvedCount = (anomalies.web.unresolved || []).length + (anomalies.api.unresolved || []).length;
let real;
{
  const { context, page, errors } = await openPage();
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await waitReady(page);
  real = await collect(page);
  details['real'] = {
    badge: real.badge, h2: real.h2, qHint: real.qHint, qVisible: real.qVisible, qRowsAll: real.qRowsAll.length,
    execVisible: real.execVisible, sigLegend: real.sigLegend, unresolvedFromApi: unresolvedCount,
    errors,
  };
  await page.screenshot({ path: path.join(OUT, 'state-real-live.png') });
  check('真实态：NOW 与 API anomalies 一致', unresolvedCount > 0 ? real.badge.includes('失败待处理') : !real.badge.includes('失败待处理'), `api unresolved=${unresolvedCount} badge=${real.badge}`);
  check('真实态：0 控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// 回退态期望：去掉 exec 失败行后的第一条待办（来自真实 DOM 行，避免复制工作项排序逻辑）
const nonExecRows = real.qRowsAll.filter((r) => r.kind !== 'exec');
const fallbackRow = nonExecRows[0] || null;
const workTotal = Number((real.qHint.match(/(\d+)\s*项/) || [])[1] || 0);
const latestFailed = anomalies.web.latest_failed || anomalies.api.latest_failed || null;
const fallbackImpact = latestFailed
  ? (latestFailed.covered ? `最近失败 #${latestFailed.id} 后来已通过` : `最近失败 #${latestFailed.id} 之后还没有通过`)
  : '当前没有待处理的失败。';

// ---------------- 1. 无未解决异常 → NOW 回退最高优先真实待办 ----------------
{
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      if (d.executions?.anomalies) {
        d.executions.anomalies.web.unresolved = [];
        d.executions.anomalies.api.unresolved = [];
      }
      await route.fulfill({ response: res, json: d });
    }],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await waitReady(page);
  await page.waitForFunction(() => document.querySelector('.focus-badge')?.innerText.includes('最高优先级'), null, { timeout: 10000 });
  await page.waitForTimeout(300);
  const m = await collect(page);
  details['fallback'] = { badge: m.badge, h2: m.h2, sub: m.sub, impact: m.impact, actions: m.actions, qHint: m.qHint, qFoot: m.qFoot, qVisible: m.qVisible, qFirst: m.qRowsAll[0]?.text, execFirst: m.execRows[0]?.text, sigLegend: m.sigLegend, errors };
  await page.screenshot({ path: path.join(OUT, 'state-fallback-1440x900.png') });
  const fallbackTitle = fallbackRow ? norm(fallbackRow.name) : '';
  const fallbackCount = fallbackRow ? norm(fallbackRow.count) : '';
  const expectedH2 = fallbackRow ? `${fallbackTitle} ${fallbackCount}待处理` : '';
  check('回退态：NOW 徽标=最高优先级', m.badge.includes('最高优先级'), m.badge);
  check('回退态：NOW 标题=最高优先待办（非执行失败）', !!fallbackRow && m.h2 === expectedH2, `h2=${m.h2} expected=${expectedH2}`);
  check('回退态：副标题声明当前没有待处理的失败', m.sub.includes('当前没有待处理的失败'), m.sub);
  check('回退态：旧失败注明后来已通过/不占待办', m.impact.includes('不占待办') && m.impact.includes(fallbackImpact), m.impact);
  check('回退态：队列首行不再是执行失败', m.qRowsAll[0]?.kind !== 'exec' && m.qRowsAll[0]?.name === fallbackTitle, m.qRowsAll[0]?.text);
  check('回退态：待办项数 -1 且行数 -1', m.qHint.includes(`${workTotal - 1} 项`) && m.qFoot.includes(`${workTotal - 1} 项`), `${m.qHint} | ${m.qFoot}`);
  check('回退态：最近执行无「当前」标签且首行为最新通过', m.execCurrentTags === 0 && (m.execRows[0]?.text || '').includes('全部通过'), `currentTags=${m.execCurrentTags} first=${m.execRows[0]?.text}`);
  check('回退态：信号条无待处理失败条', m.sigFail === 0 && !m.sigLegend.includes('待处理失败'), `fail=${m.sigFail} legend=${m.sigLegend}`);
  check('回退态：无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- 2. 全部完成 → 完成态、空待办、隐藏最近处理 ----------------
{
  const zeroStates = (o) => {
    for (const k of Object.keys(o || {})) {
      if (typeof o[k] === 'number') o[k] = 0;
      else if (o[k] && typeof o[k] === 'object') zeroStates(o[k]);
    }
    return o;
  };
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      const a = d.assets || {};
      for (const key of ['requirements', 'testpoints', 'testcases']) {
        if (a[key]) for (const f of ['needs_review', 'needs_review_stale', 'draft', 'draft_stale', 'approved', 'approved_stale', 'rejected', 'rejected_stale', 'stale_total', 'approved_api']) a[key][f] = 0;
      }
      zeroStates(d.clarifications || {});
      if (d.e2e) d.e2e.pending_review = 0;
      if (d.executions?.anomalies) {
        for (const k of ['web', 'api']) {
          d.executions.anomalies[k].unresolved = [];
          d.executions.anomalies[k].covered_failed_ids = [];
          d.executions.anomalies[k].latest_failed = null;
        }
      }
      await route.fulfill({ response: res, json: d });
    }],
    ['**/api/e2e/runs**', async (route) => {
      const res = await route.fetch();
      const data = await res.json();
      await route.fulfill({ response: res, json: { ...data, items: (data.items || []).filter((r) => r.status === 'passed') } });
    }],
    ['**/api/executions**', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [], total: 0, page: 1, size: 50 }) });
    }],
    ['**/api/review-records**', async (route) => {
      await route.fulfill({ status: 200, contentType: 'application/json', body: '[]' });
    }],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.querySelector('.q-empty') && document.querySelector('.focus-badge')?.innerText.includes('全部完成'), null, { timeout: 15000 });
  await page.waitForTimeout(500);
  const m = await collect(page);
  details['clear'] = { badge: m.badge, h2: m.h2, sub: m.sub, impact: m.impact, qEmpty: m.qEmpty, resumeVisible: m.resumeVisible, execVisible: m.execVisible, qVisible: m.qVisible, sigLegend: m.sigLegend, errors };
  await page.screenshot({ path: path.join(OUT, 'state-clear-1440x900.png') });
  check('完成态：NOW 徽标=全部完成', m.badge.includes('全部完成'), m.badge);
  check('完成态：NOW 标题=当前没有需要处理的异常或待办', m.h2.includes('当前没有需要处理的异常或待办'), m.h2);
  check('完成态：待办清空（q-empty）', m.qEmpty.includes('待办已清空') && m.qVisible === 0, m.qEmpty);
  check('完成态：无有效最近处理时隐藏续接', m.resumeVisible === false, `resumeVisible=${m.resumeVisible}`);
  check('完成态：最近执行仍可查看历史（≥1 行）', m.execVisible >= 1, String(m.execVisible));
  check('完成态：不显示执行失败标签', m.execCurrentTags === 0 && m.execUncoveredTags === 0, `current=${m.execCurrentTags} uncovered=${m.execUncoveredTags}`);
  check('完成态：无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- 3. 汇总失败 → 不误报完成/空库/0 ----------------
{
  const fail500 = async (route) => {
    await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: '模拟：汇总接口不可用' }) });
  };
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', fail500],
    ['**/api/e2e/runs**', fail500],
    ['**/api/executions**', fail500],
    ['**/api/review-records**', fail500],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.body.innerText.includes('暂时无法确认当前最该处理的事项'), null, { timeout: 15000 });
  await page.waitForTimeout(600);
  const m = await collect(page);
  details['error'] = { badge: m.badge, h2: m.h2, errorBanner: m.errorBanner, errorBannerText: m.errorBannerText, bodyHas: { ban: m.body.includes('待办汇总加载失败'), exec: m.body.includes('执行统计加载失败'), assets: m.body.includes('测试资产统计加载失败') }, errors };
  await page.screenshot({ path: path.join(OUT, 'state-error-1440x900.png') });
  check('错误态：NOW 徽标=暂无法汇总', m.badge.includes('暂无法汇总'), m.badge);
  check('错误态：NOW 不误报完成', m.h2.includes('暂时无法确认当前最该处理的事项'), m.h2);
  check('错误态：持久错误条 + 重试按钮', m.errorBanner && m.errorBannerBtn && m.errorBannerText.includes('数据加载失败'), m.errorBannerText.slice(0, 80));
  check('错误态：待办/运行脉搏/资产给出失败提示', m.body.includes('待办汇总加载失败') && m.body.includes('执行统计加载失败') && m.body.includes('测试资产统计加载失败'), '');
  check('错误态：不出现完成态/空待办文案', !m.body.includes('待办已清空') && !m.body.includes('当前没有需要处理的异常或待办'), '');
  await context.close();
}

// ---------------- 4. 错误条重试：失败→重试→恢复真实态，错误条消失 ----------------
{
  const failOnce = new Set();
  const handler = async (route) => {
    const key = route.request().url();
    const tag = key.includes('/dashboard/summary') ? 'summary' : key.includes('/e2e/runs') ? 'runs' : key.includes('/executions') ? 'exec' : key.includes('/review-records') ? 'rec' : null;
    if (tag && !failOnce.has(tag)) {
      failOnce.add(tag);
      return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: '模拟：首次请求失败' }) });
    }
    return route.continue();
  };
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', handler],
    ['**/api/e2e/runs**', handler],
    ['**/api/executions**', handler],
    ['**/api/review-records**', handler],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.body.innerText.includes('暂时无法确认当前最该处理的事项') && !!document.querySelector('.error-banner button'), null, { timeout: 15000 });
  const before = await collect(page);
  await page.screenshot({ path: path.join(OUT, 'state-error-retry-before.png') });
  await page.locator('.error-banner').getByRole('button', { name: '重试失败项', exact: true }).click();
  await page.waitForFunction(() => !document.querySelector('.error-banner') && !document.body.innerText.includes('暂时无法确认当前最该处理的事项'), null, { timeout: 20000 });
  await page.waitForTimeout(500);
  const after = await collect(page);
  details['errorRetry'] = { beforeBadge: before.badge, afterBadge: after.badge, afterH2: after.h2, errorBanner: after.errorBanner, errors };
  await page.screenshot({ path: path.join(OUT, 'state-error-retry-after.png') });
  check('重试前：错误条与暂无法汇总可见且按钮为「重试失败项」', before.errorBanner && before.errorBannerBtn && before.badge.includes('暂无法汇总'), `${before.badge} | ${before.errorBannerText.slice(0, 60)}`);
  check('重试后：错误条消失', after.errorBanner === false, `errorBanner=${after.errorBanner}`);
  check('重试后：恢复真实态（不残留错误文案）', !after.body.includes('暂时无法确认当前最该处理的事项') && after.badge === real.badge && after.h2 === real.h2, `badge=${after.badge} h2=${after.h2}`);
  check('重试后：无未预期控制台错误（仅 500 请求）', errors.length <= 4, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- 5. 加载中 → 读取提示可见，随后正常呈现 ----------------
{
  const slow = async (route, ms) => { await new Promise((r) => setTimeout(r, ms)); await route.continue(); };
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', (route) => slow(route, 1600)],
    ['**/api/e2e/runs**', (route) => slow(route, 1800)],
    ['**/api/executions**', (route) => slow(route, 1800)],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.body.innerText.includes('正在汇总当前重点'), null, { timeout: 4000 });
  await page.waitForTimeout(150);
  const loadingText = norm(await page.locator('body').innerText());
  await page.screenshot({ path: path.join(OUT, 'state-loading-1440x900.png') });
  await page.waitForSelector('.focus-badge', { timeout: 20000 });
  await page.waitForFunction(() => !document.body.innerText.includes('正在汇总当前重点'), null, { timeout: 20000 });
  await page.waitForTimeout(400);
  const after = await collect(page);
  details['loading'] = { loadingSnippet: loadingText.slice(0, 260), afterBadge: after.badge, errors };
  await page.screenshot({ path: path.join(OUT, 'state-loading-after-1440x900.png') });
  check('加载态：NOW 显示正在汇总当前重点', loadingText.includes('正在汇总当前重点'), loadingText.slice(0, 80));
  check('加载态：资产/待办/执行给出读取中提示', loadingText.includes('正在读取资产统计') || loadingText.includes('正在读取执行统计') || loadingText.includes('正在读取待办'), '');
  check('加载态：随后恢复真实状态（徽标与标题一致）', after.badge === real.badge && after.h2 === real.h2, `badge=${after.badge}`);
  await context.close();
}

// ---------------- 6. queued/preparing 运行状态显示（本次修复点；只读模拟） ----------------
{
  const now = Date.now();
  const fake = (id, status, offset) => ({
    id, project_id: null, suite_id: 0, environment_id: 0, status, trigger_type: 'manual', execution_mode: 'smoke',
    total_count: 13, passed_count: 0, failed_count: 0, error_count: 0, blocked_count: 0, skipped_count: 0,
    completed: 0, error_summary: '', started_at: new Date(now + offset).toISOString(), finished_at: null,
    duration_ms: null, project_name: '平台自测（工作台 UI 自检）', project_status: 'active', suite_name: '工作台首页 2.0 冒烟套件', residue: null,
  });
  const { context, page, errors } = await openPage([
    ['**/api/dashboard/summary**', async (route) => {
      const res = await route.fetch();
      const d = await res.json();
      if (d.executions?.anomalies) {
        d.executions.anomalies.web.unresolved = [];
        d.executions.anomalies.api.unresolved = [];
      }
      await route.fulfill({ response: res, json: d });
    }],
    ['**/api/e2e/runs**', async (route) => {
      const res = await route.fetch();
      const data = await res.json();
      const items = [fake(999902, 'preparing', 2000), fake(999901, 'queued', 1000), ...(data.items || [])];
      await route.fulfill({ response: res, json: { ...data, items, total: (data.total || 0) + 2 } });
    }],
  ]);
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.body.innerText.includes('准备中') && document.body.innerText.includes('排队中'), null, { timeout: 15000 });
  await page.waitForTimeout(300);
  const m = await collect(page);
  details['queuedPreparing'] = { execRows: m.execRows, sigBars: m.sigBars, currentTags: m.execCurrentTags, errors };
  await page.screenshot({ path: path.join(OUT, 'state-queued-preparing-1440x900.png') });
  const first = m.execRows[0] || {};
  const second = m.execRows[1] || {};
  check('queued/preparing：preparing 行=准备中 + 共 13 个场景尚未开始', first.text.includes('#999902') && first.text.includes('准备中') && first.text.includes('共 13 个场景，尚未开始'), first.text);
  check('queued/preparing：queued 行=排队中 + 共 13 个场景尚未开始', second.text.includes('#999901') && second.text.includes('排队中') && second.text.includes('共 13 个场景，尚未开始'), second.text);
  check('queued/preparing：不显示英文原文 queued/preparing', !/\bqueued\b|\bpreparing\b/.test(first.text + second.text), `${first.text} | ${second.text}`);
  check('queued/preparing：信号条仍仅终态 8 条（不含运行中）', m.sigBars === 8, String(m.sigBars));
  await context.close();
}

await browser.close();
const passed = results.filter((r) => r.ok).length;
await writeFile(path.join(OUT, 'states-results.json'), JSON.stringify({ generatedAt: new Date().toISOString(), base: BASE, results, details, failures }, null, 2), 'utf8');
console.log(`\n===== 状态模拟 ${passed}/${results.length} PASS =====`);
if (failures.length) {
  console.log('FAILURES:', JSON.stringify(failures, null, 2));
  process.exitCode = 1;
}
