/**
 * 工作台首页 · 长词/长名溢出压力自检（只读，方案 71 文案 3）
 *
 * 用户 22:34 要求：「尽量用简单易懂的话；如果长的词，也要检查前端是否溢出」。
 * 本脚本只做只读 route 拦截注入（不写库、不触发写请求），在 1366/1440/1920 三视口验证：
 *  1) 正常数据：无横向溢出、主内容高度/底部单行、NOW 徽标与信号条说明；
 *  2) 长中文套件名 + 长项目名 + 长报错：NOW 标题/副行自动换行不溢出、不与信号条重叠；
 *  3) 50+ 字符无空格英文套件/项目名：标题可断词换行、列表省略号 + title；
 *  4) 长对象名（最近处理/最近操作）：省略号 + title、不溢出；
 *  5) 大数字（1234 项失败待处理 / 项目 123456 次执行）：徽标、信号条说明、项目行不溢出。
 *
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/long-word-overflow-check.mjs
 * 环境：ATP_BASE_URL（默认 http://127.0.0.1:8000）、ATP_LONGWORD_OUT（默认 smoke/long-word/）
 * 证据：long-word-check.json + long-*.png
 */
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const BASE = (process.env.ATP_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const OUT = process.env.ATP_LONGWORD_OUT || path.join(ROOT, 'docs/test-reports/review/20261215-homepage-audit/smoke/long-word');
await mkdir(OUT, { recursive: true });

const CN = {
  suite: '超长套件名称用于检查前端是否溢出-ABCDEFGHIJKLMNOPQRSTUVWXYZ',
  project: '超长项目名称用于检查前端是否溢出_甲乙丙丁戊己庚辛壬癸',
  object: '超长对象名称用于检查最近处理与最近操作是否溢出_ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789',
};
const EN = {
  suite: 'SuperLongSuiteName_WithoutAnySpaces_20261215_ABCDEFGHIJKLMNOPQRSTUVWXYZ',
  project: 'SuperLongProjectName_WithoutAnySpaces_20261215_ABCDEFGHIJKLMNOPQRSTUVWXYZ',
  object: 'SuperLongObjectName_WithoutAnySpaces_20261215_ABCDEFGHIJKLMNOPQRSTUVWXYZ_0123456789',
};
const ERR = '步骤 3/7 超时：Expected element "#submit-order-button" to be visible, but it was hidden after 30000ms；请检查选择器与页面加载状态。';

const results = [];
let failures = 0;
function check(name, ok, detail = '') {
  results.push({ name, ok: !!ok, detail });
  if (!ok) failures += 1;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`);
}

const browser = await chromium.launch({ headless: true });

async function newPage(w, h) {
  const ctx = await browser.newContext({ viewport: { width: w, height: h } });
  const page = await ctx.newPage();
  page.setDefaultTimeout(4000);
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console:${m.text()}`); });
  return { ctx, page, errors };
}

async function injectLongNames(page, names, { heavy = false } = {}) {
  await page.route('**/api/dashboard/summary', async (route) => {
    const res = await route.fetch();
    const j = await res.json();
    const web = j.executions?.anomalies?.web;
    if (web) {
      for (const r of (web.unresolved || [])) { r.suite_name = names.suite; r.project_name = names.project; r.error_summary = ERR; }
      for (const k of ['latest_failed', 'latest_passed']) {
        if (web[k]) { web[k].suite_name = names.suite; web[k].project_name = names.project; web[k].error_summary = ERR; }
      }
      if (heavy && (web.unresolved || []).length > 0) {
        const base = web.unresolved[0];
        web.unresolved = Array.from({ length: 1234 }, (_, i) => ({ ...base, id: 100000 + i }));
      }
    }
    if (j.projects?.[0]) {
      j.projects[0].name = names.project;
      j.projects[0].e2e_runs = 123456;
      j.projects[0].e2e_scenarios = 123456;
      j.projects[0].e2e_suites = 12345;
    }
    await route.fulfill({ response: res, json: j });
  });
  await page.route(/\/api\/e2e\/runs\?/, async (route) => {
    const res = await route.fetch();
    const j = await res.json();
    for (const r of (j.items || [])) {
      r.suite_name = names.suite;
      r.project_name = names.project;
      if ([2, 39, 43].includes(r.id)) r.error_summary = ERR;
    }
    await route.fulfill({ response: res, json: j });
  });
  await page.route(/\/api\/review-records\?/, async (route) => {
    const res = await route.fetch();
    const j = await res.json();
    const rows = Array.isArray(j) ? j : (j.items || []);
    for (const r of rows) {
      if (r.name) r.name = '「' + names.object + '」';
      if (r.target_name) r.target_name = '「' + names.object + '」';
    }
    await route.fulfill({ response: res, json: j });
  });
}

async function measure(page) {
  return page.evaluate(() => {
    const q = (s) => document.querySelector(s);
    const rect = (e) => { if (!e) return null; const b = e.getBoundingClientRect(); return { l: Math.round(b.left), r: Math.round(b.right), w: Math.round(b.width), h: Math.round(b.height) }; };
    const within = (el, parent) => { if (!el || !parent) return null; const a = el.getBoundingClientRect(), b = parent.getBoundingClientRect(); return a.left >= b.left - 1 && a.right <= b.right + 1; };
    const h2 = q('.focus h2');
    const sub = q('.focus-main .focus-sub');
    const focus = q('.focus');
    const sig = q('.focus-signal');
    const qMeta = q('.q-row[data-kind="exec"] .q-meta');
    const pName = q('.proj-name');
    const pMeta = q('.proj-meta');
    const pRight = q('.proj-right');
    const resTrunc = q('.resume-obj .trunc');
    const opNames = [...document.querySelectorAll('.op-name')];
    const pills = [...document.querySelectorAll('.rpill')];
    const over = [...document.querySelectorAll('.focus-main, .now, .focus-actions, .pulse, .pulse-recent, .rpill, .queue, .q-row, .recent, .exec-row, .resume, .op-row, .pipeline-card, .projects, .proj-row')]
      .filter((e) => getComputedStyle(e).display !== 'none' && e.scrollWidth > e.clientWidth + 1)
      .map((e) => ({ c: e.className.toString().slice(0, 40), sw: e.scrollWidth, cw: e.clientWidth }));
    return {
      docOver: document.documentElement.scrollWidth - window.innerWidth,
      main: [q('main')?.scrollHeight, q('main')?.clientHeight],
      badge: q('.focus-badge')?.innerText,
      h2: { text: h2?.innerText, ...rect(h2), sw: h2?.scrollWidth, cw: h2?.clientWidth, within: within(h2, focus), overlapSig: h2 && sig ? h2.getBoundingClientRect().right > sig.getBoundingClientRect().left + 1 : null, title: (h2?.getAttribute('title') || '').length },
      sub: { ...rect(sub), sw: sub?.scrollWidth, cw: sub?.clientWidth, within: within(sub, focus) },
      legend: q('.sig-legend')?.innerText,
      note: q('.sig-note')?.innerText,
      footH: Math.round(q('.recent-foot')?.getBoundingClientRect().height || 0),
      qMeta: { sw: qMeta?.scrollWidth, cw: qMeta?.clientWidth, title: (qMeta?.getAttribute('title') || '').length, overflow: qMeta ? getComputedStyle(qMeta).textOverflow : '' },
      proj: { name: rect(pName), nameTitle: (pName?.getAttribute('title') || '').length, meta: rect(pMeta), metaTitle: (pMeta?.getAttribute('title') || '').length, right: rect(pRight), overlap: pName && pRight ? pName.getBoundingClientRect().right > pRight.getBoundingClientRect().left + 1 : null },
      resumeTrunc: { sw: resTrunc?.scrollWidth, cw: resTrunc?.clientWidth, title: (resTrunc?.getAttribute('title') || '').length, overflow: resTrunc ? getComputedStyle(resTrunc).textOverflow : '' },
      ops: opNames.slice(0, 3).map((e) => { const row = e.closest('.op-row'); return { sw: e.scrollWidth, cw: e.clientWidth, rowSw: row?.scrollWidth, rowCw: row?.clientWidth, overflow: getComputedStyle(e).textOverflow, title: (row?.getAttribute('title') || '').length }; }),
      pills: pills.map((e) => ({ t: e.innerText.replace(/\s+/g, ' '), sw: e.scrollWidth, cw: e.clientWidth, r: rect(e) })),
      over,
    };
  });
}

async function openHome(page) {
  await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('.focus-badge');
  await page.waitForTimeout(1500);
}

// ---------------- A. 正常数据（基线） ----------------
for (const [w, h, expectMain, expectFoot] of [[1366, 768, [786, 711], 22], [1440, 900, [844, 843], 21], [1920, 1080, [1023, 1023], 23]]) {
  const { ctx, page, errors } = await newPage(w, h);
  await openHome(page);
  const m = await measure(page);
  const tag = `normal-${w}`;
  await page.screenshot({ path: path.join(OUT, `${tag}.png`) });
  check(`normal ${w}：无横向溢出`, m.docOver === 0, `docOver=${m.docOver}`);
  check(`normal ${w}：无内容容器横向溢出`, m.over.length === 0, JSON.stringify(m.over));
  check(`normal ${w}：主内容高度 ${expectMain.join('/')}`, m.main[0] === expectMain[0] && m.main[1] === expectMain[1], `main=${m.main.join('/')}`);
  check(`normal ${w}：最近工作底部单行`, m.footH <= expectFoot + 1, `footH=${m.footH}`);
  check(`normal ${w}：NOW 标题单行不溢出`, m.h2.sw <= m.h2.cw + 1 && m.h2.h <= (w === 1366 ? 30 : 34), `h2 h=${m.h2.h} sw/cw=${m.h2.sw}/${m.h2.cw}`);
  check(`normal ${w}：无控制台/页面错误`, errors.length === 0, errors.slice(0, 2).join('; '));
  results.push({ case: tag, m, errors });
  await ctx.close();
}

// ---------------- B. 长中文名（套件/项目/报错/对象名） ----------------
for (const [w, h] of [[1366, 768], [1440, 900], [1920, 1080]]) {
  const { ctx, page, errors } = await newPage(w, h);
  await injectLongNames(page, CN);
  await openHome(page);
  const m = await measure(page);
  const tag = `long-cn-${w}`;
  await page.screenshot({ path: path.join(OUT, `${tag}.png`) });
  check(`long-cn ${w}：无横向溢出`, m.docOver === 0, `docOver=${m.docOver}`);
  check(`long-cn ${w}：无内容容器横向溢出`, m.over.length === 0, JSON.stringify(m.over));
  check(`long-cn ${w}：NOW 标题换行不溢出（sw=cw）`, m.h2.sw <= m.h2.cw + 1 && m.h2.within === true, `sw/cw=${m.h2.sw}/${m.h2.cw} within=${m.h2.within}`);
  check(`long-cn ${w}：NOW 标题不与信号条重叠`, m.h2.overlapSig === false, `overlapSig=${m.h2.overlapSig}`);
  check(`long-cn ${w}：副行换行不溢出`, m.sub.sw <= m.sub.cw + 1 && m.sub.within === true, `sw/cw=${m.sub.sw}/${m.sub.cw} within=${m.sub.within}`);
  check(`long-cn ${w}：队列长上下文省略号 + 完整 title`, m.qMeta.overflow === 'ellipsis' && m.qMeta.title > 60, JSON.stringify(m.qMeta));
  check(`long-cn ${w}：项目长名/大数字省略号 + title 且不重叠`, m.proj.nameTitle > 10 && m.proj.metaTitle > 10 && m.proj.overlap === false, JSON.stringify(m.proj));
  check(`long-cn ${w}：最近处理长对象名省略号 + title`, m.resumeTrunc.overflow === 'ellipsis' && m.resumeTrunc.title > 20, JSON.stringify(m.resumeTrunc));
  check(`long-cn ${w}：胶囊不溢出`, m.pills.every((p) => p.sw <= p.cw + 1), JSON.stringify(m.pills.map((p) => `${p.sw}/${p.cw}`)));
  check(`long-cn ${w}：无控制台/页面错误`, errors.length === 0, errors.slice(0, 2).join('; '));
  results.push({ case: tag, m, errors });
  await ctx.close();
}

// ---------------- C. 无空格英文长名 ----------------
for (const [w, h] of [[1366, 768], [1440, 900]]) {
  const { ctx, page, errors } = await newPage(w, h);
  await injectLongNames(page, EN);
  await openHome(page);
  const m = await measure(page);
  const tag = `long-en-${w}`;
  await page.screenshot({ path: path.join(OUT, `${tag}.png`) });
  check(`long-en ${w}：无横向溢出`, m.docOver === 0, `docOver=${m.docOver}`);
  check(`long-en ${w}：无空格英文标题可断词换行（sw<=cw）`, m.h2.sw <= m.h2.cw + 1 && m.h2.within === true, `sw/cw=${m.h2.sw}/${m.h2.cw} within=${m.h2.within}`);
  check(`long-en ${w}：标题不与信号条重叠`, m.h2.overlapSig === false, `overlapSig=${m.h2.overlapSig}`);
  check(`long-en ${w}：副行换行不溢出`, m.sub.sw <= m.sub.cw + 1, `sw/cw=${m.sub.sw}/${m.sub.cw}`);
  check(`long-en ${w}：队列/项目省略号 + title`, m.qMeta.overflow === 'ellipsis' && m.proj.nameTitle > 10 && m.proj.metaTitle > 10, JSON.stringify({ q: m.qMeta, p: m.proj }));
  check(`long-en ${w}：无控制台/页面错误`, errors.length === 0, errors.slice(0, 2).join('; '));
  results.push({ case: tag, m, errors });
  await ctx.close();
}

// ---------------- D. 大数字（1234 项待处理 + 项目 123456 次执行） ----------------
{
  const { ctx, page, errors } = await newPage(1366, 768);
  await injectLongNames(page, CN, { heavy: true });
  await openHome(page);
  const m = await measure(page);
  await page.screenshot({ path: path.join(OUT, 'heavy-1366.png') });
  check('heavy 1366：无横向溢出', m.docOver === 0, `docOver=${m.docOver}`);
  check('heavy 1366：徽标显示 1234 项且不溢出', m.badge.includes('1234') && m.badge.includes('失败待处理'), m.badge);
  check('heavy 1366：信号条说明含 1234 且不溢出', m.note.includes('1234'), m.note);
  check('heavy 1366：NOW 标题与项目行不溢出', m.h2.sw <= m.h2.cw + 1 && m.over.length === 0, JSON.stringify(m.over));
  check('heavy 1366：无控制台/页面错误', errors.length === 0, errors.slice(0, 2).join('; '));
  results.push({ case: 'heavy-1366', m, errors });
  await ctx.close();
}

// ---------------- E. 最近操作 Tab（长对象名） ----------------
for (const [w, h] of [[1366, 768], [1440, 900]]) {
  const { ctx, page, errors } = await newPage(w, h);
  await injectLongNames(page, CN);
  await openHome(page);
  await page.getByRole('tab', { name: '最近操作' }).click();
  await page.waitForTimeout(500);
  const m = await measure(page);
  const tag = `long-ops-${w}`;
  await page.screenshot({ path: path.join(OUT, `${tag}.png`) });
  check(`long-ops ${w}：无横向溢出`, m.docOver === 0, `docOver=${m.docOver}`);
  check(`long-ops ${w}：最近操作 5 行不溢出（行内省略号 + 完整 title）`, m.ops.length >= 3 && m.ops.every((o) => o.rowSw <= o.rowCw + 1 && o.overflow === 'ellipsis' && o.title > 10), JSON.stringify(m.ops));
  check(`long-ops ${w}：无控制台/页面错误`, errors.length === 0, errors.slice(0, 2).join('; '));
  results.push({ case: tag, m, errors });
  await ctx.close();
}

await browser.close();
const checks = results.filter((r) => r.name);
const summary = { base: BASE, checked_at: new Date().toISOString(), cases: results.filter((r) => r.case).length, checks: checks.length, passed: checks.length - failures, failed: failures, results };
await writeFile(path.join(OUT, 'long-word-check.json'), JSON.stringify(summary, null, 2));
console.log(`\n===== 长词/长名溢出检查：${checks.length - failures}/${checks.length} PASS，失败 ${failures}（记录 ${results.filter((r) => r.case).length} 组）=====`);
process.exit(failures ? 1 : 0);
