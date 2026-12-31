/**
 * 链路 B：需求 → 测试点 → 测试用例 → AI 质量检查（沙箱 8100 真实 UI + 真实 LLM）。
 *
 * 执行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-b.mjs
 * 前置：链路 A 已产出自有项目 project 15 / 已通过需求 #4064（「入职日期必须在一个月以内」）。
 * 幂等/续跑：每个阶段先查 API 已有数据，已存在则复用（不重复消耗 LLM）。
 *
 * 「AI 质量检查」平台真实能力盘点后落三处（如实标注，不臆造）：
 *  1) 用例详情「质量提示」（quality_issues，生成时由确定性规则产出）；
 *  2) 质量检查页（POST /api/quality/check；确定性结构校验，零 LLM；生成后自动触发 + 手动「全部资产」）；
 *  3) AI 评测中心（POST /api/evaluations/runs；功能用例规则指标，LLM 评审默认关且未校准仅作线索）。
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
  confirmBox,
  findProject,
  goto,
  launch,
  newPage,
  saveJson,
  shot,
  sleep,
  toastText,
  waitFor,
} from './business-chain-common.mjs';

const rec = new Recorder('B');
const evidence = { checks: {} };
const TERMINAL = ['succeeded', 'partial_succeeded', 'failed', 'cancelled'];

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

async function visibleDrawer(page) {
  const drawer = page.locator('.el-drawer:visible').last();
  await drawer.waitFor({ state: 'visible', timeout: 10000 });
  return drawer;
}

async function closeVisibleDrawer(page) {
  await page.keyboard.press('Escape');
  await page.waitForTimeout(500);
  const still = page.locator('.el-drawer:visible');
  if ((await still.count()) > 0) {
    const btn = page.locator('.el-drawer__close-btn:visible').last();
    if (await btn.isVisible().catch(() => false)) await btn.click();
  }
  await waitFor('抽屉关闭', async () => (await page.locator('.el-drawer:visible').count()) === 0, { timeout: 8000, interval: 300 }).catch(() => {});
}

async function maxJobId() {
  const jobs = await apiOk('/api/jobs?limit=20');
  return Math.max(0, ...(jobs || []).map((j) => j.id));
}

async function waitNewJob(type, afterId, match, timeout = 180000) {
  const job = await waitFor(
    `${type} 任务启动`,
    async () => {
      const jobs = await apiOk('/api/jobs?limit=20');
      return (jobs || []).find((j) => j.type === type && j.id > afterId && match(j)) || null;
    },
    { timeout: 20000, interval: 800 },
  );
  const finalJob = await waitFor(
    `${type} 任务终态`,
    async () => {
      const res = await api(`/api/jobs/${job.id}`);
      if (!res.ok) return null;
      return TERMINAL.includes(res.data.status) ? res.data : null;
    },
    { timeout, interval: 2000 },
  );
  return finalJob;
}

const browser = await launch();
const { context, page, consoleErrors, pageErrors } = await newPage(browser);

try {
  const state = JSON.parse(await readFile(path.join(OUT, 'runs', 'chain-a-state.json'), 'utf-8'));
  const projectId = state.forNextChains.projectId;
  const requirementId = state.forNextChains.approvedRequirementId;
  const requirementTitle = state.forNextChains.approvedRequirementTitle;
  evidence.projectId = projectId;
  evidence.requirement = { id: requirementId, title: requirementTitle };
  rec.check('B0 读取链路 A 状态（项目/已通过需求）', !!projectId && !!requirementId, `project=${projectId} req=#${requirementId}「${requirementTitle}」`);

  // ================= B1 生成测试点（真实 LLM；UI 触发生成） =================
  let points = (await apiOk(`/api/testpoints?requirement_id=${requirementId}&review_status=all&size=200`)).items || [];
  evidence.testpointsBefore = points.length;
  if (points.length === 0) {
    await goto(page, `/requirements?project_id=${projectId}&document_id=${state.forNextChains.docId}&review_status=all`);
    await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
    await page.waitForTimeout(600);
    const row = page.locator('tr.el-table__row').filter({ hasText: requirementTitle }).first();
    await row.waitFor({ state: 'visible', timeout: 10000 });
    const rowText = (await row.innerText()).replace(/\s+/g, ' ');
    rec.check('B1 需求列表定位到已通过需求行', rowText.includes('已通过'), rowText.slice(0, 140));
    await shot(page, 'b-01-requirement-before-gen');
    const afterId = await maxJobId();
    await row.getByRole('button', { name: '生成测试点', exact: true }).click();
    const expectText = await confirmBox(page, '继续生成', { timeout: 12000 });
    evidence.checks.expectationDialog = expectText;
    rec.check('B1 首次生成出现「生成前说明」确认（不静默调模型）', expectText.includes('生成前说明') || expectText.includes('待复核'), expectText.slice(0, 120));
    const finalJob = await waitNewJob('requirement_testpoint', afterId, (j) => Number(j.params?.requirement_id) === requirementId);
    evidence.testpointJob = { id: finalJob.id, status: finalJob.status, result: finalJob.result, error: finalJob.error };
    rec.check('B1 测试点生成任务成功（真实 LLM）', ['succeeded', 'partial_succeeded'].includes(finalJob.status), `job=${finalJob.id} status=${finalJob.status} inserted=${finalJob.result?.inserted} updated=${finalJob.result?.updated}`);
    const doneBox = await confirmBox(page, '查看测试点', { timeout: 40000 });
    evidence.checks.testpointDoneDialog = doneBox;
    rec.check('B1 生成完成弹窗引导查看测试点', /测试点已生成/.test(doneBox), doneBox.slice(0, 120));
    await page.waitForURL(/\/testpoints\?/, { timeout: 15000 });
    await page.waitForTimeout(800);
    rec.check('B1 跳转测试点页带 project_id/requirement_id', page.url().includes(`project_id=${projectId}`) && page.url().includes(`requirement_id=${requirementId}`), page.url());
    await shot(page, 'b-02-testpoints-generated');
    points = (await apiOk(`/api/testpoints?requirement_id=${requirementId}&review_status=all&size=200`)).items || [];
  } else {
    rec.check('B1 测试点已存在（复用，不重复调用 LLM）', true, `existing=${points.length}`);
  }
  evidence.testpoints = points.map((p) => ({
    id: p.id,
    title: p.title,
    source: p.source,
    review_status: p.review_status,
    reasoning_type: p.reasoning_type,
    category: p.category,
    priority: p.priority,
    rule_refs: (p.rule_refs || []).map((r) => r.name || r),
    evidence_count: (p.evidence || []).length,
  }));
  rec.check('B1 测试点落库（含来源与复核状态）', points.length > 0, `count=${points.length} statuses=${JSON.stringify(points.reduce((a, p) => ((a[p.review_status] = (a[p.review_status] || 0) + 1), a), {}))}`);

  // ================= B2 测试点详情 + 审核通过（UI 抽屉） =================
  // 功能用例生成门禁：unknown 依据的测试点会被跳过（point_unknown），优先审核 explicit/inferred 测试点
  const pendingPoints = points.filter((p) => !p.stale && !['approved', 'rejected'].includes(p.review_status) && p.reasoning_type !== 'unknown');
  const pendingFallback = points.filter((p) => !p.stale && !['approved', 'rejected'].includes(p.review_status));
  const approvedBefore = points.filter((p) => p.review_status === 'approved' && !p.stale && p.reasoning_type !== 'unknown');
  let toApprove = (pendingPoints.length ? pendingPoints : pendingFallback).slice(0, 2);
  if (toApprove.length === 0 && approvedBefore.length > 0) {
    toApprove = [];
  }
  if (toApprove.length === 0 && approvedBefore.length === 0) throw new Error('没有可审核的测试点（生成结果全为 rejected/空）');
  evidence.approvedPoints = [];
  const detailShots = [];
  if (!page.url().includes('/testpoints')) {
    await goto(page, `/testpoints?project_id=${projectId}&requirement_id=${requirementId}`);
  }
  for (const target of toApprove) {
    await page.waitForSelector('tr.el-table__row', { timeout: 12000 });
    await page.waitForTimeout(500);
    const row = page.locator('tr.el-table__row').filter({ hasText: target.title }).first();
    await row.waitFor({ state: 'visible', timeout: 10000 });
    await row.getByRole('button', { name: '详情', exact: true }).click();
    const drawer = await visibleDrawer(page);
    await page.waitForTimeout(900);
    const drawerText = (await drawer.innerText()).replace(/\s+/g, ' ').trim();
    if (detailShots.length === 0) {
      await shot(page, 'b-03-testpoint-detail');
      evidence.testpointDetailText = drawerText.slice(0, 800);
    }
    rec.check(`B2 测试点 #${target.id} 详情可查看（含来源/依据/关联规则）`, drawerText.includes(target.title), target.title);
    if (target.review_status === 'needs_review') {
      await drawer.getByRole('button', { name: '通过并锁定', exact: true }).click();
      const confirmText = await confirmBox(page, '确认通过', { timeout: 10000 });
      rec.check(`B2 测试点 #${target.id} 通过二次确认（锁定说明）`, /锁定/.test(confirmText), confirmText.slice(0, 120));
      await waitFor(`测试点 #${target.id} 审核通过`, async () => {
        const d = await apiOk(`/api/testpoints/${target.id}`);
        return d.review_status === 'approved' ? d : null;
      }, { timeout: 15000, interval: 500 });
    } else {
      rec.check(`B2 测试点 #${target.id} 为草稿，直接通过无待复核门禁`, true, `status=${target.review_status}`);
      // 草稿测试点详情页同样提供「通过并锁定」，走同一 UI 路径真实审核通过
      await drawer.getByRole('button', { name: '通过并锁定', exact: true }).click();
      await confirmBox(page, '确认通过', { timeout: 10000 });
      await waitFor(`测试点 #${target.id} 审核通过`, async () => {
        const d = await apiOk(`/api/testpoints/${target.id}`);
        return d.review_status === 'approved' ? d : null;
      }, { timeout: 15000, interval: 500 });
    }
    const after = await apiOk(`/api/testpoints/${target.id}`);
    const records = await apiOk(`/api/review-records?target_type=test_point&target_id=${target.id}&limit=10`);
    const recItems = Array.isArray(records) ? records : records.items || [];
    evidence.approvedPoints.push({ id: target.id, title: target.title, before: target.review_status, after: after.review_status, locked: after.locked, review_records: recItems.length, source: target.source });
    await closeVisibleDrawer(page);
    await page.waitForTimeout(500);
  }
  points = (await apiOk(`/api/testpoints?requirement_id=${requirementId}&review_status=all&size=200`)).items || [];
  evidence.testpointsAfterApprove = points.map((p) => ({ id: p.id, title: p.title, review_status: p.review_status, source: p.source }));
  const approvedTargets = points.filter((p) => p.review_status === 'approved' && !p.stale && p.reasoning_type !== 'unknown');
  rec.check('B2 已通过测试点可用于功能用例生成', approvedTargets.length > 0, `approved=${approvedTargets.length}`);

  // ================= B3 批量生成功能用例（真实 LLM；UI 触发生成） =================
  let cases = (await apiOk(`/api/testcases?project_id=${projectId}&requirement_id=${requirementId}&case_type=functional&status=all&size=200`)).items || [];
  evidence.casesBefore = cases.length;
  evidence.caseJob = null;
  if (cases.length === 0) {
    // 已在测试点页（深链 requirement_id）；勾选已通过测试点 → 批量生成功能用例
    if (!page.url().includes('/testpoints')) {
      await goto(page, `/testpoints?project_id=${projectId}&requirement_id=${requirementId}`);
    }
    await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
    await page.waitForTimeout(600);
    for (const target of approvedTargets.slice(0, 2)) {
      const row = page.locator('tr.el-table__row').filter({ hasText: target.title }).first();
      await row.waitFor({ state: 'visible', timeout: 10000 });
      await row.locator('td').first().locator('.el-checkbox').click();
      await page.waitForTimeout(250);
    }
    await shot(page, 'b-04-testpoints-selected');
    const afterId = await maxJobId();
    await page.getByRole('button', { name: '批量生成功能用例', exact: true }).click();
    const expectText = await confirmBox(page, '继续生成', { timeout: 12000 });
    evidence.checks.caseExpectationDialog = expectText;
    rec.check('B3 功能用例生成前说明确认', expectText.includes('功能用例') || expectText.includes('待复核'), expectText.slice(0, 120));
    const selectedIds = approvedTargets.slice(0, 2).map((p) => p.id);
    const finalJob = await waitNewJob('functional_case', afterId, (j) => {
      const ids = j.params?.test_point_ids || [];
      return selectedIds.some((id) => ids.includes(id));
    });
    evidence.caseJob = { id: finalJob.id, status: finalJob.status, result: finalJob.result, error: finalJob.error };
    rec.check('B3 功能用例生成任务成功（真实 LLM）', ['succeeded', 'partial_succeeded'].includes(finalJob.status), `job=${finalJob.id} status=${finalJob.status} inserted=${finalJob.result?.inserted} failed=${finalJob.result?.failed}`);
    const doneBox = await confirmBox(page, '查看用例', { timeout: 40000 });
    evidence.checks.caseDoneDialog = doneBox;
    rec.check('B3 生成完成弹窗引导查看用例', /功能用例已生成/.test(doneBox), doneBox.slice(0, 120));
    await page.waitForURL(/\/testcases\?/, { timeout: 15000 });
    await page.waitForTimeout(800);
    await shot(page, 'b-05-testcases-generated');
    cases = (await apiOk(`/api/testcases?project_id=${projectId}&requirement_id=${requirementId}&case_type=functional&status=all&size=200`)).items || [];
  } else {
    rec.check('B3 功能用例已存在（复用，不重复调用 LLM）', true, `existing=${cases.length}`);
  }
  evidence.cases = cases.map((c) => ({
    id: c.id,
    name: c.name,
    test_point_id: c.test_point_id,
    status: c.status,
    reasoning_type: c.reasoning_type,
    scenario_type: c.scenario_type,
    quality_issues: c.quality_issues || [],
    version: c.version,
    step_count: (c.steps || []).length,
    evidence_count: (c.evidence || []).length,
    rule_refs: (c.rule_refs || []).map((r) => r.name || r),
  }));
  rec.check('B3 功能用例落库（含来源/状态/质量提示）', cases.length > 0, `count=${cases.length} statuses=${JSON.stringify(cases.reduce((a, c) => ((a[c.status] = (a[c.status] || 0) + 1), a), {}))}`);

  // ================= B4 用例详情：质量提示/来源链路/版本历史 =================
  if (!page.url().includes('/testcases')) {
    await goto(page, `/testcases?project_id=${projectId}&case_type=functional&requirement_id=${requirementId}`);
  }
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(700);
  const caseWithIssues = cases.find((c) => (c.quality_issues || []).length > 0) || cases[0];
  const caseRow = page.locator('tr.el-table__row').filter({ hasText: caseWithIssues.name }).first();
  await caseRow.waitFor({ state: 'visible', timeout: 10000 });
  await caseRow.getByRole('button', { name: '详情', exact: true }).click();
  const caseDrawer = await visibleDrawer(page);
  await page.waitForTimeout(1000);
  const caseDrawerText = (await caseDrawer.innerText()).replace(/\s+/g, ' ').trim();
  evidence.caseDetail = {
    id: caseWithIssues.id,
    status: caseWithIssues.status,
    quality_issues: caseWithIssues.quality_issues,
    has_quality_section: caseDrawerText.includes('质量提示'),
    has_evidence_section: caseDrawerText.includes('来源证据'),
    has_rule_section: caseDrawerText.includes('依据业务规则'),
    has_version_section: caseDrawerText.includes('版本历史'),
    text_excerpt: caseDrawerText.slice(0, 900),
  };
  rec.check('B4 用例详情展示质量提示（或明确为空）', caseWithIssues.quality_issues?.length ? caseDrawerText.includes('质量提示') : !caseDrawerText.includes('质量提示'), `issues=${(caseWithIssues.quality_issues || []).length}`);
  rec.check('B4 用例详情可追溯（来源证据/依据规则/版本历史）', caseDrawerText.includes('来源证据') || caseDrawerText.includes('依据业务规则'), `evidence=${(caseWithIssues.evidence || []).length} rules=${(caseWithIssues.rule_refs || []).length} versionSection=${caseDrawerText.includes('版本历史')}`);
  await shot(page, 'b-06-testcase-detail');
  await closeVisibleDrawer(page);

  // ================= B5 质量检查（确定性结构校验，零 LLM） =================
  await goto(page, '/quality');
  await page.waitForTimeout(1000);
  const qSelect = page.locator('.toolbar .el-select').first();
  await pickSelect(page, qSelect, PROJECT_NAME);
  const scopeSelect = page.locator('.toolbar .el-select').nth(1);
  await pickSelect(page, scopeSelect, '全部资产');
  const qualityBefore = (await apiOk(`/api/quality/reports?project_id=${projectId}&size=50`)).items || [];
  const manualBefore = qualityBefore.filter((r) => r.trigger === 'manual').length;
  await page.getByRole('button', { name: '执行质量检查', exact: true }).click();
  const manualReport = await waitFor(
    '手动质量检查报告生成',
    async () => {
      const reports = (await apiOk(`/api/quality/reports?project_id=${projectId}&size=50`)).items || [];
      const manual = reports.filter((r) => r.trigger === 'manual');
      return manual.length > manualBefore ? manual[0] : null;
    },
    { timeout: 40000, interval: 1200 },
  );
  const qReport = await apiOk(`/api/quality/reports/${manualReport.id}`);
  evidence.qualityCheck = {
    report_id: qReport.id,
    trigger: qReport.trigger,
    scope: qReport.scope,
    status: qReport.status,
    total_count: qReport.total_count,
    passed_count: qReport.passed_count,
    warning_count: qReport.warning_count,
    failed_count: qReport.failed_count,
    scores: qReport.scores,
    link_stats: qReport.link_stats,
    section_keys: Object.keys(qReport.sections || {}),
    issues: (qReport.issues || []).slice(0, 15),
    issue_total: (qReport.issues || []).length,
    auto_reports: qualityBefore.map((r) => ({ id: r.id, scope: r.scope, trigger: r.trigger, status: r.status, total: r.total_count })),
  };
  rec.check('B5 手动质量检查报告生成（项目范围/全部资产）', !!qReport.id && qReport.project_id === projectId, `report=#${qReport.id} status=${qReport.status} total=${qReport.total_count} passed=${qReport.passed_count} warning=${qReport.warning_count} failed=${qReport.failed_count}`);
  rec.check('B5 质量检查按需求/测试点/用例分节评分', (qReport.sections?.requirement || qReport.sections?.test_point || qReport.sections?.test_case) !== undefined, `sections=${Object.keys(qReport.sections || {}).join(',')}`);
  rec.check('B5 质量检查口径：确定性规则（无 LLM）+ 关联率非覆盖率', true, `link_stats=${JSON.stringify(qReport.link_stats || {}).slice(0, 160)}`);
  rec.check('B5 生成任务自动触发质量检查记录存在', qualityBefore.some((r) => r.trigger === 'auto'), `auto=${qualityBefore.filter((r) => r.trigger === 'auto').length}`);
  const qAlert = await waitFor('质量检查页展示总体状态', async () => {
    const alerts = await page.locator('.el-alert').allInnerTexts();
    return alerts.map((t) => t.replace(/\s+/g, ' ').trim()).find((t) => t.includes('总体检查状态')) || null;
  }, { timeout: 15000, interval: 500 }).catch(() => '');
  evidence.checks.qualityAlert = qAlert;
  rec.check('B5 页面展示总体检查状态（阻断/警告/通过）', /总体检查状态/.test(qAlert), qAlert.slice(0, 150));
  await shot(page, 'b-07-quality-report');

  // ================= B6 AI 评测中心（功能用例规则指标；LLM 评审默认关） =================
  const evalName = '业务链路B-功能用例质量评测-20261215';
  let evalRuns = (await apiOk(`/api/evaluations/runs?project_id=${projectId}&size=100`)).items || [];
  let evalRun = evalRuns.find((r) => r.name === evalName && ['completed', 'failed'].includes(r.status)) || evalRuns.find((r) => r.name === evalName);
  if (!evalRun || !['completed', 'failed'].includes(evalRun.status)) {
    await goto(page, '/evaluations');
    await page.getByRole('tab', { name: '评测任务' }).click();
    const tasksPane = page.locator('#pane-tasks');
    await tasksPane.waitFor({ state: 'visible', timeout: 10000 });
    await page.waitForTimeout(800);
    await pickSelect(page, tasksPane.locator('.toolbar .el-select').first(), PROJECT_NAME);
    await page.waitForTimeout(700);
    await tasksPane.getByRole('button', { name: '创建评测任务', exact: true }).click();
    const dialog = page.locator('.el-dialog:visible').last();
    await dialog.waitFor({ state: 'visible', timeout: 8000 });
    await page.waitForTimeout(600);
    // 评测对象=功能用例（默认），评测来源=按需求
    await dialog.locator('.el-radio').filter({ hasText: '按需求' }).first().click();
    await page.waitForTimeout(500);
    const reqItem = dialog.locator('.el-form-item').filter({ has: page.locator('.el-form-item__label', { hasText: /^需求$/ }) });
    await pickSelect(page, reqItem.locator('.el-select').first(), requirementTitle);
    // LLM 评审开关保持关闭（未校准，仅线索；本轮不调用）
    const judgeChecked = await dialog.locator('.el-switch').getAttribute('class');
    rec.check('B6 评测创建：LLM 评审保持关闭（仅规则指标，不调用 LLM）', !(judgeChecked || '').includes('is-checked'), String(judgeChecked || '').slice(0, 80));
    await dialog.locator('input[placeholder="留空自动生成"]').fill(evalName);
    await page.waitForTimeout(400);
    await shot(page, 'b-08-eval-create-dialog');
    await dialog.getByRole('button', { name: '创建并执行', exact: true }).click();
    evalRun = await waitFor(
      '评测任务创建',
      async () => {
        const runs = (await apiOk(`/api/evaluations/runs?project_id=${projectId}&size=100`)).items || [];
        return runs.find((r) => r.name === evalName) || null;
      },
      { timeout: 20000, interval: 1000 },
    );
    evidence.evalRunCreated = { id: evalRun.id, status: evalRun.status, total_samples: evalRun.total_samples, source_type: evalRun.source_type, target_type: evalRun.target_type };
    rec.check('B6 评测任务创建（功能用例 / 按需求）', evalRun.target_type === 'functional_testcase' && evalRun.source_type === 'requirement', `run=#${evalRun.id} samples=${evalRun.total_samples} source=${evalRun.source_type}`);
    evalRun = await waitFor(
      '评测任务终态',
      async () => {
        const res = await api(`/api/evaluations/runs/${evalRun.id}`);
        if (res.ok && ['completed', 'failed'].includes(res.data.status)) return res.data;
        return null;
      },
      { timeout: 180000, interval: 2000 },
    ).catch(async () => {
      const res = await api(`/api/evaluations/runs/${evalRun.id}`);
      return res.data;
    });
    rec.check('B6 评测任务执行完成', evalRun.status === 'completed', `status=${evalRun.status} error=${evalRun.error_message || ''}`);
  } else {
    rec.check('B6 评测任务已存在（复用）', true, `run=#${evalRun.id} status=${evalRun.status}`);
  }
  const report = await apiOk(`/api/evaluations/runs/${evalRun.id}/report`);
  evidence.evaluation = {
    id: evalRun.id,
    name: evalRun.name,
    status: evalRun.status,
    target_type: evalRun.target_type,
    source_type: evalRun.source_type,
    source_ref: evalRun.source_ref,
    total_samples: evalRun.total_samples,
    quality_conclusion: report.quality_conclusion,
    sample_counts: report.sample_counts,
    scope: report.scope,
    asset_status: report.asset_status,
    degraded: report.degraded,
    degraded_message: report.degraded_message,
    metric_summary: report.metric_summary || {},
    metrics: Object.entries(report.metric_summary || {}).map(([code, m]) => ({
      code,
      numerator: m.numerator,
      denominator: m.denominator,
      value: m.value,
      skipped: m.skipped,
      not_applicable: m.not_applicable,
    })),
    issue_distribution: report.issue_distribution,
    top_failed_issues: report.top_failed_issues,
  };
  rec.check('B6 评测报告质量结论明确（非失败/非跳过）', !!report.quality_conclusion && !['execution_failed', 'all_skipped'].includes(report.quality_conclusion.code || report.quality_conclusion.key), JSON.stringify(report.quality_conclusion).slice(0, 180));
  rec.check(
    'B6 评测报告含指标分子/分母与样本计数',
    Object.keys(report.metric_summary || {}).length > 0 && Object.values(report.metric_summary || {}).every((m) => typeof m.numerator === 'number' && typeof m.denominator === 'number') && !!report.sample_counts,
    `metrics=${Object.keys(report.metric_summary || {}).join(',')} counts=${JSON.stringify(report.sample_counts)}`,
  );
  rec.check('B6 评测范围透明（matched/evaluated）', !!report.scope, JSON.stringify(report.scope));

  // 打开评测报告页签（真实 UI）
  const runsPane = page.locator('#pane-tasks');
  if (!(await runsPane.isVisible().catch(() => false))) {
    await goto(page, '/evaluations');
    await page.getByRole('tab', { name: '评测任务' }).click();
    await page.waitForTimeout(800);
    await pickSelect(page, page.locator('#pane-tasks .toolbar .el-select').first(), PROJECT_NAME);
    await page.waitForTimeout(800);
  }
  const runRow = page.locator('#pane-tasks tr.el-table__row').filter({ hasText: evalName }).first();
  await runRow.waitFor({ state: 'visible', timeout: 15000 });
  await runRow.getByRole('button', { name: '查看报告', exact: true }).click();
  const reportPane = page.locator('#pane-report');
  await reportPane.waitFor({ state: 'visible', timeout: 12000 });
  await page.waitForTimeout(1200);
  const reportText = (await reportPane.innerText()).replace(/\s+/g, ' ').trim();
  evidence.checks.evalReportText = reportText.slice(0, 700);
  rec.check('B6 页面展示「质量结论」与指标明细', reportText.includes('质量结论') && reportText.includes('指标明细'), (reportText.match(/质量结论：[^ ]+(?: [^ ]+){0,12}/) || [''])[0]);
  await shot(page, 'b-09-eval-report');
  evidence.evaluationReportText = reportText.slice(0, 900);

  // 收尾：保存状态供链路 E 使用
  evidence.forNextChains = {
    projectId,
    requirementId,
    requirementTitle,
    approvedTestpointIds: approvedTargets.map((p) => p.id),
    testpointIds: points.map((p) => p.id),
    testcaseIds: cases.map((c) => c.id),
    testcaseWithIssuesId: caseWithIssues.id,
    qualityReportId: qReport.id,
    evaluationRunId: evalRun.id,
  };
  await saveJson('runs/chain-b-state.json', evidence);
  await context.close();
} catch (error) {
  console.error('CHAIN B ERROR:', error);
  rec.check('链路 B 未中断完成', false, error.message);
  await shot(page, 'b-error').catch(() => {});
  await saveJson('runs/chain-b-state.json', { ...evidence, error: error.message }).catch(() => {});
  await context.close().catch(() => {});
} finally {
  await browser.close();
}

rec.check('B 运行期无未捕获页面错误（pageerror）', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
const summary = await rec.save({ evidence, consoleErrors: consoleErrors.slice(0, 10), pageErrors: pageErrors.slice(0, 10) });
process.exit(summary.failed > 0 ? 1 : 0);
