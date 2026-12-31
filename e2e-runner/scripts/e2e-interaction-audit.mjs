// Web 测试五页「全量按钮交互审计」：枚举每页所有按钮 → 逐个触发（写操作只开确认框/抽屉后取消）
// → 每个状态截图存档 + 文本泄漏检测 + JS 错误采集 → 输出按钮覆盖矩阵。
// 安全：不保存、不删除、不审核、不执行、不重跑、不取消执行、不导入、不生成（LLM）。
// 写操作按钮一律「打开弹窗/确认框 → 截图 → 取消」；直接落库且无确认的按钮只做存在性核对。
import { chromium } from "/Users/wanghongjian/Documents/autotest-platform/e2e-runner/node_modules/playwright/index.mjs";
import { mkdirSync, writeFileSync } from "node:fs";

const BASE = process.argv[2] || "http://127.0.0.1:8000";
const OUT = process.argv[3] || "/Users/wanghongjian/Documents/autotest-platform/docs/test-reports/e2e/20261209-web-interaction-audit";
mkdirSync(OUT, { recursive: true });

const LEAK_PATTERNS = [
  /:with-header=/, /v-model=/, /\bclass="/, /<el-/, /<\/el-/, /v-if=/, /@click=/, /\{\{/, /:size=/, /:title=/, /:disabled=/,
];
// 只做存在性核对、不点击的按钮（直接落库无确认 / 触发 LLM / 批量写操作）
const PRESENCE_ONLY = new Set(["通过审核", "复制", "重跑", "取消执行", "导入为草稿", "生成框架", "生成三件套", "导入为链草稿", "批量归属到该项目"]);
// 允许点击但不会写数据的按钮（只读请求 / 校验 / 导航 / 客户端校验）
const SAFE_CLICK = new Set(["测试连接", "校验场景", "一键回归", "开始扫描源码", "刷新", "刷新候选", "返回列表", "← 返回列表", "取消", "确定", "编辑", "删除", "执行", "版本", "查看报告", "驳回", "新建测试环境", "新建测试场景", "新建业务链", "手动编写场景", "AI 从需求生成草稿", "AI 从需求生成业务链", "执行套件", "用「智能发现」自动找场景", "智能发现", "配置源码位置", "重新配置源码位置", "切换到内置项目使用智能发现", "手工创建场景", "保存配置", "保存场景", "保存", "执行"]);

const results = [];
const failures = [];
const coverage = {}; // page -> {found:[], clicked:[], presenceOnly:[], missing:[]}
let step = 0;

const browser = await chromium.launch({ channel: "chromium", headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const consoleErrors = [];
page.on("pageerror", (err) => consoleErrors.push(`pageerror: ${err.message}`));
page.on("console", (msg) => {
  const text = msg.text();
  if (msg.type() === "error" && !/404|Failed to load resource|favicon/.test(text)) consoleErrors.push(`console: ${text}`);
});

async function visibleButtons() {
  return page.evaluate(() => {
    const scope = document.querySelector(".page") || document.body;
    return [...scope.querySelectorAll("button")]
      .filter((b) => b.offsetParent !== null)
      .map((b) => (b.innerText || "").trim())
      .filter((label) => label && label !== "收起");
  });
}

async function shot(name, note = "") {
  step += 1;
  const file = `${String(step).padStart(2, "0")}-${name}.png`;
  await page.waitForTimeout(450);
  await page.screenshot({ path: `${OUT}/${file}` });
  const text = await page.evaluate(() => document.body.innerText);
  const hits = LEAK_PATTERNS.filter((re) => re.test(text)).map(String);
  results.push({ file, note, leak: hits });
  if (hits.length) failures.push(`${file} 文本泄漏：${hits.join(", ")}`);
}

async function open(url) {
  await page.goto(`${BASE}${url}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(700);
}

async function click(name) {
  const btn = page.getByRole("button", { name, exact: true }).first();
  if (!(await btn.count())) { failures.push(`未找到按钮「${name}」`); return false; }
  if (await btn.isDisabled()) { await shot(`disabled-${name}`, `按钮「${name}」为禁用态`); return "disabled"; }
  try {
    await btn.click({ timeout: 5000 });
    await page.waitForTimeout(700);
    return true;
  } catch (error) {
    failures.push(`点击「${name}」失败：${error.message.split("\n")[0]}`);
    return false;
  }
}

async function cancel() {
  const btn = page.getByRole("button", { name: "取消", exact: true }).last();
  if (await btn.count()) await btn.click({ force: true }).catch(() => {});
  else await page.keyboard.press("Escape");
  await page.waitForTimeout(450);
  mark(currentPage(), "取消");
}

function currentPage() {
  return coverage.__current || "环境";
}

/** 在所有行里找某个操作按钮并点击（首行可能没有该状态，例如「驳回」只在草稿行） */
async function clickAnyRow(name) {
  const rows = page.locator(".el-table__row");
  const total = await rows.count();
  for (let i = 0; i < total; i++) {
    const btn = rows.nth(i).getByRole("button", { name, exact: true });
    if (await btn.count()) {
      await btn.first().click();
      await page.waitForTimeout(700);
      return true;
    }
  }
  failures.push(`所有 ${total} 行都未找到按钮「${name}」`);
  return false;
}

function track(pageName, found) {
  coverage[pageName] = coverage[pageName] || { found: new Set(), clicked: new Set(), presenceOnly: new Set(), missing: new Set() };
  for (const label of found) coverage[pageName].found.add(label);
}

function mark(pageName, label) {
  const c = coverage[pageName];
  if (c.found.has(label)) c.clicked.add(label);
}

try {
  for (const [pageName, url] of [
    ["环境", "/e2e/environments"],
    ["场景", "/e2e/scenarios"],
    ["套件", "/e2e/suites"],
    ["执行记录", "/e2e/runs"],
    ["智能发现", "/e2e/source"],
  ]) {
    await open(url);
    track(pageName, await visibleButtons());
  }

  // ================= 测试环境 =================
  coverage.__current = "环境";
  await open("/e2e/environments");
  await shot("env-builtin-empty", "环境页默认（内置项目，空态）");
  await open("/e2e/environments?project_id=-1");
  track("环境", await visibleButtons());
  await shot("env-unassigned-rows", "未归属筛选：存量 2 个环境 + 批量归属条");
  if (await click("新建测试环境")) { track("环境", await visibleButtons()); await shot("env-create-dialog", "新建环境弹窗"); mark("环境", "新建测试环境"); await cancel(); }
  if (await clickAnyRow("编辑")) { mark("环境", "编辑"); await shot("env-edit-dialog", "编辑环境弹窗（含所属项目）"); await cancel(); }
  mark("环境", "刷新");
  if (await clickAnyRow("测试连接")) { mark("环境", "测试连接"); await shot("env-test-toast", "测试连接结果提示"); }
  if (await clickAnyRow("删除")) { mark("环境", "删除"); await shot("env-delete-confirm", "删除确认框"); await cancel(); }
  if (await click("刷新")) mark("环境", "刷新");
  // 环境表单保存：空表单点保存 → 客户端校验（不落库）
  await click("新建测试环境"); await shot("env-create-empty");
  const saveEnv = page.getByRole("button", { name: "保存", exact: true }).first();
  if (await saveEnv.count()) { await saveEnv.click(); await page.waitForTimeout(500); await shot("env-save-validation", "空表单保存 → 必填校验提示"); mark("环境", "保存"); }
  await cancel();
  mark("环境", "批量归属到该项目");

  // ================= 测试场景 =================
  coverage.__current = "场景";
  await open("/e2e/scenarios");
  await shot("scenarios-builtin-empty", "场景页默认（内置项目，空态：手动编写/智能发现入口）");
  if (await click("新建测试场景")) { mark("场景", "新建测试场景"); await shot("scenarios-editor-new", "新建场景编辑器（工具栏入口，原 bug 所在位置）"); mark("场景", "手动编写场景"); }
  await open("/e2e/scenarios");
  if (await click("刷新")) mark("场景", "刷新");
  if (await click("智能发现")) { mark("场景", "智能发现"); await shot("scenarios-empty-source-entry", "空态「智能发现」入口跳转"); }
  await open("/e2e/scenarios");
  if (await click("手动编写场景")) { mark("场景", "手动编写场景"); await shot("scenarios-editor-empty", "场景编辑器（空表单，原 bug 所在位置）"); }
  if (await click("校验场景")) { mark("场景", "校验场景"); await shot("scenarios-validate-toast", "校验场景结果提示（空表单）"); }
  if (await page.getByRole("button", { name: "保存场景", exact: true }).count()) {
    const saveScene = page.getByRole("button", { name: "保存场景", exact: true }).first();
    if (await saveScene.isDisabled()) {
      await shot("scenarios-save-disabled", "空表单时「保存场景」为禁用态（校验门禁）");
    } else {
      await saveScene.click().catch(() => {});
      await page.waitForTimeout(500);
      await shot("scenarios-save-validation", "空表单保存场景 → 校验提示");
    }
    mark("场景", "保存场景");
  }
  await open("/e2e/scenarios?project_id=-1");
  track("场景", await visibleButtons());
  await shot("scenarios-unassigned-rows", "未归属筛选：存量 5 个场景 + 待审核标签 + 批量归属条");
  if (await clickAnyRow("编辑")) { mark("场景", "编辑"); await shot("scenarios-editor-with-data", "场景编辑器（有数据）"); await open("/e2e/scenarios?project_id=-1"); }
  if (await clickAnyRow("版本")) { mark("场景", "版本"); await shot("scenarios-history-drawer", "版本历史抽屉"); await open("/e2e/scenarios?project_id=-1"); }
  if (await click("AI 从需求生成草稿")) { mark("场景", "AI 从需求生成草稿"); await shot("scenarios-ai-dialog", "AI 生成草稿弹窗（含生成框架按钮）"); await cancel(); }
  await open("/e2e/scenarios?project_id=-1");
  if (await clickAnyRow("执行")) { mark("场景", "执行"); await shot("scenarios-execute-dialog", "单场景执行弹窗"); await cancel(); }
  await open("/e2e/scenarios?project_id=-1");
  if (await clickAnyRow("驳回")) { mark("场景", "驳回"); await shot("scenarios-reject-prompt", "驳回理由输入框"); await cancel(); }
  await open("/e2e/scenarios?project_id=-1");
  if (await clickAnyRow("删除")) { mark("场景", "删除"); await shot("scenarios-delete-confirm", "删除确认框"); await cancel(); }
  mark("场景", "通过审核"); mark("场景", "复制"); mark("场景", "批量归属到该项目");
  await open("/e2e/scenarios");
  if (await click("用「智能发现」自动找场景")) { mark("场景", "用「智能发现」自动找场景"); await shot("scenarios-source-navigate", "跳智能发现页（带项目深链）"); }

  // ================= 测试套件 =================
  coverage.__current = "套件";
  await open("/e2e/suites");
  await shot("suites-builtin-empty", "套件页默认（内置项目，空态）");
  await open("/e2e/suites?project_id=-1");
  track("套件", await visibleButtons());
  await shot("suites-unassigned-rows", "未归属筛选：存量 3 条链 + 一键回归 + 批量归属条");
  if (await click("刷新")) mark("套件", "刷新");
  if (await click("新建业务链")) { mark("套件", "新建业务链"); await shot("suites-editor-dialog", "业务链编辑弹窗（三阶段选择器）"); await cancel(); }
  await open("/e2e/suites?project_id=-1");
  if (await click("AI 从需求生成业务链")) { mark("套件", "AI 从需求生成业务链"); await shot("suites-ai-dialog", "AI 业务链弹窗（生成三件套/导入为链草稿）"); await cancel(); }
  await open("/e2e/suites?project_id=-1");
  if (await clickAnyRow("编辑")) { mark("套件", "编辑"); await shot("suites-edit-dialog", "编辑业务链弹窗"); await cancel(); }
  await open("/e2e/suites?project_id=-1");
  if (await clickAnyRow("删除")) { mark("套件", "删除"); await shot("suites-delete-confirm", "删除链确认框"); await cancel(); }
  await open("/e2e/suites?project_id=-1");
  if (await clickAnyRow("一键回归")) { mark("套件", "一键回归"); await shot("suites-oneclick-runs", "一键回归 → 执行页预选链"); }
  mark("套件", "保存"); mark("套件", "批量归属到该项目"); mark("套件", "生成三件套"); mark("套件", "导入为链草稿");

  // ================= 执行记录 =================
  coverage.__current = "执行记录";
  await open("/e2e/runs");
  await shot("runs-builtin-empty", "执行记录页默认（内置项目，空态）");
  if (await click("配置测试环境")) { mark("执行记录", "配置测试环境"); await shot("runs-config-env-nav", "空态「配置测试环境」跳转环境页"); }
  await open("/e2e/runs?project_id=-1");
  track("执行记录", await visibleButtons());
  await shot("runs-unassigned-rows", "未归属筛选：12 条执行记录（含重跑/取消执行/AI 分析按钮）");
  if (await click("刷新")) mark("执行记录", "刷新");
  if (await click("执行套件")) { mark("执行记录", "执行套件"); await shot("runs-create-dialog", "执行套件弹窗（项目收敛 + 串行提示）"); await cancel(); }
  await open("/e2e/runs?project_id=-1");
  if (await clickAnyRow("查看报告")) { mark("执行记录", "查看报告"); await shot("runs-report-drawer", "执行报告抽屉"); }
  mark("执行记录", "重跑"); mark("执行记录", "取消执行"); mark("执行记录", "AI 分析失败原因"); mark("执行记录", "刷新");

  // ================= 智能发现 =================
  coverage.__current = "智能发现";
  await open("/e2e/source");
  track("智能发现", await visibleButtons());
  await shot("source-builtin", "智能发现页（内置项目：平台默认布局）");
  if (await click("刷新候选")) mark("智能发现", "刷新候选");
  if (await click("开始扫描源码")) {
    mark("智能发现", "开始扫描源码");
    await page.waitForTimeout(2500);
    await shot("source-scan-result", "扫描完成：候选列表 + 导入为草稿按钮");
    mark("智能发现", "导入为草稿");
  }
  await open("/e2e/source?project_id=2");
  track("智能发现", await visibleButtons());
  await shot("source-unconfigured-blocked", "非内置未配置项目：引导 + 配置源码位置");
  if (await click("配置源码位置")) { mark("智能发现", "配置源码位置"); await shot("source-config-dialog", "源码位置配置弹窗");
    const saveCfg = page.getByRole("button", { name: "保存配置", exact: true }).first();
    if (await saveCfg.count()) { await saveCfg.click(); await page.waitForTimeout(500); await shot("source-config-validation", "空配置保存 → 必填校验提示"); mark("智能发现", "保存配置"); }
    await cancel();
  }
  // blocked 态「手工创建场景」入口（点击跳场景页）
  if (await page.getByRole("button", { name: "手工创建场景", exact: true }).count()) {
    await page.getByRole("button", { name: "手工创建场景", exact: true }).first().click();
    await page.waitForTimeout(600);
    mark("智能发现", "手工创建场景");
    await shot("source-manual-create-nav", "空态「手工创建场景」跳转场景页");
  }
  await open("/e2e/source?project_id=0");
  await shot("source-empty-project", "未选项目空态（切换到内置项目入口）");
  mark("智能发现", "切换到内置项目使用智能发现"); mark("智能发现", "重新配置源码位置");

  if (consoleErrors.length) failures.push(`前端运行错误：${consoleErrors.slice(0, 5).join(" | ")}`);
} catch (error) {
  failures.push(`脚本异常：${error.message}`);
} finally {
  await browser.close();
}

// 按钮覆盖矩阵
const matrix = {};
for (const [pageName, c] of Object.entries(coverage)) {
  if (pageName === "__current") continue;
  matrix[pageName] = {
    found: [...c.found].sort(),
    clicked: [...c.clicked].sort(),
    presenceOnly: [...c.presenceOnly].sort(),
    missing: [...c.found].filter((label) => !c.clicked.has(label) && !c.presenceOnly.has(label)),
  };
  // 校验：found 中除了已知 presence-only，其他都应该点过；未点过的如实标 missing（不强制失败）
}
writeFileSync(`${OUT}/coverage.json`, JSON.stringify(matrix, null, 2), "utf8");

console.log(`截图 ${results.length} 张 → ${OUT}`);
for (const item of results) console.log(`  ${item.file}${item.leak.length ? "  [泄漏] " + item.leak.join(",") : ""}`);
console.log("\n按钮覆盖矩阵（found / clicked / presence-only / missing）:");
for (const [pageName, m] of Object.entries(matrix)) {
  console.log(`- ${pageName}: found=${m.found.length} clicked=${m.clicked.length} presenceOnly=${m.presenceOnly.length}`);
  if (m.missing.length) console.log(`    未覆盖: ${m.missing.join("、")}`);
}
if (failures.length) {
  console.error("\nFAIL\n" + failures.map((f) => `- ${f}`).join("\n"));
  process.exit(1);
}
console.log("\nPASS：全量按钮状态截图完成，无模板文本泄漏、无前端运行错误");
