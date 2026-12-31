import type { E2ERun, E2EScenario, E2EStepResult } from "@/api/e2e";

type Step = E2EStepResult;

export function firstFailedStep(rows: Step[], scenarioId: number) {
  const failures = rows.filter(s => (!scenarioId || s.scenario_id === scenarioId) &&
    (s.status === "failed" || s.status === "error"));
  return failures.find(s => !["repeat", "repeat:round", "cleanup:result"].includes(s.action)) ?? failures[0];
}

export function firstSkippedStep(rows: Step[], scenarioId: number) {
  return rows.find(s => s.status === "skipped" && (!scenarioId || s.scenario_id === scenarioId));
}

export function pendingEvidence(run: E2ERun) {
  return run.status === "passed" && (run.evidence_warning !== "" || !!run.residue ||
    !run.total_count || run.passed_count !== run.total_count || !!run.skipped_count ||
    !!run.failed_count || !!run.error_count || !!run.blocked_count);
}

function observation(step: Step): Record<string, unknown> {
  const data = step.actual;
  return data && typeof data === "object" && !Array.isArray(data) ? data : {};
}

export function skipExplanation(row: Step) {
  if (row.status !== "skipped") return "";
  const reason = observation(row).skip_reason;
  if (reason === "visible=false") return "检查时未看到符合条件的元素，本步没有执行。";
  if (reason === "not_visible=false") return "检查时目标仍可见，本步没有执行。";
  if (reason === "exists=false") return "检查时页面中没有匹配的元素，本步没有执行。";
  if (reason === "smoke 模式不执行循环") return "冒烟模式跳过循环。需要验证每轮操作时，请选回归模式。";
  if (typeof reason === "string" && /^count=\d{1,9}$/.test(reason))
    return "检查时匹配到 " + reason.slice(6) + " 个元素，本步没有执行。";
  return "请核对步骤的执行条件和本次运行模式。跳过的动作没有执行。";
}

export function stepPosition(step: Step) {
  if (step.action === "cleanup:result") return "清理结果";
  const cleanup = step.action.startsWith("cleanup:");
  const phase = cleanup ? "场景清理" : step.phase === "teardown" ? "链路清理" : step.phase === "setup" ? "前置" : "主体";
  const sub = observation(step).sub_index;
  const index = step.step_index - (cleanup ? 100 : 0);
  const round = step.round > 0 ? ` · 第 ${step.round} 轮` : "";
  const child = typeof sub === "number" && Number.isSafeInteger(sub) && sub >= 0 ? ` · 子步骤 ${sub + 1}` : "";
  return `${phase}第 ${index + 1} 步${round}${child}`;
}

export function comparison(row: Step) {
  const data = observation(row);
  const action = row.action.replace(/^cleanup:/, "");
  if (!["equals", "contains"].includes(String(data.operator)) ||
      !["assert_value","assert_count","assert_text","assert_hidden"].includes(action)) return "";
  const display = (v: unknown) => {
    if (action === "assert_value") return "已隐藏";
    if (v === "visible") return "可见";
    if (v === "hidden") return "不可见";
    if (typeof v === "number" && Number.isFinite(v)) return String(v);
    if (typeof v === "string" && v.length <= 24) return v;
    return "未记录";
  };
  return `预期${data.operator === "contains" ? "包含" : "等于"} ${display(data.expected)} · 实际 ${display(data.observed)}`;
}

// Detail responses carry a frozen plan. Verify it against the step endpoint, even when totals agree.
interface CountIssue { row: Step; message: string }
function matchesPlan(snapshot: Record<string, unknown>[], rows: Step[], issues?: CountIssue[]) {
  let pos = 0;
  for (const scene of snapshot) {
    if (!scene || !Array.isArray(scene.steps) || !scene.steps.length ||
        !Number.isSafeInteger(scene.scenario_id) || !Number.isSafeInteger(scene.version)) return false;
    const steps = scene.steps;
    const cleanup = scene.cleanup_steps ?? [];
    if (!Array.isArray(cleanup)) return false;
    let checked = false;
    function take(index: number, action: string, round = 0, child?: number) {
      const row = rows[pos++];
      if (!row || row.scenario_id !== scene.scenario_id || row.scenario_version !== scene.version ||
          row.phase !== (scene.phase ?? "main") || row.step_index !== index || row.action !== action ||
          row.round !== round || !action) return false;
      const data = observation(row);
      if (child !== undefined && data.sub_index !== undefined && child !== data.sub_index) return false;
      if (row.status === "passed" && (action === "assert_count" || action === "cleanup:assert_count")) {
        const plan = action === "cleanup:assert_count" ? cleanup[index - 100] :
          child === undefined ? steps[index] : steps[index].steps[child];
        if ((plan.expected !== undefined || row.actual !== undefined) &&
            (!Number.isSafeInteger(plan.expected) || plan.expected < 0 || data.operator !== "equals" ||
             data.expected !== plan.expected || data.observed !== plan.expected)) {
          if (!issues) return false;
          const number = (n: unknown) => Number.isSafeInteger(n) && Number(n) >= 0 ? String(n) : "未记录或无效";
          const conflict = data.observed === plan.expected ? " · 请核对断言记录" : "";
          issues.push({row, message: `预期 ${number(plan.expected)} · 实际 ${number(data.observed)}${conflict}`});
        }
      }
      if (action.startsWith("assert_") && row.status === "passed") checked = true;
      return true;
    }
    for (const [index, step] of scene.steps.entries()) {
      if (step?.action === "repeat") {
        if (!Array.isArray(step.steps) || !step.steps.length || !Number.isSafeInteger(step.times) ||
            step.times < 1 || step.times > 20) return false;
        for (let round = 1; round <= step.times; round++) {
          for (const [child, sub] of step.steps.entries())
            if (!take(index, sub?.action, round, child)) return false;
          if (!take(index, "repeat:round", round)) return false;
        }
      }
      if (!take(index, step?.action)) return false;
    }
    if (!checked) return false;
    for (const [i, step] of cleanup.entries())
      if (!step?.action || !take(100 + i, "cleanup:" + step.action)) return false;
    if (cleanup.length && !take(199, "cleanup:result")) return false;
  }
  return pos === rows.length;
}


export function countIssues(run: E2ERun, rows: Step[]) {
  const issues: CountIssue[] = [];
  const plan = run.scenario_snapshot;
  return Array.isArray(plan) && plan.length === run.total_count && matchesPlan(plan, rows, issues) ? issues : [];
}

// Explain only the skipped branch we can identify from the original plan and observed condition.
// A later check is context, never evidence that the skipped action was exercised.
export function skipContext(run: E2ERun, rows: Step[], skipped: Step) {
  const plan = run.scenario_snapshot;
  const issues: CountIssue[] = [];
  if (run.status !== "passed" || run.total_count !== run.passed_count ||
      run.failed_count || run.error_count || run.blocked_count || run.skipped_count ||
      skipped.status !== "skipped" || skipped.round !== 0 || skipped.phase !== "main" ||
      skipped.action.startsWith("cleanup:") || !rows.includes(skipped) ||
      rows.some(s => s !== skipped && s.status !== "passed") ||
      !Array.isArray(plan) || plan.length !== run.total_count || !matchesPlan(plan, rows, issues)) return null;
  // A gap in another scene cannot explain this click. Keep the separate cleanup warning visible.
  if (issues.some(i => i.row.scenario_id === skipped.scenario_id) ||
      (run.residue && !issues.some(i => i.row.action === "cleanup:assert_count"))) return null;
  const scenes = plan.filter(s => s.scenario_id === skipped.scenario_id && s.version === skipped.scenario_version &&
    (s.phase ?? "main") === skipped.phase);
  if (scenes.length !== 1 || !Array.isArray(scenes[0].steps)) return null;
  const when = scenes[0].steps[skipped.step_index]?.when;
  const reason = observation(skipped).skip_reason;
  let trigger = "";
  if (when?.condition === "visible" && reason === "visible=false") trigger = "目标可见时才执行";
  if (when?.condition === "not_visible" && reason === "not_visible=false") trigger = "目标不可见时才执行";
  if (when?.condition === "exists" && reason === "exists=false") trigger = "页面中存在目标时才执行";
  if (typeof reason === "string" && /^count=\d{1,9}$/.test(reason) &&
      Number.isSafeInteger(when?.count) && when.count >= 0) {
    const actual = Number(reason.slice(6));
    if (when.condition === "count_eq" && actual !== when.count) trigger = `匹配数量等于 ${when.count} 时才执行`;
    if (when.condition === "count_gt" && actual <= when.count) trigger = `匹配数量大于 ${when.count} 时才执行`;
  }
  if (!trigger) return null;
  const steps = rows.filter(s => s.scenario_id === skipped.scenario_id && s.scenario_version === skipped.scenario_version &&
    s.phase === skipped.phase && !s.action.startsWith("cleanup:") && s.round === 0);
  const index = steps.indexOf(skipped);
  const neighbors = [steps[index - 1], steps[index + 1]].filter(Boolean);
  const laterCheck = steps.slice(index + 1).find(s => s.action.startsWith("assert_") && s.status === "passed");
  return {trigger, neighbors, laterCheck};
}

export function evidenceWarning(run: E2ERun, steps: Step[]) {
  if (run.residue || steps.some(s => (s.action.startsWith("cleanup:") || s.phase === "teardown") && s.status !== "passed"))
    return "清理未确认，请核对清理步骤和数据残留，再决定是否重跑。";
  if (run.status !== "passed") return "";
  if (run.evidence_warning) return run.evidence_warning;
  if (!run.total_count || run.total_count !== run.passed_count || run.skipped_count || run.blocked_count ||
      run.error_count || run.failed_count || steps.some(s => s.status !== "passed"))
    return "存在未通过、未执行或被跳过的步骤，请核实实际范围。";
  const plan = run.scenario_snapshot;
  if (plan && (!Array.isArray(plan) || plan.length !== run.total_count || !matchesPlan(plan, steps)))
    return "步骤与执行时的场景版本或计划不一致，请核对步骤、循环轮次和数量实测值。";
  const checks = steps.filter(s => s.phase === "main" && s.action.startsWith("assert_"));
  if (!checks.length) return "缺少主体断言记录，请打开场景检查验证步骤。";
  return "";
}

function positive(id: unknown): id is number {
  return Number.isSafeInteger(id) && Number(id) > 0;
}

// 只用该次执行的步骤记录与冻结计划定位。循环摘要和清理汇总没有对应的可编辑操作。
export function editableFailure(run: E2ERun, rows: Step[], resultId: number) {
  const plan = run.scenario_snapshot;
  if (!positive(run.id) || !positive(resultId) || run.project_status === "archived" ||
      (run.project_id !== null && !positive(run.project_id)) ||
      !["failed","error","passed"].includes(run.status) ||
      !Array.isArray(plan) || plan.length !== run.total_count) return;
  const records = rows.filter(s => s.id === resultId);
  if (records.length !== 1) return;
  const row = records[0];
  const { scenario_id: sceneId, scenario_version: version, step_index: offset, round, phase, action } = row;
  if (!positive(sceneId) || !positive(version) || !["failed","error"].includes(row.status) ||
      !["setup","main","teardown"].includes(phase) || !Number.isSafeInteger(offset) ||
      !Number.isSafeInteger(round) || round < 0 || !action ||
      ["repeat","repeat:round","cleanup:result"].includes(action)) return;
  const matches = plan.filter(s => s?.scenario_id === sceneId && s.phase === phase);
  if (matches.length !== 1 || matches[0].version !== version) return;
  const { steps, cleanup_steps: cleanupSteps } = matches[0];
  if (!Array.isArray(steps) || !Array.isArray(cleanupSteps)) return;
  const cleanup = action.startsWith("cleanup:");
  const index = offset - (cleanup ? 100 : 0);
  const group = cleanup ? cleanupSteps : steps;
  if (index < 0 || index >= group.length) return;
  const parent = group[index];
  const sub = observation(row).sub_index;
  let child: number | undefined;
  if (round) {
    if (cleanup || run.execution_mode !== "regression" || parent?.action !== "repeat" ||
        !positive(parent.times) || parent.times > 20 || round > parent.times || !Array.isArray(parent.steps) ||
        typeof sub !== "number" || !Number.isSafeInteger(sub) || sub < 0 || sub >= parent.steps.length) return;
    child = sub;
  } else if (sub !== undefined) return;
  const step = child === undefined ? parent : parent.steps[child];
  if (!step?.action || step.action === "repeat" || action !== (cleanup ? "cleanup:" : "") + step.action) return;
  if (!cleanup && JSON.stringify(step.target ?? null) !== JSON.stringify(row.target_snapshot ?? null)) return;
  if (rows.some(s => s.id !== resultId && s.scenario_id === sceneId && s.phase === phase &&
      s.step_index === offset && s.round === round && s.action.startsWith("cleanup:") === cleanup &&
      observation(s).sub_index === child && !["repeat","repeat:round","cleanup:result"].includes(s.action))) return;
  return { runId: run.id, project: run.project_id, sceneId, version, resultId, index, phase, cleanup, round, child,
    position: stepPosition(row), environment: run.environment_id, mode: run.execution_mode, suite: run.suite_id,
    steps, cleanupSteps };
}

export type FailurePosition = NonNullable<ReturnType<typeof editableFailure>>;

export function matchesFailureSource(target: FailurePosition, scene: E2EScenario) {
  return scene.id === target.sceneId && scene.project_id === target.project && scene.current_version === target.version &&
    JSON.stringify(scene.steps) === JSON.stringify(target.steps) &&
    JSON.stringify(scene.cleanup_steps) === JSON.stringify(target.cleanupSteps);
}

/** 仅复用首个文字检查的简单表单。完整编辑器始终可以打开，也不折叠高级设置。 */
export function starterField(scene: E2EScenario, target: FailurePosition) {
  if (target.cleanup || target.round || scene.steps.length !== 2 || scene.cleanup_steps.length) return;
  const [go, check] = scene.steps;
  if (go.action === "navigate" && go.url?.startsWith("/") && !go.url.startsWith("//") &&
      Object.keys(go).every(k => ["action","url"].includes(k)) && check.action === "assert_visible" &&
      Object.keys(check).every(k => ["action","target"].includes(k)) &&
      check.target?.type === "text" && check.target.exact === true && check.target.name &&
      !check.target.role && !check.target.value) return target.index === 0 ? "页面路径" : "可见文字";
}

export function explainVisibility(row: Step) {
  if (row.status !== "failed" || row.error_code !== "E2E_006" || row.action !== "assert_visible") return "";
  const target = row.target_snapshot;
  const name = target?.name;
  if (target?.type !== "text" || typeof name !== "string" || !name.trim() || name.length > 60 ||
      /[\r\n]|\$\{|\*\*\*|token|password|secret|bearer|凭据|密码/i.test(name))
    return "等待结束时，仍未看到要检查的元素。请核对截图、页面状态和查找条件。";
  return "等待结束时，仍未看到" + (target.exact === true ? "完整文字" : "文字") + "「" + name +
    "」。请对照截图和需求核对页面内容。";
}
