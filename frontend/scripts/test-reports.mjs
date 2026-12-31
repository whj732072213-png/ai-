import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function load(name) {
  const source = await readFile(new URL(`../src/utils/${name}.ts`, import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2020 },
  });
  return import('data:text/javascript;base64,' + Buffer.from(outputText).toString('base64'));
}
const { coverageRate, reportProblem, firstRisk, reviewTarget } = await load('coverageChecks');
const { reconcile, example } = await load('refundCheck');

function report() {
  return {
    filters: {project_id: 1, module: '模块', document_id: null},
    items: [{requirement: {id: 1, project_id: 1, module_name: '模块', review_status: 'approved', stale: false}, coverage_state: 'passed', executed: true, last_execution: {kind:'api', execution_id:1, case_id:2, status:'passed'},
      counts: {testpoints: 1, cases: 1, approved_cases: 1, api_cases: 1, functional_cases: 0, scenarios: 0, approved_scenarios: 0},
      evidence: {release_authorized: false, total: 1, passed: 1, missing: 0, review: 0, failed: 0, issues: []}}],
    summary: {requirements: 1, testpoints:1, scenarios:0, api_cases:1, functional_cases:0, executed: 1, uncovered: 0, with_case: 1, with_testpoint: 1,
      with_approved_case: 1, with_scenario: 0, with_approved_scenario: 0, failed: 0, passed: 1, partial: 0, insufficient: 0, needs_review: 0, not_executed: 0},
  };
}
test("有已审用例的需求仍可有未审资产，缺损或超范围数字不可展示", () => {
  const r=report();
  assert.equal(reportProblem(r,1,"模块"),"");
  const counts = r.items[0].counts;
  for(const source of [r.summary,counts]) Object.assign(source,{unreviewed_points:1, unreviewed_cases:0});
  assert.equal(reportProblem(r,1,"模块"),"");
  r.summary.unreviewed_cases=1;
  assert.ok(reportProblem(r,1,"模块"));
  counts.unreviewed_cases=1;
  assert.ok(reportProblem(r,1,"模块"));
  counts.unreviewed_cases=r.summary.unreviewed_cases=0;
  counts.unreviewed_points=r.summary.unreviewed_points=2;
  assert.ok(reportProblem(r,1,"模块"));
  delete r.summary.unreviewed_points;
  assert.ok(reportProblem(r,1,"模块"));
});

test("覆盖报告按需求返回原项目与文档，先核对上游，失效时不推荐操作",()=>{
  const row=report().items[0];
  row.requirement.document_id=31;
  assert.equal(reviewTarget(row),undefined);
  row.counts.unreviewed_cases=1;
  assert.deepEqual(reviewTarget(row), {path:"/testcases", label:"查看未审用例", query:{
    project_id:"1", design_doc:"31", requirement_id:"1", status:"unreviewed", stale:"0",
  }});
  row.counts.unreviewed_points=3;
  assert.equal(reviewTarget(row).path,"/testpoints");
  row.requirement.review_status="draft";
  assert.equal(reviewTarget(row).path,"/requirements");
  assert.equal(reviewTarget(row).query.document_id,"31");
  row.requirement.stale=true;
  assert.equal(reviewTarget(row),undefined);
  row.requirement.stale=false;
  row.requirement.project_id=null;
  assert.equal(reviewTarget(row),undefined);
  row.requirement.project_id=2;
  for (const invalid of [{document_id:0},{document_id:-1},{id:NaN},{project_id:4.1},
    {stale:undefined},{review_status:"rejected"},{review_status:"typo"}]) {
    assert.equal(reviewTarget({...row, requirement:{...row.requirement, ...invalid}}),undefined);
  }
});
test('只有全覆盖才显示 100%，非零比例不舍成 0%', () => {
  assert.equal(coverageRate(0, 0), '—');
  assert.equal(coverageRate(1, 2000), '<0.1%');
  assert.equal(coverageRate(998, 999), '99.9%');
  assert.equal(coverageRate(9999, 10000), '>99.9%');
  assert.equal(coverageRate(20, 20), '100%');
});
test('同一范围的有效报告可显示，包括全部项目和未归属', () => {
  const r = report();
  assert.equal(reportProblem(r, 1, '模块'), '');
  r.filters.project_id = 0;
  r.filters.module = null;
  assert.equal(reportProblem(r, 0, ''), '');
  r.filters.project_id = -1;
  r.items[0].requirement.project_id = null;
  assert.equal(reportProblem(r, -1, ''), '');
});
for (const [label, change] of [
  ['筛选项目错位', r => r.filters.project_id++],
  ['文档范围错位', r => r.filters.document_id = 3],
  ['混入其他项目', r => r.items[0].requirement.project_id++],
  ['混入其他模块', r => r.items[0].requirement.module_name = '另一模块'],
  ['明细缺失', r => r.items.pop()],
  ['重复需求', r => {r.items.push(r.items[0]); r.summary.requirements = r.summary.passed = 2;}],
  ['汇总通过但明细失败', r => r.items[0].coverage_state = 'failed'],
  ['通过项缺证', r => delete r.items[0].evidence],
  ['通过项仍有疑点', r => r.items[0].evidence.issues.push('复核')],
  ['未执行却通过', r => r.items[0].executed = false],
  ['零检查却通过', r => r.items[0].evidence.total = r.items[0].evidence.passed = 0],
  ['通过项计数矛盾', r => r.items[0].evidence.passed = 0],
  ['通过项混入原失败', r => r.items[0].evidence.retry_sources=[{kind:"api", asset_id:2, run_id:1}]],
  ['汇总缺失', r => delete r.summary.passed],
  ['执行汇总高于明细', r => r.summary.executed++],
  ['缺口汇总高于明细', r => r.summary.uncovered++],
  ['未审用例却通过', r => {r.items[0].counts.approved_cases=0; r.summary.with_approved_case=0;}],
  ['未生成测试点却通过', r => {r.items[0].counts.testpoints=0; r.summary.with_testpoint=0;}],
  ['已审场景多于场景总量', r => r.items[0].counts.approved_scenarios++],
  ['缺计数', r => delete r.items[0].counts],
  ['负数计数', r => r.items[0].counts.scenarios=-1],
  ['最近执行失败却通过', r => r.items[0].last_execution.status="failed"],
  ['通过但执行编号缺失', r => delete r.items[0].last_execution.execution_id],
  ['通过但需求尚未复核', r => r.items[0].requirement.review_status="draft"],
  ['无有效核验记录', r => r.items[0].last_execution=null],
  ['用例分项汇总不符', r => r.summary.api_cases++],
  ['错误放行标记', r => r.items[0].evidence.release_authorized=true],
  ['已失效却通过', r => r.items[0].requirement.stale=true],
  ['用例类型分项对不上', r => r.items[0].counts.api_cases++],
  ['失败检查未计入总数', r => r.items[0].evidence.failed++],
  ['未知覆盖状态', r => {r.items[0].coverage_state="ok"; r.summary.passed=0;}],
]) test(label + '时拒绝旧结论', () => {
  const r = report();
  change(r);
  assert.ok(reportProblem(r, 1, '模块'));
});
test('优先处理失败和部分失败，再检查复跑与缺证', () => {
  const s = {failed: 2, partial: 3, needs_review: 1, insufficient: 2};
  for (const key of Object.keys(s)) {
    assert.equal(firstRisk(s), key);
    s[key] = 0;
  }
  assert.equal(firstRisk(s), undefined);
});

const simple = {
  order: 'A', total: '0.30', received: '0', complete: true,
  payments: 'A,P,支付,0.30,授信,成功\nA,R,退款,-0.30,授信,成功',
  ledger: 'A,P,购买产品,-0.30,授信可用额度\nA,R,修改/取消订单,+0.10,授信可用额度\nA,R,修改/取消订单,0.20,授信可用额度',
};
test('拆分退款能按分对齐，顺序、制表符与空行不影响结果', () => {
  assert.equal(reconcile(example(false)).state, 'matched');
  const result = reconcile({...simple, ledger: simple.ledger.split('\n').reverse().join('\r\n\n').replaceAll(',', '\t')});
  assert.equal(result.state, 'matched');
  assert.equal(result.groups[1].credit, 30);
  assert.deepEqual(result.groups[1].lines, [1, 3]);
  assert.equal(reconcile({...simple, ledger: simple.ledger.split('\n')[0] + '\nA,R,修改/取消订单,0.30,授信可用额度'}).state, 'matched');
});
test('示例定位到具体一笔少回补的金额和行号', () => {
  const r = reconcile(example(true));
  assert.equal(r.state, 'mismatch');
  assert.match(r.issues.join(' '), /第 4 行.*少回补 30\.00 元/);
});
for (const [label, change] of [
  ['订单总额不符', {total:'0.31'}],
  ['列表仍有实收', {received:'0.01'}],
  ['退款少一分', {ledger:simple.ledger.replace('0.20','0.19')}],
  ['退款多入一行', {ledger:simple.ledger + '\nA,R,修改/取消订单,0.20,授信可用额度'}],
  ['无对应流水', {ledger:simple.ledger.split('\n')[0]}],
  ['错回执', {ledger:simple.ledger.replace('A,P','A,p')}],
  ['同净额但金额错', {ledger:simple.ledger.replace('-0.30','-0.40').replace('+0.10','+0.20')}],
  ['退款流水方向反了', {ledger:simple.ledger.replace('+0.10','-0.10')}],
  ['支付流水类型反了', {ledger:simple.ledger.replace('购买产品','修改/取消订单')}],
  ['支付金额方向反了', {payments:simple.payments.replace('-0.30','0.30')}],
  ['有多余的平账交易', {ledger:simple.ledger + '\nA,X,购买产品,-1,授信可用额度\nA,Y,修改/取消订单,1,授信可用额度'}],
]) test(label + '会提示不一致', () => assert.equal(reconcile({...simple, ...change}).state, 'mismatch'));
test('两笔退款相互抵消误差也能发现', () => {
  const r = example(false);
  r.ledger = r.ledger.replace(',50,',',51,').replace(',20,',',19,');
  const result = reconcile(r);
  assert.equal(result.state, 'mismatch');
  assert.equal(result.groups.filter(g => g.credit + g.paid !== 0).length, 2);
});
test('金额相同的拆分行只提示复核，不擅自去重', () => {
  const result = reconcile({...simple, ledger:simple.ledger.replace('+0.10','0.15').replace('0.20','0.15')});
  assert.equal(result.state, 'review');
  assert.equal(result.groups[1].credit, 30);
});
for (const [label, change] of [
  ['未确认完整性',{complete:false}],
  ['串单',{ledger:simple.ledger.replace('A,R','B,R')}],
  ['缺回执',{payments:simple.payments.replace('A,P','A,')}],
  ['缺流水',{ledger:''}],
  ['缺支付',{payments:''}],
  ['回执重复',{payments:simple.payments.replace('A,R','A,P')}],
  ['掩码',{order:'***'}],
  ['空标识',{payments:simple.payments.replace('A,P','A,null')}],
  ['缺列',{ledger:simple.ledger.replace('A,P,','P,')}],
  ['非授信',{payments:simple.payments.replace('授信','现金')}],
  ['非成功',{payments:simple.payments.replace('成功','处理中')}],
  ['其他额度',{ledger:simple.ledger.replace('授信可用额度','其他')}],
  ['过多行',{ledger:(simple.ledger+'\n').repeat(167)}],
  ['超长文本',{payments:'A'.repeat(130000)}],
]) test(label + '不做通过判定', () => assert.equal(reconcile({...simple, ...change}).state, 'insufficient'));
test('金额严格解析，拒绝精度损失、科学计数法和行内零额', () => {
  for (const amount of ['0.301','1e2','1,000.0','12.','NaN','Infinity','-','', '1000000000', true, 1, null]) {
    assert.equal(reconcile({...simple,total:amount}).state, 'insufficient');
  }
  assert.equal(reconcile({...simple, payments:simple.payments.replace('0.30','0')}).state, 'insufficient');
});
test('输出不带代号或原文，不依赖对象原型', () => {
  const input = {...simple, payments:simple.payments.replace('A,P','A,constructor'), ledger:simple.ledger.replace('A,P','A,constructor')};
  assert.equal(reconcile(input).state, 'matched');
  const r = reconcile({...input, payments:input.payments.replace('A,R','A,SECRET')});
  assert.equal(r.state,'mismatch');
  assert.doesNotMatch(JSON.stringify(r), /SECRET|constructor/);
});

const { firstFailedStep, stepPosition, comparison, evidenceWarning } = await load('webRunEvidence');
const fail = {scenario_id:7, step_index:2, action:'assert_count', status:'failed', phase:'main', round:1,
  actual:{expected:1,observed:0,operator:'equals', sub_index:1}};
test('从追溯进入时优先本场景的具体失败，跳过汇总行并显示真实轮次和零值', () => {
  const rows = [{...fail,scenario_id:3},{...fail,action:'repeat:round'},fail];
  assert.equal(firstFailedStep(rows,7),fail);
  assert.equal(firstFailedStep(rows,6),undefined);
  assert.equal(firstFailedStep(rows,0),rows[0]);
  assert.match(stepPosition(fail),/第 3 步.*第 1 轮.*子步骤 2/);
  assert.match(comparison(fail),/预期等于 1.*实际 0/);
});
test('不把抽取数据或输入框原值当作可展示差异', () => {
  assert.equal(comparison({...fail,actual:{extracted:'secret'}}),'');
  assert.doesNotMatch(comparison({...fail,action:'assert_value',actual:{expected:'secret',observed:'value',operator:'equals'}}),/secret|value/);
});
test('清理与证据优先于执行器返回的成功状态', () => {
  const run={total_count:1,passed_count:1,status:'passed',skipped_count:0,residue:false};
  const good={...fail,status:'passed'};
  assert.equal(evidenceWarning(run,[good]),'');
  assert.match(evidenceWarning({...run,residue:true},[good]),/清理/);
  assert.match(evidenceWarning(run,[good,{...fail,action:'cleanup:click'}]),/清理/);
  assert.ok(evidenceWarning(run,[fail]));
  assert.ok(evidenceWarning(run,[]));
  assert.ok(evidenceWarning(run,[{...good,action:'click'}]));
  assert.ok(evidenceWarning(run,[good,{...good,status:'skipped'}]));
  assert.ok(evidenceWarning({...run,total_count:2},[good]));
});
test('报告逐项核实冻结计划，少一条、多一条、其他版本或错误轮次不推荐定时回归', () => {
  const snap={scenario_id:7,version:5,phase:"main",steps:[{action:"assert_count"},{action:"repeat",times:2,
    steps:[{action:"assert_count"}]}],cleanup_steps:[{action:"click"}]};
  const run={total_count:1,passed_count:1,status:'passed',residue:false,scenario_snapshot:[snap]};
  const row=(step_index,action,round=0)=>({scenario_id:7,scenario_version:5,status:'passed',phase:'main',step_index,action,round});
  const rows=[row(0,"assert_count"),row(1,"assert_count",1),row(1,"repeat:round",1),
    row(1,"assert_count",2),row(1,"repeat:round",2),row(1,"repeat"),row(100,"cleanup:click"),row(199,"cleanup:result")];
  assert.equal(evidenceWarning(run,rows),"");
  for(const bad of [rows.slice(1),rows.slice(0,-1),[rows[0],...rows], [{...rows[0],scenario_version:4},...rows.slice(1)],
    [rows[0],rows[3],...rows.slice(2)],rows.map(r=>({...r,scenario_id:8}))]) assert.ok(evidenceWarning(run,bad));
});

test('执行列表在主体通过、条件点击跳过时要求核对，保留明确失败状态', async () => {
  const { pendingEvidence, firstSkippedStep } = await load('webRunEvidence');
  const run = {total_count:1,passed_count:1,status:'passed',skipped_count:0,residue:false,evidence_warning:''};
  const advice = '有 1 个步骤被跳过。请核对触发条件和本轮验证范围。';
  assert.equal(pendingEvidence(run),false);
  assert.equal(pendingEvidence({...run,evidence_warning:advice}),true);
  assert.equal(pendingEvidence({...run,evidence_warning:undefined}),true);
  assert.equal(pendingEvidence({...run,status:'failed',residue:true}),false);
  assert.equal(evidenceWarning({...run,evidence_warning:advice},[{...fail,status:'passed'}]),advice);
  const skip = {...fail,action:'click',status:'skipped'};
  assert.equal(firstSkippedStep([{...skip,scenario_id:2},skip],7),skip);
  assert.equal(firstSkippedStep([skip],2),undefined);
});

test('定位跳过步骤时说明触发条件，未知记录不泄漏原值', async()=>{
  const { skipExplanation } = await load('webRunEvidence');
  const skip = reason => ({...fail,status:"skipped",action:"click",actual:{skip_reason:reason}});
  assert.match(skipExplanation(skip("visible=false")), /未看到/);
  assert.match(skipExplanation(skip("not_visible=false")), /仍可见/);
  assert.match(skipExplanation(skip("count=0")), /0 个/);
  assert.doesNotMatch(skipExplanation(skip("count=3 private")), /private/);
  assert.equal(skipExplanation(fail), "");
});

const { skipContext } = await load('webRunEvidence');
const scene101 = {scenario_id:3,version:1,phase:'main',steps:[
  {action:'assert_hidden'}, {action:'click',when:{condition:'visible',target:{name:'PRIVATE'}}},
  {action:'click'}, {action:'assert_text'}]};
const rows101 = scene101.steps.map(({action},index)=>({scenario_id:3,scenario_version:1,phase:'main',id:index+4,
  step_index:index,round:0,action,status:index===1?'skipped':'passed',actual:index===1?{skip_reason:'visible=false'}:null}));
const run101 = {status:'passed',scenario_snapshot:[scene101],total_count:1,passed_count:1,residue:false};
test('按冻结条件解释跳过，既显示前后记录又保留待核对',()=>{
  const result=skipContext(run101,rows101,rows101[1]);
  assert.match(result.trigger,/可见/);
  assert.deepEqual(result.neighbors,[rows101[0],rows101[2]]);
  assert.equal(result.laterCheck,rows101[3]);
  assert.doesNotMatch(JSON.stringify(result),/PRIVATE/);
  assert.ok(evidenceWarning(run101,rows101));
});
test('证据缺项、串场景、清理失败或原因相反时，不推断跳过合理',()=>{
  for (const [r,rows] of [
    [{...run101,residue:true},rows101],[run101,rows101.slice(0,-1)],
    [run101,rows101.map(s=>s.id===5?{...s,actual:{skip_reason:"not_visible=false"}}:s)],
    [run101,rows101.map(s=>s.id===5?{...s,scenario_version:2}:s)],
    [{...run101,scenario_snapshot:[scene101,scene101]},rows101],
  ]) assert.equal(skipContext(r,rows,rows[1]),null);
});
test('数量条件须与实际数字矛盾才解释跳过，零也必须保留',()=>{
  const run={...run101,scenario_snapshot:[{...scene101,steps:scene101.steps.map(s=>s.when?{...s,when:{condition:"count_eq",count:0}}:s)}]};
  const rows=rows101.map(s=>s.id===5?{...s,actual:{skip_reason:'count=1'}}:s);
  assert.match(skipContext(run,rows,rows[1]).trigger,/等于 0/);
  rows[1].actual.skip_reason='count=0';
  assert.equal(skipContext(run,rows,rows[1]),null);
});
test('状态写着通过但实测数量不符时，不推荐定时回归',()=>{
  const run={...run101,scenario_snapshot:[{...scene101,steps:[{action:'assert_count',expected:0}]}]};
  const good={...rows101[0],action:'assert_count',actual:{operator:'equals',expected:0,observed:0}};
  assert.equal(evidenceWarning(run,[good]),'');
  for(const observed of [false,1,null,'0']) assert.ok(evidenceWarning(run,[{...good,actual:{...good.actual,observed}}]));
});
const titlePay = '订单,回执,类型,金额,渠道,状态';
const titleCredit = '订单,流水,操作,金额,扣款类型';
test('标准表头保留原始行号，跨单、漏行、少一分仍然被发现',()=>{
  const x={...simple,payments:titlePay+'\r\n'+simple.payments,ledger:'\n'+titleCredit.replaceAll(',','\t')+'\n'+simple.ledger};
  const r=reconcile(x);
  assert.equal(r.state,'matched');
  assert.equal(r.groups[1].line,3);
  assert.deepEqual(r.groups[1].lines,[4,5]);
  assert.equal(reconcile({...x,complete:false}).state,'insufficient');
  assert.equal(reconcile({...x,ledger:x.ledger.replace('0.20','0.19')}).state,'mismatch');
  assert.equal(reconcile({...x,ledger:x.ledger.replace('A,R','Z,R')}).state,'insufficient');
  assert.equal(reconcile({...x,ledger:x.ledger.split('\n').slice(0,-1).join('\n')}).state,'mismatch');
});
test('只允许第一条非空行为完全匹配的标准表头，不能忽略未知行',()=>{
  for(const payments of [titlePay+'\n'+titlePay+'\n'+simple.payments,titleCredit+'\n'+simple.payments,
    simple.payments+'\n'+titlePay,titlePay.replace('金额','总计')+'\n'+simple.payments,titlePay])
    assert.equal(reconcile({...simple,payments}).state,'insufficient');
});
test('格式错误直接指向具体输入行，回执对不上时可定位两侧',()=>{
  const result=reconcile({...simple,ledger:'\n'+simple.ledger.replace('A,R','B,R')});
  assert.deepEqual(result.targets[0],{field:'ledger',line:3});
  const other=reconcile({...simple,ledger:simple.ledger.replaceAll('A,R','A,X')});
  assert.deepEqual(other.targets,[{field:'payments',line:2},{field:'ledger',line:2}]);
  assert.equal(other.state,'mismatch');
});

test('其他场景缺清理数量时，明确标出缺证位置，当前场景可读但不通过',async()=>{
  const { countIssues }=await load('webRunEvidence');
  const other={scenario_id:4,version:1,steps:[{action:'assert_count',expected:1}],cleanup_steps:[{action:'assert_count',expected:0}]};
  const run={...run101,total_count:2,passed_count:2,residue:true,scenario_snapshot:[other,scene101]};
  const rows=['assert_count','cleanup:assert_count','cleanup:result'].map((action,i)=>({
    ...rows101[0],scenario_id:4,step_index:[0,100,199][i],id:i+1,action,actual:null,
  })).concat(rows101);
  assert.match(skipContext(run,rows,rows101[1]).trigger,/可见/);
  const problems=countIssues(run,rows);
  assert.equal(problems.length,2);
  assert.equal(problems[1].row,rows[1]);
  assert.match(problems[1].message,/预期 0.*未记录/);
  assert.match(evidenceWarning(run,rows),/清理/);
  rows[1].status='failed';
  assert.equal(skipContext(run,rows,rows101[1]),null);
});

const { reviewReasonLabel, reviewReasonInput, changedReviewReason } = await load('labels');
test('复核原因编辑和详情读法一致，未动、改回或原本为空时不回写', () => {
  for(const [original,visible] of [
    ['assistant_delivery','编码助手已提交，等待人工复核'],
    ['unconfirmed_rule','关联规则待确认'],['已追问计费时点','已追问计费时点'],
    ['constructor','constructor'],['__proto__','__proto__'],[null,''],[undefined,''],['','']
  ]) {
    assert.equal(reviewReasonInput(original),visible);
    assert.equal(reviewReasonLabel(original),visible || '-');
    assert.equal(changedReviewReason(original,visible),undefined);
  }
});
test('明确修改或清空时才提交新原因，手写文案不反向转换为内部值', () => {
  assert.equal(changedReviewReason('assistant_delivery','请确认退票期限'),'请确认退票期限');
  assert.equal(changedReviewReason('unconfirmed_rule',''),'');
  assert.equal(changedReviewReason(null,'关联规则待确认'),'关联规则待确认');
});

test('通过或驳回后标明送审时的原因，保留历史文字，重新待审时恢复提示',async()=>{
  const { reviewDecided } = await load('labels');
  for(const status of ['approved','rejected']){
    assert.equal(reviewDecided(status),true);
    assert.equal(reviewReasonLabel('assistant_delivery',status),'由编码助手提交');
    assert.equal(reviewReasonLabel('assistant_question',status),'送审时为风险假设');
    assert.equal(reviewReasonLabel('assistant_scope',status),'送审时的预期源自推断');
    assert.equal(reviewReasonLabel('当时缺少核销流水',status),'当时缺少核销流水');
  }
  for(const status of ['draft','needs_review',undefined]){
    assert.equal(reviewDecided(status),false);
    assert.equal(reviewReasonLabel('assistant_delivery',status),'编码助手已提交，等待人工复核');
  }
});

const { editableFailure, matchesFailureSource, explainVisibility, starterField } = await load('webRunEvidence');
const targetText = { type: 'text', name: '已就绪', exact: true };
const visibleStep = { action: 'assert_visible', target: targetText };
const textSteps = [{action:'navigate', url:'/demo'}, visibleStep];
const sourceScene = {id:8, project_id:4, current_version:2, steps:textSteps, cleanup_steps:[]};
const snapshot = {scenario_id:8, version:2, phase:'main', steps:textSteps, cleanup_steps:[]};
const reportWithError = {id:21, project_id:4, status:'failed', execution_mode:'regression',
  total_count:1, scenario_snapshot:[snapshot], environment_id:5};
const failedCheck = {id:88, scenario_id:8, scenario_version:2, phase:'main', round:0, step_index:1,
  status:'failed', error_code:'E2E_006', action:'assert_visible', target_snapshot:targetText, actual:null};

test('修改失败步骤必须对应唯一的本次结果和原场景，没有证据不推测位置', () => {
  const target = editableFailure(reportWithError,[failedCheck],88);
  assert.equal(target.index,1);
  assert.equal(target.version,2);
  assert.equal(target.cleanup,false);
  assert.equal(starterField(sourceScene,target),'可见文字');
  assert.equal(matchesFailureSource(target,sourceScene),true);
  for (const changes of [{id:99},{project_id:3},{project_id:null},{current_version:3},
    {steps:[visibleStep,...textSteps]},{steps:[textSteps[0],{...visibleStep,target:{...targetText,name:"其他"}}]},
    {cleanup_steps:[visibleStep]}]) assert.equal(matchesFailureSource(target,{...sourceScene,...changes}),false);
  for(const changes of [{scenario_version:1},{scenario_id:9},{step_index:0},{step_index:-1},{action:'assert_text'},
    {status:'skipped'},{status:'passed'},{phase:'setup'},{target_snapshot:{...targetText,name:'其他'}},
    {actual:{sub_index:0}},{round:1},{round:-1},{id:77}])
    assert.equal(editableFailure(reportWithError,[{...failedCheck,...changes}],88),undefined);
  for (const changes of [{status:'running'},{project_status:'archived'},{scenario_snapshot:null},
    {scenario_snapshot:[snapshot,snapshot],total_count:2},{scenario_snapshot:[null]},{scenario_snapshot:[{...snapshot,steps:[]}]},
    {total_count:0},{project_id:0},{project_id:undefined}])
    assert.equal(editableFailure({...reportWithError,...changes},[failedCheck],88),undefined);
  assert.equal(editableFailure(reportWithError,[failedCheck,{...failedCheck,id:89}],88),undefined);
  assert.equal(editableFailure(reportWithError,[failedCheck,{...failedCheck,step_index:3}],88),undefined);
});

test('同一动作可重复，轮次、子步骤和目标都核对，缺子序号、越界、汇总行不跳转', () => {
  const loop = {action:'repeat',times:2,steps:[visibleStep,visibleStep]};
  const steps = [textSteps[0],loop];
  const run = {...reportWithError,scenario_snapshot:[{...snapshot,steps}]};
  const entry = {...failedCheck,round:2,actual:{sub_index:1}};
  const rows = [{...entry,id:77,round:1,status:'passed'},{...entry,id:87,actual:{sub_index:0},status:'passed'},entry];
  const target = editableFailure(run,rows,88);
  assert.deepEqual([target.index,target.round,target.child],[1,2,1]);
  assert.equal(matchesFailureSource(target,{...sourceScene,steps}),true);
  assert.equal(starterField({...sourceScene,steps},target),undefined);
  for(const changes of [{actual:null},{actual:{sub_index:-1}},{actual:{sub_index:2}},{actual:{sub_index:"1"}},
    {round:3},{round:0},{action:'repeat:round'},{action:'repeat'}])
    assert.equal(editableFailure(run,[{...entry,...changes}],88),undefined);
  assert.equal(editableFailure({...run,execution_mode:'smoke'},rows,88),undefined);
});

test('场景清理与主体和链路清理分开，跳过清理汇总，主体已通过仍可查清理失败', () => {
  const cleanup_steps = [visibleStep,visibleStep];
  const run = {...reportWithError,status:'passed',residue:true,scenario_snapshot:[{...snapshot,cleanup_steps}]};
  const entry = {...failedCheck,step_index:101,action:'cleanup:assert_visible',target_snapshot:null};
  const target = editableFailure(run,[entry,{...failedCheck,id:89,status:'passed'}],88);
  assert.equal(target.cleanup,true);
  assert.equal(target.index,1);
  assert.equal(matchesFailureSource(target,{...sourceScene,cleanup_steps}),true);
  assert.equal(starterField({...sourceScene,cleanup_steps},target),undefined);
  for(const changes of [{step_index:1},{step_index:102},{round:1},{action:'cleanup:result',step_index:199}])
    assert.equal(editableFailure(run,[{...entry,...changes}],88),undefined);
  const teardown = editableFailure({...run,scenario_snapshot:[{...snapshot,phase:'teardown'}]},
    [{...failedCheck,phase:'teardown'}],88);
  assert.equal(teardown.cleanup,false);
  assert.equal(teardown.phase,'teardown');
});

test('等待超时只描述本次检查，保留实际结果未知的事实，复杂步骤不降为两字段编辑', () => {
  assert.match(explainVisibility(failedCheck),/未看到.*已就绪/);
  assert.doesNotMatch(explainVisibility(failedCheck),/缺陷|实际.*就绪/);
  for(const changes of [{status:'passed'},{error_code:'OTHER'},{action:'fill'}])
    assert.equal(explainVisibility({...failedCheck,...changes}),'');
  const target = editableFailure(reportWithError,[failedCheck],88);
  for (const changes of [{when:{condition:'visible'}},{scope:{}},{match:'nth'},{target:{...targetText,exact:false}}])
    assert.equal(starterField({...sourceScene,steps:[textSteps[0],{...visibleStep,...changes}]},target),undefined);
});
