import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

async function transpile(file, labels) {
  const source = await readFile(new URL('../src/utils/' + file + '.ts', import.meta.url), 'utf8');
  const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } });
  const code = labels ? outputText.replace("'./labels'", JSON.stringify(labels)) : outputText;
  return 'data:text/javascript;base64,' + Buffer.from(code).toString('base64');
}
const { qualityIssueLocation, qualityIssueMatches, qualityIssueTitle, qualityMessage } =
  await import(await transpile('qualityNavigation', await transpile('labels')));

test('quality findings open the exact object, including objects outside the current list page', () => {
  const requirement = qualityIssueLocation({ object_type: 'requirement', object_id: 3637 }, null);
  assert.deepEqual(requirement, { path: '/requirements', query: { project_id: '0', requirement_id: '3637' } });
  const point = qualityIssueLocation({ object_type: 'test_point', object_id: 80, requirement_id: 1 }, 2);
  assert.deepEqual(point, { path: '/testpoints', query: { project_id: '2', testpoint_id: '80' } });
  const testcase = qualityIssueLocation({ object_type: 'test_case', object_id: 137, test_point_id: 70 }, 2);
  assert.deepEqual(testcase, { path: '/testcases', query: { project_id: '2', case_id: '137' } });
});

test('invalid historical findings cannot silently navigate to an unrelated list', () => {
  for (const object_id of [0, -1, NaN, 1.2, Number.MAX_SAFE_INTEGER + 1]) {
    assert.equal(qualityIssueLocation({ object_type: 'requirement', object_id }, 1), null);
  }
  assert.equal(qualityIssueLocation({ object_type: 'unknown', object_id: 1 }, null), null);
});

const issue = {
  object_type: 'test_case', object_id: 8712345678902, object_project_id: 3,
  object_title: ' 同票回查原始出票记录 ', requirement_title: '渠道期票', requirement_id: 12,
  test_point_id: 8012345678912, code: 'TC_EMPTY', message: '用例 #8712345678902 缺少步骤',
};

test('recorded project takes precedence in a multi-project report, foreign and unsafe keys are refused', () => {
  for (const reportProjectId of [null, 0, 3]) {
    assert.deepEqual(qualityIssueLocation(issue, reportProjectId),
      { path: '/testcases', query: { project_id: '3', case_id: '8712345678902' } });
  }
  for (const invalid of ['3', -1, NaN, 3.5, Number.MAX_SAFE_INTEGER + 1, 7]) {
    assert.equal(qualityIssueLocation(issue, invalid), null);
    assert.equal(qualityIssueLocation({ ...issue, object_project_id: invalid }, 3), null);
  }
  for (const object_type of ['constructor', 'toString', '__proto__']) {
    assert.equal(qualityIssueLocation({ ...issue, object_type }, 3), null);
  }
  assert.equal(qualityIssueLocation({ ...issue, object_project_id: null }, 3), null);
  assert.equal(qualityIssueLocation({ ...issue, object_id: '3' }, 3), null);
});

test('text, complete numbers and legacy numbers distinguish long IDs across object kinds', () => {
  for (const search of ['同票回查', ' TC_empty ', '缺少', '期票', '8712345678902',
    '用例编号 8712345678902', '#8712345678902', '测试点 ＃8012345678912', '需求 12']) {
    assert.equal(qualityIssueMatches(issue, search), true, search);
  }
  for (const search of ['8712345678901', '871234567890', '用例 12', '需求 8012345678912', '01', '0']) {
    assert.equal(qualityIssueMatches(issue, search), false, search);
  }
  assert.equal(qualityMessage('用例 #123 需确认 · 业务 #4 · #标签'), '用例编号 123 需确认 · 业务 #4 · #标签');
});

test('historical names do not borrow a parent name or pretend that it belonged to a different record', () => {
  assert.equal(qualityIssueTitle(issue), '同票回查原始出票记录');
  const old = { ...issue, object_title: undefined };
  assert.equal(qualityIssueTitle(old), '');
  const parent = { ...old, object_type: 'requirement' };
  assert.equal(qualityIssueTitle(parent), '');
  assert.equal(qualityIssueTitle({ ...parent, object_id: 12 }), '渠道期票');
});

test('dimension advice uses platform labels and retains the original tokens for filtering', () => {
  const message = '测试维度提示：缺少 boundary, state, permission, idempotent 类测试点（仅供参考，不判定缺陷）';
  assert.equal(qualityMessage(message), '建议核对是否需要以下测试点 · 边界、状态流转、权限、幂等');
  assert(qualityIssueMatches({ ...issue, message }, '权限'));
  assert(qualityIssueMatches({ ...issue, message }, 'permission'));
  assert.equal(qualityMessage('接口字段 permission'), '接口字段 permission');
});

const { readTaskList, taskListQuery, carryEvaluationList, restoreEvaluationList, recheckReturnId, createdEvaluationLocation, reviewProgress,
  evaluationReturn, pendingWork, pointRuleNote } =
  await import(await transpile('evaluationHistory'));

test('评测记录可以带着搜索、来源、状态、待办和页码往返', () => {
  const list = { query: '改签 100% #22', status: 'completed', source: 'requirement', pending: true, page: 2, size: 50 };
  assert.deepEqual(readTaskList(taskListQuery(list)), list);
  assert.deepEqual(readTaskList({ task_status: 'invalid', task_page: '0', task_size: '23', task_pending: '0', task_q: ['a','b'] }),
    { query:'', status:'', source:'', pending:false, page:1, size:20 });
  assert.deepEqual(readTaskList({ task_page: '1e400', task_size: '100' }).page, 1);
  assert.ok(Object.values(taskListQuery()).every(value => value === null));
});

test('从全部项目进入某个用例，返回评测时保留原列表和样本筛选', () => {
  const list = {task_page:'2', task_size:'50', task_source:'recheck', task_q:'退票', task_pending:'1',
    basis:'unknown', review:'needs_info', sample_page:'2', sample_q:'#31', issue:'no_evidence', result:'failed'};
  const carried = carryEvaluationList({ ...list, project_id:'0', run_id:'24', sample_id:'31',
    note:'未保存备注', unrelated:'其他字段' });
  assert.deepEqual(restoreEvaluationList({...carried, eval_sample_id:'51', eval_other:'0'},'8','24'),
    { ...list, project_id:'0', run_id:'24', tab:'report' });
  assert.equal(carried.eval_note, undefined);
  assert.equal(carried.eval_sample_id, undefined);
});

test('测试点评测按快照区分已记录的规则编号和待核实的业务预期', () => {
  for (const refs of [null, undefined, {}, [], [null], [{rule_id:0}], [{rule_id:"7"}]]) {
    assert.match(pointRuleNote(refs), /未记录.*对照原文/);
  }
  assert.match(pointRuleNote([{rule_id:7},{rule_id:7}]), /规则 7/);
  assert.match(pointRuleNote([{rule_id:7},{rule_id:1},{rule_id:99}]), /3 条.*适用/);
  assert.doesNotMatch(pointRuleNote([{rule_id:2}]), /已通过|已确认/);
});
test('原件返回只有本项目和本报告的精确样本链接，旧入口仍只返回列表', () => {
  const origin = {project_id:'8', eval_from:'24', eval_project:'8', eval_scope:'0',
    eval_review:'needs_info', eval_sample_page:'2', eval_task_q:'退款', eval_resume:'24.31',
    eval_note:'草稿',eval_sample_id:'901',case_id:'40',sample_id:'46'};
  assert.deepEqual(evaluationReturn(origin), {
    report:'24', sample:'31', list:{project_id:'0', tab:'report',run_id:'24',review:'needs_info',sample_page:'2',task_q:'退款'},
  });
  for (const eval_resume of [undefined,'31','24.-1','24.0','25.31','24.31.1','24.1e1','24.9007199254740992',['24.31']]) {
    assert.equal(evaluationReturn({...origin,eval_resume}).sample,'');
  }
  for (const patch of [{project_id:'1'},{project_id:['8']},{eval_project:'0'},{eval_from:'x'},{eval_from:['24']}]) {
    assert.equal(evaluationReturn({...origin,...patch}),undefined);
  }
  assert.equal(evaluationReturn({...origin, project_id:'-1',eval_project:'-1',eval_scope:undefined}).list.project_id,'-1');
});

test('评测首页按范围核对待办与最近可继续报告，不能把缺字段或其他项目当作无待办', () => {
  const run = {id:9, project_id:8, status:'completed'};
  const data = {total_runs:8,total_samples:37,pending_runs:2,pending_samples:5,resume_pending:3,resume_run:run};
  const work = {run,pending:5,reports:2,remaining:3};
  assert.deepEqual(pendingWork(data,8),work);
  assert.deepEqual(pendingWork(data,0),work);
  assert.equal(pendingWork(data,6),undefined);
  assert.equal(pendingWork(data,-1),undefined);
  assert.equal(pendingWork({...data,resume_run:{...run,project_id:null}},-1).run.id,9);
  const empty = {total_runs:6,total_samples:10,pending_runs:0,pending_samples:0,resume_pending:0,resume_run:null};
  assert.deepEqual(pendingWork(empty,8),{run:null,pending:0,reports:0,remaining:0});
  for (const change of [{pending_runs:undefined},{pending_runs:1},{pending_samples:0},{pending_samples:2},
    {pending_samples:NaN},{pending_runs:0},{resume_pending:5},{resume_run:null},{resume_pending:0},
    {resume_run:{...run,id:0}},{resume_run:{...run,status:'running'}},{total_samples:4}]) {
    assert.equal(pendingWork({...data,...change},8),undefined);
  }
});

test('单项目的抽检返回链接保留抽检入口，不借用对象页面的任务编号', () => {
  const carried = carryEvaluationList({ project_id:'8', from_tab:'sampling', review:'pending' });
  assert.deepEqual(restoreEvaluationList({...carried, eval_run_id:'99', eval_project_id:'1'},'8','5'),
    { project_id:'8', tab:'report', run_id:'5', from_tab:'sampling', review:'pending' });
});


const { parseEvaluationNumber, matchesEvaluation, sampleNumberMatch, drawSize, formatEvaluationScope } =
  await import(await transpile('evaluationSearch'));

test('候选与已选列表直接输入编号，兼容旧井号，不从标题里误选数字', () => {
  for (const value of ['229', '２２９', '#229', '＃229', '编号 229', '用例 229', '用例编号 229']) {
    assert.equal(matchesEvaluation(value, 229, '同订单核销', '用例'), true, value);
    assert.equal(matchesEvaluation(value, 2290, '标题含 229 的其他用例', '用例'), false, value);
  }
  assert.equal(matchesEvaluation('需求 229', 229, '同订单核销', '用例'), false);
  assert.equal(matchesEvaluation('核销 #11 80%', 1, '核销 #11 80% ✅', '用例'), true);
  assert.equal(parseEvaluationNumber('第 2 版'), null);
  assert.equal(matchesEvaluation('9'.repeat(1000), 229, '同订单核销', '用例'), false);
});

test('样本和对象恰好同号，显示命中的是哪一个编号，盲样不暴露原件', () => {
  assert.equal(sampleNumberMatch('47', 47, 'case:229'), '匹配样本号');
  assert.equal(sampleNumberMatch('47', 229, 'case:47'), '匹配用例编号');
  assert.equal(sampleNumberMatch('47', 47, 'case:47'), '两个编号均匹配');
  assert.equal(sampleNumberMatch('47', 47, null), '匹配样本号');
  assert.equal(sampleNumberMatch('229', 47, null), '');
  assert.equal(sampleNumberMatch('311', 65, 'testpoint:311'), '匹配测试点编号');
});


test('随机抽取暂时按当前范围限量，清除筛选后恢复手填数量，留空时禁止抽取', () => {
  assert.deepEqual([56, 4, 1, 0, 56].map(total => drawSize(18, total, 500)), [18, 4, 1, undefined, 18]);
  assert.equal(drawSize(null, 56, 500), 10);
  assert.equal(drawSize(null, 637, 500), 200);
  assert.equal(drawSize(630, 637, 500), 500);
  assert.equal(drawSize(undefined, 637, 500), undefined);
});

test('只在查看原报告的原窗口返回对应复测，普通跳转、跨项目和无关报告不出现返回按钮', () => {
  const state = {back:"/evaluations?project_id=96&tab=report&run_id=70&sample_q=96001", fromRecheck:70, toBaseline:69};
  assert.equal(recheckReturnId(state, 96, 69), 70);
  assert.equal(recheckReturnId(state, 95, 69), 0);
  assert.equal(recheckReturnId(state, 96, 67), 0);
  assert.equal(recheckReturnId({ ...state, fromRecheck:71 }, 96, 69), 0);
  assert.equal(recheckReturnId({ ...state, back:state.back.replace("evaluations","testcases") }, 96, 69), 0);
  assert.equal(recheckReturnId({back:state.back}, 96, 69), 0);
});

const { preferredEvaluationTarget, countEvaluationTargets } = await import(await transpile("evaluationTargets"));

test("再次打开或更换项目时，优先保留有内容的选择，否则按首次推荐顺序选择", async () => {
  const counts = await countEvaluationTargets(async key => ({ total: key === "requirement" ? 14 : 0 }));
  assert.equal(preferredEvaluationTarget("functional_testcase", counts), "requirement");
  counts.api_testcase = 2;
  assert.equal(preferredEvaluationTarget("functional_testcase", counts), "api_testcase");
  assert.equal(preferredEvaluationTarget("requirement", counts), "requirement");
  counts.api_testcase = 0;
  counts.testpoint = 8;
  assert.equal(preferredEvaluationTarget("functional_testcase", counts), "testpoint");
  counts.requirement = counts.testpoint = 0;
  assert.equal(preferredEvaluationTarget("api_testcase", counts), "api_testcase");
});

test("金标仅统计两类用例，查询失败的类型不当作零条", async () => {
  const counts = await countEvaluationTargets(async key => {
    if (key === "functional_testcase") throw new Error("测试未取到数量");
    return { total: 5 };
  }, true);
  assert.deepEqual(counts, { functional_testcase:undefined, api_testcase:5 });
  assert.equal(preferredEvaluationTarget("functional_testcase", counts), "functional_testcase");
});

test("在窗口切换项目再提交时同时定位项目和报告或基准，不沿用原项目的搜索与页码", () => {
  assert.deepEqual(createdEvaluationLocation(107, 81), {project_id:"107", tab:"report", run_id:"81"});
  assert.deepEqual(createdEvaluationLocation(107), {project_id:"107", tab:"datasets"});
  assert.equal(createdEvaluationLocation(8, 7, true).from_tab, "sampling");
});

test("复核抽屉区分历史预填、暂时无法判断和本次已保存，结束时给出后续去向", () => {
  assert.equal(reviewProgress("confirmed_issue", false, 1, 0, false), "");
  assert.match(reviewProgress("needs_info", false, 0, 0, false), /排在其他待办后面/);
  assert.match(reviewProgress("needs_info", true, 1, 0, false), /仍算待处理/);
  assert.match(reviewProgress("confirmed_clean", true, 2, 1, false), /2 条待处理/);
  assert.match(reviewProgress("misreport", true, 0, 1, false), /1 条用例依据/);
  assert.match(reviewProgress("confirmed_issue", true, 0, 0, false), /已无待处理/);
});

test("只解释旧报告自动写入且与实际来源一致的编号，用户标题和手填井号原样显示", () => {
  const title = "对照 · #2 · 原件 #94001 · 不得替换";
  assert.equal(formatEvaluationScope(title, "dataset:2"), "对照 · 基准 2 · 原件 #94001 · 不得替换");
  assert.equal(formatEvaluationScope(title, "dataset:3"), title);
  assert.equal(formatEvaluationScope(title), title);
  assert.equal(formatEvaluationScope("当前版本复测 · #42", "run:42"), "当前版本复测 · 原报告 42");
  assert.equal(formatEvaluationScope("功能用例 · #10 · 退款", "requirement:10"), "功能用例 · 需求 10 · 退款");
  assert.equal(formatEvaluationScope("接口用例 · 批次 #4 · 10 条", "generation_batch:4"), "接口用例 · 批次 4 · 10 条");
  assert.equal(formatEvaluationScope("排查 #9", "doc:9"), "排查 #9");
});
