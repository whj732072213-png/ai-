/**
 * 核心业务链路 A–E 真实 E2E 公共工具（沙箱 8100）。
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/business-chain-a.mjs
 *
 * 约定：
 *  - 写操作只指向沙箱（默认 http://127.0.0.1:8100；可用 ATP_BASE_URL 覆盖，禁止指向生产 8000）；
 *  - 证据目录：docs/test-reports/review/20261215-homepage-audit/business/{screenshots,runs,snapshots}；
 *  - 通过 UI 真实操作，API 仅用于取数/断言/轮询与必要的业务准备。
 */
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
export const BASE = (process.env.ATP_BASE_URL || 'http://127.0.0.1:8100').replace(/\/$/, '');
export const OUT = path.join(ROOT, 'docs/test-reports/review/20261215-homepage-audit/business');
export const SHOTS = path.join(OUT, 'screenshots');
export const RUNS = path.join(OUT, 'runs');
export const SNAPSHOTS = path.join(OUT, 'snapshots');
export const PROJECT_NAME = process.env.ATP_BIZ_PROJECT || '业务链路E2E-20261215';
export const PROJECT_DESC = '核心业务链路 A–E 真实 E2E 验证自有测试项目（2026-12-15，沙箱 8100；非生产业务数据）';

if (!/^http:\/\/127\.0\.0\.1:(8100|81\d\d)$/.test(BASE) && process.env.ATP_BIZ_ALLOW_ANY !== '1') {
  throw new Error(`拒绝执行：业务链路 E2E 写操作只允许沙箱（当前 ATP_BASE_URL=${BASE}）`);
}

await mkdir(SHOTS, { recursive: true });
await mkdir(RUNS, { recursive: true });
await mkdir(SNAPSHOTS, { recursive: true });

export async function api(pathname, options = {}) {
  const { method = 'GET', body, timeout = 60000 } = options;
  const init = { method, headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const resp = await fetch(BASE + pathname, { ...init, signal: controller.signal });
    const text = await resp.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    return { ok: resp.ok, status: resp.status, data };
  } finally {
    clearTimeout(timer);
  }
}

export async function apiOk(pathname, options = {}) {
  const res = await api(pathname, options);
  if (!res.ok) throw new Error(`${options.method || 'GET'} ${pathname} -> ${res.status}: ${JSON.stringify(res.data).slice(0, 300)}`);
  return res.data;
}

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function waitFor(label, fn, { timeout = 120000, interval = 1500 } = {}) {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < timeout) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (error) {
      lastError = error;
    }
    await sleep(interval);
  }
  throw new Error(`waitFor 超时（${label}，${timeout}ms）${lastError ? `: ${lastError.message}` : ''}`);
}

export class Recorder {
  constructor(chain) {
    this.chain = chain;
    this.checks = [];
    this.startedAt = new Date().toISOString();
  }
  check(name, ok, detail = '') {
    this.checks.push({ name, ok: !!ok, detail: typeof detail === 'string' ? detail : JSON.stringify(detail) });
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${typeof detail === 'string' ? detail : JSON.stringify(detail)}` : ''}`);
    return !!ok;
  }
  async save(extra = {}) {
    const failed = this.checks.filter((c) => !c.ok);
    const payload = {
      chain: this.chain,
      started_at: this.startedAt,
      finished_at: new Date().toISOString(),
      base: BASE,
      passed: this.checks.length - failed.length,
      failed: failed.length,
      checks: this.checks,
      ...extra,
    };
    const file = path.join(RUNS, `chain-${this.chain}-result.json`);
    await writeFile(file, JSON.stringify(payload, null, 2), 'utf-8');
    console.log(`\n[chain ${this.chain}] ${payload.passed}/${this.checks.length} checks passed -> ${file}`);
    return payload;
  }
}

export async function launch() {
  return chromium.launch({ headless: true });
}

export async function newPage(browser, viewport = { width: 1440, height: 900 }) {
  const context = await browser.newContext({ viewport, locale: 'zh-CN' });
  const page = await context.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  page.on('console', (m) => {
    if (m.type() === 'error') consoleErrors.push(m.text());
  });
  page.on('pageerror', (e) => pageErrors.push(e.message));
  return { context, page, consoleErrors, pageErrors };
}

export async function shot(page, name, fullPage = false) {
  const file = path.join(SHOTS, name.endsWith('.png') ? name : `${name}.png`);
  await page.screenshot({ path: file, fullPage });
  return file;
}

export async function saveJson(name, data) {
  const file = path.join(OUT, name.endsWith('.json') ? name : `${name}.json`);
  await writeFile(file, JSON.stringify(data, null, 2), 'utf-8');
  return file;
}

export async function goto(page, pathname) {
  await page.goto(BASE + pathname, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(500);
}

/** 读取 Element Plus 确认框文本并点击指定按钮。 */
export async function confirmBox(page, buttonName, { timeout = 15000 } = {}) {
  const box = page.locator('.el-message-box').last();
  await box.waitFor({ state: 'visible', timeout });
  const text = (await box.innerText()).replace(/\s+/g, ' ').trim();
  await box.getByRole('button', { name: buttonName, exact: true }).click();
  await page.waitForTimeout(400);
  return text;
}

export async function toastText(page) {
  const toast = page.locator('.el-message').last();
  try {
    await toast.waitFor({ state: 'visible', timeout: 4000 });
    return (await toast.innerText()).replace(/\s+/g, ' ').trim();
  } catch {
    return '';
  }
}

/** 按项目名查找项目（GET /api/projects）。 */
export async function findProject(name = PROJECT_NAME) {
  const data = await apiOk('/api/projects?size=100');
  const items = data.items || data;
  return items.find((p) => p.name === name) || null;
}

export function fmtTime(value) {
  if (!value) return value;
  return String(value).replace('T', ' ').slice(0, 19);
}
