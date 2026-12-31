import type { Component } from "vue";
import type { DashboardSummary } from "@/api/dashboard";

export interface LaunchItem {
  key: string;
  label: string;
  route: string;
  title: string;
  icon: Component;
}

// 仅在所有相关计数明确为零时使用首次引导。缺数据、失效资产和窗口外执行均保留完整工作台。
export function canStartReview(summary: DashboardSummary | null): boolean {
  if (!summary || !Array.isArray(summary.errors) || summary.errors.length) return false;
  const { assets, projects, e2e, executions, clarifications } = summary;
  if (!assets || !projects?.length || !e2e || !executions || !clarifications ||
      !(assets.projects?.active > 0)) return false;
  return [
    assets.documents?.total, assets.requirements?.total, assets.testpoints?.total, assets.testcases?.total,
    e2e.pending_review, e2e.scenarios_active, e2e.suites, e2e.environments, e2e.unassigned_runs,
    executions.run_level?.runs, executions.excluded_no_started_at, clarifications.pending, clarifications.general_open,
  ].every(v=>v===0) && projects.every(p=>p.e2e_runs===0 && p.executions===0 && !p.latest_web_run && !p.latest_api_execution);
}

export const exampleRequirement="报销金额超过500元时需经理审批，否则无需经理审批。";
export const draftPath="/requirements?project_id=0&prepare=new";
export const examplePath="/requirements?project_id=0&prepare=example";
