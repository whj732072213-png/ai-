// Real browser interaction; API requests stay inside synthetic route fixtures.
// The isolated Vite server must use configFile:false and have no API proxy.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createRequire} from 'node:module';
import {evidenceLabel,serveFrontendBuild,settleFrontendMotion} from './phase3-frontend-fixture.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const output = path.join(root,'docs/test-reports/review/20261216-phase3',`execution-preview-browser${evidenceLabel()}`);
assert.ok(!fs.existsSync(output), 'Preserve prior evidence');
fs.mkdirSync(output,{recursive:true});
const require = createRequire(path.join(root,'e2e-runner/package.json'));
const {chromium} = require('playwright');
const staticServer = process.env.PHASE3_FRONTEND === 'dist' ? await serveFrontendBuild(root) : null;
const base = staticServer?.base || 'http://127.0.0.1:8135';
const browser = await chromium.launch({headless:true});
const evidence = {browser:browser.version(), frontendBuild:staticServer?.build || null, cases:[], pageErrors:[], unexpectedRequests:[]};
const environment = {id:41,name:'合成接口环境A',base_url:'http://127.0.0.1:18181',project_id:1};
const selectionDigest = 'synthetic-selection-sha256';
const preview = {project_id:1,project_name:'合成项目A',environment_name:environment.name,base_url:environment.base_url,total:2,skipped_stale:1,skipped_conflict:1,selection_digest:selectionDigest};
try {
  for (const name of ['missing-environment','cancel','empty','confirm','stale-preview']) {
    const context = await browser.newContext({viewport:{width:1600,height:1000},timezoneId:'Asia/Shanghai'});
    const page = await context.newPage();
    page.setDefaultTimeout(12000);
    const item = {name,requests:[],passed:false};
    evidence.cases.push(item);
    page.on('pageerror',error => evidence.pageErrors.push({name,error:error.message}));
    await page.route('**/*',async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== base) {evidence.unexpectedRequests.push(request.url()); return route.abort();}
      if (!url.pathname.startsWith('/api/')) return route.continue();
      const body = request.postDataJSON();
      item.requests.push({method:request.method(),path:url.pathname,body});
      if (request.method() === 'GET' && url.pathname === '/api/projects') return route.fulfill({json:{items:[{id:1,name:'合成项目A',status:'active'}],total:1}});
      if (request.method() === 'GET' && url.pathname === '/api/environments') return route.fulfill({json:[environment,{id:42,name:'合成接口环境B',base_url:'http://127.0.0.1:18182',project_id:1}]});
      if (request.method() === 'GET' && url.pathname === '/api/executions') return route.fulfill({json:{items:[],total:0,page:1,size:20}});
      if (request.method() === 'POST' && url.pathname === '/api/executions/preview') return route.fulfill({json:{...preview,total:name === 'empty' ? 0 : 2}});
      if (request.method() === 'POST' && url.pathname === '/api/executions') {
        if (name === 'stale-preview') return route.fulfill({status:409,json:{detail:'执行范围已变化，请重新预演后确认'}});
        return route.fulfill({json:{execution_id:8001,status:'passed',total:2,passed:2,failed:0}});
      }
      evidence.unexpectedRequests.push(`${request.method()} ${url.pathname}`);
      return route.abort();
    });
    try {
      await page.goto(`${base}/executions?project_id=0`);
      await page.getByRole('button',{name:'开始执行',exact:true}).waitFor();
      if (name === 'missing-environment') {
        await page.getByRole('button',{name:'开始执行',exact:true}).click();
        await page.getByText('请先选择执行环境（Base URL 在「环境管理」中配置）',{exact:true}).waitFor();
        assert.equal(item.requests.filter(request => request.method === 'POST').length,0);
      } else {
        await page.getByText('选择执行环境（必选）',{exact:true}).click();
        await page.getByRole('option',{name:`${environment.name} · ${environment.base_url}`,exact:true}).click();
        await page.getByText('优先级（可选）',{exact:true}).click();
        await page.getByRole('option',{name:'P0',exact:true}).click();
        await page.getByRole('option',{name:'P2',exact:true}).click();
        await page.keyboard.press('Escape');
        await page.getByRole('button',{name:'开始执行',exact:true}).click();
        const dialog = page.getByRole('dialog',{name:'确认接口执行范围',exact:true});
        if (name === 'empty') {
          await page.getByText(/没有可执行用例.*失效 1 条.*冲突 1 条/).waitFor();
          assert.equal(await dialog.count(),0);
          assert.equal(item.requests.filter(request => request.method === 'POST' && request.path === '/api/executions').length,0);
        } else {
          await dialog.waitFor();
          const text = await dialog.innerText();
          assert.ok(text.includes('合成项目A'));
          assert.ok(text.includes(environment.name));
          assert.ok(text.includes(environment.base_url));
          assert.ok(text.includes('可执行：2 条'));
          await settleFrontendMotion(page);
          await page.screenshot({path:path.join(output,`${name}-confirmation.png`),fullPage:true,animations:'disabled'});
          if (name === 'cancel') {
            await dialog.getByRole('button',{name:'返回检查',exact:true}).click();
            await dialog.waitFor({state:'hidden'});
            assert.equal(item.requests.filter(request => request.method === 'POST' && request.path === '/api/executions').length,0);
          } else {
            await dialog.getByRole('button',{name:'确认并执行',exact:true}).click();
            if (name === 'stale-preview') await page.getByText('执行范围已变化，请重新预演后确认',{exact:true}).waitFor();
            else await page.getByText('执行完成：共 2 条，通过 2，失败 0',{exact:true}).waitFor();
            const submits = item.requests.filter(request => request.method === 'POST' && request.path === '/api/executions');
            assert.equal(submits.length,1);
            assert.deepEqual(submits[0].body,{environment_id:41,levels:['P0','P2'],expected_selection_digest:selectionDigest,wait:false});
          }
        }
        const previews = item.requests.filter(request => request.method === 'POST' && request.path === '/api/executions/preview');
        assert.equal(previews.length,1);
        assert.deepEqual(previews[0].body,{environment_id:41,levels:['P0','P2']});
      }
      item.passed = true;
      await page.screenshot({path:path.join(output,`${name}-result.png`),fullPage:true,animations:'disabled'});
    } catch (error) {
      item.failure = String(error);
      await page.screenshot({path:path.join(output,`${name}-failure.png`),fullPage:true,animations:'disabled'});
    } finally {
      await context.close();
    }
  }
  evidence.passed = evidence.cases.every(item => item.passed) && evidence.pageErrors.length === 0 && evidence.unexpectedRequests.length === 0;
} finally {
  fs.writeFileSync(path.join(output,'result.json'),JSON.stringify(evidence,null,2));
  console.log(JSON.stringify(evidence,null,2));
  await browser.close();
  if (staticServer) await staticServer.close();
}
assert.ok(evidence.passed,'API execution preview confirmation browser regression');
