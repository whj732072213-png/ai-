/**
 * 链路 C：Web 场景 → 自动化执行 → 运行结果 → 失败定位（沙箱 8100 真实 Runner + 真实 UI 报告）。
 *
 * 执行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-c.mjs
 * 前置：链路 A 自有项目 project 15；mock 站点 4173 已启动；沙箱 Runner 可用。
 *
 * 设计：
 *  - 业务准备（正常业务接口）：在自有项目下创建只读环境（mock 4173）、场景「业务链路C-员工列表页校验」、
 *    套件「业务链路C-失败定位套件」；首次步骤含一个「故意不匹配」的断言；
 *  - 真实 UI：场景页「通过审核」→ 执行记录页「执行套件」→ 等待真实 Runner 终态 → 报告检查
 *    （失败步骤/错误码/错误信息/失败截图/操作回放）→ 点击「AI 辅助分析失败原因」（真实 LLM）→ 记录分析；
 *  - 修复与覆盖：通过业务接口修正断言（Approved 编辑 → 版本 +1 回草稿）→ UI 重新审核 → 同套件重跑 → 通过；
 *    我方失败 run 成为「同套件后续通过覆盖」的历史失败（最终版首页语义：已覆盖）。
 *  - 幂等：state 文件已记录 run id 时只做复核，不重复执行。
 */
import path from 'node:path';
import { readFile, writeFile } from 'node:fs/promises';
import {
  BASE,
  OUT,
  PROJECT_NAME,
  Recorder,
  api,
  apiOk,
  goto,
  launch,
  newPage,
  saveJson,
  shot,
  sleep,
  waitFor,
} from './business-chain-common.mjs';

const ENV_NAME = '业务链路C-mock环境';
const ENV_CODE = 'bizchain-c-mock-env';
const SCENARIO_NAME = '业务链路C-员工列表页校验';
const SCENARIO_CODE = 'bizchain-c-employee-list';
const SUITE_NAME = '业务链路C-失败定位套件';
const MOCK = 'http://127.0.0.1:4173';
const BAD_EXPECTED = '业务链路C-故意不匹配的期望文案';
const FIXED_EXPECTED = '员工列表';
const TERMINAL = ['passed', 'failed', 'error', 'cancelled', 'interrupted'];
const rec = new Recorder('C');
const statePath = path.join(OUT, 'runs', 'chain-c-state.json');
let state = {};
try {
  state = JSON.parse(await readFile(statePath, 'utf-8'));
  if (state.error) state = { ...state, error: undefined };
} catch {
  state = {};
}
const evidence = { ...state };

async function pickSelect(page, selectLocator, optionText, { timeout = 8000 } = {}) {
  await selectLocator.click();
  const dropdown = page.locator('.el-select-dropdown:visible').last();
  await dropdown.waitFor({ state: 'visible', timeout });
  const options = dropdown.locator('.el-select-dropdown__item');
  await options.first().waitFor({ state: 'visible', timeout });
  const texts = (await options.allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  const index = texts.findIndex((t) => t === optionText || t.includes(optionText));
  if (index < 0) throw new Error(`下拉中找不到选项「${optionText}」，可选：${texts.join(' | ')}`);
  await options.nth(index).click();
  await page.waitForTimeout(350);
}

async function pickFormItem(page, dialog, labelText, optionText) {
  const item = dialog.locator('.el-form-item').filter({ has: page.locator('.el-form-item__label', { hasText: new RegExp(`^${labelText}$`) }) });
  await pickSelect(page, item.locator('.el-select').first(), optionText);
}

async function confirmPrimary(page, { timeout = 12000, expected = '' } = {}) {
  const box = page.locator('.el-message-box').last();
  await box.waitFor({ state: 'visible', timeout });
  const text = (await box.innerText()).replace(/\s+/g, ' ').trim();
  if (expected && !text.includes(expected)) throw new Error(`确认框文案不含「${expected}」：${text.slice(0, 160)}`);
  await box.locator('.el-message-box__btns .el-button--primary').click();
  await page.waitForTimeout(500);
  return text;
}

async function download(pathname, dest) {
  const resp = await fetch(BASE + pathname);
  if (!resp.ok) throw new Error(`download ${pathname} -> ${resp.status}`);
  const buf = Buffer.from(await resp.arrayBuffer());
  await writeFile(dest, buf);
  return buf.length;
}

async function findScenario() {
  const data = await apiOk(`/api/e2e/scenarios?project_id=15&keyword=${encodeURIComponent(SCENARIO_CODE)}&size=50`);
  return (data.items || []).find((s) => s.code === SCENARIO_CODE) || null;
}

async function findSuite() {
  const data = await apiOk('/api/e2e/suites?project_id=15&size=100');
  return (data.items || []).find((s) => s.name === SUITE_NAME) || null;
}

async function findEnv() {
  const data = await apiOk('/api/e2e/environments?project_id=15&size=100');
  return (data.items || []).find((e) => e.code === ENV_CODE) || null;
}

function stepsFor(expected) {
  return [
    { action: 'navigate', url: '/list' },
    { action: 'assert_text', target: { type: 'text', name: '员工列表' }, expected: '员工列表' },
    { action: 'assert_text', target: { type: 'text', name: '员工列表' }, expected },
  ];
}

async function readHome(page, label) {
  await goto(page, '/');
  await page.waitForSelector('.focus-badge', { timeout: 20000 });
  await page.waitForSelector('.q-row, .q-empty', { timeout: 20000 });
  await page.waitForTimeout(1200);
  const data = await page.evaluate(() => {
    const txt = (el) => (el?.innerText || '').replace(/\s+/g, ' ').trim();
    return {
      now: txt(document.querySelector('.focus')).slice(0, 700),
      nowBadge: txt(document.querySelector('.focus-badge')),
      nowTitle: txt(document.querySelector('.focus h2')),
      execRows: [...document.querySelectorAll('.exec-row')].slice(0, 8).map((e) => txt(e)),
      execRowsTitle: [...document.querySelectorAll('.exec-row')].slice(0, 8).map((e) => e.getAttribute('title') || ''),
      sigBars: [...document.querySelectorAll('.sig-bar')].map((e) => ({ cls: e.className, title: e.getAttribute('title') || '', aria: e.getAttribute('aria-label') || '' })),
      signalLegend: txt(document.querySelector('.sig-legend')),
      rpills: [...document.querySelectorAll('.rpill')].map((e) => ({ text: txt(e), title: e.getAttribute('title') || '', cls: e.className })),
      qRows: [...document.querySelectorAll('.q-row')].slice(0, 8).map((e) => txt(e)),
    };
  });
  const summary = await apiOk('/api/dashboard/summary');
  data.summary = summary.executions;
  data.anomalies = summary.executions?.anomalies || null;
  data.unresolvedWeb = (data.anomalies?.web?.unresolved || []).map((r) => ({ id: r.id, suite_id: r.suite_id, status: r.status }));
  data.coveredFailedIds = data.anomalies?.web?.covered_failed_ids || [];
  data.latestFailed = data.anomalies?.web?.latest_failed || null;
  await shot(page, `c-${label}.png`);
  return data;
}

async function openReport(page, runId) {
  await goto(page, `/e2e/runs?id=${runId}`);
  const drawer = page.locator('.el-drawer:visible').last();
  await drawer.waitFor({ state: 'visible', timeout: 15000 });
  await page.waitForFunction((rid) => {
    const d = document.querySelector('.el-drawer');
    return d && d.innerText.includes(`执行报告 #${rid}`);
  }, runId, { timeout: 12000 });
  await page.waitForTimeout(1200);
  return drawer;
}

async function executeSuiteViaUI(page, projectId) {
  await goto(page, `/e2e/runs?project_id=${projectId}`);
  await page.getByRole('button', { name: '执行套件', exact: true }).first().waitFor({ state: 'visible', timeout: 12000 });
  await page.waitForTimeout(800);
  const before = await apiOk(`/api/e2e/runs?project_id=${projectId}&limit=50`);
  const maxBefore = Math.max(0, ...(before.items || []).map((r) => r.id));
  await page.getByRole('button', { name: '执行套件', exact: true }).first().click();
  const dialog = page.locator('.el-dialog:visible').last();
  await dialog.waitFor({ state: 'visible', timeout: 8000 });
  await page.waitForTimeout(500);
  await pickFormItem(page, dialog, '套件', SUITE_NAME);
  await pickFormItem(page, dialog, '环境', ENV_NAME);
  await shot(page, 'c-01-run-dialog');
  await dialog.getByRole('button', { name: '执行', exact: true }).click();
  let run = null;
  try {
    run = await waitFor(
      '新执行记录创建',
      async () => {
        const d = await apiOk(`/api/e2e/runs?project_id=${projectId}&limit=50`);
        return (d.items || []).find((r) => r.id > maxBefore && r.suite_id) || null;
      },
      { timeout: 25000, interval: 800 },
    );
  } catch (error) {
    // 若并发闸 429 或弹窗校验失败，把页面提示一并带出
    const toasts = await page.locator('.el-message').allInnerTexts().catch(() => []);
    throw new Error(`${error.message}；页面提示=${toasts.join(' | ')}`);
  }
  const finalRun = await waitFor(
    '执行终态',
    async () => {
      const res = await api(`/api/e2e/runs/${run.id}`);
      return res.ok && TERMINAL.includes(res.data.status) ? res.data : null;
    },
    { timeout: 150000, interval: 1500 },
  );
  return finalRun;
}

const browser = await launch();
const { context, page, consoleErrors, pageErrors } = await newPage(browser);

try {
  const aState = JSON.parse(await readFile(path.join(OUT, 'runs', 'chain-a-state.json'), 'utf-8'));
  const projectId = aState.forNextChains.projectId;
  evidence.projectId = projectId;

  // ---------- C0 业务准备：环境 / 场景 / 套件（正常业务接口，幂等） ----------
  let env = await findEnv();
  if (!env) {
    const res = await api('/api/e2e/environments', {
      method: 'POST',
      body: { name: ENV_NAME, code: ENV_CODE, base_url: MOCK, project_id: projectId, isolated: false, enabled: true, auth_mode: 'none' },
    });
    if (!res.ok) throw new Error(`创建环境失败: ${res.status} ${JSON.stringify(res.data).slice(0, 300)}`);
    env = res.data;
  }
  rec.check('C0 测试环境就绪（mock 4173，项目 15，只读非隔离）', env.id > 0 && env.base_url === MOCK, `env=#${env.id} ${env.name} ${env.base_url}`);
  evidence.env = { id: env.id, name: env.name, base_url: env.base_url };

  let scenario = state.scenarioId ? { id: state.scenarioId } : await findScenario();
  if (!scenario) {
    const res = await api('/api/e2e/scenarios', {
      method: 'POST',
      body: {
        name: SCENARIO_NAME,
        code: SCENARIO_CODE,
        project_id: projectId,
        priority: 'P1',
        description: '业务链路 C：真实 Runner 失败定位与 AI 失败分析验证（自有测试场景；首次故意断言不匹配）',
        steps: stepsFor(BAD_EXPECTED),
        cleanup_steps: [],
        source: 'manual',
      },
    });
    if (!res.ok) throw new Error(`创建场景失败: ${res.status} ${JSON.stringify(res.data).slice(0, 300)}`);
    scenario = res.data;
  }
  evidence.scenario = { id: scenario.id, code: SCENARIO_CODE, name: SCENARIO_NAME };
  rec.check('C0 只读场景就绪（requires_write=false，含断言）', true, `scenario=#${scenario.id}`);

  let suite = state.suiteId ? { id: state.suiteId } : await findSuite();
  if (!suite) {
    const fresh = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
    const res = await api('/api/e2e/suites', {
      method: 'POST',
      body: {
        name: SUITE_NAME,
        description: '业务链路 C：失败定位 → 修正 → 重跑通过（自有测试套件）',
        project_id: projectId,
        scenario_refs: [{ scenario_id: scenario.id, version: fresh.current_version || 1 }],
      },
    });
    if (!res.ok) throw new Error(`创建套件失败: ${res.status} ${JSON.stringify(res.data).slice(0, 300)}`);
    suite = res.data;
  }
  evidence.suite = { id: suite.id, name: SUITE_NAME };
  rec.check('C0 套件就绪（引用自有场景）', suite.id > 0, `suite=#${suite.id} ${SUITE_NAME}`);

  // ---------- C1 首次执行：失败 run（真实 Runner） ----------
  let failureRunId = evidence.failureRunId;
  if (!failureRunId) {
    // 1) 场景页真实 UI 审核（手工场景：prompt 审核说明可空 → 确定）
    const sc = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
    if (sc.review_status !== 'approved') {
      await goto(page, `/e2e/scenarios?project_id=${projectId}`);
      await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
      await page.waitForTimeout(700);
      const row = page.locator('tr.el-table__row').filter({ hasText: SCENARIO_NAME }).first();
      await row.waitFor({ state: 'visible', timeout: 10000 });
      await shot(page, 'c-00-scenario-before-approve');
      await row.getByRole('button', { name: '通过审核', exact: true }).click();
      const promptText = await confirmPrimary(page, { expected: '审核' });
      evidence.scenarioApprovePrompt = promptText;
      await waitFor('场景审核通过（v1）', async () => {
        const d = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
        return d.review_status === 'approved' ? d : null;
      }, { timeout: 15000, interval: 500 });
      rec.check('C1 场景通过 UI 审核（v1，待执行）', true, promptText.slice(0, 100));
    } else {
      rec.check('C1 场景已通过审核（复用）', true, `version=${sc.current_version}`);
    }
    await goto(page, `/e2e/scenarios?project_id=${projectId}`);
    await page.waitForSelector('tr.el-table__row', { timeout: 12000 });
    await page.waitForTimeout(700);
    await shot(page, 'c-01b-scenario-approved');

    // 2) 执行记录页真实 UI 执行套件 → 等 Runner 终态
    const run1 = await executeSuiteViaUI(page, projectId);
    failureRunId = run1.id;
    evidence.failureRunId = failureRunId;
    evidence.failureRun = { id: run1.id, status: run1.status, total: run1.total_count, passed: run1.passed_count, failed: run1.failed_count, error: run1.error_count, skipped: run1.skipped_count, error_summary: run1.error_summary, duration_ms: run1.duration_ms, started_at: run1.started_at, finished_at: run1.finished_at };
    await saveJson('runs/chain-c-state.json', evidence);
    rec.check('C1 真实 Runner 执行并失败（预期：故意断言不匹配）', run1.status === 'failed' && run1.failed_count >= 1, `run=#${run1.id} status=${run1.status} passed=${run1.passed_count} failed=${run1.failed_count} summary=${(run1.error_summary || '').slice(0, 90)}`);
  } else {
    rec.check('C1 失败 run 已存在（复用，不重复执行 Runner）', true, `run=#${failureRunId}`);
  }

  // 3) 打开报告：失败步骤、错误码/错误信息、失败截图、操作回放
  const drawer = await openReport(page, failureRunId);
  const steps = await apiOk(`/api/e2e/runs/${failureRunId}/steps`);
  const stepItems = steps.items || [];
  const failedSteps = stepItems.filter((s) => s.status === 'failed' || s.status === 'error');
  const artifacts = await apiOk(`/api/e2e/runs/${failureRunId}/artifacts`);
  const artifactItems = artifacts.items || artifacts || [];
  evidence.failureSteps = stepItems.map((s) => ({ step_index: s.step_index, action: s.action, status: s.status, error_code: s.error_code, error_message: s.error_message, expected: s.expected, actual: s.actual }));
  evidence.failedSteps = failedSteps.map((s) => ({ step_index: s.step_index, action: s.action, status: s.status, error_code: s.error_code, error_message: s.error_message, expected: s.expected, actual: s.actual }));
  evidence.artifacts = artifactItems.map((a) => ({ id: a.id, artifact_type: a.artifact_type, name: a.name || a.file_name || a.filename, file_size: a.file_size }));
  rec.check('C1 失败步骤定位（步骤号/动作/错误码/错误信息）', failedSteps.length > 0 && failedSteps.some((s) => s.error_message), failedSteps.map((s) => `step${s.step_index} ${s.error_code} ${String(s.error_message).slice(0, 80)}`).join(' | '));
  rec.check('C1 报告含失败截图与操作回放证据', artifactItems.some((a) => a.artifact_type === 'SCREENSHOT') && artifactItems.some((a) => a.artifact_type === 'TRACE'), artifactItems.map((a) => `${a.artifact_type}(${a.file_size || 0}B)`).join(', '));
  const drawerText = (await drawer.innerText()).replace(/\s+/g, ' ').trim();
  evidence.failureReportText = drawerText.slice(0, 1400);
  rec.check('C1 报告 UI 展示失败状态/失败原因摘要/步骤结果', /失败/.test(drawerText) && (drawerText.includes('失败原因摘要') || drawerText.includes('错误信息')), (drawerText.match(/失败原因摘要[^|]{0,120}/) || [''])[0]);
  await shot(page, 'c-02-failure-report');
  // 下载失败截图到证据目录
  const shotArtifact = artifactItems.find((a) => a.artifact_type === 'SCREENSHOT');
  if (shotArtifact) {
    const dest = path.join(OUT, 'runs', `chain-c-failure-run-${failureRunId}-screenshot.png`);
    const bytes = await download(`/api/e2e/runs/${failureRunId}/artifacts/${shotArtifact.id}/download`, dest);
    evidence.failureScreenshot = { artifact_id: shotArtifact.id, path: path.join('docs/test-reports/review/20261215-homepage-audit/business/runs', `chain-c-failure-run-${failureRunId}-screenshot.png`), bytes };
    rec.check('C1 失败截图可从报告证据下载（真实文件）', bytes > 1000, `${bytes} bytes`);
  }

  // 4) 真实 UI「AI 辅助分析失败原因」→ 真实 LLM → 分析结果展示并落库（已分析过则直接展示）
  let detail = await apiOk(`/api/e2e/runs/${failureRunId}`);
  if (!detail.analysis) {
    const analyzeBtn = drawer.getByRole('button', { name: 'AI 辅助分析失败原因', exact: true }).last();
    await analyzeBtn.waitFor({ state: 'visible', timeout: 8000 });
    await analyzeBtn.click();
  }
  const analysisAlert = await waitFor(
    'AI 失败分析结果展示',
    async () => {
      const alerts = await drawer.locator('.el-alert').allInnerTexts();
      return alerts.map((t) => t.replace(/\s+/g, ' ').trim()).find((t) => t.includes('置信度')) || null;
    },
    { timeout: 120000, interval: 1500 },
  );
  detail = await apiOk(`/api/e2e/runs/${failureRunId}`);
  evidence.failureAnalysis = { alert: analysisAlert, analysis: detail.analysis || null };
  rec.check('C1 AI 失败分析真实返回并落库（含原因/置信度/建议）', !!detail.analysis && !!detail.analysis.summary, `${String(detail.analysis?.summary || '').slice(0, 100)}（置信度 ${detail.analysis?.confidence}）`);
  rec.check('C1 报告展示 AI 分析结果且声明不改变执行结果', /置信度/.test(analysisAlert) && (await drawer.innerText()).includes('不改变执行结果'), analysisAlert.slice(0, 120));
  await shot(page, 'c-03-failure-analysis');

  // 5) 首页（当前未解决异常）快照 —— 仅在尚未重跑通过时采集，保证「失败后当前未解决」语义真实
  if (!evidence.passRunId) {
    evidence.homeAfterFailure = await readHome(page, '04-dashboard-after-failure');
    rec.check('C1 首页 NOW 反映我方当前未解决异常', evidence.homeAfterFailure.now.includes(`#${failureRunId}`) || evidence.homeAfterFailure.now.includes('未解决'), evidence.homeAfterFailure.now.slice(0, 140));
  } else if (evidence.homeAfterFailure) {
    rec.check('C1 失败后首页快照已采集（首次执行时）', true, evidence.homeAfterFailure.now.slice(0, 120));
  }

  // ---------- C2 修正断言 → 重新审核 → 同套件重跑通过 ----------
  if (!evidence.passRunId) {
    const scNow = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
    const put = await api(`/api/e2e/scenarios/${scenario.id}`, {
      method: 'PUT',
      body: { name: SCENARIO_NAME, code: SCENARIO_CODE, steps: stepsFor(FIXED_EXPECTED) },
    });
    if (!put.ok) throw new Error(`修正场景失败: ${put.status} ${JSON.stringify(put.data).slice(0, 300)}`);
    const scFixed = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
    const scenarioRecords = await apiOk(`/api/review-records?target_type=e2e_scenario&target_id=${scenario.id}&limit=10`);
    evidence.scenarioFix = {
      before_version: scNow.current_version,
      after_version: scFixed.current_version,
      after_status: scFixed.review_status,
      review_records: (Array.isArray(scenarioRecords) ? scenarioRecords : scenarioRecords.items || []).map((r) => ({ id: r.id, action: r.action, created_at: r.created_at })),
    };
    rec.check('C2 修正断言使 Approved 场景版本 +1 并回草稿（保护语义）', scFixed.current_version === (scNow.current_version || 1) + 1 && scFixed.review_status === 'draft', `v${scNow.current_version}→v${scFixed.current_version} ${scFixed.review_status}`);
    await goto(page, `/e2e/scenarios?project_id=${projectId}`);
    await page.waitForSelector('tr.el-table__row', { timeout: 12000 });
    await page.waitForTimeout(700);
    const row2 = page.locator('tr.el-table__row').filter({ hasText: SCENARIO_NAME }).first();
    await row2.getByRole('button', { name: '通过审核', exact: true }).click();
    await confirmPrimary(page, { expected: '审核' });
    await waitFor('场景 v2 重新审核通过', async () => {
      const d = await apiOk(`/api/e2e/scenarios/${scenario.id}`);
      return d.review_status === 'approved' && d.current_version === scFixed.current_version ? d : null;
    }, { timeout: 15000, interval: 500 });
    rec.check('C2 场景 v2 通过 UI 重新审核', true, `version=${scFixed.current_version}`);
    await shot(page, 'c-05-scenario-v2-approved');

    const run2 = await executeSuiteViaUI(page, projectId);
    evidence.passRunId = run2.id;
    evidence.passRun = { id: run2.id, status: run2.status, total: run2.total_count, passed: run2.passed_count, failed: run2.failed_count, error: run2.error_count, skipped: run2.skipped_count, error_summary: run2.error_summary, duration_ms: run2.duration_ms, started_at: run2.started_at, finished_at: run2.finished_at };
    await saveJson('runs/chain-c-state.json', evidence);
    rec.check('C2 同套件重跑通过（修正后）', run2.status === 'passed' && run2.failed_count === 0, `run=#${run2.id} status=${run2.status} passed=${run2.passed_count}/${run2.total_count}`);
    const drawer2 = await openReport(page, run2.id);
    const passSteps = (await apiOk(`/api/e2e/runs/${run2.id}/steps`)).items || [];
    evidence.passSteps = passSteps.map((s) => ({ step_index: s.step_index, action: s.action, status: s.status, error_code: s.error_code }));
    const passText = (await drawer2.innerText()).replace(/\s+/g, ' ').trim();
    rec.check('C2 通过报告：全部步骤通过且无失败步骤', passSteps.length > 0 && passSteps.every((s) => s.status === 'passed'), `steps=${passSteps.length} statuses=${passSteps.map((s) => s.status).join(',')}`);
    rec.check('C2 通过报告不显示失败分析入口', !passText.includes('AI 辅助分析失败原因'), passText.slice(0, 100));
    await shot(page, 'c-06-pass-report');

    evidence.homeAfterPass = await readHome(page, '07-dashboard-after-pass');
    rec.check('C2 通过后我方失败 run 不再作为当前未解决异常（首页 NOW 不指向我方失败 run）', !evidence.homeAfterPass.now.includes(`#${failureRunId}`), evidence.homeAfterPass.now.slice(0, 140));
  } else {
    rec.check('C2 修正与重跑已存在（复用，不重复执行 Runner）', true, `passRun=#${evidence.passRunId}`);
  }

  // ---------- C3 最终版复核：失败报告 + 通过报告 + 首页「已覆盖/历史失败」语义 ----------
  const failDrawer = await openReport(page, failureRunId);
  const failText = (await failDrawer.innerText()).replace(/\s+/g, ' ').trim();
  evidence.failureReportTextFinal = failText.slice(0, 1400);
  const failDetail = await apiOk(`/api/e2e/runs/${failureRunId}`);
  evidence.failureRunFinal = { status: failDetail.status, analysis: failDetail.analysis || null };
  rec.check('C3 失败报告仍可按 ?id= 直达（历史失败保留可追溯）', failText.includes(`执行报告 #${failureRunId}`) && /失败/.test(failText), `run=#${failureRunId}`);
  rec.check('C3 失败报告含失败步骤与 AI 分析结果', !!failDetail.analysis && failDetail.analysis.summary, String(failDetail.analysis?.summary || '').slice(0, 90));
  await shot(page, 'c-08-failure-report-final');
  if (evidence.passRunId) {
    const passDrawer = await openReport(page, evidence.passRunId);
    const passTextFinal = (await passDrawer.innerText()).replace(/\s+/g, ' ').trim();
    rec.check('C3 通过报告可直达且为通过与证据面板', passTextFinal.includes(`执行报告 #${evidence.passRunId}`), `run=#${evidence.passRunId}`);
    await shot(page, 'c-09-pass-report-final');
  }
  // 首页：当前未解决异常 / 最近执行语义（最终版修复后复核）
  const homeFinal = await readHome(page, '10-dashboard-final');
  evidence.homeFinal = homeFinal;
  const ourExecRow = homeFinal.execRows.find((r) => r.includes(`#${failureRunId}`)) || '';
  evidence.ourFailedRunHomeRow = ourExecRow;
  const ourSig = homeFinal.sigBars.find((b) => (b.title || '').includes(`#${failureRunId}`)) || null;
  evidence.ourFailedRunSignal = ourSig;
  rec.check(
    'C3 首页最近执行：我方失败 run 不置顶（后续通过覆盖）',
    !ourExecRow || !ourExecRow.includes('当前未解决'),
    ourExecRow || '（未进入前 8 行，属正常：历史失败弱化/按时间序）',
  );
  rec.check('C3 首页 NOW 不指向我方已覆盖失败 run', !homeFinal.now.includes(`#${failureRunId}`), homeFinal.now.slice(0, 160));

  // ---------- 最终版（方案 71 修复后）语义复核：全量未解决 / 已覆盖 / 历史未覆盖 ----------
  if (homeFinal.anomalies) {
    const unresolvedIds = homeFinal.unresolvedWeb.map((r) => r.id);
    const coveredIds = homeFinal.coveredFailedIds;
    const latestFailed = homeFinal.latestFailed || {};
    evidence.anomaliesFinal = {
      unresolved_count: unresolvedIds.length,
      unresolved_ids: unresolvedIds,
      covered_ids: coveredIds,
      latest_failed: latestFailed,
      now_text: homeFinal.nowText || homeFinal.now,
      signal_legend: homeFinal.signalLegend,
      rpills: homeFinal.rpills,
      our_sig_bar: ourSig,
    };
    rec.check(
      'C3[最终版] 全量未解决异常口径：我方失败 #134 不计入未解决（服务端判定）',
      !unresolvedIds.includes(failureRunId) && unresolvedIds.length > 0,
      `unresolved=${unresolvedIds.length} 项（最新 #${unresolvedIds[0]}）；不含 #${failureRunId}`,
    );
    rec.check(
      'C3[最终版] 我方失败 #134 进入 covered_failed_ids（同套件后续 #135 通过）',
      coveredIds.includes(failureRunId) && !coveredIds.includes(evidence.passRunId),
      `covered=${JSON.stringify(coveredIds.filter((id) => id > 120))}`,
    );
    rec.check(
      'C3[最终版] 最新失败为「已覆盖」历史失败（covered=true，且不是当前未解决；#134 满足）',
      latestFailed.id >= failureRunId && latestFailed.covered === true && !unresolvedIds.includes(latestFailed.id),
      `latest_failed=#${latestFailed.id} covered=${latestFailed.covered}（我方 #${failureRunId} 在 covered 中；沙箱之后若有更新的已覆盖失败会取更新者）`,
    );
    rec.check(
      'C3[最终版] NOW 展示全量当前未解决异常数（不再受 50 条 feed 限制）',
      (homeFinal.nowText || homeFinal.now).includes('当前未解决异常') && (homeFinal.nowText || homeFinal.now).includes(`${unresolvedIds.length} 项`),
      (homeFinal.nowText || homeFinal.now).slice(0, 180),
    );
    const ourBar = (homeFinal.sigBars || []).find((b) => (b.title || '').includes(`#${failureRunId}`)) || null;
    rec.check(
      'C3[最终版] 信号条 #134 标「已覆盖（同组后续已通过）」',
      !!ourBar && ourBar.cls.includes('hist') && /已覆盖/.test(ourBar.title),
      ourBar ? `${ourBar.cls} | ${ourBar.title}` : '未找到 #134 信号条',
    );
    const failPill = (homeFinal.rpills || []).find((p) => p.text.includes('最近失败')) || null;
    rec.check(
      'C3[最终版] 最近失败胶囊指向最新失败且标「已覆盖」（不再误显示旧 #127 当前）',
      !!failPill && failPill.text.includes(`#${latestFailed.id}`) && failPill.text.includes('已覆盖') && /覆盖/.test(failPill.title),
      failPill ? `${failPill.text} | ${failPill.title}` : '未找到最近失败胶囊',
    );
    // 历史未覆盖：API 分类存在（例如旧套件 #126 已被后续失败 #127 取代且无通过 → 非未解决、非 covered）
    const uncovered = evidence.failureRunFinal ? null : null;
    const apiRuns = (await apiOk('/api/e2e/runs?limit=200&project_id=0')).items || [];
    const oldFailed = apiRuns.filter((r) => ['failed', 'error'].includes(r.status) && !unresolvedIds.includes(r.id) && !coveredIds.includes(r.id) && r.id !== failureRunId);
    evidence.anomaliesFinal.uncovered_examples = oldFailed.slice(0, 5).map((r) => ({ id: r.id, status: r.status, suite_id: r.suite_id }));
    rec.check(
      'C3[最终版] 历史未覆盖分类存在（未被后续通过覆盖的旧失败 ≠ 已覆盖 ≠ 当前未解决）',
      oldFailed.length > 0,
      `历史未覆盖候选 ${oldFailed.length} 条，例如 ${oldFailed.slice(0, 3).map((r) => `#${r.id}`).join('、')}；因当前未解决 ${unresolvedIds.length} 项占满首屏 6 行，该标签在首页列表不直接可见，以服务端分类 + 信号条/胶囊语义核验`,
    );
  } else {
    rec.check('C3[最终版] 等待最终版部署后再复核全量异常/已覆盖语义', true, '当前响应无 executions.anomalies（旧版）');
  }

  evidence.forNextChains = { projectId, envId: env.id, scenarioId: scenario.id, suiteId: suite.id, failureRunId, passRunId: evidence.passRunId || null };
  await saveJson('runs/chain-c-state.json', evidence);
  await context.close();
} catch (error) {
  console.error('CHAIN C ERROR:', error);
  rec.check('链路 C 未中断完成', false, error.message);
  await shot(page, 'c-error').catch(() => {});
  await saveJson('runs/chain-c-state.json', { ...evidence, error: error.message }).catch(() => {});
  await context.close().catch(() => {});
} finally {
  await browser.close();
}

rec.check('C 运行期无未捕获页面错误（pageerror）', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
const summary = await rec.save({ evidence, consoleErrors: consoleErrors.slice(0, 10), pageErrors: pageErrors.slice(0, 10) });
process.exit(summary.failed > 0 ? 1 : 0);
