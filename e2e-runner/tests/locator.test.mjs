import { test } from "node:test";
import assert from "node:assert/strict";
import { resolveLocator, requireUnique } from "../src/locator.mjs";
import { E2EError } from "../src/schema.mjs";

/** 模拟 Playwright locator：requireUnique 使用 first().waitFor + count()（与实现一致）。 */
const mockLocator = (waitFn, count) => ({
  first: () => ({ waitFor: waitFn }),
  count: async () => count,
});

test("requireUnique：等待超时（元素未出现）→ E2E_001", async () => {
  await assert.rejects(
    requireUnique(mockLocator(async () => { throw new Error("Timeout"); }, 0), "click"),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

test("requireUnique：0 个匹配 → E2E_001", async () => {
  await assert.rejects(
    requireUnique(mockLocator(async () => {}, 0), "click"),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});

test("requireUnique：多个匹配 → E2E_002（不盲目点第一个）", async () => {
  await assert.rejects(
    requireUnique(mockLocator(async () => {}, 3), "click"),
    (error) => error instanceof E2EError && error.code === "E2E_002",
  );
});

test("requireUnique：恰好 1 个 → 通过", async () => {
  await requireUnique(mockLocator(async () => {}, 1), "click");
});

test("resolveLocator：各类型映射到对应 Playwright API", () => {
  const calls = [];
  const page = {
    getByRole: (role, opts) => (calls.push(["role", role, opts]), {}),
    getByLabel: (name, opts) => (calls.push(["label", name, opts]), {}),
    getByPlaceholder: (name, opts) => (calls.push(["placeholder", name, opts]), {}),
    getByText: (name, opts) => (calls.push(["text", name, opts]), {}),
    getByTestId: (value) => (calls.push(["test_id", value]), {}),
    locator: (sel) => (calls.push(["css", sel]), {}),
  };
  resolveLocator(page, { type: "role", role: "button", name: "保存", exact: true });
  resolveLocator(page, { type: "label", name: "员工姓名" });
  resolveLocator(page, { type: "placeholder", name: "搜索" });
  resolveLocator(page, { type: "text", name: "成功", exact: false });
  resolveLocator(page, { type: "test_id", value: "submit" });
  resolveLocator(page, { type: "css", name: "#state" });

  assert.deepEqual(calls[0], ["role", "button", { name: "保存", exact: true }]);
  assert.deepEqual(calls[1], ["label", "员工姓名", {}]);
  assert.deepEqual(calls[2], ["placeholder", "搜索", {}]);
  assert.deepEqual(calls[3], ["text", "成功", { exact: false }]);
  assert.deepEqual(calls[4], ["test_id", "submit"]);
  assert.deepEqual(calls[5], ["css", "#state"]);
});

test("resolveLocator：未知类型 → E2E_001", () => {
  assert.throws(
    () => resolveLocator({}, { type: "data_attr", name: "x" }),
    (error) => error instanceof E2EError && error.code === "E2E_001",
  );
});
