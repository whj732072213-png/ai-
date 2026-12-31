import { templateIssues } from "./templates.mjs";
import { MATCH_VALUES, SCOPE_ACTIONS, SCOPE_MATCH_ACTIONS, SCOPE_TYPES } from "./locator.mjs";

export const ACTIONS = new Set([
  "navigate",
  "click",
  "fill",
  "select_option",
  "reload",
  "wait_for",
  "assert_visible",
  "assert_text",
  "assert_count",
  "assert_url",
  // T4a/T4b（47 号遗留，2026-12-10）：反向断言 + 悬停
  "assert_hidden",
  "hover",
  // 2026-12-10：断言输入框/下拉当前值
  "assert_value",
  // T1.3（49 号 1a）：最小交互集 + 表格/弹窗专用动作
  "check",
  "uncheck",
  "check_table_row",
  "click_table_row",
  "select_modal_row",
  "check_all_visible",
  // T2.2（49 号 1b）：固定次数循环
  "repeat",
]);

// T2.2：循环次数系统上限（防止失控；schema 与执行端双端一致）
export const REPEAT_MAX_TIMES = 20;

// T1.3：无条件写操作动作（勾选/行内点击/弹窗选行无法确认只读语义 → 一律按写处理，门禁不放松）
export const ALWAYS_WRITE_ACTIONS = new Set([
  "check",
  "uncheck",
  "check_table_row",
  "click_table_row",
  "select_modal_row",
  "check_all_visible",
]);

// T2.1（49 号 1b）：条件执行 when（第一期五种条件，不支持任意表达式）
export const WHEN_CONDITIONS = new Set(["visible", "not_visible", "exists", "count_gt", "count_eq"]);

// 阶段一 T2（2026-12-11）：普通 action 未知字段必须拒绝（与 backend validation.py
// STEP_FIELDS_BASE/GLOBAL 双端一致）。scope/match/index/when/extract 属于全动作可出现的
// 可选字段——动作资格由下方专属校验负责（保留专属报错文案）；其余字段白名单化，
// 命中即报 E2E_016（含步骤序号与字段名），不得静默忽略。
const STEP_FIELDS_BASE = {
  navigate: ["url"],
  reload: [],
  assert_url: ["expected"],
  wait_for: ["target", "state"],
  assert_visible: ["target"],
  assert_hidden: ["target", "expected"], // expected 有专属报错（不接受 expected 字段）
  assert_text: ["target", "expected", "exact"], // exact：精确/包含切换
  assert_count: ["target", "expected"],
  assert_value: ["target", "expected", "exact"],
  click: ["target"],
  fill: ["target", "value"],
  select_option: ["target", "value"],
  check: ["target"],
  uncheck: ["target"],
  hover: ["target"],
  check_table_row: ["row", "target"],
  click_table_row: ["row", "target"],
  select_modal_row: ["target", "modal"],
  check_all_visible: ["target"],
};
const STEP_FIELDS_GLOBAL = ["action", "scope", "match", "index", "when", "extract"];

export const WAIT_STATES = new Set(["visible", "attached", "hidden", "detached"]);

export const LOCATOR_TYPES = new Set(["role", "label", "placeholder", "text", "test_id", "css", "xpath"]);

export class E2EError extends Error {
  constructor(code, message, details = {}) {
    super(message);
    this.name = "E2EError";
    this.code = code;
    this.details = details;
  }
}

function isNonEmptyString(value) {
  return typeof value === "string" && value.trim().length > 0;
}

/** 递归收集对象内全部字符串叶子（模板静态校验扫描范围）。 */
function collectStrings(value, acc = []) {
  if (typeof value === "string") acc.push(value);
  else if (Array.isArray(value)) value.forEach((item) => collectStrings(item, acc));
  else if (value && typeof value === "object") Object.values(value).forEach((item) => collectStrings(item, acc));
  return acc;
}

function validateLocator(target, stepIndex) {
  if (!target || typeof target !== "object" || Array.isArray(target)) {
    throw new E2EError("E2E_001", `第 ${stepIndex + 1} 步缺少定位器`);
  }
  if (!LOCATOR_TYPES.has(target.type)) {
    throw new E2EError("E2E_001", `第 ${stepIndex + 1} 步定位器类型不支持`, { type: target.type });
  }
  if (target.type === "role" && !isNonEmptyString(target.role)) {
    throw new E2EError("E2E_001", `第 ${stepIndex + 1} 步 role 定位器缺少 role`);
  }
  const valueKey = target.type === "role" ? "name" : target.type === "test_id" ? "value" : "name";
  if (target.type !== "role" && !isNonEmptyString(target[valueKey])) {
    throw new E2EError("E2E_001", `第 ${stepIndex + 1} 步定位器缺少 ${valueKey}`);
  }
  if (target.exact !== undefined && typeof target.exact !== "boolean") {
    throw new E2EError("E2E_001", `第 ${stepIndex + 1} 步定位器 exact 必须是布尔值`);
  }
}

export function validateScenario(scenario) {
  if (!scenario || typeof scenario !== "object" || Array.isArray(scenario)) {
    throw new E2EError("E2E_016", "场景必须是 JSON 对象");
  }
  if (!Array.isArray(scenario.steps) || scenario.steps.length === 0) {
    throw new E2EError("E2E_016", "场景必须包含至少一个步骤");
  }
  if (scenario.cleanup_steps !== undefined && !Array.isArray(scenario.cleanup_steps)) {
    throw new E2EError("E2E_016", "cleanup_steps 必须是数组");
  }

  scenario.steps.forEach((step, index) => {
    validateStep(step, index, "场景");
  });
  (scenario.cleanup_steps || []).forEach((step, index) => {
    validateStep(step, index, "清理");
    if (step.action === "repeat") {
      throw new E2EError("E2E_016", `清理第 ${index + 1} 步不支持循环，请改为逐步清理`);
    }
  });
  return scenario;
}

function validateStep(step, index, scope) {
  const label = `${scope}第 ${index + 1} 步`;
  if (!step || typeof step !== "object" || Array.isArray(step)) {
    throw new E2EError("E2E_016", `${label}必须是对象`);
  }
  if (!ACTIONS.has(step.action)) {
    throw new E2EError("E2E_016", `${label} action 不支持`, { action: step.action });
  }

  // 阶段一 T2（2026-12-11）：普通 action 未知字段拒绝（repeat 在自己分支单独校验，保留专属报错）
  if (step.action !== "repeat") {
    const allowed = new Set([...(STEP_FIELDS_BASE[step.action] ?? []), ...STEP_FIELDS_GLOBAL]);
    for (const key of Object.keys(step)) {
      if (!allowed.has(key)) {
        throw new E2EError("E2E_016", `${label} ${step.action} 不允许字段: ${key}`);
      }
    }
  }

  // T1.1 参数化数据模板：全部字符串字段静态校验（未知函数/非法参数在任务开始前失败，
  // 不等到执行中；变量引用只查语法，存在性由运行时 E2E_019 兜底）
  for (const text of collectStrings(step)) {
    for (const issue of templateIssues(text)) {
      throw new E2EError("E2E_016", `${label} ${issue}`);
    }
  }

  // T2.2 固定次数循环：repeat 步骤只允许 action/times/steps；子步骤递归校验（禁止嵌套）
  if (step.action === "repeat") {
    for (const key of Object.keys(step)) {
      if (!["action", "times", "steps"].includes(key)) {
        throw new E2EError("E2E_016", `${label} repeat 步骤不允许字段: ${key}`);
      }
    }
    if (!Number.isSafeInteger(step.times) || step.times < 1 || step.times > REPEAT_MAX_TIMES) {
      throw new E2EError("E2E_016", `${label} repeat 的 times 必须是 1..${REPEAT_MAX_TIMES} 的整数`);
    }
    if (!Array.isArray(step.steps) || step.steps.length === 0) {
      throw new E2EError("E2E_016", `${label} repeat 必须包含至少一个子步骤（steps）`);
    }
    step.steps.forEach((sub, subIndex) => {
      if (sub && sub.action === "repeat") {
        throw new E2EError("E2E_016", `${label} 子步骤不允许嵌套 repeat`);
      }
      validateStep(sub, subIndex, `${scope}第 ${index + 1} 步子步骤`);
    });
    return;
  }

  // T1.2 Scope 作用域 + Match 匹配策略（新字段全可选；scope 允许批量勾选动作，match 只允许常规操作）
  if (step.scope !== undefined) {
    if (!SCOPE_ACTIONS.has(step.action)) {
      throw new E2EError("E2E_016", `${label} scope 只支持 ${[...SCOPE_ACTIONS].join("/")} 动作`);
    }
    if (!step.scope || typeof step.scope !== "object" || Array.isArray(step.scope)) {
      throw new E2EError("E2E_016", `${label} scope 必须是对象`);
    }
    if (!SCOPE_TYPES.has(step.scope.type)) {
      throw new E2EError("E2E_016", `${label} scope.type 不支持`, { scopeType: step.scope.type });
    }
    validateLocator(step.scope.locator, index);
  }
  if (step.match !== undefined) {
    if (!SCOPE_MATCH_ACTIONS.has(step.action)) {
      throw new E2EError("E2E_016", `${label} match 只支持 ${[...SCOPE_MATCH_ACTIONS].join("/")} 动作`);
    }
    if (!MATCH_VALUES.has(step.match)) {
      throw new E2EError("E2E_016", `${label} match 不支持: ${step.match}（可选 ${[...MATCH_VALUES].join("/")}；all 仅限批量动作，本阶段不开放）`);
    }
    if (step.match === "nth" && (!Number.isSafeInteger(step.index) || step.index < 0)) {
      throw new E2EError("E2E_016", `${label} match=nth 必须提供 index（≥0 的整数）`);
    }
  }

  // T2.1 条件执行 when（可选；仅操作类动作；条件目标缺省=步骤自身 target）
  if (step.when !== undefined) {
    if (!SCOPE_MATCH_ACTIONS.has(step.action)) {
      throw new E2EError("E2E_016", `${label} when 只支持 ${[...SCOPE_MATCH_ACTIONS].join("/")} 动作`);
    }
    if (!step.when || typeof step.when !== "object" || Array.isArray(step.when)) {
      throw new E2EError("E2E_016", `${label} when 必须是对象`);
    }
    if (!WHEN_CONDITIONS.has(step.when.condition)) {
      throw new E2EError("E2E_016", `${label} when.condition 不支持`, { condition: step.when.condition });
    }
    if ((step.when.condition === "count_gt" || step.when.condition === "count_eq") &&
        (!Number.isSafeInteger(step.when.count) || step.when.count < 0)) {
      throw new E2EError("E2E_016", `${label} when.${step.when.condition} 必须提供 count（≥0 的整数）`);
    }
    if (step.when.target !== undefined) {
      validateLocator(step.when.target, index);
    }
  }

  if (step.action === "navigate") {
    if (!isNonEmptyString(step.url)) {
      throw new E2EError("E2E_016", `${label} navigate 缺少 url`);
    }
  } else if (step.action === "reload" || step.action === "assert_url") {
    /* 无定位器 */
  } else if (step.action === "check_table_row" || step.action === "click_table_row") {
    // T1.3：row = 行标志（必填）；target = 行内目标（check_table_row 可省略 → 默认行内 checkbox）
    validateLocator(step.row, index);
    if (step.action === "click_table_row") validateLocator(step.target, index);
    else if (step.target !== undefined) validateLocator(step.target, index);
  } else if (step.action === "select_modal_row") {
    // T1.3：target = 行标志（必填）；modal = 弹窗标志（可选，缺省=当前唯一弹窗）
    validateLocator(step.target, index);
    if (step.modal !== undefined) validateLocator(step.modal, index);
  } else if (step.action === "check_all_visible") {
    // T1.3：target = 项 checkbox 定位器（可选，缺省=页面内全部 checkbox）
    if (step.target !== undefined) validateLocator(step.target, index);
  } else {
    validateLocator(step.target, index);
  }

  if (step.action === "fill" && typeof step.value !== "string") {
    throw new E2EError("E2E_016", `${label} fill 的 value 必须是字符串`);
  }
  if (step.action === "select_option" && !isNonEmptyString(step.value)) {
    throw new E2EError("E2E_016", `${label} select_option 缺少 value`);
  }
  if (step.action === "assert_text" && (typeof step.expected !== "string" || (step.exact !== true && !step.expected.trim()))) {
    throw new E2EError("E2E_016", `${label} assert_text 缺少 expected`);
  }
  if (step.action === "assert_count" && (!Number.isSafeInteger(step.expected) || step.expected < 0)) {
    throw new E2EError("E2E_016", `${label} assert_count 的 expected 必须是非负整数`);
  }
  if (step.action === "assert_url" && !isNonEmptyString(step.expected)) {
    throw new E2EError("E2E_016", `${label} assert_url 缺少 expected`);
  }
  if (step.action === "assert_hidden" && step.expected !== undefined) {
    throw new E2EError("E2E_016", `${label} assert_hidden 不接受 expected 字段`);
  }
  if (step.action === "assert_value" && (typeof step.expected !== "string" || (step.exact === false && !step.expected.trim()))) {
    throw new E2EError("E2E_016", `${label} assert_value 缺少 expected`);
  }
  if (step.action === "wait_for" && step.state !== undefined && !WAIT_STATES.has(step.state)) {
    throw new E2EError("E2E_016", `${label} wait_for 的 state 不支持`, { state: step.state });
  }
  if (step.extract !== undefined) {
    // 阶段一 T2（2026-12-11）：assert_value 支持 extract.from=value（输入框/下拉当前值提取）
    const fromMap = { assert_text: "text", assert_url: "url", assert_count: "count", assert_value: "value" };
    const expected = fromMap[step.action];
    if (!expected || step.extract?.from !== expected) {
      throw new E2EError("E2E_016", `${label} extract 只允许挂在 ${step.action} 且 from=${expected}`);
    }
    if (typeof step.extract.as !== "string" || !/^[A-Za-z_][A-Za-z0-9_]{0,31}$/.test(step.extract.as)) {
      throw new E2EError("E2E_016", `${label} extract.as 必须是变量名（字母/下划线开头，≤32 字符）`);
    }
  }
}
