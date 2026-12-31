import type { E2EScenarioChoice, E2EScenarioRef, E2ESuite } from "@/api/e2e";
import type { LocationQuery } from "vue-router";

export const phaseTitle = { setup: "前置", main: "主体", teardown: "清理" };

export function webId(value: unknown): number | undefined {
  const id = typeof value === "number" || (typeof value === "string" && /^[1-9]\d*$/.test(value)) ? Number(value) : NaN;
  return Number.isSafeInteger(id) && id > 0 ? id : undefined;
}

/** 只把审核对象去重。执行计划中的阶段、顺序与同场景多次出现都保留。 */
export function suiteQueue(suite: E2ESuite) {
  const byId = new Map<number, string[]>();
  for (const [phase, refs] of [
    ["setup", suite.setup_refs], ["main", suite.scenario_refs], ["teardown", suite.teardown_refs],
  ] as const) {
    for (const ref of refs || []) {
      const id = webId(ref.scenario_id);
      if (!id) continue;
      const labels = byId.get(id) ?? [];
      if (!labels.includes(phaseTitle[phase])) labels.push(phaseTitle[phase]);
      byId.set(id, labels);
    }
  }
  return [...byId].map(([id, labels]) => ({ id, label: labels.join("、") }));
}

export function suiteRunLocation(query: LocationQuery) {
  return { path: "/e2e/runs", query: {
    project_id: query.project_id, suite: webId(query.review_suite),
    check_env: webId(query.check_env), check_mode: query.check_mode === "regression" ? "regression" : "smoke",
    check_browser: query.check_browser === "1" ? "1" : undefined,
    check_stop: query.check_stop === "1" ? "1" : undefined,
  } };
}

export type Stage = keyof typeof phaseTitle;
export const stages: Stage[] = ["setup", "main", "teardown"];
export type WebPlan = Record<Stage, E2EScenarioRef[]>;

export function buildPlan(suite?: E2ESuite): WebPlan {
  const copy = (refs?: E2EScenarioRef[]) => (refs || []).map(item => ({ ...item }));
  return { setup: copy(suite?.setup_refs), main: copy(suite?.scenario_refs), teardown: copy(suite?.teardown_refs) };
}

export function moveRef(refs: E2EScenarioRef[], index: number, delta: -1 | 1) {
  const next = index + delta;
  if (index < 0 || index >= refs.length || next < 0 || next >= refs.length) return;
  refs.splice(next, 0, ...refs.splice(index, 1));
}

export function inspectPlan(plan: WebPlan, assets: Map<number, E2EScenarioChoice>, project: number | null) {
  let problem = "", blocked = 0, skipped = 0, outdated = 0, total = 0;
  const projects = new Set<number>();
  for (const stage of stages) {
    const seen = new Set<number>();
    for (const entry of plan[stage]) {
      total++;
      const id = Number(entry.scenario_id);
      const item = assets.get(id);
      if (seen.has(id)) problem ||= phaseTitle[stage] + "中有重复场景 #" + id;
      seen.add(id);
      if (!item) {
        problem ||= "场景 #" + entry.scenario_id + " 在当前项目不可用，请移除或切换项目";
        continue;
      }
      if (item.project_id != null) projects.add(item.project_id);
      if ((project != null && item.project_id !== project) || projects.size > 1)
        problem ||= "场景来自其他项目，请核对所属项目";
      if (!item.enabled || item.review_status !== "approved") {
        if (stage === "main") skipped++;
        else blocked++;
      }
      if (entry.version != null && Number(entry.version) !== item.current_version) outdated++;
    }
  }
  if (!plan.main.length) problem ||= "请至少添加一个主体场景";
  return { problem, blocked, skipped, outdated, total };
}
