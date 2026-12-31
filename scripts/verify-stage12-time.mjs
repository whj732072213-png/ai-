// Read-only check of the synthetic run created by verify-stage12-browser.mjs.
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(path.join(root, 'e2e-runner/package.json'));
const {chromium} = require('playwright');
const output = path.join(root, 'docs/test-reports/review/20261216-stage12');
const run = JSON.parse(fs.readFileSync(path.join(output, 'stage2-browser-after.json'))).checks.realE2eRun;
const label = process.argv[2] || 'after';
assert.ok(['before', 'after'].includes(label));
const browser = await chromium.launch({headless: true});
const checks = [];
try {
  for (const timezoneId of ['Asia/Shanghai', 'UTC']) {
    const page = await browser.newPage({timezoneId, viewport: {width: 1440, height: 1000}});
    await page.goto(`http://127.0.0.1:8126/e2e/suites?project_id=${run.project_id}`);
    const suite = await (await fetch(`http://127.0.0.1:8126/api/e2e/suites/${run.suite_id}`)).json();
    await page.getByRole('row').filter({hasText: suite.name}).getByRole('button', {name:'趋势', exact:true}).click();
    const row = page.locator('.el-drawer').getByRole('row').filter({hasText: `#${run.id}`});
    await row.waitFor();
    const actual = await row.getByRole('cell').last().innerText();
    const expected = new Intl.DateTimeFormat('sv-SE', {timeZone: timezoneId, year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hourCycle:'h23'}).format(new Date(run.started_at + 'Z'));
    checks.push({timezoneId, storedUtc: run.started_at, actual, expected});
    await page.waitForTimeout(400);
    await page.screenshot({path:path.join(output, `stage2-time-${label}-${timezoneId.replace('/', '-')}.png`), fullPage:true});
    await page.close();
  }
  console.log(JSON.stringify(checks, null, 2));
  for (const check of checks) assert.equal(check.actual, check.expected);
} finally {
  fs.writeFileSync(path.join(output, `stage2-time-${label}.json`), JSON.stringify(checks, null, 2));
  await browser.close();
}
