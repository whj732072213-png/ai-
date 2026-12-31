// Real Chromium -> sandbox FastAPI -> pytest/httpx -> loopback target.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
const base=process.env.API_SELECTION_BASE || 'http://127.0.0.1:8147';
assert.match(base,/^http:\/\/127\.0\.0\.1:\d+$/);
const label=process.env.API_SELECTION_LABEL || 'browser'; assert.match(label,/^[\w-]+$/);
const output=path.join(root,'docs/test-reports/review/20261216-api-automation-a1-a2',label);
assert.ok(!fs.existsSync(output)); fs.mkdirSync(output,{recursive:true});
const require=createRequire(path.join(root,'e2e-runner/package.json'));
const {chromium}=require('playwright');
const fixture=await (await fetch(`${base}/__selection_fixture`)).json(); assert.equal(fixture.identity,'api-selection-synthetic-v1');
const browser=await chromium.launch({headless:true});
const context=await browser.newContext({viewport:{width:1600,height:1000},timezoneId:'Asia/Shanghai'});
await context.tracing.start({screenshots:true,snapshots:true});
const page=await context.newPage(); page.setDefaultTimeout(10000);
const result={mode:'real browser and sandbox backend/pytest/HTTP target',checks:[],errors:[],submissions:[]};
page.on('pageerror',error=>result.errors.push(error.message));
page.on('request',req=>{if(req.method()==='POST' && req.url().endsWith('/api/executions'))result.submissions.push(req.postDataJSON());});
const check=(name)=>result.checks.push(name);
const initialTargetCount=(fixture.received || []).length;
try {
  await page.goto(`${base}/e2e/runs?project_id=0`);
  await page.getByRole('heading',{name:'执行记录',exact:true}).waitFor();check('Web execution route retained');
  await page.goto(`${base}/environments?project_id=${fixture.project}`);
  await page.getByRole('heading',{name:'接口环境',exact:true}).waitFor();check('legacy environment URL retained');
  await page.goto(`${base}/testcases?project_id=${fixture.project}&case_type=api&status=approved`);
  await page.getByText('接口甲成功',{exact:true}).waitFor();
  const automation=page.locator('aside').getByRole('button',{name:'自动化测试',exact:true});
  if (await automation.getAttribute('aria-expanded') === 'false') await automation.click();
  assert.equal(await automation.getAttribute('aria-expanded'),'true');
  await page.locator('aside').getByRole('link',{name:'接口回归',exact:true}).click();
  await page.waitForURL(url=>url.pathname==='/executions');
  assert.equal(new URL(page.url()).searchParams.get('project_id'),String(fixture.project));check('sidebar project handoff');
  await page.goto(`${base}/testcases?project_id=${fixture.project}&case_type=api&status=approved`);
  for(const name of ['接口甲成功','接口乙断言失败'])await page.locator('.el-table__body tr').filter({hasText:name}).locator('.el-checkbox').click();
  await page.getByRole('button',{name:'执行选中接口用例',exact:true}).click();
  await page.getByText('精确选择 2 条',{exact:true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project_id'),String(fixture.project));
  const selectionRef=new URL(page.url()).searchParams.get('selection_ref'); assert.ok(selectionRef);check('two selected cases handed off');
  await page.reload(); await page.getByText('精确选择 2 条',{exact:true}).waitFor();check('selection survives refresh');
  await page.goBack();
  await page.getByRole('button',{name:'恢复原接口选择（2 条）',exact:true}).click();
  await page.getByText('精确选择 2 条',{exact:true}).waitFor();check('return resumes original selection explicitly');
  await page.getByRole('combobox',{name:'执行环境',exact:true}).click();
  await page.getByRole('option',{name:/乙项目隔离目标/}).click();
  await page.getByRole('button',{name:'开始执行',exact:true}).click();
  const dialog=page.getByRole('dialog',{name:'确认接口执行范围'});
  await dialog.waitFor();assert.match(await dialog.innerText(),/精确选择/);
  await dialog.getByRole('button',{name:'返回检查',exact:true}).click();
  assert.equal(result.submissions.length,0);check('cancel confirmation sends no execution');
  await page.getByRole('button',{name:'开始执行',exact:true}).click();
  await dialog.getByRole('button',{name:'确认并执行',exact:true}).click();
  await page.getByText('执行完成：共 2 条，通过 1，失败 1',{exact:true}).waitFor({timeout:45000});
  const completion=page.locator('.run-notification');
  assert.match(await completion.innerText(),/缺少内容断言，状态码或结构检查不足以确认业务结果/);
  assert.equal(await completion.evaluate(el=>el.classList.contains('el-alert--warning')),true);
  assert.deepEqual(result.submissions[0].case_ids.slice().sort((a,b)=>a-b),[fixture.cases['接口甲成功'],fixture.cases['接口乙断言失败']].sort((a,b)=>a-b));
  const after=await (await fetch(`${base}/__selection_fixture`)).json();
  assert.deepEqual(after.received.slice(initialTargetCount).sort(),[fixture.cases['接口甲成功'],fixture.cases['接口乙断言失败']].map(id=>`/synthetic/${id}`).sort());check('real pytest sends exactly two requests and shows assertion failure');
  await page.screenshot({path:path.join(output,'01-executed.png'),fullPage:true});
  if (!await page.getByRole('dialog',{name:/执行详情/}).isVisible()) await page.getByRole('button',{name:'详情',exact:true}).first().click();
  await page.getByRole('link',{name:`查看当前用例 #${fixture.cases['接口乙断言失败']}`,exact:true}).click();
  const currentCase=page.getByRole("dialog",{name:"用例详情与编辑"}).locator(".record-header");
  await currentCase.getByRole("heading",{name:"接口乙断言失败",exact:true}).waitFor();
  assert.match(await currentCase.locator('.record-label').innerText(),new RegExp(`编号 ${fixture.cases['接口乙断言失败']} · 当前版本 v[1-9][0-9]*$`));
  await currentCase.getByText(/当前可编辑的用例/).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('case_id'),String(fixture.cases['接口乙断言失败']));check('failed result links to current asset');
  // A changed input between preview and confirmation is rejected by the real backend.
  await page.goto(`${base}/executions?project_id=${fixture.project}&selection_ref=${selectionRef}`);
  await page.getByRole('combobox',{name:'执行环境',exact:true}).click();
  await page.getByRole('option',{name:/乙项目隔离目标/}).click();
  await page.getByRole('button',{name:'开始执行',exact:true}).click();
  await page.getByRole('dialog',{name:'确认接口执行范围'}).waitFor();
  await page.request.post(`${base}/__selection_change/${fixture.cases['接口甲成功']}`);
  const changedResponse=page.waitForResponse(r=>r.url().endsWith('/api/executions') && r.request().method()==='POST');
  await page.getByRole('dialog',{name:'确认接口执行范围'}).getByRole('button',{name:'确认并执行',exact:true}).click();
  assert.equal((await changedResponse).status(),409);
  assert.equal((await (await fetch(`${base}/__selection_fixture`)).json()).received.length,after.received.length);check('changed confirmation rejected without target request');
  // Server boundary tests use APIRequestContext; no execution is created.
  const boundaryIds=Array.from({length:200},(_,i)=>fixture.cases[`边界样本${i}`]);
  const boundary=await page.request.post(`${base}/api/executions/preview`,{data:{environment_id:fixture.environment,case_ids:boundaryIds}});
  assert.equal(boundary.status(),200);assert.equal((await boundary.json()).total,200);
  const tooMany=await page.request.post(`${base}/api/executions/preview`,{data:{environment_id:fixture.environment,case_ids:[...boundaryIds,fixture.cases['未选接口']]}});
  assert.equal(tooMany.status(),422);check('200 accepted and 201 rejected');
  for(const name of ['草稿接口','功能样本','其他项目接口']){
    const response=await page.request.post(`${base}/api/executions`,{data:{environment_id:fixture.environment,case_ids:[fixture.cases['接口甲成功'],fixture.cases[name]],wait:false}});
    assert.equal(response.status(),400);
  }
  assert.equal((await (await fetch(`${base}/__selection_fixture`)).json()).received.length,after.received.length);check('invalid mixed members send no requests');
  const freshTab=await context.newPage();
  await freshTab.goto(`${base}/executions?project_id=${fixture.project}&selection_ref=${selectionRef}`);
  await freshTab.getByText(/选例已失效/).first().waitFor();
  assert.ok(await freshTab.getByRole('button',{name:'开始执行',exact:true}).isDisabled());
  await freshTab.close();check('new tab without storage blocks execution');
  // Missing, corrupt, expired and over-limit references never become a project run.
  for(const kind of ['missing','corrupt','expired','oversize']){
    await page.goto(`${base}/executions?project_id=${fixture.project}&selection_ref=${selectionRef}`);
    await page.evaluate(({ref,kind,project})=>{
      const key=`api-selection:${ref}`;
      if(kind==='missing')sessionStorage.removeItem(key);
      else if(kind==='corrupt')sessionStorage.setItem(key,'not-json');
      else sessionStorage.setItem(key,JSON.stringify({schema:1,projectId:project,createdAt:kind==='expired'?Date.now()-3*60*60*1000:Date.now(),caseIds:kind==='oversize'?Array.from({length:201},(_,i)=>i+1):[1]}));
    },{ref:selectionRef,kind,project:fixture.project});
    await page.reload();await page.getByText(/选例已失效/).first().waitFor();
    assert.ok(await page.getByRole('button',{name:'开始执行',exact:true}).isDisabled());check(`${kind} selection blocks execution`);
  }
  assert.equal(result.submissions.length,2); // one real run, one rejected confirmation
  // Simulate protocol skew only: old/mismatched preview may not start a broader run.
  for (const mode of ['legacy','wrong_ids','wrong_rows','wrong_count','wrong_project','wrong_target','wrong_mode','no_digest']) {
    await page.goto(`${base}/executions?project_id=${fixture.project}&selection_ref=${selectionRef}`);
    await page.evaluate(({ref,project,ids})=>sessionStorage.setItem(`api-selection:${ref}`,JSON.stringify({schema:1,projectId:project,createdAt:Date.now(),caseIds:ids})),{ref:selectionRef,project:fixture.project,ids:[fixture.cases['接口甲成功'],fixture.cases['接口乙断言失败']].sort((a,b)=>a-b)});
    await page.reload();
    await page.getByRole('combobox',{name:'执行环境',exact:true}).click();
    await page.getByRole('option',{name:/乙项目隔离目标/}).click();
    const matchesPreview=url=>url.origin===base && url.pathname==='/api/executions/preview';
    let intercepted=0;
    await page.route(matchesPreview,async route=>{
      intercepted++;
      const response=await route.fetch();
      assert.equal(response.status(),200);
      const payload=await response.json();
      if (mode==='legacy') {delete payload.selection_mode;delete payload.case_ids;delete payload.cases;}
      if (mode==='wrong_ids') payload.case_ids=[999998,999999];
      if (mode==='wrong_rows') payload.cases[0].id=999998;
      if (mode==='wrong_count') payload.total++;
      if (mode==='wrong_project') payload.project_id=fixture.other_project;
      if (mode==='wrong_target') payload.base_url='http://127.0.0.1:1';
      if (mode==='wrong_mode') payload.execution_mode='sequence';
      if (mode==='no_digest') delete payload.selection_digest;
      await route.fulfill({response,json:payload});
    });
    await page.getByRole('button',{name:'开始执行',exact:true}).click();
    await page.getByText('后端未确认精确选例范围，未启动；请刷新页面或等待平台更新完成',{exact:true}).first().waitFor();
    assert.equal(result.submissions.length,2);check(`${mode} preview cannot widen selection`);
    assert.equal(intercepted,1);
    await page.unroute(matchesPreview);
  }
  assert.equal((await (await fetch(`${base}/__selection_fixture`)).json()).received.length,after.received.length);
  // Selection inside the execution page keeps deliberate cross-page choices.
  await page.goto(`${base}/executions?project_id=${fixture.project}`);
  await page.getByRole('button',{name:'选择接口用例',exact:true}).click();
  const picker=page.getByRole('dialog',{name:'选择接口用例',exact:true});
  await picker.getByText('接口甲成功',{exact:true}).waitFor();
  await picker.locator('.el-table__body tr').filter({hasText:'接口甲成功'}).locator('.el-checkbox').click();
  await picker.locator('.btn-next').click();
  await picker.getByText(/待执行选择 1 条/).waitFor();
  await picker.locator('.el-table__body tr').first().locator('.el-checkbox').click();
  await picker.getByText(/待执行选择 2 条/).waitFor();
  await picker.getByRole('button',{name:'使用选定用例',exact:true}).click();
  await page.getByText('精确选择 2 条',{exact:true}).waitFor();check('execution picker keeps deliberate cross-page choices');
  await page.locator('.el-select').first().click();
  await page.getByRole('option',{name:'浏览器合成甲',exact:true}).click();
  await page.getByText('当前范围没有接口环境，请先配置同项目环境。',{exact:true}).waitFor();
  await page.waitForURL(url=>url.searchParams.get('project_id')===String(fixture.other_project) && !url.searchParams.has('selection_ref'));
  assert.equal(new URL(page.url()).searchParams.get('selection_ref'),null);
  assert.equal(new URL(page.url()).searchParams.get('project_id'),String(fixture.other_project));
  await page.getByText('当前项目还没有执行记录，准备好用例和环境即可开始',{exact:true}).waitFor();check('project change clears selection and guides empty environment');
  await page.setViewportSize({width:1366,height:768});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));check('1366 viewport has no horizontal overflow');
  await page.goto(`${base}/testcases?project_id=-1&case_type=api&status=approved`);
  await page.getByText('未归属接口样本',{exact:true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project_id'),'-1');
  await page.locator('.el-table__body tr').filter({hasText:'未归属接口样本'}).locator('.el-checkbox').click();
  await page.getByRole('button',{name:'执行选中接口用例',exact:true}).click();
  await page.getByText('精确选择 1 条',{exact:true}).waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project_id'),'-1');
  await page.goBack();await page.getByRole('button',{name:'恢复原接口选择（1 条）',exact:true}).click();
  await page.getByText('精确选择 1 条',{exact:true}).waitFor();check('unassigned API handoff and return retain scope');
  // Real backend stays in place; only inject list transport failure for error-vs-empty UX.
  await page.route('**/api/executions?*',r=>r.fulfill({status:503,json:{detail:'合成列表服务不可用'}}));
  await page.goto(`${base}/executions?project_id=${fixture.project}`);
  await page.getByText('执行记录加载失败，请重试',{exact:true}).waitFor();
  assert.equal(await page.getByText('当前项目还没有执行记录，准备好用例和环境即可开始',{exact:true}).count(),0);check('503 is distinct from empty state');
  await page.screenshot({path:path.join(output,'02-error.png'),fullPage:true});
  result.passed=true;
} catch(error){result.failure=String(error);await page.screenshot({path:path.join(output,'failure.png'),fullPage:true});}
finally {
  await context.tracing.stop({path:path.join(output,'trace.zip')});
  fs.writeFileSync(path.join(output,'result.json'),JSON.stringify(result,null,2));
  await browser.close();
}
console.log(JSON.stringify({passed:result.passed,checks:result.checks,errors:result.errors,failure:result.failure,output}));
assert.ok(result.passed && !result.errors.length);
