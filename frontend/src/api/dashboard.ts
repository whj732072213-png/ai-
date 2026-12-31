// 方案 60 §5.1：工作台只读聚合端点。首页数字的唯一来源（不再由前端分页求和/多路 size=1 拼装）。
import http from "./http";

/** 单类资产的状态计数：approved 已排除 stale，另有 approved_stale；stale_total 含全部状态的失效行。 */
export interface AssetStateCounts {
  total: number;
  draft: number;
  draft_stale: number;
  needs_review: number;
  needs_review_stale: number;
  approved: number;
  approved_stale: number;
  rejected: number;
  rejected_stale: number;
  stale_total: number;
  /** 仅用例：已通过（非失效）的接口用例数 */
  approved_api?: number;
}

export interface AssetProjectCounts {
  total: number;
  active: number;
}

export interface AssetDocumentCounts {
  total: number;
}

export interface DashboardAssets {
  projects: AssetProjectCounts;
  documents: AssetDocumentCounts;
  requirements: AssetStateCounts;
  testpoints: AssetStateCounts;
  testcases: AssetStateCounts;
}

/** 质疑点所在需求状态分域（互斥）：待复核（非失效）/ 草稿 / 已通过 / 已失效。 */
export interface ClarificationScopeCounts {
  on_needs_review: number;
  on_draft: number;
  on_approved: number;
  on_stale: number;
}

export interface DashboardClarifications {
  /** 5 kind open、排除已删需求（= Σ by_kind；不含 general） */
  pending: number;
  by_kind: Record<string, number>;
  /** 每 kind × 需求状态分域（互斥，合计 = pending）；数字均为开放质疑点条数 */
  by_kind_scope: Record<string, ClarificationScopeCounts>;
  /** 单独字段：信息不足/待确认（排除已删需求；不进 by_kind） */
  general_open: number;
  general_by_scope: ClarificationScopeCounts;
  /** 主区口径 = Σ by_kind_scope.on_needs_review（仅 5 kind，不含 general；质疑点条数） */
  actionable: number;
  /** 5 kind 聚合分域（不含 general）；数字为开放质疑点条数 */
  by_scope: ClarificationScopeCounts;
  /**
   * 各 kind 开放质疑点所涉及的需求数（= 需求页 review_status=all&clarification_kind=<kind> 的条数；
   * 同一需求可含多条质疑点）。旧后端/加载异常时可能缺省，前端显示「—」而不是 0。
   */
  by_kind_requirements?: Record<string, number>;
  /**
   * 各 kind 位于「非失效待复核需求」上的质疑点所涉及的需求数
   * （= 需求页 review_status=needs_review&stale=false&clarification_kind=<kind> 的条数）。
   */
  by_kind_requirements_actionable?: Record<string, number>;
  /** general 开放质疑点所涉及的需求数（= 需求页 review_status=all&clarification_kind=general 的条数） */
  general_requirements?: number;
  /** general 位于「非失效待复核需求」上的质疑点所涉及的需求数（可直接处理的需求数） */
  general_requirements_actionable?: number;
  /**
   * 各状态分域下「存在任一开放质疑点」的去重需求数（方案 71；与 by_scope 质疑点条数并列）。
   * 用于「已通过需求待回溯」精确落点：`/requirements?review_status=approved&stale=0&clarification_status=open`。
   */
  by_scope_requirements?: ClarificationScopeCounts;
}

export interface DashboardE2E {
  pending_review: number;
  scenarios_active: number;
  suites: number;
  environments: number;
  /** 全量（非 30 天窗口）project_id 为 null 的 Web 执行数 */
  unassigned_runs: number;
}

export interface DashboardApiExecutions {
  runs: number;
  terminal_runs: number;
  completed_runs: number;
  failed_runs: number;
  cancelled_runs: number;
  items_passed: number;
  items_failed: number;
  skipped: number;
}

export interface DashboardWebExecutions {
  runs: number;
  terminal_runs: number;
  passed_runs: number;
  failed_runs: number;
  error_runs: number;
  cancelled_runs: number;
  interrupted_runs: number;
  items_passed: number;
  items_failed: number;
  skipped: number;
}

/** run 级主口径：分母 = 窗口内已终态执行（含 cancelled/interrupted），分子 = 通过 */
export interface DashboardRunLevel {
  runs: number;
  terminal: number;
  passed: number;
  failed: number;
  cancelled: number;
  interrupted: number;
  rate: number | null;
  denominator: string;
}

/** 项级辅口径：分母 = passed + failed（不含 skipped） */
export interface DashboardItemLevel {
  passed: number;
  failed: number;
  rate: number | null;
  denominator: string;
}

/** 方案 71：全量执行异常判定（不受 30 天窗口 / 列表 50 条限制）。 */
export interface DashboardAnomalyWebRun {
  id: number;
  status: string;
  started_at: string | null;
  passed_count: number;
  failed_count: number;
  error_count: number;
  blocked_count: number;
  skipped_count: number;
  error_summary: string;
  project_id: number | null;
  project_name: string | null;
  suite_id: number | null;
  suite_name: string | null;
}

export interface DashboardAnomalyApiExecution {
  id: number;
  name: string;
  status: string;
  started_at: string | null;
  passed: number;
  failed: number;
  skipped_stale: number;
  skipped_conflict: number;
  error_summary: string;
  project_id: number | null;
  project_name: string | null;
  environment_id: number | null;
  environment_name: string | null;
}

export interface DashboardAnomalyWebBlock {
  /** 当前未解决异常：套件（无套件单场景按场景）最近一次终态为 failed/error；新→旧 */
  unresolved: DashboardAnomalyWebRun[];
  /** 已由同组后续通过覆盖的失败 run id（仅失败之后确有通过才算） */
  covered_failed_ids: number[];
  /** 全量最新一条失败/error；covered 表示其后同组有通过 */
  latest_failed: (DashboardAnomalyWebRun & { covered: boolean }) | null;
  /** 全量最新一条通过 */
  latest_passed: DashboardAnomalyWebRun | null;
}

export interface DashboardAnomalyApiBlock {
  /** 当前未解决异常：项目（其次环境/自身）最近一次终态为 failed；新→旧 */
  unresolved: DashboardAnomalyApiExecution[];
  /** 已由同项目后续「completed 且无失败用例」覆盖的失败执行 id */
  covered_failed_ids: number[];
  latest_failed: (DashboardAnomalyApiExecution & { covered: boolean }) | null;
  latest_passed: DashboardAnomalyApiExecution | null;
}

export interface DashboardExecutionAnomalies {
  web: DashboardAnomalyWebBlock;
  api: DashboardAnomalyApiBlock;
}

export interface DashboardExecutions {
  api: DashboardApiExecutions;
  web: DashboardWebExecutions;
  run_level: DashboardRunLevel;
  item_level: DashboardItemLevel;
  excluded_no_started_at: number;
  /** 方案 71：全量异常判定；旧后端缺省时前端回退到列表 feed 推导 */
  anomalies?: DashboardExecutionAnomalies;
}

export interface DashboardLatestRun {
  id: number;
  status: string;
  started_at: string | null;
  passed_count?: number;
  failed_count?: number;
  error_count?: number;
  passed?: number;
  failed?: number;
}

export interface DashboardProject {
  id: number;
  name: string;
  status: string;
  documents: number;
  requirements: number;
  requirements_needs_review: number;
  requirements_stale: number;
  testpoints: number;
  testpoints_needs_review: number;
  testcases: number;
  testcases_needs_review: number;
  e2e_scenarios: number;
  e2e_scenarios_draft: number;
  e2e_suites: number;
  e2e_runs: number;
  executions: number;
  latest_web_run: DashboardLatestRun | null;
  latest_api_execution: DashboardLatestRun | null;
}

export type DashboardSource = "assets" | "clarifications" | "e2e" | "executions" | "projects";

export interface DashboardSummaryError {
  source: DashboardSource | string;
  message: string;
}

export interface DashboardSummary {
  generated_at: string;
  window_days: number;
  assets: DashboardAssets | null;
  clarifications: DashboardClarifications | null;
  e2e: DashboardE2E | null;
  executions: DashboardExecutions | null;
  projects: DashboardProject[] | null;
  errors: DashboardSummaryError[];
}

/** 只读聚合：源失败仍返回 200（对应顶层键为 null，失败源写入 errors）；调用方统一用 silent 自行处理错误展示。 */
export function getDashboardSummary(config?: Record<string, unknown>) {
  return http.get("/dashboard/summary", { ...(config || {}) }) as unknown as Promise<DashboardSummary>;
}
