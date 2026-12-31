/**
 * 工作台首页 2.0 冒烟 · 只读落点/对账补充校验（真实浏览器点击，只导航/只读，不落库、不触发写接口）。
 *
 * 覆盖平台只读场景因「服务端写门禁」无法点击的入口与落点（见 smoke-scenarios.md「只读可点击性」）：
 *  - 写词 CTA：待审核 Web 场景（去审核）/ 已通过需求待回溯（去确认）/ 已失效资产待恢复（去恢复）/ 上传文档
 *  - 信号条 / 最近执行行 / 项目最近执行 / 失败格 点击 → 执行报告（平台场景有 aria/文本断言，但点击名含写词）
 *  - 队列「执行/恢复」Tab 筛选（Tab 名含写词）
 *  - 对象级深链精确 URL（suite_id）；未归属 ?project_id=-1 URL 保留、行数、下拉「未归属」选项
 *  - 刷新按钮真实发 GET（刷新最近动态=2 GET / 刷新任务状态 / 刷新操作记录）
 *  - 首页展示数字与 /api/dashboard/summary 对账
 *
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/homepage-smoke-aux-routes.mjs
 * 环境：ATP_BASE_URL（默认 8000）、ATP_SMOKE_AUX_OUT（默认 smoke/aux）
 */
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const BASE = (process.env.ATP_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const OUT = process.env.ATP_SMOKE_AUX_OUT || path.join(ROOT, 'docs/test-reports/review/20261215-homepage-audit/smoke/aux');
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

const summary = await getJson('/api/dashboard/summary');
const projects = await getJson('/api/projects?size=500');
const project = (projects.items || projects).find((p) => p.name === '平台自测（工作台 UI 自检）');
if (!project) throw new Error('未找到项目「平台自测（工作台 UI 自检）」（请先运行 seed-homepage-smoke-suite.py）');
const suites = await getJson(`/api/e2e/suites?project_id=${project.id}&size=200`);
const suite = (suites.items || suites).find((s) => s.name === '工作台首页 2.0 冒烟套件');
if (!suite) throw new Error('未找到套件「工作台首页 2.0 冒烟套件」（请先运行 seed-homepage-smoke-suite.py）');
const suiteId = suite.id;
const anomalies = summary.executions.anomalies;
const webUnresolved = anomalies.web.unresolved || [];
const webCovered = new Set(anomalies.web.covered_failed_ids || []);
const latestFailed = anomalies.web.latest_failed || anomalies.api.latest_failed || null;
const latestPassed = anomalies.web.latest_passed || anomalies.api.latest_passed || null;
const assets = summary.assets;
const clar = summary.clarifications;
const e2e = summary.e2e;

const browser = await chromium.launch({ headless: true, channel: 'chromium' });

async function fresh() {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'zh-CN' });
  const page = await context.newPage();
  const errors = [];
  const requests = [];
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });
  page.on('request', (req) => requests.push(`${req.method()} ${req.url()}`));
  return { context, page, errors, requests };
}
async function home(page) {
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('.focus-badge', { timeout: 20000 });
  await page.waitForSelector('.q-row, .q-empty', { timeout: 15000 });
  await page.waitForFunction(() => !document.body.innerText.includes('正在汇总当前重点') && !document.body.innerText.includes('正在读取最近执行'), null, { timeout: 15000 });
  await page.waitForTimeout(500);
}
async function reportId(page) {
  await page.waitForSelector('.el-drawer', { timeout: 15000 });
  await page.waitForTimeout(600);
  const title = norm(await page.locator('.el-drawer__title').filter({ visible: true }).first().innerText().catch(() => ''));
  return { url: page.url(), title, body: norm(await page.locator('.el-drawer').filter({ visible: true }).first().innerText().catch(() => '')) };
}
const closeDrawer = async (page) => { await page.keyboard.press('Escape'); await page.waitForTimeout(350); };
async function expandQueue(page) {
  const btn = page.getByRole('button', { name: '查看全部待办', exact: true });
  if (await btn.count()) {
    await btn.click();
    await page.waitForFunction(() => (document.querySelector('.q-foot')?.innerText || '').includes('已显示全部'), null, { timeout: 8000 });
    await page.waitForTimeout(250);
  }
}


// ---------------- A. 写词 CTA 落点（只导航、不写） ----------------
{
  const { context, page, errors } = await fresh();
  await home(page);
  // 点击前重取快照，容忍并发业务写入（如队友在沙箱审核资产）导致的数字变化
  const freshSummary = await getJson('/api/dashboard/summary');
  const fAssets = freshSummary.assets;
  const fClar = freshSummary.clarifications;
  const fE2e = freshSummary.e2e;
  // 待审核 Web 场景 → 去审核
  const pending = fE2e.pending_review || 0;
  if (pending > 0) {
    await page.getByRole('button', { name: /^去审核待审核 Web 场景 \d+ 个$/ }).click();
    await page.waitForSelector('.el-table__row', { timeout: 15000 });
    await page.waitForTimeout(500);
    const got = await page.evaluate(() => ({ url: location.pathname + location.search, h1: (document.querySelector('h1.title')?.innerText || '').replace(/\s+/g, ' ').trim(), rows: document.querySelectorAll('.el-table__row').length }));
    details['ctaPendingReview'] = { ...got, pending };
    await page.screenshot({ path: path.join(OUT, 'cta-pending-scenarios.png') });
    check('去审核待审核 Web 场景 → /e2e/scenarios?review_status=draft&project_id=0', got.url === '/e2e/scenarios?review_status=draft&project_id=0' && got.h1 === '测试场景', JSON.stringify(got));
    check('待审核 Web 场景目标页行数 = min(20, pending_review)', got.rows === Math.min(20, pending), `rows=${got.rows} pending=${pending}`);
  } else {
    check('去审核待审核 Web 场景（当前 pending_review=0，跳过点击）', true, 'pending=0');
  }
  // 已通过需求待回溯 → 去核实
  const backtrackReqs = fClar.by_scope_requirements?.on_approved;
  const fBacktrackReqs = backtrackReqs;
  if (typeof backtrackReqs === 'number' && backtrackReqs > 0) {
    await home(page);
    await expandQueue(page);
    await page.getByRole('button', { name: /^去核实已通过需求待回溯 \d+ 条需求$/ }).click();
    await page.waitForSelector('.el-table__row', { timeout: 15000 });
    await page.waitForTimeout(600);
    const got = await page.evaluate(() => ({
      url: location.pathname + location.search,
      h1: (document.querySelector('h1.title')?.innerText || '').replace(/\s+/g, ' ').trim(),
      rows: document.querySelectorAll('.el-table__row').length,
      checked: !![...document.querySelectorAll('.el-checkbox')].find((e) => e.innerText.includes('有开放质疑点') && e.classList.contains('is-checked')),
    }));
    details['ctaBacktrack'] = { ...got, backtrackReqs };
    await page.screenshot({ path: path.join(OUT, 'cta-backtrack.png') });
    check('去核实已通过需求待回溯 → /requirements?review_status=approved&stale=0&clarification_status=open&project_id=0', got.url === '/requirements?review_status=approved&stale=0&clarification_status=open&project_id=0' && got.h1 === 'AI 需求分析', JSON.stringify(got));
    check('回溯目标页行数 = min(20, 存在开放质疑点的已通过需求数) 且「有开放质疑点」勾选', got.rows === Math.min(20, fBacktrackReqs) && got.checked, `rows=${got.rows} reqs=${fBacktrackReqs} checked=${got.checked}`);
  } else {
    check('去确认已通过需求待回溯（当前无 by_scope_requirements.on_approved，跳过）', true, String(backtrackReqs));
  }
  // 已失效资产待恢复 → 去恢复（按数量最多类型）
  const staleEntries = [
    ['requirements', '需求', fAssets.requirements.stale_total, 'AI 需求分析', '/requirements?review_status=all&stale=1&project_id=0'],
    ['testpoints', '测试点', fAssets.testpoints.stale_total, '测试点管理', '/testpoints?review_status=all&stale=1&project_id=0'],
    ['testcases', '用例', fAssets.testcases.stale_total, '测试用例管理', '/testcases?status=all&stale=1&project_id=0'],
  ].filter((e) => e[2] > 0).sort((a, b) => b[2] - a[2] || ['requirements', 'testpoints', 'testcases'].indexOf(a[0]) - ['requirements', 'testpoints', 'testcases'].indexOf(b[0]));
  const staleTotal = staleEntries.reduce((s, e) => s + e[2], 0);
  if (staleTotal > 0) {
    await home(page);
    await expandQueue(page);
    await page.getByRole('button', { name: /^去恢复已失效资产 \d+ 条（默认打开/ }).click();
    await page.waitForSelector('.el-table__row', { timeout: 15000 });
    await page.waitForTimeout(500);
    const got = await page.evaluate(() => ({ url: location.pathname + location.search, h1: (document.querySelector('h1.title')?.innerText || '').replace(/\s+/g, ' ').trim(), rows: document.querySelectorAll('.el-table__row').length }));
    const primary = staleEntries[0];
    details['ctaStale'] = { ...got, primary, staleTotal };
    await page.screenshot({ path: path.join(OUT, 'cta-stale.png') });
    check(`去恢复已失效资产 → 数量最多类型（${primary[1]} ${primary[2]} 条）`, got.url === primary[4] && got.h1 === primary[3], JSON.stringify(got));
    check('去恢复目标页行数 = min(20, 最多类型失效数)', got.rows === Math.min(20, primary[2]), `rows=${got.rows} primary=${primary[2]}`);
  } else {
    check('去恢复已失效资产（当前无失效资产，跳过）', true, '0');
  }
  // 快捷启动「上传文档」按钮真实点击 → /documents?upload=1
  await home(page);
  await page.getByRole('button', { name: '上传文档', exact: true }).click();
  await page.waitForSelector('h1.title', { timeout: 10000 });
  await page.waitForFunction(() => document.querySelector('h1.title')?.innerText === '文档中心', null, { timeout: 10000 });
  const doc = { url: page.url().replace(BASE, ''), h1: norm(await page.locator('h1.title').innerText()), uploadBtn: await page.getByRole('button', { name: '上传文档', exact: true }).count() };
  details['quickUpload'] = doc;
  check('快捷启动「上传文档」→ /documents?upload=1 且出现上传按钮', doc.url === '/documents?upload=1' && doc.uploadBtn >= 1, JSON.stringify(doc));
  check('写词 CTA 段无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- B. 信号条/最近执行/项目最近执行/失败格 点击 → 执行报告 ----------------
{
  const { context, page, errors } = await fresh();
  await home(page);
  // 信号条：按 aria 找到当前/已覆盖/历史/通过各一条（DOM 读取 aria）
  const bars = await page.evaluate(() => [...document.querySelectorAll('.sig-bar')].map((b) => ({ aria: b.getAttribute('aria-label'), cls: b.className })));
  details['signalBars'] = bars;
  const expectedAria = new Map();
  for (const r of webUnresolved) expectedAria.set(`Web 执行 #${r.id} ${r.status === 'error' ? '执行异常' : '执行失败'}，待处理`, 'current');
  for (const b of bars) {
    const m = b.aria.match(/^Web 执行 #(\d+) /);
    if (!m) continue;
    if (expectedAria.has(b.aria)) continue;
    if (b.cls.includes('hist')) expectedAria.set(b.aria, 'covered');
    else if (b.cls.includes('old')) expectedAria.set(b.aria, 'old');
    else if (b.cls.includes('ok')) expectedAria.set(b.aria, 'passed');
    else if (b.cls.includes('fail')) expectedAria.set(b.aria, 'current');
  }
  let testedKinds = new Set();
  for (const b of bars) {
    const kind = expectedAria.get(b.aria);
    if (!kind || testedKinds.has(kind)) continue;
    if (kind === 'passed' && testedKinds.size >= 2) continue;
    testedKinds.add(kind);
    await home(page);
    const loc = page.getByRole('button', { name: b.aria, exact: true });
    if ((await loc.count()) !== 1) { check(`信号条 aria 唯一可点：${b.aria}`, false, `count=${await loc.count()}`); continue; }
    await loc.click();
    const rep = await reportId(page);
    const id = Number((b.aria.match(/#(\d+)/) || [])[1]);
    check(`信号条（${kind}）点击 → 执行报告 #${id}`, rep.url.includes(`/e2e/runs?id=${id}`) && rep.title.includes(`执行报告 #${id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  check('信号条 aria 语义与 anomalies 一致（待处理/后来已通过/后来没通过/通过）', bars.length === 8 && bars.every((b) => expectedAria.has(b.aria)), JSON.stringify(bars.map((b) => b.aria)));

  // 最近执行行：首行（当前未解决或最新） + 已覆盖行（若有）
  await home(page);
  const execRows = await page.evaluate(() => [...document.querySelectorAll('.exec-row')].map((e) => ({ aria: e.getAttribute('aria-label'), text: e.innerText.replace(/\s+/g, ' ').trim() })));
  details['execRows'] = execRows;
  const first = execRows[0];
  await page.locator('.exec-row').first().click();
  let rep = await reportId(page);
  const firstId = Number((first.aria.match(/#(\d+)/) || [])[1]);
  check(`最近执行首行点击 → 执行报告 #${firstId}`, rep.url.includes(`/e2e/runs?id=${firstId}`) && rep.title.includes(`执行报告 #${firstId}`), `${rep.url} | ${rep.title}`);
  await closeDrawer(page);
  const coveredRow = execRows.find((r) => r.aria.includes('后来已通过'));
  const uncoveredRow = execRows.find((r) => r.aria.includes('后来没通过'));
  // 1440 只展示前 4 行（当前 + 最近通过），已覆盖/未覆盖行可能在 5–6 行；切到 1920（6 行）再点，避免把「首屏看不到」误判为缺失
  const needWideForHistory = [coveredRow, uncoveredRow].filter(Boolean).some((r) => execRows.indexOf(r) >= 4);
  if (needWideForHistory) await page.setViewportSize({ width: 1920, height: 1080 });
  if (coveredRow) {
    await home(page);
    await page.getByRole('button', { name: coveredRow.aria, exact: true }).click();
    rep = await reportId(page);
    const id = Number((coveredRow.aria.match(/#(\d+)/) || [])[1]);
    check(`最近执行「后来已通过」行点击 → 执行报告 #${id}`, rep.url.includes(`/e2e/runs?id=${id}`) && rep.title.includes(`执行报告 #${id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  if (uncoveredRow) {
    await home(page);
    await page.getByRole('button', { name: uncoveredRow.aria, exact: true }).click();
    rep = await reportId(page);
    const id = Number((uncoveredRow.aria.match(/#(\d+)/) || [])[1]);
    check(`最近执行「历史未覆盖」行点击 → 执行报告 #${id}`, rep.url.includes(`/e2e/runs?id=${id}`) && rep.title.includes(`执行报告 #${id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  if (needWideForHistory) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await home(page);
  }

  // 项目最近执行点击（选终态项目，避免点中本项目运行中行）
  await home(page);
  const projBtns = await page.evaluate(() => [...document.querySelectorAll('.proj-right')].map((e) => ({ aria: e.getAttribute('aria-label'), cls: e.className, pdot: e.querySelector('.pdot')?.className })));
  details['projLatest'] = projBtns;
  const target = projBtns.find((p) => p.aria && /\bpdot\s+(ok|fail)\b/.test(p.pdot || ''));
  if (target) {
    const id = Number((target.aria.match(/#(\d+)/) || [])[1]);
    await page.getByRole('button', { name: target.aria, exact: true }).click();
    rep = await reportId(page);
    check(`项目最近执行点击 → 执行报告 #${id}`, rep.url.includes(`/e2e/runs?id=${id}`) && rep.title.includes(`执行报告 #${id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  } else {
    check('项目最近执行点击（无终态项目可点，跳过）', true, 'none');
  }

  // 失败数格 → 最近失败记录
  if (latestFailed && latestFailed.kind === 'web') {
    await home(page);
    await page.locator('.pstat.fail').click();
    rep = await reportId(page);
    check(`运行脉搏「失败」格点击 → 最近失败 #${latestFailed.id} 报告`, rep.url.includes(`/e2e/runs?id=${latestFailed.id}`) && rep.title.includes(`执行报告 #${latestFailed.id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  // 最近失败/最近成功胶囊
  if (latestFailed && latestFailed.kind === 'web') {
    await home(page);
    await page.locator('.pulse-recent .rpill.red').click();
    rep = await reportId(page);
    check(`最近失败胶囊点击 → #${latestFailed.id} 报告`, rep.url.includes(`/e2e/runs?id=${latestFailed.id}`) && rep.title.includes(`执行报告 #${latestFailed.id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  if (latestPassed && latestPassed.kind === 'web') {
    await home(page);
    await page.locator('.pulse-recent .rpill.green').click();
    rep = await reportId(page);
    check(`最近成功胶囊点击 → #${latestPassed.id} 报告`, rep.url.includes(`/e2e/runs?id=${latestPassed.id}`) && rep.title.includes(`执行报告 #${latestPassed.id}`), `${rep.url} | ${rep.title}`);
    await closeDrawer(page);
  }
  check('报告点击段无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- C. 队列「执行/恢复」Tab 筛选（Tab 名含写词，平台场景未点击） ----------------
{
  const { context, page, errors } = await fresh();
  await home(page);
  const workTotal = Number(((await page.locator('.queue .card-hint').innerText()).match(/(\d+)\s*项/) || [])[1] || 0);
  const tabs = await page.evaluate(() => [...document.querySelectorAll('.qtab')].map((e) => e.innerText.replace(/\s+/g, ' ').trim()));
  details['qtabs'] = tabs;
  // 执行
  const execTab = tabs.find((t) => t.startsWith('执行 '));
  if (execTab) {
    await page.getByRole('tab', { name: execTab, exact: true }).click();
    await page.waitForFunction(() => document.querySelector('.q-foot')?.innerText.includes('当前筛选：执行'), null, { timeout: 5000 });
    await page.waitForTimeout(200);
    const r = await page.evaluate(() => ({ visible: [...document.querySelectorAll('.q-row')].filter((e) => e.offsetParent !== null).length, foot: document.querySelector('.q-foot')?.innerText.replace(/\s+/g, ' ').trim(), first: document.querySelector('.q-row')?.innerText.replace(/\s+/g, ' ').trim() }));
    check('执行 Tab：仅执行失败 1 行 + 筛选说明', r.visible === 1 && r.foot.includes('当前筛选：执行 · 1 项') && r.first.includes('执行失败'), JSON.stringify(r));
  }
  await page.getByRole('tab', { name: `全部 ${workTotal}`, exact: true }).click().catch(() => {});
  const recoverTab = tabs.find((t) => t.startsWith('恢复/回溯 '));
  if (recoverTab) {
    await page.getByRole('tab', { name: recoverTab, exact: true }).click();
    await page.waitForFunction(() => document.querySelector('.q-foot')?.innerText.includes('当前筛选：恢复'), null, { timeout: 5000 });
    await page.waitForTimeout(200);
    const r = await page.evaluate(() => ({ visible: [...document.querySelectorAll('.q-row')].filter((e) => e.offsetParent !== null).length, foot: document.querySelector('.q-foot')?.innerText.replace(/\s+/g, ' ').trim(), text: [...document.querySelectorAll('.q-row')].filter((e) => e.offsetParent !== null).map((e) => e.innerText.replace(/\s+/g, ' ').trim()) }));
    check('恢复/回溯 Tab：恢复行全部可见 + 筛选说明', r.visible >= 1 && r.foot.includes(`当前筛选：恢复/回溯 · ${r.visible} 项`), JSON.stringify(r));
  }
  check('队列 Tab 段无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- D. 对象深链精确 URL / 未归属 -1 URL/行数/下拉 / 刷新 GET ----------------
{
  const { context, page, errors, requests } = await fresh();
  await home(page);
  // 继续最近处理 → 精确 URL（suite_id）
  await page.getByRole('button', { name: /^继续最近处理：/ }).click();
  await page.waitForSelector('.el-dialog', { timeout: 10000 });
  await page.waitForFunction(() => document.querySelector('.el-dialog')?.innerText.includes('编辑业务链'), null, { timeout: 8000 });
  await page.waitForTimeout(400);
  const deep = { url: page.url().replace(BASE, ''), expected: `/e2e/suites?project_id=0&suite_id=${suiteId}`, name: await page.getByLabel('链名').inputValue().catch(() => '') };
  details['deepLinkResume'] = deep;
  await page.screenshot({ path: path.join(OUT, 'deeplink-suite-dialog.png') });
  check('继续最近处理 → 精确 URL 含 suite_id 且打开编辑弹窗（链名=套件名）', deep.url === deep.expected && deep.name === '工作台首页 2.0 冒烟套件', JSON.stringify(deep));

  // 未归属：URL 保留 -1、行数、下拉「未归属」
  await home(page);
  const unassigned = e2e.unassigned_runs || 0;
  const reqBefore = requests.length;
  await page.getByRole('button', { name: '查看未归属记录', exact: true }).click();
  await page.waitForSelector('.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(800);
  const un = await page.evaluate(() => ({
    url: location.pathname + location.search,
    rows: document.querySelectorAll('.el-table__row').length,
    selectText: document.querySelector('.el-select__selected-item, .el-select__placeholder')?.innerText?.trim() || '',
    selected: [...document.querySelectorAll('.el-select__selected-item')].map((e) => e.innerText.trim()),
  }));
  const unReq = requests.slice(reqBefore).filter((r) => r.includes('/api/e2e/runs?'));
  details['unassigned'] = { ...un, unassigned, req: unReq.slice(0, 3) };
  await page.screenshot({ path: path.join(OUT, 'unassigned-runs.png') });
  check('未归属入口：URL 保留 ?project_id=-1（不归一成首个项目）', un.url === '/e2e/runs?project_id=-1', un.url);
  check('未归属入口：列表行数 = min(20, unassigned_runs)', un.rows === Math.min(20, unassigned), `rows=${un.rows} unassigned=${unassigned}`);
  check('未归属入口：请求携带 project_id=-1 且下拉显示「未归属」', unReq.some((r) => r.includes('project_id=-1')) && un.selected.some((t) => t.includes('未归属')), `${JSON.stringify(unReq.slice(0, 2))} selected=${JSON.stringify(un.selected)}`);

  // 刷新按钮真实 GET：刷新最近动态（2 GET）/ 刷新任务状态 / 刷新操作记录
  await home(page);
  const beforeA = requests.length;
  await page.getByRole('button', { name: '刷新最近动态', exact: true }).click();
  await page.waitForTimeout(1200);
  const refreshA = requests.slice(beforeA).filter((r) => r.includes('/api/e2e/runs') || r.includes('/api/executions'));
  details['refreshExec'] = refreshA;
  check('刷新最近动态 → 真实发 2 个 GET（/api/e2e/runs + /api/executions）', refreshA.some((r) => r.includes('/api/e2e/runs')) && refreshA.some((r) => r.includes('/api/executions')), JSON.stringify(refreshA));

  const beforeB = requests.length;
  await page.getByRole('button', { name: '查看运行中任务详情', exact: true }).click();
  await page.waitForSelector('.jobs-drawer-body', { timeout: 8000 });
  await page.waitForTimeout(500);
  const beforeB2 = requests.length;
  await page.getByRole('button', { name: '刷新任务状态', exact: true }).click();
  await page.waitForTimeout(1200);
  const refreshB = requests.slice(beforeB2).filter((r) => r.includes('/api/jobs'));
  details['refreshJobs'] = refreshB;
  check('刷新任务状态 → 真实发 GET /api/jobs', refreshB.length >= 1, JSON.stringify(refreshB));
  await closeDrawer(page);

  await home(page);
  await page.getByRole('tab', { name: '最近操作', exact: true }).click();
  await page.waitForSelector('.op-row', { timeout: 10000 });
  await page.getByRole('button', { name: '打开全部操作记录', exact: true }).click();
  await page.waitForSelector('.record-row', { timeout: 10000 });
  await page.waitForTimeout(700);
  const beforeC = requests.length;
  await page.getByRole('button', { name: '刷新操作记录', exact: true }).click();
  await page.waitForTimeout(1300);
  const refreshC = requests.slice(beforeC).filter((r) => r.includes('/api/review-records'));
  details['refreshRecords'] = refreshC;
  check('刷新操作记录 → 真实发 GET /api/review-records', refreshC.length >= 1, JSON.stringify(refreshC));
  // 全部记录首行深链（精确 URL）
  const recFirst = norm(await page.locator('.record-row').first().innerText().catch(() => ''));
  await page.locator('.record-row').first().click();
  await page.waitForSelector('.el-dialog', { timeout: 10000 });
  await page.waitForFunction(() => document.querySelector('.el-dialog')?.innerText.includes('编辑业务链'), null, { timeout: 8000 });
  await page.waitForTimeout(400);
  const deepRec = { url: page.url().replace(BASE, ''), expected: `/e2e/suites?project_id=0&suite_id=${suiteId}`, name: await page.getByLabel('链名').inputValue().catch(() => '') };
  details['deepLinkRecord'] = { ...deepRec, firstRow: recFirst };
  check('全部记录首行 → 精确 URL 含 suite_id 且打开编辑弹窗（链名=套件名）', deepRec.url === deepRec.expected && deepRec.name === '工作台首页 2.0 冒烟套件' && recFirst.includes('编辑测试套件'), JSON.stringify(deepRec));
  check('深链/未归属/刷新段无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

// ---------------- E. 首页展示与 summary 对账（当前态） ----------------
{
  const { context, page, errors } = await fresh();
  await home(page);
  const ui = await page.evaluate(() => {
    const t = (s) => (document.querySelector(s)?.innerText || '').replace(/\s+/g, ' ').trim();
    const qa = (s) => [...document.querySelectorAll(s)];
    return {
      badge: t('.focus-badge'), qHint: t('.queue .card-hint'),
      govRow: t('.governance-row'),
      pipeSum: t('.pipe-sum'),
      pulse: t('.pulse'),
      projFirst: t('.proj-row'),
      projFoot: t('.proj-foot'), projNote: t('.proj-note'),
      stations: qa('.station').map((e) => ({ key: e.getAttribute('data-asset-key'), text: e.innerText.replace(/\s+/g, ' ').trim() })),
    };
  });
  const expect = {
    badge: (webUnresolved.length + (anomalies.api.unresolved || []).length) > 0 ? '失败待处理' : null,
    reviewTotal: assets.requirements.needs_review + assets.testpoints.needs_review + assets.testcases.needs_review,
    govOpen: ['general', 'duplicate', 'incomplete', 'inconsistency', 'ambiguity', 'infeasible'].reduce((s, k) => s + (k === 'general' ? clar.general_open || 0 : (clar.by_kind || {})[k] || 0), 0),
    unassigned: e2e.unassigned_runs,
  };
  details['reconcile'] = { ui, expect };
  await page.screenshot({ path: path.join(OUT, 'reconcile-home.png') });
  check('对账：NOW 徽标与 anomalies 待处理失败一致', expect.badge ? ui.badge.includes(expect.badge) : ui.badge.includes('最高优先级') || ui.badge.includes('全部完成'), `${ui.badge}`);
  check('对账：待复核资产总数 = 需求+测试点+用例 待复核', ui.pipeSum.includes(`待复核资产 ${expect.reviewTotal}`), `${ui.pipeSum} vs ${expect.reviewTotal}`);
  check('对账：质疑点总量 = 5 类开放质疑点合计（≠待办数）', ui.govRow.includes(`开放质疑点`) && ui.govRow.includes(`总量 ${expect.govOpen.toLocaleString('en-US')} 条（≠ 待办数）`), `${ui.govRow} vs ${expect.govOpen}`);
  check('对账：未归属说明 = summary.e2e.unassigned_runs', expect.unassigned === 0 ? !ui.projNote.includes('未归属') : ui.projNote.includes(`${expect.unassigned}`), `${ui.projNote} vs ${expect.unassigned}`);
  check('对账：运行脉搏执行次数 = 30 天 web.runs + api.runs', ui.pulse.includes(`${summary.executions.run_level.runs}次`), `ui=${ui.pulse.slice(0, 60)} api=${summary.executions.run_level.runs}`);
  check('对账段无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  await context.close();
}

await browser.close();
const passed = results.filter((r) => r.ok).length;
await writeFile(path.join(OUT, 'aux-results.json'), JSON.stringify({ generatedAt: new Date().toISOString(), base: BASE, suiteId, projectId: project.id, results, details, failures }, null, 2), 'utf8');
console.log(`\n===== 落点/对账补充校验 ${passed}/${results.length} PASS =====`);
if (failures.length) {
  console.log('FAILURES:', JSON.stringify(failures, null, 2));
  process.exitCode = 1;
}
