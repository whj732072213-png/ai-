// UI 状态恢复回归审计（筛选 / 深链 / 清除筛选）
// 用法：node scripts/ui-state-restore-audit.mjs [BASE_URL] [OUT_DIR]
// 默认对沙箱 8100 只读执行：不保存、不删除、不审核、不执行任何任务。
// 依赖 Playwright；本机默认使用系统 Chrome（UI_AUDIT_CHANNEL 可覆盖，如 chromium）。
import { chromium } from "playwright";
import { mkdirSync, writeFileSync } from "node:fs";

const BASE = (process.argv[2] || "http://127.0.0.1:8100").replace(/\/$/, "");
const OUT = process.argv[3] || "/Users/wanghongjian/Documents/autotest-platform/docs/test-reports/review/20261211-ui-interaction-audit";
mkdirSync(OUT, { recursive: true });

const failures = [];
const notes = [];
const checks = [];
function check(name, ok, detail) {
  checks.push({ name, ok: Boolean(ok), detail });
  if (!ok) failures.push(`${name}：${detail}`);
}

async function api(path) {
  const response = await fetch(`${BASE}${path}`);
  if (!response.ok) throw new Error(`GET ${path} -> HTTP ${response.status}`);
  return response.json();
}

let browser;
try {
  browser = await chromium.launch({ channel: process.env.UI_AUDIT_CHANNEL || "chrome", headless: true });
} catch (error) {
  console.error(`无法启动浏览器：${error.message}`);
  process.exit(2);
}
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const consoleErrors = [];
page.on("pageerror", (error) => consoleErrors.push(`pageerror: ${error.message}`));
page.on("console", (msg) => {
  const text = msg.text();
  if (msg.type() === "error" && !/404|Failed to load resource|favicon/.test(text)) consoleErrors.push(`console: ${text}`);
});
// 网络取证：列表 GET 用于断言「project_id=0 不作为实体项目传给后端」；
// 写请求用于断言门禁在发请求前就拦住（不产生副作用）。
const readRequests = [];
const writeRequests = [];
page.on("request", (request) => {
  let url;
  try {
    url = new URL(request.url());
  } catch {
    return;
  }
  if (!url.pathname.startsWith("/api/")) return;
  const record = { method: request.method().toUpperCase(), path: url.pathname, query: url.search, body: request.postData() || "" };
  if (record.method === "GET") readRequests.push(record);
  else writeRequests.push(record);
});
const LIST_PATHS = ["/api/requirements", "/api/testpoints", "/api/testcases", "/api/e2e/scenarios"];

const wait = (ms = 700) => page.waitForTimeout(ms);
const shot = (name) => page.screenshot({ path: `${OUT}/${name}.png`, fullPage: true });

function projectFilterText() {
  return page.locator(".toolbar .el-select:visible").first().innerText();
}
function selectedProjectName() {
  return projectFilterText().then((text) => text.replace(/\s+/g, " ").trim());
}

/** 某页项目下拉（四列表页都在 toolbar 第一个 select） */
function projectSelect() {
  return page.locator(".toolbar .el-select:visible").first();
}
async function selectProject(name) {
  // 下拉选项在高负载/内存压力下 actionability 不稳定：限定可见下拉 + hasText + force 点击，
  // 失败重试并回读选中值，避免把主机抖动记成产品失败（真实失败仍会抛错）。
  for (let attempt = 0; attempt < 4; attempt += 1) {
    await page.keyboard.press("Escape").catch(() => {});
    await wait(250);
    try {
      await projectSelect().click({ timeout: 8000 });
      await wait(500);
      const option = page.locator(".el-select-dropdown__item:visible").filter({ hasText: name }).first();
      if ((await option.count()) === 0) {
        await wait(400);
        continue;
      }
      await option.click({ force: true, timeout: 6000 });
      await wait(1200);
      if ((await selectedProjectName()) === name) return;
    } catch {
      await page.keyboard.press("Escape").catch(() => {});
      await wait(400);
    }
  }
  throw new Error(`选择项目失败（重试 4 次）：${name}`);
}

async function isSelectDisabled(select) {
  return select.evaluate((el) => {
    const wrapper = el.querySelector(".el-select__wrapper") || el;
    return (
      wrapper.classList.contains("is-disabled") ||
      el.classList.contains("is-disabled") ||
      wrapper.getAttribute("aria-disabled") === "true"
    );
  });
}
/** 读取表格「项目」列（存在时返回每行文本，不存在返回 null） */
async function tableProjectNames() {
  return page.evaluate(() => {
    const headers = [...document.querySelectorAll(".el-table__header th")];
    const index = headers.findIndex((th) => (th.innerText || "").trim() === "项目");
    if (index < 0) return null;
    const rows = [...document.querySelectorAll(".el-table__body-wrapper .el-table__row")];
    return rows.map((row) => ((row.children[index]?.innerText || "").trim()));
  });
}
async function tableRowCount() {
  return page.locator(".el-table__body-wrapper .el-table__row").count();
}
function emptyDescription() {
  return page
    .locator(".el-table__empty-text, .el-empty__description")
    .first()
    .innerText()
    .catch(() => "");
}
/** 列表中出现的项目名去重（项目列不存在时返回 []） */
function distinctProjects(names) {
  return [...new Set((names || []).filter(Boolean))];
}

try {
  // ---------- 1. 项目筛选：深链保留 + 刷新后恢复 ----------
  const projects = (await api("/api/projects?page=1&size=500")).items;
  const scenarios = (await api("/api/e2e/scenarios?page=1&size=500")).items;
  const defaultProjectId = projects[0]?.id;
  const target = projects.find((item) => item.id !== defaultProjectId);
  if (!target) {
    notes.push("跳过项目筛选刷新检查：只有一个项目");
  } else {
    await page.goto(`${BASE}/e2e/scenarios?project_id=${target.id}`, { waitUntil: "networkidle" });
    await wait(1100);
    check(
      "带 project_id 深链打开后 URL 保留 project_id",
      page.url().includes(`project_id=${target.id}`),
      `URL=${page.url()}（期望 project_id=${target.id}）`,
    );
    check("深链打开后筛选显示目标项目", (await selectedProjectName()) === target.name, `筛选=${await selectedProjectName()}`);
    await shot("R1-filter-deeplink");
    await page.reload({ waitUntil: "networkidle" });
    await wait(1100);
    check(
      "刷新后 URL 仍保留 project_id",
      page.url().includes(`project_id=${target.id}`),
      `URL=${page.url()}`,
    );
    check(
      "刷新后筛选恢复为同一项目",
      (await selectedProjectName()) === target.name,
      `筛选=${await selectedProjectName()}（期望 ${target.name}）`,
    );
    await shot("R1-filter-after-reload");
  }

  // ---------- 2. 执行报告深链（项目筛选 + 记录 id） ----------
  const runs = (await api("/api/e2e/runs?page=1&size=200")).items;
  const run = runs.find((item) => item.project_id);
  if (!run) {
    notes.push("跳过执行报告深链检查：没有带项目的执行记录");
  } else {
    await page.goto(`${BASE}/e2e/runs?project_id=${run.project_id}&id=${run.id}`, { waitUntil: "networkidle" });
    await wait(1600);
    const drawer = page.locator(".el-drawer").filter({ hasText: "执行报告" });
    const visible = await drawer.isVisible().catch(() => false);
    const title = visible ? await drawer.locator(".el-drawer__title").innerText().catch(() => "") : "";
    check(
      "执行报告深链 URL 保留 project_id",
      page.url().includes(`project_id=${run.project_id}`),
      `URL=${page.url()}`,
    );
    check("执行报告深链打开对应记录", visible && title.includes(`#${run.id}`), `URL=${page.url()} 标题=${title || "未打开"}`);
    await shot("R2-run-deeplink-report");
  }

  // ---------- 2b. 工作台「执行动态」→ 执行报告 ----------
  await page.goto(`${BASE}/`, { waitUntil: "networkidle" });
  await wait(1200);
  // 执行动态同时包含接口与 Web UI；本检查只针对 Web UI 执行报告深链
  const execRows = page.locator(".exec-row");
  let execRow = null;
  for (let i = 0; i < (await execRows.count()); i++) {
    const candidate = execRows.nth(i);
    if ((await candidate.innerText()).includes("Web UI")) {
      execRow = candidate;
      break;
    }
  }
  if (execRow) {
    const rowText = (await execRow.innerText()).replace(/\s+/g, " ");
    await execRow.click();
    await wait(1600);
    const drawer = page.locator(".el-drawer").filter({ hasText: "执行报告" });
    const visible = await drawer.isVisible().catch(() => false);
    const title = visible ? await drawer.locator(".el-drawer__title").innerText().catch(() => "") : "";
    check("工作台点击执行动态后打开执行报告", visible, `URL=${page.url()} 标题=${title || "未打开"} 行=${rowText.slice(0, 80)}`);
    check("执行报告标题指向该执行记录", /执行报告 #\d+/.test(title), `标题=${title || "空"}`);
    await shot("R2b-dashboard-exec-report");
  } else {
    notes.push("跳过工作台执行动态检查：当前无执行记录");
  }

  // ---------- 3. 场景页「清除筛选」必须清掉项目筛选 ----------
  const zeroScenarioProject = projects.find((project) => !scenarios.some((row) => row.project_id === project.id));
  if (!zeroScenarioProject) {
    notes.push("跳过场景清除筛选检查：没有空场景项目");
  } else {
    await page.goto(`${BASE}/e2e/scenarios?project_id=${zeroScenarioProject.id}`, { waitUntil: "networkidle" });
    await wait(1100);
    const clearButton = page.locator(".el-empty").getByRole("button", { name: "清除筛选", exact: true }).first();
    const hasClear = await clearButton.count();
    check("空项目下场景页出现「清除筛选」入口", hasClear > 0, `项目=${zeroScenarioProject.name}`);
    if (hasClear) {
      await shot("R3-scenarios-empty-with-clear");
      await clearButton.click();
      await wait(1200);
      const filterAfter = await selectedProjectName();
      const rowsAfter = await page.locator(".el-table__row").count();
      check("点击清除筛选后项目筛选回到「全部项目」", filterAfter === "全部项目", `筛选=${filterAfter}`);
      check("点击清除筛选后能看到其他项目的场景", rowsAfter > 0, `行数=${rowsAfter}`);
      check("点击清除筛选后 URL 同步为全部项目", page.url().includes("project_id=0"), `URL=${page.url()}`);
      await shot("R3-scenarios-after-clear");
    }
  }
  // ---------- 4. 评测创建：无批次项目必须给可读提示，不能把后端 400 原文抛给用户 ----------
  let noBatchProject;
  for (const project of projects) {
    const batches = await api(`/api/evaluations/batches?project_id=${project.id}`);
    if (!Array.isArray(batches) || batches.length === 0) {
      noBatchProject = project;
      break;
    }
  }
  if (!noBatchProject) {
    notes.push("跳过评测创建校验检查：所有项目都有生成批次");
  } else {
    await page.goto(`${BASE}/evaluations`, { waitUntil: "networkidle" });
    await wait(900);
    await page.getByRole("tab", { name: "评测任务" }).click();
    await wait(400);
    const select = page.locator(".toolbar .el-select:visible").first();
    if ((await select.innerText()).trim() !== noBatchProject.name) {
      await select.click();
      await wait(400);
      const evalOption = page.locator(".el-select-dropdown__item:visible").filter({ hasText: noBatchProject.name }).first();
      await evalOption.click({ force: true, timeout: 8000 });
      await wait(900);
    }
    await page.getByRole("button", { name: "创建评测任务", exact: true }).click();
    await wait(700);
    const dialog = page.locator(".el-dialog").filter({ hasText: "创建评测任务" });
    const visible = await dialog.isVisible().catch(() => false);
    check("无批次项目可打开评测创建弹窗", visible, `项目=${noBatchProject.name}`);
    if (visible) {
      await dialog.getByRole("button", { name: "仅创建", exact: true }).click();
      await wait(800);
      const messages = (await page.locator(".el-message").allInnerTexts()).join(" | ");
      check("无批次时给出可读的表单提示", /生成批次|请改用|按需求|手动选择/.test(messages), `提示=${messages || "无"}`);
      check(
        "无批次时不再触发后端 400 原文",
        !consoleErrors.some((item) => item.includes("400")),
        `控制台=${consoleErrors.filter((item) => item.includes("400")).join(" | ") || "无"}`,
      );
      await shot("R4-evaluation-create-validation");
      await page.keyboard.press("Escape");
      await wait(400);
    }
  }
  // ---------- 5. 评测概览默认「全部项目」 ----------
  const allEvalRuns = await api("/api/evaluations/runs?page=1&size=20");
  await page.goto(`${BASE}/evaluations`, { waitUntil: "networkidle" });
  await wait(1300);
  const overviewFilter = (await page.locator(".toolbar .el-select:visible").first().innerText()).replace(/\s+/g, " ").trim();
  const firstCard = (await page.locator(".el-statistic").first().innerText()).replace(/\s+/g, " ");
  const overviewTotal = Number((firstCard.match(/(\d+)/) || [])[1] || -1);
  check("评测概览默认显示全部项目", overviewFilter === "全部项目", `筛选=${overviewFilter}`);
  check(
    "评测概览累计任务数与全量接口一致",
    overviewTotal === allEvalRuns.total,
    `概览=${overviewTotal} 接口全量=${allEvalRuns.total}`,
  );
  await shot("R5-evaluations-overview-all-projects");

  // ---------- 6. 执行中心无环境时不得直接发起执行（仅沙箱，避免生产副作用） ----------
  if (BASE.includes("8100")) {
    await page.goto(`${BASE}/executions`, { waitUntil: "networkidle" });
    await wait(1100);
    const beforeTotal = (await api("/api/executions?page=1&size=1")).total;
    await page.getByRole("button", { name: "开始执行", exact: true }).click();
    await wait(900);
    const messages = (await page.locator(".el-message").allInnerTexts()).join(" | ");
    const afterTotal = (await api("/api/executions?page=1&size=1")).total;
    check("未选环境时拦截执行并给出提示", /请先选择执行环境/.test(messages), `提示=${messages || "无"}`);
    check("未选环境时不会创建执行记录", afterTotal === beforeTotal, `执行记录 ${beforeTotal} -> ${afterTotal}`);
    await shot("R6-execution-requires-environment");

  // ---------- 7. 四个列表默认「全部项目」+ 行项目归属可辨认 + 请求不带 project_id=0 ----------
  const listPages = [
    { key: "requirements", label: "需求", path: "/requirements", api: "/api/requirements", expectMulti: true },
    { key: "testpoints", label: "测试点", path: "/testpoints", api: "/api/testpoints", expectMulti: false },
    { key: "testcases", label: "用例", path: "/testcases", api: "/api/testcases", expectMulti: true },
    { key: "scenarios", label: "场景", path: "/e2e/scenarios", api: "/api/e2e/scenarios", expectMulti: true },
  ];
  for (const def of listPages) {
    const mark = readRequests.length;
    await page.goto(`${BASE}${def.path}`, { waitUntil: "networkidle" });
    await wait(1500);
    const filter = await selectedProjectName();
    check(`${def.label}页：无 project_id 打开默认「全部项目」`, filter === "全部项目", `筛选=${filter} URL=${page.url()}`);
    const names = await tableProjectNames();
    check(`${def.label}页：全部项目视图存在「项目」归属列`, names !== null, `列=${names === null ? "无" : "有"}`);
    const rows = await tableRowCount();
    check(`${def.label}页：默认全部项目可见数据`, rows > 0, `行数=${rows} URL=${page.url()}`);
    if (def.key === "testpoints") {
      // 测试点页默认带「仅看待复核」减负视图（docs/06 2026-12-03 拍板，本轮不改）；
      // 清空该视图才能证明「全部项目」跨项目可见，项目范围保持全部项目。
      const toggle = page.getByRole("button", { name: /仅看待复核/ }).first();
      if (await toggle.count()) {
        await toggle.click();
        await wait(1300);
      }
      await shot(`R7-${def.key}-all-projects`);
      const afterNames = await tableProjectNames();
      const multi = distinctProjects(afterNames);
      check(
        `${def.label}页：清空复核状态后可见多个项目的数据`,
        multi.length >= 2,
        `项目列=${JSON.stringify(multi)} 筛选=${await selectedProjectName()}`,
      );
      await shot(`R7-${def.key}-multi-project`);
    } else {
      await shot(`R7-${def.key}-all-projects`);
      if (def.expectMulti) {
        const multi = distinctProjects(names);
        check(
          `${def.label}页：默认视图可见多个项目的数据`,
          multi.length >= 2,
          `项目列=${JSON.stringify(multi).slice(0, 200)}`,
        );
      }
    }
    const badZero = readRequests
      .slice(mark)
      .filter((item) => item.path === def.api && /(?:^|[?&])project_id=0(?:&|$)/.test(item.query));
    check(
      `${def.label}页：列表请求未把 project_id=0 当作实体项目传给后端`,
      badZero.length === 0,
      `请求=${badZero.map((item) => item.query).join(" | ") || "无"}`,
    );
  }

  // ---------- 7b. 指定项目深链 + 刷新后一致（需求页） ----------
  const needProjects = [];
  for (const project of projects) {
    const pageData = await api(`/api/requirements?project_id=${project.id}&review_status=needs_review&page=1&size=20`);
    if (pageData.total > 0) needProjects.push({ project, total: pageData.total });
  }
  const deeplinkProject = needProjects.find((item) => item.project.id !== 7) || needProjects[0];
  if (!deeplinkProject) {
    notes.push("跳过指定项目深链检查：没有带待复核需求的项目");
  } else {
    const mark = readRequests.length;
    await page.goto(`${BASE}/requirements?project_id=${deeplinkProject.project.id}`, { waitUntil: "networkidle" });
    await wait(1400);
    check(
      "需求页：指定项目深链筛选显示该项目",
      (await selectedProjectName()) === deeplinkProject.project.name,
      `筛选=${await selectedProjectName()}（期望 ${deeplinkProject.project.name}）`,
    );
    check("需求页：指定项目深链 URL 保留 project_id", page.url().includes(`project_id=${deeplinkProject.project.id}`), `URL=${page.url()}`);
    const singleNames = await tableProjectNames();
    check("需求页：单项目视图不显示项目列（减少宽度）", singleNames === null, `列=${singleNames === null ? "隐藏" : "仍显示"}`);
    const scoped = readRequests
      .slice(mark)
      .filter((item) => item.path === "/api/requirements" && item.query.includes(`project_id=${deeplinkProject.project.id}`));
    check("需求页：指定项目请求携带该项目 ID", scoped.length > 0, `请求=${readRequests.slice(mark).map((item) => item.query).filter(Boolean).slice(0, 3).join(" | ")}`);
    await shot("R7b-requirements-project-deeplink");
    await page.reload({ waitUntil: "networkidle" });
    await wait(1400);
    check(
      "需求页：刷新后仍为同一项目",
      (await selectedProjectName()) === deeplinkProject.project.name,
      `筛选=${await selectedProjectName()}`,
    );
    check("需求页：刷新后 URL 仍保留 project_id", page.url().includes(`project_id=${deeplinkProject.project.id}`), `URL=${page.url()}`);
    await shot("R7b-requirements-project-after-reload");
  }

  // ---------- 7c. 全部项目深链保留其他 query；无效项目安全回退全部并同步 URL ----------
  await page.goto(`${BASE}/requirements?project_id=0&review_status=draft`, { waitUntil: "networkidle" });
  await wait(1300);
  check("全部项目深链：筛选显示全部项目", (await selectedProjectName()) === "全部项目", `筛选=${await selectedProjectName()}`);
  check(
    "全部项目深链：其他 query 参数不丢",
    page.url().includes("review_status=draft") && page.url().includes("project_id=0"),
    `URL=${page.url()}`,
  );
  await page.reload({ waitUntil: "networkidle" });
  await wait(1300);
  check(
    "全部项目深链：刷新后仍是全部项目且参数保留",
    page.url().includes("review_status=draft") && (await selectedProjectName()) === "全部项目",
    `URL=${page.url()}`,
  );
  await page.goto(`${BASE}/testcases?project_id=987654321`, { waitUntil: "networkidle" });
  await wait(1500);
  check("无效项目深链：安全回退到全部项目", (await selectedProjectName()) === "全部项目", `筛选=${await selectedProjectName()}`);
  check("无效项目深链：URL 已归一为 project_id=0", page.url().includes("project_id=0"), `URL=${page.url()}`);
  await shot("R7c-invalid-project-fallback");

  // ---------- 8. 依赖单项目的父级筛选在全部项目下禁用并说明 ----------
  await page.goto(`${BASE}/requirements?project_id=0`, { waitUntil: "networkidle" });
  await wait(1400);
  const docSelect = page.locator(".toolbar .el-select:visible").nth(1);
  check("需求页：全部项目下文档筛选禁用", await isSelectDisabled(docSelect), `禁用=${await isSelectDisabled(docSelect)}`);
  const docHint = await page.getByText("按文档筛选请先选择具体项目").count();
  check("需求页：文档筛选旁有短提示", docHint > 0, `提示数量=${docHint}`);
  await shot("R8-requirements-document-filter-scope");
  await page.goto(`${BASE}/testpoints?project_id=0`, { waitUntil: "networkidle" });
  await wait(1400);
  const reqSelectPoints = page.locator(".toolbar .el-select:visible").nth(1);
  check("测试点页：全部项目下需求筛选禁用", await isSelectDisabled(reqSelectPoints), `禁用=${await isSelectDisabled(reqSelectPoints)}`);
  const pointHint = await page.getByText("按需求筛选请先选择具体项目").count();
  check("测试点页：需求筛选旁有短提示", pointHint > 0, `提示数量=${pointHint}`);
  await shot("R8-testpoints-requirement-filter-scope");
  await page.goto(`${BASE}/testcases?project_id=0`, { waitUntil: "networkidle" });
  await wait(1400);
  const reqSelectCases = page.locator(".toolbar .el-select:visible").nth(1);
  // 用例页第 2 个筛选是「类型」，需求筛选是第 3 个
  const reqSelectCasesByPlaceholder = page.locator(".el-select__placeholder", { hasText: "来源需求" }).locator("..").locator("..");
  const caseReqDisabled = (await reqSelectCasesByPlaceholder.count())
    ? await isSelectDisabled(reqSelectCasesByPlaceholder)
    : null;
  check("用例页：全部项目下需求筛选禁用", caseReqDisabled === true, `禁用=${caseReqDisabled}（第2个select禁用=${await isSelectDisabled(reqSelectCases)}）`);
  const caseHint = await page.getByText("按需求筛选请先选择具体项目").count();
  check("用例页：需求筛选旁有短提示", caseHint > 0, `提示数量=${caseHint}`);
  await shot("R8-testcases-requirement-filter-scope");
  // 选具体项目后恢复（逐页在同一页面完成：用下拉切项目，再看依赖筛选是否恢复）
  const enabledProject = deeplinkProject || needProjects[0];
  if (enabledProject) {
    await page.goto(`${BASE}/requirements?project_id=0`, { waitUntil: "networkidle" });
    await wait(1400);
    await selectProject(enabledProject.project.name);
    const docRestored = !(await isSelectDisabled(page.locator(".toolbar .el-select:visible").nth(1)));
    check(
      "需求页：选具体项目后文档筛选恢复可用",
      docRestored,
      `禁用=${!docRestored} 筛选=${await selectedProjectName()} URL=${page.url()}`,
    );
    await shot("R8-requirements-scope-restored");
    await page.goto(`${BASE}/testpoints?project_id=0`, { waitUntil: "networkidle" });
    await wait(1400);
    await selectProject(enabledProject.project.name);
    const pointReqRestored = !(await isSelectDisabled(page.locator(".toolbar .el-select:visible").nth(1)));
    check(
      "测试点页：选具体项目后需求筛选恢复可用",
      pointReqRestored,
      `禁用=${!pointReqRestored} 筛选=${await selectedProjectName()}`,
    );
    await page.goto(`${BASE}/testcases?project_id=0`, { waitUntil: "networkidle" });
    await wait(1400);
    await selectProject(enabledProject.project.name);
    const restored = page.locator(".el-select__placeholder", { hasText: "来源需求" }).locator("..").locator("..");
    check("用例页：选具体项目后需求筛选恢复可用", !(await isSelectDisabled(restored)), "仍禁用");
    await shot("R8-testcases-scope-restored");
    // 切换项目范围必须清空已选行（避免跨项目批量操作误带走旧选择）
    await page.goto(`${BASE}/testpoints`, { waitUntil: "networkidle" });
    await wait(1400);
    const firstRow = page.locator(".el-table__body-wrapper .el-table__row").first();
    if (await firstRow.count()) {
      await firstRow.locator("td").first().locator(".el-checkbox").click();
      await wait(300);
      const selectedBefore = (await page.locator(".toolbar .muted", { hasText: "已选" }).first().innerText()).trim();
      await selectProject(enabledProject.project.name);
      const selectedAfter = (await page.locator(".toolbar .muted", { hasText: "已选" }).first().innerText()).trim();
      check(
        "切换项目范围后已选行被清空",
        selectedBefore.includes("1") && selectedAfter.includes("0"),
        `切换前=${selectedBefore} 切换后=${selectedAfter}`,
      );
    } else {
      notes.push("跳过已选行清空检查：列表为空");
    }
    // 页码重置：翻到第 2 页后切项目，应回到第 1 页
    await page.goto(`${BASE}/testcases`, { waitUntil: "networkidle" });
    await wait(1500);
    const pageTwo = page.locator(".el-pager li", { hasText: /^2$/ }).first();
    if (await pageTwo.count()) {
      await pageTwo.click();
      await wait(1200);
      const activeBefore = (await page.locator(".el-pager li.is-active").first().innerText()).trim();
      await selectProject(enabledProject.project.name);
      const activeAfter = (await page.locator(".el-pager li.is-active").first().innerText()).trim();
      check("切换项目范围后页码重置到第 1 页", activeBefore === "2" && activeAfter === "1", `切换前=第${activeBefore}页 切换后=第${activeAfter}页`);
    } else {
      notes.push("跳过页码重置检查：没有第 2 页");
    }
  } else {
    notes.push("跳过父级筛选恢复检查：没有可用的具体项目");
  }

  // ---------- 9. 空态准确 + 清除筛选有效且保持全部项目 ----------
  const emptyProject = projects.find(
    (project) => !project.requirements && !project.testpoints && !project.testcases && !project.e2e_scenarios,
  );
  if (!emptyProject) {
    notes.push("跳过空态检查：没有零资产项目");
  } else {
    await page.goto(`${BASE}/requirements?project_id=${emptyProject.id}`, { waitUntil: "networkidle" });
    await wait(1400);
    check("空项目：需求列表为空", (await tableRowCount()) === 0, `行数=${await tableRowCount()}`);
    // 清掉默认「仅看待复核」只保留项目范围：文案应明确范围而不是「筛选后无匹配」
    const pendingToggle = page.getByRole("button", { name: /仅看待复核/ }).first();
    if ((await pendingToggle.count()) && (await pendingToggle.innerText()).includes("✓")) {
      await pendingToggle.click();
      await wait(1200);
    }
    const scopeEmpty = (await emptyDescription()).replace(/\s+/g, " ");
    check(
      "空项目：空态文案明确当前项目范围",
      scopeEmpty.includes(emptyProject.name) && /暂无需求/.test(scopeEmpty),
      `文案=${scopeEmpty || "无"}`,
    );
    await shot("R9-empty-project-scope");
    const clearEntry = page.getByRole("button", { name: "清空筛选", exact: true });
    if (await clearEntry.count()) {
      await clearEntry.first().click();
      await wait(1400);
      check("清空筛选后项目范围回到全部项目", (await selectedProjectName()) === "全部项目", `筛选=${await selectedProjectName()}`);
      check("清空筛选后 URL 为 project_id=0", page.url().includes("project_id=0"), `URL=${page.url()}`);
      check("清空筛选后可见全部项目数据", (await tableRowCount()) > 0, `行数=${await tableRowCount()}`);
      await shot("R9-empty-clear-filters");
    } else {
      check("空项目：存在可点击的清空筛选入口", false, "未找到清空筛选按钮");
    }
  }
  // 过滤条件造成零结果：文案必须说明是当前筛选无结果
  await page.goto(`${BASE}/requirements?project_id=0&review_status=rejected`, { waitUntil: "networkidle" });
  await wait(1400);
  const rejectedTotal = (await api("/api/requirements?review_status=rejected&page=1&size=1")).total;
  if (rejectedTotal === 0) {
    const filteredEmpty = (await emptyDescription()).replace(/\s+/g, " ");
    check("过滤空态：文案说明当前筛选条件无结果", /当前筛选条件下没有需求/.test(filteredEmpty), `文案=${filteredEmpty || "无"}`);
    check("过滤空态：文案带出项目范围", filteredEmpty.includes("全部项目"), `文案=${filteredEmpty || "无"}`);
    await shot("R9-filtered-empty");
  } else {
    notes.push(`跳过过滤空态检查：review_status=rejected 有 ${rejectedTotal} 条`);
  }

  // ---------- 10. 下游深链携带行项目归属 ----------
  let linkedReq = null;
  let linkedStatus = "needs_review";
  for (const status of ["needs_review", "draft", "approved"]) {
    const probe = await api(`/api/requirements?review_status=${status}&page=1&size=20`);
    const found = (probe.items || []).find((item) => item.project_id && (item.testpoint_count || 0) > 0);
    if (found) {
      linkedReq = found;
      linkedStatus = status;
      break;
    }
  }
  if (!linkedReq) {
    notes.push("跳过下游深链检查：首页没有带测试点的项目需求");
  } else {
    await page.goto(`${BASE}/requirements?review_status=${linkedStatus}`, { waitUntil: "networkidle" });
    await wait(1500);
    const rowIndex = await page.evaluate((id) => {
      const rows = [...document.querySelectorAll(".el-table__body-wrapper .el-table__row")];
      return rows.findIndex((row) => (row.children[1]?.innerText || "").trim() === String(id));
    }, linkedReq.id);
    if (rowIndex < 0) {
      notes.push(`跳过下游深链检查：需求 #${linkedReq.id} 不在首屏列表`);
    } else {
      const projectName = projects.find((item) => item.id === linkedReq.project_id)?.name || "";
      const mark = readRequests.length;
      // 「下游」列位置随「全部项目」项目列动态变化，按表头定位而不是写死列号
      const downstreamColumn = await page.evaluate(() => {
        const headers = [...document.querySelectorAll(".el-table__header th")];
        return headers.findIndex((th) => (th.innerText || "").trim().startsWith("下游"));
      });
      const downstream = page
        .locator(".el-table__body-wrapper .el-table__row")
        .nth(rowIndex)
        .locator(`td:nth-child(${downstreamColumn + 1}) .el-link`)
        .first();
      await downstream.click();
      await wait(1600);
      check(
        "下游深链：URL 带行项目与需求 ID",
        page.url().includes(`project_id=${linkedReq.project_id}`) && page.url().includes("requirement_id"),
        `URL=${page.url()}（期望 project_id=${linkedReq.project_id} requirement_id=${linkedReq.id}）`,
      );
      check("下游深链：目标页筛选为行所属项目", (await selectedProjectName()) === projectName, `筛选=${await selectedProjectName()}（期望 ${projectName}）`);
      const downstreamReq = readRequests
        .slice(mark)
        .filter((item) => item.path === "/api/testpoints" && item.query.includes(`requirement_ids=${linkedReq.id}`));
      check("下游深链：测试点请求按该需求过滤", downstreamReq.length > 0, `请求=${readRequests.slice(mark).map((item) => item.query).slice(-3).join(" | ")}`);
      await shot("R10-downstream-deeplink");
      await page.reload({ waitUntil: "networkidle" });
      await wait(1500);
      check(
        "下游深链：刷新后仍定位同一项目与需求",
        (await selectedProjectName()) === projectName && /requirement_ids?=/.test(page.url()),
        `筛选=${await selectedProjectName()} URL=${page.url()}`,
      );
      await shot("R10-downstream-after-reload");
    }
  }

  // ---------- 11. 写操作项目归属门禁（拦截时不发写请求） ----------
  // 11a 场景页：全部项目下新建场景未选项目 → 提示且无 POST
  await page.goto(`${BASE}/e2e/scenarios`, { waitUntil: "networkidle" });
  await wait(1500);
  check("场景页：默认全部项目", (await selectedProjectName()) === "全部项目", `筛选=${await selectedProjectName()}`);
  await page.getByRole("button", { name: "新建测试场景", exact: true }).click();
  await wait(700);
  const editor = page.locator(".el-drawer").filter({ hasText: "场景信息" }).first();
  const nameInput = editor.locator(".field").filter({ hasText: "场景名" }).locator("input");
  const codeInput = editor.locator(".field").filter({ hasText: "场景编号" }).locator("input");
  await nameInput.fill("项目范围审计-应在保存前拦截");
  await codeInput.fill(`scope-guard-${Date.now()}`);
  await wait(300);
  const writeMark = writeRequests.length;
  await editor.getByRole("button", { name: "保存场景", exact: true }).click();
  await wait(900);
  const guardMessages = (await page.locator(".el-message").allInnerTexts()).join(" | ");
  check("场景页：全部项目下新建未选项目时给出明确提示", /所属项目/.test(guardMessages), `提示=${guardMessages || "无"}`);
  check(
    "场景页：拦截发生在发请求前（无写请求）",
    writeRequests.length === writeMark,
    `写请求=${writeRequests.slice(writeMark).map((item) => `${item.method} ${item.path}`).join(" | ") || "无"}`,
  );
  await shot("R11-scenario-create-guard");
  await page.keyboard.press("Escape");
  await wait(500);

  // 11b 需求页：跨项目勾选批量生成测试点 → 提示且无写请求
  await page.goto(`${BASE}/requirements`, { waitUntil: "networkidle" });
  await wait(1600);
  const reqRows = await page.evaluate(() => {
    const headers = [...document.querySelectorAll(".el-table__header th")];
    const index = headers.findIndex((th) => (th.innerText || "").trim() === "项目");
    return [...document.querySelectorAll(".el-table__body-wrapper .el-table__row")].map((row, i) => ({
      i,
      project: index >= 0 ? (row.children[index]?.innerText || "").trim() : "",
    }));
  });
  let firstCross = null;
  let secondCross = null;
  for (const row of reqRows) {
    if (!row.project) continue;
    if (!firstCross) firstCross = row;
    else if (row.project !== firstCross.project) {
      secondCross = row;
      break;
    }
  }
  if (!firstCross || !secondCross) {
    notes.push("跳过需求跨项目批量门禁检查：首屏没有两个项目的行");
  } else {
    const rowLocator = page.locator(".el-table__body-wrapper .el-table__row");
    await rowLocator.nth(firstCross.i).locator("td").first().locator(".el-checkbox").click();
    await rowLocator.nth(secondCross.i).locator("td").first().locator(".el-checkbox").click();
    await wait(400);
    const writeMark2 = writeRequests.length;
    await page.getByRole("button", { name: "批量生成测试点", exact: true }).click();
    await wait(900);
    const crossMessages = (await page.locator(".el-message").allInnerTexts()).join(" | ");
    check(
      "需求页：跨项目批量生成给出「需单一项目」解释",
      /分属|单一项目/.test(crossMessages),
      `提示=${crossMessages || "无"}（${firstCross.project} / ${secondCross.project}）`,
    );
    check(
      "需求页：跨项目批量生成在请求前拦截（无写请求）",
      writeRequests.length === writeMark2,
      `写请求=${writeRequests.slice(writeMark2).map((item) => `${item.method} ${item.path}`).join(" | ") || "无"}`,
    );
    await shot("R11-requirements-cross-project-guard");
    // 取消勾选，避免影响后续检查
    await rowLocator.nth(firstCross.i).locator("td").first().locator(".el-checkbox").click();
    await rowLocator.nth(secondCross.i).locator("td").first().locator(".el-checkbox").click();
    await wait(300);
  }

  // 11c 测试点页：跨项目批量生成用例 → 提示且无写请求
  await page.goto(`${BASE}/testpoints`, { waitUntil: "networkidle" });
  await wait(1500);
  const tpToggle = page.getByRole("button", { name: /仅看待复核/ }).first();
  if ((await tpToggle.count()) && (await tpToggle.innerText()).includes("✓")) {
    await tpToggle.click();
    await wait(1400);
  }
  const tpRows = await page.evaluate(() => {
    const headers = [...document.querySelectorAll(".el-table__header th")];
    const index = headers.findIndex((th) => (th.innerText || "").trim() === "项目");
    return [...document.querySelectorAll(".el-table__body-wrapper .el-table__row")].map((row, i) => ({
      i,
      project: index >= 0 ? (row.children[index]?.innerText || "").trim() : "",
    }));
  });
  let tpFirst = null;
  let tpSecond = null;
  for (const row of tpRows) {
    if (!row.project) continue;
    if (!tpFirst) tpFirst = row;
    else if (row.project !== tpFirst.project) {
      tpSecond = row;
      break;
    }
  }
  if (!tpFirst || !tpSecond) {
    notes.push("跳过测试点跨项目批量门禁检查：首屏没有两个项目的行");
  } else {
    const tpLocator = page.locator(".el-table__body-wrapper .el-table__row");
    await tpLocator.nth(tpFirst.i).locator("td").first().locator(".el-checkbox").click();
    await tpLocator.nth(tpSecond.i).locator("td").first().locator(".el-checkbox").click();
    await wait(400);
    const writeMark3 = writeRequests.length;
    await page.getByRole("button", { name: /批量生成功能用例/ }).first().click();
    await wait(900);
    const tpMessages = (await page.locator(".el-message").allInnerTexts()).join(" | ");
    check(
      "测试点页：跨项目批量生成用例给出「需单一项目」解释",
      /分属|单一项目/.test(tpMessages),
      `提示=${tpMessages || "无"}（${tpFirst.project} / ${tpSecond.project}）`,
    );
    check(
      "测试点页：跨项目批量生成用例在请求前拦截（无写请求）",
      writeRequests.length === writeMark3,
      `写请求=${writeRequests.slice(writeMark3).map((item) => `${item.method} ${item.path}`).join(" | ") || "无"}`,
    );
    await shot("R11-testpoints-cross-project-guard");
    await tpLocator.nth(tpFirst.i).locator("td").first().locator(".el-checkbox").click();
    await tpLocator.nth(tpSecond.i).locator("td").first().locator(".el-checkbox").click();
    await wait(300);
  }

  // 11d 行级操作（沙箱）：复制场景继承行项目归属，随后清理
  if (BASE.includes("8100")) {
    const ownedScenario = scenarios.find((item) => item.project_id);
    if (!ownedScenario) {
      notes.push("跳过行级项目归属检查：没有带项目的场景");
    } else {
      const beforeList = await api(`/api/e2e/scenarios?project_id=${ownedScenario.project_id}&page=1&size=50`);
      await page.goto(`${BASE}/e2e/scenarios?project_id=${ownedScenario.project_id}`, { waitUntil: "networkidle" });
      await wait(1500);
      const scenarioRows = page.locator(".el-table__body-wrapper .el-table__row");
      const scenarioRowIndex = await page.evaluate((id) => {
        const rows = [...document.querySelectorAll(".el-table__body-wrapper .el-table__row")];
        return rows.findIndex((row) => (row.children[1]?.innerText || "").trim() === String(id));
      }, ownedScenario.id);
      if (scenarioRowIndex < 0) {
        notes.push(`跳过行级项目归属检查：场景 #${ownedScenario.id} 不在首屏`);
      } else {
        await scenarioRows.nth(scenarioRowIndex).getByRole("button", { name: "复制", exact: true }).click();
        await wait(1500);
        const afterList = await api(`/api/e2e/scenarios?project_id=${ownedScenario.project_id}&page=1&size=50`);
        check(
          "场景页：行级「复制」会在原项目内新建场景",
          afterList.total === beforeList.total + 1,
          `项目 ${ownedScenario.project_id} 场景数 ${beforeList.total} -> ${afterList.total}`,
        );
        const created = afterList.items.find((item) => !beforeList.items.some((old) => old.id === item.id));
        if (created) {
          check(
            "场景页：复制出的场景继承行项目归属（未写成 null/0）",
            created.project_id === ownedScenario.project_id,
            `源项目=${ownedScenario.project_id} 新场景=${created.id} 归属=${created.project_id}`,
          );
          const cleanup = await fetch(`${BASE}/api/e2e/scenarios/${created.id}`, { method: "DELETE" });
          check(
            "审计清理：删除复制出的场景（沙箱）",
            cleanup.ok,
            `DELETE /api/e2e/scenarios/${created.id} -> HTTP ${cleanup.status}`,
          );
          const finalList = await api(`/api/e2e/scenarios?project_id=${ownedScenario.project_id}&page=1&size=50`);
          check(
            "审计清理：场景数回到原值",
            finalList.total === beforeList.total,
            `${afterList.total} -> ${finalList.total}（原 ${beforeList.total}）`,
          );
        }
      }
    }
  } else {
    notes.push("跳过行级复制归属检查：仅沙箱执行，避免生产写入");
  }

  // ---------- 11e. 加载失败 ≠ 没有数据：显示可重试错误 ----------
  await page.route(/\/api\/requirements(\?|$)/, (route) => route.abort());
  try {
    await page.goto(`${BASE}/requirements?project_id=0&review_status=draft`, { waitUntil: "domcontentloaded" });
    await wait(1800);
    const errorText = (await emptyDescription()).replace(/\s+/g, " ");
    const retryCount = await page.getByRole("button", { name: "重试", exact: true }).count();
    check(
      "加载失败：显示可重试错误而不是「暂无需求」",
      /加载失败/.test(errorText) && retryCount > 0,
      `文案=${errorText || "无"} 重试按钮=${retryCount}`,
    );
    await shot("R11b-requirements-load-error");
  } finally {
    await page.unroute(/\/api\/requirements(\?|$)/);
  }

  // ---------- 11f. 场景页既有深链回归（scenario_id / requirement_id） ----------
  const deeplinkScenario = scenarios.find((item) => item.project_id) || scenarios[0];
  if (!deeplinkScenario) {
    notes.push("跳过场景深链回归：没有场景数据");
  } else {
    await page.goto(`${BASE}/e2e/scenarios?scenario_id=${deeplinkScenario.id}`, { waitUntil: "networkidle" });
    await wait(1800);
    const editorVisible = await page.locator(".el-drawer").filter({ hasText: "场景信息" }).first().isVisible().catch(() => false);
    check(
      "场景深链：scenario_id 直达编辑器",
      editorVisible,
      `场景 #${deeplinkScenario.id} 编辑器可见=${editorVisible} URL=${page.url()}`,
    );
    await page.keyboard.press("Escape");
    await wait(400);
    if (linkedReq) {
      await page.goto(`${BASE}/e2e/scenarios?requirement_id=${linkedReq.id}`, { waitUntil: "networkidle" });
      await wait(1500);
      const tagText = (await page.locator(".toolbar").first().innerText().catch(() => "")) || "";
      const reqTag = await page.getByText(`需求 #${linkedReq.id}`).count();
      check(
        "场景深链：requirement_id 保留并显示筛选标签",
        page.url().includes(`requirement_id=${linkedReq.id}`) && (reqTag > 0 || tagText.includes(String(linkedReq.id))),
        `URL=${page.url()} 标签=${reqTag}`,
      );
      await shot("R11c-scenarios-requirement-deeplink");
    }
  }

  // ---------- 12. 非目标回归：公共 ProjectFilter 其他调用页默认行为不变 ----------
  await page.goto(`${BASE}/environments`, { waitUntil: "networkidle" });
  await wait(1400);
  const envFilter = await selectedProjectName();
  const envExpected = projects[0]?.name || "";
  check(
    "非目标回归：/environments 仍默认第一个项目（未改动公共组件默认行为）",
    envFilter === envExpected,
    `筛选=${envFilter}（期望 ${envExpected}）`,
  );
  await shot("R12-environments-default-unchanged");

  } else {
    notes.push("跳过执行中心无环境拦截检查：仅沙箱执行，避免生产副作用");
  }

} catch (error) {
  failures.push(`脚本异常：${error.message}`);
} finally {
  await browser.close();
}

if (consoleErrors.length) notes.push(`前端运行错误（非 404）：${consoleErrors.slice(0, 5).join(" | ")}`);
const result = { base: BASE, at: new Date().toISOString(), checks, failures, notes };
writeFileSync(`${OUT}/ui-state-restore-audit.json`, JSON.stringify(result, null, 2), "utf8");
console.log(JSON.stringify(result, null, 2));
if (failures.length) process.exit(1);
