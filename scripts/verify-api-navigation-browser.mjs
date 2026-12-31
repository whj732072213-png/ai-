// Real browser navigation smoke. Only GET/HEAD requests to the selected loopback server.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const base = process.env.NAVIGATION_BASE_URL || 'http://127.0.0.1:8148';
assert.ok(['http://127.0.0.1:8148', 'http://127.0.0.1:8000'].includes(base));
const label = process.env.NAVIGATION_LABEL || 'browser-green';
assert.match(label, /^[a-z0-9-]+$/);
const output = path.join(root, 'docs/test-reports/review/20261216-api-automation-navigation', label);
assert.ok(!fs.existsSync(output), 'Evidence must not overwrite a previous run');
fs.mkdirSync(output, {recursive: true});
const require = createRequire(path.join(root, 'e2e-runner/package.json'));
const {chromium} = require('playwright');
const browser = await chromium.launch({headless: true});
const context = await browser.newContext({viewport: {width: 1366, height: 768}, timezoneId: 'Asia/Shanghai'});
await context.tracing.start({screenshots: true, snapshots: true});
const page = await context.newPage();
const result = {base, checks: [], errors: [], blocked: []};
page.on('pageerror', error => result.errors.push(error.message));
await context.route('**/*', route => {
  const request = route.request();
  if (new URL(request.url()).origin !== base || !['GET', 'HEAD'].includes(request.method())) {
    result.blocked.push(`${request.method()} ${new URL(request.url()).pathname}`);
    return route.abort();
  }
  return route.continue();
});
function check(name, passed) { result.checks.push({name, passed}); }
try {
  const reply = await page.goto(`${base}/?launch=browser-verification`);
  await page.getByRole('heading', {name: '工作台', exact: true}).waitFor();
  check('HTML entry revalidates', reply.headers()['cache-control'] === 'no-cache');
  const nav = page.getByRole('navigation', {name: '主导航'});
  const api = nav.locator('.subgroup-title').filter({hasText: 'API 自动化'});
  await api.scrollIntoViewIfNeeded();
  check('API subgroup visible from launcher landing page', await api.isVisible());
  check('API subgroup has Cable icon', await api.locator('svg.lucide-cable').count() === 1);
  check('Web subgroup keeps Globe icon', await nav.locator('.subgroup-title').filter({hasText: 'Web UI 自动化'}).locator('svg.lucide-globe').count() === 1);
  await nav.getByRole('link', {name: '接口回归', exact: true}).click();
  await page.getByRole('heading', {name: '接口回归', exact: true}).waitFor();
  check('API regression link opens existing route', new URL(page.url()).pathname === '/executions');
  await nav.getByRole('link', {name: '接口环境', exact: true}).click();
  await page.getByRole('heading', {name: '接口环境', exact: true}).waitFor();
  check('API environment link opens existing route', new URL(page.url()).pathname === '/environments');
  await page.goto(`${base}/executions?project_id=0`);
  await page.getByRole('heading', {name: '接口回归', exact: true}).waitFor();
  await page.reload();
  await page.getByRole('heading', {name: '接口回归', exact: true}).waitFor();
  await api.scrollIntoViewIfNeeded();
  check('Direct URL and reload retain subgroup icon', await api.locator('svg.lucide-cable').count() === 1);
  check('No horizontal overflow at 1366px', await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({path: path.join(output, 'interface-navigation.png'), fullPage: true});
  check('Unknown API remains JSON 404', (await context.request.get(`${base}/api/not-a-real-endpoint`)).status() === 404);
} catch (error) { result.failure = String(error); }
finally {
  result.passed = !result.failure && result.checks.every(check => check.passed) && !result.errors.length && !result.blocked.length;
  await context.tracing.stop({path: path.join(output, 'trace.zip')});
  await browser.close();
  fs.writeFileSync(path.join(output, 'result.json'), JSON.stringify(result, null, 2));
}
console.log(JSON.stringify(result));
assert.ok(result.passed);
