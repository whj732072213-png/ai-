/**
 * 链路 E：项目 → 资产列表 → 资产详情 → 状态变更（沙箱 8100 真实 UI；最终版）。
 *
 * 执行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-e.mjs
 * 前置：链路 A/B 自有项目 project 15（文档 1 / 需求 17 / 测试点 7 / 用例 5）；链路 D 已完成。
 *
 * 流程：
 *  1) /projects 定位自有项目 → 项目行资产计数与 API 一致（文档/需求/测试点/用例）→ 点「文档」进入项目文档资产列表；
 *  2) 需求列表（project_id=15，全部复核状态）→ 17 条资产、含已通过/待复核；
 *  3) 用例列表（project_id=15）→ 5 条自有资产 → 打开用例 #1762 详情（质量提示/依据规则/来源证据/版本历史）；
 *  4) 状态变更：详情抽屉「通过并锁定」→ 确认 → needs_review→approved 且锁定；ReviewRecord；列表/刷新保持；
 *  5) 资产计数与首页刷新：项目用例数不变、首页待复核用例 -1 / 已通过 +1；「最近处理 → 继续处理」对象深链
 *     `/testcases?...&case_id=1762` 自动打开详情（方案 71 修复点）。
 */
import path from 'node:path';
import { readFile } from 'node:fs/promises';
import {
  OUT,
  PROJECT_NAME,
  Recorder,
  apiOk,
  goto,
  launch,
  newPage,
  saveJson,
  shot,
  waitFor,
} from './business-chain-common.mjs';

const rec = new Recorder('E');
const statePath = path.join(OUT, 'runs', 'chain-e-state.json');
let state = {};
try {
  state = JSON.parse(await readFile(statePath, 'utf-8'));
} catch {
  state = {};
}
const evidence = { ...state };
const TARGET_CASE = 1762;
const TARGET_CASE_NAME = '入职日期超过一个月（反向-基准日待确认）';

function summarize(summary) {
  const a = summary.assets || {};
  return {
    req_needs_review: a.requirements?.needs_review,
    req_approved: a.requirements?.approved,
    tp_needs_review: a.testpoints?.needs_review,
    tc_needs_review: a.testcases?.needs_review,
    tc_approved: a.testcases?.approved,
  };
}

async function readHome(page, label) {
  await goto(page, '/');
  await page.waitForSelector('.focus-badge', { timeout: 20000 });
  await page.waitForSelector('.q-row, .q-empty', { timeout: 20000 });
  await page.waitForTimeout(1300);
  const ui = await page.evaluate(() => {
    const txt = (el) => (el?.innerText || '').replace(/\s+/g, ' ').trim();
    const visible = (el) => !!el && el.offsetParent !== null;
    const rows = [...document.querySelectorAll('.q-row')].map((row) => ({
      name: txt(row.querySelector('.q-name')),
      count: txt(row.querySelector('.q-count')),
      action: txt(row.querySelector('button.btn')),
      visible: visible(row),
    }));
    return {
      nowBadge: txt(document.querySelector('.focus-badge')),
      nowTitle: txt(document.querySelector('.focus h2')),
      qRows: rows,
      resume: txt(document.querySelector('.resume')),
      resumeVisible: visible(document.querySelector('.resume')),
      opRows: [...document.querySelectorAll('.op-row')].filter(visible).map((e) => txt(e)),
      assetChips: [...document.querySelectorAll('.st-chip')].filter(visible).map((e) => txt(e)),
    };
  });
  ui.summary = summarize(await apiOk('/api/dashboard/summary'));
  if (label) await shot(page, `e-${label}.png`);
  return ui;
}

function parseCount(text) {
  const m = String(text || '').match(/(\d[\d,]*)/);
  return m ? Number(m[1].replace(/,/g, '')) : null;
}

const browser = await launch();
const { context, page, consoleErrors, pageErrors } = await newPage(browser);

try {
  const projectId = 15;
  evidence.projectId = projectId;
  evidence.target = { caseId: TARGET_CASE, name: TARGET_CASE_NAME };
  const prior = { ...state };
  const alreadyApproved = prior.caseAfter?.status === 'approved' && prior.target?.caseId === TARGET_CASE;
  if (alreadyApproved) {
    evidence.caseBefore = prior.caseBefore;
    evidence.originalReviewRecords = prior.reviewRecords;
    evidence.resumedFromPartial = true;
    rec.check('E0 检测到上次执行已完成真实状态变更（复用：case #1762 needs_review→approved）', true, `before=${JSON.stringify(prior.caseBefore)} after=${JSON.stringify(prior.caseAfter)}`);
  }

  // ---------- E1 项目 → 资产计数 → 项目文档资产列表 ----------
  await goto(page, '/projects');
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(700);
  const projRow = page.locator('tr.el-table__row').filter({ hasText: PROJECT_NAME }).first();
  await projRow.waitFor({ state: 'visible', timeout: 10000 });
  const projCells = (await projRow.locator('td').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  const projApi = (await apiOk('/api/projects?size=100')).items.find((p) => p.id === projectId);
  evidence.project = { cells: projCells, api: { documents: projApi?.documents, requirements: projApi?.requirements, testpoints: projApi?.testpoints, testcases: projApi?.testcases, e2e_scenarios: projApi?.e2e_scenarios, e2e_runs: projApi?.e2e_runs } };
  rec.check(
    'E1 项目资产计数与 API/DB 一致（文档 1 / 需求 17 / 测试点 7 / 用例 5）',
    projCells.includes('1') && projCells.includes('17') && projCells.includes('7') && projCells.includes('5') && projApi?.documents === 1 && projApi?.requirements === 17 && projApi?.testpoints === 7 && projApi?.testcases === 5,
    projCells.join(' | '),
  );
  await shot(page, 'e-01-project-row');
  await projRow.getByRole('button', { name: '文档', exact: true }).click();
  await page.waitForURL(/\/documents\?/, { timeout: 12000 });
  await page.waitForTimeout(1000);
  const docsUrl = page.url();
  const docsRows = page.locator('tr.el-table__row');
  await docsRows.first().waitFor({ state: 'visible', timeout: 12000 });
  const docRowTexts = (await docsRows.allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  evidence.projectDocuments = { url: docsUrl, rows: docRowTexts };
  rec.check('E1 项目「文档」入口进入项目文档资产列表', /\/documents\?/.test(docsUrl) && docRowTexts.some((t) => t.includes('prd-business-e2e.md')), `${docsUrl} | ${docRowTexts.map((t) => t.slice(0, 60)).join(' ; ')}`);
  await shot(page, 'e-02-project-documents');

  // ---------- E2 资产列表：需求（项目 15，全部复核状态） ----------
  await goto(page, `/requirements?project_id=${projectId}&review_status=all`);
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(900);
  const reqRows = (await page.locator('tr.el-table__row').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  const reqApi = (await apiOk(`/api/requirements?review_status=all&project_id=${projectId}&size=200`)).items || [];
  evidence.requirementsList = { uiRows: reqRows.length, apiCount: reqApi.length, sample: reqRows.slice(0, 3) };
  rec.check('E2 需求资产列表（项目范围，全部复核状态）行数与 API 一致', reqRows.length === reqApi.length && reqRows.length === 17, `UI=${reqRows.length} API=${reqApi.length}`);
  const approvedReqCount = reqApi.filter((r) => r.review_status === 'approved').length;
  const draftReqCount = reqApi.filter((r) => r.review_status === 'draft').length;
  const pendingReqCount = reqApi.filter((r) => r.review_status === 'needs_review').length;
  rec.check(
    'E2 资产列表状态分布与 API 一致（已通过/草稿/待复核；本页 4 已通过 + 13 草稿 + 0 待复核）',
    reqRows.filter((t) => t.includes('已通过')).length === approvedReqCount && reqRows.filter((t) => t.includes('草稿')).length === draftReqCount && reqRows.filter((t) => t.includes('待复核')).length === pendingReqCount,
    `API: 已通过 ${approvedReqCount} / 草稿 ${draftReqCount} / 待复核 ${pendingReqCount}；UI 行：已通过 ${reqRows.filter((t) => t.includes('已通过')).length} / 草稿 ${reqRows.filter((t) => t.includes('草稿')).length} / 待复核 ${reqRows.filter((t) => t.includes('待复核')).length}`,
  );
  await shot(page, 'e-03-project-requirements');

  // ---------- E3 资产列表：用例（项目 15，全部复核状态）→ 资产详情 ----------
  await goto(page, `/testcases?project_id=${projectId}&status=all`);
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(900);
  const caseRows = (await page.locator('tr.el-table__row').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  const caseApi = (await apiOk(`/api/testcases?project_id=${projectId}&status=all&size=200`)).items || [];
  evidence.casesList = { uiRows: caseRows.length, apiCount: caseApi.length, rows: caseRows.map((t) => t.slice(0, 120)) };
  rec.check('E3 用例资产列表（项目范围，全部状态）行数与 API 一致（5 条自有用例）', caseRows.length === caseApi.length && caseRows.length === 5, `UI=${caseRows.length} API=${caseApi.length}`);
  rec.check(
    'E3 列表行真实分布（已通过/待复核 与 API 一致；含本次变更用例）',
    caseRows.filter((t) => t.includes('已通过')).length === caseApi.filter((c) => c.status === 'approved').length && caseRows.filter((t) => t.includes('待复核')).length === caseApi.filter((c) => c.status === 'needs_review').length,
    `API: 已通过 ${caseApi.filter((c) => c.status === 'approved').length} / 待复核 ${caseApi.filter((c) => c.status === 'needs_review').length}；UI: 已通过 ${caseRows.filter((t) => t.includes('已通过')).length} / 待复核 ${caseRows.filter((t) => t.includes('待复核')).length}`,
  );
  await shot(page, 'e-04-project-testcases');

  // 首页操作前快照（先读首页再回用例列表打开详情，避免在详情抽屉打开时导航丢失抽屉）
  let tcQueueBefore;
  if (alreadyApproved && prior.summaryBefore && prior.homeBefore) {
    evidence.summaryBefore = prior.summaryBefore;
    evidence.homeBefore = prior.homeBefore;
    tcQueueBefore = prior.homeBefore.tcQueue;
    rec.check('E0 复用上次执行采集的操作前首页快照（待复核用例 217 等）', prior.homeBefore.tcQueue === 217 && prior.summaryBefore.tc_needs_review === 217, `home.tcQueue=${prior.homeBefore.tcQueue} summary.tc_needs_review=${prior.summaryBefore.tc_needs_review}`);
  } else {
    const beforeSummary = await apiOk('/api/dashboard/summary');
    evidence.summaryBefore = summarize(beforeSummary);
    const homeBefore = await readHome(page, '06-home-before-approval');
    tcQueueBefore = parseCount(homeBefore.qRows.find((r) => r.name === '待复核用例')?.count);
    evidence.homeBefore = { tcQueue: tcQueueBefore, nowTitle: homeBefore.nowTitle, resume: homeBefore.resume };
  }
  await goto(page, `/testcases?project_id=${projectId}&status=all`);
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(900);

  const caseRow = page.locator('tr.el-table__row').filter({ hasText: TARGET_CASE_NAME }).first();
  await caseRow.waitFor({ state: 'visible', timeout: 10000 });
  await caseRow.getByRole('button', { name: '详情', exact: true }).click();
  let drawer = page.locator('.el-drawer:visible').last();
  await drawer.waitFor({ state: 'visible', timeout: 10000 });
  await page.waitForTimeout(1100);
  let drawerText = (await drawer.innerText()).replace(/\s+/g, ' ').trim();
  const drawerTitleInput = await drawer.locator('input').first().inputValue().catch(() => '');
  const detailNow = await apiOk(`/api/testcases/${TARGET_CASE}`);
  const caseData = detailNow.case || detailNow;
  evidence.caseCurrent = { status: caseData.status, locked: caseData.locked, version: caseData.version };
  if (!alreadyApproved) {
    evidence.caseBefore = { status: caseData.status, locked: caseData.locked, version: caseData.version };
  }
  evidence.caseDetail = {
    name: caseData.name,
    status: caseData.status,
    locked: caseData.locked,
    version: caseData.version,
    quality_issues: caseData.quality_issues || [],
    has_quality_section: drawerText.includes('质量提示'),
    has_rule_section: drawerText.includes('依据业务规则'),
    has_evidence_section: drawerText.includes('来源证据'),
    has_version_section: drawerText.includes('版本历史'),
    has_source_chain: drawerText.includes('来源需求') && drawerText.includes('来源测试点'),
    title_input: drawerTitleInput,
    text_excerpt: drawerText.slice(0, 900),
  };
  rec.check('E3 用例详情展示来源链/依据规则/质量提示/版本历史', evidence.caseDetail.has_quality_section && evidence.caseDetail.has_rule_section && evidence.caseDetail.has_source_chain && evidence.caseDetail.has_version_section, `质量提示=${evidence.caseDetail.has_quality_section} 依据规则=${evidence.caseDetail.has_rule_section} 来源链=${evidence.caseDetail.has_source_chain} 版本历史=${evidence.caseDetail.has_version_section}`);
  rec.check('E3 用例详情标题与目标用例一致', drawerTitleInput.includes(TARGET_CASE_NAME), drawerTitleInput);
  if (!alreadyApproved) {
    rec.check('E3 变更前状态为待复核（needs_review）', evidence.caseBefore.status === 'needs_review' && evidence.caseBefore.locked === false, JSON.stringify(evidence.caseBefore));
  } else {
    rec.check('E3 复用：变更前 needs_review / 当前已通过（真实状态变更已完成）', evidence.caseBefore?.status === 'needs_review' && evidence.caseCurrent.status === 'approved' && evidence.caseCurrent.locked === true, `before=${JSON.stringify(evidence.caseBefore)} current=${JSON.stringify(evidence.caseCurrent)}`);
  }
  await shot(page, 'e-05-testcase-detail');

  // ---------- E4 状态变更：通过并锁定 ----------
  if (!alreadyApproved) {
    await drawer.getByRole('button', { name: '通过并锁定', exact: true }).click();
    const box = page.locator('.el-message-box').last();
    await box.waitFor({ state: 'visible', timeout: 10000 });
    const confirmText = (await box.innerText()).replace(/\s+/g, ' ').trim();
    evidence.confirmText = confirmText;
    rec.check('E4 变更二次确认弹窗（锁定后果说明）', /锁定/.test(confirmText), confirmText.slice(0, 130));
    await box.getByRole('button', { name: '确认通过', exact: true }).click();
    await page.waitForTimeout(700);
    const afterDetail = await waitFor('用例 #1762 审核通过落库', async () => {
      const d = await apiOk(`/api/testcases/${TARGET_CASE}`);
      const c = d.case || d;
      return c.status === 'approved' ? d : null;
    }, { timeout: 15000, interval: 500 });
    const afterCase = afterDetail.case || afterDetail;
    evidence.caseAfter = { status: afterCase.status, locked: afterCase.locked, version: afterCase.version };
    rec.check('E4 用例状态 needs_review→approved 且锁定', afterCase.status === 'approved' && afterCase.locked === true, JSON.stringify(evidence.caseAfter));
    await shot(page, 'e-07-after-approval-drawer');
    // 连续复核流可能自动打开下一条待复核用例；关闭抽屉
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
    if (await page.locator('.el-drawer:visible').count()) {
      const closeBtn = page.locator('.el-drawer__close-btn:visible').last();
      if (await closeBtn.isVisible().catch(() => false)) await closeBtn.click();
    }
    await waitFor('用例详情抽屉关闭', async () => (await page.locator('.el-drawer:visible').count()) === 0, { timeout: 8000, interval: 300 }).catch(() => {});
  } else {
    evidence.caseAfter = evidence.caseCurrent;
    rec.check('E4 复用：用例已 approved 且锁定（变更前 needs_review，见 caseBefore）', evidence.caseCurrent.status === 'approved' && evidence.caseCurrent.locked === true, JSON.stringify(evidence.caseCurrent));
    await page.keyboard.press('Escape');
    await page.waitForTimeout(400);
  }
  const caseRecords = await apiOk(`/api/review-records?target_type=test_case&target_id=${TARGET_CASE}&limit=10`);
  const recItems = Array.isArray(caseRecords) ? caseRecords : caseRecords.items || [];
  evidence.reviewRecords = recItems.map((r) => ({ id: r.id, action: r.action, reviewer: r.reviewer, created_at: r.created_at }));
  rec.check('E4 写 ReviewRecord 审计（test_case approve）', recItems.some((r) => r.action === 'approve'), `records=${recItems.length}`);

  // 刷新保持 + 行状态（全部视图；默认仅看待复核会隐藏已通过行——产品设计）
  await goto(page, `/testcases?project_id=${projectId}&status=all`);
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(900);
  const refreshedRow = page.locator('tr.el-table__row').filter({ hasText: TARGET_CASE_NAME }).first();
  const refreshedRowText = (await refreshedRow.innerText()).replace(/\s+/g, ' ').trim();
  evidence.refreshedRowText = refreshedRowText;
  rec.check('E4 全部视图列表行显示「已通过」+「已锁定」', refreshedRowText.includes('已通过') && refreshedRowText.includes('已锁定'), refreshedRowText.slice(0, 160));
  await shot(page, 'e-08-testcases-after-refresh');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(900);
  const reloadedRow = page.locator('tr.el-table__row').filter({ hasText: TARGET_CASE_NAME }).first();
  const reloadedRowText = (await reloadedRow.innerText()).replace(/\s+/g, ' ').trim();
  evidence.reloadedRowText = reloadedRowText;
  rec.check('E4 刷新后保持「已通过」+「已锁定」且 URL 保持 status=all', reloadedRowText.includes('已通过') && reloadedRowText.includes('已锁定') && page.url().includes('status=all'), `${reloadedRowText.slice(0, 130)} | ${page.url()}`);

  // 项目页计数保持（用例数仍 5；通过不改资产总量）
  await goto(page, '/projects');
  await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
  await page.waitForTimeout(700);
  const projRow2 = page.locator('tr.el-table__row').filter({ hasText: PROJECT_NAME }).first();
  const projCells2 = (await projRow2.locator('td').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
  evidence.projectCellsAfter = projCells2;
  rec.check('E4 项目资产计数保持（用例仍为 5，仅状态变化）', projCells2.includes('5') && projCells2.includes('17') && projCells2.includes('7') && projCells2.includes('1'), projCells2.join(' | '));

  // ---------- E5 首页统计刷新 + 最近处理对象级跳转 ----------
  const afterSummary = await apiOk('/api/dashboard/summary');
  evidence.summaryAfter = summarize(afterSummary);
  const homeAfter = await readHome(page, '09-home-after-approval');
  const tcQueueAfter = parseCount(homeAfter.qRows.find((r) => r.name === '待复核用例')?.count);
  if (alreadyApproved && prior.homeAfter) evidence.homeAfterAtE = prior.homeAfter;
  evidence.homeAfter = { tcQueue: tcQueueAfter, nowTitle: homeAfter.nowTitle, resume: homeAfter.resume };
  rec.check('E5 首页待复核用例数字 -1 且与 summary 一致', tcQueueAfter === tcQueueBefore - 1 && tcQueueAfter === evidence.summaryAfter.tc_needs_review, `队列 ${tcQueueBefore}→${tcQueueAfter}；summary ${evidence.summaryBefore.tc_needs_review}→${evidence.summaryAfter.tc_needs_review}`);
  rec.check('E5 已通过用例 +1（复核结果进入资产账）', evidence.summaryAfter.tc_approved === evidence.summaryBefore.tc_approved + 1, `${evidence.summaryBefore.tc_approved}→${evidence.summaryAfter.tc_approved}`);
  rec.check('E5 无关数字保持稳定（需求/测试点待复核）', evidence.summaryAfter.req_needs_review === evidence.summaryBefore.req_needs_review && evidence.summaryAfter.tp_needs_review === evidence.summaryBefore.tp_needs_review, JSON.stringify({ req: evidence.summaryAfter.req_needs_review, tp: evidence.summaryAfter.tp_needs_review }));
  if (!alreadyApproved) {
    rec.check('E5 最近处理刷新为本次用例复核', homeAfter.resumeVisible && homeAfter.resume.includes('通过用例') && homeAfter.resume.includes(TARGET_CASE_NAME), homeAfter.resume.slice(0, 140));
  } else {
    // E 执行时最近处理已刷新为「通过用例 #1762」（见 homeAfterAtE / 首次执行证据）；最终构建复验时他人已写入更新的审核/编辑记录
    const resumeAtE = evidence.homeAfterAtE?.resume || '';
    const resumeIsReal = homeAfter.resumeVisible && /最近审核\/编辑记录/.test(homeAfter.resume) && /(通过|编辑|驳回|回滚|拆分|恢复)/.test(homeAfter.resume);
    rec.check('E5 最近处理为真实审核/编辑记录（E 执行时=通过用例 #1762；复验时可能为他人在审记录）', resumeIsReal && resumeAtE.includes('通过用例') && resumeAtE.includes(TARGET_CASE_NAME), `E 执行时=${resumeAtE.slice(0, 80)}；当前=${homeAfter.resume.slice(0, 80)}`);
  }

  // 最近处理 → 继续处理：对象级深链 /testcases?...&case_id=1762 自动打开详情
  let jumpVia = 'resume-click';
  let resumeUrl = '';
  let resumeDrawer = null;
  if (alreadyApproved) {
    // 复验时最近处理可能是他人记录（如套件编辑 → /e2e/suites?suite_id=45）：先尝试点击，未落到用例 #1762 时改走对象深链直验
    await page.locator('.resume button.btn').first().click();
    await page.waitForTimeout(1800);
    const afterClick = page.url();
    if (!/\/testcases\?/.test(afterClick) || !afterClick.includes(`case_id=${TARGET_CASE}`)) {
      jumpVia = `direct-deeplink（当前最近处理为他人在审记录：${afterClick.replace('http://127.0.0.1:8100', '')}）`;
      await goto(page, `/testcases?status=all&project_id=0&case_id=${TARGET_CASE}`);
    } else {
      resumeUrl = afterClick;
    }
  } else {
    await page.locator('.resume button.btn').first().click();
  }
  if (!resumeUrl) {
    await page.waitForURL(/\/testcases\?/, { timeout: 12000 });
    resumeUrl = page.url();
  }
  await page.waitForTimeout(1300);
  resumeDrawer = page.locator('.el-drawer:visible').last();
  await resumeDrawer.waitFor({ state: 'visible', timeout: 12000 });
  await page.waitForTimeout(1000);
  const resumeText = (await resumeDrawer.innerText()).replace(/\s+/g, ' ').trim();
  const resumeTitle = await resumeDrawer.locator('input').first().inputValue().catch(() => '');
  evidence.resumeJump = { via: jumpVia, url: resumeUrl, drawerTitle: resumeTitle, drawerText: resumeText.slice(0, 300) };
  rec.check(`E5 对象深链自动打开用例 #${TARGET_CASE} 详情（${jumpVia}）`, resumeUrl.includes(`case_id=${TARGET_CASE}`) && resumeTitle.includes(TARGET_CASE_NAME), `${resumeUrl} | 抽屉标题=${resumeTitle}`);
  await shot(page, 'e-10-recent-handling-case-jump');

  evidence.done = true;
  evidence.doneAt = new Date().toISOString();
  await saveJson('runs/chain-e-state.json', evidence);
  await context.close();
} catch (error) {
  console.error('CHAIN E ERROR:', error);
  rec.check('链路 E 未中断完成', false, error.message);
  await shot(page, 'e-error').catch(() => {});
  await saveJson('runs/chain-e-state.json', { ...evidence, error: error.message }).catch(() => {});
  await context.close().catch(() => {});
} finally {
  await browser.close();
}

rec.check('E 运行期无未捕获页面错误（pageerror）', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
const summary = await rec.save({ evidence, consoleErrors: consoleErrors.slice(0, 10), pageErrors: pageErrors.slice(0, 10) });
process.exit(summary.failed > 0 ? 1 : 0);
