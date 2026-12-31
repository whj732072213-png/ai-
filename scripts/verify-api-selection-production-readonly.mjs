// Deployment smoke: GET/static navigation only, all mutation requests blocked.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const output=path.join(root,'docs/test-reports/review/20261216-api-automation-a1-a2/production-readonly');
assert.ok(!fs.existsSync(output));fs.mkdirSync(output,{recursive:true});
const require=createRequire(path.join(root,'e2e-runner/package.json'));
const {chromium}=require('playwright');
const browser=await chromium.launch({headless:true});
const context=await browser.newContext({viewport:{width:1440,height:900},timezoneId:'Asia/Shanghai'});
const page=await context.newPage();
const result={mode:'Production read-only navigation after deployment; mutation methods blocked',checks:[],errors:[],blocked:[]};
await page.route('**/*',route=>{
 const req=route.request();const url=new URL(req.url());
 if(url.origin!=='http://127.0.0.1:8000' || !['GET','HEAD'].includes(req.method())) {
   result.blocked.push(`${req.method()} ${url.pathname}`);return route.abort();
 }
 return route.continue();
});
page.on('pageerror',e=>result.errors.push(e.message));
try {
 for(const [url,title] of [['/executions?project_id=0','接口回归'],['/environments?project_id=0','接口环境'],['/testcases?project_id=0&case_type=api&status=approved','测试用例管理'],['/e2e/runs?project_id=0','执行记录']]) {
   await page.goto(`http://127.0.0.1:8000${url}`);
   await page.getByRole('heading',{name:title,exact:true}).waitFor();
   assert.ok(await page.locator('aside').getByRole('link',{name:'接口回归',exact:true}).count());
   result.checks.push(url);
 }
 const reply=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/executions' && r.request().method()==='GET');
 await page.goto('http://127.0.0.1:8000/executions?project_id=0');
 assert.equal((await reply).status(),200);
 await page.screenshot({path:path.join(output,'interface.png'),fullPage:true});
 result.passed=true;
} catch(e){result.failure=String(e);}
finally {await browser.close();fs.writeFileSync(path.join(output,'result.json'),JSON.stringify(result,null,2));}
console.log(JSON.stringify(result));assert.ok(result.passed && !result.errors.length && !result.blocked.length);
