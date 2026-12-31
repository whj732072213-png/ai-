// Paired with scripts/verify-web-evidence.py, using its isolated HTTP service only.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const [api,pid,data,out]=process.argv.slice(2);
assert.match(api,/^http:\/\/127\.0\.0\.1:\d+$/);
async function verifyReports() {
  const browser=await chromium.launch({headless:true});
  try {
    const errors=[];
    for(const width of [1440,390]){
      const page=await browser.newPage({viewport:{width,height:width===390?844:1000}});
      page.setDefaultTimeout(6000);
      page.on('pageerror',e=>errors.push(e.message));
      await page.route('**/*', route => {
        if (new URL(route.request().url()).origin === api) return route.continue();
        errors.push('external request');
        return route.abort();
      });
      // Hold the real scope lookup. A deep link must not start by loading every project.
      let releaseProjects;
      const projectGate=new Promise(resolve=>{releaseProjects=resolve});
      const initialRunScopes=[];
      const collectRuns = request => {
        const url=new URL(request.url());
        if(url.pathname==='/api/e2e/runs') initialRunScopes.push(url.searchParams.get('project_id'));
      };
      page.on('request', collectRuns);
      await page.route(url=>url.pathname==='/api/projects',async route=>{
        await projectGate;
        return route.continue();
      });
      const readingProjects=page.waitForRequest(url=>new URL(url.url()).pathname==='/api/projects');
      await page.goto(api+'/e2e/runs?project_id='+pid,{waitUntil:'domcontentloaded'});
      try {
        await readingProjects;
        await page.getByRole('textbox', {name: '搜索执行记录'}).waitFor();
        await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        assert.deepEqual(initialRunScopes,[],'no run list before scope is confirmed');
      } finally { releaseProjects(); }
      const table=page.locator('.page > .el-table').first();
      await table.locator('tbody .el-table__row').first().waitFor();
      page.off('request', collectRuns);
      assert.deepEqual(initialRunScopes,[pid],'one list request for the linked project only');
      const guide=page.getByRole('region',{name:'Web 测试操作导航'});
      const toggle=guide.getByRole('button');
      assert.equal(await toggle.getAttribute('aria-expanded'),width===390?'false':'true');
      await page.screenshot({path:out+'/web-list-'+width+'.png',animations:'disabled'});
      if(width===390) await toggle.click();
      assert.equal(await guide.locator('[aria-current="step"]').count(),1);
      assert.match(await guide.locator('[aria-current="step"]').innerText(),/执行并查看报告/);
      assert.doesNotMatch(await guide.innerText(),/✓|已完成/);
      const links=await guide.getByRole('link').evaluateAll(nodes=>nodes.map(n=>new URL(n.href).searchParams.get('project_id')));
      assert.deepEqual(links,[pid,pid,pid]);
      if(width===390) await toggle.click();
      assert.equal(await table.getByText('待核对',{exact:true}).count(),2);
      for(const [i,[rid,sid]] of JSON.parse(data).entries()){
        const listRow=table.locator('tbody .el-table__row').filter({has:page.locator('td:first-child .cell',{hasText:new RegExp('^'+rid+'$')})});
        assert.equal(await listRow.count(),1);
        assert.equal((await listRow.innerText()).includes('待核对'),i===2||i===3);
        if(width===390) {
          const action=listRow.getByRole('button',{name:'查看报告',exact:true});
          const bounds=await action.boundingBox();
          assert.ok(bounds && bounds.x>0 && bounds.x+bounds.width<=width,'report action visible');
          assert.ok((await listRow.boundingBox()).width<=width,'mobile summary and actions in one view');
        }
      }
      await page.getByRole('button',{name:'本页待核对 2'}).click();
      assert.equal(await table.locator('tbody .el-table__row').count(),2);
      assert.equal(await table.getByText('待核对',{exact:true}).count(),2);
      await page.getByRole('button',{name:'显示本页全部'}).click();
      assert.equal(await table.locator('tbody .el-table__row').count(),4);
      console.log('UI',width,'list and pending filter OK');
      // If a new filter fails to load, old green rows must not remain under the new search.
      const endpoint='**/api/e2e/runs?**keyword=QA-MISSING**';
      await page.route(endpoint, r=>r.abort());
      const keyword=page.getByRole('textbox', {name: '搜索执行记录'});
      await keyword.fill('QA-MISSING');
      await keyword.press('Enter');
      await page.getByText('执行记录加载失败，请刷新后再核对。',{exact:true}).waitFor();
      assert.equal(await table.locator('tbody .el-table__row').count(),0);
      assert.doesNotMatch(await page.locator('body').innerText(),/还没有执行记录/);
      await page.unroute(endpoint);
      await keyword.fill('');
      await keyword.press('Enter');
      await table.locator('tbody .el-table__row').first().waitFor();
      assert.equal(await table.getByText('待核对',{exact:true}).count(),2);
      console.log('UI',width,'filter failure and restore OK');
      for(const [i,[rid,sid]] of JSON.parse(data).entries()){
        await page.goto(api+'/e2e/runs?id='+rid+'&project_id='+pid+'&scenario_id='+sid);
        const drawer=page.locator('.el-drawer:visible');
        try {
          await drawer.getByText(i===0?/本次回归通过/:i===1?/预期等于 2 · 实际 1/:i===2?/预期等于 1 · 实际 0/:/步骤已跳过/).first().waitFor();
          const issues=drawer.locator('.step-focus');
          const content=await drawer.innerText();
          assert.match(content,new RegExp('执行报告 #'+rid));
          assert.ok(await drawer.locator('.run-facts').evaluate(el=>el.scrollWidth<=el.clientWidth+1));
          if(i===0){
            assert.equal(await issues.count(),0);
            assert.doesNotMatch(content,/待核对/);
          }else{
            assert.doesNotMatch(content,/本次回归通过|配置定时回归/);
            assert.match(await issues.innerText(),i===1?/主体第 3 步/:i===2?/场景清理第 3 步/:/主体第 6 步/);
            if(i===2||i===3)assert.match(content,/待核对/);
            if(i===3){
              assert.match(await issues.innerText(),/匹配到 1 个元素/);
              assert.match(await issues.innerText(),/匹配数量等于 0 时才执行/);
              assert.match(await issues.innerText(),/第 5 步.*通过/);
              assert.match(await issues.innerText(),/本步仍未验证/);
              assert.ok(await issues.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
              assert.match(content,/0 个场景 · 1 个步骤/);
            }
          }
          await drawer.screenshot({path:out+'/case-'+i+'-'+width+'.png',animations:'disabled'});
          if(i===1 && width===1440){
            const {x,y,width:w}=await drawer.boundingBox();
            const bottom=await drawer.locator('.run-facts').boundingBox();
            await page.screenshot({path:out+'/webreport.png',clip:{x,y,width:w,height:bottom.y+bottom.height-y+12}});
          }
          if(i){
            await drawer.getByRole('button',{name:i===3?'定位到跳过步骤':'定位到失败步骤'}).click();
            const row=drawer.locator('.first-issue:visible');
            await row.waitFor();
            assert.equal(await row.count(),1);
            assert.match(await row.innerText(),i===3?/跳过/:/失败/);
            await page.waitForFunction(()=>{const r=document.querySelector('.first-issue')?.getBoundingClientRect();return r && r.y>=0 && r.bottom<=innerHeight;});
          }
          console.log('UI',width,i,'OK');
        }catch(e){
          console.log('drawer', (await page.locator('body').innerText()).slice(-900));
          throw e;
        }
      }
      const [first]=JSON.parse(data)[0];
      for(const fault of ['truncated','other_run','wrong_count','offline']){
        const endpoint='**/api/e2e/runs/'+first+'/steps';
        await page.route(endpoint,async route=>{
          if(fault==='offline')return route.abort();
          const response=await route.fetch();
          const json=await response.json();
          if(fault==='other_run')json.run_id+=1;
          else if(fault==='wrong_count')json.items.find(r=>r.action==='assert_count').actual.observed=2;
          else json.items.shift();
          await route.fulfill({response,json});
        });
        await page.goto(api+'/e2e/runs?id='+first+'&project_id='+pid);
        const panel=page.locator('.el-drawer:visible');
        await panel.getByText(['truncated','wrong_count'].includes(fault)?/步骤与执行时/:fault==='other_run'?/编号不一致/:/执行证据加载不完整/).first().waitFor();
        assert.match(await panel.innerText(),/待核对/);
        assert.doesNotMatch(await panel.innerText(),/本次回归通过|配置定时回归/);
        await page.unroute(endpoint);
        if(fault==='wrong_count'){
          assert.match(await panel.locator('[aria-label="数量证据"]').innerText(),/主体第 3 步.*预期 1 · 实际 2/);
          await panel.getByRole('button',{name:'定位到数量记录'}).click();
          await panel.locator('.count-issue:visible').waitFor();
          assert.match(await panel.locator('.count-issue:visible').innerText(),/需复核/);
        }
        if(fault==='offline'){
          await panel.getByRole('button',{name:'重新加载报告'}).click();
          await panel.getByText(/本次回归通过/).waitFor();
        }
        console.log('UI',width,fault,'OK');
      }
      if(width===390) {
        await page.setViewportSize({width:1440,height:1000});
        await verifyLaunches(page);
      }
      await page.close();
    }
    assert.deepEqual(errors,[]);
  }finally{await browser.close()}
}

// Check the actual creation response, never guess the run from list order.
async function verifyLaunches(page) {
  const runs='/api/e2e/runs';
  const posts=[];
  page.on('request', request => {
    if(request.method()==='POST')posts.push(new URL(request.url()).pathname);
  });
  const drawer=page.locator('.el-drawer:visible');
  const button=(root,name)=>root.getByRole('button',{name,exact:true});
  async function checkReport(id) {
    await drawer.getByText('执行报告 #'+id,{exact:true}).waitFor({timeout:10000});
    await drawer.getByText(/本次回归通过/).first().waitFor({timeout:35000});
    const url=new URL(page.url());
    assert.equal(url.pathname,'/e2e/runs');
    assert.equal(url.searchParams.get('project_id'),pid);
    assert.equal(url.searchParams.get('id'),String(id));
    assert.match(await drawer.innerText(),/下单后独立回查/);
  }
  async function launch(action, label, path=runs) {
    const [response]=await Promise.all([
      page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname===path),
      action.click(),
    ]);
    assert.ok(response.ok(),label+' HTTP '+response.status());
    const {run_id:id}=await response.json();
    assert.ok(Number.isSafeInteger(id) && id>0);
    console.log('UI',label,'created #'+id);
    try {
      // No refresh or click on any row between launching and seeing a verified report.
      await checkReport(id);
    } catch(error) {
      console.log('Expected report #'+id, page.url(), (await page.locator('body').innerText()).slice(-600));
      throw error;
    }
    await drawer.screenshot({path:out+'/web-'+label+'.png',animations:'disabled'});
    return id;
  }

  await page.goto(api+'/e2e/scenarios?project_id='+pid);
  const scenario=page.locator('tr.el-table__row').filter({hasText:'下单后独立回查'});
  await button(scenario,'执行').click();
  const dialog=page.locator('.el-dialog:visible');
  await dialog.getByText(/本机演练环境/).first().waitFor();
  const singleId=await launch(button(dialog,'执行'),'scenario');

  await page.goto(api+'/e2e/runs?project_id='+pid);
  await page.locator('tr.el-table__row').first().waitFor();
  await button(page,'执行套件').click();
  await dialog.getByText('下单与清理',{exact:true}).first().waitFor();
  await dialog.getByText(/本机演练环境/).first().waitFor();
  const suiteId=await launch(button(dialog,'执行'),'suite');
  const retryPath=runs+'/'+suiteId+'/retry';
  await button(drawer,'重跑').click();
  await dialog.getByText(/本机演练环境/).first().waitFor();
  assert.deepEqual(posts,[runs,runs]);
  const retryId=await launch(button(dialog,'确认重跑'),'retry',retryPath);
  assert.equal(new Set([singleId,suiteId,retryId]).size,3);
  await button(drawer,'查看原报告 #'+suiteId).click();
  await checkReport(suiteId);
  // From all projects the suite still belongs to this project. Preview must not execute it.
  await page.goto(api+'/e2e/suites?project_id=0');
  const suite=page.locator('tr.el-table__row').filter({hasText:'下单与清理'});
  await button(suite,'一键回归').click();
  await dialog.getByText('下单与清理',{exact:true}).first().waitFor();
  assert.equal(new URL(page.url()).searchParams.get('project_id'),pid);
  await dialog.getByText('请选择测试环境',{exact:true}).waitFor();
  await button(dialog,'取消').click();
  assert.deepEqual(posts,[runs,runs,retryPath]);
  console.log('UI automatic reports and retry origin OK');
}

await verifyReports();
