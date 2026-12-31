// Web E2E 冒烟测试模块 API（docs/plans/33/34/35）
import http from "./http";
import type * as Wire from "./e2e.contract";
export type * from "./e2e.contract";

// 视图可从列表行或详情打开。接口始终使用对应的完整响应模型。
export type E2ERun = Omit<Wire.E2ERunRow, "suite_name"> & Partial<Wire.E2ERunDetail & Wire.E2ERunRow>;

export interface E2EStep extends Wire.E2EAction {
  // 阶段一 T2（2026-12-11）：assert_value 提取输入框/下拉当前值（from=value）
  extract?: { from: "text" | "url" | "count" | "value"; as: string };
  url?: string;
  target?: { type: string; role?: string; name?: string; value?: string; exact?: boolean };
  // T1.2（49 号 1a）：作用域与匹配策略（可选）
  scope?: { type: string; locator: { type: string; role?: string; name?: string; value?: string; exact?: boolean } };
  match?: string;
  index?: number;
  // T1.3（49 号 1a）：表格/弹窗动作的行标志与弹窗标志
  row?: { type: string; role?: string; name?: string; value?: string; exact?: boolean };
  modal?: { type: string; role?: string; name?: string; value?: string; exact?: boolean };
  // T2.1（49 号 1b）：条件执行（可选）
  when?: { condition: string; target?: { type: string; role?: string; name?: string; value?: string; exact?: boolean }; count?: number };
  // T2.2（49 号 1b）：固定次数循环（repeat 步骤专用）
  times?: number;
  steps?: E2EStep[];
  value?: string;
  expected?: string | number;
  exact?: boolean;
  state?: string;
}

function get<T>(url: string, params?: Record<string, unknown>, config?: Record<string, unknown>) {
  return http.get(url, { params, ...(config || {}) }) as unknown as Promise<T>;
}

// ---------- 环境 ----------
export const listE2eEnvironmentChoices = (params: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2EEnvironmentChoicePage>("/e2e/environments/choices", params, config);
export const listE2eEnvironments = (params?: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2EEnvironmentPage>("/e2e/environments", params, config);
export const createE2eEnvironment = (data: Record<string, unknown>) =>
  http.post("/e2e/environments", data) as unknown as Promise<Wire.E2EEnvironment>;
export const getE2eEnvironment = (id: number, config?: Record<string, unknown>) =>
  http.get(`/e2e/environments/${id}`, config) as unknown as Promise<Wire.E2EEnvironment>;
export const updateE2eEnvironment = (id: number, data: Record<string, unknown>) =>
  http.put(`/e2e/environments/${id}`, data) as unknown as Promise<Wire.E2EEnvironment>;
export const deleteE2eEnvironment = (id: number) =>
  http.delete(`/e2e/environments/${id}`) as unknown as Promise<Wire.E2EDeleted>;
export const testE2eEnvironmentConnection = (id: number) =>
  http.post(`/e2e/environments/${id}/test-connection`) as unknown as Promise<Wire.E2EConnection>;

// ---------- 场景 ----------
export const listE2eRequirementChoices = (params: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2ERequirementChoicePage>("/e2e/requirements/choices", params, config);
export const listE2eScenarioChoices = (params: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2EScenarioChoicePage>("/e2e/scenarios/choices", params, config);
export const listE2eScenarios = (params?: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2EScenarioPage>("/e2e/scenarios", params, config);
export const createE2eScenario = (data: Record<string, unknown>, config?: Record<string, unknown>) =>
  http.post("/e2e/scenarios", data, config) as unknown as Promise<Wire.E2EScenario>;
export const getE2eScenario = (id: number, config?: Record<string, unknown>) =>
  http.get(`/e2e/scenarios/${id}`, config) as unknown as Promise<Wire.E2EScenario>;
export const updateE2eScenario = (id: number, data: Record<string, unknown>, config?: Record<string, unknown>) =>
  http.put(`/e2e/scenarios/${id}`, data, config) as unknown as Promise<Wire.E2EScenario>;
export const deleteE2eScenario = (id: number) =>
  http.delete(`/e2e/scenarios/${id}`) as unknown as Promise<Wire.E2EDeleted>;
export const approveE2eScenario = (id: number, reason: string, acks?: Record<string, boolean>, row?: Wire.E2EScenario) =>
  http.post(`/e2e/scenarios/${id}/approve`, { reason, acks: acks ?? {}, expected_version: row?.current_version, expected_updated_at: row?.updated_at }) as unknown as Promise<Wire.E2EScenario>;
export const rejectE2eScenario = (id: number, reason: string, row?: Wire.E2EScenario) =>
  http.post(`/e2e/scenarios/${id}/reject`, { reason, expected_version: row?.current_version, expected_updated_at: row?.updated_at }) as unknown as Promise<Wire.E2EScenario>;
export const cloneE2eScenario = (id: number) =>
  http.post(`/e2e/scenarios/${id}/clone`) as unknown as Promise<Wire.E2EScenario>;
export const scenarioHistory = (id: number) =>
  get<Wire.E2EHistory>(
    `/e2e/scenarios/${id}/history`,
  );
export const validateE2eScenario = (payload: { steps: E2EStep[]; cleanup_steps: E2EStep[] }) =>
  http.post("/e2e/scenarios/validate", payload) as unknown as Promise<Wire.E2EValidation>;
/** T2（47 号遗留）：场景批量审核（dry_run 预演 / 执行；skipped 逐条披露） */
export const bulkReviewE2eScenarios = (data: {
  ids: number[];
  action: "approve" | "reject";
  reason?: string;
  dry_run?: boolean;
  expected_revisions?: { id: number; version: number; updated_at: string | null }[];
  preview_key?: string;
}, config?: Record<string, unknown>) =>
  http.post("/e2e/scenarios/bulk-review", data, config) as unknown as Promise<Wire.E2EBulkReview>;

// ---------- 套件 ----------
export const listE2eSuiteChoices = (params: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2ESuiteChoicePage>("/e2e/suites/choices", params, config);
export const listE2eSuites = (params?: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2ESuitePage>("/e2e/suites", params, config);
/** T3（47 号遗留）：同套件执行趋势（近 N 次终态执行的通过率/耗时） */
export const getE2eSuiteTrend = (suiteId: number, limit = 10, project?: number, config?: Record<string, unknown>) =>
  get<Wire.E2ETrend>(`/e2e/suites/${suiteId}/trend`, { limit, project_id: project }, config);
export const getE2eSuite = (id: number, config?: Record<string, unknown>) =>
  http.get(`/e2e/suites/${id}`, config) as unknown as Promise<Wire.E2ESuite>;
export const createE2eSuite = (data: Record<string, unknown>) =>
  http.post("/e2e/suites", data) as unknown as Promise<Wire.E2ESuiteSaved>;
export const updateE2eSuite = (id: number, data: Record<string, unknown>) =>
  http.put(`/e2e/suites/${id}`, data) as unknown as Promise<Wire.E2ESuiteSaved>;
export const deleteE2eSuite = (id: number) =>
  http.delete(`/e2e/suites/${id}`) as unknown as Promise<Wire.E2EDeleted>;

// ---------- 执行 ----------
export const preflightE2eScenario = (id: number, environment_id: number, config?: Record<string, unknown>) =>
  get<Wire.E2ETrialPreflight>(`/e2e/scenarios/${id}/preflight`, { environment_id }, config);
export const preflightE2eRun = (suite_id: number, environment_id: number, config?: Record<string, unknown>) =>
  get<Wire.E2EPreflight>("/e2e/runs/preflight", { suite_id, environment_id }, config);
export const createE2eRun = (data: {
  preflight_key?: string;
  suite_id?: number;
  /** 单场景试运行：与 suite_id 二选一 */
  scenario_ids?: number[];
  environment_id: number;
  /** config.headless：True=无头（默认），False=有头调试 */
  config?: Record<string, unknown>;
  /** 0035：执行期策略 smoke|regression（默认 smoke） */
  execution_mode?: string;
}) => http.post("/e2e/runs", data) as unknown as Promise<Wire.E2ERunCreated>;
export const listE2eRuns = (params?: Record<string, unknown>, config?: Record<string, unknown>) =>
  get<Wire.E2ERunPage>("/e2e/runs", params, config);
export const getE2eRun = (id: number, config?: Record<string, unknown>) =>
  http.get(`/e2e/runs/${id}`, config) as unknown as Promise<Wire.E2ERunDetail>;
export const e2eRunStatus = (id: number, config?: Record<string, unknown>) =>
  get<Wire.E2ERunStatus>(
    `/e2e/runs/${id}/status`, undefined, config,
  );
export const e2eRunSteps = (id: number, config?: Record<string, unknown>) => get<Wire.E2ESteps>(`/e2e/runs/${id}/steps`, undefined, config);
export const e2eRunArtifacts = (id: number, config?: Record<string, unknown>) => get<Wire.E2EArtifacts>(`/e2e/runs/${id}/artifacts`, undefined, config);
export const cancelE2eRun = (id: number) =>
  http.post(`/e2e/runs/${id}/cancel`) as unknown as Promise<Wire.E2ECancel>;
export const preflightE2eRetry = (id: number, config?: Record<string, unknown>) =>
  get<Wire.E2ERetryPreflight>(`/e2e/runs/${id}/retry-preflight`, undefined, config);
export const retryE2eRun = (id: number, preflight_key: string, config?: Record<string, unknown>) =>
  http.post(`/e2e/runs/${id}/retry`, { preflight_key }, config) as unknown as Promise<Wire.E2ERunCreated>;
export const analyzeE2eFailure = (id: number) =>
  http.post(`/e2e/runs/${id}/analyze-failure`) as unknown as Promise<Wire.E2EFailure>;

// ---------- 源码辅助探索 ----------
/** 项目隔离（43 号）+ 多目标（0030）：内置项目平台默认布局；非内置项目须先配置源码位置 */
export const scanE2eSource = (projectId: number) =>
  http.post("/e2e/source/scan", { project_id: projectId }) as unknown as Promise<Wire.E2EScan>;
export const listE2eSourceCandidates = (scanId?: number, config?: Record<string, unknown>) =>
  http.get("/e2e/source/candidates", { ...(scanId ? { params: { scan_id: scanId } } : {}), ...config }) as unknown as Promise<Wire.E2ECandidates>;
export const importE2eCandidate = (scanId: number, candidateIndex: number) =>
  http.post("/e2e/source/candidates/import", { scan_id: scanId, candidate_index: candidateIndex }) as unknown as Promise<Wire.E2EScenario>;

/** 多目标智能发现：项目源码位置配置（0030） */

export const getE2eSourceConfig = (projectId: number, config?: Record<string, unknown>) =>
  http.get("/e2e/source/config", { params: { project_id: projectId }, ...config }) as unknown as Promise<Wire.E2ESourceConfig>;

export const saveE2eSourceConfig = (data: {
  project_id: number;
  repo_root: string;
  routes_file: string;
  views_dir?: string;
  api_dir?: string;
  backend_route_files: { file: string; prefix: string }[];
}) => http.put("/e2e/source/config", data) as unknown as Promise<Wire.E2ESourceConfig>;

// ---------- 项目复盘统计（43 号 P10 最小版） ----------

export const e2eRunStats = (projectId: number, config?: Record<string, unknown>) =>
  http.get("/e2e/runs/stats", { ...config, params: { project_id: projectId } }) as unknown as Promise<Wire.E2ERunStats>;

// ---------- 存量归属工具（43 号 P6.2） ----------
export type WebOwnershipKind = Wire.E2EOwnershipPreview["asset_type"];
export const previewE2eOwnership = (projectId: number, kind: WebOwnershipKind, page:number, config?: Record<string, unknown>) =>
  get<Wire.E2EOwnershipPreview>("/e2e/ownership/preview", {project_id:projectId, asset_type:kind, page}, config);
export const assignE2eOwnership = (projectId: number, types: WebOwnershipKind[], previewKey: string, reset: boolean, config?: Record<string, unknown>) =>
  http.post("/e2e/ownership/assign", { project_id:projectId, types, preview_key:previewKey,
    reset_target_settings:reset }, config) as unknown as Promise<Wire.E2EAssigned>;

// ---------- 需求 → 场景草稿（半自动） ----------

export const generateE2eDraft = (requirementId: number, config?: Record<string, unknown>) =>
  http.post("/e2e/ai/generate-draft", { requirement_id: requirementId }, config) as unknown as Promise<Wire.E2EDraftResult>;

export const generateE2eChainDraft = (requirementId: number, environmentId?: number, config?: Record<string, unknown>) =>
  http.post("/e2e/ai/generate-chain-draft", { requirement_id: requirementId, environment_id: environmentId ?? null }, config) as unknown as Promise<Wire.E2EChainDraftResult>;

export const importE2eDraft = (data: {
  kind: "scenario" | "chain";
  project_id: number;
  requirement_id: number;
  environment_id: number | null;
  draft: Wire.E2EDraftResult | Wire.E2EChainDraftResult;
}, config?: Record<string, unknown>) =>
  http.post("/e2e/ai/import-draft", data, config) as unknown as Promise<Wire.E2EDraftSaved>;

// ---------- 方案 57：功能用例 → 场景草稿 ----------

export const previewCaseDraft = (testCaseId: number, environmentId?: number) =>
  http.post("/e2e/ai/testcase-draft", { test_case_id: testCaseId, environment_id: environmentId ?? null }) as unknown as Promise<Wire.CaseDraftPreview>;

export interface CaseDraftImportItem {
  test_case_id: number;
  expected_version: number;
  expected_content_hash: string;
}

export const importCaseDrafts = (items: CaseDraftImportItem[], wait = false) =>
  http.post("/e2e/ai/testcase-drafts/import", { items, wait }) as unknown as Promise<Wire.E2EImportJob | Wire.E2EImportResult>;

// ---------- 方案 58：页面探测 / 定位器验证 ----------

export const probeE2eScenario = (id: number, environmentId: number, url?: string) =>
  http.post(`/e2e/scenarios/${id}/probe`, { environment_id: environmentId, url: url || null }) as unknown as Promise<Wire.E2EProbeResult>;

export const listLocatorChecks = (id: number, limit = 50) =>
  get<Wire.E2ELocatorHistory>(`/e2e/scenarios/${id}/locator-checks`, { limit });

/** 证据使用原生文件下载，浏览器直接处理响应头。 */
export const e2eArtifactUrl = (runId: number, artifactId: number) =>
  `/api/e2e/runs/${runId}/artifacts/${artifactId}/download`;
