// Synthetic-only user paths. Start the isolated worktree server on 127.0.0.1:8126.
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
if (fs.existsSync(path.join(root, 'backend/.env'))) throw new Error('Use an isolated worktree without .env');
const require = createRequire(path.join(root, 'e2e-runner/package.json'));
const { chromium } = require('playwright');
const base = 'http://127.0.0.1:8126';
const mode = process.argv[2] || 'after';
assert.ok(['before', 'after'].includes(mode));
const output = path.join(root, 'docs/test-reports/review/20261216-stage12');
const seedFile = path.join(root, 'backend/storage/stage2-browser-seed.json');
async function api(url, body) {
  const res = await fetch(base + '/api' + url, body ? {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  } : {});
  assert.ok(res.ok, `${url}: ${res.status}`);
  return res.json();
}
let seed;
if (fs.existsSync(seedFile)) seed = JSON.parse(fs.readFileSync(seedFile));
else {
  const project = await api('/projects', {name: '审计沙箱 A', description: 'Synthetic browser verification'});
  const unassigned = await api('/documents/raw', {name: 'audit-unassigned.txt', raw: 'Synthetic unassigned requirement.'});
  const assigned = await api('/documents/raw', {name: 'audit-assigned.txt', raw: 'Synthetic assigned requirement.', project_id: project.id});
  const suite = await api('/e2e/suites', {name: '审计空业务链', project_id: project.id, scenario_refs: []});
  seed = {project, unassigned, assigned, suite};
  fs.writeFileSync(seedFile, JSON.stringify(seed, null, 2));
}
const browser = await chromium.launch({headless: true});
const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
const errors = [];
page.on('pageerror', error => errors.push(error.message));
const evidence = {mode, browser: browser.version(), checks: {}};
try {
  const unassigned = await api('/documents?project_id=-1');
  await page.goto(base + '/documents?project_id=-1&upload=1');
  await page.waitForSelector('.el-table');
  await page.waitForTimeout(700);
  evidence.checks.unassigned = {apiNames: unassigned.map(x => x.name), url: page.url(),
    visible: await page.getByText('audit-unassigned.txt', {exact: true}).count(),
    uploadDisabled: await page.locator('button').filter({hasText: /^上传文档$/}).isDisabled()};
  await page.screenshot({path: path.join(output, `stage2-${mode}-documents.png`), fullPage: true});
  if (mode === 'after') {
    assert.deepEqual(unassigned.map(x => x.name), ['audit-unassigned.txt']);
    assert.equal(new URL(page.url()).searchParams.get('project_id'), '-1');
    assert.equal(evidence.checks.unassigned.visible, 1);
    assert.equal(evidence.checks.unassigned.uploadDisabled, true);
    await page.reload();
    await page.getByText('audit-unassigned.txt', {exact: true}).waitFor();
    assert.equal(new URL(page.url()).searchParams.get('project_id'), '-1');
    for (const query of ['project_id=0', 'project_id=all', 'projectId=0']) {
      await page.goto(`${base}/documents?${query}&upload=1`);
      await page.getByText('audit-unassigned.txt', {exact: true}).waitFor();
      await page.getByText('audit-assigned.txt', {exact: true}).waitFor();
      assert.equal(await page.locator('button').filter({hasText: /^上传文档$/}).isDisabled(), true);
      assert.equal(new URL(page.url()).searchParams.get('upload'), '1');
    }
    await page.goto(`${base}/documents?project_id=${seed.project.id}`);
    await page.getByText('audit-assigned.txt', {exact: true}).waitFor();
    assert.equal(await page.getByText('audit-unassigned.txt', {exact: true}).count(), 0);
    assert.equal(await page.locator('button').filter({hasText: /^上传文档$/}).isEnabled(), true);
    await page.locator('input[type=file]').setInputFiles({name: 'audit-browser-upload.txt', mimeType: 'text/plain', buffer: Buffer.from('A browser uploaded synthetic requirement.')});
    await page.getByText('audit-browser-upload.txt', {exact: true}).waitFor();
    evidence.checks.upload = 'UI upload visible in selected project';
    const docs = await api(`/documents?project_id=${seed.project.id}`);
    assert.ok(docs.some(x => x.name === 'audit-browser-upload.txt' && x.project_id === seed.project.id));
    evidence.checks.legacyScope = '0/all/projectId=0 preserve all view and upload query';
  }
  await page.goto(base + '/executions?project_id=' + seed.project.id);
  await page.getByRole('button', {name: '开始执行', exact: true}).waitFor();
  evidence.checks.executionScopeWarning = await page.getByText('项目筛选仅影响历史记录和环境列表').count();
  await page.screenshot({path: path.join(output, `stage2-${mode}-execution.png`), fullPage: true});
  if (mode === 'after') assert.equal(evidence.checks.executionScopeWarning, 1);
  await page.goto(base + '/e2e/suites?project_id=' + seed.project.id);
  await page.getByRole('row').filter({hasText: '审计空业务链'}).getByRole('button', {name: '趋势', exact: true}).click();
  await page.locator('.trend-summary .el-statistic__head').first().waitFor();
  evidence.checks.trendTitle = await page.locator('.trend-summary .el-statistic__head').first().innerText();
  await page.waitForTimeout(400); // Drawer transition must finish before capturing evidence.
  await page.screenshot({path: path.join(output, `stage2-${mode}-trend.png`), fullPage: true});
  if (mode === 'after') assert.equal(evidence.checks.trendTitle, '近 0 次通过率');
  if (mode === 'after') {
    // Full API -> background worker -> Node/Chromium -> persisted results -> UI trend.
    // Only a single synthetic read-only scene is approved in this isolated database.
    const stamp = Date.now();
    const environment = await api('/e2e/environments', {name: '审计只读环境', code: `audit-env-${stamp}`,
      base_url: base, project_id: seed.project.id, isolated: true});
    const scenario = await api('/e2e/scenarios', {name: '审计文档可见性', code: `audit-scene-${stamp}`,
      project_id: seed.project.id, steps: [
        {action: 'navigate', url: `/documents?project_id=${seed.project.id}`},
        {action: 'assert_visible', target: {type: 'text', name: 'audit-browser-upload.txt'}},
      ]});
    await api(`/e2e/scenarios/${scenario.id}/approve`, {});
    const suite = await api('/e2e/suites', {name: `审计真实回归-${stamp}`, project_id: seed.project.id,
      scenario_refs: [{scenario_id: scenario.id, version: scenario.current_version || 1}]});
    const created = await api('/e2e/runs', {environment_id: environment.id, suite_id: suite.id});
    let run;
    for (let attempt = 0; attempt < 45; attempt++) {
      run = await api(`/e2e/runs/${created.run_id}`);
      if (!['queued', 'preparing', 'running'].includes(run.status ?? run.run?.status)) break;
      await new Promise(resolve => setTimeout(resolve, 1000));
    }
    evidence.checks.realE2eRun = run;
    assert.equal(run.status ?? run.run?.status, 'passed');
    await page.goto(base + '/e2e/suites?project_id=' + seed.project.id);
    await page.getByRole('row').filter({hasText: `审计真实回归-${stamp}`}).getByRole('button', {name: '趋势', exact: true}).click();
    await page.locator('.trend-summary .el-statistic__head').first().waitFor();
    evidence.checks.nonzeroTrend = await page.locator('.trend-summary').innerText();
    assert.ok(evidence.checks.nonzeroTrend.includes('近 1 次通过率'));
    assert.ok(evidence.checks.nonzeroTrend.includes('100%'));
    await page.waitForTimeout(400);
    await page.screenshot({path: path.join(output, 'stage2-after-real-run.png'), fullPage: true});
  }
  evidence.pageErrors = errors;
  assert.deepEqual(errors, []);
  console.log(JSON.stringify(evidence, null, 2));
} finally {
  fs.writeFileSync(path.join(output, `stage2-browser-${mode}.json`), JSON.stringify(evidence, null, 2));
  await browser.close();
}
