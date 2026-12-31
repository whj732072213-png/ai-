#!/usr/bin/env node
// E2E Runner CLI：受控子进程协议。
// 输入：task JSON 文件（--task-file）；输出：result JSON 文件（--result-file，默认 task 同路径 .result.json）；
// 进度：stdout JSON-lines（task_started/scenario_started/step_done/scenario_done/run_done）；
// 取消：轮询 --cancel-file 是否存在 + SIGTERM/SIGINT → 协作式取消（关闭当前页面打断进行中的操作）。
// 退出码：0 = 正常完成（业务结果在 result 文件，PASSED/FAILED/ERROR/CANCELLED 均 0）；
//         2 = task 参数/文件错误；3 = Runner 崩溃（result 文件可能缺失或含 run_error）。
import { readFile, writeFile, access } from "node:fs/promises";
import { runScenario } from "./runner.mjs";

function parseArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === "--task-file") args.taskFile = argv[++i];
    else if (argv[i] === "--result-file") args.resultFile = argv[++i];
    else if (argv[i] === "--cancel-file") args.cancelFile = argv[++i];
  }
  return args;
}

function stdout(event) {
  process.stdout.write(JSON.stringify(event) + "\n");
}

// Runner 自身崩溃兜底：未处理拒绝记录不退出（浏览器被杀等竞态），真正未捕获异常退出码 3
process.on("unhandledRejection", (reason) => {
  console.error(`unhandledRejection: ${String(reason?.message ?? reason)}`);
});
process.on("uncaughtException", (error) => {
  console.error(`uncaughtException: ${error?.stack ?? error}`);
  process.exit(3);
});

async function fileExists(path) {
  if (!path) return false;
  try {
    await access(path);
    return true;
  } catch {
    return false;
  }
}

function aggregateFlow(scenarioResults) {
  // teardown 结果不参与整链状态（残留数据用 teardown 场景结果行/residue 表达）
  if (scenarioResults.some((r) => r.status === "CANCELLED" && r.phase !== "teardown")) return "CANCELLED";
  const decisive = scenarioResults.filter((r) => r.phase !== "teardown");
  // 链级超时（E2E_017）即使只表现为 SKIPPED 也按执行异常收敛，避免「全部跳过却显示通过」
  if (decisive.some((r) => r.status === "ERROR" || r.error?.code === "E2E_017")) return "ERROR";
  if (decisive.some((r) => r.status === "FAILED")) return "FAILED";
  if (!decisive.some(r => r.phase === "main" && r.status === "PASSED")) return "ERROR";
  if (decisive.some(r => r.status !== "PASSED")) return "ERROR";
  return "PASSED";
}

function buildRunResult(task, scenarioResults, status, startedAt, startedMs, errorMessage = "", extractedVars = {}) {
  const counts = { total: scenarioResults.length, passed: 0, failed: 0, error: 0, cancelled: 0, skipped: 0 };
  for (const r of scenarioResults) {
    if (r.status === "PASSED") counts.passed += 1;
    else if (r.status === "FAILED") counts.failed += 1;
    else if (r.status === "ERROR") counts.error += 1;
    else if (r.status === "CANCELLED") counts.cancelled += 1;
    else if (r.status === "SKIPPED") counts.skipped += 1;
  }
  return {
    runId: task.runId,
    status,
    startedAt,
    finishedAt: new Date().toISOString(),
    durationMs: Math.floor(performance.now()) - startedMs,
    counts,
    scenarios: scenarioResults,
    extractedVars,
    errorMessage,
    runnerPid: process.pid,
  };
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.taskFile) {
    console.error("用法: node main.mjs --task-file <path> [--result-file <path>] [--cancel-file <path>]");
    process.exit(2);
  }
  let task;
  try {
    task = JSON.parse(await readFile(args.taskFile, "utf8"));
  } catch (error) {
    console.error(`task 文件读取/解析失败: ${error.message}`);
    process.exit(2);
  }
  if (!task || typeof task !== "object" || !Array.isArray(task.scenarios) || !task.baseUrl) {
    console.error("task 结构不合法：需要 { runId, baseUrl, scenarios: [...] }");
    process.exit(2);
  }

  const config = task.config ?? {};
  const resultFile = args.resultFile ?? `${args.taskFile}.result.json`;
  const startedAt = new Date().toISOString();
  const startedMs = Math.floor(performance.now());

  const cancelToken = { cancelled: false, timeout: false, onCancel: null };
  let watcher = null;
  if (args.cancelFile) {
    watcher = setInterval(async () => {
      if (await fileExists(args.cancelFile)) {
        cancelToken.cancelled = true;
        cancelToken.onCancel?.();
      }
    }, config.cancelPollMs ?? 150);
  }
  let signalHandled = false;
  const onSignal = () => {
    if (signalHandled) return;
    signalHandled = true;
    cancelToken.cancelled = true;
    cancelToken.onCancel?.();
  };
  process.on("SIGTERM", onSignal);
  process.on("SIGINT", onSignal);

  const PHASES = ["setup", "main", "teardown"];
  const phaseOf = (sc) => (PHASES.includes(sc?.phase) ? sc.phase : "main");
  const scenarioResults = [];
  const makeSkipped = (sc, code, message) => {
    const now = new Date().toISOString();
    return {
      name: sc?.name ?? "未命名场景",
      phase: phaseOf(sc),
      status: "SKIPPED",
      startedAt: now,
      finishedAt: now,
      durationMs: 0,
      steps: [],
      error: { code, message },
    };
  };
  const flowDeadline = config.flowOverallTimeoutMs ? startedMs + config.flowOverallTimeoutMs : null;
  const flowExtracted = {}; // 上游场景提取的变量，向后继场景传递（38 号 F5）
  // F3 表单登录：凭证由后端经子进程环境变量注入，不落 task.json/日志/证据
  // 未注入的环境变量保持 undefined：场景里使用对应占位变量会 E2E_019 fail-fast，避免空密码静默提交
  const auth =
    config.auth?.mode === "form"
      ? { username: process.env.ATP_E2E_AUTH_USERNAME, password: process.env.ATP_E2E_AUTH_PASSWORD }
      : null;
  let setupFailed = false;
  // teardown 尽力执行：取消后仍尝试清理（第二次取消由 watchdog 强杀兜底）
  const teardownToken = { cancelled: false, timeout: false, onCancel: null };

  try {
    stdout({ type: "task_started", runId: task.runId, scenarioCount: task.scenarios.length });
    for (const phase of PHASES) {
      const phaseScenarios = task.scenarios.filter((sc) => phaseOf(sc) === phase);
      if (phaseScenarios.length === 0) continue;
      for (let j = 0; j < phaseScenarios.length; j += 1) {
        const sc = phaseScenarios[j];
        const i = task.scenarios.indexOf(sc);
        const emitSkip = (code, message) => {
          scenarioResults.push(makeSkipped(sc, code, message));
          stdout({ type: "scenario_done", runId: task.runId, scenarioIndex: i, phase, status: "SKIPPED" });
        };
        if (phase !== "teardown" && setupFailed) {
          emitSkip("E2E_018", "前置场景失败，主体跳过");
          continue;
        }
        if (phase !== "teardown" && flowDeadline && Math.floor(performance.now()) > flowDeadline) {
          emitSkip("E2E_017", "业务链超过时限");
          continue;
        }
        if (phase !== "teardown" && cancelToken.cancelled) {
          emitSkip("E2E_014", "用户取消，场景未执行");
          continue;
        }
        const artifactBase = config.artifactDir ?? null;
        const result = await runScenario(sc, {
          baseUrl: task.baseUrl,
          headless: config.headless ?? true,
          viewport: config.viewport,
          timeoutMs: config.timeoutMs,
          navigationTimeoutMs: config.navigationTimeoutMs,
          channel: config.channel,
          allowOrigins: task.allowOrigins,
          artifactDir: artifactBase ? `${artifactBase}/${phase}/scenario-${j + 1}` : null,
          overallTimeoutMs: config.overallTimeoutMs,
          executionMode: config.executionMode ?? "smoke",
          chainVars: config.chainVars,
          extraVars: flowExtracted,
          auth,
          storageStatePath:
            config.reuseSession && phase !== "setup" && config.sessionStateFile ? config.sessionStateFile : null,
          saveStorageStatePath:
            config.reuseSession && phase === "setup" && j === phaseScenarios.length - 1 && config.sessionStateFile
              ? config.sessionStateFile
              : null,
          cancelToken: phase === "teardown" ? teardownToken : cancelToken,
          onProgress: (type, payload) => stdout({ type, runId: task.runId, scenarioIndex: i, phase, ...payload }),
        });
        result.phase = phase;
        if (result.extractedVars) Object.assign(flowExtracted, result.extractedVars);
        scenarioResults.push(result);
        stdout({ type: "scenario_done", runId: task.runId, scenarioIndex: i, phase, status: result.status });
        if (phase === "setup" && result.status !== "PASSED") {
          setupFailed = true;
        }
        // continue_on_failure=false：main 首败即停，剩余 main 标记 SKIPPED（38 号 F2：teardown 不受影响）
        if (phase === "main" && config.continue_on_failure === false && result.status !== "PASSED") {
          for (let rest = j + 1; rest < phaseScenarios.length; rest += 1) {
            scenarioResults.push(makeSkipped(phaseScenarios[rest], "E2E_014", "前序场景失败，跳过"));
            const restIndex = task.scenarios.indexOf(phaseScenarios[rest]);
            stdout({ type: "scenario_done", runId: task.runId, scenarioIndex: restIndex, phase, status: "SKIPPED" });
          }
          break;
        }
      }
    }
  } catch (cause) {
    const message = String(cause?.message ?? cause);
    stdout({ type: "run_error", runId: task.runId, message });
    const errorResult = buildRunResult(task, scenarioResults, "ERROR", startedAt, startedMs, message, flowExtracted);
    await writeFile(resultFile, JSON.stringify(errorResult, null, 2));
    process.exit(3);
  } finally {
    if (watcher) clearInterval(watcher);
  }

  const finalResult = buildRunResult(task, scenarioResults, aggregateFlow(scenarioResults), startedAt, startedMs, "", flowExtracted);
  await writeFile(resultFile, JSON.stringify(finalResult, null, 2));
  stdout({ type: "run_done", runId: task.runId, status: finalResult.status, resultFile });
  process.exitCode = 0;
}

main();
