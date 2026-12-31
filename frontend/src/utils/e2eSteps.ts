/** 测试步骤纯函数工具：摘要、完整性判定、缺失项提示。
 * 规则与后端 app/e2e/validation.py 镜像（不新增/不删除字段；仅前端可用性提示）。 */
import { e2eActionLabel, e2eLocatorLabel, e2eMatchLabel, e2eScopeLabel, e2eWhenLabel } from "./labels";
import { undefinedVariableIssues } from "./variables";

export interface E2ELocator {
  type: string;
  role?: string;
  name?: string;
  value?: string;
  exact?: boolean;
}

export interface E2EStepRow {
  action: string;
  url?: string;
  target?: E2ELocator;
  // T1.2（49 号 1a）：作用域与匹配策略（可选字段）
  scope?: { type: string; locator: E2ELocator };
  match?: string;
  index?: number;
  // T1.3（49 号 1a）：表格/弹窗动作的行标志与弹窗标志
  row?: E2ELocator;
  modal?: E2ELocator;
  // T2.1（49 号 1b）：条件执行（可选；条件目标缺省=步骤自身 target）
  when?: { condition: string; target?: E2ELocator; count?: number };
  // T2.2（49 号 1b）：固定次数循环（repeat 步骤专用字段）
  times?: number;
  steps?: E2EStepRow[];
  value?: string;
  expected?: string | number;
  exact?: boolean;
  state?: string;
  expectedCount?: number;
  extractAs?: string;
  _expanded?: boolean;
}

export const E2E_ACTIONS = [
  "navigate",
  "click",
  "fill",
  "select_option",
  "wait_for",
  "reload",
  "assert_visible",
  "assert_text",
  "assert_count",
  "assert_url",
  // T1.3（49 号 1a）：表格/弹窗动作与最小交互集
  "check",
  "uncheck",
  "check_table_row",
  "click_table_row",
  "select_modal_row",
  "check_all_visible",
  "repeat",
  // T4a/T4b（47 号遗留）：反向断言 + 悬停
  "assert_hidden",
  "hover",
  // 2026-12-10：断言输入框/下拉当前值
  "assert_value",
] as const;

export const E2E_LOCATOR_TYPES = ["role", "label", "placeholder", "text", "test_id", "css", "xpath"] as const;

// T1.2：作用域与匹配策略可选值（与后端 SCOPE_TYPES/MATCH_VALUES 镜像）
export const E2E_SCOPE_TYPES = ["modal", "row", "card", "container"] as const;
export const E2E_MATCH_VALUES = ["unique", "first", "last", "nth"] as const;

// T2.1：条件执行类型（与后端 WHEN_CONDITIONS 镜像）
export const E2E_WHEN_CONDITIONS = ["visible", "not_visible", "exists", "count_gt", "count_eq"] as const;

export const E2E_WAIT_STATE_MAP: Record<string, string> = {
  visible: "出现并可见",
  attached: "出现（含隐藏）",
  hidden: "从可见变为不可见",
  detached: "从页面移除",
};

/** 缺失项列表（空 = 配置完整）；与后端结构校验镜像。 */
function locatorIssues(loc: E2ELocator | undefined, prefix: string): string[] {
  const issues: string[] = [];
  const current = loc ?? { type: "", role: "", name: "", value: "" };
  if (!current.type) {
    issues.push(`${prefix}缺少定位方式`);
    return issues;
  }
  if (current.type === "role" && !(current.role ?? "").trim()) issues.push(`${prefix}缺少元素角色`);
  if (current.type === "test_id" && !(current.value ?? "").trim()) issues.push(`${prefix}缺少 test-id 值`);
  if (current.type !== "role" && current.type !== "test_id" && !(current.name ?? "").trim()) {
    issues.push(`${prefix}缺少名称/文案`);
  }
  return issues;
}

function validNumber(value: unknown, min = 0, max = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= min && value <= max;
}

export function stepFieldIssue(step: E2EStepRow) {
  if (step.action === "repeat" && !validNumber(step.times, 1, 20))
    return { field: "循环次数", message: "循环次数需为 1–20 的整数" };
  if (step.match === "nth" && !validNumber(step.index))
    return { field: "匹配序号", message: "匹配序号需为非负整数" };
  if (step.when && ["count_eq","count_gt"].includes(step.when.condition) && !validNumber(step.when.count))
    return { field: "条件数量", message: "条件数量需为非负整数" };
  if (step.action === "assert_count" && !validNumber(step.expectedCount))
    return { field: "预期数量", message: "预期数量需为非负整数" };
  const name = step.extractAs?.trim();
  if (name && !/^[A-Za-z_][A-Za-z0-9_]{0,31}$/.test(name))
    return { field: step.action === "assert_url" ? "提取网址到变量" : "提取为变量",
      message: "变量名须以英文字母或下划线开头，最多 32 个字母、数字或下划线" };
}

export function firstStepFieldIssue(steps: E2EStepRow[], cleanupSteps: E2EStepRow[]) {
  for (const cleanup of [false, true]) {
    const rows = cleanup ? cleanupSteps : steps;
    for (const [index, step] of rows.entries()) {
      const location = (cleanup ? "清理" : "主体") + "第 " + (index + 1) + " 步";
      if (cleanup && step.action === "repeat")
        return { field: "操作类型", message: "清理不支持循环，请改为逐步清理", location, cleanup, index, child: undefined };
      const issue = stepFieldIssue(step);
      if (issue) return { ...issue, location, cleanup, index, child: undefined };
      for (const [child, sub] of (step.steps ?? []).entries()) {
        const problem = stepFieldIssue(sub);
        if (problem) return { ...problem, location: location + " · 子步骤 " + (child + 1), cleanup, index, child };
      }
    }
  }
}

export function e2eStepIssues(step: E2EStepRow, availableVars?: Set<string>): string[] {
  const issues: string[] = [];
  // 变量未定义检查（只在编辑器上下文可用时启用；执行时由引擎 E2E_019 兜底）
  const varIssues = (text: unknown) => {
    if (!availableVars || typeof text !== "string") return;
    for (const issue of undefinedVariableIssues(text, availableVars)) {
      if (!issues.includes(issue)) issues.push(issue);
    }
  };
  if (!step.action) {
    return ["未选择操作类型"];
  }
  const field = stepFieldIssue(step);
  if (field) issues.push(field.message);
  if (step.action === "navigate") {
    if (!(step.url ?? "").trim()) issues.push("缺少页面路径");
    return issues;
  }
  if (step.action === "reload") return issues;
  if (step.action === "assert_url") {
    if (!String(step.expected ?? "").trim()) issues.push("缺少预期网址");
    return issues;
  }
  // T2.2：固定次数循环
  if (step.action === "repeat") {
    if (!step.steps || step.steps.length === 0) {
      issues.push("循环体至少需要一个子步骤");
    } else {
      const incomplete = step.steps.filter((sub) => e2eStepIssues(sub).length > 0).length;
      if (incomplete > 0) issues.push(`${incomplete} 个子步骤待完善`);
    }
    return issues;
  }
  // T1.3：表格/弹窗动作（字段语义与常规动作不同）
  if (step.action === "check_table_row" || step.action === "click_table_row") {
    issues.push(...locatorIssues(step.row, "行标志"));
    if (step.action === "click_table_row") {
      issues.push(...locatorIssues(step.target, "行内按钮"));
    } else if (step.target?.type) {
      issues.push(...locatorIssues(step.target, "行内勾选框"));
    }
    return issues;
  }
  if (step.action === "select_modal_row") {
    issues.push(...locatorIssues(step.target, "行标志"));
    if (step.modal?.type) issues.push(...locatorIssues(step.modal, "弹窗标志"));
    return issues;
  }
  if (step.action === "check_all_visible") {
    if (step.target?.type) issues.push(...locatorIssues(step.target, "勾选项"));
    if (step.scope?.type) {
      issues.push(...locatorIssues(step.scope.locator, "作用域"));
    }
    return issues;
  }
  const target: NonNullable<E2EStepRow["target"]> = step.target ?? { type: "", role: "", name: "", value: "" };
  if (!target.type) {
    issues.push("缺少定位方式");
    return issues;
  }
  if (target.type === "role" && !(target.role ?? "").trim()) issues.push("缺少元素角色");
  if (target.type === "test_id" && !(target.value ?? "").trim()) issues.push("缺少 test-id 值");
  if (target.type !== "role" && target.type !== "test_id" && !(target.name ?? "").trim()) {
    issues.push(target.type === "css" ? "缺少 CSS 选择器" : "缺少名称/文案");
  }
  if (step.action === "fill" || step.action === "select_option") {
    if (typeof step.value !== "string" || (step.action === "select_option" && !step.value.trim())) issues.push("缺少输入内容");
    varIssues(step.value);
  }
  if (step.action === "assert_text" && (typeof step.expected !== "string" || (step.exact !== true && !step.expected.trim()))) {
    issues.push("缺少预期文本");
  }
  if (step.action === "assert_text") varIssues(step.expected);
  if (step.action === "assert_value" && (typeof step.expected !== "string" || (step.exact === false && !step.expected.trim()))) {
    issues.push("缺少预期输入值");
  }
  if (step.action === "assert_value") varIssues(step.expected);
  // T1.2：作用域/匹配策略提示
  if (step.scope?.type) {
    if (!step.scope.locator?.type) {
      issues.push("作用域缺少定位方式");
    } else {
      const loc = step.scope.locator;
      if (loc.type === "role" && !(loc.role ?? "").trim()) issues.push("作用域缺少元素角色");
      if (loc.type === "test_id" && !(loc.value ?? "").trim()) issues.push("作用域缺少 test-id 值");
      if (loc.type !== "role" && loc.type !== "test_id" && !(loc.name ?? "").trim()) {
        issues.push("作用域缺少名称/文案");
      }
    }
  }
  // T2.1：条件执行提示
  if (step.when) {
    if (!step.when.condition) {
      issues.push("缺少条件类型");
    }
    if (step.when.target?.type) {
      issues.push(...locatorIssues(step.when.target, "条件目标"));
    }
  }
  return issues;
}

export function e2eStepComplete(step: E2EStepRow): boolean {
  return e2eStepIssues(step).length === 0;
}

/** 步骤摘要（卡片默认态展示的关键信息）。 */
function locatorAnchor(loc: E2ELocator | undefined): string {
  const current = loc ?? { type: "", role: "", name: "", value: "" };
  const anchor = current.type === "role" ? (current.role || "") : current.type === "test_id" ? (current.value || "") : (current.name || "");
  return anchor ? `「${anchor}」` : "";
}

/** 摘要展示用：把环境凭证变量翻译成人类可读文案（折叠态也能看懂值从哪来） */
function displayValue(value: string | undefined): string {
  if (!value) return "?";
  return value
    .replace(/\$\{auth_username\}/g, "环境凭证·登录账号")
    .replace(/\$\{auth_password\}/g, "环境凭证·登录密码");
}

export function e2eStepSummary(step: E2EStepRow): string {
  if (!step.action) return "未配置";
  if (step.action === "navigate") return step.url || "未设置路径";
  if (step.action === "reload") return "重新加载当前页面";
  if (step.action === "assert_url") return `应为 ${step.expected || "?"}`;
  if (step.action === "repeat") return `循环执行 ${step.times ?? "?"} 次 × ${step.steps?.length ?? 0} 个子步骤`;
  if (step.action === "check_table_row") return `勾选行${locatorAnchor(step.row)}的勾选框`;
  if (step.action === "click_table_row") return `点击行${locatorAnchor(step.row)}内${locatorAnchor(step.target)}`;
  if (step.action === "select_modal_row") {
    const modalHint = step.modal?.name || step.modal?.value ? `〔弹窗：${step.modal?.name || step.modal?.value}〕` : "";
    return `选择弹窗行${locatorAnchor(step.target)}${modalHint}`;
  }
  if (step.action === "check_all_visible") {
    const scopeHint = step.scope?.type ? `〔${e2eScopeLabel(step.scope.type).split("（")[0]}〕` : "";
    return `全选可见勾选项${scopeHint}`;
  }
  const target: NonNullable<E2EStepRow["target"]> = step.target ?? { type: "", role: "", name: "", value: "" };
  const locator = target.type ? e2eLocatorLabel(target.type) : "未选定位方式";
  const anchor = target.type === "role" ? (target.role || "") : target.type === "test_id" ? (target.value || "") : (target.name || "");
  const anchorText = anchor ? `「${anchor}」` : "";
  // T1.2：作用域/匹配策略提示（仅操作类动作展示）
  const scopeHint = step.scope?.type ? `〔${e2eScopeLabel(step.scope.type).split("（")[0]}〕` : "";
  const nth = validNumber(step.index) ? `第 ${step.index + 1} 个匹配，序号 ${step.index}` : "匹配序号待填写";
  const matchHint = step.match && step.match !== "unique"
    ? `〔${step.match === "nth" ? nth : e2eMatchLabel(step.match)}〕` : "";
  let condition = step.when?.condition && e2eWhenLabel(step.when.condition).split("时执行")[0];
  if (step.when && ["count_eq", "count_gt"].includes(step.when.condition)) {
    condition = validNumber(step.when.count) ? condition?.replace(" N", " " + step.when.count) : "条件数量待填写";
  }
  const whenHint = condition ? `〔条件 · ${condition}〕` : "";
  const expected = step.expected === "" ? "空字符串" : `「${displayValue(String(step.expected ?? ""))}」`;
  switch (step.action) {
    case "click":
      return `${whenHint}${scopeHint}${locator} ${anchorText}${matchHint}`.trim();
    case "fill":
      return `${whenHint}${step.value === "" ? "清空输入框" : "输入 " + displayValue(step.value)} → ${scopeHint}${locator} ${anchorText}${matchHint}`.trim();
    case "select_option":
      return `${whenHint}选择 ${displayValue(step.value)} → ${scopeHint}${locator} ${anchorText}${matchHint}`.trim();
    case "check":
      return `${whenHint}${scopeHint}勾选 ${locator} ${anchorText}${matchHint}`.trim();
    case "uncheck":
      return `${whenHint}${scopeHint}取消勾选 ${locator} ${anchorText}${matchHint}`.trim();
    case "wait_for": {
      const state = E2E_WAIT_STATE_MAP[step.state || "visible"] || "出现并可见";
      return `等待${anchorText} ${state}`;
    }
    case "assert_visible":
      return `验证可见：${locator} ${anchorText}`.trim();
    case "assert_hidden":
      return `验证不可见：${locator} ${anchorText}`.trim();
    case "hover":
      return `${whenHint}${scopeHint}悬停 ${locator} ${anchorText}${matchHint}`.trim();
    case "assert_text":
      return `验证文本${step.exact === true ? "等于" : "包含"}${expected} → ${locator} ${anchorText}`.trim();
    case "assert_value":
      return `验证输入值${step.exact === false ? "包含" : "等于"}${expected} → ${locator} ${anchorText}`.trim();
    case "assert_count":
      return `验证数量为 ${step.expectedCount ?? "?"} → ${locator} ${anchorText}`.trim();
    default:
      return e2eActionLabel(step.action);
  }
}

/** 新建步骤的默认结构（含展开状态辅助字段）。 */
export function makeE2EStep(action = "navigate"): E2EStepRow {
  return {
    action,
    url: "",
    target: { type: "role", role: "", name: "", value: "" },
    value: "",
    expected: "",
    expectedCount: 0,
    extractAs: "",
    state: "visible",
    _expanded: true,
  };
}

/** 反序列化（旧数据兼容）：补齐 target 默认结构与编辑器辅助字段；scope/match/row/modal 仅保留存量值。 */
function hydrateLocator(raw: unknown | undefined): E2ELocator | undefined {
  if (!raw) return undefined;
  const loc = raw as E2ELocator;
  if (!loc.type) return undefined;
  return { type: loc.type, role: loc.role, name: loc.name, value: loc.value, exact: loc.exact };
}

export function hydrateE2EStep(raw: unknown): E2EStepRow {
  const step = { ...((raw ?? {}) as E2EStepRow) };
  const name = (step as unknown as { extract?: { from: string; as: string } }).extract?.as;
  step.extractAs = typeof name === "string" ? name : "";
  const target: NonNullable<E2EStepRow["target"]> = step.target ?? { type: "", role: "", name: "", value: "" };
  const scope = step.scope?.type
    ? {
        type: step.scope.type,
        locator: {
          type: step.scope.locator?.type || "text",
          role: step.scope.locator?.role,
          name: step.scope.locator?.name,
          value: step.scope.locator?.value,
          exact: step.scope.locator?.exact,
        },
      }
    : undefined;
  return {
    ...step,
    // 未指定的勾选框由执行器决定。不得把“可选”补成缺少角色名的空定位器。
    target: hydrateLocator(target) ?? (["check_table_row", "check_all_visible"].includes(step.action)
      ? undefined : { type: "role" }),
    scope,
    match: step.match,
    index: validNumber(step.index) ? step.index : undefined,
    row: hydrateLocator(step.row) ?? (["check_table_row", "click_table_row"].includes(step.action) ? { type:"text" } : undefined),
    modal: hydrateLocator(step.modal),
    when: step.when?.condition
      ? { condition: step.when.condition, target: hydrateLocator(step.when.target),
          count: validNumber(step.when.count) ? step.when.count : undefined }
      : undefined,
    times: validNumber(step.times, 1, 20) ? step.times : undefined,
    steps: Array.isArray(step.steps) ? step.steps.map((sub) => hydrateE2EStep(sub)) : undefined,
    url: step.url ?? "",
    value: step.value ?? "",
    expected: step.expected ?? "",
    expectedCount: validNumber(step.expected) ? step.expected : undefined,
    state: step.state,
    _expanded: false,
  };
}
