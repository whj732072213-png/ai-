// 故障注入验收：对应规格书 §14.4 的 13 类 + 本轮新增 2 类（重定向拦截/WS 拦截见 guard.test.mjs）。
// 浏览器崩溃（外部 kill -9）与孤儿清理在 cli.test.mjs 以子进程协议实测。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { mkdtemp, access } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runScenario } from "../src/runner.mjs";
import { startMockServer, stopMockServer } from "./helpers.mjs";

let server;
let baseUrl;

before(async () => {
  ({ server, baseUrl } = await startMockServer());
});

after(async () => {
  await stopMockServer(server);
});

const run = (steps, options = {}) => runScenario({ name: "fault", steps }, { baseUrl, headless: true, ...options });

// 1. 按钮不可点击（disabled）→ 交互失败 E2E_004
test("故障1 按钮不可点击 → E2E_004", async () => {
  const result = await run([
    { action: "navigate", url: "/status?fault=disabled" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_004");
});

// 2. 点击后无事件 → 交互断言失败 E2E_006
test("故障2 点击无效 → 业务断言 FAILED（E2E_006）", async () => {
  const result = await run([
    { action: "navigate", url: "/status?fault=click-noop" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_text", target: { type: "css", name: "#state" }, expected: "禁用" },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[2].errorCode, "E2E_006");
});

// 3. 提示成功但数据未保存 → 业务断言失败
test("故障3 Toast 正常但未保存 → UI 断言过、业务断言 FAILED", async () => {
  const result = await run([
    { action: "navigate", url: "/form?fault=toast-no-save" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "E2E李四" },
    { action: "select_option", target: { type: "label", name: "部门" }, value: "销售部" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "assert_text", target: { type: "text", name: "保存成功" }, expected: "保存成功" },
    { action: "navigate", url: "/list" },
    { action: "assert_text", target: { type: "text", name: "E2E李四 - 销售部" }, expected: "E2E李四 - 销售部" },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[4].status, "PASSED");
  assert.equal(result.steps[6].status, "FAILED");
  assert.equal(result.steps[6].errorCode, "E2E_006");
});

// 4. 刷新后数据丢失 → 持久化断言失败
test("故障4 刷新后数据丢失 → 持久化断言 FAILED（E2E_006）", async () => {
  const result = await run([
    { action: "navigate", url: "/form" },
    { action: "fill", target: { type: "label", name: "员工姓名" }, value: "E2E王五" },
    { action: "select_option", target: { type: "label", name: "部门" }, value: "销售部" },
    { action: "click", target: { type: "role", role: "button", name: "保存" } },
    { action: "navigate", url: "/list?fault=lost-on-reload" },
    { action: "assert_text", target: { type: "text", name: "E2E王五 - 销售部" }, expected: "E2E王五 - 销售部" },
    { action: "reload" },
    { action: "assert_text", target: { type: "text", name: "E2E王五 - 销售部" }, expected: "E2E王五 - 销售部" },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.steps[5].status, "PASSED", "首次加载可见（缺陷只在刷新后暴露）");
  assert.equal(result.steps[7].status, "FAILED");
  assert.equal(result.steps[7].errorCode, "E2E_006");
});

// 5. 页面 JS 异常 → 异常记录（场景本身不失败，证据可追溯）
test("故障5 页面 JS 异常 → pageErrors 记录", async () => {
  const result = await run([
    { action: "navigate", url: "/js-error" },
    { action: "assert_text", target: { type: "text", name: "页面已加载" }, expected: "页面已加载" },
  ]);
  assert.equal(result.status, "PASSED");
  assert.ok(result.events.pageErrors.some((entry) => entry.includes("mock-js-boom")), "应记录未捕获 JS 异常");
});

// 6. 接口返回 500 → 网络异常记录
test("故障6 接口 500 → network http_error 记录", async () => {
  const result = await run([
    { action: "navigate", url: "/api-fetch" },
    { action: "assert_text", target: { type: "text", name: "请求完成" }, expected: "请求完成" },
  ]);
  assert.equal(result.status, "PASSED");
  assert.ok(result.events.network.some((entry) => entry.kind === "http_error" && entry.status === 500), "应记录 500 网络异常");
});

// 7. 元素不存在 → 定位失败 E2E_001
test("故障7 元素不存在 → E2E_001", async () => {
  const result = await run([
    { action: "navigate", url: "/login" },
    { action: "click", target: { type: "role", role: "button", name: "不存在的按钮" } },
  ]);
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_001");
});

// 8. 元素匹配多个 → 交互定位歧义 E2E_002（不盲目点第一个）；断言多匹配则任一处命中即通过
test("故障8 元素匹配多个 → 交互 E2E_002；断言多匹配任一处命中即通过", async () => {
  // 8a. 点击类交互：多匹配必须报歧义（不猜）
  const ambiguity = await run([
    { action: "navigate", url: "/faults" },
    { action: "click", target: { type: "css", name: "a" } },
  ]);
  assert.equal(ambiguity.status, "FAILED");
  assert.equal(ambiguity.steps[1].errorCode, "E2E_002");

  // 8b. 文本断言：同一文字出现多处（按钮 + 状态文本）——任一处命中即断言成立
  const anyMatch = await run([
    { action: "navigate", url: "/status" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_text", target: { type: "text", name: "禁用" }, expected: "禁用" },
  ]);
  assert.equal(anyMatch.status, "PASSED");
  assert.equal(anyMatch.steps[2].status, "PASSED");

  // 8c. 可见性断言：多匹配任一处可见即通过
  const anyVisible = await run([
    { action: "navigate", url: "/status" },
    { action: "click", target: { type: "role", role: "button", name: "禁用" } },
    { action: "assert_visible", target: { type: "text", name: "禁用" } },
  ]);
  assert.equal(anyVisible.status, "PASSED");

  // 8d. 内容不匹配仍属断言失败 E2E_006
  const mismatch = await run([
    { action: "navigate", url: "/status" },
    { action: "assert_text", target: { type: "text", name: "不存在的文案XYZ" }, expected: "不存在的文案XYZ" },
  ]);
  assert.equal(mismatch.status, "FAILED");
  assert.equal(mismatch.steps[1].errorCode, "E2E_006");
});

// 9. 页面跳转失败（永不响应）→ 导航异常 E2E_007
test("故障9 页面跳转失败 → E2E_007", async () => {
  const result = await run([{ action: "navigate", url: "/hang" }], { navigationTimeoutMs: 2000 });
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_007");
});

// 10. 执行过程中取消 → CANCELLED + 后续步骤 NOT_EXECUTED
// 高负载下 setup（启动浏览器/挂守卫）可能超过取消等待：此时取消在 setup 期生效，
// 合法结果为 CANCELLED + 空步骤；执行期取消则步骤 0 失败 + 后续 NOT_EXECUTED。两种都断言。
test("故障10 执行中取消 → CANCELLED（E2E_014）+ 后续步骤 NOT_EXECUTED", async () => {
  const token = { cancelled: false, timeout: false, onCancel: null };
  const timer = setTimeout(() => {
    token.cancelled = true;
    token.onCancel?.();
  }, 2500);
  try {
    const result = await run(
      [
        { action: "navigate", url: "/hang" },
        { action: "assert_text", target: { type: "text", name: "任何内容" }, expected: "任何内容" },
      ],
      { navigationTimeoutMs: 30000, cancelToken: token },
    );
    assert.equal(result.status, "CANCELLED");
    assert.equal(result.error.code, "E2E_014");
    if (result.steps.length === 2) {
      assert.equal(result.steps[0].errorCode, "E2E_014");
      assert.equal(result.steps[1].status, "NOT_EXECUTED");
    }
  } finally {
    clearTimeout(timer);
  }
});

// 11. 任务超时 → ERROR（E2E_013）
test("故障11 任务超时 → ERROR（E2E_013）", async () => {
  const result = await run([{ action: "navigate", url: "/hang" }], {
    navigationTimeoutMs: 30000,
    overallTimeoutMs: 1200,
  });
  assert.equal(result.status, "ERROR");
  assert.equal(result.error.code, "E2E_013");
});

// 12a. 元素不可见（display:none）→ E2E_003（快报）或 E2E_005（可见性等待超时）
// 两种都是 Playwright 对同一注入缺陷的合法分类（立即报告不可见 vs 等到超时）；
// 本质保证：场景 FAILED 且按钮未被点击成功。role 定位器会因无障碍树排除而走 E2E_001，故用 css。
test("故障12a 元素不可见 → E2E_003/E2E_005", async () => {
  const result = await run(
    [
      { action: "navigate", url: "/status?fault=hidden" },
      { action: "click", target: { type: "css", name: "#disable" } },
    ],
    { timeoutMs: 1500 },
  );
  assert.equal(result.status, "FAILED");
  assert.ok(["E2E_003", "E2E_005"].includes(result.error.code), `实际分类 ${result.error.code}`);
});

// 12b. 元素永不稳定（持续动画，bounding box 每帧变化）→ 动作等到超时 E2E_005
test("故障12b 元素永不稳定 → 动作超时 E2E_005", async () => {
  const result = await run(
    [
      { action: "navigate", url: "/status?fault=unstable" },
      { action: "click", target: { type: "css", name: "#disable" } },
    ],
    { timeoutMs: 1500 },
  );
  assert.equal(result.status, "FAILED");
  assert.equal(result.error.code, "E2E_005");
});

// 证据落盘：失败保存截图 + Trace，成功不落盘
test("证据：失败时保存 failure.png + trace.zip，成功不落盘", async () => {
  const artifactDir = await mkdtemp(join(tmpdir(), "e2e-art-"));
  const failed = await run([{ action: "navigate", url: "/status?fault=disabled" }, { action: "click", target: { type: "role", role: "button", name: "禁用" } }], { artifactDir, timeoutMs: 1500 });
  assert.equal(failed.status, "FAILED");
  assert.ok(failed.artifacts.screenshotPath);
  assert.ok(failed.artifacts.tracePath);
  await access(failed.artifacts.screenshotPath);
  await access(failed.artifacts.tracePath);

  const passedDir = await mkdtemp(join(tmpdir(), "e2e-art-"));
  const passed = await run([{ action: "navigate", url: "/login" }], { artifactDir: passedDir });
  assert.equal(passed.status, "PASSED");
  assert.deepEqual(passed.artifacts, {});
});
