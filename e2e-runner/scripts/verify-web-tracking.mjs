// Offline Playwright checks. Every request is fulfilled from the build or a fixture.
import assert from 'node:assert/strict';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../../', import.meta.url));
const dist = resolve(root, 'frontend', process.env.ATP_BUILD_OUT_DIR || 'dist');
const output = process.env.ATP_WEB_EVIDENCE_OUTPUT;
if (output) mkdirSync(output, { recursive: true });
process.env.PLAYWRIGHT_BROWSERS_PATH ||= resolve(root, 'e2e-runner/.pw-browsers');
const { chromium } = await import('playwright');
const origin = 'http://web-tracking.test';
const url = id => origin + '/e2e/runs?project_id=3&id=' + id;
const project = { id: 3, name: '订单回归', status: 'active' };
const list = (...items) => ({ items, total: items.length, page: 1, size: 20 });
const scenarios = ['下单后回查', '取消后释放库存'].map((name, i) => ({
  scenario_id: i + 1, name, version: 1, steps: [{ action: 'assert_count', expected: 1 }],
}));
const steps = scenarios.map(({ scenario_id }) => ({
  id: scenario_id, scenario_id, scenario_version: 1, phase: 'main', step_index: 0, round: 0,
  action: 'assert_count', status: 'passed', actual: { operator: 'equals', expected: 1, observed: 1 },
}));

const runs = new Map();
function save(id, status, parent) {
  runs.set(id, {
    id, status, project_id: 3, project_name: project.name, suite_id: 5, environment_id: 6,
    trigger_type: parent ? 'retry' : 'manual', execution_mode: 'smoke',
    config_snapshot: { headless: true, ...(parent && { retry_of_run_id: parent, retry_root_run_id: 39 }) },
    total_count: 2, completed: status === 'running' ? 1 : 2, passed_count: status === 'passed' ? 2 : 1,
    skipped_count: 0, blocked_count: 0, error_count: 0, failed_count: 0, residue: false, evidence_warning: '',
    scenario_snapshot: scenarios,
  });
}
save(39, 'passed');
save(41, 'running', 39);
save(42, 'running', 41);
Object.assign(runs.get(42), { completed: 0, passed_count: 0 });
for (const id of [43, 44, 45, 46, 48, 49]) save(id, 'running');
save(47, 'passed');
Object.assign(runs.get(47), { project_id: 4, project_name: '异项目数据' });

const calls = [], posts = [], errors = [];
const requests = id => calls.filter(c => c.id === id).map(c => c.action);
const held = new Map();
let scopeCase = '';
save(51, 'passed');
save(52, 'passed');
save(53, 'passed');
Object.assign(runs.get(52), { residue: true });
Object.assign(runs.get(53), { residue: false, evidence_warning: '缺少清理记录' });
async function respond(route) {
  const request = route.request();
  const { origin: host, pathname: path, searchParams } = new URL(request.url());
  const json = data => route.fulfill({ json: data });
  if (host !== origin) { errors.push('Unexpected origin ' + host); return route.abort(); }
  if (request.method() === 'POST') posts.push(path);
  if (path === '/e2e/runs') return route.fulfill({ path: resolve(dist, 'index.html') });
  if (/^\/assets\/[\w.-]+$/.test(path)) return route.fulfill({ path: dist + path });
  if (path === '/api/projects') return json(list(project, { ...project, id: 4, name: '物流' }));
  if (path === '/api/e2e/suites/choices' || path === '/api/e2e/environments/choices') {
    assert.equal(searchParams.get('project_id'), '-1');
    assert.equal(searchParams.get('enabled_only'), 'true');
    assert.ok(Number(searchParams.get('size')) <= 20);
  }
  if (path === '/api/e2e/suites/choices') return json(list({ id: 5, project_id: null, name: '订单与库存', enabled: true }));
  if (path === '/api/e2e/environments/choices') return json(list({ id: 6, project_id: null, name: '隔离环境', enabled: true, code: 'qa', base_url: 'http://127.0.0.1:1', isolated: true }));
  if (path === '/api/e2e/runs/preflight') {
    assert.equal(searchParams.get('suite_id'), '5');
    assert.equal(searchParams.get('environment_id'), '6');
    return json({ suite_id: 5, environment_id: 6, project_id: 3, isolated: true, items: [
      { scenario_id: 8, phase: 'main', status: 'ready', name: '订单与库存', version: 1, has_assertion: true },
    ], errors: [], can_run: true, preflight_key: 'a'.repeat(64), active_run_id: null });
  }
  if (path === '/api/e2e/runs/stats') return json({ pending_review: 0, runs_30d: 2, pass_rate_30d: null });
  if (path === '/api/e2e/runs') {
    if (scopeCase === 'missing') return json(list());
    if (scopeCase === 'unassigned') {
      if (request.method() === 'POST') {
        assert.equal(request.postDataJSON().preflight_key, 'a'.repeat(64));
        return json({ run_id: 51, status: 'queued' });
      }
      return json(searchParams.get('project_id') === '-1' ? list() : list(runs.get(51)));
    }
    if (scopeCase === 'pending') return json(list(runs.get(51), runs.get(53)));

    if (searchParams.get('project_id') !== '3') errors.push('Unexpected scope ' + request.url());
    return json(list(runs.get(41))); // All other reports are outside the current page.
  }
  const match = path.match(/^\/api\/e2e\/runs\/(\d+)(?:\/([\w-]+))?$/);
  if (!match) { errors.push(path); return route.abort(); }
  const id = Number(match[1]), action = match[2] || 'detail';
  calls.push({ id, action, at: Date.now() });
  if (action === 'retry-preflight') {
    assert.equal(request.method(), 'GET');
    return json({ run_id:id, suite_id:5, project_id:3, environment_id:6, environment_name:'离线核对',
      environment_recorded:true, target:'http://web-tracking.test', execution_mode:'smoke', headless:true,
      residue:runs.get(id).residue, original_count:2, changes:[], isolated:true, active_run_id:null,
      policy:{continue_on_failure:false,reuse_session:false,flow_overall_timeout_ms:0,
        timeout_ms:3145, navigation_timeout_ms:null, overall_timeout_ms:60000,
        sources:{headless:'original',continue_on_failure:'suite',reuse_session:'default',flow_overall_timeout_ms:'suite',
          timeout_ms:'original',navigation_timeout_ms:'default',overall_timeout_ms:'original'}},
      items:scenarios.map(({name,version,scenario_id}) => ({name,version,scenario_id,phase:'main',status:'ready',has_assertion:true})),
      errors:[], can_run:true, preflight_key:'b'.repeat(64) });
  }
  if (action === 'retry') assert.deepEqual(request.postDataJSON(),{ preflight_key:'b'.repeat(64) });
  if (action === 'retry' && id === 53) return json({ run_id: 51, status: 'queued' });
  if (action === 'retry' && id === 41) return json({ run_id: 42, status: 'queued' });
  if (action === 'cancel' && id === 46) { save(id, 'cancelled'); return json({ run_id: id, cancelled: true }); }
  if (action === 'detail') return json(runs.get(id));
  if (action === 'steps' && id === 48) {
    const failed = { ...steps[1], status: 'failed', actual: { ...steps[1].actual, observed: 0 } };
    return json({ run_id: id, items: [steps[0], failed] });
  }
  if (action === 'steps' || action === 'artifacts') return json({ run_id: id, items: action === 'steps' ? steps.slice(0, runs.get(id).completed) : [] });
  if (action !== 'status') { errors.push(path); return route.abort(); }
  const attempt = requests(id).filter(a => a === 'status').length;
  if ((id === 42 && attempt === 1) || id === 43) return route.abort('internetdisconnected');
  if (id === 44 || id === 45) {
    await new Promise(resolve => held.set(id, resolve));
    save(id, 'passed');
  }
  const run = runs.get(id);
  return json({ run_id: id, status: run.status, progress: { total: 2, completed: run.completed },
    summary: { passed: run.passed_count, failed: 0, error: 0, skipped: 0, blocked: 0,
      cancelled: Number(run.status === 'cancelled'), run_skipped: 0, suite_skipped: 0, residue: false, evidence_warning: '' } });
}

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 940 }, serviceWorkers: 'block' });
page.setDefaultTimeout(9500);
page.on('pageerror', error => errors.push(error.message));
await page.route('**/*', respond);
const drawer = page.locator('.el-drawer:visible');
const button = name => drawer.getByRole('button', { name, exact: true });
const shot = name => output && page.screenshot({ path: resolve(output, name + '.png'), animations: 'disabled' });
const heading = id => drawer.getByText('执行报告 #' + id, { exact: true }).waitFor();
const active = drawer.locator('[aria-label="执行进度"]');
async function passed(id) {
  await heading(id);
  await drawer.getByText(/本次回归通过/).first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get('id'), String(id));
}
async function close() {
  await page.keyboard.press('Escape');
  await drawer.waitFor({ state: 'hidden' });
  assert.equal(new URL(page.url()).searchParams.has('id'), false);
}
try {
  await page.goto(url(41));
  await heading(41);
  await drawer.getByText(/1\s*\/\s*2/).first().waitFor();
  const progress = await active.allTextContents();
  await shot('web-tracking-running');
  const early = requests(41);
  save(41, 'passed', 39);
  await passed(41);
  await shot('web-tracking-finished');
  assert.match(progress.join(''), /已处理\s*1\s*\/\s*2\s*个场景/);
  assert.deepEqual(early, ['detail']);
  assert.deepEqual(requests(41).slice(-3).sort(), ['artifacts', 'detail', 'steps']);
  await close();

  // The filtered list has only #41. Retry #42 must progress independently after a transient outage.
  const search = page.getByRole('textbox', {name: '搜索执行记录'});
  await search.fill('库存');
  await Promise.all([page.waitForResponse(r => new URL(r.url()).searchParams.get('keyword') === '库存'), search.press('Enter')]);
  await page.locator('.web-run-table').getByRole('button', { name: '重跑', exact: true }).click();
  const retryPanel = page.locator('.web-retry-dialog:visible');
  const launch = retryPanel.getByRole('button',{name:'确认重跑',exact:true});
  await retryPanel.getByText(/可执行 2/).waitFor();
  assert.equal(posts.length,0);
  const policy = retryPanel.getByRole('region',{name:'本次执行策略'});
  await policy.getByText(/主体失败后停止/).waitFor();
  await policy.getByText(/整链不限时/).waitFor();
  await policy.getByText(/单场景时限 60 秒/).waitFor();
  await policy.getByText(/操作超时 3145 毫秒/).waitFor();
  assert.equal(await policy.getByText('当前套件',{exact:true}).count(),2);
  assert.doesNotMatch(await policy.innerText(),/复用前置会话/);
  await launch.click();
  await heading(42);
  await active.getByText(/已处理 0 \/ 2 个场景/).waitFor();
  await page.setViewportSize({ width: 390, height: 844 });
  save(42, 'running', 41);
  await active.getByText(/正在重试/).waitFor();
  await active.getByText(/已处理 1 \/ 2 个场景/).waitFor();
  assert.ok(await active.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
  await shot('web-tracking-mobile');
  assert.deepEqual(requests(42), ['detail', 'status', 'status']);
  save(42, 'passed', 41);
  await passed(42);
  const polls = calls.filter(c => c.id === 42 && c.action === 'status');
  assert.equal(polls.length, 3);
  assert.ok(polls[1].at - polls[0].at >= 1200, 'avoid a tight retry loop');
  assert.deepEqual(requests(42).slice(0, 5), ['detail', 'status', 'status', 'status', 'detail']);
  assert.deepEqual(requests(42).slice(5).sort(), ['artifacts', 'steps']);
  await button('最早可追溯 #39').waitFor();
  await page.setViewportSize({ width: 1440, height: 940 });
  await drawer.getByText('无头', { exact: true }).first().waitFor();
  await shot('web-tracking-retry');
  await button('查看原报告 #41').click();
  await passed(41);
  await button('返回重跑 #42').click();
  await passed(42);
  await button('最早可追溯 #39').click();
  await passed(39);
  console.log('Auto-refresh, transient failure, off-page retry and origin OK');

  await page.goto(url(43));
  await button('重新加载报告').waitFor({ timeout: 16000 });
  assert.deepEqual(requests(43), ['detail', 'status', 'status', 'status']);
  assert.doesNotMatch(await drawer.innerText(), /本次回归通过/);
  save(43, 'passed');
  await button('重新加载报告').click();
  await passed(43);

  for (const id of [44, 45]) {
    const status = '/api/e2e/runs/' + id + '/status';
    await Promise.all([page.waitForRequest(origin + status), page.goto(url(id))]);
    if (id === 44) await close();
    else {
      // Simulate a same-page browser history change while the previous status response is pending.
      await page.evaluate(target => {
        history.pushState(history.state, '', target);
        dispatchEvent(new PopStateEvent('popstate', { state: history.state }));
      }, url(39));
      await passed(39);
    }
    held.get(id)();
    await page.waitForLoadState('networkidle');
    assert.deepEqual(requests(id), ['detail', 'status']);
    if (id === 44) assert.equal(await drawer.count(), 0);
    else await passed(39);
  }
  // Only a failure from this exact run and project can be shown after the status transition.
  await page.goto(url(48));
  await active.waitFor();
  save(48, 'failed');
  Object.assign(runs.get(48), { failed_count: 1, residue: true });
  await button('定位到失败步骤').waitFor();
  assert.match(await drawer.locator('.step-focus').innerText(), /预期等于 1 · 实际 0/);
  await shot('web-tracking-failed');
  await button('重跑').click();
  await retryPanel.getByText(/已回查测试数据/).waitFor();
  assert.ok(await launch.isDisabled());
  await retryPanel.locator('.el-checkbox').click();
  assert.ok(await launch.isEnabled());
  await page.keyboard.press('Escape');
  await retryPanel.waitFor({ state: 'hidden' });
  // Even a later success keeps the original failed assertion reachable after reloading.
  save(50, 'passed', 48);
  runs.get(50).config_snapshot.retry_root_run_id = 48;
  await page.goto(url(50));
  await passed(50);
  await button('查看原报告 #48').click();
  await button('定位到失败步骤').waitFor();
  assert.match(await drawer.locator('.step-focus').innerText(), /预期等于 1 · 实际 0/);
  await button('返回重跑 #50').click();
  await passed(50);
  await page.goto(url(49));
  await active.waitFor();
  save(49, 'passed');
  Object.assign(runs.get(49), { project_id: 4, project_name: '异项目数据' });
  await drawer.getByText(/编号不一致/).waitFor();
  assert.deepEqual(requests(49), ['detail', 'status', 'detail']);
  assert.doesNotMatch(await drawer.innerText(), /异项目数据|本次回归通过/);
  await page.goto(url(46));
  await button('取消执行').click();
  await drawer.getByText(/本次执行已取消/).first().waitFor();
  assert.doesNotMatch(await drawer.innerText(), /本次回归通过/);
  await page.goto(url(47));
  await page.waitForLoadState('networkidle');
  assert.deepEqual(requests(47), ['detail']);
  assert.doesNotMatch(await page.locator('body').innerText(), /异项目数据|本次回归通过/);
  assert.deepEqual(posts, ['/api/e2e/runs/41/retry', '/api/e2e/runs/46/cancel']);
  scopeCase = 'missing';
  await page.goto(origin + '/e2e/runs?project_id=999999&id=52');
  await page.waitForLoadState('networkidle');
  assert.equal(await drawer.count(), 0, 'invalid explicit project must not open a report');
  assert.deepEqual(requests(52), []);
  scopeCase = 'pending';
  await page.goto(origin + '/e2e/runs?project_id=3');
  await page.getByRole('button', {name: '本页待核对 1'}).click();
  await page.locator('.web-run-table').getByRole('button', { name: '重跑', exact: true }).click();
  await retryPanel.getByText(/缺少清理记录/).waitFor();
  assert.ok(await launch.isDisabled());
  await retryPanel.locator('.el-checkbox').click();
  await launch.click();
  await passed(51);
  await close();
  await page.getByRole('button', {name: '查看刚提交的报告 #51'}).click();
  await passed(51);
  scopeCase = 'unassigned';
  await page.goto(origin + '/e2e/runs?project_id=-1');
  await page.locator('.web-runs > .toolbar').getByRole('button', { name: '执行套件' }).click();
  const dialog = page.locator('.el-dialog:visible');
  await dialog.getByText('隔离环境', {exact:true}).first().waitFor();
  await dialog.getByRole('button', {name: '执行', exact:true}).click();
  await passed(51);
  assert.equal(new URL(page.url()).searchParams.get('project_id'), '3');
  await page.reload();
  await passed(51);
  assert.deepEqual(posts.slice(2), ['/api/e2e/runs/53/retry', '/api/e2e/runs']);
  assert.deepEqual(errors, []);
  console.log('Manual reconnect, late responses, cancellation and project mismatch OK');
} catch (error) {
  await shot('web-tracking-failure');
  console.error(page.url(), calls, errors, (await drawer.allInnerTexts()).join('').slice(0, 400));
  throw error;
} finally {
  for (const release of held.values()) release();
  await browser.close();
}
