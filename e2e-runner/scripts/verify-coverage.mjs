// Use the built SPA, synthetic responses and a blocked network. No platform database required.
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import path from 'node:path';


const root = fileURLToPath(new URL('../../', import.meta.url));
const dist = path.resolve(root, 'frontend', process.env.ATP_BUILD_OUT_DIR || 'dist');
process.env.PLAYWRIGHT_BROWSERS_PATH ||= path.join(root, 'e2e-runner', '.pw-browsers');
const { chromium } = await import('playwright');
const origin = 'http://127.0.0.1:17456';
const projects = [{ id: 7, name: '订票测试' }, { id: 8, name: '库存测试' }];

function fixture(id) {
  const items = (id === 7 ? ['failed', 'no_testpoint'] : ['passed']).map((state, index) => ({
    requirement: { id: id * 10 + index, project_id: id, title: id === 8 ? '库存校验' : ['退款核对', '预订'][index],
      module_name: id === 7 ? '订单' : '库存', priority: 'P0', review_status: 'approved', stale: false },
    coverage_state: state, executed: index === 0,
    last_execution: index === 0 ? {kind:"api", execution_id:1, case_id:2, status:state} : null,
    evidence: {release_authorized:false, total:1-index, passed:Number(state === 'passed'), missing:0, review:0,
      failed:Number(state === 'failed'), issues:state === 'failed' ? ['接口检查失败'] : []},
    counts: {testpoints: 1-index, cases: 1-index, approved_cases: 1-index, scenarios: 0, approved_scenarios:0, api_cases:1-index, functional_cases:0},
  }));
  return { filters: {project_id: id, module: null, document_id: null}, items, summary: {
    requirements: items.length, passed: Number(id === 8), failed: Number(id === 7), partial: 0,
    not_executed: 0, insufficient: 0, needs_review: 0, executed: 1, with_testpoint: 1,
    with_case: 1, with_approved_case: 1, with_scenario:0, with_approved_scenario:0, api_cases: 1, functional_cases: 0, scenarios: 0, testpoints: 1, uncovered: items.length - 1,
  } };
}

const browser = await chromium.launch({headless: true});
try {
  const page = await browser.newPage({viewport:{width:1320,height:802},locale:'zh-CN',serviceWorkers:'block'});
  page.setDefaultTimeout(6000);
  const errors = [], requests = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', req => requests.push(req.method() + ' ' + req.url()));
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  let invalid = false;
  const twins = [8712345678901, 8712345678902];
  const old = { id: 1, project_id: 7, scope: 'all', status: 'warning', total_count: 2, warning_count: 2,
    passed_count: 0, failed_count: 0, scores: {test_case: 90}, sections: {}, link_stats: {}, issues: [] };
  const latest = { ...old, id: 2, issues: twins.map(id => ({
    object_type: 'test_case', object_id: id, object_title: '核对退款', object_project_id: 7,
    message: '缺少测试数据', code: 'TC_TEST_DATA_MISSING', level: 'warning',
    requirement_title: '退款核对', requirement_id: 70,
  })) };
  let resumeReport;
  const waitForReport = new Promise(resolve => { resumeReport = resolve; });
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) { errors.push('External request'); return route.abort(); }
    const {pathname} = url;
    if (pathname === '/api/quality/reports') {
      const items = url.searchParams.get('project_id') === '7' ? [latest, old] : [];
      return route.fulfill({json:{items,total:items.length,page:1,size:20}});
    }
    if (pathname === '/api/quality/reports/1') {
      await waitForReport;
      return route.fulfill({json:old});
    }
    if (pathname === '/api/quality/reports/2') return route.fulfill({json:latest});
    if (pathname === '/reports' || pathname === '/quality') return route.fulfill({path:path.join(dist,'index.html')});
    if (/^\/assets\/[\w.-]+\.(js|css)$/.test(pathname)) return route.fulfill({path:path.join(dist,pathname)});
    if (pathname === '/api/projects') return route.fulfill({json:{items:projects,total:2}});
    if (pathname === '/api/reports/coverage') {
      const id = Number(url.searchParams.get('project_id'));
      if (id === 8) await wait;
      const r = fixture(id);
      if (invalid) r.summary.passed = 0;
      return route.fulfill({json:r});
    }
    if (pathname.endsWith('/70/trace')) {
      return route.fulfill({json:{requirement:fixture(7).items[0].requirement,
        testpoints:[{id:81,title:'退款金额',priority:'P1',review_status:'approved'}],
        cases:twins.map((id,i) => ({id, name:'核对退款',case_type:i ? 'api' : 'functional',status:'approved'})),
        scenarios:[],api_executions:[{case_id:twins[1],execution_id:501,status:'failed'}],e2e_runs:[]}});
    }
    return route.fulfill({json:{}});
  });
  const click = name => page.getByRole('button', {name, exact:typeof name === 'string'}).click();
  const shows = async (selector,pattern) => {
    const node = page.locator(selector);
    await node.waitFor();
    assert.match(await node.innerText(),pattern);
  };
  await page.goto(origin + '/reports?project_id=7');
  await shows('.conclusion-title', /1 条需求存在失败/);
  if (process.env.ATP_LEVEL_CAPTURE) {
    await page.locator('.overview-card').screenshot({path:process.env.ATP_LEVEL_CAPTURE,animations:'disabled'});
  }
  await page.getByPlaceholder('搜索需求标题').fill('预订');
  await click(/^查看失败/);
  await shows('.coverage-table', /退款核对/);
  assert.equal(await page.locator('.req-title').count(),1);
  await click(/退款核对.*追溯/);
  await shows('.el-drawer h3', /退款核对/);
  const hrefs = await page.locator('.el-drawer a.asset-origin').evaluateAll(links => links.map(a => a.getAttribute('href')));
  const ref = new URL(page.url()).searchParams.get('coverage_ref');
  assert.match(ref, /^[a-f0-9-]{36}$/);
  assert.deepEqual(hrefs.map(href=>{
    const target=new URL(href,origin);
    assert.equal(target.origin,origin);
    assert.deepEqual(target.searchParams.getAll("coverage_ref"),[ref]);
    target.searchParams.delete("coverage_ref");
    return target.pathname+target.search;
  }), [
    '/requirements?project_id=7&requirement_id=70',
    '/testpoints?project_id=7&testpoint_id=81',
    ...[...twins, twins[1]].map(id => '/testcases?project_id=7&case_id=' + id),
  ]);
  await page.keyboard.press('Escape');
  await page.locator('.el-drawer:visible').waitFor({state:'hidden'});
  await page.locator('.report-toolbar .el-select').first().click();
  await page.getByRole('option', {name:'库存测试'}).click();
  await shows('.loading-card', /库存测试/);
  assert.equal(await page.locator('.overview-card, .req-title').count(),0);
  release();
  await shows('.conclusion-title', /全部 1 条/);
  await shows('.coverage-table', /库存校验/);
  invalid = true;
  await click('刷新');
  await shows('.el-alert', /汇总和明细不一致/);
  assert.equal(await page.locator('.overview-card').count(),0);
  invalid = false;
  await click('重试');
  await shows('.conclusion-title', /全部 1 条/);
  console.log('报告 · 失败优先、清除冲突搜索、追溯、慢响应切换、拒绝错报与重试通过');

  const count = requests.length;
  await click('退款对账');
  await click('拆分退款示例');
  await shows('.verdict', /示例 · 金额相符/);
  await shows('.verdict', /拆分合计相符/);
  await click('少退示例');
  await shows('.verdict', /少回补 30.00 元/);
  if (process.env.ATP_REPORT_CAPTURE) {
    await page.locator('.el-drawer:visible').screenshot({path:process.env.ATP_REPORT_CAPTURE,animations:'disabled'});
  }
  const textareas = page.locator('.refund-review textarea');
  const expectSelection = async (button, field, line) => {
    await click(button);
    const selected = await textareas.nth(field).evaluate(el =>
      document.activeElement === el ? el.value.slice(el.selectionStart,el.selectionEnd) : null);
    assert.equal(selected,line);
  };
  await expectSelection('定位支付第 4 行',0,'A,R2,退款,-80,授信,成功');
  await expectSelection('授信流水第 4 行',1,'A,R2,修改/取消订单,50,授信可用额度');
  const fields = page.locator('.refund-review .fields input');
  const checkbox = page.locator('.refund-review input[type=checkbox]');
  await fields.nth(1).fill('101');
  assert.equal(await page.locator('.verdict').count(),0);
  assert.equal(await checkbox.isChecked(),false);
  await click('核对金额');
  await shows('.verdict', /示例 · 证据不足/);
  await click('清空重填');
  const marker = 'OFFLINE99';
  for (const [i,v] of [marker,'1.00','0'].entries()) await fields.nth(i).fill(v);
  await textareas.nth(0).fill('订单,回执,类型,金额,渠道,状态\r\n' + marker + ',P,支付,1,授信,成功\n' + marker + ',R,退款,-1,授信,成功');
  await textareas.nth(1).fill('\n订单\t流水\t操作\t金额\t扣款类型\n' + marker + ',P,购买产品,-1,授信可用额度\n' + marker + ',R,修改/取消订单,1,授信可用额度');
  assert.equal(await page.getByRole('button',{name:'少退示例'}).isDisabled(),true);
  await page.locator('.refund-review .el-checkbox').click();
  await click('核对金额');
  await shows('.verdict', /^金额相符/);
  await textareas.nth(1).fill((await textareas.nth(1).inputValue()).replace(',R,',',X,'));
  await page.locator('.refund-review .el-checkbox').click();
  await click('核对金额');
  await shows('.verdict', /找不到对应流水/);
  await expectSelection('定位支付第 3 行',0,marker+',R,退款,-1,授信,成功');
  await expectSelection('定位流水第 4 行',1,marker+',X,修改/取消订单,1,授信可用额度');
  await textareas.nth(1).fill('\n'.repeat(90)+Array.from({length:7},(_,i)=>'BAD'+i).join('\n'));
  await page.locator('.refund-review .el-checkbox').click();
  await click('核对金额');
  await click('展开其余 2 处');
  await expectSelection('定位流水第 97 行',1,'BAD6');
  assert.ok(await textareas.nth(1).evaluate(el=>el.scrollTop+el.clientHeight>=el.scrollHeight-2));
  await page.keyboard.press('Escape');
  await page.locator('.refund-review').waitFor({state:'detached'});
  await page.setViewportSize({width:390,height:844});
  await click('退款对账');
  assert.equal(await fields.first().inputValue(),'');
  assert.equal(await textareas.first().inputValue(),'');
  assert.equal(await page.locator('.verdict').count(),0);
  await click('拆分退款示例');
  await shows('.verdict', /金额相符/);
  assert.ok(await page.locator('.refund-review').evaluate(el => el.scrollWidth <= el.clientWidth + 1));
  await expectSelection('授信流水第 5 行',1,'A,R2,修改/取消订单,30,授信可用额度');
  const storage = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage, location.href]));
  assert.ok(!storage.includes(marker));
  assert.deepEqual(requests.slice(count),[]);
  assert.deepEqual(errors, []);
  console.log('对账 · 带表头、两侧定位、长表展开、拆分、少退、改值失效、人工填报、错回执、关闭清空、窄窗、无请求及存储标记通过');
  // Leave an old detail request outstanding while switching to an empty project.
  await page.goto(origin + '/quality?project_id=7');
  await shows('.report-title', /订票测试.*全部/);
  const names = page.locator('.finding-object');
  await names.nth(1).waitFor();
  const issueSearch = page.getByRole('textbox',{name:'搜索质量问题',exact:true});
  assert.equal(await issueSearch.getAttribute('placeholder'),'查标题、编号或规则码');
  await issueSearch.fill('#' + twins[1]);
  await names.nth(1).waitFor({state:'detached'});
  const qualityLink = new URL(await names.getAttribute('href'), origin);
  assert.equal(qualityLink.origin + qualityLink.pathname, origin + '/testcases');
  assert.deepEqual(Object.fromEntries(qualityLink.searchParams), {
    project_id:'7',case_id:String(twins[1]),quality_project:'7',quality_from:'2',
    quality_target:'7',quality_scope:'7',quality_history:'1',quality_issue:'2',
  });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1),false);
  const after = page.waitForResponse(origin + '/api/quality/reports/1');
  const pending = page.waitForRequest(origin + '/api/quality/reports/1');
  await page.locator('.history article').last().getByRole('button',{name:'查看'}).click();
  await pending;
  await page.locator('.toolbar .el-select').first().click();
  await page.getByRole('option', {name:'库存测试'}).click();
  await shows('.el-empty', /当前项目暂无报告/);
  resumeReport();
  await (await after).finished();
  await page.waitForLoadState('networkidle');
  assert.equal(await page.locator('.report-title, .finding-object').count(),0);
  assert.equal(new URL(page.url()).searchParams.get("report_id"),null);
  await page.reload();
  await shows('.el-empty', /当前项目暂无报告/);
  assert.deepEqual(errors, []);
  console.log('质量检查 · 长编号、同名与旧编号检索、慢详情不越项目通过');
} finally {
  await browser.close();
}
