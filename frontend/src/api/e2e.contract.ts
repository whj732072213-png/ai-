// 由 check-e2e-contract.mjs --write 生成。动作参数沿用手写 DSL。
import type { E2EStep } from "./e2e";

export interface CaseDraftPreview {
  name: string;
  module: string;
  description: string;
  priority: string;
  steps: Array<E2EStep>;
  cleanup_steps: Array<E2EStep>;
  requires_write: boolean;
  test_case_id: number;
  project_id: number | null;
  source: E2ECaseSource;
  code: string;
  preconditions: Array<unknown>;
  verification: Record<string, E2EVerification>;
  assertion_unverified: boolean;
  navigation_unverified: boolean;
  uncertainties: Array<string>;
  risk_notes: Array<string>;
  step_sources: Array<Record<string, unknown>>;
  source_meta: Record<string, unknown>;
  legacy_ai_unverified: boolean;
  degraded: boolean;
  existing_scenario_id: number | null;
}

export interface E2EAction {
  action: string;
}

export interface E2EAnalysis {
  failure_category: string;
  confidence: number;
  summary: string;
  possible_causes: Array<string>;
  evidence: Array<string>;
  recommendation: string;
}

export interface E2EArtifact {
  id: number;
  artifact_type: string;
  relative_path: string;
  file_size: number;
  created_at: string | null;
}

export interface E2EArtifacts {
  run_id: number;
  items: Array<E2EArtifact>;
}

export interface E2EAssigned {
  assigned: Record<string, number>;
  project_id: number;
  project_name: string;
}

export interface E2EBreakdown {
  setup: E2EPhase;
  main: E2EPhase;
  teardown: E2EPhase;
}

export interface E2EBulkReview {
  preview_key?: string | null;
  total: number;
  affected: Array<number>;
  skipped: Array<E2EReviewSkip>;
  dry_run?: boolean | null;
}

export interface E2ECancel {
  run_id: number;
  status: string;
  cancel_requested: boolean;
}

export interface E2ECandidate {
  name: string;
  page_route: string;
  api: E2ECandidateAPI;
  source_refs: Array<E2ESourceRef>;
  uncertainty: Array<string>;
  requires_review: boolean;
  suggested_steps: Array<E2EStep>;
  imported_scenario_id: number | null;
}

export interface E2ECandidateAPI {
  method: string;
  path: string;
  backend_match: boolean;
  backend_line: number | null;
}

export interface E2ECandidates {
  scan_id: number;
  project_id: number | null;
  commit: string;
  created_at: string | null;
  warnings: Array<string>;
  candidates: Array<E2ECandidate>;
}

export interface E2ECaseSource {
  source_type: string;
  requirement_id: number | null;
  test_point_id: number | null;
  test_case_id: number;
  test_case_title: string;
  test_case_version: number;
  test_case_hash: string;
  test_case_status: string;
  test_case_type: string;
  source_snapshot: Record<string, unknown>;
}

export interface E2EChainCodes {
  setup: string;
  main: string;
  teardown: string;
}

export interface E2EChainDraftPart {
  name: string;
  module: string;
  description: string;
  priority: string;
  steps: Array<E2EStep>;
  cleanup_steps: Array<E2EStep>;
  requires_write: boolean;
}

export interface E2EChainDraftResult {
  preview_key: string;
  environment_id: number | null;
  requirement_id: number;
  project_id: number | null;
  setup: E2EChainDraftPart | null;
  main: E2EChainDraftPart;
  teardown: E2EChainDraftPart | null;
  uncertainties: Array<string>;
  degraded: boolean;
  login_supported: boolean;
  source: string;
  codes: E2EChainCodes;
}

export interface E2EConnection {
  ok: boolean;
  category: "ok" | "unreachable" | "timeout" | "http_error" | "redirect" | "security_rejected";
  status_code: number | null;
  latency_ms: number;
  message: string;
}

export interface E2EDeleted {
  deleted: boolean;
  id: number;
}

export interface E2EDraftResult {
  name: string;
  module: string;
  description: string;
  priority: string;
  steps: Array<E2EStep>;
  cleanup_steps: Array<E2EStep>;
  requires_write: boolean;
  preview_key: string;
  requirement_id: number;
  project_id: number | null;
  code: string;
  uncertainties: Array<string>;
  degraded: boolean;
  source: string;
}

export interface E2EDraftSaved {
  project_id: number;
  requirement_id: number;
  scenario_ids: Array<number>;
  suite_id: number | null;
}

export interface E2EEnvironment {
  id: number;
  project_id: number | null;
  name: string;
  code: string;
  base_url: string;
  auth_config: Record<string, unknown>;
  has_password: boolean;
  browser_config: Record<string, unknown>;
  timeout_config: Record<string, unknown>;
  allow_origins: Array<string>;
  isolated: boolean;
  enabled: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface E2EEnvironmentChoice {
  id: number;
  project_id: number | null;
  name: string;
  enabled: boolean;
  code: string;
  base_url: string;
  isolated: boolean;
}

export interface E2EEnvironmentChoicePage {
  total: number;
  page: number;
  size: number;
  items: Array<E2EEnvironmentChoice>;
}

export interface E2EEnvironmentPage {
  total: number;
  page: number;
  size: number;
  items: Array<E2EEnvironment>;
}

export interface E2EFailure {
  run_id: number;
  status: string;
  degraded: boolean;
  analysis: E2EAnalysis;
  message: string;
}

export interface E2EHistory {
  scenario_id: number;
  current_version: number;
  items: Array<E2EVersion>;
}

export interface E2EImportJob {
  job_id: number;
  type: string;
  status: string;
  total: number;
  reused: boolean;
}

export interface E2EImportResult {
  job_id: number;
  status: string;
  result: Record<string, unknown>;
  reused: boolean;
}

export interface E2ELocatorCheck {
  id: number;
  phase: string;
  step_index: number;
  action: string;
  locator: Record<string, unknown>;
  status: string;
  match_count: number;
  page_url: string;
  page_title: string;
  screenshot_path: string;
  dom_excerpt: string;
  detail: Record<string, unknown> | null;
  checked_at: string | null;
}

export interface E2ELocatorHistory {
  scenario_id: number;
  items: Array<E2ELocatorCheck>;
}

export interface E2EOwnershipIssue {
  id: number;
  name: string;
  reason: string;
}

export interface E2EOwnershipPreview {
  asset_type: "environments" | "scenarios" | "suites";
  project_id: number;
  project_name: string;
  total: number;
  protected_environments: number;
  blocked: number;
  issues: Array<E2EOwnershipIssue>;
  resets: Array<E2EOwnershipIssue>;
  page: number;
  size: number;
  preview_key: string;
}

export interface E2EPhase {
  passed: number;
  failed: number;
  error: number;
  cancelled: number;
  skipped: number;
}

export interface E2EPlanItem {
  phase: "setup" | "main" | "teardown";
  scenario_id: number | null;
  ref_version: number | null;
  status: "ready" | "blocked" | "skipped";
  reason: string;
  name?: string | null;
  version?: number | null;
  project_id?: number | null;
  enabled?: boolean | null;
  review_status?: string | null;
  requires_write?: boolean | null;
  requires_isolation?: boolean | null;
  has_assertion?: boolean | null;
  has_cleanup?: boolean | null;
  has_repeat?: boolean | null;
}

export interface E2EPreflight {
  environment_id: number;
  project_id: number | null;
  isolated: boolean;
  active_run_id: number | null;
  items: Array<E2EPlanItem>;
  errors: Array<string>;
  can_run: boolean;
  preflight_key: string | null;
  suite_id: number;
}

export interface E2EProbeCheck {
  phase: string;
  index: number;
  action: string;
  locator: Record<string, unknown>;
  status: string;
  match_count: number;
  visible: boolean;
  text?: string | null;
  error?: string | null;
  match?: string | null;
  scope?: Record<string, unknown> | null;
  scope_status?: string | null;
}

export interface E2EProbeElement {
  tag: string;
  role?: string | null;
  text: string;
  aria_label?: string | null;
  placeholder?: string | null;
  name?: string | null;
  id?: string | null;
  data_testid?: string | null;
  type?: string | null;
  href?: string | null;
  visible?: boolean | null;
  disabled?: boolean | null;
}

export interface E2EProbePage {
  url?: string | null;
  title?: string | null;
  elements?: Array<E2EProbeElement> | null;
  element_count?: number | null;
}

export interface E2EProbeResult {
  scenario_id: number;
  status: string;
  page: E2EProbePage;
  checks: Array<E2EProbeCheck>;
  summary: E2EProbeSummary;
  screenshot_data_url: string;
  dom_excerpt: string;
  error: string | null;
  checked_at: string;
}

export interface E2EProbeSummary {
  total: number;
  verified: number;
  not_found: number;
  multiple: number;
  low_confidence: number;
}

export interface E2EProgress {
  total: number;
  completed: number;
}

export interface E2EReadiness {
  ready: boolean;
  reasons: Array<string>;
}

export interface E2ERequirementChoice {
  id: number;
  project_id: number;
  title: string;
  module_name: string;
}

export interface E2ERequirementChoicePage {
  total: number;
  page: number;
  size: number;
  items: Array<E2ERequirementChoice>;
}

export interface E2ERetryPolicy {
  continue_on_failure: boolean;
  reuse_session: boolean;
  flow_overall_timeout_ms: number;
  timeout_ms: number | null;
  navigation_timeout_ms: number | null;
  overall_timeout_ms: number | null;
  sources: Record<string, "original" | "suite" | "default">;
}

export interface E2ERetryPreflight {
  environment_id: number;
  project_id: number | null;
  isolated: boolean;
  active_run_id: number | null;
  items: Array<E2EPlanItem>;
  errors: Array<string>;
  can_run: boolean;
  preflight_key: string | null;
  policy: E2ERetryPolicy;
  run_id: number;
  suite_id: number | null;
  execution_mode: string;
  headless: boolean;
  environment_name: string;
  target: string;
  environment_recorded: boolean;
  residue: boolean;
  original_count: number;
  changes: Array<string>;
}

export interface E2EReviewSkip {
  id: number;
  code?: string | null;
  reason: string;
}

export interface E2ERouteFile {
  file: string;
  prefix?: string | null;
}

export interface E2ERunCreated {
  run_id: number;
  status: string;
  message: string;
}

export interface E2ERunDetail {
  id: number;
  project_id: number | null;
  project_name: string | null;
  project_status: string | null;
  suite_id: number | null;
  environment_id: number | null;
  status: string;
  trigger_type: string;
  execution_mode: string;
  config_snapshot: Record<string, unknown>;
  total_count: number;
  passed_count: number;
  failed_count: number;
  error_count: number;
  blocked_count: number;
  skipped_count: number;
  runner_pid: number | null;
  chromium_pid: number | null;
  error_summary: string;
  cancel_requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number;
  residue: boolean;
  suite_name?: string | null;
  environment_name?: string | null;
  evidence_warning: string;
  scenario_snapshot: Array<Record<string, unknown>>;
  analysis: Record<string, unknown> | null;
  completed: number;
  cancelled: number;
  suite_skipped: number;
  run_skipped: number;
  phase_breakdown: E2EBreakdown;
}

export interface E2ERunPage {
  total: number;
  page: number;
  size: number;
  items: Array<E2ERunRow>;
}

export interface E2ERunRow {
  id: number;
  project_id: number | null;
  project_name: string | null;
  project_status: string | null;
  suite_id: number | null;
  environment_id: number | null;
  status: string;
  trigger_type: string;
  execution_mode: string;
  config_snapshot: Record<string, unknown>;
  total_count: number;
  passed_count: number;
  failed_count: number;
  error_count: number;
  blocked_count: number;
  skipped_count: number;
  runner_pid: number | null;
  chromium_pid: number | null;
  error_summary: string;
  cancel_requested_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number;
  residue: boolean;
  suite_name: string | null;
  environment_name?: string | null;
  scenario_name?: string | null;
  evidence_warning?: string;
}

export interface E2ERunStats {
  project_id: number;
  pending_review: number;
  runs_30d: number;
  terminal_30d: number;
  passed_30d: number;
  pass_rate_30d: number | null;
}

export interface E2ERunStatus {
  run_id: number;
  status: string;
  progress: E2EProgress;
  summary: E2ESummary;
}

export interface E2EScan {
  scan_id: number;
  project_id: number;
  commit: string;
  file_count: number;
  candidate_count: number;
  warnings: Array<string>;
  message: string;
}

export interface E2EScenario {
  id: number;
  project_id: number | null;
  module: string;
  name: string;
  code: string;
  description: string;
  priority: string;
  preconditions: Array<unknown>;
  steps: Array<E2EStep>;
  cleanup_steps: Array<E2EStep>;
  source: string;
  review_status: string;
  requires_write: boolean;
  requires_isolation: boolean;
  enabled: boolean;
  current_version: number;
  requirement_id: number | null;
  schema_version: string;
  suggested_mode: string | null;
  source_type: string;
  source_test_case_id: number | null;
  source_test_point_id: number | null;
  source_case_version: number | null;
  source_case_hash: string | null;
  source_meta: Record<string, unknown>;
  legacy_ai_unverified: boolean;
  verification: Record<string, E2EVerification>;
  created_at: string | null;
  updated_at: string | null;
}

export interface E2EScenarioChoice {
  id: number;
  project_id: number | null;
  name: string;
  enabled: boolean;
  code: string;
  module: string;
  current_version: number;
  review_status: string;
}

export interface E2EScenarioChoicePage {
  total: number;
  page: number;
  size: number;
  items: Array<E2EScenarioChoice>;
}

export interface E2EScenarioPage {
  total: number;
  page: number;
  size: number;
  items: Array<E2EScenarioRow>;
}

export interface E2EScenarioRef {
  scenario_id: number | string;
  version?: number | string | null;
}

export interface E2EScenarioRow {
  id: number;
  project_id: number | null;
  module: string;
  name: string;
  code: string;
  description: string;
  priority: string;
  preconditions: Array<unknown>;
  steps: Array<E2EStep>;
  cleanup_steps: Array<E2EStep>;
  source: string;
  review_status: string;
  requires_write: boolean;
  requires_isolation: boolean;
  enabled: boolean;
  current_version: number;
  requirement_id: number | null;
  schema_version: string;
  suggested_mode: string | null;
  source_type: string;
  source_test_case_id: number | null;
  source_test_point_id: number | null;
  source_case_version: number | null;
  source_case_hash: string | null;
  source_meta: Record<string, unknown>;
  legacy_ai_unverified: boolean;
  verification: Record<string, E2EVerification>;
  created_at: string | null;
  updated_at: string | null;
  readiness: E2EReadiness;
  requirement_title: string;
  requirement_deleted: boolean;
  source_test_case_title: string;
  source_test_case_status: string;
  source_test_point_title: string;
}

export interface E2ESourceConfig {
  id: number;
  project_id: number;
  repo_root: string;
  routes_file: string;
  views_dir: string;
  api_dir: string;
  backend_route_files: Array<E2ERouteFile>;
  created_at: string | null;
  updated_at: string | null;
}

export interface E2ESourceRef {
  file: string;
  line: number | null;
  kind: string;
}

export interface E2EStepResult {
  id: number;
  scenario_id: number | null;
  scenario_version: number;
  phase: string;
  step_index: number;
  round: number;
  action: string;
  target_snapshot: Record<string, unknown> | null;
  expected: Record<string, unknown> | Array<unknown> | string | number | boolean | null;
  actual: Record<string, unknown> | Array<unknown> | string | number | boolean | null;
  status: string;
  error_code: string;
  error_message: string;
  duration_ms: number;
}

export interface E2ESteps {
  run_id: number;
  items: Array<E2EStepResult>;
}

export interface E2ESuite {
  id: number;
  name: string;
  scenario_refs: Array<E2EScenarioRef>;
  project_id: number | null;
  description: string;
  setup_refs: Array<E2EScenarioRef>;
  teardown_refs: Array<E2EScenarioRef>;
  config: Record<string, unknown>;
  enabled: boolean;
  created_at: string | null;
  updated_at: string | null;
}

export interface E2ESuiteChoice {
  id: number;
  project_id: number | null;
  name: string;
  enabled: boolean;
}

export interface E2ESuiteChoicePage {
  total: number;
  page: number;
  size: number;
  items: Array<E2ESuiteChoice>;
}

export interface E2ESuitePage {
  total: number;
  page: number;
  size: number;
  items: Array<E2ESuite>;
}

export interface E2ESuiteSaved {
  id: number;
  name: string;
  scenario_refs: Array<E2EScenarioRef>;
}

export interface E2ESummary {
  passed: number;
  failed: number;
  error: number;
  cancelled: number;
  skipped: number;
  blocked: number;
  suite_skipped: number;
  run_skipped: number;
  phase_breakdown: E2EBreakdown;
  residue: boolean;
  evidence_warning: string;
}

export interface E2ETrend {
  items: Array<E2ETrendRow>;
  summary: E2ETrendSummary;
}

export interface E2ETrendRow {
  id: number;
  blocked: number;
  status: string;
  passed: number;
  failed: number;
  error: number;
  skipped: number;
  duration_ms: number;
  mode: string | null;
  created_at: string | null;
}

export interface E2ETrendSummary {
  runs: number;
  pass_rate: number | null;
  avg_duration_ms: number | null;
}

export interface E2ETrialPreflight {
  environment_id: number;
  project_id: number | null;
  isolated: boolean;
  active_run_id: number | null;
  items: Array<E2EPlanItem>;
  errors: Array<string>;
  can_run: boolean;
  preflight_key: string | null;
  scenario_id: number;
}

export interface E2EValidation {
  valid: boolean;
  errors: Array<string>;
  requires_write: boolean;
  requires_isolation: boolean;
}

export interface E2EVerification {
  state: string;
  ack_required?: boolean | null;
  policy?: string | null;
}

export interface E2EVersion {
  id: number;
  version: number;
  snapshot: Record<string, unknown>;
  change_source: string;
  reason: string;
  created_at: string | null;
}
