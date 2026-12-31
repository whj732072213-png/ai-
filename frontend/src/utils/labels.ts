/** 内部枚举 → 用户可读文案的统一映射（避免各页面各写一份、也避免内部词直出）。 */

export interface LabelSpec {
  label: string;
  type: string;
}

export const REVIEW_STATUS_MAP: Record<string, LabelSpec> = {
  generated: { label: "AI 生成", type: "info" },
  draft: { label: "草稿", type: "info" },
  needs_review: { label: "待复核", type: "warning" },
  approved: { label: "已通过", type: "success" },
  rejected: { label: "已驳回", type: "danger" },
};

export const REASONING_MAP: Record<string, LabelSpec> = {
  explicit: { label: "原文明确", type: "success" },
  inferred: { label: "AI 推断", type: "warning" },
  unknown: { label: "依据不足", type: "danger" },
};

export const REASONING_HINT: Record<string, string> = {
  explicit: "文档原文有明确依据，结论附有原文证据",
  inferred: "原文未直说，AI 按上下文推断，建议人工确认",
  unknown: "依据不足，AI 无法判断，需补充需求信息或驳回后重新分析",
};

/** B2 失效原因（stale_reason）→ 用户可读文案；未知/NULL 按 D4 用「原因未记录」，不推断。 */
export const STALE_REASON_MAP: Record<string, string> = {
  absent_in_reanalysis: "需求重分析中缺席",
  rule_absent_on_reanalysis: "关联规则已移除",
  not_regenerated: "本轮未再生成",
  requirement_merged: "被合并",
  requirement_split: "被拆分",
  upstream_invalid: "上游失效",
};

export function staleReasonLabel(value: string | null | undefined): string {
  if (!value) return "原因未记录";
  return STALE_REASON_MAP[value] || "原因未记录";
}

export const SOURCE_MAP: Record<string, LabelSpec> = {
  rule: { label: "规则推导", type: "info" },
  schemathesis: { label: "接口模糊测试", type: "info" },
  llm: { label: "AI 补充", type: "primary" },
  requirement: { label: "需求模板", type: "info" },
};

export const CATEGORY_MAP: Record<string, LabelSpec> = {
  positive: { label: "正向", type: "success" },
  negative: { label: "负向", type: "warning" },
  boundary: { label: "边界", type: "warning" },
  permission: { label: "权限", type: "danger" },
  state: { label: "状态流转", type: "primary" },
  idempotent: { label: "幂等", type: "primary" },
  business: { label: "业务", type: "info" },
  auth: { label: "鉴权", type: "danger" },
  missing: { label: "缺失", type: "warning" },
  type: { label: "类型", type: "warning" },
  enum: { label: "枚举", type: "info" },
};

export const CASE_TYPE_MAP: Record<string, LabelSpec> = {
  api: { label: "接口用例", type: "primary" },
  functional: { label: "功能用例", type: "success" },
};

export const SCENARIO_TYPE_MAP: Record<string, LabelSpec> = {
  positive: { label: "正向", type: "success" },
  negative: { label: "负向", type: "warning" },
  boundary: { label: "边界", type: "warning" },
  state_transition: { label: "状态流转", type: "primary" },
  permission: { label: "权限", type: "danger" },
  idempotency: { label: "幂等", type: "primary" },
  recovery: { label: "容错恢复", type: "info" },
};

/** 闭合枚举（后端白名单/Literal 保证）：未映射兜底「未知状态」，空串显示 "-"。 */
function lookupEnum(map: Record<string, LabelSpec>, value: string): LabelSpec {
  if (!value) return { label: "-", type: "info" };
  return map[value] || { label: "未知状态", type: "info" };
}

/** 开放集合（LLM 自由值/中文分类）：未映射原样直出，不能吞成「未知状态」。 */
function lookupPassthrough(map: Record<string, LabelSpec>, value: string): LabelSpec {
  if (!value) return { label: "-", type: "info" };
  return map[value] || { label: value, type: "info" };
}

/** 兼容旧引用：默认按闭合枚举处理。 */
export function lookup(map: Record<string, LabelSpec>, value: string): LabelSpec {
  return lookupEnum(map, value);
}

export function reviewLabel(value: string): string {
  return lookup(REVIEW_STATUS_MAP, value).label;
}

export function reviewTagType(value: string): string {
  return lookup(REVIEW_STATUS_MAP, value).type;
}

export const REVIEW_REASON_MAP: Record<string, string> = {
  approve: "人工通过",
  reject: "人工驳回",
  quality_issues: "存在质量问题",
  preparation_local: "本机按准备单原文起草，等待人工复核",
  assistant_delivery: "编码助手已提交，等待人工复核",
  assistant_question: "风险假设，请先确认业务口径",
  assistant_scope: "原文不能直接证明本场景的预期，请复核",
  incomplete: "内容不完整",
  unconfirmed_rule: "关联规则待确认",
  schema_invalid: "结构校验未通过",
  insufficient_info: "依据信息不足",
  modified_after_approval: "通过后被修改",
  coverage_insufficient: "规则覆盖不足",
  path_param_placeholder: "路径参数仍是示例值，请填写真实数据或引用前置步骤提取的变量",
};

export function reviewReasonInput(value: string | null | undefined): string {
  if (!value) return "";
  return Object.prototype.hasOwnProperty.call(REVIEW_REASON_MAP, value) ? REVIEW_REASON_MAP[value] : value;
}

export function reviewDecided(status?: string): boolean {
  return status === "approved" || status === "rejected";
}

export function reviewReasonLabel(value: string | null | undefined, status?: string): string {
  if (reviewDecided(status)) {
    if (value === "preparation_local") return "由准备单原文在本机起草";
    if (value === "assistant_delivery") return "由编码助手提交";
    if (value === "assistant_question") return "送审时为风险假设";
    if (value === "assistant_scope") return "送审时的预期源自推断";
  }
  return reviewReasonInput(value) || "-";
}

// A stored code and an identical hand-written explanation have different origins.
// PATCH only an actual edit, including an explicit clear.
export function changedReviewReason(original: string | null | undefined, text: string): string | undefined {
  return text === reviewReasonInput(original) ? undefined : text;
}

export const CHANGE_SOURCE_MAP: Record<string, string> = {
  ai: "AI 生成",
  local: "本机起草",
  manual: "人工修改",
  rollback: "版本回滚",
  legacy: "历史迁移",
};

export function changeSourceLabel(value: string): string {
  return CHANGE_SOURCE_MAP[value] || value;
}

export const VERSION_REASON_MAP: Record<string, string> = {
  preparation_local: "按准备单原文起草",
  functional_generated: "功能用例生成",
  assistant_delivery: "编码助手送审",
  generated: "用例生成",
  regenerated: "重新生成",
  "manual edit": "人工修改",
};

export function versionReasonLabel(value: string): string {
  if (value.startsWith("rollback to v")) {
    return value.replace("rollback to v", "回滚到 v");
  }
  return VERSION_REASON_MAP[value] || value;
}

export function reasoningLabel(value: string): string {
  return lookup(REASONING_MAP, value).label;
}

export function reasoningTagType(value: string): string {
  return lookup(REASONING_MAP, value).type;
}

export function reasoningHint(value: string): string {
  return REASONING_HINT[value] || "未知依据类型";
}

/** docs/17 体验优化 A：统一「可信度」分层（合并依据 + 待复核 + 失效，一行看穿 AI 产出可信度）。 */
export interface CredibilityLevel {
  label: string;
  type: "success" | "warning" | "danger" | "info";
  hint: string;
  action: string;
}

export function credibilityLevel(row: {
  stale?: boolean;
  review_status?: string;
  status?: string;
  reasoning_type?: string;
  review_reason?: string | null;
}): CredibilityLevel {
  if (row.stale) {
    return {
      label: "已失效",
      type: "info",
      hint: "依据已变更或需求已合并，需人工确认",
      action: "可点「恢复」人工复活（不自动恢复下游）；不再参与执行与导出",
    };
  }
  const reviewStatus = row.review_status ?? row.status ?? "";
  if (reviewStatus === "needs_review") {
    const reason = reviewReasonLabel(row.review_reason);
    return {
      label: reviewLabel("needs_review"),
      type: "warning",
      hint: reason && reason !== reviewLabel("needs_review") ? `待复核原因：${reason}` : "AI 标注需人工确认（依据不足/推断/覆盖不足等）",
      action: "打开详情复核，或批量通过/驳回",
    };
  }
  if (row.reasoning_type === "unknown") {
    return {
      label: reasoningLabel("unknown"),
      type: "danger",
      hint: REASONING_HINT.unknown,
      action: "建议驳回或补充需求信息后重新生成",
    };
  }
  if (row.reasoning_type === "inferred") {
    return {
      label: reasoningLabel("inferred"),
      type: "warning",
      hint: REASONING_HINT.inferred,
      action: "复核确认后再通过",
    };
  }
  if (row.reasoning_type === "explicit") {
    return {
      label: reasoningLabel("explicit"),
      type: "success",
      hint: REASONING_HINT.explicit,
      action: "复核通过后锁定，不再被重新生成覆盖",
    };
  }
  return { label: "未标注", type: "info", hint: "尚未生成或历史数据未标注依据", action: "重新生成可补齐依据" };
}

export function sourceLabel(value: string): string {
  return lookup(SOURCE_MAP, value).label;
}

export function categoryLabel(value: string): string {
  return lookupPassthrough(CATEGORY_MAP, value).label;
}

export function caseTypeLabel(value: string): string {
  return lookup(CASE_TYPE_MAP, value).label;
}

export function scenarioTypeLabel(value: string): string {
  return lookup(SCENARIO_TYPE_MAP, value).label;
}

export const EXECUTION_STATUS_MAP: Record<string, LabelSpec> = {
  completed: { label: "已完成", type: "success" },
  failed: { label: "失败", type: "danger" },
  running: { label: "执行中", type: "warning" },
  pending: { label: "等待中", type: "info" },
  cancelled: { label: "已取消", type: "info" },
};

export function executionStatusLabel(value: string): string {
  return lookup(EXECUTION_STATUS_MAP, value).label;
}

export function executionStatusType(value: string): string {
  return lookup(EXECUTION_STATUS_MAP, value).type;
}

export const LLM_LOG_STATUS_MAP: Record<string, string> = {
  ok: "成功",
  cache_hit: "缓存命中",
  error: "错误",
  schema_invalid: "结构错误",
  failed: "失败",
};

export function llmLogStatusLabel(value: string): string {
  return LLM_LOG_STATUS_MAP[value] || value;
}

export const LLM_LOG_STATUS_TAG_MAP: Record<string, string> = {
  ok: "success",
  cache_hit: "info",
  error: "danger",
  schema_invalid: "warning",
  failed: "danger",
};

export function llmLogStatusTagType(value: string): string {
  return LLM_LOG_STATUS_TAG_MAP[value] || "info";
}

export const LLM_TASK_TYPE_MAP: Record<string, string> = {
  requirement_extraction: "需求抽取",
  functional_case: "功能用例生成",
  requirement_review: "需求评审",
  requirement_testpoint: "需求测试点生成",
  document_ambiguity_review: "文档歧义评审",
  evaluation_judge: "评测 LLM 评审",
  evaluation_judge_asset: "评测 LLM 评审（需求/测试点链）",
  consistency_judge: "需求一致性精审",
  requirement_resplit: "需求重新拆分",
  e2e_draft_generation: "Web 场景草稿生成",
  e2e_chain_draft_generation: "Web 业务链草稿生成",
  e2e_failure_analysis: "Web 执行失败分析",
  testpoint_llm: "测试点 AI 补充",
  point_gen: "接口测试点生成",
  case_gen: "接口用例生成",
};

export function llmTaskTypeLabel(value: string): string {
  return LLM_TASK_TYPE_MAP[value] || value;
}

export const HUMAN_REVIEW_STATUS_MAP: Record<string, string> = {
  confirmed_issue: "确认问题",
  confirmed_clean: "确认无问题",
  misreport: "误报",
  missed_report: "漏报",
  needs_info: "暂时无法判断",
  approved: "认可结论（旧）",
};

export function humanReviewStatusLabel(value: string | null | undefined): string {
  if (!value) return "-";
  return HUMAN_REVIEW_STATUS_MAP[value] || value;
}

export const ISSUE_CODE_MAP: Record<string, string> = {
  empty_title: "标题为空",
  empty_steps: "步骤为空",
  empty_expected: "预期结果为空",
  wrong_type: "类型不符",
  missing_association: "缺少需求/测试点关联",
  no_association: "缺少需求/测试点关联",
  invalid_association: "关联对象无效",
  case_point_requirement_mismatch: "用例与测试点指向不同需求",
  vague_expected_result: "预期结果笼统",
  source_rule_conflict: "原文规则互相冲突",
  duplicate_candidate: "重复候选",
  metric_result_invalid: "评测指标返回异常，需复核",
  not_traceable: "无法追溯需求",
  // 需求/测试点/接口评测规则码（backend/app/evaluation/metrics.py，缺映射会直出英文码）
  no_evidence: "缺少证据引文",
  quote_not_in_source: "证据引文未在原文中出现",
  state_inconsistent: "状态与依据不一致",
  title_empty: "标题为空",
  title_or_description_empty: "标题或描述为空",
  priority_invalid: "优先级无效",
  vague_expected: "预期结果笼统",
  rule_refs_invalid: "规则关联无效",
  spec_missing: "缺少接口契约",
  // docs/plans/55：接口来源分层评测（契约/文档来源追溯）
  spec_invalid: "契约引用无效",
  no_document_ref: "契约未引用文档",
  document_missing: "契约来源文档已删除",
  no_requirement_by_source: "契约/fuzz 用例不适用业务需求关联",
  empty_method: "请求方法为空",
  empty_path: "请求路径为空",
  reference_missing: "缺少金标参考",
  // P1-04：金标对照（reference_match）差异码
  title_changed: "标题与金标不一致",
  title_rewritten: "标题措辞改写",
  preconditions_missing: "前置条件缺失",
  preconditions_added: "新增前置条件",
  steps_changed: "步骤业务对象漂移",
  steps_rewritten: "步骤措辞改写",
  steps_added: "新增步骤",
  steps_reordered: "步骤顺序变化",
  expected_extended: "预期结果范围扩大",
  expected_truncated: "预期结果被截断",
  expected_rewritten: "预期结果措辞改写",
  expected_changed: "预期结果与金标不一致",
  expected_missing_condition: "预期结果遗漏关键条件",
  rule_refs_missing: "规则关联缺失",
  method_changed: "请求方法与金标不一致",
  path_changed: "请求路径与金标不一致",
  path_rendered: "路径参数已渲染为具体值",
  path_params_missing: "路径参数缺失",
  path_param_value_changed: "路径参数值变化",
  query_params_missing: "查询参数缺失",
  query_param_value_changed: "查询参数值变化",
  query_params_added: "新增查询参数",
  headers_missing: "关键请求头缺失",
  header_value_changed: "请求头值变化",
  body_fields_missing: "请求体关键字段缺失",
  body_field_value_changed: "请求体字段值变化",
  body_fields_added: "请求体新增字段",
  assertions_missing: "金标断言缺失",
  assertion_conflict: "新增断言与金标冲突",
  assertions_added: "新增断言",
};

export function issueCodeLabel(value: string): string {
  if (ISSUE_CODE_MAP[value]) return ISSUE_CODE_MAP[value];
  // 形如 steps_changed:all:3 / assertions_missing:1 的带数量码 → 基础码映射 + 明细
  const base = value.split(":")[0];
  if (ISSUE_CODE_MAP[base]) {
    const detail = value.slice(base.length + 1);
    return detail ? `${ISSUE_CODE_MAP[base]}（${detail}）` : ISSUE_CODE_MAP[base];
  }
  return value;
}

/** 评测中心「抽样与回归」：缺陷回灌约束类型（后端 evaluation_regression.kind）。 */
export const REGRESSION_KIND_MAP: Record<string, string> = {
  must_include: "应包含",
  must_not: "不得包含",
  must_be_traceable: "须可追溯",
  must_be_testable: "须可测试",
  // docs/plans/55：金标对照型约束（复用 reference_match，不得偏离金标）
  match_golden: "金标对照（不得偏离金标）",
};

export function regressionKindLabel(value: string | null | undefined): string {
  if (!value) return "-";
  return REGRESSION_KIND_MAP[value] || value;
}

/** 回归约束状态：人工确认口径（draft→待确认 / confirmed→已确认 / dismissed→已忽略）。 */
export const REGRESSION_STATUS_MAP: Record<string, string> = {
  draft: "待确认",
  confirmed: "已确认",
  dismissed: "已忽略",
};

export function regressionStatusLabel(value: string | null | undefined): string {
  if (!value) return "-";
  return REGRESSION_STATUS_MAP[value] || value;
}

export function regressionStatusTagType(value: string): string {
  const map: Record<string, string> = { confirmed: "success", draft: "warning", dismissed: "info" };
  return map[value] || "info";
}

/** 回归约束最近一次命中检查结果。 */
export const REGRESSION_CHECK_STATUS_MAP: Record<string, string> = {
  pending: "待检查",
  incomplete: "覆盖不完整",
  passed: "通过",
  failed: "失败",
  skipped: "跳过",
};

export function regressionCheckStatusLabel(value: string | null | undefined): string {
  if (!value) return "-";
  return REGRESSION_CHECK_STATUS_MAP[value] || value;
}

export function regressionCheckStatusTagType(value: string): string {
  const map: Record<string, string> = { passed: "success", failed: "danger", skipped: "info", pending: "info", incomplete: "warning" };
  return map[value] || "info";
}

/** LLM 复核建议级别（后端 schema 约束 high|medium|low）。 */
export const JUDGE_SEVERITY_MAP: Record<string, string> = {
  high: "高",
  medium: "中",
  low: "低",
};

export function judgeSeverityLabel(value: string | null | undefined): string {
  if (!value) return "-";
  return JUDGE_SEVERITY_MAP[value] || value;
}

export const PROJECT_STATUS_MAP: Record<string, string> = {
  active: "正常",
  archived: "已归档",
};

export function projectStatusLabel(value: string): string {
  return PROJECT_STATUS_MAP[value] || value;
}

export const RULE_TYPE_MAP: Record<string, string> = {
  business: "业务",
  calculation: "计算",
  validation: "校验",
  field: "字段",
  state: "状态",
  state_transition: "状态流转",
  configuration: "配置",
  data: "数据",
  scope: "范围",
  permission: "权限",
  function_permission: "功能权限",
  interface: "接口",
  workflow: "流程",
  security: "安全",
  config: "配置",
  enumeration: "枚举",
  enum: "枚举",
  status: "状态",
  error_handling: "错误处理",
  error: "错误",
  performance: "性能",
  integration: "集成",
  compliance: "合规",
  approval: "审批",
  audit: "审计",
  authorization: "授权",
  authentication: "认证",
  monitoring: "监控",
  data_masking: "数据脱敏",
  data_consistency: "数据一致性",
  data_integrity: "数据完整性",
  idempotency: "幂等",
  timeout: "超时",
  retry: "重试",
  compensation: "补偿",
  notification: "通知",
  query: "查询",
  pagination: "分页",
  display: "展示",
  layout: "布局",
  selection: "选择",
  interaction: "交互",
  navigation: "导航",
  default: "默认",
  format: "格式",
  constraint: "约束",
  boundary: "边界",
  uniqueness: "唯一性",
  rounding: "取整",
  tax_rate: "税率",
  storage: "存储",
  encryption: "加密",
  key_management: "密钥管理",
  lifecycle: "生命周期",
  versioning: "版本",
  documentation: "文档",
  acceptance: "验收",
  test: "测试",
  relationship: "关系",
  generation: "生成",
  reuse: "复用",
  aggregation: "聚合",
  process: "处理",
  trigger: "触发",
  condition: "条件",
  exception: "异常",
  calculation_method: "计算方式",
  settlement: "结算",
  accounting: "核算",
  schedule: "排期",
  timing: "时机",
  reporting: "报表",
  alert: "告警",
  alerting: "告警",
  archiving: "归档",
  coverage: "覆盖",
  change_management: "变更管理",
  governance: "治理",
  technical: "技术",
  non_functional: "非功能",
  manual: "人工",
  system: "系统",
  review: "复核",
  signature: "签署",
  escalation: "升级",
  deadline: "时限",
  frequency: "频率",
  priority: "优先级",
  logging: "日志",
  consistency: "一致性",
  recovery: "恢复",
  failover: "故障转移",
  backup: "备份",
  migration: "迁移",
  feature_flag: "功能开关",
  concurrency: "并发",
  functional: "功能",
  ui: "界面",
  automation: "自动化",
  scope_exclusion: "范围排除",
  data_scope: "数据范围",
  parameter_range: "参数范围",
  parameter_default: "参数默认",
  metric: "指标",
  rounding_rule: "取整规则",
  acceptance_criteria: "验收标准",
  acceptance_criterion: "验收标准",
  field_permission: "字段权限",
  data_sensitive: "敏感数据",
  business_rule: "业务规则",
  sensitive_field: "敏感字段",
  document_structure: "文档结构",
  data_permission: "数据权限",
  operation: "操作",
  masking: "脱敏",
  eligibility_calculation: "资格计算",
  calculation_validation: "计算校验",
  state_entry: "状态入口",
  compatibility: "兼容性",
  statistics_scope: "统计范围",
  retry_policy: "重试策略",
  record: "记录",
  process_validation: "流程校验",
  permission_control: "权限控制",
  business_goal: "业务目标",
  stability: "稳定性",
  security_acceptance_criterion: "安全验收标准",
  security_acceptance: "安全验收",
  reference: "引用",
  conflict_resolution: "冲突处理",
  access_control: "访问控制",
  validation_trigger: "校验触发",
  update_timing: "更新时机",
  ui_display: "界面展示",
  testability: "可测试性",
  routing: "路由",
  rollback: "回滚",
  role_scope: "角色范围",
  retry_condition: "重试条件",
  retention: "保留",
  resource_release: "资源释放",
  release_gate: "发布门槛",
  refund: "退款",
  reference_relationship: "引用关系",
  recalculation: "重算",
  query_validation: "查询校验",
  permission_rule: "权限规则",
  payroll_deduction: "薪资扣款",
  measurement_rule: "度量规则",
  invalidate: "失效",
  input: "输入",
  goal: "目标",
  failure_handling: "失败处理",
  exception_validation: "异常校验",
  effective_date: "生效日期",
  documentation_structure: "文档结构",
  dependency: "依赖",
  data_versioning: "数据版本",
  data_update: "数据更新",
  data_structure: "数据结构",
  data_record: "数据记录",
  data_integration: "数据集成",
  data_governance_rule: "数据治理规则",
  data_field: "数据字段",
  data_dimension: "数据维度",
  data_classification: "数据分类",
  coverage_requirement: "覆盖要求",
  content_constraint: "内容约束",
  condition_type: "条件类型",
  condition_logic: "条件逻辑",
  concurrency_control: "并发控制",
  compatibility_acceptance: "兼容验收",
  calculation_scope: "计算范围",
  authorization_validation: "授权校验",
  audit_trail: "审计留痕",
  approval_flow: "审批流",
  approval_control: "审批控制",
  account_lockout: "账户锁定",
  acceptance_basis: "验收依据",
  user_interaction: "用户交互",
  transaction_matching: "交易匹配",
  timeout_configuration: "超时配置",
  timeout_auto_close: "超时自动关闭",
  testing_scope: "测试范围",
  status_handling: "状态处理",
  statement_parsing: "对账单解析",
  statement_download: "对账单下载",
  state_retention: "状态保留",
  state_extension: "状态扩展",
  stakeholder: "干系人",
  scope_inclusion: "范围包含",
  scope_boundary: "范围边界",
  scheduled_scan: "定时扫描",
  scenario: "场景",
  roadmap: "路线图",
  retry_exclusion: "重试排除",
  result_classification: "结果分类",
  response_structure: "响应结构",
  response_status: "响应状态",
  response_data: "响应数据",
  refund_timeline: "退款时间线",
  refund_sequence: "退款顺序",
  refund_reason: "退款原因",
  refund_limit_exemption: "退款限额豁免",
  refund_detail_note: "退款明细备注",
  reconciliation_scope: "对账范围",
  prohibition: "禁止",
  processing: "处理",
  payment_sequence: "支付顺序",
  payment_order_close: "支付单关闭",
  payment_confirmation: "支付确认",
  parameter_enumeration: "参数枚举",
  output_format: "输出格式",
  output_constraint: "输出约束",
  mode: "模式",
  matching_dimensions: "匹配维度",
  lower_bound: "下界",
  language_consistency: "语言一致性",
  input_output: "输入输出",
  functional_acceptance: "功能验收",
  finance_review_and_sla: "财务复核与SLA",
  fallback_refund_condition: "兜底退款条件",
  fact_consistency: "事实一致性",
  error_code_mapping: "错误码映射",
  environment_constraint: "环境约束",
  discrepancy_handling: "差异处理",
  degradation: "降级",
  data_usage: "数据使用",
  data_storage_constraint: "数据存储约束",
  data_metric: "数据指标",
  data_fields: "数据字段",
  cutoff_time: "截止时间",
  coupon_validity: "优惠券有效期",
  configuration_scope: "配置范围",
  configurable_parameter: "可配置参数",
  channel_prepay_close: "渠道预付关闭",
  business_purpose: "业务目的",
  auto_approval_condition: "自动审批条件",
  architecture: "架构",
  aggregation_dimension: "聚合维度",
  exception_handling: "异常处理",
  gate: "准入门槛",
};

export function ruleTypeLabel(value: string): string {
  if (!value) return "-";
  return RULE_TYPE_MAP[value] || value;
}

export const DOC_TYPE_MAP: Record<string, string> = {
  requirement: "需求文档",
  openapi: "接口文档(OpenAPI)",
  api_markdown: "接口文档(Word/Markdown)",
  markdown: "Markdown",
  text: "文本",
  pdf: "PDF",
  docx: "Word",
  doc: "Word",
  spreadsheet: "表格",
  image: "图片",
  db_schema: "数据库结构",
  html: "HTML 原型",
  html_zip: "HTML 原型包",
};

export function docTypeLabel(value: string): string {
  return DOC_TYPE_MAP[value] || value || "-";
}

/** 清理后端内部枚举/字段名，避免 reasoning_type=unknown 等直出到界面。 */
export function sanitizeUserText(value: string | null | undefined): string {
  if (!value) return "";
  let text = String(value);
  text = text.replace(/reasoning_type\s*=\s*unknown/gi, "依据不足");
  text = text.replace(/reasoning_type\s*=\s*inferred/gi, "AI 推断");
  text = text.replace(/reasoning_type\s*=\s*explicit/gi, "原文明确");
  text = text.replace(/reasoning_type\s*=\s*[a-z_]+/gi, "依据说明");
  text = text.replace(/insufficient_info/gi, "信息不足");
  text = text.replace(/point_unknown/gi, "测试点依据不足");
  return text.replace(/\s{2,}/g, " ").trim();
}

/** 澄清/质疑点“为什么质疑”的用户可读文案；兼容历史数据中的机器码。 */
export function clarificationReasonText(reason: string | null | undefined, kind?: string): string {
  const raw = (reason || "").trim();
  if (raw.startsWith("duplicate_of=")) {
    const target = raw.slice("duplicate_of=".length).trim();
    return target ? `与需求 #${target} 内容可能重复，可确认后合并` : "疑似与其他需求重复，可确认后合并";
  }
  if (!raw) return kind === "duplicate" ? "疑似与其他需求重复" : "需要人工确认";
  if (raw.includes("reasoning_type=unknown") || raw.includes("缺少需求证据")) {
    return "原文未给出明确依据，需人工补充确认";
  }
  const cleaned = sanitizeUserText(raw);
  return cleaned || (kind === "duplicate" ? "疑似与其他需求重复" : "需要人工确认");
}

/** Web 测试模块：动作枚举 → 用户可读文案（编辑器中 value 仍为枚举码，展示用中文）。 */
export const E2E_ACTION_MAP: Record<string, string> = {
  navigate: "打开页面",
  click: "点击",
  fill: "输入文本",
  select_option: "选择下拉项",
  wait_for: "等待元素出现",
  reload: "刷新页面",
  assert_visible: "验证：元素可见",
  assert_text: "验证：文本正确",
  assert_value: "验证：输入值正确",
  assert_count: "验证：数量正确",
  assert_url: "验证：网址正确",
  // T1.3（49 号 1a）表格/弹窗动作与最小交互集
  check: "勾选",
  uncheck: "取消勾选",
  check_table_row: "勾选表格行",
  click_table_row: "点击行内按钮",
  select_modal_row: "选择弹窗行",
  check_all_visible: "全选可见项",
  repeat: "循环执行（固定次数）",
  // T4a/T4b（47 号遗留）：反向断言 + 悬停
  assert_hidden: "验证：元素不可见",
  hover: "悬停",
};

export function e2eActionLabel(action: string): string {
  return E2E_ACTION_MAP[action] || action;
}

/** Web 测试模块：定位方式 → 用户可读文案（按推荐度排序）。 */
export const E2E_LOCATOR_MAP: Record<string, string> = {
  role: "按元素角色（推荐，如「按钮·保存」）",
  label: "按表单标签（如「项目名称」）",
  placeholder: "按输入框提示文字",
  text: "按页面文本",
  test_id: "按测试标识 test-id",
  css: "按 CSS 选择器（高级）",
  xpath: "按 XPath 表达式（高级，如 //button[@id='save']）",
};

export function e2eLocatorLabel(type: string): string {
  return E2E_LOCATOR_MAP[type] || type;
}

/** Web 测试模块：作用域（T1.2）与匹配策略 → 用户可读文案。 */
export const E2E_SCOPE_MAP: Record<string, string> = {
  modal: "弹窗内（先定位含标志文本的弹窗）",
  row: "表格行/列表行内（先定位含标志文本的行）",
  card: "卡片内（定位器直接指向卡片容器）",
  container: "指定容器内（定位器直接指向容器元素）",
};

export const E2E_MATCH_MAP: Record<string, string> = {
  unique: "唯一匹配（默认，匹配到多个会报错）",
  first: "第一个匹配",
  last: "最后一个匹配",
  nth: "第 N 个匹配（从 0 开始）",
};

export function e2eScopeLabel(type: string): string {
  return E2E_SCOPE_MAP[type] || type;
}

export function e2eMatchLabel(match: string): string {
  return E2E_MATCH_MAP[match] || match;
}

/** Web 测试模块：条件执行（T2.1）条件类型 → 用户可读文案。 */
export const E2E_WHEN_MAP: Record<string, string> = {
  visible: "元素可见时执行",
  not_visible: "元素不可见时执行（未出现也算）",
  exists: "元素存在时执行",
  count_gt: "匹配数量大于 N 时执行",
  count_eq: "匹配数量等于 N 时执行",
};

export function e2eWhenLabel(condition: string): string {
  return E2E_WHEN_MAP[condition] || condition;
}

/** Web 测试模块：执行模式（0035，一级执行策略 smoke/regression）。 */
export const E2E_MODE_MAP: Record<string, string> = {
  smoke: "冒烟（关键路径快速验证，不执行循环）",
  regression: "回归（完整业务流程验证，含循环）",
};

export function e2eModeLabel(mode: string): string {
  return E2E_MODE_MAP[mode] || mode;
}

/** Web 测试模块：执行状态 → 用户可读文案 + 颜色。 */
export const E2E_RUN_STATUS_MAP: Record<string, { label: string; type: string }> = {
  queued: { label: "排队中", type: "info" },
  preparing: { label: "准备浏览器", type: "info" },
  running: { label: "执行中", type: "primary" },
  passed: { label: "全部通过", type: "success" },
  failed: { label: "验证失败", type: "danger" },
  error: { label: "执行异常", type: "danger" },
  cancelled: { label: "已取消", type: "warning" },
  interrupted: { label: "已中断", type: "warning" },
};

export function e2eRunStatusLabel(status: string): string {
  return E2E_RUN_STATUS_MAP[status]?.label || status;
}

export function e2eRunStatusType(status: string): string {
  return E2E_RUN_STATUS_MAP[status]?.type || "info";
}

/** Web 测试模块：步骤执行状态 → 用户可读文案 + 颜色。 */
export const E2E_STEP_STATUS_MAP: Record<string, { label: string; type: string }> = {
  passed: { label: "通过", type: "success" },
  failed: { label: "失败", type: "danger" },
  error: { label: "异常", type: "danger" },
  not_executed: { label: "未执行", type: "info" },
  running: { label: "执行中", type: "primary" },
  pending: { label: "待执行", type: "info" },
  blocked: { label: "阻塞", type: "warning" },
  skipped: { label: "跳过", type: "info" },
  cancelled: { label: "已取消", type: "warning" },
};

export function e2eStepStatusLabel(status: string): string {
  return E2E_STEP_STATUS_MAP[status]?.label || "未知";
}

export function e2eStepStatusType(status: string): string {
  return E2E_STEP_STATUS_MAP[status]?.type || "info";
}
