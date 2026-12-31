// Browser-only fixture: checks unsaved-edit navigation without contacting a backend.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {evidenceLabel,serveFrontendBuild,settleFrontendMotion} from './phase3-frontend-fixture.mjs';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const phase = process.argv[2];
assert.ok(['red','green'].includes(phase));
const output = path.join(root,'docs/test-reports/review/20261216-phase3',`editor-navigation-${phase}${evidenceLabel()}`);
assert.ok(!fs.existsSync(output),'Preserve prior evidence');
fs.mkdirSync(output,{recursive:true});
const require = createRequire(path.join(root,'e2e-runner/package.json'));
const {chromium} = require('playwright');
const staticServer = process.env.PHASE3_FRONTEND === 'dist' ? await serveFrontendBuild(root) : null;
const base = staticServer?.base || 'http://127.0.0.1:8135';
const scenario = {id:7001,project_id:1,name:'当前场景名称',code:'synthetic-current',module:'合成模块',priority:'P1',description:'合成导航验收',preconditions:[],steps:[{action:'navigate',url:'/'},{action:'assert_text',target:{type:'css',name:'#status'},expected:'CORE-READY'}],cleanup_steps:[],source:'ai',source_type:'testcase_ai',source_test_case_id:7101,source_test_point_id:7201,source_case_version:2,requirement_id:7301,source_meta:{},verification:{},requires_write:false,requires_isolation:false,review_status:'approved',enabled:true,current_version:3};
const evidence = {phase,frontendBuild:staticServer?.build || null,cases:[],requests:[],unexpectedRequests:[],pageErrors:[]};
const browser = await chromium.launch({headless:true});
evidence.browser = browser.version();
try {
  for (const name of ['clean-navigation','dirty-cancel-and-confirm','save-then-navigation']) {
    const page = await browser.newPage({viewport:{width:1600,height:1100}});
    page.setDefaultTimeout(10000);
    const item = {name,passed:false};
    evidence.cases.push(item);
    let saved = false;
    page.on('pageerror',error => evidence.pageErrors.push(error.message));
    await page.route('**/*',async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== base) {evidence.unexpectedRequests.push(request.url());return route.abort();}
      if (!url.pathname.startsWith('/api/')) return route.continue();
      const body = request.postDataJSON();
      evidence.requests.push({case:name,method:request.method(),path:url.pathname,body});
      const list = items => ({items,total:items.length,page:1,size:20});
      if (request.method() === 'PUT' && url.pathname === '/api/e2e/scenarios/7001' && name === 'save-then-navigation') {
        assert.equal(body.requirement_id,7301,'Saving an unrelated field must retain source requirement');
        assert.equal(body.name,'修改后的场景名称');
        saved = true;
        return route.fulfill({json:{...scenario,...body,review_status:'draft'}});
      }
      if (request.method() !== 'GET') {evidence.unexpectedRequests.push(`${request.method()} ${url.pathname}`);return route.abort();}
      if (url.pathname === '/api/projects') return route.fulfill({json:list([{id:1,name:'合成项目',status:'active'}])});
      if (url.pathname === '/api/e2e/scenarios') return route.fulfill({json:list([{...scenario,...(saved ? {name:'修改后的场景名称',review_status:'draft'} : {})}])});
      if (url.pathname === '/api/e2e/scenarios/7001') return route.fulfill({json:scenario});
      if (url.pathname === '/api/e2e/runs/stats') return route.fulfill({json:{pending_review:0,runs_30d:0,pass_rate_30d:0}});
      if (url.pathname === '/api/requirements') return route.fulfill({json:list([{id:7301,title:'原来源需求',project_id:1}])});
      if (url.pathname === '/api/e2e/environments' || url.pathname === '/api/testcases') return route.fulfill({json:list([])});
      if (url.pathname === '/api/testcases/7101') return route.fulfill({status:404,json:{detail:'Not found'}});
      evidence.unexpectedRequests.push(url.pathname);
      return route.fulfill({json:list([])});
    });
    try {
      await page.goto(`${base}/e2e/scenarios?project_id=0&scenario_id=7001`);
      const editor = page.locator('.el-drawer').filter({hasText:'来源与验证状态'});
      await editor.getByRole('link',{name:'打开当前用例',exact:true}).waitFor();
      await editor.getByText('原来源需求',{exact:true}).waitFor();
      if (name !== 'clean-navigation') await editor.locator('input').first().fill('修改后的场景名称');
      const dialog = page.getByRole('dialog',{name:'未保存的修改',exact:true});
      if (name === 'save-then-navigation') {
        await editor.getByRole('button',{name:'保存场景',exact:true}).click();
        await editor.waitFor({state:'hidden'});
        assert.equal(saved,true);
        await page.getByRole('link',{name:'#7101',exact:true}).click();
        await page.waitForURL('**/testcases?case_id=7101');
        assert.equal(await dialog.count(),0);
      } else {
        await editor.getByRole('link',{name:'打开当前用例',exact:true}).click();
        if (name === 'dirty-cancel-and-confirm') {
          await dialog.waitFor();
          await settleFrontendMotion(page);
          await page.screenshot({path:path.join(output,'discard-confirmation.png'),fullPage:true,animations:'disabled'});
          await dialog.getByRole('button',{name:'继续编辑',exact:true}).click();
          assert.equal(new URL(page.url()).pathname,'/e2e/scenarios');
          assert.equal(await editor.locator('input').first().inputValue(),'修改后的场景名称');
          await editor.getByRole('link',{name:'打开当前用例',exact:true}).click();
          await dialog.getByRole('button',{name:'离开',exact:true}).click();
        }
        await page.waitForURL('**/testcases?case_id=7101');
        if (name === 'clean-navigation') assert.equal(await dialog.count(),0);
      }
      item.passed = true;
    } catch (error) {
      item.failure = String(error);
      await page.screenshot({path:path.join(output,`${name}-failure.png`),fullPage:true,animations:'disabled'});
    } finally {await page.close();}
  }
  evidence.passed = evidence.cases.every(item => item.passed) && evidence.pageErrors.length === 0 && evidence.unexpectedRequests.length === 0;
} finally {
  fs.writeFileSync(path.join(output,'result.json'),JSON.stringify(evidence,null,2));
  console.log(JSON.stringify(evidence,null,2));
  await browser.close();
  if (staticServer) await staticServer.close();
}
assert.ok(evidence.passed,'Scenario editor navigation must protect unsaved changes');
