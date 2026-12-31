/**
 * 链路 A：文档上传 → 需求分析 → 需求复核（沙箱 8100 真实 UI + 真实 LLM）。
 *
 * 执行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-a.mjs
 * 前置：沙箱 8100 已启动；AI 配置可用（deepseek-flash）；沙箱中不存在/可复用自有项目「业务链路E2E-20261215」。
 *
 * 流程（真实 UI 为主，API 仅取数/断言）：
 *  1) /projects 新建自有项目（幂等：已存在则复用）→ 记录项目 ID；
 *  2) /documents?project_id=ID 上传自有 PRD fixture（markdown）→ 确认「去分析」→ 跳转 /requirements；
 *  3) /requirements 点击「AI 分析文档」→ 真实 LLM 分析 → 等待完成提示与需求落库；
 *  4) 需求列表切换全部视图 → 打开需求详情抽屉（查看可信度/规则/证据）→「通过并锁定」→ 确认；
 *  5) 断言：需求状态 approved/locked、ReviewRecord、列表 UI 已通过、URL/页面/数据前后变化；证据落盘。
 */
import path from 'node:path';
import { readFile } from 'node:fs/promises';
import {
  BASE,
  OUT,
  PROJECT_NAME,
  PROJECT_DESC,
  Recorder,
  apiOk,
  api,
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

const FIXTURE = path.join(OUT, 'fixtures', 'prd-business-e2e.md');
const rec = new Recorder('A');
const evidence = {};

const browser = await launch();
const { context, page, consoleErrors, pageErrors } = await newPage(browser);

const step = async (name, fn) => {
  try {
    const value = await fn();
    rec.check(name, true, typeof value === 'string' ? value : '');
    return value;
  } catch (error) {
    rec.check(name, false, error.message);
    throw error;
  }
};

try {
  // ---------- A0 项目：UI 新建（已存在则复用，避免重复） ----------
  const existing = await findProject(PROJECT_NAME);
  let projectId;
  if (existing) {
    projectId = existing.id;
    evidence.project = { id: projectId, name: PROJECT_NAME, reused: true };
    rec.check('A0 自有项目已存在（复用）', true, `project_id=${projectId}`);
  } else {
    await goto(page, '/projects');
    await page.getByRole('button', { name: '新建项目' }).click();
    const dialog = page.locator('.el-dialog').last();
    await dialog.waitFor({ state: 'visible', timeout: 8000 });
    await dialog.locator('input').first().fill(PROJECT_NAME);
    await dialog.locator('textarea').first().fill(PROJECT_DESC);
    await dialog.getByRole('button', { name: '保存', exact: true }).click();
    const project = await waitFor('项目创建落库', async () => findProject(PROJECT_NAME), { timeout: 15000, interval: 500 });
    projectId = project.id;
    evidence.project = { id: projectId, name: PROJECT_NAME, reused: false };
    rec.check('A0 UI 新建自有项目并落库', true, `project_id=${projectId}`);
  }
  evidence.projectId = projectId;
  await goto(page, '/projects');
  await page.waitForSelector('tr.el-table__row', { timeout: 10000 });
  const projectRow = page.locator('tr.el-table__row').filter({ hasText: PROJECT_NAME }).first();
  await projectRow.waitFor({ state: 'visible', timeout: 8000 });
  await shot(page, 'a-01-project-in-list');
  rec.check('A0 项目列表可见自有项目', await projectRow.isVisible(), PROJECT_NAME);

  // ---------- A1 文档上传（真实 UI setInputFiles → 确认「去分析」） ----------
  await goto(page, `/documents?project_id=${projectId}`);
  await page.locator('.toolbar .el-upload button').first().waitFor({ state: 'visible', timeout: 10000 });
  const selectedProject = (await page.locator('.toolbar .el-select').first().innerText()).replace(/\s+/g, ' ').trim();
  rec.check('A1 文档中心已定位到自有项目', selectedProject.includes(PROJECT_NAME), selectedProject);
  const docsBeforeRaw = await apiOk(`/api/documents?project_id=${projectId}`);
  const docsBefore = Array.isArray(docsBeforeRaw) ? docsBeforeRaw : docsBeforeRaw.items || [];
  await shot(page, 'a-01b-documents-before');

  const fileInput = page.locator('input[type="file"]').first();
  await fileInput.setInputFiles(FIXTURE);
  const boxText = await confirmBox(page, '去分析', { timeout: 30000 });
  rec.check('A1 上传成功并出现「去分析」引导', boxText.includes('AI 需求分析'), boxText.slice(0, 120));
  await page.waitForURL(/\/requirements\?/, { timeout: 15000 });
  await page.waitForTimeout(800);
  const urlAfterUpload = page.url();
  const docId = Number(new URL(urlAfterUpload).searchParams.get('document_id') || 0);
  rec.check('A1 跳转 /requirements 且带 project_id/document_id', docId > 0 && urlAfterUpload.includes(`project_id=${projectId}`), urlAfterUpload);
  evidence.upload = { url: urlAfterUpload, docId };

  const docsAfterRaw = await apiOk(`/api/documents?project_id=${projectId}`);
  const docsAfter = Array.isArray(docsAfterRaw) ? docsAfterRaw : docsAfterRaw.items || [];
  const doc = docsAfter.find((d) => d.id === docId);
  rec.check('A1 文档已落库（API 可见）', !!doc, doc ? `id=${doc.id} name=${doc.name} size=${doc.size_bytes}` : 'not found');
  evidence.document = doc;
  await shot(page, 'a-02-requirements-after-upload');

  // ---------- A2 AI 需求分析（真实 LLM；轮询 API + 等 UI 完成态） ----------
  const reqBefore = (await apiOk(`/api/requirements?review_status=all&project_id=${projectId}&document_id=${docId}&size=200`)).items || [];
  evidence.analysis = { before: reqBefore.length };
  if (reqBefore.length > 0) {
    rec.check('A2 文档已有历史需求（复用，不重复调用 LLM）', true, `existing=${reqBefore.length}`);
  } else {
    const analyzeBtn = page.getByRole('button', { name: 'AI 分析文档', exact: true });
    await analyzeBtn.waitFor({ state: 'visible', timeout: 10000 });
    await waitFor('AI 分析文档按钮可用', async () => !(await analyzeBtn.isDisabled()), { timeout: 10000, interval: 300 });
    await shot(page, 'a-03-before-analysis');
    await analyzeBtn.click();
    // 等待后台任务出现（取最近 requirement_analysis job 的 params.document_id 匹配）
    const job = await waitFor(
      '分析任务启动',
      async () => {
        const jobs = await apiOk('/api/jobs?limit=10');
        return (jobs || []).find((j) => j.type === 'requirement_analysis' && Number(j.params?.document_id) === docId && j.id > 0);
      },
      { timeout: 20000, interval: 800 },
    );
    evidence.analysis.jobId = job.id;
    rec.check('A2 点击「AI 分析文档」后后台任务启动', true, `job_id=${job.id} status=${job.status}`);
    // 等待任务终态（HTTP 轮询，不干扰 UI 轮询）
    const finalJob = await waitFor(
      '需求分析任务终态',
      async () => {
        const res = await api(`/api/jobs/${job.id}`);
        if (!res.ok) return null;
        const j = res.data;
        if (['succeeded', 'partial_succeeded', 'failed', 'cancelled'].includes(j.status)) return j;
        return null;
      },
      { timeout: 180000, interval: 2000 },
    );
    evidence.analysis.job = {
      id: finalJob.id,
      status: finalJob.status,
      progress: finalJob.progress,
      finished_at: finalJob.finished_at,
      result: finalJob.result,
      error: finalJob.error,
    };
    rec.check('A2 真实 LLM 分析任务成功终态', ['succeeded', 'partial_succeeded'].includes(finalJob.status), `status=${finalJob.status} inserted=${finalJob.result?.requirements_inserted}`);
    // 等 UI 轮询到完成态并刷新列表
    const alertText = await waitFor(
      'UI 显示分析完成',
      async () => {
        const alerts = await page.locator('.el-alert').allInnerTexts();
        const hit = alerts.map((t) => t.replace(/\s+/g, ' ').trim()).find((t) => /分析完成|部分成功|分析失败/.test(t));
        return hit || null;
      },
      { timeout: 30000, interval: 1000 },
    ).catch(() => '');
    evidence.analysis.alertText = alertText;
    rec.check('A2 页面展示分析完成提示', /分析完成|部分成功/.test(alertText), alertText.slice(0, 140));
    await shot(page, 'a-04-analysis-complete');
  }

  const reqsAfter = (await apiOk(`/api/requirements?review_status=all&project_id=${projectId}&document_id=${docId}&size=200`)).items || [];
  evidence.analysis.after = reqsAfter.length;
  rec.check('A2 需求落库且数量 > 0', reqsAfter.length > 0, `count=${reqsAfter.length}`);
  const statusSummary = reqsAfter.reduce((acc, r) => {
    const key = `${r.review_status}/${r.reasoning_type}`;
    acc[key] = (acc[key] || 0) + 1;
    return acc;
  }, {});
  evidence.analysis.statusSummary = statusSummary;
  rec.check('A2 需求含复核状态/依据分层', Object.keys(statusSummary).length > 0, JSON.stringify(statusSummary));

  // ---------- A3 需求列表 + 详情复核 ----------
  // 默认「仅看待复核」；点击切换为全部视图（URL review_status=all）
  await goto(page, `/requirements?project_id=${projectId}&document_id=${docId}`);
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  const pendingToggle = page.getByRole('button', { name: /仅看待复核/ });
  if ((await pendingToggle.innerText()).includes('✓')) {
    await pendingToggle.click();
    await waitFor('切换全部视图', async () => page.url().includes('review_status=all'), { timeout: 8000, interval: 400 });
  }
  rec.check('A3 需求列表切换「全部视图」并写入 review_status=all', page.url().includes('review_status=all'), page.url());
  await page.waitForTimeout(600);
  await shot(page, 'a-05-requirements-all');

  // 选择复核对象：优先 draft/explicit（供链路 B 生成测试点），保留 needs_review 供链路 D 处理
  const candidates = reqsAfter.filter((r) => !r.stale && r.review_status !== 'approved' && r.review_status !== 'rejected');
  const draftPick = candidates.find((r) => r.review_status === 'draft' && r.reasoning_type === 'explicit') || candidates.find((r) => r.review_status === 'draft') || candidates[0];
  if (!draftPick) throw new Error('没有可复核的需求');
  evidence.review = { pick: { id: draftPick.id, title: draftPick.title, before: draftPick.review_status, reasoning: draftPick.reasoning_type } };
  rec.check('A3 选定待复核对象', true, `#${draftPick.id}「${draftPick.title}」 ${draftPick.review_status}/${draftPick.reasoning_type}`);
  evidence.review.remainingNeedsReview = reqsAfter.filter((r) => r.review_status === 'needs_review' && !r.stale).map((r) => ({ id: r.id, title: r.title, reasoning: r.reasoning_type }));

  const row = page.locator('tr.el-table__row').filter({ hasText: draftPick.title }).first();
  await row.waitFor({ state: 'visible', timeout: 10000 });
  await row.getByRole('button', { name: '详情', exact: true }).click();
  const drawer = page.locator('.el-drawer:visible').last();
  await drawer.waitFor({ state: 'visible', timeout: 10000 });
  await page.waitForTimeout(900); // 等详情接口返回渲染
  const drawerText = (await drawer.innerText()).replace(/\s+/g, ' ').trim();
  const detailApi = await apiOk(`/api/requirements/${draftPick.id}`);
  evidence.review.detail = {
    title: detailApi.requirement?.title,
    status: detailApi.requirement?.review_status,
    evidence_count: (detailApi.evidence || []).length,
    rule_count: (detailApi.rules || []).length,
    clarification_count: (detailApi.clarifications || []).length,
  };
  const drawerTitleValue = await drawer.locator('input').first().inputValue().catch(() => '');
  evidence.review.detail.titleInput = drawerTitleValue;
  rec.check('A3 详情抽屉打开并展示需求标题', drawerText.includes('需求详情') && drawerTitleValue.includes(draftPick.title), `${drawerTitleValue} | ${drawerText.slice(0, 40)}`);
  rec.check('A3 详情展示可信度摘要（可信度/证据/规则）', /可信度：/.test(drawerText), (drawerText.match(/可信度：[^。]{0,80}/) || [''])[0]);
  rec.check('A3 需求证据与业务规则可追溯', (detailApi.evidence || []).length > 0 || (detailApi.rules || []).length > 0, `evidence=${evidence.review.detail.evidence_count} rules=${evidence.review.detail.rule_count}`);
  await shot(page, 'a-06-requirement-detail');

  // 真实复核：通过并锁定 → 确认
  await drawer.getByRole('button', { name: '通过并锁定', exact: true }).click();
  const confirmText = await confirmBox(page, '确认通过', { timeout: 10000 });
  evidence.review.confirmText = confirmText;
  rec.check('A3 复核二次确认弹窗含锁定说明', /通过后.*锁定|锁定/.test(confirmText), confirmText.slice(0, 140));
  await waitFor('复核通过落库', async () => {
    const d = await apiOk(`/api/requirements/${draftPick.id}`);
    return d.requirement?.review_status === 'approved' ? d : null;
  }, { timeout: 15000, interval: 500 });
  const afterReview = await apiOk(`/api/requirements/${draftPick.id}`);
  evidence.review.after = {
    status: afterReview.requirement?.review_status,
    locked: afterReview.requirement?.locked,
    manual_reviewed: afterReview.requirement?.manual_edited,
  };
  rec.check('A3 需求状态 draft→approved 且锁定', afterReview.requirement?.review_status === 'approved' && afterReview.requirement?.locked === true, JSON.stringify(evidence.review.after));

  const records = await apiOk(`/api/review-records?target_type=requirement&target_id=${draftPick.id}&limit=10`);
  const recItems = Array.isArray(records) ? records : records.items || [];
  evidence.review.reviewRecords = recItems.map((r) => ({ id: r.id, action: r.action, reviewer: r.reviewer, created_at: r.created_at }));
  rec.check('A3 写 ReviewRecord 审计（approve）', recItems.some((r) => r.action === 'approve'), `records=${recItems.length}`);
  await shot(page, 'a-07-after-review-drawer');

  // 关抽屉看列表行状态
  const closeBtn = page.locator('.el-drawer__close-btn').last();
  if (await closeBtn.isVisible().catch(() => false)) await closeBtn.click();
  else await page.keyboard.press('Escape');
  await page.waitForTimeout(800);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('tr.el-table__row', { timeout: 12000 });
  await page.waitForTimeout(700);
  const rowAfter = page.locator('tr.el-table__row').filter({ hasText: draftPick.title }).first();
  const rowText = (await rowAfter.innerText().catch(() => '')).replace(/\s+/g, ' ');
  evidence.review.rowText = rowText;
  rec.check('A3 刷新后列表行显示「已通过」', rowText.includes('已通过'), rowText.slice(0, 160));
  rec.check('A3 刷新后仍为全部视图（review_status=all）', page.url().includes('review_status=all'), page.url());
  await shot(page, 'a-08-requirements-after-review-refresh');

  // 记录供后续链路使用
  evidence.forNextChains = {
    projectId,
    docId,
    approvedRequirementId: draftPick.id,
    approvedRequirementTitle: draftPick.title,
    needsReviewRequirements: evidence.review.remainingNeedsReview,
  };
  await saveJson('runs/chain-a-state.json', evidence);
  await context.close();
} catch (error) {
  console.error('CHAIN A ERROR:', error);
  rec.check('链路 A 未中断完成', false, error.message);
  await shot(page, 'a-error').catch(() => {});
  await saveJson('runs/chain-a-state.json', { ...evidence, error: error.message }).catch(() => {});
  await context.close().catch(() => {});
} finally {
  await browser.close();
}

rec.check('A 运行期无未捕获页面错误（pageerror）', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
const summary = await rec.save({ evidence, consoleErrors: consoleErrors.slice(0, 10), pageErrors: pageErrors.slice(0, 10) });
process.exit(summary.failed > 0 ? 1 : 0);
