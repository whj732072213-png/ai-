import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import ts from "typescript";

const source = await readFile(new URL("../src/utils/webSuite.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { buildPlan, inspectPlan, moveRef } = await import("data:text/javascript;base64," + Buffer.from(outputText).toString("base64"));
const one = { id: 1, project_id: 7, review_status: "approved", current_version: 5, enabled: true };
const assets = new Map([[1, one], [2, { ...one, id: 2, review_status: "draft" }],
  [3, { ...one, id: 3, enabled: false }], [4, { ...one, id: 4, project_id: 9 }]]);
const suite = {
  setup_refs: [{ scenario_id: "1", version: 3, note: "独立引用" }],
  scenario_refs: [{ scenario_id: 1, version: 4, meta: { saved: true } }, { scenario_id: 2 }],
  teardown_refs: [{ scenario_id: 3 }],
};

test("调整顺序保留三阶段各自的版本和扩展字段，原套件不变", () => {
  const plan = buildPlan(suite);
  const original = structuredClone(suite);
  moveRef(plan.main, 1, -1);
  assert.deepEqual(plan.main, [suite.scenario_refs[1], suite.scenario_refs[0]]);
  moveRef(plan.main, 0, -1);
  moveRef(plan.main, 1, 1);
  assert.deepEqual(plan.main[0], { scenario_id: 2 });
  plan.main[1].version = 5;
  assert.equal(plan.setup[0].version, 3);
  assert.deepEqual(suite, original);
});

test("草稿主体跳过，停用清理阻断，标出旧引用但不把它当作固定执行版本", () => {
  const plan = buildPlan(suite);
  const summary = inspectPlan(plan, assets, 7);
  assert.equal(summary.problem, "");
  assert.equal(summary.skipped, 1);
  assert.equal(summary.blocked, 1);
  assert.equal(summary.outdated, 2);
  assert.equal(summary.total, 4);
  plan.main.push({ scenario_id: "2" });
  assert.match(inspectPlan(plan, assets, 7).problem, /重复/);
});

test("主体必填，未归属套件可以使用一个项目的场景，未知引用和跨项目混编不能悄悄保存", () => {
  const empty = buildPlan();
  assert.match(inspectPlan(empty, assets, null).problem, /主体/);
  empty.main.push({ scenario_id: 1 });
  assert.equal(inspectPlan(empty, assets, null).problem, "");
  assert.match(inspectPlan(empty, assets, 9).problem, /项目/);
  empty.teardown.push({ scenario_id: 4 });
  assert.match(inspectPlan(empty, assets, null).problem, /项目/);
  empty.teardown[0].scenario_id = 999;
  assert.match(inspectPlan(empty, assets, null).problem, /不可用/);
});
