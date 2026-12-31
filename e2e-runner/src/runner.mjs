import { chromium } from "playwright";
import { execSync } from "node:child_process";
import { access } from "node:fs/promises";
import { requireUnique, resolveActionLocator, resolveLocator, resolveScopeContainer } from "./locator.mjs";
import { E2EError, validateScenario } from "./schema.mjs";
import { attachContextGuard, attachPageGuard, validateAllowOrigins } from "./guard.mjs";
import { attachEventCollectors, createEvents } from "./events.mjs";
import { startTrace, saveFailureArtifacts, stopTraceWithoutSaving } from "./artifacts.mjs";
import { createTemplateContext } from "./templates.mjs";

// 归类为「执行环境/Runner 异常」的错误码 → 场景状态 ERROR（其余为 FAILED）
const RUN_ERROR_CODES = new Set(["E2E_010", "E2E_011", "E2E_012", "E2E_013", "E2E_016", "E2E_020"]);

/** 获取浏览器主进程 PID：Playwright 1.65 已移除 browser.process()，改用 CDP SystemInfo.getProcessInfo。 */
export async function getBrowserPid(browser) {
  try {
    const session = await browser.newBrowserCDPSession();
    const { processInfo } = await session.send("SystemInfo.getProcessInfo");
    await session.detach();
    const browserProcess = processInfo.find((p) => p.type === "browser");
    return browserProcess?.id ?? null;
  } catch {
    return null;
  }
}

// Preserve only known non-sensitive status labels. Do not copy arbitrary page text, input or URLs.
const PUBLIC_STATUS = new Set(["处理中", "待处理", "已退款", "未退款", "已支付", "未支付", "退款中",
  "已核验", "已使用", "未使用", "已取消", "已完成", "已提交", "待审批", "启用", "禁用", "成功", "失败"]);
function safeStatus(value) {
  return PUBLIC_STATUS.has(value) ? value : "已隐藏";
}
function countEvidence(step, observed) {
  if (step.action !== "assert_count") return {};
  return { actual: { operator: "equals", expected: step.expected, observed } };
}

function failureEvidence(error) {
  const details = error.details || {};
  if (error.code !== "E2E_006" || !Object.hasOwn(details, "actual")) return {};
  return {actual:{expected:details.expected, observed:details.actual, operator:details.operator ?? "equals"}};
}

export async function runScenario(scenario, options = {}) {
  validateScenario(scenario);
  const baseUrl = options.baseUrl;
  if (!baseUrl) throw new E2EError("E2E_011", "缺少测试环境 baseUrl");

  const allowOrigins = options.allowOrigins ?? [new URL(baseUrl).origin];
  validateAllowOrigins(allowOrigins);
  const cancelToken = options.cancelToken ?? { cancelled: false, timeout: false, onCancel: null };

  let browser;
  let context;
  let page;
  let browserPid = null;
  const steps = [];
  const cleanup = { executed: false, status: "SKIPPED", steps: [] };
  const events = createEvents();
  const startedAt = new Date().toISOString();
  const startedMs = Math.floor(performance.now());
  let status = "PASSED";
  let error = null;
  let artifacts = {};
  let tracePath = null;
  const deadlineMs = options.overallTimeoutMs ? startedMs + options.overallTimeoutMs : null;
  // 最小变量系统（33 §13.1 时间变量/随机唯一数据；复杂变量仍延后）：
  // ${timestamp} / ${random_string} 在步骤字符串字段中替换，用于测试数据唯一标识。
  const vars = {
    ...(options.chainVars || {}), // 链级变量（38 号 F2）：全链共享，场景级同名时被下方覆盖
    ...(options.auth
      ? { auth_username: options.auth.username, auth_password: options.auth.password }
      : {}), // F3 表单登录占位变量（未注入为 undefined → 使用处 E2E_019）
    timestamp: String(Date.now()),
    random_string: Math.random().toString(16).slice(2, 10),
    ...(options.extraVars || {}), // 上游场景提取的变量（38 号 F5，提取值优先）
  };
  const extractedVars = {}; // 断言提取的变量：场景内后续步骤与下游场景引用（38 号 F5）
  // T1.1 参数化数据模板（49 号 1a）：函数模板（uuid/rand/date/seq/pad/upper/lower）由模板上下文求值，
  // 稳定函数同 Run 内同表达式缓存（创建/删除同值闭环），seq 每次出现自增 1；
  // ${timestamp}/${random_string}/链级变量/提取变量维持原变量表语义（38 号 F2/F5）。
  const templateCtx = createTemplateContext(vars);
  const interpolate = (step) => {
    if (!step || typeof step !== "object") return step;
    const raw = JSON.stringify(step);
    const replaced = templateCtx.resolve(raw);
    const left = replaced.match(/\$\{[^}]*\}/);
    if (left) {
      const available = Object.keys(vars)
        .filter((key) => !key.startsWith("_") && vars[key] !== undefined)
        .join("、");
      throw new E2EError(
        "E2E_019",
        `未定义变量或无法解析的模板: ${left[0]}（当前可用变量：${available || "无"}；动态函数 uuid/rand/date/seq/pad/upper/lower 也可用）`,
      );
    }
    return JSON.parse(replaced);
  };

  const progress = (type, payload) => {
    if (typeof options.onProgress === "function") options.onProgress(type, payload);
  };

  const checkToken = (index) => {
    if (cancelToken.timeout) throw new E2EError("E2E_013", "任务超时（RUN_TIMEOUT）", { stepIndex: index });
    if (cancelToken.cancelled) throw new E2EError("E2E_014", "用户取消（RUN_CANCELLED）", { stepIndex: index });
  };

  // A cancel or timeout can arrive after the last action, with no next step to check the token.
  const settleToken = () => {
    if (status !== "PASSED") return;
    if (cancelToken.timeout || (deadlineMs && Math.floor(performance.now()) >= deadlineMs)) {
      status = "ERROR";
      error = { code:"E2E_013", message:"任务超时（RUN_TIMEOUT）" };
    } else if (cancelToken.cancelled) {
      status = "CANCELLED";
      error = { code:"E2E_014", message:"用户取消（RUN_CANCELLED）" };
    }
  };

  let overallTimer = null;
  if (deadlineMs) {
    overallTimer = setTimeout(() => {
      cancelToken.timeout = true;
      cancelToken.onCancel?.();
    }, options.overallTimeoutMs);
  }

  try {
    if (options.storageStatePath) {
      try {
        await access(options.storageStatePath);
      } catch {
        throw new E2EError("E2E_020", "会话状态缺失（登录前置未生效），拒绝无状态执行");
      }
    }
    // 实测记录（2026-12-08，见 docs/06-迭代记录.md WP1a）：
    // Playwright 1.65.0 默认 headless 使用 chromium-headless-shell-1254，
    // 在 macOS 26.5 上元素可见但 actionability 永不 settle（click 必超时）。
    // 改用完整 chromium 二进制（channel: "chromium"）恢复正常；后续 Playwright 版本修复后再评估回退。
    const launchOptions = { headless: options.headless ?? true };
    if (launchOptions.headless) launchOptions.channel = options.channel ?? "chromium";
    browser = await chromium.launch(launchOptions);
    browserPid = await getBrowserPid(browser);
    context = await browser.newContext({
      viewport: options.viewport ?? { width: 1440, height: 900 },
      ...(options.storageStatePath ? { storageState: options.storageStatePath } : {}),
    });
    // 取消/超时：仅在 setup 完成后才允许关闭当前页面——
    // 否则取消定时器可能在守卫挂载期间触发，页面被提前关闭导致守卫 fail-closed（实测 flake 根因）。
    let setupDone = false;
    cancelToken.onCancel = () => {
      if (setupDone && page) page.close().catch(() => {});
    };

    // 先创建主页面，再挂 context 级守卫：弹窗监听器只处理此后新开的页面（避免误关主页面）
    page = await context.newPage();
    const contextGuard = await attachContextGuard(context, { allowOrigins, onBlock: (b) => events.guardBlocks.push(b) });

    context.setDefaultTimeout(options.timeoutMs ?? 5000);
    context.setDefaultNavigationTimeout(options.navigationTimeoutMs ?? 10000);
    await attachPageGuard(page, { allowOrigins, onBlock: (b) => events.guardBlocks.push(b) });
    attachEventCollectors(page, events);
    setupDone = true;

    const artifactDir = options.artifactDir ?? null;
    tracePath = await startTrace(context, artifactDir);
    progress("scenario_started", { name: scenario.name ?? "", totalSteps: scenario.steps.length, browserPid });

    let anyActionStarted = false;
    for (let index = 0; index < scenario.steps.length; index += 1) {
      let actionStarted = false;
      let step;
      let stepStartedAt;
      let stepStartedMs;
      try {
        checkToken(index);
        if (deadlineMs && Math.floor(performance.now()) > deadlineMs) {
          cancelToken.timeout = true;
          throw new E2EError("E2E_013", "任务超时（RUN_TIMEOUT）", { stepIndex: index });
        }
        stepStartedAt = new Date().toISOString();
        stepStartedMs = Math.floor(performance.now());
        step = interpolate(scenario.steps[index]);
        // T2.1 条件执行：条件不成立 → skipped（独立状态，不计入 passed/failed）；
        // 条件判断异常走下方 catch → failed。
        if (step.when) {
          const verdict = await evaluateCondition(page, step.when, step);
          if (!verdict.met) {
            steps.push({
              index,
              action: step.action,
              status: "SKIPPED",
              skipReason: verdict.reason,
              startedAt: stepStartedAt,
              durationMs: stepStartedMs == null ? 0 : Math.floor(performance.now()) - stepStartedMs,
            });
            progress("step_done", { index, action: step.action, status: "SKIPPED", skipReason: verdict.reason });
            continue;
          }
        }
        // T2.2 固定次数循环：展开执行——每个子步骤/每轮独立结果（round 落库）；
        // 子步骤失败中断循环，抛给外层 catch 记为 repeat 步骤失败（后续步骤 NOT_EXECUTED）。
        if (step.action === "repeat") {
          actionStarted = true; // 循环已开始：取消/超时不走「步骤边界」分支
          anyActionStarted = true;
          // T2.3：冒烟模式不执行循环（快速路径）；回归模式完整执行
          if ((options.executionMode ?? "smoke") === "smoke") {
            const reason = "smoke 模式不执行循环";
            steps.push({
              index,
              action: "repeat",
              status: "SKIPPED",
              skipReason: reason,
              startedAt: stepStartedAt,
              durationMs: stepStartedMs == null ? 0 : Math.floor(performance.now()) - stepStartedMs,
            });
            progress("step_done", { index, action: "repeat", status: "SKIPPED", skipReason: reason });
            continue;
          }
          for (let round = 1; round <= step.times; round += 1) {
            let roundFailed = null;
            for (let subIndex = 0; subIndex < step.steps.length; subIndex += 1) {
              const subStartedAt = new Date().toISOString();
              const subStartedMs = Math.floor(performance.now());
              let sub = step.steps[subIndex];
              try {
                sub = interpolate(sub);
                checkToken(index);
                if (sub.when) {
                  const verdict = await evaluateCondition(page, sub.when, sub);
                  if (!verdict.met) {
                    steps.push({
                      index, round, subIndex, action: sub.action, status: "SKIPPED",
                      skipReason: verdict.reason, startedAt: subStartedAt, durationMs: Math.floor(performance.now()) - subStartedMs,
                    });
                    progress("step_done", { index, round, subIndex, action: sub.action, status: "SKIPPED", skipReason: verdict.reason });
                    continue;
                  }
                }
                const observed = await executeStep(page, sub, baseUrl, allowOrigins, extractedVars);
                Object.assign(vars, extractedVars);
                steps.push({
                  index, round, subIndex, action: sub.action, status: "PASSED",
                  startedAt: subStartedAt, durationMs: Math.floor(performance.now()) - subStartedMs,
                  ...countEvidence(sub, observed),
                  ...(sub.extract ? { extracted: extractedVars[sub.extract.as] } : {}),
                });
                progress("step_done", { index, round, subIndex, action: sub.action, status: "PASSED" });
              } catch (cause) {
                const classified =
                  cancelToken.timeout
                    ? new E2EError("E2E_013", "任务超时（RUN_TIMEOUT）")
                    : cancelToken.cancelled
                      ? new E2EError("E2E_014", "用户取消（RUN_CANCELLED）")
                      : classifyError(cause, sub.action);
                steps.push({
                  index, round, subIndex, action: sub.action, status: "FAILED",
                  errorCode: classified.code, errorMessage: classified.message, ...failureEvidence(classified),
                  startedAt: subStartedAt, durationMs: Math.floor(performance.now()) - subStartedMs,
                });
                progress("step_done", { index, round, subIndex, action: sub.action, status: "FAILED", errorCode: classified.code });
                roundFailed = classified;
                break;
              }
            }
            steps.push({ index, round, action: "repeat:round", status: roundFailed ? "FAILED" : "PASSED" });
            if (roundFailed) throw roundFailed;
          }
          steps.push({
            index,
            round: 0,
            action: "repeat",
            status: "PASSED",
            actual: { rounds: step.times, subSteps: step.times * step.steps.length },
          });
          progress("step_done", { index, action: "repeat", status: "PASSED" });
          continue;
        }
        actionStarted = true;
        anyActionStarted = true;
        const observed = await executeStep(page, step, baseUrl, allowOrigins, extractedVars);
        Object.assign(vars, extractedVars); // 提取值立即对后续步骤可见
        steps.push({
          index,
          action: step.action,
          status: "PASSED",
          startedAt: stepStartedAt,
          durationMs: stepStartedMs == null ? 0 : Math.floor(performance.now()) - stepStartedMs,
          ...countEvidence(step, observed),
          ...(step.extract ? { extracted: extractedVars[step.extract.as] } : {}),
        });
        progress("step_done", { index, action: step.action, status: "PASSED" });
      } catch (cause) {
        const classified =
          cancelToken.timeout
            ? new E2EError("E2E_013", "任务超时（RUN_TIMEOUT）")
            : cancelToken.cancelled
              ? new E2EError("E2E_014", "用户取消（RUN_CANCELLED）")
              : classifyError(cause, step?.action);
        // 取消/超时发生在“步骤边界”（动作尚未开始）：不追加当前步骤结果，保持既有契约；
        // 但必须留在 try 内继续走后面的 cleanup 分支，不能直接抛到外层 catch 跳过清理。
        if (!actionStarted && (classified.code === "E2E_014" || classified.code === "E2E_013")) {
          status = classified.code === "E2E_014" ? "CANCELLED" : "ERROR";
          error = { code: classified.code, message: classified.message, stepIndex: index };
          for (let rest = index; rest < scenario.steps.length; rest += 1) {
            steps.push({ index: rest, action: scenario.steps[rest].action, status: "NOT_EXECUTED" });
          }
          break;
        }
        steps.push({
          index,
          action: step?.action ?? scenario.steps[index].action,
          status: "FAILED",
          errorCode: classified.code,
          errorMessage: classified.message, ...failureEvidence(classified),
          startedAt: stepStartedAt,
          durationMs: stepStartedMs == null ? 0 : Math.floor(performance.now()) - stepStartedMs,
        });
        progress("step_done", { index, action: step?.action ?? "", status: "FAILED", errorCode: classified.code });
        status = classified.code === "E2E_014" ? "CANCELLED" : RUN_ERROR_CODES.has(classified.code) ? "ERROR" : "FAILED";
        error = { code: classified.code, message: classified.message, stepIndex: index };
        // 后续依赖步骤不得继续盲目执行：标记 NOT_EXECUTED
        for (let rest = index + 1; rest < scenario.steps.length; rest += 1) {
          steps.push({ index: rest, action: scenario.steps[rest].action, status: "NOT_EXECUTED" });
        }
        break;
      }
    }

    settleToken();
    if (status === "PASSED") {
      await stopTraceWithoutSaving(context, tracePath);
    } else {
      // 失败与取消都保留证据（取消时页面状态可能正在变化，证据同样有价值）
      artifacts = await saveFailureArtifacts(context, page, artifactDir, tracePath);
    }

    // 清理步骤（33 §13.2 / R1 P1-05）：场景结束后执行（含失败/取消）；结果单独记录，不覆盖原始结果。
    // 取消场景的受控清理：浏览器/context 仍存活时允许新开页面执行；已关闭/强杀则明确 NOT_EXECUTED。
    const cleanupRequested = Array.isArray(scenario.cleanup_steps) && scenario.cleanup_steps.length > 0;
    if (cleanupRequested) {
      const stepsExecuted = anyActionStarted || steps.some((item) => item.status === "PASSED");
      let browserAlive = false;
      try {
        browserAlive = Boolean(browser && typeof browser.isConnected === "function" && browser.isConnected());
      } catch {
        browserAlive = false;
      }
      if (status === "CANCELLED" && !stepsExecuted) {
        cleanup.executed = false;
        cleanup.status = "NOT_EXECUTED";
        cleanup.reason = "cancelled_before_any_step";
      } else if (!browserAlive || !context) {
        cleanup.executed = false;
        cleanup.status = "NOT_EXECUTED";
        cleanup.reason = status === "CANCELLED" ? "cancelled_browser_closed" : "browser_closed";
      } else {
        let cleanupPage = page;
        try {
          if (status === "CANCELLED" || !cleanupPage || cleanupPage.isClosed()) {
            // 取消时 onCancel 会异步关闭当前页：取消场景统一新开页面，避免与关闭竞态；
            // 放行一次内部页面，避免被 context 级“弹窗一律关闭”守卫误杀。
            contextGuard.allowNextPage();
            cleanupPage = await context.newPage();
            await attachPageGuard(cleanupPage, { allowOrigins, onBlock: (b) => events.guardBlocks.push(b) });
          }
        } catch {
          contextGuard.cancelAllowNextPage();
          cleanupPage = null;
        }
        if (!cleanupPage) {
          cleanup.executed = false;
          cleanup.status = "NOT_EXECUTED";
          cleanup.reason = "cleanup_page_unavailable";
        } else {
          cleanup.executed = true;
          cleanup.status = "PASSED";
          for (let index = 0; index < scenario.cleanup_steps.length; index += 1) {
            let step = scenario.cleanup_steps[index];
            const startedMs = Math.floor(performance.now());
            try {
              step = interpolate(step);
              // T2.1：清理步骤同样支持条件执行（可选清理）
              if (step.when) {
                const verdict = await evaluateCondition(cleanupPage, step.when, step);
                if (!verdict.met) {
                  cleanup.steps.push({
                    index,
                    action: step.action,
                    status: "SKIPPED",
                    skipReason: verdict.reason,
                    durationMs: Math.floor(performance.now()) - startedMs,
                  });
                  continue;
                }
              }
              const observed = await executeStep(cleanupPage, step, baseUrl, allowOrigins, extractedVars);
              cleanup.steps.push({ index, action: step.action, status: "PASSED", ...countEvidence(step, observed), durationMs: Math.floor(performance.now()) - startedMs });
            } catch (cause) {
              const classified = classifyError(cause, step.action);
              cleanup.steps.push({
                index,
                action: step.action,
                status: "FAILED",
                errorCode: classified.code,
                errorMessage: classified.message, ...failureEvidence(classified),
                durationMs: Math.floor(performance.now()) - startedMs,
              });
              cleanup.status = "FAILED";
            }
          }
        }
      }
      progress("cleanup_done", {
        cleanupStatus: cleanup.status,
        cleanupExecuted: cleanup.executed,
        cleanupReason: cleanup.reason ?? "",
        cleanupSteps: cleanup.steps.length,
      });
    }

    settleToken();
    if (options.saveStorageStatePath && status === "PASSED") {
      try {
        await context.storageState({ path: options.saveStorageStatePath });
      } catch {
        /* 会话保存失败不影响场景结果；后续场景将因 E2E_020 明确失败 */
      }
    }

    // 证据沉降窗口：最后一步触发的 console/pageerror/网络/弹窗事件可能在其后才送达，
    // 等 200ms 再关 context，保证证据采集确定性（冒烟场景数量少，代价可忽略）
    await new Promise((resolve) => setTimeout(resolve, 200));
    await context.close();
  } catch (cause) {
    // 外层兜底：启动/守卫挂载失败，或收尾（context.close）竞态。
    // 已判定 CANCELLED/FAILED 的终态不得被收尾异常覆盖（终态保护）；
    // setup 阶段收到取消/超时（页面尚未关闭）→ 对应 CANCELLED/ERROR。
    const classified = classifyError(cause, "runner");
    if (classified.code === "E2E_014") {
      status = "CANCELLED";
      if (!error) error = { code: classified.code, message: classified.message };
    } else if (status === "PASSED" || error === null) {
      status = "ERROR";
      if (!error) error = { code: classified.code, message: classified.message };
    }
  } finally {
    settleToken();
    if (overallTimer) clearTimeout(overallTimer);
    if (browser) {
      try {
        await browser.close();
      } catch {
        // 浏览器已崩溃/被外部杀死：尽力清理其直接子进程（孤儿进程防护，macOS pkill -P）
        if (browserPid) {
          try {
            execSync(`pkill -9 -P ${browserPid}`);
          } catch {
            /* 无残留或 pkill 不可用 */
          }
        }
      }
    }
  }

  return {
    name: scenario.name ?? "未命名场景",
    status,
    startedAt,
    finishedAt: new Date().toISOString(),
    durationMs: Math.floor(performance.now()) - startedMs,
    steps,
    cleanup,
    error,
    events,
    artifacts,
    browserPid,
    extractedVars,
    runnerPid: process.pid,
  };
}

/**
 * T1.4 固定列遮挡的受控兜底（不开放任意 JS）：
 * 行内按钮被固定列克隆遮挡（Playwright 命中测试报 intercepts pointer events）时，
 * 改点表格内可见克隆——固定列克隆渲染在主表之后（DOM 靠后）且携带同一事件委托
 * （antd 固定列克隆可交互、同义）。仅用于 click_table_row；一次兜底，失败抛原错误。
 */
async function clickWithOverlayFallback(target, page, step) {
  try {
    await target.click();
  } catch (cause) {
    const message = String(cause?.message ?? cause);
    if (!/intercepts pointer events/i.test(message)) throw cause;
    const tableWide = page.locator("table").locator(resolveLocator(page, step.target));
    const count = await tableWide.count();
    for (let i = count - 1; i >= 0; i -= 1) {
      const candidate = tableWide.nth(i);
      let visible = false;
      try {
        visible = await candidate.isVisible();
      } catch (cause) {
        if (cause.name !== "TimeoutError") throw cause;
        visible = false;
      }
      if (visible) {
        await candidate.click();
        return;
      }
    }
    throw cause;
  }
}

// T2.1 条件执行（49 号 1b）：五种条件 + 三态结果（成立执行 / 不成立 skipped / 异常 failed）。
// 条件用短探测窗口（200ms）避免把「未出现」拖成整步超时；count 条件取当前即时值。
const CONDITION_PROBE_MS = 200;

async function evaluateCondition(page, when, step) {
  const target = when.target ?? step.target;
  if (!target) throw new E2EError("E2E_016", "when 条件缺少 target（且步骤自身无 target）");
  const locator = resolveLocator(page, target);
  switch (when.condition) {
    case "exists": {
      let found = false;
      try {
        await locator.first().waitFor({ state: "attached", timeout: CONDITION_PROBE_MS });
        found = true;
      } catch (cause) {
        if (cause.name !== "TimeoutError") throw cause;
        found = false;
      }
      return { met: found, reason: found ? "" : "exists=false" };
    }
    case "visible": {
      let visible = false;
      try {
        await locator.filter({ visible: true }).first().waitFor({ state: "visible", timeout: CONDITION_PROBE_MS });
        visible = true;
      } catch (cause) {
        if (cause.name !== "TimeoutError") throw cause;
        visible = false;
      }
      return { met: visible, reason: visible ? "" : "visible=false" };
    }
    case "not_visible": {
      let visible = false;
      try {
        await locator.filter({ visible: true }).first().waitFor({ state: "visible", timeout: CONDITION_PROBE_MS });
        visible = true;
      } catch (cause) {
        if (cause.name !== "TimeoutError") throw cause;
        visible = false;
      }
      return { met: !visible, reason: visible ? "not_visible=false" : "" };
    }
    case "count_gt": {
      const actual = await locator.count();
      return { met: actual > when.count, reason: `count=${actual}` };
    }
    case "count_eq": {
      const actual = await locator.count();
      return { met: actual === when.count, reason: `count=${actual}` };
    }
    default:
      throw new E2EError("E2E_016", `when.condition 不支持: ${when.condition}`);
  }
}

async function executeStep(page, step, baseUrl, allowOrigins, extracted) {
  if (step.action === "navigate") {
    const destination = new URL(step.url, baseUrl);
    if (!allowOrigins.includes(destination.origin)) {
      throw new E2EError("E2E_011", "导航目标不在环境 allowlist 内", { origin: destination.origin });
    }
    await page.goto(destination.href, { waitUntil: "domcontentloaded" });
    return;
  }
  if (step.action === "reload") {
    await page.reload({ waitUntil: "domcontentloaded" });
    return;
  }
  if (step.action === "assert_url") {
    const current = new URL(page.url());
    const expected = new URL(step.expected, baseUrl);
    if (current.href !== expected.href) {
      throw new E2EError("E2E_006", "URL 不匹配，请在受控环境核对页面地址");
    }
    if (step.extract?.from === "url") extracted[step.extract.as] = String(current.href).slice(0, 500);
    return;
  }

  // T1.3 表格/弹窗专用动作：通用 DOM 语义（tr/li 行 + dialog 容器），不写死业务；
  // 固定列双渲染造成 DOM 重复时行容器用 first() 容错（T1.4 评估结论的兜底语义）。
  if (step.action === "check_table_row" || step.action === "click_table_row") {
    const row = page.locator("tr, li").filter({ has: resolveLocator(page, step.row) }).first();
    try {
      await row.waitFor({ state: "attached" });
    } catch {
      throw new E2EError("E2E_001", "行容器未找到", { action: step.action, category: "row_not_found" });
    }
    const inner =
      step.action === "check_table_row"
        ? step.target
          ? row.locator(resolveLocator(page, step.target))
          : row.locator(page.getByRole("checkbox"))
        : row.locator(resolveLocator(page, step.target));
    if (step.action === "check_table_row") {
      await inner.check();
    } else {
      await clickWithOverlayFallback(inner, page, step);
    }
    return;
  }
  if (step.action === "select_modal_row") {
    const dialog = step.modal
      ? page.getByRole("dialog").filter({ has: resolveLocator(page, step.modal) })
      : page.getByRole("dialog");
    const count = await dialog.count();
    if (count === 0) throw new E2EError("E2E_001", "弹窗未打开", { action: step.action, category: "modal_not_found" });
    if (count !== 1) {
      throw new E2EError("E2E_002", `匹配到 ${count} 个弹窗（modal 标志缺失或不唯一）`, {
        action: step.action,
        count,
        category: "scope_ambiguous",
      });
    }
    await dialog.locator(resolveLocator(page, step.target)).first().click();
    return;
  }
  if (step.action === "check_all_visible") {
    const container = step.scope ? await resolveScopeContainer(page, step.scope) : null;
    const base = step.target ? resolveLocator(page, step.target) : page.getByRole("checkbox");
    const checkboxes = container ? container.locator(base) : base;
    const total = await checkboxes.count();
    if (total === 0) throw new E2EError("E2E_001", "没有找到可勾选项", { action: step.action });
    for (let i = 0; i < total; i += 1) {
      const box = checkboxes.nth(i);
      let visible = false;
      try {
        visible = await box.isVisible();
      } catch (cause) {
        if (cause.name !== "TimeoutError") throw cause;
        visible = false;
      }
      if (!visible) continue;
      let checked = false;
      try {
        checked = await box.isChecked();
      } catch {
        checked = false;
      }
      if (!checked) await box.check();
    }
    return;
  }

  let locator = resolveLocator(page, step.target);
  if (step.action === "assert_count") {
    const actual = await locator.count();
    if (actual !== step.expected) throw new E2EError("E2E_006", `元素数量不匹配，预期 ${step.expected}，实际 ${actual}`, { expected: step.expected, actual });
    if (step.extract?.from === "count") extracted[step.extract.as] = String(actual);
    return actual;
  }

  // 操作步骤：匹配 0 个 → E2E_001（定位错误）、多个 → E2E_002（歧义，不盲目点第一个）。
  // 断言步骤（verify 语义 = 「页面包含/可见即可」）用 first() 容忍多匹配：
  // 例：验证页面出现「工作台」时该词可能同时出现在标题与导航——任一处命中即断言成立。
  // 文本内容不匹配或元素不可见仍分别映射 E2E_006（classifyError/显式抛出）。
  if (step.action === "click" || step.action === "fill" || step.action === "select_option" || step.action === "check" || step.action === "uncheck" || step.action === "hover") {
    // T1.2：scope（先容器后目标）+ match（unique 默认 / first / last / nth 显式）
    const resolved = await resolveActionLocator(page, step);
    locator = resolved.locator;
    if (resolved.requireUnique) await requireUnique(locator, step.action);
  }
  if (step.action === "wait_for") {
    // 显式同步点：等待元素达到指定状态（SPA 数据加载/渲染完成的确定性等待，替代固定 sleep）。
    // 同名节点可能有隐藏副本。出现取任一可见项，消失则要求所有匹配项都不可见。
    const state = step.state ?? "visible";
    if (state === "visible") return locator.filter({ visible: true }).first().waitFor({ state: "visible" });
    if (state === "attached") return locator.first().waitFor({ state: "attached" });
    if (state === "hidden") return locator.filter({ visible: true }).first().waitFor({ state: "detached" });
    return locator.first().waitFor({ state: "detached" });
  }
  if (step.action === "click") return clickWithKeyboardFallback(locator, page);
  if (step.action === "fill") {
    try {
      return await locator.fill(step.value);
    } catch (error) {
      const message = error?.message ?? String(error);
      if (!/not editable|readonly/i.test(message)) throw error;
      // 只读输入框（如 Directus/flatpickr 日期控件）：先关闭可能残留的弹层，点击聚焦 → 键盘输入 → 回车提交
      await page.keyboard.press("Escape").catch(() => {});
      await locator.click({ force: true });
      await page.keyboard.type(String(step.value));
      await page.keyboard.press("Enter");
      await page.keyboard.press("Tab"); // flatpickr 失焦兜底提交（Enter 部分组件不提交）
    }
    return;
  }
  if (step.action === "select_option") {
    const isNative = await locator.evaluate((el) => el.tagName === "SELECT").catch(() => false);
    if (isNative) return locator.selectOption(step.value);
    // 自定义下拉组件（如 Directus v-select：readonly 输入 + 展开的 .v-list-item）：
    // force 点击输入 → ArrowDown 展开 → 键盘过滤 → 点击精确匹配项（兜底逐项匹配/Enter）。
    return selectCustomDropdown(page, locator, step.value);
  }
  if (step.action === "check") return locator.check();
  if (step.action === "uncheck") return locator.uncheck();
  if (step.action === "hover") return locator.hover();
  if (step.action === "assert_hidden") {
    // T4a：反向断言——目标不存在或不可见即通过；可见则断言失败（E2E_006）。
    if (await locator.filter({ visible: true }).count() > 0) {
      throw new E2EError("E2E_006", "反向断言失败：元素应不可见但当前可见", { expected: "hidden", actual: "visible" });
    }
    return;
  }
  if (step.action === "assert_visible") return locator.filter({visible:true}).first().waitFor({ state: "visible" });
  if (step.action === "assert_text") {
    const one = locator.filter({visible:true}).first();
    await one.waitFor({ state: "visible" });
    if (step.exact !== true && !step.expected.trim()) throw new E2EError("E2E_016", "空文本不能作为包含断言");
    const actual = (await one.innerText()).trim();
    const matches = step.exact === true ? actual === step.expected : actual.includes(step.expected);
    if (!matches) throw new E2EError("E2E_006", step.exact ? "文本断言失败，实际文本不等于预期" : "文本断言失败，实际文本不包含预期",
      { expected: safeStatus(step.expected), actual: safeStatus(actual), operator: step.exact ? "equals" : "contains" });
    if (step.extract?.from === "text") extracted[step.extract.as] = actual.slice(0, 500);
    return;
  }
  if (step.action === "assert_value") {
    const one = locator.filter({visible:true}).first();
    await one.waitFor({ state: "visible" });
    const exact = step.exact !== false;
    const expected = String(step.expected).trim();
    if (!exact && !expected) throw new E2EError("E2E_016", "空值不能作为包含断言");
    const matches = (value) => (exact ? value === expected : value.includes(expected));
    // 输入值可能是异步绑定的（如 Directus 抽屉打开后 v-select 才回填）：5s 内轮询到匹配值即通过
    const deadline = Math.floor(performance.now()) + 5000;
    let actual;
    do {
      actual = (await one.inputValue()).trim();
      if (matches(actual)) break;
      await new Promise((resolve) => setTimeout(resolve, 120));
    } while (Math.floor(performance.now()) < deadline);
    if (!matches(actual))
      throw new E2EError("E2E_006", "输入值断言失败，值已隐藏", {
        operator: exact ? "equals" : "contains", expected: "已隐藏", actual: "已隐藏",
      });
    if (step.extract?.from === "value") extracted[step.extract.as] = actual.slice(0, 500);
    return;
  }
  throw new E2EError("E2E_016", `尚未实现的操作: ${step.action}`);
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** 点击兜底：仅当普通点击被「指针事件拦截」（如 Directus 抽屉标题层盖住保存按钮）→ 焦点 + Enter 触发；
 * 其余失败（禁用/不可见/不稳定/缺失）原样抛出，保持 E2E_003/004/005/001 分类语义不变。 */
async function clickWithKeyboardFallback(locator, page) {
  try {
    await locator.click();
  } catch (error) {
    const message = error?.message ?? String(error);
    if (!/intercepts pointer events/i.test(message)) throw error;
    try {
      const tag = await locator.evaluate((el) => el.tagName).catch(() => "");
      if (tag === "INPUT") {
        // 输入类控件（如日期 readonly 输入被包装层覆盖）：force 点击落在控件上并触发组件打开弹层
        await locator.click({ force: true });
        return;
      }
      await locator.focus();
      await page.keyboard.press("Enter");
    } catch {
      throw error;
    }
  }
}

/** 自定义下拉组件选择（非原生 select）：force 点击输入 → ArrowDown 展开 → 键盘过滤 → 点击精确匹配项；
 * 兜底逐项精确匹配 / Enter。选项定位器覆盖常见组件类名（Directus .v-list-item、Element Plus 等）。 */
async function selectCustomDropdown(page, input, value) {
  const text = String(value);
  // 关闭可能残留的下拉菜单（连续多个下拉选择时菜单会堆叠，干扰选项定位与后续点击）
  await page.keyboard.press("Escape").catch(() => {});
  // 虚拟滚动容器里的控件可能未渲染（如 Directus repeater 行）：先把鼠标移入抽屉内容区再滚动
  await page.mouse.move(900, 450);
  await page.mouse.wheel(0, 600);
  await page.waitForTimeout(400);
  try {
    await input.scrollIntoViewIfNeeded();
  } catch {
    await page.mouse.wheel(0, 600);
    await page.waitForTimeout(400);
  }
  try {
    await input.click();
  } catch {
    await input.click({ force: true });
  }
  await page.keyboard.press("ArrowDown");
  await page.waitForTimeout(300);
  await page.keyboard.type(text);
  await page.waitForTimeout(500);
  const optionSelector = ".v-list-item, [role='option'], .el-select-dropdown__item, li[role='option']";
  const exact = page.locator(optionSelector).filter({ hasText: new RegExp(`^${escapeRegExp(text)}$`) }).first();
  if (await exact.count()) {
    await exact.click({ force: true });
    return;
  }
  const items = page.locator(optionSelector);
  const count = await items.count();
  for (let i = 0; i < count; i += 1) {
    const label = ((await items.nth(i).innerText().catch(() => "")) || "").trim();
    if (label === text) {
      await items.nth(i).click({ force: true });
      return;
    }
  }
  await page.keyboard.press("Enter");
}

export function classifyError(error, action) {
  if (error instanceof E2EError) return error;
  const message = error?.message ?? String(error);
  if (/strict mode violation/i.test(message)) return new E2EError("E2E_002", message);
  if (/not visible|visibility/i.test(message)) return new E2EError("E2E_003", message);
  if (/not enabled|intercepts pointer events|not attached/i.test(message)) return new E2EError("E2E_004", message);
  // 浏览器被关闭/崩溃（含外部 kill -9、CDP 连接断开）→ 执行环境异常
  if (/has been closed|target closed|browser closed|connection closed|protocol error/i.test(message)) return new E2EError("E2E_010", message);
  if (/timeout/i.test(message)) {
    // 断言步骤的等待超时 = 预期状态未出现 = 断言失败；操作/导航超时才归动作/导航错误。
    // 「element is not stable」的稳定等待最终也是超时（E2E_005），故 timeout 优先于 not stable。
    if (String(action).startsWith("assert_")) return new E2EError("E2E_006", `断言失败（等待超时）: ${message}`);
    return new E2EError(action === "navigate" ? "E2E_007" : "E2E_005", message);
  }
  if (/not stable/i.test(message)) return new E2EError("E2E_004", message);
  if (/net::|failed to fetch|connection refused/i.test(message)) return new E2EError("E2E_008", message);
  if (action === "navigate") return new E2EError("E2E_007", message);
  if (action === "runner") return new E2EError("E2E_010", message);
  return new E2EError("E2E_016", message);
}
