/**
 * 阶段 1（49 号 1a/1b）编辑器新字段真浏览器走查（开发自检工具，不参与构建/不依赖测试库）。
 *
 * 覆盖：场景编辑器「建议执行模式」、步骤卡片「作用域/匹配策略/条件执行」、
 * 「循环执行（固定次数）」递归编辑区；执行记录页「执行套件」弹窗的「执行模式」选择。
 * 同时断言全程 0 个页面 JS 异常（pageErrors）。
 *
 * 用法（需先启动平台，默认走查沙箱 8100）：
 *   cd e2e-runner
 *   PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/editor-walkthrough-stage1.mjs
 *   ATP_UI_URL=http://127.0.0.1:8000 PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/editor-walkthrough-stage1.mjs
 *
 * 退出码：0 = 走查通过；1 = 检出问题（输出 JSON 报告）。
 */
import { runScenario } from "../src/runner.mjs";

const BASE = process.env.ATP_UI_URL || "http://127.0.0.1:8100";

const steps = [
  // ---- 场景编辑器 ----
  { action: "navigate", url: "/e2e/scenarios" },
  { action: "click", target: { type: "role", role: "button", name: "新建测试场景" } },
  { action: "assert_text", target: { type: "text", name: "建议执行模式" }, expected: "建议执行模式" },
  // 添加步骤（默认「打开页面」）
  { action: "click", target: { type: "role", role: "button", name: "添加步骤" } },
  { action: "assert_text", target: { type: "text", name: "操作类型" }, expected: "操作类型" },
  // 动作切到「点击」→ 出现 作用域 / 匹配策略 / 条件执行（T1.2/T2.1 表单区）
  // 注意：EP 新版 el-select 的 selection 内层元素对 Playwright 不可见，点击 .el-select 根节点开下拉
  { action: "click", target: { type: "css", name: ".step-body .el-select" }, match: "nth", index: 0 },
  { action: "click", target: { type: "role", role: "option", name: "点击", exact: true } },
  { action: "assert_text", target: { type: "text", name: "作用域（可选）" }, expected: "作用域（可选）" },
  { action: "assert_text", target: { type: "text", name: "匹配策略" }, expected: "匹配策略" },
  { action: "assert_text", target: { type: "text", name: "条件执行" }, expected: "条件执行" },
  // 动作切到「循环执行」→ 出现 循环次数 / 循环体 / 添加子步骤（T2.2 递归编辑区）
  { action: "click", target: { type: "css", name: ".step-body .el-select" }, match: "nth", index: 0 },
  { action: "click", target: { type: "role", role: "option", name: "循环执行（固定次数）", exact: true } },
  { action: "assert_text", target: { type: "text", name: "循环次数（1–20）" }, expected: "循环次数（1–20）" },
  { action: "assert_text", target: { type: "text", name: "循环体（子步骤，从上到下执行）" }, expected: "循环体（子步骤，从上到下执行）" },
  { action: "assert_text", target: { type: "role", role: "button", name: "添加子步骤" }, expected: "添加子步骤" },
  // 离开编辑器（丢弃未保存修改）
  { action: "click", target: { type: "role", role: "button", name: "返回列表" } },
  { action: "click", target: { type: "role", role: "button", name: "离开", exact: true } },
  // ---- 执行记录页：执行套件弹窗的模式选择（T2.3） ----
  { action: "navigate", url: "/e2e/runs" },
  { action: "click", target: { type: "role", role: "button", name: "执行套件" } },
  { action: "assert_text", target: { type: "text", name: "执行模式" }, expected: "执行模式" },
  { action: "click", target: { type: "role", role: "button", name: "取消", exact: true } },
];

const result = await runScenario(
  { name: "阶段1 编辑器走查", steps },
  {
    baseUrl: BASE,
    allowOrigins: [BASE],
    headless: true,
    timeoutMs: 15000,
    navigationTimeoutMs: 20000,
  },
);

const report = {
  base: BASE,
  status: result.status,
  pageErrors: (result.events.pageErrors || []).length,
  pageErrorSamples: (result.events.pageErrors || []).slice(0, 5),
  steps: result.steps.map((step) => ({
    index: step.index,
    action: step.action,
    status: step.status,
    skipReason: step.skipReason ?? "",
    errorCode: step.errorCode ?? "",
    errorMessage: (step.errorMessage ?? "").slice(0, 200),
  })),
};

console.log(JSON.stringify(report, null, 2));
const passed = result.status === "PASSED" && report.pageErrors === 0;
process.exit(passed ? 0 : 1);
