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

async function spawnCli(dir, task, { withCancel = false } = {}) {
  const taskFile = join(dir, "task.json");
  const resultFile = join(dir, "result.json");
  const cancelFile = join(dir, "cancel.flag");
  await writeFile(taskFile, JSON.stringify(task));
  const args = ["src/main.mjs", "--task-file", taskFile, "--result-file", resultFile];
  if (withCancel) args.push("--cancel-file", cancelFile);
  const child = spawn(process.execPath, args, {
    cwd: ROOT,
    env: { ...process.env, PLAYWRIGHT_BROWSERS_PATH: BROWSERS_PATH },
  });
  return { child, resultFile, cancelFile };
}

function waitForLine(child, predicate, timeoutMs = 20000) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("waitForLine 超时")), timeoutMs);
    const onData = (chunk) => {
      for (const line of String(chunk).split("\n")) {
        if (!line) continue;
        let obj;
        try {
          obj = JSON.parse(line);
        } catch {
          continue;
        }
        if (predicate(obj)) {
          clearTimeout(timer);
          child.stdout.off("data", onData);
          resolve(obj);
        }
      }
    };
    child.stdout.on("data", onData);
  });
}

function collect(child) {
  const lines = [];
  const onData = (chunk) => lines.push(...String(chunk).split("\n").filter(Boolean));
  child.stdout.on("data", onData);
  child.stderr.on("data", onData);
  const exitCode = new Promise((resolve) => child.on("exit", resolve));
  return { lines, exitCode };
}

const HANG_TASK = (runId) => ({
  runId,
  baseUrl,
  allowOrigins: [baseUrl],
  scenarios: [{ name: "hang", steps: [{ action: "navigate", url: "/hang" }] }],
  config: { navigationTimeoutMs: 30000 },
});

test("CLI 协议：正常执行 → 进度 JSON-lines + 结果文件 + 退出码 0", async () => {
  const dir = await mkdtemp(join(tmpdir(), "e2e-cli-"));
  const { child, resultFile } = await spawnCli(dir, {
    runId: "cli-happy",
    baseUrl,
    allowOrigins: [baseUrl],
    scenarios: [
      {
        name: "登录",
        steps: [
          { action: "navigate", url: "/login" },
          { action: "click", target: { type: "role", role: "button", name: "登录" } },
        ],
      },
    ],
  });
  const { lines, exitCode } = collect(child);
  assert.equal(await exitCode, 0);
  assert.ok(lines.some((l) => l.includes('"type":"task_started"')));
  assert.ok(lines.some((l) => l.includes('"type":"step_done"')));
  assert.ok(lines.some((l) => l.includes('"type":"run_done"')));
  const result = JSON.parse(await readFile(resultFile, "utf8"));
  assert.equal(result.status, "PASSED");
  assert.equal(result.counts.passed, 1);
  assert.equal(result.runnerPid, child.pid);
});

test("CLI 取消：写取消文件 → CANCELLED + 退出码 0 + 结果保留", async () => {
  const dir = await mkdtemp(join(tmpdir(), "e2e-cli-"));
  const { child, resultFile, cancelFile } = await spawnCli(dir, HANG_TASK("cli-cancel"), { withCancel: true });
  const { exitCode } = collect(child);
  const started = await waitForLine(child, (obj) => obj.type === "scenario_started");
  assert.ok(started.browserPid, "scenario_started 应携带 browserPid");
  await writeFile(cancelFile, "cancel");
  assert.equal(await exitCode, 0);
  const result = JSON.parse(await readFile(resultFile, "utf8"));
  assert.equal(result.status, "CANCELLED");
  assert.equal(result.scenarios[0].error.code, "E2E_014");
});

test("CLI 浏览器崩溃：外部 kill -9 浏览器 → ERROR（E2E_010）+ 退出码 0", async () => {
  const dir = await mkdtemp(join(tmpdir(), "e2e-cli-"));
  const { child, resultFile } = await spawnCli(dir, HANG_TASK("cli-crash"));
  const { exitCode } = collect(child);
  const started = await waitForLine(child, (obj) => obj.type === "scenario_started");
  process.kill(started.browserPid, "SIGKILL");
  assert.equal(await exitCode, 0);
  const result = JSON.parse(await readFile(resultFile, "utf8"));
  assert.equal(result.status, "ERROR");
  assert.equal(result.scenarios[0].error.code, "E2E_010");
});

test("CLI 非法 task：结构不合法 → 退出码 2", async () => {
  const dir = await mkdtemp(join(tmpdir(), "e2e-cli-"));
  const { child } = await spawnCli(dir, { runId: "bad" });
  const { exitCode } = collect(child);
  assert.equal(await exitCode, 2);
});
