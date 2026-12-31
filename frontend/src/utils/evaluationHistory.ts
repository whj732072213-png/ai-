import type { EvaluationOverview } from "@/api/evaluations";

export const evaluationStatuses = ["pending", "running", "completed", "failed"];
export const evaluationSources = [
  "manual_selection", "generation_batch", "document", "requirement", "auto", "dataset", "sampling", "recheck",
];

type TaskList = {
  query: string;
  status: string;
  source: string;
  pending: boolean;
  page: number;
  size: number;
};

export function readTaskList(query: Record<string, unknown>): TaskList {
  const text = (name: string) => typeof query[name] === "string" ? query[name] as string : "";
  const page = Number(text("task_page"));
  const size = Number(text("task_size"));
  return {
    query: text("task_q"),
    status: evaluationStatuses.includes(text("task_status")) ? text("task_status") : "",
    source: evaluationSources.includes(text("task_source")) ? text("task_source") : "",
    pending: query.task_pending === "1",
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
    size: [20, 50, 100].includes(size) ? size : 20,
  };
}

export function taskListQuery(list?: TaskList) {
  return {
    task_q: list?.query.trim() || null,
    task_status: list?.status || null,
    task_source: list?.source || null,
    task_pending: list?.pending ? "1" : null,
    task_page: list && list.page > 1 ? String(list.page) : null,
    task_size: list && list.size !== 20 ? String(list.size) : null,
  };
}


const sampleListKeys = ["basis", "review", "issue", "result", "sample_q", "sample_page", "from_tab"];
const returnKeys = [...Object.keys(taskListQuery()), ...sampleListKeys];

// 对象编辑页只保留本报告的列表条件，不透传对象编号、表单或其他页面的参数。
export function carryEvaluationList(query: Record<string, unknown>) {
  const carried: Record<string,string> = {};
  for (const key of returnKeys) {
    const value = query[key];
    if (typeof value === "string" && value) carried["eval_" + key] = value;
  }
  if (query.project_id === "0") carried.eval_scope = "0";
  return carried;
}

export function restoreEvaluationList(query: Record<string, unknown>, project: string, report: string) {
  const restored: Record<string,string> = {
    project_id: query.eval_scope === "0" ? "0" : project, tab:"report", run_id:report,
  };
  for (const key of returnKeys) {
    const value = query["eval_" + key];
    if (typeof value === "string" && value) restored[key] = value;
  }
  return restored;
}

function positiveId(value: unknown): value is string {
  return typeof value === "string" && /^[1-9][0-9]*$/.test(value) && Number.isSafeInteger(Number(value));
}

/** Report what the frozen snapshot contains. Rule checks and formal review stay independent. */
export function pointRuleNote(refs: unknown) {
  const ids = new Set<number>();
  for (const ref of Array.isArray(refs) ? refs : []) {
    if (Number.isSafeInteger(ref?.rule_id) && ref.rule_id > 0) ids.add(ref.rule_id);
  }
  if (!ids.size) return "快照未记录具体规则编号。请对照原文核实预期行为。";
  if (ids.size === 1) return `快照关联规则 ${ids.values().next().value}，请核对适用条件。`;
  return `快照关联 ${ids.size} 条规则，请逐条核对适用条件。`;
}

/** Asset routes carry a separate report/sample pair. A legacy or malformed pair only restores the list. */
export function evaluationReturn(query: Record<string, unknown>) {
  const { project_id: project, eval_from: report, eval_resume: pair } = query;
  if (project !== query.eval_project || (project !== "-1" && !positiveId(project)) || !positiveId(report)) return;
  const [run, id, extra] = typeof pair === "string" ? pair.split(".") : [];
  const sample = run === report && positiveId(id) && extra === undefined ? id : "";
  return { report, sample, list: restoreEvaluationList(query, project, report) };
}

/** An old server without the optional aggregate can only describe recent rows. */
export function pendingWork(overview: EvaluationOverview, scope: number) {
  const { pending_runs: reports, pending_samples: pending, resume_pending: remaining, resume_run: run } = overview;
  if (reports == null || pending == null || remaining == null ||
      ![reports, pending, remaining, overview.total_samples, overview.total_runs].every(n => Number.isSafeInteger(n) && n >= 0) ||
      reports > overview.total_runs || pending > overview.total_samples) return;
  if (!pending) {
    if (reports === 0 && remaining === 0 && run === null) return { run, pending, reports, remaining };
    return;
  }
  if (!reports || !remaining || remaining + reports - 1 > pending || (reports === 1 && pending !== remaining) ||
      !run || !Number.isSafeInteger(run.id) || run.id < 1 || run.status !== "completed" ||
      (scope !== 0 && run.project_id !== (scope === -1 ? null : scope))) return;
  return { run, pending, reports, remaining };
}

// 只在本窗口确实从复测报告进入对应原报告时提供返回。让浏览器原样恢复页码和筛选，
// 避免把复测报告的样本号、筛选或备注带进另一份报告。
export function recheckReturnId(state: Record<string, unknown>, project: number, baseline: number) {
  const {back, fromRecheck, toBaseline} = state;
  if (typeof back !== "string" || toBaseline !== baseline || typeof fromRecheck !== "number" ||
      !Number.isSafeInteger(fromRecheck) || fromRecheck < 1 || fromRecheck === baseline) return 0;
  const [path, query] = back.split("?");
  if (path !== "/evaluations" || !query) return 0;
  const previous = new URLSearchParams(query);
  if (previous.get("tab") !== "report" || previous.get("run_id") !== String(fromRecheck) ||
      (previous.get("project_id") || "0") !== String(project)) return 0;
  return fromRecheck;
}

// 跨项目提交要一次切到新的项目和目标页，不能先改项目，再与项目筛选器竞争写路由。
export function createdEvaluationLocation(project: number, report?: number, fromSampling = false) {
  const query: Record<string, string> = {project_id: String(project), tab: report ? "report" : "datasets"};
  if (report) {
    query.run_id = String(report);
    if (fromSampling) query.from_tab = "sampling";
  }
  return query;
}

export function reviewProgress(status: string | null | undefined, recorded: boolean,
                               pending: number, basis: number, following: boolean) {
  if (!status) return "请先选择复核结论，再保存。";
  if (status === "needs_info") return recorded ? "已保存 · 等待补充信息，仍算待处理" : "保存后仍算待处理，排在其他待办后面。";
  if (!recorded) return "";
  if (pending) return "已保存 · 本报告还有 " + pending + " 条待处理";
  if (basis) return "已保存 · 还有 " + basis + " 条用例依据可核实";
  return following ? "已保存" : "已保存 · 本报告已无待处理样本";
}
