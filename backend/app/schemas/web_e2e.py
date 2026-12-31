"""Web E2E 响应。仅约束公开字段，扩展元数据原样透传。与请求 DTO 分离。"""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class _Response(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")


class _Page(_Response):
    total: int
    page: int
    size: int


class E2EDeleted(_Response):
    deleted: bool
    id: int


class E2ERequirementChoice(_Response):
    id: int
    project_id: int
    title: str
    module_name: str


class E2ERequirementChoicePage(_Page):
    items: list[E2ERequirementChoice]


class E2ESuiteChoice(_Response):
    id: int
    project_id: int | None
    name: str
    enabled: bool


class E2EScenarioChoice(E2ESuiteChoice):
    code: str
    module: str
    current_version: int
    review_status: str


class E2EEnvironmentChoice(E2ESuiteChoice):
    code: str
    base_url: str
    isolated: bool


class E2ESuiteChoicePage(_Page):
    items: list[E2ESuiteChoice]


class E2EScenarioChoicePage(_Page):
    items: list[E2EScenarioChoice]


class E2EEnvironmentChoicePage(_Page):
    items: list[E2EEnvironmentChoice]



class E2EEnvironment(_Response):
    id: int
    project_id: int | None
    name: str
    code: str
    base_url: str
    auth_config: dict[str, Any]
    has_password: bool
    browser_config: dict[str, Any]
    timeout_config: dict[str, Any]
    allow_origins: list[str]
    isolated: bool
    enabled: bool
    created_at: str | None
    updated_at: str | None


class E2EEnvironmentPage(_Page):
    items: list[E2EEnvironment]


class E2EConnection(_Response):
    ok: bool
    category: Literal["ok", "unreachable", "timeout", "http_error", "redirect", "security_rejected"]
    status_code: int | None
    latency_ms: int
    message: str


class E2EAction(_Response):
    # 动作细节由版本化的步骤 DSL 校验，保留任意动作特有字段。
    action: str


class E2EVerification(_Response):
    state: str
    ack_required: bool | None = None
    policy: str | None = None


class E2EScenario(_Response):
    id: int
    project_id: int | None
    module: str
    name: str
    code: str
    description: str
    priority: str
    preconditions: list[Any]
    steps: list[E2EAction]
    cleanup_steps: list[E2EAction]
    source: str
    review_status: str
    requires_write: bool
    requires_isolation: bool
    enabled: bool
    current_version: int
    requirement_id: int | None
    schema_version: str
    suggested_mode: str | None
    source_type: str
    source_test_case_id: int | None
    source_test_point_id: int | None
    source_case_version: int | None
    source_case_hash: str | None
    source_meta: dict[str, Any]
    legacy_ai_unverified: bool
    verification: dict[str, E2EVerification]
    created_at: str | None
    updated_at: str | None


class E2EReadiness(_Response):
    ready: bool
    reasons: list[str]


class E2EScenarioRow(E2EScenario):
    readiness: E2EReadiness
    requirement_title: str
    requirement_deleted: bool
    source_test_case_title: str
    source_test_case_status: str
    source_test_point_title: str


class E2EScenarioPage(_Page):
    items: list[E2EScenarioRow]


class E2EReviewSkip(_Response):
    id: int
    code: str | None = None
    reason: str


class E2EBulkReview(_Response):
    preview_key: str | None = None
    total: int
    affected: list[int]
    skipped: list[E2EReviewSkip]
    dry_run: bool | None = None


class E2EVersion(_Response):
    id: int
    version: int
    snapshot: dict[str, Any]
    change_source: str
    reason: str
    created_at: str | None


class E2EHistory(_Response):
    scenario_id: int
    current_version: int
    items: list[E2EVersion]


class E2EValidation(_Response):
    valid: bool
    errors: list[str]
    requires_write: bool
    requires_isolation: bool


class E2EChainDraftPart(_Response):
    name: str
    module: str
    description: str
    priority: str
    steps: list[E2EAction]
    cleanup_steps: list[E2EAction]
    requires_write: bool


class E2EDraftResult(E2EChainDraftPart):
    preview_key: str
    requirement_id: int
    project_id: int | None
    code: str
    uncertainties: list[str]
    degraded: bool
    source: str


class E2EChainCodes(_Response):
    setup: str
    main: str
    teardown: str


class E2EChainDraftResult(_Response):
    preview_key: str
    environment_id: int | None
    requirement_id: int
    project_id: int | None
    setup: E2EChainDraftPart | None
    main: E2EChainDraftPart
    teardown: E2EChainDraftPart | None
    uncertainties: list[str]
    degraded: bool
    login_supported: bool
    source: str
    codes: E2EChainCodes


class E2EDraftSaved(_Response):
    project_id: int
    requirement_id: int
    scenario_ids: list[int]
    suite_id: int | None


class E2ECaseSource(_Response):
    source_type: str
    requirement_id: int | None
    test_point_id: int | None
    test_case_id: int
    test_case_title: str
    test_case_version: int
    test_case_hash: str
    test_case_status: str
    test_case_type: str
    source_snapshot: dict[str, Any]


class CaseDraftPreview(E2EChainDraftPart):
    test_case_id: int
    project_id: int | None
    source: E2ECaseSource
    code: str
    preconditions: list[Any]
    verification: dict[str, E2EVerification]
    assertion_unverified: bool
    navigation_unverified: bool
    uncertainties: list[str]
    risk_notes: list[str]
    step_sources: list[dict[str, Any]]
    source_meta: dict[str, Any]
    legacy_ai_unverified: bool
    degraded: bool
    existing_scenario_id: int | None


class E2EImportJob(_Response):
    job_id: int
    type: str
    status: str
    total: int
    reused: bool


class E2EImportResult(_Response):
    job_id: int
    status: str
    result: dict[str, Any]
    reused: bool


class E2EProbeElement(_Response):
    tag: str
    role: str | None = None
    text: str
    aria_label: str | None = None
    placeholder: str | None = None
    name: str | None = None
    id: str | None = None
    data_testid: str | None = None
    type: str | None = None
    href: str | None = None
    visible: bool | None = None
    disabled: bool | None = None


class E2EProbePage(_Response):
    # 导航失败时 Runner 可以只返回空对象。
    url: str | None = None
    title: str | None = None
    elements: list[E2EProbeElement] | None = None
    element_count: int | None = None


class E2EProbeCheck(_Response):
    phase: str
    index: int
    action: str
    locator: dict[str, Any]
    status: str
    match_count: int
    visible: bool
    text: str | None = None
    error: str | None = None
    match: str | None = None
    scope: dict[str, Any] | None = None
    scope_status: str | None = None


class E2EProbeSummary(_Response):
    total: int
    verified: int
    not_found: int
    multiple: int
    low_confidence: int


class E2EProbeResult(_Response):
    scenario_id: int
    status: str
    page: E2EProbePage
    checks: list[E2EProbeCheck]
    summary: E2EProbeSummary
    screenshot_data_url: str
    dom_excerpt: str
    error: str | None
    checked_at: str


class E2ELocatorCheck(_Response):
    id: int
    phase: str
    step_index: int
    action: str
    locator: dict[str, Any]
    status: str
    match_count: int
    page_url: str
    page_title: str
    screenshot_path: str
    dom_excerpt: str
    detail: dict[str, Any] | None
    checked_at: str | None


class E2ELocatorHistory(_Response):
    scenario_id: int
    items: list[E2ELocatorCheck]


class E2EScenarioRef(_Response):
    # 旧快照中 ID 允许数字字符串，version 可省略，读取时保持原值。
    scenario_id: int | str
    version: int | str | None = None


class E2ESuiteSaved(_Response):
    id: int
    name: str
    scenario_refs: list[E2EScenarioRef]


class E2ESuite(E2ESuiteSaved):
    project_id: int | None
    description: str
    setup_refs: list[E2EScenarioRef]
    teardown_refs: list[E2EScenarioRef]
    config: dict[str, Any]
    enabled: bool
    created_at: str | None
    updated_at: str | None


class E2ESuitePage(_Page):
    items: list[E2ESuite]


class E2ERouteFile(_Response):
    file: str
    prefix: str | None = None


class E2ESourceConfig(_Response):
    id: int
    project_id: int
    repo_root: str
    routes_file: str
    views_dir: str
    api_dir: str
    backend_route_files: list[E2ERouteFile]
    created_at: str | None
    updated_at: str | None


class E2EScan(_Response):
    scan_id: int
    project_id: int
    commit: str
    file_count: int
    candidate_count: int
    warnings: list[str]
    message: str


class E2ECandidateAPI(_Response):
    method: str
    path: str
    backend_match: bool
    backend_line: int | None


class E2ESourceRef(_Response):
    file: str
    line: int | None
    kind: str


class E2ECandidate(_Response):
    name: str
    page_route: str
    api: E2ECandidateAPI
    source_refs: list[E2ESourceRef]
    uncertainty: list[str]
    requires_review: bool
    suggested_steps: list[E2EAction]
    imported_scenario_id: int | None


class E2ECandidates(_Response):
    scan_id: int
    project_id: int | None
    commit: str
    created_at: str | None
    warnings: list[str]
    candidates: list[E2ECandidate]


class E2EOwnershipIssue(_Response):
    id: int
    name: str
    reason: str


class E2EOwnershipPreview(_Response):
    asset_type: Literal["environments", "scenarios", "suites"]
    project_id: int
    project_name: str
    total: int
    protected_environments: int
    blocked: int
    issues: list[E2EOwnershipIssue]
    resets: list[E2EOwnershipIssue]
    page: int
    size: int
    preview_key: str


class E2EAssigned(_Response):
    assigned: dict[str, int]
    project_id: int
    project_name: str


class E2ETrendRow(_Response):
    id: int
    blocked: int
    status: str
    passed: int
    failed: int
    error: int
    skipped: int
    duration_ms: int
    mode: str | None
    created_at: str | None


class E2ETrendSummary(_Response):
    runs: int
    pass_rate: float | None
    avg_duration_ms: int | None


class E2ETrend(_Response):
    items: list[E2ETrendRow]
    summary: E2ETrendSummary


class E2EPlanItem(_Response):
    phase: Literal["setup", "main", "teardown"]
    scenario_id: int | None
    ref_version: int | None
    status: Literal["ready", "blocked", "skipped"]
    reason: str
    name: str | None = None
    version: int | None = None
    project_id: int | None = None
    enabled: bool | None = None
    review_status: str | None = None
    requires_write: bool | None = None
    requires_isolation: bool | None = None
    has_assertion: bool | None = None
    has_cleanup: bool | None = None
    has_repeat: bool | None = None


class _PlanCheck(_Response):
    environment_id: int
    project_id: int | None
    isolated: bool
    active_run_id: int | None
    items: list[E2EPlanItem]
    errors: list[str]
    can_run: bool
    preflight_key: str | None


class E2EPreflight(_PlanCheck):
    suite_id: int


class E2ETrialPreflight(_PlanCheck):
    scenario_id: int


class E2ERetryPolicy(_Response):
    continue_on_failure: bool
    reuse_session: bool
    flow_overall_timeout_ms: int
    timeout_ms: int | None
    navigation_timeout_ms: int | None
    overall_timeout_ms: int | None
    sources: dict[str, Literal["original", "suite", "default"]]


class E2ERetryPreflight(_PlanCheck):
    policy: E2ERetryPolicy
    run_id: int
    suite_id: int | None
    execution_mode: str
    headless: bool
    environment_name: str
    target: str
    environment_recorded: bool
    residue: bool
    original_count: int
    changes: list[str]


class E2ERunCreated(_Response):
    run_id: int
    status: str
    message: str


class E2ERunStats(_Response):
    project_id: int
    pending_review: int
    runs_30d: int
    terminal_30d: int
    passed_30d: int
    pass_rate_30d: float | None


class E2ERun(_Response):
    id: int
    project_id: int | None
    project_name: str | None
    project_status: str | None
    suite_id: int | None
    environment_id: int | None
    status: str
    trigger_type: str
    execution_mode: str
    config_snapshot: dict[str, Any]
    total_count: int
    passed_count: int
    failed_count: int
    error_count: int
    blocked_count: int
    skipped_count: int
    runner_pid: int | None
    chromium_pid: int | None
    error_summary: str
    cancel_requested_at: str | None
    started_at: str | None
    finished_at: str | None
    duration_ms: int
    residue: bool


class E2ERunRow(E2ERun):
    suite_name: str | None
    environment_name: str | None = None
    scenario_name: str | None = None
    evidence_warning: str = ""


class E2ERunPage(_Page):
    items: list[E2ERunRow]


class E2EPhase(_Response):
    passed: int
    failed: int
    error: int
    cancelled: int
    skipped: int


class E2EBreakdown(_Response):
    setup: E2EPhase
    main: E2EPhase
    teardown: E2EPhase


class E2ERunDetail(E2ERun):
    suite_name: str | None = None
    environment_name: str | None = None
    evidence_warning: str
    scenario_snapshot: list[dict[str, Any]]
    analysis: dict[str, Any] | None
    completed: int
    cancelled: int
    suite_skipped: int
    run_skipped: int
    phase_breakdown: E2EBreakdown


class E2EProgress(_Response):
    total: int
    completed: int


class E2ESummary(E2EPhase):
    blocked: int
    suite_skipped: int
    run_skipped: int
    phase_breakdown: E2EBreakdown
    residue: bool
    evidence_warning: str


class E2ERunStatus(_Response):
    run_id: int
    status: str
    progress: E2EProgress
    summary: E2ESummary


class E2EStepResult(_Response):
    id: int
    scenario_id: int | None
    scenario_version: int
    phase: str
    step_index: int
    round: int
    action: str
    target_snapshot: dict[str, Any] | None
    expected: dict[str, Any] | list[Any] | str | int | float | bool | None
    actual: dict[str, Any] | list[Any] | str | int | float | bool | None
    status: str
    error_code: str
    error_message: str
    duration_ms: int


class E2ESteps(_Response):
    run_id: int
    items: list[E2EStepResult]


class E2EArtifact(_Response):
    id: int
    artifact_type: str
    relative_path: str
    file_size: int
    created_at: str | None


class E2EArtifacts(_Response):
    run_id: int
    items: list[E2EArtifact]


class E2ECancel(_Response):
    run_id: int
    status: str
    cancel_requested: bool


class E2EAnalysis(_Response):
    failure_category: str
    confidence: float
    summary: str
    possible_causes: list[str]
    evidence: list[str]
    recommendation: str


class E2EFailure(_Response):
    run_id: int
    status: str
    degraded: bool
    analysis: E2EAnalysis
    message: str
