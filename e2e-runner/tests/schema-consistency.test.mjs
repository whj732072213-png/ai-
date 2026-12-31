// 双端/三端 Schema 一致性（docs/plans/49 T1.0 · 阶段 0 审查 H-7）：
// Runner（schema.mjs）↔ 后端（validation.py）↔ 前端（e2eSteps.ts）任一不同步立即红。
// Python 侧有镜像测试 backend/tests/test_e2e_schema_consistency.py。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { ACTIONS, LOCATOR_TYPES, WAIT_STATES } from "../src/schema.mjs";

const REPO_ROOT = fileURLToPath(new URL("../..", import.meta.url));
const VALIDATION_PY = readFileSync(`${REPO_ROOT}/backend/app/e2e/validation.py`, "utf8");
const E2E_STEPS_TS = readFileSync(`${REPO_ROOT}/frontend/src/utils/e2eSteps.ts`, "utf8");

function extractPySet(name) {
  const match = VALIDATION_PY.match(new RegExp(`^${name} = \\{([\\s\\S]*?)\\}`, "m"));
  assert.ok(match, `validation.py 中找不到 ${name} 定义`);
  return new Set([...match[1].matchAll(/"([A-Za-z_]+)"/g)].map((m) => m[1]));
}

function extractTsArray(name) {
  // 注意 TS 数组以 `]` 收尾（`as const` 在后），按第一个 `]` 截断，避免吞掉后续常量
  const match = E2E_STEPS_TS.match(new RegExp(`export const ${name} = \\[([\\s\\S]*?)\\]`));
  assert.ok(match, `e2eSteps.ts 中找不到 ${name} 定义`);
  return new Set([...match[1].matchAll(/"([A-Za-z_]+)"/g)].map((m) => m[1]));
}

test("ACTIONS 三端一致", () => {
  const backend = extractPySet("ACTIONS");
  const frontend = extractTsArray("E2E_ACTIONS");
  assert.deepEqual(new Set(ACTIONS), backend);
  assert.deepEqual(new Set(ACTIONS), frontend);
});

test("LOCATOR_TYPES 三端一致", () => {
  const backend = extractPySet("LOCATOR_TYPES");
  const frontend = extractTsArray("E2E_LOCATOR_TYPES");
  assert.deepEqual(new Set(LOCATOR_TYPES), backend);
  assert.deepEqual(new Set(LOCATOR_TYPES), frontend);
});

test("WAIT_STATES 双端一致", () => {
  const backend = extractPySet("WAIT_STATES");
  assert.deepEqual(new Set(WAIT_STATES), backend);
});
