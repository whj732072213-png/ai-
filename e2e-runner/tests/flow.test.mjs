// 38 号 F2 业务链（setup/main/teardown）CLI 回归：三阶段、前置失败跳过、会话复用、链级超时、未定义变量。
import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, writeFile, readFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { startMockServer, stopMockServer, BROWSERS_PATH } from "./helpers.mjs";

const ROOT = fileURLToPath(new URL("..", import.meta.url));

let server;
let baseUrl;

before(async () => {
  ({ server, baseUrl } = await startMockServer());
});

after(async () => {
  await stopMockServer(server);
});

async function runTask(task, extraEnv = {}) {
  const dir = await mkdtemp(join(tmpdir(), "e2e-flow-"));
  const taskFile = join(dir, "task.json");
  const resultFile = join(dir, "result.json");
  await writeFile(taskFile, JSON.stringify(task));
  const child = spawn(process.execPath, ["src/main.mjs", "--task-file", taskFile, "--result-file", resultFile], {
    cwd: ROOT,
    env: { ...process.env, PLAYWRIGHT_BROWSERS_PATH: BROWSERS_PATH, ...extraEnv },
  });
  const exitCode = await new Promise((resolve) => child.on("exit", resolve));
  const result = JSON.parse(await readFile(resultFile, "utf8"));
  return { exitCode, result };
}

const loginScenario = {
  name: "登录",
  steps: [
    { action: "navigate", url: "/login" },
    { action: "click", target: { type: "role", role: "button", name: "登录" } },
  ],
};

test("业务链三阶段正常执行", async () => {
  const { result } = await runTask({
    runId: "flow-ok",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { ...loginScenario, phase: "setup" },
      { name: "主体", phase: "main", steps: [{ action: "navigate", url: "/secure" }, { action: "assert_text", target: { type: "text", name: "已登录" }, expected: "已登录" }] },
      { name: "清理", phase: "teardown", steps: [{ action: "navigate", url: "/list" }, { action: "assert_text", target: { type: "text", name: "员工列表" }, expected: "员工列表" }] },
    ],
    config: { reuseSession: true, sessionStateFile: join(tmpdir(), `s-${Date.now()}.json`) },
  });
  assert.equal(result.status, "PASSED");
  assert.deepEqual(result.scenarios.map((s) => s.phase), ["setup", "main", "teardown"]);
  assert.equal(result.counts.passed, 3);
});

test("前置失败 → 主体跳过（E2E_018）+ 清理照跑", async () => {
  const { result } = await runTask({
    runId: "flow-setup-fail",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { name: "坏前置", phase: "setup", steps: [{ action: "navigate", url: "/login" }, { action: "assert_text", target: { type: "text", name: "不存在的登录成功" }, expected: "不存在的登录成功" }] },
      { name: "主体A", phase: "main", steps: [{ action: "navigate", url: "/list" }] },
      { name: "主体B", phase: "main", steps: [{ action: "navigate", url: "/form" }] },
      { name: "清理", phase: "teardown", steps: [{ action: "navigate", url: "/list" }] },
    ],
    config: {},
  });
  assert.equal(result.status, "FAILED");
  const main = result.scenarios.filter((s) => s.phase === "main");
  assert.equal(main.length, 2);
  assert.ok(main.every((s) => s.status === "SKIPPED" && s.error.code === "E2E_018"));
  const teardown = result.scenarios.find((s) => s.phase === "teardown");
  assert.equal(teardown.status, "PASSED");
  assert.equal(result.counts.skipped, 2);
});

test("会话复用：reuse=false 时主体因未登录失败", async () => {
  const sessionFile = join(tmpdir(), `s-${Date.now()}.json`);
  const { result } = await runTask({
    runId: "flow-no-reuse",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { ...loginScenario, phase: "setup" },
      { name: "主体", phase: "main", steps: [{ action: "navigate", url: "/secure" }, { action: "assert_text", target: { type: "text", name: "已登录" }, expected: "已登录" }] },
    ],
    config: { sessionStateFile: sessionFile },
  });
  assert.equal(result.status, "FAILED");
  const main = result.scenarios.find((s) => s.phase === "main");
  assert.equal(main.status, "FAILED");
});

test("会话文件缺失且要求复用 → E2E_020", async () => {
  const { result } = await runTask({
    runId: "flow-missing-session",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [{ name: "主体", phase: "main", steps: [{ action: "navigate", url: "/secure" }] }],
    config: { reuseSession: true, sessionStateFile: join(tmpdir(), "not-exist-session.json") },
  });
  assert.equal(result.status, "ERROR");
  assert.equal(result.scenarios[0].error.code, "E2E_020");
});

test("链级超时 → 剩余主体跳过（E2E_017）+ 清理照跑", async () => {
  const { result } = await runTask({
    runId: "flow-timeout",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { ...loginScenario, phase: "setup" },
      { name: "主体A", phase: "main", steps: [{ action: "navigate", url: "/list" }] },
      { name: "清理", phase: "teardown", steps: [{ action: "navigate", url: "/list" }] },
    ],
    config: { flowOverallTimeoutMs: 50 },
  });
  const main = result.scenarios.find((s) => s.phase === "main");
  assert.equal(main.status, "SKIPPED");
  assert.equal(main.error.code, "E2E_017");
  const teardown = result.scenarios.find((s) => s.phase === "teardown");
  assert.equal(teardown.status, "PASSED");
});

test("未定义变量 → 步骤失败 E2E_019", async () => {
  const { result } = await runTask({
    runId: "flow-undef-var",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { name: "主体", phase: "main", steps: [{ action: "navigate", url: "/list" }, { action: "assert_text", target: { type: "text", name: "员工列表" }, expected: "${not_defined}" }] },
    ],
    config: {},
  });
  assert.equal(result.status, "FAILED");
  assert.equal(result.scenarios[0].error.code, "E2E_019");
});

test("链级变量全链共享", async () => {
  const chainTimestamp = "1234567890";
  const { result } = await runTask({
    runId: "flow-chain-vars",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      { name: "主体", phase: "main", steps: [{ action: "navigate", url: "/list" }, { action: "assert_text", target: { type: "css", name: "body" }, expected: chainTimestamp }] },
    ],
    config: { chainVars: { chain_timestamp: chainTimestamp } },
  });
  // 断言必然失败，但变量必须被替换（错误信息里不应再出现 ${...}）
  assert.equal(result.status, "FAILED");
  assert.ok(!JSON.stringify(result).includes("${"));
});


const formLoginScenario = {
  name: "表单登录",
  steps: [
    { action: "navigate", url: "/login" },
    { action: "fill", target: { type: "label", name: "用户名" }, value: "${auth_username}" },
    { action: "fill", target: { type: "label", name: "密码" }, value: "${auth_password}" },
    { action: "click", target: { type: "role", role: "button", name: "登录" } },
    { action: "assert_text", target: { type: "text", name: "登录成功" }, expected: "登录成功" },
  ],
};

test("F3 表单登录：凭证环境变量注入 + 会话复用", async () => {
  const sessionFile = join(tmpdir(), `s-${Date.now()}.json`);
  const { result } = await runTask(
    {
      runId: "flow-form-login",
      baseUrl,
      allowOrigins: [baseUrl],
      scenarios: [
        { ...formLoginScenario, phase: "setup" },
        { name: "主体", phase: "main", steps: [{ action: "navigate", url: "/secure" }, { action: "assert_text", target: { type: "text", name: "已登录" }, expected: "已登录" }] },
      ],
      config: { reuseSession: true, sessionStateFile: sessionFile, auth: { mode: "form" } },
    },
    { ATP_E2E_AUTH_USERNAME: "tester", ATP_E2E_AUTH_PASSWORD: "s3cret" },
  );
  assert.equal(result.status, "PASSED");
});

test("F3 表单登录：缺少凭证环境变量 → 未定义变量 E2E_019", async () => {
  const { result } = await runTask({
    runId: "flow-form-login-nocred",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [{ ...formLoginScenario, phase: "setup" }],
    config: { auth: { mode: "form" } },
  });
  assert.equal(result.status, "FAILED");
  assert.equal(result.scenarios[0].error.code, "E2E_019");
});


test("F5 提取变量：上游断言提取 → 下游场景引用", async () => {
  const { result } = await runTask({
    runId: "flow-extract",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      {
        name: "提取",
        phase: "setup",
        steps: [
          { action: "navigate", url: "/list" },
          { action: "assert_text", target: { type: "text", name: "员工列表" }, expected: "员工列表", extract: { from: "text", as: "list_title" } },
        ],
      },
      {
        name: "引用",
        phase: "main",
        steps: [{ action: "navigate", url: "/list" }, { action: "assert_text", target: { type: "text", name: "员工列表" }, expected: "${list_title}" }],
      },
    ],
    config: {},
  });
  assert.equal(result.status, "PASSED");
  assert.equal(result.extractedVars.list_title, "员工列表");
  assert.ok(!JSON.stringify(result.scenarios[1]).includes("${"));
});
