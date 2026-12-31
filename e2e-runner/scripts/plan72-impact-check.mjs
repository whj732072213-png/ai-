/**
 * 方案 72 · 工作台更新跨模块影响只读检查
 *
 * 检查：共享 ProjectFilter 的「未归属」默认/选项、对象深链自动打开与不存在清理、
 * 目标页异步就绪、WBS 新数据的接口契约、无活动写请求。只读，不保存/审核/删除。
 * 已知边界：文档中心/AI 需求分析仍使用各自的项目下拉（只提供全部/具体项目，无未归属），
 * 不属于 ProjectFilter 共享组件；本脚本不将其判定为回归，差异记录见 impact-audit.md。
 * 运行：cd e2e-runner && PLAYWRIGHT_BROWSERS_PATH=.pw-browsers node scripts/plan72-impact-check.mjs
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "../..");
const BASE = (process.env.ATP_BASE_URL || "http://127.0.0.1:8000").replace(/\/$/, "");
const OUT = path.join(ROOT, "docs/test-reports/review/20261215-workbench-impact-web-e2e-rebuild/impact");
fs.mkdirSync(OUT, { recursive: true });

const results = [];
const failures = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok: !!ok, detail });
  if (!ok) failures.push({ name, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail ? ` — ${detail}` : ""}`);
};
async function api(pathname) {
  const res = await fetch(BASE + pathname);
  if (!res.ok) throw new Error(`GET ${pathname} -> ${res.status}`);
  return res.json();
}
const items = async (p) => {
  const d = await api(p);
  return Array.isArray(d) ? d : d.items || [];
};
const pick = (value) => (Array.isArray(value) ? value[0] : value);

const docs = pick(await api("/api/documents?project_id=0"));
const requirements = await items("/api/requirements?project_id=0&review_status=all&page=1&size=1");
const testpoints = await items("/api/testpoints?project_id=0&review_status=all&page=1&size=1");
const testcases = await items("/api/testcases?project_id=0&status=all&page=1&size=1");
const summaryBefore = await api("/api/dashboard/summary");
check("summary 契约：assets/clarifications/executions.anomalies 仍存在", !!(summaryBefore.assets && summaryBefore.clarifications && summaryBefore.executions?.anomalies), "检查旧字段兼容");
check("summary 契约：clarifications.by_scope_requirements 存在", summaryBefore.clarifications?.by_scope_requirements !== undefined, "方案71 新增字段");

const browser = await chromium.launch({ headless: true });
async function open(label, url, expect) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  const errors = [];
  const blocked = [];
  const writes = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await context.route("**/*", (route) => {
    const req = route.request();
    if (req.method() !== "GET") {
      writes.push(`${req.method()} ${new URL(req.url()).pathname}`);
      return route.abort();
    }
    return route.continue();
  });
  try {
    await page.goto(BASE + url, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(700);
    if (expect === "drawer") {
      const count = await page.locator(".el-drawer:visible").count();
      check(`${label}：深链打开抽屉`, count > 0, `${url} → drawers=${count}, errors=${errors.length}`);
    } else if (expect === "dialog") {
      const count = await page.locator(".el-dialog:visible").count();
      check(`${label}：深链打开弹窗`, count > 0, `${url} → dialogs=${count}, errors=${errors.length}`);
    } else if (expect === "editor") {
      const count = await page.locator(".scenario-editor").count();
      check(`${label}：深链打开场景编辑器`, count > 0, `${url} → editors=${count}, errors=${errors.length}`);
    } else if (expect === "notfound") {
      const msg = await page.waitForFunction(
        () => [...document.querySelectorAll(".el-message")].map((e) => e.textContent || "").find((t) => t.includes("不存在或已删除")),
        null,
        { timeout: 8000 },
      ).then((h) => h.jsonValue()).catch(() => "");
      const params = new URL(page.url()).searchParams;
      const leftover = ["requirement_id", "environment_id", "document_id", "testpoint_id", "case_id", "scenario_id", "suite_id"].filter((k) => params.has(k));
      check(`${label}：无效对象提示并清理对象参数`, !!msg && leftover.length === 0, `${url} → msg=${!!msg}, leftover=${leftover.join(",")}, project_id=${params.get("project_id")}`);
    } else {
      check(`${label}：页面无 JS 错误`, errors.length === 0, `${url} → errors=${errors.slice(0, 2).join(" | ")}`);
    }
    check(`${label}：未触发写请求`, writes.length === 0, writes.join("、"));
  } catch (error) {
    check(`${label}：打开`, false, error.message.split("\n")[0]);
  } finally {
    await context.close();
  }
}

await open("需求深链", `/requirements?review_status=all&project_id=0&requirement_id=${requirements[0]?.id}`, "drawer");
await open("测试点深链", `/testpoints?review_status=all&project_id=0&testpoint_id=${testpoints[0]?.id}`, "drawer");
await open("用例深链", `/testcases?status=all&project_id=0&case_id=${testcases[0]?.id}`, "drawer");
await open("文档深链", `/documents?project_id=0&document_id=${docs?.id}`, "drawer");
await open("项目深链", "/projects?project_id=6", "dialog");
await open("Web 环境深链", "/e2e/environments?project_id=0&environment_id=3", "dialog");
await open("Web 场景深链", "/e2e/scenarios?project_id=0&scenario_id=7", "editor");
await open("Web 套件深链", "/e2e/suites?project_id=0&suite_id=4", "dialog");
await open("需求无效深链", "/requirements?review_status=all&project_id=0&requirement_id=999999", "notfound");
await open("Web 环境无效深链", "/e2e/environments?project_id=0&environment_id=999999", "notfound");

// ProjectFilter：-1 不再被归一为首项目；未归属选项存在/关闭
async function selectorCheck(label, url, expectOption) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  try {
    await page.goto(BASE + url, { waitUntil: "domcontentloaded" });
    await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
    await page.waitForTimeout(600);
    const select = page.locator(".el-select").first();
    await select.click();
    await page.waitForTimeout(350);
    const options = await page.locator(".el-select-dropdown:visible .el-select-dropdown__item").allInnerTexts();
    const has = options.some((t) => t.includes("未归属"));
    check(`${label}：未归属选项 ${expectOption ? "存在" : "不存在"}`, has === expectOption, options.map((t) => t.trim()).join(" | "));
    if (expectOption) {
      await page.locator(".el-select-dropdown:visible .el-select-dropdown__item").filter({ hasText: "未归属" }).first().click();
      await page.waitForTimeout(800);
      const current = new URL(page.url()).searchParams.get("project_id");
      const shown = (await page.locator(".el-select").first().innerText().catch(() => "")).trim();
      check(`${label}：选未归属后 URL 保持 project_id=-1 且不回落首项目`, current === "-1" && shown.includes("未归属"), `url=${page.url()} shown=${shown}`);
    }
    check(`${label}：项目筛选交互无 JS 错误`, errors.length === 0, errors.slice(0, 2).join(" | "));
  } catch (error) {
    check(`${label}：项目筛选检查`, false, error.message.split("\n")[0]);
  } finally {
    await context.close();
  }
}
await selectorCheck("Web 场景 ProjectFilter", "/e2e/scenarios", true);
await selectorCheck("Web 执行 ProjectFilter", "/e2e/runs", true);
await selectorCheck("需求覆盖 ProjectFilter", "/reports", true);
await selectorCheck("接口环境 ProjectFilter", "/environments", true);
await selectorCheck("智能发现 ProjectFilter", "/e2e/source", false);
await open("未归属执行记录 URL", "/e2e/runs?project_id=-1", "none");

const unassigned = await items("/api/e2e/runs?project_id=-1&page=1&size=20");
check("未归属执行记录（E2E）可筛选", unassigned.length > 0, `total=${unassigned.length}`);

const summaryAfter = await api("/api/dashboard/summary");
const stable = JSON.stringify({ assets: summaryBefore.assets, e2e: summaryBefore.e2e }) === JSON.stringify({ assets: summaryAfter.assets, e2e: summaryAfter.e2e });
check("执行过程中资产/执行数据未变化", stable, "summary assets/e2e 前后对比");

await browser.close();
const passed = results.filter((r) => r.ok).length;
const out = { generatedAt: new Date().toISOString(), base: BASE, results, failures, passed, total: results.length };
fs.writeFileSync(path.join(OUT, `impact-check-${Date.now()}.json`), JSON.stringify(out, null, 2));
console.log(`\n===== 影响检查 ${passed}/${results.length} PASS =====`);
if (failures.length) process.exitCode = 1;
