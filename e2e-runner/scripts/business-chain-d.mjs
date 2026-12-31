/**
 * 链路 D：首页待办 → 业务处理 → 首页统计刷新（沙箱 8100 真实 UI；最终版首页）。
 *
 * 执行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-d.mjs
 * 前置：链路 A 自有项目 project 15，待复核需求 #4070「通知渠道、发送时机与文案未定义」（needs_review/unknown）。
 *
 * 真实状态变更：首页待处理队列「待复核需求 → 去复核」→ 需求页按项目定位 #4070 → 详情抽屉「通过并锁定」→ 确认；
 * 记录操作前/后：首页待复核需求数字、队列、待办项、资产状态、NOW、最近处理、最近操作、API summary、ReviewRecord；
 * 刷新后保持；「最近处理 → 继续处理」对象级深链应直接打开该需求详情（方案 71 修复点）。
 * 说明：沙箱存在既有未解决异常（Web 历史失败），按 Signal Desk 设计 NOW 优先「当前未解决异常」，
 * 不会切到待复核需求——如实记录为预期行为；若行为不符则记 FAIL 并附证据。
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
  waitFor,
} from './business-chain-common.mjs';

const rec = new Recorder('D');
const statePath = path.join(OUT, 'runs', 'chain-d-state.json');
let state = {};
try {
  state = JSON.parse(await readFile(statePath, 'utf-8'));
} catch {
  state = {};
}
const evidence = { ...state };
// 目标待复核需求动态选取：优先 4070，已被处理则回退到项目 #15 其它待复核需求（当前 4054），兼容最终构建复跑
let TARGET_REQ = 4070;
let TARGET_TITLE = '通知渠道、发送时机与文案未定义';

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

function summarize(summary) {
  const a = summary.assets || {};
  const an = summary.executions?.anomalies || {};
  return {
    req_needs_review: a.requirements?.needs_review,
    req_approved: a.requirements?.approved,
    req_draft: a.requirements?.draft,
    tp_needs_review: a.testpoints?.needs_review,
    tc_needs_review: a.testcases?.needs_review,
    tc_approved: a.testcases?.approved,
    web_unresolved_ids: (an.web?.unresolved || []).map((r) => r.id),
    web_covered_ids: an.web?.covered_failed_ids || [],
    web_latest_failed: an.web?.latest_failed || null,
    api_unresolved_ids: (an.api?.unresolved || []).map((r) => r.id),
    api_latest_failed: an.api?.latest_failed || null,
    projects_total: a.projects?.total,
    has_anomalies_field: !!summary.executions?.anomalies,
    clar_pending: summary.clarifications?.pending,
    clar_general_open: summary.clarifications?.general_open,
    clar_actionable: summary.clarifications?.actionable,
    clar_by_scope: summary.clarifications?.by_scope,
    clar_general_by_scope: summary.clarifications?.general_by_scope,
    clar_by_scope_requirements: summary.clarifications?.by_scope_requirements,
    errors: summary.errors || [],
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
      kind: row.getAttribute('data-kind') || '',
      name: txt(row.querySelector('.q-name')),
      count: txt(row.querySelector('.q-count')),
      meta: txt(row.querySelector('.q-meta')),
      action: txt(row.querySelector('button.btn')),
      visible: visible(row),
      cls: row.className,
    }));
    return {
      url: location.pathname + location.search,
      nowBadge: txt(document.querySelector('.focus-badge')),
      nowTitle: txt(document.querySelector('.focus h2')),
      nowText: txt(document.querySelector('.focus')).slice(0, 700),
      queueHint: txt(document.querySelector('.queue .card-title .card-hint')),
      qTabs: [...document.querySelectorAll('.qtab')].map((e) => txt(e)),
      qRows: rows,
      assetChips: [...document.querySelectorAll('.st-chip')].filter(visible).map((e) => txt(e)),
      assetNote: txt(document.querySelector('.pipe-note')),
      resume: txt(document.querySelector('.resume')),
      resumeVisible: visible(document.querySelector('.resume')),
      execRows: [...document.querySelectorAll('.exec-row')].filter(visible).map((e) => ({ text: txt(e), aria: e.getAttribute('aria-label') || '', cls: e.className })),
      opRows: [...document.querySelectorAll('.op-row')].filter(visible).map((e) => ({ text: txt(e), aria: e.getAttribute('aria-label') || '' })),
      sigBars: [...document.querySelectorAll('.sig-bar')].map((e) => ({ cls: e.className, title: e.getAttribute('title') || '' })),
      signalLegend: txt(document.querySelector('.sig-legend')),
      rpills: [...document.querySelectorAll('.rpill')].map((e) => ({ text: txt(e), title: e.getAttribute('title') || '', cls: e.className })),
      pipeline: txt(document.querySelector('.pipeline-card')).slice(0, 900),
    };
  });
  ui.summary = summarize(await apiOk('/api/dashboard/summary'));
  if (label) await shot(page, `d-${label}.png`);
  return ui;
}

function parseCount(text) {
  const m = String(text || '').match(/(\d[\d,]*)/);
  return m ? Number(m[1].replace(/,/g, '')) : null;
}

function findQueueRow(home, name) {
  return home.qRows.find((r) => r.name === name) || null;
}

/** 稳定回首页：构建热更新瞬间可能短暂 404/空页，失败时 reload 重试一次。 */
async function gotoHome(page) {
  for (let i = 0; i < 3; i += 1) {
    await goto(page, '/');
    try {
      await page.waitForSelector('.focus-badge', { timeout: 12000 });
      await page.waitForSelector('.q-row, .q-empty', { timeout: 12000 });
      await page.waitForTimeout(1000);
      return;
    } catch {
      await page.reload({ waitUntil: 'domcontentloaded' }).catch(() => {});
      await page.waitForTimeout(1200);
    }
  }
  throw new Error('首页 .focus-badge 多次加载失败');
}

async function verifyD7(page, evidence, rec) {
// ---------- D7 队列其它入口落点：去恢复（应落测试点 stale 最多）/ 已通过需求待回溯（精确筛选） ----------
await gotoHome(page);
// 展开全部待办（恢复行默认折叠）
const expandBtn = page.locator('button[aria-label="查看全部待办"]').first();
if (await expandBtn.isVisible().catch(() => false)) {
  await expandBtn.click();
  await page.waitForTimeout(700);
}
const queueView = await page.evaluate(() => {
  const txt = (el) => (el?.innerText || '').replace(/\s+/g, ' ').trim();
  const visible = (el) => !!el && el.offsetParent !== null;
  return [...document.querySelectorAll('.q-row')].map((row) => ({
    name: txt(row.querySelector('.q-name')),
    count: txt(row.querySelector('.q-count')),
    meta: txt(row.querySelector('.q-meta')),
    action: txt(row.querySelector('button.btn')),
    visible: visible(row),
    titleAttr: row.querySelector('button.btn')?.getAttribute('title') || '',
  }));
});
const recoverRow = queueView.find((r) => r.name === '已失效资产待恢复');
const backtrackRow = queueView.find((r) => r.name === '已通过需求待回溯');
evidence.queueOtherEntries = { recoverRow, backtrackRow };
rec.check(
  'D7 「已失效资产待恢复」默认落点=测试点（stale 1015 > 需求 28），数字 1043 条',
  !!recoverRow && recoverRow.visible && recoverRow.action === '去恢复' && /测试点/.test(recoverRow.titleAttr) && recoverRow.count.includes('1043'),
  recoverRow ? `${recoverRow.count} | ${recoverRow.action} | title=${recoverRow.titleAttr.slice(0, 90)}` : '未找到',
);
if (recoverRow) {
  const recoverBtn = page.locator('.q-row').filter({ has: page.locator('.q-name', { hasText: '已失效资产待恢复' }) }).locator('button.btn').first();
  await recoverBtn.click();
  await page.waitForURL(/\/testpoints\?/, { timeout: 12000 });
  await page.waitForTimeout(1000);
  const recoverUrl = page.url();
  const p = new URL(recoverUrl).searchParams;
  const staleApi = await apiOk('/api/testpoints?review_status=all&stale=1&project_id=0&size=1');
  evidence.recoverLanding = { url: recoverUrl, api_total: staleApi.total, rows: await page.locator('tr.el-table__row').count() };
  rec.check(
    'D7 「去恢复」落点=/testpoints?review_status=all&stale=1（测试点已失效）且目标页条数=1015',
    p.get('review_status') === 'all' && p.get('stale') === '1' && staleApi.total === 1015 && evidence.recoverLanding.rows > 0,
    `${recoverUrl} | API total=${staleApi.total} | 行数=${evidence.recoverLanding.rows}`,
  );
  await shot(page, 'd-10-recover-landing-testpoints');
}

// 回溯落点：已通过 + 生效中 + 存在开放质疑点（方案 71 F-P1-10 精确筛选）
await gotoHome(page);
const expandBtn2 = page.locator('button[aria-label="查看全部待办"]').first();
if (await expandBtn2.isVisible().catch(() => false)) {
  await expandBtn2.click();
  await page.waitForTimeout(700);
}
const backtrackExpectedReqs = (await apiOk('/api/dashboard/summary')).clarifications?.by_scope_requirements?.on_approved;
const backtrackBtn = page.locator('.q-row').filter({ has: page.locator('.q-name', { hasText: '已通过需求待回溯' }) }).locator('button.btn').first();
await backtrackBtn.waitFor({ state: 'visible', timeout: 8000 });
const backtrackActionText = (await backtrackBtn.innerText()).replace(/\s+/g, ' ').trim();
await shot(page, 'd-11-queue-expanded');
await backtrackBtn.click();
await page.waitForURL(/\/requirements\?/, { timeout: 12000 });
await page.waitForTimeout(1200);
const backtrackUrl = page.url();
const bp = new URL(backtrackUrl).searchParams;
const btApi = await apiOk('/api/requirements?review_status=approved&stale=0&clarification_status=open&project_id=0&size=1');
const openCheckbox = page.locator('.toolbar .el-checkbox').filter({ hasText: '有开放质疑点' }).first();
const checked = await openCheckbox.locator('input').isChecked().catch(() => false);
const btRows = await page.locator('tr.el-table__row').count();
evidence.backtrackLanding = { url: backtrackUrl, action: backtrackActionText, expectedReqs: backtrackExpectedReqs, api_total: btApi.total, checkbox_checked: checked, rows: btRows };
rec.check(
  'D7 「已通过需求待回溯」按钮按需求数跳转且落点精确筛选（approved+stale=0+clarification_status=open）',
  backtrackActionText.includes(`${backtrackExpectedReqs} 条需求`) && bp.get('review_status') === 'approved' && bp.get('stale') === '0' && bp.get('clarification_status') === 'open' && btApi.total === backtrackExpectedReqs && checked && btRows > 0,
  `按钮=${backtrackActionText} | ${backtrackUrl} | API total=${btApi.total}（期望 ${backtrackExpectedReqs}）| 勾选=${checked} | 行数=${btRows}`,
);
await shot(page, 'd-12-backtrack-landing-requirements');

}

const browser = await launch();
const { context, page, consoleErrors, pageErrors } = await newPage(browser);

try {
  const aState = JSON.parse(await readFile(path.join(OUT, 'runs', 'chain-a-state.json'), 'utf-8'));
  const projectId = aState.forNextChains.projectId;
  evidence.projectId = projectId;
  if (!state.done) {
    // 动态选取自有项目当前待复核需求（#4070 已在首次 D 执行中通过 → 回退 #4054）
    const pendingOwn = (await apiOk(`/api/requirements?project_id=${projectId}&review_status=needs_review&stale=0&size=50`)).items || [];
    const pick = pendingOwn.find((r) => r.id === 4070) || pendingOwn[0] || null;
    if (!pick) throw new Error('自有项目 #15 没有待复核需求可用于链路 D（若已处理请使用 state.done 复核模式）');
    TARGET_REQ = pick.id;
    TARGET_TITLE = pick.title;
    evidence.target = { requirementId: TARGET_REQ, title: TARGET_TITLE };
    rec.check('D0 选定自有待复核需求（真实 needs_review/非失效）', true, `#${TARGET_REQ}「${TARGET_TITLE}」`);
  } else {
    TARGET_REQ = state.target?.requirementId || TARGET_REQ;
    TARGET_TITLE = state.target?.title || TARGET_TITLE;
    evidence.target = state.target || evidence.target;
    rec.check('D0 复用已完成记录的目标需求（不重复变更数据）', true, `#${TARGET_REQ}「${TARGET_TITLE}」`);
  }

  let before = null;
  let after = null;
  let afterRefresh = null;

  if (!state.done) {
    // ---------- D1 操作前：首页快照 + 待复核需求待办 ----------
    before = await readHome(page, '01-home-before');
    evidence.before = before;
    const reqRowBefore = findQueueRow(before, '待复核需求');
    rec.check('D1 首页待处理队列含「待复核需求」待办（真实数据）', !!reqRowBefore && (parseCount(reqRowBefore.count) || 0) > 0, reqRowBefore ? `${reqRowBefore.count} / ${reqRowBefore.action}` : '未找到');
    const beforeNum = {
      req_needs_review: before.summary.req_needs_review,
      req_approved: before.summary.req_approved,
      tp_needs_review: before.summary.tp_needs_review,
      tc_needs_review: before.summary.tc_needs_review,
      queue_req: parseCount(reqRowBefore?.count),
      now: before.nowTitle,
      resume: before.resume,
    };
    evidence.beforeNum = beforeNum;
    rec.check('D1 首页数字与 /api/dashboard/summary 同源一致（待复核需求）', beforeNum.queue_req === before.summary.req_needs_review, `队列=${beforeNum.queue_req} / summary=${before.summary.req_needs_review}`);
    rec.check('D1 当前未解决异常优先：NOW 指向执行失败（非待复核需求）', /执行|未解决/.test(before.nowBadge + before.nowTitle), `${before.nowBadge} | ${before.nowTitle}`);
    rec.check('D1 前端已接入全量异常判定（summary.executions.anomalies）', before.summary.has_anomalies_field, `unresolved=${before.summary.web_unresolved_ids.length} covered=${JSON.stringify(before.summary.web_covered_ids)}`);
    const reqDetailBefore = await apiOk(`/api/requirements/${TARGET_REQ}`);
    const openClars = (reqDetailBefore.clarifications || []).filter((c) => !['resolved', 'closed'].includes(c.status));
    const openFiveKind = openClars.filter((c) => c.kind !== 'general').length;
    const openGeneral = openClars.filter((c) => c.kind === 'general').length;
    evidence.targetClarifications = { total_open: openClars.length, five_kind: openFiveKind, general: openGeneral, kinds: openClars.map((c) => `${c.kind}/${c.status}`) };
    const govRowBefore = findQueueRow(before, '开放质疑点');
    const recoverRowBefore = findQueueRow(before, '已通过需求待回溯');
    evidence.governanceBefore = { meta: govRowBefore?.meta || '', recoverCount: recoverRowBefore?.count || '', recoverAction: recoverRowBefore?.action || '' };
    evidence.pipelineBefore = before.pipeline || '';
    rec.check('D1 首页质疑点/回溯数据可读（开放质疑点 5 类 / 当前可处理 / 已通过需求待回溯）', !!govRowBefore && /总量/.test(govRowBefore.meta || '') && /当前可处理/.test(govRowBefore.meta || ''), `${govRowBefore?.name || ''} ${govRowBefore?.count || ''} | ${govRowBefore?.meta || ''} | 回溯=${recoverRowBefore?.count || ''} ${recoverRowBefore?.action || ''}`);

    // 待办行可能折叠：不可见则先展开全部待办
    let row = page.locator('.q-row').filter({ has: page.locator('.q-name', { hasText: '待复核需求' }) }).first();
    if (!(await row.isVisible().catch(() => false))) {
      const expand = page.locator('button[aria-label="查看全部待办"], .queue-toggle-all').first();
      if (await expand.isVisible().catch(() => false)) await expand.click();
      await page.waitForTimeout(500);
    }
    await row.waitFor({ state: 'visible', timeout: 8000 });
    const actionBtn = row.locator('button.btn').first();
    const actionLabel = (await actionBtn.innerText()).replace(/\s+/g, ' ').trim();
    await actionBtn.click();
    await page.waitForURL(/\/requirements\?/, { timeout: 12000 });
    await page.waitForTimeout(900);
    const landingUrl = page.url();
    const landingParams = new URL(landingUrl).searchParams;
    evidence.landing = { url: landingUrl, actionLabel, review_status: landingParams.get('review_status'), stale: landingParams.get('stale'), project_id: landingParams.get('project_id') };
    rec.check('D2 首页「去复核」落点正确：/requirements?review_status=needs_review&stale=0', landingParams.get('review_status') === 'needs_review' && landingParams.get('stale') === '0', landingUrl);
    await shot(page, 'd-02-requirements-landing');

    // 按项目定位自有待复核需求 #4070（待复核列表默认全部项目）
    await page.waitForSelector('tr.el-table__row', { timeout: 15000 });
    const projSelect = page.locator('.toolbar .el-select').first();
    await pickSelect(page, projSelect, PROJECT_NAME);
    await page.waitForTimeout(900);
    const reqRow = page.locator('tr.el-table__row').filter({ hasText: TARGET_TITLE }).first();
    await reqRow.waitFor({ state: 'visible', timeout: 12000 });
    const reqRowText = (await reqRow.innerText()).replace(/\s+/g, ' ');
    evidence.requirementRowBefore = reqRowText;
    rec.check('D2 需求页按项目定位到自有待复核需求', reqRowText.includes(TARGET_TITLE) && /待复核/.test(reqRowText), reqRowText.slice(0, 140));
    await shot(page, 'd-03-requirements-project-filter');

    await reqRow.getByRole('button', { name: '详情', exact: true }).click();
    const drawer = page.locator('.el-drawer:visible').last();
    await drawer.waitFor({ state: 'visible', timeout: 10000 });
    await page.waitForTimeout(900);
    const drawerTextBefore = (await drawer.innerText()).replace(/\s+/g, ' ').trim();
    evidence.drawerBefore = drawerTextBefore.slice(0, 500);
    rec.check('D3 需求详情抽屉打开（待复核，可就地复核）', drawerTextBefore.includes('通过并锁定') && /待复核|草稿/.test(drawerTextBefore), drawerTextBefore.slice(0, 120));
    await shot(page, 'd-04-requirement-detail-before');

    // 真实业务处理：通过并锁定 → 确认
    const beforeDetail = await apiOk(`/api/requirements/${TARGET_REQ}`);
    evidence.reqBefore = { review_status: beforeDetail.requirement?.review_status, locked: beforeDetail.requirement?.locked };
    await drawer.getByRole('button', { name: '通过并锁定', exact: true }).click();
    const box = page.locator('.el-message-box').last();
    await box.waitFor({ state: 'visible', timeout: 10000 });
    const confirmText = (await box.innerText()).replace(/\s+/g, ' ').trim();
    await box.getByRole('button', { name: '确认通过', exact: true }).click();
    await page.waitForTimeout(700);
    evidence.confirmText = confirmText;
    rec.check('D3 复核二次确认弹窗（通过并锁定后果说明）', /锁定/.test(confirmText), confirmText.slice(0, 130));
    const afterDetail = await waitFor('需求 #4070 审核通过落库', async () => {
      const d = await apiOk(`/api/requirements/${TARGET_REQ}`);
      return d.requirement?.review_status === 'approved' ? d : null;
    }, { timeout: 15000, interval: 500 });
    evidence.reqAfter = { review_status: afterDetail.requirement?.review_status, locked: afterDetail.requirement?.locked };
    rec.check('D3 需求状态 needs_review→approved 且锁定', afterDetail.requirement?.review_status === 'approved' && afterDetail.requirement?.locked === true, JSON.stringify(evidence.reqAfter));
    const reqRecords = await apiOk(`/api/review-records?target_type=requirement&target_id=${TARGET_REQ}&limit=10`);
    const recItems = Array.isArray(reqRecords) ? reqRecords : reqRecords.items || [];
    evidence.reviewRecords = recItems.map((r) => ({ id: r.id, action: r.action, reviewer: r.reviewer, created_at: r.created_at }));
    rec.check('D3 写 ReviewRecord 审计（approve）', recItems.some((r) => r.action === 'approve'), `records=${recItems.length}`);
    await shot(page, 'd-05-after-approval-drawer');
    // 连续复核流可能自动打开下一条待复核需求；关闭抽屉
    await page.keyboard.press('Escape');
    await page.waitForTimeout(500);
    if (await page.locator('.el-drawer:visible').count()) {
      const closeBtn = page.locator('.el-drawer__close-btn:visible').last();
      if (await closeBtn.isVisible().catch(() => false)) await closeBtn.click();
    }
    await waitFor('详情抽屉关闭', async () => (await page.locator('.el-drawer:visible').count()) === 0, { timeout: 8000, interval: 300 }).catch(() => {});

    // ---------- D4 返回首页：统计/队列/NOW/最近处理 刷新 ----------
    after = await readHome(page, '06-home-after');
    evidence.after = after;
    const reqRowAfter = findQueueRow(after, '待复核需求');
    const afterNum = {
      req_needs_review: after.summary.req_needs_review,
      req_approved: after.summary.req_approved,
      tp_needs_review: after.summary.tp_needs_review,
      tc_needs_review: after.summary.tc_needs_review,
      queue_req: parseCount(reqRowAfter?.count),
      queue_tc: parseCount(findQueueRow(after, '待复核用例')?.count),
      queue_tp: parseCount(findQueueRow(after, '待复核测试点')?.count),
      now: after.nowTitle,
      resume: after.resume,
      workHint: after.queueHint,
    };
    evidence.afterNum = afterNum;
    rec.check('D4 首页「待复核需求」数字 -1（队列与 summary 同步刷新）', afterNum.queue_req === beforeNum.queue_req - 1 && afterNum.req_needs_review === beforeNum.req_needs_review - 1, `队列 ${beforeNum.queue_req}→${afterNum.queue_req}；summary ${beforeNum.req_needs_review}→${afterNum.req_needs_review}`);
    rec.check('D4 已通过需求 +1（复核结果进入资产账）', afterNum.req_approved === beforeNum.req_approved + 1, `${beforeNum.req_approved}→${afterNum.req_approved}`);
    rec.check('D4 无关数字保持稳定（待复核用例/测试点）', afterNum.queue_tc === beforeNum.tc_needs_review && afterNum.queue_tp === beforeNum.tp_needs_review, `用例 ${afterNum.queue_tc}；测试点 ${afterNum.queue_tp}`);
    rec.check('D4 首页数字与 API summary 同源一致（刷新后）', afterNum.queue_req === after.summary.req_needs_review && afterNum.req_approved === after.summary.req_approved, `队列=${afterNum.queue_req} summary=${after.summary.req_needs_review}`);
    rec.check('D4 最近处理刷新为本次需求复核（真实审核记录）', after.resumeVisible && after.resume.includes('通过需求') && after.resume.includes(TARGET_TITLE), after.resume.slice(0, 130));
    rec.check('D4 NOW 保持当前未解决异常（异常优先，不切到待复核需求—设计如此）', after.nowTitle === beforeNum.now || /执行|未解决/.test(after.nowBadge + after.nowTitle), `before=${beforeNum.now} | after=${after.nowTitle}`);
    rec.check('D4 未解决异常集合未因本次复核改变（我方已覆盖失败 #134 不计入）', JSON.stringify(after.summary.web_unresolved_ids) === JSON.stringify(before.summary.web_unresolved_ids) && !after.summary.web_unresolved_ids.includes(134) && after.summary.web_covered_ids.includes(134), `unresolved=${JSON.stringify(after.summary.web_unresolved_ids)} covered=${JSON.stringify(after.summary.web_covered_ids)}`);

    // 治理/回溯联动：需求状态变更 → by_scope 分域迁移（needs_review → approved），当前可处理/回溯数字刷新
    const beforeClar = before.summary;
    const afterClar = after.summary;
    const govRowAfter = findQueueRow(after, '开放质疑点');
    const recoverRowAfter = findQueueRow(after, '已通过需求待回溯');
    const expectedOnApprovedQual = ((afterClar.clar_by_scope?.on_approved ?? 0) + (afterClar.clar_general_by_scope?.on_approved ?? 0));
    const expectedOnApprovedReq = afterClar.clar_by_scope_requirements?.on_approved;
    evidence.governanceAfter = { meta: govRowAfter?.meta || '', recoverCount: recoverRowAfter?.count || '', recoverAction: recoverRowAfter?.action || '' };
    evidence.clarBefore = { actionable: beforeClar.clar_actionable, by_scope: beforeClar.clar_by_scope, general_by_scope: beforeClar.clar_general_by_scope, by_scope_requirements: beforeClar.clar_by_scope_requirements };
    evidence.clarAfter = { actionable: afterClar.clar_actionable, by_scope: afterClar.clar_by_scope, general_by_scope: afterClar.clar_general_by_scope, by_scope_requirements: afterClar.clar_by_scope_requirements };
    rec.check(
      'D4 治理分域联动：待复核→已通过（by_scope_requirements on_needs_review -1 / on_approved +1）',
      beforeClar.clar_by_scope_requirements?.on_needs_review != null && afterClar.clar_by_scope_requirements?.on_needs_review === beforeClar.clar_by_scope_requirements.on_needs_review - 1 && afterClar.clar_by_scope_requirements?.on_approved === beforeClar.clar_by_scope_requirements.on_approved + 1,
      `by_scope_requirements: on_needs_review ${beforeClar.clar_by_scope_requirements?.on_needs_review}→${afterClar.clar_by_scope_requirements?.on_needs_review}；on_approved ${beforeClar.clar_by_scope_requirements?.on_approved}→${afterClar.clar_by_scope_requirements?.on_approved}`,
    );
    rec.check(
      'D4 治理口径联动：当前可处理/开放质疑点按分域变化（5 类 actionable −打开的五类质疑点）',
      afterClar.clar_actionable === beforeClar.clar_actionable - openFiveKind && afterClar.clar_by_scope?.on_needs_review === beforeClar.clar_by_scope?.on_needs_review - openFiveKind && afterClar.clar_by_scope?.on_approved === beforeClar.clar_by_scope?.on_approved + openFiveKind,
      `actionable ${beforeClar.clar_actionable}→${afterClar.clar_actionable}（open 5类=${openFiveKind}）；by_scope.on_needs_review ${beforeClar.clar_by_scope?.on_needs_review}→${afterClar.clar_by_scope?.on_needs_review}；on_approved ${beforeClar.clar_by_scope?.on_approved}→${afterClar.clar_by_scope?.on_approved}`,
    );
    rec.check(
      'D4 治理口径联动：信息不足（general）分域迁移（on_needs_review −general / on_approved +general）',
      openGeneral === 0 ? true : afterClar.clar_general_by_scope?.on_needs_review === beforeClar.clar_general_by_scope?.on_needs_review - openGeneral && afterClar.clar_general_by_scope?.on_approved === beforeClar.clar_general_by_scope?.on_approved + openGeneral,
      `general: on_needs_review ${beforeClar.clar_general_by_scope?.on_needs_review}→${afterClar.clar_general_by_scope?.on_needs_review}；on_approved ${beforeClar.clar_general_by_scope?.on_approved}→${afterClar.clar_general_by_scope?.on_approved}（本次 general=${openGeneral}）`,
    );
    rec.check(
      'D4 首页回溯行（已通过需求待回溯）随分域刷新：开放质疑点与去确认需求数 +本次迁移量',
      recoverRowAfter && recoverRowAfter.count.includes(`${expectedOnApprovedQual} 条`) && recoverRowAfter.action.includes(`${expectedOnApprovedReq} 条需求`),
      `回溯行 ${beforeClar.clar_by_scope?.on_approved + (beforeClar.clar_general_by_scope?.on_approved ?? 0)}→${expectedOnApprovedQual} 条开放质疑点；需求 ${evidence.governanceBefore.recoverAction} → ${recoverRowAfter?.count} / ${recoverRowAfter?.action}`,
    );
    rec.check(
      'D4 首页质疑点行文本与 summary 一致（总量不变、当前可处理刷新）',
      !!govRowAfter && govRowAfter.meta.includes(`当前可处理 ${(afterClar.clar_actionable ?? 0) + (afterClar.clar_general_by_scope?.on_needs_review ?? 0)}`),
      govRowAfter?.meta || '',
    );
    evidence.assetChipsBefore = before.assetChips;
    evidence.assetChipsAfter = after.assetChips;

    // 最近操作 Tab：真实审核记录进入列表
    await page.locator('#ops-tab').click();
    await page.waitForTimeout(900);
    const ops = await page.evaluate(() =>
      [...document.querySelectorAll('.op-row')]
        .filter((e) => e.offsetParent !== null)
        .map((e) => ({ text: (e.innerText || '').replace(/\s+/g, ' ').trim(), aria: e.getAttribute('aria-label') || '' })),
    );
    evidence.opsRows = ops;
    rec.check('D4 「最近操作」出现本次通过需求记录', ops.some((r) => r.text.includes(TARGET_TITLE)), ops[0]?.text || '（空）');
    await shot(page, 'd-07-home-after-ops-tab');

    // ---------- D5 刷新保持 ----------
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('.focus-badge', { timeout: 20000 });
    await page.waitForSelector('.q-row, .q-empty', { timeout: 20000 });
    await page.waitForTimeout(1300);
    afterRefresh = await readHome(page, '08-home-after-refresh');
    evidence.afterRefresh = afterRefresh;
    const reqRowRefresh = findQueueRow(afterRefresh, '待复核需求');
    const refreshNum = {
      req_needs_review: afterRefresh.summary.req_needs_review,
      req_approved: afterRefresh.summary.req_approved,
      queue_req: parseCount(reqRowRefresh?.count),
      now: afterRefresh.nowTitle,
      resume: afterRefresh.resume,
    };
    evidence.refreshNum = refreshNum;
    rec.check('D5 刷新后数字保持（待复核需求 -1 / 已通过 +1）', refreshNum.queue_req === afterNum.queue_req && refreshNum.req_needs_review === afterNum.req_needs_review && refreshNum.req_approved === afterNum.req_approved, `队列=${refreshNum.queue_req} needs_review=${refreshNum.req_needs_review} approved=${refreshNum.req_approved}`);
    rec.check('D5 刷新后最近处理保持（真实持久化自 ReviewRecord）', afterRefresh.resumeVisible && afterRefresh.resume.includes(TARGET_TITLE), afterRefresh.resume.slice(0, 120));
    rec.check('D5 刷新后 NOW 保持当前未解决异常', (afterRefresh.nowBadge + afterRefresh.nowTitle).includes('未解决') || afterRefresh.nowTitle === afterNum.now, `${afterRefresh.nowBadge} | ${afterRefresh.nowTitle}`);
    const govRowRefresh = findQueueRow(afterRefresh, '开放质疑点');
    const recoverRowRefresh = findQueueRow(afterRefresh, '已通过需求待回溯');
    rec.check(
      'D5 刷新后质疑点/回溯数字保持（当前可处理 / 已通过需求待回溯）',
      !!govRowRefresh && govRowRefresh.meta.includes(`当前可处理 ${(afterRefresh.summary.clar_actionable ?? 0) + (afterRefresh.summary.clar_general_by_scope?.on_needs_review ?? 0)}`) && !!recoverRowRefresh && recoverRowRefresh.count.includes(`${(afterRefresh.summary.clar_by_scope?.on_approved ?? 0) + (afterRefresh.summary.clar_general_by_scope?.on_approved ?? 0)} 条`),
      `${govRowRefresh?.meta || ''} | 回溯 ${recoverRowRefresh?.count || ''}`,
    );

    // ---------- D6 最近处理 → 继续处理：对象级深链（方案 71 修复点） ----------
    await page.locator('.resume button.btn').first().click();
    await page.waitForURL(/\/requirements\?/, { timeout: 12000 });
    await page.waitForTimeout(1200);
    const resumeUrl = page.url();
    evidence.resumeJump = { url: resumeUrl };
    const resumeDrawer = page.locator('.el-drawer:visible').last();
    await resumeDrawer.waitFor({ state: 'visible', timeout: 12000 });
    await page.waitForTimeout(900);
    const resumeTitle = await resumeDrawer.locator('input').first().inputValue().catch(() => '');
    evidence.resumeJump.drawerTitle = resumeTitle;
    evidence.resumeJump.drawerText = (await resumeDrawer.innerText()).replace(/\s+/g, ' ').trim().slice(0, 300);
    rec.check(`D6 「继续处理」直达对象深链并自动打开需求 #${TARGET_REQ} 详情`, resumeUrl.includes(`requirement_id=${TARGET_REQ}`) && resumeTitle.includes(TARGET_TITLE), `${resumeUrl} | 抽屉标题=${resumeTitle}`);
    await shot(page, 'd-09-recent-handling-object-jump');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(400);

    // ---------- D7 队列其它入口落点（去恢复 / 已通过需求待回溯） ----------
    await verifyD7(page, evidence, rec);

    evidence.done = true;
    evidence.doneAt = new Date().toISOString();
    await saveJson('runs/chain-d-state.json', evidence);
  } else {
    rec.check('D 已完成（复用历史状态，不重复变更数据）', true, `doneAt=${state.doneAt}；目标=#${TARGET_REQ}「${TARGET_TITLE}」`);
    const cur = await readHome(page, '10-home-recheck');
    evidence.recheck = cur;
    // D/E 执行时最近处理已证刷新为「通过需求 #4054」→ E 后为「通过用例 #1762」；复用复验时 e2e-designer 已恢复活动，
    // 其套件编辑记录可能成为最新——故这里核验「真实审核/编辑记录存在」；D/E 执行时快照保留在 chain-d-state / chain-e-state。
    const resumeIsReal = cur.resumeVisible && /最近审核\/编辑记录/.test(cur.resume) && /(通过|编辑|驳回|回滚|拆分|恢复)/.test(cur.resume) && !/暂无/.test(cur.resume);
    rec.check('D 复核：最近处理为真实审核/编辑记录（D 执行时=通过需求 #4054，E 后=通过用例 #1762；复验时可能为他人在审记录）', resumeIsReal, cur.resume.slice(0, 140));
    rec.check(
      'D 复核：待复核需求数字与完成时一致（队列=summary）',
      parseCount(findQueueRow(cur, '待复核需求')?.count) === evidence.afterNum?.queue_req && cur.summary.req_needs_review === evidence.afterNum?.req_needs_review,
      `当前队列=${parseCount(findQueueRow(cur, '待复核需求')?.count)} / summary=${cur.summary.req_needs_review} / 记录=${evidence.afterNum?.queue_req}`,
    );
    rec.check(
      'D 复核：已通过需求 / 待复核用例 / 已通过用例与完成时一致',
      cur.summary.req_approved === evidence.afterNum?.req_approved && cur.summary.tc_needs_review === 216 && cur.summary.tc_approved === 1477,
      `已通过需求=${cur.summary.req_approved}（记录 ${evidence.afterNum?.req_approved}）；待复核用例=${cur.summary.tc_needs_review}；已通过用例=${cur.summary.tc_approved}`,
    );
    rec.check(
      'D 复核：我方已覆盖失败 #134 不计入未解决、仍在 covered（不受他人新 run 影响）',
      !cur.summary.web_unresolved_ids.includes(134) && cur.summary.web_covered_ids.includes(134),
      `unresolved=${cur.summary.web_unresolved_ids.length} 项（最新 #${cur.summary.web_unresolved_ids[0]}）；covered=${JSON.stringify(cur.summary.web_covered_ids)}`,
    );
    const govRowCur = findQueueRow(cur, '开放质疑点');
    const recRowCur = findQueueRow(cur, '已通过需求待回溯');
    const expectedGov = `${(cur.summary.clar_actionable ?? 0) + (cur.summary.clar_general_by_scope?.on_needs_review ?? 0)} 条`;
    rec.check(
      'D 复核：首页质疑点/回溯行与 summary 同源一致（当前可处理 207 / 回溯 134 条 / 82 条需求）',
      !!govRowCur && govRowCur.meta.includes(`当前可处理 ${expectedGov}`) && cur.summary.clar_by_scope_requirements?.on_approved === 82 && cur.summary.clar_general_by_scope?.on_approved === 14 && !!recRowCur && recRowCur.count.includes('134 条') && recRowCur.action.includes('82 条需求'),
      `${govRowCur?.meta || ''} | 回溯 ${recRowCur?.count || ''} ${recRowCur?.action || ''}`,
    );
    // 刷新保持复核
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('.focus-badge', { timeout: 20000 });
    await page.waitForSelector('.q-row, .q-empty', { timeout: 20000 });
    await page.waitForTimeout(1200);
    const curReload = await readHome(page, '11-home-recheck-reload');
    evidence.recheckReload = curReload;
    rec.check(
      'D 复核：刷新后待复核需求/最近处理保持',
      parseCount(findQueueRow(curReload, '待复核需求')?.count) === evidence.afterNum?.queue_req && curReload.resumeVisible && /最近审核\/编辑记录/.test(curReload.resume),
      `队列=${parseCount(findQueueRow(curReload, '待复核需求')?.count)}；最近处理=${curReload.resume.slice(0, 100)}`,
    );
    await verifyD7(page, evidence, rec);
  }
  await context.close();
} catch (error) {
  console.error('CHAIN D ERROR:', error);
  rec.check('链路 D 未中断完成', false, error.message);
  await shot(page, 'd-error').catch(() => {});
  await saveJson('runs/chain-d-state.json', { ...evidence, error: error.message }).catch(() => {});
  await context.close().catch(() => {});
} finally {
  await browser.close();
}

rec.check('D 运行期无未捕获页面错误（pageerror）', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | '));
const summary = await rec.save({ evidence, consoleErrors: consoleErrors.slice(0, 10), pageErrors: pageErrors.slice(0, 10) });
process.exit(summary.failed > 0 ? 1 : 0);
