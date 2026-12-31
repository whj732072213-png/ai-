// Real Chromium over the product frontend; all APIs are read-only synthetic fixtures.
// Usage: node scripts/verify-phase3-web-links.mjs before|after [http://127.0.0.1:8135]
import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {evidenceLabel,frontendBuildFingerprint,settleFrontendMotion} from './phase3-frontend-fixture.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const mode = process.argv[2] || 'after';
assert.ok(['before', 'after'].includes(mode));
const output = path.join(root, 'docs/test-reports/review/20261216-phase3', `web-links-${mode}${evidenceLabel()}`);
assert.ok(!fs.existsSync(output), 'Preserve existing evidence; choose a fresh mode directory');
fs.mkdirSync(output, {recursive:true});
const require = createRequire(path.join(root, 'e2e-runner/package.json'));
const {chromium} = require('playwright');
let server;
let base = process.argv[3];
if (base) {
  const parsed = new URL(base);
  assert.equal(parsed.hostname, '127.0.0.1');
  assert.equal(parsed.port, '8135', 'Only the isolated Vite fixture port is accepted');
} else {
  const dist = path.join(root, 'frontend/dist');
  const mime = {'.html':'text/html', '.js':'application/javascript', '.css':'text/css', '.svg':'image/svg+xml'};
  server = http.createServer((request, response) => {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    let file = path.resolve(dist, `.${pathname}`);
    if (!file.startsWith(`${dist}/`) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) file = path.join(dist,'index.html');
    response.setHeader('Content-Type', mime[path.extname(file)] || 'application/octet-stream');
    response.end(fs.readFileSync(file));
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${server.address().port}`;
}
const project = {id:1, name:'合成追溯项目', status:'active'};
const scenario = {
  id:7001, project_id:1, name:'当前场景名称', code:'synthetic-current', module:'合成模块', priority:'P1', description:'合成来源回溯',
  preconditions:[], steps:[{action:'navigate',url:'/'},{action:'click',target:{type:'text',name:'Proceed'}}], cleanup_steps:[],
  source:'ai', source_type:'testcase_ai', source_test_case_id:7101, source_test_point_id:7201, source_case_version:2,
  requirement_id:7301, requirement_title:'当前需求名称', source_meta:{}, verification:{locator:{state:'unverified'}},
  requires_write:false, requires_isolation:true, review_status:'approved', enabled:true, current_version:3,
};
const cases = {
  id:7101, project_id:1, name:'当前用例名称', case_type:'functional', level:'P1', status:'approved', version:4,
  steps:['打开合成页面'], preconditions:[], test_data:{}, expected_result:'显示正确状态', assertions:[],
  request_template:{}, evidence:[], quality_issues:[], e2e_scenarios:[], requirement_title:'当前需求名称', testpoint_title:'当前测试点名称',
};
const run = {
  id:7401, project_id:1, project_name:project.name, suite_id:1, environment_id:1, status:'passed',
  config_snapshot:{headless:true}, execution_mode:'smoke', total_count:1, passed_count:1, failed_count:0, error_count:0,
  blocked_count:0, skipped_count:0, error_summary:'', started_at:'2026-12-16T06:30:00', duration_ms:1000,
  scenario_snapshot:[
    {scenario_id:7001,name:'执行时场景名称',source:{test_case:{id:7101,title:'执行时用例名称',version:2},requirement:{id:7301,title:'执行时需求名称'},test_point:{id:7201,title:'执行时测试点名称'}}},
    {name:'历史无来源场景'},
  ],
};
const evidence = {mode, base, frontendBuild:server ? frontendBuildFingerprint(root) : null, checks:[], requests:[], unexpectedRequests:[], pageErrors:[], writes:[]};
const browser = await chromium.launch({headless:true});
evidence.browser = browser.version();
const context = await browser.newContext({viewport:{width:1600,height:1100},timezoneId:'Asia/Shanghai'});
const page = await context.newPage();
page.setDefaultTimeout(12000);
page.on('pageerror', error => evidence.pageErrors.push(error.message));
let deletedCase = false;
const list = items => ({items,total:items.length,page:1,size:20});
await page.route('**/*', async route => {
  const request = route.request();
  const url = new URL(request.url());
  if (url.origin !== base) {evidence.unexpectedRequests.push(request.url()); return route.abort();}
  if (!url.pathname.startsWith('/api/')) return route.continue();
  evidence.requests.push({method:request.method(),path:url.pathname});
  if (request.method() !== 'GET') {evidence.writes.push(url.pathname); return route.abort();}
  let body;
  let status = 200;
  const pathname = url.pathname;
  if (pathname === '/api/projects') body = list([project,{id:2,name:'合成另一项目',status:'active'}]);
  else if (pathname === '/api/e2e/runs') body = list([run]);
  else if (pathname === '/api/e2e/runs/7401') body = run;
  else if (pathname === '/api/e2e/runs/stats') body = {pending_review:0,runs_30d:1,pass_rate_30d:1};
  else if (pathname === '/api/e2e/suites') body = list([{id:1,name:'合成业务链',enabled:true}]);
  else if (pathname === '/api/e2e/environments') body = list([{id:1,name:'合成隔离环境',base_url:'http://127.0.0.1:8128',enabled:true,isolated:true,project_id:1}]);
  else if (pathname === '/api/e2e/scenarios') body = list([scenario,{...scenario,id:7002,name:'无主动交互场景',code:'passive',requires_isolation:false,source_test_case_id:null,source_test_point_id:null,requirement_id:null,steps:[{action:'navigate',url:'/'}]},{...scenario,id:7003,name:'旧响应边界待校验',code:'legacy',requires_isolation:undefined,source_test_case_id:null,source_test_point_id:null,requirement_id:null}]);
  else if (pathname === '/api/e2e/scenarios/7001') body = scenario;
  else if (pathname === '/api/testcases') body = list(deletedCase ? [] : [cases]);
  else if (pathname === '/api/testcases/7101') {body = deletedCase ? {detail:'Not found'} : cases; status = deletedCase ? 404 : 200;}
  else if (pathname === '/api/testcases/7101/versions') body = [];
  else if (pathname === '/api/requirements') body = list([{id:7301,project_id:1,title:'当前需求名称',review_status:'approved',status:'active',evidence:[]}]);
  else if (pathname === '/api/requirements/7301') body = {requirement:{id:7301,project_id:1,title:'当前需求名称',review_status:'approved',status:'active'},rules:[],evidence:[],clarifications:[]};
  else if (pathname === '/api/testpoints') body = list([{id:7201,project_id:1,title:'当前测试点名称',status:'approved',review_status:'approved',case_count:1}]);
  else if (pathname === '/api/testpoints/7201') body = {id:7201,project_id:1,title:'当前测试点名称',status:'approved',review_status:'approved',rule_refs:[],evidence:[]};
  else if (/^\/api\/e2e\/runs\/7401\/(steps|artifacts)$/.test(pathname) || pathname === '/api/documents') body = list([]);
  else {evidence.unexpectedRequests.push(pathname); body = list([]);}
  return route.fulfill({status,json:body});
});
const check = (name, passed, detail) => evidence.checks.push({name,passed,detail});
async function openReport() {
  await page.goto(`${base}/e2e/runs?project_id=0`);
  await page.getByRole('button',{name:'查看报告',exact:true}).click();
  const report = page.locator('.el-drawer').filter({hasText:'来源追溯（执行时冻结）'});
  await report.getByText('执行时用例名称',{exact:false}).waitFor();
  await report.locator('.el-loading-mask').first().waitFor({state:'hidden'});
  await settleFrontendMotion(page);
  return report;
}
try {
  let report = await openReport();
  check('report exposes four current-asset links', await report.getByRole('link',{name:/打开当前/}).count() === 4);
  check('historical source text is retained', (await report.innerText()).includes('执行时用例名称') && (await report.innerText()).includes('v2'));
  check('legacy missing source has no links', await report.getByRole('row').filter({hasText:'历史无来源场景'}).getByRole('link').count() === 0);
  await page.screenshot({path:path.join(output,'report.png'),fullPage:true,animations:'disabled'});
  await page.goto(`${base}/e2e/scenarios?project_id=0&scenario_id=7001`);
  await page.getByText('来源功能用例',{exact:true}).waitFor();
  const editor = page.locator('.el-drawer').filter({hasText:'来源与验证状态'});
  check('scenario exposes three current-source links', await editor.getByRole('link',{name:/打开当前/}).count() === 3);
  check('opening existing scenario preserves requirement association', await editor.getByText('#7301',{exact:false}).count() > 0);
  check('probe statement matches existing capability', !(await editor.innerText()).includes('浏览器探测/执行验证在后续迭代提供'));
  await settleFrontendMotion(page);
  await page.screenshot({path:path.join(output,'scenario.png'),fullPage:true,animations:'disabled'});
  if (mode === 'after') {
    await editor.locator('label.field').filter({has:page.getByText('所属项目',{exact:true})}).locator('.el-select__wrapper').click();
    await page.getByRole('option',{name:'合成另一项目',exact:true}).click();
    check('manual project change clears old requirement association', await editor.getByRole('link',{name:'打开当前需求',exact:true}).count() === 0);
  }
  await page.goto(`${base}/e2e/scenarios?project_id=0`);
  const activeRow = page.getByRole('row').filter({hasText:'当前场景名称'});
  await activeRow.waitFor();
  check('active interaction requires isolated environment', (await activeRow.innerText()).includes('需隔离环境'));
  check('passive label does not promise read-only', await page.getByRole('row').filter({hasText:'无主动交互场景'}).getByText('无主动交互',{exact:true}).count() === 1);
  check('older response never asserts read-only', await page.getByRole('row').filter({hasText:'旧响应边界待校验'}).getByText('待校验',{exact:true}).count() === 1);
  await page.screenshot({path:path.join(output,'boundary.png'),fullPage:true,animations:'disabled'});
  if (mode === 'after') {
    for (const [label,pathname,key,id] of [['打开当前场景','/e2e/scenarios','scenario_id','7001'],['打开当前用例','/testcases','case_id','7101'],['打开当前需求','/requirements','requirement_id','7301'],['打开当前测试点','/testpoints','testpoint_id','7201']]) {
      report = await openReport();
      await report.getByRole('link',{name:label,exact:true}).click();
      await page.waitForURL(url => url.pathname === pathname && url.searchParams.get(key) === id);
      check(`report ${label} targets correct object`, true, page.url());
      if (key === 'case_id') {
        await page.waitForFunction(() => [...document.querySelectorAll('.el-drawer input')].some(input => input.value === '当前用例名称'));
        check('current case content can differ from frozen report',true);
      } else if (key === 'scenario_id') {
        await page.getByText('来源功能用例',{exact:true}).waitFor();
      } else {
        await page.locator('.el-drawer:visible').waitFor();
      }
    }
    deletedCase = true;
    report = await openReport();
    await report.getByRole('link',{name:'打开当前用例',exact:true}).click();
    await page.getByText('用例 #7101 不存在或已删除，已显示用例列表',{exact:true}).waitFor();
    check('deleted source gets existing friendly destination message',true);
    await page.screenshot({path:path.join(output,'deleted-source.png'),fullPage:true,animations:'disabled'});
  }
  check('no mutation requests', evidence.writes.length === 0);
  check('no unexpected API/external requests', evidence.unexpectedRequests.length === 0, evidence.unexpectedRequests);
  check('no browser errors', evidence.pageErrors.length === 0,evidence.pageErrors);
  evidence.passed = evidence.checks.every(item => item.passed);
} catch (error) {
  evidence.passed = false;
  evidence.failure = String(error);
  await page.screenshot({path:path.join(output,'harness-failure.png'),fullPage:true,animations:'disabled'});
} finally {
  fs.writeFileSync(path.join(output,'result.json'),JSON.stringify(evidence,null,2));
  console.log(JSON.stringify(evidence,null,2));
  await browser.close();
  if (server) await new Promise(resolve => server.close(resolve));
}
assert.ok(evidence.passed, 'Web source navigation and boundary copy regression');
