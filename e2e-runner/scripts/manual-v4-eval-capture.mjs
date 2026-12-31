/**
 * 用户手册 v4.0 · 第 11 章「AI 评测中心」33 张截图只读重拍（2026-12-15）
 *
 * 背景：v3.1 的 33 张评测截图取自 2026-12-14 演示项目「手册演示-评测中心-20261214」（项目 13），
 * 但该项目的演示 run/金标集/回归约束已在二跑清理后不存在（只剩 9 条自动检查）。当前沙箱仅
 * 项目 10「手册演示-评测中心-20261213」保留了完整演示数据（run 63–71 + 金标集 + 回归约束 + 抽样任务）。
 *
 * 本脚本只读：不创建/执行评测任务、不保存复核、不回灌、不建数据集、不建抽样任务、不改任何数据；
 * 仅切换页签/项目/筛选、打开已有报告与样本抽屉、展开下拉（内存态，不提交）。
 *
 * 运行（沙箱 8100 在线）：
 *   cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/manual-v4-eval-capture.mjs
 *
 * 产物：docs/assets/screenshots/v3/eval-manual/<编号>-<name>.png + notes.json + summary.json
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "../..");
const OUT = path.join(ROOT, "docs/assets/screenshots/v3/eval-manual");
const DEBUG = path.join(ROOT, ".tmp/manual-refresh/v4-eval");
const BASE = process.env.ATP_SANDBOX_URL || "http://127.0.0.1:8100";
// N0 夜间隔离保护：只读截图脚本也禁止指向正式平台端口 8000（仅 loopback 沙箱/临时端口）。
const { assertLoopbackNonProductionTarget: assertManualTarget } = await import("./lib/sandbox-guard.mjs");
try {
  assertManualTarget(BASE, { label: "manual-v4-eval-capture" });
} catch (error) {
  console.error(String(error?.message || error));
  process.exit(2);
}

const PROJECT = "手册演示-评测中心-20261213";
const PROJECT_EMPTY = "手册演示-评测中心-空-20261214";
const PROJECT_ID = 10;
const PROJECT_EMPTY_ID = 14;
const DOC_PRD_ID = 19;
const REQ_ID = 3934; // 匿名读者允许读取已发布（5 测试点 / 9 功能用例）

// 固定 33 张（编号 = 顺序）
const SHOT_ORDER = [
  "prep-requirements", "prep-testpoints", "prep-cases", "prep-api-points", "prep-api-cases",
  "eval-overview", "eval-tasks-list", "eval-create-dialog", "report-empty",
  "report-requirement", "report-testpoint", "report-functional", "report-judge-on",
  "sample-detail-judge", "report-api", "report-pending", "report-execution-failed",
  "report-metrics", "report-issue-tags", "report-calibration", "report-regression",
  "report-samples-filter", "sample-detail-failed", "sample-confirm-issue", "sample-review-saved",
  "dataset-list-empty", "dataset-create-dialog", "dataset-detail", "dataset-run-report",
  "sampling-plan", "sampling-run", "regressions-list", "overview-empty",
];

const RUN = {
  requirement: 64,
  testpoint: 65,
  functional: 66,
  judgeOn: 67,
  api: 76,
  pending: 69,
  failed: 63,
  golden: 70,
  sampling: 71,
};

fs.mkdirSync(OUT, { recursive: true });
fs.mkdirSync(DEBUG, { recursive: true });

const failures = [];
const records = [];
const notes = {};
let browser;

async function goto(page, pathname, settle = 700) {
  await page.goto(`${BASE}${pathname}`, { waitUntil: "domcontentloaded" });
  await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});
  await page.waitForTimeout(settle);
}

async function visibleTabs(page) {
  return page.locator(".el-tabs__item");
}

async function clickTab(page, label) {
  await page.locator(".el-tabs__item").filter({ hasText: label }).first().click();
  await page.waitForTimeout(700);
}

async function chooseOption(page, scope, selectIndex, optionText, { exact = true, first = false } = {}) {
  const select = scope.locator(".el-select").nth(selectIndex);
  await select.click();
  await page.waitForTimeout(350);
  const dropdown = page.locator(".el-select-dropdown:visible").last();
  if (first) {
    await dropdown.locator(".el-select-dropdown__item").first().click();
  } else {
    const option = exact
      ? dropdown.getByText(optionText, { exact: true }).first()
      : dropdown.getByText(optionText).first();
    await option.click();
  }
  await page.waitForTimeout(900);
}

/** 在评测任务页签选项目并等待表格；返回当前活动 pane。 */
async function openTasks(page, projectName = PROJECT) {
  await goto(page, "/evaluations", 900);
  await clickTab(page, "评测任务");
  const pane = page.locator(".el-tab-pane:visible").first();
  await chooseOption(page, pane, 0, projectName, { exact: true });
  await page.waitForTimeout(900);
  return pane;
}

/** 从任务列表打开某任务的报告（按任务名匹配；待执行任务从概览行打开）。 */
async function openRunReport(page, runName, { scrollTop = true } = {}) {
  await openTasks(page);
  const row = page.locator(".el-table__row:visible").filter({ hasText: runName }).first();
  await row.waitFor({ timeout: 20000 });
  await page.waitForTimeout(300);
  const btn = row.getByRole("button", { name: "查看报告" });
  if ((await btn.count()) === 0) {
    // 待执行任务没有「查看报告」按钮，改从概览页点击任务行打开（只读，不点「执行评测」）
    await openRunFromOverview(page, runName);
    return;
  }
  await btn.click();
  await page.locator(".report-summary").waitFor({ timeout: 20000 });
  await page.waitForTimeout(900);
  if (scrollTop) await scrollMainTop(page);
}

/** 从评测概览的“最近评测任务”表点击行打开报告（适用于待执行等任意状态）。 */
async function openRunFromOverview(page, runName) {
  await goto(page, "/evaluations", 1100);
  const pane = page.locator(".el-tab-pane:visible").first();
  await chooseOption(page, pane, 0, PROJECT, { exact: true });
  await page.waitForTimeout(900);
  const row = page.locator(".el-table__row:visible").filter({ hasText: runName }).first();
  await row.waitFor({ timeout: 20000 });
  await row.getByRole("button", { name: "查看" }).click();
  await page.locator(".report-summary").waitFor({ timeout: 20000 });
  await page.waitForTimeout(900);
  await scrollMainTop(page);
}

async function scrollMainTop(page) {
  await page.evaluate(() => {
    const main = document.querySelector("main") || document.scrollingElement;
    if (main) main.scrollTo({ top: 0 });
  });
  await page.waitForTimeout(300);
}

/** 把报告区块标题滚到视口顶部附近（main 容器滚动）。 */
async function scrollToSection(page, label, offset = 60) {
  await page.evaluate(
    ({ label, offset }) => {
      const nodes = [...document.querySelectorAll("h4, .section-title, .el-alert__title")];
      const target = nodes.find((n) => (n.innerText || "").trim() === label) || nodes.find((n) => (n.innerText || "").trim().includes(label));
      const main = document.querySelector("main") || document.scrollingElement;
      if (target && main) {
        const top = target.getBoundingClientRect().top + main.scrollTop - offset;
        main.scrollTo({ top: Math.max(0, top) });
      }
    },
    { label, offset },
  );
  await page.waitForTimeout(500);
}

/** 样本详情抽屉：先过滤失败再打开失败样本（filter=null 表示直接点第一行）。 */
async function openSampleDrawer(page, { filter = null, rowIndex = 0 } = {}) {
  if (filter) {
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, filter, { exact: true });
    await page.waitForTimeout(1100);
  }
  // 报告页有多个表格（指标明细 / 样本结果）；只挑带「详情」按钮的样本行
  const rows = page.locator(".el-table__row:visible").filter({ has: page.locator('button:has-text("详情")') });
  await rows.first().waitFor({ timeout: 15000 });
  const row = rows.nth(rowIndex);
  await row.scrollIntoViewIfNeeded();
  await row.getByRole("button", { name: "详情" }).click();
  await page.locator(".el-drawer:visible").waitFor({ timeout: 10000 });
  await page.waitForTimeout(900);
  return page.locator(".el-drawer:visible").last();
}

async function scrollDrawer(page, selector) {
  await page.evaluate((sel) => {
    const body = document.querySelector(".el-drawer__body") || document.querySelector(".el-drawer");
    const target = document.querySelector(sel);
    if (body && target) {
      const top = target.getBoundingClientRect().top - body.getBoundingClientRect().top + body.scrollTop - 12;
      body.scrollTo({ top: Math.max(0, top) });
    } else if (body) {
      body.scrollTo({ top: body.scrollHeight });
    }
  }, selector);
  await page.waitForTimeout(500);
}

/** 进入抽样复核（可选）页签：先选项目 10，再刷新抽样计划（避免切换项目后计划未刷新的空态）。 */
async function openSampling(page) {
  await openTasks(page);
  await clickTab(page, "抽样复核（可选）");
  await page.waitForTimeout(900);
  await page.getByRole("button", { name: "刷新计划" }).click();
  await page.waitForTimeout(1200);
}

async function capture(name, { width = 1500, height = 950 } = {}, fn) {
  const context = await browser.newContext({
    viewport: { width, height },
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    deviceScaleFactor: 1,
    colorScheme: "light",
  });
  const page = await context.newPage();
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  try {
    const meta = (await fn(page)) || {};
    await page.waitForTimeout(450);
    const num = SHOT_ORDER.indexOf(name) + 1;
    const file = `${String(num).padStart(2, "0")}-${name}.png`;
    const full = path.join(OUT, file);
    await page.screenshot({ path: full, fullPage: false });
    const size = fs.statSync(full).size;
    records.push({ file, width, height, bytes: size, pageErrors });
    if (meta.title) notes[file] = { file, ...meta };
    console.log(`OK   ${file}  ${width}x${height}  ${(size / 1024).toFixed(0)}KB${pageErrors.length ? `  pageErrors=${pageErrors.length}` : ""}`);
  } catch (error) {
    failures.push({ name, error: error.message });
    console.error(`FAIL ${name}: ${error.message.split("\n")[0]}`);
    try {
      await page.screenshot({ path: path.join(DEBUG, `${name}.failed.png`) });
    } catch {
      /* ignore */
    }
  } finally {
    await context.close();
  }
}

const shots = {
  "prep-requirements": async (page) => {
    await goto(page, `/requirements?project_id=${PROJECT_ID}&review_status=all&document_id=${DOC_PRD_ID}`, 1400);
    await page.locator(".el-table__row").first().waitFor({ timeout: 12000 });
    await page.waitForTimeout(900);
    return {
      title: "需求列表（科技周刊 SP1-SP12 需求分析产出）",
      desc: "AI 需求分析页按项目「手册演示-评测中心-20261213」+ 文档「directus-content-prd-v2.md」筛选，展示分析产出的 108 条需求。顶栏可切换项目、按文档筛选、按复核状态过滤；工具栏提供「AI 分析文档」「批量生成测试点」「批量通过/驳回」等入口。列表列为 ID、模块、需求标题、来源文档、可信度、复核、下游、优先级、操作；状态列展示已通过/草稿等审核状态。",
      state: "需求分析完成：108 条需求（已通过 28 条、草稿 80 条，待复核 0 条）；保留草稿用于演示审核状态差异。",
    };
  },
  "prep-testpoints": async (page) => {
    await goto(page, `/testpoints?project_id=${PROJECT_ID}&review_status=all&requirement_id=${REQ_ID}`, 1300);
    await page.locator(".el-table__row").first().waitFor({ timeout: 12000 });
    await page.waitForTimeout(900);
    return {
      title: "需求链测试点列表（按需求筛选）",
      desc: "测试点管理页用「按需求」筛选到需求「匿名读者允许读取已发布」，只显示该需求的需求链测试点：工具栏含「批量生成功能用例」「批量通过/驳回」「刷新」「抽样复核」；表格列为 ID、测试点、模块、类型、优先级、可信度、复核、来源、操作。类型列用彩色徽标区分正向/负向/业务/状态流转等类别，来源列标注「需求模板 / AI 补充」，复核列显示草稿/已通过。",
      state: "需求「匿名读者允许读取已发布」的测试点链（共 5 条）；项目内需求链测试点合计 190 条（需求模板 55 + AI 补充 135，已通过 188 / 草稿 2）。",
    };
  },
  "prep-cases": async (page) => {
    await goto(page, `/testcases?project_id=${PROJECT_ID}&status=all&case_type=functional`, 1300);
    await page.locator(".el-table__row").first().waitFor({ timeout: 12000 });
    await page.waitForTimeout(900);
    return {
      title: "功能用例列表（全部审核通过）",
      desc: "测试用例管理页按「功能用例」类型过滤，展示需求测试点生成的功能用例：工具栏含「导出 Excel（已通过）」「批量通过/驳回」「抽样复核」；列表列包含用例标题、用例类型、模块、优先级、可信度、复核、测试场景、版本、操作。复核列统一显示「已通过」徽标，版本列记录用例版本号。",
      state: "功能用例已生成并全部审核通过，共 55 条（已通过 55 条）。",
    };
  },
  "prep-api-points": async (page) => {
    await goto(page, `/testpoints?project_id=${PROJECT_ID}&review_status=all&source=schemathesis`, 1300);
    await page.locator(".el-table__row").first().waitFor({ timeout: 12000 });
    await page.waitForTimeout(900);
    return {
      title: "接口链测试点（来源筛选：接口模糊测试）",
      desc: "测试点管理页用「来源」筛选为「接口模糊测试」，展示由 Directus items 的 OpenAPI 契约生成的接口链测试点（与需求链测试点同表管理）：来源列显示「接口模糊测试」等契约类徽标（来源筛选还可切「规则推导 / AI 补充」），类型列显示正向/负向/鉴权/缺失等类别；「批量生成功能用例」「批量通过/驳回」等入口与需求链共用，分页器在底部（每页 20/50/100 可切）。",
      state: "项目内接口链测试点合计 1262 条（规则推导 32 / 接口模糊测试 1165 / AI 补充 65）；本图按来源筛选「接口模糊测试」查看。",
    };
  },
  "prep-api-cases": async (page) => {
    await goto(page, `/testcases?project_id=${PROJECT_ID}&status=all&case_type=api`, 1300);
    await page.locator(".el-table__row").first().waitFor({ timeout: 12000 });
    await page.waitForTimeout(900);
    return {
      title: "接口用例列表（Directus items 契约用例）",
      desc: "测试用例管理页按「接口用例」类型过滤，展示由 OpenAPI 契约生成的接口用例（请求方法/路径/断言由契约推导）：列表列包含用例标题、用例类型、模块、优先级、可信度、复核、测试场景、版本、操作；复核列显示「已通过」徽标。",
      state: "接口用例已生成并全部审核通过，共 1140 条。",
    };
  },
  "eval-overview": async (page) => {
    await goto(page, "/evaluations", 1100);
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, PROJECT, { exact: true });
    await page.waitForTimeout(1100);
    return {
      title: "评测概览（演示项目筛选 + 三张统计卡 + 最近任务表 + 说明卡）",
      desc: "评测概览页顶部是项目筛选与「刷新概览」按钮；三张统计卡分别显示累计评测任务、累计样本、最近任务状态。「最近评测任务」卡片列出该项目的任务表格（ID、任务名称、状态、样本数、进度、操作），每行可点击查看报告；底部「本版本评测说明」卡片说明评测口径。",
      state: "演示项目「手册演示-评测中心-20261213」：累计评测任务 39、累计样本 881；最近任务「197条接口链重验·三维口径（docs/plans/56）」已完成。",
    };
  },
  "eval-tasks-list": async (page) => {
    await openTasks(page);
    await page.waitForTimeout(400);
    return {
      title: "评测任务列表（状态徽标/分页/执行与查看报告按钮）",
      desc: "评测任务页签以表格列出演示项目的评测任务：列为 ID、任务名称、来源、状态、样本数、失败、进度、创建时间、操作。状态列用彩色徽标区分待执行/执行中/已完成/失败；「模拟中断评测（手册演示）」行显示「失败」徽标（僵尸恢复机制把中断任务翻转为失败，并提供「查看报告」入口）。待执行任务行显示「执行评测」按钮；底部为分页器，右上角「创建评测任务」按钮打开创建弹窗。",
      state: "演示项目共 39 条评测任务；最近任务为 run 76（197 条接口链三维口径重验，已完成）。",
    };
  },
  "eval-create-dialog": async (page) => {
    await openTasks(page);
    await page.getByRole("button", { name: "创建评测任务" }).first().click();
    const dialog = page.locator(".el-dialog:visible").last();
    await dialog.waitFor({ timeout: 6000 });
    await page.waitForTimeout(700);
    // 切到「手动选择用例」来源（单选），展示用例多选与全部指标开关（仅内存态，不提交）
    await dialog.getByText("手动选择用例", { exact: true }).click();
    await page.waitForTimeout(800);
    // 打开用例多选下拉并勾选两条用例，展示多选交互（不提交）
    const caseSelect = dialog.locator(".el-select").last();
    await caseSelect.click();
    await page.waitForTimeout(500);
    const dropdown = page.locator(".el-select-dropdown:visible").last();
    const opts = dropdown.locator(".el-select-dropdown__item");
    if ((await opts.count()) > 1) {
      await opts.nth(0).click();
      await page.waitForTimeout(400);
    }
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);
    return {
      title: "创建评测任务弹窗（全部字段）",
      desc: "「创建评测任务」弹窗包含完整字段：项目、评测对象（功能用例/接口用例/需求分析/需求测试点）、评测来源（生成批次/按需求/手动选择用例/金标数据集）、评测指标（结构完整性、需求/测试点关联、预期结果可验证、重复用例、需求追溯）、LLM 评审（功能/接口用例；开启后结论仅作复核建议、需真实 LLM）、样本上限（默认 200，超出截断并如实展示）、任务名称（留空自动生成）。底部说明规则评测不调用大模型、评测只读不修改正式用例；按钮为取消/创建并执行/仅创建。",
      state: "弹窗已打开并切到「手动选择用例」来源（展示用例多选与全部指标开关），尚未提交。",
    };
  },
  "report-empty": async (page) => {
    await goto(page, "/evaluations", 1100);
    await clickTab(page, "评测报告");
    await page.waitForTimeout(700);
    return {
      title: "评测报告页签空态",
      desc: "尚未打开任何评测报告时，评测报告页签显示空态：提示文案「还没有打开评测报告：在「评测任务」页签点击已完成任务的「查看报告」，即可查看该任务的指标明细、问题分布与样本结果」，并提供两个入口按钮：「去评测任务」跳回任务列表；「打开最近一次已完成报告」一键打开当前项目最近一份已完成报告。",
      state: "刚进入评测中心、未点击任何「查看报告」时的初始空态。",
    };
  },
  "report-requirement": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    return {
      title: "需求分析评测报告（按文档，覆盖 SP1-SP12）",
      desc: "需求分析评测报告页头显示任务名与状态徽标，摘要区显示：评测对象（需求分析）、评测来源（按文档）、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态（样本的人工审核状态构成）、创建时间。「质量结论」横幅给出唯一结论（发现问题样本/未发现问题样本等，发现问题时附主要失败原因 TOP 问题码及数量）；下方依次为指标明细（分子/分母/口径）、问题分布、评审器校准、回归约束、样本结果五个区块，样本标题列为需求标题。",
      state: "按文档（directus-content-prd-v2.md）评测全部需求链：SP1-SP12 提取的 108 条需求进入评测；通过 107、失败 1、待复核 0、跳过 0；失败原因为「状态与依据不一致」×1；对象状态为已通过 28 / 草稿 80。",
    };
  },
  "report-testpoint": async (page) => {
    await openRunReport(page, "手册演示-需求测试点评测");
    return {
      title: "需求测试点评测报告（按需求）",
      desc: "需求测试点评测报告结构与需求评测一致：页头任务名+状态，摘要区（评测对象=需求测试点、评测来源=按需求、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态、创建时间），质量结论横幅，以及指标明细、问题分布、评审器校准、回归约束、样本结果区块；样本标题列为测试点标题。",
      state: "按需求「匿名读者允许读取已发布」评测其测试点链（5 条）：通过 5、失败 0、待复核 0、跳过 0；质量结论「未发现问题样本」。",
    };
  },
  "report-functional": async (page) => {
    await openRunReport(page, "手册演示-功能用例评测");
    return {
      title: "功能用例评测报告（按需求，规则指标）",
      desc: "功能用例评测报告页头含任务名+状态，摘要区显示评测对象（功能用例）、评测来源（按需求）、匹配候选、实际评测、通过/失败/待复核/跳过、评测对象状态与创建时间；质量结论横幅按样本构成给出唯一结论；指标明细表逐行给出结构完整率、需求/测试点关联率、预期结果可验证性、需求追溯率、重复用例率的分子/分母与结果；下方为问题分布标签、评审器校准说明、回归约束统计与样本结果表（ID/用例标题/结果/问题/复核/操作）。",
      state: "按需求「匿名读者允许读取已发布」评测其功能用例（9 条，规则评测，不调用 LLM）：通过 9、失败 0；质量结论「未发现问题样本」。",
    };
  },
  "report-judge-on": async (page) => {
    await openRunReport(page, "手册演示-功能用例评测（LLM评审）");
    await scrollToSection(page, "评审器校准");
    return {
      title: "开启 LLM 评审的功能用例评测报告",
      desc: "开启 LLM 评审后的报告与规则评测报告同构，但「评审器校准」区块展示校准状态说明：校准只统计校准池内可与评审结论对照的样本；当前项目已积累人工复核但可比对照不足 20 条，提示「尚未达到校准验证条件（需 ≥20 条人机对照）；LLM 评审结论仅作筛查线索，不进入质量结论」——未通过人机对照验证绝不显示「已校准」。如部分样本 LLM 评审不可用，还会出现降级警示条（LLM 评审未完成，本报告仅含规则检查结论）。",
      state: "LLM 评审开启：9 条功能用例均通过规则检查，样本附带 LLM 复核建议（仅作线索，不自动批准）；报告「评审器校准」为未校准文案。",
    };
  },
  "sample-detail-judge": async (page) => {
    await openRunReport(page, "手册演示-功能用例评测（LLM评审）");
    const drawer = await openSampleDrawer(page, { rowIndex: 0 });
    await scrollDrawer(page, ".section-title");
    await page.evaluate(() => {
      const body = document.querySelector(".el-drawer__body");
      if (!body) return;
      const titles = [...body.querySelectorAll(".section-title")];
      const target = titles.find((n) => (n.innerText || "").includes("LLM 复核建议"));
      if (target) body.scrollTo({ top: Math.max(0, target.offsetTop - 12) });
    });
    await page.waitForTimeout(600);
    return {
      title: "样本详情抽屉：LLM 复核建议区块",
      desc: "样本详情抽屉展示该用例快照（步骤、预期结果）、规则结果表（指标/结果/问题）、「LLM 复核建议（不自动批准，仅供人工参考）」区块——LLM 发现的问题以表格列出级别、问题、原文依据（逐字引用）；校准状态以报告「评审器校准」区块为准。底部为人工复核区（确认问题/误报/漏报/暂时无法判断四选一 + 备注 + 实际耗时 + 保存复核）。",
      state: "样本「匿名读者读取已发布操作按权限矩阵被允许」携带 LLM 复核建议（评审器未校准，建议仅作筛查线索）。",
    };
  },
  "report-api": async (page) => {
    await openRunReport(page, "197条接口链重验");
    return {
      title: "接口用例评测报告（三维来源追溯 + 不适用/跳过口径）",
      desc: "接口用例评测报告：摘要区显示评测对象（接口用例）、评测来源、匹配候选 197、实际评测 197、通过/失败/待复核/跳过 120/77/0/0、评测对象状态与创建时间；质量结论横幅附主要失败原因。指标明细含需求/测试点关联率、接口契约一致率、请求完整率与拆开的三维来源追溯（契约来源追溯、文档来源追溯、业务需求关联，可分别启停）；业务需求关联对无需求关联的契约/模糊测试用例显示「不适用 130（契约/fuzz 用例不适用业务需求关联×130，不判失败）」，分母仅 67；契约一致率与文档来源追溯对缺失契约的 2 条样本显示「跳过 2（缺少接口契约×2）」，不进分母、不判失败。",
      state: "197 条接口用例全量评测（未触发上限截断）：通过 120、失败 77；业务需求关联不适用 130、分母 67，问题分布只统计可执行问题码（not_traceable×67 等）。",
    };
  },
  "report-pending": async (page) => {
    await openRunReport(page, "手册演示-待执行任务");
    return {
      title: "待执行任务的评测报告（质量结论：评测尚未执行）",
      desc: "打开仅创建未执行的任务报告：页头状态为「待执行」徽标，摘要区显示评测对象/来源/匹配候选等字段；「质量结论」横幅显示「质量结论：评测尚未执行」，说明文案为「任务已创建但尚未执行，没有可下的质量结论。」——平台不会把未执行的任务伪装成通过。",
      state: "任务「手册演示-待执行任务」仅创建未执行（status=pending），质量结论 code=pending。",
    };
  },
  "report-execution-failed": async (page) => {
    await openRunReport(page, "模拟中断评测（手册演示）");
    return {
      title: "执行失败任务的评测报告（质量结论：评测执行失败）",
      desc: "打开「模拟中断评测（手册演示）」的报告：页头状态为「失败」徽标；「质量结论」横幅为红色错误样式，标题「质量结论：评测执行失败」，文案说明任务执行失败原因（评测超时或进程中断），并明示「执行失败不等于质量良好，请修复后重跑。」——执行状态与质量结论严格区分，失败任务不会被呈现为通过。",
      state: "僵尸恢复把中断任务翻转为 failed（error=评测超时或进程中断），质量结论 code=execution_failed。",
    };
  },
  "report-metrics": async (page) => {
    await openRunReport(page, "手册演示-金标数据集评测");
    await scrollToSection(page, "指标明细（分子/分母/口径）");
    return {
      title: "指标明细（分子/分母/口径）",
      desc: "指标明细区块以表格逐行列出本任务启用的指标：指标、通过/命中（分子）、参与样本（分母）、结果（百分比或明确通过/可疑/失败明细）。金标评测启用结构完整率、关联率、预期结果可验证性、重复用例率、需求追溯率与金标对照一致率；每项给出分子/分母与口径，不虚报。",
      state: "金标数据集评测（55 条样本）的指标明细：金标对照一致率 54/55 = 98.2%，其余指标 55/55。",
    };
  },
  "report-issue-tags": async (page) => {
    await openRunReport(page, "197条接口链重验");
    await scrollToSection(page, "问题分布");
    return {
      title: "问题分布标签",
      desc: "问题分布区块用橙色小标签列出本任务命中的问题码与数量：每个标签=问题类型+计数（如「无法追溯需求 67」「路径参数 {collection} 未提供 14」）；无问题样本时显示「无问题样本」空态。标签与样本结果表的问题列一一对应，便于快速定位。",
      state: "197 条接口用例评测的问题分布：not_traceable×67、路径参数 {collection} 未提供×14、路径参数 {id} 未提供×13、期望状态码 200 未在接口契约 responses 中声明×11 等。",
    };
  },
  "report-calibration": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    await scrollToSection(page, "评审器校准");
    return {
      title: "评审器校准栏（未达到校准验证条件）",
      desc: "评审器校准区块为一条警示横幅：人机对照须来自校准池内可与评审结论对照的样本；当前项目已积累人工复核，但可比对照不足 20 条，显示「已积累 2 条人工复核（校准池内 1 条，其中 1 条可与评审结论对照，LLM 不可用 0 条，未入池/不可映射 1 条），尚未达到校准验证条件（需 ≥20 条人机对照）；LLM 评审结论仅作筛查线索，不进入质量结论」——未通过人机对照验证绝不显示「已校准」，LLM 结论永不自动批准。",
      state: "评审器未校准（已积累 2 条人工复核、可比对照 1 条，未达 ≥20 条门槛），LLM 建议仅作筛查线索。",
    };
  },
  "report-regression": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    await scrollToSection(page, "回归约束");
    return {
      title: "回归约束统计",
      desc: "回归约束区块以紧凑统计网格展示当前项目回归约束的状态分布：总数、已确认、待确认、已忽略四项数字。约束来源于缺陷回灌（确认问题后顺手保存的短约束），统计范围包含所有链路与类型；本区块让每个报告都能看到回灌治理现状。",
      state: "回归约束统计：总数 1 / 已确认 1 / 待确认 0 / 已忽略 0（对应演示回归约束「功能用例的预期结果不得改成与金标无关的内容」已确认）。",
    };
  },
  "report-samples-filter": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    await scrollToSection(page, "样本结果");
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, "失败", { exact: true });
    await page.waitForTimeout(900);
    await page.evaluate(() => {
      const main = document.querySelector("main") || document.scrollingElement;
      if (main) main.scrollBy(0, -120);
    });
    await page.waitForTimeout(400);
    return {
      title: "样本结果表 + 状态筛选下拉",
      desc: "样本结果区块：工具栏含「结果状态」筛选下拉（通过/待复核/失败/跳过）与「刷新」按钮；表格列为 ID、需求标题、结果（彩色徽标）、问题、复核、操作（详情）。展开的筛选下拉显示四个可选状态，便于在大样本报告中定位失败/待复核样本。",
      state: "样本结果筛选为「失败」：108 条需求中仅 1 条失败（ID 579，「故事主线（12 个故事点）章节缺少可抽取的需求内容」，问题=状态与依据不一致）。",
    };
  },
  "sample-detail-failed": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    const drawer = await openSampleDrawer(page, { filter: "失败", rowIndex: 0 });
    await scrollDrawer(page, ".sample-detail");
    await page.waitForTimeout(400);
    return {
      title: "失败样本详情抽屉（规则结果 + 复核四选一 + 备注 + 耗时 + 保存）",
      desc: "失败样本详情抽屉：顶部快照显示需求描述/原文证据等字段；「规则结果」表逐项列出指标结果（状态一致率=失败，问题=状态与依据不一致）；「人工复核（问题处理：仅记录评测结论，不改正式资产）」区块提供四选一单选（确认问题（可复现、值得防止）/误报（不存在该问题）/漏报（评测未发现的真实问题）/暂时无法判断）、备注文本框（原因与来源）、实际耗时（分钟，可选，用于统计复核成本）与「保存复核」按钮。",
      state: "失败样本（需求「故事主线（12 个故事点）章节缺少可抽取的需求内容」）为失败状态：state_consistency 检出 state_inconsistent。",
    };
  },
  "sample-confirm-issue": async (page) => {
    await openRunReport(page, "手册演示-需求分析评测");
    const drawer = await openSampleDrawer(page, { filter: "失败", rowIndex: 0 });
    await drawer.getByText("确认问题（可复现、值得防止）", { exact: false }).first().click();
    await page.waitForTimeout(500);
    await page.evaluate(() => {
      const body = document.querySelector(".el-drawer__body");
      if (!body) return;
      const titles = [...body.querySelectorAll(".section-title")];
      const target = titles.find((n) => (n.innerText || "").includes("加入回归规则"));
      if (target) body.scrollTo({ top: Math.max(0, target.offsetTop - 150) });
    });
    await page.waitForTimeout(400);
    // 展开链路下拉，展示四个链路选项（不选择、不提交）
    const chainSelect = page.locator(".el-drawer:visible .el-select").first();
    await chainSelect.click();
    await page.waitForTimeout(400);
    return {
      title: "选择「确认问题」后出现回灌表单",
      desc: "选中「确认问题（可复现、值得防止）」后，抽屉底部出现「加入回归规则（顺手保存，防止同类问题再次发生）」区块：链路下拉有四条——需求链/测试点链/功能用例链/接口用例链（当前样本来自需求链，默认选中需求链，展开可见全部四条）；类型下拉——应包含/不得包含/须可追溯/须可测试/金标对照（不得偏离金标）；另配短约束输入框与「回灌为回归约束」按钮。回灌是顺手保存、不是必须完成的审核表：只有确认“可复现、值得防止”的问题才需要回灌。",
      state: "复核结论=确认问题，回灌表单已出现；链路下拉展开（仅内存态，未保存、未回灌）。",
    };
  },
  "sample-review-saved": async (page) => {
    await openRunReport(page, "手册演示-金标数据集评测");
    await scrollToSection(page, "样本结果");
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, "失败", { exact: true });
    await page.waitForTimeout(900);
    await page.evaluate(() => {
      const main = document.querySelector("main") || document.scrollingElement;
      if (main) main.scrollBy(0, -80);
    });
    await page.waitForTimeout(400);
    return {
      title: "保存复核后：列表回显「确认问题」",
      desc: "保存复核（结论=确认问题 + 备注）并点「回灌为回归约束」，回到报告页刷新样本表：该漂移样本的「复核」列回显「确认问题」；操作过程中系统已分别提示「复核已保存」「已回灌为回归约束」——复核结论仅记录在评测层，不改动正式用例资产，回灌约束进入回归约束列表。",
      state: "金标漂移样本（ID 951，「权限矩阵中匿名读者读取已归档权限显示为禁止」）复核已保存为「确认问题」，备注：预期结果被改成与业务无关内容（金标漂移），可复现。",
    };
  },
  "dataset-list-empty": async (page) => {
    await goto(page, "/evaluations", 1100);
    await clickTab(page, "金标数据集");
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, PROJECT_EMPTY, { exact: true });
    await page.waitForTimeout(900);
    return {
      title: "金标数据集页签空态（空项目）",
      desc: "金标数据集页签在空项目下显示空态：表格内空提示「暂无金标数据集：点右上角「创建金标数据集」，将已通过用例存为参考快照」；顶部工具栏为项目筛选、「创建金标数据集」「刷新」按钮；底部说明条解释金标数据集=人工复核通过用例的参考快照（保留证据、规则关联、断言），可在创建评测任务时作为来源做逐样本对照（标题/步骤/预期/断言漂移检测）并可开启 LLM 评审。",
      state: "空项目「手册演示-评测中心-空-20261214」没有数据集，用于演示空态；演示项目已有「手册演示金标集」。",
    };
  },
  "dataset-create-dialog": async (page) => {
    await goto(page, "/evaluations", 1100);
    await clickTab(page, "金标数据集");
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, PROJECT, { exact: true });
    await page.waitForTimeout(900);
    await page.getByRole("button", { name: "创建金标数据集" }).first().click();
    const dialog = page.locator(".el-dialog:visible").last();
    await dialog.waitFor({ timeout: 6000 });
    await page.waitForTimeout(700);
    return {
      title: "创建金标数据集弹窗",
      desc: "「创建金标数据集」弹窗字段：项目（默认当前项目）、用例类型（功能用例/接口用例单选）、选择用例（多选下拉，占位提示「选择已人工确认的功能用例作为金标」）、名称（留空自动生成）；底部为取消/创建按钮。金标只收录本项目审核通过且未删除、未失效的用例，任一不合格整批拒绝。",
      state: "弹窗已打开（演示项目），用于演示金标创建表单；实际金标集「手册演示金标集」已存在（55 条快照）。",
    };
  },
  "dataset-detail": async (page) => {
    await goto(page, "/evaluations", 1100);
    await clickTab(page, "金标数据集");
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, PROJECT, { exact: true });
    await page.waitForTimeout(900);
    const row = page.locator(".el-table__row:visible").filter({ hasText: "手册演示金标集" }).first();
    await row.getByRole("button", { name: "查看" }).click();
    await page.locator(".el-drawer:visible").waitFor({ timeout: 10000 });
    await page.waitForTimeout(900);
    return {
      title: "金标数据集详情（样本快照表）",
      desc: "「金标数据集详情」抽屉顶部为名称与类型描述；下方样本快照表列出每条金标用例：ID、金标用例（快照中的用例名）、快照完整性（规则关联 N 条 · 证据 N 条），展示金标保存的证据、规则关联与断言，作为后续逐样本对照（漂移检测）的参考基准。",
      state: "「手册演示金标集」包含 55 条功能用例快照（含随后被改写预期结果制造漂移的那一条）。",
    };
  },
  "dataset-run-report": async (page) => {
    await openRunReport(page, "手册演示-金标数据集评测");
    return {
      title: "金标数据集评测报告（reference_match 漂移检出）",
      desc: "以金标数据集为来源的评测报告：评测来源显示「金标数据集」，摘要区含评测对象状态，指标明细额外出现「金标对照一致率」（reference_match）；被改写的用例（预期结果变成与金标无关的内容）与金标快照对照时判为「预期结果与金标不一致」，样本结果为失败，问题分布出现对应标签；其余用例与快照一致则通过。质量结论按失败/待复核数量给出「发现问题样本」，并附主要失败原因。",
      state: "55 条金标样本：54 通过、1 失败（expected_changed），金标对照一致率 54/55 = 98.2%；漂移样本为「权限矩阵中匿名读者读取已归档权限显示为禁止」。",
    };
  },
  "sampling-plan": async (page) => {
    await openSampling(page);
    await scrollMainTop(page);
    return {
      title: "抽样复核（可选）页签：抽样计划表格 + 说明文案",
      desc: "抽样复核页签顶部说明：抽样复核是可选的高级工具，报告内失败/待复核样本可直接处理，对通过样本做例行抽检可在此生成抽样任务（覆盖需求/测试点链，每批 ≤5 份，非必做流程）。工具栏含「刷新计划」「生成抽样任务」按钮；计划表格列出本周抽样项：链路（需求链/测试点链）、标题、抽样类型（随机/风险/盲区）、说明（盲区样本的说明列提示「盲区样本：请先读原文，再看 AI 产出」）。",
      state: "本周（2026-W51）抽样计划 3 项（随机 2 + 盲区 1）；说明条写明「当前抽样覆盖需求链与测试点链；用例链本周期样本不足（不伪造样本）」。演示项目另有已完成的抽样任务「抽样复核-2026-W50」（3 条样本）。",
    };
  },
  "sampling-run": async (page) => {
    await openSampling(page);
    // 打开第二条样本的“结论”下拉，展示四个选项（不选择、不保存）
    const sampleTable = page.locator(".el-table:visible").nth(1);
    const selects = sampleTable.locator(".el-select");
    const count = await selects.count();
    if (count > 1) {
      await selects.nth(1).click();
      await page.waitForTimeout(500);
    }
    await page.waitForTimeout(400);
    return {
      title: "抽样任务样本列表 + 结论下拉四选项 + 耗时/备注/保存",
      desc: "抽样任务区域支持选择已有抽样任务并查看样本：表格列出每条样本：样本（标题）、自动检查（通过/失败徽标）、结论（下拉四选项：确认问题/误报/漏报/暂时无法判断）、耗时（分钟，可选，数字输入）、备注（文本输入）、操作（保存）。展开的结论下拉显示四个选项——抽样结论只记录在评测层，不改正式资产；需要新抽样时点上方「生成抽样任务」（会写一条抽样任务，演示环境已有现成任务，不必重复生成）。",
      state: "演示项目已有抽样任务「抽样复核-2026-W50」（3 条样本，自动检查均通过；其中 1 条已保存结论=确认问题、耗时 3 分钟、备注「抽检复测：内容与原文一致，问题可复现」）。",
    };
  },
  "regressions-list": async (page) => {
    await openSampling(page);
    // 展开「类型」下拉，展示 5 种回归约束类型（仅内存态，不提交）
    const kindSelect = page.locator(".el-select:visible").filter({ hasText: "应包含" }).first();
    await kindSelect.click();
    await page.waitForTimeout(600);
    return {
      title: "回归约束列表：确认/忽略 + 最近检查结果",
      desc: "缺陷回灌区块：顶部表单为链路（需求链/测试点链/功能用例链/接口用例链）、类型（应包含/不得包含/须可追溯/须可测试/金标对照（不得偏离金标）；选金标对照时须选择金标数据集）、短约束输入、「回灌」「执行命中检查」按钮；下方约束表格列出链路、类型、约束内容、状态（待确认/已确认）、最近检查（待检查/通过/失败）、操作（确认/忽略）。",
      state: "「类型」下拉展开（应包含/不得包含/须可追溯/须可测试/金标对照）；演示项目的回归约束「功能用例的预期结果不得改成与金标无关的内容」已确认并已执行命中检查：状态=已确认、最近检查=失败（按 must_include 逐字包含检查，在全部测试点里未找到该长句；该约束当前挂在测试点链）。",
    };
  },
  "overview-empty": async (page) => {
    await goto(page, "/evaluations", 1100);
    const pane = page.locator(".el-tab-pane:visible").first();
    await chooseOption(page, pane, 0, PROJECT_EMPTY, { exact: true });
    await page.waitForTimeout(1100);
    return {
      title: "评测概览空态（空项目）",
      desc: "概览顶部切换到空项目后，「最近评测任务」卡片显示空态：文案「当前项目还没有评测记录。可以在「评测任务」页签选择该项目，创建第一次 AI 质量评测。」并提供「创建第一次评测」按钮（跳转评测任务页签）；统计卡显示该项目的累计任务/样本为 0。",
      state: "空项目「手册演示-评测中心-空-20261214」无任何评测记录，演示首次使用空态。",
    };
  },
};

const only = new Set(process.argv.slice(2));
try {
  browser = await chromium.launch({ channel: "chromium", headless: true });
  for (const name of SHOT_ORDER) {
    if (only.size > 0 && !only.has(name)) continue;
    await capture(name, name === "eval-overview" ? { height: 1320 } : {}, shots[name]);
  }
} finally {
  if (browser) await browser.close();
}

// 合并历次记录的 summary：只跑部分截图时，保留其它已重拍截图的记录（shots 恒为 33 张清单覆盖数）
let existingRecords = [];
let existingFails = [];
try {
  const prev = JSON.parse(fs.readFileSync(path.join(OUT, "summary.json"), "utf8"));
  existingRecords = Array.isArray(prev.records) ? prev.records : [];
  existingFails = Array.isArray(prev.fails) ? prev.fails : [];
} catch {
  existingRecords = [];
}
const recordMap = new Map(existingRecords.map((item) => [item.file, item]));
for (const item of records) recordMap.set(item.file, item);
const mergedRecords = SHOT_ORDER.map((name) => `${String(SHOT_ORDER.indexOf(name) + 1).padStart(2, "0")}-${name}.png`)
  .filter((file) => recordMap.has(file))
  .map((file) => recordMap.get(file));
const summary = {
  base: BASE,
  project: PROJECT,
  project_id: PROJECT_ID,
  project_empty: PROJECT_EMPTY,
  project_empty_id: PROJECT_EMPTY_ID,
  captured_at: new Date().toISOString(),
  run_ids: RUN,
  shots: mergedRecords.length,
  fails: failures,
  records: mergedRecords,
  last_run: { captured: records.length, failures },
  previous_fails: existingFails,
};
fs.writeFileSync(path.join(OUT, "summary.json"), JSON.stringify(summary, null, 2));
if (Object.keys(notes).length > 0) {
  // 只覆盖本次实际重拍的条目；保留其余条目（逐张重拍时不丢其他图注）
  let existing = {};
  try {
    existing = JSON.parse(fs.readFileSync(path.join(OUT, "notes.json"), "utf8"));
  } catch {
    existing = {};
  }
  const merged = { ...existing, ...notes };
  const ordered = {};
  for (const name of SHOT_ORDER) {
    const file = `${String(SHOT_ORDER.indexOf(name) + 1).padStart(2, "0")}-${name}.png`;
    if (merged[file]) ordered[file] = merged[file];
  }
  fs.writeFileSync(path.join(OUT, "notes.json"), JSON.stringify(ordered, null, 2));
}
console.log(`\n=== eval screenshots: ${records.length}/${only.size || SHOT_ORDER.length} captured, ${failures.length} failed ===`);
for (const failure of failures) console.error(`- ${failure.name}: ${failure.error.split("\n")[0]}`);
process.exit(failures.length === 0 ? 0 : 1);
